import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from gpu_sched_bench.cli import main
from gpu_sched_bench.report import _row, to_markdown

ROOT = Path(__file__).resolve().parents[1]


class ReportTests(unittest.TestCase):
    def test_best_value_is_bold_in_the_right_direction(self):
        stacks = {"a": {"x": 0.5, "jobs": 1}, "b": {"x": 0.9, "jobs": 1}}
        self.assertEqual(_row("X", ("x",), True, lambda v, m: str(v), stacks), "| X <sub>higher is better</sub> | 0.5 | **0.9** |")
        self.assertEqual(_row("X", ("x",), False, lambda v, m: str(v), stacks), "| X <sub>lower is better</sub> | **0.5** | 0.9 |")
        tie = {"a": {"x": 1}, "b": {"x": 1}}
        self.assertNotIn("**", _row("X", ("x",), True, lambda v, m: str(v), tie))   # nothing to highlight

    def test_a_stack_that_left_jobs_unfinished_is_not_the_best_at_anything_but_finishing(self):
        # Two gangs that each need both nodes: pod by pod, the default stack gives each one node and nothing ever runs.
        # It stopped at 0.0 h having spent $0, and the report put both in bold as the best time and the lowest cost.
        from gpu_sched_bench import results
        from gpu_sched_bench.fleet import parse
        from gpu_sched_bench.trace import Job
        fleet = parse({"name": "t", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8, "price_per_gpu_hour": 2.0}]})
        jobs = [Job("g1", 0, "a", "training", 2, 8, 600, 0, True), Job("g2", 0, "b", "training", 2, 8, 600, 0, True)]
        doc = results.run(fleet, jobs, ["default", "kueue", "kai"], "none")
        self.assertEqual([doc["stacks"][s]["jobs_finished"] for s in ("default", "kueue", "kai")], [0, 2, 2])
        rows = {line.split(" <sub>")[0].strip("| "): line for line in to_markdown(doc).splitlines() if "<sub>" in line}
        self.assertEqual(rows["Jobs finished"].split(" | ")[1:], ["0/2", "**2/2**", "**2/2** |"])
        for label in ("Makespan (h)", "Fleet cost until the last job finished", "GPU-h idle while work waited",
                      "Idle GPUs too small for waiting work"):
            with self.subTest(row=label):
                self.assertNotIn("**", rows[label].split(" | ")[1])        # the default stack's cell
        # among the stacks that finished, the best is still marked
        stacks = {"a": {"x": 1.0, "jobs": 2, "jobs_finished": 1}, "b": {"x": 3.0, "jobs": 2, "jobs_finished": 2},
                  "c": {"x": 4.0, "jobs": 2, "jobs_finished": 2}}
        self.assertEqual(_row("X", ("x",), False, lambda v, m: str(v), stacks), "| X <sub>lower is better</sub> | 1.0 | **3.0** | 4.0 |")

    def test_report_from_a_real_run(self):
        out = Path(tempfile.mkdtemp()) / "r.json"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            main(["simulate", "--fleet", str(ROOT / "fleets/lab-32.yaml"), "--trace", str(ROOT / "traces/lab-32-8h.jsonl"),
                  "-o", str(out)])
        md = to_markdown(json.loads(out.read_text()))
        self.assertIn("| Metric | default | kueue | volcano | kai |", md)
        self.assertIn("Reference simulation", md)
        self.assertIn("**Queue wait p95 by team (min)**", md)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main(["report", str(out)]), 0)
        self.assertEqual(buf.getvalue(), md)
