"""Machine simulator that behaves like real equipment on an assembly line.

Each machine runs, starves for material, breaks down at random (exponential
time between failures and to repair), stops for planned breaks, runs a bit
slower than its nameplate speed, and makes some rejects. It reports what it
does as MQTT-style messages:

    .../<machine>/state   {"ts", "machine", "state", "reason"}   on every change
    .../<machine>/count   {"ts", "machine", "good", "reject"}    every minute

Run live against a broker (1 simulated minute per real second by default):
    python -m oee.simulator --live --speed 60

Or backfill history straight into the database with no broker:
    python -m oee.simulator --backfill-hours 24
"""
from __future__ import annotations

import argparse
import json
import random
import time
from datetime import datetime, timedelta
from typing import Callable

from . import config
from .config import MACHINES, PLANNED_STOPS, TOPIC_ROOT, Machine

Sink = Callable[[str, dict], None]          # (topic, payload) -> None


def in_planned_stop(t: datetime) -> str | None:
    for h, m, mins, reason in PLANNED_STOPS:
        start = t.replace(hour=h, minute=m, second=0, microsecond=0)
        if start <= t < start + timedelta(minutes=mins):
            return reason
    return None


class SimMachine:
    def __init__(self, spec: Machine, rng: random.Random):
        self.spec, self.rng = spec, rng
        self.state, self.reason = None, None
        self.until = None                     # end of the current down or idle period
        self.next_failure = None
        self.carry = 0.0                      # fractional units between minutes
        self.speed = rng.uniform(0.80, 0.92)  # share of nameplate speed this machine achieves

    def _set(self, t, state, reason, sink):
        if (state, reason) != (self.state, self.reason):
            self.state, self.reason = state, reason
            sink(f"{TOPIC_ROOT}/{self.spec.machine_id}/state",
                 {"ts": t.isoformat(timespec="seconds"), "machine": self.spec.machine_id,
                  "state": state, "reason": reason})

    def tick(self, t: datetime, sink: Sink) -> None:
        """Advance one simulated minute starting at `t`."""
        if self.next_failure is None:
            self.next_failure = t + timedelta(minutes=self.rng.expovariate(1 / self.spec.mtbf_min))

        planned = in_planned_stop(t)
        if planned:
            self._set(t, "PLANNED_STOP", planned, sink)
        elif self.state in ("DOWN", "IDLE") and t < self.until:
            pass                                               # still stopped
        elif t >= self.next_failure:
            fault = self.rng.choice(self.spec.faults)
            self.until = t + timedelta(minutes=max(2, self.rng.expovariate(1 / self.spec.mttr_min)))
            self.next_failure = self.until + timedelta(
                minutes=self.rng.expovariate(1 / self.spec.mtbf_min))
            self._set(t, "DOWN", fault, sink)
        elif self.rng.random() < 0.004:                        # waiting on upstream material
            self.until = t + timedelta(minutes=self.rng.randint(3, 15))
            self._set(t, "IDLE", "Starved: no lot", sink)
        else:
            self._set(t, "RUNNING", None, sink)

        good = reject = 0
        if self.state == "RUNNING":
            # Small stops and speed variation make actual output fall short of ideal.
            units = 60 / self.spec.ideal_cycle_s * self.speed * self.rng.uniform(0.9, 1.05)
            units += self.carry
            made = int(units)
            self.carry = units - made
            reject = sum(1 for _ in range(made) if self.rng.random() < self.spec.reject_rate)
            good = made - reject
        sink(f"{TOPIC_ROOT}/{self.spec.machine_id}/count",
             {"ts": (t + timedelta(minutes=1)).isoformat(timespec="seconds"),
              "machine": self.spec.machine_id, "good": good, "reject": reject})


class Plant:
    def __init__(self, seed: int = 7):
        rng = random.Random(seed)
        self.machines = [SimMachine(m, random.Random(rng.random())) for m in MACHINES]

    def run(self, start: datetime, minutes: int, sink: Sink, realtime_speed: float | None = None):
        t = start
        for _ in range(minutes):
            for m in self.machines:
                m.tick(t, sink)
            t += timedelta(minutes=1)
            if realtime_speed:
                time.sleep(60 / realtime_speed)
        return t


def mqtt_sink(client) -> Sink:
    def send(topic, payload):
        client.publish(topic, json.dumps(payload), qos=1)
    return send


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="publish to the MQTT broker")
    ap.add_argument("--speed", type=float, default=60, help="simulated minutes per real minute")
    ap.add_argument("--backfill-hours", type=float, default=0,
                    help="write this many hours of history to the database first")
    args = ap.parse_args()

    plant = Plant()
    now = datetime.now().replace(second=0, microsecond=0)
    start = now - timedelta(hours=args.backfill_hours)

    if args.backfill_hours:
        from . import ingest
        conn = ingest.connect(config.DB_PATH, reset=True)
        start = plant.run(start, int(args.backfill_hours * 60), ingest.db_sink(conn))
        conn.commit()
        print(f"Backfilled {args.backfill_hours:g} h of history into {config.DB_PATH}")

    if args.live:
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="line1-simulator")
        client.connect(config.MQTT_HOST, config.MQTT_PORT)
        client.loop_start()
        print(f"Publishing to mqtt://{config.MQTT_HOST}:{config.MQTT_PORT}/{TOPIC_ROOT}/# "
              f"at {args.speed:g}x")
        while True:
            start = plant.run(start, 60, mqtt_sink(client), realtime_speed=args.speed)


if __name__ == "__main__":
    main()
