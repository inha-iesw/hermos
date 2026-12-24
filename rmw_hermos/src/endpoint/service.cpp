#include "endpoint/endpoint.hpp"

using namespace rmw_hermos;

extern "C"
{
rmw_service_t * rmw_create_service(
  const rmw_node_t * node, const rosidl_service_type_support_t * type,
  const char * name, const rmw_qos_profile_t * qos)
{
  return create<rmw_service_t>(node, Kind::service, backend().create_service, type, name, qos);
}

rmw_ret_t rmw_destroy_service(rmw_node_t * node, rmw_service_t * service)
{
  return destroy(node, service, fast::__rmw_destroy_service);
}

rmw_client_t * rmw_create_client(
  const rmw_node_t * node, const rosidl_service_type_support_t * type,
  const char * name, const rmw_qos_profile_t * qos)
{
  return create<rmw_client_t>(node, Kind::client, backend().create_client, type, name, qos);
}

rmw_ret_t rmw_destroy_client(rmw_node_t * node, rmw_client_t * client)
{
  return destroy(node, client, fast::__rmw_destroy_client);
}

rmw_ret_t rmw_service_server_is_available(
  const rmw_node_t * node, const rmw_client_t * client, bool * available)
{
  auto ret = check(node);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  ret = check(client);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  if (node->context != handle(client)->owner->context) {
    RMW_SET_ERROR_MSG("client belongs to a different context");
    return RMW_RET_INVALID_ARGUMENT;
  }
  return fast::__rmw_service_server_is_available(
    backend().id, handle(node)->native, handle(client)->native, available);
}

rmw_ret_t rmw_send_request(const rmw_client_t * client, const void * request, int64_t * sequence)
{
  return call(client, fast::__rmw_send_request, request, sequence);
}

rmw_ret_t rmw_take_request(
  const rmw_service_t * service, rmw_service_info_t * header, void * request, bool * taken)
{
  return call(service, fast::__rmw_take_request, header, request, taken);
}

rmw_ret_t rmw_send_response(
  const rmw_service_t * service, rmw_request_id_t * header, void * response)
{
  return call(service, fast::__rmw_send_response, header, response);
}

rmw_ret_t rmw_take_response(
  const rmw_client_t * client, rmw_service_info_t * header, void * response, bool * taken)
{
  return call(client, fast::__rmw_take_response, header, response, taken);
}

rmw_ret_t rmw_service_request_subscription_get_actual_qos(
  const rmw_service_t * service, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(service, fast::__rmw_service_request_subscription_get_actual_qos, qos);
}

rmw_ret_t rmw_service_response_publisher_get_actual_qos(
  const rmw_service_t * service, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(service, fast::__rmw_service_response_publisher_get_actual_qos, qos);
}

rmw_ret_t rmw_client_request_publisher_get_actual_qos(
  const rmw_client_t * client, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(client, fast::__rmw_client_request_publisher_get_actual_qos, qos);
}

rmw_ret_t rmw_client_response_subscription_get_actual_qos(
  const rmw_client_t * client, rmw_qos_profile_t * qos)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(qos, RMW_RET_INVALID_ARGUMENT);
  return call(client, fast::__rmw_client_response_subscription_get_actual_qos, qos);
}

rmw_ret_t rmw_client_set_on_new_response_callback(
  rmw_client_t * client, rmw_event_callback_t callback, const void * user_data)
{
  return call(client, fast::__rmw_client_set_on_new_response_callback, callback, user_data);
}

rmw_ret_t rmw_service_set_on_new_request_callback(
  rmw_service_t * service, rmw_event_callback_t callback, const void * user_data)
{
  return call(service, fast::__rmw_service_set_on_new_request_callback, callback, user_data);
}
}  // extern "C"
