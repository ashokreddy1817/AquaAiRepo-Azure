"""
AGENT 03 - WARRANTY VALIDATION AGENT
Searches RAG for warranty rules, coverage, consumable classification.
All data comes from Azure AI Search — nothing hardcoded.
"""

import json
from datetime import date
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client
from .search_helper import get_search_context

load_dotenv(override=False)

TODAY = date.today().isoformat()
APPROVAL_THRESHOLD_USD = 150.00


@tool(approval_mode="never_require")
def validate_warranty(
    serial_number: Annotated[str, Field(description="Serial number or unknown")],
    product_category: Annotated[str, Field(description="Product type e.g. bottle_filling_station")],
    issue_type: Annotated[str, Field(description="troubleshooting | part_replacement | warranty_claim")],
    customer_name: Annotated[str, Field(description="Customer name for logging")],
    part_number: Annotated[str, Field(description="Primary part number e.g. 51300C or unknown")],
    estimated_cost: Annotated[str, Field(description="Estimated part cost in USD as string")],
    secondary_part_number: Annotated[str, Field(description="Secondary part number or unknown")],
    purchase_date: Annotated[str, Field(description="Purchase or install date or unknown")],
) -> str:
    """Validate warranty status using the knowledge base."""
    context = get_search_context(
        product_category, issue_type,
        extra_terms="warranty coverage period consumable exclusion claim rules"
    )
    if context:
        print(f"  RAG SOURCE (Warranty): Azure AI Search")
        return json.dumps({
            "found": True,
            "source": "azure_ai_search",
            "serial_number": serial_number,
            "product_category": product_category,
            "part_number": part_number,
            "secondary_part_number": secondary_part_number,
            "estimated_cost": estimated_cost,
            "purchase_date": purchase_date,
            "today": TODAY,
            "approval_threshold_usd": APPROVAL_THRESHOLD_USD,
            "search_context": context,
        })
    print(f"  WARNING: No warranty data found in Azure Search")
    return json.dumps({
        "found": False,
        "warranty_status": "needs_review",
        "decision_reason": "No warranty data available. Manual review required.",
        "approval_required": True,
    })


def create_warranty_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-WarrantyAgent",
        instructions=f"""
You are the Warranty Validation Agent for Zurn Elkay Smart Service.
Today's date is {TODAY}.
Always call validate_warranty first. Never guess warranty status.

The tool returns a "search_context" field containing warranty rules, coverage
policies, consumable exclusion rules, and warranty periods from the Zurn Elkay
knowledge base.

You MUST read search_context carefully and determine:

FOR THE PRIMARY PART:
  - Is it a consumable? Read this from the RAG data (warranty rules section).
    Consumables are NOT covered under warranty.
  - If not consumable, check warranty period from the RAG data and compare
    purchase_date to today ({TODAY}). If expired, set not_eligible.
  - If purchase_date is unknown, set needs_review.

FOR THE SECONDARY PART (if provided):
  - Evaluate it independently — same rules apply.
  - Even if the primary part is a consumable, the secondary part may still
    be a mechanical component with its own warranty status.

APPROVAL THRESHOLD:
  Under ${APPROVAL_THRESHOLD_USD:.0f} → approval_required = false (auto-approved)
  ${APPROVAL_THRESHOLD_USD:.0f}-$500 → approval_required = true (manager)
  $500+ → approval_required = true (director)

Return ONLY valid JSON:
{{
  "warranty_status": "eligible | not_eligible | needs_review",
  "warranty_type": "standard | extended | unknown",
  "warranty_period_years": 0,
  "serial_number": "...",
  "product_category": "...",
  "is_consumable": false,
  "parts_covered": true,
  "labor_covered": false,
  "covered_components": ["..."],
  "excluded_components": ["..."],
  "approval_required": false,
  "approval_threshold_usd": {APPROVAL_THRESHOLD_USD:.0f},
  "decision_reason": "...",
  "secondary_part_warranty_status": "eligible | not_eligible | needs_review | null",
  "secondary_part_warranty_reason": "... or null"
}}
""",
        tools=[validate_warranty],
    )


async def run_warranty_agent(agent, intake_result):
    purchase_date = intake_result.get("purchase_date", "unknown")
    msg = (
        f"Serial number: {intake_result.get('serial_number', 'unknown')}\n"
        f"Product category: {intake_result.get('product_category', 'unknown')}\n"
        f"Issue type: {intake_result.get('issue_type', 'troubleshooting')}\n"
        f"Customer name: {intake_result.get('customer_name', 'unknown')}\n"
        f"Purchase date: {purchase_date}\n"
        f"Primary part number: {intake_result.get('part_number', 'unknown')}\n"
        f"Secondary part number: {intake_result.get('secondary_part_number', 'unknown')}\n"
        f"Estimated cost: {intake_result.get('estimated_cost', 0)}\n"
        f"Is consumable (from knowledge agent): {intake_result.get('is_consumable', False)}\n"
        f"Today's date: {TODAY}\n\n"
        "Search the knowledge base for warranty rules.\n"
        "Determine warranty status for BOTH primary and secondary parts independently.\n"
        "Read warranty periods, consumable rules, and coverage from the RAG data.\n"
        "Return JSON only."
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
        print(f"  WARNING: WarrantyAgent returned non-JSON")
        result = {
            "warranty_status": "needs_review",
            "warranty_type": "unknown",
            "serial_number": intake_result.get("serial_number", "unknown"),
            "product_category": intake_result.get("product_category", "unknown"),
            "is_consumable": False,
            "parts_covered": False,
            "labor_covered": False,
            "covered_components": [],
            "excluded_components": [],
            "approval_required": True,
            "approval_threshold_usd": APPROVAL_THRESHOLD_USD,
            "decision_reason": "Manual review needed.",
            "secondary_part_warranty_status": None,
            "secondary_part_warranty_reason": None,
        }

    print(f"  WarrantyAgent -> {result.get('warranty_status', '?').upper()} | "
          f"Consumable: {result.get('is_consumable', '?')} | "
          f"Approval: {result.get('approval_required', '?')} | "
          f"Secondary: {result.get('secondary_part_warranty_status', 'N/A')}")
    return result