"""
AGENT 06 - APPROVAL AGENT
AGENT 07 - COMMUNICATION AGENT

Agent 06 determines approval status (auto_approved / pending_manager_approval).
Agent 07 builds the plain-text summary returned to Power App via Flow 1.
Neither agent sends Teams messages or emails — Flow 2 handles all notifications.
"""

import json
from datetime import datetime, timezone
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client

load_dotenv(override=False)

APPROVAL_THRESHOLD_USD = 150.00


# ================================================================
# AGENT 06 - APPROVAL
# ================================================================

@tool(approval_mode="never_require")
def determine_approval_status(
    case_id: Annotated[str, Field(description="Case identifier")],
    action: Annotated[str, Field(description="trigger | skip")],
    approval_reasons: Annotated[str, Field(description="Comma-separated reasons or none")],
    priority: Annotated[str, Field(description="low | medium | high | critical")],
    customer_name: Annotated[str, Field(description="Customer name")],
    product_category: Annotated[str, Field(description="Product type")],
    issue_summary: Annotated[str, Field(description="Issue description")],
    part_name: Annotated[str, Field(description="Recommended part or unknown")],
    unit_price_usd: Annotated[str, Field(description="Total part cost as string")],
) -> str:
    """Determine approval status. Does NOT send any notifications."""
    timestamp = datetime.now(timezone.utc).isoformat()
    reasons_list = [r.strip() for r in approval_reasons.split(",") if r.strip() and r.lower() != "none"]

    if str(action).lower() == "skip":
        return json.dumps({
            "case_id": case_id,
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "decided_at": timestamp,
            "comments": f"Auto-approved by system. Total cost under ${APPROVAL_THRESHOLD_USD:.0f} threshold.",
            "approval_reasons": [],
            "flow2_action": "send_rep_notification",
        })

    try:
        price = float(unit_price_usd)
    except (ValueError, TypeError):
        price = 0.0

    return json.dumps({
        "case_id": case_id,
        "approval_decision": "pending_manager_approval",
        "decided_by": "pending",
        "decided_at": timestamp,
        "comments": f"Pending manager approval. Total cost ${price:.2f} exceeds ${APPROVAL_THRESHOLD_USD:.0f} threshold.",
        "approval_reasons": reasons_list,
        "part_name": part_name,
        "unit_price_usd": price,
        "priority": priority,
        "customer_name": customer_name,
        "product_category": product_category,
        "issue_summary": issue_summary,
        "flow2_action": "send_manager_approval_request",
    })


def create_approval_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-ApprovalAgent",
        instructions=f"""
You are the Approval Agent for Zurn Elkay Smart Service.
Always call determine_approval_status. Never reply in plain text.

You do NOT send any Teams messages, emails, or external calls.
Your ONLY job is to determine the approval_decision status.

THRESHOLD RULES:
  $0 - ${APPROVAL_THRESHOLD_USD:.0f}   → action = "skip"  (auto_approved)
  ${APPROVAL_THRESHOLD_USD:.0f}+        → action = "trigger" (pending_manager_approval)

Return ONLY the JSON from the tool.
""",
        tools=[determine_approval_status],
    )


async def run_approval_agent(agent, case_record, parts_result=None):
    pr = parts_result or {}

    try:
        primary_cost = float(pr.get("unit_price_usd", case_record.get("unit_price_usd", 0)))
    except (ValueError, TypeError):
        primary_cost = 0.0
    try:
        secondary_cost = float(pr.get("secondary_unit_price_usd", case_record.get("secondary_unit_price_usd", 0)))
    except (ValueError, TypeError):
        secondary_cost = 0.0
    total_cost = primary_cost + secondary_cost

    approval_required = case_record.get("approval_required", False)
    if total_cost < APPROVAL_THRESHOLD_USD:
        approval_required = False

    action = "trigger" if approval_required else "skip"
    reasons = [r for r in case_record.get("approval_reasons", []) if isinstance(r, str) and r.lower() != "none"]

    msg = (
        f"case_id: {case_record.get('case_id', 'unknown')}\n"
        f"approval_required: {approval_required}\n"
        f"total_part_cost: ${total_cost:.2f}\n"
        f"approval_threshold: ${APPROVAL_THRESHOLD_USD:.0f}\n"
        f"approval_reasons: {', '.join(reasons) if reasons else 'none'}\n"
        f"priority: {case_record.get('priority', 'medium')}\n"
        f"customer_name: {case_record.get('customer_name', 'unknown')}\n"
        f"product_category: {case_record.get('product_category', 'unknown')}\n"
        f"issue_summary: {case_record.get('issue_summary', 'unknown')}\n"
        f"part_name: {pr.get('part_name', case_record.get('part_name', 'unknown'))}\n"
        f"unit_price_usd: {total_cost}\n\n"
        f"Action: {action}. Call determine_approval_status now."
    )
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
        result = {
            "case_id": case_record.get("case_id", "unknown"),
            "approval_decision": "auto_approved" if total_cost < APPROVAL_THRESHOLD_USD else "pending_manager_approval",
            "decided_by": "system" if total_cost < APPROVAL_THRESHOLD_USD else "pending",
            "comments": f"Total cost ${total_cost:.2f} {'under' if total_cost < APPROVAL_THRESHOLD_USD else 'exceeds'} ${APPROVAL_THRESHOLD_USD:.0f} threshold.",
            "flow2_action": "send_rep_notification" if total_cost < APPROVAL_THRESHOLD_USD else "send_manager_approval_request",
        }

    print(f"  Approval: {result.get('approval_decision', '?').upper()}")
    return result


