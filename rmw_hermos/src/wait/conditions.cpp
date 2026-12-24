#include "wait/event.hpp"

using namespace rmw_hermos;

namespace
{
template<typename T>
rmw_ret_t init_event(rmw_event_t * event, const T * endpoint, rmw_event_type_t type)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(event, RMW_RET_INVALID_ARGUMENT);
  auto ret = check(endpoint);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto state = handle(endpoint);
  if (!matches_event(state->kind, type)) {
    RMW_SET_ERROR_MSG("unsupported event for this endpoint");
    return RMW_RET_UNSUPPORTED;
  }
  rmw_event_t native{};
  ret = fast::__rmw_init_event(
    backend().id, &native, state->native->implementation_identifier, state->native->data, type);
  if (ret == RMW_RET_OK) {
    *event = {identifier, endpoint->data, type};
  }
  return ret;
}
}  // namespace

extern "C"
{
rmw_ret_t rmw_publisher_event_init(
  rmw_event_t * event, const rmw_publisher_t * publisher, rmw_event_type_t type)
{
  return init_event(event, publisher, type);
}

rmw_ret_t rmw_subscription_event_init(
  rmw_event_t * event, const rmw_subscription_t * subscription, rmw_event_type_t type)
{
  return init_event(event, subscription, type);
}

rmw_ret_t rmw_event_set_callback(
  rmw_event_t * event, rmw_event_callback_t callback, const void * user_data)
{
  rmw_event_t native{};
  auto ret = native_event(event, native);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  return fast::__rmw_event_set_callback(&native, callback, user_data);
}

rmw_ret_t rmw_take_event(const rmw_event_t * event, void * info, bool * taken)
{
  rmw_event_t native{};
  auto ret = native_event(event, native);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  return fast::__rmw_take_event(backend().id, &native, info, taken);
}

rmw_guard_condition_t * rmw_create_guard_condition(rmw_context_t * context)
{
  if (!active(context)) {
    return nullptr;
  }
  auto guard = allocate<Handle<rmw_guard_condition_t>>();
  if (!guard) {
    return nullptr;
  }
  try {
    guard->native = fast::__rmw_create_guard_condition(backend().id);
  } catch (const std::bad_alloc &) {
    RMW_SET_ERROR_MSG("failed to allocate DDS guard condition");
    return nullptr;
  }
  if (!guard->native) {
    return nullptr;
  }
  if (!registry().attach(
      guard.get(), Kind::guard, &guard->native->data, context_of(context)))
  {
    fast::__rmw_destroy_guard_condition(guard->native);
    return nullptr;
  }
  guard->value = {identifier, static_cast<Condition *>(guard.get()), context};
  return &guard.release()->value;
}

rmw_ret_t rmw_destroy_guard_condition(rmw_guard_condition_t * guard)
{
  auto ret = check(guard);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto state = handle(guard);
  if (state->owner) {
    RMW_SET_ERROR_MSG("graph guard condition belongs to the node");
    return RMW_RET_INVALID_ARGUMENT;
  }
  // guard->context may already be finalized and freed.
  registry().detach(state);
  ret = fast::__rmw_destroy_guard_condition(state->native);
  delete state;
  return ret;
}

rmw_ret_t rmw_trigger_guard_condition(const rmw_guard_condition_t * guard)
{
  return call(guard, fast::__rmw_trigger_guard_condition);
}
}  // extern "C"
