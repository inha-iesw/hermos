#include "owner.hpp"

#include <stdexcept>
#include <string>

namespace rclpy_hermos::session
{
struct Owner::Token final : Session
{
  explicit Token(Owner & value) : owner(value) {}
  ~Token()
  {
    if (lifetime == 0) {return;}
    // open_ stays set until close() returns. acquire() therefore waits without the lock
    // being held across a backend that joins its own threads.
    owner.backend_.close(lifetime);
    // Notify under the lock: a waiter may destroy the owner as soon as it can proceed.
    std::lock_guard<std::mutex> lock(owner.mutex_);
    owner.open_ = false;
    owner.closed_.notify_all();
  }

  void require_running() const override
  {
    // Read the state first. IDs are never reused, so if the ID is still ours, the state was too.
    const auto state = owner.backend_.state();
    if (owner.backend_.lifetime() != lifetime) {
      throw std::runtime_error("the shared Hermos session was shut down outside its users");
    }
    if (state != State::kRunning) {
      throw std::runtime_error("the shared Hermos session was stopped, for example by a signal");
    }
  }

  Owner & owner;
  std::uint64_t lifetime{0};  // 0 until opened.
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
  std::shared_ptr<const Token> live;
  std::unique_lock<std::mutex> lock(mutex_);
  while (open_) {
    live = session_.lock();
    if (live) {
      live->require_running();
      return live;
    }
    closed_.wait(lock);
  }
  // A stopped state still belongs to whoever started it, so opening here would later close theirs.
  if (backend_.state() != State::kClosed) {
    throw std::runtime_error("Hermos was initialized outside the shared session");
  }
  token->lifetime = backend_.open();
  if (token->lifetime == 0) {
    throw std::runtime_error("Hermos was initialized outside the shared session");
  }
  open_ = true;
  session_ = token;
  // It may already have been stopped. The lock is then released before the token, which cleans up.
  token->require_running();
  return token;
}
}  // namespace rclpy_hermos::session
