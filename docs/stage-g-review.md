# 阶段 G 站内通知、Celery、邮件与 SLA 门禁评审

> 更新时间：2026-11-25（Asia/Shanghai）  
> 对应门禁：`G-GATE`  
> 评审结论：**通过，可进入阶段 H**  
> 状态：站内通知、Celery Worker/Beat 同步边界、Mailpit 邮件发送、SLA 规则/快照/扫描去重已全量验收；`G-18`（P2 Outbox）按优先级规则明确延后

## 1. 验收范围

阶段 G 交付以下能力：

- 站内通知模型 `Notification`、个人通知列表/未读数/单条与全量已读 API（`/api/v1/notifications/*`），严格限制只能操作本人通知。
- 工单分配、转派、解决和重新打开事件在业务事务内集中写入站内通知，并在事务提交后非阻塞投递异步邮件任务。
- Celery 应用工厂与 Redis Broker/Backend（`app/tasks/celery_app.py`）、最小连通探针任务 `ticketflow.ping`、重试邮件任务 `ticketflow.notifications.send_email`、SLA 扫描任务 `ticketflow.sla.scan_deadlines` 与幂等清理任务 `ticketflow.maintenance.purge_expired_idempotency`。
- Beat 周期调度配置（每分钟扫描 SLA、每小时清理过期幂等记录）。
- AST 静态导入边界测试（`tests/test_architecture_boundaries.py`），严格禁止 `app/tasks/` 与同步扫描器导入 FastAPI、Starlette、ASGI 依赖或异步 `AsyncSession`。
- Compose 新增 `mailpit` 服务（SMTP 1025、Web/API 8025），实现 `MailSender` 协议、`SmtpMailSender`、`InMemoryMailSender` 与纯文本邮件模板 `app/domain/mail_templates.py`。
- SLA 规则模板 `sla_rules`、工单快照 `ticket_sla`、数据库唯一键去重事件 `sla_events` 及迁移 `7b98cd0866a2`。
- 12 组默认 SLA 规则幂等 Seed、管理员 SLA 规则查询/创建/修改 API（`/api/v1/sla-rules`）、建单固化独立快照与首次公开回复/首次解决时间戳同步。
- 基于 MySQL 8 四列唯一约束 `uq_sla_events_dedup(ticket_id, sla_type, event_type, deadline_at)` 的并发安全 SLA 扫描与收件人分流（有处理人通知处理人+管理员，无处理人仅通知管理员）。

## 2. 验收检查

| 检查项 | 结果 |
| --- | --- |
| 迁移与唯一约束 | `7b98cd0866a2` 支持 `upgrade head / downgrade -1 / upgrade head`；`uq_sla_rules_type_priority`、`uq_ticket_sla_ticket_id`、`uq_sla_events_dedup` 生效 |
| AST 导入边界测试 | `app/tasks/*`、`sla_scan.py`、`idempotency_cleanup.py` 零导入 FastAPI / `AsyncSession` |
| 通知权限隔离 | 员工/技术员仅可见本人通知与准确未读数；跨用户标记已读返回 `404` |
| SLA 快照不可回溯 | 管理员修改 `sla_rules` 后，已有工单 `ticket_sla` 截止时间保持不变 |
| 真实 MySQL 8 并发 SLA 去重 | 双线程独立 `SyncDatabase` 并发扫描同一超时工单：库内仅 1 条 `sla_events`，共享邮件适配器仅发送 1 封邮件 |
| 真实 Celery Worker + Beat + Mailpit | Worker 经 Redis 消费 `ticketflow.ping` 返回 `ok:g04-live`；连续触发两次 SLA 扫描：`SCAN1(events=1, notifications=2, emails=1)`、`SCAN2(events=0, duplicates_skipped=1, emails=0)`；Mailpit 实际仅收到 1 封发往 `['admin@ticketflow.com', 'tech1@ticketflow.com']` 的超时邮件；Beat 进程稳定运行 |
| `pytest -q`（真实 MySQL 8.4） | **86 passed** |
| `ruff` / `format` / `mypy strict` | 112 个文件全部通过，104 个源文件 0 类型错误 |

## 3. P2 延后声明（`G-18` Outbox）

- `G-18`（通知 Outbox 事件表）属于任务清单标注的 `P2，可延后` 项，本轮暂不实现。
- 明确边界：当 Redis Broker 发生投递中断时，已提交工单事务不会回滚且站内通知已落库，但**异步邮件投递可能延迟或丢失**；待后续需要强可靠异步投递时再按 `data-model.md` 补齐 `OUTBOX_EVENTS`。

## 4. 门禁结论

**最终结论：`G-GATE` 通过，可以进入阶段 H 的 `H-01`（工单数量与技术员负载统计）。**
