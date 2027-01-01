"""A GPU fleet: pools of identical nodes. The same fleet drives the simulator and the kwok cluster."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

NAME = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
# Labels the kwok nodes get from the pool itself; a pool's own labels may not replace them, or the cluster's nodes
# would differ from the fleet the model schedules on.
# A label's value as the API server checks it. A pool's GPU model is the nvidia.com/gpu.product label of its kwok nodes
# and the node selector of the jobs that require it.
LABEL_VALUE = re.compile(r"([A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?)?")
RESERVED_LABELS = ("kubernetes.io/hostname", "kubernetes.io/os", "type", "gsb.io/pool", "nvidia.com/gpu.product",
                   "nvidia.com/gpu.count")


# A label's or a taint's key: a name, with a DNS subdomain and a slash before it if it has a prefix.
LABEL_KEY = re.compile(r"(?=[^/]{1,253}/|[^/]*$)([a-z0-9]([-a-z0-9.]*[a-z0-9])?/)?[A-Za-z0-9]([-A-Za-z0-9_.]{0,61}[A-Za-z0-9])?")
TAINT = re.compile(r"(?P<key>[^=:]+)(=(?P<value>[^=:]*))?:(?P<effect>NoSchedule|PreferNoSchedule|NoExecute)")
OWN_TAINT = ("kwok.x-k8s.io/node", "NoSchedule")       # key and effect of the taint kwok.py puts on every node


def _label_value(value) -> str | None:
    """A label value as the text the file shows: `spot: true` is "true" and an empty value is "". None for a list, a
    mapping, or text that the API server refuses."""
    if isinstance(value, bool):
        value = str(value).lower()
    elif value is None:
        value = ""
    elif isinstance(value, (int, float)):
        value = str(value)
    return value if isinstance(value, str) and LABEL_VALUE.fullmatch(value) else None


def _positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


class FleetError(ValueError):
    pass


@dataclass(frozen=True)
class Pool:
    name: str
    count: int                      # number of nodes
    gpus_per_node: int
    gpu_model: str = "NVIDIA-H100-80GB-HBM3"
    price_per_gpu_hour: float = 0.0  # used for cost per team / model; 0 disables cost
    cpu: int = 96                   # per node, for the kwok manifests
    memory_gib: int = 1024
    labels: dict[str, str] = field(default_factory=dict)
    taints: tuple[str, ...] = ()    # "key=value:Effect"


@dataclass(frozen=True)
class Node:
    name: str
    pool: str
    gpus: int
    gpu_model: str
    price_per_gpu_hour: float


@dataclass(frozen=True)
class Fleet:
    name: str
    pools: tuple[Pool, ...]

    @property
    def nodes(self) -> list[Node]:
        return [Node(f"{p.name}-{i:03d}", p.name, p.gpus_per_node, p.gpu_model, p.price_per_gpu_hour)
                for p in self.pools for i in range(p.count)]

    @property
    def total_gpus(self) -> int:
        return sum(p.count * p.gpus_per_node for p in self.pools)

    @property
    def max_gpus_per_node(self) -> int:
        return max(p.gpus_per_node for p in self.pools)

    @property
    def max_gpus_by_model(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in self.pools:
            out[p.gpu_model] = max(out.get(p.gpu_model, 0), p.gpus_per_node)
        return out

    @property
    def node_shapes(self) -> tuple[tuple[str, int], ...]:
        """(GPU model, GPUs) of every node."""
        return tuple((p.gpu_model, p.gpus_per_node) for p in self.pools for _ in range(p.count))


def _pool(raw: dict, where: str) -> Pool:
    if not isinstance(raw, dict):
        raise FleetError(f"{where} must be a mapping.")
    unknown = set(raw) - {"name", "count", "gpus_per_node", "gpu_model", "price_per_gpu_hour", "cpu", "memory_gib",
                          "labels", "taints"}
    if unknown:
        raise FleetError(f"{where}: unknown key(s) {', '.join(sorted(map(str, unknown)))}.")
    name = str(raw.get("name", ""))
    if not NAME.fullmatch(name):
        raise FleetError(f"{where}: name '{name}' must be a DNS label (lowercase letters, digits and '-').")
    for key in ("count", "gpus_per_node"):
        if not _positive_int(raw.get(key)):
            raise FleetError(f"{where} ({name}): {key} must be a positive integer.")
    index = len(f"{raw['count'] - 1:03d}")
    if len(name) + 1 + index > 63:
        raise FleetError(f"{where}: name '{name}' must be at most {62 - index} characters: its nodes are named "
                         f"{name[:8]}...-{'0' * index}, and a node's hostname label holds 63.")
    for key in ("cpu", "memory_gib"):
        if key in raw and not _positive_int(raw[key]):
            raise FleetError(f"{where} ({name}): {key} must be a positive integer.")
    price = raw.get("price_per_gpu_hour", 0.0)
    try:
        priced = isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price >= 0
    except OverflowError:       # an integer too large for a float, which YAML reads at any length
        priced = False
    if not priced:
        raise FleetError(f"{where} ({name}): price_per_gpu_hour must be a number >= 0.")
    model = raw.get("gpu_model", Pool.gpu_model)
    if isinstance(model, int) and not isinstance(model, bool):
        model = str(model)                             # gpu_model: 4090
    if not isinstance(model, str) or not LABEL_VALUE.fullmatch(model):
        raise FleetError(f"{where} ({name}): gpu_model {model!r} must be a label value: at most 63 letters, digits, '-', "
                         "'_' and '.', starting and ending with a letter or digit.")
    labels = raw.get("labels") or {}
    if not isinstance(labels, dict):
        raise FleetError(f"{where} ({name}): labels must be a mapping.")
    reserved = sorted(set(map(str, labels)) & set(RESERVED_LABELS))
    if reserved:
        raise FleetError(f"{where} ({name}): label(s) {', '.join(reserved)} are set from the pool and can't be overridden.")
    for key, value in labels.items():
        if not LABEL_KEY.fullmatch(str(key)) or _label_value(value) is None:
            raise FleetError(f"{where} ({name}): label {str(key)!r} with value {value!r} is not one a node can carry: a key "
                             "is an optional DNS prefix and '/', then a name, and names and values are at most 63 letters, "
                             "digits, '-', '_' and '.', starting and ending with a letter or digit.")
    taints = raw.get("taints") or []
    if not isinstance(taints, list):
        raise FleetError(f"{where} ({name}): taints must be a list.")
    taints = tuple(taints)
    seen = {OWN_TAINT}
    for t in taints:
        m = TAINT.fullmatch(t) if isinstance(t, str) else None
        if not m or not LABEL_KEY.fullmatch(m["key"]) or not LABEL_VALUE.fullmatch(m["value"] or ""):
            raise FleetError(f"{where} ({name}): taint '{t}' must look like key=value:NoSchedule, with a key and value a "
                             "label could have.")
        if (m["key"], m["effect"]) in seen:
            raise FleetError(f"{where} ({name}): more than one taint {m['key']}:{m['effect']}: a node holds one per key and "
                             f"effect, and every kwok node has {':'.join(OWN_TAINT)}.")
        seen.add((m["key"], m["effect"]))
    return Pool(name=name, count=raw["count"], gpus_per_node=raw["gpus_per_node"],
                gpu_model=model, price_per_gpu_hour=float(price),
                cpu=int(raw.get("cpu", Pool.cpu)), memory_gib=int(raw.get("memory_gib", Pool.memory_gib)),
                labels={str(k): _label_value(v) for k, v in labels.items()}, taints=taints)


def parse(data: dict) -> Fleet:
    if not isinstance(data, dict):
        raise FleetError("A fleet file must be a mapping with 'name' and 'pools'.")
    pools_raw = data.get("pools")
    if not isinstance(pools_raw, list) or not pools_raw:
        raise FleetError("'pools' must be a non-empty list.")
    pools = tuple(_pool(p, f"pools[{i}]") for i, p in enumerate(pools_raw, start=1))
    names = [p.name for p in pools]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        raise FleetError(f"Duplicate pool name(s): {', '.join(dupes)}.")
    return Fleet(name=str(data.get("name", "fleet")), pools=pools)


def load(path: str | Path) -> Fleet:
    import yaml
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise FleetError(f"{path} is not UTF-8 text ({exc.reason} at byte {exc.start}); a fleet is a YAML file.") from exc
    except (yaml.YAMLError, ValueError) as exc:     # ValueError: a date or a number that Python cannot hold
        raise FleetError(f"{path} is not valid YAML: {exc}") from exc
    return parse(data)
