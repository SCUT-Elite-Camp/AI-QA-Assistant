# Redis 多实例运行手册

更新：2026-10-22。功能通过显式开关启用；默认仍为本地 SQLite/Cookie 模式。
施工范围和验收缺口见[实施记录](redis-multi-instance-implementation-20261022.md)，容量假设见[规划](redis-multi-instance-plan.md)。生产基础设施、汇丰 IdP 接入和保留策略尚未确认。

## 部署组成

- Web BFF 多副本：共享 PostgreSQL、Redis 会话；HTTP 提交返回持久任务，浏览器用 SSE 订阅进度。
- Agent API 多副本：沿用检索、当前来源权限、版本/hash 和回答释放检查。
- `cluster_worker chat`：领取执行租约，调用内网 Web 执行入口，再走原有 Agent 问答链路。每个进程同时执行一个任务；浏览器断开不取消任务。模型和检索仍运行于 Agent API，尚未拆成独立推理服务。
- `cluster_worker research`：领取计划生成或已批准任务，执行现有 Research graph；业务状态与 LangGraph checkpoint 存入 PostgreSQL。
- `cluster_worker relay`：投递事务 outbox、补发遗失命令、处理排队超时及事件保留。允许多个 relay，短事务锁串行发布。
- PostgreSQL 是任务、会话撤销、事件序号、执行 fence 和硬配额的权威。Redis Streams 是传输，允许重复；Redis 配额计数丢失后从持久执行预留重建，不能增加实际额度。
- 同一共享文件系统保存目录、正文、附件、Topic 和 BM25。所有机器必须挂载相同内容；本次没有实现 S3 适配或每台机器独立索引同步。

```mermaid
flowchart LR
  Browser[Employee browser] --> LB[HTTPS load balancer]
  LB --> BFF[Web BFF replicas]
  BFF --> PG[(PostgreSQL)]
  BFF --> RS[(Redis sessions / quotas)]
  BFF --> RE[(Redis Streams)]
  Relay[Outbox relay] --> PG
  Relay --> RE
  RE --> Worker[Chat / Research workers]
  Worker --> PG
  Worker --> BFF
  BFF --> API[Agent API replicas]
  API --> Sources[Native permissions / retrieval / models]
```

## 必需配置

以下是变量契约，不是可直接用于生产的凭据。通过部署系统注入，勿提交填充的 `.env`。

| 变量 | 用途 |
| --- | --- |
| `MULTI_INSTANCE_ENABLED=true` | 所有 Web、Agent、Worker、relay 同时启用；禁止混跑旧 Research dispatcher |
| `DATABASE_URL` | 所有组件同一 PostgreSQL；每个环境独立数据库，不能仅靠 Redis namespace 隔离 SQL 数据 |
| `RUNTIME_NAMESPACE` | 环境级 Redis 前缀；生产必须显式设置 |
| `SESSION_STORE=redis` | Web 服务端会话；多实例模式自动选择 Redis |
| `REDIS_SESSION_URL`、`REDIS_QUOTA_URL`、`REDIS_EVENTS_URL` | 三类连接，可先用同一个隔离 Redis；生产按故障域/资源预算分开 |
| `SHARED_STORAGE_ROOT` | 仓库外绝对路径，所有实例的共享挂载根 |
| `AGENT_BASE_URL` | Web 到 Agent 内网负载均衡地址 |
| `WEB_INTERNAL_BASE_URL` | Chat Worker 到 Web 内网负载均衡地址 |
| `AGENT_API_KEY`、`AGENT_INTERNAL_TOKEN` | Web、Agent、Worker 一致的服务端凭据 |
| `ATTACHMENT_INTERNAL_SECRET` | 使用私有文件时服务间一致；加密密钥按现有私有文件手册配置 |
| `SESSION_SECRET` | 保留原有会话配置契约的服务端随机密钥 |
| `SSO_ENABLED=true`、`SSO_GATEWAY_SECRET` | 已认证企业网关建立会话，签名密钥至少 32 字符 |
| `SESSION_COOKIE_SECURE=true` | 生产 HTTPS；false 仅允许真实 socket 与 Host 都为 loopback 的本地 HTTP 测试 |
| `SOURCE_ACCESS_MODE=native` | 原生权限；配置既有 `CONFLUENCE_AUTH_ENV_FILE` 与明确 account/site bindings |
| `RESEARCH_DEVELOPMENT_MODE=false` | 生产必须 false；本地开发例外保持原有 loopback 限制 |
| `APP_INSTANCE_ID` | 建议每个实例唯一，便于定位消费者 |

