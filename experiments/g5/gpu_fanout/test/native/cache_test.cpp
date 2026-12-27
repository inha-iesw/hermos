// SPDX-License-Identifier: Apache-2.0
// Exercise the real cache with opaque, never-dereferenced CUDA handles.
#include "cache.hpp"

#include <cassert>
#include <thread>

using Cache = ros2_cuda_ipc_core::subscriber::detail::MappingCache;
using Resource = ros2_cuda_ipc_core::backend::ImportedResources;
using Message = ros2_cuda_ipc_msgs::msg::BufferCore;

namespace
{
constexpr int allowed = EXPECTED_SLOTS;
std::size_t releases{};
bool fail_close{};
Resource resource(std::size_t bytes = 2u << 20)
{
  Resource item;
  item.dev_ptr = reinterpret_cast<void *>(32);
  item.event = reinterpret_cast<CUevent>(64);
  item.vmm_address = 32;
  item.vmm_allocation = 42;
  item.allocation_size = bytes;
  item.vmm_mapped = true;
  return item;
}
}  // namespace

namespace ros2_cuda_ipc_core::backend
{
bool release_imported_resources(const ImportedResources & slot) noexcept
{
  assert(!slot.event && slot.vmm_mapped && slot.vmm_address == 32);
  assert(slot.vmm_allocation == 42 && slot.allocation_size > 0);
  ++releases;
  return !fail_close;
}
}  // namespace ros2_cuda_ipc_core::backend

int main()
{
  Message msg;
  msg.vmm_socket_path = "original";
  msg.byte_size = 65536;
  {
    Cache cache(true);
    auto source = resource();
    assert(!cache.lookup(msg));
    cache.retain(msg, source);
    assert(!source.vmm_mapped && !source.vmm_allocation && !source.vmm_address);
    assert(source.event && source.dev_ptr && !source.allocation_size);
    // The mapper checks generation and holds a fresh ref before any lookup.
    ++msg.uid;
    const auto * slot = cache.lookup(msg);
    assert(slot && slot->dev_ptr == source.dev_ptr && !slot->event);
    cache.reopened();
    for (int i = 0; i < 6; ++i) {
      auto other = msg;
      switch (i) {
        case 0: ++other.device_id; break;
        case 1: ++other.block_id; break;
        case 2: ++other.publisher_pid; break;
        case 3: ++other.byte_size; break;
        case 4: ++other.event_handle[63]; break;
        case 5: other.vmm_socket_path = "restarted"; break;
      }
      assert(!cache.lookup(other));
    }
    const auto counts = cache.stats();
    assert(counts.hits == 1 && counts.misses == 7 && counts.event_reopens == 1);
    assert(cache.clear() && cache.clear() && releases == 1);
  }
  {
    Cache cache(true);
    auto a = resource(), b = resource();
    assert(!cache.lookup(msg) && !cache.lookup(msg));
    std::thread first([&] {cache.retain(msg, a);});
    std::thread second([&] {cache.retain(msg, b);});
    first.join();
    second.join();
    assert(a.vmm_mapped != b.vmm_mapped);
    assert(cache.stats().entries == 1 && cache.stats().bypasses == 1);
    for (int id = 1; id <= allowed; ++id) {
      auto next = resource();
      msg.block_id = id;
      cache.retain(msg, next);
      assert(next.vmm_mapped == (id == allowed));
    }
    assert(cache.stats().entries == allowed && cache.stats().bytes == (allowed * 2u << 20));
  }
  assert(releases == allowed + 1);
  {
    Cache cache(true);
    auto exact = resource(512u << 20), overflow = resource();
    cache.retain(msg, exact);
    ++msg.block_id;
    cache.retain(msg, overflow);
    assert(!exact.vmm_mapped && overflow.vmm_mapped);
    assert(cache.stats().entries == 1 && cache.stats().bypasses == 1);
    fail_close = true;
    assert(!cache.clear() && !cache.clear());
  }
  assert(releases == allowed + 2);
  // Losing the final shared epoch must not silently re-enable a damaged process.
  try {
    Cache replacement(true);
    assert(false);
  } catch (const std::runtime_error &) {
  }
}
