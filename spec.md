# Zurn Elkay Smart Service — Technical Specification

## Overview
A FastAPI service that exposes a single endpoint (`POST /service-agent`). A plain-text service request is processed by 7 sequential AI agents built on the Microsoft Agent Framework and Azure OpenAI (gpt-4.1-mini). The result is a structured plain-text summary suitable for display in Power Apps.

---

## HTTP API

### `GET /`
Health check. Returns `{"status": "ok"}`.

### `POST /service-agent`
**Request:**
```json
{ "message": "Flush valve ZER6200-2021-88934 continuously running since this morning, installed August 2021" }
```
**Response:** Plain text, 120-second timeout.
```
CASE ID: CASE-EC426AC4
STATUS: READY_FOR_DISPATCH
PRIORITY: high
CUSTOMER: Kevin Thompson
LOCATION: Westfield Shopping Mall Food Court Building B Floor 2
================
SUMMARY
================
Kevin Thompson (Westfield Mall) reported flush valve ZER6200-2021-88934 running
continuously since this morning, installed August 2021. 90% diaphragm failure —
replace ZE-DIAPH-6200 ($32.00, warranty covered); inspect ZE-STOP-100 ($15.00)
control stop as secondary. Total $47.00 auto-approved — Case CASE-EC426AC4 ready
for dispatch.
================
WARRANTY: Primary ZE-DIAPH-6200 ($32.00) covered under 3-year warranty.
PARTS: Primary: ZE-DIAPH-6200 Diaphragm Repair Kit ($32.00, in stock). Secondary: ZE-STOP-100 Control Stop Repair Kit ($15.00, in stock).
APPROVAL: Auto-approved by system — total part cost $47.00 is under $150 threshold.
================
NEXT STEPS
================
1. Turn off control stop
2. Remove and inspect diaphragm ZE-DIAPH-6200
3. Clean bypass orifice or replace diaphragm ($32.00)
4. Check ZE-STOP-100 control stop ($15.00)
5. Restore supply and verify flush cycle completes
```

---

## Agent Pipeline

All agents are stateless. Each agent receives enriched data from all prior agents. The orchestrator retries each agent up to 3 times with exponential backoff on rate-limit errors.

```
[01 Intake] → [02 Knowledge] → [04 Parts] → [03 Warranty] → [05 Service Action] → [06 Approval] → [07 Communication]
```

### Agent 01 — Intake
**Input:** raw user message  
**Tool:** `classify_service_request()`  
**Output:** structured classification

| Field | Values |
|---|---|
| product_category | `bottle_filling_station` \| `drinking_fountain` \| `flush_valve` \| `sensor_faucet` \| `sensor` \| `other` |
| priority | `critical` \| `high` \| `medium` \| `low` |
| issue_type | `troubleshooting` \| `warranty_claim` \| `part_replacement` \| `service_visit` \| `escalation` \| `general_inquiry` |
| symptoms | comma-separated: `continuous_running`, `red_filter_light`, `led_blinking_2x`, etc. |
| next_agents | routing list — always includes `service_action_agent`, `communication_agent` |

**Priority rules (strict):**
- `critical` — building-wide, flooding, safety risk, multiple units simultaneously. A single unit failure is NEVER critical.
- `high` — one unit fully non-functional
- `medium` — partial loss, intermittent, noise, temperature
- `low` — cosmetic, counter reset, general questions

---

### Agent 02 — Knowledge
**Input:** intake result  
**Tool:** `search_product_knowledge()` → calls `local_data_helper.get_search_context()`  
**Output:** diagnosis + troubleshooting steps + primary/secondary part numbers and prices

**Critical rules:**
- Series matching: ZER6200 serial → 6200-series parts only; ZER6000 → 6000-series only.
- LED blink codes are definitive (95% confidence) and override general troubleshooting.
- Battery elimination: if intake summary says batteries already replaced → do not recommend batteries.
- Secondary parts are always required when data provides one for the symptom.
- `is_consumable` = true ONLY for: filter cartridges, strainer screens, batteries.

---

### Agent 04 — Parts
**Input:** intake result + knowledge result  
**Tool:** `recommend_part()` → calls `local_data_helper.search_azure_index()`  
**Output:** part availability, pricing, install info, secondary part

---

### Agent 03 — Warranty
**Input:** intake + knowledge results  
**Tool:** `validate_warranty()` → calls `local_data_helper.get_search_context()`  
**Output:** warranty status for primary AND secondary parts independently

| Status | Meaning |
|---|---|
| `eligible` | Part covered, within warranty period |
| `not_eligible` | Expired, consumable, or excluded |
| `needs_review` | Purchase date unknown — manual review |

---

### Agent 05 — Service Action
**Input:** all prior results  
**Tool:** `create_service_case()`  
**Output:** full case record

**Saves to:** Azure SQL (`ServiceCases` table) → fallback to `data/service_cases.json`

**Case status logic:**
| Condition | Status |
|---|---|
| priority = critical | `escalated` |
| approval_required = true | `pending_approval` |
| parts in stock, approved | `ready_for_dispatch` |
| no parts needed | `info_only` |

**Approval flag:** `approval_required = true` if `total_cost >= $50`.

---

### Agent 06 — Approval
**Input:** case record  
**Tool:** `determine_approval_status()`  
**Output:** approval decision

| Total Cost | Decision |
|---|---|
| < $150 | `auto_approved` → `send_rep_notification` |
| ≥ $150 | `pending_manager_approval` → `send_manager_approval_request` |
| ≥ $500 | `pending_manager_approval` (director) |

