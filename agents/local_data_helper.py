"""
Local data helper — replaces Azure AI Search (search_helper.py) with local JSON files.
Provides the same interface so agents 02, 03, 04 swap with a single import change.
"""

import json
import os
from pathlib import Path

DATA_DIR = Path(__file__).parent.parent / "data"

# Constants kept for interface compatibility with agent_04 which imports these
SEARCH_INDEX_JSON = "local_json"
SEARCH_INDEX_PDF  = "local_pdf"

_cache: dict = {}


def _load(filename: str) -> dict:
    if filename not in _cache:
        path = DATA_DIR / filename
        try:
            with open(path, "r", encoding="utf-8") as f:
                _cache[filename] = json.load(f)
        except Exception as e:
            print(f"  WARNING: Could not load {filename}: {e}")
            _cache[filename] = {}
    return _cache[filename]


def _parts_data() -> dict:
    return _load("parts_catalog.json")


def _warranty_data() -> dict:
    return _load("warranty_rules.json")


def _troubleshooting_data() -> dict:
    return _load("troubleshooting.json")


def _detect_category(query: str) -> str:
    q = query.lower()
    if "flush_valve" in q or "flush valve" in q or "diaphragm" in q or "zer6" in q or "zerb" in q:
        return "flush_valve"
    if "bottle_filling" in q or "bottle filling" in q or "filter" in q or "bfs-" in q:
        return "bottle_filling_station"
    if "drinking_fountain" in q or "drinking fountain" in q or "compressor" in q or "ezs" in q or "refrigerat" in q:
        return "drinking_fountain"
    if "sensor_faucet" in q or "sensor faucet" in q or "aquasense" in q or "z692" in q or "faucet" in q:
        return "sensor_faucet"
    return ""


def _detect_series(query: str) -> str:
    if "6200" in query:
        return "6200"
    if "6000" in query:
        return "6000"
    return ""


def _build_parts_chunk(category: str, series: str, query: str) -> str:
    parts = _parts_data().get("parts", [])
    q = query.lower()

    relevant = []
    for p in parts:
        p_cat = p.get("product_category", "")
        p_ser = p.get("series", "universal")
        p_num = p.get("part_number", "").lower()
        p_name = p.get("part_name", "").lower()
        p_syms = [s.lower() for s in p.get("symptoms", [])]

        cat_match = (not category) or p_cat == category
        ser_match = (not series) or p_ser in ("universal", series)
        explicit = p_num in q or any(w in q for w in p_name.split())
        sym_match = any(s in q for s in p_syms)

        if cat_match and ser_match and (explicit or sym_match or not category):
            relevant.append(p)

    if not relevant:
        return ""

    lines = ["PARTS CATALOG DATA:"]
    for p in relevant:
        lines.append(
            f"\nPart Number: {p['part_number']}\n"
            f"Part Name: {p['part_name']}\n"
            f"Product Category: {p['product_category']}\n"
            f"Series: {p.get('series', 'universal')}\n"
            f"Unit Price USD: ${p['unit_price_usd']:.2f}\n"
            f"In Stock: {p['in_stock']}\n"
            f"Lead Time Days: {p['lead_time_days']}\n"
            f"Install Difficulty: {p['install_difficulty']}\n"
            f"Install By: {p['install_by']}\n"
            f"Is Consumable: {p['is_consumable']}\n"
            f"Notes: {p.get('notes', '')}"
        )
    return "\n".join(lines)


