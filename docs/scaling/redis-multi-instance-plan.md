# Redis、多实例与可续传任务规划

日期：2026-10-22。本文保留施工前设计假设；后续已实现可选共享运行模式并执行隔离测试，详见[实施记录](redis-multi-instance-implementation-20261022.md)与[运行手册](redis-multi-instance-runbook.md)。一万连接测试尚未通过，未获生产验收。

用户目标：面向汇丰内部员工的多机、多实例问答服务；引入 Redis 共享会话、分布式限流和并发配额，通过 Redis Streams 分发问答与 Research 任务及进度事件，支持跨实例订阅、游标和断线续传。用户确认基础设施尚未确定，按建议方案规划，人数按一万估计。

容量按**一万名员工同时在线**处理，比仅有一万个注册账号更保守。生成任务的提交频率、耗时、Research 比例和硬件规格均为下文明确标注的规划假设，不是用户提供的事实或已测试能力。以下“当前实现”表描述施工前基线，实施后的契约以运行手册和代码为准；历史验收成绩不改写。

## 1. 当前实现与改造依据

| 当前实现 | 多实例影响 | 依据 |
| --- | --- | --- |
| H3 Cookie 会话，统一由 `useUserSession` 使用 | 共享 Cookie 密钥并不等于可集中撤销的 Redis 会话；需要实际接入服务端会话存储 | [session.ts](../../frontend/server/utils/session.ts) |
| SSO 登录为预留骨架，根据请求体建立用户，尚无完整可信 IdP 校验 | 生产前必须完成可信认证；不能仅设置 `SSO_ENABLED` 就对员工开放 | [SSO 入口](../../frontend/server/routes/api/auth/sso/login.post.ts) |
| Web 使用 libSQL/SQLite schema，Agent 直接读取 Web SQLite 权限表 | 只把 Web 指向远端数据库不能让 Agent 自动共享权限；不能每机复制 SQLite | [Web DB](../../frontend/server/utils/drizzle.ts)、[权限服务](../../agent/agent/service/permission_service.py) |
| 问答在 POST SSE 请求中执行，响应断开触发 AbortController | 原 HTTP 连接终止后，换实例订阅无法恢复已中止执行 | [Chat 路由](../../frontend/server/routes/api/chats/[id].post.ts) |
| 单进程 Map 串行化聊天写入，数据库已有消息序号和请求唯一约束 | 保留唯一约束；跨进程顺序和历史 revision 需要数据库事务/CAS | [消息生命周期](../../frontend/server/utils/messageLifecycle.ts)、[schema](../../frontend/server/database/schema.ts) |
| 每个 Agent 启动一个 SQLite Research dispatcher，使用 SQLite LangGraph checkpoint | 当前运行手册要求每个 Research 数据库一个 dispatcher；不能直接增加调度副本 | [应用装配](../../agent/app.py)、[调度器](../../agent/deep_research/dispatcher.py)、[运行时](../../agent/deep_research/execution.py) |
| Research 已有持久化、幂等事件与整数 `after_event_id`，前端约五秒轮询 | 复用业务事件与旧接口，新增 SSE 和稳定游标；无需另造互相矛盾的进度状态 | [事件仓库](../../agent/deep_research/repository.py)、[轮询](../../frontend/src/composables/useResearchPolling.ts) |
| 私有文件元数据使用本地 SQLite，正文/附件/Topic/BM25 存在本地路径 | 除聊天和 Research 外，私有文件元数据及文件访问也需要共享方案 | [私有存储](../../data-persistence/data_persistence/private_files.py)、[根说明](../../README.md) |
| Compose 有 `redis:7-alpine`，业务未接 Redis | 当前单容器不是生产高可用或多实例能力证明 | [Compose](../../docker-compose.yml) |

文档中的旧注释若与根 AGENTS 和当前访问契约冲突，以当前契约为准，不沿用匿名回退、管理员绕过或旧 Fact 语义。

## 2. 必须保留的边界

- 浏览器只访问同源 BFF；用户由会话确定，写操作保留 CSRF。Agent Bearer、内部 token、源站凭据、Redis 凭据均不下发浏览器。
- Redis 会话证明登录状态，不保存可替代当前权限检查的正向来源授权。当前启用状态、所有权、Topic 成员及所需原生权限依然由权威数据决定。
- 模型调用、新回答/报告释放、Memory 复用和 Reader 保持当前来源权限与版本/hash 校验；Worker 收到队列消息后重新构造请求级 AccessGuard，不能复用提交时的授权对象。ContextVar 继续跨线程传播。
- 普通已保存聊天/Topic 的快照浏览保持 2026-10-15 政策，仅检查当前本地身份/归属/成员，不新增来源回查。新生成任务的事件回放和结果释放属于新的执行接口，不能伪装成普通历史浏览来绕过校验。
- Research 保持企业 Confluence 来源、人工批准的准确计划版本/manifest，以及审阅 revision/hash 和最终放行；不开放 Personal Library/附件 Research，不解禁 Wiki。
- 生产 `RESEARCH_DEVELOPMENT_MODE=false`；现有 loopback 开发例外只适用于明确配置的本地开发。
- 不连接未经授权的汇丰真实系统；不假定已存在企业 IdP、Redis、数据库或生产网络授权。

## 3. 容量假设与目标

### 3.1 负载模型

使用 Little 定律估算执行并发：`并发 ≈ 每秒提交量 × 平均占用秒数`。

