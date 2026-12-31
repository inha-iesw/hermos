# Repeated GPU Python fanout

This scenario compares pageable GPU→host→stock rclpy DDS→GPU staging with HERM0S
CUDA IPC for one publisher and up to eight separate subscribers. It uses the existing
registered private epoch, normal owned-resource teardown and unchanged reclaim
policy. The HERM0S peer uses the production G5 GPU factory. The stock peer uses the
same ROS timer pacing and whole-uint8 GPU checksum. Both record completion before
the same two scalar diagnostic reads (16 DtoH bytes per received message).

The default matrix is 4K RGB (24,883,200 bytes), Fast DDS, BEST_EFFORT depth 4,
eight pool blocks, 64 warm-up plus 300 measured messages, 5 and 30 Hz, and three
adjacent alternating transport repeats. The pool/read budgets remain fixed.
The 5 Hz setting is a **no-loss candidate**, not a promised outcome. Both rates
retain every missing receipt and actual sender cadence. P99 with 300 observations
is exploratory. Only fresh runs count as independent experiment repeats.

Run from the workspace root with the existing GPU production build and device bundle.

```bash
taskset -c 0-13 bash experiments/g5/gpu_fanout/run.sh \
  "$PWD/log/hermos/g5/gpu-fanout-01"
```

`--subscribers 1 8` adds a one-subscriber control. `--rates 5`, `--repeats 1`,
`--warmup 4 --samples 8` can select a separately labeled smoke run. The output
must be fresh and absolute. Do not edit measured sources or rebuild artifacts
during a run. The source archive and start/end identity use the existing GPU gate.

`--size 65536 --rates 5` selects a separate 64 KiB, 5 Hz control run. The default
size remains 4K RGB. Lowering rate alone need not eliminate large-message loss. The
small-message control changes payload size and must not be presented as a pure
rate effect. Its delivery outcome is still measured rather than assumed.

Each case preserves config, publisher/subscriber-N raw timestamps and counters,
all-receiver drain counts, teardown and recomputed analysis. The report includes
per-subscriber receipts, worst-subscriber loss, common message IDs, the last
subscriber's completion for each common ID, loss bursts, sender drift and the
offered-period diagnostic. It never treats missing messages as zero latency.
All-reader latency in a lossy condition is conditional on common receipts; loss
invalidates paired performance acceptance. Missing receipts cause final exit 2
after all conditions; protocol, identity and cleanup errors remain failures.
Drain starts COUNT rounds for up to five seconds, with a separate one-second
response deadline shared by all readers in each round. No new round starts after
the payload deadline; a round already sent may finish, giving a maximum budget
of 5 + 1 seconds apart from scheduling overhead. A reader that does not answer
within that response budget remains a protocol error. This avoids treating a
normal 5 ms control reply near the payload deadline as a failure.

Peers save sequentially after drain, so the five-second drain is not a common
receipt cutoff. Later peers may receive additional messages before saving;
final raw records, rather than the last COUNT response, determine loss. Warm-up
counts publisher sends, not guaranteed receipts at every subscriber. A complete
measured interval does not imply that every reader received every warm-up ID.

A paired effect requires complete measured receipts and achieved sender rates within
1% of the target and of each other. Also inspect gaps and drift. For each measured
ID, latency starts at output preparation inside the timer callback, including
HERM0S borrow, and ends at the last observed GPU completion. The host observes the
event after summing the full tensor. The two scalar reads and validation occur after each
completion timestamp but still affect subsequent processing, cadence and loss.
These results describe that full consumer workload.

This is a payload-path comparison, separate from `gpu_latency --compare-dds`,
where both transports use the same CUDA IPC payload path. It does not isolate
transport from allocation, pageable staging or language conversion overhead.
The checksum implementation and dtype are matched within this Python comparison.
No fixed-clock, saturation-throughput, physical-memory, real-VLN or Orin claim
follows from this bounded scenario.

