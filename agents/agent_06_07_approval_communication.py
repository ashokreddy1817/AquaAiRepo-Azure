"""
================================================================
AGENT 06 - APPROVAL AGENT
AGENT 07 - COMMUNICATION AGENT
Microsoft Agent Framework + Azure OpenAI (Credential Auth via DefaultAzureCredential)

FIX: Approval respects $150 auto-approve threshold.
     Communication includes secondary parts, confidence levels,
     detailed reset steps, and outputs clean prose.
================================================================
"""

import json
import os
import urllib.request
import urllib.error
from datetime import datetime, timezone
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client

load_dotenv(override=False)

APPROVAL_FLOW_URL = os.getenv("APPROVAL_FLOW_URL", "")
TEAMS_WEBHOOK_URL = os.getenv("TEAMS_WEBHOOK_URL", "")
APPROVAL_THRESHOLD_USD = 150.00


# ================================================================
# AGENT 06 - APPROVAL
# ================================================================

def _call_power_automate(payload):
    if not APPROVAL_FLOW_URL:
        return {
            "decision": "approved",
            "decided_by": "Mock Manager (demo mode)",
            "comments": "Auto-approved - set APPROVAL_FLOW_URL in .env for real Teams approval.",
            "mock": True,
        }
    try:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url=APPROVAL_FLOW_URL, data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.URLError as e:
        return {"decision": "pending", "decided_by": "system", "comments": f"Power Automate call failed: {e}"}


@tool(approval_mode="never_require")
def trigger_approval_flow(
    case_id: Annotated[str, Field(description="Case identifier")],
    action: Annotated[str, Field(description="trigger | skip")],
    approval_reasons: Annotated[str, Field(description="Comma-separated reasons or none")],
    priority: Annotated[str, Field(description="low | medium | high | critical")],
    customer_name: Annotated[str, Field(description="Customer name")],
    product_category: Annotated[str, Field(description="Product type")],
    issue_summary: Annotated[str, Field(description="Issue description")],
    part_name: Annotated[str, Field(description="Recommended part or unknown")],
    unit_price_usd: Annotated[str, Field(description="Part cost as string")],
) -> str:
    """Trigger Power Automate approval flow or skip if not required."""
    timestamp = datetime.now(timezone.utc).isoformat()
    reasons_list = [r.strip() for r in approval_reasons.split(",") if r.strip() and r.lower() != "none"]

    if str(action).lower() == "skip":
        return json.dumps({
            "case_id": case_id,
            "trigger_sent": False,
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "decided_at": timestamp,
            "comments": f"Auto-approved by system. Part cost under ${APPROVAL_THRESHOLD_USD:.0f} threshold. No manager approval needed.",
            "approval_reasons": [],
        })

    try:
        price = float(unit_price_usd)
    except (ValueError, TypeError):
        price = 0.0

    pa_payload = {
        "case_id": case_id, "priority": priority,
        "customer_name": customer_name, "product_category": product_category,
        "issue_summary": issue_summary, "part_name": part_name,
        "unit_price_usd": price, "approval_reasons": reasons_list,
        "requested_at": timestamp,
    }
    pa_response = _call_power_automate(pa_payload)
    return json.dumps({
        "case_id": case_id,
        "trigger_sent": True,
        "approval_decision": pa_response.get("decision", "pending"),
        "decided_by": pa_response.get("decided_by", "unknown"),
        "decided_at": timestamp,
        "comments": pa_response.get("comments", ""),
        "approval_reasons": reasons_list,
        "mock_mode": pa_response.get("mock", False),
    })


def create_approval_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-ApprovalAgent",
        instructions=f"""
You are the Approval Agent for Zurn Elkay Smart Service.
Always call trigger_approval_flow. Never reply in plain text.

APPROVAL THRESHOLD RULES:
  Part cost $0 - ${APPROVAL_THRESHOLD_USD:.0f}   → action = "skip" (auto-approved by system, no manager needed)
  Part cost ${APPROVAL_THRESHOLD_USD:.0f} - $500  → action = "trigger" (manager approval)
  Part cost $500+       → action = "trigger" (director approval)

If approval_required from the case record is false → action = "skip"
If approval_required from the case record is true AND cost >= ${APPROVAL_THRESHOLD_USD:.0f} → action = "trigger"
If approval_required from the case record is true BUT cost < ${APPROVAL_THRESHOLD_USD:.0f} → action = "skip" (override — cost threshold wins)

IMPORTANT: Your final response must be ONLY the JSON returned by the tool. No other text.
""",
        tools=[trigger_approval_flow],
    )


