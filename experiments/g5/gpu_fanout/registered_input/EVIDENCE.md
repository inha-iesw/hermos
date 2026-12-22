# Thor registered input measurements

Measured on 2026-12-21 UTC with the working tree based on `0c17bd6`,
Jetson AGX Thor, Linux 6.8.12-1029-tegra, ROS Humble, Fast DDS and CUDA 13.2.
The [reproduction procedure](README.md) keeps the experiment in a private
build. Both paths use a ready GPU source, two independent readers and a full
GPU byte check. All comparisons below used BEST_EFFORT depth 4, a local
Fast DDS SHM profile, unchanged clock policy and no image exporter.

## 4K RGB8 at 30 Hz

Each path ran three times with 64 warm-up and 1,000 measured frames per run.
Both readers received every frame across all nine trials, including the
1,152 warm-up and 18,000 measured receipts. The one-time input registrations
took 29.5, 52.7 and 31.3 µs. Private epoch teardown completed and the owned
module was unloaded at reference count zero.

Times in µs are medians of run statistics. Speedups are the median and range
of **paired** Vanilla / registered-input ratios. A ratio of medians can differ.

| Metric | Vanilla | Stock HERM0S | Registered | Speedup | Paired range |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ready frame to publish return p50 | 14,645 | 362 | 205 | 71.27× | 57.67–74.22 |
| Publish call p50 | 14,000 | 148 | 138 | 101.62× | 89.57–114.19 |
| Callback entry p50 | 25,377 | 581 | 453 | 56.46× | 55.93–59.89 |
| GPU check complete p50 | 28,636 | 2,704 | 1,558 | 18.56× | 18.08–18.97 |
| Both checks complete p50 | 28,975 | 3,072 | 1,709 | 17.11× | 15.98–17.21 |
| GPU check complete p99 | 31,958 | 5,485 | 2,558 | 12.50× | 11.34–12.68 |
| Total process CPU per send | 52,484 | 10,965 | 8,331 | 6.28× | 6.14–6.48 |

Only the first three median latency measures reached 50× on every repeat.
The stock HERM0S publish call alone already reached 94.33×. The new path
improved GPU completion p50 by 1.76× and p99 by 2.14× against stock HERM0S.
The per-run mean send time decreased by 37.2%, while the mean publish call
increased by 1.5%. Three pairs cannot establish equivalence.

A fresh build from the two patches repeated the 4K comparison with
32 warm-up and 300 measured frames. All 5,400 measured receipts arrived.
The corresponding p50 speedups were 71.68× for send, 108.28× for publish,
51.98× for callback entry and 19.24× for GPU completion. The mean publish
call in this repeat decreased by 1.4% against stock HERM0S.

## Initial four 4K series

The four comparable 30 Hz series (`bound-01`, `confirm-01`, `repro-02` and
`packed-02`) supplied 12 Vanilla / registered pairs. All 22,800 measured
receipts in those two arms arrived. Each pair carries the same weight, with
nine 300-frame pairs and three 1,000-frame pairs. The summary excludes the
extra metadata experiment in `packed-02`, CPU pinning and instrumented trials.

| Metric | Median paired speedup | Paired range | Pairs reaching 50× |
| --- | ---: | ---: | ---: |
| Publish call p50 | 104.95× | 78.64–127.77 | 12/12 |
| Ready frame to publish return p50 | 71.48× | 48.82–81.66 | 11/12 |
| Callback entry p50 | 55.58× | 47.76–64.52 | 11/12 |
| GPU check complete p50 | 18.72× | 17.59–20.05 | 0/12 |
| Both checks complete p50 | 16.84× | 15.54–17.39 | 0/12 |
| GPU check complete p99 | 12.73× | 9.47–15.36 | 0/12 |
| Total process CPU per send | 6.38× | 5.89–6.64 | 0/12 |

Of these percentile metrics, only publish p50 cleared 50× in all 12 pairs.
At 60 Hz, the six
matched pairs had 7,200 measured receipts with no loss. Publish p50 reached
50× in six, send p50 in five and callback entry p50 in four. Completion
p50 reached a median of 18.07× across these six pairs.

## CPU placement and replication

The first six pairs with CPUs 2, 6 and 10 were repeated with the checked
`--peer-cpus` launcher in `assigned-02`. Across all nine pairs, every
warm-up receipt (3,456) and measured receipt (41,400) arrived across the
three paths. Six percentile measures passed 50× in every pair. The first
three already passed in all nine with stock HERM0S.