`AI_QA_DATA_DIR`、`RESEARCH_DOCUMENTS_DIR`、`BM25_INDEX_PATH`、`TOPICS_DATA_DIR`、`ATTACHMENT_DATA_DIR` 默认分别派生为共享根下的 `data`、`data/documents`、`indexes/bm25.pkl`、`topics`、`private`。显式设置时也必须位于共享根内。旧 `.env` 中的本机路径需要部署人员迁移；程序不会自动复制或替换旧索引。Agent 权限查询在共享模式使用 PostgreSQL；本地模式仍使用 `WEB_SQLITE_PATH`。

当前客户端连接的是非分片 Redis 稳定服务端点，支持 `redis://`/`rediss://`。没有原生 Sentinel discovery 或 Redis Cluster 路由；事件多 key XREAD 不能直接指向分片 Cluster。生产高可用需基础设施提供稳定主节点/托管端点及 TLS、ACL、AOF、备份和 `noeviction`，并单独演练故障切换。测试 Compose 只有单 PostgreSQL、单 Redis，不能证明 HA。

## 安装、迁移和启动

1. 安装根 `requirements.txt` 与 `frontend/pnpm-lock.yaml` 锁定的前端依赖。现有模型、Milvus、解析器、原生权限配置按[访问与证据运行手册](../access-evidence/access-evidence-runbook.md)准备。
2. 创建空 PostgreSQL 数据库。先在 `frontend/` 执行 `pnpm run db:migrate:pg`，再在 `agent/` 执行 `python -m cluster_worker migrate`。迁移进程使用有 DDL 权限的部署身份；两步使用相同 `DATABASE_URL` 和多实例配置。后者显式创建 runtime、Research、私有文件及 PG checkpoint schema，不启动模型。
3. Web PG schema 源为 `schema.pg.ts`，生成脚本 `pnpm run db:mirror:pg` 从现有 SQLite schema 镜像字段；变更后运行 `pnpm run db:generate:pg` 审阅迁移。初始迁移第二步将时间字段转为 epoch 秒 BIGINT，保持附件到期与现有原始 SQL 的秒语义。
4. 既有 SQLite 数据只从停写后的备份快照导入。分别执行下方迁移命令，检查报告中的行数和未映射表；全文检索影子表不是业务数据。目标 schema 必须为空；不能拿这个工具对已有环境做合并。先迁移 Web，再迁移 Research/私有文件，所有服务保持停止。文件、索引和集合通过独立受控迁移核对 hash；工具不会复制它们或补全未知 lineage。
5. 启动至少两个 Agent API、Web BFF，以及独立 relay/Chat/Research Worker。多实例 Agent 不启动旧内嵌 Research dispatcher。Web 构建可用 `AI_QA_BUILD_DIR` 放在仓库外；运行依赖用部署配置注入。
6. 检查 `/api/runtime/ready`：PG runtime schema、三类 Redis 全部成功才返回 200。它只表示这些依赖可用；模型、检索及原生权限另用 Agent `/ready` 和真实验收验证。

```powershell
# agent/；DATABASE_URL 等通过当前部署环境注入。使用停止写入后的副本。
python -m migrate_shared_storage --source C:/migration/web-snapshot.db --namespace public --report C:/migration/web-import.json
python -m migrate_shared_storage --source C:/migration/research-snapshot.db --namespace research --report C:/migration/research-import.json
python -m migrate_shared_storage --source C:/migration/private-snapshot.db --namespace private_files --report C:/migration/private-import.json

# 各自在独立受监管进程运行，不是后台启动脚本。
python -m cluster_worker relay
python -m cluster_worker chat
python -m cluster_worker research
```

Research 导入保留已存状态；切换前需核实非终态任务的批准版本和当前来源。旧 legacy 任务仍按原规则不恢复。迁移不会将历史内容升级为可信模型证据。回滚前停写并保存新 PG 备份；只有尚未接收新写入时才能直接退回旧 SQLite 快照。接收过新写入后须另行数据回迁，不能仅关闭开关而丢弃新增记录。

## 配额、租约与保留