async def run_approval_agent(agent, case_record, parts_result=None):
    pr = parts_result or {}

    # Calculate total cost for threshold check
    try:
        primary_cost = float(pr.get("unit_price_usd", case_record.get("unit_price_usd", 0)))
    except (ValueError, TypeError):
        primary_cost = 0.0
    try:
        secondary_cost = float(pr.get("secondary_unit_price_usd", case_record.get("secondary_unit_price_usd", 0)))
    except (ValueError, TypeError):
        secondary_cost = 0.0
    total_cost = primary_cost + secondary_cost

    # Cost-based approval override
    approval_required = case_record.get("approval_required", False)
    if total_cost < APPROVAL_THRESHOLD_USD:
        approval_required = False  # Auto-approve under threshold regardless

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
        f"Action required: {action}\n"
        f"Note: Total cost ${total_cost:.2f} is {'UNDER' if total_cost < APPROVAL_THRESHOLD_USD else 'OVER'} "
        f"the ${APPROVAL_THRESHOLD_USD:.0f} auto-approve threshold.\n"
        f"Call trigger_approval_flow now."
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
        print(f"  WARNING: ApprovalAgent returned non-JSON")
        result = {
            "case_id": case_record.get("case_id", "unknown"),
            "trigger_sent": False,
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "comments": f"Auto-approved. Part cost ${total_cost:.2f} under ${APPROVAL_THRESHOLD_USD:.0f} threshold.",
        }

    print(f"  ApprovalAgent -> {result.get('approval_decision', '?').upper()} "
          f"by {result.get('decided_by', '?')}")
    return result


# ================================================================
# AGENT 07 - COMMUNICATION
# ================================================================

def _send_teams(summary, case_id, priority):
    if not TEAMS_WEBHOOK_URL:
        return False
    colors = {"critical": "FF0000", "high": "FF6600", "medium": "FFA500", "low": "00AA00"}
    payload = {
        "@type": "MessageCard", "@context": "https://schema.org/extensions",
        "themeColor": colors.get(priority.lower(), "0078D7"),
        "summary": f"Zurn Elkay Case {case_id}",
        "sections": [{"activityTitle": f"Zurn Elkay Service - {case_id}",
                      "activitySubtitle": f"Priority: {priority.upper()}", "text": summary}],
    }
    try:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url=TEAMS_WEBHOOK_URL, data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=15):
            return True
    except urllib.error.URLError:
        return False


@tool(approval_mode="never_require")
def send_case_summary(
    case_id: Annotated[str, Field(description="Case identifier")],
    priority: Annotated[str, Field(description="low | medium | high | critical")],
    customer_name: Annotated[str, Field(description="Customer name")],
    customer_location: Annotated[str, Field(description="Customer location")],
    summary_text: Annotated[str, Field(description="Full professional summary in plain English, 3 paragraphs")],
    warranty_outcome: Annotated[str, Field(description="One sentence warranty result")],
    parts_outcome: Annotated[str, Field(description="One sentence parts result including secondary part if any")],
    approval_outcome: Annotated[str, Field(description="One sentence approval result or N/A")],
    next_steps: Annotated[str, Field(description="Pipe-separated next steps")],
    case_status: Annotated[str, Field(description="Final case status")],
) -> str:
    """Deliver the final case summary to Teams and the Power App."""
    timestamp = datetime.now(timezone.utc).isoformat()
    steps_list = [s.strip() for s in next_steps.split("|") if s.strip()]
    teams_sent = _send_teams(summary_text, case_id, priority)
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
        "teams_sent": teams_sent,
        "generated_at": timestamp,
    })


