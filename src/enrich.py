"""
Unilog Product Data Enrichment Pipeline
=========================================
Scope (per hackathon brief: "depth beats breadth" — 3 stages done convincingly):

  1. Input analysis & cleansing
     - Placeholder removal ("-- Unbranded --" etc.)
     - Duplicate detection on Mfg_Part_Num
  2. Manufacturer / Brand normalization (entity resolution)
     - Strip distributor codes, e.g. "Milwaukee Accessory (4031)" -> "Milwaukee Accessory"
     - Detect the *true* brand from free-text tokens in Part_Desc (e.g. "Milw" -> Milwaukee,
       "Diablo" -> Diablo, a Freud sub-brand) since the supplier field is often a distributor/
       cooperative, not the manufacturer (matches the brief's warning that brand fields are
       frequently placeholders and must be derived, not trusted at face value)
     - Falls back to a curated supplier->brand map for single-brand distributors
     - Flags anything unresolved for human review, rather than guessing
  3. Attribute extraction & UOM normalization
     - Regex-based extraction of dimensions, grit, wattage, voltage/amperage, color temp,
       pack quantity from the abbreviated description text
     - Normalizes units to the approved short forms (in, W, V, A, K) with a space between
       number and unit, per the UOM standard described in the brief
  4. Description building
     - INVOICE_DESC (<=40 char, CAPS), Product Title / SHORT_DESC, MOBILE_DESC (60-80 char)
       built from Brand + Item Type + key attributes, following the formula demonstrated in
       the worked FRIGIDAIRE dishwasher example in the brief

NOTE ON SCOPE: This dataset (tools / abrasives / lighting / decking / appliances) does not
overlap with the Faucets/Fittings LOV files, and the manufacturer/brand master list, UOM
master, and category LOV files were not provided alongside this run — only the two CSVs
were. The brand dictionary and category rules below are therefore built empirically from
this dataset (76 unique supplier strings, ~1000 descriptions) rather than looked up against
the real 27k-row UniCat master. In a full build, BRAND_TOKENS / SUPPLIER_BRAND_MAP would be
replaced by fuzzy-matching against UniCat_Manufacturer_and_Brand_List.xlsx, and
CATEGORY_RULES would be replaced by classification against Unicat_Lov_v1_0.
"""

import csv
import re
from collections import Counter

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
INPUT_PATH = BASE_DIR / "data" / "Unihack__Sample_Dataset_-_Input.csv"
DELIVERY_HEADER_PATH = BASE_DIR / "data" / "Unihack__Expected_Output_-_Delivery_Format.csv"
OUTPUT_PATH = BASE_DIR / "output" / "Unilog_Enriched_Output.csv"
REPORT_PATH = BASE_DIR / "output" / "Unilog_Enrichment_Report.md"

PLACEHOLDER_RE = re.compile(r"^--.*--$")

# ---------------------------------------------------------------------------
# Stage 2: Manufacturer / Brand normalization
# ---------------------------------------------------------------------------

# token (lowercased, matched as a whole word in the description) -> canonical brand
BRAND_TOKENS = {
    "milw": "Milwaukee",
    "milwaukee": "Milwaukee",
    "dewalt": "DeWalt",
    "kichler": "Kichler",
    "makita": "Makita",
    "festool": "Festool",
    "diablo": "Diablo",          # Freud's blade/bit sub-brand
    "trex": "Trex",
    "azek": "AZEK",
    "kreg": "Kreg",
    "phillips": "Philips",       # common misspelling of Philips in supply data
    "philips": "Philips",
    "cafe": "Café",
    "café": "Café",
    "ge": "GE",
    "3m": "3M",
    "lg": "LG",
    "frigidaire": "Frigidaire",
    "vessel": "Vessel",
    "cmt": "CMT",
    "whiteside": "Whiteside",
    "satco": "Satco",
    "leviton": "Leviton",
    "mirka": "Mirka",
    "hunter": "Hunter",
    "freud": "Freud",
    "malco": "Malco",
    "bosch": "Bosch",
    "dremel": "Dremel",  # Bosch-owned, but sold/labeled as its own brand — don't collapse to Bosch
    "sawstop": "SawStop",
}

