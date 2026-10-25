"""Runtime-owned role attribution, propagated with the request ContextVars."""
from contextvars import ContextVar
from contextlib import contextmanager

_ACTOR = ContextVar('research_meter_actor', default=None)


def current_meter():
    return _ACTOR.get() or {}


def stage_remaining():
    actor = current_meter()
    if not actor:
        return None
    return actor['repository'].agent_stage_remaining(actor['research_id'], actor['agent_id'])


@contextmanager
def agent_meter_scope(repository, research_id, agent_id, role, task_id=None, allowance=None):
    repository.start_agent_meter(research_id, agent_id, role, task_id, allowance)
    token = _ACTOR.set({'repository': repository, 'research_id': research_id,
                       'agent_id': agent_id, 'role': role, 'task_id': task_id})
    try:
        yield
    finally:
        _ACTOR.reset(token)
