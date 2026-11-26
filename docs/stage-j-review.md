# TicketFlow 阶段 J 最终门禁与 v1.0.0 交付评审（J-GATE）

> 评审时间：2026-11-26（Asia/Shanghai）
> 评审范围：`J-01` 至 `J-17` 与 `J-GATE`（生产镜像、全栈 Compose、空卷冷启动、保留卷重启持久化、全量测试与并发回归、安全/日志/性能终检、文档交付与 `v1.0.0` 标签）
> 数据库迁移基线：`9c4d7a1e2f80 (head)`（12 张业务表）
> 评审结论：**通过 — TicketFlow `v1.0.0` 正式达成全部必做验收标准（`127 / 128`，仅 P2 `G-18` 按规则延后）**

---

## 1. 两份独立容器验收证据（不可互相替代）

### 1.1 独立空 MySQL 卷一键冷启动（`J-05`）

- 执行方式：使用独立 Compose 项目名 `-p ticketflow-coldstart-test`、全新空卷 `MYSQL_VOLUME_NAME=ticketflow_coldstart_tmp_vol` 与独立端口（`3308 / 6380 / 1026 / 8026 / 8768 / 8088`），不接触日常卷 `ticketflow_mysql_data`。
- 实测结果：
  - `docker compose -p ticketflow-coldstart-test up -d --wait` 退出码 `0`，`mysql`、`redis`、`mailpit`、`api`、`worker`、`beat`、`frontend` 全部进入 `healthy`，`migrate` 自动从空库执行 7 个迁移升级至 `9c4d7a1e2f80` 并完成初始化（`users_created=5, sla_rules_created=12`）。
  - 二次执行 `docker compose -p ticketflow-coldstart-test run --rm migrate` 输出 `users_created=0, users_existing=5, sla_rules_created=0`，确认零重复数据（`J-04`）。
  - 探针验收：`COLDSTART_OK: web=200 health=200 admin_token=281 emp_token=281`。
  - 验收完成后执行 `docker compose -p ticketflow-coldstart-test down -v` 清理临时卷，`docker volume ls` 确认日常卷 `ticketflow_mysql_data` 完好保留。

### 1.2 保留原卷停启持久化（`J-06`）

- 执行方式：在日常项目 `-p ticketflow` 下执行 `demo_data --reset` 生成覆盖 7 种状态的 7 张演示工单，经 `http://127.0.0.1:3000` 创建工单 `#8`、分配给 `tech1`、写入公开回复并生成通知和审计；随后执行 `docker compose -p ticketflow down`（**不带 `-v`**）再 `docker compose -p ticketflow up -d --wait`。
- 实测结果：
  - 重启后全部 8 个服务恢复 `healthy` / `Exited(0)`；
  - 复查结果：`J06_PERSIST_OK: ticket_id=8 status=assigned comments=1 tech_notifs=2 audits=3 mailpit_msgs=4`，账号、工单、评论、通知与审计完整留存。

---

## 2. 全栈 Compose 浏览器端到端与 Mailpit 邮件验收（`J-08`）

在完整 Docker Compose 栈（Nginx 前端 `http://127.0.0.1:3000` + FastAPI + Worker + Beat + MySQL + Redis + Mailpit `http://127.0.0.1:8025`）下实测：

- **Nginx SPA 路由与统计缓存**：`admin` 访问 `/admin/statistics` 查看真实 KPI（8 张工单、1 条超时、66.7% 综合 SLA 达成率、2 名技术员负载、12 条 SLA 规则）；浏览器直接刷新 `/admin/statistics` 返回 200（History 回退生效），缓存状态由 `MISS` 切换为 `HIT`。
- **三角色业务闭环**：`employee1` 创建工单 `#9` → `admin` 分配给 `tech1` → `tech1` 在 `/notifications` 查收到 `#9` 分配通知以及 `#3`/`#2` SLA 违约与预警通知，随后开始处理、公开回复并标记解决 → `employee1` 确认关闭至 `已关闭`（5 条完整状态历史）。
- **Mailpit 实收邮件**：访问 `http://127.0.0.1:8025` 实测收到 **7 封**真实邮件（含 `#9` 分配/待确认邮件及 `#1`/`#2`/`#3` SLA 违约与预警邮件），已留存实拍截图至 [docs/screenshots/mailpit-inbox.png](screenshots/mailpit-inbox.png) 与 [docs/screenshots/ticket-detail-timeline.png](screenshots/ticket-detail-timeline.png)。