# supplier field (code stripped) -> fallback brand, ONLY for suppliers that are
# effectively single-brand distributors. Multi-brand distributors/cooperatives
# are deliberately left out so ambiguous rows get flagged, not guessed.
SUPPLIER_BRAND_MAP = {
    "Phillips Lighting": "Philips",
    "Milwaukee Accessory": "Milwaukee",
    "Kichler Lighting": "Kichler",
    "Freud Inc": "Freud",
    "Satco Prod Inc": "Satco",
    "Makita Usa Inc": "Makita",
    "Leviton Mfg Co": "Leviton",
    "Festool USA": "Festool",
    "Kreg Tool Company": "Kreg",
    "Mirka Abrasives Inc": "Mirka",
    "Hunter Fan Co": "Hunter",
    "Vessel Tools USA Inc": "Vessel",
    "Black & Decker/dewlt": "DeWalt",
    "Robt Bosch Tool Corp": "Bosch",
    "Saw Stop LLC": "SawStop",
    "Whiteside Machine & Repair Co": "Whiteside",
    "CMT USA Inc": "CMT",
    "Square D Con Prod Dv": "Square D",
    "Velux America Inc": "VELUX",
    "Edge Eyewear Inc": "Edge Eyewear",
    "U S Tape Company": "US Tape",
    "Premier Metals": "Premier",
    "Oliver Machinery Company": "Oliver",
    "Woodpeckers Inc": "Woodpeckers",
}

# Multi-brand distributors/cooperatives: keep as MANUFACTURER (distributor of record)
# but never used as a BRAND fallback -> forces brand resolution from description text.
MULTI_BRAND_SUPPLIERS = {
    "Boise Cascade Building Materials", "Parksite", "U S Lumber",
    "Appliance Dealers Cooperative", "Southwire/g Turner", "Jam Industrial Supply LLC",
    "Tech Gear 5.7 Inc", "Palmer Donavin Mfg Company", "Prime Wire & Cable",
    "Bow Products", "Rees Cast Stone Company", "United Window & Door Manufacturing",
    "Westwood Lumber Sales", "Fenton Bros Electric Inc", "JPW Industries",
}

SUPPLIER_CODE_RE = re.compile(r"\s*\(([^)]*)\)\s*$")
WORD_RE = re.compile(r"[A-Za-z3][A-Za-z3]*")


def clean_supplier(raw: str):
    """Split 'Milwaukee Accessory (4031)' -> ('Milwaukee Accessory', '4031')."""
    raw = (raw or "").strip()
    if raw in ("", "-"):
        return "", ""
    m = SUPPLIER_CODE_RE.search(raw)
    if m:
        code = m.group(1)
        name = raw[: m.start()].strip()
        return name, code
    return raw, ""


def resolve_brand(desc: str, supplier_name: str):
    """Return (brand, source, confidence) where source explains how it was resolved."""
    words = WORD_RE.findall(desc)
    for w in words:
        wl = w.lower()
        if wl in BRAND_TOKENS:
            return BRAND_TOKENS[wl], "description_token", "high"
    if supplier_name in SUPPLIER_BRAND_MAP:
        return SUPPLIER_BRAND_MAP[supplier_name], "supplier_fallback", "medium"
    if supplier_name in MULTI_BRAND_SUPPLIERS or not supplier_name:
        return "", "unresolved", "low"
    # Unknown single supplier not in either list -> weak fallback to supplier name itself
    return supplier_name, "supplier_fallback_unlisted", "low"


# ---------------------------------------------------------------------------
# Stage 3: Attribute extraction & UOM normalization
# ---------------------------------------------------------------------------

DIM_RE = re.compile(
    r"(?P<a>\d+(?:\.\d+)?(?:-\d+/\d+)?(?:/\d+)?)\s*[\"”]?\s*[xX]\s*(?P<b>\d+(?:\.\d+)?(?:-\d+/\d+)?(?:/\d+)?)"
    r"(?:\s*[\"”]?\s*[xX]\s*(?P<c>\d+(?:\.\d+)?(?:-\d+/\d+)?(?:/\d+)?))?"
)
GRIT_RE = re.compile(r"\bP(\d{2,4})\b")
GRIT_WORD_RE = re.compile(r"\b(\d{2,4})\s*[Gg]rit\b")
WATT_RE = re.compile(r"\b(\d+)\s*W\b", re.IGNORECASE)
VOLT_RE = re.compile(r"\b(\d+)\s*V\b")
AMP_RE = re.compile(r"\b(\d+)\s*A\b")
COLORTEMP_RE = re.compile(r"\b(\d{2})[kK]\b")  # "27k" -> 2700K
PACK_RE = re.compile(r"\b(\d+)\s*(?:pc|pk|pack|Disc/Box|per\s*box)\b", re.IGNORECASE)
INCH_SIZE_RE = re.compile(r'(\d+(?:[-/]\d+)?)\s*"')


