// Isolated benchmark only. Both transports run exactly this kernel on the bound stream.
#include <cuda_runtime.h>
#include <cstdint>

namespace {
struct Result { unsigned long long sequence; unsigned long long errors; };

__global__ void verify(const uint4 *vectors, size_t count, Result *result)
{
  const auto head = vectors[0];
  const auto seq = (static_cast<unsigned long long>(head.y) << 32) | head.x;
  if (threadIdx.x == 0 && blockIdx.x == 0) result->sequence = seq;
  const unsigned word = static_cast<unsigned>(seq % 251) * 0x01010101u;
  unsigned mismatches = 0;
  for (size_t i = blockIdx.x * blockDim.x + threadIdx.x; i < count;
       i += blockDim.x * gridDim.x) {
    const uint4 v = vectors[i];
    if (i && ((v.x ^ word) | (v.y ^ word))) ++mismatches;
    if ((v.z ^ word) | (v.w ^ word)) ++mismatches;
  }
  if (mismatches) atomicAdd(&result->errors, static_cast<unsigned long long>(mismatches));
}
}  // namespace

#define TRY_CUDA(call) do { const auto status = (call); if (status != cudaSuccess) return static_cast<int>(status); } while(0)

extern "C" int check_gpu(const void *src, size_t bytes, void *gpu, void *host, cudaStream_t stream)
{
  if (!src || !gpu || !host || !bytes || bytes % 16 || reinterpret_cast<uintptr_t>(src) % 16)
    return static_cast<int>(cudaErrorInvalidValue);
  TRY_CUDA(cudaMemsetAsync(gpu, 0, sizeof(Result), stream));
  verify<<<120, 256, 0, stream>>>(static_cast<const uint4 *>(src), bytes/16, static_cast<Result *>(gpu));
  TRY_CUDA(cudaGetLastError());
  TRY_CUDA(cudaMemcpyAsync(host, gpu, sizeof(Result), cudaMemcpyDeviceToHost, stream));
  TRY_CUDA(cudaStreamSynchronize(stream));
  return 0;
}
