#!/usr/bin/env bash
# Source from the workspace root before this scenario's runner or device session.
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD
unset CYCLONEDDS_URI FASTRTPS_DEFAULT_PROFILES_FILE FASTDDS_DEFAULT_PROFILES_FILE
unset RMW_FASTRTPS_USE_QOS_FROM_XML RMW_FASTRTPS_PUBLICATION_MODE
export SKIP_DEFAULT_XML=1 PYTHONDONTWRITEBYTECODE=1
export HERMOS_COMPARISON_VARIANT="${HERMOS_COMPARISON_VARIANT:-strict}"
case "$HERMOS_COMPARISON_VARIANT" in
  strict)
    comparison_name=pynitros-comparison
    unset ROS2_CUDA_IPC_IMPORT_CACHE
    ;;
  import-cache)
    comparison_name=pynitros-cache
    export ROS2_CUDA_IPC_IMPORT_CACHE=64
    ;;
  publisher-batch)
    comparison_name=pynitros-publisher-batch
    export ROS2_CUDA_IPC_IMPORT_CACHE=64
    ;;
  registry)
    comparison_name=pynitros-registry
    export ROS2_CUDA_IPC_IMPORT_CACHE=64
    ;;
  *) echo "Unknown HERMOS_COMPARISON_VARIANT: $HERMOS_COMPARISON_VARIANT" >&2; return 2 ;;
esac
source /opt/ros/humble/setup.bash
comparison_prefix="$PWD/install/hermos/g5/$comparison_name-01"
source "$comparison_prefix/cpu/local_setup.bash"
source "$comparison_prefix/core/local_setup.bash"
source "$comparison_prefix/gpu/local_setup.bash"
if test -f "$comparison_prefix/upstream/local_setup.bash"; then
  source "$comparison_prefix/upstream/local_setup.bash"
fi
export PYTHONPATH="$PWD:$comparison_prefix/python:${PYTHONPATH:-}"
export RCLPY_HERMOS_DEVICE_BUNDLE="$PWD/build/hermos/g5/$comparison_name-01/bundle"
