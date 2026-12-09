# Web / Agent / Toolset 接入契约

2026-11-05：新增显式[轻量检索配置](lightweight-retrieval.md)：SQLite/sqlite-vec +
FTS5、同一 INT8 ONNX 模型生成文档/查询向量、RRF 融合。用户授权服务器关闭神经重排和
MiniCheck 时仍执行原生权限、精确引用绑定和版本/hash 检查；`source_binding_only` 不表示
语义支持已核验。公开 Chat/Reader DTO 不变，默认 Milvus/MiniCheck 配置不变。

2026-10-23：新增可选[数据缓存](../scaling/redis-content-cache.md)，仅缓存原始 Memory、
企业候选、热投影和静态资源 payload。命中后继续当前归属、原生权限、来源版本/hash 检查；
内部 Memory DTO 与普通历史快照政策不变。

2026-10-22：共享模式的 Chat POST 返回 202 持久任务，独立 Worker 经服务端内部入口执行；
浏览器按资源应用游标订阅 SSE，重连不重新提交问题。新增安全执行 header、Redis 会话撤销、
PG fence 与 Research SSE 详见[共享接口/部署契约](../scaling/redis-multi-instance-runbook.md)。
默认本地模式保持原接口；既有 CSRF、所有权、原生来源和版本/hash 门禁继续适用。

2026-10-20 Research 审阅升级为 audit v2：逐句/表格行核验、必答项覆盖、否定结论的
反证检查均形成结构化记录；只有检查数量的旧审阅不能批准新报告。来源权威、生效/
更新时间和替代关系随冻结 Manifest 传入汇总与审阅，不以 hash 有效替代现行权威判断。
Snapshot `team.model_usage` 新增当前任务规划/执行的已知 token 与未知预留账目；同一
Research DB 跨任务、跨重启累计窗口额度，浏览器不能重置。既有生产权限、开发模式
例外、来源版本/hash、审批及精确稿件放行边界不变。详见
[Research 预算](../../agent/docs/research_generation_budget.md)。

2026-10-20：Fact 实现已移除，包括提议、确认、撤销、固定命令召回、API、界面、配置开关和模型上下文。当前会话记忆只包含 Snapshot 与 Tail；Topic 摘要独立保留。历史 Fact 设计与迁移仅供追溯，现存 `memory_facts` 表不再由应用读写，本次不清空运行数据库。Web 与 Agent 必须同步更新；旧 `facts` / `fact_proposals` / `recall` 字段不再属于内部契约。

2026-10-16 检索默认使用本地英文 Cross-Encoder，把 20 个候选重排到 TopK（默认 5）。
重排输入先验证当前权限、来源版本/hash 与原文；权威 chunk 未匹配的旧向量文本不进入模型。
原 score 保留用于既有阈值，rerank_score 单独表示相关性。主命中可附带有独立标识/hash
的原始相邻 chunk，仍经过模型调用前与释放前的来源复核。Reader 对带重复表头等非连续
表格片段，在原有实时权限与整篇版本/hash 校验后，要求当前服务端 source.chunks 中存在
唯一、相同 chunk_id 且文本精确一致的片段；不通过关键词、标题或浏览器提供的片段放行。

2026-10-15 历史浏览策略（用户明确指定）：`GET /api/chats`、`/api/chats/:id`、`/api/chats/favorites`、`/api/topics`、`/api/topics/:id` 及其 documents/dialogues GET 接口只读持久化快照，不调用来源校验服务。继续验证启用用户、私有聊天归属和当前 Topic 成员；来源服务不可用、版本改变或撤权不阻断这些历史快照。主题文档 GET 返回数据库保存的标题/摘要，不承诺为源站当前内容。再次生成答案、Memory 复用、原文 Reader 和 Research 任务接口仍走实时来源校验。本段覆盖下文对应普通浏览路径的旧规则，不提供缓存授权。

2026-10-15 已移除独立视觉模型：不再加载本地 VLM，不提供 `inspect_attachment`
及私有 inspect 接口，也不运行视觉推理子进程。上传图片的文字/表格 OCR 继续由 Pipeline
处理；Fast 原图仍随用户配置的多模态答案请求一次发送。旧数据库 `vision_status`
字段仅作兼容保留，不再运行视觉状态机。

