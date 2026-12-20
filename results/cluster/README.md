# Model vs real schedulers: smoke trace

From repeat 2 of [cluster workflow run 50587729548](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark/actions/runs/50587729548) at commit `0028b84`:
kind + kwok v0.8.0 with each real scheduler installed (Kueue v0.20.6, Volcano v1.16.0, KAI Scheduler 0.19.0), and the three
variants configured to bin-pack GPUs ([docs/gpu-scoring.md](../../docs/gpu-scoring.md)). The 12-job `traces/lab-32-smoke.jsonl` ran on
the 32-GPU lab at 300x speed. Every run passed both checks: pods ran a median 0.98x to 1.01x their expected time and started a
median 0.0 s after being bound. These files come from CI and are not regenerated locally; `gsb timeline` lists any run's placements.

This is one run. The default scheduler, Kueue and Volcano as installed land on one of two outcomes from run to run,
and this run shows the more common one for each; [repeats.md](repeats.md) has all 30 repeats of that dispatch.

## default

| Metric | default model | default cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 7.5 | +9% |
| GPU utilisation | 49.2% | 42.8% | -13% |
| Useful utilisation | 46.7% | 34.2% | -27% |
| Queue wait p95 (min) | 192.7 | 266.6 | +38% |
| Stranded GPU-hours | 5.4 | 20.7 | +283% |
| Idle GPUs too small for waiting work | 100.0% | 94.9% | -5% |
| Cost per useful GPU-hour | $3.74 | $5.09 | +36% |

### Per job: default

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| training-00007 | 1.33 | 5.05 | +3.73 | h100 | h100 |
| finetune-00008 | 3.87 | 1.30 | -2.56 | h100 | h100 |
| notebook-00005 | 0.43 | 0.47 | +0.04 | l40s | l40s |
| finetune-00009 | 0.68 | 0.72 | +0.04 | l40s | h100 |
| inference-00010 | 0.68 | 0.72 | +0.04 | l40s | h100, l40s |
| notebook-00003 | 0.19 | 0.22 | +0.03 | h100 | l40s |
| notebook-00001 | 0.03 | 0.05 | +0.02 | l40s | h100 |
| notebook-00004 | 0.36 | 0.39 | +0.02 | l40s | l40s |
| notebook-00011 | 0.87 | 0.89 | +0.02 | l40s | l40s |
| finetune-00002 | 0.13 | 0.14 | +0.01 | h100 | h100 |
| inference-00006 | 0.47 | 0.47 | +0.00 | l40s | h100, l40s |
| notebook-00012 | 0.99 | 0.99 | +0.00 | l40s | h100 |

## kueue

| Metric | kueue model | kueue cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 7.8 | +12% |
| GPU utilisation | 46.7% | 41.6% | -11% |
| Useful utilisation | 46.7% | 33.5% | -28% |
| Queue wait p95 (min) | 71.4 | 273.4 | +283% |
| Stranded GPU-hours | 0.0 | 20.0 | - |
| Idle GPUs too small for waiting work | 68.7% | 92.3% | +34% |
| Cost per useful GPU-hour | $3.74 | $5.20 | +39% |

### Per job: kueue

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| training-00007 | 1.80 | 5.17 | +3.37 | h100 | h100 |
| finetune-00008 | 0.66 | 1.33 | +0.68 | h100 | h100 |
| finetune-00009 | 0.68 | 0.75 | +0.07 | l40s | l40s |
| inference-00010 | 0.68 | 0.75 | +0.07 | l40s | h100 |
| notebook-00001 | 0.03 | 0.08 | +0.05 | l40s | h100 |
| notebook-00011 | 0.87 | 0.92 | +0.05 | l40s | l40s |
| finetune-00002 | 0.13 | 0.17 | +0.04 | h100 | h100 |
| inference-00006 | 0.47 | 0.50 | +0.03 | l40s | h100 |
| notebook-00012 | 0.99 | 1.00 | +0.01 | l40s | l40s |
| notebook-00003 | 0.19 | 0.19 | +0.00 | h100 | h100 |
| notebook-00004 | 0.36 | 0.36 | +0.00 | l40s | h100 |
| notebook-00005 | 0.43 | 0.43 | +0.00 | l40s | h100 |

