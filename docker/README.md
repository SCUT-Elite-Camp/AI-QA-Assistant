# Docker 本机启动

Web、Agent 和已有数据服务通过两份 Compose 合并管理。
现有 `frontend/.data/sqlite.db` 继续使用；资料沿用 `data-persistence/data/`。
不创建替代旧数据库的新库，不复制或清空现有 Milvus 数据卷。

## 启动

打开 Docker Desktop，等待运行就绪。从仓库根目录执行：

```bash
bash service.sh up
```

脚本备份已有 SQLite，再构建 Web、Agent 和一次性迁移镜像，
显式执行 Web migration，最后后台启动服务。重复启动不自动重建文档向量。
数据库迁移失败时脚本停止，不掩盖错误；保留自动生成的备份再检查日志。
已有本地 Web/Agent 不应与容器同时运行或占用相同端口。

启动后本机访问 http://localhost:3000。
容器已配置 `restart: unless-stopped`；关闭终端不停止服务。

```bash
bash service.sh status
bash service.sh logs agent
bash service.sh logs web
bash service.sh stop
bash service.sh update agent
bash service.sh update web
```

`stop` 只停止 Web 和 Agent，数据服务保留。
`update` 只重新构建并替换指定应用，不自动迁移数据库。
更新含 schema migration 时用 `up` 的备份和显式迁移流程。

## 持久化映射

| Mac 原有目录 | 容器路径 | 用途 |
| --- | --- | --- |
| `frontend/.data/` | `/runtime/web/` | 现有账号、权限与网页聊天 SQLite |
| `data-persistence/data/` | `/runtime/data/` | 现有资料和索引，以及运行后生成的任务、附件、主题、日志 |
| `data-persistence/models/` | `/models/`，只读 | 重排器和 MiniCheck 权重 |

Web/Agent 配置分别从 `frontend/.env`、根目录 `.env` 注入。
Compose 显式覆盖 Mac 路径及 Agent/Milvus 地址，容器使用同一 SQLite。
密钥、资料、数据库和模型不烘焙进镜像。
向量数据继续保存在原 Compose 的命名卷，保持原项目名运行，不删除卷。

本机 Web 容器显式启用 `LOCAL_DOCKER_DEV_PROXY=true` 和 `ALLOW_DEV_LOGIN=true`。
`docker/start-web.mjs` 仅接受 localhost/回环 Host，将请求转到容器内回环服务，
恢复原开发自动登录；保留原登录守卫，并拒绝外部 Host 及其伪造的转发头。
宿主机端口必须保持 `127.0.0.1:3000:3000`。本机测试不要求 GitHub OAuth。
正式远程部署需关闭该适配与开发登录，配置正式认证和 HTTPS Cookie。

## 仍待完成的运行前置条件

- 本机模型目录尚未准备好：默认重排器为
  `cross-encoder/ms-marco-MiniLM-L6-v2`，MiniCheck 为
  `lytang/MiniCheck-DeBERTa-v3-Large`。缺少前者会降级，缺少后者会影响 Thinking 校验。
- Embedding 采用中转站 `text-embedding-3-small`、1536 维。
  若 Milvus 数据由旧模型生成，需要单独重新入库；启动脚本不会修改旧向量。
- 当前是本机访问配置。Docker 下本机自动登录已验证，远程同学访问仍需 HTTPS 和正式登录配置。
- Agent 使用 ARM64 原生镜像和 PyTorch 官方 CPU wheels，不安装 NVIDIA CUDA。
- 原 MinIO 镜像不可拉取，现固定到 Chainguard 镜像摘要；已验证 Milvus 健康。
  数据服务宿主机端口仅绑定 127.0.0.1。

## 验证范围