| 设置 | 初始值与含义 |
| --- | --- |
| `CHAT_MAX_CONCURRENT` / `RESEARCH_MAX_CONCURRENT` | 4 / 1，全局硬任务槽；不是一万人容量承诺 |
| `CHAT_USER_MAX_CONCURRENT` / `RESEARCH_USER_MAX_CONCURRENT` | 2 / 1 |
| `CHAT_QUEUE_LIMIT` / `RESEARCH_QUEUE_LIMIT` | 100 / 10；每用户每类最多 2 个排队 |
| `USER_SUBMISSIONS_PER_MINUTE` / `GLOBAL_SUBMISSIONS_PER_MINUTE` | 12 / 120，Redis 快速限流加 PG 滚动硬上限 |
| `MODEL_MAX_CONCURRENT` / `MODEL_REQUESTS_PER_MINUTE` / `MODEL_TOKENS_PER_MINUTE` | 8 / 60 / 250000，按实际模型调用逐次预留，包含 Research 子调用 |
| `MODEL_ADMISSION_WAIT_SECONDS` | 15，等待模型额度上限；等待后重新检查来源 |
| `CHAT_QUEUE_WAIT_SECONDS` / `RESEARCH_QUEUE_WAIT_SECONDS` | 30 / 300；排队超时持久化失败事件 |
| `SESSION_IDLE_SECONDS` / `SESSION_ABSOLUTE_SECONDS` | 1800 / 28800；SSE 心跳和 GET 不延长空闲时间 |
| `USER_MAX_SUBSCRIPTIONS` / `GLOBAL_MAX_SUBSCRIPTIONS` | 2 / 12000，Redis 订阅租约；45 秒过期、15 秒续租 |
| `EVENT_HOT_RETENTION_SECONDS` / `EVENT_JOURNAL_RETENTION_SECONDS` | 7200 / 604800，技术初始值，需企业批准保留策略 |
| `RUNTIME_DATABASE_POOL_MAX` | Python 每进程默认 5；Web 业务 20 + runtime 10，需汇总连接预算和 PgBouncer 方案 |

任务/模型硬额度保存在 `runtime_limits`，只有显式 `cluster_worker migrate` 才读取上述同名环境覆盖值。运行副本的配置差异不能扩大 PG 硬上限；调整需部署评审并重跑迁移、核实表值。多实例数量不自动增加额度。模型输入预留按请求字节数保守估算，输出使用请求上限；已知 usage 结算，未知 usage 继续保守计费。

任务执行租约 45 秒、10 秒心跳，重领 fence 单调增长；旧 Worker 的消息/Research/checkpoint 写入被拒绝。最多 3 次领取，取消立即失去写权限。供应商已经接收的模型请求未必能物理取消：`reserved`/`uncertain` 预留**不会**因超时自动释放模型槽。运维必须结合 `provider_request_id`、供应商完成/未接收证据和用量对账后处理预留；本次没有提供无证据批量清空工具。不得为恢复吞吐直接删除未知预留。

## 浏览器与 SSO 协议

共享会话 Cookie 为 `qa_session_v2`，随机 token 只在 HttpOnly Cookie 中；Redis/PG 存 SHA-256 标识。每次业务事件批次/心跳重新核实会话撤销、当前启用身份及归属/成员；Research 额外执行原生来源门禁。退出先写 PG 撤销再删 Redis；旧 Redis 数据恢复也不能复活登录。

网关必须先验证企业身份，再调用 `POST /api/auth/sso/login`。签名对象是 schema 验证后的 JSON（`userId`、`username` 及实际存在的可选 `name`、`email`、`departments`，未知字段会被移除），递归按键名排序、紧凑 JSON、UTF-8；仅使用这些字符串/数组字段。签名为 `HMAC-SHA256(secret, timestamp + "\n" + nonce + "\n" + canonicalJSON)` 的小写 hex。Header：`X-SSO-Timestamp`（epoch 秒，容差 60 秒）、`X-SSO-Nonce`（20–100 字符字母数字/_/-）、`X-SSO-Signature`；nonce 180 秒内不可重放。浏览器不持有签名密钥。此接口是网关契约，**尚未接入汇丰真实 IdP**。部门 ID 必须在本地已配置；传空数组清除旧关联。

