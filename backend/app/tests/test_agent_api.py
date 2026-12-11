"""
D4 死配置治理的 API 契约回归：建 agent 时 model/tools 必须落库，
且响应里不再有已删除的 knowledge_bindings 字段。
"""
import uuid

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.main import app
from app.models.agent import Agent


async def test_agent_api_model_tools_roundtrip(auth_headers):
    """建 agent → 校验响应与 DB 落库 → 删除，完整闭环"""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        name = f"t-{uuid.uuid4().hex[:8]}"

        # 1. 创建
        resp = await client.post("/api/v1/agents/", headers=auth_headers, json={
            "name": name,
            "model": "deepseek-v4-flash",
            "description": "pytest roundtrip",
            "tools": ["web_search"],
        })
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["model"] == "deepseek-v4-flash"
        assert data["tools"] == ["web_search"]
        assert "knowledge_bindings" not in data  # D4-3: 死字段已从响应删除
        agent_id = data["id"]

        # 2. DB 落库校验（D4-1/D4-2 的消费前提）
        async with AsyncSessionLocal() as db:
            row = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalar_one_or_none()
            assert row is not None
            assert row.model == "deepseek-v4-flash"
            assert row.tools == ["web_search"]

        # 3. 删除
        resp_del = await client.delete(f"/api/v1/agents/{agent_id}", headers=auth_headers)
        assert resp_del.status_code == 204
