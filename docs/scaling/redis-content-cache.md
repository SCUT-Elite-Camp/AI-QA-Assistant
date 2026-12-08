# 问答上下文、召回与静态资源缓存

更新：2026-10-23。缓存可在本地 SQLite 或共享 PostgreSQL 模式使用，不要求启用多实例。
Redis 是可丢弃的加速层；持久消息、当前权限、来源版本/hash 和任务配额仍由原链路负责。

## 已接入位置

| 内容 | 缓存方式 | 命中后仍执行 |
| --- | --- | --- |
| 单用户多轮上下文 | Web 按数据库、用户、chat、history revision、消息 ID/sequence 或 Snapshot ID/version 缓存原始记录；MGET 批读旧消息，仅新消息/缺失记录从 SQL 补取正文 | 当前会话/启用身份、归属/成员；SQL 当前消息清单与活动 Snapshot 元数据；每次上下文组装重新检查来源权限、版本/hash；未知 lineage 仍隔离 |
| RAG 候选召回 | 企业 `SearchTool.search/search_direct` 缓存候选片段及原始分数；个人库按 owner/KB/当前活动版本缓存候选并复用查询 embedding | 当前授权范围、结果过滤、原文精确匹配、重排、AccessGuard capture、每次模型调用与最终释放检查；个人库每次从当前授权版本重取原文 |
| 热知识片段 | JSON 正文投影按路径/文件 stamp 缓存；单次检索内最多 32 个同版本投影，总计不超过 2 MiB | 权威 source/permission loader 不用此缓存；文件不存在/变化失配，当前来源/hash 仍重新核对 |
| 模板、字典、标签、常量 | 代码默认资源按内容 digest 缓存；可选数据库资源按 name/kind/version/hash 缓存 payload | 数据库资源每次读轻量版本头；数据库不可用不释放未经确认的旧配置；没有浏览器发布入口 |

Memory 只缓存 BFF 原始 Snapshot/Tail，不缓存“已授权上下文”。Agent 仍只接受 BFF 受信上下文，不按 `session_id` 自行恢复历史。普通历史快照浏览政策不变。编辑/重新生成提升 history revision，Snapshot 归档/替换改变当前版本头，删除后当前 SQL 清单不再包含旧项；未到 TTL 的旧 Redis 项也不会进入新上下文。

RAG key 包括原查询、候选 Top-K、mode、过滤范围、当前用户、catalog、允许文档文件 stamp、BM25 stamp、RRF、索引 generation、embedding/collection/rerank 配置和排名常量。不同用户默认不共享召回项。没有可信用户或明确文件范围时跳过召回缓存；自定义 backend 必须提供稳定 `cache_identity`。Research 使用服务端用户 ContextVar，保留批准 manifest 和当前原生权限。语义相似问句不合并，不缓存最终答案。

个人库保留签名的服务端 request context；候选 key 还绑定库、文档范围、当前 active version/hash/vector generation。缓存仅提供候选 ID/分数，每次重新读取当前版本的权威 evidence 再融合和重排，撤销/移除活动版本后不会使用旧候选。会话附件仍沿用当前授权读取，不增加跨会话正文复用。

原地更新向量索引、模型或 collection 时，在所有副本同步更新 `RAG_CACHE_INDEX_VERSION`，按既有索引发布流程切换；不能仅凭 TTL 宣称即时同步。源文件变化也改变 key。异常不缓存，混合检索临时 BM25 降级不写缓存，空结果不做长期负缓存。

## 配置

开关默认 false，通过服务端环境显式启用；本次没有修改填充的 `.env` 或原有运行库。

