import unittest

from gpu_sched_bench.fleet import parse
from gpu_sched_bench.sweep import METRICS, run_sweep

FLEET = parse({"name": "t", "pools": [{"name": "n", "count": 4, "gpus_per_node": 8, "price_per_gpu_hour": 2.0}]})


class SweepTests(unittest.TestCase):
    def test_summary_over_seeds(self):
        d = run_sweep(FLEET, ["default", "kai"], seeds=[1, 2, 3], rate=6, hours=2)
        self.assertEqual(d["mode"], "simulation-sweep")
        self.assertEqual([r["seed"] for r in d["per_seed"]], [1, 2, 3])
        for stack in ("default", "kai"):
            self.assertEqual(set(d["summary"][stack]), set(METRICS))
            s = d["summary"][stack]["makespan_h"]
            self.assertLessEqual(s["min"], s["mean"])
            self.assertLessEqual(s["mean"], s["max"])
        self.assertEqual(sum(d["cheapest_wins"].values()) >= 3, True)    # ties can credit several stacks

    def test_deterministic(self):
        a = run_sweep(FLEET, ["kai"], seeds=[5], rate=6, hours=2)
        self.assertEqual(a, run_sweep(FLEET, ["kai"], seeds=[5], rate=6, hours=2))

    def test_a_seed_on_which_no_job_arrives_is_refused(self):
        # At one job in two hours, three of these six traces are empty. Each counted as a run at $0.00 per useful GPU-hour
        # with fairness 0, a win for every stack, and pulled the means down.
        with self.assertRaisesRegex(ValueError, r"seed 2: no job arrives in 1 h at 0\.5 jobs/hour"):
            run_sweep(FLEET, ["default", "kai"], seeds=[1, 2, 3, 4, 5, 6], rate=0.5, hours=1)


class UnfinishedRunTests(unittest.TestCase):
    """On the 32-GPU lab at 5 jobs an hour, seed 10, default-binpack deadlocks 12.8 h in with 5 of 44 jobs unfinished; the
    stacks that finish take 35 to 42 h. The sweep read the early stop as the shortest makespan and the lowest cost per
    useful GPU-hour, counted the seed as a win, and said nowhere that the stack had not finished."""

    @classmethod
    def setUpClass(cls):
        from pathlib import Path

        from gpu_sched_bench.fleet import load
        cls.lab = load(Path(__file__).resolve().parents[1] / "fleets/lab-32.yaml")
        cls.stacks = ["default", "default-binpack", "kai"]
        cls.sweep = run_sweep(cls.lab, cls.stacks, seeds=[9, 10], rate=5, hours=8)

    def test_the_sweep_says_which_stack_left_jobs_unfinished_on_which_seed(self):
        self.assertEqual(self.sweep["unfinished_seeds"], {"default-binpack": [10]})
        by_seed = {row["seed"]: row for row in self.sweep["per_seed"]}
        self.assertEqual(by_seed[10]["unfinished"], {"default-binpack": 5})
        self.assertNotIn("unfinished", by_seed[9])

    def test_a_run_that_stopped_early_is_not_the_cheapest_of_its_seed(self):
        row = next(r for r in self.sweep["per_seed"] if r["seed"] == 10)["stacks"]
        self.assertLess(row["default-binpack"]["cost_per_useful_gpu_h"], row["kai"]["cost_per_useful_gpu_h"])   # as read
        alone = run_sweep(self.lab, self.stacks, seeds=[10], rate=5, hours=8)
        self.assertEqual(alone["cheapest_wins"], {"default": 0, "default-binpack": 0, "kai": 1})

    def test_the_report_marks_no_best_for_it_and_says_why(self):
        from gpu_sched_bench.report import to_markdown
        md = to_markdown(run_sweep(self.lab, self.stacks, seeds=[10], rate=5, hours=8))
        rows = {line.split(" <sub>")[0].strip("| "): line.split(" | ") for line in md.splitlines() if "<sub>" in line}
        for label in ("Makespan (h)", "Cost per useful GPU-hour", "Queue wait p95 (min)"):
            with self.subTest(row=label):
                self.assertNotIn("**", rows[label][2])            # default-binpack's cell
                self.assertIn("**", rows[label][3])               # kai, the best of those that finished
        self.assertIn("> **default-binpack** left jobs unfinished on 1 of 1 traces (seed 10)", md)

    def test_a_sweep_in_which_every_run_finished_reads_as_before(self):
        d = run_sweep(FLEET, ["default", "kai"], seeds=[1, 2], rate=6, hours=2)
        self.assertNotIn("unfinished_seeds", d)
        self.assertTrue(all("unfinished" not in row for row in d["per_seed"]))

    def test_a_load_curve_carries_it_per_rate(self):
        from gpu_sched_bench.report import to_markdown
        from gpu_sched_bench.sweep import load_curve
        curve = load_curve(self.lab, self.stacks, seeds=[10], rates=[2.5, 5], hours=8)
        self.assertNotIn("unfinished_seeds", curve["points"][0])
        self.assertEqual(curve["points"][1]["unfinished_seeds"], {"default-binpack": [10]})
        self.assertIn("> At 5 jobs/hour **default-binpack** left jobs unfinished on 1 of 1 traces (seed 10)", to_markdown(curve))


