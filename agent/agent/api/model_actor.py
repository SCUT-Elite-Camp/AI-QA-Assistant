"""Attribute model quotas to the identity in an authenticated internal request.

This is not an authorization dependency. Routes still validate the complete
typed request and current evidence before invoking a model.
"""
from fastapi import Request
from data_persistence.runtime import enabled
from data_persistence.admission import model_actor_scope
from data_persistence.execution_context import execution_scope
from data_persistence.runtime import RuntimeRepository
from fastapi import HTTPException


async def request_model_actor(request: Request):
    if not enabled():
        yield
        return
    actor = request.headers.get('X-User-ID')
    if not actor and request.headers.get('content-type','').startswith('application/json'):
        try:
            body = await request.json()
            actor = body.get('user_id') or body.get('actor',{}).get('user_id') or body.get('memory_context',{}).get('actor',{}).get('user_id')
        except (ValueError,AttributeError):
            pass
    run_id=request.headers.get('X-Execution-ID')
    if run_id:
        try:
            run=RuntimeRepository().get(run_id)
            fence=int(request.headers.get('X-Execution-Fence','-1'))
        except (KeyError,ValueError):
            raise HTTPException(409,'execution_lease_lost')
        if actor and actor!=run['actor_id']:
            raise HTTPException(403,'execution_actor_mismatch')
        with execution_scope(run_id,fence,request.headers.get('X-Execution-Token',''),run['actor_id']):
            with model_actor_scope(run['actor_id']):
                yield
    else:
        with model_actor_scope(actor):
            yield
