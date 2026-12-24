# k8s-gpu-scheduler-benchmark

[![ci](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/actions/workflows/ci.yml/badge.svg)](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/actions/workflows/ci.yml) [![cluster](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/actions/workflows/cluster.yml/badge.svg)](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/actions/workflows/cluster.yml)

**Which Kubernetes GPU scheduler should you run?** This project answers that with numbers. It replays the same AI
workload trace (multi-node training gangs, fine-tunes, inference services, notebooks) against each scheduling stack
and measures what platform teams argue about: GPU utilisation, fragmentation, queue wait, fairness between teams,
and cost. It does this two ways: a fast reference **simulation**, and **real schedulers** on a kind cluster with
simulated GPU nodes. **No GPUs are needed for either.**

Stacks: the default kube-scheduler, [Kueue](https://github.com/kubernetes-sigs/kueue),
[Volcano](https://github.com/volcano-sh/volcano) and [KAI Scheduler](https://github.com/kai-scheduler/KAI-Scheduler),
the scheduler at the core of the newly open-sourced [NVIDIA Run:ai](https://github.com/dsx-ai-factory/run-ai), each
as installed and, where it matters, configured to bin-pack GPUs.

## The finding: most schedulers don't bin-pack GPUs until you tell them to

Out of the box, only KAI Scheduler packs GPU pods by their GPUs. The default kube-scheduler and Kueue score nodes by
cpu and memory, so a GPU-only pod lands on any node that fits. Volcano's binpack packs the 100m cpu it charges a pod
without requests, so it stacks small pods on whichever node already has the most. One setting fixes each
([why, with sources, and the exact config](docs/gpu-scoring.md)).

The same 12-job trace on the **real schedulers** (two 8-GPU H100 nodes, four 4-GPU L40S nodes; kind + kwok in CI).
Medians of 30 runs; where a stack's runs split into two outcomes, the cost of each and how many runs it took
([every run](results/cluster/repeats.md), [one run in detail](results/cluster/README.md)):

| Real scheduler | Time to finish | Queue wait p95 | Cost per useful GPU-hour |
|---|---|---|---|
| default kube-scheduler | 7.5 h | 265 min | $5.07 in 27 runs, $4.37 in 3 |
| default + GPU `MostAllocated` profile | 6.9 h | 112 min | $4.37 |
| Volcano | 9.7 h | 392 min | $5.22 in 22 runs, $5.90 in 8 |
| Volcano + `binpack.resources: nvidia.com/gpu` | 7.0 h | 81 min | $3.79 |
| Kueue | 7.7 h | 275 min | $5.18 in 24 runs, $3.73 in 6 |
| Kueue + GPU `MostAllocated` profile | 6.9 h | 122 min | $3.75 |
| KAI Scheduler | 7.0 h | 77 min | $3.78 |

What happened, from the recorded placements (`gsb timeline`):

- **Scoring GPUs keeps small pods off the H100 nodes in every run.** KAI and the three stacks configured to bin-pack
  GPUs put every notebook and inference pod on the L40S nodes in all 30 runs, which keeps both H100 nodes for the
  fine-tunes and the training gang. Each gave one outcome; its cost moved by 3% to 10% between runs.
- **As installed, the other three are a lottery.** One run shows one draw, which is how an earlier version of this
  table came to put Kueue at $3.97: that was its less common outcome.
- **Kueue** admits whole workloads by quota and leaves placement to the default scheduler, which scores cpu and
  memory. In 24 of 30 runs an inference pod landed on an H100 node, so the 16-GPU training gang could place only one
  of its two pods, which held a whole H100 node for 2.5 hours; the gang started at 5.2 h instead of 2.1 to 3.1 h.
  Configured to bin-pack GPUs, Kueue cost a median $3.75 per useful GPU-hour and never more than $3.85, 28% less than
  its median as installed.
- **The default scheduler** draws the same lottery: in 27 of 30 runs an inference pod landed on an H100 node and the
  training gang started 2.6 hours later than with GPU-aware placement. A second scheduler profile cut its median cost
  per useful GPU-hour by 14%. It has no gang admission, so one pod of the training gang still held an H100 node
  while it waited for the other: a median 14.7 GPU-hours stranded, which is why it costs more than the other three.
- **Volcano as installed** put small pods on the H100 nodes in every run. In 22 of 30 runs the training gang, which
  needs both H100 nodes, waited for the inference pods there to end and started about 7.1 h in. In the other 8, small
  pods held GPUs on both H100 nodes, so the 8-GPU fine-tunes waited for them too, until 6.7 h or later: 10.9 h to
  finish and $5.90 per useful GPU-hour. Configured to score GPUs, it put them all on the L40S nodes: **28% faster and
  28% cheaper per useful GPU-hour** (medians).

At fleet scale, in simulation (256 GPUs, 131 jobs per trace, [ten traces](results/sweep-mixed-256-tuned.md)), the
saving is smaller but holds for every stack: GPU bin-packing lowers the mean cost per useful GPU-hour from $5.31 to
$5.21 for the default scheduler, $5.08 to $4.93 for Kueue and $5.12 to $4.92 for Volcano, within a cent of KAI's
$4.93.

Three more things the numbers say:

- **Spreading GPU pods is what really hurts.** [`gsb ablate`](#quick-start) switches behaviours on one at a time. On the
  256-GPU sample trace, placing pods on the node with the most free GPUs takes 26.0 h; random placement and
  bin-packing both finish in 19.9 h. A scheduler that ignores GPUs is a lottery; one that spreads them is a loss.
- **Preemption protects interactive work, at a price.** On the 32-GPU lab ([full results](results/README.md)),
  every stack that preempts by priority keeps notebook waits at 0 min p95; Volcano's default doesn't preempt, and
  notebooks wait 31 min. KAI's reclaim cost 72 GPU-hours of training progress on the 256-GPU fleet, even with
  30-minute checkpoints.
- **At data-centre scale the stacks separate on waiting, not cost.** On the 1,024-GPU fleet (256 nodes, 611 jobs,
  [results](results/README.md)), every stack finishes in 23.5 h at $4.57 per useful GPU-hour. What differs is
  queue wait p95 (88 min with KAI, 105 with Kueue, 168 with the default scheduler, 184 with Volcano), the 130
  GPU-hours the default scheduler strands in half-placed gangs, and fragmentation: 1.9% of nodes partly used
  with KAI against 12% with the default scheduler and 13% with Kueue.

## Checked against the real schedulers

The [cluster workflow](.github/workflows/cluster.yml) installs each real scheduler on a kind cluster with
[kwok](https://kwok.sigs.k8s.io/) GPU nodes on every push, replays the trace, and compares the result with the model
job by job. Over 100 placement seeds, the model's median is within 3% of the median of 30 real Volcano runs, and
the real default-scheduler and Kueue runs (6.9 to 7.8 h) sit at the fast end of the model's range for them (6.9 to
10.6 h); Volcano's less common outcome (10.9 h) is slower than any of the model's seeds (9.5 h at most). The stacks
that pack GPUs finish within 2% of the model's 6.9 h (medians), now that a run ends with its last pod: in 0.6.0 and
earlier a run ended when gsb collected the results, up to 25 trace minutes later, and the docs called that gap
scheduling latency ([methodology](docs/methodology.md#how-close-is-the-model)).

The runs check themselves: each pod's runtime against its expected runtime, and the time from being bound to a node
to starting. Those checks caught two kwok settings that made results look plausible and wrong: a jitter value that
finished every pod instantly, and default pod-create and pod-ready delays that idled every pod's GPUs for 30 trace
minutes ([write-up](docs/cluster-runs.md#how-a-run-is-checked)). Comparing placements, not totals, is also what
showed the first Volcano model was wrong.

## Quick start

```bash
pip install git+https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark
git clone https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark && cd k8s-gpu-scheduler-benchmark

gsb trace generate --fleet fleets/mixed-256.yaml --hours 8 --rate 16 --seed 42 -o my-trace.jsonl
gsb simulate --fleet fleets/mixed-256.yaml --trace my-trace.jsonl -o results.json
gsb report results.json                                   # Markdown comparison
gsb chart results.json -o results.svg                     # bar charts
gsb sweep --fleet fleets/mixed-256.yaml --seeds 1-10      # mean and spread over ten traces
gsb sweep --fleet fleets/mixed-256.yaml --seeds 1-5 --rates 8,12,16,20   # load curve
gsb ablate --fleet fleets/mixed-256.yaml --trace my-trace.jsonl          # which behaviour causes a gain
gsb sweep --fleet fleets/mixed-256.yaml --seeds 1-10 --stacks volcano,volcano-binpack,kai  # as installed vs tuned
```

Bring your own fleet (node pools, GPU models, prices) and trace (one JSON object per job; jobs can require a GPU
model). See [`trace.py`](gpu_sched_bench/trace.py) and [`fleets/`](fleets).

### On a real cluster

Needs Docker, kind, kubectl and Helm ([guide](docs/cluster-runs.md)):

```bash
make cluster STACK=kai          # kind + kwok, install KAI, replay the smoke trace, compare with the model
make cluster STACK=volcano-binpack   # or any tuned variant: default-binpack, kueue-binpack
gsb timeline cluster-kai.json --stack kai   # which job held which node, and when
scripts/fetch-cluster-runs.sh runs && gsb repeats runs --markdown repeats.md -o repeats.json  # every CI run, per stack
make versions                   # which pin has a newer release upstream, and whether the kind node image is one the pinned kind built
```

## How it works

```mermaid
flowchart LR
    F[Fleet YAML<br/>node pools, GPUs, prices] --> S
    T[Trace JSONL<br/>jobs, teams, gangs] --> S
    S{{gsb simulate<br/>one preset per stack}} --> R[results JSON]
    F --> K[kwok GPU nodes]
    T --> X[gsb manifests<br/>queues + Jobs per stack]
    K & X --> C[(kind cluster<br/>real scheduler)] --> CR[results JSON<br/>mode: cluster]
    R & CR --> M[gsb report / chart / compare]
```

`gsb simulate` is a discrete-event **model** of each stack's documented behaviour: gang or pod-by-pod placement,
spread or bin-packing, queue order, quotas, borrowing, reclaim and priority preemption. It is not the schedulers' code
and models no hardware effects. Every modelling choice and its source is in [docs/methodology.md](docs/methodology.md).
`gsb cluster run` measures the real scheduler with the same metrics code, so the two are directly comparable.

## Status

| Part | State |
|---|---|
| Fleets, traces, generator, GPU-model requirements | Done, tested |
| Reference simulator, seven presets (four stacks as installed, three tuned), metrics, reports, charts, sweeps, load curves, ablation | Done, tested; committed results reproduced in CI |
| Real-scheduler runs on kind + kwok for all seven, with runtime and start-lag checks and per-pod placements | Done, in CI on every push |
| Larger fleets: a 1,024-GPU data centre with a 611-job trace, next to the 256-GPU and 32-GPU fleets | Done, tested; committed results reproduced in CI |
| Every cluster version pinned in one file, with a report of what upstream has released since and when it is old enough to adopt | Done, in CI on every run |
| NVIDIA Run:ai full platform, DRA, topology-aware placement | Planned |

Contributions welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Related projects

Other open-source infrastructure work by [Sunil Mehta](https://github.com/sunilmehta-si):

- [k8s-inference-routing-benchmark](https://github.com/sunilmehta-si/k8s-inference-routing-benchmark): How much the router in front of LLM servers matters, measured: a Kubernetes Service against the llm-d Router's scorers on identical chat and RAG traces, with the picker's estimate of each pod's cache against the pods' real contents.
- [kubernetes-secure-mlops-pipeline](https://github.com/sunilmehta-si/kubernetes-secure-mlops-pipeline): A model's path from training to serving with every artifact signed, attested and admitted by policy, drilled in CI.
- [agentic-code-review-tool](https://github.com/sunilmehta-si/agentic-code-review-tool): Scanner-grounded AI code review for the whole pull request: app, infrastructure and AI/agent code, with every rule swept over real repositories before it ships. This project's pull requests are reviewed by it.
- [ai-devsecops-cicd](https://github.com/sunilmehta-si/ai-devsecops-cicd): Reference DevSecOps pipeline for LLM and AI-agent services: AI security tests, SBOM/AI-BOM, signing, admission policy.
- [llm-inference-platform](https://github.com/sunilmehta-si/llm-inference-platform): GPU-backed LLM serving with a streaming gateway, monitoring and reproducible benchmarks.
- [jev-inference-router](https://github.com/sunilmehta-si/jev-inference-router): Observable decision routing for local GPU inference, evaluated against rule-based and classifier baselines.

## License

[MIT](LICENSE) © Sunil Mehta