---

## 3. 最终安全、日志与性能终检（`J-16`）

| 检查项 | 验收结果与证据 |
| --- | --- |
| **未授权与越权访问** | 除 `/health` 与 `/auth/login` 外全部接口要求有效 Bearer JWT；员工间工单返回 `404`，非管理员访问统计/审计/SLA/账号接口返回 `403`；首次改密令牌访问业务接口返回 `403`。 |
| **旧 JWT 即时失效** | 停用、用户改密与管理员重置密码均原子递增 `token_version`，旧 JWT 返回 `401`（`tests/test_token_revocation.py`）。 |
| **密码存储安全** | 全部密码采用 Argon2id 哈希存储，响应模型永不序列化 `password_hash`、`token_version` 或明文初始/临时密码。 |
| **脱敏日志与 500 零泄露** | `JsonFormatter` 采用字段白名单，不记录查询串、请求体与认证头；全局 `unhandled_exception_handler` 与配置校验错误绝不回显 SQL、密钥、DSN 或堆栈（`tests/test_logging.py`、`tests/test_boundaries_and_error_leakage.py`）。 |
| **容器镜像安全** | `backend/Dockerfile` 非 root 用户 `ticketflow` 运行，镜像检验确认 `IMAGE_HYGIENE_OK`（无 `.env`、无 `tests/`、无 `.pytest_cache`）；`frontend/Dockerfile` 为多阶段构建的纯静态 Nginx 镜像。 |
| **查询计划与并发性能** | 93 项后端测试（109.63s）+ 并发领取与并发幂等回归（2 passed, 7.34s）+ 7 组真实 MySQL `EXPLAIN` 计划（见 `docs/stage-h-review.md`）+ Redis 版本号 O(1) 统计缓存 + Lua 原子限流全部通过。 |
| **异步边界诚实声明** | AST 测试守卫 Celery 与 FastAPI/AsyncSession 零交叉导入；README、评审与面试文档均明确声明 `G-18` P2 Outbox 延后，Redis 中断时异步邮件可能延迟或丢失。 |

---

## 4. 全部验收标准映射（`J-17`）

1. **三角色主流程闭环**：员工提交、管理员分配、技术员处理/回复/解决、员工确认关闭与重开、技术员待领取池主动领取均在真实浏览器通过（`I-GATE`、`J-08`）。
2. **多角色权限与可见范围隔离**：员工隔离、内部备注隔离、管理员专属统计/审计/SLA/用户管理均有自动化测试与浏览器实测（`C-GATE`、`D-GATE`、`H-GATE`、`I-GATE`）。
3. **旧 JWT 失效与首次改密限制**：`test_token_revocation.py`、`test_auth_lifecycle_e2e.py` 全通过。
4. **状态机禁止路径与原子回滚**：`test_ticket_illegal_transitions.py` 验证非法跳转拒绝与数据库零脏写。
5. **幂等防重与 409 冲突**：`test_idempotency.py` + `test_idempotency_concurrency.py`（6 并发单工单）全通过。
6. **并发领取唯一赢家**：`test_ticket_claim_concurrency.py`（5 并发单领取人）全通过。
7. **SLA 快照固化与并发扫描去重**：`test_notifications_and_sla_api.py` + `test_sla_scan_and_mail.py` + Mailpit 实收邮件验证通过。
8. **真实统计、Redis O(1) 缓存失效与 429 限流**：`test_statistics_and_audit.py` + `test_redis_cache_and_rate_limit.py` + Compose 浏览器 `MISS -> HIT` 实测通过。
9. **真实数据库迁移与索引计划**：Alembic 7 个版本从空库升级至 `9c4d7a1e2f80`，4 个复合索引补齐并保留 `EXPLAIN` 证据。
10. **一键 Docker Compose 空卷冷启动与保留卷重启**：`J-05` 与 `J-06` 分别独立验证通过。
11. **可复查文档与工具链质量**：`README.md`、架构/ER/状态机/API 校对文档、可执行 `docs/ticketflow.http`、演示提纲、简历证据映射齐全；Ruff（129 文件）、mypy strict（120 文件）、前端 `vue-tsc && vite build` 与 93 项后端测试全绿通过。
