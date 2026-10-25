"""Deployment CLI runs against a disposable SQLite resource database."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def test_seed_and_publish_cli_preserve_existing_resource_versions(tmp_path):
    root=Path(__file__).resolve().parents[3]
    database=tmp_path/'resources.sqlite'
    with sqlite3.connect(database) as db:
        db.executescript((root/'frontend/server/database/migrations/0018_application_resources.sql').read_text('utf-8'))
    environment={**os.environ,'DATABASE_URL':'','MULTI_INSTANCE_ENABLED':'false','WEB_SQLITE_PATH':str(database),
        'MEMORY_CACHE_ENABLED':'false','RAG_CACHE_ENABLED':'false','KNOWLEDGE_CACHE_ENABLED':'false','STATIC_CACHE_ENABLED':'false','STATIC_RESOURCES_DB_ENABLED':'false'}
    def run(*args):
        result=subprocess.run([sys.executable,'-m','cache_resources',*args],cwd=root/'agent',env=environment,capture_output=True,text=True,timeout=30)
        assert result.returncode==0,result.stderr
    run('seed')
    with sqlite3.connect(database) as db:assert db.execute('SELECT count(*) FROM application_resources').fetchone()[0]==9
    template=tmp_path/'prompt.txt';template.write_text('Use only the verified source context.','utf-8')
    run('put','--name','prompt.fast.general','--kind','prompt','--file',str(template))
    run('seed')
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT version,payload_json FROM application_resources WHERE name='prompt.fast.general'").fetchone()==(2,'"Use only the verified source context."')
