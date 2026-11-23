#pragma once

#include <rclcpp/serialized_message.hpp>
#include <cstdint>
#include <deque>
#include <memory>

namespace hermos_dds_export
{
// One executor owns this bounded FIFO; the timer alone limits the output rate.
// Entries own serialized bytes, never native loans.
class SerializedQueue
{
  size_t capacity_;
  std::deque<std::unique_ptr<rclcpp::SerializedMessage>> pending_;
  uint64_t dropped_ = 0;

public:
  explicit SerializedQueue(size_t capacity)
  : capacity_(capacity) {}

  void push(std::unique_ptr<rclcpp::SerializedMessage> message)
  {
    if (pending_.size() == capacity_) {
      pending_.pop_front();
      ++dropped_;
    }
    pending_.push_back(std::move(message));
  }

  std::unique_ptr<rclcpp::SerializedMessage> take()
  {
    if (pending_.empty()) {return nullptr;}
    auto message = std::move(pending_.front());
    pending_.pop_front();
    return message;
  }

  size_t clear()
  {
    const auto size = pending_.size();
    pending_.clear();
    return size;
  }

  size_t size() const {return pending_.size();}
  uint64_t dropped() const {return dropped_;}
};
}  // namespace hermos_dds_export
