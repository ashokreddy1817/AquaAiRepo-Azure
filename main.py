"""
================================================================
ZURN ELKAY SMART SERVICE - FastAPI HTTP Wrapper
Azure Container Apps Deployment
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


def _format_as_text(result: dict) -> str:
    next_steps = result.get("next_steps", [])
    if isinstance(next_steps, list):
        steps_text = "\n".join(f"  {i}. {s}" for i, s in enumerate(next_steps, 1))
    else:
        steps_text = str(next_steps)

    return (
        f"CASE ID: {result.get('case_id', 'N/A')}\n"
        f"STATUS: {result.get('case_status', 'N/A').upper()}\n"
        f"PRIORITY: {result.get('priority', 'N/A').upper()}\n"
        f"CUSTOMER: {result.get('customer_name', 'N/A')}\n"
        f"LOCATION: {result.get('customer_location', 'N/A')}\n"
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