#pragma once

#include <cstdlib>
#include <string>

#include <gtest/gtest.h>
#include "rcutils/strdup.h"
#include "rmw/error_handling.h"
#include "rmw/rmw.h"

inline void initialize(rmw_context_t & context, const char * domain)
{
  auto allocator = rcutils_get_default_allocator();
  auto options = rmw_get_zero_initialized_init_options();
  ASSERT_EQ(RMW_RET_OK, rmw_init_options_init(&options, allocator));
  options.enclave = rcutils_strdup("/wp8", allocator);
  ASSERT_NE(nullptr, options.enclave);
  options.localhost_only = RMW_LOCALHOST_ONLY_ENABLED;
  options.domain_id = std::stoul(std::getenv(domain));
  ASSERT_EQ(RMW_RET_OK, rmw_init(&options, &context)) << rmw_get_error_string().str;
  EXPECT_NE(context.options.enclave, options.enclave);
  EXPECT_EQ(context.actual_domain_id, options.domain_id);
  ASSERT_EQ(RMW_RET_OK, rmw_init_options_fini(&options));
  EXPECT_STREQ(context.options.enclave, "/wp8");
}

class Session : public ::testing::Test
{
protected:
  rmw_context_t context = rmw_get_zero_initialized_context();
  rmw_node_t * node = nullptr;
  const char * id = rmw_get_implementation_identifier();

  void SetUp() override
  {
    ASSERT_STREQ(std::getenv("RMW_IMPLEMENTATION"), id);
    ASSERT_NO_FATAL_FAILURE(initialize(context, "ROS_DOMAIN_ID"));
    node = rmw_create_node(&context, "wp8", "/contract");
    ASSERT_NE(nullptr, node) << rmw_get_error_string().str;
    EXPECT_EQ(id, node->implementation_identifier);
    EXPECT_EQ(&context, node->context);
  }

  void TearDown() override
  {
    rmw_reset_error();
    if (node) {
      EXPECT_EQ(RMW_RET_OK, rmw_destroy_node(node));
    }
    if (context.impl) {
      EXPECT_EQ(RMW_RET_OK, rmw_shutdown(&context));
      EXPECT_EQ(RMW_RET_OK, rmw_context_fini(&context));
      EXPECT_EQ(nullptr, context.impl);
    }
  }
};