2026-10-15 文档工具收敛：Thinking 在 TopK 证据不足时可用 `find_documents`
列当前可访问的文档目录（可不传 query，offset 分页），再选择文档调用
`get_document(doc_ids=[...])` 一次读取最多 20 篇完整解析文本与引用块。
目录不转换为引用证据；章节浏览和章节内再检索工具、对应私有后端接口及
专用章节向量索引已移除，结构化解析和原文定位继续保留。批量读取前逐篇鉴权，
目录与正文均保留全部来源的当前权限/版本/hash 依赖，回答前继续证据校验。
Fast 不进入此补读循环。

2026-10-15 模式拆分：Fast 和 Thinking 分别由 `agent/chat/fast.py`、
`agent/chat/thinking.py` 执行。Fast 对明确且可唯一定位的多轮指代先做规则补全，再单次直接检索、由程序固定调用工具、按原问题一次生成，
不规划、不扩展、不生成修复、不追加标题或本轮 Memory 压缩；HTTP 也只尝试一次。
`auto` 现在按请求复杂度在 Fast 和 Thinking 之间选择。JSON/SSE 共用同一路由和各自业务流程。
2026-10-19 Thinking 收敛为首轮原问题+工具的统一预算 Agent 循环；Prompt 负责澄清/改写/策略。
绑定后本地 MiniCheck 核验，不通过则在同一循环继续，预算耗尽不释放候选答案。
完整当前契约见 [Fast / Thinking](../../agent/docs/chat_mode_contract.md)。

Fast 图片工具读取已有解析/OCR和授权原图，排除独立视觉模型结果。原图随最终答案请求
一起发送，要求多模态 `ANSWER_FAST_MODEL` 及 `FAST_MODEL_SUPPORTS_IMAGES=true`（默认 false）。
`FAST_CONTEXT_MAX_CHARS` 默认 12000。图片引用/依赖新增 `content_kind=file`，
绑定当前文件 SHA-256 与 evidence version；普通片段默认 `excerpt`。Reader 的文件 URL
携 `expected_hash`/`expected_version`，BFF 与私有文件接口继续复核，旧/未知 lineage 不补信任。

以下早期整合记录保留历史背景；其中 Fast 的多查询、补充读取、生成修复及重试描述已由
上述 2026-10-15 契约替代，历史分数不代表本次真实验收。

Groq GPT-OSS 配置：Fast 使用 `openai/gpt-oss-20b`、`reasoning_effort=low`，
Thinking 使用 `openai/gpt-oss-120b`、`reasoning_effort=high`。
共享客户端将模式转换为 Groq 参数并使用 `max_completion_tokens`，不发送
`enable_thinking`/`thinking_budget`，失败不切换到其他供应商模型。
Thinking 不再使用独立查询规划、意图分类或完整性模型；Fast 维持单次生成与绑定校验。
实际密钥只存放于忽略的环境文件；权限及来源复核边界保持适用。

2026-10-13：保存引用 Reader 复用 `locateEvidenceExcerpt`，兼容反引号和下划线转义等
Markdown 表示差异，避免合法引用打不开；消息归属、当前权限、版本、正文 hash
与释放前复核保持不变，实质正文变化仍拒绝读取。

2026-10-14：Reader 同时匹配表格 Markdown 的 HTML `<br>` 与解析器引用中的换行，
映射回原文位置；保留数字、列顺序及代码中的字面标签校验。完整 Fast 基线先保留
原始两条表格 Reader 409，修复后仅重读已保存引用，单列复测结果。

Fast 企业问答现在先缓冲模型正文，校验引用后再释放 `token`。事实回答必须有
有效的数字引用；全角及组合编号会规范化，未使用引用会移除并重编号，来源的
`evidence_ref` 保留。缺少引用时最多使用同一 Fast 模型及已授权证据修复一次；
仍不通过则 `done.status=QUALITY_VALIDATION_FAILED`，不释放该正文。
因此 Fast 的首个正文 token 延迟包含生成及校验时间。编号校验不能替代事实支持
或答案完整性评测。纯知识库关闭的直接回答沿用原有流式路径。

Fast 保留原问题及最多三个规划子查询，候选数为 10–20；读取前三个命中文档
的相邻片段，短文档最多读取 12 个片段。模型上下文最多 30 条证据、4000 字符
展示正文；表格引用保持原文连续片段，列对应语义来自同一份当前授权原表。

更新：2026-10-12。架构见[访问边界与证据链路](access-evidence-architecture.md)。

Deep Research 默认使用当前用户可访问的全部企业 Confluence 文档，网页不再要求选源。