Host regression tests require no GPU initialization.

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m pytest experiments/g5/gpu_fanout/test -q
```

## Isolated GPU receiver experiment

[Thor pilot results](native/EVIDENCE.md) include both the default DDS runs with
loss and the separate enlarged-segment control. The 50× goal remains open.

The experiment uses the same uint8 workload, wire schema, sender, QoS, eight pool
blocks and release policy in each HERM0S arm. Only the C-arm subscriber prefixes
change. The production packages and their installed files stay untouched.
Use 1, 2, 4 or 8 subscribers, 1, 2, 5 or 30 Hz, and one size per stage in bytes
(64 KiB, 1/4/16/32/64 MiB or 24,883,200). Keep resource diagnostics in separate
stages using `--resource-diagnostics`. They read memory at both interval boundaries.

| Arm | Publisher | Subscriber metadata | VMM mapping |
|---|---|---|---|
| A | Vanilla rclpy | Full DDS payload | None |
| B | Production HERM0S | Production Python | Per read |
| C00 | Production HERM0S | Overlay Python | Per read |
| C10 | Production HERM0S | Native snapshot | Per read |
| C01 | Production HERM0S | Overlay Python | Reused |
| C11 | Production HERM0S | Native snapshot | Reused |

`C00 − B` measures drift from loading a different binary. Four repeats balance
the positions and immediate predecessors of the four C arms. The A/B pair
alternates around them. Each repeat keeps its own distributions, rate checks,
A/arm speedups and strict A/50 latency thresholds in `results/comparisons.json`.
For a valid C group, compare C10−C00 and C11−C01 for metadata, C01−C00 and
C11−C10 for mapping. The difference between the two effects gives their interaction.
A negative difference means lower latency. A missing or lossy A cannot establish
an A/arm speedup even if the C group is complete. A short pilot cannot establish
a 50× claim or sustained throughput.

### Build and verify on Thor

Run the existing production builds once in a fresh workspace. Use a fresh decimal
overlay ID for each new build. The bundle command refuses to replace an existing
bundle and requires the installed namespace bootstrap and matching kernel headers.

```bash
bash experiments/g5/cpu_latency/production.sh
bash experiments/g5/gpu_latency/production.sh
python3 -B -m experiments.g5.gpu_fanout.native.bundle
bash experiments/g5/gpu_fanout/native/build.sh 05
bash experiments/g5/gpu_fanout/test/native/build_gate.sh 05
G5_VERIFY_GPU_HOST=1 bash scripts/verify
(
  source experiments/g5/environment.sh
  source install/hermos/g5/gpu-comparison-core/local_setup.bash
  source install/hermos/g5/gpu-comparison/local_setup.bash
  python3 -B -m experiments.g5.gpu_fanout.test.native.check 05
  source install/hermos/g5/gpu-native/05/local_setup.bash
  source install/hermos/g5/gpu-native-gate/05/local_setup.bash
  HERMOS_G5_NATIVE_RX=1 HERMOS_G5_VMM_CACHE=1 \
    ctest --test-dir build/hermos/g5/gpu-native/05/gate/rclpy_hermos_gpu \
      -R '^test_gpu_(descriptor|map_admission|api|launch|async_shutdown)$' \
      --output-on-failure --no-tests=error
)
```

The host check builds a CPU-only test against the installed build's private
cache header, exercises rejection of a foreign lease and verifies the overlay.
Host tests use a separate CPU test binding for the synthetic subscription.
Only four stalled-stream device cases load a second GPU extension with the test gate, built
from the same copied source and linked to the same private core. The other
device checks use the Release overlay, including stale generations,
stream joins, asynchronous shutdown and the intentional crash of a test peer
inside an isolated epoch. To include C++ interoperability, build the existing
probe against the stock Release core in a separate prefix.

```bash
(
  set -e
  source experiments/g5/environment.sh
  source install/hermos/g5/gpu-comparison-core/local_setup.bash
  source install/hermos/g5/gpu-comparison/local_setup.bash
  b="$PWD/build/hermos/g5/gpu-native-probe/01"
  p="$PWD/install/hermos/g5/gpu-native-probe/01"
  test ! -e "$b" && test ! -e "$p" || exit 1
  mkdir -p "$b" "$p"
  touch "$b/../COLCON_IGNORE" "$p/../COLCON_IGNORE"
  cmake -S phase4_gpu_core_probe -B "$b" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$p" -DBUILD_TESTING=ON -DG3_REPAIRED_CORE=ON \
    -DPython3_EXECUTABLE=/usr/bin/python3 -DCMAKE_CUDA_ARCHITECTURES=110 \
    -DCMAKE_CUDA_COMPILER=/usr/local/cuda-13.2/bin/nvcc -DCUDAToolkit_ROOT=/usr/local/cuda-13.2
  cmake --build "$b" --target g3_transport_peer
  cmake --install "$b"
)
```

### Device stages

The shell checks for active GPU clients and the existing device or kernel module.
Exit 75 means occupied. The official runner verifies the bundle and temporarily
loads only its own module. It does not modify clocks or start MPS. Use a fresh
absolute path for every attempt. Keep long runs below the runner's time limit or
set `RCLPY_HERMOS_DEVICE_TIMEOUT_SECONDS` explicitly before launch.

On a shared host, start a single runner during an idle window. The initial
availability check cannot reserve the device across workspaces. Two simultaneous
starts can both pass it before one module insertion fails. Wait for the
runner to return and verify `device-session.json` before the next stage. An
interrupted attempt may leave a full `results/summary.json` without a device
verdict. Keep the original files and exclude the whole attempt. Never unload
a module belonging to another session or force a module removal.

```bash
run=experiments/g5/gpu_fanout/run.sh
out="$PWD/log/hermos/g5"
bash "$run" "$out/gpu-native-check-05-01" --check 05 \
  --cpp-prefix "$PWD/install/hermos/g5/gpu-native-probe/01"
