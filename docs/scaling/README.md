# 多实例扩展

[返回文档导航](../README.md)

| 文档 | 状态与用途 |
| --- | --- |
| [Redis、多实例与可续传任务规划](redis-multi-instance-plan.md) | 一万名员工同时在线的设计目标与验收拆分 |
| [部署与运行手册](redis-multi-instance-runbook.md) | 开关、PG 迁移、Redis、SSO 网关、独立 Worker、接口与故障处理 |
| [上下文、召回与静态资源缓存](redis-content-cache.md) | 2026-10-23；单用户多轮记录、企业候选、热片段与版本化模板/字典/常量 |
| [2026-10-22 实施与验证记录](redis-multi-instance-implementation-20261022.md) | 功能实现、回归、双实例测试与容量未通过项；一万连接尚未通过 |

生产基础设施尚未确定，按企业内网、共享 PostgreSQL、高可用 Redis 和共享文件挂载实现可选模式。本文不代表汇丰已批准基础设施、身份接入、容量或保留策略。本地运行继续参考[访问与证据运行手册](../access-evidence/access-evidence-runbook.md)。
