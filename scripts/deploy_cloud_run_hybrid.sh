#!/usr/bin/env bash
set -euo pipefail

# Deploy iom-sales-agent (assistant + actions) to Google Cloud Run using Docker images in Artifact Registry.
# This script implements a hybrid scaling strategy:
# - Assistant service: min-instances=1 (always warm for fast user-facing responses)
# - Actions service:   min-instances=0 (scales to zero when idle to save costs)
#
# Prereqs:
# - gcloud installed and authenticated (gcloud auth login)
# - docker installed and logged in to Artifact Registry (this script will run the configure step)
# - PROJECT_ID set (or gcloud config set project YOUR_PROJECT)
# - If creating secrets via this script:
#     export RASA_LICENSE_VALUE="..."; export GEMINI_API_KEY_VALUE="..."
#     export SERVICE_ACCOUNT_JSON="/absolute/path/to/iom-sales-agent/secrets/service_account.json"
#
# Usage:
#   export PROJECT_ID="your-gcp-project-id"
#   # Optional overrides:
#   export REGION="europe-west3"
#   export REPO="rasa"
#   export SPREADSHEET_ID="1I-BX1eUEUVgMNBnAy_hHZZzgNi1z_tO7RYhMjSG2KXg"
#   export SHEET_TAB="Leads"
#   bash scripts/deploy_cloud_run_hybrid.sh
#
# On success, the script prints the Assistant and Actions service URLs and a test curl command.

# -----------------------------
# Config
# -----------------------------
PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${REGION:-europe-west3}"
REPO="${REPO:-rasa}"

ACTIONS_SVC="${ACTIONS_SVC:-iom-sales-actions}"
ASSISTANT_SVC="${ASSISTANT_SVC:-iom-sales-assistant}"

# Use timestamp tag unless provided
TAG="${TAG:-$(date +%Y%m%d-%H%M%S)}"

# Defaults from project README; override via env if needed
SPREADSHEET_ID="${SPREADSHEET_ID:-1I-BX1eUEUVgMNBnAy_hHZZzgNi1z_tO7RYhMjSG2KXg}"
SHEET_TAB="${SHEET_TAB:-Leads}"

# Secret names in Secret Manager
SECRET_RASA_LICENSE="${SECRET_RASA_LICENSE:-rasa_license}"
SECRET_GEMINI_API_KEY="${SECRET_GEMINI_API_KEY:-gemini_api_key}"
SECRET_SA_JSON="${SECRET_SA_JSON:-service_account_json}"

# Optional inputs for secret creation
export RASA_LICENSE_VALUE="eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJqdGkiOiI1ODBmYjhjMS1lYzRiLTQyZWUtYTRhOC00ZTJhNmJkOWI4YzEiLCJpYXQiOjE3NjA5NjMxNDgsIm5iZiI6MTc2MDk2MzE0OCwic2NvcGUiOiJyYXNhOnBybyByYXNhOnBybzpjaGFtcGlvbiByYXNhOnZvaWNlIiwiZXhwIjoxODU1NjU3NTQ4LCJlbWFpbCI6ImFoc2FuLnViaXRpYW5AZ21haWwuY29tIiwiY29tcGFueSI6IlJhc2EgQ2hhbXBpb25zIn0.FJEros4dqM3OjfvkZShUe1DG4p_2pMoEmHVVYVZfxLwj_CeM32acXd6uFRq9bvHoNTOA41WmuoOa4hWes43UY7Cyt-orgpFUvVgXv-wfswbcdVKaCe-H1Y3T-naRQjgXZvxSoIHBIn5y0oMKVRNIiMAq85L7yZPbsCI2MIPN3gEe-wNO-ELx65sKPRHlSmAy0msoqQmJB7wUyD5exBm0Vo-FnNQJ2yhBCzk9OF0l7z3lQzoWA3Rib1Zx6TYBU5bXuciKM27901t_f9NBoB-of7fiX5t6wFbmueRkU4v12q22p6g5wEFha4JzHjTLszf2zFPOBKy9N2hHUY86Tj5_Pw"
GEMINI_API_KEY_VALUE="${GEMINI_API_KEY_VALUE:-}"
SERVICE_ACCOUNT_JSON="${SERVICE_ACCOUNT_JSON:-}"

