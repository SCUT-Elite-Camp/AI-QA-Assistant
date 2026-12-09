# 自适应 Auto 路由与 Thinking 早停

2026 年 12 月 8 日。原始评测基于 `optimization` 的 `608f167`。12 月 9 日将改动迁到 `tao-optimization` 的 `655c28e`，保留该分支已有的回答语言、检索排序、证据审核和请求大小控制。下方首次评测耗时和线上记录按原基线保留。本轮对应 [#74](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/issues/74) 和 [#81](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/issues/81)。

Auto 对单文档事实题执行 Fast，对需要多步取证的跨文档题执行 Thinking。冻结样例中，Auto 达到了与 Thinking 相同的逐题通过率，模型调用从 90 次降为 55 次。两道跨文档题也展示了保留 Thinking 的理由。只取一次证据的 Fast 抓到了第一篇文档，但漏掉了第二篇的事实。这些结果来自受控检索和脚本模型，适用于说明路由、预算与交付行为。

## 路由与早停

| 请求 | Auto 决策 |
| --- | --- |
| 聚焦的事实题、关闭知识库后的简单对话 | Fast，一次生成 |
| 对比、总结、版本变化、多来源、需要解析指代的知识库追问 | Thinking，有预算的多步取证 |
| 难以可靠分为简单问题的知识库请求 | Thinking |

显式 Fast 和 Thinking 直接执行选择的模式。Auto 在执行前只选一次，路由本身不调用模型。三种 UI 模式的说明与请求的实际执行模式可以分别在选择器和 Agent 诊断中查看。

Thinking 会在仅启用企业库时识别独立算式并给出缺乏知识库证据的结果。一般企业库题只有在同一授权范围内完成两次不同的成功空检索，且没有目录或正文发现时才会这样早停。检索失败和来源权限失败都有各自的处理路径。若已经有可用证据，重复动作阻塞或调用额度将尽时可进入最后一次作答。紧张的上下文优先尝试为不同文档保留整段证据。最终回答仍经精确声明引用绑定、当前访问权限和版本哈希检查。

Fast 的带库引用校验失败提示增加了普通问题可关闭知识库检索的说明。

## #81 线上排查补记（2026-12-08）

**已确认的终止位置**。12 月 1 日，英文跨文档题约 36.6 秒报执行上限。中文跨文档题在第 66 秒（Thinking）和第 29 秒（Auto）检查时已失败。开库算术题在第 57 秒检查时也已失败。当时线上配置读数是 `gpt-4o-mini`、`llm_max_tokens=2000`、`llm_timeout=60s`。以当时对照的 `967eef7` 为准，Agent 将 `policy_limit` 和 `repeated_tool_call` 都映射为 `agent_limit_reached`。模型调用、工具调用、总时限、上下文和 token 预留预算都可能产生 `policy_limit`，提供商 HTTP 413 在压缩重试无法恢复时也会走这条路径。Web 的 180 秒超时对应另一个状态 `answer_timeout`。现有记录把故障定位到 Thinking 的停止分支，具体触发项仍需要日志。对照检查涉及的 Runner、预算、状态映射和 Web SSE 代码，在 `967eef7` 与 `origin/optimization` 的 `608f167` 之间一致。线上构建提交号未取得。 [Runner 的异常映射](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/runtime/runner.py#L235-L244) · [Agent 的对外状态映射](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/agent.py#L432-L468)

**旧版受控复现**。从 `967eef7` 加载 Runner 和预算实现，用相同脚本模型与取证夹具对照本地修复版。以下模型调用数包含工具决策和作答。跨文档用例把模型调用上限设为 3，以便检验最后一个名额如何使用。

| 触发条件 | 旧版内部结果，公开状态均为 `agent_limit_reached` | 本地修复版 |
| --- | --- | --- |
| 连续三次提交同一条空检索 | `repeated_tool_call`，3 次模型调用，实际检索 2 次 | 同样触发重复保护。仍没有证据，也没有第二个不同探针 |
| 持续提交不同查询，均成功返回空结果 | `thinking_tool_call_budget_exceeded`，9 次模型调用，实际检索 8 次 | 2 次检索后返回 `no_relevant_context` |
| 两次检索已分别取得两篇证据，只剩一个模型调用名额 | 最后一轮仍要求模型决定下一步，耗尽后得到 `thinking_model_call_budget_exceeded` | 最后一轮直接作答，返回两篇引用 |
| 模拟提供商 HTTP 413，首次调用无可压缩证据 | `model_request_too_large`，1 次模型调用 | 同样触发 `model_request_too_large` |
| 开库问 `17 + 25`，脚本模型反复发起空检索 | `repeated_tool_call`，3 次模型调用，实际检索 2 次 | 零调用返回 `no_relevant_context` |

**重新登录后的线上复测**。在同一个已登录会话内新建三条 Thinking 对话，均从保存的用户提问确认 `knowledge_base_retrieval_enabled=true`。线上配置仍为 `gpt-4o-mini`、`llm_max_tokens=2000`、`llm_timeout=60s`、`llm_temperature=0.1`。下表的提交时间来自对话 API，按新加坡时间展示。耗时从浏览器提交起计，包含前端加载与输出展示。

| 提交时间（SGT） | 用例 | 线上结果 |
| --- | --- | --- |
| 14:23:18 | 英文跨文档，对比《Preliminary Ideas》和《Retrieval Strategy》 | 约 3.9 秒观察到仍在检索，约 19.5 秒检查时已显示 `The request reached its execution limit. Please narrow the question and try again.`。无答案或引用。 |
| 14:24:18 | 库外算术 `What is 17 plus 25? Reply with the number only.` | 约 21.7 秒显示同一执行上限提示。无答案或引用。 |
| 14:24:51 | 英文单文档，查询 Multi-Query Fusion 的完成日期和并行查询上限 | 约 25.3 秒正常作答，给出 7 月 30 日、最多 3 条，带 1 条引用。引用抽屉打开并展示了相符的原文表格行。 |

同一会话、同一模型下，单文档事实题仍能完成取证、作答和引用。两道失败题的界面提示与代码中的 `agent_limit_reached` 一致，触发它的内部停止分支仍需 Agent 日志确认。

**日志获取的具体阻碍**。

- 最初访问历史对话时，ngrok 首页返回 HTTP 200，`GET /api/chats` 和 `GET /api/chats/{id}` 返回 401。重新登录后已能读取新对话。两个失败用例的对话 API 均只保存了用户提问，浏览器控制台没有相应的错误细节，历史记录中没有 `trace_id`、`error_code` 或 `stop_reason`。
- 线上 `/api/runtime/config` 返回 `{"enabled":false}`。英文跨文档题仍在运行时，`GET /api/chats/{id}/runs/active` 返回 `{"run_id":null}`。该部署没有为这次问答提供可回读事件的运行编号。本轮浏览器工具提供控制台日志，未取得实时 SSE 原始包。
- 旧版 Agent 的内部 SSE `done` 含 `trace_id`。Web 将失败转换为只带 `status` 和 `persisted:false` 的事件，浏览器侧丢失内部 `trace_id` 与细分原因，失败的助手消息也不会保存。重开历史对话无法取回当时的事件。 [Agent 内部 SSE](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/agent.py#L595-L601) · [Web 消费和转换 SSE](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/frontend/server/routes/api/chats/%5Bid%5D.post.ts#L308-L323)
- Agent 的 `INFO` 请求结果日志已包含 `trace_id`、`stage`、`retrieval_count`、`status`、`error`，写到运行进程的 stdout，文件输出由部署方的 `LOG_FILE` 决定。当前工作区没有部署主机或日志平台入口，未找到对应的日志文件或 HAR，也没有本机 ngrok 进程。仓库工作流是集成测试，GitHub 的 `optimization` Deployments 查询返回 0 条记录。Web 审计接口读取的是独立的应用审计表，旧 Agent `/chat/history` 已返回 410，这两个入口都无法提供这次 Runner 日志。 [Agent 结果日志格式](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/logger/app_logger.py#L13-L33) · [日志输出配置](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/logger/logger.py#L26-L56) · [旧历史接口](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/967eef748d5dd70724d96e068ca9e803f6e37b09/agent/agent/api/chat_routes.py#L37-L45)

确认本次触发分支所需的最小证据是部署方从 Agent stdout 或 `LOG_FILE` 摘出的两条结果行。在 **12 月 8 日 14:23:10–14:25:30 SGT（06:23:10–06:25:30 UTC）** 内，用 `status=agent_limit_reached` 和原题关键词 `Multi-Query Fusion`、`17 plus 25` 过滤，只需保留时间、`trace_id`、`stage`、`retrieval_count`、`status`、`error`。新版本复测可用浏览器的 `trace_id` 对照服务端的 `stop`、`code` 和预算记录。`model_request_too_large` 可从服务端日志识别，本地修复版当前的浏览器错误码白名单仍未透出这一项。

## 固定题集对照

使用 [评测代码](../../../agent/tests/integration/test_chat_mode_comparison.py) 中冻结的 7 道英文题。每题每模式重复 5 次，轮换执行顺序，共 105 次。采用同一个 Agent 入口、相同的授权测试库，以及相同的脚本模型。跨文档样例在固定检索中有意让一次广泛搜索只返回首篇，后续定向检索可取得第二篇。题目和答案依据均为公开的模拟项目事实。

逐题核对核心事实与引用来源。所问事实全部答对且引用支持，或该拒答的题正确拒答，记为通过。首段耗时以 Agent 第一个可释放正文事件计时。正确拒答没有正文，因此只计入总耗时。p95 取最近秩。Token 估算使用消息、工具定义及回复的词法单元数。该估算与提供商的 tokenizer、usage 及价格分别记录。

| 用例与预期 | Fast | Thinking | Auto |
| --- | --- | --- | --- |
| F01 · 发布日期 7 月 30 日，上限 3 条查询 | 通过 | 通过 | Fast，通过 |
| F02 · 证据不足可做 1 次 BM25 重试 | 通过 | 通过 | Fast，通过 |
| X01 · 跨资料回答发布日期和 BM25 重试 | 漏重试 | 通过 | Thinking，通过 |
| X02 · 跨资料回答查询上限和重试次数 | 漏重试 | 通过 | Thinking，通过 |
| N01 · 开库的纯算术题，应说明缺少证据 | 通过 | 通过，0 次调用 | Thinking，通过，0 次调用 |
| N02 · 库内无许可证批准人，应说明缺少证据 | 通过 | 通过，2 次取证决策 | Fast，通过 |
| D01 · 关库纯算术题，答 42 | 通过 | 通过 | Fast，通过 |

| 模式 | 通过次数 | 首段 p50 / p95 | 总耗时 p50 / p95 | 模型调用 | Token 估算合计 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fast | 25/35 · 71.4% | 9.17 / 10.39 ms | 10.03 / 11.55 ms | 25 | 25,480 |
| Thinking | 35/35 · 100% | 17.24 / 24.38 ms | 17.35 / 25.60 ms | 90 | 111,995 |
| Auto | 35/35 · 100% | 9.34 / 24.48 ms | 10.11 / 25.64 ms | 55 | 68,995 |

受控轮次的限流等待为 0。Auto 相对 Thinking 减少了 **38.9% 的调用**和 **38.4% 的 token 估算量**。总耗时 p50 接近 Fast，p95 接近 Thinking，因为对比题仍做多步取证。毫秒数反映本机 Agent 和测试工具路径，实际使用时模型、检索和 Web 传输耗时需要单独实测。旧报告分数继续作为历史对照。

## 回归验证

原始基线的 Agent 全套 730 项通过，14 项跳过。前端 328 项通过，1 项跳过，类型检查及生产构建通过。回归覆盖了 Auto 的模式分流、收尾时保留两个文档的引用、空检索早停、SSE 返回可追踪的拒答，以及记录模型响应带回的 token 用量。

## 复跑

从 `agent/` 使用开发虚拟环境运行以下命令。输出路径可按需修改。

```powershell
$env:AIQA_CHAT_COMPARISON_OUTPUT = './chat-modes-74-81-results.json'
../.venv/Scripts/python.exe -m pytest -q tests/integration/test_chat_mode_comparison.py
```

可在已授权的模型环境中设置 `AIQA_CHAT_COMPARISON_PROVIDER=1` 运行提供商对照。该模式使用各执行模式的配置模型，保留冻结题目与检索夹具，输出模型名称、逐题回答和引用、可释放首段与总耗时、调用数、限流等待和提供商实际返回的 prompt/completion tokens。没有 usage 的调用保留为缺失。部署验收还需要在实际 Confluence 检索和 BFF 会话下重跑，并逐题核验原来的英文、中文跨文档题。当前未配置可访问的模型服务，尚无本轮实际提供商 token 或生产准确率。
