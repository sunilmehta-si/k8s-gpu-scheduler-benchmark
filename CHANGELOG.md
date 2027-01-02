# Changelog

## [Unreleased]

### Changed
- **Simulation results for the 256- and 1,024-GPU fleets are regenerated**, after the fix below for evicted jobs.
  Kueue's queue wait p95 at 1,024 GPUs is 105 min, not 124; its partly used nodes are 13%, not 12%. In the
  ten-trace sweep Kueue's mean cost per useful GPU-hour is $5.08 (was $5.11), and Kueue with bin-packing and KAI
  are $4.93 (were $4.92). The order of the stacks, the 23.5 h and $4.57 at data-centre scale, the lab-32 results
  and everything measured on the cluster are unchanged.
- `gsb cluster run` stops when the cluster still holds benchmark pods from an earlier run. Applying the same Jobs
  again starts nothing, and the old pods were read as the new run's: every job finished on arrival and `--strict`
  passed. It refuses an unknown `--stack` before it creates the fake nodes.
- `gsb manifests` and `gsb cluster run` refuse a trace whose team or job names Kubernetes would refuse (`Research`,
  `Train_1`), and a fleet whose `gpu_model` is no label value (`NVIDIA H100 80GB`), before anything is applied. `gsb
  simulate` takes any text, as before.
- A sweep row has `unfinished` for a stack that left jobs unfinished, and the sweep `unfinished_seeds`; both are
  written only when it happened, so the committed sweeps are unchanged.
- `gsb compare` refuses two fleets or traces that only share a name, and warns when only one of the two runs had team
  quotas. An unnamed fleet is always called "fleet", so runs of different sizes or prices were compared silently.
- `gsb manifests` refuses a trace the fleet cannot hold, as `gsb simulate` and `gsb cluster run` do. `--part scheduler`
  does not depend on the jobs and still takes any trace.
- The cluster scripts refuse a version set without its checksum and commit. `VOLCANO_VERSION` alone installed the pinned
  release and reported the other one as ready.

### Fixed
- An evicted job is placed again in the same moment when a node has room for it. The simulator queued the victim
  after the pass had chosen what to look at, so it waited for the next event beside an idle node: 990 s in the
  test. The second pass evicts nothing.
- Two multi-replica jobs of different teams that both borrow reclaimed from each other for ever: `gsb simulate`
  never returned with the kueue, kai and kueue-binpack presets on such a trace (5 of 1,500 generated ones).
- Priority preemption evicted its victims on every pass for a job the team's quota then refused.
- An eviction plan counted a victim's finished replicas as GPUs it would free: a job holding nothing was
  "preempted" eight times, and the urgent job started a minute late.
- `gsb trace generate --pin-training MODEL` sizes training for that model's nodes. On a fleet whose pinned pool
  has smaller nodes it wrote a trace `gsb simulate` refused.
- `scripts/fetch-cluster-runs.sh` clears the leftovers of a fetch that was cut off; every later fetch of that run
  failed.
- A results file that is JSON but no object (a list, null), and a fleet or trace that is not UTF-8 text, are
  refused by name with exit 2. Each was a traceback.
- A cluster run's time to finish was when gsb collected the pods, up to a 5-second poll after the last pod finished:
  up to 25 trace minutes at a speedup of 300, with every GPU billed as idle meanwhile. It is now when the last pod
  finished. The README and methodology called the GPU-packing stacks' 6% gap to the model scheduling latency; it was
  mostly this delay, and with it fixed they finish within 2% of the model.
- A pod with a node but no scheduled time made the cost metrics raise a TypeError; it now counts as not placed.
- `gsb cluster run` waited until `--timeout` after a pod failed, though the Jobs never replace one. It stops once
  every pod has ended.
- Traces accepted NaN and Infinity as times and `"gang": "false"` as a gang; fleets accepted `count: true`, a NaN price
  and labels that replaced a node's GPU model on the cluster. Both files are now type-checked.
- Pod times are whole seconds, and a cluster run read each as the start of its second: at a speedup of 300, up to
  5 trace minutes early. Committed runs placed pods up to 4.4 trace minutes before they arrived and had negative
  median queue waits. A whole-second time now reads as the middle of its second, and no pod is placed before it
  arrives or starts before it is placed.
- kwok ran each pod for its duration rounded to whole wall seconds: at a speedup of 300 a 452 s notebook ran 600 trace
  seconds. The delay is now given in milliseconds.
