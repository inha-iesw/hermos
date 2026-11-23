#include "options.hpp"
#include "dispatch.hpp"
#include "queue.hpp"

#include <gtest/gtest.h>
#include <rclcpp/clock.hpp>
#include <rclcpp/timer.hpp>
#include <chrono>
#include <memory>

using namespace hermos_dds_export;
using namespace std::chrono_literals;

namespace
{
std::vector<std::string> arguments()
{
  return {"--input-topic", "/native/image", "--output-topic", "/debug/image",
    "--type", "sensor_msgs/msg/Image"};
}

std::unique_ptr<rclcpp::SerializedMessage> message(uint8_t value)
{
  auto result = std::make_unique<rclcpp::SerializedMessage>(1);
  auto & bytes = result->get_rcl_serialized_message();
  bytes.buffer[0] = value;
  bytes.buffer_length = 1;
  return result;
}
}  // namespace

TEST(Options, RejectsInvalidSettingsBeforeEndpointCreation)
{
  for (const auto & extra : std::vector<std::vector<std::string>>{
      {"--queue-depth", "0"}, {"--queue-depth", "-1"}, {"--queue-depth", "2x"},
      {"--max-rate", "0"}, {"--max-rate", "nan"}, {"--max-rate", "inf"},
      {"--max-rate", "1x"}, {"--reliability", "system_default"},
      {"--durability", "unknown"}, {"--queue", "4"}})
  {
    SCOPED_TRACE(::testing::PrintToString(extra));
    auto args = arguments();
    args.insert(args.end(), extra.begin(), extra.end());
    EXPECT_THROW(parse_options(args, {"sensor_msgs/msg/Image"}), std::invalid_argument);
  }
}

TEST(Options, RejectsUnknownTypeAndSameOrInvalidTopic)
{
  EXPECT_THROW(parse_options(arguments(), {"std_msgs/msg/String"}), std::invalid_argument);
  for (const auto index : {1, 3}) {
    SCOPED_TRACE(index);
    for (const auto & topic : {"relative", "/bad//topic", "/native/image/", "/1bad"}) {
      SCOPED_TRACE(topic);
      auto args = arguments();
      args[index] = topic;
      EXPECT_THROW(parse_options(args, {"sensor_msgs/msg/Image"}), std::invalid_argument);
    }
  }
  auto args = arguments();
  args[3] = args[1];
  EXPECT_THROW(parse_options(args, {"sensor_msgs/msg/Image"}), std::invalid_argument);
}

TEST(Options, PreservesDocumentedDefaults)
{
  const auto options = parse_options(arguments(), {"sensor_msgs/msg/Image"});
  EXPECT_EQ(options.input_topic, "/native/image");
  EXPECT_EQ(options.output_topic, "/debug/image");
  EXPECT_EQ(options.type, "sensor_msgs/msg/Image");
  EXPECT_EQ(options.depth, 4U);
  EXPECT_DOUBLE_EQ(options.max_rate, 30.0);
  EXPECT_EQ(options.period, 33333334ns);
  EXPECT_EQ(options.reliability, rclcpp::ReliabilityPolicy::BestEffort);
  EXPECT_EQ(options.durability, rclcpp::DurabilityPolicy::Volatile);
}

