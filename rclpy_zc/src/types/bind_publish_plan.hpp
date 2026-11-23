// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <pybind11/pybind11.h>
#include "publish_plan.hpp"

namespace rclpy_hermos::types
{
PublishPlan prepare_publish_fields(const FieldOps * root, pybind11::handle input);
}  // namespace rclpy_hermos::types