| 路由 | 共享模式行为 |
| --- | --- |
| `POST /api/chats/:id` 或 `/api/chats/:id/runs` | CSRF + 当前 editor；202 `{run_id,events_url,actor_scope,response_language}`，`Idempotency-Key` 默认 user message ID；同 key 不同内容 409 |
| `GET /api/chats/:id/runs/active` | 当前 viewer 且运行归属当前调用者；返回运行 ID 和由原始请求推导的 `response_language`（`zh` 或 `en`），用于刷新后恢复时的临时提示 |
| `GET /api/chats/:id/runs/active` | 当前会话恢复活动任务，不重新提交问题 |
| `GET /api/chat-runs/:run_id` | 授权后状态和游标快照；也支持 Research run ID |
| `GET /api/chat-runs/:run_id/events` | SSE，`Last-Event-ID` 或 `after`；业务序号与 Redis Stream ID 分离 |
| `GET /api/chat-runs/:run_id/result` | 重新检查当前所有权与已持久化答案的来源；证据不足时返回 `{status:"no_relevant_context",message:null}` |
| `POST /api/chat-runs/:run_id/cancel` | 显式 CSRF 取消；关闭标签页仅停止订阅 |
| `POST /api/chats/temp-ask` | 选中文本隔离问答同样返回 202，重试保留同一任务/会话 |
| `GET /api/research/jobs/:research_id/events/stream` | Research 安全进度；原 JSON `/events?after_event_id=N` 和 `/progress` 保持兼容 |
| `GET /api/runtime/config` | 只公开多实例功能是否启用 |
| `POST /api/internal/runtime/chat-execute` | 内网 + 常量时间内部令牌检查 + 当前 fence/token；不可用浏览器身份触发 |

事件只包含状态/阶段/尝试次数/固定错误码；不含问题、标题、正文、模型草稿或密钥。应用游标 `v1:chat_run|research_job:<run_id>:1:<seq>` 绑定资源。错误资源/超前游标 400，过期游标 409，trim/gap 用 `snapshot.required`；客户端重新获取授权快照后恢复。客户端仅在成功应用后存游标，重复事件忽略，重连有抖动退避；不会因网络重连再提交模型任务。共享模式当前按阶段展示进度，最终答案持久化并通过来源检查后才返回；不提供逐 token 可回放草稿。

## 故障处理与验证

- Redis 故障：会话/准入关闭，不降级匿名或本地计数；重连恢复依赖。PG journal 保留已提交事件，relay 可重放 outbox；任务命令可从 PG 重建。
- Worker 故障：过期执行租约重新领取，检查 stale fence；供应商用量不确定时保留预留。Chat 结果持久化的幂等性不代表外部模型恰好调用一次。
- Web 故障：LB 换实例，客户端携最后已应用游标继续；订阅旧租约最多占用 45 秒，重连风暴需要额外容量与专项测试。
- PostgreSQL 故障：不释放未经确认的状态/配额；恢复后按 journal、outbox 和预留核对。
- 私有文件共享元数据/FTS 已适配 PG，领取事务避免副本双领；解析中途进程崩溃的运行中 job 尚无同级 fence/自动回收。启用私有上传前另验收并制定受控恢复流程。
- BM25 不允许多个发布者同时改写共享文件；先使用单发布者和受控索引版本切换，Milvus embedding/collection 维度及企业/私有隔离保持原要求。

本地隔离设施：仓库根 `docker compose -p aiqa-scaling-20261022 -f docker-compose.scaling.yml up -d`，仅 loopback 25432/26379，独立卷。该文件含明确的本地测试凭据，禁止用于生产。不要删除原 Compose 卷或指向真实数据库运行负载脚本。

`AI_QA_TEST_DATABASE_URL` 必须指向名称以 `aiqa_scaling` 开头的可丢弃库，`AI_QA_TEST_REDIS_URL` 默认隔离端口 26379。先迁移，后运行：

```powershell
# agent/
python -m pytest tests/integration/test_shared_runtime.py -q
python -m eval.scaling_infrastructure_acceptance --build C:/acceptance/web-build --output C:/acceptance/protocol
python -m eval.scaling_connection_load --build C:/acceptance/web-build --output C:/acceptance/connections --connections 10000
# frontend/
pnpm exec vitest run tests/runtimeStream.test.ts tests/integration/sharedSession.test.ts
```

负载工具临时修改隔离库的提交上限并在 finally 恢复，不能并发运行其他配额测试。它创建合成会话、关闭两实例并清理自身数据；协议工具使用合成 Agent，保留隔离运行证据。当前负载工具分别报告完整投递与 P95 延迟 SLO（默认 1000 ms），只有两者都满足才通过。历史报告的字段语义见实施记录。均不证明真实模型、原生授权、跨机器 HA 或一万员工问答吞吐。生产前需要按规划逐项完成真实来源授权、正常/高峰任务、N-1、重连风暴、长时稳态、数据库/Redis HA 和恢复演练，分别记录质量、重复稳定性和基础设施结果。
