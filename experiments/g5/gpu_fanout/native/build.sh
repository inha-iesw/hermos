#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../../.."
source experiments/g5/environment.sh
source install/hermos/g5/gpu-comparison-core/local_setup.bash
export CMAKE_BUILD_PARALLEL_LEVEL=2
exec python3 -m experiments.g5.gpu_fanout.native.build "$@"