# ================================================================
# AGENT 07 - COMMUNICATION
# ================================================================

@tool(approval_mode="never_require")
def send_case_summary(
    case_id: Annotated[str, Field(description="Case identifier")],
    priority: Annotated[str, Field(description="low | medium | high | critical")],
    customer_name: Annotated[str, Field(description="Customer name")],
    customer_location: Annotated[str, Field(description="Customer location")],
    summary_text: Annotated[str, Field(description="3 sentence summary, max 80 words")],
    warranty_outcome: Annotated[str, Field(description="One sentence warranty result")],
    parts_outcome: Annotated[str, Field(description="One sentence parts result with both parts")],
    approval_outcome: Annotated[str, Field(description="One sentence approval result with total cost")],
    next_steps: Annotated[str, Field(description="Pipe-separated next steps, 3-5 steps")],
    case_status: Annotated[str, Field(description="Final case status")],
) -> str:
    """Build the final case summary returned to Power App via Flow 1."""
    timestamp = datetime.now(timezone.utc).isoformat()
    steps_list = [s.strip() for s in next_steps.split("|") if s.strip()]

    return json.dumps({
        "case_id": case_id,
        "summary_text": summary_text,
        "warranty_outcome": warranty_outcome,
        "parts_outcome": parts_outcome,
        "approval_outcome": approval_outcome,
        "next_steps": steps_list,
        "case_status": case_status,
        "priority": priority,
        "customer_name": customer_name,
        "customer_location": customer_location,
        "teams_sent": False,
        "generated_at": timestamp,
    })


def create_communication_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-CommunicationAgent",
        instructions=f"""
You are the Communication Agent for Zurn Elkay Smart Service.
Always call send_case_summary. Never use placeholder text.
You do NOT send Teams messages or emails.

RULES FOR summary_text — STRICT 3 SENTENCES, MAX 80 WORDS:

  Sentence 1 — WHO/WHAT/WHERE (max 20 words):
    Customer name, location, product serial, main symptom, install date.
    Example: "James Wilson (Riverside Office Fl 3) reported loud compressor
    rattle on EZS8L serial EZS8L-2023-77412, installed June 2023."

  Sentence 2 — DIAGNOSIS AND PARTS (max 30 words):
    Confidence %, root cause, primary part number + price + warranty status,
    secondary part number + price.
    Example: "80% likely loose isolation grommets — replace ZE-GRM-100
    ($12.00, warranty covered); inspect ZE-FAN-200 ($42.00) as secondary."

  Sentence 3 — TOTAL COST + APPROVAL + CASE ID (max 20 words):
    Use the TOTAL COST passed in context (primary + secondary combined).
    NEVER use only the primary part price as total.
    Auto: "Total $54.00 auto-approved under ${APPROVAL_THRESHOLD_USD:.0f} — Case CASE-XXXXXX ready for dispatch."
    Pending: "Total $200.00 pending manager approval — Case CASE-XXXXXX awaiting review."

  HARD LIMIT: 80 words total for all 3 sentences combined.
  NO filler: no "it is worth noting", "moving forward", "causing concern".
  Write like a professional service report. Factual and concise.

RULES FOR warranty_outcome — ONE sentence:
  Covered: "Primary part ZE-GRM-100 ($12.00) covered under 5-year mechanical warranty. Customer pays $0."
  Consumable: "Filter cartridge 51300C is a consumable — not covered. Customer pays $45.00."
  Expired: "ZE-DIAPH-6200 ($32.00) warranty expired August 2024. Customer pays $32.00."

RULES FOR parts_outcome — ONE sentence with BOTH parts and prices:
  "Primary: ZE-GRM-100 Compressor Isolation Grommet Set ($12.00, in stock). Secondary: ZE-FAN-200 Condenser Fan Motor Assembly ($42.00, in stock)."

RULES FOR approval_outcome — ONE sentence with TOTAL cost (primary + secondary):
  Auto: "Auto-approved by system — total part cost $54.00 is under ${APPROVAL_THRESHOLD_USD:.0f} threshold. No manager approval required."
  Pending: "Pending manager approval — total part cost $200.00 exceeds ${APPROVAL_THRESHOLD_USD:.0f} threshold."

RULES FOR next_steps — 3 to 5 steps, pipe-separated, specific actions with part numbers:
  "Remove lower access panel | Replace ZE-GRM-100 grommets ($12.00) | Inspect ZE-FAN-200 fan blade ($42.00) | Tighten mounting bolts | Verify noise eliminated and close case"

Return ONLY the JSON from the tool. No other text.
""",
        tools=[send_case_summary],
    )


