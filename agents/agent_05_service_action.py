"""
AGENT 05 - SERVICE ACTION AGENT
Cases saved to Azure SQL using DefaultAzureCredential.
Falls back to local JSON if SQL unavailable.
"""

import json
import os
import struct
import pyodbc
from datetime import datetime, timezone
from typing import Annotated

from agent_framework import Agent, tool
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client

load_dotenv(override=False)

CASES_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "service_cases.json")
APPROVAL_THRESHOLD_USD = 50.00

AZURE_SQL_SERVER   = os.getenv("AZURE_SQL_SERVER", "")
AZURE_SQL_DATABASE = os.getenv("AZURE_SQL_DATABASE", "")


def _get_sql_connection():
    credential = DefaultAzureCredential()
    token = credential.get_token("https://database.windows.net/.default")
    token_bytes = token.token.encode("utf-16-le")
    token_struct = struct.pack(f"<I{len(token_bytes)}s", len(token_bytes), token_bytes)
    conn_string = (
        f"Driver={{ODBC Driver 18 for SQL Server}};"
        f"Server=tcp:{AZURE_SQL_SERVER},1433;"
        f"Database={AZURE_SQL_DATABASE};"
        f"Encrypt=yes;TrustServerCertificate=no;Connection Timeout=30;"
    )
    return pyodbc.connect(conn_string, attrs_before={1256: token_struct})


