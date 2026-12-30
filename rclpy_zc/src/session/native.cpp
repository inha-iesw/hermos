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
  std::uint64_t open() override
  {
    hermos::InitOptions options;
    options.configure_logging = false;
    return hermos::start_lifetime(0, nullptr, options);
  }
  void close(const std::uint64_t lifetime) noexcept override
  {
    (void)hermos::shutdown_lifetime(lifetime);
  }
  State state() const override
  {
    if (hermos::ok()) {return State::kRunning;}
    return hermos::shutdown_required() ? State::kStopped : State::kClosed;
  }
  std::uint64_t lifetime() const noexcept override {return hermos::lifetime_id();}
  std::uint32_t domain_id() const override {return hermos::get_process_domain_id();}
};
}  // namespace

inline namespace v2
{
Reference acquire_native(const std::uint32_t domain_id)
{
  // Never destroyed: an alias may be released during process exit.
  static auto & owner = *new Owner(*new NativeBackend);
  return owner.acquire(domain_id);
}
}  // namespace v2
}  // namespace rclpy_hermos::session
