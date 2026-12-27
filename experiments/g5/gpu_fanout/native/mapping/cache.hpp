// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <atomic>
#include <cstdlib>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <utility>

#include "ros2_cuda_ipc_core/backend/memory_importer.hpp"
#include "ros2_cuda_ipc_core/subscriber/buffer_mapper.hpp"

namespace ros2_cuda_ipc_core::subscriber::detail {

// A single shared read epoch owns all slots. No slot retains an admission,
// BufferRef, metadata mapping or CUDA event. Once installed, each VMM mapping
// stays fixed until admission is sealed and the last deferred read has drained.
class MappingCache {
  using Resource = backend::ImportedResources;
  using Message = ros2_cuda_ipc_msgs::msg::BufferCore;

  struct Entry {
    std::uint32_t publisher{}, block{}, device{};
    std::uint64_t size{};
    std::string path;
    std::array<std::uint8_t, 64> event_identity{};
    std::unique_ptr<Resource> mapping;

    bool matches(const Message& msg) const {
      return publisher == msg.publisher_pid && block == msg.block_id &&
             device == msg.device_id && size == msg.byte_size &&
             path == msg.vmm_socket_path && event_identity == msg.event_handle;
    }
  };

  static constexpr std::size_t max_bytes = 512u << 20;
  std::array<Entry, 8> slots_{};
  mutable std::mutex mutex_;
  BufferMapper::CacheStats stats_{};
  bool cleanup_ok_ = true;
  // The registry holds only a weak epoch. Losing its last alias must not
  // hide a failed CUDA teardown when a later mapper is constructed.
  inline static std::atomic<bool> cleanup_failed_{false};

 public:
  explicit MappingCache(bool enabled) {
    if (cleanup_failed_.load()) throw std::runtime_error("previous VMM cache cleanup failed");
    stats_.enabled = enabled;
  }
  ~MappingCache() { (void)clear(); }

  static bool configured() {
    const char* value = std::getenv("HERMOS_G5_VMM_CACHE");
    if (!value || std::string(value) == "0") return false;
    if (std::string(value) == "1") return true;
    throw std::invalid_argument("expected HERMOS_G5_VMM_CACHE=0 or 1");
  }

  bool enabled() const noexcept { return stats_.enabled; }

  BufferMapper::CacheStats stats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return stats_;
  }

  // The caller must already hold this generation's ref and read admission.
  const Resource* lookup(const Message& msg) {
    std::lock_guard<std::mutex> lock(mutex_);
    for (std::size_t i = 0; i < stats_.entries; ++i) {
      if (slots_[i].matches(msg)) {
        ++stats_.hits;
        return slots_[i].mapping.get();
      }
    }
    ++stats_.misses;
    return nullptr;
  }

  void reopened() {
    std::lock_guard<std::mutex> lock(mutex_);
    ++stats_.event_reopens;
  }

  // Install only VMM ownership. The existing per-read deleter is already
  // armed, so a full cache, concurrent miss or exception leaves strict cleanup.
  void retain(const Message& msg, Resource& source) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (stats_.entries == slots_.size() || source.allocation_size > max_bytes - stats_.bytes) {
      ++stats_.bypasses;
      return;
    }
    for (std::size_t i = 0; i < stats_.entries; ++i) {
      if (slots_[i].matches(msg)) {
        ++stats_.bypasses;
        return;
      }
    }
    auto& entry = slots_[stats_.entries];
    entry.path = msg.vmm_socket_path;
    entry.publisher = msg.publisher_pid;
    entry.device = msg.device_id;
    entry.block = msg.block_id;
    entry.size = msg.byte_size;
    entry.event_identity = msg.event_handle;
    entry.mapping = std::make_unique<Resource>();
    auto& mapping = *entry.mapping;
    mapping.context = source.context;
    mapping.dev_ptr = source.dev_ptr;
    mapping.vmm_address = std::exchange(source.vmm_address, 0);
    mapping.vmm_allocation = std::exchange(source.vmm_allocation, 0);
    mapping.allocation_size = std::exchange(source.allocation_size, 0);
    mapping.vmm_mapped = std::exchange(source.vmm_mapped, false);
    stats_.bytes += mapping.allocation_size;
    ++stats_.entries;
  }

  // Called only under the closed admission gate with zero charged reads, or
  // by the final epoch destructor. Never retry a partially released mapping.
  bool clear() noexcept {
    std::lock_guard<std::mutex> lock(mutex_);
    for (std::size_t i = 0; i < stats_.entries; ++i) {
      auto& mapping = slots_[i].mapping;
      if (backend::release_imported_resources(*mapping)) {
        mapping.reset();
      } else {
        cleanup_ok_ = false;
        cleanup_failed_.store(true);
        (void)mapping.release();
      }
    }
    stats_.entries = stats_.bytes = 0;
    return cleanup_ok_;
  }
};
}  // namespace ros2_cuda_ipc_core::subscriber::detail
