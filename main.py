"""
ZURN ELKAY SMART SERVICE - FastAPI HTTP Wrapper
Azure Container Apps Deployment
"""

import asyncio
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv

from orchestrator import run_workflow

load_dotenv()

APPROVAL_THRESHOLD_USD = 150.00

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
    if value and str(value).strip().upper() not in ("N/A", "NONE", "UNKNOWN", ""):
        return str(value).strip()
    return fallback


def _format_as_text(result: dict) -> str:
    next_steps = result.get("next_steps", [])
    if isinstance(next_steps, list):
        steps_text = "\n".join(f"  {i}. {s}" for i, s in enumerate(next_steps, 1))
    else:
        steps_text = str(next_steps)

    approval_decision = result.get("_approval_decision", "auto_approved")
    total_cost        = result.get("_total_cost", 0.0)
    priority          = _safe(result.get("priority"), "medium").upper()
    customer_name     = _safe(result.get("customer_name"), "Unknown Customer")
    customer_loc      = _safe(result.get("customer_location"), "Unknown Location")
    case_id           = _safe(result.get("case_id"), "N/A")

    if approval_decision == "auto_approved":
        status_display = "READY_FOR_DISPATCH"
    else:
        status_display = "PENDING MANAGER APPROVAL"

    return (
        f"CASE ID: {case_id}\n"
        f"STATUS: {status_display}\n"
        f"PRIORITY: {priority}\n"
        f"CUSTOMER: {customer_name}\n"
        f"LOCATION: {customer_loc}\n"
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

    try:
        result = await asyncio.wait_for(run_workflow(user_message), timeout=120.0)
    except asyncio.TimeoutError:
        return "Your request is being processed. Please try again in 30 seconds."

    if not result:
        raise HTTPException(status_code=500, detail="Agent workflow failed.")

    return _format_as_text(result)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)