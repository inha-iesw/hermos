// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <pybind11/pybind11.h>
#include "rclpy_hermos/types/operations.hpp"

namespace rclpy_hermos::types
{
inline ScalarValue scalar_value(const FieldOps & ops, pybind11::handle input)
{
  namespace py = pybind11;
  ScalarValue value{};
  switch (ops.scalar) {
    case ScalarKind::kBool:
      if (!PyBool_Check(input.ptr())) {throw py::type_error("boolean field requires bool");}
      value.boolean = input.ptr() == Py_True;
      break;
    case ScalarKind::kSigned:
    case ScalarKind::kUnsigned:
      if (!PyLong_Check(input.ptr()) || PyBool_Check(input.ptr())) {
        throw py::type_error("integer field requires int");
      }
      if (ops.scalar == ScalarKind::kSigned) {
        value.signed_integer = PyLong_AsLongLong(input.ptr());
      } else {
        value.unsigned_integer = PyLong_AsUnsignedLongLong(input.ptr());
      }
      if (PyErr_Occurred()) {
        PyErr_Clear();
        throw py::value_error("integer exceeds native range");
      }
      break;
    case ScalarKind::kFloat:
      if ((!PyFloat_Check(input.ptr()) && !PyLong_Check(input.ptr())) ||
        PyBool_Check(input.ptr()))
      {
        throw py::type_error("floating point field requires a number");
      }
      value.real = PyFloat_AsDouble(input.ptr());
      if (PyErr_Occurred()) {
        PyErr_Clear();
        throw py::value_error("floating point value exceeds native range");
      }
      break;
  }
  return value;
}
}  // namespace rclpy_hermos::types
