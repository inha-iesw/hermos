# Registered RGB input on Thor

This opt-in G5 experiment compares a **ready CUDA RGB8 frame** across three
separate-process Python paths. The default is one publisher and two readers,
3840 × 2160 at 30 Hz, BEST_EFFORT depth 4, 64 warm-up frames and 1,000 recorded
frames. The three repeats rotate the order of the paths.

| Path | What runs |
| --- | --- |
| `vanilla` | Stock rclpy Image, preallocated host payload, Fast DDS shared memory and preallocated reader GPU destination |
| `strict` | Installed HERM0S GpuTensor with one loan, Torch view and device copy per frame |
| `bound` | The same loan and publication rules with a registered source, bounded IPC import cache and reduced descriptor traversal |
| `direct` (optional) | The producer writes its frame into the loan. Requires control over the producer's output storage |

## Reproduce on the Thor workspace

Use ROS Humble, Python 3.10, CUDA 13.2, Torch with CUDA and the Thor SM 110
toolchain. The scripts use the existing WP3 `ecosystem-wp3-after-02` install
and `bundle-01`, the patched baseline CUDA core in
`build/hermos/ecosystem-e4-gpu-01/core-source`, and the host test bindings in
`install/hermos/verify`. Run from the workspace root with fresh labels.

```bash
scenario=experiments/g5/gpu_fanout/registered_input
bash "$scenario/build.sh" thor-01
bash "$scenario/run.sh" thor-01 measured-01
```

The build copies the core and GPU package under
`build/hermos/g5/registered_input/<build>`. It applies the existing G5
[import cache](../../pynitros_comparison/import_cache/import-cache.patch),
[descriptor changes](descriptor.patch) and [registered copy](registered-rgb.patch)
in the private copies and runs host checks there. The launch uses
[the project device runner](../../../../phase4_gpu_core_probe/repair/session/run_device.py)
with the verified module, fresh input manifest and a private epoch per trial.
Leave an existing device session untouched. No system-wide socket or clock
changes are needed. Each invocation needs its own output label.

`log/hermos/g5/registered_input/<run>` holds peer records, teardown evidence,
`per_run.csv`, `scorecard.csv` and `before_after.csv`. Optional controls include
`--resolution vga`, `--resolution hd`, `--hz 60` and `--subscribers 8`.
A short smoke test can use `--samples 24 --warmup 12 --reps 1`.

## Opt-in CPU placement

On the 14-core Thor, the following comparison assigns the publisher to CPU 2
and the two readers to CPUs 6 and 10. Give each invocation a fresh run label.

```bash
scenario=experiments/g5/gpu_fanout/registered_input
bash "$scenario/run.sh" thor-01 free-01
bash "$scenario/run.sh" thor-01 single-01 --peer-cpus 2 6 10
```

The option takes one distinct CPU per process, publisher first. Every CPU
must belong to the inherited affinity mask. All three paths apply the same
assignment before ROS and CUDA initialization. The recorded thread masks
must match the requested CPUs at the beginning and end of measurement.
These snapshots cannot rule out temporary migrations between checks.
Each CPU still runs other work scheduled by Linux. The option only affects
the trial peers and leaves the host's scheduling and power policies intact.
Omit the option to keep the normal inherited masks. Review the two scorecards
separately and compare results only at matched rates and reader counts.

## Native descriptor reader and shutdown experiment

The optional reader uses the same WP3 CPU extension and the compiler flags
in its original build directory. Build and run with matching options.

```bash
scenario=experiments/g5/gpu_fanout/registered_input
bash "$scenario/build.sh" thor-03 --native-reader
bash "$scenario/run.sh" thor-03 native-reader-01 --native-reader --peer-cpus 2 6 10
bash "$scenario/run.sh" thor-03 native-reader-eight-01 --native-reader --serial-destroy \
    --subscribers 8 --peer-cpus 2 6 10 3 7 11 4 8 12
```

Only the `bound` and optional `direct` subscribers load the [C++ reader](native_reader/read.cpp).
It copies the GpuTensor fields through the original immutable CPU lease in
one call. Every warm-up descriptor must match the Python traversal, including
the event handle and generation. The existing stream checks, GPU map, owner
and single-export rule still apply. Omit `--native-reader` at run time to
use the Python reader. Keep the two scorecards separate.

