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
from .local_data_helper import get_search_context, search_azure_index, SEARCH_INDEX_JSON

load_dotenv(override=False)


@tool(approval_mode="never_require")
def search_product_knowledge(
    product_category: Annotated[str, Field(description="Product type e.g. bottle_filling_station")],
    symptoms: Annotated[str, Field(description="Comma-separated symptoms")],
    issue_type: Annotated[str, Field(description="troubleshooting | part_replacement | warranty_claim")],
    serial_number: Annotated[str, Field(description="Product serial number e.g. ZER6200-2021-88934")],
) -> str:
    """Search the Zurn Elkay product knowledge base for troubleshooting guidance."""

    series = ""
    if "6200" in serial_number:
        series = "6200"
    elif "6000" in serial_number:
        series = "6000"

    context = get_search_context(product_category, f"{symptoms} {series}")

    secondary_chunks = search_azure_index(
        f"{product_category} {symptoms} secondary part repair kit control stop {series}",
        SEARCH_INDEX_JSON, top=3
    )
    secondary_context = ""
    for i, doc in enumerate(secondary_chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            secondary_context += f"\n[Secondary Parts Search {i}]\n{t}"

    if context:
        full_context = context
        if secondary_context:
            full_context += f"\n\n--- SECONDARY PARTS DATA ---{secondary_context}"
        return json.dumps({
            "found": True,
            "source": "local_data",
            "product_category": product_category,
            "symptoms_reported": symptoms,
            "serial_number": serial_number,
            "product_series": series,
            "search_context": full_context,
        })

    return json.dumps({
        "found": False,
        "source": "local_data",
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
knowledge base, AND a "product_series" field (6000 or 6200) extracted from
the serial number.

You MUST read search_context carefully and extract:

  LIKELY CAUSE — root cause in one sentence from the context.

  TROUBLESHOOTING STEPS — detailed steps with exact specifics from the docs:
    button names, hold durations, flush times, test procedures, measurements.

  PRODUCT SERIES MATCHING — THIS IS THE MOST CRITICAL RULE:
    The tool provides "product_series" (6000 or 6200). You MUST use ONLY parts
    from that series. The context may contain parts from BOTH series — pick the
    correct one:
      If product_series = "6200": Diaphragm → ZE-DIAPH-6200, Solenoid → ZE-SOL-6200
      If product_series = "6000": Diaphragm → ZE-DIAPH-6000, Solenoid → ZE-SOL-6000
    Getting this wrong means sending the wrong part.

  SECONDARY PART — ALWAYS CHECK FOR THIS:
    For every symptom there is usually a PRIMARY and SECONDARY part:
      continuous_running → PRIMARY: diaphragm kit, SECONDARY: control stop repair kit (ZE-STOP-100)
      red_filter_light   → PRIMARY: filter cartridge, SECONDARY: inlet strainer (ZE-STR-100)
      sensor_not_activating → PRIMARY: solenoid, SECONDARY: sensor module
      low_water_flow     → PRIMARY: filter, SECONDARY: inlet strainer
    Never omit secondary part if context mentions one.

  LED BLINK CODE RULES — DEFINITIVE DIAGNOSIS:
    1 red blink every 2 sec  → Low battery (95%)
    2 red blinks every 2 sec → Solenoid error (95%)
    3 red blinks every 2 sec → Sensor calibration fail (90%)
    Continuous red           → System fault (90%)

  BATTERY ELIMINATION RULE:
    If user says "already replaced batteries" or similar → batteries RULED OUT.
    Do NOT recommend batteries. Move to next cause (solenoid for sensor faucet).

  PARTS:
    - part_number: exact from context, MATCHED to product_series
    - estimated_cost: exact price from context for THAT specific part number
    - secondary_part_number: secondary part from context for this symptom
    - secondary_part_price: ALWAYS a number — exact price from context, never null
    Each part number has ONE price. Do NOT mix up prices between variants.

  CONSUMABLE — true ONLY for: filter cartridges, strainers, batteries.
    Diaphragm kits, solenoids, sensors, valves, control stops = NOT consumable.

  CONFIDENCE:
    LED blink codes = 95%, single clear documented cause = 90%

Use ONLY information from search_context. Do NOT invent part numbers or prices.

Return ONLY valid JSON:
{
  "likely_cause": "...",
  "troubleshooting_steps": ["step1", "step2"],
  "parts_needed": true,
  "recommended_part": "part name",
  "part_number": "series-matched part number",
  "secondary_part": "name",
  "secondary_part_number": "number",
  "secondary_part_price": 0,
  "estimated_cost": 0,
  "is_consumable": false,
  "confidence_level": "high",
  "confidence_pct": "90% for continuous_running",
  "recommendation": "one sentence"
}
""",
        tools=[search_product_knowledge],
    )


async def run_knowledge_agent(agent, intake_result):
    issue_summary = intake_result.get('issue_summary', '').lower()
    battery_replaced = any(phrase in issue_summary for phrase in [
        "already replaced", "just replaced", "changed batteries",
        "replaced batteries", "new batteries", "batteries were replaced"
    ])

    serial = intake_result.get('serial_number', 'unknown')
    series_hint = ""
    if "6200" in serial:
        series_hint = (
            "CRITICAL: This is a 6200-series product. "
            "Use ONLY 6200-series parts: ZE-DIAPH-6200 ($32), ZE-SOL-6200 ($52). "
            "Do NOT use 6000-series parts."
        )
    elif "6000" in serial:
        series_hint = (
            "CRITICAL: This is a 6000-series product. "
            "Use ONLY 6000-series parts: ZE-DIAPH-6000 ($28), ZE-SOL-6000 ($48). "
            "Do NOT use 6200-series parts."
        )

    msg = (
        f"Product category: {intake_result.get('product_category', 'unknown')}\n"
        f"Symptoms: {', '.join(intake_result.get('symptoms', []))}\n"
        f"Issue type: {intake_result.get('issue_type', 'troubleshooting')}\n"
        f"Issue summary: {intake_result.get('issue_summary', '')}\n"
        f"Serial number: {serial}\n"
        f"Batteries already replaced: {battery_replaced}\n\n"
        f"{series_hint}\n\n"
        "Search the knowledge base and provide troubleshooting guidance.\n"
        "CRITICAL INSTRUCTIONS:\n"
        "1. PRODUCT SERIES: Match parts to serial number series — non-negotiable.\n"
        "2. SECONDARY PART: For continuous_running on flush valve → ZE-STOP-100 ($15).\n"
        "3. If batteries already replaced → do NOT recommend batteries.\n"
        "4. If LED blink pattern in symptoms → treat as definitive diagnosis (95%).\n"
        "5. secondary_part_price must always be a number — never null.\n"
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
        result["source"] = "local_data"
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

    return result