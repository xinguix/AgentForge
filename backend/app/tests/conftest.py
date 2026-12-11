"""
pytest 全局配置：独立测试库 schema（agentforge_test），不污染正式数据。

核心机制：在 import 任何 app 模块之前设置环境变量 DATABASE_URL，
pydantic-settings 的优先级是 环境变量 > .env 文件，所以 settings 会拿到测试库地址。
连接串里的 options=-csearch_path=agentforge_test 让所有表建在独立 schema 下。
"""
import os

os.environ["DATABASE_URL"] = (
    "postgresql+asyncpg://postgres:postgres123@postgres:5432/agentforge"
)
# 演示登录的固定账号；测试环境不依赖本机 .env
os.environ.setdefault("DEMO_USERNAME", "tester")
os.environ.setdefault("DEMO_PASSWORD", "test-password")

import pytest_asyncio  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import engine, AsyncSessionLocal, Base  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.bm25_service import invalidate_bm25_index  # noqa: E402

# 关掉 SQLAlchemy 的 echo，避免测试输出被 SQL 刷屏
engine.echo = False

# 关键：给所有表显式绑定测试 schema。create_all 的 checkfirst 按 search_path
# 可见性判断表是否存在（current_schemas 会包含 public），若不加 schema 前缀，
# 正式库 public 里的同名表会让建表全部短路，测试 SQL 全部落到正式库。
for _table in Base.metadata.tables.values():
    _table.schema = "agentforge_test"

# 表已显式绑定 agentforge_test，search_path 不再决定建表落点；
# 保留监听器是为了让 VECTOR 类型可解析——pgvector 扩展装在 public schema，
# 类型名不带前缀时按 search_path 查找。
@event.listens_for(engine.sync_engine, "connect")
def _set_search_path(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("SET search_path TO agentforge_test, public")
    cursor.close()


async def _reset_schema():
    """每次测试前重建独立 schema，保证绝对干净的起点（比 TRUNCATE 表清单更稳）"""
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS agentforge_test CASCADE"))
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS agentforge_test"))
        await conn.run_sync(Base.metadata.create_all)
    # 业务层所有接口都硬编码 FIXED_USER_ID="default_user"，外键需要这条用户存在
    async with AsyncSessionLocal() as db:
        db.add(User(
            id="default_user",
            username="default_user",
            email="default@test.local",
            hashed_password="unused",
            is_active=True,
        ))
        await db.commit()


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    """自动执行：每个测试用例前重建 schema + seed 默认用户"""
    await _reset_schema()
    #测试库每次重建，BM25 内存索引也要清空，否则会用到上一个用例的旧块
    await invalidate_bm25_index()
    yield


@pytest_asyncio.fixture
async def db_session():
    """直接拿到一个测试库会话，用于 service 层调用"""
    async with AsyncSessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def fake_web(monkeypatch):
    """
    把 research.web_search 替换成假实现，并记录调用次数。
    返回的列表：calls == [] 说明 web 通道根本没开（白名单生效）。
    """
    calls = []

    async def _fake_web(query: str, max_results: int = 2) -> str:
        calls.append(query)
        return f"【模拟搜索结果】关于“{query}”的测试内容"

    monkeypatch.setattr("app.core.research.web_search", _fake_web)
    return calls


@pytest_asyncio.fixture
async def auth_headers():
    """登录演示账号，返回带 Bearer token 的请求头。"""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post("/api/v1/auth/login", json={
            "username": settings.demo_username,
            "password": settings.demo_password,
        })
        assert resp.status_code == 200, resp.text
        token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
