"""
AGENT 02 - PRODUCT KNOWLEDGE AGENT
Searches RAG for troubleshooting, parts, prices.
All data comes from Azure AI Search — nothing hardcoded.
"""

import json
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client
from .search_helper import get_search_context

load_dotenv(override=False)


@tool(approval_mode="never_require")
def search_product_knowledge(
    product_category: Annotated[str, Field(description="Product type e.g. bottle_filling_station")],
    symptoms: Annotated[str, Field(description="Comma-separated symptoms")],
    issue_type: Annotated[str, Field(description="troubleshooting | part_replacement | warranty_claim")],
) -> str:
    """Search the Zurn Elkay product knowledge base for troubleshooting guidance."""
    context = get_search_context(product_category, symptoms)
    if context:
        print(f"  RAG SOURCE: Azure AI Search")
        return json.dumps({
            "found": True,
            "source": "azure_ai_search",
            "product_category": product_category,
            "symptoms_reported": symptoms,
            "search_context": context,
        })
    print(f"  WARNING: No knowledge data found in Azure Search")
    return json.dumps({
        "found": False,
        "source": "none",
        "product_category": product_category,
        "message": f"No knowledge found for {product_category}.",
    })


def create_knowledge_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-KnowledgeAgent",
        instructions="""
You are the Product Knowledge Agent for Zurn Elkay Smart Service.
Always call search_product_knowledge first. Never answer without calling it.

The tool returns a "search_context" field containing text from the Zurn Elkay
knowledge base — troubleshooting guides, parts catalogs, warranty rules, LED
error code tables, and pricing data.

You MUST read search_context carefully and extract:

  LIKELY CAUSE — root cause in one sentence from the context.
  TROUBLESHOOTING STEPS — detailed steps with exact specifics from the docs:
    button names, hold durations, flush times, test procedures, measurements.
  PARTS — part_number, estimated_cost, secondary_part_number, secondary_part_price.
    Read prices from the context tables — each part has ONE price. Do NOT mix up
    prices between similar part numbers.
  CONSUMABLE — is_consumable = true ONLY if the context identifies the part as a
    consumable (filter cartridge, strainer, battery). Read this from the RAG data.
  CONFIDENCE — use percentages from the context if provided. LED blink codes are
    definitive diagnoses (95% confidence).

Use ONLY information from search_context. Do NOT invent part numbers or prices.

Return ONLY valid JSON:
{
  "likely_cause": "...",
  "troubleshooting_steps": ["step1", "step2"],
  "parts_needed": true,
  "recommended_part": "part name",
  "part_number": "from context",
  "secondary_part": "name or null",
  "secondary_part_number": "number or null",
  "secondary_part_price": 0,
  "estimated_cost": 0,
  "is_consumable": false,
  "confidence_level": "high",
  "confidence_pct": "95% for symptom_a",
  "recommendation": "one sentence"
}
""",
        tools=[search_product_knowledge],
    )


async def run_knowledge_agent(agent, intake_result):
    msg = (
        f"Product category: {intake_result.get('product_category', 'unknown')}\n"
        f"Symptoms: {', '.join(intake_result.get('symptoms', []))}\n"
        f"Issue type: {intake_result.get('issue_type', 'troubleshooting')}\n"
        f"Issue summary: {intake_result.get('issue_summary', '')}\n"
        f"Serial number: {intake_result.get('serial_number', 'unknown')}\n\n"
        "Search the knowledge base and provide troubleshooting guidance.\n"
        "Read prices, part numbers, consumable status, and confidence from the RAG data.\n"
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
        result["source"] = "azure_ai_search"
        result["found"] = True
    except (json.JSONDecodeError, IndexError):
        print(f"  WARNING: KnowledgeAgent returned non-JSON")
        result = {
            "found": True,
            "source": "azure_ai_search",
            "likely_cause": raw[:200] if raw else "Unknown",
            "troubleshooting_steps": [],
            "parts_needed": False,
            "recommended_part": None,
            "part_number": None,
            "secondary_part": None,
            "secondary_part_number": None,
            "secondary_part_price": 0,
            "estimated_cost": 0,
            "is_consumable": False,
            "confidence_level": "medium",
            "confidence_pct": "unknown",
            "recommendation": raw[:200] if raw else "Manual assessment needed",
        }

    print(f"  KnowledgeAgent -> confidence: {result.get('confidence_level', '?')} "
          f"({result.get('confidence_pct', '?')}) | "
          f"part: {result.get('part_number', 'none')} | "
          f"consumable: {result.get('is_consumable', '?')}")
    return result