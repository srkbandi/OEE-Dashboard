"""Subscribe to the line's MQTT topics and store every message in SQLite.

    python -m oee.ingest

The same `handle()` function is used for live MQTT messages and for the
simulator's offline backfill, so both paths store data identically.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS state_events (
    machine_id TEXT NOT NULL,
    ts         TEXT NOT NULL,
    state      TEXT NOT NULL CHECK (state IN ('RUNNING','IDLE','DOWN','PLANNED_STOP')),
    reason     TEXT,
    PRIMARY KEY (machine_id, ts)
);
CREATE TABLE IF NOT EXISTS counts (
    machine_id TEXT NOT NULL,
    ts         TEXT NOT NULL,          -- end of the one-minute interval
    good       INTEGER NOT NULL CHECK (good >= 0),
    reject     INTEGER NOT NULL CHECK (reject >= 0),
    PRIMARY KEY (machine_id, ts)
);
CREATE TABLE IF NOT EXISTS rejected_messages (
    received   TEXT DEFAULT CURRENT_TIMESTAMP,
    topic      TEXT,
    payload    TEXT,
    error      TEXT
);
"""


def connect(path=config.DB_PATH, reset=False) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        if reset:
            Path(path).unlink(missing_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def handle(conn: sqlite3.Connection, topic: str, payload: dict | bytes | str) -> bool:
    """Validate and store one message. Bad messages are kept for review, never dropped."""
    try:
        msg = payload if isinstance(payload, dict) else json.loads(payload)
        kind = topic.rsplit("/", 1)[-1]
        machine = topic.rsplit("/", 2)[-2]
        if machine not in config.MACHINE_BY_ID or msg.get("machine") != machine:
            raise ValueError(f"unknown or mismatched machine {machine!r}")
        if kind == "state":
            conn.execute("INSERT OR REPLACE INTO state_events VALUES (?, ?, ?, ?)",
                         (machine, msg["ts"], msg["state"], msg.get("reason")))
        elif kind == "count":
            conn.execute("INSERT OR REPLACE INTO counts VALUES (?, ?, ?, ?)",
                         (machine, msg["ts"], int(msg["good"]), int(msg["reject"])))
        else:
            raise ValueError(f"unknown message type {kind!r}")
        return True
    except (ValueError, KeyError, TypeError, sqlite3.IntegrityError) as e:
        if isinstance(payload, dict):
            raw = json.dumps(payload, default=str)
        elif isinstance(payload, bytes):
            raw = payload.decode(errors="replace")
        else:
            raw = str(payload)
        conn.execute("INSERT INTO rejected_messages (topic, payload, error) VALUES (?, ?, ?)",
                     (topic, raw, str(e)))
        return False


def db_sink(conn):
    return lambda topic, payload: handle(conn, topic, payload)


def main():
    import paho.mqtt.client as mqtt

    conn = connect()
    pending = {"n": 0}

    def on_connect(client, userdata, flags, reason_code, properties):
        client.subscribe(f"{config.TOPIC_ROOT}/#", qos=1)
        print(f"Subscribed to {config.TOPIC_ROOT}/#")

    def on_message(client, userdata, msg):
        handle(conn, msg.topic, msg.payload)
        pending["n"] += 1
        if pending["n"] >= 20:              # commit in small batches
            conn.commit()
            pending["n"] = 0

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="line1-ingest")
    client.on_connect, client.on_message = on_connect, on_message
    client.connect(config.MQTT_HOST, config.MQTT_PORT)
    client.loop_forever()


if __name__ == "__main__":
    main()
