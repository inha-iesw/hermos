#pragma once

#include <atomic>
#include <memory>
#include <mutex>
#include <new>
#include <type_traits>
#include <unordered_set>

#include "dds/fastdds/backend.hpp"
#include "rmw_fastrtps_shared_cpp/rmw_context_impl.hpp"

namespace rmw_hermos
{
enum class Kind {publisher, subscription, service, client, guard};

struct Context
{
  const rmw_context_t * owner = nullptr;
  rmw_context_t dds{};
  rmw_context_impl_t state{};
};

struct Condition
{
  Kind kind;
  void ** source;
  // Compared by detach_all only. A standalone guard may outlive its context.
  const Context * context;
};

// rmw_wait takes arrays of opaque data pointers, except for events, which
// carry the whole rmw_event_t. Only resolve tokens registered here. Humble
// requires one context per wait, but executors do mix contexts and Fast DDS
// accepts it, so the registry covers every context in the process.
// Never call into DDS while holding the mutex.
struct Registry
{
  std::mutex mutex;
  std::unordered_set<Condition *> conditions;

  bool attach(Condition * token, Kind kind, void ** source, const Context * context);
  void detach(Condition * token);
  void detach_all(const Context * context);
};

Registry & registry();

inline Context * context_of(const rmw_context_t * context)
{
  return reinterpret_cast<Context *>(context->impl);
}

inline rmw_ret_t check_context(const rmw_context_t * context)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(context, RMW_RET_INVALID_ARGUMENT);
  if (context->implementation_identifier && context->implementation_identifier != identifier) {
    RMW_SET_ERROR_MSG("context belongs to another RMW implementation");
    return RMW_RET_INCORRECT_RMW_IMPLEMENTATION;
  }
  if (!context->implementation_identifier || !context->impl) {
    RMW_SET_ERROR_MSG("uninitialized context");
    return RMW_RET_INVALID_ARGUMENT;
  }
  if (context_of(context)->owner != context) {
    RMW_SET_ERROR_MSG("context does not own this implementation");
    return RMW_RET_INVALID_ARGUMENT;
  }
  return RMW_RET_OK;
}

inline bool active(const rmw_context_t * context)
{
  if (check_context(context) != RMW_RET_OK) {
    return false;
  }
  if (context_of(context)->state.is_shutdown) {
    RMW_SET_ERROR_MSG("cannot create entities after shutdown");
    return false;
  }
  return true;
}

// Allocate before registering a DDS entity. A failed allocation then needs
// no graph update or compensating DDS operation.
template<typename T>
std::unique_ptr<T> allocate()
{
  std::unique_ptr<T> p(new (std::nothrow) T{});
  if (!p) {
    RMW_SET_ERROR_MSG("failed to allocate rmw_hermos state");
  }
  return p;
}

template<typename T>
struct Handle : Condition
{
  T value{};
  T * native = nullptr;
  const rmw_node_t * owner = nullptr;
};

template<>
struct Handle<rmw_node_t>
{
  rmw_node_t value{};
  rmw_node_t * native = nullptr;
  Handle<rmw_guard_condition_t> graph{};
  std::atomic_size_t endpoints{0};
};

template<typename T>
Handle<T> * handle(const T * value)
{
  return static_cast<Handle<T> *>(static_cast<Condition *>(value->data));
}

inline Handle<rmw_node_t> * handle(const rmw_node_t * value)
{
  return static_cast<Handle<rmw_node_t> *>(value->data);
}

template<typename T>
rmw_ret_t check(const T * value)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(value, RMW_RET_INVALID_ARGUMENT);
  if (value->implementation_identifier != identifier) {
    RMW_SET_ERROR_MSG("handle belongs to another RMW implementation");
    return RMW_RET_INCORRECT_RMW_IMPLEMENTATION;
  }
  RMW_CHECK_ARGUMENT_FOR_NULL(value->data, RMW_RET_INVALID_ARGUMENT);
  if (&handle(value)->value != value) {
    RMW_SET_ERROR_MSG("handle does not own this resource");
    return RMW_RET_INVALID_ARGUMENT;
  }
  return RMW_RET_OK;
}

// Shared Fast DDS operations with an identifier always receive the private
// identifier alongside the original, unmodified DDS handle.
template<typename T, typename Func, typename ... Args>
rmw_ret_t call(const T * value, Func fn, Args ... args)
{
  auto ret = check(value);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto native = handle(value)->native;
  if constexpr (std::is_invocable_v<Func, T *, Args...>) {
    return fn(native, args ...);
  } else {
    return fn(native->implementation_identifier, native, args ...);
  }
}
}  // namespace rmw_hermos
