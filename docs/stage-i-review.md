# TicketFlow 阶段 I 门禁评审（I-GATE）

> 评审时间：2026-11-26（Asia/Shanghai）
> 评审范围：`I-01` 至 `I-17` 与 `I-GATE`（Vue 3 + TypeScript + Element Plus 浏览器可用前端、后端 CORS 与三角色端到端浏览器验收）
> 评审结论：**通过（放行进入阶段 J：`J-01`）**

---

## 1. 验收总览

| 编号 | 任务 | 状态 | 核心交付与验收证据 |
| --- | --- | --- | --- |
| `I-01` | 初始化 Vue 3、TypeScript 与 Element Plus | 通过 | `frontend/` 建立 Vite 6 + Vue 3.5 + TypeScript 5.7（strict）+ Pinia + Vue Router + Element Plus 工程，支持 `npm run dev` 与 `npm run build`（`vue-tsc --noEmit && vite build` 零错误通过）。 |
| `I-02` | 配置 CORS 与统一 HTTP 客户端 | 通过 | 后端 `app/core/middleware.py` + `app/main.py` 接入 `CORSMiddleware` 并暴露 `X-Request-ID`、`Idempotency-Replayed`、`Retry-After`、`X-Cache`（`tests/test_cors.py` 通过）；前端 `src/api/client.ts` 自动附加 JWT 与幂等键，统一处理 401/403/409/422/429 及网络异常。 |
| `I-03` | 认证状态、令牌持久化与登录页 | 通过 | `src/stores/auth.ts`、`LoginView.vue`、`ChangePasswordView.vue` 支持 `localStorage` 令牌持久化、刷新页面通过 `/auth/me` 自动恢复会话、按角色跳转主页及首次改密拦截；源码中不含任何硬编码账号或密码。 |
| `I-04` | 角色路由、基础布局与导航 | 通过 | `src/router/index.ts` 与 `src/layouts/AppLayout.vue` 实现未登录跳转、无效令牌自动退出、按多角色动态裁剪菜单及路由守卫（后端鉴权仍为最终边界）。 |
| `I-05` | 加载、空状态与错误提示组件 | 通过 | 新增 `src/components/AsyncStateBox.vue` 统一展示骨架屏加载、带 `X-Request-ID` 和重试按钮的错误提示与 `el-empty` 空状态。 |
| `I-06` | 员工提交工单页面 | 通过 | `TicketCreateView.vue` 自动生成 `Idempotency-Key` 提交真实 API，成功后跳转 `/tickets/:id` 并展示工单号。 |
| `I-07` | 员工工单列表、筛选和分页 | 通过 | `TicketListView.vue` 支持状态/类型/优先级/关键词/排序组合查询并双向同步 URL Query 与真实分页。 |
| `I-08` | 工单详情、评论与状态历史时间线 | 通过 | `TicketDetailView.vue` 完整展示工单详情、固化 SLA 快照、公开回复与权限受控内部备注（员工端不泄露内部备注）及状态变更 `el-timeline`。 |
| `I-09` | 员工编辑与取消操作 | 通过 | `TicketDetailView.vue` 仅在 `pending_acceptance` 且未分配且为提交人时显示编辑/取消弹窗，后端规则做最终兜底。 |
| `I-10` | 员工确认关闭与重新打开 | 通过 | `TicketDetailView.vue` 在 `pending_confirmation` 提供确认关闭弹窗与必填原因的重开弹窗，提交后立即刷新详情与历史时间线。 |
| `I-11` | 管理员工单分配、转派与拒绝页面 | 通过 | `AdminTicketsView.vue` 支持全量工单多维筛选、动态加载启用技术人员列表并执行分配、转派与拒绝。 |
| `I-12` | 管理员账号与角色管理页 | 通过 | `AdminUsersView.vue` 支持建号、启停、角色集合设置与密码重置，页面全程不展示密码哈希。 |
| `I-13` | 技术人员待领取池 | 通过 | `TechPoolView.vue` 接入 `/api/v1/tickets/pool` 并支持一键领取；并发冲突（409）清晰提示已被他人领取并自动刷新池列表。 |
| `I-14` | 技术人员处理工作台 | 通过 | `TechWorkbenchView.vue` 仅查询本人负责任务（`assignee_id`），支持状态分栏、开始处理、标记解决及跳转详情添加公开回复与内部备注。 |
| `I-15` | 通知中心 | 通过 | `NotificationsView.vue` + 顶栏未读角标实时展示未读数，支持筛选未读、单条标已读、全部标已读与点击直达对应工单。 |
| `I-16` | SLA 配置和统计仪表盘 | 通过 | `AdminStatsSlaView.vue` 接入 `/api/v1/statistics/tickets`、`/technicians` 与 `/api/v1/sla-rules`，展示真实聚合 KPI、技术员负载、`X-Cache: HIT|MISS` 状态及 SLA 规则新建/编辑；另提供 `AdminAuditLogsView.vue` 只读审计检索。 |
| `I-17` | 前端生产构建与核心接口联调 | 通过 | `vue-tsc --noEmit && vite build` 零错误产出 `dist/`（1722 模块，13.96s），并通过 `public/runtime-config.js` 为阶段 J 容器化预留运行期 API 地址注入入口。 |

