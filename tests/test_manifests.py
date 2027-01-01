import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import yaml

from gpu_sched_bench import manifests
from gpu_sched_bench.cli import main
from gpu_sched_bench.fleet import parse
from gpu_sched_bench.trace import Job

ROOT = Path(__file__).resolve().parents[1]
FLEET = parse({"name": "t", "pools": [{"name": "n", "count": 4, "gpus_per_node": 8}]})
JOBS = [Job("train-1", 30.0, "research", "training", 2, 8, 3600, 0, True, "llama"),
        Job("nb-2", 60.0, "product", "notebook", 1, 1, 600, 5, False, "notebook")]


def kinds(docs):
    return [d["kind"] for d in docs]


class CommonManifestTests(unittest.TestCase):
    def test_setup_has_team_namespaces_and_priority_classes(self):
        docs = manifests.render("default", FLEET, JOBS, {}, part="setup")
        self.assertEqual(kinds(docs), ["Namespace", "Namespace", "PriorityClass", "PriorityClass"])
        self.assertEqual([d["metadata"]["name"] for d in docs[:2]], ["gsb-product", "gsb-research"])
        self.assertEqual([d["value"] for d in docs[2:]], [0, 5])

    def test_a_pods_delay_keeps_its_duration_to_the_millisecond(self):
        from gpu_sched_bench.trace import Job
        short = Job("notebook-00012", 0, "red", "notebook", 1, 1, 452.0)        # the smoke trace's shortest job
        ann = manifests.pod_template(short, 300)["metadata"]["annotations"]
        self.assertEqual(ann["pod-complete.stage.kwok.x-k8s.io/delay"], "1507ms")   # not "2s": 600 trace s, not 452
        self.assertEqual(ann["pod-complete.stage.kwok.x-k8s.io/jitter-delay"], "1507ms")
        tiny = Job("x", 0, "red", "notebook", 1, 1, 0.01)
        self.assertEqual(manifests.pod_template(tiny, 300)["metadata"]["annotations"][
            "pod-complete.stage.kwok.x-k8s.io/delay"], "1ms")                     # never 0, which kwok reads as none

    def test_default_job_targets_kwok_and_finishes_after_its_duration(self):
        job = manifests.render("default", FLEET, JOBS, {}, speedup=60, part="jobs")[0]
        self.assertEqual((job["kind"], job["metadata"]["namespace"]), ("Job", "gsb-research"))
        self.assertEqual((job["spec"]["parallelism"], job["spec"]["completions"]), (2, 2))
        pod = job["spec"]["template"]
        self.assertEqual(pod["metadata"]["annotations"]["pod-complete.stage.kwok.x-k8s.io/delay"], "60000ms")  # 3600 s / 60
        # jitter-delay is kwok's upper bound, so it must equal the delay for pods to run exactly that long
        self.assertEqual(pod["metadata"]["annotations"]["pod-complete.stage.kwok.x-k8s.io/jitter-delay"], "60000ms")
        # pods start the moment they are bound: kwok's default 1-6 s pod-create and pod-ready delays idle their GPUs
        before = {k: v for k, v in pod["metadata"]["annotations"].items() if k.startswith(("pod-create.", "pod-ready."))}
        self.assertEqual(sorted(before), sorted(f"{s}.stage.kwok.x-k8s.io/{k}" for s in ("pod-create", "pod-ready")
                                                for k in ("delay", "jitter-delay")))
        self.assertEqual(set(before.values()), {"0s"})
        self.assertEqual(pod["spec"]["containers"][0]["resources"]["limits"], {"nvidia.com/gpu": "8"})
        self.assertEqual(pod["spec"]["nodeSelector"], {"type": "kwok"})
        self.assertNotIn("schedulerName", pod["spec"])                      # the default scheduler
        self.assertEqual(job["metadata"]["annotations"]["gsb.io/arrival-s"], "30.0")

    def test_cli_and_errors(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["manifests", "--stack", "default", "--fleet", str(ROOT / "fleets/lab-32.yaml"),
                         "--trace", str(ROOT / "traces/lab-32-8h.jsonl"), "--speedup", "60"])
        self.assertEqual(code, 0)
        docs = list(yaml.safe_load_all(buf.getvalue()))
        self.assertEqual(kinds(docs).count("Job"), 26)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["manifests", "--stack", "slurm", "--fleet", str(ROOT / "fleets/lab-32.yaml"),
                                   "--trace", str(ROOT / "traces/lab-32-8h.jsonl")]), 2)


    def test_a_trace_the_fleet_cannot_hold_is_refused_as_simulate_and_cluster_run_do(self):
        # Applied by hand, these Jobs would wait for ever: no node of the 32-GPU lab has 16 GPUs, and none is an L4.
        import tempfile
        job = ('{"id": "t-1", "arrival_s": 0, "team": "a", "kind": "training", "replicas": 1, "gpus_per_replica": %d, '
               '"duration_s": 60, "gpu_model": "%s"}\n')
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "trace.jsonl"
            for text, part, code, message in ((job % (16, ""), "all", 2, "more GPUs per replica than any node has"),
                                              (job % (1, "NVIDIA-L4"), "jobs", 2, "need a GPU model the fleet doesn't have"),
                                              (job % (16, ""), "scheduler", 0, ""),            # says nothing about the jobs
                                              (job % (8, "NVIDIA-H100-80GB-HBM3"), "all", 0, "")):
                trace.write_text(text)
                with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out, self.subTest(text=text, part=part):
                    self.assertEqual(main(["manifests", "--stack", "default-binpack", "--part", part, "--fleet",
                                           str(ROOT / "fleets/lab-32.yaml"), "--trace", str(trace)]), code)
                    self.assertIn(message, err.getvalue())
                    self.assertEqual(out.getvalue() == "", code == 2)


