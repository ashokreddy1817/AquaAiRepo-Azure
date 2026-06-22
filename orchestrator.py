"""
ZURN ELKAY SMART SERVICE - ORCHESTRATOR
Microsoft Agent Framework + Azure AI Foundry

Sequential orchestration using SequentialBuilder:
  Intake → Knowledge → Parts → Warranty → ServiceAction → Approval → Communication

Each agent receives the full conversation history from all prior agents and appends
its own response. No manual data-passing or asyncio.sleep() needed — the framework
wires the pipeline and manages context propagation automatically.
"""

import json
from dotenv import load_dotenv
from agent_framework.orchestrations import SequentialBuilder

from agents.agent_01_intake import create_intake_agent
from agents.agent_02_knowledge import create_knowledge_agent
from agents.agent_03_warranty import create_warranty_agent
from agents.agent_04_parts import create_parts_agent
from agents.agent_05_service_action import create_service_action_agent
from agents.agent_06_07_approval_communication import (
    create_approval_agent,
    create_communication_agent,
)

load_dotenv()


def _build_sequential_workflow():
    """
    Build the 7-agent sequential workflow once.
    SequentialBuilder wires participants in order:
      each agent sees the full conversation (prior messages + all prior agent responses)
      and appends its own response before passing context to the next agent.
    """
    intake_agent         = create_intake_agent()
    knowledge_agent      = create_knowledge_agent()
    parts_agent          = create_parts_agent()
    warranty_agent       = create_warranty_agent()
    service_action_agent = create_service_action_agent()
    approval_agent       = create_approval_agent()
    communication_agent  = create_communication_agent()

    workflow = SequentialBuilder(
        participants=[
            intake_agent,       # Step 1: classify request, extract fields
            knowledge_agent,    # Step 2: troubleshooting + parts from local data
            parts_agent,        # Step 3: parts catalog lookup
            warranty_agent,     # Step 4: warranty eligibility
            service_action_agent,  # Step 5: create case record → SQL/JSON
            approval_agent,     # Step 6: approve or escalate
            communication_agent,   # Step 7: generate final structured summary
        ]
    ).build()

    return workflow


async def run_workflow(user_message: str) -> dict:
    """
    Run the sequential pipeline and return the communication agent's result dict.
    Called by main.py as a plain coroutine — no API change needed.
    """
    workflow = _build_sequential_workflow()

    # Run the sequential workflow — framework handles context propagation
    wf_result = await workflow.run(user_message)

    # The last participant (communication agent) is the default workflow output
    outputs = wf_result.get_outputs()
    if not outputs:
        print("  ERROR: Workflow produced no output")
        return {}

    # Extract text from the AgentResponse
    last_output = outputs[-1]
    raw = last_output.text.strip() if hasattr(last_output, "text") else str(last_output).strip()

    # Strip markdown code fences if present
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        print(f"  WARNING: Communication agent returned non-JSON: {raw[:200]}")
        result = {"summary_text": raw, "case_status": "unknown"}

    # Derive approval display fields from case_status (used by main.py formatter)
    case_status = result.get("case_status", "ready_for_dispatch")
    result["_approval_decision"] = (
        "pending_manager_approval"
        if case_status == "pending_approval"
        else "auto_approved"
    )
    result.setdefault("_total_cost", 0.0)
    result.setdefault("_flow2_action", "send_rep_notification")

    print(f"  COMPLETE: {result.get('case_id', '?')} | {result['_approval_decision'].upper()}")
    return result
