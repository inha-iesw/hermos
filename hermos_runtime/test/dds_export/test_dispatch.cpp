#include "dispatch.hpp"

#include <gtest/gtest.h>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp/serialization.hpp>
#include <std_msgs/msg/string.hpp>
#include <chrono>
#include <stdexcept>

using namespace hermos_dds_export;
using namespace std::chrono_literals;

class Dispatch : public ::testing::Test
{
protected:
  void SetUp() override
  {
    context = std::make_shared<rclcpp::Context>();
    context->init(0, nullptr);
    node = std::make_shared<rclcpp::Node>("export_dispatch_test",
      rclcpp::NodeOptions().context(context));
    timer = node->create_wall_timer(100ms, []() {});
  }

  void TearDown() override
  {
    if (context->is_valid()) {context->shutdown("test finished");}
  }

  void enqueue()
  {
    auto serialized = std::make_unique<rclcpp::SerializedMessage>();
    std_msgs::msg::String message;
    message.data = "test payload";
    rclcpp::Serialization<std_msgs::msg::String>().serialize_message(&message, serialized.get());
    pending.push(std::move(serialized));
  }

  rclcpp::Context::SharedPtr context;
  rclcpp::Node::SharedPtr node;
  rclcpp::TimerBase::SharedPtr timer;
  SerializedQueue pending{4};
  DispatchCounts counts;
};

TEST_F(Dispatch, CountsOnlySuccessfulPublishes)
{
  auto publisher = node->create_generic_publisher("/export/test", "std_msgs/msg/String", 4);
  enqueue();
  dispatch_next(pending, counts, *timer, *context,
    [&](const rclcpp::SerializedMessage & message) {publisher->publish(message);});
  EXPECT_EQ(counts.published, 1U);
  EXPECT_EQ(counts.discarded_shutdown, 0U);
  EXPECT_EQ(pending.size(), 0U);
}

TEST_F(Dispatch, ShutdownDuringPublishDiscardsWithoutReportingSuccess)
{
  auto publisher = node->create_generic_publisher("/export/test", "std_msgs/msg/String", 4);
  enqueue();
  enqueue();
  EXPECT_NO_THROW(dispatch_next(pending, counts, *timer, *context,
    [&](const rclcpp::SerializedMessage & message) {
      context->shutdown("signal race");
      publisher->publish(message);
    }));
  EXPECT_EQ(counts.published, 0U);
  EXPECT_EQ(counts.discarded_shutdown, 1U);
  EXPECT_EQ(pending.size(), 1U);
  counts.discarded_shutdown += pending.clear();
  EXPECT_EQ(counts.discarded_shutdown, 2U);
}

TEST_F(Dispatch, LiveContextRclFailurePropagates)
{
  enqueue();
  EXPECT_THROW(dispatch_next(pending, counts, *timer, *context,
    [](const rclcpp::SerializedMessage &) {
      rcl_error_state_t state{};
      throw rclcpp::exceptions::RCLError(RCL_RET_ERROR, &state, "publish failed");
    }), rclcpp::exceptions::RCLError);
  EXPECT_EQ(counts.published, 0U);
  EXPECT_EQ(counts.discarded_shutdown, 0U);
}

TEST_F(Dispatch, UnrelatedFailurePropagatesDuringShutdown)
{
  enqueue();
  context->shutdown("signal race");
  EXPECT_THROW(dispatch_next(pending, counts, *timer, *context,
    [](const rclcpp::SerializedMessage &) {throw std::runtime_error("serialization failure");}),
    std::runtime_error);
  EXPECT_EQ(counts.published, 0U);
  EXPECT_EQ(counts.discarded_shutdown, 0U);
}

TEST_F(Dispatch, EmptyQueueDoesNotPublish)
{
  dispatch_next(pending, counts, *timer, *context,
    [](const rclcpp::SerializedMessage &) {FAIL() << "empty queue called publisher";});
  EXPECT_EQ(counts.published, 0U);
  EXPECT_EQ(counts.discarded_shutdown, 0U);
}
