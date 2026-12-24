#include "dds/fastdds/backend.hpp"

using rmw_hermos::backend;

extern "C"
{
const char * rmw_get_serialization_format()
{
  return backend().ready() ? backend().serialization_format() : nullptr;
}

rmw_ret_t rmw_serialize(
  const void * message, const rosidl_message_type_support_t * type,
  rmw_serialized_message_t * bytes)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(message, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(type, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(bytes, RMW_RET_INVALID_ARGUMENT);
  return backend().ready() ? backend().serialize(message, type, bytes) : RMW_RET_ERROR;
}

rmw_ret_t rmw_deserialize(
  const rmw_serialized_message_t * bytes, const rosidl_message_type_support_t * type,
  void * message)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(bytes, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(type, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(message, RMW_RET_INVALID_ARGUMENT);
  return backend().ready() ? backend().deserialize(bytes, type, message) : RMW_RET_ERROR;
}

rmw_ret_t rmw_get_serialized_message_size(
  const rosidl_message_type_support_t * type, const rosidl_runtime_c__Sequence__bound * bounds,
  size_t * size)
{
  return backend().ready() ? backend().serialized_size(type, bounds, size) : RMW_RET_ERROR;
}
}  // extern "C"
