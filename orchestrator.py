"""
================================================================
ZURN ELKAY SMART SERVICE - ORCHESTRATOR
Microsoft Agent Framework + Azure AI Foundry

Flow: Intake → Knowledge → Parts → Warranty → Service Action → Approval → Communication
Cases saved to Azure SQL. Flow 2 handles all Teams notifications and manager emails.
================================================================
"""

import asyncio
import random
from dotenv import load_dotenv

from agents.agent_01_intake import create_intake_agent, run_intake_agent
from agents.agent_02_knowledge import create_knowledge_agent, run_knowledge_agent
from agents.agent_03_warranty import create_warranty_agent, run_warranty_agent
from agents.agent_04_parts import create_parts_agent, run_parts_agent
from agents.agent_05_service_action import create_service_action_agent, run_service_action_agent
from agents.agent_06_07_approval_communication import (
    create_approval_agent, run_approval_agent,
    create_communication_agent, run_communication_agent,
)

load_dotenv()

APPROVAL_THRESHOLD_USD = 50.00


async def retry_with_backoff(func, *args, max_retries=3, **kwargs):
    """Retry agent calls with exponential backoff on rate limits (429)."""
    for attempt in range(max_retries):
        try:
            return await func(*args, **kwargs)
        except Exception as e:
            error_str = str(e).lower()
            if "429" in str(e) or "rate_limit" in error_str or "too many requests" in error_str:
                wait = (2 ** attempt) + random.uniform(0.5, 1.5)
                print(f"  WARNING: Rate limited. Retrying in {wait:.1f}s ({attempt + 1}/{max_retries})")
                await asyncio.sleep(wait)
            else:
                raise
    return await func(*args, **kwargs)


async def run_workflow(user_message: str) -> dict:

    intake_agent         = create_intake_agent()
    knowledge_agent      = create_knowledge_agent()
    warranty_agent       = create_warranty_agent()
    parts_agent          = create_parts_agent()
    service_action_agent = create_service_action_agent()
    approval_agent       = create_approval_agent()
    communication_agent  = create_communication_agent()

    # Step 1 — Intake
    intake_result = await retry_with_backoff(run_intake_agent, intake_agent, user_message)
    if not intake_result:
        print("  ERROR: Intake agent failed")
        return {}

    await asyncio.sleep(1)

    # Step 2 — Knowledge
    next_agents = intake_result.get("next_agents", [])
    knowledge_result = {}
    if "knowledge_agent" in next_agents:
        knowledge_result = await retry_with_backoff(
            run_knowledge_agent, knowledge_agent, intake_result
        )

    await asyncio.sleep(1)

    # Step 3 — Parts (sequential after Knowledge for correct series matching)
    parts_result = {}
    if "parts_agent" in next_agents or knowledge_result.get("parts_needed"):
        parts_result = await retry_with_backoff(
            run_parts_agent, parts_agent, intake_result, knowledge_result
        )

    await asyncio.sleep(1)

    # Step 4 — Warranty
    warranty_result = {}
    if "warranty_agent" in next_agents:
        enriched_intake = dict(intake_result)
        enriched_intake["part_number"] = parts_result.get(
            "part_number", knowledge_result.get("part_number", "unknown")
        )
        enriched_intake["estimated_cost"] = parts_result.get("unit_price_usd", 0)
        enriched_intake["is_consumable"] = knowledge_result.get(
            "is_consumable", parts_result.get("is_consumable", False)
        )
        enriched_intake["secondary_part_number"] = parts_result.get(
            "secondary_part_number",
            knowledge_result.get("secondary_part_number", "unknown")
        )
        warranty_result = await retry_with_backoff(
            run_warranty_agent, warranty_agent, enriched_intake
        )

    await asyncio.sleep(1)

    # Step 5 — Service Action (saves case to Azure SQL)
    case_record = await retry_with_backoff(
        run_service_action_agent, service_action_agent,
        intake_result, knowledge_result, warranty_result, parts_result,
    )
    if not case_record:
        print("  ERROR: Service Action agent failed")
        return {}

    await asyncio.sleep(1)

    # Step 6 — Approval
    try:
        primary_cost = float(parts_result.get("unit_price_usd", 0))
    except (ValueError, TypeError):
        primary_cost = 0.0
    try:
        secondary_cost = float(parts_result.get("secondary_unit_price_usd", 0))
    except (ValueError, TypeError):
        secondary_cost = 0.0
    total_cost = primary_cost + secondary_cost

    if total_cost >= APPROVAL_THRESHOLD_USD and (
        "approval_agent" in next_agents or case_record.get("approval_required")
    ):
        approval_result = await retry_with_backoff(
            run_approval_agent, approval_agent, case_record, parts_result
        )
    else:
        approval_result = {
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "trigger_sent": False,
            "comments": (
                f"Auto-approved. Total cost ${total_cost:.2f} "
                f"under ${APPROVAL_THRESHOLD_USD:.0f} threshold."
            ),
            "flow2_action": "send_rep_notification",
        }

    await asyncio.sleep(1)

    # Step 7 — Communication (builds plain-text summary for Power App)
    communication_result = await retry_with_backoff(
        run_communication_agent, communication_agent,
        intake_result, knowledge_result, warranty_result, parts_result,
        case_record, approval_result,
    )
    if not communication_result:
        print("  ERROR: Communication agent failed")
        return {}

    communication_result["_approval_decision"] = approval_result.get("approval_decision", "auto_approved")
    communication_result["_total_cost"] = total_cost
    communication_result["_flow2_action"] = approval_result.get("flow2_action", "send_rep_notification")

    print(f"  COMPLETE: {case_record.get('case_id')} | {approval_result.get('approval_decision', '?').upper()} | ${total_cost:.2f}")

    return communication_result