- `gsb cluster run` started the replay as soon as it created the kwok nodes, so an early pod could be scheduled while
  some nodes still had the not-ready taint; in one run the GPU-packing profile put the first notebook on an H100
  node. It now waits until every node is Ready and carries only its own taints.
- A negative trace rate made `gsb trace generate` loop until it ran out of memory, and NaN or infinite rates, hours
  and speedups hung or crashed it. Rates, hours, speedups and job shares must now be finite and above zero (the
  cluster timeout may be 0).
- `gsb versions` passed a node image pin that held only part of its digest, or a tag with no digest. A pin now needs
  the whole `@sha256:` digest.
- A stack that deadlocked was ranked best. Its makespan and cost are those of the part it ran: on lab-32 at 5 jobs
  an hour, seed 10, default-binpack stopped with 5 of 44 jobs unfinished and the sweep counted it cheapest. Reports,
  charts and the sweep leave such a run out of the ranking and say so.
- Cluster results: a pod bound in the last half second before a timed-out collection gave negative GPU time and a
  negative team cost. A gang pod that kwok ended before its partner started counted as stranded until the partner
  started, so useful utilisation read 0.
- `gsb trace generate --max-job-share` caps a job of one replica too; `0.1` on lab-32 wrote 8-GPU jobs.
- `gsb timeline` listed a half-placed gang on its node and under "Never placed" as well.
- An output file that cannot be written is an error in every command, not a traceback; a cluster run prints its
  results instead of losing them. A time or price too large for a float is refused.
- docs/methodology.md said makespan runs from the first arrival. The model and the cluster runs count, and bill,
  from second 0.
- `gsb cluster run` passes the context it checked to every kubectl call. Without `--context`, switching kubectl to
  another cluster during a run sent it the remaining Jobs.
- `gsb cluster run` stops when another fleet's fake nodes, or an earlier run's pending pods, are still in the
  cluster, before it submits a Job.
- Benchmark pods tolerate the taints a fleet file gives its pools; on a cluster nothing ran on a tainted pool.
  `scripts/cluster-up.sh` uses the pinned node image.
- Simulator: a service with one replica still waiting gives borrowed GPUs back when their owner needs them, and the
  stranded cost includes the GPUs a gang held before it was evicted.
- `gsb sweep` counts a stack named twice once, refuses an empty `--stacks` or `--rates`, and refuses a seed on which
  no job arrives; it counted as a run at $0.00 that every stack won.
- `gsb trace generate` writes no gang the fleet's nodes cannot hold at once, which deadlocked every stack.
- `gsb repeats` leaves out a run that did not finish its jobs, and `gsb compare` warns of one.
- Refused when the file is read, not halfway through a cluster run: pool names, labels, taints and priorities that
  Kubernetes does not take. A label `spot: true` stays `true`; it became `True`.
- Reports, charts and results are UTF-8 whatever the locale. A trace may hold U+2028 inside a string. `gsb chart`
  leaves room for long stack names.
- The stranded cost of a cluster run counted independent pods that were bound and not yet started; its GPU-hours never
  did. New cluster runs can show a slightly lower `cost.stranded`; simulations and every quoted number are unchanged.
- `gsb repeats` counted a run whose download was cut off, and given a directory one level too high it merged every run
  into one. It names and skips the first, and refuses the second.
- `scripts/fetch-cluster-runs.sh` stopped at the first run whose artifacts had expired (after 90 days). It names the run
  and goes on to the next.
- A results file that cannot be read is refused by name, with the reason; a sweep file gave only `gsb: 'stacks'`. A fleet
  with a date or number YAML cannot build, or with two taints of the same key and effect, is refused when it is read.
- `gsb repeats` refuses runs of different fleets or traces, and runs with team quotas beside runs without. They went into
  one median. Only what both files record is compared, so files of older versions still count.
- `gsb versions` reports a GitHub answer that was cut short, and a `KIND_NODE_IMAGE` missing from
  `cluster/versions.env`, as errors. Both ended in a traceback.

### Added
- The `cluster` workflow's dispatch takes `repeats` (1 to 30) and runs every stack that many times; `gsb repeats`
  reads each repeat as a run. `GSB_BRANCH` makes `scripts/fetch-cluster-runs.sh` fetch a branch's runs.
- `gsb repeats` warns when a run lacks a stack the other runs have.

