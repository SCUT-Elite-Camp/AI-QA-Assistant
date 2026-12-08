"""Publish versioned application resources from a trusted deployment console."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sys

for directory in ('data-persistence','data-pipeline','toolset'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/directory))
from data_persistence.content_cache import canonical
from data_persistence.static_resources import (
    RETRIEVAL_CONSTANTS,
    RETRIEVAL_RULES,
    connect_database,
    database_url,
    publish,
)

LEGACY_BUILTIN_HASHES: dict[str, frozenset[str]] = {
    'prompt.fast.grounded': frozenset({'672c41707b2fb5f4c6214be3b49beac9c805bfeab8f203426d5fcf0ec3b723c2'}),
    'prompt.fast.general': frozenset({'08e5f662e5f47f08e773aa3b0f59fd8ca2e73e8ba75b329468efc293c5708697'}),
    'prompt.thinking.agent': frozenset({'efda70ee766078bacaa00417d8c03661aa03976af78d4869e91dedff49868752'}),
    'prompt.thinking.answer': frozenset({'a568e747eaa7bffa12f40c89e0dfd5040d827c6c7fa8cacded7c614741fa971e'}),
    'prompt.legacy.system': frozenset({'3da31a57d1bed32f2aecaf81672a9c27e9188b278414efdc77305fe9064e0414'}),
    'retrieval.constants': frozenset({'ce079ff0e477ffa15e0680f292c493b1949fa76d1820e5b775d96d9f585276eb'}),
}


def builtins():
    from agent.prompt.templates import SYSTEM_ROLE,ANSWER_RULES,FAST_SYSTEM_ROLE,FAST_REFERENCE_RULES,FAST_GENERAL_RULES
    from agent.chat.thinking_prompt import AGENT_INSTRUCTION,ANSWER_INSTRUCTION
    from agent.evidence.answer_grounding import GROUNDING_INSTRUCTION
    return {'prompt.fast.grounded':('prompt',FAST_SYSTEM_ROLE+FAST_REFERENCE_RULES+'\n\n'+GROUNDING_INSTRUCTION),
            'prompt.fast.general':('prompt',FAST_SYSTEM_ROLE+FAST_GENERAL_RULES),
            'prompt.thinking.agent':('prompt',AGENT_INSTRUCTION),'prompt.thinking.answer':('prompt',ANSWER_INSTRUCTION),
            'prompt.legacy.system':('prompt',SYSTEM_ROLE),'prompt.legacy.rules':('prompt',ANSWER_RULES),
            'retrieval.rules':('dictionary',RETRIEVAL_RULES),'retrieval.constants':('constants',RETRIEVAL_CONSTANTS),
            'retrieval.labels':('labels',['vector','bm25','hybrid'])}


def sync_builtins(selected: list[str], *, force: bool = False) -> tuple[int, int, int, int]:
    """Upgrade missing or unmodified legacy built-ins without overwriting customized entries unless forced."""
    items = builtins()
    with closing(connect_database(database_url())) as db:
        rows = {
            row['name']: row
            for row in db.execute('SELECT name, kind, version, content_hash FROM application_resources').fetchall()
        }
    updated = 0
    unchanged = 0
    customized = 0
    changed_concurrently = 0
    for name in selected:
        kind, value = items[name]
        target_hash = hashlib.sha256(canonical(value).encode()).hexdigest()
        existing = rows.get(name)
        if existing is None:
            written = publish(name, kind, value, only_missing=True)
        elif existing['kind'] == kind and existing['content_hash'] == target_hash:
            unchanged += 1
            continue
        elif force or (existing['kind'] == kind and existing['content_hash'] in LEGACY_BUILTIN_HASHES.get(name, frozenset())):
            written = publish(name, kind, value, expected=(existing['version'], existing['content_hash']))
        else:
            customized += 1
            continue
        if written:
            updated += 1
        else:
            changed_concurrently += 1
    return updated, unchanged, customized, changed_concurrently


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('seed',help='Insert built-ins only if missing; never overwrite published versions')
    sync=commands.add_parser('sync-builtins',help='Upgrade unmodified legacy built-in resources to current code definitions')
    target_group=sync.add_mutually_exclusive_group(required=True)
    target_group.add_argument('--name',action='append',dest='names',help='Built-in resource name to upgrade (repeatable)')
    target_group.add_argument('--all',action='store_true',dest='sync_all',help='Check all built-in resources')
    sync.add_argument('--force',action='store_true',help='Overwrite customized built-in resources too')
    put=commands.add_parser('put');put.add_argument('--name',required=True);put.add_argument('--kind',required=True,choices=['prompt','dictionary','labels','constants']);put.add_argument('--file',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='seed':
        for name,(kind,value) in builtins().items():publish(name,kind,value,only_missing=True)
        print('Missing built-in resources seeded; existing versions preserved.')
    elif args.command=='sync-builtins':
        items=builtins()
        selected=list(items.keys()) if args.sync_all else list(dict.fromkeys(args.names))
        unknown=[name for name in selected if name not in items]
        if unknown:
            parser.error(f"unknown built-in resource(s): {', '.join(unknown)}")
        updated, unchanged, customized, changed_concurrently = sync_builtins(selected, force=args.force)
        print(f"Synchronized {updated} built-in resource(s); skipped {unchanged} unchanged, "
              f"{customized} customized and {changed_concurrently} changed concurrently.")
    else:
        value=args.file.read_text('utf-8') if args.kind=='prompt' else json.loads(args.file.read_text('utf-8'))
        publish(args.name,args.kind,value)
        print('Resource published with a new database version; old cache entries expire automatically.')


if __name__=='__main__':main()
