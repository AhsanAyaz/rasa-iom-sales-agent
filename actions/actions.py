from __future__ import annotations

from typing import Any, Dict, List, Text, Optional, Tuple
import os
import json
import re
from datetime import datetime

from rasa_sdk import Action, Tracker
from rasa_sdk.events import SlotSet
from rasa_sdk.executor import CollectingDispatcher

# Optional deps (provided via requirements.txt and installed in docker-compose command)
try:
    import yaml  # type: ignore
except Exception:  # pragma: no cover
    yaml = None  # type: ignore

# Google Sheets
try:
    from google.oauth2.service_account import Credentials  # type: ignore
    from googleapiclient.discovery import build  # type: ignore
except Exception:  # pragma: no cover
    Credentials = None  # type: ignore
    build = None  # type: ignore


# =========================
# Resource loading
# =========================

_RESOURCES_CACHE: Optional[Dict[str, Any]] = None


def _load_yaml_resources() -> Dict[str, Any]:
    """
    Load resources from data/resources.yml for IOMechs sales assistant:
    Expected keys:
      - iomechs: { company_name, description, timezone, working_hours, policy: { disallowed_industries: [...] } }
      - personas: [ { id, name, title, specialties, scheduling_link } ]
      - rates: { currency, architect_per_hour, senior_developer_per_hour, developer_per_hour, pm_ba_per_hour, notes }
      - thresholds: { company_size: { qualified_min, nurture_min }, budget: {...}, timeline_months: {...} }
      - scheduling_links: { ahsan, yawar, siraj }
      - routing_keywords: { ahsan: [...], siraj: [...], yawar: [...] }
    """
    global _RESOURCES_CACHE
    if _RESOURCES_CACHE is not None:
        return _RESOURCES_CACHE

    base_dir = os.path.dirname(os.path.dirname(__file__))  # .../iom-sales-agent/actions -> .../iom-sales-agent
    data_dir = os.path.join(base_dir, "data")
    yaml_path = os.path.join(data_dir, "resources.yml")

    data: Dict[str, Any] = {}
    if os.path.exists(yaml_path) and yaml:
        with open(yaml_path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    else:
        data = {}

    _RESOURCES_CACHE = data
    return data


# =========================
# Parsing helpers
# =========================

def _normalize(s: Optional[str]) -> str:
    return (s or "").strip().lower()


def _extract_int(s: Optional[str]) -> Optional[int]:
    if not s:
        return None
    m = re.search(r"(\d{1,6})", s.replace(",", ""))
    if not m:
        # try "5k" style
        mk = re.search(r"(\d+(?:\.\d+)?)\s*k\b", s, re.I)
        if mk:
            try:
                val = float(mk.group(1))
                return int(val * 1000)
            except Exception:
                return None
        return None
    try:
        return int(m.group(1))
    except Exception:
        return None


def _parse_company_size(size_text: Optional[str]) -> Optional[int]:
    return _extract_int(size_text)


def _parse_budget(budget_text: Optional[str]) -> Dict[str, Any]:
    """
    Parse budget into approximate numeric values in USD per month and per quarter if possible.
    Supports formats:
      - "$30k", "30k", "30000", "$5k/mo", "$20k per quarter", etc.
    """
    res = {
        "raw": budget_text or "",
        "monthly_usd": None,
        "quarterly_usd": None,
        "currency": "USD",
    }
    if not budget_text:
        return res

    text = budget_text.replace(",", "").lower()
    # Amount detection
    amt: Optional[float] = None
    m = re.search(r"(\d+(?:\.\d+)?)\s*k", text)
    if m:
        amt = float(m.group(1)) * 1000.0
    else:
        m2 = re.search(r"\$?\s*(\d{2,7})(?:\.\d+)?", text)
        if m2:
            amt = float(m2.group(1))

    period = "unspecified"
    if any(tok in text for tok in ["/mo", "per month", "monthly", "/ month", " a month"]):
        period = "monthly"
    elif any(tok in text for tok in ["per quarter", "quarterly", "/quarter"]):
        period = "quarterly"
    elif any(tok in text for tok in ["per year", "yearly", "annual", "/yr", "/year"]):
        period = "yearly"

    if amt is not None:
        if period == "monthly":
            res["monthly_usd"] = int(amt)
            res["quarterly_usd"] = int(amt * 3)
        elif period == "quarterly":
            res["quarterly_usd"] = int(amt)
            res["monthly_usd"] = int(amt / 3)
        elif period == "yearly":
            # rough conversion
            res["monthly_usd"] = int(amt / 12)
            res["quarterly_usd"] = int(amt / 4)
        else:
            # not specified: treat as total, assume monthly if seems small, else quarterly
            if amt <= 10000:
                res["monthly_usd"] = int(amt)
                res["quarterly_usd"] = int(amt * 3)
            else:
                res["quarterly_usd"] = int(amt)
                res["monthly_usd"] = int(amt / 3)

    return res


def _parse_timeline_months(timeline_text: Optional[str]) -> Optional[int]:
    if not timeline_text:
        return None
    t = timeline_text.lower()
    # detect weeks
    mw = re.search(r"(\d+(?:\.\d+)?)\s*week", t)
    if mw:
        try:
            w = float(mw.group(1))
            return max(1, int(round(w / 4.0)))
        except Exception:
            pass
    # detect months
    mm = re.search(r"(\d+(?:\.\d+)?)\s*month", t)
    if mm:
        try:
            m = float(mm.group(1))
            return max(1, int(round(m)))
        except Exception:
            pass
    # detect ranges like "3-4 months"
    mm2 = re.search(r"(\d{1,2})\s*-\s*(\d{1,2})\s*month", t)
    if mm2:
        try:
            a = int(mm2.group(1))
            b = int(mm2.group(2))
            return max(1, int(round((a + b) / 2)))
        except Exception:
            pass
    # fallback: any number implies months
    n = _extract_int(timeline_text)
    if n:
        return n
    return None


def _sanitize_phone(phone_text: Optional[str]) -> str:
    """
    Accept common phone formats or explicit decline.
    - If user declines (e.g., 'no', 'skip', 'dont want', 'go ahead'), return empty.
    - Else extract a phone-like pattern consisting of +/digits with separators and >= 7 digits.
    """
    if not phone_text:
        return ""
    t = str(phone_text).strip().lower()
    # explicit declines
    decline_markers = ["no", "skip", "dont want", "don't want", "go ahead", "no phone", "not now", "later"]
    if any(d in t for d in decline_markers):
        return ""
    # Keep plus and digits/separators
    m = re.findall(r"[+]?[\d\-\s().]{7,}", str(phone_text))
    if not m:
        return ""
    # pick the longest candidate and compress whitespace
    cand = max(m, key=len).strip()
    digits = re.findall(r"\d", cand)
    if len(digits) < 7:
        return ""
    return re.sub(r"\s+", " ", cand)


# =========================
# Business rules
# =========================

def _compliance_check(industry: Optional[str], disallowed: List[str]) -> Tuple[bool, Optional[str]]:
    if not industry:
        return (False, None)
    low = industry.lower()
    for term in disallowed:
        if term.lower() in low:
            return (True, term)
    return (False, None)


def _select_persona(preferred_stack: Optional[str], use_case: Optional[str], routing_keywords: Dict[str, List[str]]) -> str:
    text = f"{preferred_stack or ''} {use_case or ''}".lower()
    # match by presence of any keyword
    for persona_id, keywords in routing_keywords.items():
        for k in keywords:
            if k.lower() in text:
                return persona_id
    # fallback: default to ahsan for web/AI, else yawar
    if any(k in text for k in ["angular", "frontend", "ai", "web"]):
        return "ahsan"
    return "yawar"


def _score_lead(
    size: Optional[int],
    budget: Dict[str, Any],
    months: Optional[int],
    thresholds: Dict[str, Any],
    disallowed: bool,
) -> str:
    if disallowed:
        return "disqualified"

    size_ok = (size or 0) >= int(thresholds.get("company_size", {}).get("qualified_min", 10))
    size_nurture = (size or 0) >= int(thresholds.get("company_size", {}).get("nurture_min", 5))

    monthly_min = int(thresholds.get("budget", {}).get("qualified_monthly_min", 5000))
    quarterly_min = int(thresholds.get("budget", {}).get("qualified_quarterly_min", 20000))
    monthly_ok = isinstance(budget.get("monthly_usd"), int) and budget["monthly_usd"] >= monthly_min
    quarterly_ok = isinstance(budget.get("quarterly_usd"), int) and budget["quarterly_usd"] >= quarterly_min
    budget_ok = bool(monthly_ok or quarterly_ok)

    q_max = int(thresholds.get("timeline_months", {}).get("qualified_max", 3))
    n_max = int(thresholds.get("timeline_months", {}).get("nurture_max", 6))
    timeline_ok = (months is not None) and (months <= q_max)
    timeline_nurture = (months is not None) and (months <= n_max)

    if size_ok and budget_ok and timeline_ok:
        return "qualified"
    if size_nurture or timeline_nurture or budget_ok:
        return "nurture"
    return "disqualified"


def _compose_cta(
    company_name: Optional[str],
    website: Optional[str],
    use_case: Optional[str],
    region: Optional[str],
    persona_id: str,
    meeting_link: str,
    lead_status: str,
    rates: Dict[str, Any],
    timezone: str,
    working_hours: str,
) -> str:
    lines: List[str] = []
    lines.append(f"Summary →")
    if company_name:
        lines.append(f"- Company: {company_name}{f' ({website})' if website else ''}")
    if use_case:
        lines.append(f"- Use case: {use_case}")
    if region:
        lines.append(f"- Region/Timezone: {region} (IOMechs operates in {timezone}, {working_hours})")
    lines.append(f"- Suggested expert: {persona_id.title()}")

    # Typical rates
    lines.append("Typical rates (USD, negotiable):")
    lines.append(f"- Architect: ${rates.get('architect_per_hour', 'N/A')}/h")
    lines.append(f"- Senior Developer: ${rates.get('senior_developer_per_hour', 'N/A')}/h")
    lines.append(f"- Developer: ${rates.get('developer_per_hour', 'N/A')}/h")
    lines.append(f"- PM/BA: ${rates.get('pm_ba_per_hour', 'N/A')}/h")

    # Status and next step
    if lead_status == "qualified":
        lines.append("")
        lines.append("Next step: Book a discovery call →")
        lines.append(f"- Meeting link: {meeting_link}")
        lines.append("We’ll send a calendar invite and a brief agenda.")
    elif lead_status == "nurture":
        lines.append("")
        lines.append("Recommendation: We can still meet to explore fit.")
        lines.append(f"- Meeting link: {meeting_link}")
    else:
        lines.append("")
        lines.append("Based on the provided details, this may not be an ideal fit right now. If you want, we can still schedule a brief intro to discuss options.")
        lines.append(f"- Meeting link: {meeting_link}")

    return "\n".join(lines)


# =========================
# Google Sheets (CUSTOM BACKEND as CRM)
# =========================

def _ensure_google_libs() -> Tuple[bool, Optional[str]]:
    """
    Ensure google-api-python-client and friends are importable in the current interpreter.
    If missing at runtime:
      - If pip is available, attempt a one-time install.
      - If pip is NOT available, return an instructive error instead of failing noisily.
    """
    import sys
    import subprocess
    import importlib
    import importlib.util

    # Already installed?
    try:
        import googleapiclient.discovery  # type: ignore
        from google.oauth2.service_account import Credentials as _Creds  # type: ignore
        return True, None
    except Exception:
        pass

    # Try to ensure pip exists (best-effort)
    pip_available = importlib.util.find_spec("pip") is not None
    if not pip_available:
        try:
            import ensurepip  # type: ignore
            print("[Sheets] pip missing; bootstrapping with ensurepip...", flush=True)
            subprocess.check_call([sys.executable, "-m", "ensurepip", "--upgrade"])
            pip_available = importlib.util.find_spec("pip") is not None
        except Exception:
            pip_available = False

    if not pip_available:
        # Provide a clean instruction for local runs without pip in venv
        return False, "pip not available in this interpreter. Run: `python -m ensurepip --upgrade && python -m pip install -r iom-sales-agent/requirements.txt`"

    # Attempt runtime install via pip (safe in containers; optional locally)
    try:
        print("[Sheets] google libs missing; attempting pip install...", flush=True)
        subprocess.check_call([
            sys.executable, "-m", "pip", "install",
            "google-api-python-client>=2.120.0",
            "google-auth-httplib2>=0.2.0",
            "google-auth-oauthlib>=1.2.0"
        ])
        importlib.invalidate_caches()
        import googleapiclient.discovery  # type: ignore
        from google.oauth2.service_account import Credentials as _Creds  # type: ignore
        print("[Sheets] google libs installed at runtime", flush=True)
        return True, None
    except Exception as e2:
        return False, f"{e2}. You can alternatively run: `python -m pip install -r iom-sales-agent/requirements.txt`"

# Shared header schema for A:U
HEADERS = [
    "timestamp_utc",
    "company_name",
    "website",
    "industry",
    "company_size",
    "budget_raw",
    "budget_monthly_usd",
    "budget_quarterly_usd",
    "timeline_raw",
    "timeline_months",
    "use_case",
    "preferred_stack",
    "region",
    "contact_name",
    "email",
    "phone",
    "disallowed_industry",
    "disallowed_term",
    "lead_status",
    "persona_id",
    "meeting_link",
]


def _ensure_tab_and_headers(service, spreadsheet_id: str, sheet_tab: str) -> None:
    """
    Ensure the target sheet/tab exists, headers are present at A1:U1 in the expected order,
    and the top row is frozen. Idempotent and safe to call on every append.
    """
    meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id).execute()
    sheets = meta.get("sheets", []) or []
    sheet_id: Optional[int] = None
    for sh in sheets:
        props = sh.get("properties", {}) or {}
        if props.get("title") == sheet_tab:
            try:
                sid_val = props.get("sheetId")
                sheet_id = int(sid_val) if sid_val is not None else None
            except Exception:
                sheet_id = None
            break

    if sheet_id is None:
        body = {
            "requests": [
                {
                    "addSheet": {
                        "properties": {
                            "title": sheet_tab,
                            "gridProperties": {"rowCount": 1000, "columnCount": 30},
                        }
                    }
                }
            ]
        }
        resp = service.spreadsheets().batchUpdate(spreadsheetId=spreadsheet_id, body=body).execute()
        sheet_id_val = resp.get("replies", [{}])[0].get("addSheet", {}).get("properties", {}).get("sheetId")
        try:
            sheet_id = int(sheet_id_val) if sheet_id_val is not None else None
        except Exception:
            sheet_id = None

    # Ensure headers A1:U1
    rng = f"{sheet_tab}!A1:U1"
    vals = service.spreadsheets().values().get(spreadsheetId=spreadsheet_id, range=rng).execute().get("values", [])
    need_write = True
    if vals and len(vals[0]) == len(HEADERS):
        existing = [str(c).strip() for c in vals[0]]
        if existing == HEADERS:
            need_write = False
    if need_write:
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=rng,
            valueInputOption="RAW",
            body={"values": [HEADERS]},
        ).execute()

    # Freeze top row
    if sheet_id is not None:
        try:
            body = {
                "requests": [
                    {
                        "updateSheetProperties": {
                            "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                            "fields": "gridProperties.frozenRowCount",
                        }
                    }
                ]
            }
            service.spreadsheets().batchUpdate(spreadsheetId=spreadsheet_id, body=body).execute()
        except Exception:
            # Non-fatal; proceed with appending
            pass


