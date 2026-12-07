from datetime import datetime, timedelta

import pytest

from oee import calc, ingest
from oee.config import TOPIC_ROOT
from oee.simulator import Plant, in_planned_stop

T0 = datetime(2026, 12, 1, 6, 0)


@pytest.fixture
def conn():
    return ingest.connect(":memory:")


def state(conn, machine, t, s, reason=None):
    ingest.handle(conn, f"{TOPIC_ROOT}/{machine}/state",
                  {"ts": t.isoformat(), "machine": machine, "state": s, "reason": reason})


def count(conn, machine, t, good, reject):
    ingest.handle(conn, f"{TOPIC_ROOT}/{machine}/count",
                  {"ts": t.isoformat(), "machine": machine, "good": good, "reject": reject})


def test_textbook_oee():
    # 480 planned min, 400 run min, ideal 1.8 s/unit, 12,000 units, 11,880 good
    m = calc.metrics("WB-01", "Wire bonder", 1.8, 480, 400, 11880, 120)
    assert m["availability"] == pytest.approx(400 / 480, abs=1e-4)
    assert m["performance"] == pytest.approx(1.8 * 12000 / (400 * 60), abs=1e-4)
    assert m["quality"] == pytest.approx(0.99)
    assert m["oee"] == pytest.approx(m["availability"] * m["performance"] * m["quality"], abs=1e-4)


def test_planned_stops_do_not_hurt_availability(conn):
    state(conn, "WB-01", T0, "RUNNING")
    state(conn, "WB-01", T0 + timedelta(minutes=60), "PLANNED_STOP", "Meal break")
    state(conn, "WB-01", T0 + timedelta(minutes=90), "RUNNING")
    count(conn, "WB-01", T0 + timedelta(minutes=1), 30, 0)
    bm = calc.oee_by_machine(conn, T0, T0 + timedelta(minutes=120)).set_index("machine_id")
    assert bm.loc["WB-01", "planned_min"] == 90
    assert bm.loc["WB-01", "availability"] == 1.0


def test_downtime_counts_against_availability(conn):
    state(conn, "TST-01", T0, "RUNNING")
    state(conn, "TST-01", T0 + timedelta(minutes=45), "DOWN", "Handler jam")
    state(conn, "TST-01", T0 + timedelta(minutes=60), "RUNNING")
    bm = calc.oee_by_machine(conn, T0, T0 + timedelta(minutes=60)).set_index("machine_id")
    assert bm.loc["TST-01", "availability"] == 0.75
    assert bm.loc["TST-01", "down_min"] == 15
    par = calc.downtime_pareto(conn, T0, T0 + timedelta(minutes=60))
    assert par.iloc[0].reason == "Handler jam"


def test_bad_messages_are_quarantined_not_stored(conn):
    assert not ingest.handle(conn, f"{TOPIC_ROOT}/WB-01/count", b"not json")
    assert not ingest.handle(conn, f"{TOPIC_ROOT}/XX-99/state",
                             {"ts": T0.isoformat(), "machine": "XX-99", "state": "RUNNING"})
    assert not ingest.handle(conn, f"{TOPIC_ROOT}/WB-01/state",
                             {"ts": T0.isoformat(), "machine": "WB-01", "state": "EXPLODED"})
    assert not ingest.handle(conn, f"{TOPIC_ROOT}/WB-01/count",
                             {"ts": T0.isoformat(), "machine": "WB-01", "good": -5, "reject": 0})
    assert conn.execute("SELECT COUNT(*) FROM rejected_messages").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM counts").fetchone()[0] == 0


def test_duplicate_messages_are_idempotent(conn):
    for _ in range(3):
        count(conn, "WB-01", T0, 30, 1)
    assert conn.execute("SELECT SUM(good) FROM counts").fetchone()[0] == 30


def test_simulator_is_deterministic_and_waterfall_balances(conn):
    a, b = [], []
    Plant(seed=1).run(T0, 120, lambda t, p: a.append((t, p)))
    Plant(seed=1).run(T0, 120, lambda t, p: b.append((t, p)))
    assert a == b

    Plant(seed=1).run(T0, 24 * 60, ingest.db_sink(conn))
    bm = calc.oee_by_machine(conn, T0, T0 + timedelta(hours=24))
    wf = calc.loss_waterfall(bm)
    planned, losses, productive = wf.minutes.iloc[0], wf.minutes.iloc[1:-1].sum(), wf.minutes.iloc[-1]
    assert planned + losses == pytest.approx(productive)
    line = calc.line_oee(bm)
    assert 0.5 < line["oee"] < 0.95          # a believable plant, not a perfect one


def test_planned_stop_schedule():
    assert in_planned_stop(datetime(2026, 12, 1, 11, 45)) == "Meal break"
    assert in_planned_stop(datetime(2026, 12, 1, 12, 0)) is None
