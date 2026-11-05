import os
import re
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import requests
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from agent.auth import verify_agent_key
from agent.config.settings import settings
from agent.config.llm_store import write_llm_overrides
from agent.llm.provider_options import apply_provider_options
import agent.api.chat_routes as chat_routes

router = APIRouter(prefix="/api/config", tags=["config"])


class LLMConfigResponse(BaseModel):
    llm_api_base: str
    llm_model: str
    llm_api_key_masked: str
    has_api_key: bool
    llm_http_proxy: Optional[str] = None
    llm_temperature: float = 0.1
    llm_max_tokens: int = 2000
    llm_timeout: int = 60


class LLMTestRequest(BaseModel):
    llm_api_base: str = Field(min_length=1)
    llm_model: str = Field(min_length=1)
    llm_api_key: Optional[str] = None
    llm_http_proxy: Optional[str] = None
    llm_temperature: Optional[float] = Field(default=0.1, ge=0, le=2)
    llm_timeout: Optional[int] = Field(default=30, ge=1, le=600)


class LLMTestResponse(BaseModel):
    success: bool
    latency_ms: int
    reply: Optional[str] = None
    model: str
    error: Optional[str] = None


class LLMSaveRequest(BaseModel):
    llm_api_base: str
    llm_model: str
    llm_api_key: Optional[str] = None
    llm_http_proxy: Optional[str] = None
    llm_temperature: Optional[float] = Field(default=0.1, ge=0, le=2)
    llm_max_tokens: Optional[int] = Field(default=2000, ge=1, le=131072)
    llm_timeout: Optional[int] = Field(default=60, ge=1, le=600)


def _credentials(payload) -> tuple[str, str]:
    base = payload.llm_api_base.strip().rstrip('/')
    parsed = urlsplit(base)
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise HTTPException(422, 'Enter an HTTP(S) OpenAI-compatible API base URL without credentials or query parameters.')
    if not payload.llm_model.strip():
        raise HTTPException(422, 'Model name is required.')
    supplied = (payload.llm_api_key or '').strip()
    if not supplied and settings.LLM_API_KEY and parsed.hostname != urlsplit(settings.LLM_API_BASE).hostname:
        raise HTTPException(422, 'Enter the API key for the new provider; the existing key cannot be forwarded to a different host.')
    return base, supplied or settings.LLM_API_KEY


class LLMSaveResponse(BaseModel):
    success: bool
    message: str


def _mask_key(key: str) -> str:
    if not key:
        return ""
    key = key.strip()
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}...{key[-4:]}"


def _update_env_file(filepath: Path, updates: dict[str, str]) -> None:
    """Updates key-value pairs in a .env file while preserving comments and existing structure."""
    if not filepath.exists():
        filepath.parent.mkdir(parents=True, exist_ok=True)
        content = ""
    else:
        content = filepath.read_text(encoding="utf-8")

    lines = content.splitlines()
    found_keys = set()
    new_lines = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            new_lines.append(line)
            continue

        matched_key = None
        for key in updates.keys():
            if re.match(rf"^{re.escape(key)}\s*=", stripped):
                matched_key = key
                break

        if matched_key:
            new_lines.append(f"{matched_key}={updates[matched_key]}")
            found_keys.add(matched_key)
        else:
            new_lines.append(line)

    for key, val in updates.items():
        if key not in found_keys:
            new_lines.append(f"{key}={val}")

    filepath.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


