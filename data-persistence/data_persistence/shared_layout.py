"""One explicit mounted filesystem projection for all application replicas."""
import os
from pathlib import Path


def configure_shared_layout():
    if os.getenv('MULTI_INSTANCE_ENABLED','false')!='true' or os.getenv('AI_QA_SCHEMA_MIGRATION')=='true':return
    configured=os.getenv('SHARED_STORAGE_ROOT','').strip()
    if not configured or not Path(configured).is_absolute():raise ValueError('absolute_SHARED_STORAGE_ROOT_required')
    root=Path(configured).resolve()
    checkout=Path(__file__).resolve().parents[2]
    if root==checkout or checkout in root.parents:raise ValueError('shared_storage_must_be_outside_checkout')
    defaults={'AI_QA_DATA_DIR':root/'data','RESEARCH_DOCUMENTS_DIR':root/'data'/'documents','BM25_INDEX_PATH':root/'indexes'/'bm25.pkl','TOPICS_DATA_DIR':root/'topics','ATTACHMENT_DATA_DIR':root/'private'}
    for name,default in defaults.items():
        value=Path(os.getenv(name) or default).resolve()
        if value!=root and root not in value.parents:raise ValueError(f'{name}_must_be_within_SHARED_STORAGE_ROOT')
        if value==checkout or checkout in value.parents:raise ValueError(f'{name}_must_be_outside_checkout')
        os.environ[name]=str(value)