---

## 2. 真实浏览器三角色端到端验收证据（`I-GATE`）

在真实本地栈（FastAPI `127.0.0.1:8765` + Vite `127.0.0.1:5173` + MySQL 8.4 + Redis 7.4）下，通过真实浏览器会话完整跑通两条核心业务路径（全程 **0 控制台错误、0 异常 HTTP 失败响应**）：

1. **员工会话（登录恢复 + 双路径建单）**：
   - 访问 `/` 自动重定向 `/login?redirect=/tickets`；使用 `employee1` 登录后跳转 `/tickets`，刷新页面后会话正常恢复。
   - 经 `/tickets/new` 提交工单 `#4`（路径一）与工单 `#5`（路径二），提交后均自动跳转对应详情页并显示 `待受理`。
2. **管理员会话（统计/SLA/账号/审计 + 分配）**：
   - 使用 `admin` 登录自动进入 `/admin/statistics`，真实展示工单总量、技术员负载、12 条 SLA 规则与 `X-Cache` 标签。
   - 核验 `/admin/users`（5 条账号且无密码哈希）与 `/admin/audit-logs`（只读审计记录）。
   - 在 `/admin/tickets` 将工单 `#4` 分配给 `tech1`，状态立即变为 `已分配`。
3. **技术员会话（通知 + 路径一处理/备注/解决 + 路径二主动领取）**：
   - 使用 `tech1` 登录进入 `/tech/workbench` 看到工单 `#4`；在 `/notifications` 查看分配通知并标记已读（未读数 `1 -> 0`）。
   - 在 `/tickets/4` 依次执行 `开始处理` → 发送内部备注 → 发送公开回复 → 填写解决说明 `标记已解决`（进入 `待确认`）。
   - 在 `/tech/pool` 主动领取工单 `#5`，跳转 `/tickets/5` 后执行 `开始处理` → `标记已解决`（进入 `待确认`）。
4. **员工终验（可见性隔离 + 确认关闭 + 重新打开）**：
   - 重新登录 `employee1`，`/notifications` 收到两条待确认通知。
   - 在 `/tickets/4` 核实仅可见公开回复、内部备注完全不可见、状态历史完整；执行 `确认关闭` 后进入终态 `已关闭`。
   - 在 `/tickets/5` 填写原因执行 `重新打开`，状态正确退回 `处理中`，时间线追加第 5 条状态变更记录。

---

## 3. 质量检查汇总

- 前端 TypeScript + 生产构建：`npm run build`（`vue-tsc --noEmit && vite build`）通过，1722 模块，0 警告阻断。
- 后端 CORS 与回归测试：`ruff check`、`ruff format --check`（127 文件）、`mypy app tests`（strict，118 文件）与 `pytest` 全部通过。
