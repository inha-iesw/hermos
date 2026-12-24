#include "context/session.hpp"

#include <chrono>
#include <thread>

#include "rmw/get_network_flow_endpoints.h"
#include "rmw/qos_profiles.h"
#include "rosidl_typesupport_cpp/message_type_support.hpp"
#include "std_msgs/msg/u_int64.hpp"

using namespace std::chrono_literals;
using Message = std_msgs::msg::UInt64;

class Endpoints : public Session
{
protected:
  const rosidl_message_type_support_t * type =
    rosidl_typesupport_cpp::get_message_type_support_handle<Message>();
  rmw_publisher_t * pub = nullptr;
  rmw_subscription_t * sub = nullptr;

  void SetUp() override
  {
    ASSERT_NO_FATAL_FAILURE(Session::SetUp());
    auto po = rmw_get_default_publisher_options();
    auto so = rmw_get_default_subscription_options();
    pub = rmw_create_publisher(node, type, "/wp8/data", &rmw_qos_profile_default, &po);
    sub = rmw_create_subscription(node, type, "/wp8/data", &rmw_qos_profile_default, &so);
    ASSERT_NE(nullptr, pub) << rmw_get_error_string().str;
    ASSERT_NE(nullptr, sub) << rmw_get_error_string().str;
    EXPECT_EQ(id, pub->implementation_identifier);
    EXPECT_EQ(id, sub->implementation_identifier);
  }

  void TearDown() override
  {
    rmw_reset_error();
    if (sub) {
      EXPECT_EQ(RMW_RET_OK, rmw_destroy_subscription(node, sub));
    }
    if (pub) {
      EXPECT_EQ(RMW_RET_OK, rmw_destroy_publisher(node, pub));
    }
    Session::TearDown();
  }
};

TEST_F(Endpoints, actual_qos_and_flow_endpoints)
{
  rmw_qos_profile_t writer{}, reader{};
  EXPECT_EQ(RMW_RET_OK, rmw_publisher_get_actual_qos(pub, &writer));
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_get_actual_qos(sub, &reader));
  rmw_qos_compatibility_type_t compatible{};
  EXPECT_EQ(RMW_RET_OK, rmw_qos_profile_check_compatible(writer, reader, &compatible, nullptr, 0));
  EXPECT_EQ(RMW_QOS_COMPATIBILITY_OK, compatible);
  size_t matched = 0;
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_count_matched_publishers(sub, &matched));
  EXPECT_EQ(RMW_RET_OK, rmw_publisher_assert_liveliness(pub));
  const rmw_time_t timeout{1, 0};
  EXPECT_EQ(RMW_RET_OK, rmw_publisher_wait_for_all_acked(pub, timeout));
  auto allocator = rcutils_get_default_allocator();
  auto endpoints = rmw_get_zero_initialized_network_flow_endpoint_array();
  ASSERT_EQ(RMW_RET_OK, rmw_publisher_get_network_flow_endpoints(pub, &allocator, &endpoints));
  EXPECT_EQ(RMW_RET_OK, rmw_network_flow_endpoint_array_fini(&endpoints));
  ASSERT_EQ(RMW_RET_OK, rmw_subscription_get_network_flow_endpoints(sub, &allocator, &endpoints));
  EXPECT_EQ(RMW_RET_OK, rmw_network_flow_endpoint_array_fini(&endpoints));
}

TEST_F(Endpoints, event_and_message_callback_registration)
{
  auto on_data = [](const void *, size_t) {};
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_set_on_new_message_callback(sub, on_data, sub));
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_set_on_new_message_callback(sub, nullptr, nullptr));
  auto event = rmw_get_zero_initialized_event();
  ASSERT_EQ(RMW_RET_OK, rmw_publisher_event_init(&event, pub, RMW_EVENT_OFFERED_QOS_INCOMPATIBLE));
  EXPECT_EQ(id, event.implementation_identifier);
  EXPECT_EQ(RMW_RET_OK, rmw_event_set_callback(&event, on_data, pub));
  EXPECT_EQ(RMW_RET_OK, rmw_event_set_callback(&event, nullptr, nullptr));
  EXPECT_EQ(RMW_RET_OK, rmw_event_fini(&event));
}

TEST_F(Endpoints, filter_configuration_tracks_reader_state)
{
  auto allocator = rcutils_get_default_allocator();
  auto options = rmw_get_zero_initialized_content_filter_options();
  ASSERT_EQ(
    RMW_RET_OK,
    rmw_subscription_content_filter_options_init("data > 10", 0, nullptr, &allocator, &options));
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_set_content_filter(sub, &options));
  EXPECT_TRUE(sub->is_cft_enabled);
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_content_filter_options_fini(&options, &allocator));
  auto actual = rmw_get_zero_initialized_content_filter_options();
  ASSERT_EQ(RMW_RET_OK, rmw_subscription_get_content_filter(sub, &allocator, &actual));
  EXPECT_STREQ("data > 10", actual.filter_expression);
  EXPECT_EQ(RMW_RET_OK, rmw_subscription_content_filter_options_fini(&actual, &allocator));
}

