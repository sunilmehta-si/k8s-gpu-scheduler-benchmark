import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ScriptTests(unittest.TestCase):
    def test_scripts_are_valid_bash_and_executable(self):
        scripts = sorted((ROOT / "scripts").glob("*.sh"))
        self.assertTrue(scripts)
        for script in scripts:
            with self.subTest(script=script.name):
                self.assertEqual(subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode, 0)
                self.assertTrue(script.stat().st_mode & 0o111, "not executable")
                self.assertIn("set -euo pipefail", script.read_text())

    def test_fetch_cluster_runs_downloads_each_new_run_once_from_the_chosen_branch(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            gh = tmp / "bin/gh"
            # A stand-in gh: `run list` prints two run ids; `run download` makes the --dir it is given.
            gh.write_text('#!/bin/bash\necho "$*" >> "$GH_LOG"\n'
                          'if [ "$1 $2" = "run list" ]; then printf "7\\n8\\n"; exit 0; fi\n'
                          'while [ $# -gt 0 ]; do [ "$1" = --dir ] && mkdir -p "$2/cluster-kai"; shift; done\n')
            gh.chmod(0o755)
            (tmp / "out/7").mkdir(parents=True)                                    # already downloaded: kept
            env = {**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "GH_LOG": str(tmp / "log"),
                   "GSB_BRANCH": "improvements"}
            proc = subprocess.run(["bash", str(ROOT / "scripts/fetch-cluster-runs.sh"), str(tmp / "out")], env=env,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            log = (tmp / "log").read_text().splitlines()
            self.assertIn("--branch improvements", log[0])
            self.assertEqual([line.split()[2] for line in log[1:]], ["8"])           # only the new run
            self.assertTrue((tmp / "out/8/cluster-kai").is_dir())
            self.assertFalse((tmp / "out/8.partial").exists())

    def test_fetch_cluster_runs_starts_an_interrupted_download_again(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "bin").mkdir()
            gh = tmp / "bin/gh"
            # A stand-in gh that, like the real one, will not write over a file that is already there.
            gh.write_text('#!/bin/bash\nif [ "$1 $2" = "run list" ]; then echo 8; exit 0; fi\n'
                          'while [ $# -gt 0 ]; do if [ "$1" = --dir ]; then f="$2/cluster-kai/cluster-kai.json"\n'
                          '  [ -e "$f" ] && { echo "error downloading cluster-kai: file exists" >&2; exit 1; }\n'
                          '  mkdir -p "$2/cluster-kai"; echo whole > "$f"; fi; shift; done\n')
            gh.chmod(0o755)
            # What a fetch that was cut off leaves behind: half of run 8, under its .partial name.
            for stale in ("cluster-kai/cluster-kai.json", "cluster-volcano/cluster-volcano.json"):
                (tmp / "out/8.partial" / stale).parent.mkdir(parents=True)
                (tmp / "out/8.partial" / stale).write_text("cut off")
            env = {**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}
            proc = subprocess.run(["bash", str(ROOT / "scripts/fetch-cluster-runs.sh"), str(tmp / "out")], env=env,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)            # it failed on "file exists", every time after
            self.assertEqual((tmp / "out/8/cluster-kai/cluster-kai.json").read_text(), "whole\n")
            self.assertFalse((tmp / "out/8/cluster-volcano").exists())   # nothing of the cut-off download is kept
            self.assertFalse((tmp / "out/8.partial").exists())

    def test_fetch_cluster_runs_passes_over_a_run_whose_artifacts_have_expired(self):
        # GitHub deletes artifacts after 90 days, and gh then fails with this message. The script stopped there with exit
        # 1, so `fetch-cluster-runs.sh runs && gsb repeats runs` never reached gsb once the oldest run had expired.
        import os
        import tempfile
        for message, code in (("no valid artifacts found to download", 0), ("HTTP 401: Bad credentials", 1)):
            with self.subTest(message=message), tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                gh = tmp / "gh"
                gh.write_text('#!/bin/bash\nif [ "$1 $2" = "run list" ]; then printf "9\\n8\\n7\\n"; exit 0; fi\n'
                              f'[ "$3" = 8 ] && {{ echo "{message}" >&2; exit 1; }}\n'
                              'while [ $# -gt 0 ]; do [ "$1" = --dir ] && mkdir -p "$2/cluster-kai"; shift; done\n')
                gh.chmod(0o755)
                proc = subprocess.run(["bash", str(ROOT / "scripts/fetch-cluster-runs.sh"), str(tmp / "out")],
                                      env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"}, capture_output=True, text=True)
                self.assertEqual(proc.returncode, code, proc.stderr)
                self.assertIn(message, proc.stderr)                      # any other failure still stops, and says why
                self.assertEqual(sorted(p.name for p in (tmp / "out").iterdir()), ["7", "9"] if code == 0 else ["9"])

    def test_every_download_a_script_applies_is_checked_against_a_pinned_sha256(self):
        import re
        pins = dict(line.split("=", 1) for line in (ROOT / "cluster/versions.env").read_text().splitlines()
                    if line and not line.startswith("#"))
        for script in sorted((ROOT / "scripts").glob("*.sh")):
            text = script.read_text()
            with self.subTest(script=script.name):
                # kubectl and helm never read a URL directly; every fetched file goes through fetch_checked
                self.assertNotRegex(text, r"kubectl apply[^\n]*-f\s+\"?https?://")
                self.assertNotRegex(text, r"helm (upgrade|install)[^\n]*oci://")
                for sha in re.findall(r"fetch_checked \"[^\"]+\" (?:\\\n\s*)?\"\$(\w+)\"", text):
                    self.assertRegex(pins[sha], r"^[0-9a-f]{64}$")
                for ref in re.findall(r"\?ref=\$(\w+)", text) + re.findall(r"volcano/\$(\w+)/", text):
                    self.assertRegex(pins[ref], r"^[0-9a-f]{40}$", "fetched from a commit, not a tag")
        self.assertIn('"$KAI_CHART_SHA256"', (ROOT / "scripts/install-kai.sh").read_text())

    def test_fetch_checked_returns_the_file_only_when_its_sha256_is_the_pinned_one(self):
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "manifest.yaml"
            src.write_text("kind: Namespace\n")
            good = hashlib.sha256(src.read_bytes()).hexdigest()
            for want, ok in ((good, True), ("0" * 64, False)):
                probe = f'source scripts/lib.sh; f="$(fetch_checked "file://{src}" {want})"; cat "$f"'
                out = subprocess.run(["bash", "-c", probe], cwd=ROOT, capture_output=True, text=True)
                with self.subTest(ok=ok):
                    self.assertEqual(out.returncode == 0, ok, out.stderr)
                    self.assertEqual(out.stdout, "kind: Namespace\n" if ok else "")
                    if not ok:
                        self.assertIn("refusing file://", out.stderr)

    def test_kwok_stages_include_the_delayed_pod_completion(self):
        text = (ROOT / "scripts/cluster-up.sh").read_text()
        self.assertIn("pod/general", text)            # the fast pod stages complete pods immediately
        self.assertIn('. "$(dirname "$0")/lib.sh"', text)                 # KWOK_VERSION comes from versions.env

    def test_every_version_lives_in_versions_env_and_the_environment_can_override_it(self):
        pins = dict(line.split("=", 1) for line in (ROOT / "cluster/versions.env").read_text().splitlines()
                    if line and not line.startswith("#"))
        for script in sorted((ROOT / "scripts").glob("*.sh")):
            text = script.read_text()
            with self.subTest(script=script.name):
                self.assertNotRegex(text, r"_VERSION:-", "a version default belongs in cluster/versions.env")
                for used in set(__import__("re").findall(r"\$\{?([A-Z]+_VERSION)\b", text)):
                    self.assertIn(used, pins)
        self.assertRegex(pins["KIND_NODE_IMAGE"], r"^kindest/node:v[\d.]+@sha256:[0-9a-f]{64}$")
        probe = 'source scripts/lib.sh; echo "$KAI_VERSION $KUEUE_VERSION"'
        out = subprocess.run(["bash", "-c", probe], cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(out.stdout.split(), [pins["KAI_VERSION"], pins["KUEUE_VERSION"]])
        out = subprocess.run(["bash", "-c", probe], cwd=ROOT, capture_output=True, text=True,
                             env={"PATH": "/usr/bin:/bin", "KAI_VERSION": "9.9.9"})
        self.assertEqual(out.stdout.split()[0], "9.9.9")

    def test_a_version_set_without_its_checksums_and_commits_is_refused(self):
        # Volcano is fetched by commit, so VOLCANO_VERSION alone installed the pinned release and then said the other one
        # was ready: a run measured on it would have carried the wrong version. The others stopped at a SHA-256 mismatch.
        import tempfile
        cases = [("install-volcano.sh", {"VOLCANO_VERSION": "v1.15.0"}, "VOLCANO_COMMIT"),
                 ("install-volcano.sh", {"VOLCANO_VERSION": "v1.15.0", "VOLCANO_COMMIT": "c" * 40}, "VOLCANO_MANIFEST_SHA256"),
                 ("install-kueue.sh", {"KUEUE_VERSION": "v0.20.5"}, "KUEUE_MANIFEST_SHA256"),
                 ("install-kai.sh", {"KAI_VERSION": "0.18.7"}, "KAI_CHART_SHA256"),
                 ("cluster-up.sh", {"KWOK_VERSION": "v0.7.0", "KWOK_MANIFEST_SHA256": "d" * 64}, "KWOK_COMMIT")]
        pins = dict(line.split("=", 1) for line in (ROOT / "cluster/versions.env").read_text().splitlines()
                    if line and not line.startswith("#"))
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "calls"
            for tool in ("kind", "kubectl", "helm", "curl"):
                fake = Path(d) / tool
                fake.write_text(f"#!/bin/sh\necho \"{tool} $*\" >> {log}\n"
                                "[ \"$1 $2\" = \"config current-context\" ] && echo kind-gsb\nexit 0\n")
                fake.chmod(0o755)
            for script, env, missing in cases:
                log.write_text("")
                out = subprocess.run(["bash", f"scripts/{script}"], cwd=ROOT, capture_output=True, text=True,
                                     env={"PATH": f"{d}:/usr/bin:/bin", **env})
                with self.subTest(script=script, env=env):
                    self.assertEqual(out.returncode, 1, out.stdout)
                    self.assertRegex(out.stderr, rf"_VERSION is set to {re.escape(next(iter(env.values())))}, but {missing} is ")
                    self.assertNotRegex(log.read_text(), r"curl|helm|create|apply")        # before anything is done
        # All of a release's pins together, or the pinned version spelled out (as CI does), are let through.
        for env in ({"VOLCANO_VERSION": "v1.15.0", "VOLCANO_COMMIT": "c" * 40, "VOLCANO_MANIFEST_SHA256": "d" * 64},
                    {"VOLCANO_VERSION": pins["VOLCANO_VERSION"]}, {"VOLCANO_MANIFEST_SHA256": "d" * 64}):
            probe = "source scripts/lib.sh; require_matching_pins VOLCANO_VERSION VOLCANO_COMMIT VOLCANO_MANIFEST_SHA256"
            out = subprocess.run(["bash", "-c", probe], cwd=ROOT, capture_output=True, text=True,
                                 env={"PATH": "/usr/bin:/bin", **env})
            with self.subTest(env=env):
                self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("KAI_VERSION=0.18.7 KAI_CHART_SHA256=", (ROOT / "docs/cluster-runs.md").read_text())

    def cluster_up(self, existing="", **env):
        """Run cluster-up.sh with stand-ins for kind, kubectl and curl; returns the result and the calls it made."""
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "calls"
            for tool, body in (("kind", f'[ "$1" = get ] && printf "{existing}"'), ("kubectl", ":"),
                               ("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && printf "kind: List\\n" > "$2"; shift; done')):
                fake = Path(d) / tool
                fake.write_text(f"#!/bin/sh\necho \"{tool} $*\" >> {log}\n{body}\nexit 0\n")
                fake.chmod(0o755)
            sha = hashlib.sha256(b"kind: List\n").hexdigest()
            out = subprocess.run(["bash", "scripts/cluster-up.sh"], cwd=ROOT, capture_output=True, text=True,
                                 env={"PATH": f"{d}:/usr/bin:/bin", "KWOK_MANIFEST_SHA256": sha, **env})
            return out, log.read_text().splitlines()

    def test_cluster_up_creates_the_cluster_from_the_pinned_node_image(self):
        # Without --image, kind picks the image it was built with: the Kubernetes version came from whichever kind the
        # machine had, and the KIND_NODE_IMAGE pin, or an override of it, did nothing.
        pinned = next(line.split("=", 1)[1] for line in (ROOT / "cluster/versions.env").read_text().splitlines()
                      if line.startswith("KIND_NODE_IMAGE="))
        for env, image in (({}, pinned), ({"KIND_NODE_IMAGE": "kindest/node:v9.9.9"}, "kindest/node:v9.9.9")):
            with self.subTest(image=image):
                out, calls = self.cluster_up(**env)
                self.assertEqual(out.returncode, 0, out.stderr)
                (create,) = [c for c in calls if c.startswith("kind create cluster")]
                self.assertIn(f"--image {image}", create)
        out, calls = self.cluster_up(existing="gsb\\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertFalse([c for c in calls if "create" in c])                    # an existing cluster is reused as it is


class KindContextTests(unittest.TestCase):
    """The install scripts change the whole cluster; they must refuse one that is not kind."""

    def installers(self):
        return sorted(p for p in (ROOT / "scripts").glob("install-*.sh"))

    def test_every_installer_checks_the_context_first(self):
        for script in self.installers():
            text = script.read_text()
            with self.subTest(script=script.name):
                if "require_kind_context" not in text:      # delegates to installers that check
                    called = __import__("re").findall(r"(install-[\w-]+\.sh)", text.split("\n", 2)[2])
                    self.assertTrue(called, "neither checks the context nor delegates")
                    for name in called:
                        self.assertIn("require_kind_context", (ROOT / "scripts" / name).read_text())
                    continue
                before = text.split("require_kind_context", 1)[0]
                self.assertNotRegex(before, r"\b(kubectl|helm|\$GSB)\b.*(apply|upgrade|install)")

    def run_installer(self, context, **env):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "calls"
            for tool in ("kubectl", "helm"):
                fake = Path(d) / tool
                fake.write_text(f"#!/bin/sh\necho \"{tool} $*\" >> {log}\n"
                                f"[ \"$1 $2\" = \"config current-context\" ] && echo {context}\nexit 0\n")
                fake.chmod(0o755)
            # A stand-in curl, so the test needs no network: it writes a fixed manifest to the -o path, and the
            # pinned SHA-256 is set to that manifest's (the environment overrides cluster/versions.env).
            curl = Path(d) / "curl"
            curl.write_text(f"#!/bin/sh\necho \"curl $*\" >> {log}\n"
                            "while [ $# -gt 0 ]; do [ \"$1\" = -o ] && printf 'kind: List\\n' > \"$2\"; shift; done\n")
            curl.chmod(0o755)
            import hashlib
            sha = hashlib.sha256(b"kind: List\n").hexdigest()
            out = subprocess.run(["bash", "scripts/install-kueue.sh"], cwd=ROOT, capture_output=True, text=True,
                                 env={"PATH": f"{d}:/usr/bin:/bin", "KUEUE_MANIFEST_SHA256": sha, **env})
            return out, log.read_text() if log.exists() else ""

    def test_refuses_a_real_cluster_and_changes_nothing(self):
        out, calls = self.run_installer("gke_prod_europe-west4_main")
        self.assertEqual(out.returncode, 1)
        self.assertIn("not a kind cluster", out.stderr)
        self.assertNotIn("apply", calls)

    def test_installs_on_kind_or_when_overridden(self):
        for context, env in (("kind-gsb", {}), ("test", {"GSB_ALLOW_ANY_CONTEXT": "1"})):
            with self.subTest(context=context):
                out, calls = self.run_installer(context, **env)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn("kubectl apply --server-side", calls)
                self.assertIn("curl -fsSL", calls)                            # fetched, checked, then applied
