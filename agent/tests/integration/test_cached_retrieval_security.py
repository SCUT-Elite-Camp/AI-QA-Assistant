"""Actual guards and local ACL SQL; native transport and Redis are controlled."""
import sqlite3
import json
from agent.schemas.tool_execution import Evidence
from agent.service.permission_service import PermissionResolutionError
from agent.service.access_guard import CURRENT_ACCESS_GUARD
from tool_layer.search_tool import SearchTool
from tests.integration.test_chat_evidence_security import fixture
from tests.unit.test_content_cache import cached,Backend
import pytest


def test_cached_recall_rechecks_native_permission_and_source_hash(fixture,cached,tmp_path):
    guard,acl,documents,*_=fixture
    payload=documents['doc1']
    payload['chunks']=[{'index':0,'chunk_id':'doc1_chunk_0','text':payload['content']}]
    (tmp_path/'doc1.json').write_text(json.dumps(payload),'utf-8')
    class SourceBackend(Backend):
        def search(self,query,**kwargs):
            self.calls+=1
            return [{'doc_id':'doc1','chunk_index':0,'text':payload['content'],'score':1}]
    backend=SourceBackend();tool=SearchTool(backend=backend,documents_dir=str(tmp_path))
    token=CURRENT_ACCESS_GUARD.set(guard)
    try:
        args=guard.prepare_tool('search_documents',{'query':'What is documented?'})
        first=tool.search_direct(**args)
        second=tool.search_direct(**args)
        assert backend.calls==1
        guard.capture_tool('search_documents',{},[Evidence(doc_id='doc1',chunk_id=second[0]['chunk_id'],content=second[0]['chunk_text'],title=second[0]['title'],score=1,retrieval_query='What is documented?',retrieval_mode='hybrid',**{key:second[0][key] for key in ('source_version','content_hash','read_status','evidence_ref','locator')})])
        documents['doc1']['version']='2'
        with pytest.raises(PermissionResolutionError,match='document_version_changed'):guard.check_dependencies()
        documents['doc1']['version']='1'
        from types import SimpleNamespace
        transport=guard.permissions.source_provider.transport
        native=transport.post
        transport.post=lambda *args,**kwargs:SimpleNamespace(status_code=200,json=lambda:{'hasPermission':False})
        with pytest.raises(PermissionResolutionError):guard.prepare_tool('search_documents',{'query':'What is documented?'})
        transport.post=native
        with sqlite3.connect(acl) as db:db.execute("DELETE FROM files WHERE doc_id='doc1'")
        with pytest.raises(PermissionResolutionError):guard.prepare_tool('search_documents',{'query':'What is documented?'})
        assert backend.calls==1
    finally:CURRENT_ACCESS_GUARD.reset(token)
