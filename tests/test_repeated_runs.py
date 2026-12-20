"""What the README and docs say about the real schedulers must hold over every committed CI run, not one.

Each test builds the sentence from results/cluster/ and looks for it in the docs (whitespace-normalised), so new runs
that change a number fail here until the docs say the new number."""
import inspect
import json
import re
import statistics
import unittest
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import yaml

from gpu_sched_bench import repeats

ROOT = Path(__file__).resolve().parents[1]
DOC = json.loads((ROOT / "results/cluster/repeats.json").read_text())
SUMMARY = DOC["summary"]
N = len(SUMMARY["runs"])
GPU_AWARE = ["kai", "default-binpack", "kueue-binpack", "volcano-binpack"]
BINPACK = ["default-binpack", "kueue-binpack", "volcano-binpack"]
AS_INSTALLED = ["default", "kueue", "volcano"]
DETAIL = (ROOT / "results/cluster/README.md").read_text()


def text(path):
    return " ".join((ROOT / path).read_text().split())


README = text("README.md")


def runs(stack):
    return [r for r in DOC["rows"] if r["stack"] == stack]


def outcome_rows(stack):
    """A stack's runs grouped by outcome, most frequent first, as the committed summary groups them."""
    by_id = {r["run"]: r for r in runs(stack)}
    return [[by_id[i] for i in o["run_ids"]] for o in SUMMARY["stacks"][stack]["outcomes"]]


def small_pods_on(row, pool):
    return {n for kind in ("notebook", "inference") for n in row["nodes"].get(kind, []) if repeats.pool(n) == pool}


def inference_on_h100(row):
    return any(repeats.pool(n) == "h100" for n in row["nodes"].get("inference", []))


def training_start(row):
    return row["starts_h"]["training-00007"]


def median(values):
    return statistics.median(values)


def cut(a, b):
    """How much cheaper (or faster) a is than b, in whole percent."""
    return round(100 * (1 - a / b))


def cost(stack):
    return SUMMARY["stacks"][stack]["cost_per_useful_gpu_h"]


def makespan(stack):
    return SUMMARY["stacks"][stack]["makespan_h"]


def detail(kind, stack):
    return json.loads((ROOT / f"results/cluster/{kind}-{stack}.json").read_text())


@lru_cache(maxsize=None)
def model_makespans(stack):
    """The model's time to finish for the smoke trace over 100 placement seeds."""
    from gpu_sched_bench import metrics
    from gpu_sched_bench.fleet import load as load_fleet
    from gpu_sched_bench.presets import equal_quotas, preset
    from gpu_sched_bench.sim import simulate
    from gpu_sched_bench.trace import load as load_trace
    fleet, jobs = load_fleet(ROOT / "fleets/lab-32.yaml"), load_trace(ROOT / "traces/lab-32-smoke.jsonl")
    shares = equal_quotas([j.team for j in jobs])
    return [metrics.core(simulate(fleet, jobs, replace(preset(stack, shares), seed=s)))["makespan_h"] for s in range(100)]


class CommittedRepeatsTests(unittest.TestCase):
    def test_the_summary_and_report_regenerate_from_the_rows(self):
        self.assertEqual(repeats.summarise(DOC["rows"]), SUMMARY, "rerun gsb repeats")
        self.assertEqual((ROOT / "results/cluster/repeats.md").read_text(), repeats.to_markdown(DOC))

    def test_every_stack_ran_in_every_run(self):
        self.assertGreaterEqual(N, 30)
        for stack in GPU_AWARE + AS_INSTALLED:
            self.assertEqual(sorted(r["run"] for r in runs(stack)), sorted(SUMMARY["runs"]), stack)

    def test_the_readme_table_is_the_committed_summary(self):
        self.assertIn(repeats.readme_table(SUMMARY), (ROOT / "README.md").read_text())
        self.assertIn(f"Medians of {N} runs", README)

    def test_the_run_in_detail_is_a_committed_run_and_shows_each_stacks_usual_outcome(self):
        m = re.search(r"From (?:repeat (\d+) of )?\[cluster workflow run (\d+)\]\([^)]*actions/runs/(\d+)\)", DETAIL)
        self.assertEqual(m.group(2), m.group(3))
        run = m.group(2) + (f"-r{m.group(1)}" if m.group(1) and m.group(1) != "1" else "")
        self.assertIn(run, SUMMARY["runs"])
        for stack in GPU_AWARE + AS_INSTALLED:
            with self.subTest(stack=stack):
                self.assertIn(run, SUMMARY["stacks"][stack]["outcomes"][0]["run_ids"])
                row = next(r for r in runs(stack) if r["run"] == run)
                self.assertEqual(row["cost_per_useful_gpu_h"], detail("cluster", stack)["stacks"][stack]["cost"]["per_useful_gpu_h"])

    def test_the_run_in_detail_is_gsb_compare_of_its_files_and_its_checks_are_as_stated(self):
        from gpu_sched_bench.compare import compare
        stacks = AS_INSTALLED + ["kai"] + BINPACK
        sections = []
        for stack in stacks:
            lines = compare(detail("model", stack), detail("cluster", stack)).splitlines()
            sections.append(f"## {stack}\n\n" + "\n".join(lines[2:]) + "\n")
        self.assertTrue(DETAIL.endswith("\n".join(sections)))
        checks = [detail("cluster", s)["runtime_check"] for s in stacks]
        self.assertTrue(all(c["ok"] for c in checks))
        lo, hi = min(c["median_ratio"] for c in checks), max(c["median_ratio"] for c in checks)
        lag = max(c["median_start_lag_s"] for c in checks)
        self.assertIn(f"pods ran a median {lo:.2f}x to {hi:.2f}x their expected time and started a median {lag:.1f} s "
                      "after being bound", " ".join(DETAIL.split()))
        self.assertIn(f"has all {N} repeats of that dispatch", " ".join(DETAIL.split()))