class TraceNameTests(unittest.TestCase):
    """A trace's ids, teams and GPU models are free text to the simulator. On a cluster they are object names and label
    values, and the API server refused them: a team's namespace after the fake nodes existed, a Job mid-replay."""

    def job(self, **over):
        fields = {"id": "nb-1", "arrival_s": 0.0, "team": "research", "kind": "notebook", "replicas": 1,
                  "gpus_per_replica": 1, "duration_s": 600.0, **over}
        return Job(**fields)

    def test_names_the_api_server_would_refuse_are_refused_with_the_rule(self):
        cases = [("job id", self.job(id="Train_1")), ("job id", self.job(id="")), ("job id", self.job(id="a" * 64)),
                 ("job id", self.job(id="train-")), ("job id", self.job(id="nb 1")), ("job id", self.job(id="nb-1\n")),
                 ("team", self.job(team="Research Team")), ("team", self.job(team="ml_platform")),
                 ("team", self.job(team="a" * 60)), ("team", self.job(team="a.b")), ("team", self.job(team="")),
                 ("gpu_model", self.job(gpu_model="NVIDIA L40S")), ("gpu_model", self.job(gpu_model="l40s/48gb"))]
        for what, job in cases:
            for part in ("all", "setup", "jobs"):
                with self.subTest(what=what, job=(job.id, job.team, job.gpu_model), part=part), \
                        self.assertRaisesRegex(ValueError, f"cannot run on a cluster: .*{what}"):
                    manifests.render("kueue", FLEET, [JOBS[0], job], {}, part=part)

    def test_names_kubernetes_accepts_still_render(self):
        for job in (self.job(id="a" * 63), self.job(id="train.v2-0001"), self.job(id="7"), self.job(team="a" * 59),
                    self.job(team="team-9"), self.job(gpu_model="Tesla_T4.v2"), self.job(gpu_model="NVIDIA-L40S")):
            with self.subTest(job=(job.id, job.team, job.gpu_model)):
                docs = manifests.render("kai", FLEET, [job], {"research": 1.0})
                self.assertEqual(docs[-1]["metadata"]["name"], job.id)
        self.assertEqual(len(manifests.render("default-binpack", FLEET, [self.job(id="Bad_Id")], {}, part="scheduler")), 6)

    def test_a_priority_no_priority_class_can_hold_is_refused(self):
        # A PriorityClass of a user is at most 1,000,000,000; above it are the system's own. The API server refused the
        # setup after the fake nodes existed, and the run retried it for a minute as if a webhook were still starting.
        for priority in (1_000_000_001, -2_147_483_649):
            with self.subTest(priority=priority), self.assertRaisesRegex(ValueError, f"priorit.*{priority}"):
                manifests.render("default", FLEET, [self.job(priority=priority)], {}, part="setup")
        for priority in (1_000_000_000, 0, -5, -2_147_483_648):
            docs = manifests.render("default", FLEET, [self.job(priority=priority)], {}, part="setup")
            self.assertEqual([d["value"] for d in docs if d["kind"] == "PriorityClass"], [priority])

    def test_the_message_counts_and_names_what_is_wrong(self):
        jobs = [self.job(id=f"Job_{i}", team="Team A") for i in range(5)]
        with self.assertRaises(ValueError) as caught:
            manifests.render("default", FLEET, jobs, {})
        message = str(caught.exception)
        self.assertIn("5 job id(s)", message)
        self.assertIn("'Job_0', 'Job_1', 'Job_2'", message)
        self.assertNotIn("Job_3", message)
        self.assertIn("1 team name(s)", message)
        self.assertIn("'Team A'", message)

    def test_a_cluster_run_refuses_them_before_it_creates_the_fake_nodes(self):
        from gpu_sched_bench.cluster.kube import FakeKubectl
        from gpu_sched_bench.cluster.run import run_cluster
        kube = FakeKubectl()
        with self.assertRaisesRegex(ValueError, "cannot run on a cluster: .*team"):
            run_cluster(kube, FLEET, [self.job(team="Research")], "default", {}, speedup=60, timeout_s=0,
                        clock=lambda: 0.0, sleep=lambda s: None)
        self.assertEqual(kube.applied, [])

    def test_cli_says_why(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "trace.jsonl"
            trace.write_text('{"id":"Train_1","arrival_s":0,"team":"research","kind":"notebook","replicas":1,'
                             '"gpus_per_replica":1,"duration_s":60}\n')
            err, out = io.StringIO(), io.StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                code = main(["manifests", "--stack", "kueue", "--fleet", str(ROOT / "fleets/lab-32.yaml"), "--trace", str(trace)])
            self.assertEqual((code, out.getvalue()), (2, ""))
            self.assertIn("gsb: this trace cannot run on a cluster: 1 job id(s)", err.getvalue())
            with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):       # the simulator takes any text
                self.assertEqual(main(["simulate", "--fleet", str(ROOT / "fleets/lab-32.yaml"), "--trace", str(trace)]), 0)


