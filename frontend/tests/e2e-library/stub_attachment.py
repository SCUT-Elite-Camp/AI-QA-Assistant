"""Minimal attachment-service stand-in for the local browser E2E run.

Only the endpoints the Web BFF needs while a library upload is processed are
implemented. Status data comes from state.json so the Playwright script can move
a version from parsing to ready or failed.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

STATE_FILE = Path(__file__).with_name("state.json")
SECRET = os.environ.get("ATTACHMENT_INTERNAL_SECRET", "e2e-secret")
app = FastAPI()


def _state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _record(attachment_id: str) -> dict:
    by_id = _state().get("by_id", {})
    item = by_id.get(attachment_id, {})
    return {
        "id": attachment_id,
        "status": item.get("status", "parsing"),
        "error_code": item.get("error_code", ""),
        "evidence_count": item.get("evidence_count", 0),
        "section_count": item.get("section_count", 0),
    }


@app.middleware("http")
async def _authorize(request: Request, call_next):
    if request.headers.get("authorization") != f"Bearer {SECRET}":
        return JSONResponse({"detail": "unauthorized"}, status_code=401)
    return await call_next(request)


@app.post("/private-files/v1/attachments/{attachment_id}")
async def upload(attachment_id: str, request: Request):
    body = await request.body()
    return {
        "id": attachment_id,
        "filename": "upload.bin",
        "size_bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "status": "parsing",
        "error_code": "",
    }


@app.get("/private-files/v1/attachments/{attachment_id}")
def metadata(attachment_id: str):
    return _record(attachment_id)


@app.post("/private-files/v1/attachments/{attachment_id}/library/activate")
def activate(attachment_id: str):
    return {"activated": True, "active_id": attachment_id, "stale_ids": []}


@app.post("/private-files/v1/attachments/{attachment_id}/retry")
def retry(attachment_id: str):
    return _record(attachment_id)


@app.delete("/private-files/v1/attachments/{attachment_id}")
def delete(attachment_id: str):
    return Response(status_code=204)
