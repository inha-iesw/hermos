#include "context/session.hpp"

#include "rmw/qos_profiles.h"
#include "rosidl_typesupport_cpp/service_type_support.hpp"
#include "std_srvs/srv/set_bool.hpp"

TEST_F(Session, service_qos_and_notification_registration)
{
  auto type = rosidl_typesupport_cpp::get_service_type_support_handle<std_srvs::srv::SetBool>();
  auto qos = rmw_qos_profile_services_default;
  auto service = rmw_create_service(node, type, "/wp8/toggle", &qos);
  auto client = rmw_create_client(node, type, "/wp8/toggle", &qos);
  ASSERT_NE(nullptr, service);
  ASSERT_NE(nullptr, client);
  EXPECT_EQ(id, service->implementation_identifier);
  EXPECT_EQ(id, client->implementation_identifier);
  rmw_qos_profile_t request_pub{}, request_sub{}, reply_pub{}, reply_sub{};
  EXPECT_EQ(RMW_RET_OK, rmw_service_request_subscription_get_actual_qos(service, &request_sub));
  EXPECT_EQ(RMW_RET_OK, rmw_client_request_publisher_get_actual_qos(client, &request_pub));
  EXPECT_EQ(RMW_RET_OK, rmw_client_response_subscription_get_actual_qos(client, &reply_sub));
  EXPECT_EQ(RMW_RET_OK, rmw_service_response_publisher_get_actual_qos(service, &reply_pub));
  EXPECT_EQ(qos.reliability, request_pub.reliability);
  EXPECT_EQ(qos.reliability, request_sub.reliability);
  EXPECT_EQ(qos.reliability, reply_pub.reliability);
  EXPECT_EQ(qos.reliability, reply_sub.reliability);
  auto on_data = [](const void *, size_t) {};
  EXPECT_EQ(RMW_RET_OK, rmw_client_set_on_new_response_callback(client, on_data, client));
  EXPECT_EQ(RMW_RET_OK, rmw_service_set_on_new_request_callback(service, on_data, service));
  EXPECT_EQ(RMW_RET_OK, rmw_client_set_on_new_response_callback(client, nullptr, nullptr));
  EXPECT_EQ(RMW_RET_OK, rmw_service_set_on_new_request_callback(service, nullptr, nullptr));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_client(node, client));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_service(node, service));
}
