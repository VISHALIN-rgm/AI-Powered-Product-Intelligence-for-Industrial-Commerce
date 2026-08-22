"""
Maps the pipeline's output to the EXACT 252-column delivery format the
organizers specified. Every column that genuinely has no data stays blank
-- nothing here invents a value to fill a column. This is the actual
submission-shaped deliverable; everything before this stage was internal
working format.

Column mapping (only columns we can genuinely populate are listed;
everything else -- Dept/Class/Fine as a 3-level split, UPC/EAN/GTIN,
pricing, images, documents, etc. -- was never in scope for this dataset
and is left blank rather than guessed):

  Mfg_Part_Num              <- Mfg_Part_Num
  Part_Desc                 <- Part_Desc
  Part_Manuf                <- Part_Manuf (original supplier, unmodified)
  MANUFACTURER_NAME         <- Brand
  BRAND_NAME                <- Brand
  MANUFACTURER_PART_NUMBER  <- Mfg_Part_Num
  Classpath                 <- Category
  Dept / Class              <- split from Category's "Dept>Class" format
  MOBILE_DESC                <- Mobile_Desc
  INVOICE_DESC               <- Invoice_Desc
  SHORT_DESC                 <- Title
  ATTRIBUTE_LABEL/VALUE/UOM 1-3 <- Attribute_Label/Value/UOM 1-3
  Ref URL 1                  <- Discovered_Source_URL (when discovery found one)
  MFR URL                    <- Discovered_Source_URL, ONLY when
                                 Source_Is_Manufacturer_Domain == Yes
                                 (never claim a retailer page is the MFR URL)

A Data_Completeness_Pct column is added (not part of the official schema,
but useful context) showing what fraction of the populated columns above
actually have a value for that row -- an honest, row-level completeness
signal for a reviewer skimming the file.
"""

import csv
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
FINAL_WITH_DISCOVERY_PATH = BASE_DIR / "output" / "Unilog_Final_With_Discovery.csv"
AI_EXTRACTED_PATH = BASE_DIR / "output" / "Unilog_AI_Extracted_Output.csv"
INPUT_PATH = FINAL_WITH_DISCOVERY_PATH if FINAL_WITH_DISCOVERY_PATH.exists() else AI_EXTRACTED_PATH
DELIVERY_HEADER_PATH = BASE_DIR / "data" / "Unihack__Expected_Output_-_Delivery_Format.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_Delivery_Format_Output.csv"

# columns we can genuinely populate, and how
POPULATED_COLUMNS = [
    "Mfg_Part_Num", "Part_Desc", "Part_Manuf",
    "MANUFACTURER_NAME", "BRAND_NAME", "MANUFACTURER_PART_NUMBER",
    "Classpath", "Dept", "Class",
    "MOBILE_DESC", "INVOICE_DESC", "SHORT_DESC",
    "ATTRIBUTE_LABEL 1", "ATTRIBUTE_VALUE 1", "ATTRIBUTE_UOM 1",
    "ATTRIBUTE_LABEL 2", "ATTRIBUTE_VALUE 2", "ATTRIBUTE_UOM 2",
    "ATTRIBUTE_LABEL 3", "ATTRIBUTE_VALUE 3", "ATTRIBUTE_UOM 3",
    "Ref URL 1", "MFR URL",
]


def load_delivery_header():
    with open(DELIVERY_HEADER_PATH, newline="", encoding="utf-8") as fh:
        return next(csv.reader(fh))


def map_row(r):
    out = {}
    out["Mfg_Part_Num"] = r.get("Mfg_Part_Num", "")
    out["Part_Desc"] = r.get("Part_Desc", "")
    out["Part_Manuf"] = r.get("Part_Manuf", "")
    out["MANUFACTURER_NAME"] = r.get("Brand", "")
    out["BRAND_NAME"] = r.get("Brand", "")
    out["MANUFACTURER_PART_NUMBER"] = r.get("Mfg_Part_Num", "")

    category = r.get("Category", "")
    out["Classpath"] = category
    if ">" in category:
        dept, cls = category.split(">", 1)
        out["Dept"] = dept.strip()
        out["Class"] = cls.strip()
    else:
        out["Dept"] = category
        out["Class"] = ""

    out["MOBILE_DESC"] = r.get("Mobile_Desc", "")
    out["INVOICE_DESC"] = r.get("Invoice_Desc", "")
    out["SHORT_DESC"] = r.get("Title", "")

    for i in range(1, 4):
        out[f"ATTRIBUTE_LABEL {i}"] = r.get(f"Attribute_Label_{i}", "")
        out[f"ATTRIBUTE_VALUE {i}"] = r.get(f"Attribute_Value_{i}", "")
        out[f"ATTRIBUTE_UOM {i}"] = r.get(f"Attribute_UOM_{i}", "")

    discovered_url = r.get("Discovered_Source_URL", "")
    is_mfr_domain = r.get("Source_Is_Manufacturer_Domain", "") == "Yes"
    out["Ref URL 1"] = discovered_url  # any source, for traceability
    out["MFR URL"] = discovered_url if is_mfr_domain else ""  # only verified manufacturer domains

    filled = sum(1 for v in out.values() if str(v).strip())
    out["Data_Completeness_Pct"] = f"{filled/len(POPULATED_COLUMNS):.0%}"

    return out


def run():
    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    official_header = load_delivery_header()
    fieldnames = official_header + ["Data_Completeness_Pct"]

    out_rows = []
    for r in rows:
        mapped = map_row(r)
        full_row = {col: mapped.get(col, "") for col in fieldnames}
        out_rows.append(full_row)

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(out_rows)

    total = len(out_rows)
    populated_official_cols = len(POPULATED_COLUMNS)
    total_official_cols = len(official_header)
    avg_completeness = sum(
        float(r["Data_Completeness_Pct"].rstrip("%")) for r in out_rows
    ) / total if total else 0

    print(f"Mapped {total} rows -> {OUTPUT_PATH}")
    print(f"Official delivery format has {total_official_cols} columns.")
    print(f"This pipeline populates {populated_official_cols} of them "
          f"({populated_official_cols/total_official_cols:.1%}) -- the rest "
          f"(UPC/EAN/GTIN, pricing, images, documents, 3rd-level taxonomy 'Fine', "
          f"etc.) genuinely have no source data in this dataset and are left blank.")
    print(f"Average row completeness across the populated columns: {avg_completeness:.0f}%")


if __name__ == "__main__":
    run()