def _build_troubleshooting_chunk(category: str, series: str, query: str) -> str:
    t_data = _troubleshooting_data()
    q = query.lower()
    lines = []

    # LED blink codes
    led_codes = t_data.get("led_blink_codes", {})
    led_terms = ["led", "blink", "led_blink"]
    if any(t in q for t in led_terms) or any(k in q for k in led_codes):
        lines.append("LED BLINK CODE REFERENCE:")
        for code, info in led_codes.items():
            lines.append(
                f"\n{code}: {info['description']}\n"
                f"  Diagnosis: {info['diagnosis']} ({info['confidence_pct']})\n"
                f"  Action: {info['action']}"
            )

    # Symptom guides
    for guide in t_data.get("symptom_guides", []):
        g_cat = guide.get("product_category", "")
        g_syms = [s.lower() for s in guide.get("symptoms", [])]

        cat_match = (not category) or g_cat == category
        sym_match = any(s in q for s in g_syms) or guide["symptom_title"].lower() in q

        if not (cat_match and sym_match):
            continue

        steps = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(guide.get("troubleshooting_steps", [])))
        pp = guide.get("primary_part", {})
        sp = guide.get("secondary_part", {})

        # Primary part line (series-aware)
        if "part_number_6200" in pp:
            if series == "6200":
                prim_line = f"  Part Number: {pp['part_number_6200']}  Price: ${pp.get('price_6200', 0):.2f}  Is Consumable: {pp.get('is_consumable', False)}"
            elif series == "6000":
                prim_line = f"  Part Number: {pp['part_number_6000']}  Price: ${pp.get('price_6000', 0):.2f}  Is Consumable: {pp.get('is_consumable', False)}"
            else:
                prim_line = (
                    f"  6200-series part: {pp['part_number_6200']} (${pp.get('price_6200', 0):.2f})  "
                    f"6000-series part: {pp['part_number_6000']} (${pp.get('price_6000', 0):.2f})  "
                    f"Is Consumable: {pp.get('is_consumable', False)}"
                )
        elif "part_number" in pp:
            prim_line = f"  Part Number: {pp['part_number']}  Price: ${pp.get('price', 0):.2f}  Is Consumable: {pp.get('is_consumable', False)}"
        else:
            prim_line = "  (no primary part)"

        # Secondary part line
        if "part_number_6200" in sp:
            if series == "6200":
                sec_line = f"  Part Number: {sp['part_number_6200']}  Price: ${sp.get('price_6200', 0):.2f}  Is Consumable: {sp.get('is_consumable', False)}"
            elif series == "6000":
                sec_line = f"  Part Number: {sp['part_number_6000']}  Price: ${sp.get('price_6000', 0):.2f}  Is Consumable: {sp.get('is_consumable', False)}"
            else:
                sec_line = (
                    f"  6200-series: {sp['part_number_6200']} (${sp.get('price_6200', 0):.2f})  "
                    f"6000-series: {sp['part_number_6000']} (${sp.get('price_6000', 0):.2f})"
                )
        elif "part_number" in sp:
            sec_line = f"  Part Number: {sp.get('part_number', 'N/A')}  Part Name: {sp.get('part_name', '')}  Price: ${sp.get('price', 0):.2f}  Is Consumable: {sp.get('is_consumable', False)}"
        else:
            sec_line = "  (no secondary part)"

        lines.append(
            f"\nTROUBLESHOOTING GUIDE: {guide['symptom_title']}\n"
            f"Product Category: {g_cat}\n"
            f"Likely Cause: {guide['likely_cause']}\n"
            f"Confidence: {guide['confidence_pct']}\n"
            f"Series Rule: {guide.get('series_rule', 'N/A')}\n"
            f"Battery Rule: {guide.get('battery_rule', 'N/A')}\n"
            f"Steps:\n{steps}\n"
            f"PRIMARY PART:\n{prim_line}\n"
            f"SECONDARY PART:\n{sec_line}"
        )

    return "\n".join(lines)


def _build_warranty_chunk(category: str, query: str) -> str:
    w_data = _warranty_data()
    q = query.lower()

    warranty_terms = ["warranty", "consumable", "coverage", "claim", "eligible", "covered"]
    if not any(t in q for t in warranty_terms):
        return ""

    rules = w_data.get("warranty_rules", [])
    relevant = [r for r in rules if (not category) or r.get("product_category") == category]

    if not relevant:
        relevant = rules  # fall back to all rules

    thresholds = w_data.get("approval_thresholds", {})
    consumables = w_data.get("consumable_classification", {})

    lines = [
        "WARRANTY RULES:",
        f"Approval Thresholds: Service Action=${thresholds.get('service_action_usd', 50):.0f}, Communication=${thresholds.get('communication_usd', 150):.0f}, Director=${thresholds.get('director_approval_usd', 500):.0f}",
        f"\nConsumables (NOT covered): {', '.join(consumables.get('is_consumable_true', []))}",
        f"Non-Consumables (covered): {', '.join(consumables.get('is_consumable_false', []))}",
    ]
    for rule in relevant:
        lines.append(
            f"\nProduct Category: {rule['product_category']}\n"
            f"Warranty Period: {rule['warranty_period_years']} years ({rule['warranty_type']})\n"
            f"Parts Covered: {rule['parts_covered']}\n"
            f"Labor Covered: {rule['labor_covered']}\n"
            f"Consumables Excluded: {rule['consumables_excluded']}\n"
            f"Covered Components: {', '.join(rule.get('covered_components', []))}\n"
            f"Excluded Components: {', '.join(rule.get('excluded_components', []))}\n"
            f"Claim Rule: {rule.get('claim_rule', '')}"
        )
    return "\n".join(lines)


def search_azure_index(query: str, index_name: str = SEARCH_INDEX_JSON, top: int = 3) -> list:
    """Returns local data chunks formatted identically to Azure Search results."""
    category = _detect_category(query)
    series   = _detect_series(query)

    chunks = []

    ts_chunk = _build_troubleshooting_chunk(category, series, query)
    if ts_chunk:
        chunks.append({"chunk_id": "troubleshooting_local", "chunk": ts_chunk})

    parts_chunk = _build_parts_chunk(category, series, query)
    if parts_chunk:
        chunks.append({"chunk_id": "parts_catalog_local", "chunk": parts_chunk})

    warranty_chunk = _build_warranty_chunk(category, query)
    if warranty_chunk:
        chunks.append({"chunk_id": "warranty_rules_local", "chunk": warranty_chunk})

    return chunks[:top]


def get_search_context(product_category: str, symptoms: str,
                       issue_summary: str = "", extra_terms: str = "") -> str:
    """Returns formatted context string from local data files — same interface as search_helper.py."""
    query = f"{product_category} {symptoms} {issue_summary} {extra_terms}".strip()
    chunks = search_azure_index(query, SEARCH_INDEX_JSON, top=5)

    parts = []
    for i, doc in enumerate(chunks, 1):
        t = doc.get("chunk", "").strip()
        if t:
            parts.append(f"[Local Data {i}]\n{t}")

    return "\n\n".join(parts)
