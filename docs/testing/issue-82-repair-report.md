# Issue #82 修复说明与验收报告

**2026 年 12 月 7 日 · 本地实现完成，原始 180 词双文档题已通过真实模型端到端验收。** 百炼 kimi-k3.1-pro 生成了 179 词正式报告，独立审查通过，Web 成功取回报告和两条原文。企业来源、生产部署和多模型重复稳定性还有各自的验收项。GitHub Issue 在本次查阅时仍为 Open。 [Issue #82](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/issues/82) · [实际发布的本地报告](http://127.0.0.1:3122/research/research-e894b936fecd4f9ab1438574ae0178b6)

## 1. 修复前后架构图对比

**旧版已经用 LangGraph 编排主流程。新版保留 Planner、Dispatcher、Worker 和 LangGraph 主图，把每个研究方向也改为由独立的 LangGraph 子图实例执行。** 旧版的研究方向在协调器的 Python 循环里读取资料并交章稿。新版的研究方向并行交付有原文支持的发现，再由主图统一写报告。 [旧版运行时](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/36921819cedc160a7c315b5e1353cbbcd8296720/agent/deep_research/team_runtime.py) · [新版运行时](../../agent/deep_research/execution.py)

### 1.1 修复前 · LangGraph 主图 + 协调器内部的研究循环

~~~mermaid
flowchart TB
    WEB["Web · 提交问题、查看和批准计划、读取报告"]
    API["Agent API / Control Plane · 任务、审批和状态"]
    PL["Planner · 根据问题及来源目录拟定计划"]
    JOB[("任务存储 · 计划、批准状态和研究产物")]
    WORKER["Worker · 运行后台任务"]
    DISPATCH["Dispatcher · 扫描待规划、已批准和中断的任务"]
    RT["ResearchRuntimeService · 单一路径进入旧运行时"]
    TOOL["来源工具 · 搜索和读取获准文档"]

    WEB <-->|"HTTP"| API
    API <-->|"写入任务、计划和审批状态"| JOB
    WORKER --> DISPATCH
    JOB --> DISPATCH
    DISPATCH -->|"待规划"| API
    API <-->|"生成计划"| PL
    DISPATCH -->|"已批准或需恢复"| RT

    subgraph MAIN["旧 ResearchTeamRuntime · LangGraph 主图"]
      D["准备"]
      subgraph EXP["探索节点 · DiscoveryCoordinator"]
        POOL["线程池 · 并行运行子任务"]
        LOOP["各方向的 Python 循环 · 搜索、读取、写章"]
        SUBMIT["故障 · 平铺章稿未被识别，或证据绑定失败"]
        POOL --> LOOP --> SUBMIT
      end
      C["故障 · 汇总已有章稿，可能无合格章稿或缺章"]
      R["独立审查 · 回包或耗时问题"]
      PATCH["局部修订"]
      PUB["最终检查与发布"]
      D --> POOL
      SUBMIT -->|"合格章稿"| C --> R
      R -->|"需修改"| PATCH --> R
      R -->|"通过"| PUB
    end
    RT --> D
    LOOP <-->|"故障 · 定位格式失配"| TOOL
    PUB --> JOB
    classDef fault fill:#ffe4e6,stroke:#be123c,color:#4c0519
    class SUBMIT,C,R fault
~~~

- **Planner 在研究开始前工作。** 它生成计划和研究方向，Control Plane 保存计划并等待审批。Planner 完成只代表任务有了可执行的计划。
- **Worker 负责运行，Dispatcher 决定运行哪条任务。** 待规划任务转给 Control Plane 和 Planner，已批准或中断的任务进入研究运行时。实测中，这层调度已经能正常把任务送到研究阶段。
- **LangGraph 主图已控制研究阶段的顺序。** 旧探索节点把研究交给 DiscoveryCoordinator，由线程池执行各方向的 Python 循环。子任务读取资料后必须自己写章、标记声明和引用，再交给协调员。Issue #82 的主要故障发生在这次交接，合格章稿不足就会阻断下游汇总。 [旧版应用装配](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/36921819cedc160a7c315b5e1353cbbcd8296720/agent/deep_research/execution.py) · [旧版协调器](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/blob/36921819cedc160a7c315b5e1353cbbcd8296720/agent/deep_research/discovery.py)

### 1.2 修复后 · LangGraph 主图 + 并行的研究方向子图

~~~mermaid
flowchart TB
    WEB["Web · 提交、审批、查看进度和报告"]
    API["Agent API / Control Plane · 任务和审批"]
    PL["Planner · 生成研究方向与计划"]
    WORKER["Worker · 运行后台任务"]
    DISPATCH["Dispatcher · 挑选规划、执行或恢复任务"]
    RT["ResearchRuntimeService · 按任务版本选择 v3 或旧运行时"]
    TOOL["共享来源工具 · 授权搜索、原文和版本复核"]
    MODEL["模型客户端 · 角色调用、提供方参数及用量"]
    JOB[("持久化 · 任务、计划、来源清单、检查点")]
    FIND[("持久化 · 各方向发现、原文和缺口")]
    REPORT[("持久化 · 草稿、审查、已发布报告")]

    WEB <--> API
    API <--> PL
    API <--> JOB
    WORKER --> DISPATCH
    JOB --> DISPATCH
    DISPATCH -->|"待规划"| API
    DISPATCH -->|"获批执行或恢复"| RT

    subgraph MAIN["新版 ResearchTeamRuntime · LangGraph 主图"]
      PREP["准备并校验已批准计划"]
      EXP["探索节点 · DiscoveryDraftCoordinator"]
      WRITE["编辑 · 汇合发现，统一写作和装配"]
      REVIEW["审查 · 声明批审，再查全文"]
      FIX["修订 · 局部改文或重绑引文"]
      RELEASE["最终检查与事务发布"]
      PREP --> EXP
      WRITE --> REVIEW
      REVIEW -->|"有需修改的内容"| FIX --> REVIEW
      REVIEW -->|"同稿通过"| RELEASE
    end
    subgraph CHILD["探索节点内部 · 并行运行研究方向子图"]
      A["方向 A · 独立 LangGraph 子图实例"]
      B["方向 B · 独立 LangGraph 子图实例"]
    end
    RT --> PREP
    EXP --> A
    EXP --> B
    A --> FIND
    B --> FIND
    A <-.-> TOOL
    B <-.-> TOOL
    FIND --> WRITE
    PREP -.-> JOB
    REVIEW <-.-> REPORT
    RELEASE --> REPORT --> API
    RELEASE -.-> TOOL
    PL -.-> MODEL
    A -.-> MODEL
    B -.-> MODEL
    WRITE -.-> MODEL
    REVIEW -.-> MODEL
    FIX -.-> MODEL
~~~

| 模块 | 修复前 | 修复后 |
| --- | --- | --- |
| **Planner（计划器）** | 根据问题和来源目录给出子任务 | 仍在主图执行前生成计划。它安排研究方向，审批后才开始读取原文 |
| **Dispatcher（任务分派器）与 Worker（后台执行进程）** | 找到待处理任务，由 Worker 驱动执行或恢复 | 职责延续。运行服务按任务保存的版本选择旧流程或 v3，恢复时仍走该任务的版本 |
| **LangGraph 主图** | 管理准备、探索、汇总、审查、修订及发布顺序 | 继续管理阶段和恢复点。探索产物从章稿改为发现，写作在汇合后统一进行 |
| **研究方向** | 在探索节点内由线程池调用 Python 研究循环，各方向自行写章 | 线程池仍负责并行。每个方向在各自的 LangGraph 子图实例中运行，交付发现、原文及缺口。当前子图内部是一个研究节点，节点内仍用 Python 驱动搜索、读取和交卷 |
| **编辑与审核** | 汇合子任务章稿、补写，再审查 | 编辑用各方向的发现统一写作，审查作声明校对和全文检查。局部修订完成后重新送审 |
| **共享工具与存储** | 提供来源搜索、读取、任务数据和主图检查点 | 继续复用相同的服务边界。已验收的发现、草稿及审查结果可持久保存，恢复优先使用已完成的内容 |

举例来说，Aurora 与 Birch 的 180 词对照题，**Planner** 先给出研究方向，**Dispatcher 和 Worker** 在审批后启动主图，**探索子图** 分头读两篇资料并汇合发现。**编辑**把关键条件写进同一份报告，**审查**核对 7 条声明和整篇报告，**发布检查**确认当前报告可以放行。实际报告为 179 词，两篇原文均可打开。 [Planner](../../agent/deep_research/planner.py) · [Dispatcher](../../agent/deep_research/dispatcher.py) · [独立 Worker](../../agent/cluster_worker.py) · [新版探索子图和编辑](../../agent/deep_research/discovery_v3.py) · [主图](../../agent/deep_research/team_runtime.py) · [本地报告](http://127.0.0.1:3122/research/research-e894b936fecd4f9ab1438574ae0178b6)

## 2. 新旧架构与功能对比

| 对比项 | Issue #82 原架构 | 当前 Discovery v3 | 实际变化 |
| --- | --- | --- | --- |
| 研究任务的产物 | 每个子任务既读取来源，也生成带声明的章节 | 每个方向交付发现、适用条件、原文引文和未核实项 | 一个方向可以只提供证据。跨来源的答案由编辑统一生成 |
| 模型与程序的职责 | 模型同时决定动作、章节形状和正文定位 | 程序规定交付目标、章节、版本和字数，模型填当前目标的内容 | 已知身份和位置从程序数据派生，减少模型反复输出同一信息 |
| 原文定位 | 模型填写读工具定位符，正文和声明还要逐字对齐 | 入口校验定位符，模型可提交唯一逐字原句，由程序计算位置并绑定 | 分开检查原文位置、引文与正文位置 |
| 汇总写作 | 汇总已有章稿，并补摘要和局限。历史模板曾把分析章示例混入汇总 | 从已验证发现生成指定章节。60 词以内使用单次写作 | 180 词原题走三节写作，每节单独验收 |
| 审查与修订 | 已有独立审查和发布门禁。模型回包中，逐条结论、覆盖和证据绑定容易混在一起 | 逐条或分批审查声明，再审全文。问题指向具体段落和声明，修订后复审 | 模型可以判定内容，程序核对每条结果和引用是否属于当前稿 |
| 失败恢复与收尾 | 检查点可恢复部分状态，局部格式错误仍可能带来整章重做 | 保存通过校验的目标，重启优先重放。区分传输、格式、预算和内容故障 | 耗尽预算时仍保留可复核原文与未核实方向。有条件时发布通过审查的部分报告 |
| 发布和访问 | 已有计划审批、来源核查和审查后发布 | 继续使用现有门禁，结合当前稿哈希、来源版本和事务发布 | 报告和引用读取仍有权限校验 |

**参考 GPT Researcher 的部分**是多任务 LangGraph 示例中的并行子图、主图汇合以及审查、修订、复审循环。GPT Researcher 示例以章稿汇合。本项目的子图以证据绑定的发现汇合，用户先审批范围，发布应用本项目的证据与权限规则。 [GPT Researcher 编辑器与子图](https://github.com/assafelovic/gpt-researcher/blob/master/multi_agents/agents/editor.py) · [设计计划](research-protocol-redesign-plan.md)

## 3. 原来到底出了什么问题

Issue 描述的直接故障是，模型返回了平铺的章节，程序只在动作是 finish 时提取 chapter。目录、计划、审批和部分读取已成功，错误集中在**交卷入口**，没有有效章节时，汇总以 research_no_supported_chapters 终止。Issue 记录的全库测试为 0/5 个子任务交卷，40 次决策中 32 次缺外层。单文档为 0/1，8 次中 6 次缺外层。 [Issue #82 原始记录](https://github.com/SCUT-Elite-Camp/AI-QA-Assistant/issues/82)

| 故障点 | 进一步调查的证据 | 对最终报告的影响 |
| --- | --- | --- |
| P1 读工具定位 | 模型曾把 locator 返回为对象，入口转成字符串后匹配块失败。改用合法行范围后读取成功 | 浪费工具和模型调用，模型可能始终没看到目标原文 |
| P2 交卷外层 | 平铺字段没有 action 和 chapter，交卷分支没有执行 | 能写出章节，却无法提交给主图 |
| P3 正文与证据绑定 | 后续真实任务 14 次交卷都有正确外壳，仍有 13 次校验失败。其中 9 次先报正文锚点，2 次缺原文绑定，2 次引用了无效发现 ID | 修好外层后仍可能整章退回。同义改写、正文加粗等都会影响原样定位 |
| P4 汇总模板 | 实测只返回 analysis，缺 summary 和 limitations。历史提示同时展示了分析章示例 | 即便已有合格子任务，仍可能停在生成报告之前 |
| P5 审查交付和时间 | 后续迭代遇到缺字段、数组形状、引文与审查目标不匹配。曾有 26 条声明的草稿，串行发起 25 次审查调用后触发任务期限 | 没有有效的独立审查结果就不能发布。回包校验和总耗时都需要处理 |

P1–P4 的证据来自 Issue 初始记录及真实回放。P5 是后续推进到更深节点发现的缺口。另有百炼免费额度耗尽、共享窗口耗尽和代理无响应等运行失败，需要同代码故障分别记录。 [旧架构根因回放](issue-82-research-root-cause.md) · [阶段四历次验收](research-protocol-stage4-acceptance.md)

## 4. 状态机对比

### 4.1 修复前

红色状态及分支说明问题在哪个节点发生，以及为什么错误有时显示在下游的汇总阶段。

~~~mermaid
stateDiagram-v2
    [*] --> PlanOld
    state "计划与审批" as PlanOld
    state "P1 读取失败或定位错误" as ReadOld
    state "P2/P3 子任务交章节与绑定" as DeliverOld
    state "P4 汇总待审稿" as ComposeOld
    state "P5 独立审查" as AuditOld
    state "局部修订" as RepairOld
    state "已发布" as PublishedOld
    state "失败并记录阶段" as FailedOld
    PlanOld --> ReadOld: 审批通过
    ReadOld --> ReadOld: 定位格式错误后再读
    ReadOld --> DeliverOld: 读到原文
    DeliverOld --> ReadOld: 外层或绑定失败后重试
    DeliverOld --> ComposeOld: 有合格章节
    DeliverOld --> FailedOld: 交卷耗尽且无合格章节
    ComposeOld --> FailedOld: 错章或缺章
    ComposeOld --> AuditOld: 草稿完成
    AuditOld --> FailedOld: 审查交付或预算失败
    AuditOld --> RepairOld: 发现质量问题
    RepairOld --> AuditOld: 新稿复审
    AuditOld --> PublishedOld: 审查及最终门禁通过
    PublishedOld --> [*]
    FailedOld --> [*]
    classDef fault fill:#ffe4e6,stroke:#be123c,color:#4c0519
    class ReadOld,DeliverOld,ComposeOld,AuditOld fault
~~~

### 4.2 修复后

同一交付目标在有限次数内纠正。局部修订产生新稿，发布检查必须匹配该稿。预算提示、原文摘要进度和正式发布状态各自可区分。

~~~mermaid
stateDiagram-v2
    [*] --> Planning
    state "规划并等待审批" as Planning
    state "并行取证与发现交付" as Exploring
    state "按目标写作并冻结草稿" as Writing
    state "逐条或批审" as Atomic
    state "全文独立审查" as Whole
    state "仅修被指出的内容" as Repair
    state "同稿和来源复核" as Gate
    state "完整或部分报告已发布" as Published
    state "失败 · 保留已核实进度" as Stopped
    Planning --> Exploring: 审批及最低预算通过
    Planning --> Stopped: 规划失败或额度不足
    Exploring --> Exploring: 定向纠正当前动作或交付
    Exploring --> Writing: 探索完成或带缺口收尾
    Exploring --> Stopped: 无可用发现或硬限制
    Writing --> Writing: 定向纠正当前写作目标
    Writing --> Atomic: 草稿冻结
    Atomic --> Whole: 每条声明都有独立审查结果
    Whole --> Repair: 有可定位的质量问题
    Repair --> Atomic: 修订稿重新送审
    Whole --> Gate: 全文三项检查通过
    Gate --> Published: 同稿、授权、版本与事务通过
    Writing --> Stopped: 合法草稿无法完成
    Atomic --> Stopped: 审查无法继续
    Whole --> Stopped: 全文审查无法继续
    Repair --> Stopped: 修订失败或到达上限
    Gate --> Stopped: 来源变化或任务状态失效
    Published --> [*]
    Stopped --> [*]
~~~

符合条件的汇总、审查或修订失败可经 Web 恢复一次，从原检查点重放已保存交付。恢复遵守原时间、额度和授权。取消可终止在途工作，发布事务再次校验任务仍可发布。 [研究运行图](../../agent/deep_research/team_runtime.py) · [恢复契约](../../agent/docs/API_CONTRACT.md)

## 5. 原架构已经修了什么

这些是对旧链路做的就地修复。旧版本任务继续按创建时的协议执行，便于读旧任务和对照回归。

| 旧架构组件 | 已实施的修复 |
| --- | --- |
| 计划与协调 | 让单文档多要点尽量归并，减少范围重叠。新增对错误动作与追加决策的定位反馈 |
| 子任务交卷 | 对完整且无冲突动作的平铺章节安全补外层。段落编号定位优先，旧精确文本定位仍可读取 |
| 读工具与证据 | 明确文档 ID 和定位符，兼容无歧义的结构化行范围，非法格式和越界分别报错。保留来源、原句和版本校验 |
| 汇总 | 为摘要和局限使用目标专属模板，检测错章、缺章及分析回显，限次补试并保留已接受产物 |
| 审查、修订与发布 | 加入单条审核示例和字段路径反馈，分开逐条与全文审核，约束允许修订的段落并执行同稿事务发布 |

[原架构实施及历次测试](issue-82-research-root-cause.md) · [旧版探索与审查](../../agent/deep_research/discovery.py) · [章节绑定](../../agent/deep_research/chapters.py)

## 6. 新版功能组件与实际流程

| 顺序与功能组件 | 输入、输出及错误处理 | 原题的实际过程 |
| --- | --- | --- |
| 1. Web 创建与审批 | 页面提取明确的字数限制，提交问题和范围。Agent 持久化计划与来源清单，审批绑定版本与来源哈希。共享额度太低时给出明确拒绝 | 原始问题和 180 词限制入库，计划获批后才开始取证 |
| 2. 研究方向和源工具 | 输入批准的方向和来源，输出已经读取的原文片段、逐字引文、适用条件和缺口。歧义或跨范围引用无法形成证据 | 两篇合成文档被读取，发现绑定到各自的逐字原文 |
| 3. 写作与装配 | 编辑获得已校验的发现。程序确定章节和字数，计算正文位置和引用编号，冻结为带哈希的草稿 | 三次写作得到 179 词，包含两来源、7 条需审声明 |
| 4. 独立审查 | 多于四条待审声明时每批最多四条，每条必须返回独立结论和本条引文。之后全文分别检查问题覆盖、事实范围与关键条件 | 两次声明批审、一次全文审查。7 条声明和 3 个全文检查项全部通过 |
| 5. 局部修订与复审 | 内容应改时仅改被指出的段落。正文正确但原引文不足时可重新绑定已验证引文。变更后的稿件重新审查 | 成功任务首稿通过。本轮没有触发修订，真实修订另有已验收案例 |
| 6. 发布与引用 | 发布前复核稿件哈希、独立审查、源权限与版本，并事务保存报告。读取正文和原文仍走各自权限入口 | 任务为 completed，报告为 complete，审查为 passed。Web 报告和两条原文均返回 200 |
| 7. 预算、记录和恢复 | Agent 从 SQLite 持久化计划、证据、草稿、检查点及用量。探索为收尾留额，低额度按需缩小请求。不能继续时返回阶段和可展示的已核实原文 | 本次成功轮未触发恢复。原题的历史轮验证过共享限额拦截和从审核检查点续跑 |

主要入口见 [Web 创建任务](../../frontend/src/composables/useResearchLaunch.ts)、[控制面](../../agent/deep_research/service.py)、[V3 取证、写作和审查](../../agent/deep_research/discovery_v3.py)、[V3 交付契约](../../agent/deep_research/contracts_v3.py)、[预算与传输](../../agent/deep_research/model_budget.py) 和 [Agent 路由](../../agent/agent/api/research_routes.py)。

### 用同一道题复验

本机需要启动 Web 和 Agent，使用项目 Conda 环境 D:/miniconda3/envs/htc_qa。标准环境可在 Agent 与执行进程设置 RESEARCH_DISCOVERY_V3_ENABLED=true，使新建任务选择 v3。隔离测试通过运行时选项启用 v3，使用本机开发账号、两篇合成来源和受控模型连接。配置和原文由服务端持有。 [隔离运行说明](research-protocol-stage4-acceptance.md) · [项目运行手册](../access-evidence/access-evidence-runbook.md)

在本地页面新建 Deep Research，提交以下问题并批准计划。等任务完成后打开报告、检查两条引用和下面的关键限定。

> Compare when Aurora and Birch preserve or change the original query. Include all prerequisites and limitations, cite both documents, and keep the report within 180 words.

Aurora 保留原查询，有唯一无歧义展开时才添加别名，且不支持多语言展开。Birch 先用原查询，只有首次无结果且拼写更正已验证时才用更正后的查询，最多重试一次。

## 7. 测试结果与每个环节是否正常

| 环节 | 本地模拟及真实结果 | 判定 |
| --- | --- | --- |
| Web 会话、创建、版本、审批 | 本地回归覆盖会话与版本路径。真实原题按 v3 创建并批准，字数上限为 180 | 本次通过 |
| 读工具与子任务交卷 | 回归覆盖歧义引文、伪造引用与非法定位。真实原题成功取证两份并交付发现 | 本次通过 |
| 写作与字数 | 已验证短题一次写作和原题三节写作。原题正文 179 词，未超过配置上限 | 本次通过，章节仍有重复表述 |
| 批审与全文审查 | 回归覆盖缺项、重复和跨条证据。真实原题共 7 条声明，每条通过，全文的问题覆盖、事实范围和条件保留均通过 | 本次通过 |
| 局部修订、重绑与恢复 | 离线覆盖局部修订、换引文、截断续写、断点恢复。历史 glm-5.4 短题真实完成一次修订后发布。原题此次首稿通过 | 本地及另题通过，本次原题未触发 |
| 最终检查、发布、读取 | 原题报告完整，最终放行通过。登录后报告与两条原文路径均返回 200 | 本次通过 |
| 预算和异常收尾 | 离线覆盖共享额度耗尽前拦截、收尾预留、有据部分报告、未完成摘要。历史真实失败保留准确阶段记录 | 已验证受控场景，各模型网络稳定性仍待验证 |
| 本地文档目录 | 隔离夹具缺少 list_documents，独立目录接口返回 500。两条引用的原文接口正常 | 该辅助接口未通过 |
| 企业源、批量重现和部署 | 本轮数据是两篇合成文档，使用本地隔离环境。尚未以当前版本对授权企业源完成同口径验收，也未证明多个模型或多次重复运行均稳定 | 待验收 |

本轮真实原题使用百炼 kimi-k3.1-pro，共 11 次调用，消耗 5,566 个生成 token，其中规划 2 次、取证 3 次、写作 3 次、审查 3 次。接入后的定向离线回归为 **85 项通过**。阶段记录中的 Agent 全量 821 通过和 Web 314 通过来自更早的快照，后续修复主要按受影响范围复验。 [成功报告](http://127.0.0.1:3122/research/research-e894b936fecd4f9ab1438574ae0178b6) · [最新定向回归](../../.tmp/research-v3-kimi-bailian.log) · [历史全量和失败记录](research-protocol-stage4-acceptance.md)

**验收结论**：Issue #82 所描述的交卷到发布阻断已在本地真实模型、原始双来源题上跑通。代码和现有记录支持交付说明。生产部署、企业来源及 GitHub 关闭仍各自需要对应的验收或操作。
