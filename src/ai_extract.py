"""
AI-first structured extraction. Replaces the hardcoded BRAND_TOKENS /
SUPPLIER_BRAND_MAP / CATEGORY_RULES / attribute regexes from enrich.py
entirely -- every field is produced by the model reasoning over the raw
text, not a lookup table. This generalizes to any product catalog, not
just brands/categories/formats seen in this specific 1000-row sample.

Design:
  - ONE Groq call per unique product description does everything: brand,
    manufacturer-vs-distributor judgment, category, attributes with UOM,
    and the three description formats (invoice/title/mobile).
  - The model is explicitly told to say "I don't know" (empty string, low
    confidence) rather than invent a plausible-sounding value -- this is
    what stands in for the removed hardcoded dictionaries' conservatism.
  - Concurrent + checkpointed + cached, same pattern as discover.py, since
    this now does real work for every row, not just flagged ones.
"""

import csv
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
import os as _os
INPUT_PATH = Path(_os.environ["PIPELINE_INPUT_OVERRIDE"]) if _os.environ.get("PIPELINE_INPUT_OVERRIDE") \
    else BASE_DIR / "data" / "Unihack__Sample_Dataset_-_Input.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_AI_Extracted_Output.csv"

client = Groq(api_key=os.environ["GROQ_API_KEY"])

PLACEHOLDER_RE = re.compile(r"^--.*--$")

EXTRACT_PROMPT = """You are structuring raw industrial distributor product data into a
commerce-ready catalog record. You will be given a manufacturer part number, a supplier
name (this is usually a DISTRIBUTOR, not the actual brand -- e.g. "Appliance Dealers
Cooperative" sells Whirlpool, Frigidaire, LG, etc. under one code, so do not assume the
supplier name is the brand), and a raw abbreviated description.

Return ONLY a JSON object (no markdown fences, no commentary) with these exact keys:

{{
  "brand": "<the actual manufacturer/brand name, inferred from the description text
            itself where possible. Empty string if genuinely not determinable -- do NOT
            default to the supplier name unless the supplier IS the actual brand (a
            direct single-brand distributor, not a cooperative/wholesaler). CRITICAL:
            do NOT infer a brand from the part number's letters/prefix (e.g. do not
            treat "DCS" in part number DCS384B as a brand name just because it looks
            like an acronym) -- part number prefixes are internal manufacturer codes,
            not brand names, and guessing from them is exactly the kind of unreliable
            pattern-matching this system should avoid. Only report a brand that is
            actually named or clearly identifiable in the description or supplier text>",
  "category": "<Department>Category style path, e.g. 'Tools & Hardware>Power Tools'.
              Empty string if not determinable>",
  "attributes": [
    {{"label": "<attribute name, e.g. Dimensions, Wattage, Grit, Pack Quantity>",
     "value": "<value>", "uom": "<unit abbreviation, or empty string if unitless>"}}
  ],
  "invoice_desc": "<brand + item description, ALL CAPS, 40 characters or fewer>",
  "title": "<a clean, human-readable product title: brand + item description>",
  "mobile_desc": "<a slightly fuller description, 60-80 characters, for a mobile
                  product listing>",
  "confidence": "<high|medium|low -- your honest confidence in the brand and category
                 specifically, not the whole record>",
  "reasoning": "<one short sentence: what in the text supports your brand/category
               answer, or why you couldn't determine it>"
}}

Do not guess a brand or category you can't support from the actual text. An empty
string with low confidence is the correct answer when the text genuinely doesn't say.

Manufacturer part number: {part_num}
Supplier (may be a distributor, not the brand): {supplier}
Raw description: {desc}
"""


def clean_supplier(raw: str):
    raw = (raw or "").strip()
    if not raw or PLACEHOLDER_RE.match(raw):
        return ""
    return re.sub(r"\s*\([^)]*\)\s*$", "", raw).strip()


RETRY_WAIT_RE = re.compile(r"try again in (?:(\d+)m)?([\d.]+)s")


def parse_retry_wait(err_text):
    m = RETRY_WAIT_RE.search(err_text)
    if not m:
        return None
    mins = int(m.group(1)) if m.group(1) else 0
    secs = float(m.group(2))
    return mins * 60 + secs


def call_groq(part_num, supplier, desc, retries=5):
    prompt = EXTRACT_PROMPT.format(part_num=part_num, supplier=supplier or "(none given)", desc=desc)
    for attempt in range(retries):
        try:
            resp = client.chat.completions.create(
                model="openai/gpt-oss-20b",
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                timeout=30,
            )
            text = resp.choices[0].message.content.strip()
            if text.startswith("```"):
                text = text.strip("`").split("\n", 1)[1] if "\n" in text else text
            return json.loads(text)
        except Exception as e:
            err_text = str(e)
            wait = parse_retry_wait(err_text)
            if wait is not None and attempt < retries - 1:
                time.sleep(min(wait, 60) + 0.5)
                continue
            if attempt == retries - 1:
                return {"brand": "", "category": "", "attributes": [], "invoice_desc": "",
                        "title": "", "mobile_desc": "", "confidence": "low",
                        "reasoning": f"AI extraction failed: {e}"}
            # connection errors / timeouts -- no wait-time hint from the API,
            # so back off longer than before (5s, 10s, 20s...) since these are
            # often transient network issues that need more than a couple seconds
            time.sleep(5 * (2 ** attempt))


