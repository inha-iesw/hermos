// V-23 without a device: a stopped session hands out no new loan but takes back the old one.
// The real RuntimeCore, worker and Hermos session run here. Only the kernel module is simulated.
#include "publisher/observation.hpp"
#include "types/publish_plan.hpp"
#include "types/root.hpp"

#include <dlfcn.h>
#include <gtest/gtest.h>
#include <rcpputils/scope_exit.hpp>
#include <sys/syscall.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <csignal>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <functional>
#include <future>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <tuple>
#include <utility>

#include "hermos/hermos.hpp"
#include "rclpy_hermos/runtime.hpp"
#include "rclpy_hermos/types/adapter.hpp"
#include "rclpy_hermos/types/native_factory.hpp"
#include "rclpy_hermos_msgs/msg/shared_buffer.hpp"

namespace
{
std::atomic_int published{0};
// Runs once on the thread that set it, right after that thread checked a running session.
thread_local std::function<void()> after_session_check;
}  // namespace

extern "C" int ioctl(int fd, unsigned long request, ...) noexcept
{
  using namespace hermos;  // The request macros name their argument types unqualified.
  va_list args;
  va_start(args, request);
  void * raw = va_arg(args, void *);
  va_end(args);
  if (_IOC_TYPE(request) != 0xA6) {
    return static_cast<int>(syscall(SYS_ioctl, fd, request, raw));
  }
  if (request == HERMOS_ADD_PUBLISHER_CMD) {
    auto * out = static_cast<ioctl_add_publisher_args *>(raw);
    out->ret_id = 1;
    std::strcpy(out->ret_mq_topic_name, "/0123456789abcdef0123456789abcdef-0000000000000001");
    return 0;
  }
  if (request == HERMOS_PUBLISH_MSG_CMD) {
    auto * message = static_cast<ioctl_publish_msg_args *>(raw);
    const auto address = message->msg_virtual_address;
    *message = {};
    // Nobody subscribes, so the publisher may free the message at once.
    message->ret_released_num = 1;
    message->ret_released_addrs[0] = address;
    ++published;
    return 0;
  }
  if (request == HERMOS_REMOVE_PUBLISHER_CMD) {return 0;}
  ADD_FAILURE() << "Unexpected ioctl request " << request;
  return -1;
}

namespace hermos
{
void validate_ld_preload() {}

// The last thing a session check reads.
uint64_t lifetime_id()
{
  static const auto original = reinterpret_cast<uint64_t (*)()>(
    dlsym(RTLD_NEXT, "_ZN6hermos11lifetime_idEv"));
  const auto id = original();
  if (after_session_check) {std::exchange(after_session_check, {})();}
  return id;
}
}  // namespace hermos