## volcano

| Metric | volcano model | volcano cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 9.7 | +40% |
| GPU utilisation | 46.7% | 33.6% | -28% |
| Useful utilisation | 46.7% | 33.6% | -28% |
| Queue wait p95 (min) | 71.4 | 391.2 | +448% |
| Stranded GPU-hours | 0.0 | 0.0 | - |
| Idle GPUs too small for waiting work | 40.2% | 66.7% | +66% |
| Cost per useful GPU-hour | $3.74 | $5.19 | +39% |

### Per job: volcano

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| training-00007 | 1.80 | 7.13 | +5.33 | h100 | h100 |
| finetune-00008 | 0.66 | 1.55 | +0.89 | h100 | h100 |
| notebook-00011 | 1.33 | 0.96 | -0.36 | l40s | h100 |
| notebook-00012 | 1.33 | 1.13 | -0.20 | l40s | l40s |
| finetune-00002 | 0.13 | 0.30 | +0.16 | h100 | h100 |
| inference-00006 | 0.47 | 0.63 | +0.16 | l40s | h100 |
| notebook-00005 | 0.43 | 0.55 | +0.12 | l40s | h100 |
| finetune-00009 | 0.68 | 0.80 | +0.11 | l40s | h100 |
| notebook-00003 | 0.19 | 0.30 | +0.11 | l40s | h100 |
| notebook-00001 | 0.03 | 0.13 | +0.10 | l40s | h100 |
| notebook-00004 | 0.36 | 0.46 | +0.10 | l40s | h100 |
| inference-00010 | 0.70 | 0.80 | +0.10 | l40s | h100, l40s |

## kai

| Metric | kai model | kai cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 7.0 | +1% |
| GPU utilisation | 46.7% | 47.1% | +1% |
| Useful utilisation | 46.7% | 46.5% | -1% |
| Queue wait p95 (min) | 71.4 | 78.6 | +10% |
| Stranded GPU-hours | 0.0 | 1.3 | - |
| Idle GPUs too small for waiting work | 66.2% | 39.1% | -41% |
| Cost per useful GPU-hour | $3.74 | $3.75 | 0% |

### Per job: kai

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| inference-00010 | 0.68 | 0.92 | +0.24 | l40s | l40s |
| training-00007 | 1.80 | 1.92 | +0.12 | h100 | h100 |
| notebook-00003 | 0.19 | 0.25 | +0.06 | l40s | l40s |
| notebook-00001 | 0.03 | 0.09 | +0.06 | l40s | l40s |
| notebook-00004 | 0.36 | 0.42 | +0.06 | l40s | l40s |
| notebook-00011 | 0.87 | 0.92 | +0.05 | l40s | l40s |
| finetune-00002 | 0.13 | 0.17 | +0.04 | h100 | h100 |
| inference-00006 | 0.47 | 0.50 | +0.03 | l40s | l40s |
| notebook-00012 | 0.99 | 1.00 | +0.01 | l40s | l40s |
| finetune-00008 | 0.66 | 0.67 | +0.01 | h100 | h100 |
| finetune-00009 | 0.68 | 0.68 | +0.00 | l40s | l40s |
| notebook-00005 | 0.43 | 0.43 | +0.00 | l40s | l40s |

## default-binpack

| Metric | default-binpack model | default-binpack cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 6.9 | 0% |
| GPU utilisation | 49.3% | 46.7% | -5% |
| Useful utilisation | 46.7% | 39.9% | -15% |
| Queue wait p95 (min) | 192.7 | 113.6 | -41% |
| Stranded GPU-hours | 5.7 | 15.1 | +165% |
| Idle GPUs too small for waiting work | 100.0% | 91.1% | -9% |
| Cost per useful GPU-hour | $3.74 | $4.37 | +17% |