### Security
- `gsb cluster run` and `scripts/install-<stack>.sh` acted on kubectl's current context, whatever it was, creating
  fake GPU nodes and cluster-wide schedulers. They now refuse a context that is not `kind-*`, unless told otherwise
  (`--allow-any-context`, `GSB_ALLOW_ANY_CONTEXT=1`).
- The cluster scripts applied the kwok, Kueue and Volcano manifests and the KAI chart from the network as they were.
  Each is now checked against a SHA-256 in `cluster/versions.env` (kwok and Volcano by commit, too) before it is used.

### Changed
- The real-scheduler numbers in the README, the docs and `results/cluster/` now come from 30 repeats of every stack in
  one dispatch (run 50587729548) with the harness fixes above, replacing the 30 runs on `main` from 16 October to 12
  November. Times to finish fell by 0.0 to 0.4 h. Kueue as installed costs $5.18 per useful GPU-hour in 24 of 30 runs
  and $3.73 in 6 (was $5.21 in 21 and $3.98 in 9), and Kueue configured to bin-pack GPUs $3.75 (was $3.98): 28% less,
  not 23%. KAI costs $3.78 (was $3.97), the default scheduler $5.07 in 27 runs (was $5.23 in 22) and Volcano $5.22 in
  22 (was $5.33 in 21). The GPU-packing stacks' cost now moves by 3% to 10% between runs, not at most 4%; the default
  scheduler's GPU profile, which has no gang admission, costs $4.37 (was $4.19) because one training pod holds an
  H100 node while it waits for the other. `results/cluster/` holds repeat 2, which shows each stack's usual outcome.
- The tests also run on Python 3.14 and 3.15.

## [0.6.0] - 2026-12-03

Thirty cluster runs instead of one. `gsb repeats` summarises them, and the README's real-scheduler table now gives
medians and each outcome's cost: Kueue as installed costs $5.21 per useful GPU-hour in 21 of 30 runs, not the $3.97
one run showed. `gsb versions` checks the kind node image and names an earlier release that is ready when the newest
is not, Dependabot waits 14 days, and the cluster runs install Kueue v0.20.6 and KAI Scheduler 0.19.0.

### Fixed
- The README's real-scheduler table put Kueue as installed at $3.97 per useful GPU-hour, level with KAI. That came
  from one run (38889757797), and it was Kueue's less common outcome. Over all 30 runs since the kwok fixes, Kueue
  as installed costs $5.21 in 21 runs and $3.98 in 9, and the default scheduler and Volcano split the same way.
  Whether an inference pod lands on an H100 node decides every default-scheduler and Kueue run. The table now shows
  medians over every run and each outcome's cost; the stacks that score GPUs give one outcome each, within 4%.
  `results/cluster/` now holds run 43266087495 (current pins), which shows each stack's usual outcome.

### Added
- `gsb repeats` summarises many cluster runs: each stack's median and range, its outcomes when its costs split, and
  per run the metrics, the nodes each job kind used and when each job started. `scripts/fetch-cluster-runs.sh`
  downloads every successful run on `main`; `results/cluster/repeats.json` and `repeats.md` keep the 30 runs from
  16 October to 12 November, since GitHub deletes the artifacts after 90 days. Tests hold the README table and what
  the README and docs say about each outcome to the committed runs.
- `docs/cluster-runs.md` explains why one run is one draw, and lists a kwok gap: it completes a pod on schedule even
  when the rest of its gang never started, so the expensive outcome is if anything cheaper here than on real GPUs.
- Dependabot updates wait 14 days after a release, like the pins `gsb versions` checks, and `tests/test_dependabot.py`
  holds the cooldown.
- `gsb versions` checks that the pinned kind node image, digest and all, is one the pinned kind release's notes list,
  and exits 1 when it is not; the report also lists the pins it does not compare, with the reason, and a test holds
  every line of `cluster/versions.env` to one list or the other.
- `gsb versions --json` carries the node-image check as a final object beside the drift rows.
- `gsb versions` names an earlier release that is already 14 days old when the newest is not (Kueue v0.20.4
  while v0.20.5 waits), and `--strict` fails on it. Before, such a pin read as "too new" until the newest release
  aged, holding back a fix that was ready. `--json` adds `adoptable_now`, `ready` and `ready_published`.
- CI runs weekly as well as on every push, so the pin drift report in the summary stays current between pushes.
- `docs/cluster-runs.md` says how to bump a pinned release and what to look at in the cluster run that follows.

