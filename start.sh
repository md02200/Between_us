#!/usr/bin/env bash
# Usage: ./start.sh            (port 8000)
#        PORT=9000 ./start.sh
# Game state lives in memory, so keep a single worker.
set -e
cd "$(dirname "$0")/backend"
exec python3 -m uvicorn main:socket_app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
