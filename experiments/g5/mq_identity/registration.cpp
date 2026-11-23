// Burst registration costs, excluding process startup, initial module entropy and cleanup.
#include "hermos/hermos_ioctl.hpp"
#include "hermos/hermos_subscription.hpp"
#include "hermos/hermos_utils.hpp"
#include "hermos_runtime/supervision/registration.hpp"

#include <dlfcn.h>
#include <fcntl.h>
#include <mqueue.h>

#include <array>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
// The ioctl macros use elaborated, unqualified record names.
using hermos::ioctl_add_publisher_args;
using hermos::ioctl_add_subscriber_args;
using hermos::ioctl_remove_publisher_args;
using hermos::ioctl_remove_subscriber_args;
using Clock = std::chrono::steady_clock;
using Row = std::array<int64_t, 5>;
constexpr char node[] = "/mq_registration_benchmark";
constexpr char shared_topic[] = "/g5/mq_reg/shared";

void require(bool success, const char * operation)
{
  if (!success) {throw std::runtime_error(std::string(operation) + ": " + strerror(errno));}
}

int64_t elapsed(Clock::time_point start, Clock::time_point finish)
{
  return std::chrono::duration_cast<std::chrono::nanoseconds>(finish - start).count();
}

struct Result
{
  std::string first_token;
  std::vector<Row> rows;
};

Result measure(bool fresh, int samples, int warmup)
{
  Result result;
  result.rows.reserve(samples);
  for (int sequence = 0; sequence < warmup + samples; ++sequence) {
    char name[64];
    if (fresh) {snprintf(name, sizeof(name), "/g5/mq_reg/fresh_%06d", sequence);}
    const std::string topic = fresh ? name : shared_topic;
    ioctl_add_subscriber_args request{};
    request.topic_name = {topic.c_str(), topic.size()};
    request.node_name = {node, sizeof(node) - 1};
    request.qos_depth = 1;
    request.qos_is_reliable = true;
    std::pair<mqd_t, std::string> queue{-1, {}};

    const auto start = Clock::now();
    const int added = ioctl(hermos::hermos_fd, HERMOS_ADD_SUBSCRIBER_CMD, &request);
    const auto registered = Clock::now();
    require(added == 0, "add subscriber");
    hermos::open_mq_for_subscription(request.ret_mq_topic_name, request.ret_id, queue);
    const auto opened = Clock::now();
    // A publisher pays this name/open cost once per subscriber, then caches the descriptor.
    const auto writer_name = hermos::create_mq_name_for_hermos_publish(
      request.ret_mq_topic_name, request.ret_id);
    const auto writer = mq_open(writer_name.c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    const auto writer_opened = Clock::now();
    require(writer >= 0, "open notification writer");

    if (sequence >= warmup) {
      result.rows.push_back({elapsed(start, registered), elapsed(registered, opened),
        elapsed(opened, writer_opened), elapsed(start, opened), elapsed(start, writer_opened)});
      if (result.first_token.empty()) {result.first_token = request.ret_mq_topic_name;}
    }
    require(mq_close(writer) == 0, "close notification writer");
    hermos::remove_mq(queue);
    ioctl_remove_subscriber_args remove{{topic.c_str(), topic.size()}, request.ret_id};
    require(ioctl(hermos::hermos_fd, HERMOS_REMOVE_SUBSCRIBER_CMD, &remove) == 0,
      "remove subscriber");
  }
  return result;
}

void write_result(std::ostream & output, const Result & result)
{
  output << "{\"first_token\":" << std::quoted(result.first_token) << ",\"rows\":[";
  for (size_t index = 0; index < result.rows.size(); ++index) {
    if (index) {output << ',';}
    output << '[';
    for (size_t column = 0; column < result.rows[index].size(); ++column) {
      if (column) {output << ',';}
      output << result.rows[index][column];
    }
    output << ']';
  }
  output << "]}";
}
}  // namespace

int main(int argc, char ** argv)
{
  try {
    if (argc < 2 || argc > 4 || !std::filesystem::path(argv[1]).is_absolute()) {return 2;}
    const int samples = argc > 2 ? std::stoi(argv[2]) : 1000;
    const int warmup = argc > 3 ? std::stoi(argv[3]) : 100;
    if (samples < 1 || warmup < 0 || warmup > 2000 || samples > 2000 - warmup) {return 2;}
    require(hermos::hermos_fd >= 0, "run with the selected heaphook");
    Dl_info library{}, allocator{};
    require(dladdr(reinterpret_cast<void *>(&hermos::open_mq_for_subscription), &library) != 0,
      "locate Hermos library");
    require(dladdr(dlsym(RTLD_DEFAULT, "malloc"), &allocator) != 0, "locate allocator");
    ioctl_add_publisher_args keeper{};
    keeper.topic_name = {shared_topic, sizeof(shared_topic) - 1};
    keeper.node_name = {node, sizeof(node) - 1};
    keeper.qos_depth = 1;
    require(ioctl(hermos::hermos_fd, HERMOS_ADD_PUBLISHER_CMD, &keeper) == 0, "add keeper");
    hermos_runtime::supervision::register_peer({});
    std::cout << "{\"event\":\"ready\"}" << std::endl;
    std::string command;
    if (!std::getline(std::cin, command) || command != "start") {return 2;}
    const auto fresh = measure(true, samples, warmup);
    const auto existing = measure(false, samples, warmup);
    std::ofstream output(argv[1]);
    output << "{\"schema_version\":1,\"pid\":" << getpid() << ",\"samples\":" << samples
           << ",\"warmup\":" << warmup << ",\"loaded_library\":" << std::quoted(library.dli_fname)
           << ",\"loaded_allocator\":" << std::quoted(allocator.dli_fname)
           << ",\"columns\":[\"ioctl_ns\",\"subscriber_mq_ns\",\"writer_open_ns\","
              "\"registration_ns\",\"setup_ns\"],\"cases\":{\"fresh\":";
    write_result(output, fresh);
    output << ",\"existing\":";
    write_result(output, existing);
    output << "}}\n";
    output.close();
    require(static_cast<bool>(output), "write measurement output");
    std::cout << "{\"event\":\"done\",\"samples\":" << samples << "}" << std::endl;
    if (!std::getline(std::cin, command) || command != "stop") {return 2;}
    ioctl_remove_publisher_args remove{{shared_topic, sizeof(shared_topic) - 1}, keeper.ret_id};
    require(ioctl(hermos::hermos_fd, HERMOS_REMOVE_PUBLISHER_CMD, &remove) == 0, "remove keeper");
    return 0;
  } catch (const std::exception & error) {
    std::cerr << error.what() << std::endl;
    return 1;
  }
}
