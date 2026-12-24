#pragma once

#include "context/handles.hpp"

namespace rmw_hermos
{
// Public endpoint names and options are borrowed from their private DDS
// owner. Only the latter is passed to the DDS destructors.
template<typename T, typename Factory, typename ... Args>
T * create(const rmw_node_t * node, Kind kind, Factory factory, Args ... args)
{
  if (check(node) != RMW_RET_OK || !active(node->context)) {
    return nullptr;
  }
  auto endpoint = allocate<Handle<T>>();
  if (!endpoint) {
    return nullptr;
  }
  // Register the private token before the factory can change the graph.
  if (!registry().attach(endpoint.get(), kind, nullptr, context_of(node->context))) {
    return nullptr;
  }
  auto native = factory(handle(node)->native, args ...);
  if (!native) {
    registry().detach(endpoint.get());
    return nullptr;
  }
  endpoint->native = native;
  endpoint->owner = node;
  endpoint->source = &native->data;
  auto token = static_cast<Condition *>(endpoint.get());
  if constexpr (std::is_same_v<T, rmw_publisher_t>) {
    endpoint->value = {identifier, token, native->topic_name, native->options,
      native->can_loan_messages};
  } else if constexpr (std::is_same_v<T, rmw_subscription_t>) {
    endpoint->value = {identifier, token, native->topic_name, native->options,
      native->can_loan_messages, native->is_cft_enabled};
  } else {
    endpoint->value = {identifier, token, native->service_name};
  }
  ++handle(node)->endpoints;
  return &endpoint.release()->value;
}

template<typename T, typename Destroy>
rmw_ret_t destroy(rmw_node_t * node, T * endpoint, Destroy fn)
{
  auto ret = check(node);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  ret = check(endpoint);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto state = handle(endpoint);
  if (state->owner != node) {
    RMW_SET_ERROR_MSG("endpoint belongs to another node");
    return RMW_RET_INVALID_ARGUMENT;
  }
  registry().detach(state);
  ret = fn(backend().id, handle(node)->native, state->native);
  --handle(node)->endpoints;
  delete state;
  return ret;
}

// Humble Fast DDS 6.2.10 doesn't implement either allocation lifecycle.
inline rmw_ret_t unsupported_allocation()
{
  RMW_SET_ERROR_MSG("Fast DDS does not support preallocated publish/take resources");
  return RMW_RET_UNSUPPORTED;
}
}  // namespace rmw_hermos
