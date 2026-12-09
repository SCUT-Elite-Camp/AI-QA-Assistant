# Issue #86 · Fast 多轮追问修复与验收报告

基线为 `tao-optimization@25ad4c3`。本报告记录本地修复和隔离真实环境的验收，代码未提交或部署。对应 [GitHub Issue #86](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/issues/86) · [修复计划](issue-86-fast-context-plan.md)。

**阶段结论。** Fast 已能在搜索前使用同会话的近期历史。三个补充追问正确找到资料、回答并保存引用。纯 Fast 长会话实际生成快照，并在重启后恢复早期记忆。原始《Preliminary Ideas》用例的补全和初始召回已验证，目标在重排时跌出前 5，最终带引用的回答仍未通过验收。

## 1. Issue 描述与根因

首轮讨论《Preliminary Ideas》里的 Multi-Query Fusion，第二轮问 “What is the main purpose of that feature, based on the same document?”。线上复现时，系统把追问答成了《2026-6-3_Q1 Goals》里的另一项功能。

| 层次 | 根因和影响 |
|---|---|
| 原始两轮故障 | Fast 用当前问题的原话搜索和排序。历史只在生成阶段加入，此时证据已经选好。搜索无法知道 “that feature” 和 “the same document” 分别指什么。 |
| 长会话取窗缺陷 | Web 从旧到新截取前 24 条，Agent 再从这批候选里选最近 8 条。真正的上一轮可能从未到达 Agent。 |
| 纯 Fast 长期记忆缺口 | Fast 原来跳过轮后压缩。原文持续保存，离开近期窗口的历史没有新增快照承接。 |
| 修复后发现的独立阻塞 | 实测追问已正确补全，目标原文在初始候选排第 5，重排后掉出前 5。明确提到文档名仍只影响搜索词，当前搜索范围依然由现有权限和过滤条件决定。另有引文绑定失败。本阶段沿用现有重排和发布校验。 |

## 2. 修复前完整流程

蓝色圆柱表示同一个 Web 数据库中的持久化记录。黄色表示每轮临时组装的数据。红色标出与本次故障有关的两处断点。图中的数字是代码默认值。

```mermaid
flowchart TD
    Q["用户发出本轮问题"]
    subgraph DB["同一个 Web 数据库 · 持久化"]
        M[("聊天原文<br/>用户消息与助手回答")]
        S[("旧消息快照<br/>已覆盖历史的摘录 · 最多 1,200 字符")]
        T[("主题摘要<br/>同一主题内可共享")]
    end
    Q -->|"先保存本轮用户消息"| M
    subgraph READ["问答开始 · 读取并组装上下文"]
        R["Web 按会话和历史修订读取候选<br/>复核来源权限与版本"]
        W["Agent 临时记忆窗口<br/>有效快照 + 最多 8 条近期原文<br/>历史部分合计最多 6,000 字符"]
        B["已核验主题背景<br/>Fast 生成时最多取 1,200 字符"]
        R -->|"记忆开启时组装<br/>排除当前问题和已覆盖消息"| W
    end
    M -->|"从会话开头升序取前 24 条"| R
    S -->|"读取当前有效快照"| R
    T -->|"来源复核通过"| B
    P["长会话断点<br/>真正最近的消息可能不在前 24 条"] -.-> R
    subgraph FAST["Fast 问答"]
        F["检索和重排<br/>只使用本轮问题原话"]
        G["生成答案<br/>本轮问题 + 检索资料 + 可用历史及主题背景"]
        F -->|"召回资料"| G
    end
    Q --> F
    Q --> G
    W -->|"历史到生成阶段才使用"| G
    B --> G
    I["两轮追问断点<br/>检索无法把代词对应到上一轮的文档和功能"] -.-> F
    G --> A["助手答案成功保存"]
    A --> M
    subgraph COMPACT["轮后压缩"]
        C{"持久记忆开启，且本轮是 Thinking 或 Auto？"}
        K["在尚未覆盖的已完成历史中<br/>给最近 8 条原文留位置"]
        D{"有可覆盖消息，且满足任一条件？<br/>可覆盖消息至少 12 条<br/>或旧快照加待覆盖文本粗估超过 1,000 token"}
        X["规则拼接和截断 · 无模型调用<br/>过滤敏感值，优先保留本次内容<br/>整份快照最多 1,200 字符"]
        N["本轮跳过压缩"]
        C -->|"是"| K --> D
        C -->|"否，包括 Fast"| N
        D -->|"达到条件"| X
        D -->|"未达到"| N
    end
    A --> C
    X -->|"核验来源后写入新快照<br/>保留聊天原文"| S
    classDef durable fill:#e4f2ff,stroke:#5d8ab7,color:#163554
    classDef temporary fill:#fff3cd,stroke:#bd9d48,color:#42340d
    classDef issue fill:#fde8e8,stroke:#bd6666,color:#622525
    class M,S,T durable
    class R,W,B,F,G,K,X temporary
    class P,I issue
```

Web 的 24 条是数据库读取的**候选数**，Agent 的 8 条是模型记忆中的**原文条数**。快照有效需要属于当前会话和修订、处于 ACTIVE 状态、覆盖终点早于本轮问题，并通过来源完整性与当前权限、版本复核。12 条是压缩触发门槛，可覆盖消息是一批已完成且尚未进入快照的旧消息，待覆盖文本是这批消息的文字。首次压缩若有 20 条短消息，通常留下最后 8 条，前 12 条生成一份快照。重启后从数据库重新组装窗口。

## 3. 修复内容与模块职责

| 模块 | 输入、处理与输出 | 失败或边界 |
|---|---|---|
| [Web 取窗](../../frontend/server/utils/persistentMemoryContext.ts) · [数据库读取](../../frontend/server/utils/memoryRepository.ts) | 以当前会话、修订、快照覆盖终点和本轮消息序号为边界。从最新开始读，复核来源，恢复正序交给 Agent。两种缓存设置共享排序与范围。 | 每页 24 条，最多 3 页，最多返回 24 条合格候选。无效来源跳过，深度超出扫描上限时允许返回更少历史。 |
| [指代补全](../../agent/agent/chat/followup.py) · [Fast 调用](../../agent/agent/chat/fast.py) | 从最新合格用户消息提取唯一实体和文档锚点。候选明确时替换追问中的指代，同一查询送检索和重排。答案提示保留原始问题。 | 无记忆、歧义或换题时沿用原话。确定性规则不覆盖所有自然语言表达，也不从旧快照推断指代。原检索范围和来源校验继续生效。 |
| [回答完成回调](../../frontend/server/routes/api/chats/%5Bid%5D.post.ts) · [快照写入](../../frontend/server/utils/postTurnCompaction.ts) | 只有保存成功的完整回答进入轮后处理。Fast 与其他模式复用既有压缩计划、来源复核与版本保护写入。运行时支持时登记后台任务。 | 保留原压缩阈值，不新增生成模型调用。竞态按现有版本机制有限重试。目标部署上仍要验证流关闭后的调度和完成速度。 |
| [原有窗口和压缩器](../../agent/agent/memory/context_resolver.py) · [压缩计划](../../agent/agent/memory/compaction_planner.py) | 最近最多 8 条原文和有效快照进入 6,000 字符历史窗口。规则摘要最多 1,200 字符。聊天原文与快照均由 Web 落库，重启从数据库读取。 | 早期细节会受摘要截断影响。编辑历史后依赖现有修订机制失效，来源不可复核的历史不进入本轮。 |

核心接线将原问题与检索查询保持分离：

```python
if sources:
    plan.standalone_query = resolve_followup_query(request.query, memory)
retrieval_query = plan.standalone_query
```

## 4. 修复后完整流程

蓝色圆柱仍表示同一 Web 数据库里的持久化记录。黄色表示本轮临时读取和组装。绿色标出本次新增或修正的三个环节。红色表示原案例已经定位的剩余阻塞。

```mermaid
flowchart TD
    Q["用户发出本轮问题"]
    subgraph DB["同一个 Web 数据库 · 持久化"]
        M[("聊天原文<br/>用户消息与助手回答")]
        S[("有效旧消息快照<br/>最多 1,200 字符")]
        T[("主题摘要<br/>同一主题内可共享")]
    end
    Q -->|"先保存本轮问题"| M
    S -->|"核验会话、修订、覆盖范围及来源"| R
    M --> R["Web 从最新开始取候选<br/>限当前问题之前、有效快照之后<br/>通过来源复核后按时间正序发送"]
    R --> W["Agent 本轮记忆<br/>有效快照 + 最多 8 条近期原文<br/>合计最多 6,000 字符"]
    Q --> D{"明确依赖上一轮且能唯一补全？"}
    W -->|"读取最近一条合格的用户消息"| D
    D -->|"能确定"| X["补全文档名和实体<br/>只用作检索与重排查询"]
    D -->|"独立问题、歧义或历史不足"| O["沿用本轮原话检索"]
    X --> F["在已授权范围内混合召回"]
    O --> F
    F --> K["重排取前 5 条证据"]
    K --> G["用原始问题和筛选后的证据生成<br/>保留可用历史与主题背景"]
    Q --> G
    W --> G
    T -->|"复核通过后的主题背景"| G
    P["原案例目标排进初始候选<br/>重排后掉出前 5"] -.-> K
    G --> V{"回答格式、引文及来源校验通过？"}
    V -->|"否"| E["返回受控错误"]
    V -->|"是"| A["发布答案并持久化"]
    A --> M
    A --> C{"持久记忆开启且达到压缩条件？<br/>Fast、Auto、Thinking 都能触发"}
    C -->|"否"| N["保留当前状态"]
    C -->|"是"| H["保留最近 8 条原文<br/>较旧消息按规则压缩<br/>无需模型调用"]
    H -->|"校验来源及快照版本后写入"| S

    classDef durable fill:#e4f2ff,stroke:#5d8ab7,color:#163554
    classDef temporary fill:#fff3cd,stroke:#bd9d48,color:#42340d
    classDef fix fill:#e6f4e8,stroke:#679b71,color:#24402a
    classDef issue fill:#fde8e8,stroke:#bd6666,color:#622525
    class M,S,T durable
    class W,O,F,K,G temporary
    class R,X,H fix
    class P,E issue
```

快照存在数据库中，记忆窗口每轮重新组装。24 条是 Web 最多交给 Agent 的合格候选数，8 条是 Agent 的原文上限。压缩保留最近 8 条，当剩余可覆盖旧消息至少 12 条，或者旧快照加这批文本粗估超过 1,000 token 时，可生成一份快照。成功写入依赖会话修订与快照版本检查。当前轮用户问题单独传递。

## 5. 一条真实请求如何走完整条链路

**通过的追问以 CitationChecker 为例。** 先从当前测试用户的授权目录找到 `citation_check`，从真实原文确认编号规则。Web 使用登录会话和 CSRF 提交首问，用户消息入库。该次首问的助手答案未通过引文校验，但用户原话仍在，因此下一轮有可用的指代对象。

1. 用户追问「按照同一篇文档，那个功能要求引用编号从几开始？」。Web 按当前会话和修订把上一条合格的用户原文交给 Agent。
2. Fast 把搜索词补全为 “According to citation_check, what starting number does CitationChecker require for citation IDs?”。原始追问继续用于回答生成。
3. 混合检索和重排均使用补全后的查询。目标文档重排后排第 1，来源、版本和引文验证均通过。
4. 真实模型回答 “Citation IDs must start from 1.”，Web 保存了答案和指向正确文档的引用。另两个主题也出现了相同的成功路径。

**原始案例的路径不同。** 对《Preliminary Ideas》的追问同样完成补全。目标片段通过当前原文加载，初始候选排第 5，但没留在最终证据中。此处的实测说明补全有效，也定位了原始案例为何仍不能交付正确的带引用答案。各用例的验收结果见下表。

## 6. 验收结果

真实测试使用本地隔离环境、原测试账号、`qwen3.6-27b`、Confluence 原生权限和 Milvus。测试前确认账号可访问 66 份文档，并读取目标原文后确定题目和预期答案。

| 验收项 | 实测结果 | 判断 |
|---|---|---|
| 原始 Multi-Query Fusion 追问 | 正确补全文档与功能名，目标在初始候选排第 5，重排后跌出前 5。 | **补全通过，带引用回答未通过** |
| 三份文档的具体追问 | `citation_check` 答编号从 1 开始，`tool_registry` 答方法委托关系，`corrective_retrieval` 答上限 20。三题均引用正确原文并落库，引用编号题独立复跑也通过。 | **追问 3/3 通过**。首问的用户消息已保存，首问的助手回答被引文校验拦下 |
| 主动换文档 | 明确切到 Corrective Retrieval 后召回了新目标，回答被引文校验拦下。 | **换题召回通过，回答未通过** |
| 纯 Fast 的长会话 | 第 20 条消息后产生快照，覆盖前 12 条。超过 24 条后能同时回忆早期与最新标记，服务重启后仍能回忆早期标记。 | **通过** |
| Auto → Fast | 关闭知识库时，同一会话切换后成功回忆标记。开库的 BM25 用例中，Auto 首问触发重复工具调用保护。 | **普通记忆通过，开库两轮未通过** |
| 指代措辞边界 | `that component` 只补全了「同一篇文档」，未补全组件名。无历史对照未改写，且其中一道题靠本身的关键词也能找到目标。 | 支持已验证的 `that feature` 等句式，未覆盖所有表达 |
| 自动化与启动 | Agent 定向 83 项通过，Web 全套 312 项通过、1 项跳过，追加调度用例后 Web 定向 39 项通过。类型检查、生产构建、隔离 Web 启动通过。 | **冒烟通过** |

复现时按 [隔离运行手册](../access-evidence/access-evidence-runbook.md) 启动 Web 和 Agent，两端开启 `PERSISTENT_MEMORY_ENABLED=true` 并指向同一已迁移的隔离数据库。使用已授权的资料和已配置的模型。先跑首问，再在同会话提交含指代的追问，对照补全查询、重排前后候选、已保存引用和原文事实。

原始证据集中在 [冒烟日志](../../.tmp/issue86-smoke)、[真实测试](../../.tmp/issue86-live-v2/results.json)、[原题重排诊断](../../.tmp/issue86-rank-trace/agent.log)、[三组正例](../../.tmp/issue86-extra-confirm/results.json)及[独立复跑](../../.tmp/issue86-extra-two-turn/short-first-results.json)。环境重试和失败记录保留在各运行目录。

## 7. 整合 tao-optimization 后的原题排名复测

对照组为 feature/agent-repair 的 7860b89。实验组在隔离副本中将其与 tao-optimization 的 655c28e 合并。两个版本用同一条 Fast 补全查询、同一个历史范围快照（66 份文档）、同一 Milvus 与 BM25 索引和本地 MiniLM 重排模型。调用 Fast 使用的直检入口，在固定的 20 条候选上记录完整名次，再按产品配置取前五。

| 版本 | 目标片段召回名次 | 重排后完整名次 | 最终前五 |
| --- | --- | --- | --- |
| 旧检索 + #86 | 第 5，原文已加载 | 第 8 | 未入选 |
| 新检索 + #86 | 第 5，原文已加载 | 第 8 | 未入选 |

新版融合改动未解决该原题，目标仍进入候选但排在输出范围之外。集成副本的 Fast、SearchTool 和 BM25 定向测试为 54 项通过，另有 27 个通过的子测试。排名复测只在本机执行，不调用答案模型。历史范围用来复现候选，未作为当前权限授权结论。自动审批拦截了向当前外部模型发送企业原文的端到端测试。隔离 Web 构建另遇到 Nitro 解析 Node 内置 https 失败，本轮没有新的最终答案或引用验收结果。 [旧版排名](../../.tmp/issue86-tao-retest/rank-baseline-direct.json) · [集成版排名](../../.tmp/issue86-tao-retest/rank-integrated-direct.json) · [回归日志](../../.tmp/issue86-tao-retest/targeted-tests.log) · [构建日志](../../.tmp/issue86-tao-retest/build.log)

同配置换成 CitationChecker 引用编号起始值追问，两版都正确补全功能和文档名。从 20 条候选重排后，两版均将目标原文保留在第 1。这个用例验证重排可执行并保留正确证据，原始 Multi-Query Fusion 用例仍为召回第 5、重排第 8。本轮未调用答案模型。 [旧版对照](../../.tmp/issue86-tao-retest/rank-citation-baseline.json) · [集成版对照](../../.tmp/issue86-tao-retest/rank-citation-integrated.json)

原题进一步对照保持查询、索引与重排模型相同，仅把诊断范围由历史 66 篇收窄到指定文档。广范围下，前五全部来自其他文档，目标得分约 −8.49，低于第五名的 −7.48。目标输入 644 token，重排器截到 512，但保留了 Multi-Query Fusion 词组，不能据此归因于截断。限定到目标文档后，同一片段得分仍为 −8.49，排第 1 并进入最终证据。此结果验证范围是可控的影响因素，未实施产品侧文档过滤，也未执行回答生成。 [局部诊断](../../.tmp/issue86-tao-retest/rank-cause.json)

## 8. 明确文档指代进入 Fast 检索范围

Fast 在补全查询时保留明确指代的标题。企业检索根据当前权限和原来的文档过滤条件求交集，只在标题能唯一匹配时加入文档 ID。工具入口仍重新授权。标题未知、同名文档歧义或主动换题时，沿用原检索范围。此次改动不涉及重排模型和前五规则。

原题旧索引的标题字段存了页号 20283393。原生 Confluence 模式增加同站点精确标题查询，把返回页号限定到已经获准的旧索引候选。此查询只用于标题对应关系，不用连接器权限替代用户权限。共享快照模式用本地可用标题，不依赖 Confluence 查询。 [Confluence CQL 文档](https://developer.atlassian.com/cloud/confluence/advanced-searching-using-cql/) · [原生标题查找](../../agent/agent/service/source_access.py) · [Fast 查询范围](../../agent/agent/chat/fast.py)

61 项 Fast 和来源权限定向回归通过。原题在合并 tao-optimization 的本地复测中，用原测试账号的当前权限及真实 Confluence 标题将范围自动限定到目标文档，随后本机 Milvus 与 MiniLM 将正确原文排到第 1 并返回为候选。没有向外部答案模型发送企业正文，最终带引用回答未复测。 [回归](../../.tmp/issue86-tao-retest/fast-scope-final.log) · [原生标题与权限核对](../../.tmp/issue86-tao-retest/native-title-check.json) · [修复后排名](../../.tmp/issue86-tao-retest/rank-scoped-native.json)

经用户明确授权，仅对《Preliminary Ideas》与当前百炼 qwen4-max 运行真实追问。测试复用原首问作为 Agent 的可信历史。首轮安全检查发现范围尚未确认并终止，未调用模型。带诊断复跑中，Agent 唯一匹配原文、重排第 1，并核实仅该文档进入生成输入，但回答端返回 llm_error。对同模型同端点发送不含企业内容的短探测返回 HTTP 403 insufficient_quota。最终带引用回答及 Web 保存未通过本轮验收。 [在线追问结果](../../.tmp/issue86-tao-retest/online-result.json) · [纯文本额度探测](../../.tmp/issue86-tao-retest/online-provider-probe.log)

应用户要求切换同一百炼工作空间的 qwen4-35b-a3b 后，原始追问走真实 Agent 内部记忆接口，51.52 秒返回成功。Agent 从可信历史解析文档，真实权限核验与本地重排均通过，唯一证据排第 1。答案说明多查询并行及结果融合减少单一表达造成的漏召回，引用指向预期原文片段。本轮验证到 Agent 回包，未测试 Web 保存。 [模型复测结果](../../.tmp/issue86-tao-retest/online-result-qwen35.json)
