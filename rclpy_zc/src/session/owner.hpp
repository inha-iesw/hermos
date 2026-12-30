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
  /**
   * @brief Start the global state. On an exception nothing may stay open.
   * @return lifetime() of the state this call started, assigned together with the start. 0 if
   * someone else started a state and has not closed it, even if it stopped. That one is untouched.
   */
  virtual std::uint64_t open() = 0;
  /**
   * @brief Close the state if it is still the given lifetime, checking and closing in one step.
   * @param[in] lifetime Nonzero value returned by open(). A lifetime that replaced it is untouched.
   */
  virtual void close(std::uint64_t lifetime) noexcept = 0;
  /** @brief Report the global state, whoever started it. */
  virtual State state() const = 0;
  /** @brief Identify the open or stopped lifetime, whoever started it. 0 when closed. */
  virtual std::uint64_t lifetime() const noexcept = 0;
  /** @brief Return the only ROS domain this process can share data in. */
  virtual std::uint32_t domain_id() const = 0;
};

/** @brief One opened lifetime, shared by everyone who holds a Reference to it. */
class Session
{
public:
  virtual ~Session() = default;
  /**
   * @brief Check that new work may start. Call before each new loan.
   *
   * Stopping does not affect loans and aliases that already exist. They may still be published,
   * cancelled or released.
   *
   * @throws std::runtime_error if this lifetime was stopped, shut down or replaced.
   */
  virtual void require_running() const = 0;
};

/**
 * @brief Reference to an open session. The last release closes it, unless someone else already
 * shut that lifetime down.
 *
 * A user stops new work by dropping its own reference. Every loan or alias it handed out keeps
 * another copy, so the session outlives them regardless of the order in which users close.
 */
using Reference = std::shared_ptr<const Session>;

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
   * started the state and has not closed it, or the shared session was stopped or shut down
   * underneath its users.
   * @throws Any exception raised by Backend::open(). The next call may try again.
   */
  Reference acquire(std::uint32_t domain_id);

private:
  struct Token;

  Backend & backend_;
  std::mutex mutex_;
  std::condition_variable closed_;
  std::weak_ptr<const Token> session_;
  bool open_{false};
};
}  // namespace rclpy_hermos::session
