// Exercise the private POSIX transport without initialising a CUDA context.
// Including the implementation keeps this test out of the public core API.
#include <dirent.h>
#include <gtest/gtest.h>
#include <poll.h>
#include <atomic>
#include <chrono>
#include <thread>
#include <vector>

#include "backend/memory_backend.cpp"
#include "backend/memory_importer.cpp"

namespace
{
std::atomic<int> accept_error{0};
std::atomic<unsigned> accept_calls{0};
thread_local unsigned socket_calls = 0;
thread_local unsigned poll_interruptions = 0;
}

extern "C" int __real_accept(int, sockaddr *, socklen_t *);
extern "C" int __wrap_accept(int fd, sockaddr * address, socklen_t * length)
{
  if (const auto error = accept_error.load()) {
    // Bound diagnostics even when running this regression against the old loop.
    if (++accept_calls > 32) {std::this_thread::sleep_for(std::chrono::milliseconds(50));}
    errno = error;
    return -1;
  }
  return __real_accept(fd, address, length);
}

extern "C" int __real_socket(int, int, int);
extern "C" int __wrap_socket(int domain, int type, int protocol)
{
  ++socket_calls;
  return __real_socket(domain, type, protocol);
}

extern "C" int __real_poll(pollfd *, nfds_t, int);
extern "C" int __wrap_poll(pollfd * fds, nfds_t count, int timeout)
{
  if (poll_interruptions) {
    --poll_interruptions;
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
    errno = EINTR;
    return -1;
  }
  return __real_poll(fds, count, timeout);
}

namespace ros2_cuda_ipc_core::backend
{
namespace
{
using Clock = std::chrono::steady_clock;

int fd_count()
{
  auto * directory = opendir("/proc/self/fd");
  if (!directory) {return -1;}
  int count = 0;
  while (readdir(directory)) {++count;}
  closedir(directory);
  return count;
}

std::string unique_socket_path()
{
  uuid_t value;
  uuid_generate(value);
  char text[37];
  uuid_unparse_lower(value, text);
  return build_socket_path(text);
}

class FdTransportHost : public ::testing::Test
{
protected:
  void SetUp() override
  {
    path = unique_socket_path();
    listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    ASSERT_GE(listener, 0);
    sockaddr_un address{};
    address.sun_family = AF_UNIX;
    std::strcpy(address.sun_path, path.c_str());
    ASSERT_EQ(bind(listener, reinterpret_cast<sockaddr *>(&address), sizeof(address)), 0);
    owns_path = true;
    ASSERT_EQ(listen(listener, 1), 0);
    socket_calls = 0;
  }

  void TearDown() override
  {
    poll_interruptions = 0;
    accept_error = 0;
    if (listener >= 0) {EXPECT_EQ(close(listener), 0);}
    if (owns_path) {EXPECT_EQ(unlink(path.c_str()), 0);}
  }

  void expect_timeout()
  {
    SCOPED_TRACE(path);
    const int before = fd_count();
    const auto started = Clock::now();
    EXPECT_FALSE(request_fd_from_publisher(path));
    const auto elapsed = std::chrono::duration<double>(Clock::now() - started).count();
    EXPECT_GE(elapsed, 0.8);
    EXPECT_LT(elapsed, 1.6);
    EXPECT_EQ(fd_count(), before);
    pollfd ready{listener, POLLIN, 0};
    ASSERT_EQ(poll(&ready, 1, 100), 1);
    const int client = accept4(listener, nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK);
    ASSERT_GE(client, 0);
    char byte;
    EXPECT_EQ(recv(client, &byte, 1, 0), 0);
    EXPECT_EQ(close(client), 0);
  }

