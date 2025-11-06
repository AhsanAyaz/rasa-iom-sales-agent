#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
echo "[uv-setup] Working dir: $(pwd)"

# 1) Require uv (aligns with Rasa docs)
if ! command -v uv >/dev/null 2>&1; then
  echo "[uv-setup] uv is not installed."
  echo "[uv-setup] Install via: curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

# 2) Create .venv with Python 3.11 (Rasa supports 3.10–3.13; we follow docs using 3.11)
echo "[uv-setup] Creating venv with Python 3.11 (this may download Python if not present)..."
uv venv --python 3.11

# 3) Activate venv
# shellcheck disable=SC1091
source .venv/bin/activate
echo "[uv-setup] Activated .venv at $(pwd)/.venv"

# 4) Install project action-server deps (google client libs, rasa-sdk, yaml)
echo "[uv-setup] Installing project requirements.txt..."
uv pip install -r requirements.txt

# 5) Install Rasa Pro via uv pip when RASA_LICENSE is available
if [ -z "${RASA_LICENSE:-}" ]; then
  echo "[uv-setup] RASA_LICENSE not set; skipping 'uv pip install rasa-pro'."
  echo "[uv-setup] Export your license and run: uv pip install rasa-pro"
  echo "[uv-setup]   export RASA_LICENSE=YOUR_LICENSE_KEY"
else
  echo "[uv-setup] Installing rasa-pro..."
  uv pip install rasa-pro
fi

# 6) Show versions
echo "[uv-setup] Python: $(python --version)"
echo "[uv-setup] Pip:    $(uv pip --version 2>/dev/null || echo 'uv pip not found (install with uv, or run: uv pip --version)')"
echo "[uv-setup] Rasa:   $(rasa --version 2>/dev/null || echo 'rasa not yet available (install after setting RASA_LICENSE)')"

cat <<'NOTE'

[uv-setup] Done.

Next steps:
  source .venv/bin/activate
  # If you have not set your license:
  export RASA_LICENSE=YOUR_LICENSE_KEY
  uv pip install rasa-pro
  rasa --version
  # Inspect the project or run locally:
  rasa inspect
  # or:
  # rasa run --enable-api --port 5005
  # rasa run actions

Credentials:
  Place your service account JSON at:
    iom-sales-agent/secrets/service_account.json
  (The action resolves creds automatically and does not require envs in this case.)
NOTE
