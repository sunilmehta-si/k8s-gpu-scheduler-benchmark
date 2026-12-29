import unittest

from gpu_sched_bench import metrics
from gpu_sched_bench.fleet import parse
from gpu_sched_bench.sim import Policy, simulate
from gpu_sched_bench.trace import Job

FLEET = parse({"name": "t", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8}]})


def job(id, arrival=0, replicas=1, gpus=8, duration=600, gang=False, kind="training", team="a"):
    return Job(id, arrival, team, kind, replicas, gpus, duration, 0, gang)


class PercentileTests(unittest.TestCase):
    def test_nearest_rank(self):
        self.assertEqual(metrics.percentile([5, 1, 3, 2, 4], 50), 3)
        self.assertEqual(metrics.percentile(list(range(1, 101)), 95), 95)
        self.assertIsNone(metrics.percentile([], 50))


class CoreMetricTests(unittest.TestCase):
    def test_utilisation_and_waits(self):
        r = simulate(FLEET, [job("a"), job("b"), job("c", kind="notebook", gpus=8)], Policy("default"))
        m = metrics.core(r)
        self.assertEqual(m["makespan_h"], round(1200 / 3600, 2))
        self.assertEqual(m["utilisation"], round(3 * 8 * 600 / (16 * 1200), 4))
        self.assertEqual(m["queue_wait"]["max_min"], 10.0)                    # c waited one 600 s job
        self.assertEqual(m["queue_wait_by_kind"]["notebook"]["p50_min"], 10.0)
        self.assertEqual(m["jobs_finished"], 3)

    def test_stranded_gpus_lower_useful_utilisation(self):
        r = simulate(FLEET, [job("blocker", duration=300), job("g", replicas=2, gang=True, arrival=1)], Policy("default"))
        m = metrics.core(r)
        self.assertGreater(m["stranded_gpu_h"], 0)
        self.assertLess(m["useful_utilisation"], m["utilisation"])


class FragmentationTests(unittest.TestCase):
    def test_spread_fragments_and_binpack_does_not(self):
        small = [job(f"s{i}", gpus=2, duration=600, kind="notebook") for i in range(4)]
        big = job("big", gpus=8, arrival=1, duration=60)
        spread = metrics.fragmentation(simulate(FLEET, small + [big], Policy("spread")))
        packed = metrics.fragmentation(simulate(FLEET, small + [big], Policy("binpack", placement="binpack")))
        # Spread leaves 4 free GPUs on each node while the 8-GPU job waits: all of them are unusable to it.
        self.assertEqual(spread["stranded_by_size"], 1.0)
        self.assertGreater(spread["idle_while_waiting_gpu_h"], 0)
        self.assertEqual(packed["idle_while_waiting_gpu_h"], 0.0)          # nothing ever waited
        self.assertGreater(spread["partial_nodes"], packed["partial_nodes"])

    def test_empty_fleet_time_is_not_fragmented(self):
        m = metrics.fragmentation(simulate(FLEET, [job("a", gpus=8)], Policy("default")))
        self.assertEqual((m["stranded_by_size"], m["scattered_free"], m["partial_nodes"]), (0.0, 0.0, 0.0))


class FairnessTests(unittest.TestCase):
    def test_jain_index(self):
        self.assertEqual(metrics.jain([1, 1, 1]), 1.0)
        self.assertEqual(metrics.jain([1, 0, 0, 0]), 0.25)
        self.assertIsNone(metrics.jain([]))

    def test_per_team_service_and_waits(self):
        jobs = [job("a1", team="a"), job("a2", team="a"), job("b1", team="b", arrival=1)]
        f = metrics.fairness(simulate(FLEET, jobs, Policy("default")))
        self.assertEqual(f["teams"]["a"]["jobs"], 2)
        self.assertEqual(f["teams"]["b"]["max_min"], round(599 / 60, 1))   # b waited for a GPU node
        self.assertEqual(f["teams"]["a"]["served_share"], 1.0)
        self.assertEqual(f["jain_served_share"], 1.0)                       # everyone finished in the end
        self.assertEqual(f["teams"]["a"]["service"], 1.0)                   # team a never waited
        self.assertEqual(f["teams"]["b"]["service"], round(600 / (599 + 600), 4))
        self.assertLess(f["jain_service"], 1.0)                             # ...but team b was delayed

    def test_deadlock_shows_up_as_unfair_service(self):
        jobs = [job("g1", replicas=2, gang=True, team="a"), job("g2", replicas=2, gpus=6, gang=True, team="b"),
                job("n", gpus=2, team="c", kind="notebook", arrival=5)]
        f = metrics.fairness(simulate(FLEET, jobs, Policy("default")))
        self.assertEqual(f["teams"]["a"]["never_started"], 1)
        self.assertLess(f["jain_served_share"], 1.0)


