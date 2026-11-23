#pragma once

#include "queue.hpp"
#include <rclcpp/context.hpp>
#include <rclcpp/exceptions.hpp>
#include <rclcpp/timer.hpp>

namespace hermos_dds_export
{
struct DispatchCounts
{
  uint64_t published = 0;
  uint64_t discarded_shutdown = 0;
};

// The timer owns the rate policy. The callable publishes one owned serialized message.
// Only context-shutdown RCL errors are normal stops; live-context failures propagate.
template<typename Publish>
void dispatch_next(
  SerializedQueue & pending, DispatchCounts & counts, rclcpp::TimerBase & timer,
  const rclcpp::Context & context, Publish publish)
{
  // rcl_timer_call can leave an expired deadline on exact-period lateness.
  // Sample before publishing: publication time must not add an idle period.
  const bool expired = timer.time_until_trigger() <= std::chrono::nanoseconds::zero();
  auto message = pending.take();
  if (message) {
    try {
      publish(*message);
      ++counts.published;
    } catch (const rclcpp::exceptions::RCLError &) {
      if (context.is_valid()) {throw;}
      ++counts.discarded_shutdown;
    }
  }
  if (expired) {timer.reset();}
}
}  // namespace hermos_dds_export
