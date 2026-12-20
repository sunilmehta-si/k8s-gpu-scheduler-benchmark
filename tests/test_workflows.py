import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def test_the_cluster_runs_the_pinned_kind_and_kubernetes(self):
        steps = yaml.safe_load((ROOT / ".github/workflows/cluster.yml").read_text())["jobs"]["run"]["steps"]
        load = next(i for i, s in enumerate(steps) if "cluster/versions.env" in s.get("run", ""))
        self.assertIn("$GITHUB_ENV", steps[load]["run"])
        kind = next(i for i, s in enumerate(steps) if s.get("uses", "").startswith("helm/kind-action@"))
        self.assertLess(load, kind)                                   # the pins are in env before kind starts
        self.assertEqual(steps[kind]["with"]["version"], "${{ env.KIND_VERSION }}")
        self.assertEqual(steps[kind]["with"]["node_image"], "${{ env.KIND_NODE_IMAGE }}")

    def test_every_action_is_pinned_to_a_commit(self):
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for job in yaml.safe_load(path.read_text())["jobs"].values():
                for step in job.get("steps", []):
                    if "uses" in step:
                        with self.subTest(workflow=path.name, uses=step["uses"]):
                            self.assertRegex(step["uses"], r"@[0-9a-f]{40}$")

    def test_pull_requests_are_reviewed_with_a_token_that_can_only_comment(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/code-review.yml").read_text())
        self.assertEqual(flow["permissions"], {"contents": "read"})
        job = flow["jobs"]["review"]
        self.assertEqual(job["permissions"], {"contents": "read", "pull-requests": "write"})
        checkout, review = job["steps"]
        self.assertFalse(checkout["with"]["persist-credentials"])           # the token stays out of .git/config
        self.assertTrue(review["uses"].startswith("sunilmehta-si/agentic-code-review-tool@"))
        self.assertEqual(review["with"]["fail-on"], "high")

    def test_ci_reports_pin_drift_without_failing_on_it(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        self.assertIn("cron", flow[True]["schedule"][0])                  # the drift report refreshes weekly
        job = flow["jobs"]["versions"]
        self.assertTrue(job["continue-on-error"])
        step = job["steps"][-1]
        self.assertEqual(step["run"], 'gsb versions -o "$GITHUB_STEP_SUMMARY"')      # not --strict
        self.assertEqual(step["env"], {"GH_TOKEN": "${{ github.token }}"})

    def test_a_dispatch_can_repeat_every_stack_and_gsb_repeats_reads_each_repeat_as_a_run(self):
        import subprocess
        import tempfile

        from gpu_sched_bench import repeats
        flow = yaml.safe_load((ROOT / ".github/workflows/cluster.yml").read_text())
        self.assertEqual(flow[True]["workflow_dispatch"]["inputs"]["repeats"]["default"], 1)
        run = flow["jobs"]["run"]
        self.assertEqual(run["needs"], "plan")
        self.assertEqual(run["strategy"]["matrix"]["repeat"], "${{ fromJSON(needs.plan.outputs.repeats) }}")
        self.assertEqual(len(run["strategy"]["matrix"]["stack"]) * 30, 210)        # under GitHub's 256-job matrix limit
        plan = flow["jobs"]["plan"]["steps"][0]["run"]
        for given, out in (("1", "[1]"), ("3", "[1,2,3]"), ("30", "[" + ",".join(map(str, range(1, 31))) + "]"),
                           ("0", None), ("31", None), ("2.5", None), ("x", None)):
            with self.subTest(repeats=given), tempfile.NamedTemporaryFile("r") as f:
                proc = subprocess.run(["bash", "-c", plan], env={"REPEATS": given, "GITHUB_OUTPUT": f.name,
                                                                 "PATH": "/usr/bin:/bin"}, capture_output=True)
                self.assertEqual(proc.returncode == 0, out is not None, proc.stdout)
                if out:
                    self.assertEqual(f.read().strip(), f"repeats={out}")
        upload = next(s for s in run["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
        name = upload["with"]["name"]
        self.assertEqual(name, "cluster-${{ matrix.stack }}${{ matrix.repeat > 1 && format('-r{0}', matrix.repeat) || '' }}")
        root = Path("/runs")
        self.assertEqual(repeats.run_label(root, root / "9/cluster-kai/cluster-kai.json"), "9")
        self.assertEqual(repeats.run_label(root, root / "9/cluster-kai-r7/cluster-kai.json"), "9-r7")

    def test_the_evidence_keeps_the_log_of_every_scheduler_under_test(self):
        # The gsb-binpack scheduler (default-binpack, kueue-binpack) and the default kube-scheduler, a static pod, had no
        # log in any run's evidence: the step kept only Deployments named sched, manager or controller.
        import subprocess
        import tempfile

        from gpu_sched_bench.manifests import BINPACK_SCHEDULER
        step = next(s for s in yaml.safe_load((ROOT / ".github/workflows/cluster.yml").read_text())["jobs"]["run"]["steps"]
                    if s.get("name") == "Keep the raw evidence")
        deploys = {"kube-system": ["coredns", "kwok-controller", BINPACK_SCHEDULER], "kueue-system": ["kueue-controller-manager"],
                   "volcano-system": ["volcano-scheduler", "volcano-controllers"], "kai-scheduler": ["kai-scheduler-default"]}
        cases = "\n".join(f'  "{ns} get") printf "deployment.apps/%s\\n" {" ".join(names)} ;;' for ns, names in deploys.items())
        kubectl = f"""#!/bin/bash
args="$*"
case "$2 $3" in
{cases}
esac
case "$args" in *" logs "*) echo "log of $args" ;; esac
"""
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "bin").mkdir()
            Path(tmp, "bin/kubectl").write_text(kubectl)
            Path(tmp, "bin/kubectl").chmod(0o755)
            env = {"PATH": f"{tmp}/bin:/usr/bin:/bin", "STACK": "default-binpack"}
            subprocess.run(["bash", "-c", step["run"]], cwd=tmp, env=env, check=True, capture_output=True)
            kept = sorted(p.name for p in Path(tmp, "evidence").glob("*.log"))
        for log in (f"kube-system-{BINPACK_SCHEDULER}.log", "kube-system-kube-scheduler.log", "kube-system-kwok-controller.log",
                    "kueue-system-kueue-controller-manager.log", "volcano-system-volcano-scheduler.log",
                    "kai-scheduler-kai-scheduler-default.log"):
            self.assertIn(log, kept)
        self.assertNotIn("kube-system-coredns.log", kept)

    def test_the_cluster_runner_is_pinned_not_latest(self):
        flow = yaml.safe_load((ROOT / ".github/workflows/cluster.yml").read_text())
        for name, job in flow["jobs"].items():
            self.assertNotIn("latest", str(job["runs-on"]), name)


class PythonVersionTests(unittest.TestCase):
    def test_the_tests_run_on_the_oldest_supported_python_and_the_newest_two(self):
        # tomllib is not in Python 3.10, which this suite also runs on
        oldest = re.search(r'requires-python = ">=([\d.]+)"', (ROOT / "pyproject.toml").read_text())[1]
        matrix = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["test"]["strategy"]["matrix"]
        self.assertEqual(matrix["python"][0], oldest)
        self.assertEqual(matrix["python"][-2:], ["3.14", "3.15"])