def _append_to_sheet(row: List[Any]) -> Tuple[bool, Optional[str]]:
    """
    Append a single row to the configured Google Sheet.
    Env vars:
      - SPREADSHEET_ID
      - SHEET_TAB (e.g., 'Leads')
      - GOOGLE_APPLICATION_CREDENTIALS (path to service account JSON)
    """
    spreadsheet_id = os.getenv("SPREADSHEET_ID", "").strip()
    sheet_tab = os.getenv("SHEET_TAB", "Leads").strip()
    creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()

    if not spreadsheet_id or not creds_path:
        return (False, "Missing SPREADSHEET_ID or GOOGLE_APPLICATION_CREDENTIALS")

    # Ensure google client libraries are available in THIS interpreter
    ok_libs, err_libs = _ensure_google_libs()
    if not ok_libs:
        print(f"[Sheets] google libs ensure failed: {err_libs}", flush=True)
        return (False, f"Google API libraries not installed: {err_libs}")
    from google.oauth2.service_account import Credentials as _Creds  # type: ignore
    from googleapiclient.discovery import build as _build  # type: ignore

    try:
        # Resolve credentials path for container and local runs.
        # Priority: env -> /app/secrets -> /run/secrets -> repo ./secrets -> CWD ./secrets
        if not os.path.exists(creds_path):
            base_dir = os.path.dirname(os.path.dirname(__file__))
            candidates = [
                creds_path,
                "/app/secrets/service_account.json",
                "secrets/service_account.json",
                os.path.join(base_dir, "secrets", "service_account.json"),
                os.path.join(os.getcwd(), "secrets", "service_account.json"),
            ]
            chosen = None
            for p in candidates:
                try:
                    if p and os.path.exists(p):
                        chosen = p
                        break
                except Exception:
                    continue
            if chosen and chosen != creds_path:
                print(f"[Sheets] creds path resolved -> {chosen}", flush=True)
                creds_path = chosen
            else:
                print(f"[Sheets] creds file not found at {creds_path}; will attempt with provided path", flush=True)

        print(f"[Sheets] Attempt append sid={spreadsheet_id} tab={sheet_tab} creds={creds_path}", flush=True)
        scopes = ["https://www.googleapis.com/auth/spreadsheets", "https://www.googleapis.com/auth/drive"]
        creds = _Creds.from_service_account_file(creds_path, scopes=scopes)  # type: ignore
        service = _build("sheets", "v4", credentials=creds, cache_discovery=False)  # type: ignore

        # Ensure tab and headers exist before appending
        _ensure_tab_and_headers(service, spreadsheet_id, sheet_tab)

        body = {"values": [row]}
        # Anchor appends to header range so rows align strictly under A1:U1
        range_name = f"{sheet_tab}!A1:U1"
        resp = service.spreadsheets().values().append(
            spreadsheetId=spreadsheet_id,
            range=range_name,
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body=body,
        ).execute()
        print(f"[Sheets] Append OK: {resp}", flush=True)
        return (True, None)
    except Exception as e:
        print(f"[Sheets] Append failed with exception: {e}", flush=True)
        # Include the creds path in the error string so the caller can display it if DEBUG_SHEETS=true
        return (False, f"{e} (creds_path={creds_path})")


