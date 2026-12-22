#include "churn.hpp"

namespace wp7
{
namespace
{
// volatile keeps every round's stores; otherwise only the last round has to
// reach memory. The value never equals the observer's all-ones sentinel.
__global__ void churn_kernel(volatile uint32_t * words, uint32_t count, uint64_t rounds)
{
  for (uint64_t round = 1; round <= rounds; ++round) {
    const uint32_t value = static_cast<uint32_t>(round & 0x7FFFFFFFu);
    for (uint32_t index = threadIdx.x; index < count; index += blockDim.x) {
      words[index] = value;
    }
  }
}
}  // namespace

cudaError_t churn(uint32_t * words, uint32_t count, uint64_t rounds)
{
  churn_kernel<<<1, 256>>>(words, count, rounds);
  return cudaGetLastError();
}
}  // namespace wp7
