#!/usr/bin/env python3
"""Reproducible timings for Host-side costs. Run: python tools/perf_baseline.py"""
import math
import subprocess
import sys
import time

import numpy as np

from wds_optimizer import desktop_adapter
from wds_optimizer.plugin_sandbox.host_record import HostRecord


def host_record(population, generations):
    """A plugin that evaluates, then reports progress, every generation."""
    rng = np.random.default_rng(1)
    record, history, spent = HostRecord(), [], 0.0
    for _ in range(generations):
        costs = rng.uniform(1e5, 1e6, population)
        started = time.perf_counter()
        for cost in costs:
            record.add(cost, 0.0, True)
        history.append(float(costs[0]))
        record.filter_progress(
            {"best_cost": history[-1], "best_violation": 0.0,
             "feasible": True, "convergence": history}, 0)
        spent += time.perf_counter() - started
    return spent


def ipc_round_trip(rows):
    message = {"protocol_version": 1, "request_id": "perf", "type": "result",
               "payload": {"convergence": [math.pi * i for i in range(rows)]}}
    started = time.perf_counter()
    frame = desktop_adapter.encode_frame(message)
    return time.perf_counter() - started, len(frame)


def adapter_startup():
    shutdown = ('{"protocol_version":1,"request_id":"p","type":"shutdown",'
                '"payload":{}}\n')
    started = time.perf_counter()
    subprocess.run([sys.executable, "-m", "wds_optimizer.desktop_adapter"],
                   input=shutdown, text=True, capture_output=True, check=True)
    return time.perf_counter() - started


if __name__ == "__main__":
    for population, generations in ((50, 200), (100, 500), (100, 1000)):
        print(f"host record, {population} x {generations}: "
              f"{host_record(population, generations):8.2f} s")
    seconds, size = ipc_round_trip(10_000)
    print(f"encode 10000-row result: {seconds * 1000:.1f} ms, {size} bytes")
    print(f"adapter start and stop: {adapter_startup():.2f} s")