class ScoringGpusTests(unittest.TestCase):
    def test_gpu_aware_stacks_give_one_outcome_and_keep_small_pods_off_the_h100_nodes(self):
        spread = []
        for stack in GPU_AWARE:
            with self.subTest(stack=stack):
                self.assertEqual(len(SUMMARY["stacks"][stack]["outcomes"]), 1)
                self.assertTrue(all(not small_pods_on(r, "h100") for r in runs(stack)))
                c = cost(stack)
                spread.append(round(100 * (c["max"] - c["min"]) / c["median"]))
        self.assertIn(f"put every notebook and inference pod on the L40S nodes in all {N} runs", README)
        self.assertIn(f"Each gave one outcome; its cost moved by {min(spread)}% to {max(spread)}% between runs.", README)

    def test_each_stack_as_installed_splits_into_two_outcomes(self):
        for stack in AS_INSTALLED:
            self.assertEqual(len(SUMMARY["stacks"][stack]["outcomes"]), 2, stack)
        self.assertIn("where a stack's runs split into two outcomes", README)

    def test_a_gpu_aware_stack_beats_every_stack_as_installed_in_its_usual_outcome(self):
        worst_aware = max(cost(s)["max"] for s in GPU_AWARE)
        for stack in AS_INSTALLED:
            usual = SUMMARY["stacks"][stack]["outcomes"][0]["cost_per_useful_gpu_h"]["min"]
            self.assertLess(worst_aware, usual, stack)

    def test_the_default_scheduler_profile_strands_gpus_without_gang_admission(self):
        stranded = {s: median(r["stranded_gpu_h"] for r in runs(s)) for s in GPU_AWARE}
        self.assertGreater(stranded["default-binpack"], 8.0)                  # an 8-GPU pod held for over an hour
        self.assertTrue(all(stranded[s] < 1.0 for s in GPU_AWARE if s != "default-binpack"), stranded)
        self.assertGreater(cost("default-binpack")["median"], max(cost(s)["median"] for s in GPU_AWARE if s != "default-binpack"))
        self.assertIn(f"while it waited for the other: a median {stranded['default-binpack']:.1f} GPU-hours stranded, which "
                      "is why it costs more than the other three", README)