2026-11-23：Web、Agent、迁移工具 ARM64 镜像构建完成，统一启动流程通过。
SQLite 迁移在自动备份后完成；兼容旧开发初始化器已经添加的同定义
`topic_documents.is_user_uploaded` 字段，仅在核对列定义后登记该迁移。
Web HTTP 200，Agent `/health` 正常、`/ready` 为 ready，Milvus health 为 OK。
已从现有 11 份 JSON 构建 291 块的 BM25 索引，中转站 Embedding 请求返回 200。
Milvus `doc_chunks` 实体数仍为 0，因此该次 ready 只证明检索资源能运行，
当前结果来自 BM25，不证明向量检索或完整问答验收通过。
已验证本机自动登录成功，空聊天请求返回 422 message_required（通过登录检查且不落库）；
外部 Host 及伪造 X-Forwarded-Host 均返回 403。尚未配置 GitHub OAuth；
重排器和 MiniCheck 权重尚未安装。


## 2026-11-25 Confluence 接入

根目录 `.env` 的 `CONFLUENCE_BASE/EMAIL/TOKEN` 已通过服务端认证，
`CONFLUENCE_ACCOUNT_BINDINGS` 仅将当前 `dev-user` 绑定到已核验的原生账号。
其他用户不会自动继承该绑定。

RAG 空间导出 74 页，其中 10 页 `[Eval KB]` 资料只保留原始导出，不进入项目问答。
项目 64 页已严格解析并建立 1,276 个 1536 维 API 向量与 BM25 索引。
原生 read 检查 64/64 通过，本地 ACL 仅授予当前用户。

当前 Compose 通过根目录 `.env` 中三个选择器加载已验证的独立版本：

```dotenv
KNOWLEDGE_DATA_DIR=/runtime/data/confluence-release-20261125
KNOWLEDGE_MILVUS_COLLECTION=doc_chunks_cf_20261125
KNOWLEDGE_SECTION_COLLECTION=document_sections_cf_20261125
```

宿主机目录是 `data-persistence/data/confluence-release-20261125/`，
包含 `raws/confluence`、`documents`、`bm25_index.pkl`、选择清单及验证报告。
旧 `data-persistence/data/documents`、旧 BM25 和旧 Milvus 集合未删除。
配置和 SQLite 备份位于忽略的 `.local-backups/confluence-setup-*`。

通过 `up -d --force-recreate --no-deps agent` 重新创建 Agent 以加载新环境；
此次没有重建 Web 或数据服务镜像。Agent `/ready` 为 ready，全部服务健康。
真实网页登录/CSRF/Fast 问答返回 July 13 演示时长为 **30 分钟以内**并带引用；
这是当前 Confluence 第 3 版的内容，不能继续用旧 JSON 的 9 分钟作为预期。
验证会话：`63af37d6-282f-4e83-94ea-6440212c7455`。这是一道回归题，不代表全面质量验收。
重排和 MiniCheck 权重仍需另外安装，Thinking 尚未完成该依赖准备。

### 2026-11-25 UI investigation

The home page fallback now matches the server's Fast default; an explicitly saved mode is preserved. Chat loading shows elapsed time and BFF stages rather than an unchanging Processing label. This does not supply missing MiniCheck weights: Thinking and Auto paths that require MiniCheck remain unaccepted on this installation. Current Confluence names the Q2 reporting meeting 2026/08/03, not the old export filename's 2026_08_04; its source text states 333 hybrid-index cards. Earlier single-question Fast acceptance does not establish overall chat readiness.

The corrected Aug 3 question was tested through real Web session/CSRF and the configured relay in Fast mode: 41 seconds, persisted answer “The upgraded pipeline generates 333 hybrid-index cards.[1]”, one citation, and a completed SSE stream. Web build and vue-tsc passed. Initial isolated full-suite run: 296 passed, 8 failed, 1 skipped; seven failures came from missing cross-workspace fixture files in the test image. With those fixtures mounted read-only, the affected suites plus chat regressions passed (27 tests). The remaining pre-existing Windows-path expectation in tests/utils/drizzle.test.ts fails on Linux. Browser automation timed out, so no visual end-to-end acceptance is claimed.

### Chat reload behavior (2026-11-25)

Opening an unanswered transcript no longer submits it automatically. Only a fresh home-page submission carries a one-use in-memory intent to start the initial answer; reloading or reopening history does not. The shared-runtime profile may reconnect to an existing run without submitting a new question. Unanswered one-message chats offer an explicit Retry answer button. Several duplicate English transcripts were created by earlier manual diagnostics; they are separate database records, not duplicate sidebar rendering.

