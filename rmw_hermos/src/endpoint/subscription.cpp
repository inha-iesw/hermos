#include "endpoint/endpoint.hpp"

using namespace rmw_hermos;

namespace
{
rmw_ret_t translate_info(rmw_ret_t ret, bool * taken, rmw_message_info_t * info)
{
  if (ret == RMW_RET_OK && *taken) {
    info->publisher_gid.implementation_identifier = identifier;
  }
  return ret;
}
}  // namespace

extern "C"
{
rmw_subscription_t * rmw_create_subscription(
  const rmw_node_t * node, const rosidl_message_type_support_t * type, const char * topic,
  const rmw_qos_profile_t * qos, const rmw_subscription_options_t * options)
{
  return create<rmw_subscription_t>(
    node, Kind::subscription, backend().create_subscription,
    type, topic, qos, options);
}

rmw_ret_t rmw_destroy_subscription(rmw_node_t * node, rmw_subscription_t * subscription)
{
  return destroy(
    node, subscription, [](auto id, auto n, auto s) {
      return fast::__rmw_destroy_subscription(id, n, s);
    });
}

rmw_ret_t rmw_init_subscription_allocation(
  const rosidl_message_type_support_t *, const rosidl_runtime_c__Sequence__bound *,
  rmw_subscription_allocation_t *)
{
  return unsupported_allocation();
}

rmw_ret_t rmw_fini_subscription_allocation(rmw_subscription_allocation_t *)
{
  return unsupported_allocation();
}

rmw_ret_t rmw_take(
  const rmw_subscription_t * sub, void * message, bool * taken,
  rmw_subscription_allocation_t * allocation)
{
  return call(sub, fast::__rmw_take, message, taken, allocation);
}

rmw_ret_t rmw_take_with_info(
  const rmw_subscription_t * sub, void * message, bool * taken, rmw_message_info_t * info,
  rmw_subscription_allocation_t * allocation)
{
  return translate_info(
    call(sub, fast::__rmw_take_with_info, message, taken, info, allocation), taken, info);
}

rmw_ret_t rmw_take_sequence(
  const rmw_subscription_t * sub, size_t count, rmw_message_sequence_t * messages,
  rmw_message_info_sequence_t * infos, size_t * taken, rmw_subscription_allocation_t * allocation)
{
  auto ret = call(sub, fast::__rmw_take_sequence, count, messages, infos, taken, allocation);
  if (ret == RMW_RET_OK) {
    for (size_t i = 0; i < *taken; ++i) {
      infos->data[i].publisher_gid.implementation_identifier = identifier;
    }
  }
  return ret;
}

rmw_ret_t rmw_take_serialized_message(
  const rmw_subscription_t * sub, rmw_serialized_message_t * message, bool * taken,
  rmw_subscription_allocation_t * allocation)
{
  return call(sub, fast::__rmw_take_serialized_message, message, taken, allocation);
}

rmw_ret_t rmw_take_serialized_message_with_info(
  const rmw_subscription_t * sub, rmw_serialized_message_t * message, bool * taken,
  rmw_message_info_t * info, rmw_subscription_allocation_t * allocation)
{
  return translate_info(
    call(sub, fast::__rmw_take_serialized_message_with_info, message, taken, info, allocation),
    taken, info);
}

rmw_ret_t rmw_take_loaned_message(
  const rmw_subscription_t * sub, void ** message, bool * taken, rmw_subscription_allocation_t *)
{
  return call(sub, fast::__rmw_take_loaned_message_internal, message, taken, nullptr);
}

rmw_ret_t rmw_take_loaned_message_with_info(
  const rmw_subscription_t * sub, void ** message, bool * taken,
  rmw_message_info_t * info, rmw_subscription_allocation_t *)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(info, RMW_RET_INVALID_ARGUMENT);
  return translate_info(
    call(sub, fast::__rmw_take_loaned_message_internal, message, taken, info), taken, info);
}

rmw_ret_t rmw_return_loaned_message_from_subscription(
  const rmw_subscription_t * sub, void * message)
{
  return call(sub, fast::__rmw_return_loaned_message_from_subscription, message);
}

rmw_ret_t rmw_subscription_count_matched_publishers(const rmw_subscription_t * sub, size_t * count)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(count, RMW_RET_INVALID_ARGUMENT);
  return call(sub, fast::__rmw_subscription_count_matched_publishers, count);
}

rmw_ret_t rmw_subscription_get_actual_qos(const rmw_subscription_t * sub, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(sub, fast::__rmw_subscription_get_actual_qos, qos);
}

rmw_ret_t rmw_subscription_get_network_flow_endpoints(
  const rmw_subscription_t * sub, rcutils_allocator_t * allocator,
  rmw_network_flow_endpoint_array_t * endpoints)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(allocator, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(endpoints, RMW_RET_INVALID_ARGUMENT);
  return call(sub, fast::__rmw_subscription_get_network_flow_endpoints, allocator, endpoints);
}

rmw_ret_t rmw_subscription_set_content_filter(
  rmw_subscription_t * sub, const rmw_subscription_content_filter_options_t * options)
{
  auto ret = check(sub);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto native = handle(sub)->native;
  ret = backend().set_filter(native, options);
  sub->is_cft_enabled = native->is_cft_enabled;
  return ret;
}

rmw_ret_t rmw_subscription_get_content_filter(
  const rmw_subscription_t * sub, rcutils_allocator_t * allocator,
  rmw_subscription_content_filter_options_t * options)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(allocator, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(options, RMW_RET_INVALID_ARGUMENT);
  return call(sub, fast::__rmw_subscription_get_content_filter, allocator, options);
}

rmw_ret_t rmw_subscription_set_on_new_message_callback(
  rmw_subscription_t * sub, rmw_event_callback_t callback, const void * user_data)
{
  return call(sub, fast::__rmw_subscription_set_on_new_message_callback, callback, user_data);
}
}  // extern "C"
