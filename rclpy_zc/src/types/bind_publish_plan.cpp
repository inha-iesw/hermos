// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#include "bind_publish_plan.hpp"
#include "scalar_conversion.hpp"

namespace py = pybind11;
namespace rclpy_hermos::types
{
namespace
{
void prepare(
  const FieldOps * ops, py::handle input, std::vector<std::size_t> & path, PublishPlan & plan)
{
  if (ops->kind == FieldKind::kMessage) {
    if (!PyDict_Check(input.ptr())) {throw py::type_error("descriptor message requires dict");}
    auto values = py::reinterpret_borrow<py::dict>(input);
    if (values.size() != ops->member_count) {
      throw py::value_error("descriptor fields do not match the installed schema");
    }
    for (std::size_t i = 0; i < ops->member_count; ++i) {
      const auto & member = ops->members[i];
      const py::str name(member.name);
      if (!values.contains(name)) {
        throw py::value_error("descriptor fields do not match the installed schema");
      }
      path.push_back(i);
      prepare(member.ops, values[name], path, plan);
      path.pop_back();
    }
    return;
  }
  PreparedField field;
  field.path = path;
  if (ops->kind == FieldKind::kScalar) {
    field.scalar = scalar_value(*ops, input);
  } else if (ops->kind == FieldKind::kString) {
    if (!PyUnicode_Check(input.ptr())) {throw py::type_error("descriptor string requires str");}
    field.text = py::cast<std::string>(input);
  } else if ((ops->kind == FieldKind::kArray || ops->kind == FieldKind::kSequence) &&
    ops->element && ops->element->kind == FieldKind::kScalar)
  {
    if (!PyList_Check(input.ptr()) && !PyTuple_Check(input.ptr())) {
      throw py::type_error("descriptor scalar container requires list or tuple");
    }
    auto values = py::reinterpret_borrow<py::sequence>(input);
    if (ops->kind == FieldKind::kSequence && values.size() > ops->bound) {
      throw py::value_error("container bound exceeded");
    }
    field.elements.reserve(values.size());
    for (auto value : values) {field.elements.push_back(scalar_value(*ops->element, value));}
  } else {
    throw UnsupportedOperation("descriptor batch requires scalar containers and UTF-8 strings");
  }
  plan.fields.push_back(std::move(field));
}
}  // namespace

PublishPlan prepare_publish_fields(const FieldOps * root, py::handle input)
{
  PublishPlan result{root, {}};
  std::vector<std::size_t> path;
  prepare(root, input, path, result);
  return result;
}
}  // namespace rclpy_hermos::types
