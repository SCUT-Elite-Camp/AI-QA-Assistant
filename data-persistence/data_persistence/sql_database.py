"""Bounded DB-API bridge for the existing qmark repositories.

SQLite remains a local-development backend. PostgreSQL uses separate schemas
for Web, Research and private files, real transactions and advisory writer
locks for the legacy BEGIN IMMEDIATE critical sections. No authorization is
cached here. Values are always bound, never interpolated into SQL.
"""
from __future__ import annotations

from contextlib import contextmanager
import os
import re
import sqlite3
from collections.abc import Mapping


def postgres_url(value: str | None) -> bool:
    return bool(value and value.startswith(("postgresql://", "postgres://")))


class Row(Mapping):
    def __init__(self, names, values):
        self.names, self.values = tuple(names), tuple(values)

    def __getitem__(self, key):
        return self.values[key] if isinstance(key, int) else self.values[self.names.index(key)]

    def __iter__(self):
        return iter(self.names)

    def __len__(self):
        return len(self.names)


class Cursor:
    def __init__(self, cursor=None, rows=()):
        self.cursor, self.rows = cursor, list(rows)
        self.rowcount = cursor.rowcount if cursor else len(self.rows)

    def fetchone(self):
        if not self.cursor:
            return self.rows.pop(0) if self.rows else None
        values = self.cursor.fetchone()
        return None if values is None else Row([d.name for d in self.cursor.description], values)

    def fetchall(self):
        if not self.cursor:
            result, self.rows = self.rows, []
            return result
        return [Row([d.name for d in self.cursor.description], values) for values in self.cursor.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


def bind_sql(statement: str) -> str:
    # Do not translate qmarks inside literals, identifiers or comments.
    parts = re.split(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|--[^\n]*|/\*[\s\S]*?\*/)", statement)
    return "".join(part.replace('%', '%%').replace('?', '%s') if index % 2 == 0
                   else part.replace('%', '%%') for index, part in enumerate(parts))


class PostgresConnection:
    dialect = "postgresql"

    def __init__(self, url: str, namespace: str):
        import psycopg
        from psycopg import sql
        if not re.fullmatch(r"[a-z][a-z0-9_]*", namespace):
            raise ValueError("invalid_database_namespace")
        self.namespace = namespace
        self.raw = psycopg.connect(url, autocommit=True, connect_timeout=5)
        if os.getenv('AI_QA_SCHEMA_MIGRATION')=='true':
            self.raw.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(namespace)))
        elif not self.raw.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(namespace,)).fetchone():
            self.raw.close()
            raise RuntimeError('shared_schema_not_migrated')
        self.raw.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(namespace)))
        self.raw.execute("SET statement_timeout = '30s'")
        self.raw.execute("SET lock_timeout = '10s'")
        self._contexts = []

    def __enter__(self):
        transaction = self.raw.transaction()
        transaction.__enter__()
        self._contexts.append(transaction)
        # Legacy repositories read then update immutable versions. Serialize
        # their write transactions across processes until native row locks are
        # used by a repository; ordinary reads remain concurrent/autocommit.
        self.raw.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self.namespace,))
        return self

    def __exit__(self, *exc):
        return self._contexts.pop().__exit__(*exc)

    def execute(self, statement, parameters=()):
        import psycopg
        original = statement.strip()
        if self.namespace == 'research' and re.match(r'(?:INSERT|UPDATE|DELETE)\b', original, re.I):
            from .execution_context import assert_execution
            assert_execution(self.raw)
        if original.upper().startswith("PRAGMA TABLE_INFO"):
            table = re.fullmatch(r"PRAGMA\s+table_info\((\w+)\)", original, re.I).group(1)
            rows = self.raw.execute("SELECT ordinal_position - 1, column_name, data_type FROM information_schema.columns WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position", (self.namespace, table)).fetchall()
            return Cursor(rows=[Row(('cid', 'name', 'type'), row) for row in rows])
        if original.upper().startswith("PRAGMA"):
            return Cursor()
        if original.upper() == "BEGIN IMMEDIATE":
            self.raw.execute("BEGIN")
            return Cursor(self.raw.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (self.namespace,)))
        if original.upper().startswith("CREATE VIRTUAL TABLE"):
            match = re.fullmatch(r"CREATE VIRTUAL TABLE IF NOT EXISTS (evidence_fts|document_sections_fts) USING fts5\((.*?)\)", original, re.S)
            if not match:
                raise ValueError("unsupported_full_text_schema")
            table = match.group(1)
            columns = ('evidence_id', 'attachment_id', 'content') if table == 'evidence_fts' else ('section_id', 'attachment_id', 'search_text')
            self.raw.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(c + ' TEXT' for c in columns)})")
            self.raw.execute(f"CREATE INDEX IF NOT EXISTS {table}_search_idx ON {table} USING gin(to_tsvector('simple', {columns[-1]}))")
            return Cursor()
        statement = re.sub(r"INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", statement, flags=re.I)
        statement = re.sub(r"\bINTEGER\b", "BIGINT", statement, flags=re.I)
        statement = re.sub(r"json_extract\((\w+\.\w+),'\$\.(\w+)'\)", r"(\1::jsonb ->> '\2')", statement)
        if re.search(r"INSERT OR IGNORE", statement, re.I):
            statement = re.sub(r"INSERT OR IGNORE", "INSERT", statement, flags=re.I).rstrip(';') + " ON CONFLICT DO NOTHING"
        if re.search(r"INSERT OR REPLACE INTO parsed_documents", statement, re.I):
            statement = re.sub(r"INSERT OR REPLACE", "INSERT", statement, flags=re.I) + " ON CONFLICT(attachment_id) DO UPDATE SET payload=excluded.payload"
        if ' MATCH ?' in statement:
            table = 'document_sections_fts' if 'document_sections_fts' in statement else 'evidence_fts'
            column = 'search_text' if table == 'document_sections_fts' else 'content'
            vector = f"to_tsvector('simple', {column})"
            statement = statement.replace(f'bm25({table})', f"-ts_rank({vector}, websearch_to_tsquery('simple', ?))")
            statement = statement.replace(f'{table} MATCH ?', f"{vector} @@ websearch_to_tsquery('simple', ?)")
            parameters = (parameters[0], *parameters)
        try:
            return Cursor(self.raw.execute(bind_sql(statement), tuple(parameters)))
        except psycopg.IntegrityError as exc:
            # Preserve the existing repository's domain conflict conversion.
            raise sqlite3.IntegrityError("shared_database_integrity_conflict") from exc

    def executemany(self, statement, parameters):
        for row in parameters:
            self.execute(statement, row)

    def executescript(self, script):
        # Repository DDL has no procedural bodies; quoted semicolons are not
        # accepted in migrations routed through this deliberately small bridge.
        for statement in script.split(';'):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        self.raw.execute('COMMIT')

    def rollback(self):
        self.raw.execute('ROLLBACK')

    def close(self):
        self.raw.close()


def connect_database(location, *, namespace="public", timeout=5):
    if postgres_url(str(location)):
        return PostgresConnection(str(location), namespace)
    connection = sqlite3.connect(str(location), timeout=timeout, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return connection


def shared_database_url() -> str | None:
    value = os.getenv('DATABASE_URL', '').strip()
    if value and not postgres_url(value):
        raise ValueError('DATABASE_URL_requires_postgresql')
    return value or None
