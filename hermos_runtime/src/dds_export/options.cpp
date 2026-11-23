#include "options.hpp"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <limits>
#include <regex>
#include <set>
#include <stdexcept>

namespace hermos_dds_export
{
Options parse_options(
  const std::vector<std::string> & arguments, const std::vector<std::string> & allowed_types)
{
  Options result;
  std::set<std::string> seen;
  for (size_t index = 0; index < arguments.size(); index += 2) {
    const auto & name = arguments[index];
    if (index + 1 == arguments.size() || !seen.insert(name).second) {
      throw std::invalid_argument("missing value or repeated option: " + name);
    }
    const auto & value = arguments[index + 1];
    if (name == "--input-topic") {
      result.input_topic = value;
    } else if (name == "--output-topic") {
      result.output_topic = value;
    } else if (name == "--type") {
      result.type = value;
    } else if (name == "--queue-depth") {
      const auto parsed = std::from_chars(value.data(), value.data() + value.size(), result.depth);
      if (parsed.ec != std::errc{} || parsed.ptr != value.data() + value.size() || !result.depth) {
        throw std::invalid_argument("queue depth must be a positive uint32");
      }
    } else if (name == "--max-rate") {
      size_t end = 0;
      try {
        result.max_rate = std::stod(value, &end);
      } catch (const std::exception &) {
        throw std::invalid_argument("max rate must be a finite positive number");
      }
      if (end != value.size()) {throw std::invalid_argument("invalid max rate");}
    } else if (name == "--reliability") {
      if (value == "best_effort") {result.reliability = rclcpp::ReliabilityPolicy::BestEffort;}
      else if (value == "reliable") {result.reliability = rclcpp::ReliabilityPolicy::Reliable;}
      else {throw std::invalid_argument("unsupported reliability; select best_effort or reliable");}
    } else if (name == "--durability") {
      if (value == "volatile") {result.durability = rclcpp::DurabilityPolicy::Volatile;}
      else if (value == "transient_local") {result.durability = rclcpp::DurabilityPolicy::TransientLocal;}
      else {throw std::invalid_argument("unsupported durability; select volatile or transient_local");}
    } else {
      throw std::invalid_argument("unknown option: " + name);
    }
  }
  const std::regex topic("(/[A-Za-z_][A-Za-z0-9_]*)+");
  if (!std::regex_match(result.input_topic, topic) ||
    !std::regex_match(result.output_topic, topic) || result.input_topic == result.output_topic)
  {
    throw std::invalid_argument("input/output must be distinct fully qualified ROS topics");
  }
  if (std::find(allowed_types.begin(), allowed_types.end(), result.type) == allowed_types.end()) {
    throw std::invalid_argument("type was not enabled when this exporter was generated");
  }
  const long double period = std::ceil(1000000000.L / result.max_rate);
  if (!std::isfinite(result.max_rate) || result.max_rate <= 0 || period < 1 ||
    period > static_cast<long double>(std::numeric_limits<int64_t>::max()))
  {
    throw std::invalid_argument("max rate must have a finite positive nanosecond period");
  }
  result.period = std::chrono::nanoseconds(static_cast<int64_t>(period));
  return result;
}
}  // namespace hermos_dds_export
