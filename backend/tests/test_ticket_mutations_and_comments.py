from collections.abc import AsyncIterator

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.database import get_async_session
from app.config import Settings
from app.core.security.passwords import hash_password
from app.core.security.tokens import API_SCOPE, create_access_token
from app.domain.tickets import TicketPriority, TicketStatus, TicketType
from app.main import create_app
from app.models import BUILTIN_ROLE_DETAILS, AuditLog, Role, Ticket, User, UserRole


async def test_ticket_edit_priority_cancel_reject_soft_delete_and_comments(
    mysql_test_settings: Settings,
    async_mysql_session: AsyncSession,
) -> None:
    settings = mysql_test_settings.model_copy(
        update={
            "database_url": mysql_test_settings.test_database_url,
            "sync_database_url": mysql_test_settings.test_sync_database_url,
        },
    )
    roles = [
        Role(code=code, name=name, description=description)
        for code, (name, description) in BUILTIN_ROLE_DETAILS.items()
    ]
    async_mysql_session.add_all(roles)
    await async_mysql_session.flush()
    role_map = {role.code: role for role in roles}

    emp1 = User(
        username="mut-emp1",
        email="mut-emp1@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    emp2 = User(
        username="mut-emp2",
        email="mut-emp2@example.com",
        password_hash=hash_password("EmployeePass2026!"),
        must_change_password=False,
        user_roles=[UserRole(role=role_map["employee"])],
    )
    tech1 = User(
        username="mut-tech1",
        email="mut-tech1@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
        ],
    )
    tech2 = User(
        username="mut-tech2",
        email="mut-tech2@example.com",
        password_hash=hash_password("TechPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["technician"]),
        ],
    )
    admin = User(
        username="mut-admin",
        email="mut-admin@example.com",
        password_hash=hash_password("AdminPass2026!"),
        must_change_password=False,
        user_roles=[
            UserRole(role=role_map["employee"]),
            UserRole(role=role_map["admin"]),
        ],
    )
    async_mysql_session.add_all([emp1, emp2, tech1, tech2, admin])
    await async_mysql_session.flush()
    emp1_id = emp1.id
    tech1_id = tech1.id

    assigned_ticket = Ticket(
        submitted_by_id=emp1_id,
        assignee_id=tech1_id,
        ticket_type=TicketType.FAULT.value,
        priority=TicketPriority.MEDIUM.value,
        status=TicketStatus.IN_PROGRESS.value,
        title="已分配处理中的打印机故障",
        description="三楼财务打印机卡纸报错",
    )
    async_mysql_session.add(assigned_ticket)
    await async_mysql_session.commit()
    assigned_id = assigned_ticket.id

    headers = {
        name: {
            "Authorization": f"Bearer {create_access_token(u.id, 0, settings, scope=API_SCOPE)}",
        }
        for name, u in [
            ("emp1", emp1),
            ("emp2", emp2),
            ("tech1", tech1),
            ("tech2", tech2),
            ("admin", admin),
        ]
    }

    application = create_app(settings)

    async def use_test_session() -> AsyncIterator[AsyncSession]:
        yield async_mysql_session

    application.dependency_overrides[get_async_session] = use_test_session
    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 创建三张待受理工单分别用于：编辑+取消、管理员拒绝、管理员软删除
                c1 = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp1"], "Idempotency-Key": "idem-mut-ticket-cancel-01"},
                    json={
                        "title": "待编辑和取消的工单",
                        "description": "初始描述",
                        "ticket_type": "software",
                        "priority": "low",
                    },
                )
                c2 = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp1"], "Idempotency-Key": "idem-mut-ticket-reject-02"},
                    json={
                        "title": "待拒绝的工单",
                        "description": "家用路由器报修",
                        "ticket_type": "fault",
                        "priority": "low",
                    },
                )
                c3 = await client.post(
                    "/api/v1/tickets",
                    headers={**headers["emp1"], "Idempotency-Key": "idem-mut-ticket-delete-03"},
                    json={
                        "title": "待软删除的压测异常工单",
                        "description": "压测脏数据",
                        "ticket_type": "permission",
                        "priority": "medium",
                    },
                )
                t_cancel_id = c1.json()["id"]
                t_reject_id = c2.json()["id"]
                t_delete_id = c3.json()["id"]

                # D-07: 分配前编辑
                edited = await client.patch(
                    f"/api/v1/tickets/{t_cancel_id}",
                    headers=headers["emp1"],
                    json={"title": "已补充说明的软件申请", "priority": "high"},
                )
                assert edited.status_code == 200
                assert edited.json()["title"] == "已补充说明的软件申请"
                assert edited.json()["priority"] == "high"

                # 他人不可见 -> 404；管理员非提交人 -> 403；已分配 -> 409；伪造状态 -> 422
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{t_cancel_id}",
                        headers=headers["emp2"],
                        json={"title": "越权修改"},
                    )
                ).status_code == 404
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{t_cancel_id}",
                        headers=headers["admin"],
                        json={"title": "管理员代改"},
                    )
                ).status_code == 403
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{assigned_id}",
                        headers=headers["emp1"],
                        json={"title": "分配后再改"},
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{t_cancel_id}",
                        headers=headers["emp1"],
                        json={"status": "closed"},
                    )
                ).status_code == 422

                # D-07: 管理员调整优先级（必填原因，记录前后值）
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{assigned_id}/priority",
                        headers=headers["emp1"],
                        json={"priority": "urgent", "reason": "员工自调"},
                    )
                ).status_code == 403
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{assigned_id}/priority",
                        headers=headers["admin"],
                        json={"priority": "urgent", "reason": "   "},
                    )
                ).status_code == 422
                prio_ok = await client.patch(
                    f"/api/v1/tickets/{assigned_id}/priority",
                    headers=headers["admin"],
                    json={"priority": "urgent", "reason": "影响财务月度关账"},
                )
                assert prio_ok.status_code == 200
                assert prio_ok.json()["priority"] == "urgent"

                # D-08: 员工取消与管理员拒绝
                assert (
                    await client.post(
                        f"/api/v1/tickets/{assigned_id}/cancel",
                        headers=headers["emp1"],
                    )
                ).status_code == 409
                cancelled = await client.post(
                    f"/api/v1/tickets/{t_cancel_id}/cancel",
                    headers=headers["emp1"],
                    json={"reason": "自行恢复"},
                )
                assert cancelled.status_code == 200
                assert cancelled.json()["status"] == "cancelled"
                assert cancelled.json()["cancel_reason"] == "自行恢复"
                # 重复取消或终态调优先级返回 409
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t_cancel_id}/cancel",
                        headers=headers["emp1"],
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        f"/api/v1/tickets/{t_cancel_id}/priority",
                        headers=headers["admin"],
                        json={"priority": "low", "reason": "尝试修改终态"},
                    )
                ).status_code == 409

                # 拒绝仅管理员且仅待受理工单
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t_reject_id}/reject",
                        headers=headers["tech1"],
                        json={"reason": "技术员越权拒绝"},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/tickets/{assigned_id}/reject",
                        headers=headers["admin"],
                        json={"reason": "已分配后拒绝"},
                    )
                ).status_code == 409
                rejected = await client.post(
                    f"/api/v1/tickets/{t_reject_id}/reject",
                    headers=headers["admin"],
                    json={"reason": "不在企业 IT 支持范围"},
                )
                assert rejected.status_code == 200
                assert rejected.json()["status"] == "rejected"
                assert rejected.json()["reject_reason"] == "不在企业 IT 支持范围"

                # D-09: 管理员软删除异常工单
                assert (
                    await client.request(
                        "DELETE",
                        f"/api/v1/tickets/{t_delete_id}",
                        headers=headers["emp1"],
                        json={"reason": "员工自删"},
                    )
                ).status_code == 403
                deleted = await client.request(
                    "DELETE",
                    f"/api/v1/tickets/{t_delete_id}",
                    headers=headers["admin"],
                    json={"reason": "清理联调脏数据"},
                )
                assert deleted.status_code == 204
                assert (
                    await client.get(
                        f"/api/v1/tickets/{t_delete_id}",
                        headers=headers["admin"],
                    )
                ).status_code == 404
                assert (
                    await client.request(
                        "DELETE",
                        f"/api/v1/tickets/{t_delete_id}",
                        headers=headers["admin"],
                        json={"reason": "重复软删除"},
                    )
                ).status_code == 404

                # D-10: 评论、公开回复与内部备注隔离
                # 终态工单禁止回复
                assert (
                    await client.post(
                        f"/api/v1/tickets/{t_reject_id}/comments",
                        headers=headers["emp1"],
                        json={"visibility": "public", "content": "终态追加回复"},
                    )
                ).status_code == 409

                # 处理中工单：提交员工添加公开回复成功，添加内部备注返回 403
                pub_emp = await client.post(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["emp1"],
                    json={"visibility": "public", "content": "卡纸位置在硒鼓下方"},
                )
                assert pub_emp.status_code == 201
                assert (
                    await client.post(
                        f"/api/v1/tickets/{assigned_id}/comments",
                        headers=headers["emp1"],
                        json={"visibility": "internal", "content": "员工伪造内部备注"},
                    )
                ).status_code == 403

                # 当前负责技术员 tech1 添加内部备注与公开回复成功；非负责技术员 tech2 不可见 (404)
                internal_tech = await client.post(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["tech1"],
                    json={
                        "visibility": "internal",
                        "content": "内部排查：定影组件老化需申请备件 SN-8821",
                    },
                )
                pub_tech = await client.post(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["tech1"],
                    json={"visibility": "public", "content": "正在更换备件，预计 30 分钟恢复"},
                )
                assert internal_tech.status_code == 201
                assert pub_tech.status_code == 201
                assert (
                    await client.post(
                        f"/api/v1/tickets/{assigned_id}/comments",
                        headers=headers["tech2"],
                        json={"visibility": "public", "content": "其他技术员越权评论"},
                    )
                ).status_code == 404

                # 员工查询只看到 2 条公开回复，绝不包含内部备注文本
                emp_comments = await client.get(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["emp1"],
                )
                assert emp_comments.status_code == 200
                assert emp_comments.json()["pagination"]["total"] == 2
                assert "SN-8821" not in emp_comments.text
                assert all(item["visibility"] == "public" for item in emp_comments.json()["items"])

                # 当前处理人与管理员均可看到全部 3 条（含内部备注）
                tech_comments = await client.get(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["tech1"],
                )
                admin_comments = await client.get(
                    f"/api/v1/tickets/{assigned_id}/comments",
                    headers=headers["admin"],
                )
                assert tech_comments.json()["pagination"]["total"] == 3
                assert admin_comments.json()["pagination"]["total"] == 3
    finally:
        application.dependency_overrides.clear()

    # 验证软删除保留原业务状态且审计完整记录前后值与原因
    raw_deleted = await async_mysql_session.scalar(
        select(Ticket).where(Ticket.id == t_delete_id),
    )
    assert raw_deleted is not None
    assert raw_deleted.deleted_at is not None
    assert raw_deleted.status == TicketStatus.PENDING_ACCEPTANCE.value
    assert raw_deleted.delete_reason == "清理联调脏数据"

    prio_audit = await async_mysql_session.scalar(
        select(AuditLog).where(
            AuditLog.ticket_id == assigned_id,
            AuditLog.action == "ticket.priority_changed",
        ),
    )
    assert prio_audit is not None
    assert prio_audit.before_data == {"priority": "medium"}
    assert prio_audit.after_data == {"priority": "urgent"}
    assert prio_audit.reason == "影响财务月度关账"

    del_audit = await async_mysql_session.scalar(
        select(AuditLog).where(
            AuditLog.ticket_id == t_delete_id,
            AuditLog.action == "ticket.soft_deleted",
        ),
    )
    assert del_audit is not None
    assert del_audit.before_data is not None
    assert del_audit.before_data["title"] == "待软删除的压测异常工单"
    assert del_audit.reason == "清理联调脏数据"
