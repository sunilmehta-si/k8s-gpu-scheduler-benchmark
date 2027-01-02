import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from gpu_sched_bench import repeats
from gpu_sched_bench.cli import main


def stack_result(cost, makespan=7.3, wait=80.0, stranded=0.0, placements=None):
    return {"makespan_h": makespan, "queue_wait": {"p95_min": wait}, "stranded_gpu_h": stranded,
            "cost": {"per_useful_gpu_h": cost},
            "placements": placements if placements is not None else [
                {"job": "notebook-00001", "replica": 0, "node": "l40s-000", "start_s": 3600.0},
                {"job": "training-00007", "replica": 0, "node": "h100-000", "start_s": 7200.0},
                {"job": "training-00007", "replica": 1, "node": "h100-001", "start_s": 9000.0}]}


def cluster_file(stacks: dict, ok=True):
    return {"mode": "cluster", "tool_version": "0.5.0", "runtime_check": {"ok": ok}, "stacks": stacks}


def row(run, stack, cost):
    return {"run": run, "stack": stack, "makespan_h": 7.3, "queue_wait_p95_min": 80.0, "stranded_gpu_h": 0.0,
            "cost_per_useful_gpu_h": cost, "nodes": {}, "starts_h": {}}


class RecordTests(unittest.TestCase):
    def test_keeps_the_metrics_the_nodes_per_job_kind_and_when_each_job_started(self):
        (r,) = repeats.record("42", cluster_file({"kueue": stack_result(5.2, 7.7, 270.0, 20.0)}))
        self.assertEqual((r["run"], r["stack"], r["makespan_h"], r["queue_wait_p95_min"], r["stranded_gpu_h"],
                          r["cost_per_useful_gpu_h"]), ("42", "kueue", 7.7, 270.0, 20.0, 5.2))
        self.assertEqual(r["nodes"], {"notebook": ["l40s-000"], "training": ["h100-000", "h100-001"]})
        self.assertEqual(r["starts_h"], {"notebook-00001": 1.0, "training-00007": 2.5})   # a gang starts with its last pod

    def test_a_job_with_a_replica_that_never_started_has_no_start(self):
        placements = [{"job": "training-00007", "replica": 0, "node": "h100-000", "start_s": 7200.0},
                      {"job": "training-00007", "replica": 1, "node": "", "start_s": None}]
        (r,) = repeats.record("1", cluster_file({"kai": stack_result(4.0, placements=placements)}))
        self.assertIsNone(r["starts_h"]["training-00007"])
        self.assertEqual(r["nodes"], {"training": ["h100-000"]})

    def test_rejects_a_simulation_file(self):
        with self.assertRaises(ValueError):
            repeats.record("1", {"mode": "simulation", "stacks": {}})

    def test_pool_is_the_node_name_without_its_index(self):
        self.assertEqual(repeats.pool("h100-001"), "h100")
        self.assertEqual(repeats.pool("big-gpu-pool-12"), "big-gpu-pool")