class TaintedPoolTests(unittest.TestCase):
    """The simulator schedules on every pool of the fleet, tainted or not. The kwok nodes carry the pool's taints, and the
    pods tolerated only kwok's own: on a cluster no pod could ever land there and the run waited out its timeout."""

    TAINTED = parse({"name": "t", "pools": [
        {"name": "h", "count": 1, "gpus_per_node": 8, "taints": ["nvidia.com/gpu=present:NoSchedule", "team=ml:NoExecute"]},
        {"name": "l", "count": 1, "gpus_per_node": 8, "taints": ["nvidia.com/gpu=present:NoSchedule"]}]})

    def test_every_stacks_pods_tolerate_the_taints_of_the_fleets_nodes(self):
        from gpu_sched_bench import kwok
        taints = {(t["key"], t["effect"]) for n in kwok.node_manifests(self.TAINTED) for t in n["spec"]["taints"]}
        self.assertEqual(len(taints), 3)
        for stack in manifests.STACKS:
            for doc in manifests.render(stack, self.TAINTED, JOBS, {"research": 0.5, "product": 0.5}, part="jobs"):
                spec = doc["spec"]["tasks"][0]["template"] if "tasks" in doc["spec"] else doc["spec"]["template"]
                tolerations = spec["spec"]["tolerations"]
                with self.subTest(stack=stack, job=doc["metadata"]["name"]):
                    self.assertEqual({(t["key"], t["effect"]) for t in tolerations if t["operator"] == "Exists"}, taints)
                    self.assertEqual(len(tolerations), 3)                    # each once


