import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gpu_sched_bench.cluster.kube import FakeKubectl, KubeError, Kubectl, require_kind

ROOT = Path(__file__).resolve().parents[1]


class KubectlTests(unittest.TestCase):
    def test_context_and_server_side_apply(self):
        done = subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
        with mock.patch("subprocess.run", return_value=done) as run:
            Kubectl(context="kind-gsb").apply("kind: Namespace\n", server_side=True)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["kubectl", "--context", "kind-gsb", "apply", "-f", "-", "--server-side", "--force-conflicts"])
        self.assertEqual(kwargs["input"], "kind: Namespace\n")

    def test_errors_are_clear(self):
        failed = subprocess.CompletedProcess([], 1, stdout="", stderr="error: no matching resources")
        with mock.patch("subprocess.run", return_value=failed), self.assertRaisesRegex(KubeError, "no matching resources"):
            Kubectl().get_json("pods", "-A")
        with mock.patch("subprocess.run", side_effect=FileNotFoundError), self.assertRaisesRegex(KubeError, "not found"):
            Kubectl().run("version")
        bad_json = subprocess.CompletedProcess([], 0, stdout="not json", stderr="")
        with mock.patch("subprocess.run", return_value=bad_json), self.assertRaisesRegex(KubeError, "invalid JSON"):
            Kubectl().get_json("pods")

    def test_fake_records_and_answers(self):
        fake = FakeKubectl({"pods": {"items": [{"metadata": {"name": "p"}}]}})
        fake.apply("a")
        self.assertEqual(fake.applied, ["a"])
        self.assertEqual(fake.get_json("pods", "-A")["items"][0]["metadata"]["name"], "p")
        self.assertEqual(fake.get_json("nodes"), {"items": []})


class KindOnlyTests(unittest.TestCase):
    """gsb cluster run must not put fake GPU nodes on whatever cluster kubectl happens to point at."""

    def fake_kubectl(self, directory, context):
        log = Path(directory) / "calls"
        script = Path(directory) / "kubectl"
        script.write_text(f"#!/bin/sh\necho \"$*\" >> {log}\n"
                          f"[ \"$1 $2\" = \"config current-context\" ] && echo {context}\n"
                          "case \"$*\" in *\"get pods\"*) echo '{\"items\": []}' ;; esac\nexit 0\n")     # no earlier run
        script.chmod(0o755)
        return log

    def run_cli(self, directory, *extra):
        env = {**os.environ, "PATH": f"{directory}{os.pathsep}{os.environ['PATH']}"}
        args = [sys.executable, "-m", "gpu_sched_bench", "cluster", "run", "--stack", "kai", "--fleet",
                "fleets/lab-32.yaml", "--trace", "traces/lab-32-smoke.jsonl", "--timeout", "0", "--speedup", "1000000", *extra]
        return subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)

    def test_refuses_a_context_that_is_not_kind_before_changing_anything(self):
        with tempfile.TemporaryDirectory() as d:
            log = self.fake_kubectl(d, "gke_prod_europe-west4_main")
            out = self.run_cli(d)
            self.assertEqual(out.returncode, 2)
            self.assertIn("is not a kind cluster", out.stderr)
            self.assertEqual(log.read_text().split("\n")[:-1], ["config current-context"])   # nothing applied
            out = self.run_cli(d, "--context", "gke_prod_europe-west4_main")
            self.assertEqual(out.returncode, 2)
            self.assertEqual(log.read_text().count("apply"), 0)

    def test_runs_on_kind_or_when_allowed(self):
        for context, extra in (("kind-gsb", ()), ("test-cluster", ("--allow-any-context",))):
            with self.subTest(context=context), tempfile.TemporaryDirectory() as d:
                log = self.fake_kubectl(d, context)
                self.run_cli(d, *extra)
                self.assertIn("apply -f -", log.read_text())

    def test_a_context_switched_during_the_run_does_not_move_the_run(self):
        # A run lasts up to half an hour. Without --context every kubectl call used whatever context was current at that
        # moment, so `kubectl config use-context prod` in another terminal sent the remaining Jobs to prod.
        with tempfile.TemporaryDirectory() as d:
            log = self.fake_kubectl(d, "kind-gsb")
            self.run_cli(d)
            first, *rest = log.read_text().splitlines()
            self.assertEqual(first, "config current-context")
            self.assertTrue(rest)
            for call in rest:
                self.assertTrue(call.startswith("--context kind-gsb "), call)

    def test_require_kind(self):
        require_kind("kind-gsb")
        require_kind("prod", allow_any=True)
        for context in ("prod", "", "my-kind-gsb"):
            with self.subTest(context=context), self.assertRaises(KubeError):
                require_kind(context)
