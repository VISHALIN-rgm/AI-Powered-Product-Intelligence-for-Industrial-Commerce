"""
Stage 10: Merge discovery results into the final output.

Same conservative philosophy as merge.py: a discovered value only promotes
into Brand/Category when it clears two bars, not one:
  1. Discovered_Confidence == 'high'
  2. Source_Is_Manufacturer_Domain == 'Yes' (per the guide's sourcing rule --
     a retailer page naming a brand is real evidence, but weaker than the
     manufacturer's own site, so it does NOT auto-promote)

Rows that clear only #1 but not #2 keep their prior Brand, but the
discovered value stays visible for a human to accept manually. This keeps
the "explainable and traceable" property: every promoted value can be
traced to which stage produced it AND which source URL backs it.
"""

import csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_PATH = BASE_DIR / "output" / "Unilog_Discovered_Output.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_Final_With_Discovery.csv"


def merge_row(r):
    has_discovery = bool(r.get("Discovered_Brand", "").strip())
    discovery_qualifies = (
        has_discovery
        and r.get("Discovered_Confidence") == "high"
        and r.get("Source_Is_Manufacturer_Domain") == "Yes"
    )

    r.setdefault("Brand_Merge_Source", "")
    r.setdefault("Discovery_Note", "")

    if discovery_qualifies:
        r["Brand"] = r["Discovered_Brand"]
        r["Brand_Merge_Source"] = "discovery_override"
        r["Needs_Review"] = "No"
    elif has_discovery:
        # discovery found something, but not confident/verified enough to
        # auto-apply -- leave Brand as-is, keep flagged, but the
        # suggestion is visible in Discovered_Brand for a human to accept
        r["Discovery_Note"] = "Discovered a candidate brand but did not meet the bar to auto-apply (see Discovered_Confidence / Source_Is_Manufacturer_Domain)"
    else:
        r["Discovery_Note"] = ""

    if discovery_qualifies and r.get("Classpath_from_discovery"):
        pass  # category promotion intentionally left manual -- category strings
              # from search snippets are free text, not validated against any
              # taxonomy, so auto-promoting here risks inventing a category string

    return r


def run():
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    rows = [merge_row(r) for r in rows]

    fieldnames = list(rows[0].keys())
    for extra_col in ("Discovery_Note", "Brand_Merge_Source"):
        if extra_col not in fieldnames:
            fieldnames.append(extra_col)

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    total = len(rows)
    discovered = sum(1 for r in rows if r.get("Discovered_Brand", "").strip())
    promoted = sum(1 for r in rows if r.get("Brand_Merge_Source") == "discovery_override")
    still_review = sum(1 for r in rows if r["Needs_Review"] == "Yes")

    print(f"Merged {total} rows -> {OUTPUT_PATH}")
    print(f"Rows where discovery found a candidate brand: {discovered}")
    print(f"Rows where discovery was confident + manufacturer-sourced enough to auto-apply: {promoted}")
    print(f"Rows still needing human review: {still_review} ({still_review/total:.1%})")


if __name__ == "__main__":
    run()