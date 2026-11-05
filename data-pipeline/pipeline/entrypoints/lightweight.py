"""Build immutable, portable ONNX/index artifacts locally for a small server."""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path


def export_model(model_dir, output):
    import torch
    from transformers import AutoModel, AutoTokenizer
    from onnxruntime.quantization import quantize_dynamic, QuantType
    from pipeline.indexing.onnx_embedder import file_hash, OnnxEmbedder
    model_dir, output = Path(model_dir), Path(output)
    if output.exists():
        raise FileExistsError(output)
    pooling = json.loads((model_dir / '1_Pooling/config.json').read_text())
    if (pooling.get('word_embedding_dimension') != 384 or pooling.get('pooling_mode_cls_token') is not True
            or any(pooling.get(k) for k in ('pooling_mode_mean_tokens', 'pooling_mode_max_tokens'))):
        raise ValueError('expected_bge_small_cls_pooling')
    output.mkdir(parents=True)
    model = AutoModel.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False,
                                     attn_implementation='eager').eval()
    tokenizer = AutoTokenizer.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
    inputs = tokenizer(['A source permission check.', 'A deployment configuration.'], return_tensors='pt', padding=True)
    class Encoder(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder = model
        def forward(self, input_ids, attention_mask, token_type_ids):
            return self.encoder(input_ids=input_ids, attention_mask=attention_mask,
                                token_type_ids=token_type_ids).last_hidden_state
    torch.set_num_threads(4)
    with torch.no_grad():
        torch.onnx.export(Encoder(), (inputs['input_ids'], inputs['attention_mask'], inputs['token_type_ids']),
            str(output / 'model.fp32.onnx'), input_names=['input_ids', 'attention_mask', 'token_type_ids'],
            output_names=['last_hidden_state'], dynamic_axes={name: {0: 'batch', 1: 'sequence'} for name in
                ['input_ids', 'attention_mask', 'token_type_ids', 'last_hidden_state']}, opset_version=17, dynamo=False)
    quantize_dynamic(str(output / 'model.fp32.onnx'), str(output / 'model.int8.onnx'),
                     weight_type=QuantType.QInt8, per_channel=True, reduce_range=True,
                     op_types_to_quantize=['MatMul', 'Gemm'])
    shutil.copyfile(model_dir / 'tokenizer.json', output / 'tokenizer.json')
    profile = {'schema': 'bge-onnx-cls-v1', 'model_id': 'BAAI/bge-small-en-v1.5', 'dimension': 384,
        'pooling': 'cls', 'normalize': True, 'max_length': 512, 'query_prefix': '',
        'model_sha256': file_hash(output / 'model.int8.onnx'), 'tokenizer_sha256': file_hash(output / 'tokenizer.json')}
    (output / 'embedding.json').write_text(json.dumps(profile, indent=2), encoding='utf-8')
    OnnxEmbedder(output).encode(['Model installation verification.'])
    print(json.dumps({'dimension': 384, 'quantized_bytes': (output / 'model.int8.onnx').stat().st_size}))


def build_index(documents, model_dir, output):
    from pipeline.indexing.onnx_embedder import OnnxEmbedder, file_hash
    from data_persistence.lightweight_index import connect, initialize, insert_chunk
    from tool_layer.evidence_metadata import source_metadata
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    embedder = OnnxEmbedder(model_dir)
    source_dir = Path(documents)
    copied = output / 'documents'
    copied.mkdir(parents=True)
    manifest = {'schema': 'sqlite-vec-package-v1', 'embedding_fingerprint': embedder.fingerprint,
                'documents': [], 'excluded': []}
    count = 0
    with connect(output / 'index.sqlite', readonly=False) as db:
        initialize(db, embedder.profile, embedder.fingerprint)
        for path in sorted(source_dir.glob('*.json')):
            document = json.loads(path.read_text(encoding='utf-8'))
            doc_id = document.get('doc_id')
            metadata = document.get('metadata') or {}
            if not isinstance(doc_id, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+', doc_id) or doc_id in {'.', '..'}:
                raise ValueError('invalid_document_id')
            if document.get('active_version') is False:
                manifest['excluded'].append({'doc_id': doc_id, 'reason': 'inactive_version'})
                continue
            if not document.get('content') and not document.get('chunks'):
                manifest['excluded'].append({'doc_id': doc_id, 'reason': 'no_parsed_text'})
                continue
            if (metadata.get('source_type') not in {'confluence_cloud', 'confluence_attachment'}
                    or not isinstance(document.get('content'), str) or not document['content']
                    or not metadata.get('source_content_sha256') or not metadata.get('version')):
                raise ValueError('source_lineage_required:' + doc_id)
            provenance = source_metadata(document)
            chunks = document.get('chunks') or []
            for offset in range(0, len(chunks), 8):
                batch = chunks[offset:offset + 8]
                texts = [c.get('index_text') or c.get('text') or '' for c in batch]
                vectors = embedder.encode(texts)
                for chunk, vector in zip(batch, vectors):
                    row = {**chunk, **provenance, 'doc_id': doc_id, 'chunk_id': chunk['chunk_id'],
                        'chunk_index': chunk['index'], 'chunk_text': chunk['text'], 'title': document.get('title') or doc_id,
                        'source_url': document.get('source_url') or '', 'space': document.get('space') or '',
                        'doc_type': document.get('doc_type') or ''}
                    insert_chunk(db, row, vector)
                    count += 1
            destination = copied / (doc_id + '.json')
            if destination.exists():
                raise ValueError('duplicate_document_id')
            shutil.copyfile(path, destination)
            manifest['documents'].append({'doc_id': doc_id, 'file_sha256': file_hash(destination),
                'version': provenance['source_version'], 'content_hash': provenance['content_hash'], 'chunks': len(chunks)})
    manifest['index_sha256'] = file_hash(output / 'index.sqlite')
    manifest['chunk_count'] = count
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps({'documents': len(manifest['documents']), 'chunks': count, 'index_sha256': manifest['index_sha256']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    export = commands.add_parser('export-model')
    export.add_argument('--model-dir', required=True)
    export.add_argument('--output', required=True)
    build = commands.add_parser('build')
    build.add_argument('--documents', required=True)
    build.add_argument('--model-dir', required=True)
    build.add_argument('--output', required=True)
    args = vars(parser.parse_args())
    command = args.pop('command')
    (export_model if command == 'export-model' else build_index)(**args)


if __name__ == '__main__':
    main()
