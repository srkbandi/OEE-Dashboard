"""Plant configuration: machines, shifts and the MQTT topic layout.

Topics follow an ISA-95 style Unified Namespace:
    <enterprise>/<site>/<area>/<line>/<machine>/<message>
e.g. acme/peoria/assembly/line1/WB-01/state
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

ENTERPRISE, SITE, AREA, LINE = "acme", "peoria", "assembly", "line1"
TOPIC_ROOT = f"{ENTERPRISE}/{SITE}/{AREA}/{LINE}"

MQTT_HOST = os.getenv("MQTT_HOST", "localhost")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
DB_PATH = os.getenv("OEE_DB", "data/oee.db")


@dataclass(frozen=True)
class Machine:
    machine_id: str
    kind: str
    ideal_cycle_s: float           # ideal seconds per unit (nameplate speed)
    mtbf_min: float                # mean minutes between breakdowns
    mttr_min: float                # mean minutes to repair
    reject_rate: float
    faults: tuple[str, ...] = field(default=())


MACHINES = [
    Machine("WB-01", "Wire bonder", 1.8, 260, 18, 0.006,
            ("Bond head alarm", "Wire break", "Vision fail", "Capillary change")),
    Machine("WB-02", "Wire bonder", 1.8, 180, 25, 0.009,
            ("Bond head alarm", "Wire break", "Vision fail", "Capillary change")),
    Machine("WB-03", "Wire bonder", 1.8, 300, 15, 0.005,
            ("Bond head alarm", "Wire break", "Vision fail", "Capillary change")),
    Machine("MOLD-01", "Mold press", 0.6, 420, 35, 0.004,
            ("Transfer ram fault", "Temperature out of range", "Strip jam")),
    Machine("TST-01", "Final tester", 1.2, 200, 30, 0.022,
            ("Handler jam", "Contactor fault", "Tester comm loss")),
    Machine("TST-02", "Final tester", 1.2, 240, 22, 0.020,
            ("Handler jam", "Contactor fault", "Tester comm loss")),
]
MACHINE_BY_ID = {m.machine_id: m for m in MACHINES}

SHIFT_START_HOURS = (6, 18)           # day shift 06:00, night shift 18:00
# Planned stops (not counted against availability): (start hour, start minute, minutes, reason)
PLANNED_STOPS = [(11, 30, 30, "Meal break"), (23, 30, 30, "Meal break"),
                 (2, 0, 15, "Shift huddle"), (14, 0, 15, "Shift huddle")]
