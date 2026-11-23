// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#include <gtest/gtest.h>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <future>
#include <mutex>
#include "runtime/runtime.hpp"

namespace
{
std::mutex gate_mutex;
std::condition_variable gate_changed;
bool importing = false, finish_import = false;
std::atomic<unsigned> context_releases{0}, event_destroys{0};
const auto context_value = reinterpret_cast<CUcontext>(1);
thread_local std::vector<CUcontext> contexts;
}

// No CUDA driver operation is performed by this host lifetime regression.
extern "C" CUresult CUDAAPI cuInit(unsigned) {return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuDevicePrimaryCtxRetain(CUcontext * result, CUdevice)
{*result = context_value; return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuDevicePrimaryCtxRelease(CUdevice)
{++context_releases; return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuCtxPushCurrent(CUcontext value)
{contexts.push_back(value); return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuCtxPopCurrent(CUcontext * result)
{*result = contexts.back(); contexts.pop_back(); return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuStreamGetCtx(CUstream, CUcontext * result)
{*result = context_value; return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuEventCreate(CUevent * result, unsigned)
{*result = reinterpret_cast<CUevent>(2); return CUDA_SUCCESS;}
extern "C" CUresult CUDAAPI cuEventDestroy(CUevent)
{++event_destroys; return CUDA_SUCCESS;}

extern "C" std::optional<rclpy_hermos_gpu::Read>
__wrap__ZNK18ros2_cuda_ipc_core10subscriber12BufferMapper3mapERKN18ros2_cuda_ipc_msgs3msg11BufferCore_ISaIvEEEP11CUstream_st(
  const rclpy_hermos_gpu::Mapper *, const ros2_cuda_ipc_msgs::msg::BufferCore &, CUstream)
{
  std::unique_lock<std::mutex> lock(gate_mutex);
  importing = true;
  gate_changed.notify_all();
  gate_changed.wait(lock, [] {return finish_import;});
  return std::nullopt;
}

TEST(GpuMapAdmission, ImportDoesNotBlockInspectionAndPinsContextUntilFailureCleanup)
{
  using namespace std::chrono_literals;
  auto runtime = std::make_shared<rclpy_hermos_gpu::Runtime>(0, 64, 0, 1, 64);
  runtime->initialise();
  rclpy_hermos_gpu::Message message;
  message.dtype_code = 1;
  message.dtype_bits = 8;
  message.dtype_lanes = 1;
  message.shape = {64};
  message.core.byte_size = message.allocation_bytes = 64;
  auto reader = std::async(std::launch::async, [runtime, message] {
    try {runtime->map(message, 0, 7);}
    catch (const std::runtime_error & error) {return std::string(error.what());}
    return std::string("unexpected map success");
  });
  {
    std::unique_lock<std::mutex> lock(gate_mutex);
    if (!gate_changed.wait_for(lock, 2s, [] {return importing;})) {
      finish_import = true;
      gate_changed.notify_all();
      FAIL() << "map did not reach the import gate";
    }
  }
  auto observer = std::async(std::launch::async, [runtime] {
    const auto snapshot = runtime->stats();
    const bool closed = runtime->try_close();
    return std::make_pair(snapshot.owners, closed);
  });
  const bool responsive = observer.wait_for(300ms) == std::future_status::ready;
  EXPECT_TRUE(responsive);
  if (responsive) {
    const auto result = observer.get();
    EXPECT_EQ(result.first, 1u);
    EXPECT_FALSE(result.second);
    EXPECT_EQ(context_releases.load(), 0u);
    EXPECT_EQ(event_destroys.load(), 0u);
  }
  {
    std::lock_guard<std::mutex> lock(gate_mutex);
    finish_import = true;
  }
  gate_changed.notify_all();
  EXPECT_EQ(reader.get(), "GPU read rejected");
  if (!responsive) {observer.get();}
  EXPECT_EQ(runtime->stats().owners, 0u);
  EXPECT_EQ(event_destroys.load(), 1u);
  EXPECT_TRUE(runtime->try_close());
  EXPECT_EQ(context_releases.load(), 1u);
}
