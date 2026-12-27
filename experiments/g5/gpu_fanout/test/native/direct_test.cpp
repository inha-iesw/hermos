// Host-only ownership and thread checks for the isolated publisher patch.
#include "rclpy_hermos/publisher_worker.hpp"

#include <gtest/gtest.h>
#include <chrono>
#include <future>
#include <thread>

using namespace rclpy_hermos;
namespace {
thread_local std::uint32_t borrowed{};
}
extern "C" std::uint32_t hermos_get_borrowed_publisher_num() {return borrowed;}

namespace {
struct Trace {
  std::thread::id created, loan, terminal, destroyed;
  unsigned cancels{}, publishes{};
  bool fail_borrow{}, fail_publish{};
};

class Endpoint final : public PublisherBackend {
public:
  explicit Endpoint(Trace & t) : trace(t) {trace.created = std::this_thread::get_id();}
  ~Endpoint() override {trace.destroyed = std::this_thread::get_id();}
  BorrowedStorage borrow(std::size_t) override {throw std::logic_error("not used");}
  void * borrow_root() override {
    ++borrowed;
    trace.loan = std::this_thread::get_id();
    if (trace.fail_borrow) throw std::bad_alloc();
    return &trace;
  }
  void publish() override {
    trace.terminal = std::this_thread::get_id();
    --borrowed;
    ++trace.publishes;
    if (trace.fail_publish) throw std::runtime_error("publish");
  }
  void cancel() noexcept override {
    trace.terminal = std::this_thread::get_id();
    --borrowed;
    ++trace.cancels;
  }
private:
  Trace & trace;
};

struct Factory : PublisherBackendFactory {
  explicit Factory(Trace & t) : trace(t) {}
  std::unique_ptr<PublisherBackend> create() override {return std::make_unique<Endpoint>(trace);}
  Trace & trace;
};

void fill(void * root, void *) {
  if (borrowed != 1 || static_cast<Trace *>(root)->loan != std::this_thread::get_id()) {
    throw std::runtime_error("wrong fill thread");
  }
}

using Error = PublisherWorkerError;
struct Fused : testing::Test {
  Trace trace;
  PublisherWorker worker;
  void SetUp() override {
    std::unique_ptr<PublisherBackendFactory> factory = std::make_unique<Factory>(trace);
    ASSERT_EQ(worker.add_publisher(7, factory).error, Error::kNone);
  }
  void TearDown() override {EXPECT_EQ(borrowed, 0U);}
};

TEST_F(Fused, SameEndpointChangesTransactionThreadOnly) {
  EXPECT_NE(trace.created, std::this_thread::get_id());
  for (bool direct : {false, true, false}) {
    ASSERT_EQ(worker.publish_root(7, fill, nullptr, direct).error, Error::kNone);
    EXPECT_EQ(trace.loan, direct ? std::this_thread::get_id() : trace.created);
    EXPECT_EQ(trace.terminal, trace.loan);
  }
  ASSERT_EQ(worker.remove_publisher(7).error, Error::kNone);
  EXPECT_EQ(trace.created, trace.destroyed);
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kNotFound);
  EXPECT_EQ(worker.stop().error, Error::kNone);
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kStopped);
}

TEST_F(Fused, FailuresCancelExactlyOnceBeforePublishAndRestoreHeapMode) {
  trace.fail_borrow = true;
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kOperationFailed);
  trace.fail_borrow = false;
  auto failure = [](void *, void *) {throw std::length_error("fill");};
  EXPECT_EQ(worker.publish_root(7, failure, nullptr, true).error, Error::kOperationFailed);
  EXPECT_EQ(trace.cancels, 2U);
  trace.fail_publish = true;
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kOperationFailed);
  EXPECT_EQ(trace.publishes, 1U);
  EXPECT_EQ(trace.cancels, 2U);
  trace.fail_publish = false;
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kNone);
}

TEST_F(Fused, RejectsOverlappingWorkerLoanOrNestedHeapScope) {
  ++borrowed;
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kBusy);
  --borrowed;
  const auto loan = worker.borrow_root(7);
  ASSERT_EQ(loan.error, Error::kNone);
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kBusy);
  EXPECT_EQ(worker.cancel(7, loan.generation).error, Error::kNone);
  EXPECT_EQ(worker.publish_root(7, fill, nullptr, true).error, Error::kNone);
}

TEST_F(Fused, RemoveWaitsForCallerTransaction) {
  struct Gate {std::promise<void> filling, resume;} gate;
  auto block = [](void *, void * state) {
    auto & gate = *static_cast<Gate *>(state);
    gate.filling.set_value();
    gate.resume.get_future().wait();
  };
  auto publish = std::async(std::launch::async, [&] {return worker.publish_root(7, block, &gate, true);});
  gate.filling.get_future().wait();
  auto close = std::async(std::launch::async, [&] {return worker.remove_publisher(7);});
  EXPECT_EQ(close.wait_for(std::chrono::milliseconds(10)), std::future_status::timeout);
  gate.resume.set_value();
  EXPECT_EQ(publish.get().error, Error::kNone);
  EXPECT_EQ(close.get().error, Error::kNone);
  EXPECT_EQ(trace.created, trace.destroyed);
  EXPECT_EQ(trace.loan, trace.terminal);
}
}  // namespace
