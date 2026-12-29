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


def _schedulable(node: dict, taints: set[tuple[str, str]]) -> bool:
    """Ready, and carrying only the taints the fleet gave it: a node kwok has not yet marked Ready can still carry the
    node lifecycle controller's node.kubernetes.io/not-ready NoSchedule taint."""
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in node.get("status", {}).get("conditions", []))
    return ready and {(t.get("key"), t.get("effect")) for t in node.get("spec", {}).get("taints") or []} <= taints


def _foreign(node: dict, gpus: dict[str, int]) -> bool:
    """A fake node of another fleet: not one of this fleet's, or one of its names with another number of GPUs (kubectl
    apply leaves the status of a Node that exists, and the GPUs in it, as they were)."""
    if (node["metadata"].get("labels") or {}).get("type") != "kwok":
        return False
    has = ((node.get("status") or {}).get("allocatable") or {}).get("nvidia.com/gpu")
    want = gpus.get(node["metadata"]["name"])
    return want is None or (has is not None and str(has) != str(want))


def wait_for_nodes(kube, fleet: Fleet, clock: Callable[[], float], sleep: Callable[[float], None],
                   timeout_s: float = 120.0, poll_s: float = 1.0) -> None:
    """Return once every kwok node can take pods. The replay used to start as soon as the nodes were created, so a pod
    arriving in the first second could be scheduled while only some nodes were schedulable."""
    taints = {m["metadata"]["name"]: {(t["key"], t["effect"]) for t in m["spec"]["taints"]} for m in kwok.node_manifests(fleet)}
    gpus = {n.name: n.gpus for n in fleet.nodes}
    deadline = clock() + timeout_s
    while True:
        nodes = {n["metadata"]["name"]: n for n in kube.get_json("nodes").get("items", [])}
        foreign = sorted(name for name, n in nodes.items() if _foreign(n, gpus))
        if foreign:         # every benchmark pod selects type: kwok, so it could run on them
            raise KubeError(f"{len(foreign)} fake GPU node(s) in this cluster are from a run with another fleet: "
                            f"{', '.join(foreign[:5])}{', ...' if len(foreign) > 5 else ''}. Use a fresh cluster, or remove "
                            "them first: kubectl delete node -l type=kwok")
        waiting = sorted(name for name in taints if name not in nodes or not _schedulable(nodes[name], taints[name]))
        if not waiting:
            return
        if clock() >= deadline:
            raise KubeError(f"{len(waiting)} kwok node(s) not ready after {timeout_s:.0f}s: {', '.join(waiting[:5])}")
        sleep(poll_s)


def _ended(runs) -> int:
    return sum(1 for r in runs if r.finished_at is not None or r.phase == "Failed")


def run_cluster(kube, fleet: Fleet, jobs: list[Job], stack: str, shares: dict[str, float], speedup: float,
                timeout_s: float = 1800.0, poll_s: float = 5.0, trace_name: str = "",
                clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                log: Callable[[str], None] = lambda msg: None) -> dict:
    # Rendered before anything is applied: a stack with no manifests must not leave fake nodes behind.
    setup = manifests.render(stack, fleet, jobs, shares, speedup, part="setup")
    docs = {d["metadata"]["name"]: d for d in manifests.render(stack, fleet, jobs, shares, speedup, part="jobs")}
    # Nothing is submitted yet, so a benchmark pod bound before now belongs to an earlier run on this cluster. Applying
    # the same Jobs again changes nothing, and those pods would be read as this run's: every job finished the moment
    # it arrived, with a runtime check that passes. Left by another trace, they would end the wait below early. One that
    # is still pending would start as soon as this run's nodes exist, so the check comes before they do.
    before = clock() - TIMESTAMP_RESOLUTION_S
    earlier = [r.name for r in collect(kube) if r.scheduled_at is None or r.scheduled_at < before]
    if earlier:
        raise KubeError(f"{len(earlier)} benchmark pod(s) from an earlier run are still in this cluster "
                        f"({', '.join(earlier[:3])}{', ...' if len(earlier) > 3 else ''}); their times would be read as "
                        "this run's. Use a fresh cluster, or delete the gsb-* namespaces first.")
    kube.apply(kwok.render(fleet))
    log(f"created {len(fleet.nodes)} kwok nodes ({fleet.total_gpus} GPUs)")
    wait_for_nodes(kube, fleet, clock, sleep)
    log("every kwok node is Ready")
    _apply_with_retry(kube, yaml.safe_dump_all(setup, sort_keys=False), sleep, log)
    log(f"applied {len(setup)} setup objects for {stack}")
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