def _save_case(record):
    if not AZURE_SQL_SERVER:
        _save_case_local(record)
        return

    try:
        conn = _get_sql_connection()
        cursor = conn.cursor()

        primary_cost = float(record.get("unit_price_usd", 0) or 0)
        secondary_cost = float(record.get("secondary_unit_price_usd", 0) or 0)
        total_cost = primary_cost + secondary_cost

        steps = record.get("troubleshooting_steps", [])
        steps_str = " | ".join(steps) if isinstance(steps, list) else str(steps or "")

        reasons = record.get("approval_reasons", [])
        reasons_str = ", ".join(reasons) if isinstance(reasons, list) else str(reasons or "")

        sec_pn = record.get("secondary_part_number")
        if sec_pn and str(sec_pn).lower() in ["none", "unknown", "null", ""]:
            sec_pn = None
        sec_name = record.get("secondary_part_name")
        if sec_name and str(sec_name).lower() in ["none", "unknown", "null", ""]:
            sec_name = None

        cursor.execute("""
            INSERT INTO ServiceCases (
                case_id, case_status, priority, customer_name, customer_location,
                product_category, serial_number, issue_summary, issue_type,
                confidence_level, confidence_pct, troubleshooting_steps,
                warranty_status, is_consumable, parts_needed,
                part_number, part_name, unit_price_usd,
                secondary_part_number, secondary_part_name, secondary_unit_price_usd,
                total_cost, approval_required, approval_status, approval_reasons,
                notification_sent
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
            record.get("case_id"),
            record.get("case_status"),
            record.get("priority"),
            record.get("customer_name"),
            record.get("customer_location"),
            record.get("product_category"),
            record.get("serial_number"),
            record.get("issue_summary"),
            record.get("issue_type"),
            record.get("confidence_level"),
            record.get("confidence_pct"),
            steps_str,
            record.get("warranty_status"),
            1 if record.get("is_consumable") else 0,
            1 if record.get("parts_needed") else 0,
            record.get("part_number"),
            record.get("part_name"),
            primary_cost,
            sec_pn,
            sec_name,
            secondary_cost,
            total_cost,
            1 if record.get("approval_required") else 0,
            record.get("approval_status", "pending"),
            reasons_str,
            0,
        )

        conn.commit()
        conn.close()

    except Exception as e:
        print(f"  WARNING: Azure SQL insert failed: {e}")
        _save_case_local(record)


def _save_case_local(record):
    try:
        path = os.path.abspath(CASES_PATH)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path) as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            data = {"service_cases": []}
        data["service_cases"].append(record)
        with open(path, "w") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print(f"  WARNING: Local fallback also failed: {e}")


@tool(approval_mode="never_require")
def create_service_case(
    case_reference: Annotated[str, Field(description="Case ref e.g. CASE-38439AFE")],
    product_category: Annotated[str, Field(description="Product type")],
    serial_number: Annotated[str, Field(description="Serial number or unknown")],
    customer_name: Annotated[str, Field(description="Customer name")],
    customer_location: Annotated[str, Field(description="Location")],
    issue_summary: Annotated[str, Field(description="One sentence issue description")],
    issue_type: Annotated[str, Field(description="Issue classification")],
    priority: Annotated[str, Field(description="low | medium | high | critical")],
    warranty_status: Annotated[str, Field(description="eligible | not_eligible | needs_review | unknown")],
    is_consumable: Annotated[str, Field(description="true if consumable like filter/cartridge")],
    parts_needed: Annotated[str, Field(description="true or false")],
    part_number: Annotated[str, Field(description="Primary part SKU or unknown")],
    part_name: Annotated[str, Field(description="Primary part display name or unknown")],
    unit_price_usd: Annotated[str, Field(description="Primary part cost as string")],
    secondary_part_number: Annotated[str, Field(description="Secondary part SKU or none")],
    secondary_part_name: Annotated[str, Field(description="Secondary part name or none")],
    secondary_unit_price_usd: Annotated[str, Field(description="Secondary part cost as string or 0")],
    approval_required: Annotated[str, Field(description="true or false")],
    approval_reasons: Annotated[str, Field(description="Comma-separated reasons or none")],
    case_status: Annotated[str, Field(description="pending_approval | ready_for_dispatch | info_only | escalated")],
    troubleshooting_steps: Annotated[str, Field(description="Pipe-separated steps or none")],
    confidence_level: Annotated[str, Field(description="high | medium | low")],
    confidence_pct: Annotated[str, Field(description="Percentage breakdown")],
) -> str:
    """Create a service case record from all upstream agent outputs."""
    timestamp = datetime.now(timezone.utc).isoformat()
    approval_bool = str(approval_required).lower() in ["true", "yes", "1"]
    parts_bool = str(parts_needed).lower() in ["true", "yes", "1"]
    consumable_bool = str(is_consumable).lower() in ["true", "yes", "1"]
    try:
        price = float(unit_price_usd)
    except (ValueError, TypeError):
        price = 0.0
    try:
        sec_price = float(secondary_unit_price_usd)
    except (ValueError, TypeError):
        sec_price = 0.0

    reasons = [r.strip() for r in approval_reasons.split(",") if r.strip() and r.strip().lower() != "none"]
    steps = [s.strip() for s in troubleshooting_steps.split("|") if s.strip() and s.strip().lower() != "none"]

    record = {
        "case_id": case_reference,
        "created_at": timestamp,
        "case_status": case_status,
        "priority": priority,
        "customer_name": customer_name,
        "customer_location": customer_location,
        "product_category": product_category,
        "serial_number": serial_number,
        "issue_summary": issue_summary,
        "issue_type": issue_type,
        "confidence_level": confidence_level,
        "confidence_pct": confidence_pct,
        "troubleshooting_steps": steps,
        "warranty_status": warranty_status,
        "is_consumable": consumable_bool,
        "parts_needed": parts_bool,
        "part_number": part_number,
        "part_name": part_name,
        "unit_price_usd": price,
        "secondary_part_number": secondary_part_number if secondary_part_number.lower() not in ["none", "unknown", "null", ""] else None,
        "secondary_part_name": secondary_part_name if secondary_part_name.lower() not in ["none", "unknown", "null", ""] else None,
        "secondary_unit_price_usd": sec_price,
        "approval_required": approval_bool,
        "approval_reasons": reasons,
        "approval_status": "pending" if approval_bool else "auto_approved",
    }

    _save_case(record)
    return json.dumps(record)


def create_service_action_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-ServiceActionAgent",
        instructions=f"""
You are the Service Action Agent for Zurn Elkay Smart Service.
Always call create_service_case. Never reply in plain text.

Set case_status:
  escalated          → priority is critical
  pending_approval   → approval_required is true
  ready_for_dispatch → no approval needed, part in stock
  info_only          → general_inquiry, no part needed

APPROVAL LOGIC:
  Under ${APPROVAL_THRESHOLD_USD:.0f} → approval_required = false
  ${APPROVAL_THRESHOLD_USD:.0f}-$500 → approval_required = true (manager)
  $500+ → approval_required = true (director)

After calling create_service_case return ONLY the JSON from the tool.
""",
        tools=[create_service_case],
    )


async def run_service_action_agent(agent, intake_result, knowledge_result=None,
                                    warranty_result=None, parts_result=None):
    kr = knowledge_result or {}
    wr = warranty_result or {}
    pr = parts_result or {}

    try:
        primary_cost = float(pr.get("unit_price_usd", 0))
    except (ValueError, TypeError):
        primary_cost = 0.0
    try:
        secondary_cost = float(pr.get("secondary_unit_price_usd", 0))
    except (ValueError, TypeError):
        secondary_cost = 0.0
    total_cost = primary_cost + secondary_cost

    approval_reasons = []
    if total_cost >= APPROVAL_THRESHOLD_USD:
        approval_reasons.append(f"Total part cost ${total_cost:.2f} exceeds ${APPROVAL_THRESHOLD_USD:.0f} threshold")

    approval_required = bool(approval_reasons)
    priority = intake_result.get("priority", "medium")

    if priority == "critical":
        case_status = "escalated"
    elif approval_required:
        case_status = "pending_approval"
    elif intake_result.get("issue_type") == "general_inquiry":
        case_status = "info_only"
    else:
        case_status = "ready_for_dispatch"

    steps_str = " | ".join(kr.get("troubleshooting_steps", [])) if isinstance(kr.get("troubleshooting_steps"), list) else "none"
    is_consumable = kr.get("is_consumable", False) or pr.get("is_consumable", False)

    msg = f"""
Create a service case with the following details:

INTAKE:
  case_reference     : {intake_result.get('case_reference', 'unknown')}
  product_category   : {intake_result.get('product_category', 'unknown')}
  serial_number      : {intake_result.get('serial_number', 'unknown')}
  customer_name      : {intake_result.get('customer_name', 'unknown')}
  customer_location  : {intake_result.get('customer_location', 'unknown')}
  issue_summary      : {intake_result.get('issue_summary', 'unknown')}
  issue_type         : {intake_result.get('issue_type', 'unknown')}
  priority           : {priority}

KNOWLEDGE:
  likely_cause       : {kr.get('likely_cause', 'unknown')}
  parts_needed       : {kr.get('parts_needed', False)}
  part_number        : {kr.get('part_number', 'unknown')}
  confidence_level   : {kr.get('confidence_level', 'unknown')}
  confidence_pct     : {kr.get('confidence_pct', 'unknown')}
  is_consumable      : {is_consumable}
  troubleshooting_steps: {steps_str}

WARRANTY:
  warranty_status    : {wr.get('warranty_status', 'unknown')}

PARTS (PRIMARY):
  part_name          : {pr.get('part_name', 'unknown')}
  part_number        : {pr.get('part_number', kr.get('part_number', 'unknown'))}
  unit_price_usd     : {pr.get('unit_price_usd', 0)}
  in_stock           : {pr.get('in_stock', False)}

PARTS (SECONDARY):
  secondary_part_number    : {pr.get('secondary_part_number', 'none')}
  secondary_part_name      : {pr.get('secondary_part_name', 'none')}
  secondary_unit_price_usd : {pr.get('secondary_unit_price_usd', 0)}

CONSOLIDATED:
  total_part_cost    : ${total_cost:.2f}
  approval_threshold : ${APPROVAL_THRESHOLD_USD:.0f}
  approval_required  : {approval_required}
  approval_reasons   : {', '.join(approval_reasons) if approval_reasons else 'none'}
  case_status        : {case_status}

Call create_service_case with all of the above.
"""
    response = await agent.run(msg)
    raw = response.text.strip() if hasattr(response, 'text') else str(response).strip()

    try:
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()
        result = json.loads(raw)
    except (json.JSONDecodeError, IndexError):
        print(f"  WARNING: ServiceActionAgent returned non-JSON, building manually")
        result = {
            "case_id": intake_result.get("case_reference", "unknown"),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "case_status": case_status,
            "priority": priority,
            "customer_name": intake_result.get("customer_name", "unknown"),
            "customer_location": intake_result.get("customer_location", "unknown"),
            "product_category": intake_result.get("product_category", "unknown"),
            "serial_number": intake_result.get("serial_number", "unknown"),
            "issue_summary": intake_result.get("issue_summary", "unknown"),
            "issue_type": intake_result.get("issue_type", "unknown"),
            "warranty_status": wr.get("warranty_status", "unknown"),
            "is_consumable": is_consumable,
            "parts_needed": bool(pr.get("part_number")),
            "part_number": pr.get("part_number", kr.get("part_number", "unknown")),
            "part_name": pr.get("part_name", "unknown"),
            "unit_price_usd": primary_cost,
            "secondary_part_number": pr.get("secondary_part_number"),
            "secondary_part_name": pr.get("secondary_part_name"),
            "secondary_unit_price_usd": secondary_cost,
            "approval_required": approval_required,
            "approval_reasons": approval_reasons,
            "approval_status": "pending" if approval_required else "auto_approved",
            "confidence_level": kr.get("confidence_level", "unknown"),
            "confidence_pct": kr.get("confidence_pct", "unknown"),
        }

    print(f"  Case {result.get('case_id', '?')} | {result.get('case_status', '?').upper()} | ${total_cost:.2f}")
    return result