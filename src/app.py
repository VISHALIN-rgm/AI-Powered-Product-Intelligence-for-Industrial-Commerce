"""
Unilog Product Intelligence -- live prototype.
Run with:  streamlit run src\\app.py
"""

import csv
import io
import os
import sys
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
load_dotenv()

import ai_extract
import discover

st.set_page_config(
    page_title="Unilog Product Intelligence",
    page_icon=":material/precision_manufacturing:",
    layout="wide",
)

# --- Visual identity: a small, scoped set of CSS rules (header banner,
# accent-colored badges/buttons, card hover) rather than overriding
# Streamlit's whole theme -- keeps native widgets stable across updates.
st.markdown("""
<style>
.uilg-header {
    background: linear-gradient(135deg, #0f2942 0%, #1a4570 50%, #0d5c63 100%);
    padding: 2rem 2.2rem;
    border-radius: 14px;
    margin-bottom: 1.6rem;
    box-shadow: 0 4px 20px rgba(13, 92, 99, 0.25);
}
.uilg-header h1 {
    color: #ffffff;
    font-size: 1.9rem;
    font-weight: 700;
    margin: 0 0 0.3rem 0;
}
.uilg-header p {
    color: #b9d6e8;
    font-size: 0.95rem;
    margin: 0;
}
.uilg-chip {
    display: inline-block;
    background: rgba(255,255,255,0.12);
    color: #d7ecf5;
    padding: 0.25rem 0.7rem;
    border-radius: 20px;
    font-size: 0.78rem;
    margin-right: 0.4rem;
    margin-top: 0.7rem;
}
div[data-testid="stButton"] > button[kind="primary"] {
    background: linear-gradient(135deg, #0d5c63 0%, #128a7a 100%);
    border: none;
}
div[data-testid="stButton"] > button[kind="primary"]:hover {
    background: linear-gradient(135deg, #128a7a 0%, #0d5c63 100%);
}
div[data-testid="stMetric"] {
    background: rgba(13, 92, 99, 0.06);
    border-radius: 10px;
    padding: 0.6rem 0.8rem;
}
</style>
""", unsafe_allow_html=True)

st.markdown("""
<div class="uilg-header">
  <h1>🏭 Unilog Product Intelligence</h1>
  <p>AI-Powered Product Intelligence for Industrial Commerce
 — extraction, discovery, and validation from raw industrial product data</p>
  <span class="uilg-chip">⚡ Live AI extraction</span>
  <span class="uilg-chip">🔎 Web-verified discovery</span>
  <span class="uilg-chip">🧩 Zero hardcoded lookups</span>
</div>
""", unsafe_allow_html=True)

with st.sidebar:
    st.markdown("### 🏭 Unilog Product Intelligence")
    st.caption("AI-Powered Product Intelligence for Industrial Commerce")
    st.divider()
    with st.expander("Architecture", icon=":material/schema:"):
        st.markdown(
            "**1. Extraction** — AI reads raw text, no lookup tables\n\n"
            "**2. Discovery** — web search for anything unresolved\n\n"
            "**3. Merge** — auto-applies only above the confidence bar"
        )
    st.caption("Model: openai/gpt-oss-20b · Search: DuckDuckGo")

if not os.environ.get("GROQ_API_KEY"):
    st.error("GROQ_API_KEY not found in .env", icon=":material/error:")
    st.stop()

tab_single, tab_batch = st.tabs([
    ":material/search: Lookup",
    ":material/table_chart: Batch",
])

