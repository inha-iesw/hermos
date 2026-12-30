// V-23 without a device: who opens and closes the process-global session, and how often.
#include "session/owner.hpp"

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdlib>
#include <functional>
#include <future>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

using rclpy_hermos::session::Backend;
using rclpy_hermos::session::Owner;
using rclpy_hermos::session::Reference;
using rclpy_hermos::session::State;

namespace
{
constexpr std::uint32_t kDomain = 7;

class CountingBackend final : public Backend
{
public:
  std::uint64_t open() override
  {
    ++attempts;
    if (overlapping.exchange(true)) {++overlaps;}
    if (fail_next) {
      fail_next = false;
      overlapping = false;
      throw std::runtime_error("injected open failure");
    }
    if (before_start) {before_start();}
    if (held) {
      overlapping = false;
      return 0;
    }
    ++opens;
    start();
    const auto id = current.load();
    if (after_start) {after_start();}
    return id;
  }
  void close(const std::uint64_t lifetime) noexcept override
  {
    // Take the gate before signalling, so only the first close waits on it.
    if (const auto gate = std::exchange(before_close, {}); gate.valid()) {
      closing.set_value();
      gate.wait();
    }
    if (this->lifetime() != lifetime) {return;}
    ++closes;
    running = held = false;
    overlapping = false;
  }
  State state() const override
  {
    if (on_state) {on_state();}
    return running ? State::kRunning : held ? State::kStopped : State::kClosed;
  }
  std::uint64_t lifetime() const noexcept override {return held ? current.load() : 0;}
  std::uint32_t domain_id() const override {return kDomain;}
  void start()
  {
    ++current;
    running = held = true;
  }
  void stop_outside()
  {
    running = held = false;
    overlapping = false;
  }