2026-10-21：新建 Research Plan 使用 `execution_mode=discovery`，并返回 `source_files`
供人工审阅文件目录、初步方向、暂定假设和资源限制。目录规划不再生成强制必答项。
任务、目标、输出约束或预算修改产生新 version，必须重新批准。批准后可根据新线索在
冻结授权目录内调整分工、多轮并行探索；研究子 Agent 交付章节和原子断言，独立综合
子 Agent 撰写整体结论，主 Agent 只协调/组装。Reviewer 按 audit v3 核验原子断言的
语义支持并检查全文漏标、矛盾和范围表述，程序检查位置、来源身份、精确引文及词数。
未通过稿连同可定位建议交给
新修订 Agent，复审通过且主 Agent 最后确认后才释放报告。Snapshot 新增 nullable
`team`，展示 Agent、各稿审阅状态和修改建议；报告新增 `revision/review_status/review_id/
coordinator_approved`。执行期间支持取消。已发布报告不能用旧冲突选择命令绕过复审改写。
断言位置使用 Unicode code points；一个片段可含多个断言，一个断言可绑定多份来源。
前端复用 Thinking 的断言查看与 Reader。Snapshot/Trace 增加章节、探索决定和逐 Agent
运行时账目，已知 usage、未知预留、推理子集与工具次数/耗时分别记录。旧 coordinator
计划保留读取，执行需新建并批准 discovery 计划。
阶段、预算、恢复兼容性见 [discovery architecture](../../agent/docs/research_discovery_architecture.md)。

已批准的 Discovery 任务在汇总或证据审查阶段遇到可识别的传输错误时，所有者可以从 Web 发起一次恢复。同源接口沿用 `resume-review`，继续校验会话和 CSRF。Agent 从已持久化检查点继续，沿用已计费额度和起始时间，并重新检查当前来源授权。

用户 2026-10-19 指定的本地开发例外：Agent 设置 `RESEARCH_DEVELOPMENT_MODE=true`
且 `HOST` 为 loopback 时，启用的已登录用户拥有完整 Research 目录文件的访问权，不做
逐文件本地/原生 ACL 筛选。生产保持 false。身份/归属、BFF 会话/CSRF、来源版本/hash
和复审放行仍校验。旧顺序执行、规则核验、兜底报告及前端可执行 Mock 已删除，
`VITE_RESEARCH_USE_MOCK` 不再生效。旧任务数据保留，执行须新建并批准 harness 计划。
`source_scope.all_documents=true`（省略/空范围同义）由认证服务端转换为显式授权文档列表；
后续 Plan/Manifest/Approval 仍绑定版本/hash，并继续逐次复核原生权限。
Research 提示、计划说明、状态事件、操作确认及引用 Reader 统一为英文；回答正文遵循请求语言。

附件服务按当前产品要求仅负责文件格式/大小校验、解析与上下文返回；病毒扫描功能已移除，开发和生产均不依赖 Defender/ClamAV。`ATTACHMENT_SCANNER`、`ALLOW_FAKE_ATTACHMENT_SCANNER` 和 readiness 的 `scanner_ready` 字段已删除。`/health/ready` 检查服务自身运行状态；新上传直接进入 `parsing`。既有附件身份、Chat/Topic 绑定、有效期与证据版本校验仍适用。

2026-10-15：附件上传和存储 API 改由 Agent 托管。内部基址统一为
`AGENT_BASE_URL/private-files`，原 `/v1/**` 路径及 `ATTACHMENT_INTERNAL_SECRET` 验证保留；
`ATTACHMENT_SERVICE_URL` 不再使用。浏览器仍通过原同源 BFF 路由。
Toolset 的 `parse_attachment_context` 调用 Pipeline 解析、返回字符串 `context` 和 `items`，
Data Persistence 保存包含结构化 `documents` 的快照。个人库后续使用该快照切块与索引。
对话上传由 BFF 注入 `X-Library-KB-ID/Document-ID/Version-ID`（三项必须同时存在），
建立独立私有版本，并返回 `document_id/version_id`；身份和 KB 由服务端会话分配。
解析只执行一次，后续队列复用快照；临时附件删除/过期不删除个人库副本。
Web 后台同步 READY 并执行原活动版本 CAS，不依赖用户打开资料库页面。
Research 的企业来源限制保持有效。
Python 内部工具与 AccessGuard 直接调用 Pipeline/当前存储，避免同步 HTTP 回调同一 Agent
进程造成阻塞。ContextVar allowlist、个人库 HMAC 上下文以及每次使用前的当前版本/权限
校验继续执行；只共享存储/模型句柄，不缓存正向授权。

