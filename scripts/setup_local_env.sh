#!/usr/bin/env bash
set -euo pipefail

# Simple, reproducible local setup for developing actions / running `rasa inspect`
# Creates a fresh venv with a system Python (not uv/relocatable), bootstraps pip,
# and installs the action server requirements.

cd "$(dirname "$0")/.."

echo "[setup] Working dir: $(pwd)"

# Prefer a system Python that ships stdlib (not uv)
PY_CANDIDATES=()
if [ -x "/usr/bin/python3" ]; then
  PY_CANDIDATES+=("/usr/bin/python3")
fi
if command -v python3 >/dev/null 2>&1; then
  PY_CANDIDATES+=("$(command -v python3)")
fi
if command -v pyenv >/dev/null 2>&1; then
  # Best-effort: use current pyenv python if available
  PYENV_PY="$(pyenv which python || true)"
  if [ -n "${PYENV_PY:-}" ]; then
    PY_CANDIDATES+=("$PYENV_PY")
  fi
fi

if [ ${#PY_CANDIDATES[@]} -eq 0 ]; then
  echo "[setup] No python3 found on PATH. Please install Python 3.10+ and re-run." >&2
  exit 1
fi

PY_SELECTED=""
for cand in "${PY_CANDIDATES[@]}"; do
  # Skip uv/relocatable builds that point stdlib to /install
  if "$cand" -c 'import sys; import sysconfig; import os; p=sys.prefix; s=sysconfig.get_paths().get("stdlib",""); import json; print(json.dumps({"prefix":p,"stdlib":s}))' | grep -q '"/install' ; then
    echo "[setup] Skipping uv/relocatable python: $cand"
    continue
  fi
  PY_SELECTED="$cand"
  break
done

if [ -z "$PY_SELECTED" ]; then
  echo "[setup] Could not find a suitable system Python (all candidates point to /install)."
  echo "[setup] If you use uv, please install a regular Python (e.g., via Xcode Command Line Tools or pyenv) and re-run."
  exit 1
fi

echo "[setup] Using python: $PY_SELECTED ($("$PY_SELECTED" -V))"

# Reset venv
if [ -d ".venv" ]; then
  echo "[setup] Removing existing .venv"
  rm -rf .venv
fi

# --copies avoids symlinks to weird stdlib locations
"$PY_SELECTED" -m venv --copies .venv
echo "[setup] Created venv at .venv"

# shellcheck disable=SC1091
source .venv/bin/activate

# Bootstrap pip if missing (fixes 'No module named pip')
python -m ensurepip --upgrade || true

# Upgrade core tooling and install deps
python -m pip install --upgrade pip setuptools wheel
python -m pip install -r requirements.txt

echo "[setup] Done. Next steps:"
echo "  source .venv/bin/activate"
echo "  rasa inspect   # or 'rasa run', 'rasa run actions' if you want to run locally"
