#pragma once

#include <rclcpp/qos.hpp>
#include <chrono>
#include <cstdint>
#include <string>
#include <vector>

namespace hermos_dds_export
{
// Private to the generated executable; no backend or plugin ABI is introduced.
struct Options
{
  std::string input_topic;
  std::string output_topic;
  std::string type;
  uint32_t depth = 4;
  double max_rate = 30;
  std::chrono::nanoseconds period;
  rclcpp::ReliabilityPolicy reliability = rclcpp::ReliabilityPolicy::BestEffort;
  rclcpp::DurabilityPolicy durability = rclcpp::DurabilityPolicy::Volatile;
};

Options parse_options(
  const std::vector<std::string> & arguments, const std::vector<std::string> & allowed_types);
}  // namespace hermos_dds_export
