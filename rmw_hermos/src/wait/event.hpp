#pragma once

#include "context/handles.hpp"

namespace rmw_hermos
{
inline bool matches_event(Kind kind, rmw_event_type_t type)
{
  return (kind == Kind::subscription && type < RMW_EVENT_LIVELINESS_LOST) ||
         (kind == Kind::publisher && type >= RMW_EVENT_LIVELINESS_LOST && type < RMW_EVENT_INVALID);
}

// rmw_event_fini is owned by librmw. An event borrows the endpoint's
// condition token, and must not own a separately allocated backend handle.
// To check the token's registration, pass a registry whose mutex is held.
inline rmw_ret_t native_event(
  const rmw_event_t * event, rmw_event_t & native, const Registry * live = nullptr)
{
  RMW_CHECK_ARGUMENT_FOR_NULL(event, RMW_RET_INVALID_ARGUMENT);
  if (event->implementation_identifier != identifier) {
    RMW_SET_ERROR_MSG("event belongs to another RMW implementation");
    return RMW_RET_INCORRECT_RMW_IMPLEMENTATION;
  }
  auto token = static_cast<Condition *>(event->data);
  if (!token || (live && !live->conditions.count(token)) ||
    !matches_event(token->kind, event->event_type))
  {
    RMW_SET_ERROR_MSG("invalid event source");
    return RMW_RET_INVALID_ARGUMENT;
  }
  native = {backend().id, *token->source, event->event_type};
  return RMW_RET_OK;
}
}  // namespace rmw_hermos
