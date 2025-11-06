#!/bin/sh
set -e

# Resolve the exact Python interpreter Rasa will use (prefer /opt/venv/bin/python)
PYTHON_BIN="python"
if [ -x "/opt/venv/bin/python" ]; then
  PYTHON_BIN="/opt/venv/bin/python"
fi

echo "[start-actions] Using interpreter: $PYTHON_BIN"

echo "[start-actions] Installing Python requirements with interpreter's pip..."
$PYTHON_BIN -m pip install -r requirements.txt

echo "[start-actions] Verifying google clients import..."
$PYTHON_BIN - <<'PY'
try:
    import googleapiclient.discovery  # google-api-python-client
    from google.oauth2.service_account import Credentials  # google-auth
    print("[start-actions] Google API clients import OK")
except Exception as e:
    print("[start-actions] Google API clients import FAILED:", e)
    raise
PY

echo "[start-actions] Starting Rasa action server..."
exec python3 -m rasa run actions --port ${PORT:-5055} --debug
