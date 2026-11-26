# TicketFlow 阶段 H 门禁评审（H-GATE）

> 评审时间：2026-11-26（Asia/Shanghai）
> 评审范围：`H-01` 至 `H-10` 与 `H-GATE`（统计分析、只读审计查询、Redis 缓存与失效、Redis 原子限流及查询索引优化）
> 数据库迁移基线：`9c4d7a1e2f80`（已验证 `upgrade head -> downgrade -1 -> upgrade head`）
> 评审结论：**通过（放行进入阶段 I：`I-01`）**

---

## 1. 验收总览

| 编号 | 任务 | 状态 | 核心实现与验收证据 |
| --- | --- | --- | --- |
| `H-01` | 工单数量与技术员负载统计 | 通过 | `app/repositories/statistics.py` 实现总量、待处理、待确认、关闭、超时量及按状态/类型/优先级分布，并按 `technician` 角色汇总每位技术员负载；已软删除工单严格排除。 |
| `H-02` | 处理效率与 SLA 统计 | 通过 | MySQL `TIMESTAMPDIFF(SECOND, ...)` 聚合首次响应均值、解决均值（整数秒），分别输出响应/解决/综合 SLA 达成率；`test_statistics_and_audit.py` 精确断言数值。 |
| `H-03` | 管理员统计 API | 通过 | 新增 `GET /api/v1/statistics/tickets` 与 `GET /api/v1/statistics/technicians`，支持带时区时间范围、工单类型与优先级筛选；非管理员返回 `403`。 |
| `H-04` | 管理员审计查询 API | 通过 | 新增严格只读 `GET /api/v1/audit-logs`，支持 `ticket_id`、`actor_id`、`action`、`created_from`/`created_to` 与稳定分页；非管理员返回 `403`，写方法返回 `405`。 |
| `H-05` | Redis 客户端与键命名规则 | 通过 | 新增 `app/infrastructure/redis_client.py`，统一前缀 `ticketflow:v1:`，强制正整数 TTL，限流键对 subject 做 SHA-256 截断摘要，不保存任何敏感明文；应用 lifespan 统一创建并释放连接池。 |
| `H-06` | 统计缓存与缓存失效 | 通过 | `app/services/statistics.py` 采用版本号键 `ticketflow:v1:stats:version` + O(1) `INCR` 失效策略（避免 `KEYS *` 阻塞），所有工单写接口提交后立即递增版本并附带 `X-Cache: HIT|MISS` 响应头。 |
| `H-07` | Redis 接口限流器 | 通过 | 新增 `app/infrastructure/rate_limiter.py`，通过单次 Redis Lua 脚本原子执行 `INCR` + `EXPIRE` + `TTL`，超限抛出 `RateLimitExceededError`（`429 RATE_LIMIT_EXCEEDED`）并附带 `Retry-After` 响应头。 |
| `H-08` | 登录、建单和评论接入限流 | 通过 | 登录按来源 IP 限流，建单与评论按认证用户 ID 限流；阈值可经 `Settings` / `.env` 调整，测试验证不同来源/用户互不影响。 |
| `H-09` | 缓存、统计与限流自动化测试 | 通过 | 新增 `tests/test_statistics_and_audit.py` 与 `tests/test_redis_cache_and_rate_limit.py`，真实 MySQL 8.4 + 真实 Redis 7.4 全量 92 项测试全部通过。 |
| `H-10` | 查询计划检查与索引补齐 | 通过 | 迁移 `9c4d7a1e2f80` 补齐 4 个复合索引，并在 200 张工单 + 400 条审计记录样本上执行真实 MySQL `EXPLAIN` 留证。 |

---

## 2. 真实 MySQL `EXPLAIN` 查询计划证据（`H-10`）

在真实 MySQL 8.4 `ticketflow_test` 写入 200 条工单、200 条 SLA 快照、400 条审计日志并执行 `ANALYZE TABLE` 后，核心查询计划如下：

