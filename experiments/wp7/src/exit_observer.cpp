// INV-02 observer. CUDA driver API plus one HERM0S query ioctl; it is not a
// HERM0S process itself.
//
//   wp7_exit_observer <control|kmod|waitpid> <trials> <victim> <window-ms> <private-bytes>
//
// Each trial shares one allocation with a fresh victim whose GPU kernel keeps
// rewriting it. The observer fills the shared words with a sentinel and samples
// them: a word that no longer holds the sentinel was written by the victim's
// GPU work after the sentinel was in place. The sentinel is set again after
// each such sample, so the one present at any later time was set after the
// last write seen, and nothing was written between that fill and the last
// sample. One JSON line per trial.
//
//   kmod     kill, wait until the kernel module has removed the victim's
//            subscription, then sample for the window
//   waitpid  kill and sample at once, until the window after waitid() in the
//            victim's parent first reports the exit. The observation runs
//            across that report without a gap
//   control  the victim stays alive through the window, which shows that the
//            sampling does detect a writer
//
// "reaped" in the output is the time waitid(WNOWAIT) first reported the exit
// to the parent. The victim is collected with waitpid() after the sampling.
//
// WP7_VICTIM_PRELOAD names the HERM0S heap hook for the victim's LD_PRELOAD and
// HERMOS_DEVICE_PATH the kernel module's device.
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/wait.h>

#include <algorithm>
#include <filesystem>
#include <iterator>
#include <numeric>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

#include "hermos/hermos_ioctl.hpp"

#include "probe.hpp"

extern char ** environ;