TEST_F(Endpoints, default_fast_dds_profile_does_not_offer_loans)
{
  ASSERT_FALSE(pub->can_loan_messages);
  ASSERT_FALSE(sub->can_loan_messages);
  void * loan = nullptr;
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_borrow_loaned_message(pub, type, &loan));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_publish_loaned_message(pub, loan, nullptr));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_return_loaned_message_from_publisher(pub, loan));
  rmw_reset_error();
  bool taken = false;
  rmw_message_info_t info{};
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_take_loaned_message(sub, &loan, &taken, nullptr));
  rmw_reset_error();
  EXPECT_EQ(
    RMW_RET_UNSUPPORTED,
    rmw_take_loaned_message_with_info(sub, &loan, &taken, &info, nullptr));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_return_loaned_message_from_subscription(sub, loan));
  rmw_reset_error();
  EXPECT_EQ(nullptr, loan);
}

TEST_F(Endpoints, message_sequence_and_gid_keep_public_identity)
{
  size_t matches = 0;
  auto limit = std::chrono::steady_clock::now() + 3s;
  do {
    ASSERT_EQ(RMW_RET_OK, rmw_publisher_count_matched_subscriptions(pub, &matches));
    if (matches) {
      break;
    }
    std::this_thread::sleep_for(5ms);
  } while (std::chrono::steady_clock::now() < limit);
  ASSERT_EQ(1u, matches);
  rmw_gid_t gid{};
  ASSERT_EQ(RMW_RET_OK, rmw_get_gid_for_publisher(pub, &gid));
  EXPECT_EQ(id, gid.implementation_identifier);
  Message outgoing;
  outgoing.data = 1234;
  ASSERT_EQ(RMW_RET_OK, rmw_publish(pub, &outgoing, nullptr));
  outgoing.data = 0;
  auto wait = rmw_create_wait_set(&context, 1);
  ASSERT_NE(nullptr, wait);
  void * data = sub->data;
  rmw_subscriptions_t subscriptions{1, &data};
  rmw_time_t timeout{3, 0};
  EXPECT_EQ(
    RMW_RET_OK,
    rmw_wait(&subscriptions, nullptr, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(sub->data, data);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));

  Message incoming;
  void * slot = &incoming;
  rmw_message_info_t info{};
  rmw_message_sequence_t messages{&slot, 0, 1, nullptr};
  rmw_message_info_sequence_t infos{&info, 0, 1, nullptr};
  size_t taken = 0;
  ASSERT_EQ(RMW_RET_OK, rmw_take_sequence(sub, 1, &messages, &infos, &taken, nullptr));
  ASSERT_EQ(1u, taken);
  EXPECT_EQ(1234u, incoming.data);
  EXPECT_EQ(id, info.publisher_gid.implementation_identifier);
  bool equal = false;
  EXPECT_EQ(RMW_RET_OK, rmw_compare_gids_equal(&gid, &info.publisher_gid, &equal));
  EXPECT_TRUE(equal);
  bool more = true;
  EXPECT_EQ(RMW_RET_OK, rmw_take(sub, &incoming, &more, nullptr));
  EXPECT_FALSE(more);

  auto bytes = rmw_get_zero_initialized_serialized_message();
  auto allocator = rcutils_get_default_allocator();
  ASSERT_EQ(RMW_RET_OK, rmw_serialized_message_init(&bytes, 0, &allocator));
  EXPECT_EQ(RMW_RET_OK, rmw_take_serialized_message(sub, &bytes, &more, nullptr));
  EXPECT_FALSE(more);
  EXPECT_EQ(RMW_RET_OK, rmw_serialized_message_fini(&bytes));
}

TEST_F(Endpoints, errors_match_fast_dds)
{
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_publish(pub, nullptr, nullptr));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_get_gid_for_publisher(pub, nullptr));
  rmw_reset_error();
  Message message;
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_take(sub, &message, nullptr, nullptr));
  rmw_reset_error();
  rmw_publisher_allocation_t po{};
  rmw_subscription_allocation_t so{};
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_init_publisher_allocation(type, nullptr, &po));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_fini_publisher_allocation(&po));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_init_subscription_allocation(type, nullptr, &so));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_fini_subscription_allocation(&so));
  rmw_reset_error();
  size_t size = 0;
  EXPECT_EQ(RMW_RET_UNSUPPORTED, rmw_get_serialized_message_size(type, nullptr, &size));
  rmw_reset_error();
  auto wrong = *pub;
  wrong.implementation_identifier = "foreign_rmw";
  EXPECT_EQ(RMW_RET_INCORRECT_RMW_IMPLEMENTATION, rmw_publish(&wrong, &message, nullptr));
  rmw_reset_error();
}

#ifdef TEST_HERMOS
TEST_F(Endpoints, mismatched_owner_does_not_consume_endpoint)
{
  auto other = rmw_create_node(&context, "other", "/contract");
  ASSERT_NE(nullptr, other);
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_destroy_publisher(other, pub));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_ERROR, rmw_destroy_node(node));
  rmw_reset_error();
  auto copy = *sub;
  bool taken;
  Message message;
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_take(&copy, &message, &taken, nullptr));
  rmw_reset_error();
  rmw_event_t event{};
  EXPECT_EQ(
    RMW_RET_UNSUPPORTED,
    rmw_subscription_event_init(&event, sub, RMW_EVENT_LIVELINESS_LOST));
  rmw_reset_error();
  ASSERT_EQ(RMW_RET_OK, rmw_publisher_event_init(&event, pub, RMW_EVENT_LIVELINESS_LOST));
  EXPECT_EQ(id, event.implementation_identifier);
  EXPECT_EQ(pub->data, event.data);
  EXPECT_EQ(RMW_RET_OK, rmw_event_fini(&event));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_node(other));
}
#endif
