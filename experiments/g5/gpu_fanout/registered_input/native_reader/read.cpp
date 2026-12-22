// Private experiment. Copy small GpuTensor metadata only while the CPU lease is live.
#include "lease_root.hpp"
#include <pybind11/pybind11.h>
#include <stdexcept>
#include <string_view>

namespace py = pybind11;
namespace tc = rclpy_hermos::types;

namespace
{
py::object field(
  const tc::RootLeaseOwner & owner, tc::FieldPath & path, std::string_view name)
{
  // The immutable RootLeaseOwner checks structural generation zero on every access.
  const auto info = owner.info(path, 0);
  using Kind = tc::FieldKind;
  switch (info.ops->kind) {
    case Kind::kMessage: {
      if (!path.empty() && (path.size() != 1 || name != "core")) {break;}
      py::dict values;
      for (std::size_t i = 0; i < info.ops->member_count; ++i) {
        const auto * key = info.ops->members[i].name;
        path.push_back(i);
        values[key] = field(owner, path, key);
        path.pop_back();
      }
      return values;
    }
    case Kind::kString:
      if (name == "vmm_socket_path") {return py::str(owner.text_bytes(path, 0));}
      break;
    case Kind::kScalar:
      if (info.ops->scalar == tc::ScalarKind::kUnsigned) {
        return py::int_(owner.read(path, 0).unsigned_integer);
      }
      break;
    case Kind::kArray: {
      if (name != "event_handle" || info.size != 64) {break;}
      const auto bytes = owner.buffer(path, 0);
      if (bytes.item_size != 1 || bytes.size != 64) {break;}
      return py::list(py::bytes(static_cast<const char *>(bytes.data), bytes.size));
    }
    case Kind::kSequence: {
      if (name != "shape" && name != "strides") {break;}
      py::list values;
      for (std::size_t i = 0; i < info.size; ++i) {
        path.push_back(i);
        const auto * item = owner.info(path, 0).ops;
        if (item->kind != Kind::kScalar || item->scalar != tc::ScalarKind::kSigned ||
          item->item_size != sizeof(std::int64_t))
        {
          throw std::invalid_argument("GpuTensor shape and strides require signed int64");
        }
        values.append(py::int_(owner.read(path, 0).signed_integer));
        path.pop_back();
      }
      return values;
    }
    default:
      break;
  }
  throw std::invalid_argument("unexpected GpuTensor metadata");
}
}  // namespace

PYBIND11_MODULE(descriptor_reader, module)
{
  module.def("read", [](const tc::RootLeaseOwner & owner) {
      tc::FieldPath path;
      path.reserve(2);
      return field(owner, path, "");
    }, "Copy the received GpuTensor descriptor under the original immutable CPU lease.");
}
