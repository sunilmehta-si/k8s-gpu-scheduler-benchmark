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

    def test_a_pool_cannot_relabel_its_gpus(self):
        # kwok writes the pool's labels last, so this one would have put L40S labels on nodes the model treats as H100.
        with self.assertRaisesRegex(FleetError, "nvidia.com/gpu.product"):
            parse(self.pool(labels={"nvidia.com/gpu.product": "NVIDIA-L40S"}))

    def test_the_reserved_labels_are_the_ones_kwok_sets(self):
        from gpu_sched_bench import kwok
        from gpu_sched_bench.fleet import RESERVED_LABELS
        node = kwok.node_manifests(parse(self.pool()))[0]
        self.assertEqual(set(RESERVED_LABELS), set(node["metadata"]["labels"]))


class SampleFleetTests(unittest.TestCase):
    def test_bundled_fleets_load(self):
        from pathlib import Path

        from gpu_sched_bench.fleet import load
        root = Path(__file__).resolve().parents[1] / "fleets"
        totals = {p.stem: load(p).total_gpus for p in sorted(root.glob("*.yaml"))}
        self.assertEqual(totals, {"dc-1024": 1024, "lab-32": 32, "mixed-256": 256})