---

### Agent 07 — Communication
**Input:** all prior results  
**Tool:** `send_case_summary()`  
**Output:** structured text fields consumed by `main.py` formatter

**Summary format (3 sentences, max 80 words):**
1. Customer / location / product / install date (max 20 words)
2. Diagnosis + parts + prices (max 30 words)
3. Total cost + approval status + case ID (max 20 words)

---

## Local Data Files

All knowledge previously sourced from Azure AI Search RAG is now served from local JSON files. The `local_data_helper.py` module provides the same `get_search_context()` / `search_azure_index()` interface.

### `data/parts_catalog.json`
```json
{
  "parts": [
    {
      "part_number": "ZE-DIAPH-6200",
      "part_name": "Diaphragm Repair Kit (ZER6200 Series)",
      "product_category": "flush_valve",
      "series": "6200",
      "symptoms": ["continuous_running"],
      "unit_price_usd": 32.00,
      "in_stock": true,
      "lead_time_days": 1,
      "is_consumable": false
    }
  ]
}
```

### `data/warranty_rules.json`
```json
{
  "approval_thresholds": { "service_action_usd": 50, "communication_usd": 150, "director_approval_usd": 500 },
  "warranty_rules": [
    {
      "product_category": "flush_valve",
      "warranty_period_years": 3,
      "parts_covered": true,
      "consumables_excluded": true,
      "covered_components": ["diaphragm kit", "solenoid operator"],
      "excluded_components": ["strainer screens", "batteries"]
    }
  ]
}
```

### `data/troubleshooting.json`
```json
{
  "led_blink_codes": {
    "led_blinking_2x": {
      "diagnosis": "Solenoid error",
      "confidence_pct": "95%",
      "action": "Replace ZE-SOL-6200 or ZE-SOL-6000"
    }
  },
  "symptom_guides": [
    {
      "symptom_title": "Flush Valve Continuous Running",
      "product_category": "flush_valve",
      "symptoms": ["continuous_running"],
      "troubleshooting_steps": ["..."],
      "primary_part": { "part_number_6200": "ZE-DIAPH-6200", "price_6200": 32.00 },
      "secondary_part": { "part_number": "ZE-STOP-100", "price": 15.00 }
    }
  ]
}
```

### `data/service_cases.json`
Append-only log of case records. Written by Agent 05 when Azure SQL is unavailable. Schema matches the `ServiceCases` table.

---

## Parts Reference

| Part Number | Name | Category | Series | Price | Consumable |
|---|---|---|---|---|---|
| ZE-DIAPH-6200 | Diaphragm Repair Kit | flush_valve | 6200 | $32.00 | No |
| ZE-DIAPH-6000 | Diaphragm Repair Kit | flush_valve | 6000 | $28.00 | No |
| ZE-SOL-6200 | Solenoid Operator Kit | flush_valve | 6200 | $52.00 | No |
| ZE-SOL-6000 | Solenoid Operator Kit | flush_valve | 6000 | $48.00 | No |
| ZE-STOP-100 | Control Stop Repair Kit | flush_valve | universal | $15.00 | No |
| ZE-CTRL-6000 | Sensor Control Module | flush_valve | 6000 | $75.00 | No |
| ZE-CTRL-6200 | Sensor Control Module | flush_valve | 6200 | $80.00 | No |
| 51300C | WaterSentry Plus Filter (3K gal) | bottle_filling_station | universal | $45.00 | **Yes** |
| 51600C | WaterSentry VII Filter (6K gal) | bottle_filling_station | universal | $65.00 | **Yes** |
| ZE-STR-100 | Inlet Strainer Screen (5-pack) | bottle_filling_station | universal | $8.00 | **Yes** |
| 98536C | PCB Control Board | bottle_filling_station | universal | $120.00 | No |
| ZE-GRM-100 | Compressor Isolation Grommet Set | drinking_fountain | universal | $12.00 | No |
| ZE-FAN-200 | Condenser Fan Motor Assembly | drinking_fountain | universal | $42.00 | No |
| ZE-CART-2100 | Push-button Valve Cartridge | drinking_fountain | universal | $35.00 | No |
| ZE-THR-100 | Thermostat | drinking_fountain | universal | $38.00 | No |
| ZE-RCV-100 | Refrigerant Control Valve | drinking_fountain | universal | $85.00 | No |
| ZE-SEN-BATT-AA | Lithium AA Battery Pack (4 pcs) | sensor_faucet | universal | $12.00 | **Yes** |
| ZE-AQ-SOL-100 | AquaSense Faucet Solenoid | sensor_faucet | universal | $65.00 | No |
| ZE-SEN-100 | Sensor Module | sensor_faucet | universal | $55.00 | No |

---

## Deployment

### Container (Docker)
```
docker build -t zurnelkay-service .
docker run -p 8000:8000 \
  -e AZURE_FOUNDRY_ENDPOINT=... \
  -e AZURE_OPENAI_DEPLOYMENT=gpt-4.1-mini \
  zurnelkay-service
```

### Azure Container Apps (production)
1. Create Container App with **System-Assigned Managed Identity**.
2. Assign RBAC: "Cognitive Services OpenAI User" on Azure OpenAI resource.
3. Set environment variables (non-secret endpoints only — no API keys).
4. DefaultAzureCredential auto-selects Managed Identity in production.

### Local dev
```
az login
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```
