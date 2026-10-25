"""Read-only SQLite snapshot import against a new disposable PostgreSQL DB."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest


def test_snapshot_import_preserves_lineage_seconds_and_rejects_merging(tmp_path):
    url=os.getenv('AI_QA_TEST_DATABASE_URL')
    if not url:pytest.skip('AI_QA_TEST_DATABASE_URL is not configured')
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict,make_conninfo
    from migrate_shared_storage import migrate
    config=conninfo_to_dict(url)
    if not config['dbname'].startswith('aiqa_scaling'):pytest.fail('Disposable database required')
    database='aiqa_scaling_migration_'+uuid4().hex
    target=make_conninfo(url,dbname=database)
    snapshot=tmp_path/'snapshot.db'
    lineage={'schema_version':'evidence.provenance.v1','complete':False,'dependencies':[]}
    with sqlite3.connect(snapshot) as local:
        local.executescript('''CREATE TABLE users(id TEXT,email TEXT,name TEXT,avatar TEXT,username TEXT,provider TEXT,provider_id TEXT,disabled INTEGER,created_at INTEGER);
            CREATE TABLE chats(id TEXT,user_id TEXT,is_branch INTEGER,evidence_provenance TEXT,created_at INTEGER);
            CREATE TABLE messages(id TEXT,chat_id TEXT,role TEXT,parts TEXT,sequence INTEGER,is_favorite INTEGER,created_at INTEGER);
            CREATE TABLE unmapped_fixture(note TEXT);''')
        local.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?)',('fixture-user','migration@example.invalid','Migration Fixture','','migration','sso','migration',0,1700000000))
        local.execute('INSERT INTO chats VALUES(?,?,?,?,?)',('fixture-chat','fixture-user',1,json.dumps(lineage),1700000001))
        local.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',('fixture-message','fixture-chat','user',json.dumps([{'type':'text','text':'What is the retention period?'}]),1,0,1700000002))
    before=hashlib.sha256(snapshot.read_bytes()).hexdigest()
    with psycopg.connect(url,autocommit=True) as admin:
        if not admin.execute('SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
            pytest.skip('Disposable test role needs CREATEDB for isolated migration test')
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(database)))
        try:
            with psycopg.connect(target,autocommit=True) as db:
                migrations=Path(__file__).resolve().parents[3]/'frontend/server/database/migrations-pg'
                for migration in sorted(migrations.glob('*.sql')):db.execute(migration.read_text('utf-8'),prepare=False)
            report=migrate(snapshot,target,'public')
            assert report['tables']['messages']=={'source_rows':1,'target_rows':1}
            assert report['unmapped_tables']==['unmapped_fixture']
            with psycopg.connect(target) as db:
                assert db.execute('SELECT disabled,created_at FROM users').fetchone()==(False,1700000000)
                assert db.execute('SELECT is_branch,evidence_provenance,created_at FROM chats').fetchone()==(True,lineage,1700000001)
                assert db.execute('SELECT parts FROM messages').fetchone()[0][0]['text']=='What is the retention period?'
            with pytest.raises(ValueError,match='target_schema_not_empty'):migrate(snapshot,target,'public')
            assert hashlib.sha256(snapshot.read_bytes()).hexdigest()==before
        finally:
            # This name is generated above, never an application/configured DB.
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(database)))
