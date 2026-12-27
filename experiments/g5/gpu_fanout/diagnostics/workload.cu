// SPDX-License-Identifier: Apache-2.0
// Single-stream diagnostic. Include the precise reference kernels used by both transports.
#include "../native/fastpath/sum.cu"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <initializer_list>
#include <thread>

namespace {
using Clock = std::chrono::steady_clock;
constexpr unsigned blocks = 1024;
constexpr unsigned stride = blocks * threads;

// The three selected sizes partition exactly into groups of four full grids.
// Issue four loads before the first dependent byte dot product.
__global__ void grouped_sum(const uint4 * input, unsigned count, Sum * scratch)
{
  unsigned accum[4] = {};
  for (unsigned i = blockIdx.x * threads + threadIdx.x; i < count; i += 4 * stride) {
    uint4 v[4];
    #pragma unroll
    for (unsigned j = 0; j < 4; ++j) v[j] = input[i + j * stride];
    #pragma unroll
    for (unsigned j = 0; j < 4; ++j) {
      unsigned x = __dp4a(v[j].x, 0x01010101U, accum[j]);
      x = __dp4a(v[j].y, 0x01010101U, x);
      x = __dp4a(v[j].z, 0x01010101U, x);
      accum[j] = __dp4a(v[j].w, 0x01010101U, x);
    }
  }
  store_block(accum[0] + accum[1] + accum[2] + accum[3], scratch);
}

__global__ void grouped_fill(uint4 * input, unsigned count, unsigned b, Sum id)
{
  for (unsigned i = blockIdx.x * threads + threadIdx.x; i < count; i += 4 * stride) {
    auto head = make_uint4(b, b, b, b);
    if (i == 0) {
      head.x = static_cast<unsigned>(id);
      head.y = static_cast<unsigned>(id >> 32);
    }
    input[i] = head;
    #pragma unroll
    for (unsigned j = 1; j < 4; ++j) input[i + j * stride] = make_uint4(b, b, b, b);
  }
}

__global__ void set_header(Sum * input, Sum id)
{
  *input = id;
}

unsigned long long frequency(const char * path)
{
  unsigned long long value = 0;
  std::ifstream(path) >> value;
  return value;
}

void check(int status)
{
  if (status != cudaSuccess) {
    std::fprintf(stderr, "%s\n", cudaGetErrorString(static_cast<cudaError_t>(status)));
    std::exit(1);
  }
}

double elapsed(cudaEvent_t from, cudaEvent_t to)
{
  float ms;
  check(cudaEventElapsedTime(&ms, from, to));
  return ms * 1000.;
}
}  // namespace

int main()
{
  if (!std::getenv("G3_PEER_LOG_ROOT")) return 2;
  cudaStream_t stream;
  cudaEvent_t start, ready, done;
  uint4 * data;
  Sum * scratch;
  check(cudaStreamCreateWithFlags(&stream, cudaStreamNonBlocking));
  check(cudaMalloc(&data, 512u << 20));
  check(cudaMalloc(&scratch, (blocks + 1) * sizeof(Sum)));
  check(cudaEventCreate(&start));
  check(cudaEventCreate(&ready));
  check(cudaEventCreate(&done));
  std::puts("mib,hz,iteration,mode,fill_us,sum_us,device_us,host_us,gpc_hz,bwmgr_hz");
  struct Load {unsigned mib, hz;};
  for (const auto load : {Load{64, 5}, Load{256, 2}, Load{512, 1}}) {
    const unsigned bytes = load.mib << 20;
    const unsigned count = bytes / sizeof(uint4);
    if (count % (4 * stride)) return 2;
    for (unsigned hz : {load.hz, 0u}) {
      const auto epoch = Clock::now();
      for (unsigned i = 0; i < 72; ++i) {
        if (hz) {
          std::this_thread::sleep_until(epoch + std::chrono::nanoseconds(1000000000ull * i / hz));
        }
        const Sum id = (1ull << 40) + 17 * i;
        // Each arm appears twice per cycle in opposite orders.
        const unsigned mode = i % 6 < 3 ? i % 6 : 5 - i % 6;
        const auto before = Clock::now();
        check(cudaEventRecord(start, stream));
        if (mode == 2) {
          check(cudaMemsetAsync(data, static_cast<int>(id % 251), bytes, stream));
          set_header<<<1, 1, 0, stream>>>(reinterpret_cast<Sum *>(data), id);
          check(cudaGetLastError());
        } else if (mode == 1) {
          grouped_fill<<<blocks, threads, 0, stream>>>(data, count, (id % 251) * 0x01010101U, id);
          check(cudaGetLastError());
        } else {
          check(g5_fill(data, bytes, id, stream));
        }
        check(cudaEventRecord(ready, stream));
        if (mode == 1) {
          grouped_sum<<<blocks, threads, 0, stream>>>(data, count, scratch);
          check(cudaGetLastError());
          finish<<<1, threads, 0, stream>>>(scratch, blocks, scratch + blocks);
          check(cudaGetLastError());
        } else {
          check(g5_sum(data, bytes, scratch, scratch + blocks, stream));
        }
        check(cudaEventRecord(done, stream));
        check(cudaEventSynchronize(done));
        const auto host = std::chrono::duration<double, std::micro>(Clock::now() - before);
        // Post-completion samples are observations, not per-kernel clock histories.
        const auto gpc = frequency("/sys/class/devfreq/gpu-gpc-0/cur_freq");
        const auto memory = frequency("/sys/class/devfreq/bwmgr/cur_freq");
        Sum header, actual;
        check(cudaMemcpy(&header, data, sizeof(header), cudaMemcpyDeviceToHost));
        check(cudaMemcpy(&actual, scratch + blocks, sizeof(actual), cudaMemcpyDeviceToHost));
        Sum expected = (bytes - sizeof(id)) * (id % 251);
        for (Sum x = id; x; x >>= 8) expected += x & 255;
        if (header != id || actual != expected) {
          std::fprintf(stderr, "incorrect header or sum at %u MiB, iteration %u\n", load.mib, i);
          return 3;
        }
        std::printf("%u,%u,%u,%u,%.3f,%.3f,%.3f,%.3f,%llu,%llu\n", load.mib, hz, i,
                    mode, elapsed(start, ready), elapsed(ready, done), elapsed(start, done),
                    host.count(), gpc, memory);
      }
      std::fflush(stdout);
    }
  }
  check(cudaEventDestroy(start));
  check(cudaEventDestroy(ready));
  check(cudaEventDestroy(done));
  check(cudaFree(scratch));
  check(cudaFree(data));
  check(cudaStreamDestroy(stream));
}
