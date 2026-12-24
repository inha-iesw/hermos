#include "context/handles.hpp"

using namespace rmw_hermos;

extern "C"
{
rmw_node_t * rmw_create_node(rmw_context_t * context, const char * name, const char * ns)
{
  if (!active(context)) {
    return nullptr;
  }
  RMW_CHECK_ARGUMENT_FOR_NULL(name, nullptr);
  RMW_CHECK_ARGUMENT_FOR_NULL(ns, nullptr);
  auto impl = context_of(context);
  auto node = allocate<Handle<rmw_node_t>>();
  if (!node) {
    return nullptr;
  }
  auto native = backend().create_node(&impl->dds, name, ns);
  if (!native) {
    return nullptr;
  }
  node->native = native;
  node->value = {identifier, node.get(), native->name, native->namespace_, context};

  // The discovery condition is borrowed from the participant. Its wrapper
  // lives exactly as long as the public node, even across multi-node teardown.
  auto & graph = node->graph;
  graph.native = const_cast<rmw_guard_condition_t *>(
    fast::__rmw_node_get_graph_guard_condition(native));
  if (!graph.native || !registry().attach(&graph, Kind::guard, &graph.native->data, impl)) {
    auto cleanup = backend().destroy_node(native);
    (void)cleanup;
    return nullptr;
  }
  graph.value = {identifier, static_cast<Condition *>(&graph), context};
  graph.owner = &node->value;
  return &node.release()->value;
}

rmw_ret_t rmw_destroy_node(rmw_node_t * node)
{
  auto ret = check(node);
  if (ret != RMW_RET_OK) {
    return ret;
  }
  auto impl = handle(node);
  if (impl->endpoints) {
    RMW_SET_ERROR_MSG("cannot destroy node with live endpoints");
    return RMW_RET_ERROR;
  }
  registry().detach(&impl->graph);
  ret = backend().destroy_node(impl->native);
  delete impl;
  return ret;
}

const rmw_guard_condition_t * rmw_node_get_graph_guard_condition(const rmw_node_t * node)
{
  return check(node) == RMW_RET_OK ? &handle(node)->graph.value : nullptr;
}
}  // extern "C"
