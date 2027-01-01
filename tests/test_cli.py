import io
import unittest
from contextlib import redirect_stdout

from gpu_sched_bench import __version__
from gpu_sched_bench.cli import main


class CliTests(unittest.TestCase):
    def test_version(self):
        buf = io.StringIO()
        with redirect_stdout(buf), self.assertRaises(SystemExit) as exit_:
            main(["--version"])
        self.assertEqual(exit_.exception.code, 0)
        self.assertIn(__version__, buf.getvalue())

    def test_help_without_command(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([]), 0)

    def test_rates_windows_speedups_and_timeouts_must_be_finite_and_above_zero(self):
        import io as _io
        from contextlib import redirect_stderr
        # A negative rate made trace generate loop until memory ran out; inf and nan never ended either.
        bad = [["trace", "generate", "--fleet", "fleets/lab-32.yaml", "--rate", v] for v in ("0", "-3", "inf", "nan", "x")]
        bad += [["trace", "generate", "--fleet", "fleets/lab-32.yaml", "--hours", v] for v in ("nan", "inf", "-1")]
        bad += [["trace", "generate", "--fleet", "fleets/lab-32.yaml", "--max-job-share", v] for v in ("-1", "0", "1.5")]
        bad += [["sweep", "--fleet", "fleets/lab-32.yaml", "--seeds", "1", "--rate", "-1"],
                ["sweep", "--fleet", "fleets/lab-32.yaml", "--seeds", "1", "--hours", "-1"],
                ["manifests", "--stack", "kai", "--fleet", "fleets/lab-32.yaml", "--trace", "traces/lab-32-smoke.jsonl",
                 "--speedup", "nan"],
                ["cluster", "run", "--stack", "kai", "--fleet", "fleets/lab-32.yaml", "--trace",
                 "traces/lab-32-smoke.jsonl", "--speedup", "0"],
                ["cluster", "run", "--stack", "kai", "--fleet", "fleets/lab-32.yaml", "--trace",
                 "traces/lab-32-smoke.jsonl", "--timeout", "-5"]]
        for argv in bad:
            with self.subTest(argv=" ".join(argv[-2:])), redirect_stderr(_io.StringIO()), self.assertRaises(SystemExit) as e:
                main(argv)
            self.assertEqual(e.exception.code, 2)
        err = _io.StringIO()
        with redirect_stderr(err), redirect_stdout(_io.StringIO()):
            self.assertEqual(main(["sweep", "--fleet", "fleets/lab-32.yaml", "--seeds", "1", "--rates", "8,-2"]), 2)
        self.assertIn("--rates", err.getvalue())

    def test_a_json_file_that_is_not_a_results_object_is_refused(self):
        import io as _io
        import tempfile
        from contextlib import redirect_stderr
        from pathlib import Path
        # `gsb versions --json` writes a list, and null is JSON too: each of these was a traceback.
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("[]", "null", "3"):
                path = Path(tmp) / "not-results.json"
                path.write_text(text)
                run = Path(tmp) / "runs/1/cluster-kai/cluster-kai.json"
                run.parent.mkdir(parents=True, exist_ok=True)
                run.write_text(text)
                for argv in (["report", str(path)], ["chart", str(path), "-o", str(Path(tmp) / "c.svg")],
                             ["timeline", str(path), "--stack", "kai"], ["compare", str(path), str(path)],
                             ["compare", "results/lab-32.json", str(path)], ["repeats", str(Path(tmp) / "runs")]):
                    err = _io.StringIO()
                    with self.subTest(command=argv[0], text=text), redirect_stderr(err), redirect_stdout(_io.StringIO()):
                        self.assertEqual(main(argv), 2)
                        self.assertIn("not a results file", err.getvalue())
            self.assertFalse((Path(tmp) / "c.svg").exists())

    def test_a_results_file_that_cannot_be_used_is_named_with_what_is_wrong(self):
        import io as _io
        import tempfile
        from contextlib import redirect_stderr
        from pathlib import Path
        # A sweep has no stacks: gsb chart answered "gsb: 'stacks'". A file cut in half gave the position of the JSON error
        # and, of the several files gsb report takes, not which; a null where the stacks belong was a traceback.
        with tempfile.TemporaryDirectory() as tmp:
            cut, null, empty = (Path(tmp) / f"{name}.json" for name in ("cut", "null", "empty"))
            cut.write_text('{"mode": "simul')
            null.write_text('{"mode": "simulation", "stacks": null}')
            empty.write_text('{"mode": "simulation", "stacks": {"kai": null}}')
            sweep = "results/sweep-mixed-256.json"
            chart, line = ["-o", str(Path(tmp) / "c.svg")], ["--stack", "kai"]
            for argv, path, message in (
                    (["chart", sweep, *chart], sweep, "a sweep"), (["timeline", sweep, *line], sweep, "a sweep"),
                    (["report", "results/lab-32.json", str(cut)], cut, "is not valid JSON"),
                    (["compare", "results/cluster/model-kai.json", str(cut)], cut, "is not valid JSON"),
                    (["report", str(null)], null, "no stacks"), (["chart", str(null), *chart], null, "no stacks"),
                    (["timeline", str(null), *line], null, "no stacks"), (["compare", str(null), str(null)], null, "no stacks"),
                    (["timeline", str(empty), *line], empty, "no stacks"), (["report", str(empty)], empty, "no stacks")):
                err = _io.StringIO()
                with self.subTest(argv=" ".join(argv[:2])), redirect_stderr(err), redirect_stdout(_io.StringIO()):
                    self.assertEqual(main(argv), 2)
                    self.assertIn(str(path), err.getvalue())
                    self.assertIn(message, err.getvalue())
            with redirect_stdout(_io.StringIO()) as out:
                self.assertEqual(main(["report", sweep]), 0)                    # the one command that renders a sweep
            self.assertIn("seeded traces", out.getvalue())

    def test_a_fleet_or_trace_that_is_not_text_is_refused_by_every_command(self):
        import gzip
        import io as _io
        import tempfile
        from contextlib import redirect_stderr
        from pathlib import Path
        # A gzipped trace, say: trace stats refused it, while simulate and ablate ended in a UnicodeDecodeError.
        with tempfile.TemporaryDirectory() as tmp:
            packed = Path(tmp) / "trace.jsonl.gz"
            packed.write_bytes(gzip.compress(Path("traces/lab-32-smoke.jsonl").read_bytes()))
            fleet, trace = "fleets/lab-32.yaml", "traces/lab-32-smoke.jsonl"
            for argv in (["simulate", "--fleet", fleet, "--trace", str(packed)],
                         ["ablate", "--fleet", fleet, "--trace", str(packed)],
                         ["manifests", "--stack", "kai", "--fleet", fleet, "--trace", str(packed)],
                         ["trace", "stats", str(packed)],
                         ["simulate", "--fleet", str(packed), "--trace", trace],
                         ["fleet", "summary", str(packed)],
                         ["sweep", "--fleet", str(packed), "--seeds", "1"],
                         ["trace", "generate", "--fleet", str(packed)]):
                err = _io.StringIO()
                with self.subTest(argv=" ".join(argv[:4])), redirect_stderr(err), redirect_stdout(_io.StringIO()):
                    self.assertEqual(main(argv), 2)
                    self.assertIn("is not UTF-8 text", err.getvalue())

    def test_generate_refuses_a_rate_or_window_that_never_ends(self):
        from gpu_sched_bench.generate import TraceSpec, generate
        for spec in (TraceSpec(jobs_per_hour=-3), TraceSpec(jobs_per_hour=0), TraceSpec(jobs_per_hour=float("inf")),
                     TraceSpec(hours=float("nan")), TraceSpec(hours=float("inf")), TraceSpec(hours=0)):
            with self.subTest(spec=(spec.jobs_per_hour, spec.hours)), self.assertRaises(ValueError):
                generate(spec)

    def test_files_are_utf_8_whatever_the_locale(self):
        import os
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        # A sweep report holds "±" and "–", and an SVG with no encoding line is UTF-8 by definition. Written in the
        # locale's encoding, they were mojibake on Windows, and a traceback in a Latin-1 locale, which has no "–".
        # Python reports every open() that leaves the encoding to the locale when asked to.
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / "runs/1/cluster-kai"
            runs.mkdir(parents=True)
            (runs / "cluster-kai.json").write_text(Path("results/cluster/cluster-kai.json").read_text())
            for argv in (["report", "results/sweep-mixed-256.json", "-o", f"{tmp}/r.md"],
                         ["chart", "results/lab-32.json", "--title", "32 GPUs – été", "-o", f"{tmp}/c.svg"],
                         ["repeats", f"{tmp}/runs", "-o", f"{tmp}/r.json"]):
                proc = subprocess.run([sys.executable, "-X", "warn_default_encoding", "-W", "error::EncodingWarning",
                                       "-m", "gpu_sched_bench", *argv],
                                      capture_output=True, text=True, env={**os.environ, "PYTHONUTF8": "0"})
                with self.subTest(command=argv[0]):
                    self.assertEqual(proc.returncode, 0, proc.stderr[-300:])
            self.assertIn("±", (Path(tmp) / "r.md").read_bytes().decode("utf-8"))
            self.assertIn("32 GPUs – été", (Path(tmp) / "c.svg").read_bytes().decode("utf-8"))