namespace
{
namespace types = rclpy_hermos::types;
using Message = rclpy_hermos_msgs::msg::SharedBuffer;
using rclpy_hermos::PublisherWorkerError;
using rclpy_hermos::RuntimeCore;
constexpr char kType[] = "session_test/msg/Value";
constexpr std::size_t kLimit = 4096;

const types::FieldOps & root_ops()
{
  static const types::FieldMember members[]{{"sequence", types::scalar_ops<std::uint64_t>(),
    [](void * object) noexcept -> void * {return &static_cast<Message *>(object)->sequence;}}};
  static const auto ops = types::message_ops<Message>(members, 1);
  return ops;
}

void register_type()
{
  static const types::TypeOps ops{
    &root_ops(), &types::create_endpoint<Message>, &types::create_subscription_endpoint<Message>};
  const std::string digest(64, 'a');
  types::register_provider(
    {types::ADAPTER_ABI_VERSION, "session_test", "session_test._plugin",
      types::compiled_abi_tag(), digest,
      {{kType, digest, "[]", sizeof(Message), alignof(Message), &ops}}}, digest);
}

// Keep the type registry out of /dev/shm and the bridge out of the test.
class Isolated : public ::testing::Environment
{
public:
  void SetUp() override
  {
    char path[] = "/tmp/rclpy_hermos_runtime_stop_XXXXXX";
    ASSERT_NE(nullptr, mkdtemp(path));
    directory_ = path;
    setenv("HERMOS_TMPFS_DIR", path, 1);
    setenv("HERMOS_BRIDGE_MODE", "off", 1);
    register_type();
  }
  void TearDown() override {std::filesystem::remove_all(directory_);}

private:
  std::filesystem::path directory_;
};
const auto * const isolated = ::testing::AddGlobalTestEnvironment(new Isolated);

std::string refusal(const std::function<void()> & request)
{
  try {
    request();
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
}

void start_outside()
{
  hermos::InitOptions options;
  options.configure_logging = false;
  hermos::init(0, nullptr, options);
}

enum class Stop {kSignal, kShutdown, kReplaced};
enum class Loan {kBuffer, kTyped};

void stop(const Stop how)
{
  if (how == Stop::kSignal) {
    raise(SIGINT);
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (hermos::ok() && std::chrono::steady_clock::now() < deadline) {
      std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    ASSERT_FALSE(hermos::ok());
    return;
  }
  hermos::shutdown();
  if (how == Stop::kReplaced) {start_outside();}
}

class RuntimeStop : public ::testing::TestWithParam<std::tuple<Stop, Loan, bool>> {};
}  // namespace

TEST_P(RuntimeStop, RefusesNewLoansAndTakesBackTheOldOne)
{
  const auto [how, kind, publish] = GetParam();
  RCPPUTILS_SCOPE_EXIT({if (hermos::shutdown_required()) {hermos::shutdown();}});
  rclpy_hermos::observation::reset();
  const auto commands = [] {return rclpy_hermos::observation::snapshot().submissions;};
  const types::PublishPlan plan{&root_ops(), {}};

  auto runtime = RuntimeCore::create("runtime_stop");
  auto buffer = runtime->create_publisher("/runtime_stop/buffer", 1, kLimit);
  auto typed = runtime->create_typed_publisher(kType, "/runtime_stop/typed", 1, kLimit);
  published = 0;
  typed->publish_fields(plan);
  ASSERT_EQ(1, published);

  std::shared_ptr<rclpy_hermos::LoanState> loan;
  std::shared_ptr<types::RootOwner> root;
  if (kind == Loan::kBuffer) {loan = buffer->borrow(16);} else {root = typed->borrow_message();}
  stop(how);

  const std::string reason = how == Stop::kSignal ? "stopped" : "shut down outside";
  const auto expect_refused = [&] {
      const auto before = commands();
      for (const auto & request : std::initializer_list<std::function<void()>>{
          [&] {(void)buffer->borrow(16);},
          [&] {(void)typed->borrow_message();},
          [&] {typed->publish_fields(plan);}})
      {
        const auto message = refusal(request);
        EXPECT_NE(std::string::npos, message.find(reason)) << message;
      }
      EXPECT_EQ(before, commands());  // Nothing reached the worker, so nothing was allocated.
    };
  expect_refused();

  if (loan) {
    const auto result = publish ? buffer->publish(loan) : buffer->cancel(loan, false);
    EXPECT_EQ(rclpy_hermos::LoanError::kNone, result.loan_error);
    EXPECT_EQ(PublisherWorkerError::kNone, result.worker_error);
  } else {
    publish ? root->publish(typed->publisher_id()) : root->cancel(typed->publisher_id(), false);
  }
  EXPECT_EQ(publish ? 2 : 1, published);
  expect_refused();  // Also when no other loan keeps the worker busy.

  loan.reset();
  root.reset();
  EXPECT_EQ(PublisherWorkerError::kNone, buffer->close().error);
  EXPECT_EQ(PublisherWorkerError::kNone, typed->close().error);
  EXPECT_EQ(PublisherWorkerError::kNone, runtime->close().error);
  EXPECT_EQ(how == Stop::kReplaced, hermos::ok());
  if (how == Stop::kReplaced) {hermos::shutdown();}

  // A later session lends again.
  runtime = RuntimeCore::create("runtime_stop");
  buffer = runtime->create_publisher("/runtime_stop/buffer", 1, kLimit);
  loan = buffer->borrow(16);
  EXPECT_EQ(rclpy_hermos::LoanError::kNone, buffer->cancel(loan, false).loan_error);
}

std::string case_name(const ::testing::TestParamInfo<RuntimeStop::ParamType> & info)
{
  const auto [how, kind, publish] = info.param;
  return std::string(
    how == Stop::kSignal ? "Signal" : how == Stop::kShutdown ? "Shutdown" : "Replaced") +
         (kind == Loan::kBuffer ? "Buffer" : "Typed") + (publish ? "Publish" : "Cancel");
}

INSTANTIATE_TEST_SUITE_P(
  EveryStop, RuntimeStop, ::testing::Combine(
    ::testing::Values(Stop::kSignal, Stop::kShutdown, Stop::kReplaced),
    ::testing::Values(Loan::kBuffer, Loan::kTyped), ::testing::Bool()), case_name);

enum class Request {kBuffer, kTyped, kFields};
class RuntimeStopRace : public ::testing::TestWithParam<Request> {};

// The request sees a running session while another loan is out. The session then stops, and only
// after that does the other loan come back and free the worker.
TEST_P(RuntimeStopRace, SlotFreedAfterTheStopIsNotLentAgain)
{
  rclpy_hermos::observation::reset();
  auto runtime = RuntimeCore::create("runtime_stop");
  auto buffer = runtime->create_publisher("/runtime_stop/buffer", 1, kLimit);
  auto typed = runtime->create_typed_publisher(kType, "/runtime_stop/typed", 1, kLimit);
  const types::PublishPlan plan{&root_ops(), {}};
  published = 0;
  auto loan = buffer->borrow(16);
  const auto before = rclpy_hermos::observation::snapshot().submissions;

  std::promise<void> checked, returned;
  std::string message;
  std::thread user([&] {
      after_session_check = [&] {
          checked.set_value();
          // Times out when the check already excludes the other loan's return.
          (void)returned.get_future().wait_for(std::chrono::milliseconds(200));
        };
      message = refusal([&] {
          switch (GetParam()) {
            case Request::kBuffer: (void)buffer->borrow(16); break;
            case Request::kTyped: (void)typed->borrow_message(); break;
            case Request::kFields: typed->publish_fields(plan); break;
          }
        });
    });
  EXPECT_EQ(
    std::future_status::ready, checked.get_future().wait_for(std::chrono::seconds(5)));
  stop(Stop::kSignal);
  EXPECT_EQ(rclpy_hermos::LoanError::kNone, buffer->cancel(loan, false).loan_error);
  returned.set_value();
  user.join();

  EXPECT_NE("", message);
  EXPECT_EQ(0, published);
  EXPECT_EQ(before + 1, rclpy_hermos::observation::snapshot().submissions);  // The cancel.
}

INSTANTIATE_TEST_SUITE_P(
  EveryRequest, RuntimeStopRace,
  ::testing::Values(Request::kBuffer, Request::kTyped, Request::kFields),
  [](const auto & info) {
    return std::string(
      info.param == Request::kBuffer ? "Buffer" :
      info.param == Request::kTyped ? "Typed" : "Fields");
  });
