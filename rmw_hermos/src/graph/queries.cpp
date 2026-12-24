#include "context/handles.hpp"

using namespace rmw_hermos;

extern "C"
{
rmw_ret_t rmw_get_node_names(
  const rmw_node_t * node, rcutils_string_array_t * names, rcutils_string_array_t * namespaces)
{
  return call(node, fast::__rmw_get_node_names, names, namespaces);
}

rmw_ret_t rmw_get_node_names_with_enclaves(
  const rmw_node_t * node, rcutils_string_array_t * names, rcutils_string_array_t * namespaces,
  rcutils_string_array_t * enclaves)
{
  return call(node, fast::__rmw_get_node_names_with_enclaves, names, namespaces, enclaves);
}

rmw_ret_t rmw_count_publishers(const rmw_node_t * node, const char * topic, size_t * count)
{
  return call(node, fast::__rmw_count_publishers, topic, count);
}

rmw_ret_t rmw_count_subscribers(const rmw_node_t * node, const char * topic, size_t * count)
{
  return call(node, fast::__rmw_count_subscribers, topic, count);
}

rmw_ret_t rmw_get_topic_names_and_types(
  const rmw_node_t * node, rcutils_allocator_t * allocator, bool no_demangle,
  rmw_names_and_types_t * names)
{
  return call(node, fast::__rmw_get_topic_names_and_types, allocator, no_demangle, names);
}

rmw_ret_t rmw_get_service_names_and_types(
  const rmw_node_t * node, rcutils_allocator_t * allocator, rmw_names_and_types_t * names)
{
  return call(node, fast::__rmw_get_service_names_and_types, allocator, names);
}

rmw_ret_t rmw_get_publisher_names_and_types_by_node(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * name, const char * ns,
  bool no_demangle, rmw_names_and_types_t * names)
{
  return call(
    node, fast::__rmw_get_publisher_names_and_types_by_node,
    allocator, name, ns, no_demangle, names);
}

rmw_ret_t rmw_get_subscriber_names_and_types_by_node(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * name, const char * ns,
  bool no_demangle, rmw_names_and_types_t * names)
{
  return call(
    node, fast::__rmw_get_subscriber_names_and_types_by_node,
    allocator, name, ns, no_demangle, names);
}

rmw_ret_t rmw_get_service_names_and_types_by_node(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * name, const char * ns,
  rmw_names_and_types_t * names)
{
  return call(node, fast::__rmw_get_service_names_and_types_by_node, allocator, name, ns, names);
}

rmw_ret_t rmw_get_client_names_and_types_by_node(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * name, const char * ns,
  rmw_names_and_types_t * names)
{
  return call(node, fast::__rmw_get_client_names_and_types_by_node, allocator, name, ns, names);
}

rmw_ret_t rmw_get_publishers_info_by_topic(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * topic, bool no_mangle,
  rmw_topic_endpoint_info_array_t * info)
{
  return call(node, fast::__rmw_get_publishers_info_by_topic, allocator, topic, no_mangle, info);
}

rmw_ret_t rmw_get_subscriptions_info_by_topic(
  const rmw_node_t * node, rcutils_allocator_t * allocator, const char * topic, bool no_mangle,
  rmw_topic_endpoint_info_array_t * info)
{
  return call(node, fast::__rmw_get_subscriptions_info_by_topic, allocator, topic, no_mangle, info);
}

rmw_ret_t rmw_qos_profile_check_compatible(
  const rmw_qos_profile_t publisher, const rmw_qos_profile_t subscription,
  rmw_qos_compatibility_type_t * compatibility, char * reason, size_t size)
{
  return fast::__rmw_qos_profile_check_compatible(
    publisher, subscription, compatibility, reason,
    size);
}
}  // extern "C"
