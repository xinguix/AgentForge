"""面试演示用的登录门禁：固定演示账号 + Redis 会话 token。

边界说明：
- 这不是完整的企业认证/授权系统，没有独立的登录用户表、角色、ACL、多租户。
- 登录成功后只负责“请求是否已登录”；所有登录用户共享 default_user 演示工作区。
- 会话 token 存在 Redis 里，带 TTL；登出立即删除，天然支持撤销。
- 生产环境应替换为公司 SSO/OIDC，并补真正的授权；不要把演示账号方案当生产方案。
"""
import secrets
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import settings
from .redis_client import get_redis

_SESSION_PREFIX = "auth:demo:session:"
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class DemoUser:
    """登录后的轻量身份；id 固定映射到共享演示工作区。"""

    id: str
    username: str
    token: str


def verify_demo_credentials(username: str, password: str) -> bool:
    """校验 .env 里的固定演示账号，密码不落数据库。"""
    if not username or not password:
        return False
    # compare_digest 的 str 版本只接受 ASCII；统一编码成 bytes，避免中文用户名触发 500
    return (
        secrets.compare_digest(
            username.encode("utf-8"), settings.demo_username.encode("utf-8")
        )
        and secrets.compare_digest(
            password.encode("utf-8"), settings.demo_password.encode("utf-8")
        )
    )


async def create_session(username: str) -> str:
    """登录成功时生成不透明 token，写入 Redis 并设置过期时间。"""
    token = secrets.token_urlsafe(32)
    ttl = max(60, settings.access_token_expire_minutes * 60)
    redis = await get_redis()
    await redis.setex(f"{_SESSION_PREFIX}{token}", ttl, username)
    return token


async def revoke_session(token: str) -> None:
    """登出时删除会话；旧 token 立即失效。"""
    redis = await get_redis()
    await redis.delete(f"{_SESSION_PREFIX}{token}")


async def require_auth(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> DemoUser:
    """业务路由的统一门禁：只判断是否登录，不做资源级权限。"""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    try:
        redis = await get_redis()
        username = await redis.get(f"{_SESSION_PREFIX}{token}")
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"会话服务不可用：{exc}",
        ) from exc

    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录已过期，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return DemoUser(
        id=settings.default_user_id,
        username=username,
        token=token,
    )