# -----------------------------
# Helpers
# -----------------------------
log() { echo -e "[$(date +%H:%M:%S)] $*"; }
need() {
  local name="$1" val="${2:-}"
  if [[ -z "$val" ]]; then
    echo "Error: required value '$name' is empty. Set env var $name." >&2
    exit 1
  fi
}

exists_secret() {
  local name="$1"
  gcloud secrets describe "$name" >/dev/null 2>&1
}

ensure_secret_literal() {
  local name="$1" value="$2"
  if exists_secret "$name"; then
    log "Secret '$name' already exists. Skipping creation."
  else
    need "$name" "$value"
    log "Creating Secret Manager secret: $name"
    printf "%s" "$value" | gcloud secrets create "$name" --data-file=-
  fi
}

ensure_secret_file() {
  local name="$1" path="$2"
  if exists_secret "$name"; then
    log "Secret '$name' already exists. Skipping creation."
  else
    need "$name" "$path"
    [[ -f "$path" ]] || { echo "File not found: $path" >&2; exit 1; }
    log "Creating Secret Manager secret from file: $name ($path)"
    gcloud secrets create "$name" --data-file="$path"
  fi
}

repo_exists() {
  local repo="$1" region="$2"
  gcloud artifacts repositories describe "$repo" --location="$region" >/dev/null 2>&1
}

# -----------------------------
# Sanity checks
# -----------------------------
need "PROJECT_ID" "$PROJECT_ID"

log "Project: $PROJECT_ID"
log "Region:  $REGION"
log "Repo:    $REPO"
log "Tag:     $TAG"

# Ensure APIs
log "Enabling required services (idempotent)..."
gcloud services enable run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iam.googleapis.com sheets.googleapis.com drive.googleapis.com --project "$PROJECT_ID"

# Ensure runtime service account exists and has Secret Manager access
if ! gcloud iam service-accounts describe "rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" --project "$PROJECT_ID" >/dev/null 2>&1; then
  log "Creating service account rasa-agent-sa"
  gcloud iam service-accounts create rasa-agent-sa --display-name="Rasa Agent Runtime" --project "$PROJECT_ID"
fi

# Grant Secret Manager Accessor role to runtime service account (idempotent)
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor" >/dev/null

# Ensure Artifact Registry repo
if repo_exists "$REPO" "$REGION"; then
  log "Artifact Registry repo '$REPO' already exists in $REGION."
else
  log "Creating Artifact Registry repo '$REPO' in $REGION..."
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" --description="Rasa images"
fi

# Configure docker to push to Artifact Registry
log "Configuring docker to auth with Artifact Registry..."
gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet

# -----------------------------
# Train model
# -----------------------------
log "Training Rasa model... (this may take a few minutes)"
need "RASA_LICENSE_VALUE" "$RASA_LICENSE_VALUE"
if ! docker run --rm \
  -v "$(pwd):/app" \
  --user "$(id -u):$(id -g)" \
  -e RASA_LICENSE="$RASA_LICENSE_VALUE" \
  europe-west3-docker.pkg.dev/rasa-releases/rasa-pro/rasa-pro:3.14.1 \
  train; then
    log "Error: Rasa training failed."
    exit 1
fi
log "Training complete."

# -----------------------------
# Build & push images
# -----------------------------
cd "$(dirname "$0")/.."  # go to iom-sales-agent
[[ -f "Dockerfile.assistant" ]] || { echo "Dockerfile.assistant not found. Run from iom-sales-agent/scripts/." >&2; exit 1; }
[[ -f "Dockerfile.actions" ]] || { echo "Dockerfile.actions not found." >&2; exit 1; }

IMG_ASSISTANT="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${ASSISTANT_SVC}:${TAG}"
IMG_ACTIONS="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${ACTIONS_SVC}:${TAG}"

log "Building assistant image: $IMG_ASSISTANT"
docker build --platform linux/amd64 -f Dockerfile.assistant -t "$IMG_ASSISTANT" .

