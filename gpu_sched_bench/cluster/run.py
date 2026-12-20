"""Run one stack on a cluster: create kwok GPU nodes, apply the stack's queues, replay the trace, wait, collect."""
from __future__ import annotations

import time
from typing import Callable

import yaml

from .. import kwok, manifests, results
from ..fleet import Fleet
from ..trace import Job
from .check import runtime_check
from .kube import KubeError
from .collect import TIMESTAMP_RESOLUTION_S, collect
from .replay import plan, replay
from .result import to_result


def _apply_with_retry(kube, text: str, sleep, log, attempts: int = 6, wait_s: float = 10.0) -> None:
    """Schedulers' admission webhooks can lag their deployments becoming Available; retry the setup a few times."""
    for attempt in range(1, attempts + 1):
        try:
            kube.apply(text)
            return
        except KubeError as exc:
            if attempt == attempts:
                raise
            log(f"setup apply failed (attempt {attempt}/{attempts}), retrying in {wait_s:.0f}s: {str(exc)[:160]}")
            sleep(wait_s)


def _ended(runs) -> int:
    return sum(1 for r in runs if r.finished_at is not None or r.phase == "Failed")


def run_cluster(kube, fleet: Fleet, jobs: list[Job], stack: str, shares: dict[str, float], speedup: float,
                timeout_s: float = 1800.0, poll_s: float = 5.0, trace_name: str = "",
                clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                log: Callable[[str], None] = lambda msg: None) -> dict:
    kube.apply(kwok.render(fleet))
    log(f"created {len(fleet.nodes)} kwok nodes ({fleet.total_gpus} GPUs)")
    setup = manifests.render(stack, fleet, jobs, shares, speedup, part="setup")
    _apply_with_retry(kube, yaml.safe_dump_all(setup, sort_keys=False), sleep, log)
    log(f"applied {len(setup)} setup objects for {stack}")
    docs = {d["metadata"]["name"]: d for d in manifests.render(stack, fleet, jobs, shares, speedup, part="jobs")}
    replay_start = clock()
    replay(kube, docs, plan(jobs, speedup), clock=clock, sleep=sleep, log=log)
    expected = sum(j.replicas for j in jobs)
    deadline = replay_start + timeout_s
    runs = collect(kube)
    # The Jobs have backoffLimit 0, so a failed pod is never replaced: once every pod has succeeded or failed there is
    # nothing left to wait for.
    while _ended(runs) < expected and clock() < deadline:
        sleep(poll_s)
        runs = collect(kube)
    done = sum(1 for r in runs if r.finished_at is not None)
    failed = sum(1 for r in runs if r.phase == "Failed")
    log(f"{done}/{expected} pods finished" + (f", {failed} failed" if failed else "")
        + ("" if _ended(runs) >= expected else " before the timeout"))
    check = runtime_check(jobs, runs, speedup)
    log(f"runtime check: {'ok' if check['ok'] else 'FAILED'} ({check.get('median_ratio', '-')}x expected over "
        f"{check['pods_checked']} pods, median start lag {check.get('median_start_lag_s', '-')} s) {check['reason']}".rstrip())
    result = to_result(fleet, jobs, runs, stack, replay_start, speedup, collected_at=clock(),
                       timestamp_resolution_s=TIMESTAMP_RESOLUTION_S)
    doc = results.document(fleet, jobs, shares, trace_name, "cluster")
    doc["speedup"] = speedup
    doc["runtime_check"] = check
    doc["stacks"][stack] = results.summarize(result, {"name": stack, "source": "cluster"})
    doc["stacks"][stack]["placements"] = results.placements(result)
    return doc
