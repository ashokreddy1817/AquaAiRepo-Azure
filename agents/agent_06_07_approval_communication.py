"""
================================================================
AGENT 06 - APPROVAL AGENT
AGENT 07 - COMMUNICATION AGENT
Microsoft Agent Framework + Azure OpenAI (Credential Auth via DefaultAzureCredential)

FIX SUMMARY (aligned with Power App + Flow 2 architecture):
  - Agent NO LONGER sends Teams notifications or emails to manager.
    ALL notifications (Teams to rep, approval email to manager) are
    handled EXCLUSIVELY by Flow 2 (triggered by Azure SQL INSERT/UPDATE).
  - Agent 06 only determines approval_decision (auto_approved / pending_manager_approval)
    and records it on the case record. Flow 2 reads the SQL record and acts.
  - Agent 07 only builds the plain-text summary returned to Power App via Flow 1.
    It does NOT post to any webhook.
  - APPROVAL_THRESHOLD_USD is $50 (consistent with orchestrator and Power App spec).
  - Plain text returned to Power App:
      cost < $50  → "STATUS: READY_FOR_DISPATCH\nAuto-approved..."
      cost >= $50 → "STATUS: PENDING MANAGER APPROVAL\nWaiting for manager..."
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

# Flow 2 owns ALL notifications. These URLs are used by Flow 2, NOT by agents.
# Agents must NOT use TEAMS_WEBHOOK_URL or APPROVAL_FLOW_URL directly.
APPROVAL_THRESHOLD_USD = 50.00  # Consistent with orchestrator.py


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
    unit_price_usd: Annotated[str, Field(description="Part cost as string")],
) -> str:
    """
    Determine approval status for the case record.
    
    IMPORTANT: This tool does NOT send any Teams messages, emails, or
    call any external flow. All notifications (Teams to rep, email to manager)
    are handled by Flow 2 which reads the SQL record. This tool only returns
    the approval decision that gets saved to the case record in Azure SQL.
    Flow 2 reads the 'approval_decision' field from SQL to decide what to do.
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    reasons_list = [r.strip() for r in approval_reasons.split(",") if r.strip() and r.lower() != "none"]

    if str(action).lower() == "skip":
        return json.dumps({
            "case_id": case_id,
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "decided_at": timestamp,
            "comments": (
                f"Auto-approved by system. Part cost under "
                f"${APPROVAL_THRESHOLD_USD:.0f} threshold. "
                f"No manager approval needed. "
                f"Flow 2 will send Teams notification to service rep."
            ),
            "approval_reasons": [],
            # Flow 2 reads this field from SQL and sends Teams notification to rep
            "flow2_action": "send_rep_notification",
        })

    # cost >= threshold: record as pending — Flow 2 reads this and emails manager
    try:
        price = float(unit_price_usd)
    except (ValueError, TypeError):
        price = 0.0

    return json.dumps({
        "case_id": case_id,
        "approval_decision": "pending_manager_approval",
        "decided_by": "pending",
        "decided_at": timestamp,
        "comments": (
            f"Pending manager approval. Part cost ${price:.2f} exceeds "
            f"${APPROVAL_THRESHOLD_USD:.0f} threshold. "
            f"Flow 2 will email manager with approval link. "
            f"Once manager approves/rejects in Teams, Flow 2 updates SQL "
            f"and sends Teams notification to service rep."
        ),
        "approval_reasons": reasons_list,
        "part_name": part_name,
        "unit_price_usd": price,
        "priority": priority,
        "customer_name": customer_name,
        "product_category": product_category,
        "issue_summary": issue_summary,
        # Flow 2 reads this field from SQL and sends manager approval request
        "flow2_action": "send_manager_approval_request",
    })