class CollectTests(unittest.TestCase):
    def write(self, root: Path, run: str, stack: str, cost: float, ok=True):
        path = root / run / f"cluster-{stack}" / f"cluster-{stack}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cluster_file({stack: stack_result(cost)}, ok)))

    def test_reads_every_run_in_run_order_and_skips_failed_runtime_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "100", "kai", 4.0)
            self.write(root, "99", "kai", 3.9)
            self.write(root, "99", "volcano", 5.3)
            self.write(root, "101", "kai", 9.9, ok=False)
            (root / "99" / "cluster-kai" / "model-kai.json").write_text("{}")     # model files are not cluster runs
            rows, skipped = repeats.collect(root)
        self.assertEqual([(r["run"], r["stack"]) for r in rows], [("99", "kai"), ("99", "volcano"), ("100", "kai")])
        self.assertEqual(len(skipped), 1)
        self.assertIn("101", skipped[0])

    def test_an_empty_directory_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            repeats.collect(Path(tmp))

    def test_a_download_that_was_cut_off_is_not_a_run(self):
        # scripts/fetch-cluster-runs.sh leaves <run id>.partial when it is interrupted: some stacks, perhaps half a file.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, "99", "kai", 3.9)
            self.write(root, "100.partial", "kai", 4.0)
            (root / "100.partial/cluster-volcano").mkdir()
            (root / "100.partial/cluster-volcano/cluster-volcano.json").write_text('{"mode": "clu')
            rows, skipped = repeats.collect(root)
        self.assertEqual([(r["run"], r["stack"]) for r in rows], [("99", "kai")])
        self.assertEqual([s.split(": ", 1)[1] for s in skipped], ["its download was cut off; fetch the runs again"])

    def test_two_results_for_one_stack_of_one_run_are_refused(self):
        # One directory too high, every run has the label of the directory: two runs were reported as "1 runs", with a
        # run-by-run table that showed the last of them.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cluster-runs"
            self.write(root, "99", "kai", 3.9)
            self.write(root, "100", "kai", 4.0)
            self.assertEqual(len(repeats.collect(root)[0]), 2)
            with self.assertRaisesRegex(ValueError, "both hold kai of run cluster-runs.*expected <run id>/"):
                repeats.collect(root.parent)

    def test_runs_of_another_trace_or_fleet_are_refused(self):
        # The medians say "many cluster runs of the same trace", and a run of another trace went into them unnoticed: its
        # cost became an outcome of the stack. gsb compare already refuses such a pair.
        fleet = {"name": "lab-32", "gpus": 32, "pools": [{"name": "h100", "price_per_gpu_hour": 2.5}]}
        trace = {"name": "lab-32-smoke.jsonl", "jobs": 12, "requested_gpu_h": 103.7}
        quotas = {"product": 0.5, "research": 0.5}
        cheaper = {**fleet, "pools": [{"name": "h100", "price_per_gpu_hour": 2.0}]}
        for stack, change, message in (("kai", {"trace": {**trace, "name": "lab-32.jsonl"}}, "different traces"),
                                       ("kai", {"fleet": cheaper}, "different fleets, both named lab-32"),
                                       ("kai", {"quotas": {}}, "with team quotas.*without"),
                                       ("default", {"quotas": {}}, None),            # kube-scheduler has no quotas
                                       ("kai", {"fleet": {"name": "lab-32", "gpus": 32}}, None)):       # an older file
            with self.subTest(stack=stack, change=change), tempfile.TemporaryDirectory() as tmp:
                for run, extra in (("99", {}), ("100", change)):
                    path = Path(tmp) / run / f"cluster-{stack}" / f"cluster-{stack}.json"
                    path.parent.mkdir(parents=True)
                    path.write_text(json.dumps({**cluster_file({stack: stack_result(4.0)}), "fleet": fleet, "trace": trace,
                                                "quotas": quotas, **extra}))
                if message is None:
                    self.assertEqual(len(repeats.collect(Path(tmp))[0]), 2)
                    continue
                with self.assertRaisesRegex(ValueError, f"99/cluster-kai/.*{message}|100/cluster-kai/.*{message}"):
                    repeats.collect(Path(tmp))

    def test_repeats_of_one_dispatch_are_separate_runs_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for artifact, cost in (("cluster-kai", 3.9), ("cluster-kai-r2", 4.0), ("cluster-kai-r10", 4.1),
                                   ("cluster-default-binpack", 4.2)):
                path = root / "500" / artifact / "cluster-x.json"
                stack = "default-binpack" if "default" in artifact else "kai"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(cluster_file({stack: stack_result(cost)})))
            rows, _ = repeats.collect(root)
        self.assertEqual([(r["run"], r["stack"]) for r in rows],
                         [("500", "default-binpack"), ("500", "kai"), ("500-r2", "kai"), ("500-r10", "kai")])
        self.assertEqual(repeats.summarise(rows)["runs"], ["500", "500-r2", "500-r10"])


class OutcomeTests(unittest.TestCase):
    def test_run_to_run_noise_is_one_outcome(self):
        rows = [row(str(i), "kai", c) for i, c in enumerate([3.92, 3.96, 3.97, 3.98, 4.05])]
        self.assertEqual(len(repeats.outcomes(rows)), 1)

    def test_a_gap_wider_than_a_tenth_of_the_median_splits_the_runs_most_frequent_first(self):
        costs = [3.96, 3.98, 5.18, 5.2, 5.21, 5.25]
        groups = repeats.outcomes([row(str(i), "kueue", c) for i, c in enumerate(costs)])
        self.assertEqual([[r["cost_per_useful_gpu_h"] for r in g] for g in groups], [[5.18, 5.2, 5.21, 5.25], [3.96, 3.98]])

    def test_equal_sized_outcomes_put_the_cheaper_first(self):
        groups = repeats.outcomes([row("1", "x", 6.0), row("2", "x", 4.0)])
        self.assertEqual([g[0]["cost_per_useful_gpu_h"] for g in groups], [4.0, 6.0])


