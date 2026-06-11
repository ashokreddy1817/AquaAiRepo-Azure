"""
================================================================
ZURN ELKAY SMART SERVICE - ORCHESTRATOR
Microsoft Agent Framework + Azure OpenAI (Credential Auth via DefaultAzureCredential)

FIX: Warranty agent now receives part/cost info.
     Approval uses cost threshold ($150) not just priority.
     Secondary parts flow through entire pipeline.
================================================================
"""

import asyncio
import json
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

APPROVAL_THRESHOLD_USD = 150.00


async def run_workflow(user_message: str) -> dict:
    print("\n" + "=" * 60)
    print("  ZURN ELKAY SMART SERVICE - MAF WORKFLOW")
    print("=" * 60)
    print(f"\n  Request: {user_message[:80]}...")
    print("=" * 60)

    print("\n  Creating agents...")
    intake_agent         = create_intake_agent()
    knowledge_agent      = create_knowledge_agent()
    warranty_agent       = create_warranty_agent()
    parts_agent          = create_parts_agent()
    service_action_agent = create_service_action_agent()
    approval_agent       = create_approval_agent()
    communication_agent  = create_communication_agent()
    print("  All 7 agents ready\n")

    # STEP 1 - Intake
    print("[1/7] Intake Agent")
    print("-" * 60)
    intake_result = await run_intake_agent(intake_agent, user_message)
    if not intake_result:
        print("  Intake failed - aborting")
        return {}

    # STEP 2 - Knowledge + Parts (concurrent first pass)
    print("\n[2-3/7] Knowledge + Parts (concurrent)")
    print("-" * 60)
    next_agents = intake_result.get("next_agents", [])

    tasks = {}
    if "knowledge_agent" in next_agents:
        tasks["knowledge"] = run_knowledge_agent(knowledge_agent, intake_result)
    if "parts_agent" in next_agents:
        tasks["parts"] = run_parts_agent(parts_agent, intake_result, None)

    results = {}
    if tasks:
        task_results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for key, result in zip(tasks.keys(), task_results):
            if isinstance(result, Exception):
                print(f"  WARNING: {key} agent failed: {result}")
                results[key] = {}
            else:
                results[key] = result

    knowledge_result = results.get("knowledge") or {}
    parts_result     = results.get("parts")     or {}

    if knowledge_result.get("parts_needed") and not parts_result:
        parts_result = await run_parts_agent(parts_agent, intake_result, knowledge_result)

    if (knowledge_result.get("part_number")
            and parts_result.get("part_number") != knowledge_result.get("part_number")):
        parts_result = await run_parts_agent(parts_agent, intake_result, knowledge_result)

    # STEP 3 - Warranty (now runs AFTER knowledge+parts so it has part/cost info)
    print("\n[4/7] Warranty Agent")
    print("-" * 60)
    warranty_result = {}
    if "warranty_agent" in next_agents:
        # Enrich intake_result with part info for warranty check
        enriched_intake = dict(intake_result)
        enriched_intake["part_number"] = parts_result.get("part_number", knowledge_result.get("part_number", "unknown"))
        enriched_intake["estimated_cost"] = parts_result.get("unit_price_usd", 0)
        enriched_intake["is_consumable"] = knowledge_result.get("is_consumable", parts_result.get("is_consumable", False))
        enriched_intake["secondary_part_number"] = parts_result.get("secondary_part_number", knowledge_result.get("secondary_part_number", "unknown"))
        warranty_result = await run_warranty_agent(warranty_agent, enriched_intake)
    else:
        print("  WarrantyAgent -> SKIPPED")

    # STEP 4 - Service Action
    print("\n[5/7] Service Action Agent")
    print("-" * 60)
    case_record = await run_service_action_agent(
        service_action_agent, intake_result,
        knowledge_result, warranty_result, parts_result,
    )
    if not case_record:
        print("  Service Action failed - aborting")
        return {}

    # STEP 5 - Approval (respects cost threshold)
    print("\n[6/7] Approval Agent")
    print("-" * 60)
    # Calculate total cost for threshold check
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
        approval_result = await run_approval_agent(approval_agent, case_record, parts_result)
    else:
        # Auto-approve: cost under threshold
        approval_result = {
            "approval_decision": "auto_approved",
            "decided_by": "system",
            "trigger_sent": False,
            "comments": f"Auto-approved by system. Total part cost ${total_cost:.2f} is under ${APPROVAL_THRESHOLD_USD:.0f} threshold.",
        }
        print(f"  ApprovalAgent -> AUTO_APPROVED by system (${total_cost:.2f} < ${APPROVAL_THRESHOLD_USD:.0f})")

    # STEP 6 - Communication
    print("\n[7/7] Communication Agent")
    print("-" * 60)
    communication_result = await run_communication_agent(
        communication_agent, intake_result,
        knowledge_result, warranty_result, parts_result,
        case_record, approval_result,
    )
    if not communication_result:
        print("  Communication failed")
        return {}

    print("\n" + "=" * 60)
    print(f"  WORKFLOW COMPLETE - Case: {case_record.get('case_id')}")
    print("=" * 60 + "\n")

    return communication_result