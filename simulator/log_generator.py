"""Simulated application log generator.

Writes structured JSON logs — one file per project/site/service stream — into
LOG_DIR, where Promtail tails them and ships them to Loki. Streams occasionally
drop into an anomaly window that produces error bursts and latency spikes so the
dashboards have something to show.
"""

import json
import logging
import logging.handlers
import os
import random
import signal
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone

import config

# --------------------------------------------------------------------------
# Message catalogue
# --------------------------------------------------------------------------

MESSAGES = {
    "lambda": {
        "normal": [
            "Invocation started",
            "Invocation completed successfully",
            "Fetched configuration from parameter store",
            "Downstream call to inventory-service succeeded",
            "Emitted 1 record to downstream stream",
            "Warm start, reusing existing execution context",
        ],
        "debug": [
            "Handler context initialised",
            "Payload size within limits",
            "Assumed execution role for request",
        ],
        "warn": [
            "Cold start detected, initialisation took longer than usual",
            "Downstream call retried after transient failure",
            "Approaching configured function timeout",
            "Memory headroom below 20 percent",
        ],
        "error": [
            "Handler raised unhandled exception",
            "Invocation timed out before completion",
            "Payload validation failed, malformed request body",
            "Downstream call to inventory-service failed after 3 retries",
        ],
    },
    "batch": {
        "normal": [
            "Batch job submitted to queue",
            "Job transitioned to RUNNABLE",
            "Processing chunk of input partition",
            "Checkpoint written to object store",
            "Job finished with exit code 0",
        ],
        "debug": [
            "Resolved job definition revision",
            "Container image pulled from registry cache",
            "Scratch volume mounted",
        ],
        "warn": [
            "Shard processing slower than expected, backlog growing",
            "Retrying failed shard",
            "Spot capacity reclaimed, rescheduling task",
            "Checkpoint write took longer than threshold",
        ],
        "error": [
            "Job failed with non-zero exit code",
            "Out of memory while processing partition",
            "Unable to write checkpoint to object store",
            "Input partition is corrupt, aborting job",
        ],
    },
    "ecs": {
        "normal": [
            "HTTP GET /api/v1/devices completed",
            "HTTP POST /api/v1/measurements accepted",
            "Health check passed",
            "Task placed on container instance",
            "Deployment rollout completed",
        ],
        "debug": [
            "Connection acquired from pool",
            "Cache hit for device metadata",
            "Trace context propagated to downstream span",
        ],
        "warn": [
            "Connection pool nearing exhaustion",
            "Upstream responded with 429, backing off",
            "Task memory utilisation above soft limit",
            "Slow query detected on device metadata table",
        ],
        "error": [
            "HTTP GET /api/v1/devices returned 500",
            "Connection pool exhausted, rejecting request",
            "Task stopped: essential container exited",
            "Database connection refused",
        ],
    },
}

BUCKET_BY_LEVEL = {
    "DEBUG": "debug",
    "INFO": "normal",
    "WARN": "warn",
    "ERROR": "error",
}

_running = True


def _stop(signum, frame):  # noqa: ARG001 - signal handler signature
    global _running
    _running = False


