"""Live OEE dashboard.

    streamlit run app.py
"""
from __future__ import annotations

import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from oee import calc, config, ingest

st.set_page_config(page_title="Line 1 OEE", page_icon="📈", layout="wide")

if not Path(config.DB_PATH).exists():
    subprocess.run([sys.executable, "-m", "oee.simulator", "--backfill-hours", "24"], check=True)


@st.cache_resource
def get_conn():
    return ingest.connect(config.DB_PATH)


conn = get_conn()
STATE_COLORS = {"RUNNING": "#198754", "IDLE": "#ffc107", "DOWN": "#dc3545", "PLANNED_STOP": "#adb5bd"}

st.title("Line 1 OEE · assembly and test")
st.caption(f"Machines publish state and counts over MQTT to `{config.TOPIC_ROOT}/#`; "
           "an ingest service stores them and this page calculates OEE.")

window = st.radio("Window", ["Last 8 hours", "Last 24 hours", "Current shift"], horizontal=True)
live = st.toggle("Auto-refresh every 10 s", value=False)


@st.fragment(run_every="10s" if live else None)
def dashboard():
    last = conn.execute("SELECT MAX(ts) FROM counts").fetchone()[0]
    if last is None:
        st.info("Waiting for machine data. Start the simulator and ingest service.")
        return
    end = datetime.fromisoformat(last)
    if window == "Last 8 hours":
        start = end - timedelta(hours=8)
    elif window == "Last 24 hours":
        start = end - timedelta(hours=24)
    else:
        shift_h = max(h for h in config.SHIFT_START_HOURS if h <= end.hour) \
            if end.hour >= min(config.SHIFT_START_HOURS) else max(config.SHIFT_START_HOURS)
        start = end.replace(hour=shift_h, minute=0, second=0)
        if start > end:
            start -= timedelta(days=1)

    bm = calc.oee_by_machine(conn, start, end)
    line = calc.line_oee(bm)
    st.caption(f"{start:%b %d %H:%M} to {end:%b %d %H:%M} · data as of {end:%H:%M}")

    cols = st.columns(4)
    for col, key in zip(cols, ["oee", "availability", "performance", "quality"]):
        col.metric(key.title() if key != "oee" else "Line OEE", f"{line[key]:.1%}")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("OEE by machine")
        show = bm[["machine_id", "kind", "oee", "availability", "performance", "quality",
                   "good", "reject", "down_min"]].sort_values("oee")
        pct = {c: st.column_config.ProgressColumn(c.title() if c != "oee" else "OEE", format="percent",
                                                  min_value=0, max_value=1)
               for c in ["oee", "availability", "performance", "quality"]}
        st.dataframe(show, hide_index=True, width="stretch",
                     column_config={**pct, "down_min": st.column_config.NumberColumn("Down (min)"),
                                    "machine_id": "Machine", "kind": "Type"})
    with right:
        st.subheader("Where the time went")
        wf = calc.loss_waterfall(bm)
        fig = go.Figure(go.Waterfall(
            orientation="v", measure=wf.measure, x=wf.step, y=wf.minutes.round(0),
            text=[f"{v:,.0f}" for v in wf.minutes], textposition="outside",
            decreasing={"marker": {"color": "#dc3545"}}, totals={"marker": {"color": "#0d6efd"}},
            connector={"line": {"color": "#ced4da"}}))
        fig.update_layout(height=360, margin=dict(t=10, b=10), yaxis_title="Machine minutes",
                          showlegend=False)
        st.plotly_chart(fig, width="stretch")

    a, b = st.columns(2)
    with a:
        st.subheader("Hourly line OEE")
        hourly = calc.hourly_oee(conn, start, end)
        if not hourly.empty:
            fig = px.line(hourly, x="hour", y=["oee", "availability", "performance"], markers=True,
                          labels={"value": "", "hour": "", "variable": ""})
            fig.add_hline(y=0.85, line_dash="dot", line_color="#6c757d",
                          annotation_text="85% world-class benchmark")
            fig.update_layout(height=340, margin=dict(t=10, b=10), yaxis_tickformat=".0%",
                              legend=dict(orientation="h", y=1.1))
            st.plotly_chart(fig, width="stretch")
    with b:
        st.subheader("Downtime Pareto")
        par = calc.downtime_pareto(conn, start, end)
        if not par.empty:
            by_reason = par.groupby("reason", as_index=False).minutes.sum().sort_values("minutes")
            fig = px.bar(by_reason, x="minutes", y="reason", orientation="h",
                         labels={"reason": "", "minutes": "Minutes"})
            fig.update_traces(marker_color="#dc3545")
            fig.update_layout(height=340, margin=dict(t=10, b=10))
            st.plotly_chart(fig, width="stretch")

    st.subheader("Machine state timeline")
    iv = calc.state_intervals(conn, max(start, end - timedelta(hours=8)), end)
    if not iv.empty:
        fig = px.timeline(iv, x_start="ts", x_end="ts_end", y="machine_id", color="state",
                          color_discrete_map=STATE_COLORS, hover_data=["reason", "minutes"],
                          labels={"machine_id": ""})
        fig.update_yaxes(categoryorder="category descending")
        fig.update_layout(height=320, margin=dict(t=10, b=10), legend_title_text="")
        st.plotly_chart(fig, width="stretch")

    bad = conn.execute("SELECT COUNT(*) FROM rejected_messages").fetchone()[0]
    if bad:
        st.warning(f"{bad} malformed messages were quarantined in `rejected_messages`.")


dashboard()