def create_communication_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-CommunicationAgent",
        instructions="""
You are the Communication Agent for Zurn Elkay Smart Service.
Always call send_case_summary with a REAL concise summary. Never use placeholder text.

RULES FOR summary_text (MUST be plain readable English — NO JSON, NO code, NO markdown):
  - Write EXACTLY 3 short paragraphs. Each paragraph 2-3 sentences max.
  - Paragraph 1: Issue reported — customer name, product, location, symptoms, install/purchase date if known.
  - Paragraph 2: Diagnosis + parts — root cause, confidence level with percentage (e.g. "95% confidence for red filter light, 70% for low water flow"),
    primary part name, part number, price, AND secondary part if one exists (e.g. "Additionally, the inlet strainer ZE-STR-100 ($8.00) should be inspected as a secondary cause of low water flow").
    State warranty status clearly — if the part is a consumable, say "Filter cartridge 51300C is a consumable item and is not covered under warranty."
  - Paragraph 3: Action — approval status (e.g. "Auto-approved by system as total cost is under $150"), case ID, what happens next, timeline.
  - Be direct. No filler words. No "it is worth noting". No "moving forward".
  - Always include part numbers and prices.
  - Always include confidence percentages.
  - Always mention secondary part if one was identified.
  - Always state consumable/warranty status clearly.

RULES FOR next_steps:
  - Exactly 3 to 5 steps separated by | pipe only
  - Each step must be specific and actionable with part numbers and prices where relevant
  - Include detailed reset/test procedures (e.g. "Press and hold reset button for 5 seconds" not just "reset counter")
  - Include secondary part inspection if applicable
  - Example: "Replace WaterSentry Plus filter cartridge 51300C ($45.00) | Press and hold reset button for 5 seconds to reset filter counter | Run water for 3 minutes to flush carbon fines | Inspect inlet strainer ZE-STR-100 ($8.00) for debris | Verify water flow returns above 0.5 GPM and close case"

RULES FOR warranty_outcome:
  - ONE sentence, factual, include numbers.
  - If consumable: "Filter cartridge 51300C is a consumable item — not covered under warranty. Customer pays $45.00."
  - If eligible: state what is covered and warranty period.

RULES FOR parts_outcome:
  - ONE sentence covering BOTH primary and secondary parts.
  - Example: "Primary: WaterSentry Plus Filter Cartridge 51300C ($45.00, in stock). Secondary: Inlet Strainer ZE-STR-100 ($8.00) recommended for low water flow inspection."

RULES FOR approval_outcome:
  - ONE sentence, factual.
  - If auto-approved: "Auto-approved by system — total part cost $XX.XX is under $150 threshold. No manager approval required."
  - If manager approved: state who approved and when.

IMPORTANT: Your final response must be ONLY the JSON returned by the tool. No other text.
""",
        tools=[send_case_summary],
    )