| 变量 | 默认/说明 |
| --- | --- |
| `REDIS_CACHE_URL` | 必填，独立正文缓存连接，`redis://` 或 `rediss://` |
| `CACHE_SIGNING_KEY` | 必填，至少 32 字符；服务端保管，不放浏览器、`VITE_*` 或日志 |
| `RUNTIME_NAMESPACE` | 环境 namespace；开发默认 `aiqa-development`，各环境必须隔离 |
| `PERSISTENT_MEMORY_ENABLED` / `MEMORY_CACHE_ENABLED` | 多轮持久上下文：两端启用前者，并配置后者为 true |
| `RAG_CACHE_ENABLED` | 企业候选召回缓存 |
| `KNOWLEDGE_CACHE_ENABLED` | 高频 JSON 投影缓存 |
| `STATIC_CACHE_ENABLED` | 模板、字典、标签和常量 payload 缓存 |
| `STATIC_RESOURCES_DB_ENABLED` | 可选；true 从共享 Web DB 读取资源版本，否则沿用代码默认值 |
| `MEMORY_CACHE_TTL_SECONDS` | 300 |
| `RAG_CACHE_TTL_SECONDS` | 60 |
| `KNOWLEDGE_CACHE_TTL_SECONDS` | 300 |
| `STATIC_CACHE_TTL_SECONDS` | 86400；各内容 TTL 范围 1–86400 秒 |
| `RAG_CACHE_INDEX_VERSION` | 明确的索引发布版本，各副本一致 |
| `CACHE_TIMEOUT_MS` | 200，允许 20–2000；Redis I/O 限时，不自动长退避重试 |
| `CACHE_MAX_ENTRY_BYTES` | 524288，允许 1024–2097152；过大项跳过缓存，仍返回原结果 |

key 使用摘要，不暴露原问题、用户名或数据库 URL；payload 使用绑定完整 key 的 HMAC-SHA256，篡改或复制到其他用户/key 都按未命中处理。签名不提供加密：Redis 仍需内网、访问控制和传输/存储保护。生产建议正文缓存使用独立 Redis 服务和内存/淘汰策略；database 编号不能隔离实例级内存策略，不应挤占会话、Streams 或配额。当前客户端连接稳定的非分片端点，HA 范围见[多实例手册](redis-multi-instance-runbook.md)。

配置错误拒绝启用；运行时 Redis 不可达、超时、数据损坏或签名失效时读取原数据库/检索/代码资源。连接失败后约 5 秒内快速绕过缓存。这不改变会话/执行配额 Redis 故障时关闭准入的策略。Python 冷缓存有短 fill 锁及最多 60 ms 合并等待，等待到期可重复加载，不保证恰好一次后端调用。Web 使用批 MGET/缺失正文批读，未增加持有数据库事务等待 Redis 的锁。

## 资源表与发布

新增 SQLite `0018_application_resources.sql`、PostgreSQL `0002_sweet_talos.sql`：`name`、`kind`、单调 `version`、`content_hash`、`payload_json`、epoch 秒 `updated_at`。本地 Web 按既有迁移流程执行；共享 PG 显式执行 `pnpm run db:migrate:pg`。先迁移并统一 `DATABASE_URL` 或 Agent `WEB_SQLITE_PATH`，再从 `agent/` 执行：

```powershell
# 仅插入缺失默认资源，不覆盖已有发布。变量由部署环境注入。
python -m cache_resources seed

# 显式升级未自定义的旧版内置资源（必须指定 --all 或 --name；默认跳过已自定义或内容未变的资源，--force 可强制覆盖）。
python -m cache_resources sync-builtins --all
python -m cache_resources sync-builtins --name prompt.fast.grounded

# prompt 文件是 UTF-8 文本；dictionary/labels/constants 文件是 JSON。
python -m cache_resources put --name prompt.fast.grounded --kind prompt --file C:/deployment/grounded-prompt.txt
python -m cache_resources put --name retrieval.rules --kind dictionary --file C:/deployment/retrieval-rules.json
python -m cache_resources put --name retrieval.constants --kind constants --file C:/deployment/retrieval-constants.json
```

真实调用点包括 Fast/Thinking/legacy system instructions、scope stop words、混合检索语言权重和 mode 标签，种子共 9 项（`prompt.fast.direct` 与 `prompt.thinking.answer.direct` 为可选代码默认资源，不随 `seed` 写入数据库，可按需通过 `put` 发布）。`retrieval.rules` 使用 `scope_stop_words` 字符串数组；`retrieval.constants` 使用 `rrf_k`（默认 `30`，允许 `1–200`）、`cjk_bm25_weight`（默认 `0.7`）和 `default_bm25_weight`（默认 `1.0`，权重均限制为 `0.1–10.0`），且支持通过环境变量 `RETRIEVAL_RRF_K`、`RETRIEVAL_CJK_BM25_WEIGHT`、`RETRIEVAL_DEFAULT_BM25_WEIGHT` 覆盖并纳入 RAG 缓存键（Compose 默认不注入这些覆盖变量）；`retrieval.labels` 必须仍为 vector/bm25/hybrid 三种已实现 mode。其他业务资源可通过 `resource(name, default, kind)` 读取，不能绕过类型契约或作为业务事实证据。

