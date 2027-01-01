import unittest

from gpu_sched_bench import metrics
from gpu_sched_bench.cluster.collect import PodRun
from gpu_sched_bench.cluster.result import to_result
from gpu_sched_bench.fleet import parse
from gpu_sched_bench.trace import Job

FLEET = parse({"name": "t", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8, "price_per_gpu_hour": 3.6}]})
START = 1_000_000.0          # wall-clock epoch when the replay began
SPEED = 60.0                 # 1 wall second = 60 trace seconds


def run(job, name, node, sched, start, end):
    w = lambda t: None if t is None else START + t / SPEED   # trace seconds -> wall clock  # noqa: E731
    return PodRun(job, name, node, w(sched), w(start), w(end), "Succeeded" if end is not None else "Running")


class ClusterResultTests(unittest.TestCase):
    def test_times_map_back_to_trace_time_and_metrics_work(self):
        jobs = [Job("a", 0, "red", "training", 1, 8, 600, 0, False), Job("g", 60, "blue", "training", 2, 8, 600, 0, True)]
        runs = [run("a", "a-0", "n-000", 0, 0, 600),
                run("g", "g-0", "n-001", 60, 60, 1260),       # waited for its partner until 600 (stranded 540 s)
                run("g", "g-1", "n-000", 600, 660, 1260)]
        r = to_result(FLEET, jobs, runs, "default", START, SPEED)
        self.assertAlmostEqual(r.records["a"].start, 0, places=6)
        self.assertAlmostEqual(r.records["g"].start, 660, places=6)          # the last pod's start
        self.assertAlmostEqual(r.records["g"].wait, 600, places=6)
        self.assertAlmostEqual(r.makespan, 1260, places=6)
        # g-0 held 8 GPUs from 60 to 660, and g-1 from 600 (scheduled) to 660 (when the gang could start)
        self.assertAlmostEqual(r.stranded_gpu_s, 8 * 600 + 8 * 60, places=3)
        m = metrics.core(r)
        self.assertEqual(m["jobs_finished"], 2)
        self.assertGreater(metrics.cost(r)["total"], 0)

    def test_unscheduled_pods_leave_the_job_unfinished(self):
        jobs = [Job("x", 0, "red", "notebook", 1, 1, 60)]
        r = to_result(FLEET, jobs, [PodRun("x", "x-0", None, None, None, None, "Pending")], "kai", START, SPEED,
                      collected_at=START + 10)
        self.assertEqual(r.unfinished, ["x"])
        self.assertAlmostEqual(r.makespan, 600, places=6)                     # until collection, in trace time
        self.assertGreater(metrics.fragmentation(r)["idle_while_waiting_gpu_h"], 0)

    def test_a_finished_run_ends_with_its_last_pod_not_at_collection(self):
        # Collected 5 wall seconds after the last pod finished: at a speedup of 60 that is 300 trace seconds of
        # idle GPUs, which must not count towards time to finish or cost.
        jobs = [Job("a", 0, "red", "training", 1, 8, 600)]
        runs = [run("a", "a-0", "n-000", 0, 0, 600)]
        late = to_result(FLEET, jobs, runs, "kai", START, SPEED, collected_at=START + 600 / SPEED + 5)
        exact = to_result(FLEET, jobs, runs, "kai", START, SPEED)
        self.assertAlmostEqual(late.makespan, 600, places=6)
        self.assertEqual(metrics.cost(late), metrics.cost(exact))
        self.assertEqual(metrics.core(late), metrics.core(exact))

    def test_a_pod_with_a_node_but_no_scheduled_time_counts_as_unplaced(self):
        # Pod status is read as found; a node without a PodScheduled time made cost() raise a TypeError.
        jobs = [Job("a", 0, "red", "notebook", 1, 1, 600)]
        pod = PodRun("a", "a-0", "n-000", None, None, None, "Failed")
        r = to_result(FLEET, jobs, [pod], "default", START, SPEED, collected_at=START + 10)
        self.assertEqual(r.records["a"].nodes, [None])
        self.assertEqual(metrics.cost(r)["stranded"], 0)
        self.assertEqual(r.unfinished, ["a"])

    def test_whole_second_pod_times_are_read_as_the_middle_of_their_second(self):
        # As the API server reports them: cut to whole seconds, while the replay started at .7 of a second. Read
        # as written, the job below was placed 2 trace minutes before it arrived and waited -2 minutes.
        start = 1_000_000.7
        jobs = [Job("a", 0, "red", "notebook", 1, 1, 600)]
        pod = PodRun("a", "a-0", "n-000", 1_000_000.0, 1_000_000.0, 1_000_010.0, "Succeeded")
        self.assertLess((pod.scheduled_at - start) * SPEED, 0)                # read as written: before it arrived
        raw = to_result(FLEET, jobs, [pod], "kai", start, SPEED)
        self.assertAlmostEqual(raw.records["a"].placed_at[0], 0.0, places=6)   # never placed before its arrival
        r = to_result(FLEET, jobs, [pod], "kai", start, SPEED, timestamp_resolution_s=1.0)
        self.assertAlmostEqual(r.records["a"].placed_at[0], 0.0, places=6)     # never before its arrival
        self.assertAlmostEqual(r.records["a"].wait, 0.0, places=6)
        self.assertAlmostEqual(r.records["a"].end, (10.5 - 0.7) * SPEED, places=6)   # the middle of the second
        self.assertGreaterEqual(metrics.core(r)["queue_wait"]["p50_min"], 0)

    def test_a_pod_bound_just_before_a_timed_out_collection_holds_no_negative_gpu_time(self):
        # Bound at 10.1 s, written as second 10 and read as 10.5; the run timed out and was collected at 10.2. The run
        # then ended before the pod was placed: -720 GPU-seconds allocated, a negative cost for its team, and a sample
        # in which the 8-GPU node had 16 GPUs free.
        start = 1_000_000.3
        jobs = [Job("a", 0, "red", "notebook", 1, 8, 600)]
        pod = PodRun("a", "a-0", "n-000", 1_000_010.0, None, None, "Pending")
        r = to_result(FLEET, jobs, [pod], "kai", start, 300.0, collected_at=1_000_010.2, timestamp_resolution_s=1.0)
        self.assertGreaterEqual(r.makespan, r.records["a"].placed_at[0])
        self.assertGreaterEqual(r.allocated_gpu_s, 0)
        self.assertGreaterEqual(metrics.core(r)["utilisation"], 0)
        cost = metrics.cost(r)
        self.assertGreaterEqual(cost["by_team"]["red"], 0)
        self.assertGreaterEqual(cost["stranded"], 0)
        for _, dt, free, _ in r.samples:
            self.assertGreater(dt, 0)
            self.assertLessEqual(max(free), 8)

    def test_a_gang_pod_that_ended_before_its_partner_started_strands_gpus_only_while_it_ran(self):
        # kwok ends a pod on schedule whether or not its gang is whole. g-0 ran alone from 0 to 600 and was gone when
        # g-1 was bound at 1200. Counted as stranded until its partner started, it stranded 9,600 GPU-seconds, all the
        # run allocated: useful utilisation read 0 and the cost per useful GPU-hour "-", though g-1 did 4,800.
        jobs = [Job("g", 0, "blue", "training", 2, 8, 600, 0, True)]
        runs = [run("g", "g-0", "n-000", 0, 0, 600), run("g", "g-1", "n-000", 1200, 1200, 1800)]
        r = to_result(FLEET, jobs, runs, "default", START, SPEED)
        self.assertAlmostEqual(r.allocated_gpu_s, 2 * 8 * 600, places=3)
        self.assertAlmostEqual(r.stranded_gpu_s, 8 * 600, places=3)            # g-0, for as long as it held its GPUs
        self.assertGreater(metrics.core(r)["useful_utilisation"], 0)
        cost = metrics.cost(r)
        self.assertAlmostEqual(cost["stranded"], 8 * 600 * 3.6 / 3600, places=2)
        self.assertAlmostEqual(cost["by_team"]["blue"], 2 * 8 * 600 * 3.6 / 3600, places=2)
        self.assertIsNotNone(cost["per_useful_gpu_h"])

    def test_only_a_gangs_gpus_are_in_the_stranded_cost_as_in_the_stranded_hours(self):
        # An independent pod bound at 0 and started at 60 waits for kwok, not for a gang. Its minute was in the
        # stranded cost and not in the stranded GPU-hours: in results/cluster/cluster-kai.json, $3.50 where the gang held $3.33.
        jobs = [Job("nb", 0, "red", "notebook", 1, 4, 600), Job("late", 0, "red", "notebook", 1, 4, 600)]
        runs = [run("nb", "nb-0", "n-000", 0, 60, 660), run("late", "late-0", "n-001", 0, None, None)]
        r = to_result(FLEET, jobs, runs, "kai", START, SPEED, collected_at=START + 660 / SPEED)
        self.assertEqual(r.stranded_gpu_s, 0)
        self.assertEqual(metrics.cost(r)["stranded"], 0)
        self.assertAlmostEqual(metrics.cost(r)["by_team"]["red"], 2 * 4 * 660 * 3.6 / 3600, places=2)      # billed as before
        gang = [Job("g", 0, "blue", "training", 2, 8, 600, 0, True)]
        r = to_result(FLEET, gang, [run("g", "g-0", "n-000", 0, 0, 900), run("g", "g-1", "n-001", 300, 300, 900)], "kai", START, SPEED)
        self.assertEqual(metrics.cost(r)["stranded"], round(r.stranded_gpu_s / 3600 * 3.6, 2))
        self.assertGreater(r.stranded_gpu_s, 0)

    def test_a_real_cluster_run_reads_pod_times_as_whole_seconds(self):
        from gpu_sched_bench.cluster import collect, run
        self.assertEqual(collect.TIMESTAMP_RESOLUTION_S, 1.0)
        self.assertIn("timestamp_resolution_s=TIMESTAMP_RESOLUTION_S", (run.__file__ and open(run.__file__).read()))
