"""演示登录门禁的契约测试：固定账号、Bearer token、登出撤销。"""
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.main import app


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_login_success_and_me(auth_headers):
    async with _client() as client:
        resp = await client.get("/api/v1/auth/me", headers=auth_headers)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["id"] == settings.default_user_id
        assert data["username"] == settings.demo_username


async def test_login_wrong_password():
    async with _client() as client:
        resp = await client.post("/api/v1/auth/login", json={
            "username": settings.demo_username,
            "password": "definitely-wrong",
        })
        assert resp.status_code == 401
        assert "用户名或密码错误" in resp.json()["detail"]


async def test_login_non_ascii_username_rejected():
    """非 ASCII 用户名也必须走 401，不能因为 compare_digest 抛异常变成 500。"""
    async with _client() as client:
        resp = await client.post("/api/v1/auth/login", json={
            "username": "演示用户",
            "password": "whatever",
        })
        assert resp.status_code == 401
        assert "用户名或密码错误" in resp.json()["detail"]


async def test_protected_route_requires_token(auth_headers):
    async with _client() as client:
        # 无 token → 401
        resp = await client.get("/api/v1/agents/")
        assert resp.status_code == 401

        # 有 token → 放行
        resp = await client.get("/api/v1/agents/", headers=auth_headers)
        assert resp.status_code == 200, resp.text


async def test_invalid_token_rejected():
    async with _client() as client:
        resp = await client.get(
            "/api/v1/agents/",
            headers={"Authorization": "Bearer not-a-real-token"},
        )
        assert resp.status_code == 401


async def test_logout_revokes_token(auth_headers):
    async with _client() as client:
        resp = await client.post("/api/v1/auth/logout", headers=auth_headers)
        assert resp.status_code == 200, resp.text

        # 同一个 token 再访问 → 已被 Redis 删除
        resp = await client.get("/api/v1/auth/me", headers=auth_headers)
        assert resp.status_code == 401
