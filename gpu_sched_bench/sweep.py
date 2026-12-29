"""Repeat a comparison over many seeded traces, so a conclusion rests on a distribution rather than one sample."""
from __future__ import annotations

import statistics
from dataclasses import replace

from . import __version__, metrics
from .fleet import Fleet
from .generate import TraceSpec, generate
from .presets import equal_quotas, preset
from .sim import simulate

# (key in the sweep, extractor from one simulation's metrics, lower_is_better)
METRICS = {
    "makespan_h": (lambda c, f, fa, co: c["makespan_h"], True),
    "useful_utilisation": (lambda c, f, fa, co: c["useful_utilisation"], False),
    "queue_wait_p95_min": (lambda c, f, fa, co: c["queue_wait"]["p95_min"] or 0.0, True),
    "stranded_gpu_h": (lambda c, f, fa, co: c["stranded_gpu_h"], True),
    "preempted_gpu_h": (lambda c, f, fa, co: c["preempted_gpu_h"], True),
    "cost_per_useful_gpu_h": (lambda c, f, fa, co: co["per_useful_gpu_h"] or 0.0, True),
    "fairness": (lambda c, f, fa, co: fa["jain_service"] or 0.0, False),
}


def _summary(values: list[float]) -> dict:
    return {"mean": round(statistics.fmean(values), 4), "stdev": round(statistics.pstdev(values), 4),
            "min": round(min(values), 4), "max": round(max(values), 4)}


def run_sweep(fleet: Fleet, stacks: list[str], seeds: list[int], rate: float, hours: float = 8.0,
              quotas: str = "equal", max_job_share: float = 0.5) -> dict:
    per_seed: list[dict] = []
    for seed in seeds:
        jobs = generate(TraceSpec(hours=hours, jobs_per_hour=rate, seed=seed, max_gpus_per_node=fleet.max_gpus_per_node,
                                  nodes=fleet.node_shapes,
                                  max_job_gpus=max(1, int(fleet.total_gpus * max_job_share))))
        if not jobs:        # it ran for no time at no cost: $0.00 per useful GPU-hour in every stack's mean and wins
            raise ValueError(f"seed {seed}: no job arrives in {hours:g} h at {rate:g} jobs/hour; raise the rate or the "
                             "window, or leave the seed out")
        shares = equal_quotas([j.team for j in jobs]) if quotas == "equal" else {}
        row = {"seed": seed, "jobs": len(jobs), "stacks": {}}
        for stack in stacks:
            r = simulate(fleet, jobs, replace(preset(stack, shares), seed=seed))   # placement luck varies per seed too
            core, frag, fair, cost = metrics.core(r), metrics.fragmentation(r), metrics.fairness(r), metrics.cost(r)
            row["stacks"][stack] = {k: fn(core, frag, fair, cost) for k, (fn, _) in METRICS.items()}
            if r.unfinished:
                # A run that deadlocks stops early: its makespan and cost are those of the part it ran, and read
                # better than any run that did all the work. The sweep says so instead of ranking it.
                row.setdefault("unfinished", {})[stack] = len(r.unfinished)
        per_seed.append(row)
    summary = {stack: {k: _summary([row["stacks"][stack][k] for row in per_seed]) for k in METRICS} for stack in stacks}
    wins = {stack: 0 for stack in stacks}
    for row in per_seed:
        done = [s for s in stacks if s not in row.get("unfinished", {})]
        best = min((row["stacks"][s]["cost_per_useful_gpu_h"] for s in done), default=None)
        for s in done:
            if row["stacks"][s]["cost_per_useful_gpu_h"] == best:
                wins[s] += 1
    doc = {"schema_version": 1, "tool_version": __version__, "mode": "simulation-sweep",
           "fleet": {"name": fleet.name, "gpus": fleet.total_gpus}, "rate_per_hour": rate, "hours": hours,
           "seeds": seeds, "quotas": quotas, "summary": summary, "cheapest_wins": wins, "per_seed": per_seed}
    unfinished = {s: [row["seed"] for row in per_seed if s in row.get("unfinished", {})] for s in stacks}
    if any(unfinished.values()):        # written only when it happened, so a sweep where every run finished is unchanged
        doc["unfinished_seeds"] = {s: left for s, left in unfinished.items() if left}
    return doc


def load_curve(fleet: Fleet, stacks: list[str], seeds: list[int], rates: list[float], hours: float = 8.0,
               quotas: str = "equal") -> dict:
    """The same multi-seed comparison at several arrival rates: how each stack degrades as the fleet gets busier."""
    points = []
    for rate in rates:
        sweep = run_sweep(fleet, stacks, seeds, rate, hours, quotas)
        points.append({"rate_per_hour": rate,
                       "summary": {s: {k: v["mean"] for k, v in sweep["summary"][s].items()} for s in stacks},
                       "cheapest_wins": sweep["cheapest_wins"],
                       **({"unfinished_seeds": sweep["unfinished_seeds"]} if "unfinished_seeds" in sweep else {})})
    return {"schema_version": 1, "tool_version": __version__, "mode": "simulation-load-curve",
            "fleet": {"name": fleet.name, "gpus": fleet.total_gpus}, "hours": hours, "seeds": seeds, "quotas": quotas,
            "points": points}
