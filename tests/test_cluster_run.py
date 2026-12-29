import unittest

import yaml

from gpu_sched_bench.cluster.kube import FakeKubectl
from gpu_sched_bench.cluster.run import run_cluster
from gpu_sched_bench.fleet import parse
from gpu_sched_bench.trace import Job

FLEET = parse({"name": "t", "pools": [{"name": "n", "count": 2, "gpus_per_node": 8}]})
JOBS = [Job("a", 0, "red", "notebook", 1, 1, 600), Job("b", 60, "blue", "notebook", 1, 1, 600)]


def finished_pod(job, node, start, end):
    iso = lambda t: f"2026-10-15T00:{int(t) // 60:02d}:{int(t) % 60:02d}Z"   # noqa: E731
    return {"metadata": {"name": f"{job}-0", "labels": {"gsb.io/job": job}}, "spec": {"nodeName": node},
            "status": {"phase": "Succeeded", "startTime": iso(start),
                       "conditions": [{"type": "PodScheduled", "status": "True", "lastTransitionTime": iso(start)}],
                       "containerStatuses": [{"state": {"terminated": {"finishedAt": iso(end)}}}]}}


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class ClusterRunTests(unittest.TestCase):
    def test_applies_nodes_setup_and_jobs_then_reports_cluster_mode(self):
        from gpu_sched_bench.cluster.collect import ts
        t0 = ts("2026-10-15T00:00:00Z")
        kube = FakeKubectl({"pods": {"items": [finished_pod("a", "n-000", 0, 10), finished_pod("b", "n-001", 1, 11)]}})
        logs = []
        doc = run_cluster(kube, FLEET, JOBS, "kueue", {"red": 0.5, "blue": 0.5}, speedup=60, clock=Clock(t0),
                          sleep=lambda s: None, log=logs.append)
        self.assertIn("median start lag 0.0 s", [m for m in logs if m.startswith("runtime check")][0])
        kinds = [d["kind"] for chunk in kube.applied for d in yaml.safe_load_all(chunk)]
        self.assertEqual(kinds[:2], ["Node", "Node"])
        self.assertIn("ClusterQueue", kinds)
        self.assertEqual(kinds.count("Job"), 2)
        self.assertEqual(doc["mode"], "cluster")
        stack = doc["stacks"]["kueue"]
        self.assertEqual(stack["jobs_finished"], 2)
        # b was scheduled in the second it arrived; a whole-second time is read as the middle of its second
        self.assertEqual(stack["queue_wait"]["max_min"], 0.5)
        self.assertEqual(stack["placements"], [                     # wall-clock seconds (+0.5) x60 back to trace seconds
            {"job": "a", "replica": 0, "node": "n-000", "placed_s": 30.0, "start_s": 30.0, "end_s": 630.0},
            {"job": "b", "replica": 0, "node": "n-001", "placed_s": 90.0, "start_s": 90.0, "end_s": 690.0}])

    def test_a_stack_without_manifests_is_refused_before_the_cluster_is_touched(self):
        # A mistyped --stack created the fake GPU nodes, waited for them, and only then said there was no such stack.
        kube = FakeKubectl()
        with self.assertRaisesRegex(ValueError, "no manifests for stack 'kia'"):
            run_cluster(kube, FLEET, JOBS, "kia", {}, speedup=60, timeout_s=0, clock=Clock(0.0), sleep=lambda s: None)
        self.assertEqual(kube.applied, [])

    def test_timeout_reports_what_finished(self):
        clock = Clock(0.0)
        doc = run_cluster(FakeKubectl(), FLEET, JOBS, "default", {}, speedup=60, timeout_s=30, poll_s=10,
                          clock=clock, sleep=clock.sleep)
        self.assertEqual(doc["stacks"]["default"]["jobs_finished"], 0)
        self.assertGreaterEqual(clock.t, 30)


    def test_a_failed_pod_ends_the_wait(self):
        # backoffLimit is 0, so the Job will never replace it; waiting out --timeout would only delay the results.
        from gpu_sched_bench.cluster.collect import ts
        clock = Clock(ts("2026-10-15T00:00:00Z"))
        failed = {"metadata": {"name": "b-0", "labels": {"gsb.io/job": "b"}}, "spec": {"nodeName": "n-001"},
                  "status": {"phase": "Failed", "conditions": [{"type": "PodScheduled", "status": "True",
                                                                "lastTransitionTime": "2026-10-15T00:00:01Z"}]}}
        kube = FakeKubectl({"pods": {"items": [finished_pod("a", "n-000", 0, 10), failed]}})
        logs = []
        doc = run_cluster(kube, FLEET, JOBS, "default", {}, speedup=60, timeout_s=1800, poll_s=5, clock=clock,
                          sleep=clock.sleep, log=logs.append)
        self.assertLess(clock.t - ts("2026-10-15T00:00:00Z"), 5)
        self.assertIn("1/2 pods finished, 1 failed", logs)
        self.assertEqual(doc["stacks"]["default"]["jobs_finished"], 1)


