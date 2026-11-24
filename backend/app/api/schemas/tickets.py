"""工单与评论接口的请求与响应模型。"""

from datetime import UTC, datetime
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.api.schemas.users import PaginationResponse
from app.domain.tickets import (
    CommentVisibility,
    TicketPriority,
    TicketStatus,
    TicketType,
)
from app.models import Comment, Ticket, User


def _strip_required_text(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label}不能为空")
    return normalized


def _format_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    else:
        value = value.astimezone(UTC)
    return value.isoformat().replace("+00:00", "Z")


class TicketUserSummary(BaseModel):
    """工单关联用户的最小安全摘要。"""

    id: int
    username: str

    @classmethod
    def from_user(cls, user: User) -> "TicketUserSummary":
        """从 ORM 用户生成安全摘要。"""
        return cls(id=user.id, username=user.username)


class TicketCreateRequest(BaseModel):
    """员工创建工单请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "title": "无法连接研发测试环境 VPN",
                    "description": "今天上午 9 点起客户端提示证书校验失败，错误码 E-402。",
                    "ticket_type": "fault",
                    "priority": "high",
                },
            ],
        },
    )

    title: str = Field(min_length=1, max_length=200, description="工单标题")
    description: str = Field(min_length=1, max_length=10000, description="工单详细描述")
    ticket_type: TicketType = Field(description="工单类型")
    priority: TicketPriority = Field(
        default=TicketPriority.MEDIUM,
        description="建议优先级",
    )

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _strip_required_text(value, "工单标题")

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str) -> str:
        return _strip_required_text(value, "工单描述")


class TicketUpdateRequest(BaseModel):
    """员工在工单分配前编辑内容的请求。"""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "examples": [
                {
                    "title": "无法连接深圳办公室 VPN（已补充报错截图描述）",
                    "priority": "urgent",
                },
            ],
        },
    )

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, min_length=1, max_length=10000)
    ticket_type: TicketType | None = None
    priority: TicketPriority | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        return _strip_required_text(value, "工单标题") if value is not None else None

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _strip_required_text(value, "工单描述") if value is not None else None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> "TicketUpdateRequest":
        if (
            self.title is None
            and self.description is None
            and self.ticket_type is None
            and self.priority is None
        ):
            raise ValueError("至少需要提供一个待修改字段")
        return self


class TicketPriorityUpdateRequest(BaseModel):
    """管理员调整工单优先级的请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "priority": "urgent",
                    "reason": "影响整个财务部门月结对账，升级为紧急处理",
                },
            ],
        },
    )

    priority: TicketPriority
    reason: str = Field(min_length=1, max_length=1000, description="调整优先级的原因")

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _strip_required_text(value, "调整原因")


class TicketCancelRequest(BaseModel):
    """提交员工主动取消待受理工单的请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"reason": "本地重启网卡后已恢复正常，无需继续处理"}],
        },
    )

    reason: str | None = Field(default=None, max_length=1000, description="取消原因（可选）")

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class TicketRejectRequest(BaseModel):
    """管理员拒绝待受理工单的请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"reason": "个人家用宽带故障不在企业 IT 支持范围内"}],
        },
    )

    reason: str = Field(min_length=1, max_length=1000, description="拒绝原因")

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _strip_required_text(value, "拒绝原因")