bash "$run" "$out/gpu-native-local-64k-01" --local --size 65536 \
  --readers 1 2 4 8 --rates 5 30 0 --work header full --warmup 8 --samples 32 --repeats 2
bash "$run" "$out/gpu-native-baseline-64k-pilot-01" --size 65536 \
  --subscribers 1 8 --rates 5 --warmup 8 --samples 32 --repeats 2
bash "$run" "$out/gpu-native-matrix-4m-05hz-01" --native --build-id 05 \
  --size 4194304 --subscribers 1 8 --rates 5 --warmup 12 --samples 32 --repeats 4
python3 -B -m experiments.g5.gpu_fanout.native.audit "$out/gpu-native-local-64k-01" \
  "$out/gpu-native-baseline-64k-pilot-01" "$out/gpu-native-matrix-4m-05hz-01"
```

The audit checks device cleanup, archived bytes, peer identities, raw timing
rows, counters and comparisons for local, A/B and native stages. Its success
means the records replayed exactly. Check `lost` and the valid contrast counts
independently. Valid factorial effects can coexist with zero usable Vanilla pairs.

For a separate full-payload control, add `--dds-shm` to a paired or six-arm
stage. Only the Vanilla peers receive the archived [Fast DDS XML](native/fastdds_shm.xml).
It requests a 320 MiB segment and 8,192 queued descriptors, leaving QoS,
local-only discovery, GPU operations and the pageable staging code unchanged.
The segment budget covers four 64 MiB payloads with headroom. Before sending,
each Vanilla peer must observe a sufficiently large Fast DDS segment in its
own process mappings. This verifies presence of the mapping. It does not trace
each payload's route. The [Fast DDS SHM documentation](https://fast-dds.docs.eprosima.com/en/v2.6.10/fastdds/transport/shared_memory/shared_memory.html)
describes loss risk with small segments. The [Humble RMW source](https://github.com/ros2/rmw_fastrtps/blob/6.2.10/rmw_fastrtps_shared_cpp/src/participant.cpp#L145-L161)
also appends loopback and SHM transports in local-only mode. A change in
delivery across profiles cannot distinguish segment size from queue depth.
Keep this control separate from the default DDS measurements.

Use `--reuse-staging` for a separate Vanilla control. The publisher owns one
pageable `Dynamic.data` array for the run and constructs a CPU tensor alias once.
Each publication performs a blocking full D2H into that array before calling
the stock rclpy publisher. This removes the per-ID intermediate host tensor,
message allocation and host-to-host array copy. Subscriber H2D, checksum, QoS
and all HERM0S paths stay unchanged. The option can be combined with
`--dds-shm`. Both options enter the pairing key. No pinned-memory claim applies.

The four follow-up matrices below use independent processes, full reductions
and the same fixed Release build. Run one command at a time in a fresh stage.
The first three select both Vanilla controls. The 64 KiB run retains default
DDS and fresh staging to match the original small-payload comparison.

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
run=experiments/g5/gpu_fanout/run.sh
out="$PWD/log/hermos/g5"
rx=(--native --build-id 05 --repeats 4)
reuse=(--dds-shm --reuse-staging)
slow=(--subscribers 1 8 --rates 5 --warmup 12 --samples 32)
bash "$run" "$out/gpu-native-matrix-64m-reuse-05hz-01" \
  "${rx[@]}" "${reuse[@]}" --size 67108864 "${slow[@]}"
export PYTHONFAULTHANDLER=1
bash "$run" "$out/gpu-native-matrix-4m-reuse-05hz-02" \
  "${rx[@]}" "${reuse[@]}" --size 4194304 "${slow[@]}"
bash "$run" "$out/gpu-native-matrix-4m-reuse-30hz-01" \
  "${rx[@]}" "${reuse[@]}" --size 4194304 \
  --subscribers 1 2 4 8 --rates 30 --warmup 32 --samples 120
bash "$run" "$out/gpu-native-matrix-64k-05hz-01" \
  "${rx[@]}" --size 65536 "${slow[@]}"
```

