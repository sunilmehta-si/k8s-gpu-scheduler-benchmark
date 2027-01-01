# Running the real schedulers

`gsb simulate` predicts; a cluster run checks the prediction against the real scheduler. Both write the same
results schema and are measured by the same code, so they can be compared metric by metric.

## What runs where

| Piece | Real | Simulated |
|---|---|---|
| Kubernetes API server, the scheduler under test, its controllers and webhooks | yes | |
| GPU nodes | Node objects with `nvidia.com/gpu` capacity | no kubelet, no hardware (kwok) |
| Workloads | Jobs and pods created by the stack's own controllers | pods "run" for the trace duration / speedup, then succeed (kwok) |

So placement, queueing, quotas, gang behaviour and preemption are the scheduler's own. GPU performance, network
topology and container start-up are not part of the measurement.

## Run it yourself

Needs Docker, [kind](https://kind.sigs.k8s.io/), kubectl, and Helm for KAI.

```bash
pip install -e .
scripts/cluster-up.sh                       # kind cluster + kwok with delayed pod completion
scripts/install-kai.sh                      # or install-<stack>.sh for any other stack; nothing for "default"
gsb cluster run --stack kai --fleet fleets/lab-32.yaml --trace traces/lab-32-smoke.jsonl \
  --speedup 300 --strict -o cluster-kai.json
gsb simulate --stacks kai --fleet fleets/lab-32.yaml --trace traces/lab-32-smoke.jsonl -o model-kai.json
gsb compare model-kai.json cluster-kai.json
```

Use a fresh cluster per stack: schedulers installed side by side would compete for the same pods. Use one per run
as well, or delete the `gsb-*` namespaces in between: `gsb cluster run` stops when the cluster still holds benchmark
pods from an earlier run, because applying the same Jobs again starts nothing and the old pods would be read as the
new run's. It also stops when the cluster holds fake nodes of another fleet, which the pods could run on; before a run
with another fleet, remove them with `kubectl delete node -l type=kwok`.

Both `gsb cluster run` and the install scripts refuse a kubectl context that is not a kind cluster (`kind-*`):
they add fake GPU nodes and cluster-wide schedulers, which a real cluster would start using. For a throwaway test
cluster that is not kind, pass `--allow-any-context` to `gsb cluster run` and set `GSB_ALLOW_ANY_CONTEXT=1` for the
scripts.

`gsb cluster run` creates the kwok GPU nodes, waits until each is Ready and carries only its own taints (a node kwok
has not yet marked Ready can still have the `node.kubernetes.io/not-ready` taint, so an early pod would see only some
of the nodes), applies the stack's queues and quotas
(retrying while admission webhooks start), submits each job at its arrival time divided by `--speedup`, waits until every pod has succeeded or
`--timeout` passes, and collects each pod's node and its scheduled, started and finished times.

## How a run is checked

Every run makes two checks and records both as `runtime_check` in the results. With `--strict` the command exits 1
when either fails. Both catch a misconfigured kwok, which otherwise produces plausible-looking but meaningless numbers.

- **Runtime:** each pod's observed runtime against its expected runtime (trace duration / speedup). The median ratio
  must be within 0.75–1.33x.
- **Start lag:** the time from a pod being bound to a node (`PodScheduled`) to it starting. The median must be at
  most 2 wall seconds; at 300x, each second is five trace minutes of GPUs held idle.

It caught exactly that during development. kwok picks a random completion delay between
`pod-complete.stage.kwok.x-k8s.io/delay` and `.../jitter-delay`, and uses the jitter value outright when it is not
larger (`Stage.Delay` in kwok's `pkg/utils/lifecycle/lifecycle.go`). A jitter of `0s` therefore means *no* delay,
and leaving it out caps every delay at kwok's 5-second default. The manifests set both annotations to the same value,
in milliseconds (kwok parses it with Go's `time.ParseDuration`): rounded to whole seconds, as they once were, a 452 s
notebook ran 600 trace seconds at 300x.

kwok's `stage-fast.yaml` release asset completes pods immediately; `scripts/cluster-up.sh` installs the
`pod/general` stages instead, which read the delay annotations.

The start-lag check exists because of the second bug, which the runtime check could not see. Before a pod runs,
kwok's `pod-create` stage (pod IP, Initialized) and then its `pod-ready` stage each wait 1 second plus up to 5 seconds
of jitter. Pods then ran exactly their expected time, so the runtime check passed, but every pod sat bound to its
node for a median 30 trace minutes first, on every stack. That made all four real schedulers look slower than they
are and hid how they differ. The recorded placements (`gsb timeline`) showed it. The first fix zeroed only the
pod-ready delay; the start-lag check then failed six of seven stacks at a median 3 s, which pointed at pod-create.
The manifests now set both stages' delay annotations to `0s`.

## In CI

The [`cluster` workflow](../.github/workflows/cluster.yml) runs the smoke trace through seven stacks on every push
to `main` and weekly: the four as installed, and default, Kueue and Volcano configured to bin-pack GPUs
([docs/gpu-scoring.md](gpu-scoring.md)). Each job posts the cluster and model reports, the model-vs-cluster comparison
with its per-job table, and both timelines to the job summary. It uploads both results files and the raw evidence:
pod objects, events and scheduler logs. Versions are pinned in [`cluster/versions.env`](../cluster/versions.env), which the scripts and the
cluster workflow read: kind v0.33.0 with the Kubernetes v1.37.0 node image by digest, kwok v0.8.0, Kueue v0.20.6,
Volcano v1.16.0, KAI Scheduler 0.19.0; the GPU bin-packing kube-scheduler matches the cluster's version. To try
another release locally, set its version together with the checksum and commit of what the scripts download for it, for
example `KAI_VERSION=0.18.7 KAI_CHART_SHA256=<its SHA-256> scripts/install-kai.sh` for the release before; the scripts
refuse a version whose other pins are still those of the release in the file.

`gsb versions` (or `make versions`) compares each pin with the latest upstream release and says how far behind
it is; CI writes that table into every run's summary, and `--json PATH` writes the rows for tooling. A newer release counts as adoptable once it is 14 days old, and
`gsb versions --strict` fails only on those, so a release that is withdrawn in its first days never gets measured.
When the newest release is too new, the report names the highest earlier release past the pin that is already 14
days old, if there is one (Kueue v0.20.4 while v0.20.5 waits), and `--strict` counts it as adoptable; `--json`
carries it as `ready`.
A bump stays a pull request of its own, because a new scheduler release can change placements and the cluster
workflow has to show by how much.

To bump one: change its line in `cluster/versions.env` (for kind, both `KIND_VERSION` and the node image's digest,
which `docker buildx imagetools inspect kindest/node:vX.Y.Z` prints), and with it the lines that pin what the scripts
download for that release: the SHA-256 of the kwok, Kueue or Volcano manifest (`curl -fsSL URL | shasum -a 256`), the
commit a kwok or Volcano tag points at, and the SHA-256 of the KAI chart (`helm pull` it and hash the `.tgz`). The
scripts refuse a download whose SHA-256 is not the pinned one. Then run `make test`, open the pull request and wait
for the `cluster` workflow on it. Its summary shows the model-against-cluster comparison for every stack; a
placement that moved is the release changing behaviour, and the pull request should say so.

## One run is one draw

A stack that places GPU pods without looking at GPUs can give a different result on the next run of the same trace.
On the smoke trace the default scheduler, Kueue and Volcano as installed each land on one of two outcomes: the
default scheduler and Kueue on the expensive one in about nine and eight runs of ten, Volcano on its slower one in
about one run in four; the stacks that score GPUs give one outcome every time
([results/cluster/repeats.md](../results/cluster/repeats.md)). A claim about a real scheduler therefore rests on
every run since the last change to the harness, not on the latest one:

```bash
scripts/fetch-cluster-runs.sh cluster-runs        # every successful run on main since 38889757797, needs gh
gsb repeats cluster-runs --source "..." -o results/cluster/repeats.json --markdown results/cluster/repeats.md
```

To measure a change before it reaches `main`, dispatch the workflow on its branch with every stack repeated: each
repeat is its own kind cluster on its own runner, and `gsb repeats` reads repeat n of run R as run `R-rn`:

```bash
gh workflow run cluster --ref my-branch -f repeats=30                       # 7 stacks x 30 = 210 jobs
GSB_BRANCH=my-branch scripts/fetch-cluster-runs.sh cluster-runs-branch
gsb repeats cluster-runs-branch --source "..." -o repeats.json --markdown repeats.md
```

`gsb repeats` reports each stack's median and range, splits a stack's runs into outcomes where neighbouring costs
differ by more than 10% of its median, and keeps each run's numbers, the nodes each job kind ran on and when each
job started. GitHub deletes workflow artifacts after 90 days, so the committed file is what keeps the evidence;
rerun the two commands above to add newer runs. The tests check that the README's real-scheduler table, and what it
says about each outcome, match the committed file.

## Known gaps

- Preemptions are not reconstructed from final pod state, so cluster runs report preempted work as 0.
- The smoke trace is small (12 jobs) to keep CI fast. The 8-hour sample traces (26, 131 and 611 jobs on the 32-, 256-
  and 1,024-GPU fleets) have only been simulated so far. Cluster runs of them work the same way: one kwok node per
  fleet node, and wall time of the trace's makespan divided by the speedup.
- kwok completes each pod once its duration has passed, whether or not the rest of its gang is running. When only
  one of a training gang's two pods fits, that pod is counted as stranded until the second one starts, but kwok then
  ends it on schedule and the second pod runs alone. If it ends before the second one starts, it is stranded for as
  long as it ran and no longer. A real training job would keep waiting, so the expensive outcome
  of the default scheduler and Kueue is, if anything, cheaper here than it would be on real GPUs.
- The NVIDIA Run:ai full platform and DRA-based GPU allocation are not covered yet.