  int listener = -1;
  bool owns_path = false;
  std::string path;
};

TEST_F(FdTransportHost, MalformedPathsRejectBeforeCreatingSocket)
{
  const int before = fd_count();
  const std::vector<std::string> invalid{
    "", "hold.sock", std::string("\0x", 2), "/tmp/other.sock", std::string(108, 'x'),
    "/tmp/cuda_memory_pool_invalid.sock",
    "/tmp/cuda_memory_pool_00000000-0000-0000-0000-00000000000z.sock",
    path.substr(0, 30) + std::string(1, '\0') + path.substr(31)};
  for (const auto & value : invalid) {
    EXPECT_FALSE(request_fd_from_publisher(value));
  }
  EXPECT_EQ(socket_calls, 0u);
  EXPECT_EQ(fd_count(), before);
}

TEST_F(FdTransportHost, StalledReplyTimesOutAndClosesRequest)
{
  expect_timeout();
}

TEST_F(FdTransportHost, InterruptedPollDoesNotExtendDeadline)
{
  poll_interruptions = 40;
  expect_timeout();
  EXPECT_EQ(poll_interruptions, 0u);
}

TEST_F(FdTransportHost, FullListenBacklogRejectsWithoutBlockingConnect)
{
  sockaddr_un address{};
  address.sun_family = AF_UNIX;
  std::strcpy(address.sun_path, path.c_str());
  std::vector<int> connected;
  bool full = false;
  for (unsigned index = 0; index < 16; ++index) {
    const int client = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (client < 0) {break;}
    if (connect(client, reinterpret_cast<sockaddr *>(&address), sizeof(address)) < 0) {
      full = errno == EAGAIN;
      close(client);
      break;
    }
    connected.push_back(client);
  }
  EXPECT_TRUE(full);
  if (full) {
    const int before = fd_count();
    const auto started = Clock::now();
    EXPECT_FALSE(request_fd_from_publisher(path));
    EXPECT_LT(std::chrono::duration<double>(Clock::now() - started).count(), 0.2);
    EXPECT_EQ(fd_count(), before);
  }
  for (const int client : connected) {EXPECT_EQ(close(client), 0);}
}

TEST(FdServerHost, CanonicalProducerPathTransfersOneCloseOnExecFd)
{
  const auto path = unique_socket_path();
  const int source = open("/dev/null", O_RDONLY | O_CLOEXEC);
  ASSERT_GE(source, 0);
  UnixFdServer server(path, source);
  ASSERT_TRUE(server.start());
  const auto received = request_fd_from_publisher(path);
  ASSERT_TRUE(received);
  EXPECT_EQ(fcntl(*received, F_GETFD), FD_CLOEXEC);
  EXPECT_EQ(close(*received), 0);
  server.stop();
  EXPECT_EQ(close(source), 0);
  EXPECT_EQ(access(path.c_str(), F_OK), -1);
}

TEST(FdServerHost, PersistentAcceptErrorBacksOffAndLimitsDiagnostics)
{
  const auto path = unique_socket_path();
  const int source = open("/dev/null", O_RDONLY | O_CLOEXEC);
  ASSERT_GE(source, 0);
  UnixFdServer server(path, source);
  accept_calls = 0;
  accept_error = EMFILE;
  ::testing::internal::CaptureStderr();
  const bool started = server.start();
  std::this_thread::sleep_for(std::chrono::milliseconds(220));
  const auto stopping = Clock::now();
  server.stop();
  const auto elapsed = std::chrono::duration<double>(Clock::now() - stopping).count();
  accept_error = 0;
  const auto diagnostic = ::testing::internal::GetCapturedStderr();
  ASSERT_TRUE(started);
  EXPECT_GE(accept_calls.load(), 2u);
  EXPECT_LE(accept_calls.load(), 6u);
  EXPECT_LT(elapsed, 0.2);
  const auto first = diagnostic.find("accept(");
  EXPECT_NE(first, std::string::npos);
  if (first != std::string::npos) {
    EXPECT_EQ(diagnostic.find("accept(", first + 1), std::string::npos);
  }
  EXPECT_EQ(close(source), 0);
}
}  // namespace
}  // namespace ros2_cuda_ipc_core::backend
