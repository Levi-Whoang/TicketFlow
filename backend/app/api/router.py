"""聚合业务路由（支持按配置动态挂载 API_PREFIX，/health 固定位于根路径）。"""

from fastapi import APIRouter

from app.api.audit_logs import router as audit_logs_router
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.notifications import router as notifications_router
from app.api.sla_rules import router as sla_rules_router
from app.api.statistics import router as statistics_router
from app.api.tickets import router as tickets_router
from app.api.users import router as users_router


def build_api_router(api_prefix: str = "/api/v1") -> APIRouter:
    """按给定前缀构建完整聚合路由。"""
    root = APIRouter()
    root.include_router(health_router)

    versioned = APIRouter(prefix=api_prefix)
    versioned.include_router(auth_router)
    versioned.include_router(users_router)
    versioned.include_router(tickets_router)
    versioned.include_router(notifications_router)
    versioned.include_router(sla_rules_router)
    versioned.include_router(statistics_router)
    versioned.include_router(audit_logs_router)

    root.include_router(versioned)
    return root


api_router = build_api_router()

__all__ = ["api_router", "build_api_router"]
