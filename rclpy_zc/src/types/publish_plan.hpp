// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <string>
#include <vector>
#include "rclpy_hermos/publisher_worker.hpp"
#include "rclpy_hermos/types/adapter.hpp"

namespace rclpy_hermos::types
{
// Caller-owned, Python-free metadata. The worker never grows or moves this storage.
struct PreparedField
{
  std::vector<std::size_t> path;
  ScalarValue scalar{};
  std::vector<ScalarValue> elements;
  std::string text;
};

struct PublishPlan
{
  const FieldOps * root;
  std::vector<PreparedField> fields;
};

PublisherWorkerResult publish_fields(
  PublisherWorker & worker, std::uintptr_t publisher_id, const TypeDescriptor & descriptor,
  std::size_t maximum, const PublishPlan & plan);
}  // namespace rclpy_hermos::types
