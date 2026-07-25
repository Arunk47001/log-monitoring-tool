"""Simulated CPU / memory metrics exporter.

Exposes Prometheus-format metrics on :METRICS_PORT/metrics for every simulated
instance across all 18 project/site/service streams. Values follow a
mean-reverting random walk, with anomaly windows that peg CPU high or push
memory close to its limit so alert rules have something to fire on.
"""

import random
import signal
import sys
import threading
import time

from prometheus_client import Counter, Gauge, start_http_server

import config

LABELS = ["project", "site", "service", "instance_id"]

cpu_usage = Gauge(
    "simulated_cpu_usage_percent",
    "Simulated CPU utilisation of an instance, 0-100",
    LABELS,
)
memory_usage_mb = Gauge(
    "simulated_memory_usage_mb",
    "Simulated memory used by an instance, in MiB",
    LABELS,
)
memory_limit_mb = Gauge(
    "simulated_memory_limit_mb",
    "Configured memory limit of an instance, in MiB",
    LABELS,
)
memory_usage_percent = Gauge(
    "simulated_memory_usage_percent",
    "Simulated memory used as a percentage of the instance limit",
    LABELS,
)
anomalies_total = Counter(
    "simulated_anomalies_total",
    "Number of injected anomaly windows, by kind",
    ["project", "site", "service", "instance_id", "kind"],
)
scrape_ticks = Counter(
    "simulated_metrics_ticks_total",
    "Number of simulation ticks completed by the exporter",
)

_running = threading.Event()
_running.set()


def _stop(signum, frame):  # noqa: ARG001 - signal handler signature
    _running.clear()


def _clamp(value, low, high):
    return max(low, min(high, value))


class Instance:
    """One simulated container/function instance."""

    def __init__(self, project, site, service, instance_id):
        self.labels = (project, site, service, instance_id)
        profile = config.SERVICE_PROFILES[service]
        load = config.SITE_LOAD_FACTOR[site]

        self.cpu_base = _clamp(profile["cpu_base"] * load, 5.0, 80.0)
        self.cpu_jitter = profile["cpu_jitter"]
        self.mem_limit = float(profile["mem_limit_mb"])
        self.mem_base_pct = _clamp(profile["mem_base_pct"] * load, 10.0, 80.0)
        self.mem_jitter = profile["mem_jitter"]

        # Give each instance its own starting point and personality.
        self.cpu = _clamp(random.gauss(self.cpu_base, self.cpu_jitter), 1.0, 95.0)
        self.mem_pct = _clamp(
            random.gauss(self.mem_base_pct, self.mem_jitter), 5.0, 90.0
        )

        self.anomaly_until = 0.0
        self.anomaly_kind = None

        memory_limit_mb.labels(*self.labels).set(self.mem_limit)

    # -- anomaly handling --------------------------------------------------

    def _maybe_start_anomaly(self, now):
        if now < self.anomaly_until:
            return
        if self.anomaly_kind is not None:
            self.anomaly_kind = None
        if random.random() < config.anomaly_probability(config.METRICS_INTERVAL_SECONDS):
            self.anomaly_kind = random.choice(["cpu_spike", "memory_pressure", "both"])
            self.anomaly_until = now + random.uniform(
                config.ANOMALY_MIN_SECONDS, config.ANOMALY_MAX_SECONDS
            )
            anomalies_total.labels(*self.labels, self.anomaly_kind).inc()

    # -- simulation --------------------------------------------------------

    def _walk(self, current, target, jitter):
        """Mean-reverting random walk towards `target`."""
        return current + (target - current) * 0.25 + random.gauss(0.0, jitter * 0.5)

    def tick(self, now):
        self._maybe_start_anomaly(now)
        active = self.anomaly_kind if now < self.anomaly_until else None

        cpu_target = self.cpu_base
        mem_target = self.mem_base_pct
        if active in ("cpu_spike", "both"):
            cpu_target = random.uniform(88.0, 99.0)
        if active in ("memory_pressure", "both"):
            mem_target = random.uniform(91.0, 98.0)

        self.cpu = _clamp(self._walk(self.cpu, cpu_target, self.cpu_jitter), 0.5, 100.0)
        self.mem_pct = _clamp(
            self._walk(self.mem_pct, mem_target, self.mem_jitter), 2.0, 99.5
        )

        used_mb = self.mem_limit * self.mem_pct / 100.0
        cpu_usage.labels(*self.labels).set(round(self.cpu, 2))
        memory_usage_mb.labels(*self.labels).set(round(used_mb, 2))
        memory_usage_percent.labels(*self.labels).set(round(self.mem_pct, 2))


def simulation_loop(instances):
    while _running.is_set():
        started = time.time()
        for instance in instances:
            instance.tick(started)
        scrape_ticks.inc()
        deadline = started + config.METRICS_INTERVAL_SECONDS
        while _running.is_set() and time.time() < deadline:
            time.sleep(min(0.25, max(0.01, deadline - time.time())))


def main():
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    random.seed()

    instances = [Instance(*labels) for labels in config.instances()]
    start_http_server(config.METRICS_PORT)
    print(
        f"[metrics-exporter] serving {len(instances)} simulated instances on "
        f":{config.METRICS_PORT}/metrics every "
        f"{config.METRICS_INTERVAL_SECONDS}s",
        flush=True,
    )

    # Prime the gauges immediately so the first scrape is never empty.
    now = time.time()
    for instance in instances:
        instance.tick(now)

    worker = threading.Thread(
        target=simulation_loop, args=(instances,), daemon=True, name="simulation"
    )
    worker.start()
    while _running.is_set():
        time.sleep(0.25)
    return 0


if __name__ == "__main__":
    sys.exit(main())
