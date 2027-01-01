import unittest

from gpu_sched_bench.fleet import FleetError, parse

FLEET = {"name": "lab", "pools": [
    {"name": "h100", "count": 2, "gpus_per_node": 8, "price_per_gpu_hour": 2.5},
    {"name": "l4", "count": 3, "gpus_per_node": 2, "gpu_model": "NVIDIA-L4", "taints": ["gpu=l4:NoSchedule"]},
]}


class FleetTests(unittest.TestCase):
    def test_nodes_and_totals(self):
        fleet = parse(FLEET)
        self.assertEqual(fleet.total_gpus, 22)
        self.assertEqual(fleet.max_gpus_per_node, 8)
        self.assertEqual([n.name for n in fleet.nodes], ["h100-000", "h100-001", "l4-000", "l4-001", "l4-002"])
        self.assertEqual(fleet.nodes[0].price_per_gpu_hour, 2.5)

    def test_mistakes_are_explained(self):
        cases = {
            "must be a non-empty list": {"pools": []},
            "must be a DNS label": {"pools": [{"name": "H100", "count": 1, "gpus_per_node": 8}]},
            "count must be a positive integer": {"pools": [{"name": "a", "count": 0, "gpus_per_node": 8}]},
            "unknown key": {"pools": [{"name": "a", "count": 1, "gpus_per_node": 8, "gpu": 1}]},
            "taint": {"pools": [{"name": "a", "count": 1, "gpus_per_node": 8, "taints": ["bad"]}]},
            "Duplicate pool": {"pools": [{"name": "a", "count": 1, "gpus_per_node": 8}] * 2},
        }
        for message, data in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(FleetError, message):
                parse(data)


