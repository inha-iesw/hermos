#pragma once

#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>

namespace rclpy_hermos::session
{
/** @brief Where a process-global lifetime stands, whoever started it. */
enum class State
{
  kClosed,   ///< Nothing is open, so a new lifetime may start.
  kRunning,  ///< Open and usable.
  kStopped,  ///< Unusable, for example after a signal, but its owner has not closed it yet.
};

/** @brief Process-global state that must be opened and closed exactly once per lifetime. */
class Backend
{
public:
  virtual ~Backend() = default;
  /** @brief Start the global state. On an exception nothing may stay open. */
  virtual void open() = 0;
  /** @brief Stop the state started by the last successful open(). */
  virtual void close() noexcept = 0;
  /** @brief Report the global state, whoever started it. */
  virtual State state() const = 0;
  /** @brief Return the only ROS domain this process can share data in. */
  virtual std::uint32_t domain_id() const = 0;
};

/**
 * @brief Reference to an open session. The last release closes it.
 *
 * A user stops new work by dropping its own reference. Every loan or alias it handed out keeps
 * another copy, so the session outlives them regardless of the order in which users close.
 */
using Reference = std::shared_ptr<const void>;

/**
 * @brief Share one Backend lifetime between independent users in a process.
 *
 * Users own their nodes and endpoints and must destroy them before their reference.
 * The owner must outlive every reference it returned.
 */
class Owner
{
public:
  /** @param[in] backend Borrowed for the owner's lifetime. */
  explicit Owner(Backend & backend) : backend_(backend) {}

  Owner(const Owner &) = delete;
  Owner & operator=(const Owner &) = delete;

  /**
   * @brief Join the open session, or open one.
   *
   * Waits for a close in progress on another thread, so open and close never overlap.
   * Must not be called from Backend::open() or Backend::close().
   *
   * @param[in] domain_id ROS domain the user needs.
   * @throws std::runtime_error if the domain differs from the process domain, someone else
   * started the state and has not closed it, or the shared session was stopped underneath its users.
   * @throws Any exception raised by Backend::open(). The next call may try again.
   */
  Reference acquire(std::uint32_t domain_id);

private:
  struct Token;

  Backend & backend_;
  std::mutex mutex_;
  std::condition_variable closed_;
  std::weak_ptr<const void> session_;
  bool open_{false};
};
}  // namespace rclpy_hermos::session
