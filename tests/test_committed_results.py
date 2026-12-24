"""The committed results and report must match what the code produces today, so the README never drifts."""
import json
import unittest
from pathlib import Path

from gpu_sched_bench import results
from gpu_sched_bench.fleet import load as load_fleet
from gpu_sched_bench.presets import STACKS
from gpu_sched_bench.report import to_markdown
from gpu_sched_bench.trace import load as load_trace

ROOT = Path(__file__).resolve().parents[1]
RUNS = ["mixed-256", "lab-32", "dc-1024"]


class CommittedResultsTests(unittest.TestCase):
    def test_results_regenerate_exactly(self):
        for name in RUNS:
            fresh = results.run(load_fleet(ROOT / f"fleets/{name}.yaml"), load_trace(ROOT / f"traces/{name}-8h.jsonl"),
                                list(STACKS), "equal", trace_name=f"{name}-8h.jsonl")
            committed = json.loads((ROOT / f"results/{name}.json").read_text())
            self.assertEqual(fresh, committed, f"results/{name}.json is stale: rerun gsb simulate")

    def test_report_matches_results(self):
        expected = "\n".join(to_markdown(json.loads((ROOT / f"results/{n}.json").read_text())) for n in RUNS)
        self.assertEqual((ROOT / "results/README.md").read_text(), expected, "results/README.md is stale: rerun gsb report")


class CommittedSweepAndChartTests(unittest.TestCase):
    def test_sweep_regenerates_exactly(self):
        from gpu_sched_bench.sweep import run_sweep
        fresh = run_sweep(load_fleet(ROOT / "fleets/mixed-256.yaml"), list(STACKS), list(range(1, 11)), rate=16, hours=8)
        self.assertEqual(fresh, json.loads((ROOT / "results/sweep-mixed-256.json").read_text()),
                         "results/sweep-mixed-256.json is stale: rerun gsb sweep")
        self.assertEqual((ROOT / "results/sweep-mixed-256.md").read_text(), to_markdown(fresh))

    def test_tuned_sweep_regenerates_exactly(self):
        from gpu_sched_bench.sweep import run_sweep
        stacks = ["default", "default-binpack", "kueue", "kueue-binpack", "volcano", "volcano-binpack", "kai"]
        fresh = run_sweep(load_fleet(ROOT / "fleets/mixed-256.yaml"), stacks, list(range(1, 11)), rate=16, hours=8)
        self.assertEqual(fresh, json.loads((ROOT / "results/sweep-mixed-256-tuned.json").read_text()),
                         "results/sweep-mixed-256-tuned.json is stale: rerun make results")
        self.assertEqual((ROOT / "results/sweep-mixed-256-tuned.md").read_text(), to_markdown(fresh))
        means = {s: fresh["summary"][s]["cost_per_useful_gpu_h"]["mean"] for s in stacks}
        for stack in ("default", "kueue", "volcano"):           # bin-packing GPUs is cheaper for every stack
            self.assertLess(means[f"{stack}-binpack"], means[stack], stack)

    def test_charts_match_results(self):
        from gpu_sched_bench.chart import svg
        titles = {"mixed-256": "256-GPU fleet, 131 jobs (reference simulation)", "lab-32": "32-GPU lab, 26 jobs (reference simulation)",
                  "dc-1024": "1,024-GPU data centre, 611 jobs (reference simulation)"}
        for name, title in titles.items():
            data = json.loads((ROOT / f"results/{name}.json").read_text())
            self.assertEqual((ROOT / f"results/{name}.svg").read_text(), svg(data, title), f"results/{name}.svg is stale")


class ReadmeSimulationClaimsTests(unittest.TestCase):
    """The README's simulation numbers, each read from the committed results (or the ablation they name)."""

    README = " ".join((ROOT / "README.md").read_text().split())

    def stacks(self, name):
        return json.loads((ROOT / f"results/{name}.json").read_text())["stacks"]

    def test_fleet_scale_saving_from_gpu_bin_packing(self):
        mean = {s: v["cost_per_useful_gpu_h"]["mean"]
                for s, v in json.loads((ROOT / "results/sweep-mixed-256-tuned.json").read_text())["summary"].items()}
        f = lambda s: f"${mean[s]:.2f}"   # noqa: E731
        self.assertIn(f"from {f('default')} to {f('default-binpack')} for the default scheduler, {f('kueue')} to "
                      f"{f('kueue-binpack')} for Kueue and {f('volcano')} to {f('volcano-binpack')} for Volcano, within "
                      f"a cent of KAI's {f('kai')}", self.README)
        for tuned in ("kueue-binpack", "volcano-binpack"):
            self.assertLess(abs(mean[tuned] - mean["kai"]), 0.01, tuned)

    def test_spreading_gpu_pods_is_what_hurts(self):
        from gpu_sched_bench.ablate import run_ablation
        s = run_ablation(load_fleet(ROOT / "fleets/mixed-256.yaml"), load_trace(ROOT / "traces/mixed-256-8h.jsonl"))["stacks"]
        self.assertEqual(s["1 default"]["makespan_h"], s["binpack only"]["makespan_h"])     # random == bin-packing
        self.assertIn(f"placing pods on the node with the most free GPUs takes {s['GPU spread only']['makespan_h']:.1f} h; "
                      f"random placement and bin-packing both finish in {s['1 default']['makespan_h']:.1f} h", self.README)

    def test_preemption_numbers(self):
        lab = self.stacks("lab-32")
        for stack, st in lab.items():
            wait = st["queue_wait_by_kind"]["notebook"]["p95_min"]
            with self.subTest(stack=stack):
                if st["policy"]["priority_preemption"] == "none":
                    self.assertEqual(stack, "volcano")
                    self.assertIn(f"Volcano's default doesn't preempt, and notebooks wait {wait:.0f} min", self.README)
                else:
                    self.assertEqual(wait, 0.0)
        self.assertIn(f"KAI's reclaim cost {self.stacks('mixed-256')['kai']['preempted_gpu_h']:.0f} GPU-hours of training "
                      "progress on the 256-GPU fleet", self.README)

    def test_data_centre_scale_numbers(self):
        dc = self.stacks("dc-1024")
        self.assertEqual(len({(s["makespan_h"], s["cost"]["per_useful_gpu_h"]) for s in dc.values()}), 1)
        self.assertIn(f"every stack finishes in {dc['kai']['makespan_h']:.1f} h at ${dc['kai']['cost']['per_useful_gpu_h']:.2f} "
                      "per useful GPU-hour", self.README)
        p95 = {s: f"{v['queue_wait']['p95_min']:.0f}" for s, v in dc.items()}
        self.assertIn(f"({p95['kai']} min with KAI, {p95['kueue']} with Kueue, {p95['default']} with the default scheduler, "
                      f"{p95['volcano']} with Volcano)", self.README)
        self.assertEqual(sorted(p95, key=lambda s: dc[s]["queue_wait"]["p95_min"]), ["kai", "kueue", "default", "volcano"])
        self.assertIn(f"the {dc['default']['stranded_gpu_h']:.0f} GPU-hours the default scheduler strands", self.README)
        partial = {s: v["fragmentation"]["partial_nodes"] for s, v in dc.items()}
        self.assertIn(f"{100 * partial['kai']:.1f}% of nodes partly used with KAI against {100 * partial['default']:.0f}% "
                      f"with the default scheduler and {100 * partial['kueue']:.0f}% with Kueue", self.README)
