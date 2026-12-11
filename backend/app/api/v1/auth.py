from fastapi import APIRouter, Depends, HTTPException, status

from ...core.auth import (
    DemoUser,
    create_session,
    require_auth,
    revoke_session,
    verify_demo_credentials,
)
from ...core.config import settings
from ...schemas.auth import LoginRequest, TokenResponse, UserInfo

router = APIRouter(prefix="/auth", tags=["演示登录"])


@router.post("/login", response_model=TokenResponse)
async def login(request: LoginRequest):
    """固定演示账号登录；账号密码来自 .env，不查数据库。"""
    username = request.username.strip()
    if not verify_demo_credentials(username, request.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    try:
        token = await create_session(username)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"会话服务不可用：{exc}",
        ) from exc

    return TokenResponse(
        access_token=token,
        expires_in=max(60, settings.access_token_expire_minutes * 60),
        username=username,
    )


@router.get("/me", response_model=UserInfo)
async def me(current: DemoUser = Depends(require_auth)):
    """前端启动时校验 token 是否仍有效。"""
    return UserInfo(id=current.id, username=current.username)


@router.post("/logout")
async def logout(current: DemoUser = Depends(require_auth)):
    """删除当前 Redis 会话；该 token 立即失效，其他登录会话不受影响。"""
    await revoke_session(current.token)
    return {"ok": True, "username": current.username}