The 4 and 64 MiB `*-shm-05hz-01` matrices use only `--dds-shm` in place
of `"${reuse[@]}"` with distinct output paths. Keep their results separate.
The resource stage used that profile, one repeat and 24 measured IDs.

Use `--ready-diagnostics` on the six-arm matrix for a separate observation of
GPU readiness. Each reader records an event on its consumer stream after H2D
or IPC import and the stream's ready wait, synchronizes it on the host, and
records the host time before the checksum. The event is reused for the usual
full-checksum completion. The sequence is still read only after completion.
Each reader's `gpu_ready_ns` list follows its raw callback rows, including
warm-up. The analysis validates these times against callback entry and
completion before joining the readers by ID.

The extra wait can change the execution order. The readiness stage never
contributes to speedups, factorial effects or 50× thresholds. Its
`last_ready_to_last_done_ns` subtracts two maxima for each common ID. Different
readers may supply those maxima. The value is not the runtime of a GPU kernel.
For the 5 Hz diagnostics use `--ready-diagnostics --repeats 2` in place of
`--repeats 4` with the same size, load and Vanilla controls in new directories.

The PyTorch-only control uses prefilled local inputs and one explicit stream per
reader, either in one process or in separate spawned processes. Each ID has a host
barrier. Rate zero is closed-loop. `header` sums only eight bytes. `full` sums the
whole input. `--validation inline deferred` compares per-ID scalar reads against
validation after the last barrier. The timer spans first reader start to last
observed GPU completion. Start skew, submission skew and completion gaps expose
scheduling effects. This diagnostic cannot identify a fixed context-switch cost,
simulate transport, or supply a latency term to subtract from an end-to-end run.
The 4 MiB control uses the same local command as the 64 KiB control with
`--size 4194304` and a new stage path.

Add `--receiver-costs` after `--native --build-id 05` for a separate diagnostic
stage with B and the C arms. Only subscriber calls are timed. The same recorder
observes Python decode and native snapshot as `descriptor_decode`, the runtime
map call, enclosing tensor export and the host's GPU completion wait. The
`tensor_export_remaining` field excludes the nested decode and map intervals.
The wait includes host observation and scheduling. Measurement hooks add
overhead. Neither this stage nor a resource diagnostic produces speedup claims.

### Repeated shutdown check

The short 4 MiB stage below concentrates on teardown after all peers save their
results. It starts a fresh set of nine processes for each of 72 cases. Keep
the normal release path and enable Python fault tracebacks. Inspect peer exit
codes, descendant exits and cleanup in each `teardown.json`. The four measured
IDs exercise the save boundary. Exclude this stage from latency and throughput
estimates, including the generic ratios emitted by the matrix runner.

```bash
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONFAULTHANDLER=1
stage="$PWD/log/hermos/g5/gpu-native-shutdown-4m-8r-05hz-01"
bash experiments/g5/gpu_fanout/run.sh "$stage" --native --build-id 05 \
  --dds-shm --reuse-staging --size 4194304 --subscribers 8 --rates 5 \
  --warmup 12 --samples 4 --repeats 12
python3 -B -m experiments.g5.gpu_fanout.native.audit "$stage"
```