### Per job: default-binpack

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| finetune-00008 | 3.87 | 1.34 | -2.53 | h100 | h100 |
| training-00007 | 1.33 | 2.50 | +1.18 | h100 | h100 |
| finetune-00002 | 0.13 | 0.17 | +0.04 | h100 | h100 |
| inference-00006 | 0.47 | 0.50 | +0.03 | l40s | l40s |
| notebook-00012 | 0.99 | 1.00 | +0.02 | l40s | l40s |
| finetune-00009 | 0.68 | 0.68 | +0.00 | l40s | l40s |
| inference-00010 | 0.68 | 0.68 | +0.00 | l40s | l40s |
| notebook-00001 | 0.03 | 0.03 | +0.00 | l40s | l40s |
| notebook-00003 | 0.19 | 0.19 | +0.00 | l40s | l40s |
| notebook-00004 | 0.36 | 0.36 | +0.00 | l40s | l40s |
| notebook-00005 | 0.43 | 0.43 | +0.00 | l40s | l40s |
| notebook-00011 | 0.87 | 0.87 | +0.00 | l40s | l40s |

## kueue-binpack

| Metric | kueue-binpack model | kueue-binpack cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 7.0 | 0% |
| GPU utilisation | 46.7% | 46.8% | 0% |
| Useful utilisation | 46.7% | 46.8% | 0% |
| Queue wait p95 (min) | 71.4 | 121.2 | +70% |
| Stranded GPU-hours | 0.0 | 0.0 | - |
| Idle GPUs too small for waiting work | 66.2% | 40.6% | -39% |
| Cost per useful GPU-hour | $3.74 | $3.72 | -1% |

### Per job: kueue-binpack

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| training-00007 | 1.80 | 2.63 | +0.83 | h100 | h100 |
| finetune-00008 | 0.66 | 1.30 | +0.64 | h100 | h100 |
| notebook-00005 | 0.43 | 0.46 | +0.03 | l40s | l40s |
| finetune-00009 | 0.68 | 0.71 | +0.03 | l40s | l40s |
| inference-00010 | 0.68 | 0.71 | +0.03 | l40s | l40s |
| notebook-00003 | 0.19 | 0.21 | +0.03 | l40s | l40s |
| notebook-00001 | 0.03 | 0.05 | +0.02 | l40s | l40s |
| notebook-00004 | 0.36 | 0.38 | +0.02 | l40s | l40s |
| notebook-00011 | 0.87 | 0.88 | +0.01 | l40s | l40s |
| finetune-00002 | 0.13 | 0.13 | +0.00 | h100 | h100 |
| inference-00006 | 0.47 | 0.47 | +0.00 | l40s | l40s |
| notebook-00012 | 0.99 | 0.99 | +0.00 | l40s | l40s |

## volcano-binpack

| Metric | volcano-binpack model | volcano-binpack cluster | difference |
|---|---|---|---|
| Makespan (h) | 6.9 | 7.0 | +2% |
| GPU utilisation | 46.7% | 45.1% | -3% |
| Useful utilisation | 46.7% | 45.1% | -3% |
| Queue wait p95 (min) | 71.4 | 80.6 | +13% |
| Stranded GPU-hours | 0.0 | 0.0 | - |
| Idle GPUs too small for waiting work | 40.2% | 19.8% | -51% |
| Cost per useful GPU-hour | $3.74 | $3.86 | +3% |

### Per job: volcano-binpack

| Job | Model start (h) | Cluster start (h) | Difference (h) | Model pools | Cluster pools |
|---|---|---|---|---|---|
| notebook-00011 | 1.33 | 1.04 | -0.29 | l40s | l40s |
| notebook-00012 | 1.33 | 1.12 | -0.21 | l40s | l40s |
| notebook-00005 | 0.43 | 0.62 | +0.19 | l40s | l40s |
| finetune-00009 | 0.68 | 0.87 | +0.19 | l40s | l40s |
| notebook-00003 | 0.19 | 0.37 | +0.18 | l40s | l40s |
| notebook-00001 | 0.03 | 0.20 | +0.17 | l40s | l40s |
| notebook-00004 | 0.36 | 0.54 | +0.17 | l40s | l40s |
| inference-00010 | 0.70 | 0.87 | +0.17 | l40s | l40s |
| finetune-00002 | 0.13 | 0.29 | +0.16 | h100 | h100 |
| training-00007 | 1.80 | 1.95 | +0.15 | h100 | h100 |
| inference-00006 | 0.47 | 0.62 | +0.15 | l40s | l40s |
| finetune-00008 | 0.66 | 0.79 | +0.13 | h100 | h100 |
