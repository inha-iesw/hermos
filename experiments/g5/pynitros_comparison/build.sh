#!/usr/bin/env bash
# Scenario-owned Release copies; previous G5 installs are not overwritten.
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
comparison_root="$PWD"
export HERMOS_COMPARISON_VARIANT="${HERMOS_COMPARISON_VARIANT:-strict}"
case "$HERMOS_COMPARISON_VARIANT" in
  strict) comparison_name=pynitros-comparison ;;
  import-cache) comparison_name=pynitros-cache ;;
  publisher-batch) comparison_name=pynitros-publisher-batch ;;
  registry) comparison_name=pynitros-registry ;;
  *) echo "Unknown HERMOS_COMPARISON_VARIANT: $HERMOS_COMPARISON_VARIANT" >&2; exit 2 ;;
esac
comparison_build="$PWD/build/hermos/g5/$comparison_name-01"
comparison_install="$PWD/install/hermos/g5/$comparison_name-01"
comparison_logs="$PWD/log/hermos/g5/$comparison_name-build-01"
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD
export PYTHONDONTWRITEBYTECODE=1 CMAKE_BUILD_PARALLEL_LEVEL=2
mkdir -p "$comparison_logs"
source /opt/ros/humble/setup.bash
python3 -m experiments.g5.pynitros_comparison.provenance --prepare-build
colcon --log-base "$comparison_logs/cpu" build --executor sequential \
  --base-paths hermos rclpy_zc rclpy_zc_msgs rclpy_hermos_codegen hermos_runtime \
    experiments/g5/messages experiments/g5/adapters \
  --packages-up-to g5_benchmark_adapters hermos_runtime \
  --build-base "$comparison_build/cpu" --install-base "$comparison_install/cpu" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DAMENT_CMAKE_SYMLINK_INSTALL=OFF -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DPython3_EXECUTABLE=/usr/bin/python3
(
  cd hermos/hermos_heaphook
  cargo build --locked --offline --release --no-default-features \
    --target-dir "$comparison_build/heaphook"
)
cp "$comparison_build/heaphook/release/libhermos_heaphook.so" \
  "$comparison_install/cpu/hermoslib/lib/libhermos_heaphook.so"
source "$comparison_install/cpu/local_setup.bash"
colcon --log-base "$comparison_logs/core" build --executor sequential \
  --base-paths "$comparison_build/core-source/ros2_cuda_ipc/ros2_cuda_ipc_msgs" \
    "$comparison_build/core-source/ros2_cuda_ipc/ros2_cuda_ipc_core" rclpy_hermos_gpu_msgs \
  --packages-select ros2_cuda_ipc_msgs ros2_cuda_ipc_core rclpy_hermos_gpu_msgs \
  --build-base "$comparison_build/core" --install-base "$comparison_install/core" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DAMENT_CMAKE_SYMLINK_INSTALL=OFF -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DPython3_EXECUTABLE=/usr/bin/python3 -DCUDAToolkit_ROOT=/usr/local/cuda-13.2
source "$comparison_install/core/local_setup.bash"
colcon --log-base "$comparison_logs/gpu" build --executor sequential \
  --base-paths rclpy_hermos_gpu --packages-select rclpy_hermos_gpu \
  --build-base "$comparison_build/gpu" --install-base "$comparison_install/gpu" \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    -DAMENT_CMAKE_SYMLINK_INSTALL=OFF -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
    -DPython3_EXECUTABLE=/usr/bin/python3 -DCUDAToolkit_ROOT=/usr/local/cuda-13.2
make -C "$comparison_build/kmod-source" -j2 HERMOS_MODULE_NAME=hermos_rclpy \
  CC=gcc-12 HOSTCC=gcc-12 \
  MODPOST="$comparison_root/build/hermos/device-arm64/host-tools/modpost"
python3 -m experiments.g5.pynitros_comparison.provenance --finish-build
