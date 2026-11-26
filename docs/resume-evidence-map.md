# TicketFlow 简历描述与项目证据映射

> 对应任务：`J-15`（原则：简历上的每一句话都必须能定位到仓库内的代码、接口、测试或运行证据，不夸大、不虚构未落地的 P2 能力）

| 简历要点（建议表述） | 对应源码 / 接口 | 自动化测试 / 运行证据 |
| --- | --- | --- |
| **主导设计并落地企业 IT 工单全生命周期状态机与分层后端（FastAPI + SQLAlchemy 2.0 + MySQL 8.4）**，覆盖 7 个状态、15 个动作与不可变状态历史/只读审计 | `backend/app/domain/state_machine.py`、`app/services/ticket_workflow.py`、`app/services/audit.py`、`app/api/audit_logs.py` | `tests/test_ticket_illegal_transitions.py`、`tests/test_ticket_lifecycle_e2e.py`、`docs/stage-e-review.md` |
| **设计基于 `token_version` 的短期 JWT 认证与多角色并集 RBAC 体系**，支持首次强制改密作用域隔离，账号停用/改密/重置后旧令牌即时 401 失效，角色变更实时生效 | `app/core/security/tokens.py`、`app/api/deps/auth.py`、`app/services/passwords.py`、`app/services/users.py` | `tests/test_jwt_login.py`、`tests/test_rbac_permissions.py`、`tests/test_token_revocation.py`、`tests/test_auth_lifecycle_e2e.py` |
| **解决高并发建单防重与抢单竞争问题**：通过规范化 JSON SHA-256 摘要 + MySQL 唯一索引实现 `Idempotency-Key` 幂等重放与 409 冲突检测；通过原子条件更新保证多线程并发领取唯一赢家 | `app/domain/idempotency.py`、`app/services/tickets.py`、`app/repositories/tickets.py`（`conditional_update_ticket`） | `tests/test_idempotency.py`、`tests/test_idempotency_concurrency.py`（6 并发）、`tests/test_ticket_claim_concurrency.py`（5 并发） |
| **构建独立同步 Session 的 Celery + Beat 异步 SLA 扫描与邮件提醒链路**，建单固化 SLA 快照不追溯，四列唯一键在 MySQL 层保证并发扫描严格去重，并通过 AST 测试守卫 ASGI/同步边界 | `app/tasks/celery_app.py`、`app/services/sla_scan.py`、`app/models/sla.py`、`app/infrastructure/mail.py` | `tests/test_sla_scan_and_mail.py`、`tests/test_architecture_boundaries.py`、`docs/stage-g-review.md`（Mailpit 实测） |
| **基于 Redis 实现版本号 O(1) 统计缓存失效与原子 Lua 接口限流**，避免 `KEYS *` 阻塞；按来源 IP 与用户 ID 隔离登录/建单/评论限流并返回 `429` + `Retry-After`；结合 MySQL `EXPLAIN` 补齐 4 个复合索引 | `app/infrastructure/redis_client.py`、`app/infrastructure/rate_limiter.py`、`app/services/statistics.py`、`alembic/versions/...9c4d7a1e2f80...` | `tests/test_statistics_and_audit.py`、`tests/test_redis_cache_and_rate_limit.py`、`docs/stage-h-review.md`（7 组 `EXPLAIN` 留证） |
| **实现 Vue 3 + TypeScript + Element Plus 全流程前端与 Docker Compose 全栈交付**，支持运行期 API 配置注入、自动迁移+幂等 Seed 及空卷冷启动/保留卷重启双验证 | `frontend/`（11 页面）、`backend/Dockerfile`、`frontend/Dockerfile`、`compose.yaml`、`app/infrastructure/bootstrap.py` | `vue-tsc --noEmit && vite build`、`docs/stage-i-review.md`、`docs/stage-j-review.md` |

> **诚实边界提醒**：面试中若被问及异步邮件可靠性，明确说明站内通知与业务事务强一致提交，而 `G-18` Outbox 为 P2 延后项，Redis 中断时外部邮件可能延迟或丢失，并可展开讲解 Outbox 表补偿设计方案。
