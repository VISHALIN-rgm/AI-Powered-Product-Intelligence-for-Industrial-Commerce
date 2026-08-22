"""
Stage 6: AI-assisted validation & enrichment — resumable, cached, rate-limit-aware.

- CACHES by Part_Desc: identical descriptions are only sent to Groq once.
- RESUMES: if output CSV already exists, rows with a successful prior AI call
  (no "AI call failed" in AI_Reasoning) are skipped entirely — safe to re-run
  after hitting a daily token cap, tomorrow or in a few minutes.
- Parses the "try again in Xs" hint from Groq's 429 body and sleeps that long
  (capped) instead of guessing with fixed exponential backoff.
"""

import csv
import json
import os
import re
import time
from pathlib import Path

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_PATH = BASE_DIR / "output" / "Unilog_Enriched_Output.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_AI_Enriched_Output.csv"

client = Groq(api_key=os.environ["GROQ_API_KEY"])

PROMPT_TEMPLATE = """You are validating industrial product catalog data. Given the raw
description and the rule-based pipeline's current guess, return ONLY a JSON object
(no markdown fences, no commentary) with these exact keys:

{{
  "brand": "<best-guess manufacturer/brand name, or empty string if truly unknown>",
  "category": "<Department>Category, or empty string if unknown>",
  "confidence": "<high|medium|low>",
  "reasoning": "<one short sentence citing what in the description justifies this>"
}}

Raw description: {desc}
Current rule-based brand guess: {brand}
Current rule-based category guess: {category}
"""

RETRY_WAIT_RE = re.compile(r"try again in ([\d.]+)([ms])")
MAX_WAIT_SECONDS = 90  # don't block a single run for longer than this on one retry


def parse_retry_wait(err_text: str):
    m = RETRY_WAIT_RE.search(err_text)
    if not m:
        return None
    value, unit = float(m.group(1)), m.group(2)
    seconds = value / 1000 if unit == "m" and "ms" in m.group(0) else value
    # groq format is like "2m57.984s" (minutes+seconds) OR plain seconds; handle both
    full_match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", err_text)
    if full_match:
        mins = int(full_match.group(1)) if full_match.group(1) else 0
        secs = float(full_match.group(2))
        seconds = mins * 60 + secs
    return seconds


def call_groq(desc, brand, category, retries=3):
    prompt = PROMPT_TEMPLATE.format(desc=desc, brand=brand or "(none)", category=category or "(none)")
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
            err_text = str(e)
            wait = parse_retry_wait(err_text)
            if wait is not None and wait <= MAX_WAIT_SECONDS and attempt < retries - 1:
                print(f"    rate limited, waiting {wait:.0f}s...")
                time.sleep(wait + 1)
                continue
            if attempt == retries - 1 or (wait is not None and wait > MAX_WAIT_SECONDS):
                return {"brand": "", "category": "", "confidence": "low",
                        "reasoning": f"AI call failed: {e}"}
            time.sleep(2 ** attempt)


def load_existing_results():
    """Return {Part_Desc: row_dict} for rows already successfully AI-processed."""
    if not OUTPUT_PATH.exists():
        return {}
    with open(OUTPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cache = {}
    for r in rows:
        if r.get("AI_Confidence") and "AI call failed" not in (r.get("AI_Reasoning") or ""):
            cache[r["Part_Desc"]] = {
                "brand": r["AI_Brand"], "category": r["AI_Category"],
                "confidence": r["AI_Confidence"], "reasoning": r["AI_Reasoning"],
            }
    return cache


def run():
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    fieldnames = list(rows[0].keys()) + [
        "AI_Brand", "AI_Category", "AI_Confidence", "AI_Reasoning"
    ]

    cache = load_existing_results()
    print(f"Resuming: {len(cache)} descriptions already have a successful AI result.")

    to_process = [r for r in rows if r["Needs_Review"] == "Yes" and r["Part_Desc"] not in cache]
    already_flagged = sum(1 for r in rows if r["Needs_Review"] == "Yes")
    print(f"{already_flagged - len(to_process)} of {already_flagged} flagged rows already cached.")
    print(f"Calling Groq for {len(to_process)} remaining rows "
          f"(deduped further by unique description text)...")

    # dedupe within this run too: identical descriptions -> one call
    unique_descs = {}
    for r in to_process:
        unique_descs.setdefault(r["Part_Desc"], (r["BRAND_NAME"], r["Classpath"]))

    print(f"  -> {len(unique_descs)} unique descriptions to call.")

    for i, (desc, (brand, category)) in enumerate(unique_descs.items(), 1):
        result = call_groq(desc, brand, category)
        cache[desc] = result
        if i % 25 == 0 or i == len(unique_descs):
            print(f"  {i}/{len(unique_descs)} unique descriptions done")

    for r in rows:
        if r["Part_Desc"] in cache:
            result = cache[r["Part_Desc"]]
            r["AI_Brand"] = result.get("brand", "")
            r["AI_Category"] = result.get("category", "")
            r["AI_Confidence"] = result.get("confidence", "")
            r["AI_Reasoning"] = result.get("reasoning", "")
        else:
            r.setdefault("AI_Brand", "")
            r.setdefault("AI_Category", "")
            r.setdefault("AI_Confidence", "")
            r.setdefault("AI_Reasoning", "")

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    still_failed = sum(1 for r in rows if "AI call failed" in r.get("AI_Reasoning", ""))
    print(f"\nDone. Wrote {OUTPUT_PATH}")
    print(f"Still failed / not yet processed: {still_failed} "
          f"(re-run this script later today or tomorrow to pick those up)")


if __name__ == "__main__":
    run()