| 4K 30 Hz, two readers | Stock speedup¹ | Registered speedup¹ | Registered pairs ≥ 50× |
| --- | ---: | ---: | ---: |
| Publish call p50 | 119.99× | 144.34× | 9/9 |
| Publish call p95 | 89.60× | 111.48× | 9/9 |
| Publish call p99 | 73.33× | 85.42× | 9/9 |
| Ready frame to publish return p50 | 47.55× | 96.66× | 9/9 |
| Ready frame to publish return p95 | 39.24× | 74.33× | 9/9 |
| Callback entry p50 | 55.29× | 89.23× | 9/9 |
| Reader tensor request returned p50 | 18.79× | 49.96× | 4/9 |
| GPU check complete p50 | 12.34× | 21.42× | 0/9 |

¹ Each speedup divides Vanilla latency by the corresponding HERM0S latency
before taking the median across matched pairs. The median GPU completion
times were 28,279, 2,291 and 1,324 µs for Vanilla, stock and registered.
The check and pending stream work alone took 692–788 µs at p50 across
the registered runs. The 50× target for the whole interval was about 566 µs.

### First six pairs with one CPU per peer

We repeated the comparison at 4K 30 Hz with the normal scheduler and with
the three peer processes restricted to CPUs 2, 6 and 10, respectively. All
three paths used the same assignment. Across 36 trials with 300 or 1,000
measured frames and 64 warm-up frames each, the readers verified all
46,800 measured and 4,608 warm-up receipts. Per-thread masks matched at
the start and end of measurement. The two series used a private launcher.
The equivalent assignment is available through `--peer-cpus 2 6 10`.

| Metric | Median paired speedup with one CPU per peer | Paired range | Pairs reaching 50× |
| --- | ---: | ---: | ---: |
| Publish call p50 | 144.55× | 93.63–150.11 | 6/6 |
| Publish call p95 | 110.55× | 70.86–124.04 | 6/6 |
| Publish call p99 | 87.51× | 67.74–114.00 | 6/6 |
| Ready frame to publish return p50 | 96.94× | 59.09–101.18 | 6/6 |
| Ready frame to publish return p95 | 71.79× | 51.19–100.02 | 6/6 |
| Ready frame to publish return p99 | 64.53× | 47.69–88.48 | 5/6 |
| Callback entry p50 | 90.38× | 59.51–91.81 | 6/6 |
| Reader tensor request returned p50 | 49.69× | 34.95–50.97 | 3/6 |
| GPU check complete p50 | 21.05× | 18.60–21.65 | 0/6 |
| Both readers finished p50 | 18.05× | 16.08–18.54 | 0/6 |
| GPU check complete p99 | 16.99× | 13.52–19.47 | 0/6 |
| Total process CPU per send | 7.13× | 6.64–7.43 | 0/6 |

The additional comparison of per-run **means** reached 50× in all six
pairs for publish (138.99×), send (92.35×) and callback entry (84.79×).
These are additional statistics of the same stages. With CPUs assigned,
mean publish time decreased 16.1%, total send time 49.1%, GPU completion
time 48.7% and CPU time 28.2% relative to stock HERM0S. End-of-run process
PSS increased 0.033%.

The six additional unrestricted pairs bring the total to 18. Publish p50
exceeded 50× in 17/18 pairs (minimum 41.07×), send p50 and callback entry
each in 16/18, and GPU completion p50 in none (median 18.97×).
In the 15 unrestricted pairs that also had a stock HERM0S arm, registered
input cut mean GPU completion by 49.1% but increased mean publish time by
4.8%. Total end PSS rose from 1,799.6 to 1,801.1 MiB, with 13 increases in
15 pairs (one-sided exact sign test p = 0.0037, unadjusted).

## Native reader comparison

Before adding the option we tested six paths in rotating order at each
resolution. All paths used CPUs 2, 6 and 10. All 43,200 measured and
9,216 warm-up receipts were verified across both sizes. The private probe
selected the C++ reader at subscriber startup. The new launcher passes
the reader explicitly. Neither changes the default installed packages.

| Paired speedup over Vanilla, 4K 30 Hz | Stock | Registered | Registered and native reader |
| --- | ---: | ---: | ---: |
| Publish p50 | 121.38× | 146.80× | 146.69× |
| Send p50 | 48.36× | 97.38× | 98.02× |
| Callback entry p50 | 55.98× | 88.36× | 88.75× |
| Reader tensor request returned p50 | 18.53× | 49.00× | 55.09× |
| GPU check complete p50 | 12.53× | 21.04× | 21.41× |
| GPU check complete p99 | 5.91× | 16.94× | 18.58× |
| Process CPU per send | 5.11× | 7.03× | 7.21× |