发布原子提升版本并重算 hash，下次读新版本头，旧 key 自动失配。不要原地改 payload 而保留版本/hash；不匹配将拒绝。缺少可选资源行时保留代码默认值；启用数据库资源后，数据库不可用/类型或 hash 错误将拒绝使用，不静默返回旧 Redis 配置。发布是运维行为，需要业务表写权限保护和回答质量验收，浏览器问句不能改变模板。

代码小常量原本已在进程内，单纯绕经 Redis 不保证更快；主要收益是跨实例复用 DB payload、上下文正文和重复召回。内置默认 prompt 已包含语言对齐要求，运行期也会在数据库模板后追加逐轮语言指令。旧版内置项可用 `sync-builtins --all` 或指定 `--name` 升级。默认跳过内容未变及已自定义的资源；`--force` 允许覆盖自定义资源。任何在同步期间被另一个发布操作更新的资源都会跳过并单独计数。

## 验证范围

英文确定性测试覆盖签名/复制 key/TTL、损坏与故障回退、召回调用计数、scope/mode/Top-K/索引/源版本失配、SQL 资源版本、当前本地和原生撤权、上下文增量读、所有权、Snapshot 归档与 history revision 失效。Guard/ACL SQL 测试使用受控 native transport，不冒充真实 Confluence 验收。

真实 Redis 可选测试：设置 `AI_QA_TEST_REDIS_URL` 指向隔离实例，在 `agent/` 运行 `python -m pytest tests/integration/test_content_cache_redis.py -q`。仅删除自身 `cache-test-<uuid>` namespace，不执行 flush。默认测试/构建与基础设施可运行情况另行记录；没有重新进行真实模型、Milvus 吞吐或一万连接压测，不改写[既有容量未通过记录](redis-multi-instance-implementation-20261022.md)。

## 2026-10-23 本地验证记录

产物位于仓库外 `C:/Users/Hola/.codex/acceptance/redis-cache-20261023/`，没有连接真实员工来源、调用外部评审模型或替换原数据/索引。

| 检查 | 结果 |
| --- | --- |
| Agent 全量 `python -m pytest` | 673 passed、14 skipped；包含当前 Guard/ACL 与新缓存回归，实际 Redis/PG 用例默认 opt-in |
| 前端全量 `pnpm test` | 302 passed、1 skipped；随后新增 Redis 永不响应的超时用例，与该文件其余用例合计 5 passed |
| 缓存/资源发布专项 | 10 passed：过期/签名/故障/版本/RAG/个人库/真实 loopback 连接拒绝/资源 CLI；资源种子不覆盖已有版本 |
| 检索相关 Toolset | 77 passed、17 subtests passed |
| 私有文件、个人库相关 | 98 passed |
| `vue-tsc` 与缓存后端 strict TypeScript | 通过 |
| `pnpm build` | 通过，迁移与编译输出均使用上述仓库外隔离位置 |
| 真实 Redis 成功连接/跨连接命中 | 未运行：本机 Docker Desktop inference socket 初始化失败，隔离 Redis 未启动；未重置 Docker/WSL 或删除卷，已停止此次启动的失败 Desktop |

本轮可运行的实际 Redis 客户端拒绝连接测试证明会退回权威 loader，但不能替代真实 Redis 成功连接、Lua/TTL 与生产 HA 验证。确定性 Redis 测试使用注入的协议替身；真实 Redis 成功路径测试已保留为显式 opt-in。Web/Agent 指标仅含有限的 kind/outcome 计数，不含问题和正文；Web 管理员 `/api/metrics` 返回 `contentCache`，Agent 内部管理员 `/api/access/cache-metrics` 返回本进程计数，不作为跨副本汇总。
