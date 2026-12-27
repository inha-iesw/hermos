#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
g5_fanout_stage="${1:?usage: run.sh /absolute/new-stage [--local | --native --build-id ID | --check ID] [options]}"
shift
module=experiments.g5.gpu_fanout.run
case "${1:-}" in
  --local) module=experiments.g5.gpu_fanout.diagnostics.run; shift ;;
  --native) module=experiments.g5.gpu_fanout.native.run; shift ;;
  --check) module=experiments.g5.gpu_fanout.test.native.check; shift ;;
esac
export PYTHONDONTWRITEBYTECODE=1
if [[ "$module" == experiments.g5.gpu_fanout.diagnostics.run ]]; then
  export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
  test -z "${LD_PRELOAD:-}" || { echo 'local control must not use a preload' >&2; exit 1; }
else
  source experiments/g5/environment.sh
  source install/hermos/g5/gpu-comparison-core/local_setup.bash
  source install/hermos/g5/gpu-comparison/local_setup.bash
fi
if [[ "${1:-}" == --help ]]; then
  exec python3 -m "$module" --help
fi
active=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader,nounits)
if [[ -n "$active" || -e /sys/module/hermos_rclpy || -e /dev/hermos_rclpy ]]; then
  echo 'GPU or hermos_rclpy already in use, leaving it untouched' >&2
  exit 75
fi
if [[ "$module" == experiments.g5.gpu_fanout.test.native.check ]]; then
  set -- --device "$@"
else
  set -- --output "$g5_fanout_stage/results" "$@"
fi
exec python3 phase4_gpu_core_probe/repair/session/run_device.py "$g5_fanout_stage" \
  python3 -m "$module" "$@"
