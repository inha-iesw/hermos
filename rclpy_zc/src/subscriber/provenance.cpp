// Copyright 2026 rclpy zerocopy maintainers
// SPDX-License-Identifier: Apache-2.0
#include "provenance.hpp"
#include <fcntl.h>
#include <unistd.h>
#include <cerrno>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string_view>

namespace rclpy_hermos
{
namespace
{
constexpr char kShmPrefix[] = "/dev/shm/hermos@";

struct Mapping
{
  std::uintptr_t begin, end;
  std::uint64_t major, minor, inode, publisher;
};
[[noreturn]] void reject()
{
  throw std::runtime_error(
          "subscriber Tensor requires a read-only Hermos mapping from another process");
}
void spaces(const char *& cursor, const char * end)
{
  while (cursor != end && *cursor == ' ') {++cursor;}
}
template<typename T>
void number(const char *& cursor, const char * end, T & value, int base)
{
  const auto parsed = std::from_chars(cursor, end, value, base);
  if (parsed.ec != std::errc{}) {reject();}
  cursor = parsed.ptr;
}
void separator(const char *& cursor, const char * end, char expected)
{
  if (cursor == end || *cursor++ != expected) {reject();}
}
void identity(const char * cursor, const char * end, Mapping & map)
{
  spaces(cursor, end);
  if (end - cursor < 5 || std::string_view(cursor, 5) != "r--s ") {reject();}
  cursor += 5;
  std::uint64_t offset;
  spaces(cursor, end);
  number(cursor, end, offset, 16);
  separator(cursor, end, ' ');
  spaces(cursor, end);
  number(cursor, end, map.major, 16);
  separator(cursor, end, ':');
  number(cursor, end, map.minor, 16);
  separator(cursor, end, ' ');
  spaces(cursor, end);
  number(cursor, end, map.inode, 10);
  separator(cursor, end, ' ');
  spaces(cursor, end);
  auto name = std::string_view(cursor, end - cursor);
  constexpr std::string_view deleted = " (deleted)";
  if (name.size() >= deleted.size() &&
    name.substr(name.size() - deleted.size()) == deleted)
  {
    name.remove_suffix(deleted.size());
  }
  constexpr std::string_view prefix = kShmPrefix;
  if (name.substr(0, prefix.size()) != prefix) {reject();}
  name.remove_prefix(prefix.size());
  cursor = name.data();
  end = cursor + name.size();
  number(cursor, end, map.publisher, 10);
  if (cursor != end || !map.inode || !map.publisher ||
    map.publisher > std::numeric_limits<pid_t>::max() ||
    map.publisher == static_cast<std::uint64_t>(getpid())) {reject();}
}
bool same_file(const Mapping & a, const Mapping & b)
{
  return a.major == b.major && a.minor == b.minor && a.inode == b.inode &&
         a.publisher == b.publisher;
}
struct Range {std::uintptr_t cursor, end;};
struct MapsFile
{
  int descriptor{open("/proc/self/maps", O_RDONLY | O_CLOEXEC)};
  ~MapsFile() {if (descriptor >= 0) {close(descriptor);}}
};
Range range(const void * pointer, std::size_t bytes)
{
  const auto address = reinterpret_cast<std::uintptr_t>(pointer);
  if (!bytes || bytes > std::numeric_limits<std::uintptr_t>::max() - address) {reject();}
  return {address, address + bytes};
}
}  // namespace

void require_readonly_mapping(
  const void * root, std::size_t root_bytes, const void * data, std::size_t data_bytes)
{
  Range ranges[] = {range(root, root_bytes), data_bytes ? range(data, data_bytes) : Range{0, 0}};
  const MapsFile maps;
  if (maps.descriptor < 0) {reject();}
  Mapping origin{};
  char buffer[65536];
  std::size_t remaining = 0;
  // Maps are address-ordered. Parse file identity only for the two requested ranges,
  // and stop after covering both; never cache mappings across mmap/munmap reuse.
  for (;;) {
    const auto count = read(maps.descriptor, buffer + remaining, sizeof(buffer) - remaining);
    if (count < 0 && errno == EINTR) {continue;}
    if (count <= 0) {reject();}
    const auto * end = buffer + remaining + count;
    const char * cursor = buffer;
    while (const auto * newline = static_cast<const char *>(
        std::memchr(cursor, '\n', end - cursor)))
    {
      const auto * fields = cursor;
      cursor = newline + 1;
      Mapping map{};
      number(fields, newline, map.begin, 16);
      separator(fields, newline, '-');
      number(fields, newline, map.end, 16);
      if (map.begin >= map.end) {reject();}
      bool needed = false;
      for (const auto & requested : ranges) {
        if (requested.cursor == requested.end) {continue;}
        if (requested.cursor < map.begin) {reject();}
        needed |= requested.cursor < map.end;
      }
      if (!needed) {continue;}
      identity(fields, newline, map);
      if (!origin.inode) {origin = map;} else if (!same_file(origin, map)) {reject();}
      for (auto & requested : ranges) {
        if (requested.cursor >= map.begin && requested.cursor < map.end) {
          requested.cursor = requested.end < map.end ? requested.end : map.end;
        }
      }
      if (ranges[0].cursor == ranges[0].end && ranges[1].cursor == ranges[1].end) {return;}
    }
    remaining = end - cursor;
    // Preserve a line split across reads, but reject anything beyond the bounded buffer.
    if (remaining == sizeof(buffer)) {reject();}
    std::memmove(buffer, cursor, remaining);
  }
}
}  // namespace rclpy_hermos
