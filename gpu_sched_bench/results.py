"""Results file: every stack's metrics for one fleet and trace, in one deterministic JSON document.

No timestamps or host details are written, so the same inputs always give byte-identical results and
committed results can be checked in CI.
"""
from __future__ import annotations

import json
from dataclasses import asdict

from . import __version__, metrics
from .fleet import Fleet
from .presets import equal_quotas, preset
from .sim import simulate
from .trace import Job

SCHEMA_VERSION = 1


def summarize(result, policy: dict) -> dict:
    """One stack's metrics; shared by simulations and cluster runs so both are measured identically."""
    return {"policy": policy, **metrics.core(result), "fragmentation": metrics.fragmentation(result),
            "fairness": metrics.fairness(result), "cost": metrics.cost(result)}


def _s(t: float | None) -> float | None:
    return None if t is None else round(t, 1)


def placements(result) -> list[dict]:
    """Where and when every replica ran, in trace seconds: the evidence behind a run's metrics.

    A replica that never got a node has node null. For gang jobs the start is when the whole gang began working."""
    rows = []
    for job_id in sorted(result.records):
        rec = result.records[job_id]
        for i in range(rec.job.replicas):
            rows.append({"job": job_id, "replica": i, "node": rec.nodes[i], "placed_s": _s(rec.placed_at[i]),
                         "start_s": _s(rec.replica_start[i]), "end_s": _s(rec.replica_end[i])})
    return rows


def document(fleet: Fleet, jobs: list[Job], shares: dict[str, float], trace_name: str, mode: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "tool_version": __version__,
        "mode": mode,           # "simulation": reference model of documented behaviour; "cluster": real scheduler
        "fleet": {"name": fleet.name, "nodes": len(fleet.nodes), "gpus": fleet.total_gpus,
                  "pools": [{"name": p.name, "nodes": p.count, "gpus_per_node": p.gpus_per_node, "gpu_model": p.gpu_model,
                             "price_per_gpu_hour": p.price_per_gpu_hour} for p in fleet.pools]},
        "trace": {"name": trace_name, "jobs": len(jobs), "requested_gpu_h": round(sum(j.gpu_seconds for j in jobs) / 3600, 1)},
        "quotas": shares,
        "stacks": {},
    }


def run(fleet: Fleet, jobs: list[Job], stacks: list[str], quotas: str = "equal", trace_name: str = "",
        with_placements: bool = False) -> dict:
    shares = equal_quotas([j.team for j in jobs]) if quotas == "equal" else {}
    out = document(fleet, jobs, shares, trace_name, "simulation")
    for stack in stacks:
        policy = preset(stack, shares)
        result = simulate(fleet, jobs, policy)
        out["stacks"][stack] = summarize(result, asdict(policy))
        if with_placements:
            out["stacks"][stack]["placements"] = placements(result)
    return out


def loads(text: str, source: str = "input") -> dict:
    """Parse a results file. It is one JSON object; any other JSON value is refused by name."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{source} is not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        found = {list: "a list", str: "a string", bool: "true or false", type(None): "null"}.get(type(data), "a number")
        raise ValueError(f"{source} is not a results file: expected a JSON object, found {found}")
    return data


def dumps(results: dict) -> str:
    return json.dumps(results, indent=2, sort_keys=False) + "\n"