class AsInstalledTests(unittest.TestCase):
    def test_an_inference_pod_on_an_h100_node_decides_every_default_and_kueue_run(self):
        for stack in ("default", "kueue"):
            usual, other = outcome_rows(stack)
            with self.subTest(stack=stack):
                self.assertTrue(all(inference_on_h100(r) for r in usual))
                self.assertFalse(any(inference_on_h100(r) for r in other))
                self.assertGreater(usual[0]["cost_per_useful_gpu_h"], other[0]["cost_per_useful_gpu_h"])

    def test_kueue_numbers_in_the_readme(self):
        usual, other = outcome_rows("kueue")
        self.assertGreaterEqual(min(r["stranded_gpu_h"] for r in usual), 20.0)        # one 8-GPU pod for 2.5 hours
        self.assertIn(f"In {len(usual)} of {N} runs an inference pod landed on an H100 node", README)
        self.assertIn(f"held a whole H100 node for 2.5 hours; the gang started at {median(map(training_start, usual)):.1f} h "
                      f"instead of {min(map(training_start, other)):.1f} to {max(map(training_start, other)):.1f} h", README)
        aware = cost("kueue-binpack")
        self.assertIn(f"a median ${aware['median']:.2f} per useful GPU-hour and never more than ${aware['max']:.2f}, "
                      f"{cut(aware['median'], cost('kueue')['median'])}% less than its median as installed", README)

    def test_default_scheduler_numbers_in_the_readme(self):
        usual, _ = outcome_rows("default")
        later = median(map(training_start, usual)) - median(map(training_start, runs("default-binpack")))
        self.assertIn(f"in {len(usual)} of {N} runs an inference pod landed on an H100 node and the training gang started "
                      f"{round(later, 1)} hours later than with GPU-aware placement", README)
        self.assertIn(f"cut its median cost per useful GPU-hour by {cut(cost('default-binpack')['median'], cost('default')['median'])}%",
                      README)

    def test_volcano_numbers_in_the_readme(self):
        usual, other = outcome_rows("volcano")
        self.assertTrue(all(small_pods_on(r, "h100") for r in runs("volcano")))       # an H100 node in every run
        self.assertTrue(all(len(small_pods_on(r, "h100")) == 2 for r in other))       # both H100 nodes
        fine_tunes = [r["starts_h"][j] for r in other for j in ("finetune-00002", "finetune-00008")]
        self.assertIn(f"In {len(usual)} of {N} runs the training gang, which needs both H100 nodes, waited for the inference "
                      f"pods there to end and started about {median(map(training_start, usual)):.1f} h in. In the other "
                      f"{len(other)}, small pods held GPUs on both H100 nodes", README)
        self.assertIn(f"until {min(fine_tunes):.1f} h or later: {round(median(r['makespan_h'] for r in other), 1)} h to finish "
                      f"and ${median(r['cost_per_useful_gpu_h'] for r in other):.2f} per useful GPU-hour", README)
        self.assertIn(f"**{cut(makespan('volcano-binpack')['median'], makespan('volcano')['median'])}% faster and "
                      f"{cut(cost('volcano-binpack')['median'], cost('volcano')['median'])}% cheaper per useful GPU-hour**", README)


