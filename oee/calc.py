"""OEE calculations.

    Availability = run time / planned production time
    Performance  = (ideal cycle time x total units) / run time
    Quality      = good units / total units
    OEE          = Availability x Performance x Quality

Planned production time excludes planned stops (breaks, huddles). Unplanned
downtime and starved time count against availability.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

import pandas as pd

from .config import MACHINE_BY_ID


def state_intervals(conn: sqlite3.Connection, start: datetime, end: datetime) -> pd.DataFrame:
    """Each machine's state as intervals clipped to [start, end)."""
    ev = pd.read_sql_query(
        """SELECT machine_id, ts, state, reason,
                  LEAD(ts) OVER (PARTITION BY machine_id ORDER BY ts) AS ts_end
           FROM state_events ORDER BY machine_id, ts""", conn)
    if ev.empty:
        return ev.assign(minutes=[])
    ev["ts"] = pd.to_datetime(ev.ts)
    ev["ts_end"] = pd.to_datetime(ev.ts_end).fillna(pd.Timestamp(end))
    ev["ts"] = ev.ts.clip(lower=pd.Timestamp(start))
    ev["ts_end"] = ev.ts_end.clip(upper=pd.Timestamp(end))
    ev = ev[ev.ts_end > ev.ts].copy()
    ev["minutes"] = (ev.ts_end - ev.ts).dt.total_seconds() / 60
    return ev.reset_index(drop=True)


def counts(conn, start: datetime, end: datetime) -> pd.DataFrame:
    df = pd.read_sql_query(
        "SELECT machine_id, ts, good, reject FROM counts WHERE ts > ? AND ts <= ?",
        conn, params=(start.isoformat(), end.isoformat()))
    df["ts"] = pd.to_datetime(df.ts)
    return df


def oee_by_machine(conn, start: datetime, end: datetime) -> pd.DataFrame:
    iv = state_intervals(conn, start, end)
    ct = counts(conn, start, end)
    rows = []
    for machine_id, spec in MACHINE_BY_ID.items():
        m = iv[iv.machine_id == machine_id]
        c = ct[ct.machine_id == machine_id]
        total_min = m.minutes.sum()
        planned_min = total_min - m.loc[m.state == "PLANNED_STOP", "minutes"].sum()
        run_min = m.loc[m.state == "RUNNING", "minutes"].sum()
        good, reject = int(c.good.sum()), int(c.reject.sum())
        rows.append(metrics(machine_id, spec.kind, spec.ideal_cycle_s, planned_min, run_min,
                            good, reject,
                            down_min=m.loc[m.state == "DOWN", "minutes"].sum(),
                            idle_min=m.loc[m.state == "IDLE", "minutes"].sum()))
    return pd.DataFrame(rows)


def metrics(machine_id, kind, ideal_cycle_s, planned_min, run_min, good, reject,
            down_min=0.0, idle_min=0.0) -> dict:
    total = good + reject
    availability = run_min / planned_min if planned_min else 0.0
    performance = min(1.0, ideal_cycle_s * total / (run_min * 60)) if run_min else 0.0
    quality = good / total if total else 0.0
    return {
        "machine_id": machine_id, "kind": kind,
        "planned_min": round(planned_min, 1), "run_min": round(run_min, 1),
        "down_min": round(down_min, 1), "idle_min": round(idle_min, 1),
        "good": good, "reject": reject,
        "availability": round(availability, 4), "performance": round(performance, 4),
        "quality": round(quality, 4), "oee": round(availability * performance * quality, 4),
    }


def line_oee(by_machine: pd.DataFrame) -> dict:
    """Line-level OEE weighted by each machine's time and units, not a plain average."""
    planned, run = by_machine.planned_min.sum(), by_machine.run_min.sum()
    ideal_min = sum(MACHINE_BY_ID[r.machine_id].ideal_cycle_s * (r.good + r.reject) / 60
                    for r in by_machine.itertuples())
    good, total = by_machine.good.sum(), (by_machine.good + by_machine.reject).sum()
    a = run / planned if planned else 0
    p = min(1.0, ideal_min / run) if run else 0
    q = good / total if total else 0
    return {"availability": a, "performance": p, "quality": q, "oee": a * p * q}


def loss_waterfall(by_machine: pd.DataFrame) -> pd.DataFrame:
    """Planned time broken into the losses that separate it from fully productive time."""
    ideal_good = sum(MACHINE_BY_ID[r.machine_id].ideal_cycle_s * r.good / 60
                     for r in by_machine.itertuples())
    ideal_all = sum(MACHINE_BY_ID[r.machine_id].ideal_cycle_s * (r.good + r.reject) / 60
                    for r in by_machine.itertuples())
    run = by_machine.run_min.sum()
    return pd.DataFrame([
        ("Planned production time", by_machine.planned_min.sum(), "absolute"),
        ("Breakdowns", -by_machine.down_min.sum(), "relative"),
        ("Starved / idle", -by_machine.idle_min.sum(), "relative"),
        ("Speed loss and small stops", -(run - ideal_all), "relative"),
        ("Rejects", -(ideal_all - ideal_good), "relative"),
        ("Fully productive time", ideal_good, "total"),
    ], columns=["step", "minutes", "measure"])


def hourly_oee(conn, start: datetime, end: datetime) -> pd.DataFrame:
    """Line OEE for each hour, for the trend chart."""
    out = []
    for h in pd.date_range(pd.Timestamp(start).ceil("h"), end, freq="h")[:-1]:
        bm = oee_by_machine(conn, h.to_pydatetime(), (h + pd.Timedelta(hours=1)).to_pydatetime())
        if bm.planned_min.sum() > 0:
            out.append({"hour": h, **line_oee(bm)})
    return pd.DataFrame(out)


def downtime_pareto(conn, start: datetime, end: datetime) -> pd.DataFrame:
    iv = state_intervals(conn, start, end)
    d = iv[iv.state.isin(["DOWN", "IDLE"])]
    return (d.groupby(["reason", "machine_id"], as_index=False)
             .agg(minutes=("minutes", "sum"), events=("minutes", "size"))
             .sort_values("minutes", ascending=False))
