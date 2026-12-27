// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "view.hpp"
#include "lease_root.hpp"

namespace fanout_rx
{
inline bool read_view(PyObject * owner, View * out) noexcept
{
  namespace py = pybind11;
  using namespace rclpy_hermos::types;
  try {
    if (!py::isinstance<RootLeaseOwner>(py::handle(owner))) {
      throw std::invalid_argument("expected an immutable CPU lease owner");
    }
    const auto & root = py::cast<const RootLeaseOwner &>(py::handle(owner));
    // The generated provider pins its operations for process lifetime. The
    // transitive digest fixes field order, scalar union arms and buffer types.
    static const auto descriptor = registered_type("rclpy_hermos_gpu_msgs/msg/GpuTensor");
    if (descriptor.schema_digest !=
      "3a8c9c05badebe6bd6e9a68b8477bf49f5a645dd1757ae069c37437c5acc759b" ||
      root.info({}, 0).ops != descriptor.ops->root)
    {
      throw std::invalid_argument("expected the registered GpuTensor lease schema");
    }
    auto scalar = [&](const FieldPath & path) {return root.read(path, 0).unsigned_integer;};
    const auto path = root.buffer({0, 0}, 0);
    const auto event = root.buffer({0, 1}, 0);
    const auto shape = root.buffer({4}, 0);
    const auto strides = root.buffer({5}, 0);
    if (path.item_size != 1 || event.size != 64 || event.item_size != 1 ||
      shape.item_size != sizeof(std::int64_t) || strides.item_size != sizeof(std::int64_t))
    {
      throw std::invalid_argument("inconsistent GpuTensor buffer sizes");
    }
    out->path = static_cast<const char *>(path.data);
    out->path_length = path.size;
    out->event = static_cast<const std::uint8_t *>(event.data);
    out->publisher = scalar({0, 2});
    out->device = scalar({0, 3});
    out->block = scalar({0, 4});
    out->uid = scalar({0, 5});
    out->bytes = scalar({0, 6});
    out->code = scalar({1});
    out->bits = scalar({2});
    out->lanes = scalar({3});
    out->shape = static_cast<const std::int64_t *>(shape.data);
    out->rank = shape.size;
    out->strides = static_cast<const std::int64_t *>(strides.data);
    out->stride_count = strides.size;
    out->offset = scalar({6});
    out->allocation = scalar({7});
    return true;
  } catch (py::error_already_set & error) {
    error.restore();
  } catch (const std::bad_alloc &) {
    PyErr_NoMemory();
  } catch (const std::exception & error) {
    PyErr_SetString(PyExc_ValueError, error.what());
  } catch (...) {
    PyErr_SetString(PyExc_RuntimeError, "GPU descriptor read failed");
  }
  return false;
}
}  // namespace fanout_rx