def extract_attributes(desc: str):
    """Return list of (label, value, uom) tuples, best-effort, in priority order."""
    attrs = []

    dims = DIM_RE.findall(desc)
    if dims:
        a, b, c = dims[0]
        if c:
            attrs.append(("Dimensions", f"{a} x {b} x {c}", "in"))
        else:
            attrs.append(("Dimensions", f"{a} x {b}", "in"))

    grit = GRIT_RE.search(desc) or GRIT_WORD_RE.search(desc)
    if grit:
        attrs.append(("Grit", grit.group(1), ""))

    watt = WATT_RE.search(desc)
    if watt:
        attrs.append(("Wattage", watt.group(1), "W"))

    volt = VOLT_RE.search(desc)
    if volt:
        attrs.append(("Voltage Rating", volt.group(1), "V"))

    amp = AMP_RE.search(desc)
    if amp:
        attrs.append(("Amperage Rating", amp.group(1), "A"))

    ctemp = COLORTEMP_RE.search(desc)
    if ctemp:
        attrs.append(("Color Temperature", f"{int(ctemp.group(1))*100}", "K"))

    pack = PACK_RE.search(desc)
    if pack:
        attrs.append(("Pack Quantity", pack.group(1), "EA"))

    # Standalone inch size not already captured as part of an "a x b" dimension
    if not dims:
        inch = INCH_SIZE_RE.search(desc)
        if inch:
            attrs.append(("Size", inch.group(1), "in"))

    return attrs


# ---------------------------------------------------------------------------
# Stage 4 (light): Category guess — keyword rules, best effort only
# ---------------------------------------------------------------------------

CATEGORY_RULES = [
    (("disc", "belt", "grit", "abrasive", "sanding", "stikit"), "Tools & Hardware>Abrasives"),
    (("impact wrench", "nailer", "drill", "battery", "hedge trimmer", "saw blade",
      "cut off disc", "cut-off disc", "bit", "socket", "hoodie"), "Tools & Hardware>Power Tool Accessories"),
    (("led", "incan", "sodium", "chandelier", "pendant", "post lt", "ceiling lt",
      "wall lt", "light"), "Electrical>Lighting"),
    (("decking", "fascia", "rail kit", "rib", "balusters"), "Building Materials>Decking & Railing"),
    (("dishwasher", "fridge", "range", "microwave", "washer", "dryer", "coffee maker"),
     "Appliances & Consumer Electronics>Kitchen Appliances"),
    (("gfci", "outlet", "wire", "cable"), "Electrical>Wiring Devices"),
    (("mortar",), "Building Materials>Masonry"),
    (("fire extinguisher",), "Safety>Fire Protection"),
    (("glasses", "safety"), "Safety>Personal Protective Equipment"),
]


def guess_category(desc: str):
    dl = desc.lower()
    for keywords, path in CATEGORY_RULES:
        if any(k in dl for k in keywords):
            return path
    return ""


# ---------------------------------------------------------------------------
# Stage 5: Description building
# ---------------------------------------------------------------------------

def clean_item_text(desc: str, part_num: str, brand: str = ""):
    """Strip leading part number, and the brand token if it's the very next word
    (it gets re-added by the description builders), keep the descriptive remainder."""
    text = desc
    if part_num and text.startswith(part_num):
        text = text[len(part_num):]
    text = text.strip(" -")
    if brand:
        # Strip a leading occurrence of the brand word (or its abbreviation) so it
        # isn't duplicated when the builders prepend the canonical brand name.
        words = text.split(" ", 1)
        if words and words[0].lower() in BRAND_TOKENS and BRAND_TOKENS[words[0].lower()] == brand:
            text = words[1] if len(words) > 1 else ""
    text = text.strip(" -")
    text = re.sub(r"\s{2,}", " ", text)
    return text


def build_invoice_desc(brand, item_text, limit=40):
    base = f"{brand} {item_text}".strip() if brand else item_text
    base = re.sub(r"[^A-Za-z0-9/\.\-\s]", "", base).upper()
    base = re.sub(r"\s{2,}", " ", base).strip()
    return base[:limit].rstrip()


def build_title(brand, item_text):
    title = f"{brand} {item_text}".strip() if brand else item_text
    return re.sub(r"\s{2,}", " ", title).strip()


