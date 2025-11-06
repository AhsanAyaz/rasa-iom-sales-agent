# Deploying IOMechs Sales Assistant (iom-sales-agent) to Google Cloud Platform

This guide describes how to deploy the Rasa Pro–based iom-sales-agent to Google Cloud Platform using:

- Artifact Registry (Docker images)
- Cloud Run (assistant + actions services)
- Secret Manager (Rasa license, Gemini API key, Google Sheets service account JSON)
- Optional: Cloud SQL (Postgres) for tracker store

You can use either:

- Quick start (one command) using the provided deploy script
- Manual step-by-step commands

Architecture overview

- Cloud Run Service A: iom-sales-assistant
  - Runs Rasa HTTP API (REST: /webhooks/rest/webhook)
  - Uses GEMINI_API_KEY + RASA_LICENSE (from Secret Manager)
  - Dynamically points to actions URL via ACTIONS_URL env
- Cloud Run Service B: iom-sales-actions
  - Runs Rasa action server
  - Appends leads to Google Sheet using service account JSON (Secret Manager volume)
- Artifact Registry: Stores assistant and actions images
- Secret Manager: Stores RASA_LICENSE, GEMINI_API_KEY, service_account_json
- Optional: Cloud SQL Postgres for persistent tracker store

Repo files used by this guide

- Dockerfile.assistant
- Dockerfile.actions
- start-assistant.sh (generates endpoints.yml from ACTIONS_URL at runtime)
- start-actions.sh (respects $PORT and verifies google client libs)
- scripts/deploy_cloud_run.sh (end-to-end build + push + deploy)

Prerequisites

- You can run the agent locally via Docker (already confirmed)
- Installed:
  - gcloud CLI
  - Docker
- Rasa Pro license key (Developer Edition or higher)
- Gemini API key
- A Google Sheet prepared and shared with your service account email (Editor)
  - Spreadsheet ID: 1I-BX1eUEUVgMNBnAy_hHZZzgNi1z_tO7RYhMjSG2KXg
  - Tab: Leads
  - Service account email (from your JSON) has Editor access
- Local service account JSON located at iom-sales-agent/secrets/service_account.json (do not commit)

Important defaults

- Region: europe-west3 (Frankfurt)
- Artifact Registry repository name: rasa
- Service names: iom-sales-assistant, iom-sales-actions

Note on costs and IAM

- Cloud Run is billed per request and vCPU/memory seconds; Artifact Registry has storage/network costs.
- Ensure you have billing enabled and appropriate IAM permissions (Run Admin, Artifact Registry Writer, Secret Accessor).

---

Quick start: one-command deploy (recommended for first run)

1. Authenticate gcloud and set project

```bash
gcloud auth login
gcloud auth application-default login   # optional; useful for some local tools
gcloud config set project YOUR_PROJECT_ID
```

2. From repo root, set environment variables

```bash
cd iom-sales-agent

export PROJECT_ID="YOUR_PROJECT_ID"
export REGION="europe-west3"             # optional; defaults to europe-west3
export REPO="rasa"                        # optional; defaults to 'rasa'

# Secrets to create in Secret Manager (values provided here)
export RASA_LICENSE_VALUE="YOUR_RASA_LICENSE"
export GEMINI_API_KEY_VALUE="YOUR_GEMINI_API_KEY"

# Path to your Sheets service account JSON (local file)
export SERVICE_ACCOUNT_JSON="$PWD/secrets/service_account.json"

# Optional overrides (defaults come from README)
export SPREADSHEET_ID="1I-BX1eUEUVgMNBnAy_hHZZzgNi1z_tO7RYhMjSG2KXg"
export SHEET_TAB="Leads"
```

3. Run the deploy script

```bash
bash scripts/deploy_cloud_run.sh
```

What the script does:

- Enables required APIs
- Ensures a Cloud Run runtime service account (rasa-agent-sa) with Secret Manager access
- Ensures an Artifact Registry repo
- Trains the Rasa model using the latest data
- Builds/pushes two images (assistant + actions) into Artifact Registry
- Creates/ensures secrets in Secret Manager:
  - rasa_license, gemini_api_key, service_account_json