## 浏览器接口

浏览器只请求同源 Web API。用户来自服务端会话；写请求携带 `useCsrf()` 提供的 header。不要把 Agent Bearer、内部 token、Confluence token 或附件 HMAC 放进 `VITE_*` 配置。

| 接口 | 用途/约束 |
| --- | --- |
| `GET /api/documents`、`GET /api/documents/{docId}` | 当前身份可访问的企业目录/原文，非公开 JSON 文件服务 |
| `POST /api/chats`、`POST /api/chats/{id}` | 服务端创建 Chat；只接收最后一条 user 提问，历史与内部上下文从数据库读取 |
| `GET /api/chats/{id}`、`GET /api/chats/favorites` | 当前角色与来源依赖双重过滤，撤权后不释放旧正文 |
| `GET /api/messages/{id}/evidence/{ref}` | 消息绑定原文 Reader；路径片段必须 `encodeURIComponent`，包括 `:assistant` 和 evidence ref |
| `POST /api/chats/temp-ask` | 临时问答仍创建服务端拥有的会话；返回 `data-temp-chat` 中的真实 chat ID |
| `POST /api/chats/save-standalone` | 提交 `sourceChatId` 和已保存消息 ID；读取服务端原记录，不保存客户端伪造答案 |
| `/api/research/jobs/**` | 同源 Research 代理；GET 当前 ACL，所有写操作检查会话/CSRF |
| `GET /api/research/documents`、`GET /api/research/download?researchId=...` | 授权目录与报告下载；下载响应 private/no-store |
| `POST /api/research/chats`、`POST /api/research/messages` | 保存真实服务端报告与其证据绑定，不信任浏览器报告正文 |

Topic viewer 只读，editor/owner 才能发消息。当前成员关系优先于历史创建者字段；移除成员后不能通过旧 Chat 或附件继续访问。

## 服务端接口

以下访问接口实际前缀为 `/api/access`，要求 Bearer + 可信 `X-User-ID`，响应 `Cache-Control: no-store`：

| 接口 | 输入/输出 |
| --- | --- |
| `POST /api/access/check` | `{doc_ids:[...]}` → `{allowed_doc_ids:[...], denied_doc_ids:[...]}`；最多 200 项 |
| `GET /api/access/documents` | `{documents:[...]}`，包含版本与正文哈希，读取后再次检查目录授权 |
| `GET /api/access/documents/{id}/source` | 可传 `expected_version`、`expected_hash`；版本不符 409，拒绝/缺失 404 |
| `POST /api/internal/chat/retrieval/stream` | Bearer + `X-Agent-Internal-Token`；`InternalChatRequest` 包含 BFF 构造的 Memory、个人库及附件上下文 |

示例（仅在可信后端/测试终端运行）：

```powershell
$headers = @{Authorization="Bearer $env:AGENT_API_KEY"; 'X-User-ID'='accept-alice'}
Invoke-RestMethod "$env:AGENT_BASE_URL/api/access/check" -Method Post -Headers $headers `
  -ContentType application/json -Body '{"doc_ids":["<authorized-doc-id>"]}'
