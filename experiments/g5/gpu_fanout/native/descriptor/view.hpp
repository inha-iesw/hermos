// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <Python.h>
#include <cstddef>
#include <cstdint>

namespace fanout_rx
{
// Private function table. No STL object crosses the two pybind11 modules.
// All spans expire with the caller's reference to the immutable CPU lease.
constexpr char api_name[] = "rclpy_hermos._native._gpu_reader_v1";

struct View
{
  const char * path{};
  std::size_t path_length{};
  const std::uint8_t * event{};
  std::uint32_t publisher{}, device{}, block{};
  std::uint64_t uid{}, bytes{};
  std::uint8_t code{}, bits{};
  std::uint16_t lanes{};
  const std::int64_t * shape{};
  const std::int64_t * strides{};
  std::size_t rank{}, stride_count{};
  std::uint64_t offset{}, allocation{};
};

struct Reader
{
  std::size_t view_size;
  bool (*read)(PyObject *, View *) noexcept;
};
}  // namespace fanout_rx
