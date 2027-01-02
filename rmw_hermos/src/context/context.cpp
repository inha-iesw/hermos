#include "context/handles.hpp"

#include <iterator>

#include "rmw_fastrtps_shared_cpp/rmw_init.hpp"

namespace rmw_hermos
{
Registry & registry()
{
  // Never destroyed: static nodes may detach their conditions during exit.
  static auto & instance = *new Registry;
  return instance;
}

bool Registry::attach(Condition * token, Kind kind, void ** source, const Context * context)
{
  *token = {kind, source, context};
  std::lock_guard<std::mutex> lock(mutex);
  try {
    conditions.insert(token);
  } catch (const std::bad_alloc &) {
    RMW_SET_ERROR_MSG("failed to register wait condition");
    return false;
  }
  return true;
}

void Registry::detach(Condition * token)
{
  std::lock_guard<std::mutex> lock(mutex);
  conditions.erase(token);
}

void Registry::detach_all(const Context * context)
{
  std::lock_guard<std::mutex> lock(mutex);
  for (auto it = conditions.begin(); it != conditions.end(); ) {
    it = (*it)->context == context ? conditions.erase(it) : std::next(it);
  }
}
}  // namespace rmw_hermos

using namespace rmw_hermos;

extern "C"
{
const char * rmw_get_implementation_identifier()
{
  return identifier;
}

rmw_ret_t rmw_init_options_init(rmw_init_options_t * options, rcutils_allocator_t allocator)
{
  return fast::rmw_init_options_init(identifier, options, allocator);
}

rmw_ret_t rmw_init_options_copy(const rmw_init_options_t * src, rmw_init_options_t * dst)
{
  return fast::rmw_init_options_copy(identifier, src, dst);
}

rmw_ret_t rmw_init_options_fini(rmw_init_options_t * options)
{
  return fast::rmw_init_options_fini(identifier, options);
}

rmw_ret_t rmw_init(const rmw_init_options_t * options, rmw_context_t * context)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(options, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(context, RMW_RET_INVALID_ARGUMENT);
  RMW_CHECK_ARGUMENT_FOR_NULL(options->implementation_identifier, RMW_RET_INVALID_ARGUMENT);
  if (options->implementation_identifier != identifier) {
    RMW_SET_ERROR_MSG("init options belong to another RMW implementation");
    return RMW_RET_INCORRECT_RMW_IMPLEMENTATION;
  }
  if (!options->enclave || context->implementation_identifier || context->impl) {
    RMW_SET_ERROR_MSG("expected enclave and zero-initialized context");
    return RMW_RET_INVALID_ARGUMENT;
  }
  if (!backend().ready()) {
    return RMW_RET_ERROR;
  }
  auto impl = allocate<Context>();
  if (!impl) {
    return RMW_RET_BAD_ALLOC;
  }
  auto ret = fast::rmw_init_options_copy(identifier, options, &context->options);
  if (ret != RMW_RET_OK) {
    return ret;
  }

  // Humble 6.2.11 initializes the participant lazily on the first node.
  // The public context owns the deep copy. The private view borrows its
  // strings until the last DDS node has released the participant.
  const auto & owned = context->options;
  impl->owner = context;
  context->instance_id = owned.instance_id;
  context->implementation_identifier = identifier;
  context->actual_domain_id = owned.domain_id == RMW_DEFAULT_DOMAIN_ID ? 0 : owned.domain_id;
  impl->dds = {owned.instance_id, backend().id,
    {owned.instance_id, backend().id, owned.domain_id, owned.security_options,
      owned.localhost_only, owned.enclave, owned.allocator, nullptr},
    context->actual_domain_id, &impl->state};
  context->impl = reinterpret_cast<rmw_context_impl_t *>(impl.release());
  return RMW_RET_OK;
}

rmw_ret_t rmw_shutdown(rmw_context_t * context)
{
  const auto ret = check_context(context);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  context_of(context)->state.is_shutdown = true;
  return RMW_RET_OK;
}

rmw_ret_t rmw_context_fini(rmw_context_t * context)
{
  const auto ret = check_context(context);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto impl = context_of(context);
  if (!impl->state.is_shutdown) {
    RMW_SET_ERROR_MSG("context has not been shut down");
    return RMW_RET_INVALID_ARGUMENT;
  }
  if (impl->state.count) {
    RMW_SET_ERROR_MSG("cannot finalize context with live nodes");
    return RMW_RET_ERROR;
  }
  // rcl frees the public context even if this function fails. Remaining
  // standalone guards stay valid to destroy, but can no longer be waited on.
  registry().detach_all(impl);
  delete impl;
  auto result = fast::rmw_init_options_fini(identifier, &context->options);
  *context = rmw_get_zero_initialized_context();
  return result;
}

rmw_ret_t rmw_set_log_severity(rmw_log_severity_t severity)
{
  return fast::__rmw_set_log_severity(severity);
}

bool rmw_feature_supported(rmw_feature_t feature)
{
  return fast::__rmw_feature_supported(feature);
}
}  // extern "C"