# =========================
# Knowledge Base Action
# =========================

def _load_knowledge_base() -> Dict[str, str]:
    """
    Load knowledge base from docs/*.md files.
    The name of the file (without extension) is the key.
    """
    base_dir = os.path.dirname(os.path.dirname(__file__))
    docs_dir = os.path.join(base_dir, "docs")
    kb: Dict[str, str] = {}
    if os.path.exists(docs_dir):
        for filename in os.listdir(docs_dir):
            if filename.endswith(".md"):
                key = filename[:-3]
                with open(os.path.join(docs_dir, filename), "r", encoding="utf-8") as f:
                    kb[key] = f.read()
    return kb





class ActionKnowledgeBase(Action):
    def name(self) -> Text:
        return "action_knowledge_base"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        kb = _load_knowledge_base()
        query = tracker.latest_message.get("text", "").lower()

        for key, content in kb.items():
            if key in query:
                dispatcher.utter_message(text=content)
                return []

        dispatcher.utter_message(text="I'm sorry, I couldn't find any information about that.")
        return []


# =========================
# Orchestrator Action
# =========================

class ActionSalesOrchestrator(Action):
    def name(self) -> Text:
        return "action_sales_orchestrator"

    def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        data = _load_yaml_resources()

        iomechs = data.get("iomechs", {}) or {}
        personas = data.get("personas", []) or []
        rates = data.get("rates", {}) or {}
        thresholds = data.get("thresholds", {}) or {}
        scheduling_links = data.get("scheduling_links", {}) or {}
        routing_keywords = data.get("routing_keywords", {}) or {}

        timezone = iomechs.get("timezone", "CEST")
        working_hours = iomechs.get("working_hours", "6h per day (~120h per month)")
        disallowed_list = (iomechs.get("policy", {}) or {}).get("disallowed_industries", []) or []

        # Gather user-provided slots
        company_name = tracker.get_slot("company_name")
        website = tracker.get_slot("website")
        industry = tracker.get_slot("industry")
        use_case = tracker.get_slot("use_case")
        preferred_stack = tracker.get_slot("preferred_stack")
        size_text = tracker.get_slot("company_size")
        budget_text = tracker.get_slot("budget")
        timeline_text = tracker.get_slot("timeline")
        region = tracker.get_slot("region")
        contact_name = tracker.get_slot("contact_name")
        email = tracker.get_slot("email")
        raw_phone = tracker.get_slot("phone")
        phone = _sanitize_phone(raw_phone)

        # Compliance
        is_disallowed, disallowed_term = _compliance_check(industry, disallowed_list)

        # Parsing & scoring
        size_val = _parse_company_size(size_text)
        budget_info = _parse_budget(budget_text)
        months_val = _parse_timeline_months(timeline_text)

        lead_status = _score_lead(size_val, budget_info, months_val, thresholds, is_disallowed)

        # Persona + meeting link
        persona_id = _select_persona(preferred_stack, use_case, routing_keywords)
        meeting_link = scheduling_links.get(persona_id, "") or scheduling_links.get("yawar", "") or "https://calendar.google.com"

        # CTA
        cta = _compose_cta(
            company_name=company_name,
            website=website,
            use_case=use_case,
            region=region,
            persona_id=persona_id,
            meeting_link=meeting_link,
            lead_status=lead_status,
            rates=rates,
            timezone=timezone,
            working_hours=working_hours,
        )

        # Append to Google Sheet
        timestamp = datetime.utcnow().isoformat()
        append_row = [
            timestamp,
            company_name or "",
            website or "",
            industry or "",
            str(size_val if size_val is not None else ""),
            budget_info.get("raw", ""),
            str(budget_info.get("monthly_usd") or ""),
            str(budget_info.get("quarterly_usd") or ""),
            timeline_text or "",
            str(months_val if months_val is not None else ""),
            use_case or "",
            preferred_stack or "",
            region or "",
            contact_name or "",
            email or "",
            phone,
            "yes" if is_disallowed else "no",
            disallowed_term or "",
            lead_status,
            persona_id,
            meeting_link,
        ]

        ok, err = _append_to_sheet(append_row)
        if not ok:
            # Fallback to local JSON log
            try:
                base_dir = os.path.dirname(os.path.dirname(__file__))
                log_path = os.path.join(base_dir, "leads_log.json")
                payload = {
                    "timestamp": timestamp,
                    "company_name": company_name,
                    "website": website,
                    "industry": industry,
                    "company_size_val": size_val,
                    "budget": budget_info,
                    "timeline_months": months_val,
                    "use_case": use_case,
                    "preferred_stack": preferred_stack,
                    "region": region,
                    "contact_name": contact_name,
                    "email": email,
                    "phone": phone,
                    "disallowed": is_disallowed,
                    "disallowed_term": disallowed_term,
                    "lead_status": lead_status,
                    "persona_id": persona_id,
                    "meeting_link": meeting_link,
                    "error": err,
                }
                existing: List[Any] = []
                if os.path.exists(log_path):
                    with open(log_path, "r", encoding="utf-8") as f:
                        existing = json.load(f) or []
                existing.append(payload)
                with open(log_path, "w", encoding="utf-8") as f:
                    json.dump(existing, f, ensure_ascii=False, indent=2)
            except Exception:
                pass  # best-effort fallback

            # Add a line to CTA notifying persistence fallback
            print(f"[Sheets] Append fallback, reason: {err}", flush=True)
            if os.getenv("DEBUG_SHEETS") == "true":
                cta += f"\n\n[debug] {err}"
                # Surface the path used to create credentials for easier debugging
                cta += f"\n[debug_path] {os.getenv('GOOGLE_APPLICATION_CREDENTIALS')}"
            cta += "\n\nNote: temporarily logged locally due to Sheets error; our team will follow up."
        else:
            # Success note while DEBUG_SHEETS is enabled
            if os.getenv("DEBUG_SHEETS") == "true":
                cta += "\n\n[debug] Lead appended to Google Sheet successfully."

        # Respond via controlled slots (utter_sales_result will render cta_message)
        return [
            SlotSet("disallowed_industry", is_disallowed),
            SlotSet("lead_status", lead_status),
            SlotSet("suggested_persona", persona_id),
            SlotSet("meeting_link", meeting_link),
            SlotSet("cta_message", cta),
        ]