### Changed
- The cluster workflow installs KAI Scheduler 0.19.0 (was 0.18.7; published 11 Nov, adoptable from 25 Nov), a minor
  release. Of what touches these runs, it scores and sorts a task's nodes without per-worker score maps (a change in how
  scores are kept; the cluster runs on the pull request check the placements) and lets pods that tolerate
  node.kubernetes.io/unschedulable onto cordoned nodes; the runs cordon no node. Its Helm chart tags still have no
  leading v. No security fixes.
- The cluster workflow installs Kueue v0.20.6 (was v0.20.5; published 12 Nov, adoptable from 26 Nov), a patch release
  of bug fixes in the 0.20 line: among them a watch cache the API server failed to build after an upgrade to 0.20, and
  every pending Workload requeued on any RuntimeClass change. No security fixes; v0.20.7 waits until 3 Dec.
- The cluster workflow installs KAI Scheduler 0.18.7 (was 0.18.6; published 2 Nov, adoptable from 16 Nov). Its notes
  keep GPU reservations while a bind is retried and fix a binder panic on a GPU-sharing ConfigMap; nothing changes
  how it scores nodes. v0.19.0 waits until 25 Nov.
- The cluster workflow installs Kueue v0.20.5 (was v0.20.4; published 5 Nov, adoptable from 19 Nov), a patch release
  of bug fixes in the 0.20 line, with quieter job reconciler and webhook logs and no security fixes; v0.20.6 waits
  until 26 Nov.
- The cluster workflow installs Kueue v0.20.4 (was v0.20.3; published 29 Oct, adoptable from 12 Nov). Its notes
  change Kueue's scheduler log messages and levels; the runs collect those logs but nothing here parses them.
- Pull requests are reviewed with agentic-code-review-tool v0.11.1 (was v0.7.0), pinned by commit.
- `gsb versions` reports the newest stable release (the highest plain x.y.z that is not a draft or prerelease), not
  the one GitHub marks latest, so a project that marks its release candidates is not compared against one.

## [0.5.0] - 2026-10-29

### Added
- `gsb versions`: each pin in `cluster/versions.env` against its latest upstream release, how far behind it is, and
  when a newer release becomes adoptable (14 days after publication); `--strict` fails only on adoptable ones. CI
  writes the table into every run's summary without failing the build. `--json PATH` writes the rows with their
  dates, and `make versions` runs the report.
- A `code-review` workflow: every pull request is reviewed by agentic-code-review-tool v0.7.0 on its changed lines.

### Changed
- Every cluster component is pinned in `cluster/versions.env`: kind, the Kubernetes node image by digest, kwok and
  the three schedulers. The install scripts read it, and a variable set in the environment still wins.
- The cluster workflow gives kind-action the pinned kind release and node image. Before, the action's own defaults
  chose the Kubernetes version, so upgrading the action could have changed the cluster under the results.

## [0.4.0] - 2026-10-25

### Added
- A 1,024-GPU data-centre fleet (`fleets/dc-1024.yaml`: the mixed-256 node mix at four times the size), a 611-job
  8-hour trace for it, and its committed results, report and chart, regenerated by `make results` and checked by
  the tests like the other two fleets. At that scale every stack finishes the trace at the same cost per useful
  GPU-hour; they differ in queue wait, stranded GPU-hours and fragmentation.

### Changed
- The cluster workflow installs KAI Scheduler 0.18.6 (was 0.18.5).
- The cluster workflow installs Kueue v0.20.3 (was v0.20.1).

[0.4.0]: https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/compare/v0.3.0...v0.4.0

## [0.3.0] - 2026-10-16