namespace
{
using wp7::check;
using wp7::now_ns;

constexpr uint32_t kSentinel = 0xFFFFFFFFu;
constexpr uint32_t kWords = 4096;
constexpr int64_t kSecondNs = 1000000000LL;

pid_t running_victim = 0;

// A victim left behind would hold the HERM0S device and the GPU.
void reap_victim()
{
  if (running_victim > 0) {
    kill(running_victim, SIGKILL);
    waitpid(running_victim, nullptr, 0);
  }
}

[[noreturn]] void fail(const std::string & reason)
{
  std::fprintf(stderr, "observer: %s\n", reason.c_str());
  std::exit(1);
}

struct Victim
{
  pid_t pid;
  int output;
};

Victim spawn(
  std::vector<std::string> arguments, int inherited, const std::vector<char *> & environment)
{
  int output[2];
  if (pipe2(output, O_CLOEXEC) != 0) {fail("pipe2 failed");}
  std::vector<char *> argv;
  for (auto & argument : arguments) {argv.push_back(argument.data());}
  argv.push_back(nullptr);
  const pid_t pid = fork();
  if (pid < 0) {fail("fork failed");}
  if (pid == 0) {
    // Async-signal-safe calls only: the parent has CUDA threads.
    dup2(output[1], STDOUT_FILENO);
    fcntl(inherited, F_SETFD, 0);
    execve(argv[0], argv.data(), environment.data());
    _exit(127);
  }
  close(output[1]);
  return {pid, output[0]};
}

// The victim prints one line once its kernel is running.
std::string read_line(int descriptor, int64_t timeout_ns)
{
  std::string line;
  const int64_t deadline = now_ns() + timeout_ns;
  while (line.find('\n') == std::string::npos) {
    pollfd waiting{descriptor, POLLIN, 0};
    const int64_t remaining_ms = (deadline - now_ns()) / 1000000;
    if (remaining_ms <= 0 || poll(&waiting, 1, static_cast<int>(remaining_ms)) <= 0) {
      fail("the victim did not start its kernel in time");
    }
    char buffer[256];
    const ssize_t count = read(descriptor, buffer, sizeof(buffer));
    if (count <= 0) {fail("the victim exited before its kernel ran");}
    line.append(buffer, static_cast<size_t>(count));
  }
  line.resize(line.find('\n'));
  return line;
}

// Subscriptions the kernel module holds for the topic. The module removes an
// exited process's subscriptions and drops its message references in one
// critical section, so a count of zero means both have happened.
uint32_t subscribers(int device, const std::string & topic, uint32_t domain)
{
  using hermos::ioctl_topic_info_args;  // the command macro names the type unqualified
  static hermos::topic_info_ret entries[4];
  ioctl_topic_info_args arguments{};
  arguments.topic_name = {topic.c_str(), topic.size()};
  arguments.topic_info_ret_buffer_addr = reinterpret_cast<uint64_t>(entries);
  arguments.topic_info_ret_buffer_size = 4;
  arguments.domain_id = domain;
  if (ioctl(device, HERMOS_GET_TOPIC_SUBSCRIBER_INFO_CMD, &arguments) < 0) {
    fail("the subscriber query ioctl failed");
  }
  return arguments.ret_topic_info_ret_num;
}

// Parent and start time of a process, from /proc/<pid>/stat. The name field may
// hold spaces and parentheses, so the fields are counted from its last ')'.
bool read_stat(const std::filesystem::path & process, pid_t & parent, unsigned long long & start)
{
  std::ifstream file(process / "stat");
  const std::string text((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
  const size_t name_end = text.rfind(')');
  if (name_end == std::string::npos) {return false;}
  std::istringstream fields(text.substr(name_end + 1));
  std::string field;
  for (int index = 0; fields >> field; ++index) {
    if (index == 1) {parent = static_cast<pid_t>(std::stol(field));}
    if (index == 19) {
      start = std::stoull(field);
      return true;
    }
  }
  return false;
}

// A process that could hold the victim's GPU context open after the victim has
// exited: a child of the victim, or another process with the victim's name,
// which is what the HERM0S unlink daemon forked from an earlier victim looks
// like. Pid and start time say which process was examined.
struct Candidate
{
  pid_t pid = 0;
  pid_t parent = 0;
  unsigned long long start_ticks = 0;
  int descriptors = 0;
  int gpu_descriptors = 0;
  bool complete = false;  // every descriptor of the process was read
};

struct Scan
{
  std::vector<Candidate> candidates;
  bool complete = false;  // /proc was read to its end and so was each candidate
};

// "No NVIDIA descriptor" counts only when the scan is complete: a descriptor
// that could not be read is not a descriptor that is absent.
Scan scan_forked(pid_t victim, const std::string & comm)
{
  namespace fs = std::filesystem;
  Scan scan;
  std::error_code error;
  fs::directory_iterator processes("/proc", error);
  for (const fs::directory_iterator end; !error && processes != end; processes.increment(error)) {
    const std::string name = processes->path().filename();
    if (name.find_first_not_of("0123456789") != std::string::npos || std::stol(name) == victim) {
      continue;
    }
    Candidate candidate;
    candidate.pid = static_cast<pid_t>(std::stol(name));
    std::ifstream comm_file(processes->path() / "comm");
    std::string process_comm;
    std::getline(comm_file, process_comm);
    // A process that ended during the scan has no readable stat and holds nothing.
    if (!read_stat(processes->path(), candidate.parent, candidate.start_ticks)) {continue;}
    if (process_comm != comm && candidate.parent != victim) {continue;}

    std::error_code failed;
    fs::directory_iterator descriptors(processes->path() / "fd", failed);
    for (const fs::directory_iterator end; !failed && descriptors != end; descriptors.increment(failed)) {
      const fs::path target = fs::read_symlink(descriptors->path(), failed);
      if (failed) {break;}
      ++candidate.descriptors;
      candidate.gpu_descriptors += target.string().rfind("/dev/nvidia", 0) == 0;
    }
    candidate.complete = !failed;
    scan.candidates.push_back(candidate);
  }
  scan.complete = !error && std::all_of(scan.candidates.begin(), scan.candidates.end(),
      [](const Candidate & candidate) {return candidate.complete;});
  return scan;
}

uint32_t first_word(CUdeviceptr address)
{
  uint32_t word = 0;
  check("cuMemcpyDtoH", cuMemcpyDtoH(&word, address, sizeof(word)));
  return word;
}
}  // namespace

int main(int argc, char ** argv)
{
  const std::string mode = argc > 1 ? argv[1] : "";
  if (argc != 6 || (mode != "control" && mode != "kmod" && mode != "waitpid")) {
    std::fprintf(stderr, "usage: %s <control|kmod|waitpid> <trials> <victim> <window-ms> "
      "<private-bytes>\n", argv[0]);
    return 2;
  }
  const int trials = std::stoi(argv[2]);
  const std::string victim_binary = argv[3];
  const int64_t window_ns = std::stoll(argv[4]) * 1000000LL;
  const std::string private_bytes = argv[5];
  const char * preload = std::getenv("WP7_VICTIM_PRELOAD");
  const char * device_path = std::getenv("HERMOS_DEVICE_PATH");
  if (!preload || !device_path) {fail("WP7_VICTIM_PRELOAD and HERMOS_DEVICE_PATH are required");}
  const char * domain_text = std::getenv("ROS_DOMAIN_ID");
  const uint32_t domain = domain_text ? static_cast<uint32_t>(std::stoul(domain_text)) : 0;

  // The victim gets exactly one LD_PRELOAD: getenv() returns the first match,
  // so one inherited from the caller would hide the heap hook from HERM0S.
  std::string preload_entry = std::string("LD_PRELOAD=") + preload;
  std::vector<char *> environment;
  for (char ** entry = environ; *entry; ++entry) {
    if (std::strncmp(*entry, "LD_PRELOAD=", 11) != 0) {environment.push_back(*entry);}
  }
  environment.push_back(preload_entry.data());
  environment.push_back(nullptr);

  const int device = open(device_path, O_RDWR | O_CLOEXEC);
  if (device < 0) {fail(std::string("cannot open ") + device_path);}
  std::atexit(reap_victim);

  wp7::open_context();
  const size_t bytes = wp7::allocation_granularity();
  const CUmemAllocationProp property = wp7::shareable_device_memory();
  CUmemGenericAllocationHandle allocation = 0;
  check("cuMemCreate", cuMemCreate(&allocation, bytes, &property, 0));
  const CUdeviceptr address = wp7::map_read_write(allocation, bytes);
  int descriptor = -1;
  check("cuMemExportToShareableHandle", cuMemExportToShareableHandle(
      &descriptor, allocation, CU_MEM_HANDLE_TYPE_POSIX_FILE_DESCRIPTOR, 0));
  if (fcntl(descriptor, F_SETFD, FD_CLOEXEC) != 0) {fail("fcntl failed");}
  std::vector<uint32_t> host(kWords);
  // The kernel truncates a process name to 15 characters.
  const std::string comm =
    std::filesystem::path(victim_binary).filename().string().substr(0, 15);

  for (int trial = 0; trial < trials; ++trial) {
    const std::string topic =
      "/wp7_exit_" + std::to_string(getpid()) + "_" + std::to_string(trial);
    check("cuMemsetD32", cuMemsetD32(address, 0, kWords));
    const long before_kb = wp7::mem_available_kb();

    int channel[2];
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, channel) != 0) {
      fail("socketpair failed");
    }
    const Victim victim = spawn(
      {victim_binary, std::to_string(channel[1]), std::to_string(bytes), std::to_string(kWords),
        topic, private_bytes, "20"}, channel[1], environment);
    running_victim = victim.pid;
    wp7::send_descriptor(channel[0], descriptor);
    close(channel[0]);
    close(channel[1]);
    const std::string started = read_line(victim.output, 60 * kSecondNs);
    for (const int64_t limit = now_ns() + 5 * kSecondNs; subscribers(device, topic, domain) != 1;) {
      if (now_ns() > limit) {fail("the victim's subscription did not appear");}
      usleep(1000);
    }

    // A trial says nothing unless the kernel is writing when the victim dies.
    const uint32_t earlier = first_word(address);
    usleep(5000);
    const bool writing = first_word(address) != earlier;
    const Scan forked = scan_forked(victim.pid, comm);
    pid_t victim_parent = 0;
    unsigned long long victim_start_ticks = 0;
    if (!read_stat(std::filesystem::path("/proc") / std::to_string(victim.pid), victim_parent,
      victim_start_ticks))
    {
      fail("the victim's start time could not be read");
    }
    const long running_kb = wp7::mem_available_kb();

    int64_t kill_ns = 0;
    int64_t kmod_ns = 0;
    // When waitid(WNOWAIT) first reported the exit. The victim stays a zombie
    // until the waitpid() after the sampling.
    int64_t parent_exit_observed_ns = 0;
    long parent_exit_kb = 0;
    const auto kill_victim = [&] {
        kill_ns = now_ns();
        if (kill(victim.pid, SIGKILL) != 0) {fail("kill failed");}
      };
    const auto notice = [&] {
        if (kmod_ns == 0 && subscribers(device, topic, domain) == 0) {kmod_ns = now_ns();}
        siginfo_t info{};
        if (parent_exit_observed_ns == 0 &&
          waitid(P_PID, static_cast<id_t>(victim.pid), &info, WEXITED | WNOHANG | WNOWAIT) == 0 &&
          info.si_pid == victim.pid)
        {
          parent_exit_observed_ns = now_ns();
          parent_exit_kb = wp7::mem_available_kb();
        }
      };
    const auto await = [&](const std::initializer_list<const int64_t *> notifications) {
        const int64_t limit = now_ns() + 10 * kSecondNs;
        while (std::any_of(notifications.begin(), notifications.end(),
          [](const int64_t * time) {return *time == 0;}))
        {
          notice();
          if (now_ns() > limit) {fail("an exit notification did not arrive within 10 s");}
        }
      };

    if (mode != "control") {kill_victim();}
    if (mode == "kmod") {await({&kmod_ns});}
    const int64_t trigger_ns = now_ns();
    // cuMemsetD32 may return before the fill has run. After the synchronize it
    // has, so a write from then on shows in the next sample.
    const auto arm = [&] {
        check("cuMemsetD32", cuMemsetD32(address, kSentinel, kWords));
        check("cuCtxSynchronize", cuCtxSynchronize());
        return now_ns();
      };
    int64_t armed_ns = arm();
    const int64_t first_armed_ns = armed_ns;
    const long armed_kb = wp7::mem_available_kb();

    // The last victim write seen happened between last_write_from and
    // last_write_to. Nothing was written between the final armed_ns and the
    // last sample.
    int samples = 0;
    int overwritten = 0;
    int64_t last_write_from_ns = 0;
    int64_t last_write_to_ns = 0;
    int64_t first_sample_ns = 0;
    int64_t sampled_ns = 0;
    const int64_t limit = first_armed_ns + window_ns + 10 * kSecondNs;
    // The loop ends on a sample taken at or after the end of the window, so the
    // whole window is observed even if this process was not scheduled for a while.
    const auto window_observed = [&] {
        if (mode != "waitpid") {return sampled_ns - first_armed_ns >= window_ns;}
        return parent_exit_observed_ns != 0 && sampled_ns - parent_exit_observed_ns >= window_ns;
      };
    do {
      if (kill_ns != 0) {notice();}
      check("cuMemcpyDtoH", cuMemcpyDtoH(host.data(), address, kWords * sizeof(uint32_t)));
      sampled_ns = now_ns();
      if (samples++ == 0) {first_sample_ns = sampled_ns;}
      if (std::any_of(host.begin(), host.end(), [](uint32_t word) {return word != kSentinel;})) {
        ++overwritten;
        last_write_from_ns = armed_ns;
        last_write_to_ns = sampled_ns;
        // Arm again so that the next sample shows only newer writes.
        armed_ns = arm();
      }
      if (sampled_ns > limit) {fail("waitid() did not report the victim's exit within 10 s");}
    } while (!window_observed());

    if (kill_ns == 0) {kill_victim();}
    await({&kmod_ns, &parent_exit_observed_ns});
    int status = 0;
    waitpid(victim.pid, &status, 0);
    running_victim = 0;
    close(victim.output);
    usleep(300000);
    const long after_kb = wp7::mem_available_kb();

    const auto micros = [](int64_t later, int64_t earlier) {
        return static_cast<long long>((later - earlier) / 1000);
      };
    const int gpu_descriptors = std::accumulate(
      forked.candidates.begin(), forked.candidates.end(), 0,
      [](int sum, const Candidate & candidate) {return sum + candidate.gpu_descriptors;});
    std::printf(
      "{\"trial\": %d, \"mode\": \"%s\", \"victim\": %s, \"victim_start_ticks\": %llu, "
      "\"writing_before_kill\": %s, \"forked_scan_complete\": %s, \"forked_processes\": %zu, "
      "\"inherited_gpu_descriptors\": %d, \"forked\": [",
      trial, mode.c_str(), started.c_str(), victim_start_ticks, writing ? "true" : "false",
      forked.complete ? "true" : "false", forked.candidates.size(), gpu_descriptors);
    const char * separator = "";
    for (const Candidate & candidate : forked.candidates) {
      std::printf(
        "%s{\"pid\": %d, \"start_ticks\": %llu, \"child_of_victim\": %s, \"descriptors\": %d, "
        "\"gpu_descriptors\": %d, \"complete\": %s}",
        separator, candidate.pid, candidate.start_ticks,
        candidate.parent == victim.pid ? "true" : "false", candidate.descriptors,
        candidate.gpu_descriptors, candidate.complete ? "true" : "false");
      separator = ", ";
    }
    // Times ending in _after_trigger_us and last_write_* count from the trigger:
    // the kill (waitpid), the module notification (kmod) or the start (control).
    std::printf(
      "], \"window_us\": %lld, \"kmod_after_kill_us\": %lld, \"reaped_after_kill_us\": %lld, "
      "\"trigger_after_kill_us\": %lld, \"armed_after_trigger_us\": %lld, "
      "\"last_armed_after_trigger_us\": %lld, \"first_sample_after_trigger_us\": %lld, "
      "\"last_sample_after_trigger_us\": %lld, \"samples\": %d, \"overwritten_samples\": %d, "
      "\"last_write_from_us\": %lld, \"last_write_to_us\": %lld, \"killed_by_signal\": %d, "
      "\"mem_available_kb\": {\"before\": %ld, \"running\": %ld, \"armed\": %ld, "
      "\"parent_exit\": %ld, \"after\": %ld}}\n",
      micros(window_ns, 0), micros(kmod_ns, kill_ns), micros(parent_exit_observed_ns, kill_ns),
      micros(trigger_ns, kill_ns), micros(first_armed_ns, trigger_ns),
      micros(armed_ns, trigger_ns), micros(first_sample_ns, trigger_ns),
      micros(sampled_ns, trigger_ns), samples, overwritten,
      overwritten ? micros(last_write_from_ns, trigger_ns) : -1LL,
      overwritten ? micros(last_write_to_ns, trigger_ns) : -1LL,
      WIFSIGNALED(status) ? WTERMSIG(status) : 0, before_kb, running_kb, armed_kb,
      parent_exit_kb, after_kb);
    std::fflush(stdout);
  }
  return 0;
}
