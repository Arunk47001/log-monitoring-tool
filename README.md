# Multi-Project Log, CPU & Memory Monitoring Platform

A fully dockerized observability stack that **simulates** logs, CPU and memory
telemetry for 2 projects × 3 sites × 3 services (18 independent streams), ships
them into Loki and Prometheus, and visualises them in pre-provisioned Grafana
dashboards.

No AWS resources are involved — all data comes from Python simulators that mimic
the shape of Lambda / Batch / ECS telemetry. See [docs/usecase.md](docs/usecase.md)
for the original specification.

> **New to Prometheus, Loki, Promtail or Grafana?** Read
> **[docs/how-it-works.md](docs/how-it-works.md)** — a beginner's guide that
> explains what each component does, how they're wired together here, and how to
> write your first PromQL and LogQL queries.

## Quick start

```bash
docker compose up -d --build
```

Then open **http://localhost:3000** (Grafana). Anonymous viewing is enabled; log
in as `admin` / `admin` to edit. Dashboards live in the **Simulated
Observability** folder and start showing data within about a minute.

Tear down (including stored data):

```bash
docker compose down -v
```

## What's running

| Service            | Port   | Purpose                                              |
|--------------------|--------|------------------------------------------------------|
| `grafana`          | 3000   | Dashboards, Explore, Loki-based alerting             |
| `prometheus`       | 9090   | Metrics storage, scraping, threshold alert rules     |
| `loki`             | 3100   | Log storage & querying                               |
| `promtail`         | 9080   | Tails the simulated log files, pushes to Loki        |
| `metrics-exporter` | 9105   | Python `/metrics` endpoint for simulated CPU/memory  |
| `log-generator`    | —      | Python writer of simulated JSON logs                 |

```
log-generator ──writes JSON files──▶ promtail ──push──▶ loki ─────┐
                                                                   ├──▶ grafana
metrics-exporter ◀──scrape── prometheus ──────────────────────────┘
```

The log generator and Promtail share the `simulated-logs` Docker volume; nothing
is written to the host filesystem.

## Simulated hierarchy

```
Project: application-analysis     Project: device-analysis
  Sites:    bengaluru, udupi, dharmapuri
  Services: lambda, batch, ecs
```

18 log streams, and 48 metric-reporting instances (lambda ×3, batch ×2, ecs ×3
per project/site). Each site carries a small load multiplier so the dashboards
aren't uniform — `bengaluru` runs hotter than `udupi`.

### Logs

One JSON object per line, one file per stream:

```json
{"timestamp":"2026-07-25T17:21:06.025855Z","project":"application-analysis",
 "site":"udupi","service":"lambda","level":"DEBUG","message":"Payload size within limits",
 "instance_id":"lambda-udu-02","duration_ms":741.78,
 "request_id":"cf5fd62d-58b7-476c-949d-474c925b3cfc"}
```

`batch` streams carry `job_id` instead of `request_id`; `ERROR` lines also carry
an `error_code`.

Promtail promotes only `project`, `site`, `service` and `level` to Loki labels —
`request_id` / `job_id` / `instance_id` stay in the body and are queried at read
time with `| json`, keeping label cardinality low.

### Metrics

Exposed at http://localhost:9105/metrics:

| Metric                             | Labels                                    |
|------------------------------------|-------------------------------------------|
| `simulated_cpu_usage_percent`      | `project, site, service, instance_id`     |
| `simulated_memory_usage_mb`        | `project, site, service, instance_id`     |
| `simulated_memory_limit_mb`        | `project, site, service, instance_id`     |
| `simulated_memory_usage_percent`   | `project, site, service, instance_id`     |
| `simulated_anomalies_total`        | + `kind` (counter)                        |
| `simulated_metrics_ticks_total`    | — (counter, simulator liveness)           |

Values follow a mean-reverting random walk around a per-service baseline.

### Anomaly injection

Each stream and each instance independently drops into a degraded window —
by default a **5% chance per minute**, lasting 30–120s. During a window:

- logs shift to an error-heavy mix (~40% `ERROR`) at 3–4× the normal volume, and
  `duration_ms` inflates 3–8×;
- instances peg CPU at 88–99% and/or push memory to 91–98% of the limit.

Outside a window `ERROR` sits at roughly 1% of lines, so incidents stand out
clearly against the baseline and reliably trip the alert rules.

