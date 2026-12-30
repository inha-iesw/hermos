# Thor follow-up experiments

The [receiver study](../EVIDENCE.md) defines the original A, B and C arms.
All paths below are relative to `log/hermos/g5/`. The experiments change the
G5 harness and private build copies only. Installation, clock, power and MPS
policies of the shared device remain unchanged.

The target remains **greater than 50×** for matched, lossless transfer
through the last GPU completion. No paired experiment here established it.

* At 256 MiB, 2 Hz, one subscriber, the shorter size sweep gave 25.87× at
  p50. A longer comparison gave 25.77× with native receive and 25.66× with
  stock HERM0S. The larger change between those receivers was in the tail.
* At 4 MiB, 30 Hz, the matched packed workload gave 5.73× and 3.72× at
  p50 with one and eight subscribers. The original PyTorch workload is
  reported separately in the [receiver study](../EVIDENCE.md).
* At 4 MiB and depth four, the one-minute follow-up confirmed 310 and
  270 Hz with native receive, versus 160 and 110 Hz with full DDS.
  These are tested publication rates. Loss during warm-up disqualifies
  a rate, even if every measured receipt arrives.
* Keep worker publication and the original event wait as defaults. Caller
  publication shortened a single call without consistently reducing the
  tail. Blocking GPU waits traded a little more latency for lower CPU use
  in the eight-reader comparisons.

## Teardown isolation

Nine independent processes repeatedly created a fresh rclpy Context and a
default Node, discovered all nine names in their local ROS domain, and waited
for a common release time. The test uses ROS Humble, Fast DDS 2.6.12,
rmw_fastrtps_cpp 6.2.10 and rclpy 3.3.22. It loads no HERM0S hook or CUDA
workload. Each GDB session starts its own process. The two concurrent runs
stop on the first failing round. The other eight processes time out at the
barrier. These deliberate failure reproductions are excluded from performance
comparisons.

| Run after `gpu-native-ros-close-` | Affinity | Close order | Observation |
|---|---|---|---|
| `concurrent-01` | one CPU per process | concurrent | round 3, rank 3, `3.log` |
| `concurrent-02` | unrestricted | concurrent | round 69, rank 0, `0.log` |
| `serial-01` | one CPU per process | serialized | 200 rounds, 1,800 closes |
| `serial-02` | unrestricted | serialized | 400 rounds, 3,600 closes |

Both failing threads stopped at Fast DDS
`StatefulReader::matched_writer_remove` while processing discovery traffic.
In the first run, `EDP::unpairWriterProxy` and `PDP::removeWriterProxyData`
are on that stack. The main thread was inside `rmw_destroy_node` and
`RTPSParticipantImpl::deleteUserEndpoint`. This isolates a reproducible
concurrent shutdown failure. The earlier C00 exit has no native trace,
so its precise cause remains unknown. The experiment does not establish a fix
inside the middleware or estimate its failure probability.

`--serial-close` takes a per-case advisory lock around the individual
`destroy_node()` calls. Existing runtime drain, context shutdown, timeouts,
failure handling and process supervision remain in place. Each
`*.close.json` stores request, acquisition and successful return timestamps
in monotonic ns. Replay rejects any request before `last-saved.json`, any
overlap or a missing interval. No measured frame includes a close wait.

`gpu-native-serial-4m8-01` used the earlier failure workload of 4 MiB,
eight subscribers and 5 Hz, with 12 warm-ups and 32 measured IDs per epoch.
A, B, C00 and C11 each ran twice. All 2,048 measured deliveries and 72 node
closes passed. Per-node lock waits had a median of 26.45 ms and maximum of
235.38 ms. Median destruction took 6.40 ms.

## Matched CUDA reduction and publisher ablation

In addition to the original A (full DDS payload), B (stock HERM0S) and C11
(native receive and mapping reuse), W and D share the private CPU publisher
library and the C11 receiver. W uses the worker and D executes the entire
native descriptor transaction on the caller. The publisher endpoint and
the shared heap loan stay serialized. Pairs below used Fast DDS with the
320 MiB profile and a reused pageable staging array in A. All participants
used the original PyTorch fill. Every reader used the same two-launch
packed uint8 reduction with a 64-bit result and a nonblocking event followed
by host synchronization. Every byte contributes, including the ID header.

