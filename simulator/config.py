"""Shared configuration for the log generator and metrics exporter.

Everything that defines the simulated world (projects, sites, services) lives
here, alongside the environment-variable knobs documented in the README.
"""

import os

# --------------------------------------------------------------------------
# Hierarchy: 2 projects x 3 sites x 3 services = 18 independent streams
# --------------------------------------------------------------------------

PROJECTS = ["application-analysis", "device-analysis"]
SITES = ["bengaluru", "udupi", "dharmapuri"]
SERVICES = ["lambda", "batch", "ecs"]

# Per-service simulation profile. `instances` is how many simulated
# container/function instances report metrics for that service type.
SERVICE_PROFILES = {
    "lambda": {
        "instances": 3,
        "cpu_base": 25.0,
        "cpu_jitter": 6.0,
        "mem_limit_mb": 512,
        "mem_base_pct": 45.0,
        "mem_jitter": 5.0,
        "duration_ms": (40, 900),
    },
    "batch": {
        "instances": 2,
        "cpu_base": 65.0,
        "cpu_jitter": 10.0,
        "mem_limit_mb": 4096,
        "mem_base_pct": 60.0,
        "mem_jitter": 7.0,
        "duration_ms": (2000, 45000),
    },
    "ecs": {
        "instances": 3,
        "cpu_base": 40.0,
        "cpu_jitter": 8.0,
        "mem_limit_mb": 2048,
        "mem_base_pct": 55.0,
        "mem_jitter": 6.0,
        "duration_ms": (15, 450),
    },
}

# Sites are not identical — a light multiplier keeps dashboards interesting.
SITE_LOAD_FACTOR = {
    "bengaluru": 1.15,
    "udupi": 0.85,
    "dharmapuri": 1.0,
}


def streams():
    """Yield every (project, site, service) combination."""
    for project in PROJECTS:
        for site in SITES:
            for service in SERVICES:
                yield project, site, service


def instances():
    """Yield every (project, site, service, instance_id) combination."""
    for project, site, service in streams():
        count = SERVICE_PROFILES[service]["instances"]
        for index in range(1, count + 1):
            yield project, site, service, instance_id(site, service, index)


def instance_id(site, service, index):
    return f"{service}-{site[:3]}-{index:02d}"


# --------------------------------------------------------------------------
# Environment configuration
# --------------------------------------------------------------------------


def _float(name, default):
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _int(name, default):
    try:
        return int(float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return int(default)


# Log generator
LOG_DIR = os.environ.get("LOG_DIR", "/var/log/simulated")
LOG_INTERVAL_SECONDS = _float("LOG_INTERVAL_SECONDS", 2.0)
LOG_MAX_BYTES = _int("LOG_MAX_BYTES", 5 * 1024 * 1024)
LOG_BACKUP_COUNT = _int("LOG_BACKUP_COUNT", 2)

# "continuous" runs forever; "burst" backfills BURST_MINUTES of logs and exits.
MODE = os.environ.get("MODE", "continuous").strip().lower()
BURST_MINUTES = _float("BURST_MINUTES", 15.0)
BURST_EVENTS_PER_STREAM = _int("BURST_EVENTS_PER_STREAM", 400)

# Metrics exporter
METRICS_PORT = _int("METRICS_PORT", 9105)
METRICS_INTERVAL_SECONDS = _float("METRICS_INTERVAL_SECONDS", 10.0)

# Anomaly injection. Expressed per *minute* rather than per tick so the log
# generator (2s ticks) and the metrics exporter (10s ticks) inject anomalies at
# the same real-world rate: the chance that a given stream/instance enters a
# degraded window (error burst / CPU peg / memory pressure) in any given minute.
ANOMALY_PER_MINUTE = _float("ANOMALY_PER_MINUTE", 0.05)
ANOMALY_MIN_SECONDS = _float("ANOMALY_MIN_SECONDS", 30.0)
ANOMALY_MAX_SECONDS = _float("ANOMALY_MAX_SECONDS", 120.0)


def anomaly_probability(tick_seconds):
    """Per-tick anomaly probability for a loop running every `tick_seconds`."""
    return min(1.0, max(0.0, ANOMALY_PER_MINUTE) * tick_seconds / 60.0)


# Weighted level distribution for healthy streams (ERROR is deliberately rare).
LEVEL_WEIGHTS = {"DEBUG": 18, "INFO": 72, "WARN": 9, "ERROR": 1}
# ...and during an anomaly window, where the error burst is the whole point.
LEVEL_WEIGHTS_ANOMALY = {"DEBUG": 5, "INFO": 25, "WARN": 30, "ERROR": 40}