## Dashboards

| Dashboard | Contents |
|-----------|----------|
| **01 — Overview (All Projects)** | Fleet stats, stream health matrix (CPU/memory gauges per project/site/service), CPU distribution heatmap, error-rate and log-volume trends, memory pressure top-20 |
| **02 — Project Drill-down** | `project` / `site` / `service` template variables, per-instance CPU and memory, memory-vs-limit, log rate by level, live log tail |
| **03 — Logs Explorer** | Loki-backed search with project/site/service/level filters plus a free-text `search` box (case-insensitive), log-rate histogram, top error codes |
| **04 — CPU & Memory Trends** | lambda vs batch vs ecs comparison, per-site breakdown repeated per service, p95 `duration_ms` unwrapped from logs, count of instances breaching alert thresholds |

Grafana **Explore** works out of the box against both datasources, e.g.:

```logql
{job="simulated_logs", project="device-analysis", service="ecs", level="ERROR"} | json
```

## Alerting

**Prometheus rules** ([prometheus/rules/alerts.yml](prometheus/rules/alerts.yml)) —
view at http://localhost:9090/alerts:

- `HighCpuUsage` — CPU > 85% for 2m
- `HighMemoryUsage` — memory > 90% of limit for 2m
- `SimulatorDown` — exporter not scrapeable for 1m

**Grafana (Loki) rules** ([grafana/provisioning/alerting/rules.yaml](grafana/provisioning/alerting/rules.yaml)) —
view under Alerting → Alert rules:

- `ERROR log rate spike` — fleet-wide ERROR rate > 3/s for 2m
- `ERROR log rate spike on a single stream` — any one stream > 1/s for 2m

No contact point is provisioned, so alerts fire into Grafana's UI only.

## Configuration

All knobs are environment variables set in [docker-compose.yml](docker-compose.yml).

**Log generator**

| Variable | Default | Meaning |
|----------|---------|---------|
| `LOG_DIR` | `/var/log/simulated` | Directory Promtail tails |
| `LOG_INTERVAL_SECONDS` | `2` | Seconds between emission ticks |
| `LOG_MAX_BYTES` / `LOG_BACKUP_COUNT` | `5242880` / `2` | Per-stream log rotation |
| `MODE` | `continuous` | `continuous` or `burst` |
| `BURST_MINUTES` | `15` | Burst mode: window to backfill |
| `BURST_EVENTS_PER_STREAM` | `400` | Burst mode: events per stream |

**Metrics exporter**

| Variable | Default | Meaning |
|----------|---------|---------|
| `METRICS_PORT` | `9105` | Port for `/metrics` |
| `METRICS_INTERVAL_SECONDS` | `10` | Simulation tick interval |

**Both**

| Variable | Default | Meaning |
|----------|---------|---------|
| `ANOMALY_PER_MINUTE` | `0.05` | Chance per minute a stream/instance enters an anomaly window |
| `ANOMALY_MIN_SECONDS` / `ANOMALY_MAX_SECONDS` | `30` / `120` | Anomaly window length |

`ANOMALY_PER_MINUTE` is deliberately expressed per minute rather than per tick,
so the two simulators inject anomalies at the same real-world rate despite
ticking at different intervals.

### Burst mode

For a quick demo, backfill a window of history instead of waiting for it:

```bash
docker compose run --rm -e MODE=burst -e BURST_MINUTES=30 log-generator
```

This writes 30 minutes of backdated logs across all 18 streams and exits.
Metrics cannot be backfilled (Prometheus scrapes live), so CPU/memory panels
still need the stack to run for a while.

## Sharing a live demo

To show the running dashboards to someone who isn't on your machine, the stack
can open a public HTTPS tunnel to Grafana using
[Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/).
No Cloudflare account is needed.

```bash
docker compose --profile demo up -d     # starts the stack + the tunnel
./scripts/demo-url.ps1                  # Windows  — prints the public URL
./scripts/demo-url.sh                   # macOS/Linux
```

The script prints something like:

```
  Public Grafana URL:  https://plates-marine-holdings-ne.trycloudflare.com
```

Anyone with that link sees the live dashboards — no login, read-only. When
you're done, close the tunnel but leave the stack running:

```bash
docker compose --profile demo rm -sf cloudflared
```

or stop everything:

```bash
docker compose --profile demo down
```

