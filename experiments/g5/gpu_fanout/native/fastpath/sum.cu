// Full uint8 checksum for the private Thor comparison. Both transports call this same binary.
#include <cuda_runtime.h>
#include <cstdint>

namespace {
using Sum = unsigned long long;
constexpr int threads = 256;

__device__ Sum warp_sum(Sum x)
{
  for (int i = 16; i > 0; i /= 2) x += __shfl_down_sync(0xffffffffU, x, i);
  return x;
}

__device__ void store_block(Sum x, Sum * result)
{
  __shared__ Sum partial[threads / 32];
  x = warp_sum(x);
  if ((threadIdx.x & 31) == 0) partial[threadIdx.x / 32] = x;
  __syncthreads();
  if (threadIdx.x < 32) {
    x = warp_sum(threadIdx.x < threads / 32 ? partial[threadIdx.x] : 0);
    if (threadIdx.x == 0) result[blockIdx.x] = x;
  }
}

__global__ void reduce_bytes(const uint4 * data, unsigned count, Sum * partial)
{
  // Each thread consumes at most 128 vectors for the 512 MiB matrix.
  unsigned x = 0;
  for (unsigned i = blockIdx.x * threads + threadIdx.x; i < count; i += gridDim.x * threads) {
    const uint4 v = data[i];
    x = __dp4a(v.x, 0x01010101U, x);
    x = __dp4a(v.y, 0x01010101U, x);
    x = __dp4a(v.z, 0x01010101U, x);
    x = __dp4a(v.w, 0x01010101U, x);
  }
  store_block(x, partial);
}

__global__ void finish(const Sum * partial, unsigned count, Sum * result)
{
  Sum x = 0;
  for (unsigned i = threadIdx.x; i < count; i += threads) x += partial[i];
  store_block(x, result);
}
}  // namespace

/**
 * @brief Enqueue an exact byte sum on the receiving stream.
 * @param[in] data Aligned device input, retained by the caller through completion.
 * @param[in] bytes Nonzero multiple of 16 up to 512 MiB.
 * @param[out] partial Caller-owned device scratch of at least 1024 64-bit words.
 * @param[out] result One 64-bit CUDA scalar, distinct from the input and scratch.
 * @param[in] stream Explicit stream of the input device.
 * @return Launch status. The caller must also check completion before reuse.
 */
extern "C" int g5_sum(const uint4 * data, unsigned bytes, Sum * partial, Sum * result, cudaStream_t stream)
{
  if (!data || !partial || !result || !stream || !bytes || bytes > (512U << 20) ||
      (bytes % 16) || (reinterpret_cast<std::uintptr_t>(data) % 16)) {
    return cudaErrorInvalidValue;
  }
  const unsigned count = bytes / 16;
  const unsigned required = (count + threads - 1) / threads;
  const unsigned blocks = required < 1024 ? required : 1024;
  reduce_bytes<<<blocks, threads, 0, stream>>>(data, count, partial);
  if (const auto status = cudaGetLastError(); status != cudaSuccess) return status;
  finish<<<1, threads, 0, stream>>>(partial, blocks, result);
  return cudaGetLastError();
}

namespace {
__global__ void fill_bytes(uint4 * data, unsigned count, Sum sequence)
{
  const unsigned b = static_cast<unsigned>(sequence % 251) * 0x01010101U;
  for (unsigned i = blockIdx.x * threads + threadIdx.x; i < count; i += gridDim.x * threads) {
    uint4 v = make_uint4(b, b, b, b);
    if (!i) {
      v.x = static_cast<unsigned>(sequence);
      v.y = static_cast<unsigned>(sequence >> 32);
    }
    data[i] = v;
  }
}
}  // namespace

/**
 * @brief Produce the exact benchmark input with one stream-ordered launch.
 * @param[out] data Aligned loan or private device buffer retained through completion.
 * @param[in] bytes Nonzero multiple of 16 up to 512 MiB.
 * @param[in] sequence Little-endian identifier in the first eight bytes.
 * @param[in] stream Producer stream attached to this buffer.
 * @return Launch status. Consumers still wait for the ordinary producer-ready event.
 */
extern "C" int g5_fill(uint4 * data, unsigned bytes, Sum sequence, cudaStream_t stream)
{
  if (!data || !stream || !bytes || bytes > (512U << 20) ||
      (bytes % 16) || (reinterpret_cast<std::uintptr_t>(data) % 16)) {
    return cudaErrorInvalidValue;
  }
  const unsigned count = bytes / 16;
  const unsigned required = (count + threads - 1) / threads;
  fill_bytes<<<required < 1024 ? required : 1024, threads, 0, stream>>>(data, count, sequence);
  return cudaGetLastError();
}
