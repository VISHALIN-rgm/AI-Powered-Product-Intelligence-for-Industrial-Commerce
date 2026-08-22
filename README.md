# Unilog Product Intelligence Pipeline

AI-powered product data enrichment for the **UniHack** challenge — "AI-Powered
Product Intelligence for Industrial Commerce." Turns raw, minimal distributor
data (part number, supplier, short description) into structured,
commerce-ready product records: brand, category, attributes with normalized
units, and generated descriptions.

**No hardcoded brand or category dictionaries.** Every field is produced by
an AI model reasoning over the raw text, with a live web-search fallback for
anything it can't determine confidently. The same code works on a catalog
it has never seen — nothing here is a lookup table tuned to one dataset.

---

## Architecture

```mermaid
flowchart TD
    A[Raw input CSV<br/>Mfg_Part_Num, Part_Manuf, Part_Desc] --> B[1. AI Extraction<br/>ai_extract.py]
    B -->|"brand / category /<br/>attributes / descriptions"| C{Confident?}
    C -->|"high confidence"| F[Structured record]
    C -->|"low confidence"| D[2. Discovery<br/>discover.py]
    D -->|"web search + AI"| E{"High confidence AND<br/>manufacturer's own domain?"}
    E -->|yes| F
    E -->|no| G[Flagged for human review]
    F --> H[3. Merge<br/>merge_discovery.py]
    G --> H
    H --> I[4. Delivery format mapping<br/>map_to_delivery_format.py]
    I --> J[Unilog_Delivery_Format_Output.csv<br/>252-column official schema]

    style B fill:#0d5c63,color:#fff
    style D fill:#1a4570,color:#fff
    style H fill:#128a7a,color:#fff
    style I fill:#0f2942,color:#fff
```

**Live prototype (`app.py`)** sits alongside this pipeline as a Streamlit
app — single-product lookup and small-batch CSV processing, both calling
the same `ai_extract.py` / `discover.py` functions live, not a simulation.

### Why AI-first, not rule-based

An earlier iteration used hand-built dictionaries (brand tokens,
supplier-to-brand maps, keyword category rules) as a fast first pass. That
worked, but those dictionaries were built by inspecting one dataset and
wouldn't generalize to a different catalog without manual re-editing — the
opposite of "Scalable Catalog Engine." The current pipeline replaces that
layer entirely with AI reasoning over raw text, at the cost of needing an
LLM call per unique description instead of an instant lookup.

---

## Setup

```powershell
git clone <your-repo-url>
cd unilog-product-intel

python -m venv venv
venv\Scripts\activate

pip install -r requirements.txt
```

Create `.env` in the project root:
```
GROQ_API_KEY=your_key_here
```
Get a free key at [console.groq.com/keys](https://console.groq.com/keys).

---

## Running it

**Full pipeline, one command:**
```powershell
python src\run_pipeline.py
```
Runs extraction → discovery → merge → delivery-format mapping in sequence.
Produces `output\Unilog_Delivery_Format_Output.csv` — the actual submission
file, matching the official 252-column header exactly.

**Point it at a different catalog:**
```powershell
python src\run_pipeline.py --input data\my_other_catalog.csv
```
(must have the same three columns: `Mfg_Part_Num`, `Part_Manuf`, `Part_Desc`)

**Or run stages individually** (useful for debugging or partial runs):
```powershell
python src\ai_extract.py       # edit the last line to set limit=N or limit=None
python src\discover.py
python src\merge_discovery.py
python src\map_to_delivery_format.py
python src\score.py            # self-validation scoring
```

**Live interactive demo:**
```powershell
streamlit run src\app.py
```
Two tabs: single-product lookup (with live discovery fallback shown step by
step) and batch CSV upload. Try `demo\demo_batch.csv` for a ready-made demo
set mixing easy and hard rows.

Both `ai_extract.py` and `discover.py` are resumable and cached — a
crash, rate limit, or Ctrl+C partway through only costs you the time already
spent; re-running skips everything already succeeded and never re-calls the
API for an identical description twice.

---

## Folder structure

```
unilog-product-intel/
├── data/
│   ├── Unihack__Sample_Dataset_-_Input.csv
│   └── Unihack__Expected_Output_-_Delivery_Format.csv
├── demo/
│   └── demo_batch.csv                    # curated set for live demos
├── src/
│   ├── ai_extract.py                     # AI extraction, no hardcoded data
│   ├── discover.py                       # web search + AI validation
│   ├── merge_discovery.py                # confidence + source-gated merge
│   ├── map_to_delivery_format.py         # maps to the official 252-col schema
│   ├── score.py                          # self-validation scoring
│   ├── run_pipeline.py                   # single-entrypoint runner
│   └── app.py                            # Streamlit live prototype
├── output/
│   ├── Unilog_AI_Extracted_Output.csv
│   ├── Unilog_Discovered_Output.csv
│   ├── Unilog_Final_With_Discovery.csv
│   ├── Unilog_Delivery_Format_Output.csv # <- the actual submission file
│   ├── Validation_Set_Labeled.csv
│   └── Validation_Score_Report.md
├── .env                                   # GROQ_API_KEY (not committed)
├── .gitignore
├── requirements.txt
└── README.md
```

---

## What we didn't have access to

Organizers confirmed only two files were made available: the sample input
and the expected output headers. The Solution Guide references a 200-item
ground truth, a manufacturer/brand master list, category LOV files, and a
UOM standards table — none were separately downloadable.

- **No ground truth** → built a 40-row hand-labeled validation set instead
  (`output/Validation_Set_Labeled.csv`), scored transparently as a
  substitute, not presented as official.
- **No manufacturer/brand master list** → brand answers aren't validated
  against a canonical list.
- **No category LOV** → category is free text in a `Dept>Class` style, not
  a controlled taxonomy.
- **No UOM master** → units come from the model's own knowledge.

Of the official 252-column delivery format, this pipeline genuinely
populates 23 columns (part number, manufacturer/brand, category, three
description formats, up to 3 attributes with UOM, and source URLs for
traceability). The rest — UPC/EAN/GTIN, pricing, images, technical
documents, a third taxonomy level — have zero source data in the two files
provided and are left blank rather than invented.

---

## Known issues

- The AI can make mistakes a fixed rule wouldn't — an early version briefly
  inferred a brand from a part-number prefix instead of the description
  text (caught during testing, fixed by tightening the extraction prompt).
- The free DuckDuckGo search backend used for discovery is intermittently
  rate-limited; `discover.py` retries across three backends but can still
  return no results for obscure internal part numbers.
- Category taxonomy is free text from the model, not validated against a
  controlled vocabulary — self-validation showed this is the weakest field.
