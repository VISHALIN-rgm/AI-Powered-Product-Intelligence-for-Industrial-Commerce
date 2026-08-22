"""
Stage 7: Merge — combine the rule-based pipeline output with the AI validation/
enrichment results into one final file.

Merge policy (deliberately conservative, for the Accuracy & Consistency outcome):
  - If the rule-based pass was NOT flagged Needs_Review -> keep the rule-based
    values as-is. AI was never consulted for these rows, nothing to merge.
  - If Needs_Review == Yes and AI_Confidence == 'high' -> AI value OVERRIDES
    the rule-based guess (only when the AI actually returned a non-empty value).
  - If Needs_Review == Yes and AI_Confidence in ('medium','low') or AI failed ->
    rule-based guess is kept as FINAL_BRAND/FINAL_CATEGORY, but AI's suggestion
    stays visible in its own column for a human reviewer, and the row is kept
    flagged for manual review.
  - Every row keeps a Merge_Source column recording exactly which value won,
    so the decision is auditable, not silent.
"""

import csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_PATH = BASE_DIR / "output" / "Unilog_AI_Enriched_Output.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_Final_Output.csv"


def merge_row(r):
    ai_ok = r["AI_Confidence"] and "AI call failed" not in (r["AI_Reasoning"] or "")
    ai_high = ai_ok and r["AI_Confidence"] == "high"

    # Brand
    if r["Needs_Review"] == "Yes" and ai_high and r["AI_Brand"].strip():
        final_brand = r["AI_Brand"].strip()
        brand_source = "ai_override"
    else:
        final_brand = r["BRAND_NAME"]
        brand_source = "rule_based"

    # Category
    if r["Needs_Review"] == "Yes" and ai_high and r["AI_Category"].strip():
        final_category = r["AI_Category"].strip()
        category_source = "ai_override"
    else:
        final_category = r["Classpath"]
        category_source = "rule_based"

    # A row still needs a human if it was flagged AND the AI didn't resolve it
    # with high confidence (i.e. we didn't just silently accept a medium/low guess)
    still_needs_review = r["Needs_Review"] == "Yes" and not ai_high

    r["FINAL_BRAND"] = final_brand
    r["FINAL_CATEGORY"] = final_category
    r["Brand_Merge_Source"] = brand_source
    r["Category_Merge_Source"] = category_source
    r["Still_Needs_Review"] = "Yes" if still_needs_review else "No"
    return r


def run():
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    rows = [merge_row(r) for r in rows]

    fieldnames = list(rows[0].keys())

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    total = len(rows)
    ai_overrides = sum(1 for r in rows if r["Brand_Merge_Source"] == "ai_override"
                        or r["Category_Merge_Source"] == "ai_override")
    still_review = sum(1 for r in rows if r["Still_Needs_Review"] == "Yes")

    print(f"Merged {total} rows -> {OUTPUT_PATH}")
    print(f"Rows where AI overrode a rule-based value (brand and/or category): {ai_overrides} "
          f"({ai_overrides/total:.1%})")
    print(f"Rows still needing human review after AI pass: {still_review} "
          f"({still_review/total:.1%})")


if __name__ == "__main__":
    run()