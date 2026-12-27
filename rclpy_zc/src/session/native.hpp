#pragma once

#include <cstdint>

#include "owner.hpp"

namespace rclpy_hermos::session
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
Reference acquire_native(std::uint32_t domain_id);
}  // namespace rclpy_hermos::session
