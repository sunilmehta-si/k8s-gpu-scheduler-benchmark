import copy
import unittest
from pathlib import Path

from gpu_sched_bench.compare import compare
from gpu_sched_bench.fleet import load as load_fleet
from gpu_sched_bench.results import run
from gpu_sched_bench.trace import load as load_trace

ROOT = Path(__file__).resolve().parents[1]
MODEL = run(load_fleet(ROOT / "fleets/lab-32.yaml"), load_trace(ROOT / "traces/lab-32-smoke.jsonl"), ["default", "kai"],
            trace_name="lab-32-smoke.jsonl")


def cluster_from(model, makespan_factor=1.1, ok=True):
    c = copy.deepcopy(model)
    c["mode"] = "cluster"
    c["stacks"] = {"kai": c["stacks"]["kai"]}
    c["stacks"]["kai"]["makespan_h"] = round(model["stacks"]["kai"]["makespan_h"] * makespan_factor, 2)
    c["runtime_check"] = {"ok": ok, "reason": "" if ok else "pods ran 0.00x their expected time"}
    return c


class CompareTests(unittest.TestCase):
    def test_side_by_side_with_differences(self):
        md = compare(MODEL, cluster_from(MODEL))
        self.assertIn("| Metric | kai model | kai cluster | difference |", md)
        self.assertIn("+10%", md)
        self.assertNotIn("Warning", md)

    def test_per_job_section_when_both_have_placements(self):
        self.assertNotIn("Per job", compare(MODEL, cluster_from(MODEL)))
        model, cluster = copy.deepcopy(MODEL), cluster_from(MODEL)
        rows = [{"job": "a", "replica": 0, "node": "h100-000", "placed_s": 0.0, "start_s": 0.0, "end_s": 10.0},
                {"job": "b", "replica": 0, "node": "l40s-001", "placed_s": 0.0, "start_s": 3600.0, "end_s": 7200.0}]
        model["stacks"]["kai"]["placements"] = rows
        cluster["stacks"]["kai"]["placements"] = [{**rows[0], "start_s": 1800.0}, {**rows[1], "node": "h100-001"}]
        lines = compare(model, cluster).splitlines()
        table = lines[lines.index("### Per job: kai") + 4:]
        self.assertEqual(table, ["| a | 0.00 | 0.50 | +0.50 | h100 | h100 |", "| b | 1.00 | 1.00 | +0.00 | l40s | h100 |"])

    def test_a_difference_that_rounds_to_nothing_reads_0_percent(self):
        # results/cluster/README.md showed "-0%" for 100.0% against 99.9%
        for factor, cell in ((0.999, "| 0% |"), (1.001, "| 0% |"), (0.99, "| -1% |"), (1.0, "| 0% |")):
            with self.subTest(factor=factor):
                row = next(r for r in compare(MODEL, cluster_from(MODEL, factor)).splitlines() if r.startswith("| Makespan"))
                self.assertTrue(row.endswith(cell), row)

    def test_failed_runtime_check_is_called_out(self):
        self.assertIn("Warning", compare(MODEL, cluster_from(MODEL, ok=False)))

    def test_a_cluster_run_cut_off_before_its_jobs_finished_is_called_out(self):
        # Its runtime check passes on the pods that ran, and the table then read "-60%" makespan as the scheduler's.
        cut = cluster_from(MODEL, makespan_factor=0.4)
        cut["stacks"]["kai"]["jobs_finished"] = 9
        md = compare(MODEL, cut)
        self.assertIn("-60%", md)
        self.assertIn("> **Warning:** kai finished 9 of 12 jobs on the cluster.", md)
        stuck = copy.deepcopy(MODEL)
        stuck["stacks"]["kai"]["jobs_finished"] = 11
        self.assertIn("> **Warning:** kai finished 11 of 12 jobs in the model.", compare(stuck, cluster_from(MODEL)))

    def test_a_fleet_or_trace_that_only_shares_its_name_is_refused(self):
        # A fleet file without a name is called "fleet", and an edited trace keeps its file name. Compared by name alone,
        # a 64-GPU cluster run was put next to a 32-GPU model, and the difference read as the scheduler's.
        bigger, longer, dearer = (cluster_from(MODEL) for _ in range(3))
        bigger["fleet"] = {**bigger["fleet"], "nodes": 12, "gpus": 64}
        longer["trace"] = {**longer["trace"], "jobs": 13}
        dearer["fleet"]["pools"][0]["price_per_gpu_hour"] = 9.0
        for cluster, what in ((bigger, "fleets"), (longer, "traces"), (dearer, "fleets")):
            with self.subTest(what=what), self.assertRaisesRegex(ValueError, f"different {what}.*the same name"):
                compare(MODEL, cluster)

    def test_a_model_with_other_quotas_than_the_cluster_run_is_called_out(self):
        # --quotas none on one side only: the queues of KAI in the two runs are not the same setup, and nothing said so.
        cluster = cluster_from(MODEL)
        cluster["quotas"] = {}
        self.assertIn("> **Warning:** kai ran with equal team quotas in the model and without quotas on the cluster.",
                      compare(MODEL, cluster))
        plain = cluster_from(MODEL)
        plain["stacks"] = {"default": copy.deepcopy(MODEL["stacks"]["default"])}
        plain["quotas"] = {}
        self.assertNotIn("Warning", compare(MODEL, plain))                 # the default scheduler has no quotas to differ

    def test_mismatched_inputs_are_refused(self):
        other = cluster_from(MODEL)
        other["trace"] = {**other["trace"], "name": "other.jsonl"}
        for bad, msg in ((other, "different fleets or traces"), (MODEL, "needs a simulation")):
            with self.assertRaisesRegex(ValueError, msg):
                compare(MODEL, bad)
