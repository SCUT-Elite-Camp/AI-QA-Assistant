"""Fence checkpoint writes so a paused old Worker cannot corrupt recovery."""
from langgraph.checkpoint.postgres import PostgresSaver
from data_persistence.execution_context import assert_execution
from threading import RLock
from contextlib import contextmanager


class FencedPostgresSaver(PostgresSaver):
    def __init__(self,*args,**kwargs):
        self._fence_lock=RLock()
        super().__init__(*args,**kwargs)

    @contextmanager
    def _cursor(self,*args,**kwargs):
        with self._fence_lock:
            with super()._cursor(*args,**kwargs) as cursor:
                yield cursor

    def put(self,*args,**kwargs):
        with self._fence_lock,self.conn.transaction():
            assert_execution(self.conn)
            return super().put(*args,**kwargs)

    def put_writes(self,*args,**kwargs):
        with self._fence_lock,self.conn.transaction():
            assert_execution(self.conn)
            return super().put_writes(*args,**kwargs)
