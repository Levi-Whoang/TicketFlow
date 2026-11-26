"""聚合业务路由。"""

from fastapi import APIRouter

from app.api.audit_logs import router as audit_logs_router
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.notifications import router as notifications_router
from app.api.sla_rules import router as sla_rules_router
from app.api.statistics import router as statistics_router
from app.api.tickets import router as tickets_router
from app.api.users import router as users_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(tickets_router)
api_router.include_router(notifications_router)
api_router.include_router(sla_rules_router)
api_router.include_router(statistics_router)
api_router.include_router(audit_logs_router)

__all__ = ["api_router"]
