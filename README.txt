================================================================
ZURN ELKAY SMART SERVICE - CREDENTIAL AUTH VERSION
================================================================

WHAT CHANGED (from original):
  - REMOVED all API keys from .env and code
  - ADDED DefaultAzureCredential for Azure OpenAI auth
  - ADDED Bearer token auth for Azure AI Search (replaces api-key header)
  - ADDED shared search_helper.py (eliminates duplicated search code)
  - ADDED azure-identity to requirements.txt

WHY:
  API keys in .env are a security risk (can leak via Git, logs, etc.)
  DefaultAzureCredential uses your Azure login session locally,
  and Managed Identity in production — no secrets to manage.

================================================================
PROJECT STRUCTURE
================================================================
  main.py                   <- FastAPI HTTP wrapper
  orchestrator.py           <- 7-agent workflow
  agents/
    client.py               <- UPDATED: DefaultAzureCredential + token provider
    search_helper.py        <- NEW: Shared Azure Search with Bearer token auth
    agent_01_intake.py      <- Intake Agent (no search, minimal change)
    agent_02_knowledge.py   <- UPDATED: Uses search_helper
    agent_03_warranty.py    <- UPDATED: Uses search_helper
    agent_04_parts.py       <- UPDATED: Uses search_helper
    agent_05_service_action.py <- Service Action Agent (no search, minimal change)
    agent_06_07_approval_communication.py <- Approval + Communication (minimal change)
    .env                    <- UPDATED: No secrets — only endpoints and config
  data/
    service_cases.json      <- Mock service case data
  Dockerfile                <- Container definition
  requirements.txt          <- UPDATED: Added azure-identity

================================================================
SETUP - LOCAL DEVELOPMENT
================================================================

1. Install Azure CLI:
   https://docs.microsoft.com/en-us/cli/azure/install-azure-cli

2. Login to Azure:
   az login

3. Grant yourself access to Azure OpenAI and Azure Search:
   - Azure OpenAI: Assign "Cognitive Services OpenAI User" role
   - Azure Search: Assign "Search Index Data Reader" role

   az role assignment create \
     --assignee <your-email-or-object-id> \
     --role "Cognitive Services OpenAI User" \
     --scope /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.CognitiveServices/accounts/aquaairesource

   az role assignment create \
     --assignee <your-email-or-object-id> \
     --role "Search Index Data Reader" \
     --scope /subscriptions/<sub-id>/resourceGroups/<rg>/providers/Microsoft.Search/searchServices/searchingforaiagents

4. Install dependencies:
   pip install -r requirements.txt

5. Run:
   python main.py

6. Test:
   curl -X POST http://localhost:8000/service-agent \
     -H "Content-Type: application/json" \
     -d '{"message": "The bottle filling station is showing a red filter light and water flow is low."}'

================================================================
SETUP - AZURE CONTAINER APPS (PRODUCTION)
================================================================

1. Create Container App with System-Assigned Managed Identity enabled

2. Assign roles to the Managed Identity:
   - "Cognitive Services OpenAI User" on your Azure OpenAI resource
   - "Search Index Data Reader" on your Azure AI Search resource

3. Set environment variables (no secrets needed):
   AZURE_OPENAI_ENDPOINT=https://aquaairesource.openai.azure.com/
   AZURE_OPENAI_DEPLOYMENT=gpt-4o
   AZURE_OPENAI_API_VERSION=2024-12-01-preview
   AZURE_SEARCH_ENDPOINT=https://searchingforaiagents.search.windows.net
   AZURE_SEARCH_INDEX_JSON=rag-for-json
   AZURE_SEARCH_INDEX_PDF=rag-for-pdf

4. Deploy — DefaultAzureCredential auto-detects Managed Identity.
   No API keys needed anywhere.

================================================================
HOW AUTHENTICATION WORKS
================================================================

BEFORE (api-key):
  .env → AZURE_OPENAI_API_KEY=sk-abc123... (risky)
  .env → AZURE_SEARCH_KEY=HrclqKh...       (risky)
  Code → api_key=os.getenv("AZURE_OPENAI_API_KEY")
  Code → headers={"api-key": SEARCH_KEY}

AFTER (DefaultAzureCredential):
  .env → No secrets at all
  Code → credential = DefaultAzureCredential()
  Code → token = credential.get_token("https://cognitiveservices.azure.com/.default")
  Code → headers={"Authorization": f"Bearer {token}"}

DefaultAzureCredential tries auth methods in order:
  1. Environment variables (AZURE_CLIENT_ID, etc.)
  2. Workload Identity (Kubernetes)
  3. Managed Identity (Azure VMs, Container Apps)   ← production
  4. Azure CLI (az login)                           ← local dev
  5. Azure PowerShell
  6. Interactive browser

================================================================
AGENT OVERVIEW
================================================================

Agent 1 - Intake:          Classifies service request, extracts details
Agent 2 - Knowledge:       Searches product KB via Azure AI Search
Agent 3 - Warranty:        Validates warranty using rules + search
Agent 4 - Parts:           Recommends parts from catalog via search
Agent 5 - Service Action:  Creates/updates case record
Agent 6 - Approval:        Triggers Power Automate approval if needed
Agent 7 - Communication:   Generates final summary, sends to Teams

================================================================
TEAM ASSIGNMENTS (Zurn Elkay Demo - June 16)
================================================================

Ashok   - MAF backend, agent definitions, multi-agent workflow
Vikram  - Power Apps intake screen
Sathvika - Power Automate approval flows, Teams notifications
Santosh - Knowledge base, Azure AI Search, RAG content
Shailendar - Demo script, testing, screenshots, backup video