### Ownership and limits

The private CPU binding validates the immutable lease's schema, then exposes
short-lived scalar and array views under the GIL. The GPU binding copies them
into an owned C++ message before entering CUDA. The public descriptor property
and DDS adapter retain their existing metadata behavior. Each map still takes
a read permit, opens metadata, checks the current UID and acquires a fresh
reference. A cache key includes publisher, block, device, size, socket path and
event bytes. The UID is validated per read. The cache never stores a live event.
A hit reopens the ready event and follows the normal stream wait and deferred
release. Counters include all received warm-up IDs.

The process-wide read epoch retains up to eight VMM mappings and 512 MiB of
aligned allocation size. A full cache or concurrent insertion keeps the ordinary
per-read mapping. There is no eviction with readers in flight. Closing seals
admission and drains outstanding reads before unmapping. Failed teardown keeps
the unresolved handle pinned and prevents cache recreation in the process.
Long-lived endpoints can hold idle mappings until shutdown. The limit bounds
retention per process and does not estimate physical GPU memory use.

## Follow-up experiments

See [measurements and limitations](native/fastpath/EVIDENCE.md). Keep the
device checks and idle-window protocol above. In a fresh shell at workspace
root, choose unused IDs and stage names. The receiver and sender installations
are separate. The sender build patches a local copy of rclpy_zc and compiles a
CUDA library for Thor (sm_110). Existing build IDs are immutable. The
original tag 01 had a 64 MiB limit. Use a fresh fast build for the extended
workload and its verification.

```bash
(
  set -e
  source experiments/g5/environment.sh
  python3 -B -m experiments.g5.gpu_fanout.native.fastpath.build 02
  source install/hermos/g5/gpu-comparison-core/local_setup.bash
  source install/hermos/g5/gpu-comparison/local_setup.bash
  python3 -B -m experiments.g5.gpu_fanout.test.native.check 05 --fast-id 02
)
run=experiments/g5/gpu_fanout/run.sh
out="$PWD/log/hermos/g5"
export PYTHONFAULTHANDLER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
bash "$run" "$out/gpu-native-fast-check-repeat" --check 05 --fast-id 02 \
  --cpp-prefix "$PWD/install/hermos/g5/gpu-native-probe/01"
```

In `--native` mode, `--arms` selects a follow-up subset and reverses it
on even repeats. Omitting the option retains the original six-arm ordering.
`--serial-close` acts only after all peer reports have been saved.
W and D use the C11 receiver, the same additional CPU publisher library,
the stock GPU publisher and identical validation. W submits the native GPU
descriptor transaction to the worker. D executes it on the caller. Only
the fused, Python-free GpuTensor transaction can use D. The worker still
constructs and destroys endpoints and owns multi-call loans. Both arm
counters must account for every publication including warm-up.

`--packed-sum` selects the same exact uint8 sum kernel in all readers.
`--packed-fill` combines payload and ID writes for all publishers.
`--blocking` selects a blocking CUDA completion event in both transports.
All three are optional. Each transfer still includes output preparation,
the full GPU read and host observation of completion. Both scalar checks
remain outside that boundary. An optimized consumer changes the workload
for both transports. Compare ratios only within a single workload.

```bash
trial=(--native --build-id 05 --serial-close --dds-shm --reuse-staging)
fast=(--fast-id 02 --packed-sum)
stage="$out/gpu-native-fast-repeat"
bash "$run" "$stage" "${trial[@]}" "${fast[@]}" --arms A B C11 W D \
  --size 4194304 --subscribers 1 8 --rates 30 --warmup 32 --samples 144 --repeats 4
python3 -B -m experiments.g5.gpu_fanout.native.audit "$stage"
python3 -B -m experiments.g5.gpu_fanout.native.study "$stage"
```

The ROS-only shutdown control needs no device or preloaded hook. The
concurrent reproducer can fail with SIGSEGV on this middleware build. Run
it explicitly on isolated test peers only. Omitting `--serial` selects
concurrent teardown. Omitting `--pin` preserves the original affinity.

```bash
(
  source experiments/g5/environment.sh
  python3 -B -m experiments.g5.gpu_fanout.diagnostics.ros_close \
    "$PWD/log/hermos/g5/gpu-native-ros-close-serial-repeat" --pin --gdb --rounds 200 --serial
)
```

