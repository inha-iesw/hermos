// V-23 without a device: the real Hermos lifetime when someone outside the shared session owns it.
#include "session/native.hpp"
#include "sigint.hpp"

#include <dlfcn.h>
#include <gtest/gtest.h>
#include <rcl/logging.h>
#include <rcpputils/scope_exit.hpp>
#include <rcutils/logging.h>

#include <chrono>
#include <cstdlib>
#include <functional>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>

#include "hermos/hermos.hpp"
#include "hermos/hermos_utils.hpp"

namespace
{
std::function<void()> after_nothing_is_open;
}  // namespace

// Replaces the library's version to run a test step right after it reported that nothing is open.
bool hermos::shutdown_required()
{
  const bool required = lifetime_id() != 0;
  if (!required && after_nothing_is_open) {std::exchange(after_nothing_is_open, {})();}
  return required;
}

namespace
{
namespace session = rclpy_hermos::session;
using session_test::has_sigint_handler;
using session_test::sigint_action;

std::string failure(const std::uint32_t domain = hermos::get_ros_domain_id())
{
  try {
    (void)session::acquire_native(domain);
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
}

std::string refusal(const session::Reference & reference)
{
  try {
    reference->require_running();
  } catch (const std::runtime_error & error) {
    return error.what();
  }
  return "";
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

class NativeOwner : public ::testing::TestWithParam<bool>
{
protected:
  void TearDown() override
  {
    if (hermos::shutdown_required()) {hermos::shutdown();}
  }
};
}  // namespace

TEST_P(NativeOwner, SignalledExternalSessionKeepsItsHandlerAndLogging)
{
  const auto original = sigint_action();
  hermos::InitOptions options;
  options.configure_logging = GetParam();
  hermos::init(0, nullptr, options);
  ASSERT_FALSE(has_sigint_handler(original));
  const auto installed = sigint_action();
  const auto logging = rcutils_logging_get_output_handler();
  ASSERT_EQ(GetParam(), logging == rcl_logging_multiple_output_handler);
  ASSERT_TRUE(stopped_by_signal());

  // The external owner has not shut down yet, so nobody else may take over its lifetime.
  EXPECT_NE(std::string::npos, failure().find("outside"));
  EXPECT_FALSE(hermos::ok());
  EXPECT_TRUE(has_sigint_handler(installed));
  EXPECT_EQ(logging, rcutils_logging_get_output_handler());

  hermos::shutdown();
  EXPECT_TRUE(has_sigint_handler(original));
  auto reference = session::acquire_native(hermos::get_ros_domain_id());
  EXPECT_TRUE(hermos::ok());
  reference.reset();
  EXPECT_FALSE(hermos::ok());
  EXPECT_TRUE(has_sigint_handler(original));
}

TEST(NativeOwnerSignal, SharedSessionReopensAfterItsLastUserLeaves)
{
  const auto original = sigint_action();
  auto reference = session::acquire_native(hermos::get_ros_domain_id());
  ASSERT_FALSE(has_sigint_handler(original));
  const auto installed = sigint_action();
  EXPECT_EQ("", refusal(reference));
  ASSERT_TRUE(stopped_by_signal());
  EXPECT_NE(std::string::npos, failure().find("stopped"));
  EXPECT_NE(std::string::npos, refusal(reference).find("stopped"));
  EXPECT_TRUE(has_sigint_handler(installed));
  reference.reset();
  EXPECT_TRUE(has_sigint_handler(original));
  reference = session::acquire_native(hermos::get_ros_domain_id());
  EXPECT_TRUE(hermos::ok());
  EXPECT_EQ("", refusal(reference));
}

TEST(NativeOwnerSignal, RestoresIgnoredAndCustomHandlers)
{
  const auto original = sigint_action();
  RCPPUTILS_SCOPE_EXIT({sigaction(SIGINT, &original, nullptr);});
  for (auto handler : {SIG_IGN, +[](int) {}}) {
    struct sigaction action {};
    action.sa_handler = handler;
    sigemptyset(&action.sa_mask);
    ASSERT_EQ(sigaction(SIGINT, &action, nullptr), 0);
    auto reference = session::acquire_native(hermos::get_ros_domain_id());
    ASSERT_FALSE(has_sigint_handler(action));
    ASSERT_TRUE(stopped_by_signal());
    reference.reset();
    EXPECT_TRUE(has_sigint_handler(action));
  }
}

TEST(NativeOwnerDomain, ChangedEnvironmentDoesNotMoveTheProcessToAnotherDomain)
{
  const char * original = std::getenv("ROS_DOMAIN_ID");
  const std::string saved = original ? original : "";
  const auto domain = hermos::get_ros_domain_id();
  auto reference = session::acquire_native(domain);

  setenv("ROS_DOMAIN_ID", std::to_string(domain + 1).c_str(), 1);
  const auto refused = failure(domain + 1);
  const auto joined = failure(domain);
  original ? setenv("ROS_DOMAIN_ID", saved.c_str(), 1) : unsetenv("ROS_DOMAIN_ID");

  EXPECT_NE(std::string::npos, refused.find("ROS domain")) << refused;
  EXPECT_EQ("", joined);
}

TEST(NativeOwnerLifetime, ReplacementStartedOutsideSurvivesTheOldReferences)
{
  const auto original = sigint_action();
  auto reference = session::acquire_native(hermos::get_ros_domain_id());
  hermos::shutdown();
  hermos::InitOptions options;
  options.configure_logging = false;
  hermos::init(0, nullptr, options);
  RCPPUTILS_SCOPE_EXIT({if (hermos::shutdown_required()) {hermos::shutdown();}});
  const auto installed = sigint_action();
  EXPECT_FALSE(has_sigint_handler(original));

  EXPECT_NE(std::string::npos, failure().find("shut down outside"));
  EXPECT_NE(std::string::npos, refusal(reference).find("shut down outside"));
  reference.reset();
  EXPECT_TRUE(hermos::ok());
  EXPECT_TRUE(has_sigint_handler(installed));
  hermos::shutdown();
  EXPECT_TRUE(has_sigint_handler(original));
}

TEST(NativeOwnerRace, ExternalSessionSignalledDuringAcquireKeepsItsHandlerAndLogging)
{
  const auto original = sigint_action();
  std::uint64_t external = 0;
  after_nothing_is_open = [&]() {
      hermos::init(0, nullptr);
      external = hermos::lifetime_id();
      EXPECT_TRUE(stopped_by_signal());
    };
  RCPPUTILS_SCOPE_EXIT({
    after_nothing_is_open = {};
    if (hermos::shutdown_required()) {hermos::shutdown();}
  });

  EXPECT_NE(std::string::npos, failure().find("outside"));
  ASSERT_NE(0u, external);
  EXPECT_EQ(external, hermos::lifetime_id());
  EXPECT_FALSE(hermos::ok());
  EXPECT_FALSE(has_sigint_handler(original));
  EXPECT_EQ(rcl_logging_multiple_output_handler, rcutils_logging_get_output_handler());

  hermos::shutdown();
  EXPECT_TRUE(has_sigint_handler(original));
  EXPECT_EQ("", failure());
}

TEST(NativeOwnerRace, ReleaseNeverClosesASessionThatReplacedItsOwn)
{
  const auto original = sigint_action();
  RCPPUTILS_SCOPE_EXIT({if (hermos::shutdown_required()) {hermos::shutdown();}});
  for (int i = 0; i < 500; ++i) {
    auto reference = session::acquire_native(hermos::get_ros_domain_id());
    std::thread user([&]() {reference.reset();});
    hermos::InitOptions options;
    options.configure_logging = false;
    hermos::shutdown();
    hermos::init(0, nullptr, options);
    const auto external = hermos::lifetime_id();
    user.join();
    ASSERT_NE(0u, external) << "round " << i;
    ASSERT_EQ(external, hermos::lifetime_id()) << "round " << i;
    ASSERT_TRUE(hermos::ok()) << "round " << i;
    ASSERT_FALSE(has_sigint_handler(original)) << "round " << i;
    hermos::shutdown();
  }
  EXPECT_TRUE(has_sigint_handler(original));
}

TEST(NativeOwnerAbi, CallersOfTheOldReferenceLayoutCannotLink)
{
  EXPECT_NE(nullptr, dlsym(RTLD_DEFAULT, "_ZN12rclpy_hermos7session2v214acquire_nativeEj"));
  EXPECT_EQ(nullptr, dlsym(RTLD_DEFAULT, "_ZN12rclpy_hermos7session14acquire_nativeEj"));
}

INSTANTIATE_TEST_SUITE_P(OwnsLogging, NativeOwner, ::testing::Bool());
