"""
Multi-Provider LLM Client with Pre-filled Presets
支持 10 大主流大模型接入预设（切换服务商后仅需填写对应 API Key 即可接入）。
所有密钥均只保存在本地 local_llm_config.json（已加入 .gitignore，绝不提交到 GitHub）。
"""
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger("hermes.llm")

CONFIG_FILE = Path(__file__).resolve().parent.parent / "local_llm_config.json"

PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "siliconflow": {
        "name": "硅基流动 (SiliconFlow)",
        "short_name": "硅基流动",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": [
            "Qwen/Qwen2.5-7B-Instruct",
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen2.5-72B-Instruct",
        ],
        "default_model": "Qwen/Qwen2.5-7B-Instruct",
        "needs_proxy": False,
        "requires_key": True,
        "key_placeholder": "粘贴您的硅基流动 API Key（sk-...）",
    },
    "deepseek": {
        "name": "DeepSeek 官方",
        "short_name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": [
            "deepseek-chat",
            "deepseek-reasoner",
        ],
        "default_model": "deepseek-chat",
        "needs_proxy": False,
        "requires_key": True,
        "key_placeholder": "粘贴您的 DeepSeek API Key（sk-...）",
    },
    "zhipu": {
        "name": "智谱清言 (GLM)",
        "short_name": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": [
            "glm-4-flash",
            "glm-4-air",
            "glm-4-plus",
        ],
        "default_model": "glm-4-flash",
        "needs_proxy": False,
        "requires_key": True,
        "key_placeholder": "粘贴您的智谱开放平台 API Key",
    },
    "qwen": {
        "name": "通义千问 (阿里云百炼)",
        "short_name": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": [
            "qwen-plus",
            "qwen-turbo",
            "qwen-max",
        ],
        "default_model": "qwen-plus",
        "needs_proxy": False,
        "requires_key": True,
        "key_placeholder": "粘贴您的阿里云百炼 DashScope API Key（sk-...）",
    },
    "moonshot": {
        "name": "月之暗面 (Kimi)",
        "short_name": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": [
            "moonshot-v1-8k",
            "moonshot-v1-32k",
        ],
        "default_model": "moonshot-v1-8k",
        "needs_proxy": False,
        "requires_key": True,
        "key_placeholder": "粘贴您的 Moonshot Kimi API Key（sk-...）",
    },
    "openai": {
        "name": "OpenAI 官方",
        "short_name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": [
            "gpt-4o-mini",
            "gpt-4o",
        ],
        "default_model": "gpt-4o-mini",
        "needs_proxy": True,
        "requires_key": True,
        "key_placeholder": "粘贴您的 OpenAI API Key（sk-...）",
    },
    "gemini": {
        "name": "Google Gemini",
        "short_name": "Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "models": [
            "gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ],
        "default_model": "gemini-2.0-flash",
        "needs_proxy": True,
        "requires_key": True,
        "key_placeholder": "粘贴您的 Google AI Studio API Key（AIza...）",
    },
    "openrouter": {
        "name": "OpenRouter 多模型聚合",
        "short_name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "models": [
            "google/gemini-2.0-flash-001",
            "anthropic/claude-3.5-sonnet",
            "openai/gpt-4o-mini",
        ],
        "default_model": "google/gemini-2.0-flash-001",
        "needs_proxy": True,
        "requires_key": True,
        "key_placeholder": "粘贴您的 OpenRouter API Key（sk-or-...）",
    },
    "ollama": {
        "name": "本地 Ollama (免密钥离线)",
        "short_name": "Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": [
            "qwen2.5:7b",
            "llama3.1:8b",
            "deepseek-r1:7b",
        ],
        "default_model": "qwen2.5:7b",
        "needs_proxy": False,
        "requires_key": False,
        "key_placeholder": "本地 Ollama 默认无需密钥（如已设校验可填写）",
    },
    "custom": {
        "name": "自定义 OpenAI 兼容接口",
        "short_name": "自定义 API",
        "base_url": "",
        "models": [],
        "default_model": "",
        "needs_proxy": True,
        "requires_key": True,
        "key_placeholder": "填写您的自定义 API Key",
    },
}

DEFAULT_PROVIDER = "siliconflow"


def _default_config() -> Dict[str, Any]:
    preset = PROVIDER_PRESETS[DEFAULT_PROVIDER]
    return {
        "enabled": True,
        "provider": DEFAULT_PROVIDER,
        "base_url": preset["base_url"],
        "model": preset["default_model"],
        "api_key": "",
        "provider_keys": {},
    }


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:6]}...{k[-4:]}"


def _resolve_provider(provider: Optional[str]) -> str:
    if provider and provider in PROVIDER_PRESETS:
        return provider
    return DEFAULT_PROVIDER


def load_llm_config() -> Dict[str, Any]:
    cfg = _default_config()
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            prov = _resolve_provider(data.get("provider"))
            preset = PROVIDER_PRESETS[prov]
            cfg["provider"] = prov
            if "enabled" in data and data["enabled"] is not None:
                cfg["enabled"] = bool(data["enabled"])

            raw_keys = data.get("provider_keys")
            provider_keys: Dict[str, str] = {}
            if isinstance(raw_keys, dict):
                for pk, pv in raw_keys.items():
                    if pk in PROVIDER_PRESETS and isinstance(pv, str) and pv.strip():
                        provider_keys[pk] = pv.strip()

            legacy_key = (data.get("api_key") or "").strip()
            if legacy_key and prov not in provider_keys:
                provider_keys[prov] = legacy_key

            cfg["provider_keys"] = provider_keys
            cfg["api_key"] = provider_keys.get(prov, legacy_key)
            cfg["base_url"] = (data.get("base_url") or "").strip() or preset["base_url"]
            cfg["model"] = (data.get("model") or "").strip() or preset["default_model"]
        except Exception as e:
            logger.warning(f"Failed to load local_llm_config.json: {e}")
    return cfg