```

Public Chat 需要 Bearer 与显式用户，不接收浏览器提供的 Memory、个人库、附件授权上下文。Public API 不直接暴露在浏览器网络中。

身份字段不要混淆：Public Chat 从受 Bearer 保护的请求体 `user_id` 读取；access 与
Research 使用可信 `X-User-ID`；内部 Chat 同时检查请求体身份和 BFF Memory actor。
这些都是服务端委托接口，不是允许浏览器自行填写 user ID 的登录方式。

## Evidence 协议

```json
{
  "schema_version": "evidence.provenance.v1",
  "complete": true,
  "dependencies": [
    {"source_type":"knowledge","doc_id":"example-doc","version":"1","content_hash":"<body-sha256>"}
  ]
}
```

`dependencies` 支持 `knowledge`、`personal`、`attachment`。个人库还必须绑定 `knowledge_base_id`、`document_id`、`version_id`；附件必须有有效 evidence version/hash。Pydantic 空 optional 字段的 wire 值可能为 `null`，Web 会正规化为空；这不免除各来源必填字段的校验。

SSE 的 `done.evidence_provenance` 与输出 Citations 必须匹配，且全部来源仍有效。
Chat 模型通过真实流式调用产生片段；Agent 每次释放片段前重新校验权限和版本/hash，并发送 `source.evidence_provenance`。
BFF 在该边界重新校验当前身份与来源，才通过临时 `data-answer-preview` 显示后续模型片段；未携带完整证明的旧流保持缓冲。
最终质量修复可通过 `answer` 替换草稿，完成后经过校验、落库与再次来源检查才发布完成的消息。
失败、取消及不足证据不保存草稿；校验失败会清除网页草稿。来源型历史/Memory/引用 Reader 仍只使用已保存的最终消息。
`data-answer-status={status:no_relevant_context,persisted:false}` 只表示未保存的不足证据提示。

Memory 的 Snapshot/Fact/Tail、Topic 摘要须传递相同 lineage；不能用 `complete=true, dependencies=[]` 给已有知识回答洗白。纯用户偏好等不依赖资料的内容可以合法为空依赖。
Chat 属于 Topic 时，Web 先校验当前成员身份与 Topic 摘要的完整来源，再把 `soul_content` 和来源依赖传给 Agent；Agent 在模型调用和回答释放前重查这些依赖。旧版或已撤权的摘要不进入模型上下文。Topic 文档池的 `is_user_uploaded` 列由迁移 0017 添加，运行时 schema reconcile 也会补齐旧库。

## 失败语义

| 状态 | 含义与调用方行为 |
| --- | --- |
| 401 | 没有有效会话或 Agent Bearer；重新认证，不能退回匿名用户 |
| 403 | 当前用户被禁用/角色不足/明确拒绝；不能换用 admin 或源站服务账号 |
| 404 | 不属于该用户或不可访问的资源；不泄露存在性 |
| 409 | 版本/哈希/活动指针改变、批准过期或缺已保存证据绑定；重新读取/研究 |
| 503 | 权限来源/内部凭据/安全导航依赖不可核验；修复依赖，不允许无过滤兜底 |

Chat 中途失败只能产生安全状态提示，不能保存成成功回答。接口状态、来源合法性、引用事实支持和回答覆盖是四个不同验收项目。


### Research inline source Reader (2026-10-09)

Report citation buttons open the existing themed Reader in-page. Research reads use the session-owned BFF `/api/research/jobs/{research_id}/documents/{doc_id}/source` endpoint; frozen job membership, current ACL/native permissions and source version/hash are checked server-side on each read. The UI displays the selected report excerpt/version/hash and the authorized full text; it does not substitute an unrestricted document endpoint or browser authorization context.

Research Evidence and Citation may include `anchor_excerpt`: the text of the exact locator block, independently of the surrounding `excerpt` context. Reader highlights this anchor while still displaying the surrounding context; matching can ignore Markdown code delimiters and whitespace, while preserving substantive tokens and original-body offsets. Precise commit/source locator answers must find the requested fact in this anchor, rather than infer its location from neighboring blocks. Older records without this optional field retain their existing excerpt semantics; they are not backfilled as new verified anchors. Small documents (at most 12 chunks and 6000 body characters) can supply bounded complete context, while the anchor remains the exact original chunk. Every read still checks current native permissions and frozen version/hash.

For G1 factual/comparison requests, including selected scope comparisons, recorded status tables and capability summaries, with at most four explicitly selected documents, the policy allows bounded original reads through the existing guarded ToolExecutor. This expands evidence coverage, not authorization. Calendar comparisons use the document's recorded meeting/report date when unambiguous; the source version/export timestamp remains provenance and is not rewritten to that event date.

For evidence-insufficient entity/count answers, citations support quoted headings from the inspected sources. A missing requested number is expressed as a scope limitation, without pretending an unrelated source positively proves that absent value.
## Adaptive composer (2026-10-13)

Home and chat retain their original capsule for one line. Explicit newlines or text wider than the compact input area move the text above the controls; shortening the text restores the capsule. The compact width calculation remains stable while expanded and observes control and container resizing. A Deep Research badge alone does not expand the composer. Attachments retain their existing expanded tray. Input and request behavior are unchanged. Selection actions anchor the pill's top-left corner 2 pixels right and 2 pixels below the last selected line's bottom-right corner, clamped within the viewport; composer buttons retain their original arrangement.

## Selection conversation UI (2026-10-12)

Selection Q&A uses a separate server-owned temporary conversation. The transport
reuses `tempChatId` for follow-up questions. Successful `data-temp-chat` events
carry `{chatId, messageIds}` containing the persisted user/assistant IDs; Save
sends those IDs with `sourceChatId` to `save-standalone`. Failed requests and
browser-supplied message contents are excluded from the saved copy. The BFF
continues to check ownership and current source lineage before copying messages.

The current JSON selection endpoint requires the Agent's
`PERSISTENT_MEMORY_ENABLED=true`. Its coordinator and confirmed-Fact recall
policy share the same request visibility cutoff. Session Facts remain governed
by their separate feature flag. Selection answers are currently delivered after
the final source checks.

The drawer uses a multiline composer (Enter sends; Shift+Enter adds a line), a
compact expandable quote, and a single short empty-state prompt. Below the desktop
breakpoint it fills the chat panel, preserving the visible composer and close
button. Quick navigation is hidden while this drawer is open.
The selection toolbar appears below the selected text and stays within the
viewport, avoiding the browser's native selection menu above the selection.

## Main chat streaming presentation (2026-10-12)

Transient `data-answer-preview` events carry the server-generated `messageId`.
`phase: 'start'` opens an empty preview, `delta` queues checked provider text,
and `phase: 'complete', text` replaces the queue with the verified final answer.
The completion event is emitted after durable persistence and the existing
current source checks, before the canonical SDK text. A plain `reset: true`
clears previews on failure or insufficient evidence. These transient events
are not persisted as chat messages.

The frontend reveals buffered text on animation frames using Unicode graphemes,
with an adaptive rate and at most four graphemes per frame. It keeps the preview
until both presentation and the canonical message finish, avoiding a sudden
final-answer jump. A repaired final answer removes the differing draft suffix
and discards old queued text. Stop, failure and unmount cancel pending paints;
Stop after verified persistence reveals the remaining saved answer immediately.
Reduced-motion preferences and hidden tabs use instant presentation. Existing
history renders immediately; persisted text and citation/permission checks are
unchanged. The main chat's Fast, Auto and Thinking modes share this presentation.

Recently revealed prose also gains contrast over a 420 ms opacity animation.
Animation birth times belong to each Markdown renderer, so reparsing does not
restart a character's fade. Only up to 96 recent graphemes have wrappers; older
text, citation widgets and highlighted code retain their normal rendering.
The effect inherits the current theme's text color, does not move or blur text,
and is disabled by `prefers-reduced-motion`. Historical messages do not animate
on load.


### 2026-10-20: independent answer and private claim bindings

Fast and Thinking share answer protocol V4: one final model call returns required
`answer` plus private `claims` copied verbatim from its body. Exact spans and body
coverage are checked before release; unsupported extra body text cannot bypass
MiniCheck through a separate answer field. Body layout/order are preserved.
Public ChatResponse/SSE fields and source-native permission/version/hash release
checks remain unchanged. Fast adds no model call; Thinking retains bounded retry
on binding or MiniCheck rejection. See [mode contract](../../agent/docs/chat_mode_contract.md).


### 2026-10-20: clickable assertion display

At the user's request, accepted answer bindings now expose a bounded display-only
`answer_claims` projection, with final-body Unicode character spans and original
quotes linked to existing citation IDs. The full MiniCheck/binding/feedback report
remains private. BFF validates the projection, saves `data-answer-claims` alongside
the answer and releases it only after the existing permission/provenance/durable
release checks. Ordinary saved quote/title browsing follows the 2026-10-15 snapshot
policy; Open source document still uses current message-bound Reader checks.
Fast/Thinking and selection Q&A share the feature. No extra model call, grant cache
or database migration is introduced; old messages have no invented backfill.


### 2026-10-20: natural answers and selective assertion marking (V5)

The user requested natural answers with only their assertions underlined, plus
multi-aspect Markdown bullet formatting in the Prompt. V5 permits nonfactual
presentation prose outside selected claims, removing V4's full-character coverage
constraint. Binding still checks exact body occurrences, nonoverlap, quote/source
identity and citation markers; native source/version/hash release checks remain.
The private report states `claim_completeness=model_selected_not_verified`.
Completeness of factual-claim extraction is a model obligation, not established by
the binding check; MiniCheck grades declared assertions only. Display schema is
unchanged. Full reports/scores/feedback remain private, and Fast adds no model call.


2026-10-20 display simplification: Chat answers with valid assertion bindings hide
the original inline numbered citation controls. Assertions remain clickable for
quote/title/Reader access. This is a rendering change only: saved body text,
citation IDs, source lineage, offsets and native Reader checks are retained.
Historical messages without claim bindings and Research keep existing source controls.
