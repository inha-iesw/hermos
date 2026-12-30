// Copyright 2026 rclpy zerocopy maintainers
//
// Licensed under the Apache License, Version 2.0 (the "License");
// you may not use this file except in compliance with the License.
// You may obtain a copy of the License at
//
//     http://www.apache.org/licenses/LICENSE-2.0
//
// Unless required by applicable law or agreed to in writing, software
// distributed under the License is distributed on an "AS IS" BASIS,
// WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
// See the License for the specific language governing permissions and
// limitations under the License.

#include "queue.hpp"

#include <chrono>
#include <stdexcept>
#include <utility>

namespace rclpy_hermos
{
SubscriberQueue::SubscriberQueue(
  const std::size_t max_count, const std::size_t max_bytes,
  const std::size_t max_message_bytes)
: max_count_(max_count), max_bytes_(max_bytes),
  max_message_bytes_(max_message_bytes ? max_message_bytes : max_bytes),
  budget_(std::make_shared<SubscriberBudget>())
{
  if (max_count == 0 || max_bytes == 0) {
    throw std::invalid_argument("subscriber count and byte limits must be positive");
  }
  if (max_message_bytes_ > max_bytes_) {
    throw std::invalid_argument("max_message_bytes must not exceed max_retained_bytes");
  }
}

SubscriberQueue::~SubscriberQueue() {clear();}

bool SubscriberQueue::push(ReceivedBuffer buffer)
{
  auto owner = std::make_shared<LeaseBufferOwner>(std::move(buffer), budget_);
  std::lock_guard<std::mutex> lock(budget_->mutex);
  auto & stats = budget_->stats;
  ++stats.received_total;
  if (!accepting_) {return false;}
  const auto size = owner->buffer().size;
  if (size > max_message_bytes_) {
    ++stats.dropped_oversize;
    return false;
  }
  const bool typed = static_cast<bool>(owner->buffer().descriptor);
  if (stats.outstanding_leases == max_count_) {
    if (typed) {++stats.dropped_count_full;} else {++stats.dropped_outstanding;}
    return false;
  }
  // Subtraction avoids overflow even for a limit of SIZE_MAX.
  if (size > max_bytes_ - budget_->retained_bytes) {
    if (typed) {++stats.dropped_bytes_full;} else {++stats.dropped_outstanding;}
    return false;
  }
  // Transfer the only reference before unlocking: a consumer may finish before push returns.
  queue_.push_back(std::move(owner));
  queue_.back()->reserved_ = true;
  ++stats.queued_leases;
  ++stats.outstanding_leases;
  budget_->retained_bytes += size;
  if (typed) {stats.outstanding_accounted_bytes += size;} else {
    stats.outstanding_payload_bytes += size;
  }
  if (!armed_) {
    armed_ = true;
    notify_locked();
  }
  return true;
}

std::shared_ptr<LeaseState> SubscriberQueue::take(std::shared_ptr<void> keepalive)
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  auto & stats = budget_->stats;
  if (stats.queued_leases == 0) {return nullptr;}
  // Allocate before popping so allocation failure leaves the queued owner intact.
  auto lease = std::make_shared<LeaseState>(queue_.front());
  guard_pending_ = false;  // One take acknowledges the entire dispatch batch.
  queue_.front()->keepalive_ = std::move(keepalive);
  queue_.pop_front();
  --stats.queued_leases;
  ++stats.delivered_total;
  return lease;
}

void SubscriberQueue::notify_locked() noexcept
{
  // Typed subscriptions already recover missed triggers in their rclpy Waitable.
  guard_pending_ = !queue_.front()->buffer().descriptor;
  ++generation_;
  wake_.notify_one();
}

std::uint64_t SubscriberQueue::wait_for_wake(const std::uint64_t generation)
{
  std::unique_lock<std::mutex> lock(budget_->mutex);
  const auto ready = [&]() {
      return notifications_stopped_ || failure_ || generation_ != generation;
    };
  // A guard trigger can be lost while the executor rebuilds its wait set. Retry only
  // while this batch has not started. Idle queues and active callbacks never poll.
  while (!ready()) {
    if (!guard_pending_) {
      wake_.wait(lock, ready);
    } else if (!wake_.wait_for(lock, std::chrono::milliseconds(100), ready) && guard_pending_) {
      return generation_;
    }
  }
  if (notifications_stopped_) {return 0;}
  if (failure_) {std::rethrow_exception(failure_);}
  return generation_;
}

void SubscriberQueue::finish_dispatch() noexcept
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  armed_ = budget_->stats.queued_leases != 0;
  if (armed_ && accepting_) {
    notify_locked();
  }
}

void SubscriberQueue::fail(std::exception_ptr failure) noexcept
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  accepting_ = false;
  if (!failure_) {failure_ = std::move(failure);}
  wake_.notify_all();
}

void SubscriberQueue::stop_admission() noexcept
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  accepting_ = false;
  notifications_stopped_ = true;
  wake_.notify_all();
}

void SubscriberQueue::rethrow_failure() const
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  if (failure_) {std::rethrow_exception(failure_);}
}

void SubscriberQueue::clear() noexcept
{
  for (;; ) {
    std::shared_ptr<LeaseBufferOwner> released;
    {
      std::lock_guard<std::mutex> lock(budget_->mutex);
      if (budget_->stats.queued_leases == 0) {return;}
      guard_pending_ = false;
      released = std::move(queue_.front());
      queue_.pop_front();
      --budget_->stats.queued_leases;
    }
  }
}

SubscriberStats SubscriberQueue::stats() const noexcept
{
  std::lock_guard<std::mutex> lock(budget_->mutex);
  return budget_->stats;
}

bool SubscriberQueue::drain_for_close() noexcept
{
  stop_admission();
  clear();
  return stats().outstanding_leases == 0;
}
}  // namespace rclpy_hermos
