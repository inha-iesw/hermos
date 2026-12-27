# Thor GPU receiver pilot

The [follow-up experiments](fastpath/EVIDENCE.md) cover shutdown isolation,
the paired CUDA workload, caller publication and sustained delivery.

These measurements use independent rclpy processes on the same Thor. The workload
creates a uint8 output in place. Each reader reduces all bytes on its own CUDA
stream and checks the sequence and checksum. Completion is measured from before
publisher output preparation to the last subscriber's host observation of the
completed GPU read for that ID. Both scalar diagnostics follow that timestamp.
The 50× threshold at quantile q requires HERM0S < Vanilla(q)/50 under lossless,
matched pacing. A and B use the stock Release builds. See the
[protocol and commands](../README.md#isolated-gpu-receiver-experiment) for the C arms.

All stage names below are relative to `log/hermos/g5/`. Every finished stage has
a separate device record and retains its raw data locally. No GPU clock, power
or MPS policy was changed. Recorded governor limits were 315–1,386 MHz. This
range does not tell us the actual frequency during each frame.

## Receiver results

No valid end-to-end pair exceeded 50×. Across seven finished six-arm performance
matrices there were 64 valid HERM0S factorial groups and 56 matched A/C11
pairs. The eight missing Vanilla comparisons all had receipt loss under
default DDS at 4 MiB. One additional matrix stopped on a subscriber SIGSEGV
during shutdown and is entirely excluded. This remains a release blocker.
The implementation is confined to the experiment.

| Payload | Valid groups | Cache saved p50 with Python | Cache saved p50 with native | Native saved p50 without cache | Native saved p50 with cache |
|---|---:|---:|---:|---:|---:|
| 64 KiB | 8 | 8 | 8 | 1 | 7 |
| 4 MiB | 40 | 40 | 38 | 24 | 24 |
| 64 MiB | 16 | 13 | 15 | 8 | 12 |
| All | 64 | 61 | 61 | 33 | 43 |

Each entry counts negative paired changes in `results/comparisons.json`.
For each `factorial_valid` group, read `effects_ns.p50` in the column order
`cache_legacy`, `cache_native`, `native_strict`, `native_cached`. These are
descriptive counts across sizes, offered rates, fanouts and Vanilla controls.
They do not estimate the probability of improvement for a new workload.
At p99 the cache reduced latency in 62/64 groups with Python and 64/64 with
native decode. All tail results are exploratory.

Mapping reuse is the most consistent candidate for further testing. Native
decode shortened its own call but its incremental end-to-end effect varied.
The next decision depends on understanding shutdown safety and the time from
GPU readiness to observed completion. The publisher worker, kernel notification
path and global device policies stayed fixed throughout this experiment.

## Local CUDA control

`gpu-native-local-64k-01` includes 96 cases, 11,520 measured reader observations,
two repeats, eight warm-ups and 32 measured IDs. All checks passed. Times below
are per-repeat medians in µs, with eight readers and inline scalar validation.

| 64 KiB | First start to last completion | First to last completion | Adjacent gap |
|---|---:|---:|---:|
| Separate processes, 5 Hz | 4,129 / 4,102 | 3,114 / 3,142 | 446.5 / 448.4 |
| One process, eight streams, 5 Hz | 2,417 / 2,301 | 799 / 992 | 80.6 / 92.2 |
| Separate processes, 30 Hz | 4,021 / 4,020 | 3,147 / 3,143 | 449.2 / 448.0 |
| Separate processes, closed loop | 1,173 / 1,170 | 830 / 834 | 118.8 / 119.8 |

The large gap survives removal of ROS, HERM0S and transport. It also changes
with pacing. At 5 Hz, all eight submissions preceded the first completion for
28 and 32 of 32 IDs with separate processes, versus 13 and 9 with threads.
Threads had roughly 1.1 ms start skew. The local control cannot isolate a
CUDA time slice, GIL contention or power gating, or provide a fixed lower bound.

A second stage, `gpu-native-local-64k-validation-01`, used eight readers,
the full reduction and both validation modes at 5 Hz, 30 Hz and closed loop.
It passed all 6,144 measured reader observations. With separate processes at
5 Hz the adjacent completion gap was 447.2/448.9 µs inline and 448.8/449.2 µs
with deferred checks. Post-event scalar reads alone cannot explain this gap.
At 30 Hz the inline gap varied from 147.4 to 449.3 µs across the two repeats.
Closed-loop runs used a barrier and different pacing. Scheduling order and
device state remain possible confounders.

### 4 MiB local control

`gpu-native-local-4m-02` repeated the 64 KiB control protocol with a
4 MiB local input. All 96 cases and 11,520 measured reader observations
passed replay. The table gives both run medians in µs for eight readers.
Full work sums the whole input. Header work sums only the first eight bytes.

| Readers and work | First start to last completion | First to last completion | Adjacent gap |
|---|---:|---:|---:|
| Separate processes, full, 5 Hz | 9,501 / 9,441 | 7,809 / 7,810 | 1,113.6 / 1,115.1 |
| Separate processes, full, 30 Hz | 9,364 / 9,357 | 7,811 / 7,815 | 1,115.8 / 1,116.2 |
| Separate processes, full, closed loop | 3,402 / 3,233 | 2,801 / 2,806 | 399.1 / 398.3 |
| Separate processes, header, 5 Hz | 3,829 / 3,812 | 2,852 / 2,849 | 408.5 / 410.2 |
| Threads, full, 5 Hz | 8,114 / 7,932 | 4,615 / 4,631 | 500.2 / 816.0 |

With separate processes doing the full reduction at 5 or 30 Hz, all eight
submissions preceded the first observed completion on all 32 measured IDs
in each repeat. The 7.81 ms completion spread is close to the 7.85 ms C11
spread in the separate transport tests. With threads at 5 Hz, start skew
alone reached 1.10/0.95 ms. Both the amount of GPU work and the submission
schedule affect the observed gaps. These measurements cannot identify a
single fixed cost for switching CUDA contexts.

The preceding `gpu-native-local-4m-01` was interrupted. Its summary exists
but the official runner never wrote `device-session.json`. Exclude all its
numbers. Another worktree attempted to load the same module at startup and
its insertion failed. Only this runner reached the test command. After
checking the exact load time, bundle identity, absent runner, zero references
and no holders or GPU clients, the original test module was unloaded normally.
`gpu-native-local-4m-01-recovery.json` records that separate cleanup. It
does not replace the missing runner verdict.

## Control pair

`gpu-native-baseline-64k-pilot-01` used 64 KiB, 5 Hz, eight warm-ups, 32
measured IDs and two fresh repeats. All 1,152 expected receipts were present.

| Readers | A p50 µs | B p50 µs | A/B p50 | A/B p99 |
|---:|---:|---:|---:|---:|
| 1 | 2,544 / 2,699 | 2,633 / 3,069 | 0.966 / 0.879 | 0.638 / 1.410 |
| 8 | 9,142 / 8,960 | 7,660 / 6,649 | 1.193 / 1.347 | 1.112 / 1.025 |

At eight readers the p50 thresholds were 182.83 and 179.19 µs. The sum of
publisher and reader CPU time per measured ID averaged 165.1 ms for B and
147.4 ms for A across the two runs. These process counters include work
between callbacks and are separate from elapsed latency.

B reached the first callback in 939/941 µs with eight readers. The completion
spread was 3,264/3,296 µs for B and 3,135/3,120 µs for A. Even reaching the first
callback alone exceeded the 50× budget in this cell. Per-stage medians come
from separately ordered samples and should not be added together.

## Build and safety checks

The production checkout was 0c17bd6 with HERM0S a143ceaa and the verified
repaired core patch `ed03acea128ea3abcf2a9aafa5bb256ce56ac35b0ba22ca492d68f1aa6557dd6`.
The experiment compiled patched source copies in private prefix 05. Only
subscribers in C arms select those bindings. Each run saves the exact source
archive and binary hashes, including uncommitted experimental files.

- The workspace verification with `G5_VERIFY_GPU_HOST=1` passed, including
  the 90 GPU benchmark tests. The fanout suite passed all 139 tests, including
  the 13 new readiness checks. Earlier stages used the 126-test harness
  before the optional readiness observer was added.
- The isolated CPU-only cache test checked identity changes, ownership transfer,
  duplicate insertion, byte and entry limits, and a sticky teardown failure.
  The five GPU adapter host suites passed 123 cases in the test build.
- `gpu-native-check-05-01` passed four blocked-stream tests in the separate
  gate extension and 11 tests with the uninstrumented Release bindings. These
  covered invalid metadata, generation turnover, retained aliases, cross-language
  peers, endpoint recreation, asynchronous drain and isolated peer failures.
- The earlier `gpu-native-check-04-01` had 11 passes and four failures from
  running stalled-stream tests without the test gate. The initial six-case
  `gpu-native-matrix-smoke-01` used prefix 02 and is excluded from estimates.
  The final cache code rejects recreation after a simulated teardown failure.
  A successful pilot does not establish full production safety.

## 4 MiB, 5 Hz, default DDS settings

`gpu-native-matrix-4m-05hz-01` ran 48 cases in four balanced repeats. Each
case used 12 warm-up and 32 measured IDs. All eight HERM0S factorial groups
were valid. A missed 30 of 128 receipts with one reader and 14 of 1,024 with
eight. Every A run had loss. The runner returned 2 as required. All HERM0S
arms delivered 5,760/5,760 combined. No Vanilla speedup is claimed here.

The table gives medians of the four run-level quantiles in ms. CPU is the
median aggregate process CPU time in ms per measured ID. Short runs provide
little tail resolution.

| Readers | Arm | p50 | p95 | p99 | CPU |
|---:|---|---:|---:|---:|---:|
| 1 | B | 3.383 | 4.414 | 5.012 | 21.71 |
| 1 | C00 | 3.611 | 3.934 | 4.030 | 22.49 |
| 1 | C10 | 3.294 | 5.431 | 5.526 | 22.22 |
| 1 | C01 | 2.414 | 2.826 | 3.121 | 21.08 |
| 1 | C11 | 2.302 | 2.619 | 2.700 | 20.71 |
| 8 | B | 12.594 | 14.236 | 14.793 | 193.25 |
| 8 | C00 | 12.058 | 14.371 | 14.711 | 190.53 |
| 8 | C10 | 13.184 | 14.399 | 14.559 | 191.53 |
| 8 | C01 | 10.270 | 10.768 | 10.898 | 175.36 |
| 8 | C11 | 10.270 | 10.635 | 10.681 | 180.66 |

The paired B/C11 median speedups were 1.47× and 1.23× for p50 and 1.74× and
1.38× for p99, for one and eight readers respectively. With Python decode,
mapping reuse saved 0.85–1.30 ms with one reader and 1.70–2.74 ms with eight
on every p50 comparison. Each cached receiver saw eight misses, 36 hits and
36 fresh event opens on hits. Aligned mapping retention was 32 MiB per reader.

At eight readers native decode alone increased p50 by 0.51–1.42 ms in all
four repeats. With reuse its incremental change ranged from −43 to +4 µs.
The C00−B drift at eight readers ranged from −841 to +531 µs. These are
end-to-end effects. They cannot identify the cost of the decode call itself.

## Large Fast DDS segment control

After observing loss at both fanouts we defined a second, separate Vanilla
control with a [320 MiB segment and 8,192-entry port queue](fastdds_shm.xml).
This change affects only the Vanilla processes in an explicitly marked stage.
Both variants still send the full payload and use depth four and BEST_EFFORT.
[Fast DDS describes the risk of loss with an undersized segment](https://fast-dds.docs.eprosima.com/en/v2.6.10/fastdds/transport/shared_memory/shared_memory.html).
We did not isolate the two XML parameters from each other or trace individual
packets. Never pool results from the two settings.

`gpu-native-baseline-4m-shm-01` was a separate one-repeat check at 5 Hz with
eight warm-ups and 24 measured IDs. All 432 expected receipts arrived. The
publisher and every Vanilla receiver mapped a 335,941,632-byte Fast DDS segment.
The full payload path and HERM0S remained otherwise unchanged. A/B p50 was
4.18× with one reader and 2.07× with eight.

### Balanced 4 MiB experiment at 5 Hz

`gpu-native-matrix-4m-shm-05hz-01` repeated all 48 conditions with the same
12 warm-up and 32 measured IDs per case and the separate Fast DDS profile.
All 6,912 receipts arrived. Every factorial group and all eight Vanilla/C11
pairs met the rate gate. Values below are medians across four runs. The
latency unit is ms and CPU is aggregate process ms per ID.

| Readers | Arm | p50 | p95 | p99 | CPU |
|---:|---|---:|---:|---:|---:|
| 1 | A with SHM profile | 14.335 | 19.497 | 20.133 | 26.36 |
| 1 | B | 3.423 | 3.959 | 4.092 | 22.14 |
| 1 | C00 | 3.624 | 5.503 | 5.589 | 22.12 |
| 1 | C10 | 3.298 | 3.929 | 3.955 | 21.37 |
| 1 | C01 | 2.424 | 2.800 | 3.301 | 20.72 |
| 1 | C11 | 2.301 | 2.573 | 2.673 | 20.25 |
| 8 | A with SHM profile | 26.685 | 31.913 | 32.175 | 217.52 |
| 8 | B | 12.527 | 14.834 | 15.586 | 187.71 |
| 8 | C00 | 12.765 | 14.003 | 14.333 | 194.31 |
| 8 | C10 | 12.425 | 14.092 | 14.538 | 188.03 |
| 8 | C01 | 10.263 | 10.978 | 11.116 | 176.83 |
| 8 | C11 | 10.233 | 10.573 | 10.633 | 176.72 |

Ratios are computed in each matched repeat before taking their median.

| Readers | A/C11 p50 by repeat | Median p50 / p95 / p99 | B/C11 p50 / p95 / p99 |
|---:|---|---|---|
| 1 | 6.038, 6.383, 6.456, 5.964 | 6.21 / 7.65 / 7.55 | 1.45 / 1.46 / 1.44 |
| 8 | 2.607, 2.590, 2.545, 2.663 | 2.60 / 3.02 / 3.02 | 1.22 / 1.40 / 1.46 |

For one reader the 50× p50 thresholds ranged from 276 to 299 µs, while the
first callback alone arrived after 817–994 µs. For eight readers the thresholds
were 520–545 µs and the first-to-last completion spread was 7,848–7,855 µs.
Thus a change that leaves these spans intact cannot deliver 50× in this cell.

At eight readers, C01−C00 saved 1.45–3.16 ms and C11−C10 saved 1.59–2.58 ms
at p50. C11−C01 ranged from −81 to +58 µs. Native decode alone changed sign
across runs. C00−B varied by −1.44 to +1.33 ms. The repeated mapping effect
is more consistent than the standalone native snapshot's end-to-end effect.

### Receiver clocks, 4 MiB at 5 Hz

`gpu-native-costs-4m-05hz-01` used two repeats with 12 warm-ups and 32
measured IDs. All 2,880 expected receipts arrived across B and the C arms.
These extra host clocks are ineligible for performance ratios. Each entry is
the median of per-reader p50 values in µs, shown for both runs. The export
column includes decoding, mapping, the remaining tensor export and instrumentation.
The wait is the time spent inside the host's completion wait after submission.

| Readers | Arm | Decode | Map | Export | GPU wait |
|---:|---|---:|---:|---:|---:|
| 1 | C00 | 121 / 110 | 576 / 537 | 975 / 897 | 1,164 / 1,183 |
| 1 | C10 | 17 / 17 | 1,832 / 967 | 2,065 / 1,302 | 1,209 / 1,210 |
| 1 | C01 | 105 / 109 | 109 / 123 | 437 / 457 | 898 / 841 |
| 1 | C11 | 17 / 17 | 83 / 90 | 286 / 315 | 1,051 / 914 |
| 8 | C00 | 123 / 118 | 1,802 / 1,824 | 2,241 / 2,226 | 4,591 / 4,463 |
| 8 | C10 | 17 / 16 | 1,682 / 1,720 | 2,032 / 2,023 | 4,240 / 3,697 |
| 8 | C01 | 121 / 115 | 119 / 113 | 543 / 473 | 4,601 / 4,594 |
| 8 | C11 | 17 / 15 | 98 / 91 | 401 / 344 | 4,240 / 4,701 |

Both targeted calls become shorter with C11. At one reader the C10 map call
actually took longer than C00 in both runs. Timing shifts across overlapping
operations and scheduler delays prevent attributing a full end-to-end change
to one call. The remaining GPU wait warrants separate timeline analysis.

For the last reader of **each ID**, the wait was much longer than the median
across readers. At eight readers C11 spent 8.614/8.619 ms in
`completion.synchronize()`, or 83.2%/84.7% of elapsed latency. The corresponding
C00 waits were 9.135/8.869 ms. All eight processes entered the wait before the
first observed completion on 25/32 and 26/32 C11 IDs. Every reader finished last
at least once in each repeat. The wait includes pending stream work and host
scheduling. It does not measure pure GPU execution or context-switch duration.

To reproduce these numbers, join each subscriber's timing sidecar to its raw
rows by ID after warm-up. Select the reader with maximum completion timestamp
for that ID. Take the duration of its `gpu_completion_wait` event, and divide
by that ID's fill-to-last-completion duration for the share. Take medians of
the durations and of the shares separately in each run. The overlap count
compares the latest wait start against the earliest completion on the same ID.

### Separate resource observations

`gpu-native-resources-4m-shm-05hz-01` collected process memory at measurement
boundaries. The 4 MiB, 5 Hz stage had 12 warm-ups and 24 measured IDs, one
repeat, 12 cases and 1,296/1,296 receipts. The following totals sum each peer's
end-of-window proportional set size from Linux smaps, in MiB.

| Readers | A with SHM profile | B | C00 | C10 | C01 | C11 |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1,733.8 | 1,070.6 | 1,071.8 | 1,073.9 | 1,072.0 | 1,072.0 |
| 8 | 7,042.4 | 4,049.4 | 4,052.7 | 4,055.3 | 4,054.1 | 4,053.6 |

These process snapshots include middleware allocations and the enlarged DDS
segment. They do not quantify physical GPU memory. The profile, reader count
and observation time all matter. No speedup uses this instrumented stage.

### 64 MiB, 5 Hz

`gpu-native-baseline-64m-shm-01` first checked both fanouts with eight warm-ups
and 16 measured IDs. All 288 receipts arrived. In the balanced
`gpu-native-matrix-64m-shm-05hz-01` all 6,912 receipts arrived over 48 cases,
12 warm-ups and 32 measured IDs per case. All eight pairs met the 1% rate gate.
A uses the large Fast DDS segment, with new host staging arrays per ID.

| Readers | Arm | p50 ms | p95 ms | p99 ms | CPU ms per ID |
|---:|---|---:|---:|---:|---:|
| 1 | A | 73.316 | 247.779 | 249.050 | 101.54 |
| 1 | B | 17.565 | 19.527 | 19.817 | 35.37 |
| 1 | C00 | 17.446 | 19.453 | 19.543 | 35.22 |
| 1 | C10 | 17.065 | 19.179 | 19.485 | 35.22 |
| 1 | C01 | 16.964 | 17.181 | 17.230 | 34.81 |
| 1 | C11 | 16.922 | 17.169 | 17.189 | 34.35 |
| 8 | A | 149.044 | 323.361 | 329.505 | 784.03 |
| 8 | B | 57.079 | 59.488 | 61.042 | 495.03 |
| 8 | C00 | 57.234 | 58.868 | 59.593 | 496.75 |
| 8 | C10 | 57.036 | 58.450 | 59.255 | 500.33 |
| 8 | C01 | 55.907 | 56.847 | 58.037 | 504.06 |
| 8 | C11 | 55.791 | 56.470 | 56.765 | 496.43 |

Paired median A/C11 speedups for p50, p95 and p99 were 4.34×, 14.43× and
14.49× for one reader, and 2.66×, 5.71× and 5.77× for eight. Each cached
reader reached the 512 MiB mapping cap with eight retained blocks, eight misses
and 36 hits. No insertion bypass was needed. B/C11 p50 improved by only
1.04× and 1.02×. Aggregate CPU time did not improve for eight readers.

Vanilla exceeded 200 ms for exactly 44 of 128 measured IDs at **each** fanout.
B and C11 had zero such IDs. In every A repeat the late IDs were 12, 15, …, 42.
With one reader, the median time **before** the DDS publish call was 176–180 ms
for late IDs versus 8–9 ms otherwise. With eight readers it was 169–171 ms
versus 10–11 ms. The tail ratios include this periodic publisher delay. The
timestamps alone cannot distinguish allocation, device work and host scheduling.

`gpu-native-local-64m-05hz-01` compared the full GPU reduction with an eight-byte
read using eight warm-ups and 32 measured IDs, for 2,304 reader observations.
At 5 Hz, completion with separate processes took 15.61/15.62 ms for one reader
and 54.91/54.68 ms for eight with the full input. With eight bytes those values
fell to 1.20/1.17 ms and 3.97/3.90 ms. The 50× p50 thresholds in the payload
study were 1.45–1.48 ms and 2.97–3.00 ms. The local experiment supports testing
GPU work and scheduling separately. Neither the short read nor timing a callback
instead of completion can substantiate the full-payload claim.

## Reused Vanilla message storage

Vanilla in these runs used both the large segment and a reusable pageable
array in the ROS message. The publisher still copied the entire GPU output
to that array before each publish. Each subscriber still copied the payload
back to its GPU stream and verified the full checksum. Runs with fresh arrays
above remain separate.

### 64 MiB, 5 Hz with reuse

`gpu-native-matrix-64m-reuse-05hz-01` delivered 6,912/6,912 over four repeats
of both fanouts and all six arms. All eight groups passed the rate and delivery
checks. The 5 Hz stages used 12 warm-ups and 32 measured IDs in each process.

| Readers | Arm | p50 ms | p95 ms | p99 ms | CPU ms per ID |
|---:|---|---:|---:|---:|---:|
| 1 | A | 77.492 | 82.240 | 82.682 | 99.27 |
| 1 | B | 17.642 | 19.023 | 19.055 | 34.81 |
| 1 | C00 | 16.935 | 18.872 | 19.114 | 34.17 |
| 1 | C10 | 17.054 | 18.668 | 19.154 | 34.33 |
| 1 | C01 | 16.872 | 17.018 | 17.091 | 33.93 |
| 1 | C11 | 16.850 | 17.058 | 17.114 | 33.90 |
| 8 | A | 140.042 | 144.773 | 145.199 | 784.66 |
| 8 | B | 56.904 | 58.308 | 58.676 | 489.68 |
| 8 | C00 | 56.768 | 57.996 | 58.515 | 492.61 |
| 8 | C10 | 56.976 | 58.533 | 58.998 | 496.69 |
| 8 | C01 | 55.816 | 56.365 | 56.522 | 500.57 |
| 8 | C11 | 55.638 | 56.232 | 56.524 | 495.97 |

Paired A/C11 p50, p95 and p99 speedups were 4.60×, 4.82× and 4.83× with
one reader and 2.52×, 2.57× and 2.56× with eight. The corresponding B/C11
values were 1.05×, 1.12× and 1.11× with one and 1.02×, 1.03× and 1.03× with
eight.

The 64 MiB runs with a fresh array missed the 200 ms period for 44/128 IDs
at each fanout. With reuse, **zero** of 128 exceeded it in either case. In
every repeat the longest pre-publish interval stayed below 8.5 ms with one
reader and 6.9 ms with eight. The median run p99 of Vanilla fell from 249.050
to 82.682 ms and from 329.505 to 145.199 ms. The median A/C11 p99 ratios
fell from 14.49× to 4.83× and from 5.77× to 2.56×. The one-reader Vanilla
p50 increased from 73.316 to 77.492 ms. These separate stages show how the
sender implementation affects the comparison. The change combines array
reuse and elimination of a host copy. It does not isolate the allocator.

At 64 MiB, eight readers, the median C11 p50 was 55.638 ms, versus a 2.801 ms
median threshold for 50×. The gap between first and last observed completion
alone was 14.815 ms. The two receiver optimizations had little effect on
overall latency relative to B. Aggregate CPU time for C11 was 495.97 versus
489.68 ms per ID for B.

### Aborted 4 MiB stage

`gpu-native-matrix-4m-reuse-05hz-01` stopped at case 30 of 48. Subscriber 6
in `4194304-n8-5hz-hermos-repeat-03-C00` exited with SIGSEGV after saving all
44 IDs, including 12 warm-ups. Its last snapshot had zero active and pending
owners, zero native snapshots and no retained mappings. Both experimental
features were off, but C00 still loaded the private binaries. This does not
identify the failing component or exonerate the overlay.

The isolated supervisor recorded the nonzero peer status, confirmed all peers
dead and released all 16 resource pins. The runner preserved pre-existing
metadata and sockets, unloaded its module and returned 1. No fault stack was
available. We exclude **the whole stage**, including the 29 completed cases.
Its raw files, partial comparisons and failure logs stay in the original
directory. No completed summary or final provenance check exists there.

For triage only, two other experiments on this host recorded subscriber
exit −11 after `SAVED`. The read-only logs in the original workspace under
`log/hermos/g5/registered_input/` identify `assigned-eight-confirm-01`
(Vanilla, peer 2) and `assigned-eight-confirm-02` (strict, peer 8). In the
latter, the Python main thread was in Humble's `Node.destroy_node` at
`self.__node.destroy_when_not_in_use()`. The Python stack does not identify
the faulting native instruction. Those 4K experiments used different builds
and placement. They motivate checking shared ROS teardown and do not locate
the fault in this 4 MiB run. No external measurements enter the ratios.

### Shutdown follow-up

`gpu-native-shutdown-4m-8r-05hz-01` used the same 4 MiB, eight-reader,
5 Hz configuration with 12 warm-ups and four measured IDs to exercise
teardown more often. Twelve repeats for each of six arms started 72 separate
epochs. All 648 publisher and subscriber processes had distinct PIDs and
exited with code zero. All 68 recorded descendant exits were zero. The
supervisor confirmed cleanup for every epoch, including all 960 resource pins
across the 60 HERM0S epochs. Vanilla had zero pins to release. All 2,304
measured receipts arrived and the device runner unloaded its module normally.

This short test did not reproduce the fault. There is no confirmed cause
or fix. The native release decision remains open pending a faulting native
stack and a focused shutdown regression test. The latency tables and counts
of paired improvements exclude these 72 short epochs.

### 4 MiB, 5 Hz with reuse

`gpu-native-matrix-4m-reuse-05hz-02` started a new 48-case matrix from
the beginning. The start-of-run source and artifact records and the protocol
matched the aborted run. Python's fault handler was enabled for peer diagnostics
in this and subsequent stages. All nine peers exited normally in the previously
failing case. There were 6,912/6,912 receipts and eight valid matched groups.
The normal exit in this run leaves the previous SIGSEGV unexplained.

| Readers | Arm | p50 ms | p95 ms | p99 ms | CPU ms per ID |
|---:|---|---:|---:|---:|---:|
| 1 | A | 10.155 | 10.396 | 10.720 | 25.74 |
| 1 | B | 3.138 | 4.487 | 4.566 | 21.33 |
| 1 | C00 | 2.515 | 3.579 | 4.366 | 21.19 |
| 1 | C10 | 3.185 | 4.732 | 4.753 | 20.92 |
| 1 | C01 | 2.251 | 2.468 | 2.774 | 19.97 |
| 1 | C11 | 2.214 | 2.421 | 2.527 | 19.75 |
| 8 | A | 22.834 | 23.091 | 23.181 | 212.76 |
| 8 | B | 11.977 | 13.390 | 13.534 | 184.37 |
| 8 | C00 | 11.950 | 13.842 | 13.954 | 187.44 |
| 8 | C10 | 11.531 | 13.845 | 14.240 | 184.06 |
| 8 | C01 | 10.169 | 10.308 | 10.348 | 172.62 |
| 8 | C11 | 10.159 | 10.278 | 10.396 | 172.62 |

Paired median A/C11 p50, p95 and p99 speedups were 4.54×, 4.25× and 4.20×
with one reader and 2.25×, 2.25× and 2.23× with eight. B/C11 gave 1.39×,
1.84× and 1.81× with one and 1.18×, 1.30× and 1.28× with eight. Compute
each ratio before taking the median. Dividing two table entries may give
a different number.

At eight readers the cache saved 1.62–2.52 ms on the Python path and
1.31–2.00 ms on the native path in the four paired p50 comparisons.
With reuse enabled, adding native decoding changed p50 by −21 to +9 µs.
The median first-to-last completion spread of C11 was 7.854 ms, against a
median 50× budget of 457 µs. With one reader, even the first callback
arrived after 744–936 µs against a 200–205 µs budget.

### 4 MiB, 30 Hz with reuse

`gpu-native-matrix-4m-reuse-30hz-01` used 32 warm-ups, 120 measured IDs,
four repeats and 1, 2, 4 or 8 readers. The optional readiness observer
was disabled. All 96 cases finished cleanly, with 43,200/43,200 expected
receipts and all 16 valid groups. Measured rates were 29.9989–30.0006 Hz
and individual send gaps ranged from 32.717 to 33.908 ms. Every ID reached
its last observed completion within one nominal period. At eight readers,
30 Hz represents 120 MiB/s of offered input and 240 reader completions/s,
or 960 MiB/s of logical reader payload. The test offered that load for
four seconds per measured window. Saturation and physical bandwidth remain
unmeasured.

| Readers | Arm | p50 ms | p95 ms | p99 ms | CPU ms per ID |
|---:|---|---:|---:|---:|---:|
| 1 | A | 9.873 | 10.126 | 10.314 | 13.35 |
| 1 | B | 2.396 | 4.056 | 4.301 | 6.93 |
| 1 | C11 | 2.153 | 2.276 | 2.456 | 5.94 |
| 2 | A | 10.644 | 10.954 | 11.146 | 23.03 |
| 2 | B | 3.542 | 5.852 | 5.890 | 13.42 |
| 2 | C11 | 3.301 | 3.377 | 3.468 | 11.66 |
| 4 | A | 15.530 | 15.760 | 15.953 | 54.05 |
| 4 | B | 5.879 | 8.319 | 8.481 | 30.68 |
| 4 | C11 | 5.565 | 5.617 | 5.703 | 26.88 |
| 8 | A | 20.682 | 21.708 | 21.915 | 118.37 |
| 8 | B | 10.621 | 13.191 | 13.476 | 76.28 |
| 8 | C11 | 10.084 | 10.189 | 10.258 | 67.93 |

| Readers | A/C11 p50 / p95 / p99 | B/C11 p50 / p95 / p99 | A p50 / 50 µs | C11 completion spread p50 ms |
|---:|---|---|---:|---:|
| 1 | 4.57 / 4.49 / 4.20 | 1.10 / 1.83 / 1.75 | 197 | 0 |
| 2 | 3.25 / 3.29 / 3.26 | 1.08 / 1.74 / 1.70 | 213 | 1.121 |
| 4 | 2.79 / 2.81 / 2.81 | 1.06 / 1.47 / 1.47 | 311 | 3.364 |
| 8 | 2.05 / 2.13 / 2.11 | 1.05 / 1.29 / 1.31 | 414 | 7.846 |

Each cached reader had eight misses, 144 hits and no capacity bypasses
including warm-up. The next table gives medians of the paired p50 changes
in µs. Negative values indicate shorter latency. The last column is the
per-repeat difference of the native effects with and without the cache.

| Readers | C10−C00 | C11−C01 | C01−C00 | C11−C10 | Interaction |
|---:|---:|---:|---:|---:|---:|
| 1 | −243 | −7 | −333 | −125 | +265 |
| 2 | −166 | +4 | −211 | −23 | +187 |
| 4 | −31 | +41 | −336 | −250 | +77 |
| 8 | +95 | +8 | −657 | −764 | −114 |

The cache reduced p50 on the Python path in all 16 groups. With native
decode, one paired p50 change at two readers was +5 µs. At eight readers
the median p99 reduction from reuse was 3.318 ms with Python decode and
3.379 ms with native decode. Enabling native decode on top of the cache
changed p50 between −50 and +13 µs in the same four repeats. The B/C11
p99 ratios there ranged from 1.29× to 1.35×. Even 120 IDs give little
resolution at p99.

## 64 KiB, 5 Hz with default DDS and fresh staging

`gpu-native-matrix-64k-05hz-01` retained the original small-payload
Vanilla settings. Across four repeats with 12 warm-ups and 32 measured IDs,
all 6,912 receipts arrived, all eight groups passed the rate gate and all
peers exited normally.

| Readers | Arm | p50 ms | p95 ms | p99 ms | CPU ms per ID |
|---:|---|---:|---:|---:|---:|
| 1 | A | 2.723 | 3.139 | 3.254 | 16.20 |
| 1 | B | 2.866 | 3.755 | 3.863 | 20.61 |
| 1 | C00 | 3.002 | 3.722 | 4.210 | 20.82 |
| 1 | C10 | 3.270 | 4.275 | 4.477 | 20.95 |
| 1 | C01 | 1.923 | 2.130 | 2.258 | 19.31 |
| 1 | C11 | 1.758 | 2.119 | 2.176 | 19.87 |
| 8 | A | 8.873 | 9.193 | 9.287 | 142.44 |
| 8 | B | 7.558 | 8.535 | 8.849 | 159.09 |
| 8 | C00 | 6.462 | 8.132 | 8.590 | 161.52 |
| 8 | C10 | 6.801 | 7.809 | 8.356 | 159.15 |
| 8 | C01 | 5.154 | 5.603 | 5.810 | 152.23 |
| 8 | C11 | 4.846 | 5.048 | 5.257 | 150.08 |

Paired median A/C11 ratios were 1.50×, 1.48× and 1.52× with one reader
and 1.83×, 1.82× and 1.78× with eight for p50, p95 and p99. B/C11 ratios
were 1.58×, 1.63× and 1.64× with one reader and 1.52×, 1.69× and 1.68×
with eight. C11 still used more total process CPU time than Vanilla at both
fanouts. Eight aligned mappings retained 16 MiB per cached process even
though the eight logical payloads totalled 512 KiB.

At eight readers, reusing mappings on the Python path saved 1.10–1.61 ms
at p50. Adding native decode to that cache saved another 5–323 µs. Without
the cache, native decode varied from −707 to +1,504 µs. The first callback
on C11 took 732–1,072 µs against p50 budgets of 177–184 µs. The first-to-last
completion spread remained 3.170–3.189 ms, with median adjacent gaps of
454.8–455.9 µs. This spread alone is about 18 times the median target.
The previous transport-free control and this run do not establish a fixed
hardware time slice.

## Separate readiness observations

The following 5 Hz runs used 12 warm-ups, 32 measured IDs and two repeats
for each of the six arms at one and eight readers. After H2D or the stream's
IPC wait, each reader recorded and synchronized a CUDA event before launching
the full checksum. The observation includes host scheduling. Other readers
can already be executing their checksum when the last ready marker returns.
The extra synchronization changes the workload. No ratio or factorial result
is eligible for these stages.

`gpu-native-ready-64k-05hz-01` used the default DDS settings and fresh
arrays. `gpu-native-ready-4m-reuse-05hz-01` and
`gpu-native-ready-64m-reuse-05hz-01` used the large segment and reused
arrays. All 10,368 receipts arrived across these stages. The replay accepted
zero performance contrasts, as required for an instrumented stage.

Values below are per-repeat medians in ms. Ready spans fill to the last
observed readiness. Remaining is the same ID's last completion minus its
last readiness. Done spans fill to last completion with both synchronization
points. Each column is summarized separately.

| Payload | Readers | Arm | Ready | Remaining | Done |
|---|---:|---|---:|---:|---:|
| 64 KiB | 1 | A | 2.530 / 2.976 | 0.131 / 0.185 | 2.663 / 3.170 |
| 64 KiB | 1 | B | 2.750 / 2.930 | 0.166 / 0.229 | 2.970 / 3.174 |
| 64 KiB | 1 | C11 | 1.824 / 1.693 | 0.239 / 0.238 | 2.067 / 1.919 |
| 64 KiB | 8 | A | 5.344 / 5.823 | 3.535 / 3.500 | 8.876 / 9.279 |
| 64 KiB | 8 | B | 6.028 / 6.563 | 3.310 / 3.249 | 9.436 / 9.975 |
| 64 KiB | 8 | C11 | 4.819 / 4.751 | 3.593 / 3.625 | 8.299 / 8.327 |
| 4 MiB | 1 | A | 9.156 / 9.253 | 0.906 / 0.909 | 10.073 / 10.176 |
| 4 MiB | 1 | B | 2.492 / 2.497 | 0.820 / 0.818 | 3.321 / 3.313 |
| 4 MiB | 1 | C11 | 1.486 / 1.529 | 0.828 / 0.829 | 2.315 / 2.354 |
| 4 MiB | 8 | A | 15.270 / 14.916 | 8.967 / 7.858 | 24.196 / 22.760 |
| 4 MiB | 8 | B | 6.522 / 6.359 | 7.978 / 8.660 | 14.623 / 14.795 |
| 4 MiB | 8 | C11 | 4.427 / 4.495 | 8.967 / 8.961 | 13.388 / 13.440 |
| 64 MiB | 1 | A | 62.729 / 65.208 | 14.486 / 14.469 | 77.226 / 79.680 |
| 64 MiB | 1 | B | 2.467 / 2.477 | 14.661 / 14.668 | 17.121 / 17.153 |
| 64 MiB | 1 | C11 | 2.290 / 2.316 | 14.652 / 14.663 | 16.951 / 16.978 |
| 64 MiB | 8 | A | 109.237 / 108.775 | 30.553 / 31.899 | 139.396 / 139.710 |
| 64 MiB | 8 | B | 6.680 / 11.206 | 51.288 / 47.340 | 57.647 / 57.673 |
| 64 MiB | 8 | C11 | 4.278 / 4.253 | 52.307 / 52.292 | 56.367 / 56.381 |

At 4 MiB and eight readers the instrumented C11 p50 increased to
13.388/13.440 ms from about 10.16 ms in the separate ordinary runs.
The synchronization can perturb the schedule substantially. In the first
B repeat, IDs 18 and 21 reached the last callback by 1.02 and 0.94 ms
but the last ready marker took 178.91 and 137.88 ms. This gave B a
readiness p99 of 166.187 ms versus 10.328 ms in the second run. Both
outliers remain in the data. The host timestamps cannot explain their cause.

At 64 MiB and one reader, A spent 62.729/65.208 ms to observe readiness and
C11 took 2.290/2.316 ms. Approximately 14.5–14.7 ms elapsed after that marker
on either path, well beyond the ordinary 1.55 ms end-to-end target. With
eight readers, DMA, inter-process scheduling and the checksum can overlap
differently across transports. The remaining duration must not be interpreted
as pure GPU execution or subtracted from a separate uninstrumented run.