假设普通 Chat 平均执行 30 秒；Research 占提交的 0.2%，以当前 900 秒执行预算作为保守占用上界估算。实际平均值、计划耗时和工具/模型调用次数必须另测。这里的 900 秒不是新增默认值，也不覆盖当前规划阶段的全部耗时。Research 规划与后台工作需要额外计算执行容量，所有模型调用仍纳入统一配额。

| 场景 | 假设 | 总提交量 | Chat 执行并发估计 | Research 执行并发估计 |
| --- | --- | --- | --- | --- |
| 正常 | 一万人平均每 15 分钟提交一次 | 11.1 次/秒 | 约 333 | 约 20 |
| 集中高峰 | 一万人平均每 5 分钟提交一次 | 33.3 次/秒 | 约 998 | 约 60 |
| 突发 | 一万人在 60 秒内各提交一次 | 166.7 次/秒 | 若持续需约 4,990 | 若持续需约 300 |

突发场景采用有界排队与明确拒绝，不承诺一万人同时立即获得模型执行槽。另测 Research 占比 1%：正常负载需要约 100 个 Research 执行槽，高峰约 300 个，超过首期建议容量时必须排队/拒绝，不能放开配额。

首期正常池建议 Chat 400、Research 30；完成容量验证后高峰目标可配置到 Chat 1,200、Research 80。实际启用值取**已验证 Worker 容量、供应商批准额度、检索/权限服务能力和预算允许值的最小值**。这些数字不是立即可用的配置默认值。

若每次 Chat 假设输入 4,000 token、输出 1,000 token，正常流量约需每分钟 264 万输入/66 万输出 token，高峰约 800 万输入/200 万输出 token；Research、多次 Agent 循环、重试和后台摘要另计。必须先取得实际模型吞吐和预算，Redis 扩容不会增加模型供应商额度。

### 3.2 工程验收目标

- 10,000 个在线会话；压力测试覆盖 10,000 条并存 SSE 订阅，额外测试同用户多标签页及超额连接拒绝。
- 正常/高峰提交 API 的服务端接收延迟 P95 < 500 ms，包含会话、当前身份与数据库提交，不包含模型排队及生成；原生来源检查耗时单列，不能剔除后冒充完整端到端指标。
- 事件从业务事务提交到正常连接应用完成 P95 < 1 秒；普通状态合并可有显式 5 秒上限，终态不合并。限流、积压与故障期间另外报告。
- 网络恢复且服务可用后，普通重连 P95 < 5 秒恢复订阅；一万连接重连风暴单测恢复曲线，不套用单连接目标。
- 跨 BFF 实例续传不重新创建任务、不重新调用模型、不重复保存结果；只承诺保留窗口内事件可恢复，以及窗口外快照恢复。
- 业务已提交状态和最终结果从数据库恢复；不宣称 Redis 零丢失、不宣称外部模型 exactly-once、不宣称 Worker 能从任意 token 无损接续。

## 4. 目标架构

```mermaid
flowchart TD
  Browser[Employee browser] --> LB[Internal load balancer]
  LB --> BFF[Web BFF replicas / SSE gateways]
  BFF --> Identity[Verified enterprise IdP integration]
  BFF --> AuthRedis[Redis HA: sessions and admission]
  BFF --> API[Agent control API replicas]
  API --> DB[(Shared PostgreSQL)]
  BFF --> DB
  DB --> Relay[Transactional outbox relays]
  Relay --> Streams[Redis HA: task and event Streams]
  Streams --> Chat[Chat worker pool]
  Streams --> Research[Research worker pool]
  Chat --> DB
  Research --> DB
  Chat --> Quota[Shared quota / model admission]
  Research --> Quota
  Quota --> AuthRedis
  Chat --> Sources[Current source access / retrieval / models]
  Research --> Sources
  Sources --> Files[Shared documents and private object storage]
  Sources --> Milvus[Milvus and versioned BM25 projections]
  Streams --> BFF
```

| 数据 | 权威位置 | Redis 的作用 |
| --- | --- | --- |
| 登录会话 | Redis 会话记录；PostgreSQL 保存账号状态与撤销凭据 | 跨实例读取/续期/删除会话 |
| 用户/部门/ACL/绑定 | PostgreSQL 与当前源站 | 不缓存正向授权 |
| 聊天、Memory、Research、审批、预算和检查点 | PostgreSQL | 不作为唯一业务存储 |
| 任务领取与并发 | PostgreSQL 持久化执行租约/fence；Redis 快速准入 | 排队、快速原子限流和配额协调 |
| 进度与终态事件 | PostgreSQL 事件 journal + outbox | Streams 分发与近期回放 |
| 文档、解析快照、附件、报告文件 | 共享受控对象存储；元数据在 PostgreSQL | 不存整份原文或附件 |
| BM25/embedding/reranker | 版本化索引投影、共享服务或各机验证过的同版本只读副本 | 不代替索引版本一致性 |

生产先采用 PostgreSQL HA 和两套 Redis HA 服务：会话/配额与任务/事件分开，避免事件积压挤掉登录和配额记录。Redis 首期使用企业托管高可用，或跨三个故障域的一主两副本加 Sentinel；不因为一万人直接上分片 Cluster。两类 HA 服务可以共用受控 Sentinel 进程，但不能共用单个失效主机。

## 5. 共享会话设计

