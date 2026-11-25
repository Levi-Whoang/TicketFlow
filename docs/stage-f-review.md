# 阶段 F 幂等、一致性与边界保护门禁评审

> 更新时间：2026-11-25（Asia/Shanghai）  
> 对应门禁：`F-GATE`  
> 评审结论：**通过，可进入阶段 G**  
> 状态：用户级工单创建幂等、同事务写入、MySQL 8 并发重复建单、过期幂等清理命令、唯一约束边界测试与 500/认证零信息泄露已全量验收；通知、Celery 与 SLA 待阶段 G 实现

## 1. 验收范围

阶段 F 交付以下能力：

- 幂等记录模型 `IdempotencyRecord` 与 Alembic 迁移 `56d601eef5a9`（含 `(user_id, idempotency_key)` 数据库唯一约束与 `expires_at` 清理索引）。
- 纯领域幂等键格式校验与规范化 JSON SHA-256 摘要模块 `app/domain/idempotency.py`。
- `POST /api/v1/tickets` 强制校验 `Idempotency-Key` 请求头（缺失/空值/非法格式/超长返回 `400 INVALID_REQUEST` 且不回显键值）。
- 工单、初始状态历史、审计记录与幂等记录在单一 MySQL 事务中原子写入；异常整体回滚零残留。
- 同用户同键同语义请求（含 JSON 字段顺序不同）返回原工单并附加 `Idempotency-Replayed: true`；同用户同键不同内容返回 `409 BUSINESS_CONFLICT`；不同用户使用相同键互不干扰。
- 独立同步连接过期幂等清理服务与可重复执行命令 `python -m app.infrastructure.idempotency_cleanup`（为阶段 G Celery Beat 定时任务做好同步边界隔离）。
- 全局 500 `unhandled_exception_handler` 与错误响应脱敏检查，确保 SQL、密码、JWT、幂等键、堆栈和配置绝不泄露。

## 2. 验收检查

| 检查项 | 结果 |
| --- | --- |
| 迁移与唯一约束 | `56d601eef5a9` 支持 `upgrade head / downgrade -1 / upgrade head`；`uq_idempotency_records_user_key` 与 `ix_idempotency_records_expires_at` 生效 |
| 真实 MySQL 8 并发重复提交 | 6 个独立连接并发提交相同 `Idempotency-Key`：全部返回 `201` 且指向同一工单 ID（1 次新建 + 5 次 `Idempotency-Replayed: true`），库内仅 1 张工单与 1 条幂等记录 |
| 真实 MySQL 8 并发领取与分配竞争 | 连续多轮运行 `test_idempotency_concurrency.py` 与 `test_ticket_claim_concurrency.py` 稳定通过，另验证管理员分配 vs 技术员领取竞争仅 1 人成功 |
| 原子事务回滚 | 模拟建单事务中途审计失败后，工单表与幂等表均无半成品残留 |
| 过期清理命令 | `purge_expired_idempotency_records` 与 `python -m app.infrastructure.idempotency_cleanup` 仅删除已过期记录，保留未过期记录，可安全重复执行 |
| 边界输入与唯一索引竞争 | 超长标题、空白描述、非法枚举、非法角色均返回 `422`；并发重复用户名创建返回 `1 × 201 + 1 × 409` |
| 错误信息零泄露 | 500/401/400/409 响应均不泄露密码、JWT、非法幂等键、SQL、DSN 或堆栈 |
| 真实 Uvicorn `F-GATE` 探测 | 缺键 `400`、首建 `201`、换字段顺序重放 `201` + `Idempotency-Replayed: true`、同键异体 `409` 全部通过 |
| `pytest -q`（真实 MySQL 8.4） | **80 passed** |
| `ruff` / `format` / `mypy strict` | 87 个文件格式与检查全通过，80 个源文件 0 类型错误 |

## 3. 门禁结论

**最终结论：`F-GATE` 通过，可以进入阶段 G 的 `G-01`（站内通知模型与创建服务）。**