The critical thread constraint covers the lifetime of an unpublished
shared-heap loan. In [the private patch](direct.patch), creation, removal
and multi-call loans stay on the worker. A caller with no existing loan
can execute the single borrow → fill → publish transaction, including
cancellation on a failed fill. Both paths serialize against close. The
[`resize` operations](../../../../../rclpy_zc/src/types/publish_plan.cpp#L46-L51)
size variable-length metadata fields such as shape, strides and the socket
path while the corresponding heap mode is active. The GPU allocation
and tensor dimensions stay unchanged during this step.

`gpu-native-fast-check-01` passed the 15 original device checks, four
direct publisher checks, 40 exact comparisons against PyTorch and five
invalid input checks. Host tests exercised 23 existing and four new worker
scenarios ten times with address and undefined behavior sanitizers.
`gpu-native-fast-smoke-4m-01` tested the optional blocking wait with one
reader (256/256 measured deliveries). It is excluded from the tables.

`gpu-native-fast-4m-30hz-01` used four repeats alternating A B C11 W D
and reverse, 32 warm-up and 144 measured IDs. All 25,920 measured
deliveries passed. The table gives medians of four run quantiles in ms.
Ratios are medians of matched within-repeat A/arm ratios. Short tails are
exploratory. CPU is aggregate subscriber CPU time in ms per publication over
the measurement window. It includes runtime and DDS threads.

| Readers | Arm | p50 | p95 | p99 | p50 ratio | p99 ratio | Publish p50 (µs) | Reader CPU |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | A | 8.932 | 9.207 | 9.665 | — | — | 2,119 | 9.15 |
| 1 | B | 1.796 | 3.632 | 4.282 | 4.99 | 2.26 | 108 | 4.91 |
| 1 | C11 | 1.528 | 1.816 | 1.973 | 5.77 | 4.76 | 214 | 4.00 |
| 1 | W | 1.538 | 1.767 | 1.945 | 5.77 | 5.02 | 130 | 4.16 |
| 1 | D | 1.534 | 1.731 | 1.897 | 5.78 | 4.62 | 80 | 4.11 |
| 8 | A | 17.255 | 17.787 | 18.168 | — | — | 4,420 | 97.26 |
| 8 | B | 6.011 | 8.402 | 8.831 | 2.89 | 2.06 | 157 | 54.98 |
| 8 | C11 | 4.795 | 5.014 | 5.153 | 3.59 | 3.56 | 159 | 47.48 |
| 8 | W | 4.807 | 5.085 | 5.453 | 3.59 | 3.37 | 161 | 47.42 |
| 8 | D | 4.830 | 5.154 | 5.758 | 3.51 | 3.13 | 115 | 47.39 |

Caller publication shortened publish-call p50 in all eight W/D pairs. The
all-reader p50 improved in five. In one eight-reader repeat D's p99 was
2.22 times W's. The data support retaining the worker by default. The C11
first-to-last completion spread was 3.180 ms with eight readers. The older
PyTorch workload had a 7.85 ms spread on a separate date. These between-stage
changes include consumer work and system state.

`gpu-native-fast-64m1-5hz-01` repeated A C11 W D twice in opposite orders
with one reader at 5 Hz (12 warm-up, 48 measured). All 384 measured deliveries
passed. Median p50 was 64.080 ms for A, 3.172 ms for C11, 3.108 ms for W
and 3.066 ms for D. A/D was 20.90× at p50 and 20.53× at p99.
D's publish-call p50 was 97 µs versus 245 µs for W. A 50× p50 budget
would be about 1.282 ms at this Vanilla latency.

## Larger payloads with a shared producer workload

The fast build 02 adds a single-launch producer fill to both arms and
extends the exact sum to 512 MiB. The paired flags are `--packed-fill
--packed-sum`. Default PyTorch operations are unchanged. Tensor preparation
starts before the HERM0S loan or the Vanilla fill. The last subscriber's
host observation of the completed GPU sum ends timing for each ID. Reading
the two scalars for validation happens after that timestamp on both arms.

`gpu-native-fast-check-05` passed all 19 device checks, 52 exact reductions
and 52 complete fills against PyTorch and five rejected input cases. Attempts
`-02`, `-03` and `-04` failed the host-wide resource inventory check and
are excluded. Fast DDS port files changed during concurrent host activity.
The checks and build were unchanged for the successful retry. The logs
cannot assign individual file changes to a particular process.

One subscriber, two repeats in opposite orders. Vanilla used the larger
1,536 MiB Fast DDS segment and reused the pageable message array. The HERM0S
pool fit 4, 2 or 1 blocks respectively within 512 MiB. These sizes use
different send rates. The table reports separate paired comparisons and
does not isolate the effect of size. Times are medians of run quantiles in
ms. Ratios are medians of the paired ratios. Tail samples here are scarce.

| Run after `gpu-native-large-` | Warm-up + measured per case | Delivered | A p50 | C11 p50 | C11 p95 | C11 p99 | A/C11 p50 / p95 / p99 |
|---|---|---|---:|---:|---:|---:|---|
| `128m1-5hz-01` | 10 + 42 | 252 / 252 | 124.266 | 5.159 | 5.274 | 5.511 | 24.09 / 24.96 / 24.72 |
| `256m1-2hz-01` | 8 + 32 | 128 / 128 | 227.856 | 8.809 | 10.477 | 11.330 | 25.87 / 23.32 / 22.27 |
| `512m1-1hz-01` | 4 + 24 | 96 / 96 | 389.917 | 16.034 | 16.137 | 16.792 | 24.32 / 25.37 / 24.91 |

The first row includes the extra D arm, with 5.183 ms p50 and 7.710 ms
p99. At 256 MiB the 50× budget is 4.557 ms. Removing even the full
0.209 ms median publish call would leave a substantial gap. Quantiles of
overlapping stages do not add, so this is a scale comparison only.

### How much of the 256 MiB result comes from the receiver?

`gpu-native-large-256m1-abc-2hz-02` added stock HERM0S (B) to the
same full payload A and optimized C11 comparison. It used the original
receiver build 05, two pool blocks, fast build 02, identical GPU work,
one subscriber, 8 warm-up and 96 measured IDs at 2 Hz. The two orders
were A B C11 and C11 B A. All 576 measured receipts and all warm-up IDs
were delivered in order. Times are medians of per-run quantiles in ms.

| Arm | p50 | p95 | p99 | A/arm p50 / p95 / p99 |
|---|---:|---:|---:|---|
| A | 225.191 | 231.244 | 239.644 | — |
| B | 8.775 | 11.140 | 11.404 | 25.66 / 20.78 / 21.04 |
| C11 | 8.738 | 8.838 | 8.857 | 25.77 / 26.17 / 27.06 |

Stock HERM0S already accounts for most of the p50 advantage in this
workload. C11 reduced the median by 0.038 ms (0.43%) relative to B.
B's two p99 values were 11.825 and 10.984 ms and C11's were 8.853 and
8.862 ms. Each p99 still depends on very few observations. The earlier
shorter C11 run in the size sweep had a 13.784 ms p99 in one repeat.
These results do not establish a worst-case bound.

The separate `gpu-native-costs-256m1-2hz-01` instrumented B and C11
on 8 warm-up and 48 measured messages in both orders. All 192 measured
receipts passed validation. Each time below is a per-repeat p50 in **µs**.
The export interval contains decode and map. The pre-wait interval starts
at output preparation. It ends at entry to the completion event wait on
that ID. Individual medians need not sum. This run produces no ratios.

| Receiver | Repeat | Decode | Map | Tensor export | Before wait | GPU completion wait | Total |
|---|---:|---:|---:|---:|---:|---:|---:|
| B | 1 | 137.5 | 1,971.7 | 2,641.3 | 4,174.9 | 4,619.2 | 8,839.8 |
| B | 2 | 140.4 | 5,190.7 | 5,779.5 | 7,078.1 | 3,901.8 | 10,959.5 |
| C11 | 1 | 22.4 | 119.8 | 469.3 | 1,657.0 | 7,094.8 | 8,748.4 |
| C11 | 2 | 23.1 | 127.6 | 454.0 | 1,703.7 | 6,995.2 | 8,703.2 |

The optimized reader enters the completion wait much earlier. That wait
covers outstanding GPU work, including the producer-ready dependency,
the complete sum and host wake-up. Producer work can run during receiver
setup. The shorter decode and map times therefore do not translate into
the same reduction in end-to-end latency. B's second diagnostic run also
shows sizeable variation in map timing. The uninstrumented paired results
above are the basis for the latency comparison.

### 256 MiB with eight readers

`gpu-native-large-256m8-abc-1hz-01` and
`gpu-native-large-256m8-abc-1hz-blocking-01` repeated A B C11, then
C11 B A, with six warm-ups and 32 measured IDs each, using the same
two blocks and the large DDS profile. Each stage delivered 1,536/1,536
measured receipts. All raw warm-ups and ordering checks passed. The rates
differ from the single-reader experiment. Each row gives the median of
two run quantiles in ms. Reader CPU is total process CPU time across
eight subscribers per publication, including control and middleware
activity throughout each one-second period.

| Wait | Arm | p50 | p95 | p99 | A/arm p50 | Reader CPU ms |
|---|---|---:|---:|---:|---:|---:|
| Default | A | 415.843 | 425.499 | 427.820 | — | 2,190.9 |
| Default | B | 23.697 | 43.746 | 46.003 | 17.55 | 767.8 |
| Default | C11 | 20.499 | 40.069 | 40.084 | 20.30 | 815.1 |
| Blocking | A | 408.279 | 413.439 | 414.462 | — | 2,107.3 |
| Blocking | B | 24.370 | 45.593 | 47.409 | 16.75 | 665.8 |
| Blocking | C11 | 21.252 | 40.172 | 40.207 | 19.21 | 654.1 |

Under default waits, C11 reduced p50 by 13.5% relative to B but used
6.2% more aggregate reader CPU. C11 used 19.7% less reader CPU in the
blocking stage, with 3.7% higher p50. These are separate stages on a
dynamically governed device.

The 1 Hz C11 timings have two clusters. To characterize them, split at
32 ms after inspecting the raw distribution. This split is descriptive
only. Keep every ID in all latency quantiles. In the first default run,
IDs 6, 9, 12, …, 36 took at least 32 ms. Both blocking repeats had the
same ID pattern. In the second default run this pattern continued through
ID 30 then shifted. In the first run, slower IDs had first callback p50
1.02 ms and first completion p50 27.63 ms, versus 1.11 and 4.60 ms on
the remaining IDs. The first-to-last completion spread was similar at
12.37 and 12.45 ms. Most of the difference appeared before the first
reader finished. The logs alone cannot identify a driver time slice or
a particular power transition.

### Completion spacing at higher rates

`gpu-native-large-256m8-abc-2hz-01` tested whether the slow group persisted
at 2 Hz. This repeated A B C11 and C11 B A with 8 warm-ups plus 64
measured IDs, using the same size, reader count and default wait.
It delivered all 3,072 measured receipts and all warm-ups in order.
A, B and C11 p50 values were 386.523, 22.184 and 16.796 ms. Their p99
values were 404.757, 45.422 and 39.901 ms. A/C11 was 23.01× at p50 and
10.14× at p99. On C11, 24 of the 25 gaps between successive slow IDs
within a repeat were five messages long.

`gpu-native-spacing-256m8-5-10hz-01` tested C11 alone using the capacity
protocol, 16 warm-ups and 160 measured IDs at 5 and 10 Hz, twice each.
Both rates passed with all 5,120 measured receipts. No Vanilla ratio is
available. The following table retains the same 32 ms threshold for all
four rates. Within each repeat, join the last GPU completion to its
publisher's fill start and select elapsed times of at least 32 ms.
Measure spacing from one selected ID's fill start to the next, without
crossing repeat boundaries.

| Default wait | Slow IDs / measured IDs, repeats 1 and 2 | Median spacing (s), repeats 1 and 2 |
|---|---|---|
| 1 Hz | 11 / 32 and 12 / 32 | 3.0 and 3.0 |
| 2 Hz | 14 / 64 and 13 / 64 | 2.5 and 2.5 |
| 5 Hz | 15 / 160 and 15 / 160 | 2.4 and 2.4 |
| 10 Hz | 2 / 160 and 4 / 160 | 11.9 and 4.7 |

At 5 Hz, 11 of 28 gaps were one message long and 11 were twelve
messages long. At 10 Hz only four intervals remained across both runs.
Neither a fixed message count nor a universal wall-clock period explains
these observations. The three-message pattern at 1 Hz is specific to
that setting.

### GPU submission and completion

On 2026-12-27 we repeated the 256 MiB, eight-reader, 2 Hz experiment
with A and C11. We retained the two-block pool, full DDS payload with
reused staging in A, default waits, packed fill and full packed sum on
both sides, and serial teardown after all reports. Each repeat used
eight warm-ups and 64 measured IDs. The second repeat reversed the
transport order. The endpoint remains host observation of the **last**
reader's GPU completion, measured from producer output preparation.

The [reproduction commands](../../README.md#gpu-submission-and-completion-traces)
use receiver 05 and fast build 02. The local runs used
`RCLPY_HERMOS_DEVICE_BUNDLE=$PWD/build/hermos/device-p0-4122994-01`,
a fresh verified bundle for the matching installation. The earlier
`gpu-native-p0-ref-256m8-2hz-01` failed a build provenance check. The
first trace smoke test stopped before measurement on a loader check.
Neither supplied data. The corrected one-reader smoke test
`gpu-native-p0-trace-smoke-02` delivered all 16 measured receipts.

#### Uninstrumented references

`gpu-native-p0-ref-256m8-2hz-02` delivered all 2,048 measured receipts
and all warm-ups in order at 2.000 Hz. A and C11 p50 values were
387.518 and 17.042 ms, with p99 of 403.229 and 39.789 ms. The median
paired A/C11 ratios were 22.74× and 10.14×. C11 took at least 32 ms
on 13 and 16 IDs in the two repeats. No ID was excluded from quantiles.

After the diagnostics, `gpu-native-p0-ref-256m8-2hz-03` delivered
another 2,048/2,048 measured receipts and all warm-ups in order.
A and C11 p50 were 380.382 and 16.855 ms, with p99 of 397.727 and
40.075 ms. Paired speedups were 22.57× and 9.925×. There were 16 and
15 C11 IDs at or above 32 ms. The two uninstrumented stages bracket
the profiler runs. Compare them separately, without pooling IDs or
using timestamps from a profiled run in a speedup.

#### Where the first completion moves

`gpu-native-p0-trace-256m8-2hz-01` repeated these conditions with
CUDA and NVTX tracing and delivered 2,048/2,048 measured receipts.
The trace runner uses a registered peer group in the diagnostic
namespace. All instrumented stages are excluded from speedups.
For each ID, select the reader with the earliest host completion, even
if another callback entered first. This reader also finished its GPU
work first on all 256 measured IDs across both arms.

The entries below are independent medians in ms across both repeats.
Producer fill overlaps reader work. The launch-to-start interval includes
any remaining producer dependency. Do not add columns or rows to reconstruct
elapsed times. The split uses the earlier 32 ms last-completion threshold.

| Interval | A, all 128 | C11, 100 below 32 ms | C11, 28 at least 32 ms |
|---|---:|---:|---:|
| Producer fill kernel | 1.287 | 1.735 | 3.519 |
| Preparation to selected callback | 346.032 | 1.317 | 1.274 |
| Reader range entry to first sum launch | 10.952 | 0.845 | 0.734 |
| Host launch call | 0.029 | 0.073 | 0.068 |
| Launch return to GPU start | 9.690 | 0.574 | 3.085 |
| First sum kernel, start to end | 1.394 | 1.719 | 21.968 |
| Final sum kernel | 0.003 | 0.004 | 0.009 |
| Final kernel end to reader range exit | 0.010 | 0.011 | 0.013 |
| Preparation to first host completion | 368.947 | 4.500 | 27.090 |
| First to last host completion | 14.177 | 12.390 | 12.097 |
| Preparation to last host completion | 386.104 | 16.838 | 38.718 |

The C11 first sum started a median 0.170 and 0.398 ms after the later
of launch return and producer fill end in the two groups. Its elapsed
kernel interval increased by about 20.25 ms. In all 100 shorter IDs,
only one reader had started `reduce_bytes` before the first such kernel
ended, even though all eight launch calls had returned on 76 of them.
In the longer group, all eight calls had returned on every ID. Eight
kernels had started on 27 IDs and seven on the remaining ID. A had one
started kernel on all 128 IDs. Each group describes a timing pattern.
The recorded intervals include interruptions and cannot identify GPU
residency, concurrent execution, or a driver scheduling quantum.

Each trace case covered nine peers and 1,224 packed kernels including
warm-up. For each repeat A recorded 72 full D2H copies and 576 full
H2D copies. Both transports recorded 1,152 eight-byte D2H checks. These
were the only CUDA memcpy records for C11. This inventory covers the
captured CUDA activities. It does not cover arbitrary CPU memory traffic.

#### Reader count and start spacing

To vary the fanout, `gpu-native-p0-trace-256m124-2hz-02` ran C11 with
one, two and four readers at 2 Hz, two repeats with the same sample
counts. It delivered 896/896 measured receipts. These cases and the
eight-reader trace above used no frequency observer. The table groups
complete measured IDs by the number of readers whose first sum kernel
started before the earliest such kernel ended. Start spacing pools the
differences between adjacent GPU starts sorted within each ID. All
times are medians in ms.

| Readers | Started | IDs | Fill | First finisher's sum | Start spacing | End to end |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 128 | 3.705 | 3.354 | — | 8.798 |
| 2 | 2 | 128 | 3.711 | 6.559 | 2.600 | 13.839 |
| 4 | 1 | 60 | 1.624 | 1.678 | 1.815 | 9.656 |
| 4 | 4 | 68 | 3.711 | 11.757 | 2.600 | 22.585 |
| 8 | 1 | 100 | 1.735 | 1.719 | 1.806 | 16.838 |
| 8 | 7 | 1 | 3.440 | 19.187 | 2.576 | 37.271 |
| 8 | 8 | 27 | 3.526 | 21.985 | 2.588 | 38.749 |

In the 2/2, 4/4 and 8/8 rows, the median time between the last
reduction start and first reduction end was 3.960, 3.956 and
3.898 ms. The start spread grew from 2.600 to 7.800 to 18.097 ms.
The first completion moved along with the later starts. The trace
does not identify which context occupied the GPU between timestamps.

#### Frequency observations

`gpu-native-p0-clock-256m48-2hz-02` repeated C11 at 2 Hz with the
separate read-only observer. All 1,536 measured receipts and all warm-ups
arrived in order. For each measured ID, take the last GPC reading that
finished by fill preparation and record its age from read start. All
256 prior samples began within 4.514 ms of preparation. The second GPC
column uses the first read fully between preparation and the first host
completion. Ranges span the observed frames in each group.

| Readers | Started | IDs | Pre-fill GPC (MHz) | First in window (MHz) | IDs with window sample | End-to-end p50 (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 4 | 1 | 36 | 522–1,197 | 522–1,197 | 36 | 9.642 |
| 4 | 4 | 92 | 315–360 | 315–351 | 92 | 22.574 |
| 8 | 1 | 94 | 540–1,215 | 540–1,215 | 86 | 16.904 |
| 8 | 7 or 8 | 34 | 315–387 | 315–378 | 34 | 38.601 |

All 34 eight-reader IDs with multiple starts took at least 32 ms.
The other 94 were faster. The devfreq reading already differed
before publication. Some readings changed during a single ID.
These are observations under the default governor. They do not
establish causation or a general frequency threshold. Sampling can
perturb the timing, and the fraction of longer IDs varies by run.

Earlier `gpu-native-p0-trace-256m124-2hz-01` and
`gpu-native-p0-clock-256m48-2hz-01` overlapped a separate host test.
They are preserved separately and excluded from both tables. In the
earlier eight-reader clock run five IDs with multiple starts finished
under 32 ms. The 32 ms split is descriptive even at the same payload.

#### Frame-sized inputs at 30 Hz

`gpu-native-p0-ref-4m-30hz-01` and `gpu-native-p0-ref-4k-30hz-01`
used the same uninstrumented A and C11 workload above at 30 Hz, depth
four, eight pool blocks, one or eight independent readers, 48 warm-ups
and 300 measured frames per repeat. Each stage delivered 10,800/10,800
measured receipts and all warm-ups in order. Each table value is the
median of two run quantiles or of their paired A/C11 ratios.
4K represents a flat 3,840 × 2,160 × 3 byte tensor without camera
capture or image decoding.

| Input | Readers | A p50 / p99 (ms) | C11 p50 / p99 (ms) | A/C11 p50 | A/C11 p99 |
|---|---:|---:|---:|---:|---:|
| 4 MiB | 1 | 8.958 / 9.607 | 1.506 / 1.804 | 5.95× | 5.34× |
| 4 MiB | 8 | 17.882 / 18.567 | 4.785 / 5.141 | 3.74× | 3.61× |
| 4K RGB | 1 | 25.432 / 27.554 | 1.828 / 2.084 | 13.92× | 13.22× |
| 4K RGB | 8 | 45.159 / 50.033 | 5.518 / 5.780 | 8.18× | 8.66× |

For each measured ID, compare latest reader completion minus publisher
fill start to the configured period of 33,333,333 ns. At 4K and eight
readers, A completed 0/600 frames within this period, while C11 completed
600/600. A still published at 30 Hz and delivered every ID. In both repeats
all 299 consecutive pairs of measured publications overlapped in A.
Every other table row met this period for both arms on all 600 frames.
This is an observed deadline count for a short run with a synthetic
workload. The one-period threshold does not change the latency metric.

At 4K and eight readers, the first callback arrived at 32.735 ms in A
and 0.638 ms in C11 (median of run medians). In C11 the first-to-last
completion spread alone was 3.591 ms against a 50× p50 budget of
0.903 ms. Optimizing work before the first callback alone would still
leave that measured spread if reader execution stayed the same.

#### What separates readers at 30 Hz

`gpu-native-p0-trace-4m8-30hz-01` and
`gpu-native-p0-trace-4k8-30hz-01` repeated the eight-reader cases with
CUDA and NVTX tracing, delivering 9,600/9,600 measured receipts per
stage. For each measured ID, sort readers by GPU start of `reduce_bytes`.
For each adjacent pair, measure from the previous reader's `finish` end
through the next reader's `reduce_bytes` start. Across 600 IDs and
4,200 pairs per row, every interval was nonnegative. Each reader's
full reduction traversed the same buffer size in both arms.

| Input | Arm | First-stage kernel (µs) | Start to next start (µs) | Finish to next start (µs) | Next launch returned and fill ended by prior finish | Sum of seven gaps per ID (ms) |
|---|---|---:|---:|---:|---:|---:|
| 4 MiB | A | 55.5 | 460.6 | 396.1 | 3,745 / 4,200 | 5.812 |
| 4 MiB | C11 | 55.7 | 463.0 | 398.1 | 4,195 / 4,200 | 2.786 |
| 4K RGB | A | 254.7 | 594.5 | 324.7 | 4,160 / 4,200 | 2.948 |
| 4K RGB | C11 | 112.9 | 521.2 | 399.1 | 4,197 / 4,200 | 2.793 |

Kernel durations use the median across all 4,800 receipts, spacing and
gaps use pooled pair medians, and the last column is the median of
per-ID sums. A can have large gaps within an ID even when typical
individual gaps are small. Other activity, including H2D copies in A,
may run between two reader kernels. These intervals cannot be interpreted
as GPU idle time or as an isolated context-switch cost.

For C11 at 4 MiB and 4K, median launch-return spread across the eight
processes was 0.260 and 0.317 ms per ID. GPU start spread was 3.240 and
3.661 ms. The seven gaps accounted for a median 84% and 74% of the interval
from the first reader's GPU start to the last reader's final kernel end.
In 8,392 of 8,400 adjacent pairs the next launch had already returned and
the producer kernel had ended. Python submission timing alone cannot
explain these gaps. At 256 MiB the slower IDs showed overlapping kernel
intervals, so this non-overlapping gap decomposition would not apply.

#### Verification and local artifacts

The four uninstrumented stages above delivered all 25,696 measured
receipts. The matched 256 MiB trace, the repeated count and clock
controls and both 30 Hz traces added 23,680/23,680 diagnostic receipts.
All nine stages passed the warm-up, order, requested rate, provenance and
cleanup checks. The two early controls with overlapping host work and
the smoke test are outside these counts.

* `gpu-native-p0-verify-03.log` records the passing
  `G5_VERIFY_GPU_HOST=1 bash scripts/verify` run. The targeted fanout suite
  passed 210 tests.
* `gpu-native-p0-replay-02.log` covers 95 archived fanout and local
  stages with 1,348 cases. Five earlier lossy stages reproduced their
  original losses. Replaying them does not qualify them for speedups.
* The local `gpu-native-p0-analysis-01/` directory contains
  `references.csv` from `native.study`, the per-reader CSV exports from
  `diagnostics.timeline` and a standalone `timeline.html` for 3,296
  traced publications. The HTML uses the repeated count and clock
  controls. The numeric exports can be regenerated with the commands
  in the [run guide](../../README.md#gpu-submission-and-completion-traces).

## Pool pressure and sustained delivery

All rate sweeps in this section use 4 MiB, fast build 02, the paired fill
and sum, the 320 MiB DDS control with reusable staging, serial close and
`--capacity`. An offered rate passes only with all warm-up and measured
receipts in order, no skipped pool tick, achieved publication rate within
1% of target and completion rate at least 99% of target. Completion rate
charges the longer of the scheduled window and the time through the last
publisher return or subscriber GPU completion. Sweeps yield no latency
ratios. Warm-up losses are listed separately from measured losses.

The repaired core's `BufferRef` checks the publication timestamp and
reference count before it accepts a new writer. The 100,000 µs grace alone
implies a long-run ceiling of 80 Hz for eight blocks and 320 Hz for 32.
The grace starts at publication, after borrowing and producer work.
A timer arriving at the nominal boundary may therefore miss a block.

* `gpu-native-rate-4m-01` used receiver build 05, 8 blocks, 32 warm-ups
  and 180 measurements once at 30, 60, 75, 80 and 90 Hz with 1 and 8
  readers. All 16,200 measured receipts arrived. A passed every rate. C11
  passed through 75 Hz. At 80 and 90 Hz C11 missed 26 and 52 timer ticks
  respectively for each fanout. Actual send rates were 71.24–71.25 and
  72.24 Hz. Counting eventual receipts alone would hide this bottleneck.
* `gpu-native-expanded-check-06-01` verified the separate 32-slot build.
  It passed 19 device cases, 52 sum checks, 52 fill checks and five layout
  rejections. Only the copied cache header changed in the compiled receiver
  source. The 512 MiB per-process mapping cap, per-read generation, event,
  refcount and eight-read admission checks remain. The 32-block producer
  pool uses 128 MiB instead of 32 MiB at this size. Each subscriber maps
  these same allocations.
* `gpu-native-rate-32blocks-4m-01` used 64 warm-ups and 240 measured IDs
  once per arm, rate and fanout. With one and eight readers C11 passed at
  90, 120, 180, 240 and 300 Hz. At 320 Hz it delivered every ID but skipped
  nine ticks per fanout. A passed 90 and 120 Hz. At 180 Hz it missed two
  warm-up receipts at one reader and 46 at eight. The 240–320 Hz cells
  lost 1,314 measured A receipts in total. The runner returned 2 and
  retained all failed cells. No measured C11 receipts were missing.


For the tighter sweep each case had 96 warm-up IDs, 1,200 measured IDs
and three repeats. The baseline and C11 ran in separate stages. This tests
an offered rate for each transport independently. The grid is finite and the
device clock policy is dynamic, so these are qualified rates on the tested
grid. A pass at one rate does not certify all lower or intermediate rates.

`gpu-native-rate-32blocks-c11-4m-02` delivered 97,200/97,200 measured
receipts. The one-reader cases passed 300 and 310 Hz. With eight readers
the runs at 300, 310 and 320 Hz lost 1, 11 and 22 **warm-up** receipts
respectively across the three repeats. All missing IDs were between 12 and
22, within the first pass through the 32 blocks. This correlation does
not isolate the cost of a cold import. Both fanouts also missed 40 pool
ticks in each 320 Hz run. The clean runner exit here describes measured
deliveries and cleanup only.

`gpu-native-rate-32blocks-c11-4m8-03` passed 220, 240 and 270 Hz with
eight readers. All 86,400 measured deliveries and all warm-ups were in
order. Each of the 72 reader processes hit the cache 1,200 times during
measurement, with zero additional mappings or bypasses. Each held 128 MiB
of mappings. No file descriptor or thread count increased between the
boundary snapshots. Each reader peaked at one live owner and settled.


`gpu-native-rate-32blocks-a-4m-02` delivered 129,600/129,600 measured
receipts with the same protocol. A passed 120, 140 and 160 Hz with one
reader, losing five warm-up receipts at 180 Hz. With eight readers A lost
1, 1, 43 and 147 warm-up receipts at 120, 140, 160 and 180 Hz respectively.
`gpu-native-rate-32blocks-a-4m8-03` passed 90, 100 and 110 Hz with eight
readers, including all warm-ups and 86,400/86,400 measured deliveries.

The last two 10 Hz refinements were `gpu-native-rate-32blocks-a-4m1-04`
and `gpu-native-rate-32blocks-c11-4m8-04`. All 3,600 and 57,600 measured
receipts arrived respectively. Warm-up counts disqualified A at 170 Hz
with one reader (three missing) and C11 at 290 Hz with eight (two
missing). C11 passed 280 Hz with eight readers. Each reader did a full sum.
The rates below count publications completed by every reader. Multiplying
by 4 MiB and reader count gives logical data consumed per second. It does
not measure physical bus traffic.

| Readers | A highest passed / next tested fail (Hz) | C11 highest passed / next tested fail (Hz) | Ratio of tested passing rates | C11 logical MiB/s |
|---:|---:|---:|---:|---:|
| 1 | 160 / 170 | 310 / 320 | 1.94 | 1,240 |
| 8 | 110 / 120 | 280 / 290 | 2.55 | 8,960 |

These cells span only 1,200 measured IDs per repeat. They establish
repeatable offered rates for this finite trial. Longer runs and different
cold starts can shift both thresholds.

### One-minute confirmation at depth four

Each run below began in fresh processes, kept 96 warm-up IDs and measured
exactly 60 seconds' worth of offered IDs. Each had one repeat. The original
three shorter repeats and this extra confirmation must all pass to qualify
a rate here. All of these stages passed cleanup and all **measured** IDs
were delivered. The 280 Hz failure concerned a missing warm-up ID.

| Stage after `gpu-native-capacity-` | Readers | Arm | Hz | Measured receipts | Warm-up lost | Sustained |
|---|---:|---|---:|---:|---:|---|
| `1-a-60s-01` | 1 | A | 160 | 9,600 | 0 | yes |
| `1-c11-60s-01` | 1 | C11 | 310 | 18,600 | 0 | yes |
| `8-a-60s-01` | 8 | A | 110 | 52,800 | 0 | yes |
| `8-c11-60s-01` | 8 | C11 | 280 | 134,400 | 1 | no |
| `8-c11-270-60s-01` | 8 | C11 | 270 | 129,600 | 0 | yes |

At depth four the highest rates passing both durations are **160 and 310
Hz** with one reader (1.94×) and **110 and 270 Hz** with eight (2.45×).
These are ratios of tested publication rates. The eight-reader C11 rate
corresponds to 8,640 MiB/s of logical consumer input.

In the 280 Hz failure reader 6 went from ID 17 to ID 19. At the observed
GPU completion of ID 17, five later publish calls had already returned.
The history depth was four. In the 120 Hz A failure above, five later
publications had returned by the next callback. These timestamps motivate
a queue-depth control. They do not locate the exact loss in the pipeline.

### Matched depth-eight control

`gpu-native-rate-depth8-4m8-01` set the BEST_EFFORT history depth to
eight for all publishers and subscribers, retaining the same 32-block pool
and read admission limits. With eight readers it repeated A and C11 at
120 and 280 Hz three times per arm, with 96 warm-up and 1,200 measured
IDs each. A passed all three 120 Hz repeats. C11 passed all three at
both rates. At 280 Hz A lost 347 warm-up and 4,492 measured receipts.
The runner returned 2, with no latency contrasts accepted.

The two conditions that had been sensitive to a single cold-start loss
at depth four were checked again in fresh one-minute runs at depth eight.
`gpu-native-capacity-depth8-a-120-60s-01` delivered 57,600/57,600 and
`gpu-native-capacity-depth8-c11-280-60s-01` delivered 134,400/134,400.
Both passed including all warm-up IDs. C11 had 16,800 cache hits per
reader during measurement, with no new mappings and stable descriptor
and thread counts. This control supports testing additional history when
cold arrivals accumulate. It does not establish the maximum rate for
depth eight or guarantee every startup. The default remains four.

## Same-stream GPU work

[The CUDA control](../../diagnostics/workload.cu) uses one private CUDA
allocation and a single stream. It excludes IPC, rclpy, host payload copies,
Tensor wrapping and the second process. Header and exact sum validation
follow each host timing boundary. Device time uses three CUDA events.
Host time includes enqueue and the final event synchronization. Each
column is summarized independently. A zero rate indicates consecutive
iterations with scalar validation. These are synthetic controls and cannot
serve as a measured transfer speedup or a universal lower bound.

`gpu-native-workload-01` checked 288 iterations, alternating the reference
and four-vector variant in forward and reverse order. Discarding the
first eight per condition, the reference GPU p50 was 7.106 ms at 256 MiB
and 2 Hz versus 2.805 ms without pacing. The grouped variant took 7.089 ms
at 2 Hz. Its extra independent loads did little for this case.

`gpu-native-workload-02` added a CUDA memset with a header kernel, and
read the GPU GPC and memory bandwidth manager devfreq values immediately
after each timed synchronization. All 432 headers and sums matched.
After 12 warm-up iterations each mode has 20 samples. Reference times
are in ms. The last two columns give the other modes' total GPU p50.

| MiB | Hz | Fill | Sum | GPU | Host | GPC MHz | Grouped | Memset |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 5 | 0.811 | 0.870 | 1.681 | 2.467 | 315 | 1.679 | 1.557 |
| 64 | 0 | 0.806 | 0.868 | 1.677 | 2.026 | 315 | 1.676 | 1.550 |
| 256 | 2 | 3.723 | 3.369 | 7.091 | 7.879 | 315 | 7.078 | 7.087 |
| 256 | 0 | 1.296 | 1.420 | 2.734 | 2.962 | 1,386 | 2.826 | 2.697 |
| 512 | 1 | 7.596 | 6.709 | 14.308 | 15.096 | 315 | 14.281 | 14.319 |
| 512 | 0 | 2.722 | 2.891 | 5.635 | 5.680 | 1,386 | 5.631 | 5.612 |

The 256 MiB paced GPU p50 alone exceeds the 4.557 ms target computed
from the earlier full-payload A runs. The unpaced GPU p50 is below it.
All 60 post-completion readings across modes at 2 Hz were 315 MHz.
At zero Hz the range was 1,377–1,386 MHz. The bandwidth manager's
median changed from 2,750 to 3,200 MHz. In this study each paced block
preceded its unpaced block. Cadence, order, memory state and device
frequency covary, so attributing the entire difference to GPU clocks would
require another control. Neither kernel variant was promoted.

## Longer matched latency runs and CPU waits

`gpu-native-long-4m-30hz-01` and
`gpu-native-long-4m-30hz-blocking-01` used 4 MiB at 30 Hz, A and C11,
one and eight independent readers, 64 warm-ups, then 1,200 measured IDs
per case. Each stage ran two repeats with A and C11 in opposite orders
and completed 43,200/43,200 measured deliveries. Raw ID replay also
checked every warm-up receipt and ordering. Each run used build 06 with
32 pool blocks, fast build 02, both packed kernels and serial close.
The second stage selects a blocking CUDA event in both receivers.
Each publisher still writes the entire tensor. The reader still observes
completion on the host before the two scalar checks.

Numbers are in ms, with medians across the two run quantiles. CPU is
process CPU time per publication. Reader CPU is summed across all
readers. It can exceed wall latency. Ratios are medians of paired
A/C11 ratios at p50, p95 and p99 in that order.

| Wait | Readers | Arm | p50 | p95 | p99 | CPU publisher | CPU readers | Ratios |
|---|---:|---|---:|---:|---:|---:|---:|---|
| Default | 1 | A | 8.513 | 8.956 | 9.239 | 3.168 | 8.729 | — |
| Default | 1 | C11 | 1.487 | 1.691 | 1.796 | 1.257 | 4.103 | 5.73 / 5.29 / 5.14 |
| Default | 8 | A | 17.775 | 18.289 | 18.603 | 5.625 | 101.721 | — |
| Default | 8 | C11 | 4.772 | 4.924 | 5.070 | 1.681 | 47.397 | 3.72 / 3.72 / 3.67 |
| Blocking | 1 | A | 8.933 | 9.357 | 9.677 | 3.167 | 9.267 | — |
| Blocking | 1 | C11 | 1.529 | 1.734 | 1.852 | 1.327 | 3.526 | 5.84 / 5.40 / 5.23 |
| Blocking | 8 | A | 17.549 | 17.894 | 18.497 | 5.557 | 77.905 | — |
| Blocking | 8 | C11 | 4.925 | 5.084 | 5.237 | 1.601 | 31.937 | 3.56 / 3.52 / 3.53 |

At eight readers the blocking stage used 32.6% less C11 reader CPU with
3.2% higher p50 and 3.3% higher p99. At one reader the corresponding
CPU saving was 14.1%, with a 2.9% increase in p50. The stages ran in a
fixed order. Device state can affect these between-stage differences.
Keep the blocking option separate from the default latency run.

The default C11 first-to-last GPU completion spread for eight readers
was 3.180 ms, compared with an entire p50 target of 0.356 ms at the
observed A latency. The 4 MiB workload still misses the 50× target.
Two repeats improve tail coverage per run but leave uncertainty about
between-run variation.

## Ten-minute mapping and resource check

`gpu-native-soak-32blocks-4m8-30hz-01` ran C11 at 4 MiB and 30 Hz with
the same 32-block build, 96 warm-ups, 18,000 measured publications,
eight readers and `--resource-diagnostics`. All 144,000 measured
deliveries arrived in order, as did all warm-ups. The measured publisher
rate was 30.0005 Hz. This is a diagnostic stage with no speedup claim.

The [stability replay](../stability.py) checked counters after warm-up,
at the last measured ID and at save. Every reader retained exactly 32
mappings totalling 128 MiB throughout the observation points. Each had
18,000 hits in the measured interval, no new mappings or bypasses and
one fresh ready event opened for every hit. Peak ownership was one per
reader. All nine processes settled without pending or active owners.
FD and thread counts were unchanged at the two measurement boundaries.

Reader RSS grew by 1,560–2,580 KiB and PSS by 1,564–2,580 KiB.
Publisher RSS and PSS grew by 1,716 and 1,736 KiB respectively. Every
process retains its complete list of timestamp rows through save. These
snapshots support stable mapping counts but do not rule out smaller host
memory leaks. Across ten consecutive windows of 1,800 measured IDs each,
the all-reader p50 ranged from 4.756 to 4.768 ms.

## Verification snapshot, 2026-12-24

* `G5_VERIFY_GPU_HOST=1 bash scripts/verify` passed, including the
  GPU host suite (`gpu-native-fast-verify-02.log`). The fanout suite
  passed 186 tests with `python3 -B -m pytest -p no:cacheprovider -q
  experiments/g5/gpu_fanout/test`.
* The Release cache header and loaded bindings passed checks for builds
  05 and 06 (`gpu-native-compare-host-05-01.log` and
  `gpu-native-compare-host-06-01.log`). The final 06/02 host check
  included 27 worker tests under sanitizers
  (`gpu-native-fast-host-check-05.log`). All five adapter CTest groups
  passed (`gpu-native-ctest-06-01.log`).
* `gpu-native-replay-02.log` records the offline audit of 54 completed
  fanout and local control stages with 1,085 cases, including earlier
  work. Three stages contain measured losses, with 44, 1,314 and 4,492
  missing receipts. Replay verifies the original evidence and failure
  verdicts. It does not qualify those affected pairs. Interrupted stages
  and unsuccessful lifecycle checks are excluded. The separate CUDA
  workload CSV files and the ROS-only shutdown traces are outside the
  count of 54.
* The steady-state GPU checks, stress controls and matched comparisons
  were run with the shared device's existing governor and power settings.
  Performance measurements use synthetic uint8 data. Functional coverage
  also includes float32. There is no real application or other-device
  performance claim.
