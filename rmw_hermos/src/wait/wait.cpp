#include "wait/event.hpp"

#include <vector>

using namespace rmw_hermos;

namespace
{
// Each wait set is used by one waiter at a time. Keep its scratch arrays
// across calls and never temporarily overwrite the caller's condition tokens.
struct WaitSet
{
  rmw_wait_set_t value{};
  rmw_wait_set_t * native = nullptr;
  std::vector<void *> subscriptions, guards, services, clients, events;
  std::vector<rmw_event_t> event_handles;
};

rmw_ret_t validate(rmw_wait_set_t * set)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(set, RMW_RET_INVALID_ARGUMENT);
  if (set->implementation_identifier != identifier) {
    RMW_SET_ERROR_MSG("wait set belongs to another RMW implementation");
    return RMW_RET_INCORRECT_RMW_IMPLEMENTATION;
  }
  auto state = static_cast<WaitSet *>(set->data);
  if (!state || &state->value != set) {
    RMW_SET_ERROR_MSG("invalid wait set owner");
    return RMW_RET_INVALID_ARGUMENT;
  }
  return RMW_RET_OK;
}

bool translate(
  const Registry & live, Kind kind, size_t count, void ** tokens, std::vector<void *> & output)
{
  if (count && !tokens) {
    RMW_SET_ERROR_MSG("null array of wait conditions");
    return false;
  }
  output.resize(count);
  for (size_t i = 0; i < count; ++i) {
    auto condition = static_cast<Condition *>(tokens[i]);
    if (!live.conditions.count(condition) || condition->kind != kind || !condition->source) {
      RMW_SET_ERROR_MSG("invalid wait condition");
      return false;
    }
    output[i] = *condition->source;
  }
  return true;
}

void filter(void ** tokens, const std::vector<void *> & results)
{
  for (size_t i = 0; i < results.size(); ++i) {
    if (!results[i]) {
      tokens[i] = nullptr;
    }
  }
}
}  // namespace

extern "C"
{
rmw_wait_set_t * rmw_create_wait_set(rmw_context_t * context, size_t max_conditions)
{
  if (!active(context)) {
    return nullptr;
  }
  auto set = allocate<WaitSet>();
  if (!set) {
    return nullptr;
  }
  // Fast DDS only checks the context's identifier. The set may outlive it.
  set->native =
    fast::__rmw_create_wait_set(backend().id, &context_of(context)->dds, max_conditions);
  if (!set->native) {
    return nullptr;
  }
  set->value = {identifier, nullptr, set.get()};
  return &set.release()->value;
}

rmw_ret_t rmw_destroy_wait_set(rmw_wait_set_t * set)
{
  auto ret = validate(set);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto state = static_cast<WaitSet *>(set->data);
  ret = fast::__rmw_destroy_wait_set(backend().id, state->native);
  delete state;
  return ret;
}

rmw_ret_t rmw_wait(
  rmw_subscriptions_t * subscriptions, rmw_guard_conditions_t * guards,
  rmw_services_t * services, rmw_clients_t * clients, rmw_events_t * events,
  rmw_wait_set_t * set, const rmw_time_t * timeout)
{
  auto ret = validate(set);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto & state = *static_cast<WaitSet *>(set->data);
  auto & live = registry();
  auto sub = subscriptions ? *subscriptions : rmw_subscriptions_t{};
  auto guard = guards ? *guards : rmw_guard_conditions_t{};
  auto service = services ? *services : rmw_services_t{};
  auto client = clients ? *clients : rmw_clients_t{};
  auto event = events ? *events : rmw_events_t{};
  try {
    // Release the registry lock before waiting. Shutdown and callbacks must
    // be able to trigger a guard and create entities while a thread sleeps.
    std::lock_guard<std::mutex> lock(live.mutex);
    if (!translate(
        live, Kind::subscription, sub.subscriber_count, sub.subscribers,
        state.subscriptions) ||
      !translate(
        live, Kind::guard, guard.guard_condition_count, guard.guard_conditions,
        state.guards) ||
      !translate(live, Kind::service, service.service_count, service.services, state.services) ||
      !translate(live, Kind::client, client.client_count, client.clients, state.clients))
    {
      return RMW_RET_INVALID_ARGUMENT;
    }
    if (event.event_count && !event.events) {
      RMW_SET_ERROR_MSG("null array of wait events");
      return RMW_RET_INVALID_ARGUMENT;
    }
    state.event_handles.resize(event.event_count);
    state.events.resize(event.event_count);
    for (size_t i = 0; i < event.event_count; ++i) {
      ret = native_event(
        static_cast<rmw_event_t *>(event.events[i]), state.event_handles[i], &live);
      if (ret != RMW_RET_OK) {
        return ret;
      }
      state.events[i] = &state.event_handles[i];
    }
  } catch (const std::exception & e) {
    RMW_SET_ERROR_MSG(e.what());
    return RMW_RET_BAD_ALLOC;
  }

  sub.subscribers = state.subscriptions.data();
  guard.guard_conditions = state.guards.data();
  service.services = state.services.data();
  client.clients = state.clients.data();
  event.events = state.events.data();
  ret = fast::__rmw_wait(
    backend().id, &sub, &guard, &service, &client, &event, state.native, timeout);
  if (ret == RMW_RET_OK || ret == RMW_RET_TIMEOUT) {
    if (subscriptions) {filter(subscriptions->subscribers, state.subscriptions);}
    if (guards) {filter(guards->guard_conditions, state.guards);}
    if (services) {filter(services->services, state.services);}
    if (clients) {filter(clients->clients, state.clients);}
    if (events) {filter(events->events, state.events);}
  }
  return ret;
}
}  // extern "C"
