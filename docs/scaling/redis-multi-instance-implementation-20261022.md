# 多实例实施与验证记录

日期：2026-10-22。已实现可选的 PostgreSQL + Redis 多实例链路，默认开关关闭。
本记录没有改写 July Q1、PR63 或既有质量成绩。原工作区的 Research discovery/质量/UI 改动继续保留。
部署步骤、精确环境变量及接口见[运行手册](redis-multi-instance-runbook.md)。

## 代码交付

| 范围 | 本次实现 |
| --- | --- |
| 会话与身份 | Redis 随机 HttpOnly 会话，PG 撤销/身份 epoch/启用状态；空闲与绝对 TTL；退出及当前 Topic 成员撤销生效；可信网关 HMAC、防重放 |
| 共享数据库 | Web 原生 PG Drizzle schema/显式迁移；Agent 权限、Research、私有文件元数据使用 PG；秒时间戳和 JSON lineage 保留；只读 SQLite 快照导入工具 |
| 提交与调度 | Chat 202 持久提交、幂等内容绑定；Research 状态与安全事件/outbox 同事务；独立 Chat/Research/relay 进程 |
| 配额 | Redis 原子用户/全局限流和订阅租约，PG 硬任务/模型并发与 RPM/TPM；Redis 投影丢失不重置实际配额；未知供应商用量保守保留 |
| 执行恢复 | DB 租约、单调 fence、取消失效；消息写入、Research 写入与 PG checkpoint 阻止旧执行者提交；命令重投、PEL reclaim、outbox 重放 |
| 进度与续传 | Redis Streams 传输 + PG 单资源有序 journal；SSE 跨实例订阅、应用游标、trim/gap 快照恢复、重复去重与重连退避；同实例资源复用 Redis 读取连接 |
| 页面接入 | 普通问答、选中文本问答、Research；浏览器断开不自动取消持久任务，明确取消单独 POST；本地模式仍使用既有响应 |
| 权限边界 | 浏览器不携内部秘密/授权上下文；SSE 逐批次/心跳检查当前身份与归属；Research 继续原生来源门禁，结果释放/Memory/Reader 保留当前来源与 hash 校验；普通历史快照浏览政策不变 |

实际 Chat Worker 负责持久执行权并调用内网 Web 执行入口，Web 再调用既有 Agent API；模型/检索未全部从 API 拆出。共享文件仍要求相同挂载；没有实现对象存储适配。与规划不同的这些边界需在后续容量设计中计入。

## 已执行验证

所有新问题/fixture/assertion 使用英文。基础设施使用隔离 `aiqa-scaling-20261022` Compose：PostgreSQL 17、Redis 7.4，loopback 25432/26379；没有触碰原卷、原索引或运行库。Web 构建与结果均位于仓库外 `C:/Users/Hola/.codex/acceptance/scaling-20261022/`。

| 检查 | 结果与边界 |
| --- | --- |
| Agent 默认全量 | 663 passed、13 skipped；真实 PG/Redis 测试默认 opt-in 跳过；既有依赖弃用警告 2 条 |
| Frontend 默认全量 | 298 passed、1 skipped，62 个测试文件通过；默认跳过真实 PG/Redis 会话测试 |
| 存储/私有文件兼容 | `data-persistence/tests` 和 `toolset/tests/attachment_service`：160 passed、2 skipped |
| 类型与构建 | `vue-tsc -p tsconfig.app.json --noEmit`、共享后端入口 strict TypeScript 检查及 `pnpm build` 通过 |
| 真实 PG/Redis Runtime | 12 passed：并发领取、stale fence、checkpoint、取消、SQL 幂等、Redis event stream 丢失、任务实际 Streams 消费、Research 审批重排队及恢复次数耗尽时原生 Job 终止、私有 FTS、模型未知槽与投影恢复 |
| 会话/续传/安全事件 | 8 passed：两独立会话模块共享 Redis/PG、撤销后旧 Redis 记录不能复活、当前启用身份/epoch/Topic 成员移除、SSE chunk/replay/denial/reset、阶段白名单/游标绑定 |
| 快照迁移 | 1 passed：新建独立 PG 测试数据库，执行两步 native Web migration；导入 JSON/未知 lineage、boolean、epoch 秒与 FK；二次导入拒绝，源文件 hash 不变 |
| 两个真实 BFF + Worker/relay + 合成 Agent | 最终 15 项通过：跨副本 Cookie、SSO 签名/重放拒绝、内部入口拒绝、未来游标拒绝、杀掉一个 BFF 后另一个续传、断开不取消、同请求只产生一个模型 stub 调用/assistant、最终结果、选中文本任务幂等、运行中取消 fence 失效与迟到回答不落库、退出拒绝续传 |