def save_llm_config(
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    enabled: Optional[bool] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = load_llm_config()
    target_prov = _resolve_provider(provider or cfg.get("provider"))
    preset = PROVIDER_PRESETS[target_prov]
    provider_keys = dict(cfg.get("provider_keys") or {})

    if api_key is not None and api_key.strip():
        provider_keys[target_prov] = api_key.strip()

    cfg["provider"] = target_prov
    cfg["provider_keys"] = provider_keys
    cfg["api_key"] = provider_keys.get(target_prov, "")

    if enabled is not None:
        cfg["enabled"] = bool(enabled)

    if base_url is not None and base_url.strip():
        cfg["base_url"] = base_url.strip().rstrip("/")
    elif target_prov != cfg.get("provider") or not cfg.get("base_url"):
        cfg["base_url"] = preset["base_url"]

    if model is not None and model.strip():
        cfg["model"] = model.strip()
    elif not cfg.get("model"):
        cfg["model"] = preset["default_model"]

    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return get_public_llm_config()


def get_public_llm_config() -> Dict[str, Any]:
    cfg = load_llm_config()
    prov = _resolve_provider(cfg.get("provider"))
    preset = PROVIDER_PRESETS[prov]
    provider_keys = cfg.get("provider_keys") or {}
    raw_key = (provider_keys.get(prov) or cfg.get("api_key") or "").strip()

    provider_masks = {pk: _mask_key(pv) for pk, pv in provider_keys.items() if pv}
    configured_providers: List[str] = [pk for pk, pv in provider_keys.items() if pv]
    if "ollama" not in configured_providers:
        configured_providers.append("ollama")

    return {
        "enabled": bool(cfg.get("enabled", True)),
        "provider": prov,
        "provider_name": preset["name"],
        "short_name": preset["short_name"],
        "base_url": cfg.get("base_url") or preset["base_url"],
        "model": cfg.get("model") or preset["default_model"],
        "requires_key": bool(preset.get("requires_key", True)),
        "has_api_key": bool(raw_key) if preset.get("requires_key", True) else True,
        "api_key_masked": _mask_key(raw_key),
        "configured_providers": configured_providers,
        "provider_masks": provider_masks,
        "presets": PROVIDER_PRESETS,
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
    provider: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = load_llm_config()
    prov = _resolve_provider(provider or cfg.get("provider"))
    preset = PROVIDER_PRESETS[prov]
    provider_keys = cfg.get("provider_keys") or {}

    use_key = (api_key or "").strip() or (provider_keys.get(prov) or "").strip()
    if not use_key and prov == cfg.get("provider"):
        use_key = (cfg.get("api_key") or "").strip()

    use_url = ((base_url or "").strip() or preset["base_url"] or cfg.get("base_url") or "").rstrip("/")
    use_model = (model or "").strip() or preset["default_model"] or cfg.get("model") or ""

    if preset.get("requires_key", True) and not use_key:
        return {"success": False, "message": f"请先填写 {preset['short_name']} API Key", "latency_ms": 0}
    if not use_url:
        return {"success": False, "message": "请先填写有效的 API Base URL", "latency_ms": 0}
    if not use_model:
        return {"success": False, "message": "请先选择或填写模型名称", "latency_ms": 0}

    endpoint = f"{use_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if use_key:
        headers["Authorization"] = f"Bearer {use_key}"
    elif prov == "ollama":
        headers["Authorization"] = "Bearer ollama"

    payload = {
        "model": use_model,
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 16,
        "temperature": 0,
    }

    trust_env = bool(preset.get("needs_proxy", False))
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=15.0, trust_env=trust_env) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
        latency_ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 200:
            return {
                "success": True,
                "message": f"{preset['short_name']} 连接成功（模型 {use_model}，延迟 {latency_ms} ms）",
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
    prov = _resolve_provider(cfg.get("provider"))
    preset = PROVIDER_PRESETS[prov]
    provider_keys = cfg.get("provider_keys") or {}
    raw_key = (provider_keys.get(prov) or cfg.get("api_key") or "").strip()

    if not cfg.get("enabled", True):
        return None
    if preset.get("requires_key", True) and not raw_key:
        return None

    use_url = (cfg.get("base_url") or preset["base_url"] or "").rstrip("/")
    use_model = cfg.get("model") or preset["default_model"] or ""
    if not use_url or not use_model:
        return None

    endpoint = f"{use_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if raw_key:
        headers["Authorization"] = f"Bearer {raw_key}"
    elif prov == "ollama":
        headers["Authorization"] = "Bearer ollama"

    payload = {
        "model": use_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }

    trust_env = bool(preset.get("needs_proxy", False))
    try:
        with httpx.Client(timeout=25.0, trust_env=trust_env) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
        if resp.status_code != 200:
            logger.warning(f"{prov} API HTTP {resp.status_code}: {resp.text[:200]}")
            return None
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        cleaned = _strip_json_fences(content)
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception as e:
        logger.warning(f"{prov} LLM call fallback to rules: {e}")
    return None
