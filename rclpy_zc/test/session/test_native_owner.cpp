// V-23 without a device: the real Hermos lifetime when someone outside the shared session owns it.
#include "session/native.hpp"

#include <gtest/gtest.h>
#include <rcl/logging.h>
#include <rcutils/logging.h>
#include <signal.h>

#include <chrono>
#include <stdexcept>
#include <string>
#include <thread>

#include "hermos/hermos.hpp"
#include "hermos/hermos_utils.hpp"

namespace
{
namespace session = rclpy_hermos::session;

std::string failure()
{
  try {
    (void)session::acquire_native(hermos::get_ros_domain_id());
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
}

bool handler_installed()
{
  struct sigaction action {};
  sigaction(SIGINT, nullptr, &action);
  return (action.sa_flags & SA_SIGINFO) || action.sa_handler != SIG_DFL;
}

bool stopped_by_signal()
{
  raise(SIGINT);
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
  while (hermos::ok() && std::chrono::steady_clock::now() < deadline) {
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
  return !hermos::ok();
}

class NativeOwner : public ::testing::TestWithParam<bool> {};
}  // namespace

TEST_P(NativeOwner, SignalledExternalSessionKeepsItsHandlerAndLogging)
{
  hermos::InitOptions options;
  options.configure_logging = GetParam();
  hermos::init(0, nullptr, options);
  const auto logging = rcutils_logging_get_output_handler();
  ASSERT_EQ(GetParam(), logging == rcl_logging_multiple_output_handler);
  ASSERT_TRUE(stopped_by_signal());

  // The external owner has not shut down yet, so nobody else may take over its lifetime.
  EXPECT_NE(std::string::npos, failure().find("outside"));
  EXPECT_FALSE(hermos::ok());
  EXPECT_TRUE(handler_installed());
  EXPECT_EQ(logging, rcutils_logging_get_output_handler());

  hermos::shutdown();
  EXPECT_FALSE(handler_installed());
  auto reference = session::acquire_native(hermos::get_ros_domain_id());
  EXPECT_TRUE(hermos::ok());
  reference.reset();
  EXPECT_FALSE(hermos::ok());
  EXPECT_FALSE(handler_installed());
}

TEST(NativeOwnerSignal, SharedSessionReopensAfterItsLastUserLeaves)
{
  auto reference = session::acquire_native(hermos::get_ros_domain_id());
  ASSERT_TRUE(stopped_by_signal());
  EXPECT_NE(std::string::npos, failure().find("stopped"));
  EXPECT_TRUE(handler_installed());
  reference.reset();
  EXPECT_FALSE(handler_installed());
  reference = session::acquire_native(hermos::get_ros_domain_id());
  EXPECT_TRUE(hermos::ok());
}

INSTANTIATE_TEST_SUITE_P(OwnsLogging, NativeOwner, ::testing::Bool());