1. 可信 IdP 回调/网关完成认证后，由 BFF 建立 Redis 会话。当前 SSO 骨架补齐 OIDC/SAML 校验，或验证来自受控认证网关的签名、受众、时效和防重放；请求体 `userId`、部门、浏览器头本身不能建立身份。具体协议留待企业接入条件确定。
2. 浏览器 Cookie 只携带高熵不可猜的 opaque session ID。Redis key 使用其摘要，record 包含稳定用户 ID、创建时间、空闲/绝对到期时间、认证版本和最小显示信息；不携带来源许可、源站 token 或模型密钥。生产 Cookie 使用 Secure、HttpOnly、SameSite，保留 CSRF；固定登录后轮换 ID。
3. 保留 `useUserSession` 作为统一适配入口，在实现期审查 H3 当前接口并替换后端，不假定 H3 `useSession` 天然支持 Redis。登录、退出、SSO、管理后台与全部业务路由统一走新适配器。
4. PostgreSQL 保存 `auth_sessions(session_hash, user_id, auth_epoch, expires_at, revoked_at)` 与用户 `auth_epoch`。Redis 状态与当前数据库状态相交；角色、启用状态和成员关系仍读权威表。退出先持久化撤销再删除 Redis，避免 failover 恢复旧 key 让已退出会话复活。
5. 续期用 CAS/脚本核对会话 generation，不能越过绝对到期时间；迟到续期不能重建已删除会话。SSE 心跳、自动重连和后台轮询不更新用户活动时间，避免无人操作的标签页永久延长空闲会话。空闲 30 分钟/绝对 8 小时仅为待确认初值，最终服从实际企业登录策略。
6. 跨实例退出、账号禁用及成员变化即时影响下一次受保护读取/释放；SSE 每次业务 batch 及心跳时重新检查会话与所需当前权限。客户端已收到的字节无法撤回，不将检查间隔写成已交付内容的撤回保证。
7. Redis 不可用或当前身份不能确认时，受保护操作返回 503；会话失效返回 401；不回退到进程内会话、旧 Cookie 身份、匿名或 dev-user。开发后端只允许显式 loopback 配置，不作为故障回退。
8. 切换时要求旧 Cookie 重新登录，不允许一部分副本接受旧 Cookie、一部分接受 Redis 会话。退出关闭订阅；已接受任务不会仅因浏览器关闭而取消，仍按当前账号启用、来源权限、预算和显式取消执行检查。

## 6. 限流、并发、预算分开管理

### 6.1 三种约束

| 约束 | 初始设计 | 执行位置 |
| --- | --- | --- |
| 提交频率 | 用户、业务类别、模型供应商/部署全局 token bucket；返回 429 和 Retry-After | BFF/控制 API，共享 Redis 原子脚本 |
| 执行并发 | 用户 Chat 2、Research 1；同一 chat 同时仅 1 个生成 run；全局按已验证池配置 | Worker 开始执行时领取；数据库租约和 fence 保证提交权 |
| 模型并发/RPM/TPM/成本 | 每次模型调用独立预留，覆盖规划、探索、审阅、修订、Memory/Topic 摘要及重试 | 模型客户端共享准入；用量/预算持久化结算 |

用户限额为规划初值，不能由浏览器的角色/部门头提高。HTTP 心跳、重复事件读取和任务重连不消耗新的生成配额；订阅连接有独立上限，初始每用户 2、部署 12,000，目标稳定在线 10,000。

### 6.2 原子性与故障

- 多维配额必须全成功才准入，不能先占用户槽再因全局失败而漏释放。首期使用专用 Redis 主节点上的原子 Lua；key 如 `qa:prod:quota:{admission}:...`。若以后迁到 Cluster，同次脚本涉及的 key 保持同 hash slot；不跨槽假称原子。
- 执行额度按 `run_id + attempt_id` 发放唯一 lease token，心跳续租；释放必须匹配 token，重试/重复结束不能释放别人的槽。连接断开不释放任务执行槽；只有任务/模型尝试结束或安全恢复流程才释放。
- 配额不能只靠 `INCR/DECR` 和一个 TTL。持久化 `execution_leases`、模型用量 reservation、owner fence 和有效期；数据库按固定锁顺序检查硬并发上限。Redis 是快速准入层，不是故障后可重置的硬预算账本。
- Redis failover/恢复期间暂停新执行准入，重建当前持久化 reservation 后才能开放。频率桶按持久化近期准入记录恢复，或以保守空桶/供应商计费窗口冷却后重启，不能恢复成满桶制造 RPM/TPM 突发。数据库硬上限与 stale fence 拒绝保护恢复过程，不因计数归零超发。
- Worker 续租失败后停止新模型/工具调用和结果发布；外部已发出调用可能继续，保留不确定用量与 provider timeout 安全窗口，不立即退款再发。任务 fence 防止旧 Worker 写结果，不能停止已经到达模型供应商的计算。
- 硬金额/token 上限、审批预算和已预留用量用数据库事务保证，不在 Redis 过期时重置；既有 Research 预算语义保留。

### 6.3 公平排队与过载

Chat 与 Research 使用独立任务队列和 Worker 池，模型共享池设可配置预留份额，避免 Research 多 Agent 占满普通问答。任务等待不占执行槽；Worker 不能先领取大量任务再在本机等待配额。

Chat 队列上限按 `执行槽 × 可接受等待时间 / 实测平均耗时` 动态限制，初始目标排队不超过 30 秒，峰值约 1,200 个等待项。Research 等待目标不超过 5 分钟，队列上限取该公式与 20 的较小值。超过容量返回 429，依赖故障返回 503；已受理的任务返回明确 queued 状态，队列超时持久化失败原因。

