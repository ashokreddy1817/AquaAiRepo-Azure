# Zurn Elkay Smart Service — Agent Framework

## What this project does
A 7-agent AI workflow that processes Zurn Elkay field service requests. A technician submits a plain-text message describing a product fault; the system classifies it, diagnoses the issue, checks warranty, recommends parts, creates a case record, determines approval, and returns a structured summary — all in one HTTP call.

## How to run locally
```
cd agents
# ensure you have run: az login (or set AZURE_CLIENT_ID env vars for managed identity)
cd ..
uvicorn main:app --reload --port 8000
```
Test: `POST http://localhost:8000/service-agent` with JSON body `{"message": "Flush valve ZER6200-2021-88934 continuously running since this morning, installed August 2021"}`.

## Project layout
```
main.py                   — FastAPI app, single POST /service-agent endpoint
orchestrator.py           — Runs agents 01→02→04→03→05→06→07 in order
agents/
  client.py               — Azure OpenAI client (DefaultAzureCredential)
  local_data_helper.py    — LOCAL DATA SOURCE: reads data/ JSON files (replaces Azure AI Search)
  search_helper.py        — LEGACY: Azure AI Search client (kept but not used by agents)
  agent_01_intake.py      — Classifies request, extracts fields, routes to agents
  agent_02_knowledge.py   — Troubleshooting + parts lookup from local data
  agent_03_warranty.py    — Warranty eligibility from local data
  agent_04_parts.py       — Parts catalog lookup from local data
  agent_05_service_action.py — Creates case record → Azure SQL → fallback to data/service_cases.json
  agent_06_07_approval_communication.py — Approval decision + final summary
data/
  parts_catalog.json      — All Zurn Elkay parts: numbers, prices, availability, install info
  warranty_rules.json     — Warranty periods, consumable exclusions, approval thresholds
  troubleshooting.json    — LED blink codes, symptom guides, step-by-step repair procedures
  service_cases.json      — Persisted case records (SQL fallback)
```

## Data source: local files (not RAG)
Agents 02, 03, 04 previously called Azure AI Search. They now call `local_data_helper.py`, which reads the three JSON files in `data/`. The interface is identical — `get_search_context()` and `search_azure_index()` — so the agent prompts and logic are unchanged.

To update product knowledge, edit the files in `data/`:
- **Add a part** → `data/parts_catalog.json` under `"parts"`
- **Change a price** → update `unit_price_usd` in `parts_catalog.json`
- **Add a troubleshooting guide** → `data/troubleshooting.json` under `"symptom_guides"`
- **Update warranty period** → `data/warranty_rules.json`

## Key business rules (do not change without team sign-off)
- **Series matching** — ZER6200 serial → ZE-DIAPH-6200 ($32) / ZE-SOL-6200 ($52). ZER6000 → ZE-DIAPH-6000 ($28) / ZE-SOL-6000 ($48). Wrong series = wrong part shipped.
- **LED blink codes** — 1 blink = battery (95%), 2 blinks = solenoid (95%), 3 blinks = sensor calibration (90%). These override general troubleshooting.
- **Battery elimination rule** — if customer says batteries already replaced, never recommend batteries again in that case.
- **Consumables are never under warranty** — filter cartridges (51300C, 51600C), strainer screens (ZE-STR-100), batteries (ZE-SEN-BATT-AA).
- **Approval thresholds** — Service Action agent: $50 (flags `approval_required`). Communication agent: $150 (determines `send_manager_approval_request` vs `send_rep_notification`).

## Authentication
- **Local dev**: `az login` — DefaultAzureCredential picks up Azure CLI token.
- **Production**: System-assigned Managed Identity on Azure Container App. No secrets needed.
- **Required RBAC**: "Cognitive Services OpenAI User" on Azure OpenAI, "Search Index Data Reader" on Azure AI Search (if re-enabling RAG).

## Environment variables (in agents/.env)
```
AZURE_FOUNDRY_ENDPOINT=https://foundary-tap.services.ai.azure.com/api/projects/Project-Aura-Dev
AZURE_OPENAI_DEPLOYMENT=gpt-4.1-mini
AZURE_SEARCH_ENDPOINT=https://searchingforaiagents.search.windows.net   # unused when local data active
AZURE_SQL_SERVER=server-for-storage.database.windows.net
AZURE_SQL_DATABASE=Cases-from-agents
```

## Team
- **Ashok** — MAF backend (this repo)
- **Vikram** — Power Apps frontend
- **Sathvika** — Power Automate flows
- **Santosh** — Knowledge base / data files
- **Shailendar** — Demo and testing