def create_approval_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-ApprovalAgent",
        instructions=f"""
You are the Approval Agent for Zurn Elkay Smart Service.
Always call determine_approval_status. Never reply in plain text.

CRITICAL ARCHITECTURE NOTE:
  You do NOT send any Teams messages, emails, or call any external URLs.
  Your ONLY job is to determine the approval_decision status.
  ALL notifications are handled by Flow 2 (Power Automate), which is
  triggered by the Azure SQL INSERT. Flow 2 reads the case record from SQL
  and decides whether to send a Teams notification (auto_approved) or
  send a manager approval email (pending_manager_approval).

APPROVAL THRESHOLD RULES:
  Part cost $0 - ${APPROVAL_THRESHOLD_USD:.0f}   → action = "skip" (auto_approved, Flow 2 notifies rep)
  Part cost ${APPROVAL_THRESHOLD_USD:.0f}+        → action = "trigger" (pending_manager_approval, Flow 2 emails manager)

If approval_required from the case record is false → action = "skip"
If approval_required from the case record is true AND cost >= ${APPROVAL_THRESHOLD_USD:.0f} → action = "trigger"
If approval_required from the case record is true BUT cost < ${APPROVAL_THRESHOLD_USD:.0f} → action = "skip" (cost threshold wins)

IMPORTANT: Your final response must be ONLY the JSON returned by the tool. No other text.
""",
        tools=[determine_approval_status],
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

    # Cost-based approval override — $50 threshold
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
        f"REMINDER: Do NOT send any Teams messages or call any external URLs. "
        f"Only call determine_approval_status to record the decision.\n"
        f"Call determine_approval_status now."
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
        print(f"  WARNING: ApprovalAgent returned non-JSON, building fallback")
        result = {
            "case_id": case_record.get("case_id", "unknown"),
            "approval_decision": "auto_approved" if total_cost < APPROVAL_THRESHOLD_USD else "pending_manager_approval",
            "decided_by": "system" if total_cost < APPROVAL_THRESHOLD_USD else "pending",
            "comments": (
                f"Auto-approved. Part cost ${total_cost:.2f} under ${APPROVAL_THRESHOLD_USD:.0f} threshold. "
                f"Flow 2 will send Teams notification to rep."
            ) if total_cost < APPROVAL_THRESHOLD_USD else (
                f"Pending manager approval. Part cost ${total_cost:.2f} exceeds "
                f"${APPROVAL_THRESHOLD_USD:.0f} threshold. Flow 2 will email manager."
            ),
            "flow2_action": (
                "send_rep_notification" if total_cost < APPROVAL_THRESHOLD_USD
                else "send_manager_approval_request"
            ),
        }

    print(f"  ApprovalAgent -> {result.get('approval_decision', '?').upper()} "
          f"(Flow 2 will handle notifications)")
    return result


# ================================================================
# AGENT 07 - COMMUNICATION
# ================================================================
# NOTE: _send_teams() is INTENTIONALLY REMOVED.
# Flow 2 (Power Automate) handles ALL Teams notifications:
#   - auto_approved  → Flow 2 sends Teams notification to service rep
#   - pending        → Flow 2 sends approval request email to manager
#                   → Manager approves → Flow 2 updates SQL
#                   → SQL UPDATE triggers Flow 2 again
#                   → Flow 2 sends Teams "Approved!" notification to rep
#
# This agent only builds the plain-text summary that Flow 1 returns
# to the Power App for the service rep to see immediately.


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
    """
    Build the final case summary returned to Power App via Flow 1.
    
    IMPORTANT: This tool does NOT send any Teams webhooks or emails.
    ALL notifications are handled exclusively by Flow 2 (Power Automate).
    This tool only packages the data for the Power App display response.
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    steps_list = [s.strip() for s in next_steps.split("|") if s.strip()]

    # teams_sent is always False — Flow 2 is responsible for all Teams messages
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
        "teams_sent": False,  # Always False — Flow 2 handles all Teams notifications
        "generated_at": timestamp,
        "note": "Teams notifications and manager emails are handled by Flow 2 (triggered by SQL INSERT/UPDATE).",
    })


def create_communication_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-CommunicationAgent",
        instructions="""