class EarlierRunTests(unittest.TestCase):
    """`make cluster` reuses the kind cluster. Run twice with one stack, the second run's Jobs were already there and
    finished: nothing new ran, and the first run's pods were read as the second's."""

    def test_pods_left_by_an_earlier_run_stop_the_run_before_anything_is_submitted(self):
        from gpu_sched_bench.cluster.collect import ts
        from gpu_sched_bench.cluster.kube import KubeError
        earlier = [finished_pod("a", "n-000", 0, 10), finished_pod("b", "n-001", 1, 11)]      # ten minutes ago
        kube = FakeKubectl({"pods": {"items": earlier}})
        clock = Clock(ts("2026-10-15T00:10:00Z"))
        with self.assertRaisesRegex(KubeError, "2 benchmark pod\\(s\\) from an earlier run.*a-0, b-0.*fresh cluster"):
            run_cluster(kube, FLEET, JOBS, "default", {}, speedup=60, timeout_s=0, clock=clock, sleep=clock.sleep)
        self.assertEqual(kube.applied, [])                                   # no fake nodes, no queues and no Jobs

    def test_a_pod_that_never_got_a_node_is_from_an_earlier_run_too(self):
        # A run whose scheduler was not installed leaves its pods pending, with no scheduled time. Once the scheduler was
        # there, the next run's fake nodes let them all start at once, ahead of their arrival times, and it read them as
        # its own.
        from gpu_sched_bench.cluster.kube import KubeError
        pending = {"metadata": {"name": "b-0", "labels": {"gsb.io/job": "b"}}, "spec": {}, "status": {"phase": "Pending"}}
        kube = FakeKubectl({"pods": {"items": [pending]}})
        clock = Clock(0.0)
        with self.assertRaisesRegex(KubeError, "1 benchmark pod\\(s\\) from an earlier run.*b-0"):
            run_cluster(kube, FLEET, JOBS, "kai", {}, speedup=60, timeout_s=0, clock=clock, sleep=clock.sleep)
        self.assertEqual(kube.applied, [])                                   # the nodes they wait for do not appear

    def test_pods_bound_as_the_run_starts_are_its_own(self):
        # Whole-second pod times can read up to a second before the clock that submitted them.
        from gpu_sched_bench.cluster.collect import ts
        kube = FakeKubectl({"pods": {"items": [finished_pod("a", "n-000", 0, 10), finished_pod("b", "n-001", 1, 11)]}})
        clock = Clock(ts("2026-10-15T00:00:00Z") + 0.9)
        doc = run_cluster(kube, FLEET, JOBS, "default", {}, speedup=60, timeout_s=0, clock=clock, sleep=clock.sleep)
        self.assertEqual(doc["stacks"]["default"]["jobs_finished"], 2)