class Stream:
    """One project/site/service log stream and its own rotating file."""

    def __init__(self, project, site, service):
        self.project = project
        self.site = site
        self.service = service
        self.profile = config.SERVICE_PROFILES[service]
        self.load = config.SITE_LOAD_FACTOR[site]
        self.anomaly_until = 0.0
        self.instances = [
            config.instance_id(site, service, i)
            for i in range(1, self.profile["instances"] + 1)
        ]

        filename = f"{project}__{site}__{service}.log"
        self.logger = logging.getLogger(filename)
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False
        handler = logging.handlers.RotatingFileHandler(
            os.path.join(config.LOG_DIR, filename),
            maxBytes=config.LOG_MAX_BYTES,
            backupCount=config.LOG_BACKUP_COUNT,
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)

    # -- anomaly handling --------------------------------------------------

    def in_anomaly(self, now):
        return now < self.anomaly_until

    def maybe_start_anomaly(self, now):
        if self.in_anomaly(now):
            return
        if random.random() < config.anomaly_probability(config.LOG_INTERVAL_SECONDS):
            self.anomaly_until = now + random.uniform(
                config.ANOMALY_MIN_SECONDS, config.ANOMALY_MAX_SECONDS
            )

    # -- event construction ------------------------------------------------

    def _pick_level(self, anomalous):
        weights = (
            config.LEVEL_WEIGHTS_ANOMALY if anomalous else config.LEVEL_WEIGHTS
        )
        levels = list(weights)
        return random.choices(levels, weights=[weights[l] for l in levels])[0]

    def _duration_ms(self, level, anomalous):
        low, high = self.profile["duration_ms"]
        value = random.uniform(low, high) * self.load
        if anomalous:
            value *= random.uniform(3.0, 8.0)
        elif level == "WARN":
            value *= random.uniform(1.5, 2.5)
        return round(value, 2)

    def event(self, timestamp, anomalous):
        level = self._pick_level(anomalous)
        message = random.choice(MESSAGES[self.service][BUCKET_BY_LEVEL[level]])
        record = {
            "timestamp": timestamp.isoformat().replace("+00:00", "Z"),
            "project": self.project,
            "site": self.site,
            "service": self.service,
            "level": level,
            "message": message,
            "instance_id": random.choice(self.instances),
            "duration_ms": self._duration_ms(level, anomalous),
        }
        if self.service == "batch":
            record["job_id"] = str(uuid.uuid4())
        else:
            record["request_id"] = str(uuid.uuid4())
        if level == "ERROR":
            record["error_code"] = random.choice(
                ["E_TIMEOUT", "E_UPSTREAM", "E_VALIDATION", "E_OOM", "E_CONN"]
            )
        return record

    def emit(self, timestamp, anomalous):
        self.logger.info(json.dumps(self.event(timestamp, anomalous)))

    def events_this_tick(self, anomalous):
        base = random.randint(1, 3)
        if anomalous:
            base = random.randint(4, 9)
        return max(1, int(round(base * self.load)))


def build_streams():
    os.makedirs(config.LOG_DIR, exist_ok=True)
    return [Stream(p, s, svc) for p, s, svc in config.streams()]


def run_continuous(streams):
    print(
        f"[log-generator] continuous mode: {len(streams)} streams -> "
        f"{config.LOG_DIR} every {config.LOG_INTERVAL_SECONDS}s",
        flush=True,
    )
    while _running:
        now = time.time()
        for stream in streams:
            stream.maybe_start_anomaly(now)
            anomalous = stream.in_anomaly(now)
            timestamp = datetime.now(timezone.utc)
            for _ in range(stream.events_this_tick(anomalous)):
                stream.emit(timestamp, anomalous)
                timestamp += timedelta(milliseconds=random.randint(1, 120))
        # Sleep in short slices so SIGTERM is handled promptly.
        deadline = now + config.LOG_INTERVAL_SECONDS
        while _running and time.time() < deadline:
            time.sleep(min(0.25, max(0.01, deadline - time.time())))


def run_burst(streams):
    """Backfill BURST_MINUTES of logs as fast as possible, then exit."""
    window = timedelta(minutes=config.BURST_MINUTES)
    end = datetime.now(timezone.utc)
    start = end - window
    per_stream = config.BURST_EVENTS_PER_STREAM
    print(
        f"[log-generator] burst mode: {per_stream} events x {len(streams)} "
        f"streams across the last {config.BURST_MINUTES} minutes",
        flush=True,
    )
    for stream in streams:
        # Two anomaly windows per stream so the backfill has visible incidents.
        anomaly_windows = []
        for _ in range(2):
            offset = random.uniform(0, window.total_seconds() * 0.8)
            anomaly_windows.append((offset, offset + random.uniform(30, 120)))
        step = window.total_seconds() / per_stream
        for i in range(per_stream):
            offset = i * step
            anomalous = any(lo <= offset <= hi for lo, hi in anomaly_windows)
            stream.emit(start + timedelta(seconds=offset), anomalous)
    print("[log-generator] burst complete", flush=True)


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    random.seed()
    streams = build_streams()
    if config.MODE == "burst":
        run_burst(streams)
    else:
        run_continuous(streams)
    logging.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
