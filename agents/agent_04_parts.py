"""
AGENT 04 - PARTS RECOMMENDATION AGENT
Searches RAG for part numbers, prices, availability.
All data comes from Azure AI Search — nothing hardcoded.
"""

import json
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client
from .search_helper import search_azure_index, SEARCH_INDEX_JSON, SEARCH_INDEX_PDF

load_dotenv(override=False)

APPROVAL_THRESHOLD_USD = 150.00


def _get_parts_context(product_category, symptoms, known_part_number):
    if known_part_number and known_part_number.lower() not in ["unknown", "none", ""]:
        query = f"part {known_part_number} {product_category} price availability secondary part"
    else:
        query = f"{product_category} {symptoms} replacement part repair kit secondary part"
    json_chunks = search_azure_index(query, SEARCH_INDEX_JSON, top=5)
    pdf_chunks  = search_azure_index(query, SEARCH_INDEX_PDF, top=5)
    parts = []
    for i, doc in enumerate(json_chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            parts.append(f"[Parts Data {i}]\n{t}")
    for i, doc in enumerate(pdf_chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            parts.append(f"[Parts Catalog {i}]\n{t}")
    return "\n\n".join(parts)


@tool(approval_mode="never_require")
def recommend_part(
    product_category: Annotated[str, Field(description="Product type e.g. bottle_filling_station")],
    symptoms: Annotated[str, Field(description="Comma-separated symptoms")],
    issue_type: Annotated[str, Field(description="troubleshooting | part_replacement | warranty_claim")],
    known_part_number: Annotated[str, Field(description="Part number from Knowledge Agent or unknown")],
) -> str:
    """Recommend a replacement part from the Zurn Elkay parts catalog."""
    context = _get_parts_context(product_category, symptoms, known_part_number)
    if context:
        print(f"  RAG SOURCE (Parts): Azure AI Search")
        return json.dumps({
            "found": True,
            "source": "azure_ai_search",
            "product_category": product_category,
            "symptoms_reported": symptoms,
            "known_part_number": known_part_number,
            "approval_threshold_usd": APPROVAL_THRESHOLD_USD,
            "search_context": context,
        })
    print(f"  WARNING: No parts data found in Azure Search")
    return json.dumps({
        "found": False,
        "source": "none",
        "product_category": product_category,
        "confidence": "low",
        "approval_needed": True,
        "approval_reason": "No parts data found. Manual review required.",
    })


def create_parts_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-PartsAgent",
        instructions=f"""
You are the Parts Recommendation Agent for Zurn Elkay Smart Service.
Always call recommend_part first. Never guess part numbers.

The tool returns a "search_context" field containing parts catalog data,
issue-to-part mappings, pricing, and availability from the Zurn Elkay database.

You MUST read search_context carefully and extract:

  PRIMARY PART — part_number, part_name, unit_price_usd, in_stock, is_consumable.
    Read all values from the RAG data. Match each part number to its exact price row.

  SECONDARY PART — secondary_part_number, secondary_part_name, secondary_unit_price_usd.
    The RAG data often lists primary AND secondary parts per symptom. Always include
    the secondary part if the context mentions one.

  CONFIDENCE — use percentages from the RAG data if provided.

  APPROVAL — approval_needed = true if price > ${APPROVAL_THRESHOLD_USD:.0f} or out of stock.

Use ONLY information from search_context. Do NOT invent part numbers or prices.

Return ONLY valid JSON:
{{
  "part_number": "from context",
  "part_name": "description",
  "unit_price_usd": 0,
  "in_stock": true,
  "lead_time_days": 0,
  "install_difficulty": "easy",
  "install_by": "technician",
  "is_consumable": false,
  "secondary_part_number": "number or null",
  "secondary_part_name": "name or null",
  "secondary_unit_price_usd": 0,
  "secondary_in_stock": true,
  "confidence": "high",
  "confidence_pct": "from context",
  "approval_needed": false,
  "approval_reason": "...",
  "notes": "..."
}}
""",
        tools=[recommend_part],
    )


async def run_parts_agent(agent, intake_result, knowledge_result=None):
    kr = knowledge_result or {}
    known_part = "unknown"
    if kr.get("parts_needed") and kr.get("part_number"):
        known_part = kr["part_number"]
    msg = (
        f"Product category: {intake_result.get('product_category', 'unknown')}\n"
        f"Symptoms: {', '.join(intake_result.get('symptoms', []))}\n"
        f"Issue type: {intake_result.get('issue_type', 'troubleshooting')}\n"
        f"Known part number: {known_part}\n\n"
        "Search the parts catalog and recommend the correct replacement part.\n"
        "Include secondary parts if the RAG data lists them for this symptom.\n"
        "Return your answer as JSON only."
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
        result["found"] = True
    except (json.JSONDecodeError, IndexError):
        print(f"  WARNING: PartsAgent returned non-JSON")
        result = {
            "found": False,
            "part_number": known_part if known_part != "unknown" else None,
            "part_name": None,
            "unit_price_usd": 0,
            "in_stock": False,
            "is_consumable": False,
            "secondary_part_number": None,
            "secondary_part_name": None,
            "secondary_unit_price_usd": 0,
            "confidence": "low",
            "confidence_pct": "unknown",
            "approval_needed": True,
            "approval_reason": "Manual review needed.",
        }

    print(f"  PartsAgent -> {result.get('part_number', '?')} | "
          f"${result.get('unit_price_usd', 0)} | "
          f"secondary: {result.get('secondary_part_number', 'none')} | "
          f"{result.get('confidence', '?')}")
    return result