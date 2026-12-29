import json
import unittest

from gpu_sched_bench.trace import Job, TraceError, check_fits, dump, parse


def line(**over):
    base = {"id": "j1", "arrival_s": 0, "team": "a", "kind": "training", "replicas": 2, "gpus_per_replica": 8,
            "duration_s": 60}
    return json.dumps({**base, **over})


class TraceTests(unittest.TestCase):
    def test_round_trip_sorted_by_arrival(self):
        jobs = parse([line(id="late", arrival_s=10), "# comment", "", line(id="early", arrival_s=1, gang=True)])
        self.assertEqual([j.id for j in jobs], ["early", "late"])
        self.assertEqual(jobs[0].gpus, 16)
        self.assertEqual(jobs[0].gpu_seconds, 960)
        self.assertEqual(parse(dump(jobs).splitlines()), jobs)

    def test_mistakes_are_explained(self):
        cases = {
            "not valid JSON": "{oops",
            "missing team": json.dumps({k: v for k, v in json.loads(line()).items() if k != "team"}),
            "kind must be one of": line(kind="batch"),
            "replicas must be a positive integer": line(replicas=0),
            "duration_s must be a number > 0": line(duration_s=0),
            "unknown field": line(gpu=1),
            "arrival_s must be a number >= 0": line(arrival_s=True),
            "duration_s must be a number > 0": line(duration_s=True),
        }
        for message, text in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(TraceError, message):
                parse([text])
        with self.assertRaisesRegex(TraceError, "Duplicate job id"):
            parse([line(), line()])

    def test_replicas_must_fit_a_node(self):
        jobs = [Job("big", 0, "a", "training", 1, 16, 60)]
        with self.assertRaisesRegex(TraceError, "more GPUs per replica than any node has"):
            check_fits(jobs, 8)


class LineTests(unittest.TestCase):
    def test_only_a_line_break_ends_a_job(self):
        # JSON allows U+2028, U+2029 and U+0085 inside a string, and JavaScript's JSON.stringify writes them as they are.
        # str.splitlines breaks a line at each: such a trace was "line 1: not valid JSON (Unterminated string)".
        import tempfile
        from pathlib import Path

        from gpu_sched_bench.trace import load
        for char in ("\u2028", "\u2029", "\x85"):
            text = json.dumps({**json.loads(line(id="a")), "model": f"chat{char}api"}, ensure_ascii=False)
            with self.subTest(char=ascii(char)), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "t.jsonl"
                path.write_bytes((text + "\r\n" + line(id="b") + "\r\n").encode("utf-8"))
                self.assertEqual([(j.id, j.model) for j in load(path)], [("a", f"chat{char}api"), ("b", "")])


class NonFiniteTimesTests(unittest.TestCase):
    def test_nan_and_infinity_are_not_times(self):
        # Python's json reads these literals; a NaN arrival would make the sort by arrival meaningless.
        for field, literal in (("arrival_s", "NaN"), ("arrival_s", "Infinity"), ("duration_s", "NaN"),
                               ("duration_s", "Infinity")):
            text = line(**{field: 7}).replace(f'"{field}": 7', f'"{field}": {literal}')
            with self.subTest(field=field, literal=literal), self.assertRaisesRegex(TraceError, field):
                parse([text])


    def test_an_integer_too_large_for_a_float_is_not_a_time(self):
        # JSON has no size limit on integers. 1 followed by 400 zeros is an int to Python, and asking whether it is
        # finite raised OverflowError: a traceback from every command that reads a trace.
        huge = "1" + "0" * 400
        for field in ("arrival_s", "duration_s"):
            text = line(**{field: 7}).replace(f'"{field}": 7', f'"{field}": {huge}')
            with self.subTest(field=field), self.assertRaisesRegex(TraceError, f"{field} must be a number"):
                parse([text])
        self.assertEqual(parse([line(duration_s=10 ** 300)])[0].duration_s, 1e300)       # large, and still a float


class FieldTypeTests(unittest.TestCase):
    def test_types_are_checked_rather_than_coerced(self):
        cases = [
            ("gang must be true or false", line(gang="false")),     # bool("false") is True: a gang by accident
            ("priority must be an integer", line(priority=1.7)),     # int(1.7) silently became 1
            ("priority must be an integer", line(priority="high")),  # was a bare ValueError
            ("team must be a string", line(team=["a"])),
            ("id must be a string", line(id=7)),
        ]
        for message, text in cases:
            with self.subTest(message=message), self.assertRaisesRegex(TraceError, message):
                parse([text])

    def test_valid_optional_fields_still_load(self):
        job = parse([line(priority=-5, gang=False, model="llama", gpu_model="NVIDIA-L40S")])[0]
        self.assertEqual((job.priority, job.gang, job.model, job.gpu_model), (-5, False, "llama", "NVIDIA-L40S"))
