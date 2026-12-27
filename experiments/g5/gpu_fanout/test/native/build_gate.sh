#!/usr/bin/env bash
# Keep CPU and GPU test-only symbols outside the measured Release prefix.
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../../../.."
id="${1:?usage: build_gate.sh BUILD_ID}"
source experiments/g5/environment.sh
source install/hermos/g5/gpu-comparison-core/local_setup.bash
python3 -c 'from experiments.g5.gpu_fanout.native.build import capture; import sys; capture(sys.argv[1])' "$id"
base="build/hermos/g5/gpu-native/$id"
prefix="install/hermos/g5/gpu-native-gate/$id"
if [[ -e "$base/gate" || -e "$prefix" ]]; then
  echo 'preserve existing test binding, use a fresh build ID' >&2
  exit 1
fi
export CMAKE_BUILD_PARALLEL_LEVEL=2
exec colcon --log-base "log/hermos/g5/gpu-native/$id/gate" build --executor sequential \
  --base-paths "$base/source/rclpy_zc" "$base/source/rclpy_hermos_gpu" \
  --packages-select rclpy_hermos rclpy_hermos_gpu \
  --build-base "$base/gate" --install-base "$prefix" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
    -Dros2_cuda_ipc_core_DIR="$PWD/install/hermos/g5/gpu-native/$id/ros2_cuda_ipc_core/share/ros2_cuda_ipc_core/cmake" \
    -DAMENT_CMAKE_SYMLINK_INSTALL=OFF -DPython3_EXECUTABLE=/usr/bin/python3 \
    -DCUDAToolkit_ROOT=/usr/local/cuda-13.2
