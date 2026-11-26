"""异步邮件投递任务（支持瞬态网络/SMTP 故障自动重试）。"""

import smtplib

from app.config import load_settings
from app.infrastructure.mail import EmailMessage, MailSender, create_mail_sender
from app.tasks.celery_app import celery_app


def deliver_email_sync(
    *,
    to_emails: list[str],
    subject: str,
    body_text: str,
    mail_sender: MailSender | None = None,
) -> int:
    """使用注入或默认 SMTP 适配器同步发送邮件，返回收件人数量。"""
    if not to_emails:
        return 0
    settings = load_settings()
    sender = mail_sender if mail_sender is not None else create_mail_sender(settings)
    sender.send(
        EmailMessage(
            to_emails=tuple(to_emails),
            subject=subject,
            body_text=body_text,
            from_email=settings.smtp_from_email,
        ),
    )
    return len(to_emails)


@celery_app.task(
    name="ticketflow.notifications.send_email",
    autoretry_for=(OSError, smtplib.SMTPException),
    retry_kwargs={"max_retries": 3, "countdown": 5},
)
def send_email_task(to_emails: list[str], subject: str, body_text: str) -> int:
    """通过独立 Worker 发送邮件，失败时按策略重试。"""
    return deliver_email_sync(
        to_emails=to_emails,
        subject=subject,
        body_text=body_text,
    )
