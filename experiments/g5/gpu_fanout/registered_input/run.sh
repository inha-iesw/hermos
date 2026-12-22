#!/usr/bin/env bash
# Use the existing device gate and leave every trial in its own private epoch.
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../../.."
scenario="$PWD/experiments/g5/gpu_fanout/registered_input"
build="${1:?usage: run.sh build-name fresh-run-name [arguments]}"
label="${2:?missing fresh run name}"
shift 2
[[ "$build" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ && "$label" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]
stage="$PWD/build/hermos/g5/registered_input/$build"
out="$PWD/log/hermos/g5/registered_input/$label"
test -f "$stage/libvalidate.so"
test ! -e "$out"
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD
unset ROS_DOMAIN_ID RMW_IMPLEMENTATION ROS2_CUDA_IPC_IMPORT_CACHE ROS_LOCALHOST_ONLY CYCLONEDDS_URI
unset FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
unset RMW_FASTRTPS_USE_QOS_FROM_XML RMW_FASTRTPS_PUBLICATION_MODE PYTHONOPTIMIZE
export PYTHONDONTWRITEBYTECODE=1
source /opt/ros/humble/setup.bash
source install/hermos/ecosystem-wp3-after-02/local_setup.bash
export PYTHONPATH="$scenario:$PWD:${PYTHONPATH:-}"
export RCLPY_HERMOS_DEVICE_BUNDLE="$stage/bundle-$label"
for option in "$@"; do
    if [[ "$option" == --help || "$option" == -h ]]; then
        exec python3 -B "$scenario/bench.py" --help
    fi
done
python3 -B "$scenario/bench.py" bundle "$stage" "$@"
test -s "$RCLPY_HERMOS_DEVICE_BUNDLE/source-before.json"
status=0
python3 -B phase4_gpu_core_probe/repair/session/run_device.py "$out" \
    python3 -B -u "$scenario/bench.py" run "$stage" "$out/results" "$@" || status=$?
if [[ $status == 0 || $status == 2 && -f "$out/device-session.json" ]]; then
    python3 -B "$scenario/analysis.py" "$out"
fi
exit "$status"
