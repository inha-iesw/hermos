#pragma once

#include <cstdint>

#include "owner.hpp"

namespace rclpy_hermos::session
{
// The version is part of the exported symbol. Raise it whenever Session changes: a caller and a
// library from different builds then fail to link instead of calling through the wrong layout.
// The unversioned symbol returned a reference without a vtable.
inline namespace v2
{
/**
 * @brief Join or start this process's Hermos session.
 *
 * Starts Hermos without taking over logging. Opening the device is not part of it: the preloaded
 * heaphook does that at process start. Create an hermos::Node per user while holding the reference.
 *
 * @param[in] domain_id ROS domain the user needs.
 * @throws std::runtime_error as described by Owner::acquire().
 */
__attribute__((visibility("default")))
Reference acquire_native(std::uint32_t domain_id);
}  // namespace v2
}  // namespace rclpy_hermos::session
