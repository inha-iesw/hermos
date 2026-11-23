#include "gateway.hpp"
#include "dispatch.hpp"
#include "options.hpp"
#include "queue.hpp"

#include <hermos/hermos.hpp>
#include <hermos/hermos_single_threaded_executor.hpp>
#include <hermos_runtime/supervision/registration.hpp>
#include <rclcpp/rclcpp.hpp>

#include <cstdlib>
#include <exception>
#include <iostream>
#include <stdexcept>

namespace hermos_dds_export
{
namespace
{
void export_messages(const Options & options)
{
  const auto node = std::make_shared<rclcpp::Node>("hermos_dds_export");
  const auto input = node->get_node_topics_interface()->resolve_topic_name(options.input_topic);
  const auto output = node->get_node_topics_interface()->resolve_topic_name(options.output_topic);
  if (input == output) {throw std::invalid_argument("remapped input and output must differ");}

  auto qos = rclcpp::QoS(options.depth);
  qos.reliability(options.reliability).durability(options.durability);
  auto publisher = node->create_generic_publisher(options.output_topic, options.type, qos);
  SerializedQueue pending(options.depth);
  uint64_t received = 0;
  DispatchCounts counts;
  auto group = node->create_callback_group(rclcpp::CallbackGroupType::MutuallyExclusive, false);
  hermos::SubscriptionOptions subscription_options;
  subscription_options.callback_group = group;
  subscription_options.ignore_local_publications = true;
  // GenericSubscription releases its native owner before calling this callback.
  auto subscription = std::make_shared<hermos::GenericSubscription>(
    node.get(), options.input_topic, options.type,
    rclcpp::QoS(options.depth).best_effort().durability_volatile(),
    [&pending, &received](std::unique_ptr<rclcpp::SerializedMessage> message) {
      ++received;
      pending.push(std::move(message));
    }, subscription_options, hermos::SubscriptionRole::HermosOnly);
  auto timer = node->create_wall_timer(options.period, [&](rclcpp::TimerBase & source_timer) {
      dispatch_next(pending, counts, source_timer, *node->get_node_base_interface()->get_context(),
        [&](const rclcpp::SerializedMessage & message) {publisher->publish(message);});
    });

  // No callback may dispatch until the group has acknowledged every peer.
  hermos_runtime::supervision::register_peer({});
  hermos::SingleThreadedHermosExecutor executor(rclcpp::ExecutorOptions{}, 1);
  executor.add_node(node);
  executor.add_callback_group(group, node->get_node_base_interface());
  std::cout << "HERMOS_EXPORT {\"event\":\"ready\",\"input_topic\":\"" << input
            << "\",\"output_topic\":\"" << output << "\",\"type\":\"" << options.type
            << "\",\"queue_depth\":" << options.depth << ",\"max_rate\":" << options.max_rate
            << ",\"reliability\":\""
            << (options.reliability == rclcpp::ReliabilityPolicy::Reliable ? "reliable" : "best_effort")
            << "\",\"durability\":\""
            << (options.durability == rclcpp::DurabilityPolicy::TransientLocal ? "transient_local" : "volatile")
            << "\""
            << "}" << std::endl;
  std::exception_ptr failure;
  try {
    executor.spin();
  } catch (...) {
    failure = std::current_exception();
  }
  executor.remove_callback_group(group, false);
  executor.remove_node(node, false);
  timer->cancel();
  subscription.reset();
  counts.discarded_shutdown += pending.clear();
  if (failure) {std::rethrow_exception(failure);}
  std::cout << "HERMOS_EXPORT {\"event\":\"stopped\",\"received\":" << received
            << ",\"published\":" << counts.published << ",\"dropped_queue\":" << pending.dropped()
            << ",\"discarded_shutdown\":" << counts.discarded_shutdown << "}" << std::endl;
}
}  // namespace

int run(int argc, char ** argv, const std::vector<std::string> & allowed_types)
{
  try {
    auto arguments = rclcpp::remove_ros_arguments(argc, argv);
    arguments.erase(arguments.begin());
    if (arguments == std::vector<std::string>{"--help"}) {
      std::cout << "--input-topic /source --output-topic /debug/output --type PACKAGE/msg/Type "
                   "[--queue-depth 4] [--max-rate 30] [--reliability best_effort|reliable] "
                   "[--durability volatile|transient_local]\n";
      return 0;
    }
    const auto options = parse_options(arguments, allowed_types);
    for (const auto & setting : std::vector<std::pair<const char *, const char *>>{
        {"HERMOS_BRIDGE_MODE", "off"}, {"HERMOS_NO_DISCOVERY_AGENT", "1"}})
    {
      const auto value = std::getenv(setting.first);
      if (!value || std::string(value) != setting.second) {
        throw std::invalid_argument(std::string("export requires ") + setting.first + "=" + setting.second);
      }
    }
    rclcpp::init(argc, argv);
    export_messages(options);
    rclcpp::shutdown();
    return 0;
  } catch (const std::exception & error) {
    std::cerr << "HERM0S DDS export: " << error.what() << std::endl;
    if (rclcpp::ok()) {rclcpp::shutdown();}
    return 1;
  }
}
}  // namespace hermos_dds_export