class SweepCliTests(unittest.TestCase):
    def test_seed_parsing(self):
        from gpu_sched_bench.cli import parse_seeds
        self.assertEqual(parse_seeds("1-3,7, 2"), [1, 2, 3, 7])
        for bad in ("", "5-3", "x"):
            with self.assertRaises(ValueError):
                parse_seeds(bad)

    def test_cli(self):
        import io
        import json
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        fleet = str(Path(__file__).resolve().parents[1] / "fleets/lab-32.yaml")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["sweep", "--fleet", fleet, "--seeds", "1-2", "--rate", "3", "--hours", "2",
                                   "--stacks", "default,volcano"]), 0)
        self.assertEqual(json.loads(buf.getvalue())["seeds"], [1, 2])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["sweep", "--fleet", fleet, "--stacks", "slurm"]), 2)

    def test_a_stack_named_twice_counts_once(self):
        import io
        import json
        from contextlib import redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        fleet = str(Path(__file__).resolve().parents[1] / "fleets/lab-32.yaml")
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["sweep", "--fleet", fleet, "--seeds", "1-3", "--rate", "4", "--hours", "2",
                                   "--stacks", "kai,kai"]), 0)
        self.assertEqual(json.loads(buf.getvalue())["cheapest_wins"], {"kai": 3})      # it won 6 of 3 seeds

    def test_a_list_that_names_nothing_is_refused(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        root = Path(__file__).resolve().parents[1]
        fleet, trace = str(root / "fleets/lab-32.yaml"), str(root / "traces/lab-32-smoke.jsonl")
        # `--stacks "$STACK"` with STACK unset, for one: it wrote a results file with no stacks in it and exited 0.
        for argv, message in ((["simulate", "--fleet", fleet, "--trace", trace, "--stacks", ""], "no stacks given"),
                              (["sweep", "--fleet", fleet, "--seeds", "1", "--stacks", " , "], "no stacks given"),
                              (["sweep", "--fleet", fleet, "--seeds", "1", "--rates", ","], "--rates: no rates given"),
                              (["sweep", "--fleet", fleet, "--seeds", "1", "--rates", ""], "--rates: no rates given")):
            err = io.StringIO()
            with self.subTest(argv=argv[-2:]), redirect_stderr(err), redirect_stdout(io.StringIO()):
                self.assertEqual(main(argv), 2)
                self.assertIn(message, err.getvalue())


class SweepReportTests(unittest.TestCase):
    def test_markdown(self):
        from gpu_sched_bench.report import to_markdown
        md = to_markdown(run_sweep(FLEET, ["default", "kai"], seeds=[1, 2], rate=6, hours=2))
        self.assertIn("2 seeded traces", md)
        self.assertIn("| Metric | default | kai |", md)
        self.assertIn(" ± ", md)
        self.assertIn("/2 seeds", md)


class LoadCurveTests(unittest.TestCase):
    def test_points_per_rate_and_markdown(self):
        from gpu_sched_bench.report import to_markdown
        from gpu_sched_bench.sweep import load_curve
        curve = load_curve(FLEET, ["default", "kai"], seeds=[1, 2], rates=[3, 9], hours=2)
        self.assertEqual([p["rate_per_hour"] for p in curve["points"]], [3, 9])
        busy, quiet = curve["points"][1]["summary"]["default"], curve["points"][0]["summary"]["default"]
        self.assertGreaterEqual(busy["queue_wait_p95_min"], quiet["queue_wait_p95_min"])   # busier fleet, longer waits
        md = to_markdown(curve)
        self.assertIn("load curve", md)
        self.assertIn("| Jobs/hour | default | kai |", md)