TEST(Options, PreservesExplicitOutputQosAndRate)
{
  auto args = arguments();
  args.insert(args.end(), {"--queue-depth", "2", "--max-rate", "2.5",
    "--reliability", "reliable", "--durability", "transient_local"});
  const auto options = parse_options(args, {"sensor_msgs/msg/Image"});
  EXPECT_EQ(options.input_topic, "/native/image");
  EXPECT_EQ(options.output_topic, "/debug/image");
  EXPECT_EQ(options.type, "sensor_msgs/msg/Image");
  EXPECT_DOUBLE_EQ(options.max_rate, 2.5);
  EXPECT_EQ(options.depth, 2U);
  EXPECT_EQ(options.period, 400ms);
  EXPECT_EQ(options.reliability, rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(options.durability, rclcpp::DurabilityPolicy::TransientLocal);
}

TEST(Queue, DropsOldestAndKeepsFifoOrder)
{
  SerializedQueue queue(2);
  queue.push(message(10));
  queue.push(message(20));
  queue.push(message(30));
  EXPECT_EQ(queue.size(), 2U);
  EXPECT_EQ(queue.dropped(), 1U);
  auto first = queue.take();
  ASSERT_TRUE(first);
  EXPECT_EQ(first->get_rcl_serialized_message().buffer[0], 20);
  auto second = queue.take();
  ASSERT_TRUE(second);
  EXPECT_EQ(second->get_rcl_serialized_message().buffer[0], 30);
  EXPECT_FALSE(queue.take());
}

TEST(Queue, ShutdownDiscardsPendingBytes)
{
  SerializedQueue queue(2);
  queue.push(message(1));
  queue.push(message(2));
  EXPECT_EQ(queue.clear(), 2U);
  EXPECT_EQ(queue.size(), 0U);
  EXPECT_FALSE(queue.take());
}

TEST(Queue, TimerJitterDoesNotSkipMessagesOrCatchUpWithABurst)
{
  auto context = std::make_shared<rclcpp::Context>();
  context->init(0, nullptr);
  auto clock = std::make_shared<rclcpp::Clock>(RCL_ROS_TIME);
  ASSERT_EQ(rcl_enable_ros_time_override(clock->get_clock_handle()), RCL_RET_OK);
  ASSERT_EQ(rcl_set_ros_time_override(clock->get_clock_handle(), 1000000000), RCL_RET_OK);
  SerializedQueue queue(4);
  for (uint8_t value : {1, 2, 3, 4}) {queue.push(message(value));}
  std::vector<uint8_t> sent;
  DispatchCounts counts;
  auto callback = [&](rclcpp::TimerBase & timer) {
      dispatch_next(queue, counts, timer, *context,
        [&](const rclcpp::SerializedMessage & item) {
          sent.push_back(item.get_rcl_serialized_message().buffer[0]);
        });
    };
  rclcpp::GenericTimer<decltype(callback)> timer(clock, 100ms, std::move(callback), context);
  // First callback is late; the next deadline stays at 1200 ms, not 1201 ms.
  for (const int64_t now : {1101000000, 1200000000, 1500000000}) {
    SCOPED_TRACE(now);
    ASSERT_EQ(rcl_set_ros_time_override(clock->get_clock_handle(), now), RCL_RET_OK);
    ASSERT_TRUE(timer.is_ready());
    ASSERT_TRUE(timer.call());
    timer.execute_callback();
    EXPECT_FALSE(timer.is_ready()) << timer.time_until_trigger().count();
  }
  EXPECT_EQ(sent, (std::vector<uint8_t>{1, 2, 3}));
  EXPECT_EQ(counts.published, 3U);
  EXPECT_EQ(queue.size(), 1U);
  EXPECT_EQ(queue.dropped(), 0U);
  context->shutdown("test finished");
}

TEST(Queue, PublishOverrunDoesNotAddAnIdlePeriod)
{
  auto context = std::make_shared<rclcpp::Context>();
  context->init(0, nullptr);
  auto clock = std::make_shared<rclcpp::Clock>(RCL_ROS_TIME);
  ASSERT_EQ(rcl_enable_ros_time_override(clock->get_clock_handle()), RCL_RET_OK);
  ASSERT_EQ(rcl_set_ros_time_override(clock->get_clock_handle(), 1000000000), RCL_RET_OK);
  SerializedQueue queue(4);
  queue.push(message(1));
  queue.push(message(2));
  DispatchCounts counts;
  auto callback = [&](rclcpp::TimerBase & source_timer) {
      dispatch_next(queue, counts, source_timer, *context,
        [&](const rclcpp::SerializedMessage &) {
          // Execution starts 1 ms late; publication itself takes less than P.
          EXPECT_EQ(rcl_set_ros_time_override(clock->get_clock_handle(), 1200500000), RCL_RET_OK);
        });
    };
  rclcpp::GenericTimer<decltype(callback)> timer(clock, 100ms, std::move(callback), context);
  ASSERT_EQ(rcl_set_ros_time_override(clock->get_clock_handle(), 1101000000), RCL_RET_OK);
  ASSERT_TRUE(timer.call());
  timer.execute_callback();
  EXPECT_EQ(counts.published, 1U);
  ASSERT_TRUE(timer.is_ready());
  // Consume one elapsed slot, then return to the original future deadline.
  ASSERT_TRUE(timer.call());
  timer.execute_callback();
  EXPECT_EQ(counts.published, 2U);
  EXPECT_EQ(queue.size(), 0U);
  EXPECT_EQ(timer.time_until_trigger(), 99500us);
  EXPECT_FALSE(timer.is_ready());
  context->shutdown("test finished");
}