class KueueManifestTests(unittest.TestCase):
    def test_team_queues_in_a_cohort_with_reclaim(self):
        docs = manifests.render("kueue", FLEET, JOBS, {"research": 0.5, "product": 0.5}, part="setup")
        cqs = [d for d in docs if d["kind"] == "ClusterQueue"]
        self.assertEqual([d["metadata"]["name"] for d in cqs], ["gsb-product", "gsb-research"])
        spec = cqs[1]["spec"]
        self.assertEqual(cqs[1]["apiVersion"], "kueue.x-k8s.io/v1beta2")
        self.assertEqual((spec["cohortName"], spec["queueingStrategy"]), ("gsb", "BestEffortFIFO"))
        self.assertEqual(spec["resourceGroups"][0]["flavors"][0]["resources"], [{"name": "nvidia.com/gpu", "nominalQuota": 16}])
        self.assertEqual(spec["preemption"]["reclaimWithinCohort"], "Any")
        self.assertEqual(spec["namespaceSelector"]["matchExpressions"][0]["values"], ["research"])
        lqs = [d for d in docs if d["kind"] == "LocalQueue"]
        self.assertEqual({(d["metadata"]["namespace"], d["spec"]["clusterQueue"]) for d in lqs},
                         {("gsb-product", "gsb-product"), ("gsb-research", "gsb-research")})

    def test_without_quotas_one_shared_queue(self):
        docs = manifests.render("kueue", FLEET, JOBS, {}, part="setup")
        cqs = [d for d in docs if d["kind"] == "ClusterQueue"]
        self.assertEqual(len(cqs), 1)
        self.assertEqual(cqs[0]["spec"]["resourceGroups"][0]["flavors"][0]["resources"][0]["nominalQuota"], 32)

    def test_jobs_are_labelled_for_their_local_queue(self):
        job = manifests.render("kueue", FLEET, JOBS, {}, part="jobs")[0]
        self.assertEqual(job["metadata"]["labels"]["kueue.x-k8s.io/queue-name"], "gsb-queue")


class VolcanoManifestTests(unittest.TestCase):
    Q = {"research": 0.5, "product": 0.5}

    def test_weighted_team_queues(self):
        docs = [d for d in manifests.render("volcano", FLEET, JOBS, self.Q, part="setup") if d["kind"] == "Queue"]
        self.assertEqual([(d["metadata"]["name"], d["spec"]["weight"]) for d in docs],
                         [("gsb-product", 50), ("gsb-research", 50)])
        shared = [d for d in manifests.render("volcano", FLEET, JOBS, {}, part="setup") if d["kind"] == "Queue"]
        self.assertEqual([d["metadata"]["name"] for d in shared], ["gsb-shared"])

    def test_gangs_need_every_replica(self):
        train, nb = manifests.render("volcano", FLEET, JOBS, self.Q, speedup=60, part="jobs")
        self.assertEqual((train["apiVersion"], train["kind"]), ("batch.volcano.sh/v1alpha1", "Job"))
        self.assertEqual((train["spec"]["minAvailable"], train["spec"]["queue"]), (2, "gsb-research"))
        self.assertEqual(train["spec"]["tasks"][0]["replicas"], 2)
        self.assertEqual(train["spec"]["tasks"][0]["template"]["spec"]["schedulerName"], "volcano")
        self.assertEqual(nb["spec"]["minAvailable"], 1)                   # notebooks are not gangs


    def test_binpack_variant_scores_gpus_and_otherwise_matches_volcano(self):
        conf, = manifests.render("volcano-binpack", FLEET, JOBS, self.Q, part="scheduler")
        self.assertEqual((conf["kind"], conf["metadata"]["namespace"]), ("ConfigMap", "volcano-system"))
        tiers = yaml.safe_load(conf["data"]["volcano-scheduler.conf"])["tiers"]
        binpack, = [p for t in tiers for p in t["plugins"] if p["name"] == "binpack"]
        self.assertEqual(binpack["arguments"]["binpack.resources"], "nvidia.com/gpu")
        plugins = [p["name"] for t in tiers for p in t["plugins"]]          # the default plugin list, unchanged
        self.assertEqual(plugins, ["priority", "gang", "conformance", "overcommit", "drf", "predicates", "proportion",
                                   "nodeorder", "binpack"])
        self.assertEqual(manifests.render("volcano-binpack", FLEET, JOBS, self.Q),
                         manifests.render("volcano", FLEET, JOBS, self.Q))
        self.assertEqual(manifests.render("volcano", FLEET, JOBS, self.Q, part="scheduler"), [])