Two eight-reader trials stopped during final teardown with SIGSEGV, once
on Vanilla and once on stock HERM0S. Neither contributes to speedups.
The independent `--serial-destroy` option wraps final ROS node destruction
on **all paths** in an exclusive lock on the trial's own config file.
The runner checks each `close-*.json` interval for overlap and verifies
that all close requests came after the final measurement. Lock waits add
shutdown time outside the timing window. A successful run does not establish
the cause of the earlier crashes.

For a separate readiness measurement add `--sync-ready` to a fresh run.
Immediately after upload submission or Tensor export each reader waits
on its own CUDA stream. `stream_ready` spans producer readiness through
that wait, including the device copy or publisher event. `all_ready`
uses the last such return for each sequence number. Both paths still
run the same full GPU check and read back its status before marking
completion. This extra wait changes the schedule, so compare these runs
only with other runs using the same option.

## Producing a frame inside the loan

```bash
scenario=experiments/g5/gpu_fanout/registered_input
bash "$scenario/run.sh" thor-03 producer-sync-01 --native-reader --peer-cpus 2 6 10 \
    --compare-producer --sync-ready --reps 4 --samples 300
```

`--compare-producer` adds a fourth path. Each repetition rotates the first
path. Use four repeats for balanced order. In `direct` the publisher borrows
a fresh Tensor and generates the frame in that storage. It releases all
writable views before publication. This avoids the source-to-loan copy for
producers that choose their output buffer. An already allocated input still
needs the `bound` or stock path.

In this comparison all four paths record `frame_begin` before generation.
`generate` includes the loan and writable export on `direct`. `frame_send`,
`frame_done` and `frame_all_done` include generation and end at publication,
GPU completion and the last reader's completion. Compare those metrics to
account for work that `direct` does before the normal ready-frame boundary.
Both frame generation and ready-frame rates must be within 2% of the request.

## Measurement boundary

The publisher fills new data on every frame and synchronizes the producer
stream before starting its timer. The sequence occupies the first eight
bytes. Both subscribers verify the remaining bytes on the GPU and synchronously
read a 16-byte status. The source and reader clocks share the same time namespace.

- `send` spans the ready frame through return from publish. It includes the
  host copy on Vanilla and the submission of a device copy on HERM0S.
- `publish` measures just the call. `callback` ends at entry to the Python
  callback. Neither measures GPU completion.
- `ready_submission` ends when the host returns from the reader's upload
  request or `as_tensor()`. The subsequent `check` interval includes GPU
  verification, synchronization and any pending work on that stream.
- `e2e` ends after the full GPU check and status read. Its statistic is the
  median of per-reader percentiles. `all_done` takes the last reader for each
  frame ID before computing percentiles.
- `cpu_per_send_us` sums process CPU time over the measurement interval and
  divides by recorded sends. `end_pss_mib` sums end-of-run process PSS.
  `bind_us` records the one-time input registration outside steady state.

Any missing ID including warm-up, duplicate, checksum error or sender drift
above 2% prevents acceptance. Hardware and protocol failures stop the run.
The scorecard uses the median of matched Vanilla / HERM0S ratios. An
`all_50x` mark requires every repeat to reach 50 with at least three valid
repeats. Inspect the raw minima and maxima alongside any median.

`before_after.csv` pairs stock HERM0S with each candidate by repetition.
Each row reports the arithmetic mean of run statistics, the sample standard
deviation of paired changes and the number of increases. The one-sided exact
sign test excludes ties. It tests for increases without adjusting for multiple
comparisons. A large p-value cannot establish equivalent performance.

## Ownership limits

The two underscored publisher methods are private to the experiment. The
input is a contiguous, offset-zero CUDA uint8 tensor on the configured
device, shape H × W × 3. Its allocation stays live and has fixed layout for
the epoch. Never resize or rebind the source. Refill it on the same stream.
A DLPack view retains its storage. Each send copies into a fresh runtime loan
on that stream. The peer drains the stream before dropping the binding.
The cache is scoped to one isolated publisher epoch with fixed pools.
Publisher replacement, arbitrary foreign streams and changes to block reuse
are outside this test. The normal packages and default APIs are unchanged.
