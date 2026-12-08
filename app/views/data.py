"""Data: load the sample, import a file, history and reset."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from common import fmt_date, fmt_when, get_conn, get_registry, page

from mybalance import dataset

TABS = ["Load sample", "Import file", "History"]
FORMAT_HELP = """
**Format.** One row per reading with the columns `date`, `metric_id`, `value` and, optionally,
`source`. Dates look like `2026-12-05`. Values are numbers; times of day are `HH:MM` in local time
(a bedtime after midnight can be written `25:30`). Several readings on one day are fine: steps and
food are added up, blood pressure is averaged, sleep score keeps the last one.

JSON works too: `{"observations": [{"date": "2026-12-05", "metric_id": "steps", "value": 8200}]}`.

To say where you worked each day, upload a separate CSV with `date,location,timezone`
(for example `2026-12-05,seattle,America/Los_Angeles`).
"""

reg = get_registry()
st.title("Data")
st.write("Load the sample dataset or import your own file. Everything stays on this computer.")
st.session_state.setdefault("data_tab", "Load sample")
load_tab, import_tab, history_tab = st.tabs(TABS, key="data_tab", on_change="rerun")


# ------------------------------------------------------------------ report


def render_report(rep: dataset.ImportReport, key: str) -> None:
    st.subheader(f"Import report · {rep.file_name}")
    if rep.rows_skipped == 0:
        st.success(f"All {rep.rows_loaded:,} rows loaded.")
    elif rep.rows_loaded == 0:
        st.error(f"No rows loaded. All {rep.rows_read:,} rows were skipped for the reasons below.")
    else:
        st.warning(
            f"Imported with some rows skipped. {rep.rows_loaded:,} of {rep.rows_read:,} rows "
            f"loaded; {rep.rows_skipped:,} skipped for the reasons below."
        )
    c1, c2, c3 = st.columns(3)
    c1.metric("Rows read", f"{rep.rows_read:,}")
    c2.metric("Loaded", f"{rep.rows_loaded:,}")
    share = rep.rows_skipped / rep.rows_read if rep.rows_read else 0
    c3.metric("Skipped", f"{rep.rows_skipped:,}")
    if rep.rows_skipped:
        c3.caption(f"{share:.1%} of rows")
    if rep.per_metric:
        st.markdown("**Loaded, by metric**")
        df = pd.DataFrame(rep.per_metric)
        df["first_date"] = [fmt_date(pd.Timestamp(d).date()) for d in df["first_date"]]
        df["last_date"] = [fmt_date(pd.Timestamp(d).date()) for d in df["last_date"]]
        st.dataframe(
            df[["metric", "rows", "first_date", "last_date", "coverage"]], hide_index=True,
            column_config={
                "metric": "Metric", "rows": st.column_config.NumberColumn("Rows", format="%d"),
                "first_date": "First date", "last_date": "Last date",
                "coverage": st.column_config.ProgressColumn(
                    "Coverage", min_value=0.0, max_value=1.0, format="percent"),
            }, key=f"per_metric_{key}",
        )  # fmt: skip
    if rep.duplicates:
        st.caption(
            f"Info: {rep.duplicates:,} duplicate readings (same date, metric and source) were "
            "combined using each metric's daily rule."
        )
    groups = rep.by_reason()
    if groups:
        st.markdown("**Skipped rows, by reason**")
    for i, (label, rows) in enumerate(groups):
        with st.expander(f"{label} · {len(rows):,} rows", expanded=i == 0):
            st.caption(dataset.REASON_HELP.get(label, ""))
            if label == "Unknown metric":
                ids = rep.unknown_ids()
                st.write("Ids not in the registry: " + ", ".join(
                    f"`{k}` ({v} rows)" for k, v in ids.most_common()) + ".")  # fmt: skip
            examples = [{"Line": r["row"], **{k: r["data"].get(k, "") for k in
                         ("date", "metric_id", "value")}} for r in rows[:5]]  # fmt: skip
            st.dataframe(examples, hide_index=True, key=f"skip_{key}_{i}")
            if len(rows) > 5:
                st.caption("First 5 shown")


def render_rejected(name: str, message: str) -> None:
    st.error(
        f"**We couldn't import {name}**\n\n{message}\n\n"
        "Nothing was imported, and your existing data was not changed."
    )
    st.write("Fix the file and try again, or start from the template.")


# ------------------------------------------------------------------ load sample


@st.dialog("Replace sample data?")
def confirm_replace(scenario: str, current: str) -> None:
    label = dataset.SCENARIO_LABELS[scenario]
    st.write(f"This replaces the current sample data ({current}) with {label}. "
             "Data you imported from files is kept.")  # fmt: skip
    a, b = st.columns(2)
    if a.button("Cancel"):
        st.rerun()
    if b.button("Replace", type="primary"):
        st.session_state["pending_sample"] = scenario
        st.rerun()


def run_sample_load(scenario: str) -> None:
    label = dataset.SCENARIO_LABELS[scenario]
    conn = get_conn()
    try:
        with st.status(f"Loading {label} sample data…", expanded=True) as status:
            rep = dataset.load_sample(conn, reg, scenario, progress=lambda m: st.write(f"✓ {m}"))
            status.update(label=f"Loaded {label}", state="complete")
        s = dataset.summary(conn, reg)
    finally:
        conn.close()
    st.session_state["sample_done"] = (
        f"Loaded {label}: {rep.rows_loaded:,} rows, {fmt_date(s.start)} to {fmt_date(s.end)}."
    )


with load_tab:
    st.subheader("Choose a sample dataset")
    persona_caption = (
        "A made-up professional on Korea meeting hours who works from Seattle, Korea and India "
        "each quarter. 12 months of data with built-in patterns (late Seattle nights, fewer "
        "steps in Korea, jet lag and more) for myBalance to find. Food logged now and then, "
        "mostly in Seattle."
    )
    show_tests = st.toggle(
        "Show test datasets",
        help="Datasets used to check that myBalance works: one with no patterns (it should find "
        "nothing) and three for the experiment tracker. You don't need these.",
    )
    if not show_tests:
        scenario = "persona"
        with st.container(border=True):
            st.markdown(f"**{dataset.SCENARIO_LABELS['persona']}**")
            st.caption(persona_caption)
    else:
        options = ["persona", "control", "exp_real_effect", "exp_no_effect", "exp_low_adherence"]
        captions = [
            persona_caption,
            "Same travel and calendar, no patterns. myBalance should find no insights here.",
            "The sample professional plus a 4-week walking experiment that works.",
            "The sample professional plus an experiment that changes nothing.",
            "The sample professional plus an experiment followed on only 30% of days.",
        ]
        scenario = st.radio("Sample dataset", options, captions=captions, key="scenario",
                            format_func=lambda k: dataset.SCENARIO_LABELS[k],
                            label_visibility="collapsed")  # fmt: skip
    conn = get_conn()
    current = dataset.has_sample(conn)
    conn.close()
    if current:
        st.warning(f"You already have sample data loaded ({current}). Loading again replaces "
                   "the current sample data. Data you imported from files is kept.")  # fmt: skip
    pending = st.session_state.pop("pending_sample", None)
    if st.button("Load sample data", type="primary", key="load_sample"):
        if current:
            confirm_replace(scenario, current)
        else:
            pending = scenario
    if pending:
        run_sample_load(pending)
        st.rerun()  # refresh the sidebar dataset name and the replace warning
    if done := st.session_state.get("sample_done"):
        st.success(done)
        if st.button("Go to Home"):
            st.session_state.pop("sample_done", None)
            st.switch_page(page("home.py"))


# ------------------------------------------------------------------ import file

with import_tab:
    st.subheader("Import a file")
    st.write("CSV or JSON in the myBalance format: one row per reading with "
             "`date`, `metric_id`, `value`.")  # fmt: skip
    with st.expander("See the format and examples"):
        st.markdown(FORMAT_HELP)
        st.markdown("**Metric ids, units and allowed ranges**")
        ref = pd.read_csv(pd.io.common.StringIO(dataset.metrics_reference_csv(reg)))
        st.dataframe(ref, hide_index=True)
    with st.container(border=True):
        st.markdown("**Start from a template**")
        st.caption("A ready-to-fill file with every metric id and a few example rows. "
                   "Delete the examples and add your own.")  # fmt: skip
        row = st.container(horizontal=True)
        b1 = b2 = b3 = b4 = b5 = row
        b1.download_button("Download CSV template", dataset.template_csv(reg),
                           "mybalance_template.csv", "text/csv", type="primary")  # fmt: skip
        b2.download_button("JSON", dataset.template_json(reg), "mybalance_template.json",
                           "application/json")  # fmt: skip
        b3.download_button("Locations", dataset.locations_template(),
                           "mybalance_locations_template.csv", "text/csv")  # fmt: skip
        b4.download_button("Metrics reference", dataset.metrics_reference_csv(reg),
                           "mybalance_metrics_reference.csv", "text/csv")  # fmt: skip
        b5.download_button("Sample week", dataset.sample_week_csv(),
                           "mybalance_sample_week.csv", "text/csv")  # fmt: skip
    upload = st.file_uploader("Drop a CSV or JSON file", type=["csv", "json"], key="upload")
    if st.button("Import", type="primary", disabled=upload is None, key="do_import"):
        assert upload is not None
        conn = get_conn()
        try:
            rep = dataset.import_file(conn, reg, upload.name, upload.getvalue())
            st.session_state["last_import"] = ("ok", rep)
        except dataset.ImportRejected as exc:
            st.session_state["last_import"] = ("rejected", (upload.name, str(exc)))
        finally:
            conn.close()
        st.rerun()  # refresh the sidebar dataset name
    last = st.session_state.get("last_import")
    if last and last[0] == "ok":
        render_report(last[1], "last")
    elif last:
        render_rejected(*last[1])
        st.download_button("Download CSV template", dataset.template_csv(reg),
                           "mybalance_template.csv", "text/csv", key="tpl_after_fail")  # fmt: skip


# ------------------------------------------------------------------ history & reset


@st.dialog("Clear all data?")
def confirm_clear(values: int, imports: int) -> None:
    st.write(f"This deletes {values:,} values and {imports:,} imports. It can't be undone, but "
             "you can import your files again.")  # fmt: skip
    typed = st.text_input("Type DELETE to confirm")
    a, b = st.columns(2)
    if a.button("Cancel"):
        st.rerun()
    if b.button("Delete everything", type="primary", disabled=typed != "DELETE"):
        conn = get_conn()
        dataset.clear_all(conn)
        conn.close()
        st.session_state.pop("last_import", None)
        st.session_state.pop("sample_done", None)
        st.session_state["cleared"] = True
        st.switch_page(page("home.py"))


with history_tab:
    st.subheader("Past imports")
    conn = get_conn()
    hist = dataset.history(conn)
    values, imports = dataset.counts(conn)
    conn.close()
    if not hist:
        st.info("No imports yet.")
    else:
        table = pd.DataFrame([{
            "When": fmt_when(h["when"]), "Source": h["source"], "File or dataset": h["name"],
            "Rows read": "–" if h["rows_read"] is None else f"{h['rows_read']:,}",
            "Loaded": "–" if h["rows_loaded"] is None else f"{h['rows_loaded']:,}",
            "Skipped": h["rows_skipped"] if isinstance(h["rows_skipped"], str)
            else f"{h['rows_skipped']:,}",
        } for h in hist])  # fmt: skip
        sel = st.dataframe(table, hide_index=True, on_select="rerun",
                           selection_mode="single-row", key="history")  # fmt: skip
        rows = sel.selection.rows if sel else []
        if rows:
            h = hist[rows[0]]
            if h["rejected"]:
                render_rejected(h["name"], h["rejected"])
            elif "per_metric" in h["report"]:
                render_report(dataset.ImportReport.from_json(h["report"]), f"h{h['id']}")
        else:
            st.caption("Select a row to open its full import report.")
    st.divider()
    st.subheader("Clear all data")
    st.write("Deletes every imported value and the import history from this computer. "
             "Your original files are not touched.")  # fmt: skip
    if st.button("Clear all data…", disabled=not hist, key="clear_all"):
        confirm_clear(values, imports)
