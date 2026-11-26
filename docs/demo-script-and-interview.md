# TicketFlow 演示脚本与面试讲解提纲（8–10 分钟）

> 对应任务：`J-14`

---

## 1. 8–10 分钟现场演示流程

| 环节 | 时长 | 操作与展示重点 |
| --- | --- | --- |
| **1. 一键启动与架构开场** | 1 分钟 | 展示 `docker compose ps`（8 个服务全部健康/完成），打开 `http://127.0.0.1:3000`、`/docs` 与 Mailpit `http://127.0.0.1:8025`。 |
| **2. 员工提交与幂等防重** | 1.5 分钟 | 登录 `employee1`，提交故障工单；在 Swagger/HTTP Client 用同一 `Idempotency-Key` 重放展示 `Idempotency-Replayed: true` 同 ID 返回，改内容展示 `409 BUSINESS_CONFLICT`。 |
| **3. 权限隔离与旧 JWT 失效** | 1.5 分钟 | 展示 `employee2` 访问他人详情返回 `404`；在管理员账号页停用账号或重置密码，立即用旧 JWT 调接口返回 `401`（`token_version` 校验生效）。 |
| **4. 分配 → 处理 → 备注隔离 → 解决 → 重开 → 关闭** | 2 分钟 | `admin` 分配工单 → `tech1` 收到站内通知、开始处理、写内部备注 + 公开回复、标记解决 → `employee1` 核实内部备注不可见，先填原因重开，再最终确认关闭，展示完整状态时间线。 |
| **5. 并发领取与 MySQL 一致性** | 1 分钟 | 在终端运行 `pytest tests/test_ticket_claim_concurrency.py tests/test_idempotency_concurrency.py`，展示真实 MySQL 5 并发抢单仅 1 赢家、6 并发建单仅 1 条工单。 |
| **6. SLA 去重与 Mailpit 真实邮件** | 1.5 分钟 | 展示工单固化 SLA 快照，触发 Celery SLA 扫描连续两次，展示数据库唯一键去重（`events_created=1 -> duplicates_skipped=1`）及 Mailpit 收到的 1 封告警邮件。 |
| **7. 统计缓存、限流与只读审计** | 1 分钟 | 打开管理员统计页查看 `X-Cache: MISS -> HIT` 与建单后版本号 O(1) 失效；查看只读审计日志与 429 `Retry-After` 测试证据。 |

---

## 2. 高频面试追问与回答要点

### Q1：为什么 FastAPI 和 Celery 不共用同一个 SQLAlchemy Engine / Session？
- FastAPI 运行在 ASGI 事件循环中，使用 `mysql+asyncmy` 的 `AsyncEngine` 与请求级 `AsyncSession`；
- Celery Worker 在同步进程/线程模型下执行任务，使用 `mysql+pymysql` 的独立 `SyncEngine` 与任务级同步 `Session`；
- 在代码层通过 `backend/tests/test_architecture_boundaries.py` 的 AST 静态测试强制禁止 `app/tasks/*` 导入 `fastapi`、`starlette`、`sqlalchemy.ext.asyncio` 或 `app.infrastructure.database`，从工程上杜绝事件循环冲突和连接池污染。

### Q2：JWT 是无状态的，怎么做到账号停用或改密后旧令牌立即失效？
- JWT 载荷只放 `sub`、`ver`（签发时的 `token_version`）、`scope`（`api` / `password_change`），**不放可信角色列表**；
- 每次认证回查数据库用户的 `is_active`、`token_version` 和实时角色关联；
- 停用、用户改密或管理员重置密码都会在事务内递增 `token_version`，因此旧 JWT 下一次请求立即被 401 拒绝；且重新启用账号时不会回退 `token_version`，确保停用前旧令牌永久不可恢复。

### Q3：如何保证并发抢单和重复提交工单不产生脏数据？
- **并发领取**：使用单条 MySQL 原子条件更新 `UPDATE tickets SET assignee_id=?, status='assigned' WHERE id=? AND deleted_at IS NULL AND status='pending_acceptance' AND assignee_id IS NULL`，依据 `rowcount == 1` 判断唯一赢家，竞争失败方直接回滚并返回 `409`。
- **幂等创建**：在 `idempotency_records` 建立 `(user_id, idempotency_key)` 唯一约束，对规范化 JSON 计算 SHA-256 摘要，工单、状态历史、审计、SLA 快照与幂等记录同事务提交；并发竞争捕获 `IntegrityError` 回查赢家记录，同摘要重放返回 `Idempotency-Replayed: true`，异摘要返回 `409`。

### Q4：SLA 扫描怎么防止重复发提醒邮件？修改 SLA 规则会影响老工单吗？
- 创建工单时将当前启用的 `sla_rules` 快照固化到 `ticket_sla`（`response_due_at`、`resolution_due_at`、`warning_before_minutes`），后续修改规则或调整优先级不回溯已有工单。
- 定时扫描向 `sla_events` 插入记录，依靠四列唯一约束 `(ticket_id, sla_type, event_type, deadline_at)` 在 MySQL 层保证并发扫描仅创建一个事件并仅发一次邮件；且发信在事务外执行，SMTP 失败不会回滚业务事务。

### Q5：统计缓存怎么失效？为什么不用 `KEYS *` 删缓存？
- 采用 **版本号键** `ticketflow:v1:stats:version`：查询缓存键格式为 `ticketflow:v1:stats:tickets:v{version}:{filter_hash}`（带 60s TTL）。
- 工单发生写变更提交后，只需执行一次 O(1) 的 `INCR ticketflow:v1:stats:version`，所有筛选组合的统计缓存瞬间失效，旧键依赖 TTL 自动过期，完全避免阻塞 Redis 的 `KEYS *`。

### Q6：当前系统有哪些诚实边界与可演进点？
- `G-18` 事务 Outbox 属于 P2 延后项：目前站内通知随业务事务强一致提交，但异步邮件在事务提交后经 Redis Broker 投递，若 Redis 中断可能出现异步邮件延迟或丢失；下一步演进会引入 `outbox_events` 表 + 定时补偿中继。
- 限流采用单 Lua 脚本固定窗口，可平滑升级为滑动窗口或令牌桶。