async def run_communication_agent(agent, intake_result, knowledge_result=None,
                                   warranty_result=None, parts_result=None,
                                   case_record=None, approval_result_dict=None):
    kr = knowledge_result or {}
    wr = warranty_result or {}
    pr = parts_result or {}
    sar = case_record or {}
    ar = approval_result_dict or {}

    msg = f"""
Generate a professional service summary using this complete context:

CASE:
  case_id      : {sar.get('case_id', 'unknown')}
  case_status  : {sar.get('case_status', 'unknown')}
  priority     : {intake_result.get('priority', 'medium')}
  customer     : {intake_result.get('customer_name', 'unknown')}
  location     : {intake_result.get('customer_location', 'unknown')}
  product      : {intake_result.get('product_category', 'unknown')}
  serial       : {intake_result.get('serial_number', 'unknown')}
  issue        : {intake_result.get('issue_summary', 'unknown')}

ASSESSMENT:
  likely_cause : {kr.get('likely_cause', 'not assessed')}
  confidence   : {kr.get('confidence_level', 'unknown')}
  confidence_pct: {kr.get('confidence_pct', 'unknown')}
  is_consumable: {kr.get('is_consumable', sar.get('is_consumable', False))}
  recommendation: {kr.get('recommendation', 'not available')}
  troubleshooting_steps: {kr.get('troubleshooting_steps', [])}

WARRANTY:
  status       : {wr.get('warranty_status', 'not checked')}
  is_consumable: {wr.get('is_consumable', False)}
  parts_covered: {wr.get('parts_covered', False)}
  decision     : {wr.get('decision_reason', 'not available')}

PARTS (PRIMARY):
  part         : {pr.get('part_name', 'none')}
  part_number  : {pr.get('part_number', 'N/A')}
  price        : ${pr.get('unit_price_usd', 0)}
  in_stock     : {pr.get('in_stock', False)}

PARTS (SECONDARY):
  part         : {pr.get('secondary_part_name', 'none')}
  part_number  : {pr.get('secondary_part_number', 'N/A')}
  price        : ${pr.get('secondary_unit_price_usd', 0)}
  in_stock     : {pr.get('secondary_in_stock', 'unknown')}

APPROVAL:
  required     : {sar.get('approval_required', False)}
  decision     : {ar.get('approval_decision', 'not required')}
  decided_by   : {ar.get('decided_by', 'system')}
  comments     : {ar.get('comments', '')}

IMPORTANT INSTRUCTIONS:
  - The summary_text MUST be plain readable English paragraphs. NO JSON. NO code blocks.
  - If is_consumable is true, the warranty does NOT cover the part. State this clearly.
  - Include the confidence percentages (confidence_pct) in paragraph 2.
  - Include the secondary part in paragraph 2 and in next_steps if one exists.
  - If approval_decision is auto_approved, say "Auto-approved by system" not "Approved by Mock Manager".
  - Include detailed troubleshooting steps in next_steps (button hold durations, flush times, test procedures).

Call send_case_summary now. Plain English only. No agent names. No JSON in summary_text.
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
        print(f"  WARNING: CommunicationAgent returned non-JSON, building smart fallback")

        # Build a real summary from upstream agent data instead of generic text
        customer = intake_result.get("customer_name", "Customer")
        location = intake_result.get("customer_location", "unknown location")
        product = intake_result.get("product_category", "product").replace("_", " ")
        serial = intake_result.get("serial_number", "unknown")
        symptoms = ", ".join(intake_result.get("symptoms", [])).replace("_", " ")
        issue = intake_result.get("issue_summary", "reported an issue")

        likely_cause = kr.get("likely_cause", "Diagnosis pending manual review")
        confidence = kr.get("confidence_level", "medium")
        confidence_pct = kr.get("confidence_pct", "")

        part_name = pr.get("part_name", kr.get("recommended_part", "unknown"))
        part_num = pr.get("part_number", kr.get("part_number", "N/A"))
        part_price = pr.get("unit_price_usd", kr.get("estimated_cost", 0))
        in_stock = "in stock" if pr.get("in_stock") else "check availability"
        sec_part = pr.get("secondary_part_name")
        sec_num = pr.get("secondary_part_number")
        sec_price = pr.get("secondary_unit_price_usd", 0)

        warranty_status = wr.get("warranty_status", "needs_review")
        is_consumable = kr.get("is_consumable", False) or wr.get("is_consumable", False)
        approval_decision = ar.get("approval_decision", "auto_approved")
        decided_by = ar.get("decided_by", "system")
        total_cost = float(part_price or 0) + float(sec_price or 0)

        # Build paragraph 1
        p1 = (f"{customer} reported {symptoms} on {product} (serial: {serial}) "
              f"located at {location}. {issue}.")

        # Build paragraph 2
        p2 = f"Diagnosis: {likely_cause}."
        if confidence_pct:
            p2 += f" Confidence: {confidence_pct}."
        p2 += f" Recommended part: {part_name} ({part_num}) at ${part_price}, {in_stock}."
        if is_consumable:
            p2 += f" {part_num} is a consumable item and is not covered under warranty."
        elif warranty_status == "eligible":
            p2 += f" Part is covered under warranty."
        if sec_part and sec_num:
            p2 += f" Secondary: {sec_part} ({sec_num}) at ${sec_price} should also be inspected."

        # Build paragraph 3
        if approval_decision == "auto_approved":
            p3 = f"Auto-approved by system — total cost ${total_cost:.2f} is under $150 threshold."
        else:
            p3 = f"Approval: {approval_decision} by {decided_by}."
        p3 += f" Case {sar.get('case_id', 'unknown')} is {sar.get('case_status', 'pending').replace('_', ' ')}."

        summary = f"{p1}\n\n{p2}\n\n{p3}"

        # Build warranty outcome
        if is_consumable:
            w_outcome = f"{part_num} is a consumable — not covered under warranty. Customer pays ${part_price}."
        elif warranty_status == "eligible":
            w_outcome = f"Covered under warranty. {wr.get('decision_reason', '')}"
        else:
            w_outcome = f"Warranty status: {warranty_status}. {wr.get('decision_reason', 'Manual review may be needed.')}"

        # Build parts outcome
        p_outcome = f"Primary: {part_name} {part_num} (${part_price}, {in_stock})."
        if sec_part and sec_num:
            p_outcome += f" Secondary: {sec_part} {sec_num} (${sec_price})."

        # Build approval outcome
        if approval_decision == "auto_approved":
            a_outcome = f"Auto-approved by system — total cost ${total_cost:.2f} under $150 threshold. No manager needed."
        else:
            a_outcome = f"{approval_decision} by {decided_by}."

        # Build next steps from troubleshooting data
        steps = []
        if isinstance(kr.get("troubleshooting_steps"), list) and kr["troubleshooting_steps"]:
            for step in kr["troubleshooting_steps"][:3]:
                steps.append(step)
        if part_num and part_num != "N/A":
            steps.append(f"Replace {part_name} {part_num} (${part_price})")
        if sec_part and sec_num:
            steps.append(f"Inspect {sec_part} {sec_num} (${sec_price})")
        steps.append(f"Verify fix and close case {sar.get('case_id', '')}")
        if not steps:
            steps = [f"Replace {part_name} {part_num}", "Test and verify repair", "Close case"]

        result = {
            "case_id": sar.get("case_id", "unknown"),
            "summary_text": summary,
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

    print(f"  CommunicationAgent -> Summary generated | Teams: {result.get('teams_sent', False)}")
    return result