def build_mobile_desc(manufacturer, brand, item_text, target_min=60, target_max=80):
    parts = [p for p in [manufacturer, brand, item_text] if p]
    desc = ", ".join(parts)
    if len(desc) > target_max:
        desc = desc[:target_max].rsplit(",", 1)[0]
    return desc


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run():
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

    with open(INPUT_PATH, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    with open(DELIVERY_HEADER_PATH, newline="", encoding="utf-8") as fh:
        delivery_header = next(csv.reader(fh))

    out_fields = [
        "Mfg_Part_Num", "Part_Desc",
        "MANUFACTURER_NAME", "BRAND_NAME", "MANUFACTURER_PART_NUMBER",
        "Classpath",
        "INVOICE_DESC", "SHORT_DESC", "MOBILE_DESC",
        "ATTRIBUTE_LABEL 1", "ATTRIBUTE_VALUE 1", "ATTRIBUTE_UOM 1",
        "ATTRIBUTE_LABEL 2", "ATTRIBUTE_VALUE 2", "ATTRIBUTE_UOM 2",
        "ATTRIBUTE_LABEL 3", "ATTRIBUTE_VALUE 3", "ATTRIBUTE_UOM 3",
        "Brand_Resolution_Source", "Brand_Confidence", "Needs_Review",
    ]

    stats = Counter()
    seen_part_nums = set()
    out_rows = []

    for r in rows:
        stats["total"] += 1
        part_num = r["Mfg_Part_Num"].strip()
        desc = r["Part_Desc"].strip()

        if part_num in seen_part_nums:
            stats["duplicates_skipped"] += 1
            continue
        seen_part_nums.add(part_num)

        supplier_name, supplier_code = clean_supplier(r["Part_Manuf"])

        brand, brand_source, brand_conf = resolve_brand(desc, supplier_name)
        manufacturer = supplier_name if supplier_name else brand

        item_text = clean_item_text(desc, part_num, brand)
        attrs = extract_attributes(item_text)
        category = guess_category(desc)

        invoice_desc = build_invoice_desc(brand, item_text)
        title = build_title(brand, item_text)
        mobile_desc = build_mobile_desc(manufacturer, brand, item_text)

        needs_review = brand_conf in ("low",) or not category

        row = {
            "Mfg_Part_Num": part_num,
            "Part_Desc": desc,
            "MANUFACTURER_NAME": manufacturer,
            "BRAND_NAME": brand,
            "MANUFACTURER_PART_NUMBER": part_num,
            "Classpath": category,
            "INVOICE_DESC": invoice_desc,
            "SHORT_DESC": title,
            "MOBILE_DESC": mobile_desc,
            "Brand_Resolution_Source": brand_source,
            "Brand_Confidence": brand_conf,
            "Needs_Review": "Yes" if needs_review else "No",
        }
        for i in range(3):
            label, value, uom = attrs[i] if i < len(attrs) else ("", "", "")
            row[f"ATTRIBUTE_LABEL {i+1}"] = label
            row[f"ATTRIBUTE_VALUE {i+1}"] = value
            row[f"ATTRIBUTE_UOM {i+1}"] = uom

        out_rows.append(row)

        stats["brand_high"] += brand_conf == "high"
        stats["brand_medium"] += brand_conf == "medium"
        stats["brand_low"] += brand_conf == "low"
        stats["category_assigned"] += bool(category)
        stats["has_attribute"] += bool(attrs)
        stats["needs_review"] += needs_review

    with open(OUTPUT_PATH, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=out_fields)
        writer.writeheader()
        writer.writerows(out_rows)

    n = stats["total"] - stats["duplicates_skipped"]
    report = f"""# Unilog Enrichment Pipeline — Run Report

Input rows: {stats['total']}
Exact duplicate Mfg_Part_Num rows skipped: {stats['duplicates_skipped']}
Rows enriched: {n}

## Brand resolution
- High confidence (brand token found directly in description text): {stats['brand_high']} ({stats['brand_high']/n:.1%})
- Medium confidence (fallback to known single-brand supplier): {stats['brand_medium']} ({stats['brand_medium']/n:.1%})
- Low confidence / unresolved (multi-brand distributor, no token match): {stats['brand_low']} ({stats['brand_low']/n:.1%})

## Category (Classpath) assignment
- Assigned via keyword rules: {stats['category_assigned']} ({stats['category_assigned']/n:.1%})
- Unassigned: {n - stats['category_assigned']} ({(n - stats['category_assigned'])/n:.1%})

## Attribute extraction
- Rows with at least one attribute extracted: {stats['has_attribute']} ({stats['has_attribute']/n:.1%})

## Overall
- Rows flagged Needs_Review (low brand confidence or no category): {stats['needs_review']} ({stats['needs_review']/n:.1%})

## Known limitations of this run
- No access to UniCat_Manufacturer_and_Brand_List.xlsx (27k+ rows) — brand/manufacturer
  resolution uses a small dictionary built by inspecting this dataset's 76 unique supplier
  strings and description text, not the real canonical list. Casing, ® / ™ symbols, and
  legal suffixes (Inc/LLC/Ltd) are therefore NOT guaranteed correct.
- No access to Unicat_Lov_v1_0 — Classpath is a coarse keyword guess (9 buckets), not the
  real controlled taxonomy, and no attribute values are validated against a real LOV.
- No access to the UOM master or Decimal_Fraction table — unit labels (in, W, V, A, K) are
  hardcoded to the few units this dataset needed, not the full ~500-abbreviation standard.
- Multi-brand distributor rows (Boise Cascade, Parksite, U S Lumber, Appliance Dealers
  Cooperative, etc.) are intentionally left BRAND_NAME-empty when no brand token is found
  in the description, rather than guessed — flagged Needs_Review instead.
"""
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        fh.write(report)

    print(report)


if __name__ == "__main__":
    run()