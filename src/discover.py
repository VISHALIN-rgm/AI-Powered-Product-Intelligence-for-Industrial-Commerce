"""
Stage 9: Discovery — closes the "Discover and validate relevant information"
evaluation gap. Everything built so far VALIDATES existing guesses (rules,
then AI) but never actually looks anything up externally. This stage does:
for rows still flagged Still_Needs_Review after the merge, run a web search
(DuckDuckGo via the free `ddgs` package, no API key) using the part number +
description, then ask Groq to extract brand/category from the retrieved
search snippets specifically -- with the source URL kept for traceability,
not just a bare guess.

Conservative by design: if search returns nothing useful, or Groq can't
extract a confident answer from what was found, the row stays unresolved
rather than being guessed. A discovered value is only ever suggested, not
auto-applied -- run merge_discovery.py after this to decide overrides,
same confidence-gated pattern as merge.py.
"""

import csv
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from ddgs import DDGS
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_PATH = BASE_DIR / "output" / "Unilog_AI_Extracted_Output.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_Discovered_Output.csv"

client = Groq(api_key=os.environ["GROQ_API_KEY"])

EXTRACT_PROMPT = """You are extracting product info from web search results for an
industrial catalog. Given the product description and search result snippets below,
return ONLY a JSON object (no markdown fences, no commentary):

{{
  "brand": "<manufacturer/brand name found in the snippets, or empty string if the
            snippets don't actually identify it>",
  "category": "<Department>Category if identifiable from snippets, else empty string>",
  "confidence": "<high|medium|low>",
  "source_url": "<the URL of the snippet that supports your answer, or empty string>",
  "reasoning": "<one short sentence: what in the snippet supports this, or why nothing was found>"
}}

Only report a brand/category if the snippets actually support it. If the search
results are irrelevant or don't mention the product, return empty strings and
confidence "low" rather than guessing from the product description alone.

Product description: {desc}
Manufacturer part number: {part_num}

Search results:
{snippets}
"""


import re


def clean_query(part_num, desc):
    # strip characters that break URL encoding / confuse the search backend
    # (quotes, apostrophes) rather than passing raw abbreviated text through
    text = re.sub(r"[\"'/]", " ", f"{part_num} {desc}")
    text = re.sub(r"\s{2,}", " ", text).strip()
    return f"{text} manufacturer"


def search_web(query, max_results=3, retries=2):
    # DDGS's individual backends (esp. 'duckduckgo') are known to intermittently
    # return "No results found" due to upstream rate-limiting/blocking, not a
    # query problem. Try a couple of backends before giving up on this query.
    backends = ["duckduckgo", "html", "lite"]
    for backend in backends:
        for attempt in range(retries):
            try:
                with DDGS(timeout=20) as ddgs:
                    results = list(ddgs.text(query, max_results=max_results, backend=backend))
                    if results:
                        return results
            except Exception as e:
                if attempt == retries - 1:
                    pass  # try next backend
                else:
                    time.sleep(3)
        time.sleep(2)
    print(f"    no results for '{query}' across all backends")
    return []


def format_snippets(results):
    if not results:
        return "(no results found)"
    lines = []
    for r in results:
        lines.append(f"- {r.get('title','')} ({r.get('href','')})\n  {r.get('body','')[:300]}")
    return "\n".join(lines)


import re as _re


def is_manufacturer_domain(url, brand):
    """Cheap heuristic for the guide's 'source from manufacturer sites, not
    marketplaces/distributors' rule: does the URL's domain contain the brand
    name itself? Catches frigidaire.com for Frigidaire, misses (correctly
    flags as unverified) beavertools.com for Mirka."""
    if not url or not brand:
        return False
    domain_match = _re.search(r"https?://(?:www\.)?([^/]+)", url)
    if not domain_match:
        return False
    domain = domain_match.group(1).lower()
    brand_norm = _re.sub(r"[^a-z0-9]", "", brand.lower())
    return brand_norm in domain.replace(".", "").replace("-", "")


def call_groq(desc, part_num, snippets_text, retries=3):
    prompt = EXTRACT_PROMPT.format(desc=desc, part_num=part_num, snippets=snippets_text)
    for attempt in range(retries):
        try:
            resp = client.chat.completions.create(
                model="openai/gpt-oss-20b",
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
            )
            text = resp.choices[0].message.content.strip()
            if text.startswith("```"):
                text = text.strip("`").split("\n", 1)[1] if "\n" in text else text
            return json.loads(text)
        except Exception as e:
            if attempt == retries - 1:
                return {"brand": "", "category": "", "confidence": "low",
                        "source_url": "", "reasoning": f"Discovery call failed: {e}"}
            time.sleep(2 ** attempt)


