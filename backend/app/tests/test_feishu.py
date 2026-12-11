"""飞书单篇文档导入的契约测试；所有飞书网络调用都被 mock，不需要真实凭证。"""
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.models.document_chunk import DocumentChunk
from app.services.feishu_service import (
    FeishuDocument,
    FeishuInvalidURL,
    FeishuService,
    FeishuUnsupported,
)

TOKEN = "doxcnTEST123"


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def feishu_configured(monkeypatch):
    monkeypatch.setattr(settings, "feishu_app_id", "test-app-id")
    monkeypatch.setattr(settings, "feishu_app_secret", "test-app-secret")
    monkeypatch.setattr(settings, "feishu_domain", "feishu")
    return None


def test_parse_feishu_url():
    assert FeishuService.parse_url("https://acme.feishu.cn/docx/doxcnABC123?from=share") == (
        "docx",
        "doxcnABC123",
    )
    assert FeishuService.parse_url("https://acme.feishu.cn/wiki/wikcnXYZ?from=share") == (
        "wiki",
        "wikcnXYZ",
    )
    with pytest.raises(FeishuUnsupported):
        FeishuService.parse_url("https://acme.feishu.cn/docs/oldtoken")
    with pytest.raises(FeishuUnsupported, match="附件链接"):
        FeishuService.parse_url("https://acme.feishu.cn/file/OJ65bdtciol2RGxy7oCcBl4nnNd")
    with pytest.raises(FeishuUnsupported, match="表格"):
        FeishuService.parse_url("https://acme.feishu.cn/sheets/shtcnABC")
    with pytest.raises(FeishuInvalidURL):
        FeishuService.parse_url("https://example.com/not-a-feishu-doc")


async def test_feishu_status_reports_configuration(auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "feishu_app_id", "")
    monkeypatch.setattr(settings, "feishu_app_secret", "")
    async with _client() as client:
        resp = await client.get("/api/v1/feishu/status", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["configured"] is False


async def test_feishu_import_requires_configuration(auth_headers, monkeypatch):
    monkeypatch.setattr(settings, "feishu_app_id", "")
    monkeypatch.setattr(settings, "feishu_app_secret", "")
    async with _client() as client:
        resp = await client.post(
            "/api/v1/feishu/import",
            headers=auth_headers,
            json={"url": f"https://acme.feishu.cn/docx/{TOKEN}"},
        )
    assert resp.status_code == 503, resp.text
    assert "FEISHU_APP_ID" in resp.json()["detail"]


async def test_feishu_import_rejects_invalid_url(auth_headers, feishu_configured):
    async with _client() as client:
        resp = await client.post(
            "/api/v1/feishu/import",
            headers=auth_headers,
            json={"url": "https://example.com/not-a-feishu-doc"},
        )
    assert resp.status_code == 400, resp.text
    assert "飞书文档链接" in resp.json()["detail"]


async def test_feishu_import_and_resync_is_idempotent(
    auth_headers, feishu_configured, db_session, monkeypatch
):
    versions = [
        FeishuDocument(
            title="飞书测试文档",
            doc_token=TOKEN,
            url=f"https://acme.feishu.cn/docx/{TOKEN}",
            content="第一版：AgentForge 使用 pgvector 做向量检索。",
        ),
        FeishuDocument(
            title="飞书测试文档（改名）",
            doc_token=TOKEN,
            url=f"https://acme.feishu.cn/docx/{TOKEN}",
            content="第二版：AgentForge 新增飞书文档导入，支持重同步。",
        ),
    ]
    calls = []

    async def fake_fetch(url: str):
        calls.append(url)
        return versions[min(len(calls) - 1, len(versions) - 1)]

    monkeypatch.setattr(FeishuService, "fetch_document_by_url", staticmethod(fake_fetch))

    async with _client() as client:
        first = await client.post(
            "/api/v1/feishu/import",
            headers=auth_headers,
            json={"url": versions[0].url},
        )
        assert first.status_code == 200, first.text
        assert first.json()["chunk_count"] >= 1
        assert first.json()["status"] == "indexed"

        second = await client.post(
            "/api/v1/feishu/import",
            headers=auth_headers,
            json={"url": versions[0].url},
        )
        assert second.status_code == 200, second.text
        assert second.json()["chunk_count"] >= 1

        listed = await client.get("/api/v1/documents/", headers=auth_headers)
        assert listed.status_code == 200, listed.text
        documents = listed.json()["documents"]
        assert len(documents) == 1
        assert documents[0]["source"] == "feishu"
        assert documents[0]["url"] == versions[0].url
        assert "改名" in documents[0]["file_name"]

    result = await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.user_id == settings.default_user_id)
    )
    chunks = result.scalars().all()
    assert chunks
    assert all("第二版" in chunk.content for chunk in chunks)
    assert all(chunk.chunk_metadata["feishu_doc_token"] == TOKEN for chunk in chunks)


async def test_feishu_empty_document_clears_old_chunks(
    auth_headers, feishu_configured, db_session, monkeypatch
):
    versions = [
        FeishuDocument(
            title="会被清空的文档",
            doc_token=TOKEN,
            url=f"https://acme.feishu.cn/docx/{TOKEN}",
            content="旧内容还在知识库里。",
        ),
        FeishuDocument(
            title="会被清空的文档",
            doc_token=TOKEN,
            url=f"https://acme.feishu.cn/docx/{TOKEN}",
            content="",
        ),
    ]
    calls = []

    async def fake_fetch(url: str):
        calls.append(url)
        return versions[min(len(calls) - 1, len(versions) - 1)]

    monkeypatch.setattr(FeishuService, "fetch_document_by_url", staticmethod(fake_fetch))

    async with _client() as client:
        first = await client.post(
            "/api/v1/feishu/import", headers=auth_headers, json={"url": versions[0].url}
        )
        assert first.status_code == 200, first.text

        second = await client.post(
            "/api/v1/feishu/import", headers=auth_headers, json={"url": versions[0].url}
        )
        assert second.status_code == 200, second.text
        assert second.json()["chunk_count"] == 0
        assert second.json()["status"] == "empty"

    result = await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.user_id == settings.default_user_id)
    )
    assert result.scalars().all() == []
