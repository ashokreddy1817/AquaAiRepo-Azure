import json
import os
import urllib.request
from dotenv import load_dotenv
from azure.identity import AzureCliCredential

load_dotenv(override=False)

SEARCH_ENDPOINT   = os.getenv("AZURE_SEARCH_ENDPOINT", "")
SEARCH_INDEX_JSON = os.getenv("AZURE_SEARCH_INDEX_JSON", "rag-for-json")
SEARCH_INDEX_PDF  = os.getenv("AZURE_SEARCH_INDEX_PDF", "rag-for-pdf")

_credential = AzureCliCredential()


def _get_search_token() -> str:
    token = _credential.get_token("https://search.azure.com/.default")
    return token.token


def search_azure_index(query: str, index_name: str, top: int = 3) -> list:
    if not SEARCH_ENDPOINT:
        print(f"  WARNING: AZURE_SEARCH_ENDPOINT not set, skipping")
        return []

    url = f"{SEARCH_ENDPOINT}/indexes/{index_name}/docs/search?api-version=2023-11-01"
    payload = {
        "search": query,
        "queryType": "semantic",
        "semanticConfiguration": f"{index_name}-semantic-configuration",
        "top": top,
        "select": "chunk_id,chunk",
    }
    try:
        token = _get_search_token()
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url=url, data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = data.get("value", [])
            print(f"  Azure Search ({index_name}) -> {len(results)} chunks")
            return results
    except Exception as e:
        print(f"  WARNING: Azure Search ({index_name}) failed: {e}")
        return []


def get_search_context(product_category: str, symptoms: str,
                       issue_summary: str = "", extra_terms: str = "") -> str:
    query = f"{product_category} {symptoms} {issue_summary} {extra_terms}".strip()
    json_chunks = search_azure_index(query, SEARCH_INDEX_JSON, top=5)
    pdf_chunks  = search_azure_index(query, SEARCH_INDEX_PDF, top=3)

    parts = []
    for i, doc in enumerate(json_chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            parts.append(f"[JSON Result {i}]\n{t}")
    for i, doc in enumerate(pdf_chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            parts.append(f"[PDF Document {i}]\n{t}")
    return "\n\n".join(parts)