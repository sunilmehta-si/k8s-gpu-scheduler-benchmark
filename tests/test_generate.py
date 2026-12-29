import unittest

from gpu_sched_bench.generate import TraceSpec, generate


class GenerateTests(unittest.TestCase):
    def test_same_seed_same_trace_and_different_seed_differs(self):
        a, b = generate(TraceSpec(hours=2, seed=1)), generate(TraceSpec(hours=2, seed=1))
        self.assertEqual(a, b)
        self.assertNotEqual(a, generate(TraceSpec(hours=2, seed=2)))

    def test_shapes_follow_the_spec(self):
        jobs = generate(TraceSpec(hours=24, jobs_per_hour=60, max_gpus_per_node=4, seed=3))
        self.assertGreater(len(jobs), 1000)
        self.assertTrue(all(j.gpus_per_replica <= 4 for j in jobs))          # capped to the fleet's node size
        self.assertTrue(all(j.duration_s >= 60 for j in jobs))
        self.assertTrue(all(j.gang == (j.kind in ("training", "finetune") and j.replicas > 1) for j in jobs))
        self.assertEqual({j.kind for j in jobs}, {"training", "finetune", "inference", "notebook"})
        self.assertEqual({j.team for j in jobs}, {"research", "product", "platform"})
        arrivals = [j.arrival_s for j in jobs]
        self.assertEqual(arrivals, sorted(arrivals))
        self.assertLess(arrivals[-1], 24 * 3600)
        rate = len(jobs) / 24
        self.assertTrue(50 < rate < 70, rate)                                # Poisson around 60/hour


    def test_no_job_is_larger_than_the_cap_even_with_one_replica(self):
        # The cap only halved replicas, so a job of one replica kept its 4 or 8 GPUs whatever the cap said:
        # --max-job-share 0.1 on the 32-GPU lab (3 GPUs) wrote 8-GPU jobs, a quarter of the fleet each.
        jobs = generate(TraceSpec(hours=8, jobs_per_hour=20, max_gpus_per_node=8, max_job_gpus=3))
        self.assertEqual(max(j.gpus for j in jobs), 3)
        self.assertTrue(all(j.replicas >= 1 and j.gpus_per_replica >= 1 for j in jobs))
        uncapped = generate(TraceSpec(hours=8, jobs_per_hour=20, max_gpus_per_node=8))
        self.assertEqual([j.id for j in jobs], [j.id for j in uncapped])       # the same arrivals, only smaller jobs
        roomy = generate(TraceSpec(hours=8, jobs_per_hour=20, max_gpus_per_node=8, max_job_gpus=16))
        self.assertEqual([j for j in roomy if j.replicas == 1],
                         [j for j in uncapped if j.replicas == 1])             # a cap of a node or more shrinks none

    def test_cli_max_job_share_is_the_largest_job(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        from gpu_sched_bench.trace import parse
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["trace", "generate", "--fleet", str(Path(__file__).resolve().parents[1] / "fleets/lab-32.yaml"),
                                   "--max-job-share", "0.1"]), 0)
        self.assertLessEqual(max(j.gpus for j in parse(out.getvalue().splitlines())), 3)     # a tenth of 32 GPUs

    def test_every_generated_gang_has_enough_nodes_to_run_on(self):
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        from gpu_sched_bench.fleet import parse as parse_fleet
        from gpu_sched_bench.presets import equal_quotas, preset
        from gpu_sched_bench.sim import simulate
        from gpu_sched_bench.sweep import run_sweep
        from gpu_sched_bench.trace import load as load_trace
        # One 8-GPU node and eight 4-GPU nodes. Half the fleet is 20 GPUs, so two 8-GPU replicas passed the cap, and no
        # scheduler can ever run them together: four gangs of this trace deadlocked every stack.
        text = "name: t\npools:\n- {name: big, count: 1, gpus_per_node: 8}\n- {name: small, count: 8, gpus_per_node: 4}\n"
        with tempfile.TemporaryDirectory() as tmp:
            fleet, out = Path(tmp) / "fleet.yaml", Path(tmp) / "trace.jsonl"
            fleet.write_text(text)
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(main(["trace", "generate", "--fleet", str(fleet), "--rate", "5", "-o", str(out)]), 0)
            jobs = load_trace(out)
        self.assertEqual({j.replicas for j in jobs if j.gang and j.gpus_per_replica == 8}, set())
        self.assertIn(2, {j.replicas for j in jobs if j.gang})                # gangs that fit the small nodes stay gangs
        import yaml
        mixed = parse_fleet(yaml.safe_load(text))
        self.assertEqual(simulate(mixed, jobs, preset("kai", equal_quotas([j.team for j in jobs]))).unfinished, [])
        self.assertNotIn("unfinished_seeds", run_sweep(mixed, ["kai", "volcano"], [7], rate=5))      # the same trace


class PinTrainingTests(unittest.TestCase):
    def test_only_training_is_pinned(self):
        jobs = generate(TraceSpec(hours=12, jobs_per_hour=20, seed=4, pin_training="H100"))
        self.assertTrue(all(j.gpu_model == "H100" for j in jobs if j.kind == "training"))
        self.assertTrue(all(j.gpu_model == "" for j in jobs if j.kind != "training"))
        self.assertEqual([j.id for j in jobs], [j.id for j in generate(TraceSpec(hours=12, jobs_per_hour=20, seed=4))])

    def test_pinned_training_is_sized_for_the_nodes_it_is_pinned_to(self):
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        from gpu_sched_bench.fleet import load as load_fleet
        from gpu_sched_bench.trace import check_fits, load as load_trace
        root = Path(__file__).resolve().parents[1]
        fleet = load_fleet(root / "fleets/lab-32.yaml")          # two 8-GPU H100 nodes, four 4-GPU L40S nodes
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            out = str(Path(tmp) / "trace.jsonl")
            argv = ["trace", "generate", "--fleet", str(root / "fleets/lab-32.yaml"), "--pin-training", "NVIDIA-L40S",
                    "--max-job-share", "1", "-o", out]
            self.assertEqual(main(argv), 0)
            jobs = load_trace(out)
            check_fits(jobs, fleet.max_gpus_per_node, fleet.max_gpus_by_model)   # gsb simulate refused this trace
            training = [j for j in jobs if j.kind == "training"]
            self.assertTrue(training)
            self.assertEqual({j.gpus_per_replica for j in training}, {4})        # an L40S node has 4 GPUs, not 8
            self.assertLessEqual(max(j.gpus for j in training), 16)              # and the fleet has 16 L40S GPUs
            self.assertIn(8, {j.gpus_per_replica for j in jobs if j.kind == "finetune"})   # the others may use any node

    def test_cli_rejects_a_model_the_fleet_lacks(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        fleet = str(Path(__file__).resolve().parents[1] / "fleets/mixed-256.yaml")
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["trace", "generate", "--fleet", fleet, "--pin-training", "B200"]), 2)
            self.assertEqual(main(["trace", "generate", "--fleet", fleet, "--pin-training", "NVIDIA-H100-80GB-HBM3"]), 0)
