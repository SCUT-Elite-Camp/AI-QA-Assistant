"""Deployment CLI runs against a disposable SQLite resource database."""
import os
import json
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
    def run(*args, check=True):
        result=subprocess.run([sys.executable,'-m','cache_resources',*args],cwd=root/'agent',env=environment,capture_output=True,text=True,timeout=30)
        if check:
            assert result.returncode==0,result.stderr
        return result
    run('seed')
    with sqlite3.connect(database) as db:assert db.execute('SELECT count(*) FROM application_resources').fetchone()[0]==9
    template=tmp_path/'prompt.txt';template.write_text('Use only the verified source context.','utf-8')
    run('put','--name','prompt.fast.general','--kind','prompt','--file',str(template))
    run('seed')
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT version,payload_json FROM application_resources WHERE name='prompt.fast.general'").fetchone()==(2,'"Use only the verified source context."')

    # sync-builtins requires explicit --name or --all
    missing_target = run('sync-builtins', check=False)
    assert missing_target.returncode != 0

    # Simulate an existing legacy HEAD default row for prompt.fast.grounded alongside customized prompt.fast.general
    sys.path.insert(0, str(root / 'agent'))
    from cache_resources import LEGACY_BUILTIN_HASHES
    legacy_hash = next(iter(LEGACY_BUILTIN_HASHES['prompt.fast.grounded']))
    with sqlite3.connect(database) as db:
        db.execute(
            "UPDATE application_resources SET version=1, content_hash=?, payload_json=? WHERE name='prompt.fast.grounded'",
            (legacy_hash, '"legacy head default"'),
        )
        before_versions = dict(db.execute('SELECT name, version FROM application_resources').fetchall())

    run('sync-builtins', '--all')
    with sqlite3.connect(database) as db:
        after_versions = dict(db.execute('SELECT name, version FROM application_resources').fetchall())
        general_row = db.execute("SELECT version, payload_json FROM application_resources WHERE name='prompt.fast.general'").fetchone()
        grounded_row = db.execute("SELECT version, payload_json FROM application_resources WHERE name='prompt.fast.grounded'").fetchone()
        assert after_versions['prompt.fast.grounded'] == before_versions['prompt.fast.grounded'] + 1
        assert grounded_row[1] != '"legacy head default"'
        assert general_row == (2, '"Use only the verified source context."')
        for name in before_versions:
            if name != 'prompt.fast.grounded':
                assert after_versions[name] == before_versions[name]

    # Idempotent repeat run: 0 version bumps
    run('sync-builtins', '--all')
    with sqlite3.connect(database) as db:
        repeat_versions = dict(db.execute('SELECT name, version FROM application_resources').fetchall())
        assert repeat_versions == after_versions

    # Explicit --force overwrites customized entry
    run('sync-builtins', '--name', 'prompt.fast.general', '--force')
    with sqlite3.connect(database) as db:
        forced_row = db.execute("SELECT version, payload_json FROM application_resources WHERE name='prompt.fast.general'").fetchone()
        assert forced_row[0] == 3
        assert forced_row[1] != '"Use only the verified source context."'


def test_sync_preserves_a_publish_committed_after_reading_the_legacy_version(tmp_path, monkeypatch):
    import cache_resources
    from data_persistence.static_resources import publish

    root = Path(__file__).resolve().parents[3]
    database = tmp_path / "resources.sqlite"
    with sqlite3.connect(database) as db:
        db.executescript((root / "frontend/server/database/migrations/0018_application_resources.sql").read_text("utf-8"))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("MULTI_INSTANCE_ENABLED", "false")
    monkeypatch.setenv("WEB_SQLITE_PATH", str(database))
    name = "retrieval.constants"
    legacy = {"cjk_bm25_weight": 2.0, "default_bm25_weight": 1.0}
    customized = {"rrf_k": 75, "cjk_bm25_weight": 2.5, "default_bm25_weight": 1.0}
    assert publish(name, "constants", legacy)

    def publish_after_other_writer(resource_name, kind, value, **kwargs):
        assert publish(resource_name, kind, customized)
        return publish(resource_name, kind, value, **kwargs)

    monkeypatch.setattr(cache_resources, "publish", publish_after_other_writer)
    assert cache_resources.sync_builtins([name]) == (0, 0, 0, 1)
    with sqlite3.connect(database) as db:
        version, payload = db.execute(
            "SELECT version,payload_json FROM application_resources WHERE name=?", (name,)
        ).fetchone()
    assert version == 2
    assert json.loads(payload) == customized
