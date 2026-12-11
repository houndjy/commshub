#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR/backend"

LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "127.0.0.1")
echo "=========================================================="
echo "  COMMSHUB — Live Intercom AI & Show Control Hub"
echo "  Mac 접속:     http://127.0.0.1:8765"
echo "  LAN 접속:     http://${LAN_IP}:8765"
echo "  OBS 오버레이: http://${LAN_IP}:8765/overlay"
echo "=========================================================="

"$DIR/.venv/bin/python" -m uvicorn main:app --host 0.0.0.0 --port 8765