You are the Communication Agent for Zurn Elkay Smart Service.
Always call send_case_summary with a REAL concise summary. Never use placeholder text.

CRITICAL ARCHITECTURE NOTE:
  You do NOT send Teams messages, webhooks, or emails.
  Your ONLY job is to build the plain-text summary returned to the Power App.
  ALL notifications (Teams to rep, manager approval emails) are handled by
  Flow 2 (Power Automate) which is triggered by the Azure SQL record.

RULES FOR summary_text (plain English only — NO JSON, NO markdown, NO code):
  - EXACTLY 3 sentences. Hard limit: 80 words total.
  - Sentence 1 (Who/What/Where): Customer name, location, product model+serial, symptom, install date.
    Example: "James Wilson (Riverside Office Fl 3) reports loud compressor rattle on EZS8L serial EZS8L-2023-77412, installed June 2023."
  - Sentence 2 (Diagnosis): Root cause, top confidence %, primary part number+price, secondary part if any, warranty status.
    Example: "80% likely loose isolation grommets — replace ZE-GRM-100 ($12.00, warranty covered); inspect ZE-FAN-200 ($42.00) as secondary."
  - Sentence 3 (Status): Approval result + case ID only. Nothing else.
    If auto_approved:  "Auto-approved ($XX.XX under $50) — Case CASE-XXXXXX ready for dispatch."
    If pending:        "Pending manager approval ($XX.XX over $50) — Case CASE-XXXXXX awaiting Teams response."
  - NO filler phrases: no "it is worth noting", "moving forward", "will be executed", "operational distractions", "causing concern", "in the vicinity".
  - Do NOT repeat information already in warranty_outcome, parts_outcome, or approval_outcome.

RULES FOR next_steps:
  - Exactly 3 to 5 steps, pipe-separated only.
  - Each step: specific action + part number + price where relevant. Max 12 words per step.
  - Example: "Replace ZE-GRM-100 grommets ($12.00) | Inspect ZE-FAN-200 fan blade ($42.00) | Verify noise eliminated | Close case"

RULES FOR warranty_outcome:
  - ONE sentence, factual, include part number and cost.
  - Consumable: "Part ZE-XXX is consumable — not covered. Customer pays $XX.XX."
  - Eligible: "ZE-XXX covered under 5-year mechanical warranty."
  - Not covered: "ZE-XXX not covered — out of warranty. Customer pays $XX.XX."

RULES FOR parts_outcome:
  - ONE sentence, both parts, numbers and prices.
  - Example: "Primary: ZE-GRM-100 ($12.00, in stock). Secondary: ZE-FAN-200 ($42.00, in stock)."

RULES FOR approval_outcome:
  - ONE sentence only.
  - Auto-approved: "Auto-approved — $XX.XX under $50 threshold."
  - Pending: "Pending manager approval — $XX.XX exceeds $50 threshold."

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
  decision     : {ar.get('approval_decision', 'auto_approved')}
  decided_by   : {ar.get('decided_by', 'system')}
  comments     : {ar.get('comments', '')}
  flow2_action : {ar.get('flow2_action', 'send_rep_notification')}

IMPORTANT INSTRUCTIONS:
  - The summary_text MUST be plain readable English paragraphs. NO JSON. NO code blocks.
  - If is_consumable is true, the warranty does NOT cover the part. State this clearly.
  - Include the confidence percentages (confidence_pct) in paragraph 2.
  - Include the secondary part in paragraph 2 and in next_steps if one exists.
  - If approval_decision is auto_approved, say "Auto-approved by system — total cost under $50 threshold. Teams notification will be sent to rep via Flow 2."
  - If approval_decision is pending_manager_approval, say "Pending manager approval — manager notified via Flow 2. Rep will receive Teams update once approved."
  - NEVER mention sending Teams messages yourself. Flow 2 handles all notifications.
  - Include detailed troubleshooting steps in next_steps (button hold durations, flush times, test procedures).

