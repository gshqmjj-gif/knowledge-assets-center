#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

KB_DIR="/Users/pro/Documents/coding project/antigravity/trytry/hermes_kb"
PORT=8765
PID_FILE="$KB_DIR/temp/server.pid"

if [ -f "$PID_FILE" ]; then
  SAVED_PID="$(cat "$PID_FILE" 2>/dev/null)"
  if [ -n "$SAVED_PID" ] && kill -0 "$SAVED_PID" 2>/dev/null; then
    kill "$SAVED_PID" 2>/dev/null || true
    sleep 0.5
    if kill -0 "$SAVED_PID" 2>/dev/null; then
      kill -9 "$SAVED_PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE"
fi

PORT_PIDS="$(lsof -ti :${PORT} 2>/dev/null)"
if [ -n "$PORT_PIDS" ]; then
  echo "$PORT_PIDS" | xargs kill 2>/dev/null || true
  sleep 0.5
  PORT_PIDS_LEFT="$(lsof -ti :${PORT} 2>/dev/null)"
  if [ -n "$PORT_PIDS_LEFT" ]; then
    echo "$PORT_PIDS_LEFT" | xargs kill -9 2>/dev/null || true
  fi
fi

osascript -e 'display notification "知识资产中心后台服务已停止" with title "知识资产中心"' >/dev/null 2>&1 || true
