#pragma once

#include "rmw/get_network_flow_endpoints.h"
#include "rmw/get_node_info_and_types.h"
#include "rmw/get_service_names_and_types.h"
#include "rmw/get_topic_endpoint_info.h"
#include "rmw/get_topic_names_and_types.h"
#include "rmw/rmw.h"
#include "rmw_fastrtps_shared_cpp/rmw_common.hpp"

namespace rmw_hermos
{
namespace fast = rmw_fastrtps_shared_cpp;
inline constexpr char identifier[] = "rmw_hermos";

// Only the concrete Fast DDS plugin can construct its participant, register
// generated type support, and update the DDS graph. Resolve those calls by
// library handle; linking the plugin would introduce a second public RMW ABI.
class Backend
{
public:
  Backend();
  ~Backend();
  Backend(const Backend &) = delete;
  Backend & operator=(const Backend &) = delete;

  bool ready() const;
  const char * id = nullptr;
  decltype(&::rmw_create_node) create_node = nullptr;
  decltype(&::rmw_destroy_node) destroy_node = nullptr;
  decltype(&::rmw_create_publisher) create_publisher = nullptr;
  decltype(&::rmw_create_subscription) create_subscription = nullptr;
  decltype(&::rmw_create_client) create_client = nullptr;
  decltype(&::rmw_create_service) create_service = nullptr;
  decltype(&::rmw_subscription_set_content_filter) set_filter = nullptr;
  decltype(&::rmw_get_serialization_format) serialization_format = nullptr;
  decltype(&::rmw_get_serialized_message_size) serialized_size = nullptr;
  decltype(&::rmw_serialize) serialize = nullptr;
  decltype(&::rmw_deserialize) deserialize = nullptr;

private:
  template<typename F>
  bool bind(F & fn, const char * name);

  void * library_ = nullptr;
  char error_[512]{};
};

const Backend & backend();
}  // namespace rmw_hermos
