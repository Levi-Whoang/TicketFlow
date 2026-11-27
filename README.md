# TicketFlow

面向企业内部 IT 服务部门的全栈工单与 SLA 流转系统（FastAPI + SQLAlchemy 2.0 + MySQL 8.4 + Redis 7.4 + Celery + Mailpit + Vue 3 + TypeScript + Element Plus）。

> 核心业务闭环：**员工提交（幂等） → 管理员分配或技术员并发领取 → 技术员处理/备注/回复 → 标记解决 → 员工确认关闭或填写原因重开**，全链路配齐 RBAC 多角色并集鉴权、旧 JWT 立即失效、不可变状态历史与只读审计、SLA 快照/扫描去重/Mailpit 邮件提醒、Redis 版本号统计缓存与原子 Lua 限流。

---

## 1. 环境要求

| 运行方式 | 依赖要求 |
| --- | --- |
| **一键容器化启动（推荐）** | Docker Desktop（含 Docker Compose v2） |
| **本地源码开发** | Python 3.12+（使用 `uv` 或 `backend/.venv`）、Node.js 22+（npm 10+）、Docker（运行 MySQL/Redis/Mailpit） |

---

## 2. 一键启动（Docker Compose 全栈）

1. （可选）复制环境变量示例文件并按需修改本地密钥：
   ```powershell
   Copy-Item .env.example .env
   ```
2. 在仓库根目录执行一条命令构建并启动全部 8 个服务（`mysql`、`redis`、`mailpit`、`migrate` 自动迁移+幂等 Seed、`api`、`worker`、`beat`、`frontend`）：
   ```powershell
   docker compose up -d --build --wait
   docker compose ps
   ```
3. 访问地址：
   - **前端系统（Nginx 同源代理）**：http://127.0.0.1:3000
   - **后端 Swagger 文档**：http://127.0.0.1:8765/docs （或 http://127.0.0.1:3000/docs）
   - **健康检查**：http://127.0.0.1:8765/health
   - **Mailpit 邮件收件箱**：http://127.0.0.1:8025

### 2.1 默认本地演示账号（仅当 `DEMO_SEED_ENABLED=true`）

| 角色 | 用户名 / 邮箱 | 默认密码 | 说明 |
| --- | --- | --- | --- |
| 管理员 | `admin` / `admin@ticketflow.com` | `Admin123456!` | 账号管理、调度分配、统计与 SLA、只读审计 |
| 员工 | `employee1` / `employee1@ticketflow.com` | `Demo123456!!` | 提交/编辑/取消/确认关闭/重开本人工单 |
| 员工 | `employee2` / `employee2@ticketflow.com` | `Demo123456!!` | 用于验证员工之间严格隔离（越权返回 404） |
| 技术员 | `tech1` / `tech1@ticketflow.com` | `Demo123456!!` | 待领取池并发领取、处理工作台、内部备注/公开回复 |
| 技术员 | `tech2` / `tech2@ticketflow.com` | `Demo123456!!` | 用于演示转派与并发抢单竞争 |

> **安全提醒**：`.env.example` 内置了与上表一致的本地开发演示口令，复制为 `.env` 即可直接开箱登录。生产部署请务必设置 `APP_ENV=production`、`DEBUG=false`、`DEMO_SEED_ENABLED=false`，并替换 `JWT_SECRET_KEY`、`MYSQL_ROOT_PASSWORD`、`SEED_ADMIN_PASSWORD` 与 `SEED_DEMO_PASSWORD`（后端启动校验器在生产模式下会自动拒绝弱/默认口令与演示数据播种）；如需在 Compose 下对接外部 SMTP，请配置 `COMPOSE_SMTP_HOST` / `COMPOSE_SMTP_PORT` / `SMTP_STARTTLS`。

---

## 3. 本地源码开发启动

```powershell
# 1. 启动基础依赖（MySQL 3307 / Redis 6379 / Mailpit 1025 & 8025）
docker compose up -d mysql redis mailpit

# 2. 后端迁移、初始化与启动（backend/ 目录）
cd backend
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\python.exe -m app.infrastructure.seed
.\.venv\Scripts\python.exe run.py          # http://127.0.0.1:8765

# 3. 可选：启动 Celery Worker 与 Beat（Windows Worker 须使用 --pool=solo）
.\.venv\Scripts\celery.exe -A app.tasks.celery_app worker --pool=solo --loglevel=info
.\.venv\Scripts\celery.exe -A app.tasks.celery_app beat --loglevel=info

# 4. 前端开发服务器（frontend/ 目录）
cd ..\frontend
npm ci
npm run dev                                # http://127.0.0.1:5173
```

