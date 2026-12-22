// INV-01 and INV-03 probe. CUDA driver API only: no HERM0S, no CUDA runtime.
//
//   stages <bytes>             one JSON object: allocation granularity and
//                              MemAvailable after each memory call
//   owner <bytes> <socket-fd>  creates, fills and exports one allocation, sends
//                              the descriptor over the socket, then obeys stdin
//   importer <fd> <bytes>      imports and maps that allocation, then obeys stdin
//   hold                       keeps a context open until stdin closes
//
// owner and importer print one JSON line per event. A CUDA result code in the
// output is an observation; setup calls that fail end the probe instead.
#include <algorithm>
#include <chrono>
#include <functional>
#include <iostream>
#include <sstream>
#include <thread>
#include <vector>

#include "probe.hpp"

namespace
{
using wp7::check;

constexpr uint32_t kOwnerFill = 0x0A11C0DE;

CUresult synchronised(CUresult result)
{
  return result != CUDA_SUCCESS ? result : cuCtxSynchronize();
}

int stages(size_t bytes)
{
  wp7::open_context();
  const CUmemAllocationProp property = wp7::shareable_device_memory();
  const size_t minimum = wp7::allocation_granularity();
  size_t recommended = 0;
  check("cuMemGetAllocationGranularity", cuMemGetAllocationGranularity(
      &recommended, &property, CU_MEM_ALLOC_GRANULARITY_RECOMMENDED));
  const long page = sysconf(_SC_PAGESIZE);
  std::printf(
    "{\"bytes\": %zu, \"granularity_min\": %zu, \"granularity_recommended\": %zu, "
    "\"page_size\": %ld, \"steps\": [", bytes, minimum, recommended, page);

  const char * separator = "";
  const auto step = [&separator](const char * name, const std::function<CUresult()> & call) {
      const int64_t start = wp7::now_ns();
      const CUresult result = call();
      const int64_t elapsed = wp7::now_ns() - start;
      // Freed pages come back asynchronously; read the counters after a pause.
      std::this_thread::sleep_for(std::chrono::milliseconds(150));
      size_t free_bytes = 0;
      size_t total_bytes = 0;
      check("cuMemGetInfo", cuMemGetInfo(&free_bytes, &total_bytes));
      std::printf(
        "%s{\"step\": \"%s\", \"result\": %d, \"call_ns\": %lld, \"mem_available_kb\": %ld, "
        "\"cuda_free_bytes\": %zu}", separator, name, static_cast<int>(result),
        static_cast<long long>(elapsed), wp7::mem_available_kb(), free_bytes);
      separator = ", ";
    };

  CUdeviceptr address = 0;
  CUmemGenericAllocationHandle allocation = 0;
  int descriptor = -1;
  CUmemAccessDesc access{};
  access.location = property.location;
  access.flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE;
  step("baseline", [] {return CUDA_SUCCESS;});
  step("address_reserve", [&] {return cuMemAddressReserve(&address, bytes, 0, 0, 0);});
  step("create", [&] {return cuMemCreate(&allocation, bytes, &property, 0);});
  step("map", [&] {return cuMemMap(address, bytes, 0, allocation, 0);});
  step("set_access", [&] {return cuMemSetAccess(address, bytes, &access, 1);});
  step("write", [&] {return synchronised(cuMemsetD8(address, 0xA5, bytes));});
  step("export_fd", [&] {
      return cuMemExportToShareableHandle(
        &descriptor, allocation, CU_MEM_HANDLE_TYPE_POSIX_FILE_DESCRIPTOR, 0);
    });
  step("unmap", [&] {return cuMemUnmap(address, bytes);});
  step("address_free", [&] {return cuMemAddressFree(address, bytes);});
  step("release", [&] {return cuMemRelease(allocation);});
  step("close_fd", [&] {return close(descriptor) == 0 ? CUDA_SUCCESS : CUDA_ERROR_UNKNOWN;});

  // An ordinary device allocation, for comparison with the shareable kind.
  CUdeviceptr plain = 0;
  step("mem_alloc", [&] {return cuMemAlloc(&plain, bytes);});
  step("mem_alloc_write", [&] {return synchronised(cuMemsetD8(plain, 0x5A, bytes));});
  step("mem_free", [&] {return cuMemFree(plain);});

  // The current pool makes one allocation per block, so price a run of the
  // smallest ones.
  std::vector<CUmemGenericAllocationHandle> blocks(256);
  step("minimum_blocks_create", [&] {
      for (auto & block : blocks) {
        const CUresult result = cuMemCreate(&block, minimum, &property, 0);
        if (result != CUDA_SUCCESS) {return result;}
      }
      return CUDA_SUCCESS;
    });
  step("minimum_blocks_release", [&] {
      for (const auto block : blocks) {
        const CUresult result = cuMemRelease(block);
        if (result != CUDA_SUCCESS) {return result;}
      }
      return CUDA_SUCCESS;
    });

  const auto create = [&property](size_t size) {
      CUmemGenericAllocationHandle handle = 0;
      const CUresult result = cuMemCreate(&handle, size, &property, 0);
      if (result == CUDA_SUCCESS) {check("cuMemRelease", cuMemRelease(handle));}
      return static_cast<int>(result);
    };
  std::printf(
    "], \"minimum_blocks\": %zu, \"create_result\": {\"half_granularity\": %d, "
    "\"granularity_plus_page\": %d, \"granularity\": %d}}\n", blocks.size(),
    create(minimum / 2), create(minimum + static_cast<size_t>(page)), create(minimum));
  return 0;
}

int owner(size_t bytes, int channel)
{
  wp7::open_context();
  const CUmemAllocationProp property = wp7::shareable_device_memory();
  CUmemGenericAllocationHandle allocation = 0;
  check("cuMemCreate", cuMemCreate(&allocation, bytes, &property, 0));
  const CUdeviceptr address = wp7::map_read_write(allocation, bytes);
  check("cuMemsetD32", synchronised(cuMemsetD32(address, kOwnerFill, bytes / 4)));
  int descriptor = -1;
  check("cuMemExportToShareableHandle", cuMemExportToShareableHandle(
      &descriptor, allocation, CU_MEM_HANDLE_TYPE_POSIX_FILE_DESCRIPTOR, 0));
  wp7::send_descriptor(channel, descriptor);
  std::printf("{\"event\": \"ready\", \"pid\": %d, \"fill\": %u}\n", getpid(), kOwnerFill);
  std::fflush(stdout);

  // Like a producer, the owner keeps its exported descriptor until it ends.
  // SIGKILL arrives while this read blocks.
  std::string command;
  std::getline(std::cin, command);
  if (command == "exit") {_exit(0);}  // leaves every CUDA object to process teardown
  if (command != "release") {return 2;}
  const int unmap = cuMemUnmap(address, bytes);
  const int address_free = cuMemAddressFree(address, bytes);
  const int release = cuMemRelease(allocation);
  const int closed = close(descriptor);
  std::printf(
    "{\"event\": \"released\", \"unmap\": %d, \"address_free\": %d, \"release\": %d, "
    "\"close_fd\": %d}\n", unmap, address_free, release, closed);
  return 0;
}

int importer(int descriptor, size_t bytes)
{
  wp7::open_context();
  const CUmemGenericAllocationHandle allocation = wp7::import_and_close(descriptor);
  const CUdeviceptr address = wp7::map_read_write(allocation, bytes);
  // Read back in pieces: a host copy of the whole allocation would itself
  // show up in MemAvailable.
  const size_t piece = std::min<size_t>(bytes, 16u << 20);
  std::vector<uint32_t> host(piece / 4);
  std::printf("{\"event\": \"mapped\", \"pid\": %d}\n", getpid());
  std::fflush(stdout);

  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream input(line);
    std::string command;
    uint32_t value = 0;
    input >> command >> value;
    if (command == "verify") {
      int result = CUDA_SUCCESS;
      size_t mismatches = 0;
      for (size_t offset = 0; offset < bytes && result == CUDA_SUCCESS; offset += piece) {
        const size_t count = std::min(piece, bytes - offset);
        result = cuMemcpyDtoH(host.data(), address + offset, count);
        for (size_t index = 0; index < count / 4; ++index) {mismatches += host[index] != value;}
      }
      std::printf(
        "{\"event\": \"verified\", \"result\": %d, \"mismatches\": %zu}\n", result, mismatches);
    } else if (command == "fill") {
      const int result = synchronised(cuMemsetD32(address, value, bytes / 4));
      std::printf("{\"event\": \"filled\", \"result\": %d}\n", result);
    } else if (command == "release") {
      const int unmap = cuMemUnmap(address, bytes);
      const int address_free = cuMemAddressFree(address, bytes);
      const int release = cuMemRelease(allocation);
      std::printf(
        "{\"event\": \"released\", \"unmap\": %d, \"address_free\": %d, \"release\": %d}\n",
        unmap, address_free, release);
    } else {
      return 2;
    }
    std::fflush(stdout);
  }
  return 0;
}

// While no process has a context the GPU is runtime-suspended, and on Thor that
// state alone moves MemAvailable by about 500 MiB. A held context keeps the
// state fixed across the snapshots a test compares.
int hold()
{
  wp7::open_context();
  std::printf("{\"event\": \"holding\", \"pid\": %d}\n", getpid());
  std::fflush(stdout);
  std::string line;
  while (std::getline(std::cin, line)) {}
  return 0;
}
}  // namespace

int main(int argc, char ** argv)
{
  const std::string mode = argc > 1 ? argv[1] : "";
  if (mode == "stages" && argc == 3) {return stages(std::stoull(argv[2]));}
  if (mode == "owner" && argc == 4) {return owner(std::stoull(argv[2]), std::stoi(argv[3]));}
  if (mode == "importer" && argc == 4) {return importer(std::stoi(argv[2]), std::stoull(argv[3]));}
  if (mode == "hold" && argc == 2) {return hold();}
  std::fprintf(stderr, "usage: %s stages <bytes> | owner <bytes> <socket-fd> | "
    "importer <fd> <bytes> | hold\n", argv[0]);
  return 2;
}