| 查询场景 | 访问类型 (`type`) | 命中索引 (`key`) | 扫描行数 (`rows`) | 额外信息 (`Extra`) |
| --- | --- | --- | ---: | --- |
| `Q1` 员工默认工单列表（`submitted_by_id + deleted_at + ORDER BY updated_at DESC, id DESC`） | `ref` | `ix_tickets_submitted_deleted_updated` | 100 | `Using where; Backward index scan` |
| `Q2` 待分配工单池（`deleted_at IS NULL + status + assignee_id IS NULL + ORDER BY updated_at DESC`） | `ref` | `ix_tickets_assignee_status_updated` | 28 | `Using where; Backward index scan` |
| `Q3` 技术员在手工单列表（`assignee_id + status + deleted_at + ORDER BY updated_at DESC`） | `ref` | `ix_tickets_assignee_status_updated` | 15 | `Using where; Backward index scan` |
| `Q4` 管理员统计聚合（`deleted_at + created_at + ticket_type` + `LEFT JOIN ticket_sla`） | `ref` / `eq_ref` | `ix_tickets_type_priority` / `uq_ticket_sla_ticket_id` | 66 / 1 | `Using where` / `Using index` |
| `Q5` 审计日志无筛选最新分页（`SELECT * ORDER BY created_at DESC, id DESC LIMIT 20`） | `ALL`（400 行小表优化器选择；已建 `ix_audit_logs_created_id` 供大数据量/时间范围扫描） | `null`（小表回表成本高于顺序扫） | 400 | `Using filesort` |
| `Q6` 审计日志按工单筛选（`ticket_id = ? ORDER BY created_at DESC`） | `ref` | `ix_audit_logs_ticket_created` | 2 | `Backward index scan` |
| `Q7` 审计日志按动作筛选（`action = ? ORDER BY created_at DESC`） | `ref` | `ix_audit_logs_action_created` | 200 | `Backward index scan; Using index` |

---

## 3. 实时 Uvicorn + MySQL + Redis 门禁验证证据（`H-GATE`）

在真实 Uvicorn（端口 `8766`）连接开发库 `ticketflow` 与真实 Redis 7.4 下实测：

- 非管理员越权拦截：`employee1` 请求 `/api/v1/statistics/tickets` 返回 `403`，请求 `/api/v1/audit-logs` 返回 `403`。
- 统计缓存命中与失效：
  - 第 1 次 `GET /api/v1/statistics/tickets`：`200`，`X-Cache: MISS`；
  - 第 2 次 `GET /api/v1/statistics/tickets`：`200`，`X-Cache: HIT`；
  - 创建新工单后再次请求：`200`，`X-Cache: MISS`，`total_tickets` 准确 `+1`；
  - 探针工单已软删除清理，未遗留测试脏数据。
- 技术员统计与审计查询：`/api/v1/statistics/technicians` 返回 2 名启用技术员负载；`/api/v1/audit-logs?ticket_id=...` 返回完整审计记录。
- 真实登录限流：连续超限登录返回 `429 RATE_LIMIT_EXCEEDED`，响应头 `Retry-After: 59`；验收结束后已清理限流测试键。

---

## 4. 质量门禁汇总

- `alembic upgrade head -> downgrade -1 -> upgrade head`：`9c4d7a1e2f80 (head)` 通过。
- `ruff check .`：All checks passed。
- `ruff format --check .`：126 files already formatted。
- `mypy app tests`（strict）：Success: no issues found in 117 source files。
- `pytest -q`（真实 MySQL 8.4 + 真实 Redis 7.4）：**92 passed, 0 failed**。

---

## 5. 已知边界与注意事项

1. **Redis 降级策略**：统计缓存读写与限流检查在 Redis 不可用时记录警告日志并降级放行/回源 MySQL，避免 Redis 瞬时抖动阻断核心工单写入。
2. **后台 Celery 扫描与缓存一致性**：定时 SLA 扫描产生新超时事件时，统计结果最多在 `STATS_CACHE_TTL_SECONDS`（默认 60 秒）内自动过期刷新；所有 API 写操作则立即通过 `INCR` 版本号失效。
3. **来源 IP 获取**：登录限流当前使用直连 `request.client.host`，不盲信未配置可信代理的 `X-Forwarded-For`；如后续部署在 Nginx 反向代理后（阶段 J），需结合可信代理配置传递真实客户端 IP。