---

## 4. 演示数据重置、迁移与测试命令

```powershell
# 生成/安全重置覆盖全部 7 种状态的演示工单数据（含 1 条超时 SLA 演示工单）
docker compose exec api python -m app.infrastructure.demo_data --reset
# 或在本地 backend/ 目录运行：
.\.venv\Scripts\python.exe -m app.infrastructure.demo_data --reset

# 后端全量测试（真实 MySQL 8.4 ticketflow_test + 真实 Redis 7.4）
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# 并发领取与并发幂等建单回归测试
.\.venv\Scripts\python.exe -m pytest tests/test_ticket_claim_concurrency.py tests/test_idempotency_concurrency.py -q

# 代码风格与严格类型检查
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe app tests

# 前端类型检查与生产构建
cd ..\frontend
npm run build
```

### 4.1 保留数据重启 vs. 清空重建

- **保留数据重启（日常推荐）**：
  ```powershell
  docker compose down
  docker compose up -d --wait
  ```
  具名卷 `ticketflow_mysql_data` 会完整保留所有账号、工单、评论、通知和审计记录。
- **独立空卷冷启动验证（不破坏日常数据卷）**：
  ```powershell
  $env:MYSQL_VOLUME_NAME="ticketflow_coldstart_tmp_vol"
  $env:MYSQL_PORT="3308"; $env:REDIS_PORT="6380"; $env:SMTP_PORT="1026"; $env:MAILPIT_UI_PORT="8026"; $env:API_PORT="8768"; $env:FRONTEND_PORT="8088"
  docker compose -p ticketflow-coldstart-test up -d --wait
  # 验证完毕清理临时冷启动项目与空卷：
  docker compose -p ticketflow-coldstart-test down -v
  ```

---

## 5. 架构边界与已知限制（诚实声明）

1. **异步/同步数据库彻底隔离**：FastAPI 使用独立 `AsyncEngine` + 请求级 `AsyncSession`；Celery Worker/Beat 与维护脚本使用独立 `SyncEngine` + 同步 `Session`，并由 `backend/tests/test_architecture_boundaries.py` 通过 AST 静态扫描强制守卫。
2. **`G-18` 事务 Outbox（P2）明确延后**：当前版本工单分配/转派/解决/重开的**站内通知与状态变更在 MySQL 同一事务提交**，而外部 SMTP 邮件在事务提交后经 Celery/Redis 尽力投递。**当 Redis Broker 发生中断时，异步邮件任务可能延迟或丢失，系统不宣称已具备 Outbox 级最终可靠投递**。
3. **MVP 边界**：第一版不含多租户、文件附件、WebSocket 推送、全文检索引擎与自动派单。

---

## 6. 常见问题排查

| 现象 | 原因与解决方法 |
| --- | --- |
| 宿主机 MySQL 端口 `3306` 冲突 | Compose 默认将 MySQL 映射到宿主机 **`3307`**，不会与本机已有 MySQL 冲突。 |
| `429 RATE_LIMIT_EXCEEDED` | 触发登录/建单/评论 Redis 限流，按 `Retry-After` 秒数等待或在 `.env` 调大 `RATE_LIMIT_*` 阈值。 |
| 首次建号或重置密码后访问业务接口返回 `403` | 该令牌作用域为 `password_change`，须先调用 `/api/v1/auth/change-password` 改密并重新登录。 |
| Windows 下 Celery Worker 报错 | Windows 本地运行 Celery Worker 必须加 `--pool=solo`；Docker Linux 容器内默认使用多进程 prefork。 |
| 浏览器提示“无法连接后端服务” | 确认 `http://127.0.0.1:8765/health` 返回 `{"status":"ok"}`，若使用 Vite 本地开发确认 `.env` 中 `CORS_ORIGINS` 包含 `http://127.0.0.1:5173`。 |

---

## 7. 工程文档导航

- 后端架构与事务边界：[docs/architecture.md](docs/architecture.md)
- 数据模型、约束与索引：[docs/data-model.md](docs/data-model.md)
- 工单状态流转矩阵：[docs/state-machine.md](docs/state-machine.md)
- API 与令牌失效约定：[docs/api-conventions.md](docs/api-conventions.md)
- 可执行 API 演示集合：[docs/api-demo-collection.md](docs/api-demo-collection.md) / [docs/ticketflow.http](docs/ticketflow.http)
- 演示脚本与面试讲解提纲：[docs/demo-script-and-interview.md](docs/demo-script-and-interview.md)
- 简历描述与项目证据映射：[docs/resume-evidence-map.md](docs/resume-evidence-map.md)
