"""认证接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_api_user, get_initial_password_change_user
from app.api.deps.database import get_async_session
from app.api.schemas.auth import (
    InitialPasswordChangeRequest,
    InitialPasswordChangeResponse,
    PasswordChangeRequest,
)
from app.models import User
from app.services.passwords import change_initial_password, change_user_password

router = APIRouter(prefix="/api/v1/auth", tags=["认证"])


@router.post(
    "/change-password",
    response_model=InitialPasswordChangeResponse,
    status_code=status.HTTP_200_OK,
    summary="首次修改密码",
)
async def change_password(
    body: InitialPasswordChangeRequest,
    user: Annotated[User, Depends(get_initial_password_change_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> InitialPasswordChangeResponse:
    """更新首次密码并要求用户重新登录。"""
    await change_initial_password(
        session,
        user,
        body.new_password.get_secret_value(),
    )
    return InitialPasswordChangeResponse()


@router.post("/password", response_model=InitialPasswordChangeResponse)
async def change_user_password_endpoint(
    body: PasswordChangeRequest,
    user: Annotated[User, Depends(get_api_user)],
    session: Annotated[AsyncSession, Depends(get_async_session)],
) -> InitialPasswordChangeResponse:
    """验证旧密码后修改密码，并要求重新登录。"""
    await change_user_password(
        session,
        user,
        body.old_password.get_secret_value(),
        body.new_password.get_secret_value(),
    )
    return InitialPasswordChangeResponse()
