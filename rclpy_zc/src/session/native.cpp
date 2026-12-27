#include "session/native.hpp"

#include "hermos/hermos.hpp"
#include "hermos/hermos_utils.hpp"

namespace rclpy_hermos::session
{
namespace
{
class NativeBackend final : public Backend
{
public:
  void open() override
  {
    hermos::InitOptions options;
    options.configure_logging = false;
    hermos::init(0, nullptr, options);
  }
  void close() noexcept override {hermos::shutdown();}
  State state() const override
  {
    if (hermos::ok()) {return State::kRunning;}
    return hermos::shutdown_required() ? State::kStopped : State::kClosed;
  }
  std::uint32_t domain_id() const override {return hermos::get_ros_domain_id();}
};
}  // namespace

Reference acquire_native(const std::uint32_t domain_id)
{
  // Never destroyed: an alias may be released during process exit.
  static auto & owner = *new Owner(*new NativeBackend);
  return owner.acquire(domain_id);
}
}  // namespace rclpy_hermos::session
