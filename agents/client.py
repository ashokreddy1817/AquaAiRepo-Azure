import os
from dotenv import load_dotenv
from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential
 
load_dotenv()
 
 
def get_client() -> FoundryChatClient:
    return FoundryChatClient(
        project_endpoint=os.getenv("AZURE_FOUNDRY_ENDPOINT"),
        model=os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
        credential=DefaultAzureCredential(),
    )