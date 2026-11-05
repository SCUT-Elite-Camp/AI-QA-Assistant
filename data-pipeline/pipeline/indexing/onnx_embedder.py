"""Offline, single-session BGE inference without Torch or Transformers."""
from __future__ import annotations

import hashlib
import json
import threading
import os
from functools import lru_cache
from pathlib import Path


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


class OnnxEmbedder:
    def __init__(self, directory, *, threads=1):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        self.directory = Path(directory)
        self.profile = json.loads((self.directory / 'embedding.json').read_text(encoding='utf-8'))
        policy = self.profile
        if (policy.get('schema') != 'bge-onnx-cls-v1' or policy.get('dimension') != 384
                or policy.get('pooling') != 'cls' or policy.get('normalize') is not True
                or policy.get('max_length') != 512 or policy.get('query_prefix') != ''):
            raise ValueError('unsupported_embedding_profile')
        for name, key in [('model.int8.onnx', 'model_sha256'), ('tokenizer.json', 'tokenizer_sha256')]:
            if file_hash(self.directory / name) != policy.get(key):
                raise ValueError('embedding_artifact_hash_mismatch')
        self.fingerprint = hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        self.tokenizer = Tokenizer.from_file(str(self.directory / 'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=0, pad_token='[PAD]')
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(4, int(threads)))
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(self.directory / 'model.int8.onnx'), options,
                                           providers=['CPUExecutionProvider'])
        self.lock = threading.Lock()

    def encode(self, texts):
        import numpy as np
        if not texts:
            return []
        if len(texts) > 32 or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise ValueError('invalid_embedding_batch')
        with self.lock:
            tokens = self.tokenizer.encode_batch(texts)
            inputs = {'input_ids': np.asarray([t.ids for t in tokens], dtype=np.int64),
                      'attention_mask': np.asarray([t.attention_mask for t in tokens], dtype=np.int64),
                      'token_type_ids': np.asarray([t.type_ids for t in tokens], dtype=np.int64)}
            inputs = {i.name: inputs[i.name] for i in self.session.get_inputs()}
            hidden = self.session.run(None, inputs)[0]
            vectors = hidden[:, 0, :].astype(np.float32)
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            if vectors.shape != (len(texts), 384) or not np.isfinite(vectors).all() or not (norms > 0).all():
                raise ValueError('invalid_embedding_output')
            return (vectors / norms).tolist()


@lru_cache(maxsize=2)
def _configured(directory, threads):
    return OnnxEmbedder(directory, threads=threads)


def configured_embedder():
    directory = os.environ.get('ONNX_EMBEDDING_MODEL_PATH')
    if not directory:
        raise ValueError('ONNX_EMBEDDING_MODEL_PATH_required')
    return _configured(str(Path(directory).resolve()), int(os.getenv('ONNX_EMBEDDING_THREADS', '1')))
