"""Request-local execution ownership, propagated with copy_context()."""
from contextvars import ContextVar
from contextlib import contextmanager

CURRENT_EXECUTION = ContextVar('shared_execution', default=None)


class ExecutionLost(RuntimeError):
    pass


def assert_execution(connection):
    current = CURRENT_EXECUTION.get()
    if current is None:
        return
    row = connection.execute("SELECT 1 FROM public.runtime_runs WHERE id=%s AND fence=%s AND owner_token=%s AND state='running' AND lease_until > extract(epoch from clock_timestamp()) FOR SHARE", (current['run_id'], current['fence'], current['token'])).fetchone()
    if row is None:
        raise ExecutionLost('execution_lease_lost')


@contextmanager
def execution_scope(run_id, fence, token, actor_id):
    handle = CURRENT_EXECUTION.set(dict(run_id=run_id, fence=fence, token=token, actor_id=actor_id))
    try:
        yield
    finally:
        CURRENT_EXECUTION.reset(handle)
