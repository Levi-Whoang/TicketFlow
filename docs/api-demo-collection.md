# TicketFlow 可执行 API 演示集合

> 对应任务：`J-12`
> 配套可执行文件：[ticketflow.http](ticketflow.http)（可直接在 PyCharm HTTP Client 或 VS Code REST Client 中按顺序一键点击执行）
> Swagger UI 地址：`http://127.0.0.1:8765/docs`（Compose 全栈模式下亦可访问 `http://127.0.0.1:8080/docs`）

## 1. Swagger 交互演示推荐顺序

1. **`GET /health`**：确认服务存活返回 `200 {"status": "ok"}`。
2. **`POST /api/v1/auth/login`**：分别登录 `employee1`（`Demo123456!!`）、`admin`（`Admin123456!`）与 `tech1`（`Demo123456!!`），点击 Swagger 右上角 **Authorize** 粘贴对应 `access_token`。
3. **`GET /api/v1/auth/me`**：验证当前用户信息与实时数据库角色集合。
4. **`POST /api/v1/tickets`**（务必填写 `Idempotency-Key` 请求头）：
   - 首次提交返回 `201 Created`；
   - 原样重放相同 `Idempotency-Key` 返回 `201` 且响应头携带 `Idempotency-Replayed: true`（同工单 ID）；
   - 复用相同 `Idempotency-Key` 修改标题返回 `409 BUSINESS_CONFLICT`；
   - 省略 `Idempotency-Key` 返回 `400 INVALID_REQUEST`。
5. **跨员工可见性隔离**：切换 `employee2` 令牌请求 `GET /api/v1/tickets/{ticket_id}`，返回 `404 RESOURCE_NOT_FOUND`。
6. **管理员调度**：切换 `admin` 令牌调用 `POST /api/v1/tickets/{ticket_id}/assign` 分配给 `tech1`。
7. **技术员处理与备注隔离**：切换 `tech1` 令牌依次调用：
   - `GET /api/v1/notifications`（查看分配站内通知）；
   - `POST /api/v1/tickets/{ticket_id}/start`；
   - `POST /api/v1/tickets/{ticket_id}/comments`（分别发送 `internal` 内部备注与 `public` 公开回复）；
   - `POST /api/v1/tickets/{ticket_id}/resolve`（必填 `summary`）。
8. **员工重开与关闭**：切换 `employee1` 令牌：
   - `GET /api/v1/tickets/{ticket_id}/comments` 验证只返回 `public` 评论、不泄露 `internal` 备注；
   - `POST /api/v1/tickets/{ticket_id}/reopen`（必填 `reason`）验证退回 `in_progress`；
   - `tech1` 再次解决后，`employee1` 调用 `POST /api/v1/tickets/{ticket_id}/close` 关闭；
   - 对已关闭工单再次调用 `reopen` 返回 `409 BUSINESS_CONFLICT`。
9. **统计、缓存与只读审计**：切换 `admin` 令牌连续两次请求 `GET /api/v1/statistics/tickets`，观察 `X-Cache: MISS` → `X-Cache: HIT`；调用 `GET /api/v1/audit-logs?ticket_id={id}` 验证完整审计轨迹。
10. **旧 JWT 失效与限流**：管理员调用 `PATCH /api/v1/users/{id}/status` 停用账号后，该账号旧 JWT 请求任意接口立即返回 `401 AUTHENTICATION_FAILED`；高频连续调用 `/auth/login` 触发 `429 RATE_LIMIT_EXCEEDED` 与 `Retry-After`。
