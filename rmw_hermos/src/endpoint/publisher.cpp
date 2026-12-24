#include "endpoint/endpoint.hpp"

using namespace rmw_hermos;

extern "C"
{
rmw_publisher_t * rmw_create_publisher(
  const rmw_node_t * node, const rosidl_message_type_support_t * type, const char * topic,
  const rmw_qos_profile_t * qos, const rmw_publisher_options_t * options)
{
  return create<rmw_publisher_t>(
    node, Kind::publisher, backend().create_publisher,
    type, topic, qos, options);
}

rmw_ret_t rmw_destroy_publisher(rmw_node_t * node, rmw_publisher_t * publisher)
{
  return destroy(node, publisher, fast::__rmw_destroy_publisher);
}

rmw_ret_t rmw_init_publisher_allocation(
  const rosidl_message_type_support_t *, const rosidl_runtime_c__Sequence__bound *,
  rmw_publisher_allocation_t *)
{
  return unsupported_allocation();
}

rmw_ret_t rmw_fini_publisher_allocation(rmw_publisher_allocation_t *)
{
  return unsupported_allocation();
}

rmw_ret_t rmw_publish(
  const rmw_publisher_t * publisher, const void * message, rmw_publisher_allocation_t * allocation)
{
  return call(publisher, fast::__rmw_publish, message, allocation);
}

rmw_ret_t rmw_publish_serialized_message(
  const rmw_publisher_t * publisher, const rmw_serialized_message_t * message,
  rmw_publisher_allocation_t * allocation)
{
  return call(publisher, fast::__rmw_publish_serialized_message, message, allocation);
}

rmw_ret_t rmw_borrow_loaned_message(
  const rmw_publisher_t * publisher, const rosidl_message_type_support_t * type, void ** message)
{
  return call(publisher, fast::__rmw_borrow_loaned_message, type, message);
}

rmw_ret_t rmw_publish_loaned_message(
  const rmw_publisher_t * publisher, void * message, rmw_publisher_allocation_t * allocation)
{
  return call(publisher, fast::__rmw_publish_loaned_message, message, allocation);
}

rmw_ret_t rmw_return_loaned_message_from_publisher(
  const rmw_publisher_t * publisher,
  void * message)
{
  return call(publisher, fast::__rmw_return_loaned_message_from_publisher, message);
}

rmw_ret_t rmw_publisher_assert_liveliness(const rmw_publisher_t * publisher)
{
  return call(publisher, fast::__rmw_publisher_assert_liveliness);
}

rmw_ret_t rmw_publisher_wait_for_all_acked(const rmw_publisher_t * publisher, rmw_time_t timeout)
{
  return call(publisher, fast::__rmw_publisher_wait_for_all_acked, timeout);
}

rmw_ret_t rmw_publisher_count_matched_subscriptions(
  const rmw_publisher_t * publisher, size_t * count)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(count, RMW_RET_INVALID_ARGUMENT);
  return call(publisher, fast::__rmw_publisher_count_matched_subscriptions, count);
}

rmw_ret_t rmw_publisher_get_actual_qos(
  const rmw_publisher_t * publisher, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(publisher, fast::__rmw_publisher_get_actual_qos, qos);
}

rmw_ret_t rmw_publisher_get_network_flow_endpoints(
  const rmw_publisher_t * publisher, rcutils_allocator_t * allocator,
  rmw_network_flow_endpoint_array_t * endpoints)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(allocator, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(endpoints, RMW_RET_INVALID_ARGUMENT);
  return call(publisher, fast::__rmw_publisher_get_network_flow_endpoints, allocator, endpoints);
}

rmw_ret_t rmw_get_gid_for_publisher(const rmw_publisher_t * publisher, rmw_gid_t * gid)
{
  auto ret = call(publisher, fast::__rmw_get_gid_for_publisher, gid);
  if (ret == RMW_RET_OK) {
    gid->implementation_identifier = identifier;
  }
  return ret;
}

rmw_ret_t rmw_compare_gids_equal(const rmw_gid_t * first, const rmw_gid_t * second, bool * equal)
{
  return fast::__rmw_compare_gids_equal(identifier, first, second, equal);
}
}  // extern "C"