### GPU submission and completion traces

Use the same checked receiver and packed CUDA build as above. On Thor this
requires Nsight Systems at `/usr/local/cuda-13.2/bin/nsys`. The profiler
runs inside the existing diagnostic namespaces after the bootstrap drops
privileges. Its coordinator registers the peers as one Group and uses the
same discovery, drain and save steps as the normal run. The profiler and
coordinator can change timings. Only the regular uninstrumented stage
contributes to paired speedups. Run each device stage in its own idle window,
using a fresh absolute output path and the matching verified device bundle.

The prepared 2026-12-27 workspace keeps the previous default bundle for
its original CPU manifest. For this installation, select the matching
bundle in the experiment shell before the commands below. Fresh builds
with a verified default bundle can skip this export. The earlier
`device-p0-4122994-01` predates the runner's `cuda.shm.*` comparison and
its source check now rejects it.

`device-p0-cuda-shm-01` is kept only as a record. It predates the runner's
fix for unreadable shared-memory directories, so the source check rejects it
even at `a517005`. The installed `cpu-manifest.json` records the Git HEAD, and
each bundle pins that manifest. Any later commit therefore invalidates both,
even with identical sources. After the last commit before a measurement,
rebuild and reinstall `hermos_runtime`, then build a bundle under a new name.
Replace `<new-bundle>` below with that name once `verify_bundle()` accepts it.

```bash
export RCLPY_HERMOS_DEVICE_BUNDLE="$PWD/build/hermos/<new-bundle>"
```

```bash
run=experiments/g5/gpu_fanout/run.sh
out="$PWD/log/hermos/g5"
export PYTHONFAULTHANDLER=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
work=(--native --build-id 05 --serial-close --dds-shm --reuse-staging
      --fast-id 02 --packed-sum --packed-fill)
large=(--size 268435456 --rates 2 --warmup 8 --samples 64 --repeats 2)
pair=(--arms A C11 --subscribers 8)
ref="$out/gpu-native-ref-repeat"
trace="$out/gpu-native-trace-repeat"
bash "$run" "$ref" "${work[@]}" "${large[@]}" "${pair[@]}"
python3 -B -m experiments.g5.gpu_fanout.native.study "$ref"
bash "$run" "$trace" "${work[@]}" "${large[@]}" "${pair[@]}" --nsys-trace
python3 -B -m experiments.g5.gpu_fanout.diagnostics.timeline "$trace" > "$trace/timeline.csv"
bash "$run" "$out/gpu-native-count-repeat" "${work[@]}" "${large[@]}" \
  --arms C11 --subscribers 1 2 4 --nsys-trace
bash "$run" "$out/gpu-native-clock-repeat" "${work[@]}" "${large[@]}" \
  --arms C11 --subscribers 4 8 --nsys-trace --trace-clocks
```

`--nsys-trace` requires both packed kernels and excludes capacity,
receiver cost, readiness and resource instrumentation. Each case keeps
`trace.nsys-rep`, `trace.sqlite`, the profiler command and log, peer reports,
and supervisor teardown evidence. Replay checks the registered PIDs, the
CUDA copy inventory including warm-up, stream order, and launch correlations
within each process. NVTX identifies the local receipt ordinal. The existing
post-completion checks supply its payload ID without an extra synchronization.

`diagnostics.timeline` audits the stage and writes one row per reader on
each complete measured ID. Sort by `case, sequence, rank` for host completion
order. The `host_*` durations use peer monotonic timestamps. CUDA and NVTX
offsets refer to the start of the publisher range in the trace. Never
subtract timestamps from the two clocks. `launch_to_start_ns` is signed
because the GPU can start before the launch call returns. `reduce_ns`
includes any interruptions between kernel start and end.
`started_before_first_end` counts first-stage reductions that started before
the earliest such reduction ended. It does not measure simultaneous execution.