class OutputFileTests(unittest.TestCase):
    """Every command that writes a file wrote it with no error handling: a directory that is not there, or one that may
    not be written, ended in a traceback after the work was done."""

    FLEET, TRACE = "fleets/lab-32.yaml", "traces/lab-32-smoke.jsonl"

    def run_cli(self, argv):
        import io as _io
        from contextlib import redirect_stderr
        out, err = _io.StringIO(), _io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_an_output_file_that_cannot_be_written_is_an_error_not_a_traceback(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "no-such-directory" / "out")
            runs = Path(tmp) / "runs/1/cluster-kai"
            runs.mkdir(parents=True)
            (runs / "cluster-kai.json").write_text(Path("results/cluster/cluster-kai.json").read_text())
            commands = [["simulate", "--fleet", self.FLEET, "--trace", self.TRACE, "--stacks", "kai", "-o", missing],
                        ["ablate", "--fleet", self.FLEET, "--trace", self.TRACE, "-o", missing],
                        ["sweep", "--fleet", self.FLEET, "--seeds", "1", "--hours", "1", "--stacks", "kai", "-o", missing],
                        ["trace", "generate", "--fleet", self.FLEET, "--hours", "1", "-o", missing],
                        ["report", "results/lab-32.json", "-o", missing],
                        ["chart", "results/lab-32.json", "-o", missing],
                        ["repeats", str(Path(tmp) / "runs"), "-o", missing],
                        ["repeats", str(Path(tmp) / "runs"), "--markdown", missing]]
            for argv in commands:
                with self.subTest(command=" ".join(argv[:2])):
                    code, _, err = self.run_cli(argv)
                    self.assertEqual(code, 2)
                    self.assertIn(f"gsb: cannot write {missing}: No such file or directory", err)
            self.assertEqual(self.run_cli(["simulate", "--fleet", self.FLEET, "--trace", self.TRACE, "-o", tmp])[0], 2)

    def test_versions_reports_an_output_it_cannot_write(self):
        import tempfile
        from datetime import date
        from pathlib import Path
        from unittest import mock

        from gpu_sched_bench import versions
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "no-such-directory" / "out")
            for flag in ("--json", "--output"):
                with self.subTest(flag=flag), \
                        mock.patch.object(versions, "github_latest", return_value=versions.Release("v0.0.1", date(2026, 1, 1))), \
                        mock.patch.object(versions, "github_stable", return_value=[]), \
                        mock.patch.object(versions, "github_release_body",
                                          return_value=versions.read_pins()["KIND_NODE_IMAGE"]):
                    code, _, err = self.run_cli(["versions", flag, missing])
                    self.assertEqual(code, 2)
                    self.assertIn(f"gsb: cannot write {missing}", err)

    def test_a_cluster_run_whose_output_cannot_be_written_prints_its_results_instead_of_losing_them(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest import mock

        from gpu_sched_bench.cluster import kube

        class Kind(kube.FakeKubectl):
            def __init__(self, context=None):
                super().__init__()

            def current_context(self):
                return "kind-gsb"

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(kube, "Kubectl", Kind):
            missing = str(Path(tmp) / "no-such-directory" / "cluster-kai.json")
            code, out, err = self.run_cli(["cluster", "run", "--stack", "kai", "--fleet", self.FLEET, "--trace", self.TRACE,
                                           "--timeout", "0", "--speedup", "1000000", "-o", missing])
        self.assertEqual(code, 2)
        self.assertIn(f"gsb: cannot write {missing}: No such file or directory", err)
        self.assertIn("standard output", err)
        self.assertEqual(json.loads(out)["mode"], "cluster")              # the run is not lost with the file
