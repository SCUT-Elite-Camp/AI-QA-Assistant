"""Copy a stopped, read-only SQLite snapshot into an EMPTY PostgreSQL schema.

No source is changed. Unknown lineage is copied verbatim. This command is
explicit and never runs during service startup. Run Web/runtime migrations
and initialize the selected repository schema first.
"""
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'data-persistence'))


def migrate(source:Path,url:str,namespace:str):
    import psycopg
    from psycopg import sql
    from psycopg.types.json import Jsonb
    if namespace not in {'public','research','private_files'}:raise ValueError('invalid_target_schema')
    if not source.is_file():raise ValueError('source_snapshot_missing')
    report={'namespace':namespace,'tables':{},'unmapped_tables':[]}
    with sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True) as local,psycopg.connect(url) as target:
        local.row_factory=sqlite3.Row
        local.execute('BEGIN')
        target.execute("SELECT pg_advisory_xact_lock(hashtextextended('storage-migration',0))")
        names={row[0] for row in local.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        columns=target.execute("SELECT table_name,column_name,data_type,column_default FROM information_schema.columns WHERE table_schema=%s ORDER BY ordinal_position",(namespace,)).fetchall()
        tables={}
        for table,name,kind,default in columns:
            if table.startswith(('runtime_','auth_','checkpoint','drizzle')):continue
            tables.setdefault(table,[]).append((name,kind,default))
        selected=names & tables.keys()
        report['unmapped_tables']=sorted(names-selected)
        # Refuse a partial merge into an existing environment, even when the
        # populated target table is absent from the source snapshot.
        for table in tables:
            if target.execute(sql.SQL('SELECT EXISTS(SELECT 1 FROM {}.{})').format(sql.Identifier(namespace),sql.Identifier(table))).fetchone()[0]:
                raise ValueError('target_schema_not_empty')
        dependencies={table:set() for table in selected}
        for child,parent in target.execute('''SELECT c.relname,p.relname FROM pg_constraint fk
            JOIN pg_class c ON c.oid=fk.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            JOIN pg_class p ON p.oid=fk.confrelid WHERE fk.contype='f' AND n.nspname=%s''',(namespace,)):
            if child in selected and parent in selected and child!=parent:dependencies[child].add(parent)
        ordered=[]
        while dependencies:
            ready=sorted(table for table,parents in dependencies.items() if not parents)
            if not ready:raise ValueError('cyclic_foreign_keys_require_explicit_migration')
            for table in ready:
                ordered.append(table);dependencies.pop(table)
            for parents in dependencies.values():parents.difference_update(ready)
        for table in ordered:
            source_columns={row[1] for row in local.execute(f'PRAGMA table_info("{table}")')}
            fields=[(name,kind) for name,kind,_ in tables[table] if name in source_columns]
            query=sql.SQL('INSERT INTO {}.{} ({}) VALUES ({})').format(sql.Identifier(namespace),sql.Identifier(table),sql.SQL(',').join(sql.Identifier(name) for name,_ in fields),sql.SQL(',').join(sql.Placeholder() for _ in fields))
            count=0
            for row in local.execute('SELECT * FROM "'+table.replace('"','""')+'"'):
                values=[]
                for name,kind in fields:
                    value=row[name]
                    if value is not None:
                        if kind=='boolean':value=bool(value)
                        elif kind.startswith('timestamp'):value=datetime.fromtimestamp(value,timezone.utc)
                        elif kind in {'json','jsonb'}:value=Jsonb(json.loads(value))
                    values.append(value)
                target.execute(query,values);count+=1
            actual=target.execute(sql.SQL('SELECT count(*) FROM {}.{}').format(sql.Identifier(namespace),sql.Identifier(table))).fetchone()[0]
            if actual!=count:raise ValueError('migration_row_count_mismatch')
            for name,_,_ in tables[table]:
                sequence=target.execute('SELECT pg_get_serial_sequence(%s,%s)',(f'{namespace}.{table}',name)).fetchone()[0]
                if sequence:
                    maximum=target.execute(sql.SQL('SELECT max({}) FROM {}.{}').format(sql.Identifier(name),sql.Identifier(namespace),sql.Identifier(table))).fetchone()[0]
                    target.execute('SELECT setval(%s,%s,%s)',(sequence,maximum or 1,maximum is not None))
            report['tables'][table]={'source_rows':count,'target_rows':actual}
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--namespace',choices=['public','research','private_files'],required=True)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    result=migrate(args.source,os.environ['DATABASE_URL'],args.namespace)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(result,indent=2)+'\n','utf-8')
    print('Snapshot imported; inspect the report and verify source hashes before cutover.')