class KubeBinpackManifestTests(unittest.TestCase):
    def test_second_scheduler_scores_gpus_with_most_allocated(self):
        docs = manifests.render("default-binpack", FLEET, JOBS, {}, part="scheduler", kube_version="v1.36.2")
        self.assertEqual(kinds(docs), ["ServiceAccount", "ClusterRoleBinding", "ClusterRoleBinding", "RoleBinding",
                                       "ConfigMap", "Deployment"])
        config = yaml.safe_load(docs[4]["data"]["scheduler-config.yaml"])
        profile, = config["profiles"]
        self.assertEqual(profile["schedulerName"], "gsb-binpack")
        self.assertEqual(profile["pluginConfig"][0]["args"]["scoringStrategy"],
                         {"type": "MostAllocated", "resources": [{"name": "nvidia.com/gpu", "weight": 1}]})
        container = docs[5]["spec"]["template"]["spec"]["containers"][0]
        self.assertEqual(container["image"], "registry.k8s.io/kube-scheduler:v1.36.2")
        self.assertTrue(container["securityContext"]["runAsNonRoot"])
        self.assertEqual(manifests.render("kueue-binpack", FLEET, JOBS, {}, part="scheduler", kube_version="v1.36.2"), docs)

    def test_workloads_use_the_binpack_scheduler(self):
        train, _ = manifests.render("default-binpack", FLEET, JOBS, {}, part="jobs")
        self.assertEqual(train["spec"]["template"]["spec"]["schedulerName"], "gsb-binpack")
        q = {"research": 0.5, "product": 0.5}
        kq, = [d for d in manifests.render("kueue-binpack", FLEET, JOBS[:1], q, part="jobs")]
        plain, = manifests.render("kueue", FLEET, JOBS[:1], q, part="jobs")
        self.assertEqual(kq["metadata"]["labels"], plain["metadata"]["labels"])       # same LocalQueue
        self.assertEqual(kq["spec"]["template"]["spec"]["schedulerName"], "gsb-binpack")
        self.assertEqual(kinds(manifests.render("kueue-binpack", FLEET, JOBS, q, part="setup")),
                         kinds(manifests.render("kueue", FLEET, JOBS, q, part="setup")))


class KaiManifestTests(unittest.TestCase):
    Q = {"research": 0.5, "product": 0.5}

    def test_hierarchical_queues_with_gpu_quota(self):
        docs = manifests.render("kai", FLEET, JOBS, self.Q, part="setup")
        queues = [d for d in docs if d["kind"] == "Queue"]
        self.assertEqual([q["metadata"]["name"] for q in queues], ["gsb-parent", "gsb-product", "gsb-research"])
        self.assertTrue(all(q["apiVersion"] == "scheduling.run.ai/v2" for q in queues))
        leaf = queues[2]["spec"]
        self.assertEqual(leaf["parentQueue"], "gsb-parent")
        self.assertEqual(leaf["resources"]["gpu"], {"quota": 16, "limit": -1, "overQuotaWeight": 1})

    def test_jobs_use_kai_with_gang_annotation(self):
        train, nb = manifests.render("kai", FLEET, JOBS, self.Q, part="jobs")
        self.assertEqual(train["metadata"]["annotations"]["kai.scheduler/batch-min-member"], "2")
        self.assertNotIn("kai.scheduler/batch-min-member", nb["metadata"]["annotations"])
        pod = train["spec"]["template"]
        self.assertEqual(pod["spec"]["schedulerName"], "kai-scheduler")
        self.assertEqual(pod["metadata"]["labels"]["kai.scheduler/queue"], "gsb-research")

    def test_every_stack_renders_the_sample_trace(self):
        from gpu_sched_bench.fleet import load as load_fleet
        from gpu_sched_bench.presets import ALL_STACKS as STACKS, equal_quotas
        from gpu_sched_bench.trace import load as load_trace
        fleet, jobs = load_fleet(ROOT / "fleets/mixed-256.yaml"), load_trace(ROOT / "traces/mixed-256-8h.jsonl")
        for stack in STACKS:
            docs = manifests.render(stack, fleet, jobs, equal_quotas([j.team for j in jobs]), speedup=60)
            names = [(d["kind"], d["metadata"].get("namespace"), d["metadata"]["name"]) for d in docs]
            self.assertEqual(len(names), len(set(names)), stack)                       # no duplicate objects
            self.assertEqual(sum(1 for d in docs if d["kind"] == "Job"), len(jobs), stack)
