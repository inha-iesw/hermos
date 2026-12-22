// Shared by the WP7 premise probes. CUDA driver API only.
#pragma once

#include <cuda.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

namespace wp7
{
inline int64_t now_ns()
{
  timespec time{};
  clock_gettime(CLOCK_MONOTONIC, &time);
  return time.tv_sec * 1000000000LL + time.tv_nsec;
}

// For calls whose failure leaves nothing to observe. Calls whose result is the
// observation report their code instead.
inline void check(const char * call, CUresult result)
{
  if (result == CUDA_SUCCESS) {return;}
  const char * name = nullptr;
  cuGetErrorName(result, &name);
  std::fprintf(stderr, "%s failed: %d %s\n", call, static_cast<int>(result), name ? name : "?");
  std::exit(1);
}

// Thor shares one memory between CPU and GPU, so GPU allocations move this value.
// A reading that failed would enter the differences as a number, so it ends the probe.
inline long mem_available_kb()
{
  std::ifstream meminfo("/proc/meminfo");
  std::string line;
  long value = -1;
  while (std::getline(meminfo, line)) {
    if (std::sscanf(line.c_str(), "MemAvailable: %ld", &value) == 1) {break;}
  }
  if (value <= 0) {
    std::fprintf(stderr, "MemAvailable could not be read\n");
    std::exit(1);
  }
  return value;
}

inline void open_context()
{
  CUcontext context = nullptr;
  check("cuInit", cuInit(0));
  check("cuDevicePrimaryCtxRetain", cuDevicePrimaryCtxRetain(&context, 0));
  check("cuCtxPushCurrent", cuCtxPushCurrent(context));
}

// The allocation kind the GPU core uses for pool blocks.
inline CUmemAllocationProp shareable_device_memory()
{
  CUmemAllocationProp property{};
  property.type = CU_MEM_ALLOCATION_TYPE_PINNED;
  property.location.type = CU_MEM_LOCATION_TYPE_DEVICE;
  property.location.id = 0;
  property.requestedHandleTypes = CU_MEM_HANDLE_TYPE_POSIX_FILE_DESCRIPTOR;
  return property;
}

inline size_t allocation_granularity()
{
  const CUmemAllocationProp property = shareable_device_memory();
  size_t bytes = 0;
  check("cuMemGetAllocationGranularity", cuMemGetAllocationGranularity(
      &bytes, &property, CU_MEM_ALLOC_GRANULARITY_MINIMUM));
  return bytes;
}

inline CUdeviceptr map_read_write(CUmemGenericAllocationHandle allocation, size_t bytes)
{
  CUdeviceptr address = 0;
  check("cuMemAddressReserve", cuMemAddressReserve(&address, bytes, 0, 0, 0));
  check("cuMemMap", cuMemMap(address, bytes, 0, allocation, 0));
  CUmemAccessDesc access{};
  access.location.type = CU_MEM_LOCATION_TYPE_DEVICE;
  access.location.id = 0;
  access.flags = CU_MEM_ACCESS_FLAGS_PROT_READWRITE;
  check("cuMemSetAccess", cuMemSetAccess(address, bytes, &access, 1));
  return address;
}

// The allocation descriptor travels as SCM_RIGHTS, as it does in the GPU core.
// A descriptor inherited across exec would also reach the HERM0S unlink daemon,
// which the heap hook forks before main().
inline void send_descriptor(int channel, int descriptor)
{
  char byte = 0;
  iovec data{&byte, 1};
  char control[CMSG_SPACE(sizeof(int))] = {};
  msghdr message{};
  message.msg_iov = &data;
  message.msg_iovlen = 1;
  message.msg_control = control;
  message.msg_controllen = sizeof(control);
  cmsghdr * header = CMSG_FIRSTHDR(&message);
  header->cmsg_level = SOL_SOCKET;
  header->cmsg_type = SCM_RIGHTS;
  header->cmsg_len = CMSG_LEN(sizeof(int));
  std::memcpy(CMSG_DATA(header), &descriptor, sizeof(int));
  if (sendmsg(channel, &message, 0) != 1) {
    std::perror("sendmsg");
    std::exit(1);
  }
}

inline int receive_descriptor(int channel)
{
  char byte = 0;
  iovec data{&byte, 1};
  char control[CMSG_SPACE(sizeof(int))] = {};
  msghdr message{};
  message.msg_iov = &data;
  message.msg_iovlen = 1;
  message.msg_control = control;
  message.msg_controllen = sizeof(control);
  const cmsghdr * header = nullptr;
  if (recvmsg(channel, &message, MSG_CMSG_CLOEXEC) == 1) {header = CMSG_FIRSTHDR(&message);}
  if (!header || header->cmsg_level != SOL_SOCKET || header->cmsg_type != SCM_RIGHTS ||
    header->cmsg_len != CMSG_LEN(sizeof(int)))
  {
    std::fprintf(stderr, "no descriptor received\n");
    std::exit(1);
  }
  int descriptor = -1;
  std::memcpy(&descriptor, CMSG_DATA(header), sizeof(int));
  return descriptor;
}

// Closes the descriptor after the import, as the GPU core does: the import
// handle is then the importer's only reference to the allocation.
inline CUmemGenericAllocationHandle import_and_close(int descriptor)
{
  CUmemGenericAllocationHandle allocation = 0;
  check("cuMemImportFromShareableHandle", cuMemImportFromShareableHandle(
      &allocation, reinterpret_cast<void *>(static_cast<intptr_t>(descriptor)),
      CU_MEM_HANDLE_TYPE_POSIX_FILE_DESCRIPTOR));
  if (close(descriptor) != 0) {
    std::perror("close imported descriptor");
    std::exit(1);
  }
  return allocation;
}
}  // namespace wp7