# ---------------------------------------------------------------------------
# Single lookup
# ---------------------------------------------------------------------------
with tab_single:
    st.markdown("#### :material/inventory_2: Enter product info")
    col1, col2 = st.columns(2)
    with col1:
        part_num = st.text_input(":material/tag: Part number")
        supplier = st.text_input(":material/local_shipping: Supplier (optional)")
    with col2:
        desc = st.text_area(":material/description: Description", height=100)

    run_discovery = st.checkbox(":material/travel_explore: Web discovery fallback", value=True)

    if st.button("Run extraction", type="primary", icon=":material/bolt:", disabled=not (part_num and desc)):
        with st.status("Extracting...", expanded=False) as status:
            result = ai_extract.call_groq(part_num, supplier, desc)
            needs_review = (
                result.get("confidence") in ("low", "")
                or not result.get("brand")
                or not result.get("category")
            )
            status.update(label="Extraction complete", state="complete")

        st.markdown("#### :material/fact_check: Result")
        c1, c2, c3 = st.columns(3)
        with c1.container(border=True):
            st.metric(":material/label: Brand", result.get("brand") or "—")
        with c2.container(border=True):
            st.metric(":material/category: Category", result.get("category") or "—")
        with c3.container(border=True):
            conf = result.get("confidence", "")
            st.markdown("**:material/verified: Confidence**")
            st.badge(conf.upper() or "—", color={"high": "green", "medium": "orange", "low": "red"}.get(conf, "gray"))

        st.caption(result.get("reasoning", ""))

        with st.expander("Descriptions", icon=":material/description:"):
            st.write("**Invoice:**", result.get("invoice_desc", ""))
            st.write("**Title:**", result.get("title", ""))
            st.write("**Mobile:**", result.get("mobile_desc", ""))

        attrs = result.get("attributes", []) or []
        if attrs:
            with st.expander("Attributes", icon=":material/list_alt:", expanded=True):
                st.dataframe(
                    [{"Label": a.get("label", ""), "Value": a.get("value", ""), "UOM": a.get("uom", "")} for a in attrs],
                    hide_index=True, width="stretch",
                )

        if needs_review and run_discovery:
            with st.status(":material/travel_explore: Searching web...", expanded=False) as status:
                query = discover.clean_query(part_num, desc)
                search_results = discover.search_web(query)
                snippets = discover.format_snippets(search_results)
                disc_result = discover.call_groq(desc, part_num, snippets)
                disc_result["source_is_manufacturer_domain"] = discover.is_manufacturer_domain(
                    disc_result.get("source_url", ""), disc_result.get("brand", "")
                )
                status.update(label="Discovery complete", state="complete")

            if disc_result.get("brand"):
                st.success(f"**{disc_result['brand']}** — {disc_result.get('category') or '—'}",
                            icon=":material/travel_explore:")
                cols = st.columns([3, 1])
                cols[0].caption(disc_result.get("source_url", "—"))
                if disc_result["source_is_manufacturer_domain"]:
                    cols[1].badge("Verified", icon=":material/verified:", color="green")
                else:
                    cols[1].badge("Unverified", icon=":material/warning:", color="orange")
            else:
                st.warning("No confident match found.", icon=":material/warning:")

# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------
with tab_batch:
    st.markdown("#### :material/upload_file: Upload a catalog")
    uploaded = st.file_uploader("Upload CSV", type="csv",
                                  help="Columns: Mfg_Part_Num, Part_Manuf, Part_Desc",
                                  label_visibility="collapsed")
    n_rows = st.slider(":material/table_rows: Rows to process", 1, 50, 10)
    batch_discovery = st.checkbox(":material/travel_explore: Discovery fallback", value=True, key="batch_disc")

    if uploaded and st.button("Run batch", type="primary", icon=":material/bolt:"):
        reader = csv.DictReader(io.StringIO(uploaded.getvalue().decode("utf-8")))
        rows = list(reader)[:n_rows]

        progress = st.progress(0)
        results = []
        for i, r in enumerate(rows):
            supplier = ai_extract.clean_supplier(r.get("Part_Manuf", ""))
            result = ai_extract.call_groq(r["Mfg_Part_Num"], supplier, r["Part_Desc"])
            needs_review = (
                result.get("confidence") in ("low", "")
                or not result.get("brand")
                or not result.get("category")
            )

            row_out = {
                "Part number": r["Mfg_Part_Num"],
                "Description": r["Part_Desc"][:60],
                "Brand": result.get("brand", ""),
                "Category": result.get("category", ""),
                "Confidence": result.get("confidence", ""),
                "Source": "AI",
                "Source URL": "",
            }

            if needs_review and batch_discovery:
                query = discover.clean_query(r["Mfg_Part_Num"], r["Part_Desc"])
                search_results = discover.search_web(query)
                snippets = discover.format_snippets(search_results)
                disc_result = discover.call_groq(r["Part_Desc"], r["Mfg_Part_Num"], snippets)
                is_mfr = discover.is_manufacturer_domain(
                    disc_result.get("source_url", ""), disc_result.get("brand", "")
                )
                if disc_result.get("brand") and disc_result.get("confidence") == "high":
                    row_out["Brand"] = disc_result["brand"]
                    row_out["Category"] = disc_result.get("category", "") or row_out["Category"]
                    row_out["Confidence"] = "high (verified)" if is_mfr else "high (unverified)"
                    row_out["Source"] = "Discovery"
                    row_out["Source URL"] = disc_result.get("source_url", "")

            results.append(row_out)
            progress.progress((i + 1) / len(rows))

        st.markdown("#### :material/analytics: Results")
        st.dataframe(results, width="stretch", hide_index=True)

        found = sum(1 for r in results if r["Brand"])
        via_discovery = sum(1 for r in results if r["Source"] == "Discovery")
        c1, c2 = st.columns(2)
        with c1.container(border=True):
            st.metric(":material/label: Brand found", f"{found}/{len(results)}")
        with c2.container(border=True):
            st.metric(":material/travel_explore: Via discovery", via_discovery)

        csv_buffer = io.StringIO()
        writer = csv.DictWriter(csv_buffer, fieldnames=list(results[0].keys()))
        writer.writeheader()
        writer.writerows(results)
        st.download_button("Download CSV", data=csv_buffer.getvalue(),
                             file_name="batch_results.csv", mime="text/csv",
                             icon=":material/download:")