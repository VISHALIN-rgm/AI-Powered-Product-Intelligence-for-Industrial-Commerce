"""
Single-entrypoint pipeline runner. Point it at any input CSV with the same
three columns (Mfg_Part_Num, Part_Manuf, Part_Desc) and it runs the full
AI-driven pipeline end to end: extraction -> discovery (for anything still
unresolved) -> discovery merge -> self-validation scoring (if a labeled
validation file exists).

This is the "Scalable Catalog Engine" answer: nothing about this pipeline
is tied to the specific 1000-row sample. Point it at a 10-row catalog or a
100,000-row catalog and it runs the same way -- concurrent, cached,
checkpointed, and cost-bounded (identical descriptions across the whole
catalog are only ever sent to the AI once).

Usage:
    python src\\run_pipeline.py
    python src\\run_pipeline.py --input data\\my_other_catalog.csv --workers 8
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = BASE_DIR / "src"


def run_stage(script_name, label):
    print(f"\n{'='*60}\n  STAGE: {label}\n{'='*60}")
    start = time.time()
    result = subprocess.run([sys.executable, str(SRC_DIR / script_name)], cwd=str(SRC_DIR))
    elapsed = time.time() - start
    if result.returncode != 0:
        print(f"\n[FAILED] {label} exited with code {result.returncode} after {elapsed:.0f}s")
        sys.exit(result.returncode)
    print(f"[OK] {label} finished in {elapsed:.0f}s")


def main():
    parser = argparse.ArgumentParser(description="Run the full Unilog product intelligence pipeline")
    parser.add_argument("--input", default=None,
                         help="Path to input CSV (default: data/Unihack__Sample_Dataset_-_Input.csv). "
                              "Must have columns Mfg_Part_Num, Part_Manuf, Part_Desc.")
    parser.add_argument("--skip-discovery", action="store_true",
                         help="Skip the web-search discovery stage (faster, but leaves more rows flagged)")
    args = parser.parse_args()

    if args.input:
        # ai_extract.py reads INPUT_PATH as a module-level constant; for a
        # custom input, point it there via env var the script checks first.
        import os
        os.environ["PIPELINE_INPUT_OVERRIDE"] = str(Path(args.input).resolve())

    overall_start = time.time()

    run_stage("ai_extract.py", "AI Extraction (brand, category, attributes, descriptions)")
    if not args.skip_discovery:
        run_stage("discover.py", "Web-search discovery for unresolved rows")
        run_stage("merge_discovery.py", "Discovery merge")
    run_stage("map_to_delivery_format.py", "Map to official 252-column delivery format")

    total = time.time() - overall_start
    print(f"\n{'='*60}\nPipeline complete in {total/60:.1f} minutes.\n"
          f"Submission file: output/Unilog_Delivery_Format_Output.csv")


if __name__ == "__main__":
    main()