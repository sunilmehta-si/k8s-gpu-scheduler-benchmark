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

    def test_generate_refuses_a_rate_or_window_that_never_ends(self):
        from gpu_sched_bench.generate import TraceSpec, generate
        for spec in (TraceSpec(jobs_per_hour=-3), TraceSpec(jobs_per_hour=0), TraceSpec(jobs_per_hour=float("inf")),
                     TraceSpec(hours=float("nan")), TraceSpec(hours=float("inf")), TraceSpec(hours=0)):
            with self.subTest(spec=(spec.jobs_per_hour, spec.hours)), self.assertRaises(ValueError):
                generate(spec)
