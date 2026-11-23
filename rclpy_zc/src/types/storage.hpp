// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <limits>
#include "rclpy_hermos/types/adapter.hpp"

namespace rclpy_hermos::types
{
inline std::size_t root_storage(void * root, const TypeDescriptor & descriptor)
{
  std::size_t dynamic = 0;
  check_status(descriptor.ops->root->dynamic_bytes({root, descriptor.ops->root}, &dynamic));
  if (dynamic > std::numeric_limits<std::size_t>::max() - descriptor.native_size) {
    throw std::invalid_argument("accounted storage overflow");
  }
  return descriptor.native_size + dynamic;
}

inline void check_resize_storage(
  FieldRef ref, std::size_t size, std::size_t accounted, std::size_t maximum)
{
  if (size > ref.ops->bound) {throw std::invalid_argument("container bound exceeded");}
  std::size_t current = 0;
  check_status(ref.ops->dynamic_bytes(ref, &current));
  const auto available = maximum - (accounted - current);
  std::size_t minimum = 0;
  check_status(ref.ops->minimum_resize_bytes(ref, size, &minimum));
  if (minimum > available) {
    throw std::invalid_argument("requested size exceeds max_storage_bytes");
  }
}
}  // namespace rclpy_hermos::types
