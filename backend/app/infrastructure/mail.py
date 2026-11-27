"""邮件发送抽象接口、SMTP 适配器与测试内存适配器。"""

import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeEmailMessage
from typing import Protocol

from app.config import Settings


@dataclass(frozen=True, slots=True)
class EmailMessage:
    """业务层投递的纯文本邮件消息。"""

    to_emails: tuple[str, ...]
    subject: str
    body_text: str
    from_email: str


class MailSender(Protocol):
    """邮件发送适配器协议，业务层仅依赖此接口。"""

    def send(self, message: EmailMessage) -> None:
        """发送一封邮件。"""


@dataclass(slots=True)
class InMemoryMailSender:
    """供自动化测试使用的内存邮件适配器。"""

    sent_messages: list[EmailMessage] = field(default_factory=list)

    def send(self, message: EmailMessage) -> None:
        self.sent_messages.append(message)


def _sanitize_header(value: str) -> str:
    """移除邮件头中的换行控制字符，防止头注入与 ValueError 崩溃。"""
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


class SmtpMailSender:
    """基于标准库 smtplib 的 SMTP/Mailpit 发送适配器。"""

    def __init__(self, settings: Settings) -> None:
        self._host = settings.smtp_host
        self._port = settings.smtp_port
        self._username = settings.smtp_username
        self._password = settings.smtp_password.get_secret_value()
        self._starttls = settings.smtp_starttls
        self._timeout = settings.smtp_timeout_seconds

    def send(self, message: EmailMessage) -> None:
        if not message.to_emails:
            return
        mime = MimeEmailMessage()
        mime["From"] = _sanitize_header(message.from_email)
        mime["To"] = ", ".join(_sanitize_header(addr) for addr in message.to_emails)
        mime["Subject"] = _sanitize_header(message.subject)
        mime.set_content(message.body_text, subtype="plain", charset="utf-8")

        with smtplib.SMTP(self._host, self._port, timeout=self._timeout) as smtp:
            if self._starttls:
                smtp.starttls()
            if self._username:
                smtp.login(self._username, self._password)
            smtp.send_message(mime)


def create_mail_sender(settings: Settings) -> MailSender:
    """根据运行配置构建 SMTP 邮件适配器。"""
    return SmtpMailSender(settings)
