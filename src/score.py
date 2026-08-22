"""
Self-built validation scoring, rewired for the AI-first pipeline
(ai_extract.py -> discover.py -> merge_discovery.py).

No official ground truth was provided (confirmed by organizers). This
scores the pipeline against a small hand-labeled validation set instead --
fill in True_Brand / True_Category / True_Short_Desc in
Validation_Set_To_Label.csv, save as Validation_Set_Labeled.csv, then run
this script.

Reads predictions from Unilog_Final_With_Discovery.csv if it exists
(post-discovery, most complete), otherwise falls back to
Unilog_AI_Extracted_Output.csv (pre-discovery). Always uses whichever is
newest so this measures your CURRENT pipeline, not a stale snapshot from
whenever the validation set was first labeled.
"""

import csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
LABELED_PATH = BASE_DIR / "output" / "Validation_Set_Labeled.csv"
FINAL_WITH_DISCOVERY_PATH = BASE_DIR / "output" / "Unilog_Final_With_Discovery.csv"
AI_EXTRACTED_PATH = BASE_DIR / "output" / "Unilog_AI_Extracted_Output.csv"
REPORT_PATH = BASE_DIR / "output" / "Validation_Score_Report.md"


def norm(s):
    return (s or "").strip().lower()


def pick_predictions_source():
    """Prefer the post-discovery output; fall back to pre-discovery if that
    stage hasn't been run yet. Report which one is actually being scored,
    since accuracy will differ between them."""
    if FINAL_WITH_DISCOVERY_PATH.exists():
        return FINAL_WITH_DISCOVERY_PATH, "Unilog_Final_With_Discovery.csv (post-discovery)"
    if AI_EXTRACTED_PATH.exists():
        return AI_EXTRACTED_PATH, "Unilog_AI_Extracted_Output.csv (pre-discovery -- run discover.py + merge_discovery.py for the fuller picture)"
    return None, None


def refresh_predictions(labeled_rows, source_path):
    """Pull the CURRENT Brand / Category / Title for each labeled row,
    keyed by Mfg_Part_Num, from whichever output file is most current."""
    with open(source_path, newline="", encoding="utf-8") as fh:
        latest = {r["Mfg_Part_Num"]: r for r in csv.DictReader(fh)}

    stale_count = 0
    for r in labeled_rows:
        current = latest.get(r["Mfg_Part_Num"])
        if current is None:
            r["_missing_from_output"] = True
            continue
        for pred_col, source_col in (("Pred_Brand", "Brand"), ("Pred_Category", "Category"), ("Pred_Title", "Title")):
            new_val = current.get(source_col, "")
            if r.get(pred_col, "") != new_val:
                stale_count += 1
            r[pred_col] = new_val
    return labeled_rows, stale_count


def run():
    with open(LABELED_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    labeled = [r for r in rows if r["True_Brand"].strip() or r["True_Category"].strip()]
    if not labeled:
        print("No rows have True_Brand/True_Category filled in yet — "
              "label Validation_Set_To_Label.csv, save it as "
              "Validation_Set_Labeled.csv, then re-run this script.")
        return

    source_path, source_label = pick_predictions_source()
    if source_path is None:
        print("No pipeline output found yet. Run ai_extract.py (and ideally "
              "discover.py + merge_discovery.py) before scoring.")
        return

    labeled, stale_count = refresh_predictions(labeled, source_path)
    missing = sum(1 for r in labeled if r.get("_missing_from_output"))
    if missing:
        print(f"WARNING: {missing} labeled row(s) not found in current pipeline output "
              f"(Mfg_Part_Num mismatch, or that row wasn't in this run's input).")
    print(f"Scoring against: {source_label}")
    if stale_count:
        print(f"Refreshed {stale_count} prediction value(s) since last score.")

    brand_checked = [r for r in labeled if r["True_Brand"].strip() and not r.get("_missing_from_output")]
    brand_correct = sum(1 for r in brand_checked if norm(r["Pred_Brand"]) == norm(r["True_Brand"]))

    cat_checked = [r for r in labeled if r["True_Category"].strip() and not r.get("_missing_from_output")]
    cat_correct = sum(1 for r in cat_checked if norm(r["Pred_Category"]) == norm(r["True_Category"]))

    desc_checked = [r for r in labeled if r["True_Short_Desc"].strip() and not r.get("_missing_from_output")]
    desc_overlap = []
    for r in desc_checked:
        true_words = set(norm(r["True_Short_Desc"]).split())
        pred_words = set(norm(r["Pred_Title"]).split())
        overlap = len(true_words & pred_words) / max(len(true_words), 1)
        desc_overlap.append(overlap)
    avg_desc_overlap = sum(desc_overlap) / len(desc_overlap) if desc_overlap else 0

    brand_pct = f"{brand_correct/len(brand_checked):.1%}" if brand_checked else "N/A"
    cat_pct = f"{cat_correct/len(cat_checked):.1%}" if cat_checked else "N/A"

    report = f"""# Validation Score Report (self-built validation set, NOT official ground truth)

Scored against: {source_label}
Labeled rows: {len(labeled)} of 40 sampled
{f"Rows missing from current output: {missing}" if missing else ""}

## Brand accuracy
Checked: {len(brand_checked)}
Correct: {brand_correct} ({brand_pct})

## Category accuracy
Checked: {len(cat_checked)}
Correct: {cat_correct} ({cat_pct})

## Description quality (word-overlap proxy, not exact match)
Checked: {len(desc_checked)}
Average word overlap with your reference description: {avg_desc_overlap:.1%}

## Caveat
This is a 40-row set labeled by the team, not the organizer's 200-item
ground truth (which was not made available). Treat these numbers as a
directional signal of pipeline quality, not an official score.
"""
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write(report)
    print(report)


if __name__ == "__main__":
    run()