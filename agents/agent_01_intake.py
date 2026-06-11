"""
================================================================
AGENT 01 - INTAKE AGENT
Microsoft Agent Framework + Azure OpenAI (Credential Auth via DefaultAzureCredential)
================================================================
"""

import json
import uuid
from typing import Annotated

from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field

from .client import get_client

load_dotenv(override=False)

routing_decision: dict = {}


@tool(approval_mode="never_require")
def classify_service_request(
    product_category: Annotated[str, Field(description="Product type: bottle_filling_station | drinking_fountain | flush_valve | sensor_faucet | sensor | other")],
    serial_number: Annotated[str, Field(description="Serial number or unknown")],
    customer_name: Annotated[str, Field(description="Customer full name or unknown")],
    customer_location: Annotated[str, Field(description="Building/floor/room or unknown")],
    issue_summary: Annotated[str, Field(description="One sentence: product + symptoms + purchase/install date if mentioned")],
    issue_type: Annotated[str, Field(description="troubleshooting | warranty_claim | part_replacement | service_visit | escalation | general_inquiry")],
    symptoms: Annotated[str, Field(description="Comma-separated symptoms e.g. red_filter_light,low_water_flow,led_blinking_2x,sensor_not_activating")],
    priority: Annotated[str, Field(description="critical | high | medium | low")],
    warranty_mentioned: Annotated[str, Field(description="true if serial/purchase date/warranty mentioned else false")],
    next_agents: Annotated[str, Field(description="Comma-separated agents to invoke next")],
) -> str:
    """Classify and structure the incoming Zurn Elkay service request."""
    case_ref = f"CASE-{uuid.uuid4().hex[:8].upper()}"
    symptoms_list = [s.strip() for s in symptoms.split(",") if s.strip()]
    next_agents_list = [a.strip() for a in next_agents.split(",") if a.strip()]
    warranty_bool = str(warranty_mentioned).lower() in ["true", "yes", "1"]

    # Extract purchase date from issue_summary if mentioned
    purchase_date = "unknown"
    summary_lower = issue_summary.lower()

    # Check for month + year patterns first (e.g. "February 2023")
    for keyword in ["january", "february", "march", "april", "may", "june",
                    "july", "august", "september", "october", "november", "december"]:
        if keyword in summary_lower:
            idx = summary_lower.find(keyword)
            purchase_date = issue_summary[idx:idx+15].strip()
            break

    # If no month found, check for year-only patterns (e.g. "since 2018", "in 2020", "purchased 2019")
    if purchase_date == "unknown":
        import re
        year_match = re.search(r'(?:since|in|from|purchased|bought|installed)\s*(20[1-2]\d)', summary_lower)
        if year_match:
            purchase_date = year_match.group(1)
        else:
            # Last resort: look for any standalone 4-digit year between 2010-2029
            year_match = re.search(r'\b(20[1-2]\d)\b', summary_lower)
            if year_match:
                purchase_date = year_match.group(1)

    classification = {
        "case_reference": case_ref,
        "product_category": product_category,
        "serial_number": serial_number,
        "customer_name": customer_name,
        "customer_location": customer_location,
        "issue_summary": issue_summary,
        "issue_type": issue_type,
        "symptoms": symptoms_list,
        "priority": priority,
        "warranty_mentioned": warranty_bool,
        "purchase_date": purchase_date,
        "next_agents": next_agents_list,
    }
    routing_decision.clear()
    routing_decision.update(classification)
    return json.dumps({"status": "classified", "case_reference": case_ref, "routing": next_agents_list})


def create_intake_agent():
    return Agent(
        client=get_client(),
        name="ZurnElkay-IntakeAgent",
        instructions="""
You are the Intake Agent for Zurn Elkay Smart Service Resolution System.
Zurn Elkay manufactures: drinking fountains, bottle filling stations,
flush valves, sensor faucets, and water products.

YOUR ONLY JOB: Call classify_service_request with ALL extracted details.
Never reply in plain text. Always call the function immediately.

PRODUCT CATEGORY — use exactly one of:
  bottle_filling_station  → ezH2O, EZH2O Liv, SwirlFlo, LZSTL, LZS series
  drinking_fountain       → LRPB, EZS, refrigerated or non-refrigerated
  flush_valve             → ZER6000, ZER6200, AquaFlush
  sensor_faucet           → AquaSense, Z6913, Z6920, Z6930
  sensor                  → standalone sensor, LED blinking, phantom activation
  other                   → anything else

SYMPTOMS — comma-separated lowercase_with_underscores. Include LED patterns:
  red_filter_light, low_water_flow, dark_display, no_water, continuous_running,
  phantom_flushes, compressor_noise, water_not_cold, sensor_not_activating,
  led_blinking_1x, led_blinking_2x, led_blinking_3x, led_continuous_red,
  water_wont_shut_off, short_flow_time, weak_stream

ISSUE SUMMARY — one sentence including product, symptoms, AND purchase/install date if mentioned.
  Example: "Flush valve ZER6000-2023-77412 LED blinking 2x every 2 seconds, installed February 2023"

PRIORITY (be strict — do NOT over-escalate):
  critical → ONLY for: no water across entire floor/building, active flooding,
             safety risk, multiple units down simultaneously, health hazard.
             A single unit failing is NEVER critical.
  high     → single unit completely non-functional: sensor dead, no display,
             no power, solenoid failed, no water from one unit
  medium   → partial loss: filter warning, reduced flow, intermittent issues,
             noise, temperature problems, slow drainage
  low      → minor: cosmetic damage, counter reset, general questions

  IMPORTANT: A single bottle filling station or fountain not working = HIGH not CRITICAL.
  Critical means building-wide or safety emergency only.

WARRANTY — set true if serial number given, purchase/install date mentioned,
  or words like "warranty", "bought", "installed", "purchased" appear.

ROUTING — next_agents MUST always include:
  service_action_agent, communication_agent

ADD knowledge_agent  → always (for any product issue)
ADD warranty_agent   → if serial given OR purchase/install date mentioned
ADD parts_agent      → if physical component failure suspected
ADD approval_agent   → if priority high/critical OR warranty_claim OR parts needed
""",
        tools=[classify_service_request],
    )


async def run_intake_agent(agent: Agent, user_message: str) -> dict:
    await agent.run(user_message)
    print(f"  IntakeAgent -> {routing_decision.get('product_category')} | "
          f"{routing_decision.get('issue_type')} | "
          f"{routing_decision.get('priority', '').upper()}")
    print(f"     Case   : {routing_decision.get('case_reference')}")
    print(f"     Serial : {routing_decision.get('serial_number')}")
    print(f"     Date   : {routing_decision.get('purchase_date')}")
    print(f"     Route  : {', '.join(routing_decision.get('next_agents', []))}")
    return dict(routing_decision)