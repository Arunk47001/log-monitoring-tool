# How It Works — A Beginner's Guide

This document explains **what every piece of this stack does and why**, assuming
you have never used Prometheus, Loki, Promtail or Grafana before. Every example
here is a real query that works against the running stack.

If you just want to start it: `docker compose up -d --build`, then open
http://localhost:3000. Come back here to understand what you're looking at.

## Contents

1. [The mental model](#1-the-mental-model)
2. [Part 1 — The metrics side (Prometheus)](#2-part-1--the-metrics-side-prometheus)
3. [Part 2 — The logs side (Loki + Promtail)](#3-part-2--the-logs-side-loki--promtail)
4. [Part 3 — Grafana](#4-part-3--grafana)
5. [Part 4 — Alerting](#5-part-4--alerting)
6. [Part 5 — Following the data end to end](#6-part-5--following-the-data-end-to-end)
7. [Part 6 — Docker Compose](#7-part-6--docker-compose)
8. [Cheat sheets](#8-cheat-sheets)
9. [Glossary](#9-glossary)
10. [Common tasks](#10-common-tasks)
11. [Debugging](#11-debugging)

---

## 1. The mental model

### Two kinds of data

Observability tools split telemetry into two very different shapes, and this
project has one pipeline for each.

| | **Metrics** | **Logs** |
|---|---|---|
| What it is | A number, sampled repeatedly over time | A line of text describing one event |
| Example | "CPU is at 32.67% right now" | "Invocation timed out before completion" |
| Good at | Trends, thresholds, alerting, dashboards | Explaining *why* something happened |
| Volume | Small and predictable | Large and bursty |
| Stored by | **Prometheus** | **Loki** |

A metric tells you *the ECS service in Bengaluru is at 95% CPU*. A log tells you
*why*: `Connection pool exhausted, rejecting request`. You need both, which is
why the stack runs both.

### Push vs pull — the single most confusing difference

The two pipelines move data in **opposite directions**:

```
METRICS (pull):   prometheus ──── "give me your numbers" ────▶ metrics-exporter
                             ◀─── here they are ─────────────

LOGS (push):      log-generator ──writes files──▶ promtail ──"here are new lines"──▶ loki
```

- **Prometheus pulls.** Nothing sends data to Prometheus. Every 10 seconds
  Prometheus makes an HTTP request to each target it was configured with and
  reads whatever numbers are there right now. If Prometheus is down, samples are
  simply never collected.
- **Loki is pushed to.** Loki sits and waits. Promtail watches log files, and
  when new lines appear it sends them to Loki over HTTP.

Everything else follows from this. Prometheus needs a *list of addresses to
scrape*; Loki needs *an agent (Promtail) running next to the logs*.

### The whole picture

```
 ┌──────────────────┐  writes JSON      ┌──────────┐   HTTP push    ┌────────┐
 │  log-generator   │  files to a  ────▶│ promtail │ ──────────────▶│  loki  │
 │  (Python)        │  shared volume    └──────────┘                └────┬───┘
 └──────────────────┘                                                    │
                                                                          │ queried by
 ┌──────────────────┐                   ┌────────────┐                   │
 │ metrics-exporter │◀── HTTP scrape ───│ prometheus │◀──────────────────┼── queried by
 │ (Python, :9105)  │   every 10s       └────────────┘                   │
 └──────────────────┘                                                    ▼
                                                              ┌──────────────────┐
                                                              │     grafana      │
                                                              │  (dashboards)    │
                                                              └──────────────────┘
```

Six containers. Two produce fake data, two store it, one ships logs, one draws
pictures.

---

## 2. Part 1 — The metrics side (Prometheus)

### 2.1 What Prometheus actually is

Prometheus is a **time-series database with a built-in scraper**. It does three
jobs:

1. Periodically fetches numbers over HTTP from things it's told to watch.
2. Stores them on disk, timestamped.
3. Answers questions about them in a query language called **PromQL**.

It has a web UI at http://localhost:9090 — useful for poking at raw data even
though Grafana is prettier.

### 2.2 What Prometheus reads: the exposition format

A "Prometheus exporter" is just an HTTP endpoint returning plain text in a
specific format. Ours is at http://localhost:9105/metrics. Open it in a browser —
this is real output:

```
# HELP simulated_cpu_usage_percent Simulated CPU utilisation of an instance, 0-100
# TYPE simulated_cpu_usage_percent gauge
simulated_cpu_usage_percent{instance_id="lambda-ben-01",project="application-analysis",service="lambda",site="bengaluru"} 32.67
simulated_cpu_usage_percent{instance_id="lambda-ben-02",project="application-analysis",service="lambda",site="bengaluru"} 30.03
simulated_cpu_usage_percent{instance_id="batch-ben-01",project="application-analysis",service="batch",site="bengaluru"} 79.91
```

Reading one line:

```
simulated_cpu_usage_percent{instance_id="lambda-ben-01", project="application-analysis", ...} 32.67
└──────── metric name ────┘ └────────────────── labels ──────────────────────────────┘ └value┘
```

- **Metric name** — *what* is being measured.
- **Labels** — key/value pairs saying *which specific thing* this is.
- **Value** — the number, right now.

Notice there is **no timestamp**. The exporter reports "here is the value at the
moment you asked"; Prometheus stamps it with the scrape time. This is why the
exporter is stateless about history — it only ever holds the current value.

### 2.3 Series, and why labels matter so much

Metric name + one exact combination of labels = one **time series**. These are
three *different* series even though the metric name is identical:

```
simulated_cpu_usage_percent{instance_id="lambda-ben-01", site="bengaluru", ...}
simulated_cpu_usage_percent{instance_id="lambda-ben-02", site="bengaluru", ...}
simulated_cpu_usage_percent{instance_id="batch-udu-01",  site="udupi",     ...}
```

Each is stored separately and graphed as its own line. This project produces:

- 2 projects × 3 sites × (3 lambda + 2 batch + 3 ecs instances) = **48 instances**
- × 4 gauges (`cpu`, `memory_usage_mb`, `memory_limit_mb`, `memory_usage_percent`)
- = **192 time series**, sampled every 10 seconds.

Labels are what make dashboards work. Because `site` is a label, you can ask
"average CPU per site" without having created a separate metric per site.

### 2.4 Metric types

| Type | Meaning | Ours |
|------|---------|------|
| **Gauge** | Goes up and down. A snapshot. | `simulated_cpu_usage_percent`, all memory metrics |
| **Counter** | Only ever increases (resets to 0 on restart) | `simulated_anomalies_total`, `simulated_metrics_ticks_total` |
| Histogram / Summary | Distributions of observations | not used here |

The distinction matters when querying: you read a gauge directly, but a counter
is almost always wrapped in `rate()` — see [2.7](#27-promql-from-zero).

### 2.5 How our exporter produces this

[`simulator/metrics_exporter.py`](../simulator/metrics_exporter.py) uses the
official `prometheus_client` library. Three things happen:

**1. Declare the metrics** (once, at import):

```python
cpu_usage = Gauge(
    "simulated_cpu_usage_percent",
    "Simulated CPU utilisation of an instance, 0-100",
    ["project", "site", "service", "instance_id"],   # label names
)
```

**2. Start an HTTP server** that renders whatever the current values are:

```python
start_http_server(config.METRICS_PORT)   # serves :9105/metrics
```

**3. Update values in a background loop.** Every 10 seconds each simulated
instance recomputes itself and writes into the gauge:

```python
cpu_usage.labels(project, site, service, instance_id).set(round(self.cpu, 2))
```

`.labels(...)` picks *which series* to write to; `.set(...)` sets its value.
That's the whole exporter contract — the library handles the text format.

The numbers themselves come from a **mean-reverting random walk** in
`Instance.tick()`: each step pulls the value 25% of the way toward a baseline and
adds random noise, so it wanders realistically instead of jumping around. During
an anomaly window the baseline is swapped for 88–99% (CPU) or 91–98% (memory),
so the value climbs and stays high — which is what makes the alert rules fire.

### 2.6 How Prometheus finds the exporter

[`prometheus/prometheus.yml`](../prometheus/prometheus.yml), annotated:

```yaml
global:
  scrape_interval: 10s        # how often to fetch from every target
  evaluation_interval: 15s    # how often to re-check alerting rules

rule_files:
  - /etc/prometheus/rules/*.yml     # alert definitions (mounted from ./prometheus/rules)

scrape_configs:
  - job_name: simulated-workloads   # a friendly name; becomes the `job` label
    static_configs:
      - targets: ["metrics-exporter:9105"]   # host:port to GET /metrics from
```

Key beginner points:

- `metrics-exporter` is a **Docker Compose service name**. Compose runs a DNS
  server on its network, so containers reach each other by service name — no IP
  addresses, no `localhost`. Inside the Prometheus container, `localhost` means
  *Prometheus itself*, not your laptop.
- `/metrics` is the default path; you only specify it if it differs.
- `job_name` is automatically attached to every scraped series as a `job` label,
  plus an `instance` label with the target address.

Check it worked at http://localhost:9090/targets — every target should say
**UP**. Prometheus also scrapes itself, Loki and Promtail here, so you get the
monitoring system's own health for free.

### 2.7 PromQL from zero

Try these at http://localhost:9090/graph (paste, press Execute, use the Table and
Graph tabs).

**Step 1 — a bare metric name** returns the newest value of every matching
series. This is an *instant vector*: one value per series, at one moment.

```promql
simulated_cpu_usage_percent
```
→ 48 rows.

**Step 2 — filter by label** with `{}`. `=` exact, `!=` not, `=~` regex,
`!~` regex-not.

```promql
simulated_cpu_usage_percent{service="batch"}
simulated_cpu_usage_percent{site=~"bengaluru|udupi"}
```
→ 12 rows, then 32.

**Step 3 — aggregate.** `sum`, `avg`, `min`, `max`, `count`. Without `by`, you
collapse everything to one number; `by (label)` keeps that label as the grouping.

```promql
avg(simulated_cpu_usage_percent)                      # one number: fleet average
avg by (service) (simulated_cpu_usage_percent)        # three numbers: lambda/batch/ecs
max by (site) (simulated_memory_usage_percent)        # worst memory per site
```

This is the single most important idea in PromQL. `by (service)` is what powers
"compare lambda vs batch vs ecs" in dashboard 04.

**Step 4 — compare and count.** A comparison *filters* rather than returning
true/false:

```promql
simulated_cpu_usage_percent > 85       # only the breaching series
count(simulated_cpu_usage_percent > 85)  # how many instances are breaching
```

`count(...)` returns nothing at all when nothing breaches (an empty result, not
zero), which makes graphs vanish. That's why dashboard 04 appends `or vector(0)`
— "if the left side is empty, use the constant 0 instead".

**Step 5 — look back over time** with a range selector `[10m]`. This is a *range
vector* — many samples per series — and can't be graphed directly; it must be fed
to a function:

```promql
avg_over_time(simulated_cpu_usage_percent[10m])   # smoothed 10-minute average
max_over_time(simulated_cpu_usage_percent[1h])    # worst point in the last hour
```

**Step 6 — counters need `rate()`.** A counter's raw value ("47 anomalies since
start") is rarely interesting; the *speed* is:

```promql
rate(simulated_anomalies_total[15m])              # anomalies per second
sum by (kind) (rate(simulated_anomalies_total[15m]))
```

`rate()` also handles counter resets (a restart back to 0) correctly, which is
why you should never compute this by hand.

**Step 7 — arithmetic between metrics.** Series are matched by their labels:

```promql
simulated_memory_usage_mb / simulated_memory_limit_mb * 100
```

This reproduces `simulated_memory_usage_percent` — each `usage_mb` series is
paired with the `limit_mb` series having identical labels.

**Step 8 — top N:**

```promql
topk(5, simulated_memory_usage_percent)
```

---

## 3. Part 2 — The logs side (Loki + Promtail)

### 3.1 Loki's one big idea

Loki describes itself as "Prometheus, but for logs". The design choice that
defines it:

> **Loki indexes only labels, never the log text.**

Traditional log systems (Elasticsearch/Splunk) build a full-text index of every
word — powerful, but expensive in storage and RAM. Loki instead:

- indexes a small set of **labels** (here: `project`, `site`, `service`, `level`),
- stores the raw log lines compressed in chunks,
- and when you search text, it *brute-force greps* the chunks matching your
  labels.

This makes Loki cheap and fast **as long as your label selector narrows things
down first**. It also explains the golden rule in [3.6](#36-label-cardinality--the-rule-that-matters-most).

### 3.2 What a "stream" is

A **stream** is one unique combination of labels — Loki's equivalent of a
Prometheus series. Each stream is an independent, time-ordered sequence of lines.

In this project: `project` (2) × `site` (3) × `service` (3) × `level` (4) =
**up to 72 streams**, plus `filename` and `job`, which Promtail adds automatically.

### 3.3 What the generator writes

[`simulator/log_generator.py`](../simulator/log_generator.py) writes one file per
project/site/service into a shared Docker volume:

```
/var/log/simulated/application-analysis__bengaluru__lambda.log
/var/log/simulated/application-analysis__bengaluru__batch.log
...18 files total
```

Each line is a self-contained JSON object (this is a real line):

```json
{"timestamp": "2026-07-25T17:51:21.503878Z", "project": "device-analysis",
 "site": "udupi", "service": "ecs", "level": "INFO",
 "message": "HTTP POST /api/v1/measurements accepted", "instance_id": "ecs-udu-03",
 "duration_ms": 100.83, "request_id": "94fb6b21-e4a2-4b68-818e-47476a1bebfd"}
```

**Structured (JSON) logging** rather than free text is the point: machines can
parse fields reliably instead of guessing with regexes. Files are rotated at 5 MB
(`RotatingFileHandler`) so the volume can't grow forever.

### 3.4 Promtail: the shipping agent

Promtail has one job: **watch files, turn lines into labelled entries, push to
Loki**. Walking through [`promtail/promtail-config.yaml`](../promtail/promtail-config.yaml)
top to bottom:

```yaml
clients:
  - url: http://loki:3100/loki/api/v1/push   # where to send. `loki` = compose service name
```

```yaml
scrape_configs:
  - job_name: simulated_logs
    static_configs:
      - targets: [localhost]
        labels:
          job: simulated_logs                 # a label put on every line
          __path__: /var/log/simulated/*.log  # which files to tail (glob)
```

`__path__` is special: the double underscore marks it as *instruction, not
label*. It's consumed by Promtail and never reaches Loki. One glob covers all 18
files.

Then the **pipeline stages** — each line passes through these in order:

```yaml
    pipeline_stages:
      - json:                     # STAGE 1: parse the line as JSON
          expressions:            # pull these fields into temporary variables
            timestamp: timestamp
            project: project
            site: site
            service: service
            level: level

      - timestamp:                # STAGE 2: use the log's own time, not "now"
          source: timestamp
          format: RFC3339Nano

      - labels:                   # STAGE 3: promote variables to real Loki labels
          project:
          site:
          service:
          level:
```

Why each stage exists:

- **`json`** extracts values into a scratch map. Extraction alone does *not*
  create labels — it just makes the values available to later stages.
- **`timestamp`** matters more than it looks. Without it, every line gets the
  time Promtail read it. With it, a line generated at 10:00:00 but read at
  10:00:03 is stored at 10:00:00. This is what makes burst-mode backfill work,
  and what keeps latency spikes lined up with the CPU spike that caused them.
- **`labels`** is the deliberate step. Only these four fields become indexed
  labels. `request_id`, `job_id`, `instance_id`, `duration_ms` and `message` stay
  in the line body — searchable at query time, but not indexed.

**Positions file.** Promtail remembers how far it read in each file, in
`/tmp/positions/positions.yaml` (kept on a Docker volume so restarts don't
re-send everything):

```yaml
positions:
  /var/log/simulated/application-analysis__bengaluru__batch.log: "415211"
  /var/log/simulated/application-analysis__bengaluru__ecs.log: "453797"
```

Those are byte offsets. Delete this file and Promtail re-reads from the start —
occasionally a useful reset, usually a source of duplicates.

### 3.5 What Loki does with it

[`loki/loki-config.yaml`](../loki/loki-config.yaml) runs Loki in *single-binary*
mode: ingester, querier, compactor all in one process, storing to local disk. In
production these are separate services backed by S3; for a demo, one container is
plenty.

The parts worth knowing:

```yaml
schema_config:            # how the index is laid out; v13 + tsdb is the current default
limits_config:
  retention_period: 48h   # delete logs older than this
  reject_old_samples_max_age: 168h   # refuse lines with timestamps older than a week
compactor:
  retention_enabled: true # the component that actually enforces retention
```

`reject_old_samples_max_age` is why burst mode backfills *minutes*, not months —
Loki would refuse anything older than 7 days.

### 3.6 Label cardinality — the rule that matters most

**Never use a high-cardinality value as a label.** This is the mistake that
destroys Loki installations, and this project deliberately avoids it.

`request_id` is a UUID — unique per log line. If it were a label:

- every line would be its own stream,
- ~35 lines/second × 86,400s = **3 million streams a day**,
- each holding exactly one line, each needing an index entry and an open chunk.

Loki would spend all its memory on bookkeeping. Meanwhile as a *body field* it
costs nothing and is still perfectly searchable:

```logql
{job="simulated_logs"} |= "94fb6b21-e4a2-4b68-818e-47476a1bebfd"
```

The rule of thumb: a label is a good label if you can imagine a dropdown listing
all its possible values. `site` (3 values) yes; `request_id` (unbounded) no.
The same rule applies to Prometheus labels, for the same reason — which is why
`instance_id` (48 values, bounded) is fine there.

### 3.7 LogQL from zero

Try these in Grafana → **Explore** → pick the **Loki** datasource, or on
dashboard 03.

A LogQL query has up to four parts, added left to right:

```
{selector}  |= "filter"  | parser  | label_filter
    ↑            ↑           ↑            ↑
 required    optional    optional     optional
```

**Step 1 — the stream selector (mandatory).** Always `{...}`, always first:

```logql
{job="simulated_logs"}
{project="device-analysis"}
{job="simulated_logs", service="ecs", level="ERROR"}
```

Multiple labels are ANDed. `=~` gives regex: `{site=~"bengaluru|udupi"}`. You
cannot omit the selector — Loki must know which streams to open before it can do
anything else.

**Step 2 — line filters** search the raw text. These are the fast operations;
put them early.

| Operator | Meaning |
|----------|---------|
| `\|=` | line contains |
| `!=` | line does not contain |
| `\|~` | line matches regex |
| `!~` | line does not match regex |

```logql
{job="simulated_logs"} |= "timeout"
{job="simulated_logs"} |~ "(?i)connection"     # (?i) = case-insensitive
{job="simulated_logs"} != "Health check"
```

The Logs Explorer dashboard's free-text box is exactly this: `` |~ `(?i)$search` ``.
When the box is empty the expression becomes `(?i)`, a valid regex matching
everything — which is why an empty search shows all lines rather than erroring.

**Step 3 — parsers** turn the line body into queryable fields. Ours are JSON, so:

```logql
{job="simulated_logs"} | json
```

Every JSON key becomes a temporary label for the rest of the query.

**Step 4 — label filters** work on parsed fields, including numeric comparisons:

```logql
{job="simulated_logs"} | json | duration_ms > 5000
{job="simulated_logs", level="ERROR"} | json | error_code = "E_OOM"
{job="simulated_logs"} | json | instance_id = "ecs-udu-03"
```

This is the payoff from [3.6](#36-label-cardinality--the-rule-that-matters-most):
`instance_id` isn't indexed, but you can still filter on it precisely.

**Step 5 — metric queries** turn logs into numbers you can graph. Wrap a log
query in a range aggregation and it becomes a time series:

```logql
count_over_time({job="simulated_logs", level="ERROR"}[5m])   # count per stream
sum(rate({job="simulated_logs", level="ERROR"}[5m]))         # errors per second, total
sum by (site) (rate({job="simulated_logs", level="ERROR"}[5m]))   # ...per site
```

`rate()` = lines per second; `count_over_time()` = lines in the window. After
aggregating, the result behaves like Prometheus data — same `sum by (...)`
grammar, graphable in the same panels.

**Step 6 — `unwrap`** extracts a *number* from the body and does maths on it:

```logql
quantile_over_time(0.95, {job="simulated_logs"} | json | unwrap duration_ms [5m]) by (service)
avg_over_time({job="simulated_logs", service="ecs"} | json | unwrap duration_ms [5m])
```

This is how dashboard 04 charts p95 latency *from logs*, without any latency
metric existing. Powerful, but it reads every matching line — keep the selector
tight and the time range short.

### 3.8 The `_extracted` gotcha

If a JSON field has the same name as an existing stream label, Loki keeps both
and renames the parsed one. Run `{job="simulated_logs", service="ecs"} | json`
and look at the labels of a result:

```
level           = INFO      ← the Loki stream label (from Promtail)
level_extracted = INFO      ← the same field, re-parsed from the body
service         = ecs
service_extracted = ecs
detected_level  = INFO      ← added automatically by recent Loki versions
service_name    = ecs       ← ditto
```

Both work for filtering here since they hold identical values, but if you ever
see a filter that "should" match returning nothing, check whether you want
`level` or `level_extracted`. Filtering on the **stream label** (`level`) is
always faster — Loki can skip whole streams without decompressing them.

---

## 4. Part 3 — Grafana

Grafana stores no data. It is a query-and-draw layer that talks to Prometheus and
Loki on your behalf. Three concepts.

### 4.1 Datasources

A datasource is a named connection. Normally you click through a setup wizard;
here they're **provisioned** — defined in a file Grafana reads at startup, so the
stack needs no manual setup:

[`grafana/provisioning/datasources/datasources.yaml`](../grafana/provisioning/datasources/datasources.yaml)

```yaml
datasources:
  - name: Prometheus
    uid: prometheus          # stable ID that dashboards refer to
    type: prometheus
    url: http://prometheus:9090   # compose service name again
    isDefault: true
```

The `uid` is the important bit. Every panel in every dashboard says
`"datasource": {"type": "prometheus", "uid": "prometheus"}`. Keep the uid stable
and dashboards keep working.

### 4.2 Dashboards as code

A Grafana dashboard is a JSON document. Ours live in
[`grafana/dashboards/`](../grafana/dashboards/) and are loaded by
[`grafana/provisioning/dashboards/dashboards.yaml`](../grafana/provisioning/dashboards/dashboards.yaml),
which tells Grafana "watch this directory, re-read it every 30 seconds, put
everything in the *Simulated Observability* folder".

Consequence: **the files are the source of truth.** Editing a provisioned
dashboard in the browser works for exploring, but the change is overwritten on
the next reload. To make an edit permanent: edit in the UI → panel menu →
Inspect → Panel JSON (or dashboard Export) → paste back into the file.

Anatomy of a panel, trimmed from dashboard 01:

```jsonc
{
  "type": "timeseries",                      // how to draw: timeseries|stat|table|logs|heatmap|bargauge|piechart
  "title": "Error log rate by project / service",
  "gridPos": { "h": 9, "w": 12, "x": 0, "y": 15 },   // position on a 24-column grid
  "datasource": { "type": "loki", "uid": "loki" },
  "targets": [                               // the queries (a panel can have several)
    {
      "refId": "A",
      "expr": "sum by (project, service) (rate({job=\"simulated_logs\", level=\"ERROR\"}[5m]))",
      "legendFormat": "{{project}} / {{service}}"    // {{label}} → series name
    }
  ],
  "fieldConfig": {                           // how to format the numbers
    "defaults": {
      "unit": "reqps",                       // axis unit
      "custom": { "fillOpacity": 12 }
    },
    "overrides": [ /* per-series exceptions, e.g. make ERROR red */ ]
  }
}
```

`gridPos` uses a 24-unit-wide grid: `w: 12` is half the screen, `h` is in ~30px
rows. `unit` values are Grafana's own identifiers — `percent`, `reqps`, `ms`,
`decmbytes`, `short`.

### 4.3 Template variables

These are the dropdowns at the top of dashboards 02, 03 and 04. Defined under
`templating.list`:

```jsonc
{
  "name": "project",                                     // referenced as $project
  "type": "query",
  "datasource": { "type": "prometheus", "uid": "prometheus" },
  "query": "label_values(simulated_cpu_usage_percent, project)",   // populates the dropdown
  "multi": true,
  "includeAll": true,
  "allValue": ".*"
}
```

`label_values(metric, label)` asks Prometheus "what values does this label
have?" — so the dropdown discovers `application-analysis` and `device-analysis`
by itself. Nothing is hardcoded; add a third project to `config.py` and it
appears.

Then panels reference it:

```promql
avg(simulated_cpu_usage_percent{project="$project", site=~"$site"})
```

Two rules that trip people up:

1. **Single-select uses `=`, multi-select uses `=~`.** With `multi: true` Grafana
   expands the variable to `(bengaluru|udupi)` — a regex alternation — so the
   matcher must be `=~`, not `=`.
2. **`allValue` is what "All" expands to.** We set `.*` for Prometheus and `.+`
   for Loki. Without it, Grafana builds a giant explicit alternation, which works
   but is slow and ugly.

Dashboard 04 also uses **panel repeat** (`"repeat": "service"`): Grafana clones
the panel once per selected value, so picking all three services renders three
side-by-side CPU charts automatically.

### 4.4 Explore

Grafana → **Explore** (compass icon) is a scratchpad for one-off queries with no
dashboard involved. It's the fastest way to learn LogQL/PromQL: pick a
datasource, type a query, iterate. The **Builder** toggle even constructs queries
from dropdowns and shows you the resulting text.

---

## 5. Part 4 — Alerting

This project alerts in two different places, on purpose, because the two systems
work differently.

### 5.1 Prometheus rules (for CPU and memory)

[`prometheus/rules/alerts.yml`](../prometheus/rules/alerts.yml):

```yaml
- alert: HighCpuUsage
  expr: simulated_cpu_usage_percent > 85    # the condition
  for: 2m                                   # must hold continuously for 2 minutes
  labels:
    severity: warning
  annotations:
    summary: "High CPU on {{ $labels.instance_id }}"
```

How evaluation works, every 15 seconds:

1. Run `expr`. Every series it returns is a *potential* alert.
2. A series that just started matching enters **PENDING**.
3. If it's still matching after `for: 2m`, it becomes **FIRING**.
4. When it stops matching, the alert resolves.

`for` is what suppresses noise — a single 10-second CPU blip never alerts. This
is also why the anomaly windows last 30–120s: long enough that some of them cross
the 2-minute threshold and genuinely fire.

`{{ $labels.instance_id }}` templates the alert message with the offending
series' labels, so you learn *which* instance is unhealthy.

See them at http://localhost:9090/alerts (and their state: inactive / pending /
firing).

### 5.2 Grafana rules (for the log error rate)

Loki *can* evaluate rules itself, but it's simpler to let Grafana do it, and
Grafana-managed rules can query any datasource. Ours are provisioned in
[`grafana/provisioning/alerting/rules.yaml`](../grafana/provisioning/alerting/rules.yaml).

A Grafana rule is a small **pipeline of stages**, each feeding the next:

```
A: query    →  sum(rate({job="simulated_logs", level="ERROR"}[5m]))   against Loki
B: reduce   →  take the last value of A's time series          (a series → one number)
C: threshold→  is B > 3 ?                                       (a number → true/false)
```

`condition: C` names the stage that decides. The reduce step exists because a
query returns a *graph* and an alert needs a *single value* — you must state how
to collapse it (last, mean, max…).

Same `for: 2m` semantics. View them under **Alerting → Alert rules**.

No contact point (email/Slack) is configured, so alerts only appear in Grafana's
UI. Adding one is Alerting → Contact points.

---

## 6. Part 5 — Following the data end to end

### 6.1 One log line's journey

1. **t+0ms** — `log_generator.py` builds a dict, `json.dumps` it, and writes it
   to `/var/log/simulated/device-analysis__udupi__ecs.log`. The file lives on the
   `simulated-logs` Docker volume.
2. **t+~100ms** — Promtail, which has the same volume mounted and is tailing the
   glob, notices the file grew and reads the new bytes.
3. Promtail runs the pipeline: parses the JSON, sets the entry's timestamp from
   the `timestamp` field, promotes `project`/`site`/`service`/`level` to labels.
4. Promtail batches entries and POSTs them to `http://loki:3100/loki/api/v1/push`.
5. Loki's ingester appends the line to the in-memory chunk for that stream, and
   updates its position in `positions.yaml`.
6. **Later** — you open dashboard 03. Grafana sends your LogQL to Loki, Loki
   picks the streams matching your labels, greps their chunks, returns lines.
7. Grafana renders them.

### 6.2 One metric sample's journey

1. **t+0s** — the exporter's background thread calls `Instance.tick()` for all 48
   instances, updating in-memory gauge values. Nothing is sent anywhere.
2. **t+~4s** — Prometheus's scrape timer fires. It GETs
   `http://metrics-exporter:9105/metrics`.
3. The `prometheus_client` library renders all current gauge values as text and
   returns them.
4. Prometheus parses, stamps every value with the scrape time, and appends to its
   TSDB.
5. **Every 15s** — the rule evaluator runs `simulated_cpu_usage_percent > 85` and
   updates alert states.
6. **Later** — Grafana sends PromQL to Prometheus, gets back a series of
   timestamp/value pairs, draws a line.

Note the implication of step 1 vs 2: values change every 10s and are scraped
every 10s, but the two clocks are unsynchronised. Occasionally a value is scraped
twice or skipped. That's normal and expected in a pull-based system.

---

## 7. Part 6 — Docker Compose

[`docker-compose.yml`](../docker-compose.yml) defines all six containers. The
concepts a beginner needs:

**Service names are hostnames.** Compose creates a network where every service is
reachable by name. That's why configs say `http://loki:3100`, not an IP.

**Volumes** — two kinds are used here:

```yaml
volumes:
  - ./loki/loki-config.yaml:/etc/loki/loki-config.yaml:ro   # bind mount: a host file
  - loki-data:/loki                                          # named volume: Docker-managed
```

- **Bind mounts** (`./something:/somewhere`) inject *your config files* into the
  container. `:ro` = read-only.
- **Named volumes** (`loki-data:/loki`) are storage Docker manages for you, used
  for *data that should survive restarts*. `docker compose down -v` deletes them;
  `down` without `-v` keeps them.

The `simulated-logs` volume is the handoff point between the log generator and
Promtail — both mount it, one writes, one reads. Nothing touches your host disk.

**Ports** — `"3000:3000"` maps host port → container port. This is the only
reason you can reach Grafana from your browser; containers talk to each other on
the internal network without any port mapping at all.

**depends_on with healthchecks**:

```yaml
depends_on:
  loki:
    condition: service_healthy
```

Promtail won't start until Loki's healthcheck passes, avoiding a flood of
connection-refused errors on startup. Plain `depends_on` (used for the generator)
only waits for the container to *start*, not to be ready.

**Two services, one image.** `metrics-exporter` and `log-generator` both build
from [`simulator/`](../simulator/) and differ only in their `command:` — one runs
`metrics_exporter.py`, the other `log_generator.py`.

---

## 8. Cheat sheets

### PromQL

```promql
simulated_cpu_usage_percent                       # all series, current value
simulated_cpu_usage_percent{service="batch"}      # filter (= != =~ !~)
avg by (service) (simulated_cpu_usage_percent)    # aggregate, keep one label
sum without (instance_id) (...)                   # aggregate, drop one label
simulated_cpu_usage_percent > 85                  # filter by value
count(... > 85) or vector(0)                      # count, defaulting to 0
avg_over_time(simulated_cpu_usage_percent[10m])   # smooth over a window
rate(simulated_anomalies_total[15m])              # per-second rate of a counter
topk(5, simulated_memory_usage_percent)           # worst 5
```

### LogQL

```logql
{job="simulated_logs"}                              # stream selector (required, first)
{service="ecs", level="ERROR"}                      # multiple labels = AND
{job="simulated_logs"} |= "timeout"                 # line contains
{job="simulated_logs"} |~ "(?i)conn"                # line matches regex
{job="simulated_logs"} | json                       # parse body into fields
{job="simulated_logs"} | json | duration_ms > 5000  # filter on a parsed field
count_over_time({...}[5m])                          # lines per window
sum by (site) (rate({...}[5m]))                     # lines per second, grouped
quantile_over_time(0.95, {...} | json | unwrap duration_ms [5m]) by (service)
```

### URLs

| What | Where |
|------|-------|
| Grafana | http://localhost:3000 (`admin`/`admin`) |
| Prometheus UI / query | http://localhost:9090/graph |
| Prometheus targets | http://localhost:9090/targets |
| Prometheus alerts | http://localhost:9090/alerts |
| Raw metrics from the exporter | http://localhost:9105/metrics |
| Loki readiness | http://localhost:3100/ready |
| Loki known labels | http://localhost:3100/loki/api/v1/labels |

### Commands

```bash
docker compose up -d --build      # start everything
docker compose ps                 # what's running / healthy
docker compose logs -f promtail   # follow one service's logs
docker compose restart log-generator
docker compose down               # stop, keep data
docker compose down -v            # stop, delete data
```

---

## 9. Glossary

| Term | Meaning |
|------|---------|
| **Time series** | A metric name + one exact label combination, sampled over time |
| **Label** | A key/value tag identifying *which* thing a measurement belongs to |
| **Cardinality** | How many distinct values a label has. High = dangerous |
| **Gauge** | A metric that goes up and down |
| **Counter** | A metric that only increases; query with `rate()` |
| **Scrape** | Prometheus fetching `/metrics` from a target |
| **Exporter** | Anything serving metrics in Prometheus format |
| **Target** | An address Prometheus scrapes |
| **Instant vector** | One value per series, at one moment |
| **Range vector** | Many values per series over a window — written `[5m]` |
| **Stream** (Loki) | One unique label combination; Loki's unit of storage |
| **Stream selector** | The `{...}` at the start of every LogQL query |
| **Pipeline stage** | One transformation Promtail applies to a log line |
| **Positions file** | Promtail's bookmark of how far it read each file |
| **Provisioning** | Configuring Grafana from files instead of clicking |
| **Datasource** | A named connection from Grafana to a backend |
| **Template variable** | A dashboard dropdown, referenced as `$name` |
| **Pending / Firing** | Alert states: condition met / met for longer than `for` |
| **TSDB** | Time Series Database — Prometheus's storage engine |

---

## 10. Common tasks

**Make anomalies happen constantly (for a demo):**

```yaml
# docker-compose.yml, under log-generator and metrics-exporter
ANOMALY_PER_MINUTE: "0.5"
```
then `docker compose up -d`.

**Add a fourth site.** Edit `SITES` in
[`simulator/config.py`](../simulator/config.py), add an entry to
`SITE_LOAD_FACTOR`, then `docker compose up -d --build log-generator metrics-exporter`.
Dashboards pick it up automatically — the variables use `label_values()`, so
nothing else needs changing.

**Add a new metric.** In `metrics_exporter.py`: declare a `Gauge` beside the
others, and `.labels(...).set(...)` it inside `Instance.tick()`. Rebuild. It
appears in Prometheus within one scrape.

**Add a panel.** Easiest path: build it in the Grafana UI, then panel menu →
Inspect → Panel JSON, copy it into the `panels` array of the file in
`grafana/dashboards/`, giving it a unique `id` and a `gridPos` that doesn't
overlap. It reloads within 30 seconds.

**Query the APIs directly** (no Grafana):

```bash
curl -s "http://localhost:9090/api/v1/query?query=avg(simulated_cpu_usage_percent)"
curl -s --data-urlencode 'query=sum(rate({job="simulated_logs",level="ERROR"}[5m]))' \
     http://localhost:3100/loki/api/v1/query
```

---

## 11. Debugging

**Work outwards from the data.** The pipeline has clear checkpoints — test them
in order and the broken link is obvious.

*No logs in Grafana?*

1. Are files being written? `docker compose exec log-generator ls -la /var/log/simulated`
2. Is Promtail complaining? `docker compose logs promtail`
3. Does Loki know the labels? http://localhost:3100/loki/api/v1/labels
4. Does a bare query return anything in Explore? `{job="simulated_logs"}`
5. Still nothing? Check your dashboard's **time range** — Loki returns only what
   falls inside it, and a stale "last 5 minutes" after a restart looks empty.

*No metrics?*

1. Does the raw endpoint work? http://localhost:9105/metrics
2. Is the target UP? http://localhost:9090/targets
3. Does the metric exist in Prometheus? Type `simulated_` in
   http://localhost:9090/graph and use autocomplete.

*Dashboard panel empty but the query works in Explore?* Nearly always the
template variables — an unselected `$project`, or `=` where `=~` is needed for a
multi-select.

*Changes to a config file did nothing?* Config files are bind-mounted and read at
startup: `docker compose restart <service>`. Python changes need a rebuild:
`docker compose up -d --build <service>`. Dashboard JSON is the exception — it
reloads by itself every 30s.

---

## Where to go next

- **Prometheus** — https://prometheus.io/docs/prometheus/latest/querying/basics/
- **PromQL examples** — https://prometheus.io/docs/prometheus/latest/querying/examples/
- **Loki / LogQL** — https://grafana.com/docs/loki/latest/query/
- **Promtail stages** — https://grafana.com/docs/loki/latest/send-data/promtail/stages/
- **Grafana panels** — https://grafana.com/docs/grafana/latest/panels-visualizations/
