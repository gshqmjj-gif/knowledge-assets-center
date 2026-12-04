"""
SiliconFlow & OpenAI-compatible Local LLM Client
本地大模型 API 客户端（默认预填硅基流动 SiliconFlow 配置）
密钥保存在 local_llm_config.json（已加入 .gitignore，不会提交到 GitHub）。
"""
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("hermes.llm")

CONFIG_FILE = Path(__file__).resolve().parent.parent / "local_llm_config.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "provider": "siliconflow",
    "base_url": "https://api.siliconflow.cn/v1",
    "model": "Qwen/Qwen2.5-7B-Instruct",
    "api_key": "",
}


def load_llm_config() -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            for k in ("enabled", "provider", "base_url", "model", "api_key"):
                if k in data and data[k] is not None:
                    if isinstance(data[k], str) and not data[k].strip() and k in ("base_url", "model", "provider"):
                        continue
                    cfg[k] = data[k]
        except Exception as e:
            logger.warning(f"Failed to load local_llm_config.json: {e}")
    return cfg


def save_llm_config(
    api_key: Optional[str] = None,
    enabled: Optional[bool] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = load_llm_config()
    if api_key is not None and api_key.strip():
        cfg["api_key"] = api_key.strip()
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if base_url is not None and base_url.strip():
        cfg["base_url"] = base_url.strip().rstrip("/")
    if model is not None and model.strip():
        cfg["model"] = model.strip()

    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return get_public_llm_config()


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:6]}...{k[-4:]}"


def get_public_llm_config() -> Dict[str, Any]:
    cfg = load_llm_config()
    raw_key = (cfg.get("api_key") or "").strip()
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "provider": cfg.get("provider", "siliconflow"),
        "base_url": cfg.get("base_url", DEFAULT_CONFIG["base_url"]),
        "model": cfg.get("model", DEFAULT_CONFIG["model"]),
        "has_api_key": bool(raw_key),
        "api_key_masked": _mask_key(raw_key),
    }


def _strip_json_fences(raw_text: str) -> str:
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        lines = txt.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        txt = "\n".join(lines).strip()
    return txt


def test_llm_connection(
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = load_llm_config()
    use_key = (api_key or "").strip() or (cfg.get("api_key") or "").strip()
    use_url = ((base_url or "").strip() or cfg.get("base_url") or DEFAULT_CONFIG["base_url"]).rstrip("/")
    use_model = (model or "").strip() or cfg.get("model") or DEFAULT_CONFIG["model"]

    if not use_key:
        return {"success": False, "message": "请先填写硅基流动 API Key（sk-...）", "latency_ms": 0}

    endpoint = f"{use_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {use_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": use_model,
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 16,
        "temperature": 0,
    }

    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=15.0, trust_env=False) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
        latency_ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 200:
            return {
                "success": True,
                "message": f"硅基流动连接成功（模型 {use_model}，延迟 {latency_ms} ms）",
                "latency_ms": latency_ms,
            }
        detail = resp.text[:180].strip()
        return {
            "success": False,
            "message": f"接口返回 {resp.status_code}: {detail}",
            "latency_ms": latency_ms,
        }
    except Exception as e:
        latency_ms = int((time.monotonic() - t0) * 1000)
        return {
            "success": False,
            "message": f"连接失败: {e}",
            "latency_ms": latency_ms,
        }


def call_llm_json(system_prompt: str, user_prompt: str) -> Optional[Dict[str, Any]]:
    cfg = load_llm_config()
    raw_key = (cfg.get("api_key") or "").strip()
    if not cfg.get("enabled", True) or not raw_key:
        return None

    use_url = (cfg.get("base_url") or DEFAULT_CONFIG["base_url"]).rstrip("/")
    use_model = cfg.get("model") or DEFAULT_CONFIG["model"]
    endpoint = f"{use_url}/chat/completions"

    headers = {
        "Authorization": f"Bearer {raw_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": use_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }

    try:
        with httpx.Client(timeout=25.0, trust_env=False) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
        if resp.status_code != 200:
            logger.warning(f"SiliconFlow API HTTP {resp.status_code}: {resp.text[:200]}")
            return None
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        cleaned = _strip_json_fences(content)
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception as e:
        logger.warning(f"SiliconFlow LLM call fallback to rules: {e}")
    return None
