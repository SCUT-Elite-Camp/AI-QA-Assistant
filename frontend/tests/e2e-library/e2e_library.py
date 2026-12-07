"""Browser end-to-end check for the My Library page.

Real Vite dev server, real BFF routes and a real SQLite database. Only the
attachment service is replaced by stub_attachment.py, which reports the phases a
real parser/embedding worker would report.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:3100"
CHROME = os.environ.get("E2E_CHROME_PATH") or None
HERE = Path(__file__).parent
STATE = HERE / "state.json"
SHOTS = HERE / "shots"
CHECKS: list[tuple[str, bool, str]] = []


def set_state(payload: dict) -> None:
    STATE.write_text(json.dumps(payload), encoding="utf-8")


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"  :: {detail}"))


def text_of(page) -> str:
    return " ".join(page.inner_text("body").split())


def main() -> int:
    SHOTS.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=CHROME)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        console_errors: list[str] = []
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)

        login = page.request.post(f"{BASE}/api/auth/dev-login", data={})
        check("dev-login 建立会话", login.ok, f"status={login.status}")

        page.goto(f"{BASE}/library")
        page.wait_for_load_state("networkidle")
        body = text_of(page)
        check("页面渲染标题", "Personal Knowledge Library" in body, body[:160])
        check("展示真实上传限额", "up to 50 MB per file" in body and "images 20 MB" in body)
        existing = page.request.get(f"{BASE}/api/library/files").json()["files"]
        if not existing:
            check("空库提示可检索条件", "No documents yet" in body and "Searchable" in body)
        else:
            print(f"SKIP  空库提示（数据库已有 {len(existing)} 个文档）")
        page.screenshot(path=str(SHOTS / "01-empty.png"), full_page=True)

        stamp = time.strftime("%H%M%S")
        ready_name = f"policy-{stamp}.txt"
        broken_name = f"broken-{stamp}.txt"
        set_state({"by_id": {}})
        page.set_input_files(
            "input[type=file]",
            files=[{"name": ready_name, "mimeType": "text/plain", "buffer": b"Retention policy: 7 years."}],
        )
        page.wait_for_selector(f"text={ready_name}", timeout=60_000)
        page.wait_for_selector("text=Processing", timeout=30_000)
        body = text_of(page)
        check("上传后显示进行中", "Processing" in body and "Parsing document" in body, body[:200])
        page.screenshot(path=str(SHOTS / "02-processing.png"), full_page=True)

        listed = page.request.get(f"{BASE}/api/library/files").json()
        document = next(item for item in listed["files"] if item["displayName"] == ready_name)
        version_id = document["latest_version_id"]
        check("BFF 报告进行中且不可检索", document["status"] == "PARSING" and document["searchable"] is False,
              json.dumps({"status": document["status"], "searchable": document["searchable"]}))

        set_state({"by_id": {version_id: {"status": "ready", "evidence_count": 5, "section_count": 2}}})
        page.wait_for_selector("text=Searchable", timeout=40_000)
        page.wait_for_selector("text=5 chunks across 2 sections", timeout=20_000)
        body = text_of(page)
        check("完成后显示 chunk 数与段落数", "5 chunks across 2 sections" in body, body[:300])
        check("完成后给出检索指引", 'Searchable in chat through "My Library"' in body)
        check("完成通知出现", "Ready to search" in body, body[:300])
        page.screenshot(path=str(SHOTS / "03-ready.png"), full_page=True)

        synced = page.request.get(f"{BASE}/api/library/files").json()["files"][0]
        check("BFF 持久化计数并可检索", synced["searchable"] is True and synced["evidence_count"] == 5
              and synced["section_count"] == 2, json.dumps(synced)[:200])

        set_state({"by_id": {}})
        page.set_input_files(
            "input[type=file]",
            files=[{"name": broken_name, "mimeType": "text/plain", "buffer": b"scanned page without text"}],
        )
        page.wait_for_selector(f"text={broken_name}", timeout=60_000)
        failed = page.request.get(f"{BASE}/api/library/files").json()
        broken = next(item for item in failed["files"] if item["displayName"] == broken_name)
        set_state({"by_id": {broken["latest_version_id"]: {"status": "failed", "error_code": "parse_timeout"}}})
        page.wait_for_selector("text=File parsing timed out", timeout=40_000)
        body = text_of(page)
        check("失败显示可读原因", "File parsing timed out" in body, body[:300])
        check("失败提供重建入口", page.locator('[aria-label="Rebuild the search index"]').count() >= 1)
        page.screenshot(path=str(SHOTS / "04-failed.png"), full_page=True)

        page.locator('[aria-label="Ask about this library in chat"]').first.click()
        navigated = True
        try:
            page.wait_for_url(f"{BASE}/", timeout=15_000)
        except Exception:
            navigated = False
        check("可检索文件可跳转带库问答", navigated, page.url)

        check("无前端运行时错误", not console_errors, "; ".join(console_errors[:3]))
        browser.close()

    failed_checks = [item for item in CHECKS if not item[1]]
    print(f"\n{len(CHECKS) - len(failed_checks)}/{len(CHECKS)} checks passed")
    return 1 if failed_checks else 0


if __name__ == "__main__":
    raise SystemExit(main())