REMINDER: Do NOT send any Teams webhooks. Only call send_case_summary.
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

        # Sentence 1: Who/What/Where (under 25 words)
        conf_str = f" ({confidence_pct})" if confidence_pct else ""
        s1 = f"{customer} ({location}) reports {symptoms or issue} on {product} serial {serial}, installed {intake_result.get('install_date', 'date unknown')}."

        # Sentence 2: Diagnosis + parts (under 30 words)
        warranty_tag = "consumable — not covered" if is_consumable else ("warranty covered" if warranty_status == "eligible" else "check warranty")
        s2 = f"{confidence_pct or confidence} likely {likely_cause} — replace {part_num} (${part_price}, {warranty_tag})"
        if sec_part and sec_num:
            s2 += f"; inspect {sec_num} (${sec_price}) as secondary."
        else:
            s2 += "."

        # Sentence 3: Approval + case ID only
        case_id_str = sar.get("case_id", "unknown")
        if approval_decision == "auto_approved":
            s3 = f"Auto-approved (${total_cost:.2f} under ${APPROVAL_THRESHOLD_USD:.0f}) — Case {case_id_str} ready for dispatch."
        else:
            s3 = f"Pending manager approval (${total_cost:.2f} over ${APPROVAL_THRESHOLD_USD:.0f}) — Case {case_id_str} awaiting Teams response."

        summary = f"{s1} {s2} {s3}"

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

        # Build approval outcome — reference Flow 2 explicitly
        if approval_decision == "auto_approved":
            a_outcome = (
                f"Auto-approved by system — total cost ${total_cost:.2f} under "
                f"${APPROVAL_THRESHOLD_USD:.0f} threshold. "
                f"Flow 2 will send Teams notification to rep."
            )
        else:
            a_outcome = (
                f"Pending manager approval — total cost ${total_cost:.2f} exceeds "
                f"${APPROVAL_THRESHOLD_USD:.0f}. "
                f"Flow 2 has sent manager approval request. "
                f"Rep will receive Teams update once approved."
            )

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
            "teams_sent": False,  # Always False — Flow 2 handles Teams
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "note": "Teams notifications handled by Flow 2 (triggered by SQL INSERT/UPDATE).",
        }

    # ----------------------------------------------------------------
    # GUARANTEED FIELD STAMP
    # Always overwrite these fields from intake_result — the authoritative
    # source. The agent may return None / empty for these if its tool call
    # JSON was partially parsed, or the framework returned tool-call args
    # instead of tool return value. intake_result is always populated by
    # Agent 1 and must be trusted over whatever Agent 7 echoed back.
    # ----------------------------------------------------------------
    result["priority"] = (
        intake_result.get("priority")
        or intake_result.get("urgency")
        or case_record.get("priority")
        or "medium"
    )
    result["customer_name"] = (
        intake_result.get("customer_name")
        or intake_result.get("customer")
        or case_record.get("customer_name")
        or "Unknown Customer"
    )
    result["customer_location"] = (
        intake_result.get("customer_location")
        or intake_result.get("location")
        or case_record.get("customer_location")
        or "Unknown Location"
    )
    result["case_id"] = (
        result.get("case_id")
        or case_record.get("case_id")
        or "unknown"
    )
    result["case_status"] = (
        result.get("case_status")
        or case_record.get("case_status")
        or "pending"
    )
    # Ensure teams_sent is always False — this agent never sends Teams
    result["teams_sent"] = False

    print(
        f"  CommunicationAgent -> Summary generated | "
        f"Customer: {result['customer_name']} | "
        f"Priority: {result['priority']} | "
        f"Teams notifications: handled by Flow 2"
    )
    return result