@router.get("/llm", response_model=LLMConfigResponse)
def get_llm_config(_: None = Depends(verify_agent_key)) -> LLMConfigResponse:
    """Get current LLM configuration with masked API key."""
    proxy = os.getenv("LLM_HTTP_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or ""
    return LLMConfigResponse(
        llm_api_base=settings.LLM_API_BASE,
        llm_model=settings.LLM_MODEL,
        llm_api_key_masked=_mask_key(settings.LLM_API_KEY),
        has_api_key=bool(settings.LLM_API_KEY),
        llm_http_proxy=proxy,
        llm_temperature=settings.LLM_TEMPERATURE,
        llm_max_tokens=settings.LLM_MAX_TOKENS,
        llm_timeout=settings.LLM_TIMEOUT,
    )


@router.post("/llm/test", response_model=LLMTestResponse)
def test_llm_connection(
    payload: LLMTestRequest,
    _: None = Depends(verify_agent_key),
) -> LLMTestResponse:
    """Test LLM API connectivity with specified credentials and parameters."""
    base, api_key = _credentials(payload)
    endpoint = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    body = {
        "model": payload.llm_model.strip(),
        "messages": [
            {"role": "user", "content": "Respond with 'Hello, API connection is successful.' in one short sentence."}
        ],
        "temperature": payload.llm_temperature if payload.llm_temperature is not None else 0.1,
        "max_tokens": 100,
    }

    session = requests.Session()
    proxy = payload.llm_http_proxy.strip() if payload.llm_http_proxy is not None else (os.getenv("LLM_HTTP_PROXY") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY"))
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    else:
        session.trust_env = True

    timeout = payload.llm_timeout or 15
    start_time = time.perf_counter()

    try:
        resp = session.post(endpoint, json=apply_provider_options(body, base), headers=headers, timeout=timeout, allow_redirects=False)
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)

        if resp.status_code == 200:
            data = resp.json()
            choices = data.get('choices') if isinstance(data, dict) else None
            message = choices[0].get('message', {}) if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
            reply = message.get('content')
            if not isinstance(reply, str) or not reply.strip():
                return LLMTestResponse(success=False, latency_ms=elapsed_ms, model=payload.llm_model,
                                       error='The endpoint returned no assistant text. Check the model and Chat Completions compatibility.')
            return LLMTestResponse(
                success=True,
                latency_ms=elapsed_ms,
                reply=reply.strip().replace(api_key, '[REDACTED]') if api_key else reply.strip(),
                model=payload.llm_model,
            )

        err_detail = resp.text
        try:
            err_json = resp.json()
            if "error" in err_json:
                err_detail = err_json["error"].get("message") or str(err_json["error"])
        except Exception:
            pass

        return LLMTestResponse(
            success=False,
            latency_ms=elapsed_ms,
            model=payload.llm_model,
            error=f"HTTP {resp.status_code}: {(err_detail.replace(api_key, '[REDACTED]') if api_key else err_detail)[:300]}",
        )
    except requests.Timeout:
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return LLMTestResponse(
            success=False,
            latency_ms=elapsed_ms,
            model=payload.llm_model,
            error=f"请求超时（超过 {timeout} 秒），请检查 API 地址或代理设置",
        )
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return LLMTestResponse(
            success=False,
            latency_ms=elapsed_ms,
            model=payload.llm_model,
            error=f"Network or connection error: {type(exc).__name__}",
        )
    finally:
        session.close()


@router.post("/llm/save", response_model=LLMSaveResponse)
def save_llm_config(
    payload: LLMSaveRequest,
    _: None = Depends(verify_agent_key),
) -> LLMSaveResponse:
    """Save LLM configuration to agent/.env and apply it to runtime immediately."""
    base, api_key = _credentials(payload)
    proxy = payload.llm_http_proxy.strip() if payload.llm_http_proxy is not None else (os.getenv("LLM_HTTP_PROXY") or "")

    updates = {
        "LLM_API_BASE": base,
        "LLM_MODEL": payload.llm_model.strip(),
        "ANSWER_FAST_MODEL": payload.llm_model.strip(),
        "LLM_API_KEY": api_key,
        "LLM_HTTP_PROXY": proxy,
        "LLM_TEMPERATURE": str(payload.llm_temperature if payload.llm_temperature is not None else 0.1),
        "LLM_MAX_TOKENS": str(payload.llm_max_tokens if payload.llm_max_tokens is not None else 2000),
        "LLM_TIMEOUT": str(payload.llm_timeout if payload.llm_timeout is not None else 60),
    }

    # Production releases can be read-only; persist overrides in a dedicated writable file.
    agent_dir = Path(__file__).resolve().parents[2]
    agent_env = agent_dir / ".env"
    try:
        if os.getenv('LLM_CONFIG_PATH'):
            write_llm_overrides(Path(os.environ['LLM_CONFIG_PATH']), updates)
        else:
            _update_env_file(agent_env, updates)
            root_env = agent_dir.parent / '.env'
            if root_env.exists():
                _update_env_file(root_env, updates)
    except OSError:
        raise HTTPException(503, 'Model configuration could not be saved. Configure a writable LLM_CONFIG_PATH.') from None

    # 3. Apply to runtime settings
    settings.LLM_API_BASE = updates["LLM_API_BASE"]
    settings.LLM_MODEL = updates["LLM_MODEL"]
    settings.ANSWER_FAST_MODEL = updates['ANSWER_FAST_MODEL']
    settings.LLM_API_KEY = updates["LLM_API_KEY"]
    if updates["LLM_HTTP_PROXY"]:
        os.environ["LLM_HTTP_PROXY"] = updates["LLM_HTTP_PROXY"]
    elif "LLM_HTTP_PROXY" in os.environ:
        del os.environ["LLM_HTTP_PROXY"]

    settings.LLM_TEMPERATURE = float(updates["LLM_TEMPERATURE"])
    settings.LLM_MAX_TOKENS = int(updates["LLM_MAX_TOKENS"])
    settings.LLM_TIMEOUT = int(updates["LLM_TIMEOUT"])

    # 4. Reset singleton Agent instance so newly configured client is created on next request
    chat_routes.get_application_container().shutdown()

    return LLMSaveResponse(
        success=True,
        message="Model API configuration saved and applied to Fast and Thinking.",
    )