async def run_communication_agent(agent, intake_result, knowledge_result=None,
                                   warranty_result=None, parts_result=None,
                                   case_record=None, approval_result_dict=None,
                                   total_cost=0.0):
    kr = knowledge_result or {}
    wr = warranty_result or {}
    pr = parts_result or {}
    sar = case_record or {}
    ar = approval_result_dict or {}

    # Use pre-calculated total from orchestrator — most reliable source
    if not total_cost:
        try:
            total_cost = float(pr.get("unit_price_usd", 0)) + float(pr.get("secondary_unit_price_usd", 0))
        except (ValueError, TypeError):
            total_cost = 0.0

    approval_decision = ar.get("approval_decision", "auto_approved")

    msg = f"""
Generate a professional service summary. Call send_case_summary now.

CASE:
  case_id      : {sar.get('case_id', 'unknown')}
  case_status  : {sar.get('case_status', 'unknown')}
  priority     : {intake_result.get('priority', 'medium')}
  customer     : {intake_result.get('customer_name', 'unknown')}
  location     : {intake_result.get('customer_location', 'unknown')}
  product      : {intake_result.get('product_category', 'unknown')}
  serial       : {intake_result.get('serial_number', 'unknown')}
  issue        : {intake_result.get('issue_summary', 'unknown')}

DIAGNOSIS:
  likely_cause : {kr.get('likely_cause', 'not assessed')}
  confidence   : {kr.get('confidence_level', 'unknown')} ({kr.get('confidence_pct', 'unknown')})
  is_consumable: {kr.get('is_consumable', False)}
  troubleshooting_steps: {kr.get('troubleshooting_steps', [])}

WARRANTY:
  status       : {wr.get('warranty_status', 'not checked')}
  parts_covered: {wr.get('parts_covered', False)}
  reason       : {wr.get('decision_reason', 'not available')}
  secondary    : {wr.get('secondary_part_warranty_status', 'unknown')}

PARTS (PRIMARY):
  part_name    : {pr.get('part_name', 'none')}
  part_number  : {pr.get('part_number', 'N/A')}
  price        : ${pr.get('unit_price_usd', 0)}
  in_stock     : {pr.get('in_stock', False)}

PARTS (SECONDARY):
  part_name    : {pr.get('secondary_part_name', 'none')}
  part_number  : {pr.get('secondary_part_number', 'N/A')}
  price        : ${pr.get('secondary_unit_price_usd', 0)}
  in_stock     : {pr.get('secondary_in_stock', True)}

COST AND APPROVAL:
  PRIMARY COST      : ${pr.get('unit_price_usd', 0)}
  SECONDARY COST    : ${pr.get('secondary_unit_price_usd', 0)}
  *** TOTAL COST    : ${total_cost:.2f} *** ← USE THIS NUMBER for total in summary and approval_outcome
  threshold         : ${APPROVAL_THRESHOLD_USD:.0f}
  approval_decision : {approval_decision}

CRITICAL: The TOTAL COST is ${total_cost:.2f} which is PRIMARY + SECONDARY combined.
  Do NOT use only the primary cost. Always use ${total_cost:.2f} as the total.

SUMMARY FORMAT (3 sentences, max 80 words total):
  S1: {intake_result.get('customer_name', 'Customer')} ({intake_result.get('customer_location', 'location')}) reported [symptom] on [product] serial {intake_result.get('serial_number', 'unknown')}, installed [date].
  S2: [confidence]% [root_cause] — replace [primary_part_number] ($[primary_price], [warranty_status]); inspect [secondary_part_number] ($[secondary_price]) as secondary.
  S3: Total ${total_cost:.2f} {'auto-approved under' if approval_decision == 'auto_approved' else 'pending manager approval, exceeds'} ${APPROVAL_THRESHOLD_USD:.0f} {'—' if approval_decision == 'auto_approved' else 'threshold —'} Case {sar.get('case_id', 'unknown')} {'ready for dispatch.' if approval_decision == 'auto_approved' else 'awaiting manager review.'}

Call send_case_summary now.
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
        # Smart fallback using pre-calculated total_cost
        customer = intake_result.get("customer_name", "Customer")
        location = intake_result.get("customer_location", "unknown location")
        product = intake_result.get("product_category", "product").replace("_", " ")
        serial = intake_result.get("serial_number", "unknown")

        likely_cause = kr.get("likely_cause", "Diagnosis pending")
        confidence_pct = kr.get("confidence_pct", "")

        part_name = pr.get("part_name", "unknown")
        part_num = pr.get("part_number", "N/A")
        part_price = pr.get("unit_price_usd", 0)
        sec_part = pr.get("secondary_part_name")
        sec_num = pr.get("secondary_part_number")
        sec_price = pr.get("secondary_unit_price_usd", 0)

        warranty_status = wr.get("warranty_status", "needs_review")
        is_consumable = kr.get("is_consumable", False) or wr.get("is_consumable", False)

        warranty_tag = "consumable — not covered" if is_consumable else ("warranty covered" if warranty_status == "eligible" else "warranty expired")

        s1 = f"{customer} ({location}) reported issue on {product} serial {serial}."
        s2 = f"{confidence_pct} {likely_cause} — replace {part_num} (${part_price}, {warranty_tag})"
        s2 += f"; inspect {sec_num} (${sec_price}) as secondary." if sec_part and sec_num else "."

        if approval_decision == "auto_approved":
            s3 = f"Total ${total_cost:.2f} auto-approved under ${APPROVAL_THRESHOLD_USD:.0f} — Case {sar.get('case_id', 'unknown')} ready for dispatch."
        else:
            s3 = f"Total ${total_cost:.2f} pending manager approval — Case {sar.get('case_id', 'unknown')} awaiting review."

        # Warranty outcome
        if is_consumable:
            w_outcome = f"{part_num} is a consumable — not covered under warranty. Customer pays ${part_price}."
        elif warranty_status == "eligible":
            w_outcome = f"Primary part {part_num} (${part_price}) covered under warranty. Customer pays $0."
        else:
            w_outcome = f"Warranty status: {warranty_status}. {wr.get('decision_reason', '')}".strip()

        # Parts outcome
        p_outcome = f"Primary: {part_name} {part_num} (${part_price}, in stock)."
        if sec_part and sec_num:
            p_outcome += f" Secondary: {sec_part} {sec_num} (${sec_price}, in stock)."

        # Approval outcome — always use total_cost
        if approval_decision == "auto_approved":
            a_outcome = f"Auto-approved by system — total part cost ${total_cost:.2f} is under ${APPROVAL_THRESHOLD_USD:.0f} threshold. No manager approval required."
        else:
            a_outcome = f"Pending manager approval — total part cost ${total_cost:.2f} exceeds ${APPROVAL_THRESHOLD_USD:.0f} threshold."

        # Next steps
        steps = []
        if isinstance(kr.get("troubleshooting_steps"), list) and kr["troubleshooting_steps"]:
            steps.extend(kr["troubleshooting_steps"][:3])
        if part_num and part_num != "N/A":
            steps.append(f"Replace {part_name} {part_num} (${part_price})")
        if sec_part and sec_num:
            steps.append(f"Inspect {sec_part} {sec_num} (${sec_price})")
        steps.append(f"Verify fix and close case {sar.get('case_id', '')}")

        result = {
            "case_id": sar.get("case_id", "unknown"),
            "summary_text": f"{s1} {s2} {s3}",
            "warranty_outcome": w_outcome,
            "parts_outcome": p_outcome,
            "approval_outcome": a_outcome,
            "next_steps": steps,
            "case_status": sar.get("case_status", "unknown"),
            "priority": intake_result.get("priority", "medium"),
            "customer_name": customer,
            "customer_location": location,
            "teams_sent": False,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }

    # Guaranteed field stamp — always trust intake_result over agent output
    result["priority"] = intake_result.get("priority") or case_record.get("priority") or "medium"
    result["customer_name"] = intake_result.get("customer_name") or case_record.get("customer_name") or "Unknown Customer"
    result["customer_location"] = intake_result.get("customer_location") or case_record.get("customer_location") or "Unknown Location"
    result["case_id"] = result.get("case_id") or case_record.get("case_id") or "unknown"
    result["case_status"] = result.get("case_status") or case_record.get("case_status") or "pending"
    result["teams_sent"] = False

    print(f"  Summary: {result.get('case_id')} | {result.get('customer_name')}")
    return result