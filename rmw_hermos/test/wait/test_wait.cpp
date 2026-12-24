#include "context/session.hpp"

#include <memory>

TEST_F(Session, wait_filters_nonready_tokens_and_preserves_ready_tokens)
{
  auto first = rmw_create_guard_condition(&context);
  auto second = rmw_create_guard_condition(&context);
  auto wait = rmw_create_wait_set(&context, 2);
  ASSERT_NE(nullptr, first);
  ASSERT_NE(nullptr, second);
  ASSERT_NE(nullptr, wait);
  EXPECT_EQ(id, first->implementation_identifier);
  EXPECT_EQ(id, wait->implementation_identifier);
  void * entries[] = {first->data, second->data};
  rmw_guard_conditions_t guards{2, entries};
  rmw_time_t timeout{0, 1000000};
  ASSERT_EQ(RMW_RET_OK, rmw_trigger_guard_condition(second));
  EXPECT_EQ(RMW_RET_OK, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(nullptr, entries[0]);
  EXPECT_EQ(second->data, entries[1]);
  entries[0] = first->data;
  EXPECT_EQ(RMW_RET_TIMEOUT, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(nullptr, entries[0]);
  EXPECT_EQ(nullptr, entries[1]);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(first));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(second));
}

TEST_F(Session, wait_filters_guards_from_two_contexts_independently)
{
  auto other = rmw_get_zero_initialized_context();
  ASSERT_NO_FATAL_FAILURE(initialize(other, "OTHER_DOMAIN"));
  ASSERT_NE(context.actual_domain_id, other.actual_domain_id);
  auto first = rmw_create_guard_condition(&context);
  auto second = rmw_create_guard_condition(&other);
  auto wait = rmw_create_wait_set(&context, 2);
  ASSERT_NE(nullptr, first);
  ASSERT_NE(nullptr, second);
  ASSERT_NE(nullptr, wait);
  void * entries[] = {first->data, second->data};
  rmw_guard_conditions_t guards{2, entries};
  rmw_time_t timeout{0, 10000000};
  ASSERT_EQ(RMW_RET_OK, rmw_trigger_guard_condition(second));
  EXPECT_EQ(RMW_RET_OK, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(nullptr, entries[0]);
  EXPECT_EQ(second->data, entries[1]);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(second));
  EXPECT_EQ(RMW_RET_OK, rmw_shutdown(&other));
  EXPECT_EQ(RMW_RET_OK, rmw_context_fini(&other));
  entries[0] = first->data;
  guards.guard_condition_count = 1;
  ASSERT_EQ(RMW_RET_OK, rmw_trigger_guard_condition(first));
  EXPECT_EQ(RMW_RET_OK, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(first->data, entries[0]);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(first));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));
}

TEST(Guard, destruction_does_not_read_finalized_context_storage)
{
  auto storage = std::make_unique<rmw_context_t>(rmw_get_zero_initialized_context());
  ASSERT_NO_FATAL_FAILURE(initialize(*storage, "ROS_DOMAIN_ID"));
  auto guard = rmw_create_guard_condition(storage.get());
  ASSERT_NE(nullptr, guard);
  ASSERT_EQ(RMW_RET_OK, rmw_shutdown(storage.get()));
  EXPECT_EQ(RMW_RET_OK, rmw_context_fini(storage.get()));
  // rcl releases its context storage even when the RMW finalizer reports an error.
  storage.reset();
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(guard));
}

TEST_F(Session, wait_set_remains_usable_after_its_context_is_finalized)
{
  auto storage = std::make_unique<rmw_context_t>(rmw_get_zero_initialized_context());
  ASSERT_NO_FATAL_FAILURE(initialize(*storage, "OTHER_DOMAIN"));
  auto wait = rmw_create_wait_set(storage.get(), 1);
  ASSERT_NE(nullptr, wait);
  ASSERT_EQ(RMW_RET_OK, rmw_shutdown(storage.get()));
  EXPECT_EQ(RMW_RET_OK, rmw_context_fini(storage.get()));
  storage.reset();
  auto guard = rmw_create_guard_condition(&context);
  ASSERT_NE(nullptr, guard);
  void * token = guard->data;
  rmw_guard_conditions_t guards{1, &token};
  rmw_time_t timeout{0, 10000000};
  ASSERT_EQ(RMW_RET_OK, rmw_trigger_guard_condition(guard));
  EXPECT_EQ(RMW_RET_OK, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &timeout));
  EXPECT_EQ(guard->data, token);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(guard));
}

#ifdef TEST_HERMOS
TEST_F(Session, wait_rejects_guards_after_their_own_or_context_teardown)
{
  auto other = rmw_get_zero_initialized_context();
  ASSERT_NO_FATAL_FAILURE(initialize(other, "OTHER_DOMAIN"));
  auto orphan = rmw_create_guard_condition(&other);
  auto destroyed = rmw_create_guard_condition(&context);
  auto kept = rmw_create_guard_condition(&context);
  auto wait = rmw_create_wait_set(&context, 1);
  ASSERT_NE(nullptr, orphan);
  ASSERT_NE(nullptr, destroyed);
  ASSERT_NE(nullptr, kept);
  ASSERT_NE(nullptr, wait);
  void * tokens[] = {orphan->data, destroyed->data};
  ASSERT_EQ(RMW_RET_OK, rmw_shutdown(&other));
  ASSERT_EQ(RMW_RET_OK, rmw_context_fini(&other));
  ASSERT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(destroyed));
  rmw_time_t poll{};
  for (auto token : tokens) {
    rmw_guard_conditions_t guards{1, &token};
    EXPECT_EQ(
      RMW_RET_INVALID_ARGUMENT,
      rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &poll));
    rmw_reset_error();
  }
  // Finalizing one context must not unregister the guards of another.
  void * token = kept->data;
  rmw_guard_conditions_t guards{1, &token};
  ASSERT_EQ(RMW_RET_OK, rmw_trigger_guard_condition(kept));
  EXPECT_EQ(RMW_RET_OK, rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &poll));
  EXPECT_EQ(kept->data, token);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(kept));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(orphan));
}

TEST_F(Session, wait_rejects_unregistered_wrong_kind_and_foreign_handles)
{
  auto guard = rmw_create_guard_condition(&context);
  auto wait = rmw_create_wait_set(&context, 1);
  ASSERT_NE(nullptr, wait);
  ASSERT_NE(nullptr, guard);
  int unregistered = 0;
  void * token = &unregistered;
  rmw_guard_conditions_t guards{1, &token};
  rmw_time_t poll{};
  EXPECT_EQ(
    RMW_RET_INVALID_ARGUMENT,
    rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, wait, &poll));
  rmw_reset_error();
  EXPECT_EQ(&unregistered, token);
  token = rmw_node_get_graph_guard_condition(node)->data;
  rmw_subscriptions_t subs{1, &token};
  EXPECT_EQ(
    RMW_RET_INVALID_ARGUMENT,
    rmw_wait(&subs, nullptr, nullptr, nullptr, nullptr, wait, &poll));
  rmw_reset_error();
  auto foreign = *guard;
  foreign.implementation_identifier = "rmw_fastrtps_cpp";
  EXPECT_EQ(RMW_RET_INCORRECT_RMW_IMPLEMENTATION, rmw_trigger_guard_condition(&foreign));
  rmw_reset_error();
  auto copy = *wait;
  EXPECT_EQ(
    RMW_RET_INVALID_ARGUMENT,
    rmw_wait(nullptr, &guards, nullptr, nullptr, nullptr, &copy, &poll));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_wait_set(wait));
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_guard_condition(guard));
}
#endif
