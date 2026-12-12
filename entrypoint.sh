#!/bin/sh
# Start a virtual display so Chromium runs as a normal headed browser, then the app.
if [ "${NAWA_HEADLESS:-false}" = "false" ] && [ -z "$DISPLAY" ]; then
  Xvfb :99 -screen 0 1366x900x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
  export DISPLAY=:99
  sleep 1
fi
exec python3 -m uvicorn nawa.server:app --host 0.0.0.0 --port 8000
