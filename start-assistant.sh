#!/bin/sh
set -e

# Start script for Cloud Run assistant container.
# - If ACTIONS_URL is provided, generate endpoints.yml pointing to the actions service.
# - Otherwise, keep the existing endpoints.yml from the repo.
# - Always bind to ${PORT} (Cloud Run provides it), default 8080 for local runs.

ASSISTANT_PORT="${PORT:-8080}"

if [ -n "${ACTIONS_URL:-}" ]; then
  echo "[start-assistant] ACTIONS_URL detected: ${ACTIONS_URL}"
  cat > /app/endpoints.yml <<EOF
action_endpoint:
  url: "${ACTIONS_URL%/}/webhook"
  actions_module: "actions"

model_groups:
  - id: gemini_llm
    models:
      - provider: gemini
        model: gemini-2.5-pro
EOF
  echo "[start-assistant] endpoints.yml generated with action_endpoint=${ACTIONS_URL%/}/webhook"
else
  echo "[start-assistant] ACTIONS_URL not set; using endpoints.yml from image"
fi

echo "[start-assistant] Launching Rasa on port ${ASSISTANT_PORT} ..."
exec python3 -m rasa run --enable-api --cors "*" --port "${ASSISTANT_PORT}"