协议初测 `bff-run05/result.json` 与复测 `bff-run06/result.json` 均 13 项通过；最终 `bff-run07/result.json` 增加运行中取消的两项检查，共 15 项通过。取消测试中旧内部执行返回 HTTP 错误是预期的 fence 拒绝，持久任务仍保持 cancelled。此前 `bff-run04` 暴露并修复了选中文本内部 Request 丢失 socket 地址的问题，失败记录保留。它使用合成模型响应 `Four.` 和空来源依赖，只验证协议/执行生命周期，不是真实模型或原生权限验收。常规和共享配置的构建均通过；共享构建跳过隐式 SQLite 迁移。

## 连接压力结果：一万人尚未通过

`scaling_connection_load` 对同机两个编译 BFF 建立真实 SSE，生成合成员工会话，每个任务发布一个安全状态事件，经真实 outbox/Streams/journal 到客户端。它不执行模型或检索，不是实际一万员工问答吞吐；未覆盖长时稳态、HA、跨机器、N-1 或重连风暴。延迟从业务事务提交到负载客户端解析事件；未计算发布前准备 fixture 的时间。以下历史报告的 `passed` 只判断完整投递和零记录错误，延迟 SLO 必须单列。当前工具已拆成 `delivery_passed` 与 `latency_slo_passed`，默认 P95 目标 1000 ms，`passed` 要求两者同时满足。

| 记录 | 连接数/建立时间 | 收到事件 | P95 | 判定 |
| --- | --- | --- | --- | --- |
| `connections-1000-run01` | 1000 / 4.204 s | 1000 | 1203 ms | 完整投递；未达 1 s 目标 |
| `connections-10000-run01` | 10000 / 215.390 s | 6419 | 36187 ms | 失败；初版负载工具未记录 connection.error 控制帧，不能用其零错误字段推导连接无故障 |
| `connections-1000-run02` | 1000 / 1.485 s | 1000 | 203 ms | 完整投递、零错误，短时 P95 达标 |
| `connections-10000-run02` | 10000 / 134.016 s | 9995 | 4141 ms | 失败；5 个事件未收齐，P95 仍超目标 |
| `connections-10000-run03` | 10000 / 135.187 s | 10000 | 7234 ms | 完整投递、零客户端错误；P95 超目标，容量验收仍失败 |
| `connections-1000-run03` | 1000 / 2.516 s | 1000 | 266 ms | 当前工具完整投递与延迟 SLO 两项均通过 |

优化将普通 run 订阅的会话撤销、用户启用、任务归属和 Topic 成员核实合并为一次实时 SQL；移除重复 middleware 查询。没有缓存正向授权，也没有跳过 Research 原生来源检查。第二轮工具已统计 connection.error，但初始响应帧校验当时仍不严格；第三轮补充校验首个业务 seq，防止把建立后立即出错的 HTTP 200 计为正常订阅，并增加去敏的服务端中断诊断。第三轮完整收到 10000 个事件，但不能用单次完整投递消除前两次失败或证明稳定性；延迟与重连恢复仍需后续专项优化。

## 上线前仍需完成

- 获取实际企业 Redis/PG/SSO、网络与部署权限；接通真实 IdP 并验证身份/部门生命周期。现有网关签名契约不是汇丰接入完成的证据。
- 对目标硬件和预期副本数重新做一万连接、正常/高峰 Chat 与 Research 混合提交、模型调用吞吐、长时运行、权限撤销中断、N-1 与重连风暴；达到规划延迟/拒绝率后才批准容量。
- 完成真实模型、embedding/Milvus、解析器、BFF Cookie/CSRF、Confluence 原生权限与已标注 ACL-denied fixture 验收；运行基础设施测试不能替代质量和来源门禁验收。
- 演练 PG/Redis HA、备份恢复、网络分区；当前客户端只支持非分片稳定 Redis 端点，没有原生 Sentinel/Cluster discovery。
- 确认共享文件系统与 BM25 单发布者策略、连接池总预算、监控/告警与事件保留政策。订阅崩溃租约最长残留 45 秒，不能假定一万连接立即重连都能成功。
- 私有文件解析 job 的进程崩溃自动回收/同级 fence 尚未实现。未知模型请求保留槽，需要供应商证据对账流程；不能通过超时清空来绕过真实并发。

本次交付是可部署验证的功能实现，**不是生产放行或一万人性能验收**。未合并 `dev`，未提交真实凭据、源文件导出、模型权重或运行数据库。