class CostTests(unittest.TestCase):
    PRICED = parse({"name": "p", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8, "price_per_gpu_hour": 3.6}]})

    def test_costs_add_up(self):
        jobs = [Job("a", 0, "red", "training", 1, 8, 3600, 0, False, "llama"),
                Job("b", 0, "blue", "inference", 1, 4, 1800, 0, False, "chat")]
        c = metrics.cost(simulate(self.PRICED, jobs, Policy("default")))
        self.assertEqual(c["by_team"], {"blue": 4 * 0.5 * 3.6, "red": 8 * 1 * 3.6})
        self.assertEqual(c["by_model"]["llama"], 28.8)
        # 16 GPUs for one hour = 57.6; the 4 GPUs left over on b's node are idle for the full hour
        self.assertEqual(c["total"], 57.6)
        self.assertEqual(c["idle"], round(57.6 - 28.8 - 7.2, 2))
        self.assertEqual(c["per_useful_gpu_h"], round(57.6 / 10, 3))   # 10 useful GPU-hours were served

    def test_stranded_and_preempted_costs(self):
        held = [Job("blocker", 0, "a", "training", 1, 8, 1800, 0, False), Job("g", 1, "a", "training", 2, 8, 600, 0, True)]
        c = metrics.cost(simulate(self.PRICED, held, Policy("default")))
        self.assertEqual(c["stranded"], round(8 * 1799 / 3600 * 3.6, 2))
        pol = Policy("r", gang=True, quotas={"a": 0.5, "b": 0.5}, borrowing=True, reclaim=True)
        jobs = [Job("a1", 0, "a", "training", 1, 8, 3600, 0, False), Job("a2", 0, "a", "training", 1, 8, 3600, 0, False),
                Job("b1", 1700, "b", "training", 1, 8, 3600, 0, False)]
        c = metrics.cost(simulate(self.PRICED, jobs, pol))
        # a2 ran 1700 s and had not reached its first 30-minute checkpoint, so all of it was lost
        self.assertEqual(c["preempted_work"], round(8 * 1700 / 3600 * 3.6, 2))

    def test_gpus_held_before_an_eviction_are_in_the_stranded_cost_too(self):
        # One pod of the gang holds a node from second 0 while the other waits for the blocker, and at 1000 urgent takes
        # that node. The 8 GPUs stood idle for 1000 s: the stranded hours counted them, and the stranded cost, which
        # looked only at the placement the gang ended with, did not.
        jobs = [Job("blocker", 0, "a", "training", 1, 8, 1800, 5, False), Job("g", 0, "a", "training", 2, 8, 600, 0, True),
                Job("urgent", 1000, "a", "inference", 1, 8, 5000, 10, False)]
        r = simulate(self.PRICED, jobs, Policy("default", priority_preemption="global"))
        self.assertEqual(r.records["g"].preemptions, 1)
        self.assertGreaterEqual(r.stranded_gpu_s, 8 * 1000)
        c = metrics.cost(r)
        self.assertEqual(c["stranded"], round(r.stranded_gpu_s / 3600 * 3.6, 2))          # every GPU costs $3.60 an hour
        # Evicted again once it runs, it lost the time it had been held for as well as the work since its checkpoint.
        jobs = [Job("blocker", 0, "a", "training", 1, 8, 100, 5, False), Job("g", 0, "a", "training", 2, 8, 600, 0, True),
                Job("urgent", 300, "a", "inference", 1, 8, 50, 10, False)]
        r = simulate(self.PRICED, jobs, Policy("default", priority_preemption="global"))
        self.assertEqual(metrics.cost(r)["stranded"], round(r.stranded_gpu_s / 3600 * 3.6, 2))


class MakespanDefinitionTests(unittest.TestCase):
    """The methodology said makespan runs from the first arrival. The model and the cluster runs both count from second
    0 of the trace, and bill the fleet from then: on lab-32-8h the first job arrives 563.5 s in."""

    def test_the_run_is_timed_and_billed_from_second_zero_and_the_methodology_says_so(self):
        from pathlib import Path

        from gpu_sched_bench.cluster.collect import PodRun
        from gpu_sched_bench.cluster.result import to_result
        fleet = parse({"name": "t", "pools": [{"name": "n", "count": 1, "gpus_per_node": 8, "price_per_gpu_hour": 3.6}]})
        late = [Job("a", 600, "a", "training", 1, 8, 100)]                   # the only job arrives 600 s in
        model = simulate(fleet, late, Policy("default"))
        self.assertEqual(model.makespan, 700)
        self.assertEqual(metrics.core(model)["utilisation"], round(100 / 700, 4))
        self.assertEqual(metrics.cost(model)["total"], round(8 * 700 * 3.6 / 3600, 2))
        pod = PodRun("a", "a-0", "n-000", 50.0, 50.0, 60.0, "Succeeded")      # replayed at 10x from wall second 50
        self.assertEqual(to_result(fleet, late, [pod], "kai", 50.0, 10.0).makespan, 700)
        doc = (Path(__file__).resolve().parents[1] / "docs/methodology.md").read_text()
        self.assertIn("| Makespan | Time from the start of the trace (second 0, which the first arrival can come after) until the "
                      "last job finishes |", doc)
        self.assertNotIn("Time from the first arrival", doc)
