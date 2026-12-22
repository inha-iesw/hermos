#pragma once

#include <cuda_runtime_api.h>

#include <cstdint>

namespace wp7
{
// Starts one kernel on the default stream that rewrites words[0, count) with
// the round number, `rounds` times, and returns without waiting for it.
cudaError_t churn(uint32_t * words, uint32_t count, uint64_t rounds);
}  // namespace wp7