`--trace-clocks` adds read-only GPC and memory-controller devfreq sampling
in the coordinator. After each pair of reads the observer waits 2 ms.
Only samples entirely between fill preparation and the first host completion
contribute to the window count and extrema. Separately, `pre_fill_gpc_hz`
is the last reading completed by fill start. Its age in
`pre_fill_sample_age_ns` is measured from the beginning of that read.
Check this age before interpreting a prior sample. Missing fields are empty.
An observed frequency does not establish the operating point throughout a kernel.
See the [matched results](native/fastpath/EVIDENCE.md#gpu-submission-and-completion).

For the uninstrumented 30 Hz controls keep `work` above and run the two
sizes separately. The 4K case is 24,883,200 contiguous uint8 elements.

```bash
video=(--rates 30 --subscribers 1 8 --arms A C11 --warmup 48 --samples 300 --repeats 2)
bash "$run" "$out/gpu-native-4m-repeat" "${work[@]}" "${video[@]}" --size 4194304
bash "$run" "$out/gpu-native-4k-repeat" "${work[@]}" "${video[@]}" --size 24883200
```

To reproduce the corresponding diagnostics, use `--subscribers 8` in
`video` and append `--nsys-trace` with fresh stage paths. Within each
`case, sequence` group, sort rows by `reduce_start_ns`. For consecutive
rows i and j, the inter-reader gap is `reduce_start_ns[j] - finish_end_ns[i]`.
Compare `launch_return_ns[j]` and `fill_end_ns[j]` with `finish_end_ns[i]`
to check which calls and producer kernels had already finished.

### Sustained delivery and size extension

For `--capacity`, a failed pre-publication borrow with the exact
`GPU pool full` status records the ID and timer tick. The publisher retries
that ID on a later tick. Any such tick disqualifies the rate, even if the
eventual ID count is complete. Other errors propagate. A sustained run needs
ordered delivery of every ID, including warm-up, actual send rate within 1%
of nominal, and at least 99% of offered IDs/s completed by all subscribers.
The denominator charges the longer of the scheduled duration and the wall
time through last return or last reader completion. All repeats must pass.
Capacity stages never produce latency speedups. The runner still exits 2 for
measured receipt loss and 1 for protocol failure. Inspect `sustained` even
after a clean exit.

For the separate size extension, 128, 256 and 512 MiB use 4, 2 and 1 pool
blocks respectively, keeping the total at 512 MiB. With `--dds-shm`, A
uses a 1,536 MiB Fast DDS segment and 32,768 port slots for these sizes.
Do not combine the results with the original eight-block matrix.

```bash
stage="$out/gpu-native-capacity-repeat"
bash "$run" "$stage" "${trial[@]}" "${fast[@]}" --packed-fill --capacity \
  --arms A C11 --size 4194304 --subscribers 1 8 --rates 30 60 75 80 \
  --warmup 32 --samples 180 --repeats 2
python3 -B -m experiments.g5.gpu_fanout.native.study "$stage"
```

For a completed, lossless fixed-pool stage, replay
`python3 -B -m experiments.g5.gpu_fanout.native.stability "$stage"`.
This check requires ordered warm-up and measurement windows, a fully
populated cache by the end of warm-up, constant mapping bytes, a fresh
event on every hit and zero unsettled owners at save. It reports descriptor,
thread and RSS changes per reader. PSS requires a separate
`--resource-diagnostics` run. Host memory includes the retained observation
records, so process-memory deltas cannot by themselves establish a leak.

### Pool and cache size control

The optional receiver build 06 changes only the slot count in the private
copy of the mapping cache. Its 32 slots have the original total 512 MiB
limit. The publisher's 100 ms reuse grace and eight concurrent read
admissions are unchanged. The default remains at most eight pool blocks.
Use `--pool-blocks` explicitly for 8, 16 or 32 blocks. The runner checks
the aggregate byte limit and rejects a cache too small for the chosen pool.
For example, 32 blocks of 4 MiB reserve 128 MiB in the publisher. The
corresponding reader mappings share this allocation.

The experimental `--history-depth 8` control applies to **both** A and
HERM0S publishers and subscribers. It leaves BEST_EFFORT, the GPU pool
and per-process admission limits unchanged. Depth 4 is the default.
Keep different depths in separate stages. The pairing key includes
the depth so different QoS settings cannot yield a matched ratio.

Use fresh output names and follow the same idle-window checks for each
device command. The build and host checks require the existing G5
production prefixes and fast build described above.

```bash
(
  set -e
  source experiments/g5/environment.sh
  source install/hermos/g5/gpu-comparison-core/local_setup.bash
  export CMAKE_BUILD_PARALLEL_LEVEL=2
  python3 -B -m experiments.g5.gpu_fanout.native.mapping.expand 06
  bash experiments/g5/gpu_fanout/test/native/build_gate.sh 06
  source install/hermos/g5/gpu-comparison/local_setup.bash
  python3 -B -m experiments.g5.gpu_fanout.test.native.check 06 --fast-id 02
)
bash "$run" "$out/gpu-native-expanded-check-repeat" --check 06 --fast-id 02 \
  --cpp-prefix "$PWD/install/hermos/g5/gpu-native-probe/01"
```

```bash
wide=(--native --build-id 06 --pool-blocks 32 --serial-close --dds-shm --reuse-staging)
stage="$out/gpu-native-expanded-capacity-repeat"
bash "$run" "$stage" "${wide[@]}" "${fast[@]}" --packed-fill --capacity \
  --arms A C11 --size 4194304 --subscribers 1 8 --rates 90 120 180 240 300 320 \
  --warmup 64 --samples 240 --repeats 1
python3 -B -m experiments.g5.gpu_fanout.native.study "$stage"
```

To repeat the longer matched runs, use the same `wide` and `fast`
arrays. For the second stage choose another fresh path and add
`--blocking`. Change only the event wait option. The resource stage
uses a single C11 arm and intentionally emits no ratios.

```bash
stage="$out/gpu-native-long-latency-repeat"
bash "$run" "$stage" "${wide[@]}" "${fast[@]}" --packed-fill \
  --arms A C11 --size 4194304 --subscribers 1 8 --rates 30 \
  --warmup 64 --samples 1200 --repeats 2
python3 -B -m experiments.g5.gpu_fanout.native.study "$stage"

stage="$out/gpu-native-long-cache-repeat"
bash "$run" "$stage" "${wide[@]}" "${fast[@]}" --packed-fill \
  --arms C11 --size 4194304 --subscribers 8 --rates 30 \
  --warmup 96 --samples 18000 --repeats 1 --resource-diagnostics
python3 -B -m experiments.g5.gpu_fanout.native.stability "$stage"
```

### Single-stream GPU cost control

[workload.cu](diagnostics/workload.cu) times the reference fill and full
sum without any transfer, using one preallocated device array. Mode 0
uses [the same kernels](native/fastpath/sum.cu) as the paired transport
study. Mode 1 groups four vectors per iteration. Mode 2 writes the bytes
with a stream-ordered CUDA memset and a header kernel then runs the
reference reduction. All modes validate both the header and the exact
64-bit result after every timed completion.

Use the idle-window checks above and the same verified device bundle.
Choose unused paths. The executable writes CSV to `device-tests.log`.

```bash
base=build/hermos/g5/gpu-native-workload/repeat
stage="$PWD/log/hermos/g5/gpu-native-workload-repeat"
src=experiments/g5/gpu_fanout/diagnostics/workload.cu
ref=experiments/g5/gpu_fanout/native/fastpath/sum.cu
(
  set -e
  test ! -e "$base"
  mkdir -p "$base"
  sha256sum "$src" "$ref" > "$base/inputs.sha256"
  /usr/local/cuda-13.2/bin/nvcc -arch=sm_110 -std=c++17 -O3 \
    -Xcompiler=-Wall,-Wextra,-Werror "$src" -o "$base/workload"
  sha256sum "$base/workload" > "$base/binary.sha256"
  sha256sum -c "$base/inputs.sha256" "$base/binary.sha256"
  python3 phase4_gpu_core_probe/repair/session/run_device.py "$stage" "$PWD/$base/workload"
  sha256sum -c "$base/inputs.sha256" "$base/binary.sha256"
  cp "$base/inputs.sha256" "$base/binary.sha256" "$stage"
)
```

Within each size and rate, use iterations 12–71, giving 20 samples per
mode in forward and reverse order. Zero Hz means consecutive iterations
including post-completion validation and frequency reads. CUDA event
times cover a single stream, and host times end at event synchronization.
Clock samples follow completion. They cannot establish the clock during
a specific kernel. These diagnostics are excluded from speedup estimates.
