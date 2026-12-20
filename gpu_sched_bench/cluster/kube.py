"""A thin kubectl wrapper. Using the CLI (not a client library) keeps the dependency list at PyYAML and means the
benchmark talks to the cluster exactly the way an operator would, with the same kubeconfig and context."""
from __future__ import annotations

import json
import subprocess


class KubeError(RuntimeError):
    pass


def require_kind(context: str, allow_any: bool = False) -> None:
    """gsb cluster run creates fake GPU Nodes and benchmark Jobs. On a real cluster the fake nodes would take real
    pods, so it runs only on a kind cluster unless told otherwise."""
    if not allow_any and not context.startswith("kind-"):
        raise KubeError(f"context {context or '(none)'!r} is not a kind cluster; gsb cluster run creates fake GPU nodes "
                        "and would change it. Use --context kind-<name>, or --allow-any-context if this is a test cluster.")


class Kubectl:
    def __init__(self, context: str | None = None, binary: str = "kubectl", timeout: int = 120):
        self.base = [binary] + (["--context", context] if context else [])
        self.timeout = timeout

    def run(self, *args: str, stdin: str | None = None) -> str:
        try:
            proc = subprocess.run([*self.base, *args], input=stdin, capture_output=True, text=True, timeout=self.timeout)
        except FileNotFoundError as exc:
            raise KubeError(f"{self.base[0]} not found; install kubectl") from exc
        except subprocess.TimeoutExpired as exc:
            raise KubeError(f"kubectl {' '.join(args[:3])} timed out after {self.timeout}s") from exc
        if proc.returncode != 0:
            raise KubeError(f"kubectl {' '.join(args[:3])} failed: {proc.stderr.strip()[:400]}")
        return proc.stdout

    def current_context(self) -> str:
        """The context commands go to: the one given, or the kubeconfig's current one."""
        return self.base[2] if len(self.base) > 2 else self.run("config", "current-context").strip()

    def apply(self, manifest_yaml: str, server_side: bool = False) -> str:
        args = ["apply", "-f", "-"] + (["--server-side", "--force-conflicts"] if server_side else [])
        return self.run(*args, stdin=manifest_yaml)

    def get_json(self, *args: str) -> dict:
        out = self.run("get", *args, "-o", "json")
        try:
            return json.loads(out)
        except ValueError as exc:
            raise KubeError(f"kubectl get {' '.join(args)} returned invalid JSON") from exc


class FakeKubectl:
    """Records applies and answers `get` from canned objects; used by tests and dry runs."""

    def __init__(self, objects: dict[str, dict] | None = None):
        self.applied: list[str] = []
        self.objects = objects or {}

    def apply(self, manifest_yaml: str, server_side: bool = False) -> str:
        self.applied.append(manifest_yaml)
        return ""

    def get_json(self, *args: str) -> dict:
        if args[0] == "nodes" and "nodes" not in self.objects:     # applied nodes are Ready at once
            import yaml
            nodes = [d for chunk in self.applied for d in yaml.safe_load_all(chunk) if isinstance(d, dict) and d.get("kind") == "Node"]
            return {"items": [{**n, "status": {**n.get("status", {}), "conditions": [{"type": "Ready", "status": "True"}]}}
                              for n in nodes]}
        return self.objects.get(args[0], {"items": []})