class SummaryTests(unittest.TestCase):
    rows = [row("1", "kueue", 5.2), row("2", "kueue", 3.98), row("3", "kueue", 5.22), row("1", "kai", 3.97),
            row("2", "kai", 3.96), row("3", "kai", 3.98)]

    def test_median_range_and_outcomes(self):
        s = repeats.summarise(self.rows)
        self.assertEqual(s["runs"], ["1", "2", "3"])
        self.assertEqual(s["stacks"]["kueue"]["cost_per_useful_gpu_h"], {"median": 5.2, "min": 3.98, "max": 5.22})
        self.assertEqual([(o["runs"], o["run_ids"]) for o in s["stacks"]["kueue"]["outcomes"]], [(2, ["1", "3"]), (1, ["2"])])
        self.assertEqual(len(s["stacks"]["kai"]["outcomes"]), 1)

    def test_cost_cell_names_each_outcome_only_when_runs_split(self):
        s = repeats.summarise(self.rows)
        self.assertEqual(repeats.cost_cell(s["stacks"]["kai"]), "$3.97")
        self.assertEqual(repeats.cost_cell(s["stacks"]["kueue"]), "$5.21 in 2 runs, $3.98 in 1")

    def test_readme_table_lists_known_stacks_in_a_fixed_order(self):
        table = repeats.readme_table(repeats.summarise(self.rows))
        lines = table.splitlines()
        self.assertEqual(lines[0], "| Real scheduler | Time to finish | Queue wait p95 | Cost per useful GPU-hour |")
        self.assertEqual(lines[2], "| Kueue | 7.3 h | 80 min | $5.21 in 2 runs, $3.98 in 1 |")
        self.assertEqual(lines[3], "| KAI Scheduler | 7.3 h | 80 min | $3.97 |")

    def test_markdown_shows_the_split_section_only_when_a_stack_splits(self):
        doc = repeats.build(self.rows, "From three runs.")
        md = repeats.to_markdown(doc)
        self.assertIn("## Repeated cluster runs: 3 runs", md)
        self.assertIn("From three runs.", md)
        self.assertIn("### Stacks whose runs split into outcomes", md)
        self.assertIn("| 2 | $3.98 | $3.96 |", md)                  # run 2: each stack's cost, stacks in label order
        steady = repeats.to_markdown(repeats.build([r for r in self.rows if r["stack"] == "kai"]))
        self.assertNotIn("split into outcomes", steady)


class CliTests(unittest.TestCase):
    def test_writes_json_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for run, cost in (("7", 3.97), ("8", 3.96)):
                path = root / "runs" / run / "cluster-kai" / "cluster-kai.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(cluster_file({"kai": stack_result(cost)})))
            with redirect_stderr(io.StringIO()) as err:
                code = main(["repeats", str(root / "runs"), "-o", str(root / "r.json"), "--markdown", str(root / "r.md"),
                             "--source", "Two runs."])
            self.assertEqual(code, 0)
            self.assertIn("2 runs, 2 stack results", err.getvalue())
            doc = json.loads((root / "r.json").read_text())
            self.assertEqual((doc["source"], doc["summary"]["runs"]), ("Two runs.", ["7", "8"]))
            self.assertEqual((root / "r.md").read_text(), repeats.to_markdown(doc))

    def test_warns_about_a_run_that_lacks_a_stack_the_others_have(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for run, stacks in (("7", ("kai", "volcano")), ("8", ("kai",)), ("9", ("kai", "volcano"))):
                for stack in stacks:
                    path = root / run / f"cluster-{stack}" / f"cluster-{stack}.json"
                    path.parent.mkdir(parents=True)
                    path.write_text(json.dumps(cluster_file({stack: stack_result(4.0)})))
            with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()):
                self.assertEqual(main(["repeats", tmp]), 0)
        self.assertIn("run 8 has no result for volcano", err.getvalue())
        self.assertNotIn("run 7", err.getvalue())
        self.assertEqual(repeats.missing_stacks([row("1", "kai", 4.0), row("1-r2", "kai", 4.0)]), {})

    def test_a_run_that_timed_out_with_jobs_unfinished_is_left_out_and_named(self):
        # --strict checks the pods that did run, so a run cut off by --timeout passes and is uploaded. Its time to finish
        # and cost are those of the part it ran: here the lowest cost of the three, which would have been an outcome.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for run, cost, done in (("7", 4.0, 12), ("8", 2.5, 9), ("9", 4.1, 12)):
                path = root / run / "cluster-kai" / "cluster-kai.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(cluster_file({"kai": {**stack_result(cost), "jobs": 12, "jobs_finished": done}})))
            with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["repeats", tmp]), 0)
        kai = json.loads(out.getvalue())["summary"]["stacks"]["kai"]
        self.assertEqual((kai["runs"], kai["cost_per_useful_gpu_h"]["min"], len(kai["outcomes"])), (2, 4.0, 1))
        self.assertRegex(err.getvalue(), r"skipped .*8/cluster-kai/cluster-kai.json: kai finished 9 of 12 jobs")

    def test_an_empty_directory_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["repeats", tmp]), 2)


if __name__ == "__main__":
    unittest.main()
