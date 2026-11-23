// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#include "publish_plan.hpp"
#include "storage.hpp"
#include "../publisher/observation.hpp"
#include <cstring>

namespace rclpy_hermos::types
{
namespace
{
struct Task
{
  const TypeDescriptor & descriptor;
  std::size_t maximum;
  const PublishPlan & plan;
};

void fill(void * root, void * argument)
{
  const auto & task = *static_cast<const Task *>(argument);
  auto accounted = root_storage(root, task.descriptor);
  if (accounted > task.maximum) {
    throw std::invalid_argument("default root exceeds max_storage_bytes");
  }
  for (const auto & field : task.plan.fields) {
    FieldRef ref{root, task.descriptor.ops->root};
    for (auto index : field.path) {
      FieldRef child;
      check_status(ref.ops->child(ref, index, &child));
      ref = child;
    }
    if (ref.ops->kind == FieldKind::kScalar) {
      check_status(ref.ops->write(ref, field.scalar));
      continue;
    }
    const auto size = ref.ops->kind == FieldKind::kString ?
      field.text.size() : field.elements.size();
    if (ref.ops->kind == FieldKind::kArray) {
      std::size_t fixed_size = 0;
      check_status(ref.ops->size(ref, &fixed_size));
      if (size != fixed_size) {
        throw std::invalid_argument("descriptor fixed array has incorrect length");
      }
    } else {
      check_resize_storage(ref, size, accounted, task.maximum);
#ifdef BUILD_TESTING
      observation::record(observation::Event::kResize);
#endif
      check_status(ref.ops->resize(ref, size));
      accounted = root_storage(root, task.descriptor);
      if (accounted > task.maximum) {
        throw std::invalid_argument("actual capacity exceeds max_storage_bytes");
      }
    }
    if (ref.ops->kind == FieldKind::kString) {
      BufferSpan span;
      check_status(ref.ops->buffer(ref, &span));
      if (size) {std::memcpy(span.data, field.text.data(), size);}
    } else {
      for (std::size_t i = 0; i < size; ++i) {
        FieldRef element;
        check_status(ref.ops->child(ref, i, &element));
        check_status(element.ops->write(element, field.elements[i]));
      }
    }
  }
  if (root_storage(root, task.descriptor) > task.maximum) {
    throw std::invalid_argument("actual capacity exceeds max_storage_bytes");
  }
}
}  // namespace

PublisherWorkerResult publish_fields(
  PublisherWorker & worker, std::uintptr_t publisher_id, const TypeDescriptor & descriptor,
  std::size_t maximum, const PublishPlan & plan)
{
  if (plan.root != descriptor.ops->root) {
    throw std::invalid_argument("descriptor plan belongs to another schema");
  }
  Task task{descriptor, maximum, plan};
  return worker.publish_root(publisher_id, fill, &task);
}
}  // namespace rclpy_hermos::types