class NodesReadyTests(unittest.TestCase):
    """In run 50583459165 (default-binpack, repeat 15) the first notebook was scheduled 0.23 s after the kwok nodes were
    created and went to an H100 node, which the GPU-packing profile never does once the L40S nodes can take pods."""

    class SlowNodes(FakeKubectl):
        """Nodes come up not Ready, with the lifecycle controller's not-ready taint, and turn Ready on the third look."""

        def __init__(self, objects=None):
            super().__init__(objects)
            self.looks, self.events = 0, []

        def apply(self, manifest_yaml, server_side=False):
            self.events.append(sorted({d["kind"] for d in yaml.safe_load_all(manifest_yaml) if d}))
            return super().apply(manifest_yaml, server_side)

        def get_json(self, *args):
            if args[0] != "nodes":
                return super().get_json(*args)
            self.looks += 1
            self.events.append("look")
            ready = self.looks >= 3
            nodes = super().get_json("nodes")["items"]
            for n in nodes:
                n["status"]["conditions"] = [{"type": "Ready", "status": "True" if ready else "Unknown"}]
                if not ready:
                    n["spec"] = {**n["spec"], "taints": [*n["spec"]["taints"],
                                                         {"key": "node.kubernetes.io/not-ready", "effect": "NoSchedule"}]}
            return {"items": nodes}

    def test_the_replay_starts_only_once_every_node_is_ready_and_untainted(self):
        clock = Clock(0.0)
        kube = self.SlowNodes()
        run_cluster(kube, FLEET, JOBS, "default", {}, speedup=60, timeout_s=0, clock=clock, sleep=clock.sleep)
        first_job = next(i for i, e in enumerate(kube.events) if e == ["Job"])
        self.assertEqual(kube.looks, 3)
        self.assertEqual(kube.events[:4], [["Node"], "look", "look", "look"])
        self.assertGreater(first_job, 3)

    def test_nodes_that_never_become_ready_stop_the_run(self):
        from gpu_sched_bench.cluster.kube import KubeError
        from gpu_sched_bench.cluster.run import wait_for_nodes
        clock = Clock(0.0)
        kube = FakeKubectl({"nodes": {"items": [{"metadata": {"name": "n-000"}, "spec": {"taints": []},
                                                 "status": {"conditions": [{"type": "Ready", "status": "True"}]}}]}})
        with self.assertRaisesRegex(KubeError, "1 kwok node\\(s\\) not ready after 120s: n-001"):
            wait_for_nodes(kube, FLEET, clock, clock.sleep)
        self.assertGreaterEqual(clock.t, 120)


class OtherFleetNodesTests(unittest.TestCase):
    """docs/cluster-runs.md allows a second run on the same cluster once the gsb-* namespaces are gone. The fake nodes of
    the first run stay, and every pod's nodeSelector (type: kwok) matches them: after a run on a larger fleet the pods
    went to nodes this fleet does not have, and the cost metrics ended the run with a KeyError."""

    def run_on(self, *fleets):
        from gpu_sched_bench import kwok
        items = [{**n, "status": {**n["status"], "conditions": [{"type": "Ready", "status": "True"}]}}
                 for f in fleets for n in kwok.node_manifests(f)]
        kube = FakeKubectl({"nodes": {"items": items}})
        clock = Clock(0.0)
        run_cluster(kube, FLEET, JOBS, "default", {}, speedup=60, timeout_s=0, clock=clock, sleep=clock.sleep)

    def test_fake_nodes_of_another_fleet_stop_the_run(self):
        from gpu_sched_bench.cluster.kube import KubeError
        larger = parse({"name": "x", "pools": [{"name": "n", "count": 4, "gpus_per_node": 8}]})
        with self.assertRaisesRegex(KubeError, r"2 fake GPU node\(s\) .* n-002, n-003.*kubectl delete node -l type=kwok"):
            self.run_on(larger)

    def test_a_node_of_the_same_name_that_kept_its_old_gpus_stops_the_run(self):
        from gpu_sched_bench.cluster.kube import KubeError
        # kubectl apply does not change the status of a Node that exists, and its GPUs are in the status.
        smaller = parse({"name": "x", "pools": [{"name": "n", "count": 2, "gpus_per_node": 4}]})
        with self.assertRaisesRegex(KubeError, r"2 fake GPU node\(s\) .* n-000, n-001"):
            self.run_on(smaller)

    def test_the_fleets_own_nodes_may_be_there_already(self):
        self.run_on(FLEET)


class SetupRetryTests(unittest.TestCase):
    def test_retries_until_the_webhook_is_ready(self):
        from gpu_sched_bench.cluster.kube import KubeError
        from gpu_sched_bench.cluster.run import _apply_with_retry

        class Flaky:
            calls = 0

            def apply(self, text, server_side=False):
                Flaky.calls += 1
                if Flaky.calls < 3:
                    raise KubeError("failed calling webhook: connection refused")
        waits = []
        _apply_with_retry(Flaky(), "x", waits.append, lambda m: None)
        self.assertEqual((Flaky.calls, waits), (3, [10.0, 10.0]))

    def test_gives_up_after_the_last_attempt(self):
        from gpu_sched_bench.cluster.kube import KubeError
        from gpu_sched_bench.cluster.run import _apply_with_retry

        class Broken:
            def apply(self, text, server_side=False):
                raise KubeError("no matches for kind ClusterQueue")
        with self.assertRaisesRegex(KubeError, "ClusterQueue"):
            _apply_with_retry(Broken(), "x", lambda s: None, lambda m: None, attempts=2)
