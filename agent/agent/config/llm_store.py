"""Restricted, atomic model configuration overrides outside immutable releases."""
import os
import tempfile
from pathlib import Path

from dotenv import dotenv_values

LLM_KEYS = frozenset({
    'LLM_API_BASE', 'LLM_API_KEY', 'LLM_MODEL', 'ANSWER_FAST_MODEL',
    'LLM_HTTP_PROXY', 'LLM_TEMPERATURE', 'LLM_MAX_TOKENS', 'LLM_TIMEOUT',
})


def load_llm_overrides() -> None:
    path = os.getenv('LLM_CONFIG_PATH')
    if path:
        for key, value in dotenv_values(path, interpolate=False).items():
            if key in LLM_KEYS and value is not None:
                os.environ[key] = value


def write_llm_overrides(path: Path, updates: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    values = {k: v for k, v in dotenv_values(path, interpolate=False).items()
              if k in LLM_KEYS and v is not None} if path.exists() else {}
    values.update({k: v for k, v in updates.items() if k in LLM_KEYS})
    descriptor, temporary = tempfile.mkstemp(prefix='.llm-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as output:
            for key, value in values.items():
                escaped = value.replace('\\', '\\\\').replace("'", "\\'")
                output.write(f"{key}='{escaped}'\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
