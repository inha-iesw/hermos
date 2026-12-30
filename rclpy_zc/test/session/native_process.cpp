// Two independent users of the real Hermos session in a program without Python:
// "a" is the adapter's RuntimeCore, "b" owns a plain hermos::Node.
// Commands arrive on stdin so the test controls the order in which users come and go.
#include "sigint.hpp"

#include <cstdlib>
#include <filesystem>
#include <functional>
#include <iostream>
#include <iterator>
#include <map>
#include <memory>
#include <sstream>
#include <stdexcept>
#include <string>

#include "hermos/hermos.hpp"
#include "hermos/hermos_utils.hpp"
#include "rclpy_hermos/runtime.hpp"
#include "rclpy_hermos_msgs/msg/shared_buffer.hpp"
#include "session/native.hpp"

namespace
{
using Message = rclpy_hermos_msgs::msg::SharedBuffer;
namespace session = rclpy_hermos::session;
constexpr std::size_t kLimit = 4096;

void fill(std::uint8_t * data, const std::size_t size, const std::uint64_t sequence)
{
  for (std::size_t i = 0; i < size; ++i) {data[i] = static_cast<std::uint8_t>(sequence + i);}
}

struct Adapter
{
  Adapter(const std::string & name, const std::string & topic)
  : runtime(rclpy_hermos::RuntimeCore::create(name)),
    publisher(runtime->create_publisher(topic, 1, kLimit)) {}

  std::shared_ptr<rclpy_hermos::LoanState> borrow(std::size_t size, std::uint64_t sequence)
  {
    auto loan = publisher->borrow(size);
    rclpy_hermos::WritableBufferSpan span{};
    if (loan->acquire_writable_export(span) != rclpy_hermos::WritableExportAcquireResult::kOk) {
      throw std::runtime_error("loan is not writable");
    }
    fill(span.data, span.size, sequence);
    loan->release_writable_export();
    (void)loan->set_sequence(sequence);
    return loan;
  }

  void publish(std::size_t size, std::uint64_t sequence)
  {
    const auto result = publisher->publish(borrow(size, sequence));
    if (result.loan_error != rclpy_hermos::LoanError::kNone ||
      result.worker_error != rclpy_hermos::PublisherWorkerError::kNone)
    {
      throw std::runtime_error("adapter publish failed");
    }
  }

  std::shared_ptr<rclpy_hermos::RuntimeCore> runtime;
  std::shared_ptr<rclpy_hermos::PublisherHandle> publisher;
};

struct Native
{
  Native(const std::string & name, const std::string & topic, const std::uint32_t domain)
  : reference(session::acquire_native(domain))
  {
    rclcpp::NodeOptions options;
    options.start_parameter_services(false);
    options.start_parameter_event_publisher(false);
    options.use_clock_thread(false);
    node = std::make_shared<hermos::Node>(name, options);
    publisher = node->create_publisher<Message>(topic, 1);
  }

  void publish(std::size_t size, std::uint64_t sequence)
  {
    reference->require_running();  // hermos::Publisher itself does not check the session.
    auto loan = publisher->borrow_loaned_message();
    loan->sequence = sequence;
    loan->data.resize(size);
    fill(loan->data.data(), size, sequence);
    publisher->publish(std::move(loan));
  }

  session::Reference reference;
  std::shared_ptr<hermos::Node> node;
  hermos::Publisher<Message>::SharedPtr publisher;
};

std::ptrdiff_t entries(const char * path)
{
  return std::distance(
    std::filesystem::directory_iterator(path), std::filesystem::directory_iterator{});
}

std::string state()
{
  static const auto initial = session_test::sigint_action();  // First sampled at READY.
  const bool handler = !session_test::has_sigint_handler(initial);
  std::ostringstream out;
  out << "active=" << hermos::ok() << " handler=" << handler <<
    " threads=" << entries("/proc/self/task") << " fds=" << entries("/proc/self/fd");
  return out.str();
}
}  // namespace

int main(int argc, char ** argv)
{
  if (argc != 2) {return 2;}
  // stdio would report a read interrupted by the test's signal as end of input.
  std::ios::sync_with_stdio(false);
  const std::string topic = argv[1];
  std::unique_ptr<Adapter> a;
  std::unique_ptr<Native> b;
  std::shared_ptr<rclpy_hermos::LoanState> loan;
  const auto domain = hermos::get_ros_domain_id();

  const std::map<std::string, std::function<void(std::istream &)>> commands{
    {"state", [](auto &) {}},
    {"open-a", [&](auto &) {a = std::make_unique<Adapter>("session_a", topic);}},
    {"open-b", [&](auto &) {b = std::make_unique<Native>("session_b", topic, domain);}},
    // An invalid node name is the real failure after the session itself has opened.
    {"fail-a", [&](auto &) {a = std::make_unique<Adapter>("not a name", topic);}},
    {"fail-b", [&](auto &) {b = std::make_unique<Native>("not a name", topic, domain);}},
    {"other-domain", [&](auto &) {b = std::make_unique<Native>("session_b", topic, domain + 1);}},
    {"move-domain", [&](auto &) {
        setenv("ROS_DOMAIN_ID", std::to_string(domain + 1).c_str(), 1);
      }},
    {"second-a", [&](auto &) {Adapter second("session_a2", topic);}},
    {"close-a", [&](auto &) {a.reset();}},
    {"close-b", [&](auto &) {b.reset();}},
    {"loan-a", [&](auto &) {loan = a->borrow(16, 0);}},
    {"drop-loan", [&](auto &) {loan.reset();}},
    {"publish-a", [&](auto & in) {std::size_t n; std::uint64_t s; in >> n >> s; a->publish(n, s);}},
    {"publish-b", [&](auto & in) {std::size_t n; std::uint64_t s; in >> n >> s; b->publish(n, s);}},
    {"external-init", [](auto &) {
        hermos::InitOptions options;
        options.configure_logging = false;
        hermos::init(0, nullptr, options);
      }},
    {"external-shutdown", [](auto &) {hermos::shutdown();}},
    {"cycle", [&](auto & in) {
        int count;
        in >> count;
        for (int i = 0; i < count; ++i) {
          a = std::make_unique<Adapter>("session_a", topic);
          b = std::make_unique<Native>("session_b", topic, domain);
          if (i % 2) {a.reset(); b->publish(16, i); b.reset();
          } else {b.reset(); a->publish(16, i); a.reset();}
          if (hermos::ok()) {throw std::runtime_error("session survived its last user");}
        }
      }},
  };

  std::cout << "EVENT name=READY " << state() << std::endl;
  for (std::string line; std::getline(std::cin, line) && line != "quit"; ) {
    std::istringstream in(line);
    std::string name;
    in >> name;
    try {
      commands.at(name)(in);
      std::cout << "EVENT name=DONE " << state() << std::endl;
    } catch (const std::exception & error) {
      std::cout << "reason: " << error.what() << '\n';
      std::cout << "EVENT name=REFUSED " << state() << std::endl;
    }
  }
  loan.reset();
  b.reset();
  a.reset();
  return 0;
}