### Added
- Tuned variants `default-binpack`, `kueue-binpack` and `volcano-binpack`: the same stacks configured to bin-pack GPUs.
  `gsb manifests --part scheduler` renders their configuration (a second kube-scheduler with a `MostAllocated`
  profile on `nvidia.com/gpu`; Volcano's scheduler ConfigMap with `binpack.resources`), with install scripts and runs
  in the cluster workflow for all seven stacks.
- Placements: cluster runs record where and when every pod ran, `gsb simulate --placements` does the same for the
  model, `gsb timeline` lists them per node, and `gsb compare` adds a per-job table of start times and GPU pools.
- Placement models `random` (seeded; what a scheduler does when its scoring ignores GPUs) and `most-pods`, and
  Volcano's 1.2x overcommit enqueue gate.
- A start-lag check in cluster runs: pods must start within 2 s of being bound, or `--strict` fails the run.
- The cluster workflow keeps pod objects, events and scheduler logs, and posts the comparison and timelines.
- docs/gpu-scoring.md: which schedulers bin-pack GPUs out of the box, why, and the setting that fixes each.
- A ten-trace sweep of all seven stacks (`results/sweep-mixed-256-tuned.md`).

### Changed
- Presets follow what the schedulers actually do with GPU-only pods: default and Kueue place at random among
  feasible nodes (kube-scheduler scores only cpu and memory), Volcano places by pod count (its binpack packs the
  default cpu request) behind the overcommit gate. KAI still bin-packs GPUs.
- The headline: out of the box only KAI bin-packs GPUs. On the real schedulers, configuring it cut Volcano's time to
  finish and cost per useful GPU-hour by 26% and the default scheduler's cost by 20% on the smoke trace; in
  simulation the saving holds for every stack over ten traces. This replaces 0.2.0's "bin-packing stacks are about
  19% cheaper", which compared against a default scheduler that spread GPU pods, which it does not do.
- The model is within 4% of real Volcano (median over 100 placement seeds) and 6% of every GPU-packing stack.
- Sweeps seed placement with the trace seed; the ablation starts from random placement and adds a GPU-spread step.

### Fixed
- kwok's pod-create and pod-ready stages kept their default 1-6 s delays, which idled every bound pod's GPUs for a
  median 30 trace minutes at 300x on every stack. Both are now 0 s.
- Preempting a job whose replicas had partly finished returned the finished replicas' GPUs, quota and cost again.
- `make cluster`'s STACK value no longer carries trailing spaces from a comment.

[0.3.0]: https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/compare/v0.2.0...v0.3.0

## [0.2.0] - 2026-10-15

### Added
- Real-scheduler runs: `gsb cluster run` creates kwok GPU nodes, applies a stack's queues, replays a trace at a
  chosen speed, and collects pod placement and timing into the same results schema (`"mode": "cluster"`).
  `gsb compare` puts a cluster run next to the model.
- A `cluster` workflow that runs the default scheduler, Kueue v0.20.1, Volcano v1.16.0 and KAI Scheduler 0.18.5 on
  kind + kwok v0.8.0 on every push, with install scripts and a self-check that fails runs whose pods did not run
  for their expected time. The first runs and comparisons are committed under `results/cluster/`.
- `gsb sweep` (mean, spread and range over seeded traces, plus cheapest-stack wins), load curves with `--rates`,
  and `gsb ablate`, which switches behaviours on one at a time.
- `gsb chart`: accessible, theme-aware SVG bar charts.
- Priority preemption in the model (cluster-wide for the default scheduler, within a team for Kueue and KAI), and
  jobs that require a GPU model (`gpu_model` in traces, `--pin-training` in the generator).
- A 10-seed sweep of the 256-GPU fleet, charts, a Makefile, a contributing guide and docs/cluster-runs.md.

### Changed
- The README's headline finding: bin-packing, not gang scheduling, drives the savings, and the advantage is about
  19% over ten traces rather than one trace's 23%.
- With priority preemption modelled, the default scheduler no longer finishes the 32-GPU lab trace first.

### Fixed
- kwok's jitter delay is an upper bound, so the `0s` value completed every fake pod instantly; it now equals the
  delay. The runtime check caught this in CI.

[0.2.0]: https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/compare/v0.1.0...v0.2.0

## [0.1.0] - 2026-10-14

### Added
- Fleets of GPU node pools (prices, labels, taints) and their rendering as kwok fake nodes.
- JSONL workload traces and a seeded generator with a training, fine-tune, inference and notebook mix; two sample traces.
- A discrete-event reference simulator: pod-by-pod or gang placement, spread or bin-packing, strict or best-effort
  queueing, team quotas with borrowing and reclaim, checkpoint-aware preemption, stranded-GPU and deadlock detection.
- Presets that model the default kube-scheduler, Kueue, Volcano and KAI Scheduler.
- Metrics: utilisation and useful utilisation, makespan, queue-wait percentiles, stranded and preempted GPU-hours,
  fragmentation, fairness between teams, and cost per team, model and useful GPU-hour.
- `gsb simulate` (deterministic results JSON) and `gsb report` (Markdown comparison).
- `gsb manifests` for the default scheduler, Kueue, Volcano and KAI Scheduler, against kwok nodes.
- Committed results for both sample fleets, checked in CI.

[0.1.0]: https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/releases/tag/v0.1.0
