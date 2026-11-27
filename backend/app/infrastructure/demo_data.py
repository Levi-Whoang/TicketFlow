"""可恢复演示数据脚本：覆盖全部 7 种工单状态、3 种角色、评论隔离与 SLA 告警场景。"""

from __future__ import annotations

import argparse
import logging
from datetime import UTC, datetime, timedelta

from redis import Redis as SyncRedis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings, load_settings
from app.domain.notifications import NotificationType
from app.domain.sla import compute_sla_deadlines
from app.domain.tickets import CommentVisibility, TicketPriority, TicketStatus, TicketType
from app.infrastructure.redis_client import RedisKeys
from app.infrastructure.seed import run_seed
from app.infrastructure.sync_database import SyncDatabase
from app.models import (
    AuditLog,
    Comment,
    Notification,
    SlaRule,
    Ticket,
    TicketSla,
    TicketStatusHistory,
    User,
)
from app.services.audit import AuditAction

logger = logging.getLogger("ticketflow.demo")


def _invalidate_stats_cache_sync(settings: Settings) -> None:
    """重置演示数据后递增 Redis 统计版本号，避免页面展示旧库缓存。"""
    client: SyncRedis | None = None
    try:
        client = SyncRedis.from_url(
            settings.redis_url.get_secret_value(),
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        client.incr(RedisKeys.STATS_VERSION_KEY)
    except Exception:
        logger.warning("重置演示数据后刷新 Redis 统计缓存版本号失败，缓存将在 TTL 到期后失效")
    finally:
        if client is not None:
            client.close()


def _utc_now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


def _attach_sla_sync(
    session: Session,
    ticket: Ticket,
    *,
    force_overdue: bool = False,
) -> TicketSla:
    rule = session.scalar(
        select(SlaRule).where(
            SlaRule.ticket_type == ticket.ticket_type,
            SlaRule.priority == ticket.priority,
            SlaRule.is_enabled.is_(True),
        ),
    )
    response_minutes = rule.response_minutes if rule is not None else 60
    resolution_minutes = rule.resolution_minutes if rule is not None else 480
    warning_before_minutes = rule.warning_before_minutes if rule is not None else 15
    base_time = ticket.created_at
    if force_overdue:
        response_due = base_time + timedelta(minutes=15)
        resolution_due = base_time + timedelta(minutes=60)
    else:
        deadlines = compute_sla_deadlines(
            created_at=base_time,
            response_minutes=response_minutes,
            resolution_minutes=resolution_minutes,
            warning_before_minutes=warning_before_minutes,
        )
        response_due = deadlines.response_due_at
        resolution_due = deadlines.resolution_due_at

    snapshot = TicketSla(
        ticket_id=ticket.id,
        sla_rule_id=rule.id if rule is not None else None,
        response_due_at=response_due,
        resolution_due_at=resolution_due,
        warning_before_minutes=warning_before_minutes,
        first_response_at=ticket.first_response_at,
        first_resolved_at=ticket.first_resolved_at,
    )
    session.add(snapshot)
    return snapshot


def seed_demo_showcase(settings: Settings, *, reset: bool = False) -> int:
    """写入覆盖 7 种工单状态的演示数据集；默认幂等，传 reset=True 则安全重置。"""
    if settings.app_env == "production" or not settings.demo_seed_enabled:
        raise RuntimeError("禁止在生产环境或未开启 DEMO_SEED_ENABLED 时写入演示数据")

    run_seed(settings)
    db = SyncDatabase.create(settings.sync_database_url.get_secret_value())
    try:
        with db.session_factory() as session:
            users = {u.username: u for u in session.scalars(select(User)).all()}
            required_usernames = (
                settings.seed_admin_username,
                "employee1",
                "employee2",
                "tech1",
                "tech2",
            )
            missing_users = [name for name in required_usernames if name not in users]
            if missing_users:
                missing_text = ", ".join(missing_users)
                raise RuntimeError(f"演示数据所需种子账号缺失，已中止重置: {missing_text}")

            if reset:
                session.execute(text("SET FOREIGN_KEY_CHECKS=0"))
                for tbl in (
                    "sla_events",
                    "ticket_sla",
                    "notifications",
                    "audit_logs",
                    "comments",
                    "ticket_status_history",
                    "idempotency_records",
                    "tickets",
                ):
                    session.execute(text(f"TRUNCATE TABLE `{tbl}`"))
                session.execute(text("SET FOREIGN_KEY_CHECKS=1"))
                session.commit()

            existing_count = int(session.scalar(select(func.count(Ticket.id))) or 0)
            if existing_count > 0:
                return 0

            admin = users[settings.seed_admin_username]
            emp1 = users["employee1"]
            emp2 = users["employee2"]
            tech1 = users["tech1"]
            tech2 = users["tech2"]
            now = _utc_now_naive()

            # 1. pending_acceptance（待受理池）
            t1 = Ticket(
                submitted_by_id=emp1.id,
                ticket_type=TicketType.PERMISSION.value,
                priority=TicketPriority.HIGH.value,
                status=TicketStatus.PENDING_ACCEPTANCE.value,
                title="申请开通生产只读监控大盘权限",
                description="新入职值班研发同学需要查看 Grafana 生产只读指标面板。",
                created_at=now - timedelta(minutes=25),
                updated_at=now - timedelta(minutes=25),
            )
            # 2. assigned（已分配待开始）
            t2 = Ticket(
                submitted_by_id=emp2.id,
                assignee_id=tech1.id,
                ticket_type=TicketType.SOFTWARE.value,
                priority=TicketPriority.MEDIUM.value,
                status=TicketStatus.ASSIGNED.value,
                title="申请安装 PyCharm Professional 许可证",
                description="后端研发工位需要激活企业浮动许可证。",
                assigned_at=now - timedelta(minutes=40),
                created_at=now - timedelta(minutes=50),
                updated_at=now - timedelta(minutes=40),
            )
            # 3. in_progress（处理中 + 刻意构造已超时，用于仪表盘与 SLA 扫描演示）
            t3 = Ticket(
                submitted_by_id=emp1.id,
                assignee_id=tech1.id,
                ticket_type=TicketType.FAULT.value,
                priority=TicketPriority.URGENT.value,
                status=TicketStatus.IN_PROGRESS.value,
                title="深圳办公室核心交换机间歇性丢包（超时演示）",
                description="三楼研发区多台工位访问内网 Git 与镜像仓出现 30% 丢包。",
                assigned_at=now - timedelta(hours=4, minutes=50),
                created_at=now - timedelta(hours=5),
                updated_at=now - timedelta(hours=4, minutes=30),
            )
            # 4. pending_confirmation（待员工确认）
            t4 = Ticket(
                submitted_by_id=emp1.id,
                assignee_id=tech2.id,
                ticket_type=TicketType.FAULT.value,
                priority=TicketPriority.HIGH.value,
                status=TicketStatus.PENDING_CONFIRMATION.value,
                title="无法连接公司研发环境 VPN",
                description="MacBook 客户端提示证书校验失败，错误码 E-402。",
                assigned_at=now - timedelta(hours=2, minutes=50),
                first_response_at=now - timedelta(hours=2, minutes=40),
                first_resolved_at=now - timedelta(hours=2, minutes=10),
                resolved_at=now - timedelta(hours=2, minutes=10),
                created_at=now - timedelta(hours=3),
                updated_at=now - timedelta(hours=2, minutes=10),
            )
            # 5. closed（已闭环关闭，按时达成 SLA）
            t5 = Ticket(
                submitted_by_id=emp2.id,
                assignee_id=tech2.id,
                ticket_type=TicketType.SOFTWARE.value,
                priority=TicketPriority.LOW.value,
                status=TicketStatus.CLOSED.value,
                title="办公电脑升级企业微信至最新版本",
                description="当前版本无法正常发起屏幕共享。",
                assigned_at=now - timedelta(hours=6, minutes=45),
                first_response_at=now - timedelta(hours=6, minutes=30),
                first_resolved_at=now - timedelta(hours=5, minutes=50),
                resolved_at=now - timedelta(hours=5, minutes=50),
                closed_at=now - timedelta(hours=5, minutes=20),
                created_at=now - timedelta(hours=7),
                updated_at=now - timedelta(hours=5, minutes=20),
            )
            # 6. cancelled（员工主动取消）
            t6 = Ticket(
                submitted_by_id=emp1.id,
                ticket_type=TicketType.FAULT.value,
                priority=TicketPriority.LOW.value,
                status=TicketStatus.CANCELLED.value,
                title="工位外接显示器无信号",
                description="HDMI 接口更换线缆前曾黑屏。",
                cancelled_at=now - timedelta(hours=1),
                cancel_reason="重新插拔电源线后已自行恢复正常",
                created_at=now - timedelta(hours=1, minutes=20),
                updated_at=now - timedelta(hours=1),
            )
            # 7. rejected（管理员拒绝）
            t7 = Ticket(
                submitted_by_id=emp2.id,
                ticket_type=TicketType.PERMISSION.value,
                priority=TicketPriority.MEDIUM.value,
                status=TicketStatus.REJECTED.value,
                title="申请个人家用电脑接入生产跳板机",
                description="希望在非公司受控设备上直连生产环境。",
                rejected_at=now - timedelta(hours=2),
                reject_reason="不符合信息安全规范，仅允许受控办公设备接入",
                created_at=now - timedelta(hours=2, minutes=15),
                updated_at=now - timedelta(hours=2),
            )

            all_tickets = [t1, t2, t3, t4, t5, t6, t7]
            session.add_all(all_tickets)
            session.flush()

            for item in all_tickets:
                _attach_sla_sync(session, item, force_overdue=(item is t3))
                session.add(
                    TicketStatusHistory(
                        ticket_id=item.id,
                        actor_id=item.submitted_by_id,
                        from_status=None,
                        to_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        reason=None,
                        created_at=item.created_at,
                    ),
                )
                session.add(
                    AuditLog(
                        actor_id=item.submitted_by_id,
                        ticket_id=item.id,
                        action=AuditAction.TICKET_CREATED.value,
                        entity_type="ticket",
                        entity_id=item.id,
                        after_data={"status": TicketStatus.PENDING_ACCEPTANCE.value},
                        created_at=item.created_at,
                    ),
                )

            # 为部分工单补齐完整流转历史、评论（含公开/内部隔离演示）和通知
            session.add_all(
                [
                    TicketStatusHistory(
                        ticket_id=t2.id,
                        actor_id=admin.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.ASSIGNED.value,
                        reason="按软件许可组值班表分配",
                        created_at=t2.assigned_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t3.id,
                        actor_id=admin.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.ASSIGNED.value,
                        reason="网络故障紧急派单",
                        created_at=t3.assigned_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t3.id,
                        actor_id=tech1.id,
                        from_status=TicketStatus.ASSIGNED.value,
                        to_status=TicketStatus.IN_PROGRESS.value,
                        created_at=t3.updated_at,
                    ),
                    TicketStatusHistory(
                        ticket_id=t4.id,
                        actor_id=tech2.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.ASSIGNED.value,
                        created_at=t4.assigned_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t4.id,
                        actor_id=tech2.id,
                        from_status=TicketStatus.ASSIGNED.value,
                        to_status=TicketStatus.IN_PROGRESS.value,
                        created_at=(t4.assigned_at or now) + timedelta(minutes=3),
                    ),
                    TicketStatusHistory(
                        ticket_id=t4.id,
                        actor_id=tech2.id,
                        from_status=TicketStatus.IN_PROGRESS.value,
                        to_status=TicketStatus.PENDING_CONFIRMATION.value,
                        reason="已签发新的 VPN 客户端证书并完成网关连通性测试",
                        created_at=t4.resolved_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t5.id,
                        actor_id=admin.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.ASSIGNED.value,
                        reason="指派桌面支持工程师处理",
                        created_at=t5.assigned_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t5.id,
                        actor_id=tech2.id,
                        from_status=TicketStatus.ASSIGNED.value,
                        to_status=TicketStatus.IN_PROGRESS.value,
                        created_at=(t5.assigned_at or now) + timedelta(minutes=5),
                    ),
                    TicketStatusHistory(
                        ticket_id=t5.id,
                        actor_id=tech2.id,
                        from_status=TicketStatus.IN_PROGRESS.value,
                        to_status=TicketStatus.PENDING_CONFIRMATION.value,
                        reason="已完成客户端升级",
                        created_at=t5.resolved_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t5.id,
                        actor_id=emp2.id,
                        from_status=TicketStatus.PENDING_CONFIRMATION.value,
                        to_status=TicketStatus.CLOSED.value,
                        reason="屏幕共享正常，确认关闭",
                        created_at=t5.closed_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t6.id,
                        actor_id=emp1.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.CANCELLED.value,
                        reason=t6.cancel_reason,
                        created_at=t6.cancelled_at or now,
                    ),
                    TicketStatusHistory(
                        ticket_id=t7.id,
                        actor_id=admin.id,
                        from_status=TicketStatus.PENDING_ACCEPTANCE.value,
                        to_status=TicketStatus.REJECTED.value,
                        reason=t7.reject_reason,
                        created_at=t7.rejected_at or now,
                    ),
                    AuditLog(
                        actor_id=emp1.id,
                        ticket_id=t6.id,
                        action=AuditAction.TICKET_CANCELLED.value,
                        entity_type="ticket",
                        entity_id=t6.id,
                        before_data={"status": TicketStatus.PENDING_ACCEPTANCE.value},
                        after_data={"status": TicketStatus.CANCELLED.value},
                        reason=t6.cancel_reason,
                        created_at=t6.cancelled_at or now,
                    ),
                    AuditLog(
                        actor_id=admin.id,
                        ticket_id=t7.id,
                        action=AuditAction.TICKET_REJECTED.value,
                        entity_type="ticket",
                        entity_id=t7.id,
                        before_data={"status": TicketStatus.PENDING_ACCEPTANCE.value},
                        after_data={"status": TicketStatus.REJECTED.value},
                        reason=t7.reject_reason,
                        created_at=t7.rejected_at or now,
                    ),
                    Comment(
                        ticket_id=t4.id,
                        author_id=tech2.id,
                        visibility=CommentVisibility.INTERNAL.value,
                        content="内部排查备注：Radius 审计日志显示旧证书已在昨天过期吊销。",
                        created_at=(t4.first_response_at or now) - timedelta(minutes=2),
                    ),
                    Comment(
                        ticket_id=t4.id,
                        author_id=tech2.id,
                        visibility=CommentVisibility.PUBLIC.value,
                        content="已为您重新签发 VPN 证书，请导入最新配置文件后测试登录。",
                        created_at=t4.first_response_at or now,
                    ),
                    Notification(
                        recipient_id=tech1.id,
                        ticket_id=t2.id,
                        notification_type=NotificationType.TICKET_ASSIGNED.value,
                        title=f"工单 #{t2.id} 已分配给您",
                        content=f"管理员已将工单「{t2.title}」分配给您，请及时处理。",
                        is_read=False,
                    ),
                    Notification(
                        recipient_id=emp1.id,
                        ticket_id=t4.id,
                        notification_type=NotificationType.TICKET_RESOLVED.value,
                        title=f"工单 #{t4.id} 已标记解决，请确认",
                        content=f"技术员已完成工单「{t4.title}」处理，请确认关闭或填写原因重新打开。",
                        is_read=False,
                    ),
                ],
            )
            session.commit()
            _invalidate_stats_cache_sync(settings)
            return len(all_tickets)
    finally:
        db.dispose()


def main() -> None:
    """命令行入口：python -m app.infrastructure.demo_data [--reset]。"""
    parser = argparse.ArgumentParser(description="生成或重置 TicketFlow 演示工单数据")
    parser.add_argument("--reset", action="store_true", help="清空演示工单表并重新生成")
    args = parser.parse_args()
    settings = load_settings()
    created = seed_demo_showcase(settings, reset=args.reset)
    print(f"Demo showcase completed: tickets_created={created}, reset={args.reset}")


if __name__ == "__main__":
    main()