- Deploys:
  - Actions service (mounts service_account_json at /run/secrets/service_account.json; sets GOOGLE_APPLICATION_CREDENTIALS)
  - Assistant service (injects ACTIONS_URL env var; wires secrets for RASA_LICENSE + GEMINI_API_KEY)
- Prints Assistant and Actions URLs + a curl test command

4. Test via REST
   The script prints a curl command like:

```bash
curl -s https://<assistant-url>/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "sender": "test-user-1",
    "message": "We are a 60-person fintech, $30k/quarter budget, need an AI assistant for support; timeline 2 months; EU timezone; email ceo@example.com"
  }' | jq
```

5. Connect your widget
   Set the REST base URL to your Assistant Cloud Run URL (e.g., https://<assistant-url>).

Troubleshooting quick start

- Auth error like “Reauthentication failed. cannot prompt during non-interactive execution”
  - Run:
    - gcloud auth login
    - gcloud config set project YOUR_PROJECT_ID
  - Then re-run the script.
- Secret volume flags unsupported by your gcloud
  - Update gcloud to latest, or mount the secret in the Console.
  - As a temporary dev fallback, you could COPY the JSON into the actions image (not recommended for production).

---

Manual deployment (advanced)
If you prefer to run commands yourself:

0. Vars and auth

```bash
export PROJECT_ID="YOUR_PROJECT_ID"
export REGION="europe-west3"
export REPO="rasa"
export TAG="$(date +%Y%m%d-%H%M%S)"

gcloud auth login
gcloud config set project "$PROJECT_ID"
```

1. Enable required APIs

```bash
gcloud services enable \
  run.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com iam.googleapis.com \
  sheets.googleapis.com drive.googleapis.com
```

2. Create Artifact Registry repo (if not exists)

```bash
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker \
  --location="$REGION" \
  --description="Rasa images" || true
gcloud auth configure-docker "${REGION}-docker.pkg.dev"
```

3. Build and push images

```bash
cd iom-sales-agent
IMG_ASSISTANT="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/iom-sales-assistant:${TAG}"
IMG_ACTIONS="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/iom-sales-actions:${TAG}"

docker build -f Dockerfile.assistant -t "$IMG_ASSISTANT" .
docker build -f Dockerfile.actions   -t "$IMG_ACTIONS" .

docker push "$IMG_ASSISTANT"
docker push "$IMG_ACTIONS"
```

4. Secrets in Secret Manager

```bash
# Rasa license & Gemini API key
printf "%s" "YOUR_RASA_LICENSE"    | gcloud secrets create rasa_license    --data-file=- || true
printf "%s" "YOUR_GEMINI_API_KEY"  | gcloud secrets create gemini_api_key  --data-file=- || true

# Actions service account JSON
gcloud secrets create service_account_json --data-file=secrets/service_account.json || true
```

5. Runtime service account + roles

```bash
gcloud iam service-accounts create rasa-agent-sa --display-name="Rasa Agent Runtime" || true

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

6. Deploy actions (Cloud Run)

- Mount the JSON secret as a volume at /run/secrets/service_account.json

```bash
gcloud run deploy iom-sales-actions \
  --image="$IMG_ACTIONS" \
  --region="$REGION" \
  --allow-unauthenticated \
  --service-account="rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --cpu=1 --memory=512Mi --concurrency=10 \
  --set-env-vars="SPREADSHEET_ID=1I-BX1eUEUVgMNBnAy_hHZZzgNi1z_tO7RYhMjSG2KXg,SHEET_TAB=Leads,GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/service_account.json" \
  --update-secrets="RASA_LICENSE=rasa_license:latest" \
  --add-volume="name=sajson,secret=service_account_json" \
  --add-volume-mount="volume=sajson,mount-path=/run/secrets,mode=0440"
```

Get actions URL:

```bash
ACTIONS_URL="$(gcloud run services describe iom-sales-actions --region "$REGION" --format='value(status.url)')"
echo "$ACTIONS_URL"
```

7. Deploy assistant (Cloud Run)

- Pass ACTIONS_URL so start-assistant.sh can generate endpoints.yml on boot

```bash
gcloud run deploy iom-sales-assistant \
  --image="$IMG_ASSISTANT" \
  --region="$REGION" \
  --allow-unauthenticated \
  --service-account="rasa-agent-sa@${PROJECT_ID}.iam.gserviceaccount.com" \
  --cpu=1 --memory=1Gi --concurrency=20 \
  --set-env-vars="ACTIONS_URL=${ACTIONS_URL}" \
  --update-secrets="RASA_LICENSE=rasa_license:latest,GEMINI_API_KEY=gemini_api_key:latest"
```

8. Test via REST

```bash
ASSISTANT_URL="$(gcloud run services describe iom-sales-assistant --region "$REGION" --format='value(status.url)')"
curl -s ${ASSISTANT_URL}/webhooks/rest/webhook \
  -H "Content-Type: application/json" \
  -d '{
    "sender": "test-user-1",
    "message": "We are a 60-person fintech, $30k/quarter budget, need an AI assistant for support; timeline 2 months; EU timezone; email ceo@example.com"
  }' | jq
