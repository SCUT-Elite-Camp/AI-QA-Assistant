"""Versioned server-owned templates/dictionaries; these are never source grants."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .content_cache import canonical,get_or_load
from .sql_database import connect_database,shared_database_url

KINDS={'prompt','dictionary','labels','constants'}
RETRIEVAL_RULES={'scope_stop_words':['how','does','the','current','what','which','from','this','that','meeting','list','all','four','and','for','with','into','their','there','where']}
RETRIEVAL_CONSTANTS={'rrf_k':30,'cjk_bm25_weight':0.7,'default_bm25_weight':1.0}


class ResourceUnavailable(RuntimeError):pass


def database_url():
    return shared_database_url() or os.getenv('WEB_SQLITE_PATH') or str(Path(__file__).resolve().parents[2]/'frontend/.data/sqlite.db')


def validate(name,kind,value):
    if not re.fullmatch(r'[a-z][a-z0-9_.-]{0,119}',name) or kind not in KINDS:raise ValueError('invalid_application_resource')
    if kind=='prompt' and (not isinstance(value,str) or not value.strip()):raise ValueError('invalid_prompt_resource')
    if kind in {'dictionary','constants'} and not isinstance(value,dict):raise ValueError('invalid_dictionary_resource')
    if kind=='labels' and (not isinstance(value,list) or not all(isinstance(item,str) for item in value)):raise ValueError('invalid_labels_resource')
    if len(canonical(value).encode())>262144:raise ValueError('application_resource_too_large')


def resource(name,default,kind='prompt'):
    validate(name,kind,default)
    db_enabled=os.getenv('STATIC_RESOURCES_DB_ENABLED','false').lower() in {'true','1','yes','on'}
    if not db_enabled:
        digest=hashlib.sha256(canonical(default).encode()).hexdigest()
        return get_or_load('static',{'name':name,'kind':kind,'code_hash':digest},lambda:default)
    try:
        url=database_url()
        with closing(connect_database(url)) as db:
            head=db.execute('SELECT version,content_hash,kind FROM application_resources WHERE name=?',(name,)).fetchone()
        if head is None:return resource_default(name,default,kind)
        if head['kind']!=kind:raise ResourceUnavailable('application_resource_kind_mismatch')
        version,digest=head['version'],head['content_hash']
        def load():
            with closing(connect_database(url)) as db:
                row=db.execute('SELECT payload_json FROM application_resources WHERE name=? AND version=? AND content_hash=?',(name,version,digest)).fetchone()
            if row is None:raise ResourceUnavailable('application_resource_version_changed')
            value=json.loads(row['payload_json'])
            validate(name,kind,value)
            if hashlib.sha256(canonical(value).encode()).hexdigest()!=digest:raise ResourceUnavailable('application_resource_hash_mismatch')
            return value
        return get_or_load('static',{'store':url,'name':name,'kind':kind,'version':version,'hash':digest},load)
    except ResourceUnavailable:raise
    except Exception as exc:raise ResourceUnavailable('application_resource_unavailable') from exc


def resource_default(name,value,kind):
    return get_or_load('static',{'name':name,'kind':kind,'code_hash':hashlib.sha256(canonical(value).encode()).hexdigest()},lambda:value)


def publish(name,kind,value,*,only_missing=False,expected: tuple[int,str] | None = None) -> bool:
    """Explicit deployment operation, never called while answering a question."""
    validate(name,kind,value)
    encoded=canonical(value);digest=hashlib.sha256(encoded.encode()).hexdigest()
    with closing(connect_database(database_url())) as db,db:
        if expected is not None:
            version, previous_hash = expected
            cursor = db.execute('''UPDATE application_resources
                SET kind=?,content_hash=?,payload_json=?,updated_at=?,version=version+1
                WHERE name=? AND version=? AND content_hash=?''',
                (kind,digest,encoded,int(time.time()),name,version,previous_hash))
        elif only_missing:
            cursor = db.execute('INSERT INTO application_resources(name,kind,version,content_hash,payload_json,updated_at) VALUES(?,?,1,?,?,?) ON CONFLICT(name) DO NOTHING',(name,kind,digest,encoded,int(time.time())))
        else:
            cursor = db.execute('''INSERT INTO application_resources(name,kind,version,content_hash,payload_json,updated_at)
                VALUES(?,?,1,?,?,?) ON CONFLICT(name) DO UPDATE SET kind=excluded.kind,
                version=application_resources.version+1,content_hash=excluded.content_hash,payload_json=excluded.payload_json,updated_at=excluded.updated_at''',(name,kind,digest,encoded,int(time.time())))
        return cursor.rowcount == 1
