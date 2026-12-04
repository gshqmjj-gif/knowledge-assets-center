#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

KB_DIR="/Users/pro/Documents/coding project/antigravity/trytry/hermes_kb"
PORT=8765
URL="http://127.0.0.1:${PORT}"
LOG_FILE="$KB_DIR/temp/server.log"
PID_FILE="$KB_DIR/temp/server.pid"

is_healthy() {
  curl -sf --noproxy '*' "${URL}/api/taxonomy" >/dev/null 2>&1
}

if ! is_healthy; then
  mkdir -p "$KB_DIR/temp"
  cd "$KB_DIR" || exit 1

  nohup "$KB_DIR/.venv/bin/python3" "$KB_DIR/main.py" serve --port "$PORT" </dev/null >>"$LOG_FILE" 2>&1 &
  SERVER_PID=$!
  echo "$SERVER_PID" > "$PID_FILE"

  STARTED=0
  for _ in $(seq 1 30); do
    if is_healthy; then
      STARTED=1
      break
    fi
    sleep 0.4
  done

  if [ "$STARTED" -ne 1 ]; then
    osascript -e "display dialog \"知识资产中心启动失败，请查看日志：\n${LOG_FILE}\" buttons {\"确定\"} default button \"确定\" with title \"知识资产中心\" with icon stop"
    exit 1
  fi

  osascript -e 'display notification "后台服务已就绪，正在打开知识资产中心" with title "知识资产中心"' >/dev/null 2>&1 || true
fi

open "$URL"