Reader request return p50 passed 50× on six of six pairs with the native
reader, up from zero of six with registered input alone. The paired range
was 52.30–55.99×. GPU check completion p50 ranged from 21.08 to 21.65×.
Adding the native reader reduced mean completion time 1.70% and CPU time
2.16% relative to registered input. Mean send time increased 1.68% in the
same comparison, while it fell 49.21% relative to stock HERM0S.

At 1080p, the combined registered and native reader path delivered 9.91×
GPU completion p50. Its mean publish call increased from 90.4 to 94.9 µs
against stock in all six pairs (one-sided p = 0.0156, unadjusted). The
mean full send time dropped from 280.0 to 154.3 µs. Neither size met the
criterion that every individual mean must stay level or decrease.

## Eight readers and teardown

With CPUs assigned, the three 300-frame pairs in `assigned-eight-01`
passed without loss. Two independent 1,000-frame confirmations failed
after peers wrote their results. The first failure occurred in Vanilla
and the second in stock HERM0S. Both complete sessions are excluded.
In the separate `node-close-01` run, serializing node destruction after
the measurement completed all nine trials with 72,000 measured and
4,608 warm-up receipts. The longest wait to destroy a node was 132.7 ms.
The three pairs gave 71.49× for request return p50, 15.72× for GPU
completion p50 and 10.25× for the last of all eight readers, at p50.
The cause of the earlier crashes remains undetermined.

## Limits and controls

- The registered path includes three changes together. The bounded IPC import
  cache and descriptor traversal changes also contribute to the result.
  A fresh device-to-device copy is submitted on every frame.
- At 30 Hz with 300 frames per trial, GPU completion p50 speedup was 2.43× for
  640 × 480 and 7.32× for 1920 × 1080. For the latter, the mean publish call
  increased by 18.0% against stock HERM0S in the initial series even as the
  mean full send time decreased by 31.5%. Keep the substage regression visible.
- At 60 Hz the median 4K send speedup was 68.95× but the minimum was 45.70×
  in the rate series. At requested rates of 120 and 240 Hz only the registered
  path maintained cadence. With a 240 Hz request, the respective median sender
  rates were 90.29 and 240.46 Hz over 300 frames. Unequal-rate latency comparisons
  are excluded. This short run gives no sustained throughput limit.
  The pool has 12 blocks at 30/60 Hz, 21 at 120 Hz and 38 at 240 Hz. Its
  configured 4K payload capacity therefore rises from 285 to 902 MiB.
- A separate 30/30/10 Hz replay of RGB, depth and LiDAR used the cache and
  descriptor changes with ordinary Torch loans. The RGB-only binding was
  disabled for this control. All 45,360 measured receipts passed length,
  sequence and full GPU byte-sum checks. The median paired completion p50
  speedup across three G1 bags and three repetitions was 1.66×.
- In the `mixed-read-01` replay, all four paths used the same CPU placement
  and one preflight GPU checksum per subscriber. The original warm-up was
  retained. All 60,480 measured and 5,040 warm-up receipts passed, including
  288 additional checks of retained tensors. The cache and native reader
  reached 1.80× for median completion p50 (range 1.68–1.90×) against Vanilla,
  1.82× for p99 and 1.13× for CPU time. The initial GPU checksum consumed
  a median of 27.1–32.8 ms per reader across the four paths. RGB-only
  registration was disabled throughout this mixed-input comparison.

## Local evidence

The 1,000-frame comparison, resolution study, rate study and G1 control are
`confirm-01`, `size-01`, `rate-02` and `mixed-01` under
`log/hermos/sb-gpu/target50-01`. Each run preserves the device session,
individual timestamps, warm-up IDs and teardown records. The independently
rebuilt experiment is `log/hermos/g5/registered_input/repro-02`. Results
from both placements are `colocate-01` and `colocate-confirm-01` under
`log/hermos/sb-gpu/target50-01`. That directory also contains
`packed-single-hd-01`, `packed-single-4k-01` and `node-close-01`.
Runs from the launcher are under `log/hermos/g5/registered_input`.
Results and original bag payloads are
excluded from the source tree.