Notes:

- **Only Grafana is exposed.** Prometheus, Loki and the simulators stay on the
  internal Docker network and are not reachable through the tunnel.
- **The URL is random and changes on every restart** of the `cloudflared`
  container. That's a feature for ad-hoc demos and a nuisance for anything
  permanent — see below.
- The tunnel only lives as long as your machine does. For an always-on demo you
  want a small VM running the stack instead.

### Before you open the tunnel

The default `admin` / `admin` login is fine on localhost and unsafe on the public
internet. **Two things about Grafana make this trickier than it looks** — both
verified against this stack:

1. **`GRAFANA_ADMIN_PASSWORD` only applies when the admin account is first
   created.** Once `grafana-data` exists, changing it in `.env` and restarting
   does nothing at all — the old password keeps working.
2. **Hiding the login form does not block API logins.** With
   `GRAFANA_DISABLE_LOGIN=true` the UI form disappears, but HTTP basic auth
   still authenticates as a full admin.

So pick one of these, not just any single setting:

**Option A — no credential path at all (recommended for a public demo).**
Viewers get read-only dashboards; nobody can log in by any route. In `.env`:

```ini
GRAFANA_DISABLE_LOGIN=true
GRAFANA_BASIC_AUTH=false
```

```bash
docker compose up -d grafana
```

Set both back when you need to edit dashboards again.

**Option B — keep admin access under a real password.** Because of point 1, this
needs the Grafana CLI rather than an env var:

```bash
docker compose exec grafana grafana cli --homepath /usr/share/grafana \
    admin reset-admin-password '<something long and random>'
```

It takes effect immediately, no restart needed. To confirm the old password is
actually dead:

```bash
curl -s -o /dev/null -w "%{http_code}\n" -u admin:admin http://localhost:3000/api/user
# 401 = good.  200 = the old password still works
```

> On Git Bash for Windows, prefix that `docker compose exec` with
> `MSYS_NO_PATHCONV=1`, or Git Bash rewrites `/usr/share/grafana` into a Windows
> path and the command fails with "Could not find config defaults".
> PowerShell needs no prefix.

### Stable URL on your own domain

For a link that doesn't change, create a named tunnel in the Cloudflare Zero
Trust dashboard, point it at `http://grafana:3000`, put the token in `.env` as
`CLOUDFLARE_TUNNEL_TOKEN`, and start the other profile:

```bash
docker compose --profile demo-named up -d
```

## Retention

Short, demo-appropriate defaults: **48h** in both Loki (`retention_period`, with
the compactor enabled) and Prometheus (`--storage.tsdb.retention.time`).

## Project layout

```
├── docker-compose.yml
├── .env.example               # optional overrides (Grafana auth, tunnel token)
├── scripts/                   # demo-url.ps1 / demo-url.sh
├── prometheus/
│   ├── prometheus.yml
│   └── rules/alerts.yml
├── loki/loki-config.yaml
├── promtail/promtail-config.yaml
├── grafana/
│   ├── provisioning/{datasources,dashboards,alerting,plugins}/
│   └── dashboards/            # 4 dashboards, provisioned on startup
├── simulator/
│   ├── config.py              # hierarchy + env configuration
│   ├── log_generator.py
│   ├── metrics_exporter.py
│   ├── requirements.txt
│   └── Dockerfile
└── docs/
    ├── usecase.md         # original specification
    └── how-it-works.md    # beginner's guide to the whole stack
```

## Running the simulators outside Docker

```bash
cd simulator
pip install -r requirements.txt
LOG_DIR=./logs python log_generator.py     # or: python metrics_exporter.py
```

## Notes on the spec's open questions

- `ecs` is used consistently for both projects (the `ece` in the original notes
  was treated as a typo).
- Data is entirely simulated; there is no AWS/CloudWatch integration.
- Retention defaults to 48h for both backends, as suggested for a dev/demo
  environment.

## Troubleshooting

- **No logs in Grafana** — check `docker compose logs promtail`; the generator
  must have created files in the `simulated-logs` volume first.
- **Empty CPU/memory panels** — confirm the exporter target is up at
  http://localhost:9090/targets and returns data at http://localhost:9105/metrics.
- **Dashboard edits disappear** — dashboards are file-provisioned and re-read
  every 30s. Edit the JSON under `grafana/dashboards/`, or Save As a copy.
