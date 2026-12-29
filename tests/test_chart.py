import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from gpu_sched_bench.chart import svg

ROOT = Path(__file__).resolve().parents[1]


class ChartTests(unittest.TestCase):
    def test_valid_accessible_svg_with_one_bar_per_stack_and_panel(self):
        data = json.loads((ROOT / "results/mixed-256.json").read_text())
        root = ET.fromstring(svg(data))
        ns = "{http://www.w3.org/2000/svg}"
        self.assertEqual(root.get("role"), "img")
        self.assertIn("mixed-256", root.find(f"{ns}title").text)
        bars = root.findall(f"{ns}rect")
        self.assertEqual(len(bars), 3 * 4)                       # three panels x four stacks
        # all four stacks tie on cost and on time to finish on this trace, so neither panel has a winner;
        # kai alone is best on queue wait
        self.assertEqual(sum(1 for b in bars if b.get("class") == "best"), 0 + 0 + 1)
        self.assertIn("prefers-color-scheme: dark", root.find(f"{ns}style").text)

    def test_a_stack_that_left_jobs_unfinished_is_never_the_green_bar(self):
        # Deadlocked at once, the default stack "finished" in 0.0 h and was drawn as the best time to finish all work.
        from gpu_sched_bench import results
        from gpu_sched_bench.fleet import parse
        from gpu_sched_bench.trace import Job
        fleet = parse({"name": "t", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8, "price_per_gpu_hour": 2.0}]})
        jobs = [Job("g1", 0, "a", "training", 2, 8, 600, 0, True), Job("g2", 0, "b", "training", 2, 8, 600, 0, True),
                Job("nb", 700, "a", "notebook", 1, 1, 600)]
        doc = results.run(fleet, jobs, ["default", "kueue", "kai"], "none")
        self.assertEqual(doc["stacks"]["default"]["jobs_finished"], 0)
        self.assertLess(doc["stacks"]["default"]["makespan_h"], doc["stacks"]["kai"]["makespan_h"])
        root = ET.fromstring(svg(doc))
        ns = "{http://www.w3.org/2000/svg}"
        bars = root.findall(f"{ns}rect")
        self.assertEqual([b.get("class") for b in bars[0::3]], ["b"] * 3)      # the default stack's bar in each panel
        self.assertIn("Not ranked, for leaving jobs unfinished: default.", root.find(f"{ns}desc").text)
        done = json.loads((ROOT / "results/mixed-256.json").read_text())
        self.assertNotIn("Not ranked", ET.fromstring(svg(done)).find(f"{ns}desc").text)

    def test_a_long_stack_name_has_room_left_of_its_bar(self):
        # The names end at a fixed 82 px: "volcano-binpack" and the steps of gsb ablate began left of the picture and lost
        # their first letters ("GPU spread only" read "PU spread only").
        data = json.loads((ROOT / "results/lab-32.json").read_text())
        plain = svg(data)
        stack = data["stacks"]["kai"]
        data["stacks"] = {"kai": stack, "volcano-binpack": stack, "3 + gang, binpack": stack}
        root = ET.fromstring(svg(data))
        ns = "{http://www.w3.org/2000/svg}"
        for label in (t for t in root.findall(f"{ns}text") if t.get("text-anchor") == "end"):
            with self.subTest(label=label.text):                          # 12 px letters are about 6.5 px wide
                self.assertGreaterEqual(float(label.get("x")), 6.5 * len(label.text))
        widest = max(float(b.get("x")) + float(b.get("width")) for b in root.findall(f"{ns}rect"))
        self.assertGreaterEqual(float(root.get("width")) - widest, 560 - 90 - 330)         # room for the value, as before
        self.assertEqual(plain, (ROOT / "results/lab-32.svg").read_text().replace(
            "32-GPU lab, 26 jobs (reference simulation)", "lab-32: 26 jobs on 32 GPUs (simulation)"))

    def test_cli(self):
        import tempfile

        from gpu_sched_bench.cli import main
        out = Path(tempfile.mkdtemp()) / "c.svg"
        self.assertEqual(main(["chart", str(ROOT / "results/lab-32.json"), "-o", str(out), "--title", "Lab"]), 0)
        self.assertIn("<title id=\"title\">Lab</title>", out.read_text())