log "Building actions image:   $IMG_ACTIONS"
docker build --platform linux/amd64 -f Dockerfile.actions -t "$IMG_ACTIONS" .

log "Pushing images..."
docker push "$IMG_ASSISTANT"
docker push "$IMG_ACTIONS"

# -----------------------------
# Secrets
# -----------------------------
log "Ensuring secrets exist..."
ensure_secret_literal "$SECRET_RASA_LICENSE" "$RASA_LICENSE_VALUE" || true
ensure_secret_literal "$SECRET_GEMINI_API_KEY" "$GEMINI_API_KEY_VALUE" || true
# If secret doesn't exist and no file path provided, we won't block; you can create it manually and rerun deploy
if ! exists_secret "$SECRET_SA_JSON"; then
  if [[ -n "$SERVICE_ACCOUNT_JSON" ]]; then
    ensure_secret_file "$SECRET_SA_JSON" "$SERVICE_ACCOUNT_JSON"
  else
    log "Secret '$SECRET_SA_JSON' not found and SERVICE_ACCOUNT_JSON not provided; continuing. Ensure the secret exists before deploying actions."
  fi
fi

# -----------------------------
# Deploy actions service
# -----------------------------
log "Deploying Cloud Run service: $ACTIONS_SVC"
# GOOGLE_APPLICATION_CREDENTIALS points to the mounted secret file
gcloud run deploy "$ACTIONS_SVC" \
  --image="$IMG_ACTIONS" \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --allow-unauthenticated \
  --service-account="rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --cpu=1 --memory=2Gi --concurrency=10 --timeout=300 \
  --min-instances=0 \
  --set-env-vars="SPREADSHEET_ID=${SPREADSHEET_ID},SHEET_TAB=${SHEET_TAB},GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/service_account.json,DEBUG_SHEETS=false" \
  --set-secrets="/run/secrets/service_account.json=${SECRET_SA_JSON}:latest,RASA_LICENSE=${SECRET_RASA_LICENSE}:latest"

ACTIONS_URL="$(gcloud run services describe "$ACTIONS_SVC" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')"
need "ACTIONS_URL" "$ACTIONS_URL"
log "Actions service URL: $ACTIONS_URL"

# -----------------------------
# Deploy assistant service
# -----------------------------
log "Deploying Cloud Run service: $ASSISTANT_SVC"
gcloud run deploy "$ASSISTANT_SVC" \
  --image="$IMG_ASSISTANT" \
  --project="$PROJECT_ID" \
  --region="$REGION" \
  --allow-unauthenticated \
  --service-account="rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --cpu=1 --memory=2Gi --concurrency=20 \
  --min-instances=1 \
  --set-env-vars="ACTIONS_URL=${ACTIONS_URL}" \
  --update-secrets="RASA_LICENSE=${SECRET_RASA_LICENSE}:latest,GEMINI_API_KEY=${SECRET_GEMINI_API_KEY}:latest" || {
    echo "Note: if the flag --update-secrets fails, ensure you have a recent gcloud. You can alternatively use --set-secrets." >&2
    exit 1
  }

ASSISTANT_URL="$(gcloud run services describe "$ASSISTANT_SVC" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')"
need "ASSISTANT_URL" "$ASSISTANT_URL"
log "Assistant service URL: $ASSISTANT_URL"

# -----------------------------
# Output
# -----------------------------
echo
echo "Deployment complete."
echo "Assistant: $ASSISTANT_URL"
echo "Actions:   $ACTIONS_URL"
echo
cat <<EOF
Test via REST:
curl -s ${ASSISTANT_URL}/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d '{ "sender": "test-user-1", "message": "We are a 60-person fintech, $30k/quarter budget, need an AI assistant for support; timeline 2 months; EU timezone; email ceo@example.com" }' | jq

Notes:
- Ensure the Google Sheet is shared with the service account in your JSON.
- If secret volume flags are unsupported in your gcloud, you can deploy actions once without them and then update the service via the Console to mount the secret.
- For a hardened setup, consider removing JSON keys and using ADC in actions code to obtain credentials from the Cloud Run runtime service account.
EOF
