// INV-02 victim: a HERM0S subscriber that keeps one GPU kernel writing to an
// imported allocation until it is killed. The subscription exists only so that
// the kernel module's handling of this process's exit is visible from outside.
//
//   wp7_exit_victim <socket-fd> <allocation-bytes> <words> <topic> <private-bytes> <seconds>
#include <string>

#include "hermos/hermos.hpp"
#include "std_msgs/msg/empty.hpp"

#include "churn.hpp"
#include "probe.hpp"

namespace
{
void check_runtime(const char * call, cudaError_t result)
{
  if (result == cudaSuccess) {return;}
  std::fprintf(stderr, "%s failed: %s\n", call, cudaGetErrorString(result));
  std::exit(1);
}

double timed_churn(uint32_t * words, uint32_t count, uint64_t rounds)
{
  const int64_t start = wp7::now_ns();
  check_runtime("churn", wp7::churn(words, count, rounds));
  check_runtime("cudaDeviceSynchronize", cudaDeviceSynchronize());
  return (wp7::now_ns() - start) * 1e-9;
}
}  // namespace

int main(int argc, char ** argv)
{
  if (argc != 7) {return 2;}
  const size_t bytes = std::stoull(argv[2]);
  const auto count = static_cast<uint32_t>(std::stoul(argv[3]));
  const size_t private_bytes = std::stoull(argv[5]);
  const double seconds = std::stod(argv[6]);

  wp7::open_context();
  hermos::init(0, nullptr);
  hermos::Node node("wp7_exit_victim");
  hermos::TakeSubscription<std_msgs::msg::Empty> subscription(&node, argv[4], rclcpp::QoS(1));

  const int channel = std::stoi(argv[1]);
  const CUdeviceptr address = wp7::map_read_write(
    wp7::import_and_close(wp7::receive_descriptor(channel)), bytes);
  close(channel);
  auto * words = reinterpret_cast<uint32_t *>(address);

  // Memory only this process owns: its return shows that the context is gone.
  CUdeviceptr scratch = 0;
  wp7::check("cuMemAlloc", cuMemAlloc(&scratch, private_bytes));

  // Size the kernel to run for `seconds`. The bound keeps the GPU from being
  // held for good should the driver never stop a dead process's kernel.
  timed_churn(words, count, 1);  // first launch loads the module
  uint64_t rounds = 1 << 14;
  double elapsed = timed_churn(words, count, rounds);
  while (elapsed < 0.02) {
    rounds *= 4;
    elapsed = timed_churn(words, count, rounds);
  }
  const double rate = static_cast<double>(rounds) / elapsed;
  const auto total = static_cast<uint64_t>(rate * seconds);
  check_runtime("churn", wp7::churn(words, count, total));
  std::printf(
    "{\"pid\": %d, \"rounds\": %llu, \"rounds_per_second\": %.0f}\n", getpid(),
    static_cast<unsigned long long>(total), rate);
  std::fflush(stdout);

  // Returns only if nobody killed this process before its kernel finished.
  check_runtime("cudaDeviceSynchronize", cudaDeviceSynchronize());
  return 3;
}
