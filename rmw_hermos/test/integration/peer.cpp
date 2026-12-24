// Public ROS 2 APIs only. The same binary runs with either middleware.
#include <chrono>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

#include "rclcpp/rclcpp.hpp"
#include "rclcpp_action/rclcpp_action.hpp"
#include "rmw/rmw.h"
#include "sensor_msgs/msg/image.hpp"
#include "std_msgs/msg/string.hpp"
#include "std_msgs/msg/u_int64.hpp"
#include "std_srvs/srv/set_bool.hpp"
#include "tf2_msgs/action/lookup_transform.hpp"

using namespace std::chrono_literals;

namespace
{
template<typename T>
auto echo(rclcpp::Node & node, const std::string & name)
{
  auto pub = node.create_publisher<T>(name + "/out", 10);
  return node.create_subscription<T>(
    name + "/in", 10,
    [pub](const T & message, const rclcpp::MessageInfo & info) {
      const auto & gid = info.get_rmw_message_info().publisher_gid;
      if (gid.implementation_identifier != rmw_get_implementation_identifier()) {
        throw std::runtime_error("foreign publisher GID in message info");
      }
      pub->publish(message);
    });
}
}  // namespace

int main(int argc, char ** argv)
{
  using String = std_msgs::msg::String;
  using Service = std_srvs::srv::SetBool;
  using Action = tf2_msgs::action::LookupTransform;
  using Goal = rclcpp_action::ServerGoalHandle<Action>;

  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("wp8_peer");
  node->declare_parameter("test_number", 0);
  auto fixed = echo<std_msgs::msg::UInt64>(*node, "fixed");
  auto text = echo<String>(*node, "text");
  auto image = echo<sensor_msgs::msg::Image>(*node, "image");
  auto raw_pub = node->create_generic_publisher("raw/out", "std_msgs/msg/String", 10);
  auto raw = node->create_generic_subscription(
    "raw/in", "std_msgs/msg/String", 10,
    [raw_pub](std::shared_ptr<rclcpp::SerializedMessage> msg) {raw_pub->publish(*msg);});
  auto incompatible = node->create_publisher<String>("best_effort", rclcpp::QoS(1).best_effort());

  auto service = node->create_service<Service>(
    "toggle",
    [](const Service::Request::SharedPtr request, Service::Response::SharedPtr response) {
      response->success = request->data;
      response->message = request->data ? "enabled" : "disabled";
    });

  // A cancellable goal sends feedback until the client explicitly cancels.
  // A regular goal succeeds immediately. No TF infrastructure is involved.
  std::shared_ptr<Goal> pending;
  auto server = rclcpp_action::create_server<Action>(
    node, "lookup",
    [](const auto &, const auto &) {return rclcpp_action::GoalResponse::ACCEPT_AND_EXECUTE;},
    [](const auto &) {return rclcpp_action::CancelResponse::ACCEPT;},
    [&pending](const std::shared_ptr<Goal> & goal) {
      if (goal->get_goal()->advanced) {
        pending = goal;
      } else {
        auto result = std::make_shared<Action::Result>();
        result->transform.child_frame_id = goal->get_goal()->source_frame;
        goal->succeed(result);
      }
    });
  // Announce readiness from spin. A node can be discovered while the rest
  // of its services and action server are still under construction.
  bool ready = false;
  auto timer = node->create_wall_timer(
    20ms, [&pending, &ready]() {
      if (!ready) {
        std::cout << rmw_get_implementation_identifier() << std::endl;
        ready = true;
      }
      if (pending && pending->is_canceling()) {
        pending->canceled(std::make_shared<Action::Result>());
        pending.reset();
      } else if (pending) {
        pending->publish_feedback(std::make_shared<Action::Feedback>());
      }
    });

  rclcpp::spin(node);
  rclcpp::shutdown();
  return 0;
}
