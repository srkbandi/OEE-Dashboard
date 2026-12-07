# Line OEE dashboard: machine data over MQTT to live OEE

An end-to-end IT/OT data pipeline for a semiconductor assembly and test line. Six simulated machines publish their state and part counts over MQTT, an ingest service validates and stores every message, and a dashboard calculates Overall Equipment Effectiveness (OEE) and shows where production time is lost.

![Dashboard](docs/screenshots/dashboard.png)

## Why I built it

On the shop floor, OEE is the number everyone argues about and few people can trace back to raw machine data. I wanted to build the whole chain myself, the way a plant would: a machine layer that publishes events, a broker, a store, and a calculation that holds up to an engineer's questions. It's the OT side of my [Mini-MES project](https://github.com/<your-username>/mini-mes).

## How it works

```mermaid
flowchart LR
    subgraph OT["Shop floor (simulated)"]
        M1["WB-01..03<br/>wire bonders"]
        M2["MOLD-01<br/>mold press"]
        M3["TST-01..02<br/>final testers"]
    end
    B["MQTT broker<br/>Mosquitto"]
    I["Ingest service<br/>validate + store"]
    D[("SQLite<br/>state_events, counts")]
    Q[("rejected_messages")]
    A["Dashboard<br/>Streamlit + Plotly"]
    M1 & M2 & M3 -- "state, count (JSON)" --> B
    B -- "acme/peoria/assembly/line1/#" --> I
    I --> D
    I -. "malformed" .-> Q
    D --> A
```

**Topics** follow an ISA-95 style Unified Namespace, `enterprise/site/area/line/machine/message`:

```
acme/peoria/assembly/line1/WB-02/state   {"ts": "...", "machine": "WB-02", "state": "DOWN", "reason": "Wire break"}
acme/peoria/assembly/line1/WB-02/count   {"ts": "...", "machine": "WB-02", "good": 29, "reject": 0}
```

**The simulator** behaves like real equipment rather than random noise: breakdowns arrive with exponential time between failures and to repair (each machine has its own MTBF and MTTR), machines starve for material, everyone stops for planned breaks and shift huddles, actual speed runs below nameplate, and each machine type has its own reject rate and fault codes.

**The ingest service** checks every message against the machine list and the schema, quarantines anything malformed in `rejected_messages` instead of dropping it, and stores duplicates idempotently so a QoS 1 redelivery never double-counts parts.

## The OEE calculation

```
Availability = run time / planned production time
Performance  = (ideal cycle time × total units) / run time
Quality      = good units / total units
OEE          = Availability × Performance × Quality
```

- Planned stops (breaks, huddles) are excluded from planned time, so they don't count against availability. Breakdowns and starved time do.
- Line OEE is weighted by each machine's time and units, not a simple average of machine percentages, which would overstate the line.
- The loss waterfall breaks planned time into breakdowns, starved time, speed loss and rejects, ending at fully productive time. The bars add up exactly, which the tests check.

## Run it

**With Docker (the full stack):**

```bash
docker compose up --build
# open http://localhost:8501 and turn on auto-refresh
```

The simulator runs at 60x, so an hour of production arrives every minute.

**Without Docker (backfilled history):**

```bash
pip install -r requirements.txt
python -m oee.simulator --backfill-hours 24
streamlit run app.py
pytest                                   # 7 tests
```

**Live, with your own broker:** start Mosquitto, then run `python -m oee.ingest` and `python -m oee.simulator --live` in two terminals.

## Project layout

```
oee/
  config.py      machines, MTBF/MTTR, shifts, planned stops, topic root
  simulator.py   machine behaviour and MQTT publishing
  ingest.py      MQTT subscriber, validation, storage
  calc.py        OEE, loss waterfall, hourly trend, downtime Pareto
app.py           dashboard
docker-compose.yml, Dockerfile, mosquitto/
tests/
```

## What I'd add next

- Read real PLC tags through OPC UA (for example with `asyncua`) alongside the simulator
- Sparkplug B payloads and birth and death certificates
- TimescaleDB or InfluxDB for long-term history, and Grafana
- Feed DOWN events into the Mini-MES as SEMI E10 state changes

## Skills shown

IT/OT integration · MQTT · Unified Namespace · OEE and loss analysis · Python · SQL · pandas · Plotly · Streamlit · Docker · data validation · automated testing
