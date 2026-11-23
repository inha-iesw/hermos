// Measure the installed writer; no Hermos initialization, kmod or heap preload.
#include "hermos/internal/type_registry_writer.hpp"

#include <dlfcn.h>
#include <sys/stat.h>
#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>

int main(int argc, char ** argv)
{
  const int count = argc == 2 ? std::stoi(argv[1]) : 0;
  if (count < 1 || count > 10000) return 2;
  using Writer = hermos::internal::TypeRegistryWriter;
  Dl_info loaded{};
  if (!dladdr(reinterpret_cast<void *>(&Writer::instance), &loaded)) return 3;
  auto & writer = Writer::instance();
  const std::string topic = "/g5/registry_benchmark";
  const std::string type = "rclpy_hermos_gpu_msgs/msg/GpuTensor";
  const std::string role = "pub", node = "/registry_benchmark_publisher";
  std::vector<int64_t> elapsed(count + 1);
  for (auto & value : elapsed) {
    const auto start = std::chrono::steady_clock::now();
    writer.register_type(topic, type, role, node);
    value = std::chrono::duration_cast<std::chrono::nanoseconds>(
      std::chrono::steady_clock::now() - start).count();
  }
  const auto path = writer.current_path_for_test();
  struct stat metadata{};
  if (path.empty() || stat(path.c_str(), &metadata) != 0) return 4;
  std::ifstream input(path);
  std::string line;
  int lines = 0;
  while (std::getline(input, line)) ++lines;
  if (lines != count + 1) return 5;
  // Formatting, filesystem checks and all output are outside the measured calls.
  std::cout << "{\"loaded_library\":" << std::quoted(loaded.dli_fname)
            << ",\"registry_path\":" << std::quoted(path)
            << ",\"file_bytes\":" << metadata.st_size
            << ",\"file_mode\":" << (metadata.st_mode & 0777)
            << ",\"lines\":" << lines << ",\"first_ns\":" << elapsed.front()
            << ",\"append_ns\":[";
  for (int index = 1; index <= count; ++index) {
    if (index != 1) std::cout << ',';
    std::cout << elapsed[index];
  }
  std::cout << "]}\n";
}
