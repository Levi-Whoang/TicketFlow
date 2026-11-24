# 阶段 C 身份、账号与权限门禁评审

> 更新时间：2026-11-24（Asia/Shanghai）  
> 对应门禁：`C-GATE`  
> 评审结论：**通过，可进入阶段 D**  
> 状态：身份、账号管理、JWT、多角色 RBAC 与旧令牌失效能力已验收；工单业务尚未实现

## 1. 验收范围

阶段 C 交付以下能力：

- 用户、角色和用户角色关联表与首个业务 Alembic 迁移（`c6a25285e26f`）。
- Argon2id 密码哈希（12–128 字符策略）与首次改密强制隔离。
- 管理员账号创建、分页查询、详情、账号启停、角色授予/撤销和密码重置。
- 已登录用户校验旧密码后自助改密。
- 用户名/邮箱登录与短期 JWT 签发校验（`sub`、`ver`、`scope`、`iss`、`aud`、`iat`、`exp`、`jti`）。
- 每次请求回查数据库的认证依赖、多角色权限并集依赖 `require_roles(...)` 与 `/api/v1/auth/me`。
- 基于独立同步数据库连接的幂等管理员与可选演示账号 Seed（`python -m app.infrastructure.seed`）。
- 完整自动化负向测试、RBAC 测试、旧令牌失效测试与 Swagger/首次改密闭环验证。

本门禁不验收工单建模、工单流转、幂等建单、Celery 异步或前端页面。

## 2. 验收检查

### 2.1 密码存储与首次改密

| 检查 | 结果 |
| --- | --- |
| 密码算法 | Argon2id，数据库不存明文 |
| 长度策略 | 12 至 128 个字符；拒绝复用旧密码/初始密码 |
| 管理员新建/重置账号 | 自动置 `must_change_password=true` |
| 首次登录令牌作用域 | `scope=password_change`，只能访问 `/api/v1/auth/change-password` |
| 首次改密令牌访问 `/auth/me` 或 `/users` | 返回 `403 AUTHORIZATION_DENIED` |
| 首次改密完成后 | 清除 `must_change_password`、`token_version += 1`、旧改密令牌返回 `401` |

### 2.2 登录与 JWT 校验

| 检查 | 结果 |
| --- | --- |
| 登录入口 | `POST /api/v1/auth/login`，支持 `identifier`（用户名或邮箱）+ `password` |
| 登录时间 | 成功登录后更新 UTC `last_login_at` |
| JWT 声明 | 包含 `sub`、`ver`、`scope`、`iss`、`aud`、`iat`、`exp`、`jti`，不含可信角色列表 |
| 错误密码 / 不存在账号 / 停用账号 | 统一返回 `401 AUTHENTICATION_FAILED` + `WWW-Authenticate: Bearer`，不泄露账号状态 |
| 过期 / 篡改 / 错密钥 / 错受众 / 错签发方 / 非法声明 / 版本不匹配 | 全部返回 `401 AUTHENTICATION_FAILED` + `WWW-Authenticate: Bearer` |

### 2.3 多角色权限与数据隔离

| 检查 | 结果 |
| --- | --- |
| 内置角色 | `employee`、`technician`、`admin` |
| 基础角色保留 | 创建技术人员和更新角色集合均强制保留 `employee` |
| 权限判定 | `require_roles(*allowed_roles)` 每次请求从数据库加载角色并取并集 |
| 角色即时生效 | 管理员授予或撤销角色后，原 JWT 下一次请求立即按新角色放行或返回 `403` |
| 当前用户接口 | `GET /api/v1/auth/me` 返回安全字段（UTC `Z` 时间），不含 `password_hash`、`token_version` |

### 2.4 旧令牌失效矩阵

| 事件 | 数据库变化 | 事件前旧 JWT | 重新登录后新 JWT |
| --- | --- | --- | --- |
| 管理员停用账号 | `is_active=false`，`token_version += 1` | `401` | 停用期间 `401` |
| 管理员重新启用账号 | `is_active=true`，保留新版本 | 仍为 `401` | `200` |
| 用户自助改密 | 新哈希，`token_version += 1` | `401` | 新密码登录 `200` |
| 管理员重置密码 | 临时密码哈希，`must_change_password=true`，`token_version += 1` | `401` | 临时密码登录后需首次改密，改密后重登 `200` |

### 2.5 Seed 与真实 API 验证

| 检查 | 结果 |
| --- | --- |
| Seed 数据库边界 | 使用独立短生命周期 `SyncDatabase`，不导入 FastAPI / `AsyncSession` |
| Seed 幂等性 | 真实 MySQL 连续执行两次：`users_created=5 -> 0`、`users_existing=0 -> 5` |
| 演示开关 | `DEMO_SEED_ENABLED=false` 时仅初始化内置角色和管理员账号 |
| 真实 Uvicorn `/health`、`/docs`、`/openapi.json` | 均返回 `200`，OpenAPI 暴露 `HTTPBearer` 安全方案与全部认证路径 |
| 真实 Uvicorn 鉴权探测 | `admin` / `employee1` 登录及 `/auth/me` 返回 `200`；员工访问 `/users` 返回 `403`；未登录返回 `401` |
| 访问日志脱敏 | JSON 访问日志不含密码、Authorization 头和 JWT |

### 2.6 自动化测试与静态检查

| 检查 | 结果 |
| --- | --- |
| `pytest -q`（真实 MySQL 8.4 `ticketflow_test`） | **67 passed**（含 `C-04`–`C-06` 补跑及 `C-07`–`C-13` 全量测试） |
| `ruff check .` | 通过 |
| `ruff format --check .` | 61 个文件格式正确 |
| `mypy app tests`（strict） | 57 个源文件 0 错误 |

## 3. 放行条件

阶段 D 开始后必须继续遵守：

- 工单提交人必须从当前认证依赖取得，禁止从请求体伪造。
- 所有工单查询、编辑、取消、拒绝与评论必须通过 `get_api_user` / `require_roles` 校验身份与角色，并在 Service/Repository 层强制数据所有权和可见范围。
- 响应继续使用独立 Pydantic Schema，不直接返回 ORM 对象。
- 新业务表均通过 Alembic 迁移落库，最终集成测试继续在真实 MySQL 8.4 上执行。

## 4. 门禁结论

**最终结论：`C-GATE` 通过，可以进入阶段 D 的 `D-01`。**
