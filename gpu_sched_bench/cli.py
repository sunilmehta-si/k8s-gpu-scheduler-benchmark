"""`gsb` command line."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__


def _finite(text: str) -> float:
    import math
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"must be a finite number, not {text}")
    return value


def positive(text: str) -> float:
    """An argparse type for rates, windows and speedups: a finite number above zero."""
    value = _finite(text)
    if value <= 0:
        raise argparse.ArgumentTypeError(f"must be a finite number above 0, not {text}")
    return value


def non_negative(text: str) -> float:
    """An argparse type for a timeout: a finite number, 0 or more (0: collect at once)."""
    value = _finite(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, not {text}")
    return value


def share(text: str) -> float:
    """An argparse type for a share of the fleet: above 0, at most 1."""
    value = positive(text)
    if value > 1:
        raise argparse.ArgumentTypeError(f"must be at most 1, not {text}")
    return value


class OutputError(Exception):
    """An output file could not be written; main() reports it and exits 2."""


def _write(path: str, text: str) -> None:
    """Write an output file. The commands wrote theirs bare, so a directory that is not there ended in a traceback, for
    gsb cluster run after the whole run."""
    try:
        Path(path).write_text(text, encoding="utf-8")
    except OSError as exc:
        raise OutputError(f"cannot write {path}: {exc.strerror or exc}") from exc


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gsb", description="Benchmark Kubernetes GPU schedulers on identical AI workload traces.")
    p.add_argument("--version", action="version", version=f"k8s-gpu-scheduler-benchmark {__version__}")
    sub = p.add_subparsers(dest="command")
    fl = sub.add_parser("fleet", help="Inspect a fleet file or render it as kwok nodes.")
    fsub = fl.add_subparsers(dest="fleet_command", required=True)
    r = fsub.add_parser("render", help="Print kwok fake Node manifests for the fleet (kubectl apply -f -).")
    r.add_argument("fleet", help="Fleet YAML file.")
    sm = fsub.add_parser("summary", help="Print pools, node counts and GPU totals.")
    sm.add_argument("fleet", help="Fleet YAML file.")
    tr = sub.add_parser("trace", help="Generate or summarise workload traces.")
    tsub = tr.add_subparsers(dest="trace_command", required=True)
    g = tsub.add_parser("generate", help="Write a seeded synthetic trace (JSONL).")
    g.add_argument("--fleet", required=True, help="Fleet YAML; job sizes are capped to fit it.")
    g.add_argument("--hours", type=positive, default=8.0, help="Arrival window in hours (default: 8).")
    g.add_argument("--rate", type=positive, default=20.0, help="Mean job arrivals per hour (default: 20).")
    g.add_argument("--seed", type=int, default=7, help="Random seed; the same seed gives the same trace (default: 7).")
    g.add_argument("--max-job-share", type=share, default=0.5,
                   help="Largest job as a share of the fleet's GPUs (default: 0.5).")
    g.add_argument("--pin-training", default="", metavar="GPU_MODEL",
                   help="Make training jobs require this GPU model, e.g. NVIDIA-H100-80GB-HBM3, and size them for "
                        "its nodes (default: any).")
    g.add_argument("--output", "-o", help="Write to this file instead of stdout.")
    st = tsub.add_parser("stats", help="Summarise a trace: jobs and GPU-hours by kind and team.")
    st.add_argument("trace", help="Trace JSONL file.")
    st.add_argument("--fleet", help="Also show demand as a share of this fleet's capacity.")
    sim = sub.add_parser("simulate", help="Run every stack's reference model on a fleet and trace; write results JSON.")
    sim.add_argument("--fleet", required=True, help="Fleet YAML file.")
    sim.add_argument("--trace", required=True, help="Trace JSONL file.")
    sim.add_argument("--stacks", default="default,kueue,volcano,kai", help="Comma-separated stacks (default: all).")
    sim.add_argument("--quotas", choices=("equal", "none"), default="equal",
                     help="Team quotas for stacks that support them: an equal share per team, or none (default: equal).")
    sim.add_argument("--placements", action="store_true",
                     help="Also record every replica's node and start/end time, as cluster runs do.")
    sim.add_argument("--output", "-o", help="Write results JSON here instead of stdout.")
    rp = sub.add_parser("report", help="Render one or more results JSON files as a Markdown comparison.")
    rp.add_argument("results", nargs="+", help="Results JSON files from gsb simulate.")
    rp.add_argument("--output", "-o", help="Write Markdown here instead of stdout.")
    mf = sub.add_parser("manifests", help="Print Kubernetes manifests to run a trace on a real scheduler with kwok nodes.")
    mf.add_argument("--stack", required=True, help="Scheduling stack, e.g. default.")
    mf.add_argument("--fleet", required=True, help="Fleet YAML file (quotas are sized from it).")
    mf.add_argument("--trace", required=True, help="Trace JSONL file.")
    mf.add_argument("--part", choices=("all", "setup", "jobs", "scheduler"), default="all",
                    help="setup: namespaces, priorities and queues; jobs: one Job per trace job; scheduler: the "
                         "scheduler configuration a tuned variant installs (default: all).")
    mf.add_argument("--speedup", type=positive, default=1.0, help="Divide job durations by this, e.g. 60 (default: 1).")
    mf.add_argument("--kube-version", default="v1.37.0",
                    help="Cluster version, for the image of a tuned variant's kube-scheduler (default: v1.37.0).")
    mf.add_argument("--quotas", choices=("equal", "none"), default="equal", help="Team quotas (default: equal).")
    ch = sub.add_parser("chart", help="Draw an SVG bar chart of a results file (cost, time to finish, queue wait).")
    ch.add_argument("results", help="Results JSON from gsb simulate or gsb cluster run.")
    ch.add_argument("--output", "-o", required=True, help="SVG file to write.")
    ch.add_argument("--title", default="", help="Chart title (default: fleet, jobs and mode).")
    cm = sub.add_parser("compare", help="Put a simulation next to a cluster run of the same stack and trace.")
    cm.add_argument("model", help="Results JSON from gsb simulate.")
    cm.add_argument("cluster", help="Results JSON from gsb cluster run.")
    vs = sub.add_parser("versions", help="Compare the pins in cluster/versions.env with upstream's latest releases.")
    vs.add_argument("--strict", action="store_true",
                    help="Exit 1 when a newer release is old enough to adopt (releases younger than 14 days only warn).")
    vs.add_argument("--output", "-o", help="Write the Markdown table here instead of stdout.")
    vs.add_argument("--json", metavar="PATH", help="Also write the rows as JSON here.")
    tl = sub.add_parser("timeline", help="List which job held which node and when, from a file with placements.")
    tl.add_argument("results", help="Cluster results JSON, or gsb simulate --placements output.")
    tl.add_argument("--stack", required=True, help="Stack to show.")
    ab = sub.add_parser("ablate", help="Switch behaviours on one at a time to see which one a gain comes from.")
    ab.add_argument("--fleet", required=True, help="Fleet YAML file.")
    ab.add_argument("--trace", required=True, help="Trace JSONL file.")
    ab.add_argument("--quotas", choices=("equal", "none"), default="equal", help="Include the quota steps (default: equal).")
    ab.add_argument("--output", "-o", help="Write results JSON here instead of stdout.")
    sw = sub.add_parser("sweep", help="Compare stacks over many seeded traces: mean, stdev, min and max per metric.")
    sw.add_argument("--fleet", required=True, help="Fleet YAML file.")
    sw.add_argument("--seeds", default="1-10", help="Seeds as a range or list, e.g. 1-10 or 1,4,7 (default: 1-10).")
    sw.add_argument("--rate", type=positive, default=16.0, help="Mean job arrivals per hour (default: 16).")
    sw.add_argument("--rates", help="Several rates, e.g. 8,12,16,20: writes a load curve instead of one sweep.")
    sw.add_argument("--hours", type=positive, default=8.0, help="Arrival window in hours (default: 8).")
    sw.add_argument("--stacks", default="default,kueue,volcano,kai", help="Comma-separated stacks (default: all).")
    sw.add_argument("--quotas", choices=("equal", "none"), default="equal", help="Team quotas (default: equal).")
    sw.add_argument("--output", "-o", help="Write the sweep JSON here instead of stdout.")
    rr = sub.add_parser("repeats", help="Summarise many cluster runs: median, range and how often each outcome happened.")
    rr.add_argument("runs", help="Directory of downloaded CI runs: <run id>/**/cluster-*.json "
                                 "(scripts/fetch-cluster-runs.sh fills it).")
    rr.add_argument("--source", default="", help="A sentence saying where the runs came from, kept in the output.")
    rr.add_argument("--output", "-o", help="Write the JSON here instead of stdout.")
    rr.add_argument("--markdown", help="Also write the Markdown report here.")
    cl = sub.add_parser("cluster", help="Run a trace on a real cluster with kwok GPU nodes.")
    csub = cl.add_subparsers(dest="cluster_command", required=True)
    cr = csub.add_parser("run", help="Create kwok nodes, apply the stack's queues, replay the trace, collect results.")
    cr.add_argument("--stack", required=True,
                    help="The scheduler installed in the cluster: default, kueue, volcano or kai, or a tuned variant "
                         "such as volcano-binpack (scripts/install-<stack>.sh installs each).")
    cr.add_argument("--fleet", required=True, help="Fleet YAML file.")
    cr.add_argument("--trace", required=True, help="Trace JSONL file.")
    cr.add_argument("--speedup", type=positive, default=60.0, help="Trace seconds per wall second (default: 60).")
    cr.add_argument("--timeout", type=non_negative, default=1800.0, help="Give up waiting after this many wall seconds (default: 1800).")
    cr.add_argument("--quotas", choices=("equal", "none"), default="equal", help="Team quotas (default: equal).")
    cr.add_argument("--context", help="kubectl context (default: the current one). Must be a kind cluster (kind-*).")
    cr.add_argument("--allow-any-context", action="store_true",
                    help="Run on a context that is not kind-*. It gets fake GPU nodes: use only a throwaway test cluster.")
    cr.add_argument("--strict", action="store_true",
                    help="Exit 1 if pods did not run for their expected time (a misconfigured kwok), after writing results.")
    cr.add_argument("--output", "-o", help="Write results JSON here instead of stdout.")
    return p


def parse_seeds(text: str) -> list[int]:
    seeds: list[int] = []
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
            if hi < lo:
                raise ValueError(f"bad seed range '{part}'")
            seeds.extend(range(lo, hi + 1))
        elif part:
            seeds.append(int(part))
    if not seeds:
        raise ValueError("no seeds given")
    return sorted(set(seeds))


def parse_stacks(text: str) -> list[str]:
    """The stacks a --stacks list names, each once: a stack listed twice won every seed of a sweep twice."""
    from .presets import ALL_STACKS
    stacks = list(dict.fromkeys(s.strip() for s in text.split(",") if s.strip()))
    unknown = [s for s in stacks if s not in ALL_STACKS]
    if unknown:
        raise ValueError(f"unknown stack(s) {', '.join(unknown)}; choose from {', '.join(ALL_STACKS)}")
    if not stacks:
        raise ValueError(f"no stacks given; choose from {', '.join(ALL_STACKS)}")
    return stacks


def _cmd_versions(args: argparse.Namespace) -> int:
    from datetime import date

    from .versions import VersionsError, as_json, markdown, node_image_listed, read_pins, report
    today = date.today()
    try:
        pins = read_pins()
        rows = report(pins, today=today)
        node_ok = node_image_listed(pins)
    except (OSError, VersionsError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    text = markdown(rows, today, node_ok)
    if args.json:
        _write(args.json, as_json(rows, today, node_ok))
    if args.output:
        _write(args.output, text)
    else:
        sys.stdout.write(text)
    ready = [r for r in rows if r.adoptable_now(today)]
    waiting = [r for r in rows if r.too_new(today)]
    if waiting:
        print("gsb: too new to adopt yet: " + ", ".join(
            f"{r.name} {r.latest.tag} from {r.adoptable_on}" + (f" ({r.ready.tag} is adoptable now)" if r.ready else "")
            for r in waiting), file=sys.stderr)
    if not node_ok:
        print("gsb: KIND_NODE_IMAGE is not an image the pinned kind release lists", file=sys.stderr)
    return 1 if (args.strict and ready) or not node_ok else 0


def _read_results(path: str, sweeps: bool = False) -> dict:
    """A results file is one JSON object. `gsb versions --json` writes a list, and a number or null is JSON too:
    none of them is a results file, and reading one as if it were ended in a traceback. What gsb sweep writes has no
    stacks' results, only their summary: `sweeps` is for the one command that reads it."""
    from .results import loads
    try:
        data = loads(Path(path).read_text(encoding="utf-8"), path)
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path} is not UTF-8 text ({exc.reason} at byte {exc.start})") from exc
    if data.get("mode") in ("simulation-sweep", "simulation-load-curve"):
        if sweeps:
            return data
        raise ValueError(f"{path} is a sweep, which only gsb report reads; give a file from gsb simulate or gsb cluster run")
    stacks = data.get("stacks")
    if not isinstance(stacks, dict) or not all(isinstance(s, dict) for s in stacks.values()):
        raise ValueError(f"{path} is not a results file: it has no stacks with results")
    return data


