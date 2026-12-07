# My Library browser check

A browser-level check of the Personal Library page in issue #89: upload a file,
watch it move through processing, see the completion summary and toast, see a
failure reason, and jump into chat.

**This is a UI-flow check, not acceptance evidence.** It drives the real Vite dev
server, the real Web BFF routes and a real SQLite database, but the attachment
service is replaced by `stub_attachment.py`. No parser, embedding model or vector
index runs here, so it can never stand in for the real-environment upload
acceptance described in `docs/personal-library/`.

## What is real vs. stubbed

| Layer | Real? |
| --- | --- |
| Vue page, router, Nuxt UI components, toasts | real Chromium via Playwright |
| Web BFF routes (`/api/library/files`, `/api/library/files/{id}/status`) | real |
| SQLite schema, migrations, status persistence and activation | real |
| Attachment service phases, chunk counts, failures | stubbed by `stub_attachment.py` from `state.json` |

## Run it

```bash
# 1. stub attachment service (port 18000)
cd frontend/tests/e2e-library
ATTACHMENT_INTERNAL_SECRET=e2e-secret python -m uvicorn stub_attachment:app --host 127.0.0.1 --port 18000

# 2. dev server with the library flags and a scratch database (port 3100)
cd frontend
NODE_ENV=development ALLOW_DEV_LOGIN=true \
ATTACHMENTS_ENABLED=true PERSONAL_LIBRARY_ENABLED=true \
TURSO_DATABASE_URL="file:$PWD/.data/e2e-library.db" \
AGENT_BASE_URL="http://127.0.0.1:18000" ATTACHMENT_INTERNAL_SECRET=e2e-secret \
./node_modules/.bin/vite --port 3100 --strictPort

# 3. drive the browser
cd frontend/tests/e2e-library
python e2e_library.py
```

`E2E_CHROME_PATH` can point at an already installed Chromium when the Playwright
build for the installed package version is missing:

```bash
E2E_CHROME_PATH="$LOCALAPPDATA/ms-playwright/chromium-1228/chrome-win64/chrome.exe" python e2e_library.py
```

Screenshots land in `shots/`; `state.json` is the stub's phase control file.
Both are created at runtime and are not committed. Each run uploads uniquely
named files, so it can be repeated against the same scratch database.