def process_one(r):
    supplier = clean_supplier(r["Part_Manuf"])
    result = call_groq(r["Mfg_Part_Num"], supplier, r["Part_Desc"])
    return r["Part_Desc"], result  # cache by description text -- identical
    # descriptions across different rows only get extracted once


def load_cache():
    if not OUTPUT_PATH.exists():
        return {}
    with open(OUTPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cache = {}
    for r in rows:
        if r.get("AI_Confidence") and "AI extraction failed" not in (r.get("AI_Reasoning") or ""):
            cache[r["Part_Desc"]] = {
                "brand": r["Brand"], "category": r["Category"],
                "attributes": json.loads(r["Attributes_JSON"]) if r.get("Attributes_JSON") else [],
                "invoice_desc": r["Invoice_Desc"], "title": r["Title"], "mobile_desc": r["Mobile_Desc"],
                "confidence": r["AI_Confidence"], "reasoning": r["AI_Reasoning"],
            }
    return cache


def flatten_row(r, result):
    r["Brand"] = result.get("brand", "")
    r["Category"] = result.get("category", "")
    attrs = result.get("attributes", []) or []
    r["Attributes_JSON"] = json.dumps(attrs)
    for i in range(3):
        a = attrs[i] if i < len(attrs) else {}
        r[f"Attribute_Label_{i+1}"] = a.get("label", "")
        r[f"Attribute_Value_{i+1}"] = a.get("value", "")
        r[f"Attribute_UOM_{i+1}"] = a.get("uom", "")
    r["Invoice_Desc"] = result.get("invoice_desc", "")
    r["Title"] = result.get("title", "")
    r["Mobile_Desc"] = result.get("mobile_desc", "")
    r["AI_Confidence"] = result.get("confidence", "")
    r["AI_Reasoning"] = result.get("reasoning", "")
    r["Needs_Review"] = "Yes" if result.get("confidence") in ("low", "") or not result.get("brand") or not result.get("category") else "No"
    return r


def write_output(rows, cache, fieldnames):
    for r in rows:
        result = cache.get(r["Part_Desc"], {})
        flatten_row(r, result)
    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run(limit=None, workers=6, checkpoint_every=25):
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    seen = set()
    deduped = []
    for r in rows:
        if r["Mfg_Part_Num"] not in seen:
            seen.add(r["Mfg_Part_Num"])
            deduped.append(r)
    rows = deduped
    if limit:
        rows = rows[:limit]

    fieldnames = list(rows[0].keys()) + [
        "Brand", "Category", "Attributes_JSON",
        "Attribute_Label_1", "Attribute_Value_1", "Attribute_UOM_1",
        "Attribute_Label_2", "Attribute_Value_2", "Attribute_UOM_2",
        "Attribute_Label_3", "Attribute_Value_3", "Attribute_UOM_3",
        "Invoice_Desc", "Title", "Mobile_Desc",
        "AI_Confidence", "AI_Reasoning", "Needs_Review",
    ]

    cache = load_cache()
    unique_descs = {r["Part_Desc"]: r for r in rows if r["Part_Desc"] not in cache}

    print(f"{len(cache)} unique descriptions already cached.")
    print(f"Extracting {len(unique_descs)} unique descriptions with {workers} workers...")

    completed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(process_one, r): r for r in unique_descs.values()}
        for future in as_completed(futures):
            try:
                desc, result = future.result()
                cache[desc] = result
            except Exception as e:
                r = futures[future]
                cache[r["Part_Desc"]] = {"brand": "", "category": "", "attributes": [],
                                          "invoice_desc": "", "title": "", "mobile_desc": "",
                                          "confidence": "low", "reasoning": f"AI extraction failed: {e}"}
            completed += 1
            if completed % checkpoint_every == 0 or completed == len(unique_descs):
                print(f"  {completed}/{len(unique_descs)} unique descriptions done (checkpoint saved)")
                write_output(rows, cache, fieldnames)

    write_output(rows, cache, fieldnames)

    brand_found = sum(1 for r in rows if cache.get(r["Part_Desc"], {}).get("brand", "").strip())
    high_conf = sum(1 for r in rows if cache.get(r["Part_Desc"], {}).get("confidence") == "high")
    print(f"\nDone. Wrote {OUTPUT_PATH}")
    print(f"Rows with a brand: {brand_found}/{len(rows)} ({brand_found/len(rows):.1%})")
    print(f"Rows with high confidence: {high_conf}/{len(rows)} ({high_conf/len(rows):.1%})")


if __name__ == "__main__":
    run(limit=None, workers=2)