禁止无界排队；为每用户设置等待项上限，避免一个用户占据全局队列。匿名/IP 级入口保护只能补充，不能用共享办公出口 IP 替代用户配额。

## 7. Streams：任务队列与订阅事件分离

| Stream | 用途 | 消费方式 |
| --- | --- | --- |
| `qa:<env>:cmd:chat` | 问答执行命令 | Chat Worker 使用 `XREADGROUP` 竞争消费 |
| `qa:<env>:cmd:research` | 规划、批准后执行、恢复的 Research 命令 | Research Worker 使用独立消费者组 |
| `qa:<env>:ev:{run_id}` | 单个执行资源的安全进度事件 | 各 BFF 使用 `XREAD` 独立订阅，支持多个客户端看到相同进度 |
| `qa:<env>:cmd:dead` | 超过有界重试次数的命令引用 | 运维诊断与受控重放；数据库同时记录状态 |

同一消费者组会把消息分给组内不同消费者，适合任务领取；不能让所有浏览器共用这个组，否则一个浏览器会拿走另一个应见的事件。[Redis XREADGROUP](https://redis.io/docs/latest/commands/xreadgroup/) 说明了两种消费方式的区别。

命令仅包含 `schema_version`、业务资源 ID、`command_id`、预期版本、调度代数和 trace ID；正文、可信身份、范围和计划从数据库读取。消息来自内部受控发布者也不能携带永久授权许可。普通浏览器不能指定 key、consumer group、内部地址或其他用户 ID。

### 7.1 业务事务与 outbox

任务状态转换、相应事件 journal 和 outbox 在**同一数据库事务**提交。现有一些 `append_event` 独立调用需要重构到显式事务，不能在状态提交之后单独写 Redis 并称为可靠投递。

Relay 从 outbox 投递 Redis，成功后标记已发布；崩溃可能导致重复投递，消费方依 `command_id/event_id` 幂等。即使 Redis 已确认消息随后在故障切换中丢失，数据库 reconciler 仍根据未完成任务/事件 high-water 与执行租约发现并重新投递；不能只检查 `published_at`。

同一 run 的事件在数据库锁住资源计数器后分配递增 `seq`，状态和计数器一起提交。Relay 按 run 保序，使用资源级锁/分区；仅用 `SKIP LOCKED` 抢 outbox 行不保证同一 run 的发布顺序。不同 run 不要求全局排序。

### 7.2 Worker、ACK 与恢复

1. Worker 小批量领取命令，检查是否已完成、取消、版本过期或重复；确认当前身份、审批版本和来源边界。
2. 在数据库 CAS 领取带单调递增 fence 的执行权，再取得 Redis 快速准入和持久化硬并发/模型 reservation；有一项失败则补偿释放，并以有界延迟重新调度，不能忙等。
3. 执行心跳维护 lease，所有写入/检查点/最终提交校验 fence。`XAUTOCLAIM` 仅接管超时待确认消息，仍需核对数据库 lease；不能仅凭 Stream idle 时间判断 Worker 已死。[Redis XAUTOCLAIM](https://redis.io/docs/latest/commands/xautoclaim/)
4. 长任务维护 PEL 可见的处理活性，或使用足够的 reclaim 阈值加数据库活性判断；reclaimer 不反复抢走仍运行的任务。轮询旧 PEL 和读取新消息都是必需路径。
5. 完成或确定失败状态、最终结果及 outbox 已在事务中持久化后 `XACK`。可重试失败先持久化带 `not_before` 的新调度记录再确认旧命令；不支持的版本/毒消息有界重试后写 DB + dead stream，不永久卡 PEL。
6. `XACK` 不等于删除 Stream 项；命令清理受数据库终态和 PEL 检查约束，不对活跃命令盲目 `MAXLEN`/TTL。Redis Stream 丢失后以数据库命令记录重建，不以 PEL 作为唯一恢复目录。
7. Research 使用 PostgreSQL 支持的 LangGraph checkpointer，与业务 repository 通过幂等 stage/fence 协调恢复；两者不假定天然共享一个原子事务。保留现有安全 stage、预算、计划与审阅绑定限制，不能从不安全检查点强制续跑。

外部模型调用不承诺 exactly-once：记录 provider request ID 与不确定状态；供应商无幂等能力时，崩溃可能浪费一次调用。Chat 的在途流若无法恢复，标记 attempt interrupted；自动重试必须显式记录新 attempt、重置预览、消耗预算，不能伪装成从旧 token 续写。最终结果以数据库唯一约束确保只提交一次。

## 8. 事件协议、游标与断线续传

### 8.1 统一 envelope

```json
{
  "schema_version": 1,
  "event_id": "event-unique-id",
  "resource_type": "chat_run",
  "resource_id": "run-123",
  "stream_epoch": 1,
  "seq": 42,
  "attempt_id": "attempt-2",
  "type": "run.stage_changed",
  "occurred_at": "2026-10-22T08:00:00Z",
  "payload": { "stage": "retrieving", "status": "running" }
}
```

Research 使用 `resource_type=research_job`。`event_id` 为幂等身份，`seq` 为该资源 journal 内的顺序，不用时间戳排序。旧 Research `event_id` 整数与 `after_event_id` 保持原含义，新增映射与新 envelope，不重编号历史记录。

首期事件白名单包含 queued、started、stage_changed、waiting_for_capacity、retry_scheduled、completed、failed、cancelled、result_available。只发送阶段码、状态、有限计数及安全错误码；**不得直接广播现有 Research payload、conversation 文本、工具参数、来源标题/片段、草稿、未审阅报告或凭据**。结果事件只含受保护结果引用，正文通过既有/新增受保护读取接口获取。

首期保证**执行进度与最终受保护结果的续传**。当前 Chat token/思考预览继续视作可撤回临时展示，不直接纳入可靠持久事件。实现时通过 UI 适配器和有界临时通道保留原预览体验，每次预览释放继续执行当前证据校验；临时通道没有订阅者时可丢弃预览，不能因此中止 Worker。断线后清除临时预览，再恢复进度/获取最终结果；逐 token 精确回放属于后续单独范围，需带 draft epoch/reset 与对应证据门禁，不能把旧草稿当最终答案。

### 8.2 游标

对外使用 `v1:<resource_type>:<resource_id>:<stream_epoch>:<seq>`；Redis 的 `milliseconds-sequence` ID 是内部读取位置，与业务事件序号分开。Redis 重建、重投或 key 过期后不使客户端永久游标失效。

SSE 帧示例：

```text
id: v1:chat_run:run-123:1:42
event: run.stage_changed
data: {"schema_version":1,"resource_id":"run-123","seq":42,"payload":{"stage":"retrieving","status":"running"}}

```

支持 `Last-Event-ID`，首次/页面重载支持 `after`。两者同时提供且不同则返回 400，避免隐式优先级。拒绝语法错误、错误资源/epoch、超过当前 high-water 的游标；游标不是授权凭据，也不能用来选择任意 Redis key。SSE `id`/`Last-Event-ID` 机制遵循 [WHATWG SSE](https://html.spec.whatwg.org/multipage/server-sent-events.html#the-last-event-id-header)。

### 8.3 连接流程与缺口恢复

1. 订阅端按当前 session + 本地资源归属/成员检查授权；Research 保留当前 job/manifest 原生权限门禁。跨 owner 统一返回 404；无效会话 401，依赖不可用 503。
2. 首次进入通过事务一致的 snapshot 获取进度和 `last_seq=H`；同一快照内状态与 high-water 必须对应，不能先读状态再读一个更晚的游标。
3. 订阅从 `after` 独占向后读取。Redis 有近期位置映射时读取对应 Stream；无映射或被裁剪时从数据库 journal 补齐。读取当前 Redis 尾位置与数据库 high-water 后先补齐数据库，再从已捕获 Redis 位置 tail；不在补齐结束后使用 `$`，避免丢掉两步之间的新事件。
4. BFF 按 journal `seq` 检查重复与缺口，必要时从数据库补齐；Relay 重复、Redis 丢条或重新建 Stream 不得让 UI 跳过事件。定期有界 reconciliation 检查数据库 high-water，不能永久依赖一次 Redis 唤醒。
5. 客户端按资源+epoch+seq 幂等应用事件，只有应用成功后保存 cursor。推荐使用可控的 fetch SSE reader 统一管理重连状态与 HTTP 错误，不能假设浏览器 EventSource 的已接收 ID 等于 UI 已成功应用。cursor 仅保存到按当前用户/资源隔离的 sessionStorage，退出清除，不保存来源正文或内部 Redis ID。
6. 数据库 journal 也超过保留期时，连接前返回 409 `event_cursor_expired` 和受保护 snapshot URL；已连上后发现缺口则发不带业务游标的 `snapshot.required` 控制帧并关闭。客户端替换为新 snapshot，按其 H 重连，不能静默跳到最新事件。
7. 每 15 秒发一次 SSE 注释心跳，不写入 journal/Redis。每个业务 batch 及心跳检查当前会话/资源权限；Research 按当前 job 边界重新检查必要来源权限，来源错误不继续吐旧事件。不得用一条订阅建立时的许可维持永久授权。
8. 客户端与负载均衡断开只解绑订阅，不取消任务。取消是独立带 CSRF、幂等的 POST。取消与完成用 DB CAS 决胜；取消成功后旧 fence 不得再提交结果。已发出的模型请求保留不确定费用记录。
9. 终态事件按序应用后关闭连接；订阅已结束任务只回放剩余事件并关闭。慢客户端使用有界发送缓冲，超过阈值断开并由游标续传，不反压阻塞 Worker、不无限堆内存。

一万个在线用户不必各占一个 Redis 阻塞连接。BFF 可按本实例活跃 run 合并上游读取、向本地多个订阅扇出，但用户校验必须独立执行；跨实例仍各自独立读。阻塞 `XREAD` 使用独立、有上限的连接池，普通 Redis 命令不共用被阻塞连接。首期不使用跨槽多 key `XREAD`；若以后分片，按 slot 分组或使用每 key 读取。

## 9. 提议接口与数据迁移

以下均为待实现契约，不是当前可调用 API。

| BFF 接口 | 语义 |
| --- | --- |
| `POST /api/chats/:chatId/runs` | CSRF + 当前 editor/owner；持久化当前用户消息与 run，返回 202 + run ID/snapshot/events URL；同一 Idempotency-Key 重试返回同一 run |
| `GET /api/chat-runs/:runId` | 当前授权的 snapshot、状态、high-water、最终结果引用 |
| `GET /api/chat-runs/:runId/events` | 同源 SSE，支持 `after` / `Last-Event-ID` |
| `POST /api/chat-runs/:runId/cancel` | CSRF + 当前可写权限，幂等取消 |
| `GET /api/research/jobs/:researchId/events/stream` | 新增 SSE；更新 BFF 严格路由白名单 |
| 现有 Research `/events`、`/snapshot` | 保留整数游标及轮询，用于兼容/运维；故障回退仍必须当前授权，不绕开 Redis 会话 |

内部 Agent 路由承载相应控制操作；可信身份由 BFF 构造，浏览器的 Authorization/身份上下文仍不透传。最终结果读取和临时预览采用现有证据检查的适配层，不能把原始 Agent 事件直接转发给浏览器。

幂等键作用域为 `(actor, operation, resource, key)`，同时保存请求摘要；同键不同正文返回 409。重试/重连先找到已有任务，不占新的生成槽；不同用户猜到相同 key 不串任务。提交一次仅产生一份规范用户消息；同一 chat 的下一轮与 history revision 在数据库事务中处理，已有未完成 run 时返回明确冲突或已有 run。

新增/迁移实体包括 `auth_sessions`、`chat_runs`、`execution_leases`、`model_reservations`、`task_commands`、`event_journal`、`outbox` 与对应唯一约束/fence/计数器。Research 现有业务实体和整数事件 ID 保留。选择统一 PostgreSQL 作为 Web/Agent/私有文件元数据的共享后端，并增加受控 PostgreSQL checkpointer。

这不是修改一个数据库 URL：Drizzle SQLite schema/迁移、Python sqlite3 权限查询、Research repository、私有文件 SQLite、事务 SQL 和 timestamp 单位都要迁移。文件访问通过受控共享存储适配器保持 owner/KB/version/hash 校验；附件 expiry 继续使用 epoch 秒。BM25/模型权重允许可验证只读副本，写入、版本发布和 Milvus 元数据必须一致。

迁移采用独立 PostgreSQL 测试库、导入核验、停止旧写入后增量校验及统一切换。核对行数、ID、消息 sequence/revision、lineage、审批与预算、附件绑定与有效期、检查点可恢复性。旧数据库/集合只读保留；不直接把 SQLite WAL 放到网络共享盘，不长期双写两个权威库。

## 10. 可用性、部署与容量初算

### 10.1 连接、计算与 Redis

| 组件 | 首轮部署/压测假设 | 扩容依据 |
| --- | --- | --- |
| Web/BFF | 4 副本，起测每副本 4 vCPU/8 GiB；每副本验证 4,000 SSE 连接 | N-1 剩余三个副本仍覆盖 10,000 连接；实际含 TLS、认证、缓冲、FD、LB 限制 |
| Agent 控制 API | 至少 2 副本，执行和模型推理从 API 分离 | DB/Redis p95、提交速率、事件转发与 N-1 |
| Chat/Research Worker | 分池；副本数 = 目标执行槽 / 每副本实测安全槽，向上取整并加故障余量 | 不能把进程数当执行并发；本地 embedding/reranker/核验模型的 CPU/GPU/RAM 单独测 |
| 会话/配额 Redis | HA；起测主节点内存预算 4 GiB，每个副本独立预留 | 会话/租约数量、TTL、脚本延迟、连接数与 failover |
| 任务/事件 Redis | HA；起测主节点内存预算 16 GiB，每个副本独立预留 | 事件体积、2 小时回放、命令 PEL、复制缓冲和碎片；内存高水位触发准入收紧 |
| PostgreSQL | HA + 有界连接池；独立 journal 分区与清理 | 事件写入/回放、权限读取、模型 reservation、锁竞争与备份恢复实测 |

采用固定版本/镜像摘要、TLS/服务端 ACL、只允许受控应用网络访问、配置与密钥分离；控制面与订阅读取使用不同最小权限客户端。Redis session/queue 不使用普通缓存淘汰策略，初期 `noeviction`，写满必须明确失败并触发背压，不随机丢会话/任务。[Redis security](https://redis.io/docs/latest/operate/oss_and_stack/management/security/)

Redis 事件 key 活跃期间不设整 key 到期；终态后按策略回收。Streams 热回放初值 2 小时，通过保留事件时间窗口裁剪，不裁未完成命令；数据库事件 journal 初值 7 天。它们是**技术压测初值**，不是已批准的企业保留政策；聊天、报告、审计与备份的业务保留期另定。审计不能跟随临时事件一起删除。

假设每 Chat 12 条持久化安全事件、每 Research 120 条、每条序列化 768 字节，则正常约 136 条/秒，高峰约 407 条/秒。高峰持续 2 小时约 2.1 GiB 原始事件；按 Redis 结构/碎片/复制缓冲留 2–4 倍约 4.2–8.4 GiB，16 GiB 为起测余量，不是实测结论。若正常流量连续 24 小时，原始事件约 8.4 GiB/日，7 天约 59 GiB，数据库还需索引、WAL、复制和备份空间。

心跳不入库，状态合并限频，终态必达，首期不保留逐 token 事件；否则 24 小时 Stream、模型 token 日志和全量报告广播很容易主导容量。需用真实事件大小、工作日分布和会话检查负载重算。不得为了提高吞吐去缓存正向源站许可；Confluence 原生检查、embedding、reranker 与 MiniCheck 必须各自压测，必要时降低并发。

### 10.2 故障行为

| 故障 | 预期行为 |
| --- | --- |
| 一个 BFF/API 实例退出 | LB 换实例；共享会话继续有效，游标补齐；执行不依赖该连接 |
| Worker 崩溃/暂停后恢复 | lease 过期后接管，旧 fence 写入被拒；不安全阶段明确 interrupted，不伪造成功 |
| Redis 短暂不可用 | 停新准入/拒绝无法确认会话的请求；Worker 不开新调用；已提交事件留在 DB，恢复后补发，不本地放行 |
| Redis failover 丢写 | outbox + DB reconciler 修复命令/事件；撤销记录和硬预算不回滚；恢复准入前重建 lease |
| PostgreSQL 不可用 | 停任务受理、执行权更新和最终发布；不靠 Redis 中的旧状态继续授权或结算 |
| 事件被裁剪/Stream 删除 | journal 补齐；journal 过期则显式 snapshot reset |
| 源站撤权、版本改变或检查不可用 | 阻止新的模型使用/释放/Reader 与对应 Research 读取；普通历史浏览仍按快照政策 |
| 一万连接集中重连 | 客户端 1–30 秒指数退避加抖动，服务端有界连接/回放批次、重试提示；禁止所有连接退回高频轮询 |

AOF + 复制提升可恢复性，但 AOF everysec 和异步复制仍有丢写窗口；Sentinel/Cluster 也不是业务事务的强一致替代品。[Redis persistence](https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/)、[Sentinel](https://redis.io/docs/latest/operate/oss_and_stack/management/sentinel/)、[Cluster consistency](https://redis.io/docs/latest/operate/oss_and_stack/management/scaling/)

readiness 需要分别报告 shared DB、session Redis、quota Redis、event Redis、模型/检索依赖的就绪能力。现有 `/ready` 只证明部分检索预热，不扩大其含义。LB 禁止 SSE 缓冲，使用足够长的 idle timeout；应用滚动发布只 drain 连接与停止领新任务，不能提前 ACK 未持久化任务。

## 11. 分阶段施工与交付

| 阶段 | 工作项与主要位置 | 退出条件 |
| --- | --- | --- |
| P0：契约与共享存储 | 确认负载模型、事件 schema、接口、身份适配、业务状态机；抽象 Web/Agent/Research/私有文件 repository，迁移 PostgreSQL 和共享文件访问，部署独立验收基础设施 | 双 BFF/API 读写同一数据；权限/消息顺序/lineage/checkpoint/附件绑定回归通过；仍只运行一个旧 Research dispatcher |
| P1：共享会话与配额 | `session.ts`、登录/SSO/退出、全部身份 helper；Redis 客户端、原子限流、持久化 lease/reservation、统一模型调用准入 | 跨实例登录/退出/禁用、Redis 故障、预算/并发竞争测试通过；生产登录入口可信；旧 Cookie 统一失效 |
| P2：事件 journal/outbox/SSE | 扩展 repository 事务、Relay、事件 sanitizer、BFF Research 路由白名单、snapshot high-water、SSE reader/reducer | Research 在现有单执行调度下完成跨实例事件回放、裁剪恢复、重复去重；旧整数轮询契约保留 |
| P3：Chat 持久任务 | `chats/[id].post.ts` 拆控制/执行/发布；新增 Chat runs、独立 Worker、UI MessageStream 适配、取消/幂等/历史 revision；覆盖临时问答与 Topic/Memory 后处理的执行归属 | 浏览器断开不终止任务；重连不再生成；持久化后、当前证据再校验后才释放；后处理不再依赖浏览器 onFinish |
| P4：Research 多 Worker | `agent/app.py` 不再给 API 副本自动启动旧 dispatcher；引入命令 Streams、数据库领取、fence、PEL 恢复、PG checkpointer 与 reconciliation | 两个 Worker 竞争/接管同一 job 仅有一个有效提交者；审批、修订、取消、预算和安全恢复边界不变 |
| P5：一万在线与故障验收 | 分层压测、实际模型/检索/权限验收、滚动重启、Redis/DB/网络故障、指标与回滚演练 | 提交证据后才启用高峰配额；尚未验证的实际吞吐、质量和 UI 覆盖逐项列明 |

依赖：P0 → P1 → P2 → P3/P4 → P5。P3/P4 可以分独立变更实施，但本规划不启动子 Agent 或并行工作。每个阶段提交可单独评审的变更，不混入现有未提交 Research 质量改动，不合并 dev。

实施时同步 `README`、前端 README、Agent API/接口契约、访问架构/接入契约/运行手册及迁移说明。规划中的新配置候选包括 `APP_INSTANCE_ID`、`DATABASE_URL`、`SESSION_STORE=redis`、`REDIS_SESSION_URL`、`REDIS_QUOTA_URL`、`REDIS_EVENTS_URL`、TLS/ACL/连接池、会话 TTL、各级限额、lease 心跳、事件热窗口和 journal 保留期；**本次未新增这些配置，不能直接用于当前启动**。实际名称、默认值、互斥条件与 secret 注入在相应实施 PR 固定。

## 12. 测试与上线判据

测试问题、fixtures、断言和生成答案使用 en-US。以下为计划，不是已通过结果。

| 编号 | 必须验证的场景 | 核心断言 |
| --- | --- | --- |
| S1 | A 登录，B 读会话；A 退出，B 用旧 Cookie/已开 SSE；Redis failover 后重试 | 跨实例有效；撤销不可复活；迟到续期不重建 |
| S2 | 伪造 user/department/header、失效 CSRF、旧 Cookie、dev-login/SSO 骨架生产暴露 | 身份不可来自浏览器自报；无匿名/管理员/开发回退 |
| Q1 | 两实例同时争抢用户与全局最后一个槽；重复 release；Worker 暂停、Redis 丢计数 | 事务硬上限不超发，lease token 与 fence 正确 |
| Q2 | Chat、Research 子 Agent、规划、审阅、重试、Memory/Topic 同时调用模型 | 共享 RPM/TPM/调用槽生效；所有用量与不确定用量入账 |
| T1 | 同幂等键同/异正文、跨用户同键、多实例同 chat 提交 | 同请求一任务/一消息，不同正文冲突，历史 revision 不错序 |
| T2 | 同状态竞争批准/修订/取消/完成，Worker 失联后恢复写入 | 准确计划批准，旧 fence/旧 revision 被拒，取消成功后不再发布 |
| E1 | 从 A 收到 seq N，断连后 B 继续；Relay 在 XADD 后标记前崩溃 | 无业务事件缺口，重复可去重，不新增模型调用 |
| E2 | DB 事务提交前后崩溃、Redis 发布丢失/整个 key 删除、outbox 分区乱序 | 以 DB 修复，同 run 保序，终态不丢 |
| E3 | Redis 裁剪、journal 过期、错误/未来游标、snapshot 与新事件竞态 | DB 补齐或显式 reset；不静默跳过；越权游标拒绝 |
| E4 | 同 run 多浏览器/多 BFF、慢客户端、超限订阅、终态重连 | 各订阅可见相同事件，缓冲有界，终态只应用一次 |
| A1 | 跨 owner/Topic 移除/账号禁用；生成中和回放前来源撤权或变更 | 当前执行/Reader/Research 门禁保持；无正向授权缓存 |
| A2 | 普通历史浏览来源已撤权；未知 lineage 历史被用于新生成 | 快照浏览策略保持；未知 lineage 不作为可信证据复用 |
| R1 | 旧 Research 整数游标、报告审阅与批准、旧 checkpoint、不安全中断 | 兼容旧读接口；不改历史成绩；无未经审阅报告 |
| L1 | 一万 SSE 稳态、正常/高峰提交、突发一万提交、N-1、重连风暴 | 分别记录接收/排队/生成/事件延迟、拒绝率、内存、连接及依赖负载 |

验证分三层：第一层用模拟模型/来源做大量连接、队列和故障注入，结果只称基础设施容量；第二层用真实 PostgreSQL、Redis、进程/主机分离测试分布式一致性；第三层在独立验收环境使用实际模型、embedding/Milvus、parser、BFF Cookie/CSRF 和 native Confluence 权限验证真实安全与产品链路。主机分离前的多进程测试不能称多机验收。实际模型的大规模压测受供应商限额/预算控制，未测部分明确保留。

按仓库要求运行 Agent `python -m pytest`，Frontend `pnpm test`、`pnpm exec vue-tsc -p tsconfig.app.json --noEmit`、`pnpm build`；真实验收 runner 使用独立目录和明确 ACL-denied fixture。质量由 Codex 逐例审阅，不引入外部 judge。运行通过、质量、人审、UI 和重复稳定性分别交付。

关键指标：session/read errors、429/503、active/queued tasks、各维 quota 使用、lease/fence 冲突、provider uncertain usage、Stream lag/PEL/reclaim/dead、outbox 最老年龄、journal gaps、重连/reset、事件延迟、DB 锁/连接、Redis memory/eviction（应为零）、来源权限检查耗时/失败、检索/核验排队。指标标签不放用户姓名、问题、正文或 session ID；受保护 trace 记录业务 ID 供审计。

## 13. 切换与回滚

1. 独立环境建立共享 DB/文件与 HA Redis；保留当前 checkout 外数据库、模型、索引与原 volumes。冻结新版本回归集，不重写历史成绩或把已见题当新留出。
2. 迁移演练与备份恢复通过后，停止旧写入和旧 dispatcher，完成最终数据校验。先以新架构的单 Worker 验证，再逐步增加 Worker/BFF/API 副本；同一 Research DB 禁止旧扫描器与新队列 Worker 混跑。
3. 会话统一切换，要求重新登录；小范围内部试用后按观测逐级开放，配额先低后高。未确认供应商和源站能力时不启用 1,200/80 目标。
4. 回滚先关新受理，drain/记录在途任务和模型 reservation，停止新 Worker，保留新数据库和事件证据。应用可回滚到兼容共享 schema 的前一版本；不能把生产流量直接切回一份旧 SQLite 而丢掉新写入。
5. 如必须回迁旧架构，先在维护窗口进行明确的数据回迁/校验再启动唯一旧 dispatcher；没有反向迁移能力时仅修复前进或回滚应用，不承诺无损自动回退。

## 14. 已确定与待核实事项

已确定：多机、多用户、员工内网服务；Redis 共享会话、分布式限流/并发、Streams 事件、跨实例续传；容量按一万同时在线估算；基础设施按 PostgreSQL + 高可用 Redis 建议方案规划。

实施前需核实但不阻塞本次规划：企业 IdP/网关协议与实际登录策略、可用 Redis/数据库/对象存储平台、真实模型供应商或自建推理额度、源站 native 检查能力、真实提交频率与 Research 比例、网络/LB 的 SSE 支持、企业数据保留与备份/RPO/RTO 要求。当前硬件、耗时、保留窗口与配额数字均等待实测和企业部署条件校准。