```

---

Widget integration

- Set REST base URL in your widget to the Assistant Cloud Run URL (e.g., https://<assistant-url>)
- Endpoint for messages: /webhooks/rest/webhook

Production hardening options

- Restrict access to the actions service (e.g., authenticated proxy, IP allow list, or a shared token in a reverse proxy)
- Replace JSON key with Application Default Credentials (ADC):
  - Update actions code to use google.auth.default() if GOOGLE_APPLICATION_CREDENTIALS is not set
  - Grant the Cloud Run runtime service account (rasa-agent-sa) the minimum Drive/Sheets roles
- Add Cloud SQL Postgres tracker store for persistent conversations

Optional: Cloud SQL tracker store
Add to endpoints.yml:

```yaml
tracker_store:
  type: sql
  dialect: postgresql
  url: localhost
  port: 5432
  db: rasa
  username: rasa
  password: rasa
  login_db: postgres
```

Deploy assistant with Cloud SQL connection (INSTANCE_NAME is your Cloud SQL instance):

```bash
gcloud run deploy iom-sales-assistant \
  ... \
  --add-cloudsql-instances="${PROJECT_ID}:${REGION}:${INSTANCE_NAME}" \
  --set-env-vars="SQLALCHEMY_SILENCE_UBER_WARNING=1"
```

See Rasa docs for SQLAlchemy connection string alternatives.

Troubleshooting

- Auth errors (gcloud): run:
  - gcloud auth login
  - gcloud config set project YOUR_PROJECT_ID
  - gcloud auth configure-docker ${REGION}-docker.pkg.dev
- Sheets append fails:
  - Ensure the Sheet is shared with the service account email inside service_account.json
  - Confirm SPREADSHEET_ID and SHEET_TAB
  - Check Cloud Run logs for iom-sales-actions
  - Temporarily set DEBUG_SHEETS=true in env to surface more info in responses
- Secret volume flags not supported:
  - Update gcloud, or mount the secret in the Cloud Console
  - Do not bake JSON into images for production; use Secret Manager or ADC

Cleanup

```bash
# Delete services
gcloud run services delete iom-sales-assistant --region "$REGION"
gcloud run services delete iom-sales-actions   --region "$REGION"

# Optionally delete images (adjust digest/tags)
gcloud artifacts docker images delete "${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/iom-sales-assistant:TAG" --delete-tags
gcloud artifacts docker images delete "${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/iom-sales-actions:TAG" --delete-tags

# Optionally delete secrets
gcloud secrets delete rasa_license
gcloud secrets delete gemini_api_key
gcloud secrets delete service_account_json
```

CI/CD outline (GitHub Actions)

- Use Workload Identity Federation (OIDC) to avoid long-lived keys
- Steps:
  - Checkout
  - Authenticate to GCP using OIDC
  - gcloud auth configure-docker ${REGION}-docker.pkg.dev
  - docker build/push assistant + actions with TAG=$GITHUB_SHA or timestamp
  - Deploy actions; capture URL
  - Deploy assistant with ACTIONS_URL and secrets
- Minimal permissions for CI SA:
  - roles/artifactregistry.writer
  - roles/run.admin
  - roles/iam.serviceAccountUser on rasa-agent-sa
  - roles/secretmanager.secretAccessor (if reading secret values at deploy time)

You’re ready to go. For the fastest path, use the quick start script; for controlled rollouts, adopt the manual steps and CI/CD.