class ModelTests(unittest.TestCase):
    """README "Checked against the real schedulers" and docs/methodology.md "How close is the model?"."""

    def test_volcano_against_the_model(self):
        model = model_makespans("volcano")
        _, slower = outcome_rows("volcano")
        self.assertLessEqual(abs(makespan("volcano")["median"] / median(model) - 1), 0.03)
        self.assertGreater(min(r["makespan_h"] for r in slower), max(model))
        self.assertIn(f"the model's median is within 3% of the median of {N} real Volcano runs", README)
        self.assertIn(f"Volcano's less common outcome ({round(median(r['makespan_h'] for r in slower), 1)} h) is slower than "
                      f"any of the model's seeds ({max(model):.1f} h at most)", README)

    def test_default_and_kueue_sit_at_the_fast_end_of_the_models_range(self):
        real = [r["makespan_h"] for s in ("default", "kueue") for r in runs(s)]
        model = model_makespans("default") + model_makespans("kueue")
        self.assertLess(max(real), median(model_makespans("kueue")))
        self.assertIn(f"the real default-scheduler and Kueue runs ({min(real):.1f} to {max(real):.1f} h) sit at the fast end of "
                      f"the model's range for them ({min(model):.1f} to {max(model):.1f} h)", README)

    def test_the_gpu_packing_stacks_are_within_2_percent_of_the_model(self):
        for stack in GPU_AWARE:
            model = model_makespans(stack)
            with self.subTest(stack=stack):
                self.assertEqual(min(model), max(model))                          # one answer whatever the seed
                self.assertLessEqual(abs(makespan(stack)["median"] / model[0] - 1), 0.02)
        self.assertIn(f"finish within 2% of the model's {model_makespans('kai')[0]:.1f} h (medians)", README)
        self.assertIn("The stacks that pack GPUs finish within 2% of the model (medians).", text("docs/methodology.md"))

    def test_the_methodology_table_is_the_committed_runs_and_the_model(self):
        doc = text("docs/methodology.md")
        rng = lambda v: f"{median(v):.1f} h ({min(v):.1f}-{max(v):.1f})"   # noqa: E731
        real = lambda s: f"{makespan(s)['median']:.1f} h ({makespan(s)['min']:.1f}-{makespan(s)['max']:.1f})"   # noqa: E731
        for stack, label in (("default", "default"), ("kueue", "Kueue"), ("volcano", "Volcano v1.16.0")):
            self.assertIn(f"| {label} | {rng(model_makespans(stack))} | {real(stack)} |", doc)
        pct = {s: round(100 * (makespan(s)["median"] / model_makespans(s)[0] - 1)) for s in GPU_AWARE}
        self.assertIn(f"| KAI | {model_makespans('kai')[0]:.1f} h | {real('kai')} | +{pct['kai']}% |", doc)
        binpack = ", ".join(f"{makespan(s)['median']:.1f}" for s in BINPACK)
        lo, hi = min(makespan(s)["min"] for s in BINPACK), max(makespan(s)["max"] for s in BINPACK)
        spread = sorted(pct[s] for s in BINPACK)
        self.assertIn(f"| default-, kueue-, volcano-binpack | 6.9 h | {binpack} h ({lo:.1f}-{hi:.1f}) | "
                      f"{spread[0] or 0} to +{spread[-1]}% |", doc)
        other = SUMMARY["stacks"]["volcano"]["outcomes"][1]
        self.assertIn(f"The less common outcome ({other['runs']} of {N} runs, {other['makespan_h']['median']:.1f} h)", doc)

    def test_a_run_ends_with_its_last_pod(self):
        from gpu_sched_bench.cluster.run import run_cluster
        doc = text("docs/methodology.md")
        last = {}
        for stack in AS_INSTALLED + GPU_AWARE:
            cluster = detail("cluster", stack)["stacks"][stack]
            last[stack] = max(p["end_s"] for p in cluster["placements"]) / 3600
            with self.subTest(stack=stack):
                self.assertLessEqual(abs(cluster["makespan_h"] - last[stack]), 0.005)   # rounded to 0.01 h
        model = detail("model", "kai")["stacks"]["kai"]["makespan_h"]
        listed = ", ".join(f"{'KAI' if s == 'kai' else s} {last[s]:.2f} h" for s in GPU_AWARE)
        self.assertIn(f"finished at: {listed}, against the model's {model:.2f} h", doc)
        # "up to a 5-second poll interval ..., which at a speedup of 300 is up to 25 trace minutes" (0.6.0 and earlier)
        poll = inspect.signature(run_cluster).parameters["poll_s"].default
        flow = yaml.safe_load((ROOT / ".github/workflows/cluster.yml").read_text())
        replay = next(s["run"] for s in flow["jobs"]["run"]["steps"] if s.get("name") == "Replay the smoke trace on the cluster")
        speedup = float(re.search(r"--speedup (\d+)", replay).group(1))
        self.assertEqual((poll, speedup, poll * speedup / 60), (5.0, 300.0, 25.0))
        self.assertIn(f"up to a {poll:.0f}-second poll interval after the last pod finished, which at a speedup of "
                      f"{speedup:.0f} is up to {poll * speedup / 60:.0f} trace minutes", doc)
        self.assertIn(f"up to {poll * speedup / 60:.0f} trace minutes later", README)


class DocsTests(unittest.TestCase):
    def test_the_outcome_counts_in_the_docs(self):
        usual = {s: SUMMARY["stacks"][s]["outcomes"][0] for s in AS_INSTALLED}
        other = {s: SUMMARY["stacks"][s]["outcomes"][1] for s in AS_INSTALLED}
        scoring = text("docs/gpu-scoring.md")
        self.assertIn(f"it did in {usual['default']['runs']} of {N} default-scheduler runs and {usual['kueue']['runs']} of {N} "
                      "Kueue runs", scoring)
        dear = [f"${usual[s]['cost_per_useful_gpu_h']['median']:.1f}" for s in ("default", "kueue")]
        cheap = [f"${other[s]['cost_per_useful_gpu_h']['median']:.1f}" for s in ("default", "kueue")]
        self.assertIn(f"those cost about {dear[0]} and {dear[1]} per useful GPU-hour; the others cost {cheap[0]} and {cheap[1]}",
                      scoring)
        self.assertIn(f"In {other['volcano']['runs']} of the {N} runs small pods held GPUs on both H100 nodes", scoring)
        self.assertIn(f"went to the L40S nodes in all {N} runs", scoring)
        tenths = {s: round(10 * usual[s]["runs"] / N) for s in ("default", "kueue")}
        words = {7: "seven", 8: "eight", 9: "nine", 10: "ten"}
        self.assertEqual(round(N / other["volcano"]["runs"]), 4)                        # "one run in four"
        self.assertIn(f"the default scheduler and Kueue on the expensive one in about {words[tenths['default']]} and "
                      f"{words[tenths['kueue']]} runs of ten, Volcano on its slower one in about one run in four; the stacks "
                      "that score GPUs give one outcome every time", text("docs/cluster-runs.md"))


if __name__ == "__main__":
    unittest.main()
