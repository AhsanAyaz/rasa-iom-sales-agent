# IOMechs Sales Assistant (Lead Qualification + Meeting Booking)

Production‑ready Rasa Pro assistant for B2B lead qualification and meeting booking.

What it does

- Collects structured lead data: company, industry, size, budget, timeline, use case, region, contact info
- Enforces IOMechs policy (blocks Alcohol, Adult, Dating, Gambling, Usury/Interest)
- Scores leads (qualified, nurture, disqualified) via thresholds
- Routes to a relevant expert persona and proposes a meeting link
- Appends each lead to a Google Sheet via a service account (fallback to a local JSON log if misconfigured)
- Uses an LLM for phrasing only; actions/guardrails are deterministic

Repository layout

- config.yml, domain.yml, endpoints.yml, credentials.yml
- data/
  - flows.yml: core flows (sales_qualification, quick_booking, compliance_check, etc.)
  - resources.yml: policy, personas, rates, thresholds, routing keywords
  - patterns.yml: optional patterns
- actions/actions.py: orchestration, parsing/validation, Sheets append, CTA composition
- docker-compose.yml: assistant, action server, optional tracker store (Postgres)
- requirements.txt: Python deps for the action server (installed at container start)
- scripts/: local setup helpers and GCP deployment
- tests/: basic smoke tests

Prerequisites

- Docker + Docker Compose
- Rasa Pro Developer Edition license
- Gemini API key (for command generation)
- A Google Sheet prepared and shared with your service account (Editor access)

Google Sheet

- Recommended tab name: Leads
- Share the sheet with your service account email (from your JSON file)

Quickstart (Docker)

1. Clone and prepare env

- From repo root:
  - cp iom-sales-agent/.env.example iom-sales-agent/.env
  - Fill values in .env
  - Place your service account JSON at iom-sales-agent/secrets/service_account.json (this path is gitignored)

2. Train a model (one-time or after changing flows/domain)

- Rasa Pro requires the RASA_LICENSE environment variable at training time.
- From repo root:
  - cd iom-sales-agent
  - export RASA_LICENSE="YOUR_RASA_PRO_DEVELOPER_LICENSE"
  - docker run --rm \
     -v "$PWD:/app" \
      -e RASA_LICENSE="$RASA_LICENSE" \
     europe-west3-docker.pkg.dev/rasa-releases/rasa-pro/rasa-pro:3.14.1 \
     train
- A model tar.gz will be created in models/

3. Run locally

- From iom-sales-agent:
  - docker compose up
- This starts:
  - assistant on port 5005
  - action server on port 5055
  - secrets mounted at /run/secrets/service_account.json (container)

4. Try it (REST)

- Send a message to the REST webhook:
  - curl -s http://localhost:5005/webhooks/rest/webhook \
     -H "Content-Type: application/json" \
     -d '{
    "sender": "test-user-1",
    "message": "We are a 60-person fintech, $30k/quarter budget, need an AI assistant for support; timeline 2 months; EU timezone; email ceo@example.com"
    }' | jq
- You should see a summary with a meeting link.
- If the Sheets API fails, a local fallback log is written to leads_log.json (this file is gitignored).

Local development without Docker (optional)

- If you want to run Rasa tooling locally or iterate on actions code:
  - cd iom-sales-agent
  - Choose one:
    - uv-based setup:
      - bash scripts/setup_local_env_uv.sh
      - source .venv/bin/activate
      - export RASA_LICENSE=YOUR_RASA_PRO_DEVELOPER_LICENSE
      - uv pip install rasa-pro
      - uv pip install -r requirements.txt
    - system Python venv:
      - bash scripts/setup_local_env.sh
      - source .venv/bin/activate
      - python -m pip install -r requirements.txt
  - Optional envs:
    - export SPREADSHEET_ID="YOUR_SHEET_ID"
    - export SHEET_TAB="Leads"
    - export GOOGLE_APPLICATION_CREDENTIALS="iom-sales-agent/secrets/service_account.json"
  - Useful commands:
    - rasa inspect
    - rasa run --enable-api --port 5005
    - rasa run actions

Configuration

- .env (copy from .env.example and fill in your values)
  - GEMINI_API_KEY=YOUR_KEY
  - RASA_LICENSE=YOUR_LICENSE
  - SPREADSHEET_ID=YOUR_SHEET_ID
  - SHEET_TAB=Leads
  - GOOGLE_APPLICATION_CREDENTIALS=/app/secrets/service_account.json
  - DEBUG_SHEETS=false
- endpoints.yml
  - action_endpoint points to http://action_server:5055/webhook for docker-compose
  - Model groups include gemini for command generation
- data/resources.yml
  - Company policy, personas and scheduling links, rates, thresholds, routing keywords

Deployment (GCP Cloud Run)

- See DEPLOY-GCP.md for a detailed guide and an end-to-end deploy script:
  - scripts/deploy_cloud_run.sh
- The script:
  - Ensures required APIs, trains a model, builds and pushes images
  - Creates/ensures Secret Manager entries
  - Deploys actions and assistant services, wiring ACTIONS_URL to the assistant
- Provide environment variables:
  - PROJECT_ID, REGION (optional), REPO (optional)
  - RASA_LICENSE_VALUE, GEMINI_API_KEY_VALUE
  - SERVICE_ACCOUNT_JSON (path to your local JSON file)
  - SPREADSHEET_ID, SHEET_TAB

Troubleshooting

- Sheets append fails:
  - Ensure the Sheet is shared with the service account (Editor)
  - Verify SPREADSHEET_ID and SHEET_TAB
  - Check action server logs: docker compose logs -f action_server
  - Fallback log: leads_log.json (gitignored)
- Port conflicts:
  - Free ports 5005/5055 or change bindings in docker-compose.yml
- LLM issues:
  - Ensure GEMINI_API_KEY is valid in .env
  - Check endpoints.yml model_groups

Security

- Do not commit secrets or licenses.
- secrets/ and .env are gitignored.
- Use .env.example as the template and Secret Manager in production.

Testing

- cd iom-sales-agent
- With a Python env activated:
  - python -m pip install -r requirements.txt
  - pytest -q tests

Notes

- The knowledge base action reads markdown files from docs/ if present.
- To provide KB entries, add docs/\*.md files (the filename without extension becomes the key).
