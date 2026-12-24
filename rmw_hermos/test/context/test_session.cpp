#include "context/session.hpp"

#include <dlfcn.h>

#include "rmw/features.h"

TEST_F(Session, humble_features_and_serialization)
{
  EXPECT_STREQ("cdr", rmw_get_serialization_format());
  EXPECT_TRUE(rmw_feature_supported(RMW_FEATURE_MESSAGE_INFO_PUBLICATION_SEQUENCE_NUMBER));
  EXPECT_FALSE(rmw_feature_supported(RMW_FEATURE_MESSAGE_INFO_RECEPTION_SEQUENCE_NUMBER));
  EXPECT_EQ(RMW_RET_OK, rmw_set_log_severity(RMW_LOG_SEVERITY_WARN));
}

TEST(Init, failing_allocator_preserves_source_and_empty_destination)
{
  auto allocator = rcutils_get_default_allocator();
  auto options = rmw_get_zero_initialized_init_options();
  ASSERT_EQ(RMW_RET_OK, rmw_init_options_init(&options, allocator));
  options.enclave = rcutils_strdup("/wp8", allocator);
  ASSERT_NE(nullptr, options.enclave);
  options.allocator.allocate = [](size_t, void *) -> void * {return nullptr;};
  auto copy = rmw_get_zero_initialized_init_options();
  EXPECT_EQ(RMW_RET_BAD_ALLOC, rmw_init_options_copy(&options, &copy));
  rmw_reset_error();
  EXPECT_EQ(nullptr, copy.implementation_identifier);
  auto context = rmw_get_zero_initialized_context();
  EXPECT_EQ(RMW_RET_BAD_ALLOC, rmw_init(&options, &context));
  rmw_reset_error();
  EXPECT_EQ(nullptr, context.impl);
  EXPECT_EQ(nullptr, context.implementation_identifier);
  EXPECT_STREQ("/wp8", options.enclave);
  EXPECT_EQ(RMW_RET_OK, rmw_init_options_fini(&options));
}

TEST_F(Session, multiple_nodes_share_a_context_without_the_selector)
{
  auto second = rmw_create_node(&context, "second", "/contract");
  ASSERT_NE(nullptr, second);
  auto graph = rmw_node_get_graph_guard_condition(second);
  ASSERT_NE(nullptr, graph);
  EXPECT_EQ(id, graph->implementation_identifier);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_node(second));
  EXPECT_NE(nullptr, rmw_node_get_graph_guard_condition(node));
  EXPECT_EQ(nullptr, dlopen("librmw_implementation.so", RTLD_NOLOAD | RTLD_NOW));
}

TEST(Init, invalid_options_and_repeated_lifecycle)
{
  auto context = rmw_get_zero_initialized_context();
  auto options = rmw_get_zero_initialized_init_options();
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_init(&options, &context));
  rmw_reset_error();
  options.implementation_identifier = "foreign_rmw";
  EXPECT_EQ(RMW_RET_INCORRECT_RMW_IMPLEMENTATION, rmw_init(&options, &context));
  rmw_reset_error();
  EXPECT_EQ(nullptr, context.impl);
  for (int cycle = 0; cycle < 3; ++cycle) {
    ASSERT_NO_FATAL_FAILURE(initialize(context, "ROS_DOMAIN_ID"));
    EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_context_fini(&context));
    rmw_reset_error();
    EXPECT_EQ(RMW_RET_OK, rmw_shutdown(&context));
    EXPECT_EQ(RMW_RET_OK, rmw_shutdown(&context));
    EXPECT_EQ(nullptr, rmw_create_node(&context, "late", "/"));
    rmw_reset_error();
    ASSERT_EQ(RMW_RET_OK, rmw_context_fini(&context));
  }
}

#ifdef TEST_HERMOS
TEST_F(Session, rejects_native_options_without_consuming_them)
{
  // The backend has already been loaded by rmw_init. Use its native
  // option lifecycle to check a real foreign handle from this process.
  auto library = dlopen("librmw_fastrtps_cpp.so", RTLD_NOLOAD | RTLD_NOW);
  ASSERT_NE(nullptr, library);
  auto init = reinterpret_cast<decltype(& rmw_init_options_init)>(
    dlsym(library, "rmw_init_options_init"));
  auto fini = reinterpret_cast<decltype(& rmw_init_options_fini)>(
    dlsym(library, "rmw_init_options_fini"));
  ASSERT_NE(nullptr, init);
  ASSERT_NE(nullptr, fini);
  auto native = rmw_get_zero_initialized_init_options();
  ASSERT_EQ(RMW_RET_OK, init(&native, rcutils_get_default_allocator()));
  EXPECT_STREQ("rmw_fastrtps_cpp", native.implementation_identifier);
  auto copy = rmw_get_zero_initialized_init_options();
  EXPECT_EQ(RMW_RET_INCORRECT_RMW_IMPLEMENTATION, rmw_init_options_copy(&native, &copy));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_INCORRECT_RMW_IMPLEMENTATION, rmw_init_options_fini(&native));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_OK, fini(&native));
  EXPECT_EQ(0, dlclose(library));
}

TEST_F(Session, context_copy_cannot_invalidate_owner)
{
  auto copy = context;
  EXPECT_EQ(RMW_RET_INVALID_ARGUMENT, rmw_shutdown(&copy));
  rmw_reset_error();
  auto second = rmw_create_node(&context, "valid", "/contract");
  ASSERT_NE(nullptr, second);
  EXPECT_EQ(RMW_RET_OK, rmw_destroy_node(second));
}

TEST_F(Session, borrowed_guard_and_live_context_cannot_be_freed_by_caller)
{
  auto graph = rmw_node_get_graph_guard_condition(node);
  ASSERT_NE(nullptr, graph);
  EXPECT_EQ(&context, graph->context);
  EXPECT_EQ(
    RMW_RET_INVALID_ARGUMENT,
    rmw_destroy_guard_condition(const_cast<rmw_guard_condition_t *>(graph)));
  rmw_reset_error();
  EXPECT_EQ(RMW_RET_OK, rmw_shutdown(&context));
  EXPECT_EQ(RMW_RET_ERROR, rmw_context_fini(&context));
  rmw_reset_error();
  EXPECT_NE(nullptr, context.impl);
  EXPECT_EQ(nullptr, rmw_create_wait_set(&context, 1));
  rmw_reset_error();
  EXPECT_EQ(nullptr, rmw_create_guard_condition(&context));
  rmw_reset_error();
}
#endif
