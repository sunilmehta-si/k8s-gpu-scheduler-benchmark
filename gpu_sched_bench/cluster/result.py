"""Turn collected pod runs into the simulator's Result, so a cluster run is measured by exactly the same metrics code.

Wall-clock times are mapped back to trace time: (t - replay_start) * speedup + first arrival. The run ends when its last
pod finished, or at collection if a pod never did. Kubernetes writes pod times in whole seconds, cut down from the
real time, while the replay starts at a fractional second; each pod time is therefore read as the middle of its second,
and a pod is never placed before its job arrived. A gang job's start
is when its last pod started, and its earlier pods count as stranded until then, as in the model, or until they ended
if kwok ended them first. Preemptions are not visible from final pod state, so preempted work is reported as 0 for
cluster runs.
"""
from __future__ import annotations

from ..fleet import Fleet
from ..sim import JobRecord, Policy, Result
from ..trace import Job
from .collect import PodRun


def to_result(fleet: Fleet, jobs: list[Job], runs: list[PodRun], stack: str, replay_start: float, speedup: float,
              collected_at: float | None = None, timestamp_resolution_s: float = 0.0) -> Result:
    """`timestamp_resolution_s` is how coarse the pod times are: 1.0 for a real API server, 0 for exact times."""
    t_first = min((j.arrival_s for j in jobs), default=0.0)

    def trace_time(t: float | None) -> float | None:
        return None if t is None else (t - replay_start) * speedup + t_first

    def pod_time(t: float | None) -> float | None:
        # A whole-second time stands for any moment in that second. Unread, every pod time came out up to a second
        # early (up to 5 trace minutes at a speedup of 300), and pods were placed before their jobs arrived.
        return None if t is None else trace_time(t + timestamp_resolution_s / 2)

    by_job: dict[str, list[PodRun]] = {}
    for r in runs:
        by_job.setdefault(r.job_id, []).append(r)
    records: dict[str, JobRecord] = {}
    for job in jobs:
        n = job.replicas
        rec = JobRecord(job, [None] * n, [None] * n, [None] * n, [None] * n, [None] * n, [job.duration_s] * n)
        pods = sorted(by_job.get(job.id, []), key=lambda r: (r.scheduled_at or float("inf"), r.name))[:n]
        for i, pod in enumerate(pods):
            # A replica counts as placed from its PodScheduled time; without one it has no start of its allocation,
            # and a node with no placement time broke the cost metrics.
            if pod.node is None or pod.scheduled_at is None:
                continue
            rec.nodes[i] = pod.node
            placed = max(pod_time(pod.scheduled_at), job.arrival_s)
            start = pod_time(pod.started_at)
            start = None if start is None else max(start, placed)
            end = pod_time(pod.finished_at)
            rec.placed_at[i] = placed
            rec.replica_start[i] = start
            rec.replica_end[i] = None if end is None else max(end, start if start is not None else placed)
        if job.gang and None not in rec.replica_start:
            whole = max(rec.replica_start)          # the gang works once its last pod runs
            rec.replica_start = [whole] * n
        records[job.id] = rec

    ends = [e for r in records.values() for e in r.replica_end if e is not None]
    # A run that finished ends with its last pod. Collection comes later, by up to a poll interval, which the speedup
    # turns into trace minutes of idle, billed GPUs; it counts only while some pod is still unfinished.
    unfinished = any(e is None for r in records.values() for e in r.replica_end)
    # Nor does a run end before a pod it counts was placed or started: a pod time is read as the middle of its second,
    # which for a pod bound in the last half second before a timed-out collection is after the collection itself.
    held = [t for r in records.values() for t in (*r.placed_at, *r.replica_start) if t is not None]
    makespan = max(ends + held + ([trace_time(collected_at)] if collected_at and unfinished else []) + [t_first])
    allocated = stranded = 0.0
    events: list[tuple[float, str, int]] = []      # (time, node, +gpus allocated / -gpus freed)
    for rec in records.values():
        g = rec.job.gpus_per_replica
        gang_start = rec.start
        for node, placed, end in zip(rec.nodes, rec.placed_at, rec.replica_end):
            if node is None or placed is None:
                continue
            until = end if end is not None else makespan
            allocated += (until - placed) * g
            if rec.job.gang:
                # Stranded until the gang was whole, or until this pod ended if that came first: kwok ends a pod on
                # schedule, and one that is gone holds no GPUs for its partner to wait on.
                stranded += ((min(gang_start, until) if gang_start is not None else until) - placed) * g
            events += [(placed, node, g), (until, node, -g)]
    sizes = {n.name: n.gpus for n in fleet.nodes}
    order = [n.name for n in fleet.nodes]
    used = {name: 0 for name in order}
    samples = []
    cuts = sorted({t for t, _, _ in events} | {j.arrival_s for j in jobs} | {makespan})
    events.sort()
    k = 0
    for a, b in zip(cuts, cuts[1:]):
        while k < len(events) and events[k][0] <= a:
            _, node, delta = events[k]
            if node in used:
                used[node] += delta
            k += 1
        waiting = [r.job.gpus_per_replica for r in records.values() if r.job.arrival_s <= a and
                   any(p is None or p > a for p in r.placed_at)]
        samples.append((a, b - a, [sizes[name] - used[name] for name in order], min(waiting, default=0)))
    return Result(policy=Policy(stack), fleet=fleet, records=records, makespan=makespan,
                  allocated_gpu_s=allocated, stranded_gpu_s=stranded, preempted_gpu_s=0.0, deadlocked=False,
                  samples=samples)