class TicketSoftDeleteRequest(BaseModel):
    """管理员软删除异常或测试工单的请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"reason": "联调阶段误提交的压测脏数据，执行归档软删除"}],
        },
    )

    reason: str = Field(min_length=1, max_length=1000, description="软删除原因")

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        return _strip_required_text(value, "软删除原因")


class TicketFilterParams(BaseModel):
    """工单列表分页、组合筛选与稳定排序参数。"""

    page: int = Field(default=1, ge=1, description="页码，从 1 开始")
    page_size: int = Field(default=20, ge=1, le=100, description="每页条数，1 至 100")
    status: TicketStatus | None = Field(default=None, description="按工单状态筛选")
    ticket_type: TicketType | None = Field(default=None, description="按工单类型筛选")
    priority: TicketPriority | None = Field(default=None, description="按优先级筛选")
    assignee_id: int | None = Field(default=None, ge=1, description="按处理人 ID 筛选")
    created_from: AwareDatetime | None = Field(
        default=None,
        description="创建时间下限（RFC 3339 带时区，含边界）",
    )
    created_to: AwareDatetime | None = Field(
        default=None,
        description="创建时间上限（RFC 3339 带时区，含边界）",
    )
    updated_from: AwareDatetime | None = Field(
        default=None,
        description="更新时间下限（RFC 3339 带时区，含边界）",
    )
    updated_to: AwareDatetime | None = Field(
        default=None,
        description="更新时间上限（RFC 3339 带时区，含边界）",
    )
    keyword: str | None = Field(
        default=None,
        max_length=100,
        description="标题或描述模糊搜索关键词",
    )
    sort_by: Literal["created_at", "updated_at", "priority"] = Field(
        default="updated_at",
        description="排序字段",
    )
    sort_order: Literal["asc", "desc"] = Field(
        default="desc",
        description="排序方向",
    )

    @field_validator("keyword")
    @classmethod
    def normalize_keyword(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def validate_time_ranges(self) -> "TicketFilterParams":
        if (
            self.created_from is not None
            and self.created_to is not None
            and self.created_from > self.created_to
        ):
            raise ValueError("created_from 不能晚于 created_to")
        if (
            self.updated_from is not None
            and self.updated_to is not None
            and self.updated_from > self.updated_to
        ):
            raise ValueError("updated_from 不能晚于 updated_to")
        return self


class TicketSummaryResponse(BaseModel):
    """工单列表项安全响应。"""

    id: int
    title: str
    ticket_type: TicketType
    priority: TicketPriority
    status: TicketStatus
    submitted_by: TicketUserSummary
    assignee: TicketUserSummary | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_ticket(cls, ticket: Ticket) -> "TicketSummaryResponse":
        """从预载了用户的工单 ORM 对象构建列表项响应。"""
        return cls(
            id=ticket.id,
            title=ticket.title,
            ticket_type=TicketType(ticket.ticket_type),
            priority=TicketPriority(ticket.priority),
            status=TicketStatus(ticket.status),
            submitted_by=TicketUserSummary.from_user(ticket.submitted_by),
            assignee=(
                TicketUserSummary.from_user(ticket.assignee)
                if ticket.assignee is not None
                else None
            ),
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
        )

    @field_serializer("created_at", "updated_at")
    def serialize_summary_times(self, value: datetime) -> str | None:
        return _format_utc(value)


class TicketDetailResponse(TicketSummaryResponse):
    """工单详情安全响应。"""

    description: str
    assigned_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    rejected_at: datetime | None
    reject_reason: str | None

    @classmethod
    def from_ticket(cls, ticket: Ticket) -> "TicketDetailResponse":
        """从预载了用户的工单 ORM 对象构建详情响应。"""
        return cls(
            id=ticket.id,
            title=ticket.title,
            description=ticket.description,
            ticket_type=TicketType(ticket.ticket_type),
            priority=TicketPriority(ticket.priority),
            status=TicketStatus(ticket.status),
            submitted_by=TicketUserSummary.from_user(ticket.submitted_by),
            assignee=(
                TicketUserSummary.from_user(ticket.assignee)
                if ticket.assignee is not None
                else None
            ),
            assigned_at=ticket.assigned_at,
            resolved_at=ticket.resolved_at,
            closed_at=ticket.closed_at,
            cancelled_at=ticket.cancelled_at,
            cancel_reason=ticket.cancel_reason,
            rejected_at=ticket.rejected_at,
            reject_reason=ticket.reject_reason,
            created_at=ticket.created_at,
            updated_at=ticket.updated_at,
        )

    @field_serializer("assigned_at", "resolved_at", "closed_at", "cancelled_at", "rejected_at")
    def serialize_optional_times(self, value: datetime | None) -> str | None:
        return _format_utc(value)


class TicketListResponse(BaseModel):
    """工单分页列表响应。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "items": [
                        {
                            "id": 101,
                            "title": "无法连接研发测试环境 VPN",
                            "ticket_type": "fault",
                            "priority": "high",
                            "status": "pending_acceptance",
                            "submitted_by": {"id": 2, "username": "employee1"},
                            "assignee": None,
                            "created_at": "2026-11-24T12:00:00Z",
                            "updated_at": "2026-11-24T12:00:00Z",
                        },
                    ],
                    "pagination": {
                        "page": 1,
                        "page_size": 20,
                        "total": 1,
                        "pages": 1,
                    },
                },
            ],
        },
    )

    items: list[TicketSummaryResponse]
    pagination: PaginationResponse


class CommentCreateRequest(BaseModel):
    """添加公开回复或内部备注的请求。"""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "visibility": "public",
                    "content": "已为您重置 VPN 个人证书，请重新导入配置文件后重试。",
                },
                {
                    "visibility": "internal",
                    "content": "网关日志显示该账号旧证书序列号在吊销列表中。",
                },
            ],
        },
    )

    content: str = Field(min_length=1, max_length=5000, description="评论或备注内容")
    visibility: CommentVisibility = Field(
        default=CommentVisibility.PUBLIC,
        description="可见级别：public 对员工可见，internal 仅处理人和管理员可见",
    )

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        return _strip_required_text(value, "评论内容")


class CommentResponse(BaseModel):
    """单条工单评论安全响应。"""

    id: int
    ticket_id: int
    author: TicketUserSummary
    visibility: CommentVisibility
    content: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_comment(cls, comment: Comment) -> "CommentResponse":
        return cls(
            id=comment.id,
            ticket_id=comment.ticket_id,
            author=TicketUserSummary.from_user(comment.author),
            visibility=CommentVisibility(comment.visibility),
            content=comment.content,
            created_at=comment.created_at,
            updated_at=comment.updated_at,
        )

    @field_serializer("created_at", "updated_at")
    def serialize_comment_times(self, value: datetime) -> str | None:
        return _format_utc(value)


class CommentListResponse(BaseModel):
    """工单评论分页列表响应。"""

    items: list[CommentResponse]
    pagination: PaginationResponse