### Pending remote setup

Assigned development hostname: `snowstorm-hasty-affluent.ngrok-free.dev`. `docker-compose.remote.yml` is a pending overlay; it disables the local-development proxy and automatic login and requires secure session cookies. It has NOT been activated and no tunnel has been started. Before activation: configure GitHub OAuth credentials with the HTTPS callback `/auth/github`, restrict permitted testers, verify the proxy HTTPS/callback handling, and grant each tester the required local ACL and verified native Confluence account binding. Do not rewrite the public Host to localhost to bypass the development-login guard. Keep the existing loopback-only port mappings.

Remote Web configuration is now active: automatic development login is disabled, secure cookies enabled, fixed HTTPS callback configured, and only GitHub username `tao-991` is allowed to sign in. `service.sh` retains this overlay while root `.env` contains `REMOTE_ACCESS_ENABLED=true`; do not use the older two-file Compose invocation to update Web. Remote GitHub identities do not inherit the existing dev-user ACL or Confluence bindings; these must be set up after identity verification.

No boot-time tunnel service was installed: automatic approval rejected persistent exposure. A temporary foreground ngrok tunnel is used for login validation. Web build, typecheck and ten targeted tests passed. Public authentication completion and authenticated knowledge retrieval remain pending the user's browser login.

Remote login UI correction: the inherited interface did not expose a GitHub login button. Navbar and home now show a direct `/auth/github` link while signed out; the admin navigation button appears only for an admin identity. OAuth endpoint reachability alone was insufficient UI acceptance.

### Explicit shared-snapshot UAT policy — 2026-11-25

The user explicitly authorized sharing their currently imported knowledge with the twelve allowlisted GitHub accounts while per-person Confluence integration is deferred. Root `.env` now sets `SOURCE_ACCESS_MODE=approved_snapshot`. The 64 documents in the active `confluence-release-20261125` corpus have explicit per-user local grants for the twelve verified GitHub numeric IDs; future documents are not automatically granted. Accounts remain separate, non-admin identities, with independent chat ownership. No Atlassian identity impersonation, token distribution, or source-site permission changes were performed. Per-person native Confluence revocations are not enforced in this explicit snapshot mode. Local ACL, active-document, evidence-version/hash and answer checks remain in place. Thinking/MiniCheck limitations are unchanged.

Full SQLite and root environment backups plus the user/grant inventory are under `.local-backups/shared-uat-20261125-220810/`. Runtime verification through `PermissionService.get_accessible_doc_ids_strict` confirmed all twelve accounts resolve 64 documents and an unregistered actor is denied; this is authorization acceptance, not a new full answer-quality test. To restore per-user native checks, configure verified bindings and suitable credentials, then set `SOURCE_ACCESS_MODE=native` and recreate Agent.

MiniCheck installation was cancelled and all partial MiniCheck weights/segments removed at the user’s explicit request on 2026-11-25. The verified ms-marco-MiniLM-L6-v2 reranker installation is retained. No semantic-verification setting was silently disabled; Thinking/MiniCheck readiness remains incomplete.

### Current remote tunnel: Docker-managed

At the user's explicit request, ngrok now runs as a separate `ngrok` service in `docker-compose.remote.yml`. Its official image is pinned by digest; `restart: unless-stopped` keeps it running after unexpected exits and Docker daemon restarts. It forwards only to `http://web:3000` on the existing Compose network and publishes no host ports. `.env.ngrok` contains the existing local agent credential, is mode 0600, and is ignored by Git and Docker builds. No LaunchAgent was installed. This replaces the earlier temporary foreground tunnel.

`bash service.sh up` includes ngrok whenever `REMOTE_ACCESS_ENABLED=true` in root `.env`; `bash service.sh stop` stops ngrok with Web/Agent. For tunnel-only operations, use all three Compose files and service `ngrok`. Docker Desktop must be running; enable its start-at-login option if recovery after Mac login is wanted. An explicitly stopped container stays stopped until started again. GitHub allowlisting and secure cookies remain unchanged.
