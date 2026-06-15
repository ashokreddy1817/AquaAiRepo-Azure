"""
================================================================
ZURN ELKAY SMART SERVICE - FastAPI HTTP Wrapper
Azure Container Apps Deployment

Response format to Power App (plain text via Flow 1):

  cost < $50:
    STATUS: READY_FOR_DISPATCH
    Auto-approved — total cost $XX.XX under $50 threshold.
    Teams confirmation will be sent by Flow 2.
    [full summary below]

  cost >= $50:
    STATUS: PENDING MANAGER APPROVAL
    Waiting for manager — total cost $XX.XX exceeds $50 threshold.
    Flow 2 has sent manager approval request. Rep will receive Teams update.
    [full summary below]
================================================================
"""

import asyncio
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv

from orchestrator import run_workflow

load_dotenv()

APPROVAL_THRESHOLD_USD = 50.00

app = FastAPI(
    title="Zurn Elkay Smart Service Agent API",
    description="7-Agent MAF Service Resolution System",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ServiceRequest(BaseModel):
    message: str


def _safe(value, fallback="N/A") -> str:
    """Return value if it's a non-empty, non-None, non-'N/A' string, else fallback."""
    if value and str(value).strip().upper() not in ("N/A", "NONE", "UNKNOWN", ""):
        return str(value).strip()
    return fallback


def _format_as_text(result: dict) -> str:
    """
    Format the agent result as plain text for Power App display.

    The status line is determined by the approval_decision:
      - auto_approved            → STATUS: READY_FOR_DISPATCH
      - pending_manager_approval → STATUS: PENDING MANAGER APPROVAL

    Teams notifications and manager emails are handled by Flow 2,
    NOT by this response. This is purely for the Power App UI display.
    """
    next_steps = result.get("next_steps", [])
    if isinstance(next_steps, list):
        steps_text = "\n".join(f"  {i}. {s}" for i, s in enumerate(next_steps, 1))
    else:
        steps_text = str(next_steps)

    approval_decision = result.get("_approval_decision", "auto_approved")
    total_cost = result.get("_total_cost", 0.0)

    priority      = _safe(result.get("priority"), "medium").upper()
    customer_name = _safe(result.get("customer_name"), "Unknown Customer")
    customer_loc  = _safe(result.get("customer_location"), "Unknown Location")
    case_id       = _safe(result.get("case_id"), "N/A")
    case_status   = _safe(result.get("case_status"), "pending").replace("_", " ").upper()

    # Power App status line — matches what Flow 2 also reads from SQL
    if approval_decision == "auto_approved":
        status_line = "STATUS: READY_FOR_DISPATCH"
        approval_line = (
            f"Auto-approved — total cost ${total_cost:.2f} is under "
            f"${APPROVAL_THRESHOLD_USD:.0f} threshold.\n"
            f"Teams confirmation will be sent to rep by Flow 2."
        )
    else:
        status_line = "STATUS: PENDING MANAGER APPROVAL"
        approval_line = (
            f"Waiting for manager approval — total cost ${total_cost:.2f} exceeds "
            f"${APPROVAL_THRESHOLD_USD:.0f} threshold.\n"
            f"Flow 2 has sent manager approval request. "
            f"Rep will receive Teams notification once approved."
        )

    return (
        f"CASE ID: {case_id}\n"
        f"{status_line}\n"
        f"CASE STATUS: {case_status}\n"
        f"PRIORITY: {priority}\n"
        f"CUSTOMER: {customer_name}\n"
        f"LOCATION: {customer_loc}\n"
        f"\n{approval_line}\n"
        f"\n{'='*50}\n"
        f"SUMMARY\n{'='*50}\n"
        f"{result.get('summary_text', 'No summary available.')}\n"
        f"\n{'='*50}\n"
        f"WARRANTY: {result.get('warranty_outcome', 'Not checked')}\n"
        f"PARTS: {result.get('parts_outcome', 'None recommended')}\n"
        f"APPROVAL: {result.get('approval_outcome', 'N/A')}\n"
        f"\n{'='*50}\n"
        f"NEXT STEPS\n{'='*50}\n"
        f"{steps_text}\n"
    )


@app.get("/")
def health():
    return {"status": "ok", "service": "Zurn Elkay Smart Service Agent API", "agents": 7}


@app.post("/service-agent", response_class=PlainTextResponse)
async def service_agent(request: ServiceRequest):
    user_message = request.message.strip()

    if not user_message:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    print(f"\n  API Request: {user_message[:100]}...")

    try:
        result = await asyncio.wait_for(run_workflow(user_message), timeout=100.0)
    except asyncio.TimeoutError:
        return "Your request is being processed. Please try again in 30 seconds."

    if not result:
        raise HTTPException(status_code=500, detail="Agent workflow failed.")

    return _format_as_text(result)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)