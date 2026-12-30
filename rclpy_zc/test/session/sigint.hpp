#pragma once

#include <signal.h>

#include <cerrno>
#include <system_error>

namespace session_test
{
// A process can inherit SIG_IGN or install a handler before opening a session.
inline struct sigaction sigint_action()
{
  struct sigaction action {};
  if (sigaction(SIGINT, nullptr, &action) != 0) {
    throw std::system_error(errno, std::generic_category(), "reading SIGINT handler");
  }
  return action;
}

inline bool has_sigint_handler(const struct sigaction & expected)
{
  const auto current = sigint_action();
  if ((current.sa_flags ^ expected.sa_flags) & SA_SIGINFO) {return false;}
  return (current.sa_flags & SA_SIGINFO) ?
    current.sa_sigaction == expected.sa_sigaction : current.sa_handler == expected.sa_handler;
}
}  // namespace session_test
