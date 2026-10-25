"""Publish versioned application resources from a trusted deployment console."""
import argparse
import json
from pathlib import Path
import sys

for directory in ('data-persistence','data-pipeline','toolset'):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/directory))
from data_persistence.static_resources import publish,RETRIEVAL_RULES,RETRIEVAL_CONSTANTS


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


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest='command',required=True)
    commands.add_parser('seed',help='Insert built-ins only if missing; never overwrite published versions')
    put=commands.add_parser('put');put.add_argument('--name',required=True);put.add_argument('--kind',required=True,choices=['prompt','dictionary','labels','constants']);put.add_argument('--file',type=Path,required=True)
    args=parser.parse_args()
    if args.command=='seed':
        for name,(kind,value) in builtins().items():publish(name,kind,value,only_missing=True)
        print('Missing built-in resources seeded; existing versions preserved.')
    else:
        value=args.file.read_text('utf-8') if args.kind=='prompt' else json.loads(args.file.read_text('utf-8'))
        publish(args.name,args.kind,value)
        print('Resource published with a new database version; old cache entries expire automatically.')


if __name__=='__main__':main()
