# Export CPU messages and GPU images to DDS

The CPU exporter serializes selected native ROS messages. The [GPU image
exporter](#export-a-gpu-image) reads a selected GPU tensor and publishes its
pixels as a DDS `sensor_msgs/msg/Image`. Standard ROS tools can subscribe to
the output. For topic identities and counters, see [observation](observation.md).

## Build and select CPU types

Use the same verified installation, ROS message definitions and C++ ABI as the
native publishers. Each input topic must retain one fixed CPU message type for
its lifetime. The native protocol does not enforce publisher/subscriber schema
or ABI equality; the generated allowlist limits exporter configuration, not the
types or ABI of publishers that can join a native topic. Mixing incompatible
publishers is outside this contract.

After building and sourcing the CPU runtime, add an exporter to your own
`ament_cmake` package:

```cmake
find_package(hermos_runtime REQUIRED)
hermos_add_dds_exporter(hermos_dds_export
  TYPES sensor_msgs/msg/Image std_msgs/msg/String)
```

Declare `<depend>hermos_runtime</depend>` and a `<depend>` for each selected
message package in `package.xml`. The installed helper owns source generation,
message dependency lookup and executable installation. The exporter uses the
calling package's identity and does not generate or replace `hermos_bridge_plugins`.

The included `hermos_cpu_export_examples` package uses this function. Build it
against the updated runtime installation:

```bash
colcon build --base-paths hermos_launch/test/scenarios/cpu_export \
  --build-base build/hermos/export --install-base install/hermos/export
source install/hermos/export/local_setup.bash
```

The helper installs `hermos_dds_export` as the standalone CPU bootstrap under
`lib/hermos_cpu_export_examples`, and `hermos_dds_export_peer` only under
`libexec/hermos_cpu_export_examples` for direct registered execution.
Only the selected message types are accepted. Known CUDA descriptor packages
(`rclpy_hermos_gpu_msgs`, `ros2_cuda_ipc_msgs`) are rejected: recording IPC
handles is not recording a GPU tensor. Custom types must also represent CPU
data, not live GPU resources. Use the GPU peer below for image materialization.

`scripts/verify` builds an Image/String exporter and its host acceptance tests.
Device cases remain opt-in and require the matching module and namespace
bootstrap; passing host checks does not execute them.

## Standalone or registered execution

Registered CPU/exporter groups require the
[administrator-installed namespace helper and sudo rule](../../hermos_runtime/README.md#administrator-installation).
Standalone CPU export does not require that helper. Shared-memory participants
must follow the [local trust contract](../../hermos_runtime/README.md#supported-peer-group).

For standalone CPU publishers in the same IPC namespace and ROS domain, start
the wrapper without `LD_PRELOAD`; it validates the installation and prepares
the payload runtime before executing the native entry:

```bash
ros2 run hermos_cpu_export_examples hermos_dds_export \
  --input-topic /camera/image --output-topic /debug/image \
  --type sensor_msgs/msg/Image --queue-depth 4 --max-rate 30 \
  --reliability best_effort --durability volatile
```

The input and output names must be distinct, fully qualified ROS topics. ROS
name/namespace/remapping arguments are supported; remapping both topics to the
same name is rejected. Unknown options and unsupported QoS values fail before
creating endpoints. Input QoS is KEEP_LAST with the selected depth,
BEST_EFFORT and VOLATILE. Output uses KEEP_LAST with the same depth; reliability
is `best_effort` or `reliable`, durability is `volatile` or `transient_local`.
The defaults are depth 4, maximum rate 30 Hz, BEST_EFFORT and VOLATILE. A positive
finite rate and positive uint32 depth are required.

Inside an existing registered group, use the native entry directly:

```python
HermosPeer(
    peer_id='image_export', role='cpu', package='hermos_cpu_export_examples',
    executable='hermos_dds_export_peer', registered=True,
    arguments=[
        '--input-topic', '/camera/image', '--output-topic', '/debug/image',
        '--type', 'sensor_msgs/msg/Image', '--queue-depth', '4', '--max-rate', '30',
    ],
)
```

The group supplies the payload preload. The exporter creates endpoints, registers
an empty resource inventory, waits for ACK, and then dispatches callbacks. Keep
`HERMOS_BRIDGE_MODE=off` and `HERMOS_NO_DISCOVERY_AGENT=1`; no automatic bridge
daemon is enabled. A failed exporter follows the group's normal failure policy.
Like ordinary ROS 2 tool subscriptions (`ros2 topic hz` or rosbag recording),
the export subscription is counted and shown in the default native topic view.
It uses `HermosOnly`, so it does not request an automatic bridge or mark the input
as a same-name DDS bridge. An export subscription is not evidence that a business
consumer is ready. The standalone bootstrap and group configure the environment
before exec; the native entry's checks are diagnostics, not protection against
side effects from manually preloading an unprepared process.

## Queue, ownership and shutdown

Serialization finishes while the native owner is held. `GenericSubscription`
then releases that owner before the export callback queues the serialized bytes.
DDS publishing and the export queue therefore retain no native payload alias.
The queue contains at most `queue-depth` serialized messages and drops its
oldest item when full. Native unread history and DDS writer history each have
their own KEEP_LAST bound of the same depth. These are count bounds, not byte
or physical-memory bounds.

A steady-clock timer alone controls the nominal output rate, publishing at most
one queued message per callback and advancing past missed periods. Scheduling
jitter can make adjacent publication intervals shorter or longer than the
nominal period; this is not a strict minimum-spacing guarantee. If publication
crosses the next deadline, the following callback can run without an extra idle
period. Serialization and publication share one executor thread. A slow DDS publish can delay dispatch; native unread
history may then drop data independently of the serialized queue. Reliable DDS
publication inherits the RMW's blocking behavior and is not a hard real-time
shutdown guarantee. No received native loan is held across DDS publish.

INT/TERM stops dispatch, removes the callback group/subscription and discards
pending serialized messages. The `HERMOS_EXPORT` JSON line with `event=stopped`
reports successful serializations (`received`), completed DDS publish calls
(`published`), oldest-item queue drops (`dropped_queue`) and pending items or
in-flight publish attempts discarded during shutdown (`discarded_shutdown`). These are not end-to-end receipts, native
history loss, or CUDA completion counters.

The `ready` event records the selected output `reliability` and `durability`, as
well as queue depth and rate. DDS readers must request compatible QoS.

Omitting the peer is the payload-export off state. Keeping a subscriber alive
while suppressing DDS publication would still consume CPU, native history and
memory and is not provided as a zero-cost switch.

## Export a GPU image

Add the following peer to the same `HermosPeerGroup` as the GPU producer,
before starting the group. Omit it to disable export. This example subscribes
to a tightly packed 640 × 480 RGB tensor on `/camera/frames`.

```python
from hermos_launch.description import HermosPeer

image_export = HermosPeer(
    peer_id='image_export', role='gpu', on_exit='keep',
    factory='rclpy_hermos_gpu.dds_export.image:create',
    pool=dict(blocks=0, block_bytes=1, max_reads=1, max_message_bytes=1048576),
    arguments=[
        '--input', '/camera/frames', '--output', '/debug/image',
        '--width', '640', '--height', '480', '--encoding', 'rgb8',
        '--frame-id', 'camera_optical_frame', '--rate-hz', '30', '--queue-depth', '1',
    ],
)
```

Use the producer's device and set `max_message_bytes` large enough for its
**entire GPU block**, even when the visible image occupies only part of it.
`blocks=0` selects a consumer-only peer. The GPU launcher registers
the peer before dispatch and owns shutdown. With `on_exit='keep'`, a clean
exporter exit leaves the camera and other consumers running. Omitting this
option retains whole-group shutdown. Exporter failure still stops the group
and follows its restart policy. Use the [GPU Fast DDS UDP
profile](../../rclpy_hermos_gpu/config/dds/fastdds_udp.xml) on both sides of
the group's namespace when using Fast DDS; see [receive buffer for Image
readers](#receive-buffer-for-image-readers).

The input must be dense, row-major `uint8` with the configured shape:
`[height, width]` for `mono8` or `[height, width, 3]` in RGB channel order for
`rgb8`. The exporter performs no channel reordering or normalization. A format
mismatch fails the peer and follows the group's failure policy. Each input's
descriptor is checked, so the peer fails on the first mismatched input whether
or not a DDS reader is matched. The Image
header uses the node's ROS clock at receipt and the configured frame ID.
`GpuTensor` carries no camera acquisition timestamp or optical frame ID.

The exporter reads on a bound CUDA stream and completes its device-to-host copy
before releasing the tensor. Only host Images enter the bounded queue. Each
timer callback publishes at most one Image. The nominal rate controls DDS output.

An input incurs a GPU read and host copy only when the output topic has a
matched DDS subscription and the queue holds fewer than `queue-depth` Images.
Any other input is returned inside its callback without a GPU read, so the
exporter holds no producer block while it skips. With no DDS reader the
exporter therefore performs no GPU read, host copy or Image construction. With
input faster than `rate-hz`, the number of copies stays within `queue-depth` of
the number of published Images.

A queued Image is kept until its timer callback, so later inputs are skipped
instead of replacing it. A published Image can be older than the newest input
by up to one output period per queued Image, and the last inputs of a stream
that stops are not exported if an Image was already waiting. When the last
reader leaves, queued Images are dropped instead of being held for the next
reader. The first input after a reader matches is exported; inputs that arrive
before the publisher observes the match are skipped.

Output uses KEEP_LAST, BEST_EFFORT and VOLATILE. History drops in the native
transport and losses after DDS publication are independent of these counters.
On shutdown, the peer logs host copies (`copied`), inputs skipped with no
matched reader (`skipped_unsubscribed`), inputs skipped behind a full queue
(`skipped_pending`), successful DDS publish calls (`published`), queued Images
dropped when the last reader left (`dropped_unsubscribed`), and pending Images
discarded at shutdown (`shutdown_discarded`).

### Receive buffer for Image readers

The GPU profile requests a 16 MiB UDP receive buffer on its transport. Without
it a Fast DDS reader keeps the 212992-byte socket default and loses Image
fragments when a burst outruns the reader. In device measurements with 640 × 480
to 1920 × 1080 RGB Images at 30 Hz and 5 Hz output, readers without the setting
lost 5 % to 63 % of the published Images and readers that loaded this profile
lost none. The buffer belongs to the reading process: RViz2, `ros2 bag record`
and `ros2 topic` receive it only when they load the profile themselves.

```bash
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export FASTRTPS_DEFAULT_PROFILES_FILE="$(ros2 pkg prefix rclpy_hermos_gpu)/share/rclpy_hermos_gpu/config/dds/fastdds_udp.xml"
rviz2    # or: ros2 bag record /debug/image
```

Linux caps the request at `net.core.rmem_max` and does not report the
reduction. Check the limit once on each reader host; raising it is an
administrator decision outside this package:

```bash
sysctl net.core.rmem_max    # must be at least 16777216
```

To confirm that a running reader no longer overflows, read the receive-buffer
error counter before and after a recording, and the per-socket `drops` column:

```bash
grep -A1 '^Udp:' /proc/net/snmp    # RcvbufErrors must not increase
cat /proc/net/udp                  # drops must stay 0 for the reader's ports
```

## Standard consumers

Do not preload the payload hook into CLI, recorder or replay processes. Use the
same ROS domain and compatible RMW settings. Across the private shared-memory
mount, apply the [CPU export Fast DDS UDP profile](../../hermos_launch/test/scenarios/cpu_export/config/fastdds_udp.xml)
on both sides.

```bash
ros2 topic echo /debug/image sensor_msgs/msg/Image --once --full-length \
  --qos-reliability best_effort --qos-durability volatile
ros2 topic hz /debug/image
ros2 bag record /debug/image -o image-export
ros2 bag play image-export --remap /debug/image:=/replay/image
```

`hz` measures DDS export reception, not native throughput. Establish recorder
readiness before sending finite test data and stop recording normally to finalize
the bag. The CPU Image payload, timestamps and encoding are preserved; export
does not reinterpret or validate application-specific image layouts.
In RViz2, add an **Image** display, select the exported DDS topic, choose
**Raw** transport and set reliability to **Best Effort**. The GPU export
example above uses `/debug/image`; record and replay this topic to retain the
materialized pixels and observation header.
