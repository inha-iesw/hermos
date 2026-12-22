#!/usr/bin/env bash
# Build only in a new private stage. No device or module activity here.
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../../.."
scenario="$PWD/experiments/g5/gpu_fanout/registered_input"
label="${1:?usage: build.sh new-stage-name [--native-reader]}"
[[ "$label" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]
[[ $# == 1 || ( $# == 2 && "$2" == --native-reader ) ]]
stage="$PWD/build/hermos/g5/registered_input/$label"
log="$PWD/log/hermos/g5/registered_input/build-$label"
test ! -e "$stage" && test ! -e "$log" || exit 1
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH PYTHONPATH LD_LIBRARY_PATH LD_PRELOAD PYTHONOPTIMIZE
export CMAKE_BUILD_PARALLEL_LEVEL=3 PYTHONDONTWRITEBYTECODE=1
source /opt/ros/humble/setup.bash
source install/hermos/ecosystem-wp3-after-02/local_setup.bash
test -f install/hermos/verify/local_setup.bash
mkdir -p "$stage" "$log"
touch "$stage/COLCON_IGNORE"
cp -R build/hermos/ecosystem-e4-gpu-01/core-source/ros2_cuda_ipc_core "$stage/core"
cp -R rclpy_hermos_gpu "$stage/pkg"
patch --batch --fuzz=0 -p0 -d "$stage/core" < experiments/g5/pynitros_comparison/import_cache/import-cache.patch
for file in descriptor registered-rgb; do
    patch --batch --fuzz=0 -p1 -d "$stage/pkg" < "$scenario/$file.patch"
done
if [[ "$2" == --native-reader ]]; then
    patch --batch --fuzz=0 -p1 -d "$stage/pkg" < "$scenario/native_reader/lease.patch"
fi
args=(-DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE=/usr/bin/python3
      -DCUDAToolkit_ROOT=/usr/local/cuda-13.2 -DAMENT_CMAKE_SYMLINK_INSTALL=OFF)
colcon --log-base "$log/core" build --base-paths "$stage/core" --packages-select ros2_cuda_ipc_core \
    --build-base "$stage/build" --install-base "$stage/install" --cmake-args -DBUILD_TESTING=OFF "${args[@]}"
source "$stage/install/local_setup.bash"
colcon --log-base "$log/binding" build --base-paths "$stage/pkg" --packages-select rclpy_hermos_gpu \
    --build-base "$stage/build" --install-base "$stage/install" --cmake-args -DBUILD_TESTING=ON "${args[@]}"
/usr/local/cuda-13.2/bin/nvcc -O3 -arch=sm_110 --shared -Xcompiler -fPIC -cudart shared \
    "$scenario/validate.cu" -o "$stage/libvalidate.so"
if [[ "$2" == --native-reader ]]; then
    python3 -B "$scenario/native_reader/build.py" "$stage"
    source "$stage/install/local_setup.bash"
    # Test the reader against the same WP3 CPU extension it links to.
    python3 -B -m pytest -q -p no:cacheprovider "$scenario"/checks/native_reader/check_*.py
fi
# The async shutdown test needs the CPU binding built with BUILD_TESTING.
source install/hermos/verify/local_setup.bash
source "$stage/install/local_setup.bash"
python3 -B -c 'from rclpy_hermos_gpu import _native; assert hasattr(_native.Runtime, "_bind_rgb")'
ctest --test-dir "$stage/build/rclpy_hermos_gpu" --no-tests=error --output-on-failure \
    -R '^test_gpu_(descriptor|map_admission|api|launch|async_shutdown)$'
python3 -B -m pytest -q -p no:cacheprovider "$scenario"/checks/check_*.py