  std::atomic_int attempts{0}, opens{0}, closes{0}, overlaps{0};
  std::atomic<std::uint64_t> current{0};
  std::atomic_bool running{false}, held{false}, overlapping{false};
  std::function<void()> on_state, before_start, after_start;
  bool fail_next{false};
  std::promise<void> closing;
  std::shared_future<void> before_close;
};

std::string failure(Owner & owner, const std::uint32_t domain = kDomain)
{
  try {
    (void)owner.acquire(domain);
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
}

// Fail instead of hanging when nobody ever ends the lifetime that acquire() waits for.
Reference acquire_without_waiting(Owner & owner)
{
  auto acquired = std::async(std::launch::async, [&]() {return owner.acquire(kDomain);});
  if (acquired.wait_for(std::chrono::seconds(5)) != std::future_status::ready) {
    std::cerr << "acquire() waits for a lifetime that already ended" << std::endl;
    std::abort();  // The stuck thread cannot be joined.
  }
  return acquired.get();
}

std::string refusal(const Reference & session)
{
  try {
    session->require_running();
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
}

class SessionOwner : public ::testing::Test
{
protected:
  CountingBackend backend;
  Owner owner{backend};
};
}  // namespace

TEST_F(SessionOwner, NothingOpensBeforeTheFirstRequest)
{
  EXPECT_EQ(0, backend.attempts);
}

TEST_F(SessionOwner, EitherUserMayCloseFirst)
{
  for (const bool first_closes_first : {true, false}) {
    const int before = backend.opens;
    auto a = owner.acquire(kDomain);
    auto b = owner.acquire(kDomain);
    EXPECT_EQ(before + 1, backend.opens);
    (first_closes_first ? a : b).reset();
    EXPECT_TRUE(backend.running);
    EXPECT_EQ(before, backend.closes);
    (first_closes_first ? b : a).reset();
    EXPECT_FALSE(backend.running);
    EXPECT_EQ(before + 1, backend.closes);
  }
}

TEST_F(SessionOwner, LoanOutlivesEveryUser)
{
  auto a = owner.acquire(kDomain);
  auto b = owner.acquire(kDomain);
  Reference loan = a;
  a.reset();
  b.reset();
  EXPECT_EQ(0, backend.closes);
  loan.reset();
  EXPECT_EQ(1, backend.closes);
}

TEST_F(SessionOwner, FailedOpenIsNotClosedAndCanBeRetried)
{
  backend.fail_next = true;
  EXPECT_EQ("injected open failure", failure(owner));
  EXPECT_EQ(0, backend.closes);
  auto a = owner.acquire(kDomain);
  EXPECT_EQ(2, backend.attempts);
  EXPECT_EQ(1, backend.opens);
  a.reset();
  EXPECT_EQ(1, backend.closes);
}

TEST_F(SessionOwner, RejectedUserLeavesTheOtherRunning)
{
  auto a = owner.acquire(kDomain);
  EXPECT_NE(std::string::npos, failure(owner, kDomain + 1).find("domain 8"));
  EXPECT_TRUE(backend.running);
  EXPECT_EQ(1, backend.opens);
  EXPECT_EQ(0, backend.closes);
}

TEST_F(SessionOwner, ExternalSessionIsRejectedAndNeverClosed)
{
  backend.running = true;
  EXPECT_NE(std::string::npos, failure(owner).find("outside"));
  EXPECT_TRUE(backend.running);
  EXPECT_EQ(0, backend.attempts);
  EXPECT_EQ(0, backend.closes);
}

TEST_F(SessionOwner, StoppedExternalSessionIsRejectedUntilItsOwnerReleasesIt)
{
  backend.held = true;  // Started outside, then invalidated by a signal.
  EXPECT_NE(std::string::npos, failure(owner).find("outside"));
  EXPECT_EQ(0, backend.attempts);
  EXPECT_EQ(0, backend.closes);
  backend.held = false;
  auto a = owner.acquire(kDomain);
  EXPECT_EQ(1, backend.opens);
}

TEST_F(SessionOwner, ReplacedLifetimeTakesNoNewUserAndIsNeverClosed)
{
  auto a = owner.acquire(kDomain);
  backend.running = backend.held = false;  // Someone else shuts the state down.
  EXPECT_NE(std::string::npos, failure(owner).find("shut down outside"));
  backend.start();  // They start their own lifetime while a is still held.
  EXPECT_NE(std::string::npos, failure(owner).find("shut down outside"));
  a.reset();
  EXPECT_TRUE(backend.running);
  EXPECT_EQ(0, backend.closes);
  EXPECT_NE(std::string::npos, failure(owner).find("outside the shared session"));

  backend.running = backend.held = false;
  a = owner.acquire(kDomain);
  EXPECT_EQ(2, backend.opens);
  a.reset();
  EXPECT_EQ(1, backend.closes);
}

TEST_F(SessionOwner, ShutdownBeforeOpenReturnsIsRefusedAndCanBeRetried)
{
  backend.after_start = [&]() {backend.stop_outside();};
  EXPECT_NE(std::string::npos, failure(owner).find("shut down outside"));
  EXPECT_EQ(0, backend.closes);
  backend.after_start = {};
  auto a = acquire_without_waiting(owner);
  EXPECT_EQ("", refusal(a));
  EXPECT_EQ(2, backend.opens);
  a.reset();
  EXPECT_EQ(1, backend.closes);
}

TEST_F(SessionOwner, ReplacementBeforeOpenReturnsIsRefusedAndNeverClosed)
{
  backend.after_start = [&]() {
      backend.stop_outside();
      backend.start();
    };
  EXPECT_NE(std::string::npos, failure(owner).find("shut down outside"));
  EXPECT_TRUE(backend.running);
  EXPECT_EQ(0, backend.closes);
  backend.after_start = {};
  EXPECT_NE(std::string::npos, failure(owner).find("outside the shared session"));
  backend.stop_outside();
  EXPECT_EQ("", refusal(acquire_without_waiting(owner)));
}

TEST_F(SessionOwner, StartedOutsideDuringOpenIsRefusedAndNeverClosed)
{
  backend.before_start = [&]() {backend.start();};
  EXPECT_NE(std::string::npos, failure(owner).find("outside the shared session"));
  EXPECT_TRUE(backend.running);
  EXPECT_EQ(0, backend.opens);
  EXPECT_EQ(0, backend.closes);
  backend.before_start = {};
  backend.stop_outside();
  EXPECT_EQ("", refusal(acquire_without_waiting(owner)));
}

TEST_F(SessionOwner, SignalBeforeOpenReturnsClosesTheSessionAndCanBeRetried)
{
  backend.after_start = [&]() {backend.running = false;};
  EXPECT_NE(std::string::npos, failure(owner).find("stopped"));
  EXPECT_EQ(1, backend.closes);
  backend.after_start = {};
  EXPECT_EQ("", refusal(acquire_without_waiting(owner)));
}

TEST_F(SessionOwner, StoppedLifetimeAllowsNoNewWorkButKeepsItsReferences)
{
  auto a = owner.acquire(kDomain);
  Reference loan = a;
  EXPECT_EQ("", refusal(a));
  backend.running = false;  // A signal.
  EXPECT_NE(std::string::npos, refusal(a).find("stopped"));
  a.reset();
  EXPECT_EQ(0, backend.closes);
  backend.stop_outside();
  EXPECT_NE(std::string::npos, refusal(loan).find("shut down outside"));
  backend.start();  // Someone else's lifetime does not revive ours.
  EXPECT_NE(std::string::npos, refusal(loan).find("shut down outside"));
}

TEST_F(SessionOwner, FailedStateCheckMayReleaseTheLastReference)
{
  auto a = owner.acquire(kDomain);
  // The only other reference disappears while the check runs, and then the check fails.
  backend.on_state = [&]() {
      a.reset();
      throw std::runtime_error("injected state failure");
    };
  auto refused = std::async(std::launch::async, [&]() {return failure(owner);});
  if (refused.wait_for(std::chrono::seconds(5)) != std::future_status::ready) {
    std::cerr << "acquire() deadlocked on its own reference" << std::endl;
    std::abort();  // The stuck thread cannot be joined.
  }
  EXPECT_EQ("injected state failure", refused.get());
  EXPECT_EQ(1, backend.closes);
  backend.on_state = {};
  a = owner.acquire(kDomain);
  EXPECT_EQ(2, backend.opens);
}

TEST_F(SessionOwner, StoppedSessionTakesNoNewUserUntilItIsReleased)
{
  auto a = owner.acquire(kDomain);
  backend.running = false;  // A signal invalidates the state but does not release it.
  EXPECT_NE(std::string::npos, failure(owner).find("stopped"));
  EXPECT_EQ(0, backend.closes);
  a.reset();
  EXPECT_EQ(1, backend.closes);
  a = owner.acquire(kDomain);
  EXPECT_EQ(2, backend.opens);
}

TEST_F(SessionOwner, ReopeningWaitsForTheCloseInProgress)
{
  std::promise<void> release;
  backend.before_close = release.get_future().share();
  auto a = owner.acquire(kDomain);
  std::thread closer([&]() {a.reset();});
  backend.closing.get_future().wait();

  auto reopened = std::async(std::launch::async, [&]() {return owner.acquire(kDomain);});
  EXPECT_EQ(std::future_status::timeout, reopened.wait_for(std::chrono::milliseconds(100)));
  EXPECT_EQ(1, backend.opens);
  release.set_value();
  closer.join();
  auto b = reopened.get();
  EXPECT_EQ(2, backend.opens);
  EXPECT_EQ(1, backend.closes);
  EXPECT_EQ(0, backend.overlaps);
}

TEST_F(SessionOwner, ConcurrentUsersNeverOverlapLifetimes)
{
  std::vector<std::thread> users;
  std::atomic_int inactive{0};
  for (int i = 0; i < 8; ++i) {
    users.emplace_back([&]() {
        for (int n = 0; n < 2000; ++n) {
          auto session = owner.acquire(kDomain);
          if (!backend.running) {++inactive;}
        }
      });
  }
  for (auto & user : users) {user.join();}
  EXPECT_EQ(0, inactive);
  EXPECT_EQ(0, backend.overlaps);
  EXPECT_EQ(backend.opens, backend.closes);
  EXPECT_GT(backend.opens, 1);
}