class PoolFieldTests(unittest.TestCase):
    def pool(self, **over):
        return {"pools": [{"name": "a", "count": 1, "gpus_per_node": 8, **over}]}

    def test_types_are_checked_rather_than_coerced(self):
        cases = [
            ("count must be a positive integer", self.pool(count=True)),             # was one node
            ("gpus_per_node must be a positive integer", self.pool(gpus_per_node=True)),
            ("cpu must be a positive integer", self.pool(cpu="lots")),               # was a bare ValueError
            ("cpu must be a positive integer", self.pool(cpu=0)),
            ("cpu must be a positive integer", self.pool(cpu=1.9)),                  # was truncated to 1
            ("memory_gib must be a positive integer", self.pool(memory_gib=-1)),
            ("price_per_gpu_hour must be a number", self.pool(price_per_gpu_hour=float("nan"))),
            ("price_per_gpu_hour must be a number", self.pool(price_per_gpu_hour=True)),
            ("labels must be a mapping", self.pool(labels=["a"])),                   # was an AttributeError
            ("taints must be a list", self.pool(taints="gpu=x:NoSchedule")),         # was read letter by letter
        ]
        for message, data in cases:
            with self.subTest(message=message, data=data["pools"][0]), self.assertRaisesRegex(FleetError, message):
                parse(data)

    def test_a_price_too_large_for_a_float_is_refused(self):
        # YAML reads a long run of digits as an integer of any size; checking it for infinity raised OverflowError.
        with self.assertRaisesRegex(FleetError, "price_per_gpu_hour must be a number"):
            parse(self.pool(price_per_gpu_hour=10 ** 400))
        self.assertEqual(parse(self.pool(price_per_gpu_hour=3)).pools[0].price_per_gpu_hour, 3.0)

    def test_a_gpu_model_must_be_a_node_label_value(self):
        # The model becomes the nvidia.com/gpu.product label of every kwok node in the pool. These were all accepted:
        # the first two gave Node manifests the API server refuses, and an empty `gpu_model:` named the model "None".
        for model in ("NVIDIA H100 80GB", "h100/80gb", None, ["H100"], {"name": "H100"}, True, "-h100", "h" * 64):
            with self.subTest(model=model), self.assertRaisesRegex(FleetError, "gpu_model .* must be a label value"):
                parse(self.pool(gpu_model=model))
        for model, read in (("NVIDIA-H100-80GB-HBM3", "NVIDIA-H100-80GB-HBM3"), ("Tesla_T4.v2", "Tesla_T4.v2"), (4090, "4090"),
                            ("h" * 63, "h" * 63)):
            with self.subTest(model=model):
                self.assertEqual(parse(self.pool(gpu_model=model)).pools[0].gpu_model, read)
        self.assertEqual(parse(self.pool()).pools[0].gpu_model, "NVIDIA-H100-80GB-HBM3")          # the default

    def test_a_key_that_is_not_text_is_an_unknown_key_not_a_traceback(self):
        # YAML reads `2:` as a number and `on:` as true; joining them into the message raised a TypeError.
        with self.assertRaisesRegex(FleetError, r"unknown key\(s\) 2, True, gpu"):
            parse({"pools": [{**self.pool()["pools"][0], "gpu": 1, 2: "x", True: "y"}]})

    def test_what_a_node_cannot_carry_is_refused_with_the_rule(self):
        # The API server refuses each of these on a Node. The fleet loaded, and gsb cluster run stopped at the nodes with
        # those of the pools before it already created.
        cases = [("name .* at most 59 characters", {"name": "h" * 60}),             # h...h-000 is a hostname label: 63
                 ("name .* at most 58 characters", {"name": "h" * 59, "count": 1001}),            # h...h-1000
                 ("must be a DNS label", {"name": "h100\n"}),                       # `name: |` keeps the line break
                 ("label 'node pool'", {"labels": {"node pool": "a"}}),
                 ("label 'a/b/c'", {"labels": {"a/b/c": "x"}}),
                 ("label 'tier'.*'big nodes'", {"labels": {"tier": "big nodes"}}),
                 ("label 'tier'", {"labels": {"tier": "x" * 64}}),
                 ("label 'tier'", {"labels": {"tier": ["a"]}}),
                 ("taint 'gpu=a/b:NoSchedule'", {"taints": ["gpu=a/b:NoSchedule"]}),
                 ("taint 'gpu/:NoSchedule'", {"taints": ["gpu/:NoSchedule"]})]
        for message, over in cases:
            with self.subTest(over=over), self.assertRaisesRegex(FleetError, message):
                parse(self.pool(**over))

    def test_two_taints_with_one_key_and_effect_are_refused(self):
        # A node's taints are unique by key and effect, whatever their values, and every kwok node has gsb's own already.
        for taints, repeated in ((["gpu=a:NoSchedule", "gpu=b:NoSchedule"], "gpu:NoSchedule"),
                                 (["gpu:NoExecute", "gpu=:NoExecute"], "gpu:NoExecute"),
                                 (["kwok.x-k8s.io/node=fake:NoSchedule"], "kwok.x-k8s.io/node:NoSchedule")):
            with self.subTest(taints=taints), self.assertRaisesRegex(FleetError, f"more than one taint {repeated}"):
                parse(self.pool(taints=taints))
        both = ["gpu=a:NoSchedule", "gpu=a:NoExecute", "team=a:NoSchedule", "kwok.x-k8s.io/node=fake:NoExecute"]
        self.assertEqual(parse(self.pool(taints=both)).pools[0].taints, tuple(both))

    def test_labels_and_taints_kubernetes_accepts_still_load(self):
        pool = parse(self.pool(name="h" * 59, labels={"gsb.io/tier": "training", "spot": True, "rack": 7, "empty": "", "none": None},
                               taints=["nvidia.com/gpu=present:NoSchedule", "dedicated:NoExecute", "a=:PreferNoSchedule"])).pools[0]
        # `spot: true` is the text true in the file; it became the label value "True", and an empty one "None"
        self.assertEqual(pool.labels, {"gsb.io/tier": "training", "spot": "true", "rack": "7", "empty": "", "none": ""})
        self.assertEqual(len(pool.taints), 3)

    def test_a_pool_cannot_relabel_its_gpus(self):
        # kwok writes the pool's labels last, so this one would have put L40S labels on nodes the model treats as H100.
        with self.assertRaisesRegex(FleetError, "nvidia.com/gpu.product"):
            parse(self.pool(labels={"nvidia.com/gpu.product": "NVIDIA-L40S"}))

    def test_the_reserved_labels_are_the_ones_kwok_sets(self):
        from gpu_sched_bench import kwok
        from gpu_sched_bench.fleet import RESERVED_LABELS
        node = kwok.node_manifests(parse(self.pool()))[0]
        self.assertEqual(set(RESERVED_LABELS), set(node["metadata"]["labels"]))


class FleetFileTests(unittest.TestCase):
    def test_a_value_yaml_cannot_build_is_refused_not_a_traceback(self):
        # YAML reads 2026-02-30 as a date and a run of digits as an integer; Python has no such date and, past 4,300
        # digits, no such integer. Both raised a plain ValueError, which gsb fleet and gsb ablate do not catch.
        import io
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path

        from gpu_sched_bench.cli import main
        from gpu_sched_bench.fleet import load
        pools = "pools: [{name: a, count: 1, gpus_per_node: 8%s}]\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fleet.yaml"
            for text in ("name: 2026-02-30\n" + pools % "", "name: lab\n" + pools % (", price_per_gpu_hour: " + "9" * 5000)):
                path.write_text(text)
                with self.subTest(text=text[:20]):
                    with self.assertRaisesRegex(FleetError, "fleet.yaml is not valid YAML"):
                        load(path)
                    for argv in (["fleet", "summary", str(path)],
                                 ["ablate", "--fleet", str(path), "--trace", "traces/lab-32-smoke.jsonl"]):
                        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()):
                            self.assertEqual(main(argv), 2)
                        self.assertIn(str(path), err.getvalue())


class SampleFleetTests(unittest.TestCase):
    def test_bundled_fleets_load(self):
        from pathlib import Path

        from gpu_sched_bench.fleet import load
        root = Path(__file__).resolve().parents[1] / "fleets"
        totals = {p.stem: load(p).total_gpus for p in sorted(root.glob("*.yaml"))}
        self.assertEqual(totals, {"dc-1024": 1024, "lab-32": 32, "mixed-256": 256})