def _cmd_chart(args: argparse.Namespace) -> int:
    from .chart import svg
    try:
        _write(args.output, svg(_read_results(args.results), args.title))
    except (OSError, ValueError, KeyError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_timeline(args: argparse.Namespace) -> int:
    from .timeline import timeline
    try:
        print(timeline(_read_results(args.results), args.stack), end="")
    except (OSError, ValueError, KeyError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    from .compare import compare
    try:
        print(compare(_read_results(args.model), _read_results(args.cluster)), end="")
    except (OSError, ValueError, KeyError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_ablate(args: argparse.Namespace) -> int:
    from .ablate import run_ablation
    from .fleet import FleetError, load as load_fleet
    from .results import dumps
    from .trace import TraceError, check_fits, load as load_trace
    try:
        fleet, jobs = load_fleet(args.fleet), load_trace(args.trace)
        check_fits(jobs, fleet.max_gpus_per_node, fleet.max_gpus_by_model)
    except (FleetError, TraceError, OSError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    text = dumps(run_ablation(fleet, jobs, args.quotas, trace_name=Path(args.trace).name))
    if args.output:
        _write(args.output, text)
    else:
        print(text, end="")
    return 0


def _cmd_sweep(args: argparse.Namespace) -> int:
    import json

    from .fleet import FleetError, load as load_fleet
    from .sweep import run_sweep
    try:
        stacks = parse_stacks(args.stacks)
        if args.rates is not None:
            from .sweep import load_curve
            try:
                rates = [positive(r) for r in args.rates.split(",") if r.strip()]
            except argparse.ArgumentTypeError as exc:
                raise ValueError(f"--rates: {exc}") from None
            if not rates:
                raise ValueError("--rates: no rates given")
            doc = load_curve(load_fleet(args.fleet), stacks, parse_seeds(args.seeds), rates, args.hours, args.quotas)
        else:
            doc = run_sweep(load_fleet(args.fleet), stacks, parse_seeds(args.seeds), args.rate, args.hours, args.quotas)
    except (FleetError, OSError, ValueError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(doc, indent=2) + "\n"
    if args.output:
        _write(args.output, text)
        print(f"gsb: wrote a {len(doc['seeds'])}-seed {'load curve' if args.rates else 'sweep'} to {args.output}",
              file=sys.stderr)
    else:
        print(text, end="")
    return 0


def _cmd_repeats(args: argparse.Namespace) -> int:
    import json

    from .repeats import build, collect, missing_stacks, to_markdown
    try:
        rows, skipped = collect(Path(args.runs))
    except (OSError, ValueError, KeyError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    for file_and_reason in skipped:
        print(f"gsb: skipped {file_and_reason}", file=sys.stderr)
    for run, stacks in missing_stacks(rows).items():
        print(f"gsb: warning: run {run} has no result for {', '.join(stacks)}; those stacks' medians rest on fewer runs",
              file=sys.stderr)
    doc = build(rows, args.source)
    text = json.dumps(doc, indent=2) + "\n"
    if args.output:
        _write(args.output, text)
    else:
        print(text, end="")
    if args.markdown:
        _write(args.markdown, to_markdown(doc))
    print(f"gsb: {len(doc['summary']['runs'])} runs, {len(rows)} stack results", file=sys.stderr)
    return 0


def _cmd_cluster(args: argparse.Namespace) -> int:
    from .cluster.kube import KubeError, Kubectl, require_kind
    from .cluster.run import run_cluster
    from .fleet import FleetError, load as load_fleet
    from .presets import equal_quotas
    from .results import dumps
    from .trace import TraceError, check_fits, load as load_trace
    try:
        fleet, jobs = load_fleet(args.fleet), load_trace(args.trace)
        check_fits(jobs, fleet.max_gpus_per_node, fleet.max_gpus_by_model)
        shares = equal_quotas([j.team for j in jobs]) if args.quotas == "equal" else {}
        context = Kubectl(context=args.context).current_context()
        require_kind(context, args.allow_any_context)
        # Every later call names the context that was checked. Left to kubectl's current one, a context switched in
        # another terminal during the run would send the rest of the Jobs to a cluster nobody checked.
        kube = Kubectl(context=context)
        doc = run_cluster(kube, fleet, jobs, args.stack, shares, args.speedup,
                          timeout_s=args.timeout, trace_name=Path(args.trace).name,
                          log=lambda m: print(f"gsb: {m}", file=sys.stderr))
    except (FleetError, TraceError, KubeError, OSError, ValueError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    if args.output:
        try:
            _write(args.output, dumps(doc))
        except OutputError as exc:
            # The run took the cluster and up to --timeout seconds: its results are not thrown away with the file.
            print(dumps(doc), end="")
            raise OutputError(f"{exc}; the results are on standard output instead") from exc
    else:
        print(dumps(doc), end="")
    if args.strict and not doc["runtime_check"]["ok"]:
        print(f"gsb: runtime check failed: {doc['runtime_check']['reason']}", file=sys.stderr)
        return 1
    return 0


def _cmd_manifests(args: argparse.Namespace) -> int:
    import yaml

    from . import manifests
    from .fleet import FleetError, load as load_fleet
    from .presets import equal_quotas
    from .trace import TraceError, check_fits, load as load_trace
    try:
        fleet, jobs = load_fleet(args.fleet), load_trace(args.trace)
        if args.part != "scheduler":        # the scheduler's configuration does not depend on the jobs
            check_fits(jobs, fleet.max_gpus_per_node, fleet.max_gpus_by_model)
        shares = equal_quotas([j.team for j in jobs]) if args.quotas == "equal" else {}
        docs = manifests.render(args.stack, fleet, jobs, shares, args.speedup, args.part, args.kube_version)
    except (FleetError, TraceError, OSError, ValueError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    print(yaml.safe_dump_all(docs, sort_keys=False), end="")
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    from .report import to_markdown
    try:
        parts = [to_markdown(_read_results(f, sweeps=True)) for f in args.results]
    except (OSError, ValueError, KeyError) as exc:
        print(f"gsb: cannot read results: {exc}", file=sys.stderr)
        return 2
    text = "\n".join(parts)
    if args.output:
        _write(args.output, text)
    else:
        print(text, end="")
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    from . import results
    from .fleet import FleetError, load as load_fleet
    from .trace import TraceError, check_fits, load as load_trace
    try:
        stacks = parse_stacks(args.stacks)
        fleet = load_fleet(args.fleet)
        jobs = load_trace(args.trace)
        check_fits(jobs, fleet.max_gpus_per_node, fleet.max_gpus_by_model)
    except (FleetError, TraceError, OSError, ValueError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    text = results.dumps(results.run(fleet, jobs, stacks, args.quotas, trace_name=Path(args.trace).name,
                                            with_placements=args.placements))
    if args.output:
        _write(args.output, text)
        print(f"gsb: wrote results for {', '.join(stacks)} to {args.output}", file=sys.stderr)
    else:
        print(text, end="")
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    from . import trace as trace_mod
    from .fleet import FleetError, load as load_fleet
    try:
        fleet = load_fleet(args.fleet) if args.fleet else None
        if args.trace_command == "generate":
            from .generate import TraceSpec, generate
            jobs = generate(TraceSpec(hours=args.hours, jobs_per_hour=args.rate, seed=args.seed,
                                      max_gpus_per_node=fleet.max_gpus_per_node, nodes=fleet.node_shapes,
                                      max_job_gpus=max(1, int(fleet.total_gpus * args.max_job_share)),
                                      pin_training=args.pin_training,
                                      pin_gpus_per_node=fleet.max_gpus_by_model.get(args.pin_training, 0),
                                      pin_total_gpus=sum(p.count * p.gpus_per_node for p in fleet.pools
                                                         if p.gpu_model == args.pin_training)))
            if args.pin_training and args.pin_training not in fleet.max_gpus_by_model:
                raise trace_mod.TraceError(f"the fleet has no {args.pin_training} nodes")
            text = trace_mod.dump(jobs)
            if args.output:
                _write(args.output, text)
                print(f"gsb: wrote {len(jobs)} jobs to {args.output}", file=sys.stderr)
            else:
                print(text, end="")
            return 0
        jobs = trace_mod.load(args.trace)
    except (FleetError, trace_mod.TraceError, OSError, ValueError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    print(trace_mod.stats(jobs, fleet))
    return 0


def _cmd_fleet(args: argparse.Namespace) -> int:
    from . import kwok
    from .fleet import FleetError, load
    try:
        fleet = load(args.fleet)
    except (FleetError, OSError) as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2
    if args.fleet_command == "render":
        print(kwok.render(fleet), end="")
        return 0
    for p in fleet.pools:
        print(f"{p.name:<16} {p.count:>4} nodes x {p.gpus_per_node} GPU  {p.gpu_model:<24} ${p.price_per_gpu_hour:.2f}/GPU-hour")
    print(f"\n{fleet.name}: {len(fleet.nodes)} nodes, {fleet.total_gpus} GPUs")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command is None:
        _parser().print_help()
        return 0
    try:
        return _run(args)
    except OutputError as exc:
        print(f"gsb: {exc}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    if args.command == "fleet":
        return _cmd_fleet(args)
    if args.command == "trace":
        return _cmd_trace(args)
    if args.command == "simulate":
        return _cmd_simulate(args)
    if args.command == "report":
        return _cmd_report(args)
    if args.command == "manifests":
        return _cmd_manifests(args)
    if args.command == "cluster":
        return _cmd_cluster(args)
    if args.command == "sweep":
        return _cmd_sweep(args)
    if args.command == "repeats":
        return _cmd_repeats(args)
    if args.command == "ablate":
        return _cmd_ablate(args)
    if args.command == "compare":
        return _cmd_compare(args)
    if args.command == "timeline":
        return _cmd_timeline(args)
    if args.command == "chart":
        return _cmd_chart(args)
    if args.command == "versions":
        return _cmd_versions(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
