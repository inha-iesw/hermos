// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "view.hpp"
#include "runtime.hpp"
#include <pybind11/pybind11.h>
#include <algorithm>
#include <stdexcept>

namespace fanout_rx
{
struct Snapshot
{
  rclpy_hermos_gpu::Message message;
  bool used{false};
};

inline Snapshot snapshot(pybind11::object owner)
{
  static const auto * api = [] {
      auto * table = static_cast<const Reader *>(PyCapsule_Import(api_name, 0));
      if (!table) {throw pybind11::error_already_set();}
      return table;
    }();
  if (api->view_size != sizeof(View) || !api->read) {
    throw std::runtime_error("incompatible GPU snapshot API");
  }
  View source;
  if (!api->read(owner.ptr(), &source)) {throw pybind11::error_already_set();}
  // Copy into local C++ ownership before dropping the GIL or entering CUDA.
  Snapshot result;
  auto & message = result.message;
  auto & core = message.core;
  if (source.path_length) {core.vmm_socket_path.assign(source.path, source.path_length);}
  std::copy_n(source.event, core.event_handle.size(), core.event_handle.begin());
  core.publisher_pid = source.publisher;
  core.device_id = source.device;
  core.block_id = source.block;
  core.uid = source.uid;
  core.byte_size = source.bytes;
  message.dtype_code = source.code;
  message.dtype_bits = source.bits;
  message.dtype_lanes = source.lanes;
  if (source.rank) {message.shape.assign(source.shape, source.shape + source.rank);}
  if (source.stride_count) {
    message.strides.assign(source.strides, source.strides + source.stride_count);
  }
  message.byte_offset = source.offset;
  message.allocation_bytes = source.allocation;
  return result;
}
}  // namespace fanout_rx
