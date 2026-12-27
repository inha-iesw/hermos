#include "owner.hpp"

#include <stdexcept>
#include <string>

namespace rclpy_hermos::session
{
struct Owner::Token
{
  explicit Token(Owner & value) : owner(value) {}
  ~Token()
  {
    if (!opened) {return;}
    // open_ stays set until close() returns. acquire() therefore waits without the lock
    // being held across a backend that joins its own threads.
    owner.backend_.close();
    // Notify under the lock: a waiter may destroy the owner as soon as it can proceed.
    std::lock_guard<std::mutex> lock(owner.mutex_);
    owner.open_ = false;
    owner.closed_.notify_all();
  }

  Owner & owner;
  bool opened{false};
};

Reference Owner::acquire(const std::uint32_t domain_id)
{
  const auto process_domain = backend_.domain_id();
  if (domain_id != process_domain) {
    throw std::runtime_error(
      "Hermos session requested for ROS domain " + std::to_string(domain_id) +
      ", but this process shares data in domain " + std::to_string(process_domain));
  }
  // Allocate first: a failure after open() would have to close under the lock.
  auto token = std::make_shared<Token>(*this);
  // Declared before the lock: this may become the last reference, whose release takes the lock.
  Reference live;
  std::unique_lock<std::mutex> lock(mutex_);
  while (open_) {
    live = session_.lock();
    if (live) {
      if (backend_.state() != State::kRunning) {
        throw std::runtime_error("the shared Hermos session was stopped, for example by a signal");
      }
      return live;
    }
    closed_.wait(lock);
  }
  // A stopped state still belongs to whoever started it, so opening here would later close theirs.
  if (backend_.state() != State::kClosed) {
    throw std::runtime_error("Hermos was initialized outside the shared session");
  }
  backend_.open();
  token->opened = true;
  open_ = true;
  session_ = token;
  return token;
}
}  // namespace rclpy_hermos::session
