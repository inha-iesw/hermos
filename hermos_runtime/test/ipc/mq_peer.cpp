#include "hermos/hermos_ioctl.hpp"
#include "hermos/hermos_publisher.hpp"
#include "hermos/hermos_subscription.hpp"
#include "hermos/hermos_utils.hpp"
#include "hermos_runtime/supervision/registration.hpp"

#include <fcntl.h>
#include <mqueue.h>
#include <poll.h>
#include <unistd.h>

#include <cstring>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
// The ioctl macros contain elaborated, unqualified union names.
using hermos::ioctl_add_publisher_args;
using hermos::ioctl_add_subscriber_args;
using hermos::ioctl_remove_subscriber_args;

void require(bool success, const char * operation)
{
  if (!success) {throw std::runtime_error(std::string(operation) + ": " + strerror(errno));}
}

struct Endpoint
{
  std::string topic;
  std::string token;
  hermos::topic_local_id_t id;
  std::pair<mqd_t, std::string> queue;

  explicit Endpoint(const char * name) : topic(name)
  {
    hermos::ioctl_add_subscriber_args sub{};
    sub.topic_name = {topic.c_str(), topic.size()};
    constexpr char node[] = "/mq_identity_probe";
    sub.node_name = {node, sizeof(node) - 1};
    sub.qos_depth = 1;
    sub.qos_is_reliable = true;
    require(ioctl(hermos::hermos_fd, HERMOS_ADD_SUBSCRIBER_CMD, &sub) == 0, "add subscriber");
    token = sub.ret_mq_topic_name;
    id = sub.ret_id;
    hermos::open_mq_for_subscription(token, id, queue);

    hermos::ioctl_add_publisher_args pub{};
    pub.topic_name = {topic.c_str(), topic.size()};
    pub.node_name = {node, sizeof(node) - 1};
    pub.qos_depth = 1;
    require(ioctl(hermos::hermos_fd, HERMOS_ADD_PUBLISHER_CMD, &pub) == 0, "add publisher");
    if (token != pub.ret_mq_topic_name) {throw std::runtime_error("publisher/subscriber token mismatch");}
    // Deliberately leave endpoints and MQ names for the real process-exit daemon to clean up.
  }

  void roundtrip() const
  {
    // Reopen by name each time: an already-open descriptor would hide an incorrect mq_unlink.
    const mqd_t writer = mq_open(queue.second.c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
    require(writer >= 0, "reopen notification writer");
    const int sent = mq_send(writer, "", 0, 0);
    mq_close(writer);
    require(sent == 0, "send notification");
    char message{};
    require(mq_receive(queue.first, &message, sizeof(message), nullptr) == 0, "receive notification");
  }
};

void check_mixed_notifications(const Endpoint & legacy, const Endpoint & direct)
{
  require(legacy.topic == direct.topic && legacy.id != direct.id, "mixed test endpoints");
  rclcpp::init(0, nullptr);
  auto node = std::make_shared<rclcpp::Node>("mixed_notification_publisher");
  hermos::Publisher<uint64_t> publisher(node.get(), direct.topic, rclcpp::QoS(4), {},
    hermos::PublisherRole::HermosOnly);
  const auto publish = [&publisher]() {publisher.publish(publisher.borrow_loaned_message());};
  const auto consume_mq = [](mqd_t fd) {
    char byte;
    require(mq_receive(fd, &byte, sizeof(byte), nullptr) == 0, "consume legacy MQ wake");
  };
  publish();
  consume_mq(legacy.queue.first);
  consume_mq(direct.queue.first);

  // Attach after a publish. RECEIVE has not taken the pending entry yet.
  ioctl_remove_subscriber_args endpoint{{direct.topic.c_str(), direct.topic.size()}, direct.id};
  const int fd = ioctl(hermos::hermos_fd, HERMOS_OPEN_SUBSCRIBER_NOTIFY_FD_CMD, &endpoint);
  require(fd >= 0, "open driver notification fd");
  const int fd_flags = fcntl(fd, F_GETFD);
  const int status_flags = fcntl(fd, F_GETFL);
  require(fd_flags >= 0 && (fd_flags & FD_CLOEXEC) && status_flags >= 0 &&
    (status_flags & O_NONBLOCK), "notification fd flags");
  uint64_t token{};
  const auto consume_direct = [&]() {
    pollfd readiness{fd, POLLIN, 0};
    require(poll(&readiness, 1, 0) == 1 && (readiness.revents & POLLIN), "poll direct wake");
    require(read(fd, &token, sizeof(token)) == sizeof(token) && token == 1, "read direct wake");
    require(read(fd, &token, sizeof(token)) == -1 && errno == EAGAIN, "direct wake drained");
  };
  consume_direct();
  publish();
  publish();
  consume_mq(legacy.queue.first);
  consume_direct();
  char byte;
  require(mq_receive(direct.queue.first, &byte, sizeof(byte), nullptr) == -1 && errno == EAGAIN,
    "publisher must skip MQ for a direct subscriber");
  require(ioctl(hermos::hermos_fd, HERMOS_REMOVE_SUBSCRIBER_CMD, &endpoint) == 0,
    "remove direct subscriber with open fd");
  pollfd detached{fd, POLLIN, 0};
  require(poll(&detached, 1, 0) == 1 && (detached.revents & POLLHUP), "poll detached fd");
  require(read(fd, &token, sizeof(token)) == 0, "read detached fd");
  require(close(fd) == 0, "close detached fd");
  hermos::remove_mq(direct.queue);
  publish();
  consume_mq(legacy.queue.first);
}
}  // namespace

int main(int argc, char ** argv)
{
  try {
    require(argc > 1 && hermos::hermos_fd >= 0, "run with the selected heaphook and topics");
    std::vector<Endpoint> endpoints;
    for (int i = 1; i < argc; ++i) {endpoints.emplace_back(argv[i]);}
    hermos_runtime::supervision::register_peer({});
    for (const auto & endpoint : endpoints) {
      std::cout << "READY " << endpoint.id << ' ' << endpoint.token << ' '
                << endpoint.queue.second << '\n';
    }
    std::cout << "END" << std::endl;
    std::string command;
    while (std::getline(std::cin, command)) {
      if (command == "exit") {return 0;}
      if (command == "check") {
        for (const auto & endpoint : endpoints) {endpoint.roundtrip();}
        std::cout << "OK" << std::endl;
      } else if (command == "check-mixed") {
        check_mixed_notifications(endpoints.at(0), endpoints.at(1));
        std::cout << "OK" << std::endl;
      } else if (command.rfind("exists ", 0) == 0) {
        const auto fd = mq_open(command.substr(7).c_str(), O_WRONLY | O_NONBLOCK | O_CLOEXEC);
        const int error = errno;
        if (fd >= 0) {mq_close(fd);}
        require(fd >= 0 || error == ENOENT, "query queue");
        std::cout << (fd >= 0 ? "YES" : "NO") << std::endl;
      } else {
        throw std::runtime_error("unknown probe command");
      }
    }
    return 0;
  } catch (const std::exception & error) {
    std::cerr << error.what() << std::endl;
    return 1;
  }
}