def load_existing_results():
    if not OUTPUT_PATH.exists():
        return {}
    with open(OUTPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cache = {}
    for r in rows:
        if r.get("Discovered_Confidence") and "Discovery call failed" not in (r.get("Discovery_Reasoning") or ""):
            cache[r["Mfg_Part_Num"]] = {
                "brand": r["Discovered_Brand"], "category": r["Discovered_Category"],
                "confidence": r["Discovered_Confidence"], "source_url": r["Discovered_Source_URL"],
                "source_is_manufacturer_domain": r.get("Source_Is_Manufacturer_Domain") == "Yes",
                "reasoning": r["Discovery_Reasoning"],
            }
    return cache


def process_one(r):
    query = clean_query(r["Mfg_Part_Num"], r["Part_Desc"])
    results = search_web(query)
    snippets_text = format_snippets(results)
    result = call_groq(r["Part_Desc"], r["Mfg_Part_Num"], snippets_text)
    result["source_is_manufacturer_domain"] = is_manufacturer_domain(
        result.get("source_url", ""), result.get("brand", "")
    )
    if result.get("brand") and result["confidence"] == "high" and not result["source_is_manufacturer_domain"]:
        result["confidence"] = "medium"
        result["reasoning"] = result.get("reasoning", "") + " [downgraded: source is not the manufacturer's own domain]"
    return r["Mfg_Part_Num"], result


def write_output(rows, cache, fieldnames):
    for r in rows:
        result = cache.get(r["Mfg_Part_Num"], {})
        r["Discovered_Brand"] = result.get("brand", "")
        r["Discovered_Category"] = result.get("category", "")
        r["Discovered_Confidence"] = result.get("confidence", "")
        r["Discovered_Source_URL"] = result.get("source_url", "")
        r["Source_Is_Manufacturer_Domain"] = "Yes" if result.get("source_is_manufacturer_domain") else "No"
        r["Discovery_Reasoning"] = result.get("reasoning", "")
    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run(limit=None, workers=6, checkpoint_every=20):
    """limit: cap how many rows to process this run, None for everything flagged.
    workers: concurrent threads -- this is I/O-bound (network calls), so threading
    gives a real speedup without needing multiprocessing. Kept modest (default 6)
    to avoid tripping the free search backend's rate limiting harder than serial
    calls already do.
    checkpoint_every: write partial progress to disk every N completions, so a
    crash or Ctrl+C partway through a long run doesn't lose everything -- just
    re-run the script and it resumes from the checkpoint via the cache."""
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    fieldnames = list(rows[0].keys()) + [
        "Discovered_Brand", "Discovered_Category", "Discovered_Confidence",
        "Discovered_Source_URL", "Source_Is_Manufacturer_Domain", "Discovery_Reasoning"
    ]

    cache = load_existing_results()
    to_process = [r for r in rows if r["Needs_Review"] == "Yes"
                  and r["Mfg_Part_Num"] not in cache]
    if limit:
        to_process = to_process[:limit]

    print(f"{len(cache)} rows already have a discovery result cached.")
    print(f"Running discovery on {len(to_process)} rows with {workers} concurrent workers...")

    completed = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(process_one, r): r for r in to_process}
        for future in as_completed(futures):
            try:
                part_num, result = future.result()
                cache[part_num] = result
            except Exception as e:
                r = futures[future]
                cache[r["Mfg_Part_Num"]] = {"brand": "", "category": "", "confidence": "low",
                                             "source_url": "", "reasoning": f"Discovery call failed: {e}"}
            completed += 1
            if completed % checkpoint_every == 0 or completed == len(to_process):
                print(f"  {completed}/{len(to_process)} done (checkpoint saved)")
                write_output(rows, cache, fieldnames)

    write_output(rows, cache, fieldnames)

    found = sum(1 for r in rows if cache.get(r["Mfg_Part_Num"], {}).get("brand", "").strip())
    print(f"\nDone. Wrote {OUTPUT_PATH}")
    print(f"Rows where discovery found a brand: {found}")


if __name__ == "__main__":
    run(limit=None, workers=6)