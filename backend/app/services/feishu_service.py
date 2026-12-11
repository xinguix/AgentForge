"""飞书文档接入：单篇链接导入。

边界说明：
- 面试演示只做「粘贴链接 → 拉正文 → 复用现有 RAG 入库」，不做整库同步和事件订阅。
- 认证用企业自建应用的 tenant_access_token；应用必须被加进目标文档/知识库，否则飞书返回无权限。
- 文档身份用 feishu_doc_token 写进 chunk metadata；重同步按 token 删旧块，避免改标题后重复入库。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from .vector_service import VectorService

# 飞书文档链接里常见的路径：/docx/<token>、/wiki/<node_token>、/docs/<token>（旧版）
_DOCX_PATH_RE = re.compile(r"/docx/([A-Za-z0-9_-]+)")
_WIKI_PATH_RE = re.compile(r"/wiki/([A-Za-z0-9_-]+)")
_DOCS_PATH_RE = re.compile(r"/docs/([A-Za-z0-9_-]+)")
#云盘附件和表格类链接：能识别，但当前不支持直接读正文
_FILE_PATH_RE = re.compile(r"/file/([A-Za-z0-9_-]+)")
_OTHER_DOC_PATH_RE = re.compile(r"/(sheets|base|mindnotes|slides)/([A-Za-z0-9_-]+)")

_PERMISSION_HINTS = ("permission", "forbidden", "access denied", "no permission", "权限", "无权限")
_NOT_FOUND_HINTS = ("not found", "not exist", "does not exist", "不存在", "未找到")


class FeishuError(Exception):
    """飞书接入的可预期错误；status_code 直接映射到 HTTP 响应。"""

    status_code = 502


class FeishuNotConfigured(FeishuError):
    status_code = 503


class FeishuInvalidURL(FeishuError):
    status_code = 400


class FeishuUnsupported(FeishuError):
    status_code = 400


class FeishuAuthError(FeishuError):
    status_code = 502


class FeishuPermissionError(FeishuError):
    status_code = 403


class FeishuNotFound(FeishuError):
    status_code = 404


@dataclass(frozen=True)
class FeishuDocument:
    """拉取后的飞书文档；content 已经是纯文本。"""

    title: str
    doc_token: str
    url: str
    content: str
    obj_type: str = "docx"
    truncated: bool = False


class FeishuService:
    # tenant_access_token 有效期通常 2 小时；进程内缓存，提前 60 秒过期
    _token_cache: Dict[str, tuple[str, float]] = {}

    # ---------- 配置与 token ----------
    @staticmethod
    def is_configured() -> bool:
        return bool(settings.feishu_app_id.strip() and settings.feishu_app_secret.strip())

    @classmethod
    def _ensure_configured(cls) -> None:
        if not cls.is_configured():
            raise FeishuNotConfigured(
                "未配置飞书应用：请在 .env 填写 FEISHU_APP_ID 和 FEISHU_APP_SECRET，然后重启 backend"
            )

    @staticmethod
    def base_url() -> str:
        """飞书/Lark 的 OpenAPI 根地址；也允许直接配置完整 base url。"""
        domain = (settings.feishu_domain or "feishu").strip().rstrip("/")
        if domain.startswith("http://") or domain.startswith("https://"):
            return domain if domain.endswith("/open-apis") else domain + "/open-apis"
        if domain.lower() == "lark":
            return "https://open.larksuite.com/open-apis"
        return "https://open.feishu.cn/open-apis"

    @classmethod
    async def _get_tenant_access_token(cls) -> str:
        cls._ensure_configured()
        cache_key = settings.feishu_app_id
        now = time.time()
        cached = cls._token_cache.get(cache_key)
        if cached and cached[1] > now:
            return cached[0]

        #飞书是国内服务，不能继承容器里的 HTTP(S)_PROXY；否则请求会被代理拒绝
        async with httpx.AsyncClient(
            base_url=cls.base_url(), timeout=20, trust_env=False
        ) as client:
            resp = await client.post(
                "/auth/v3/tenant_access_token/internal",
                json={
                    "app_id": settings.feishu_app_id,
                    "app_secret": settings.feishu_app_secret,
                },
            )

        data = cls._json_or_error(resp, "获取 tenant_access_token 失败")
        if data.get("code") != 0:
            raise FeishuAuthError(
                f"飞书应用认证失败：{data.get('msg', '未知错误')}；请检查 FEISHU_APP_ID / FEISHU_APP_SECRET"
            )

        token = data.get("tenant_access_token")
        if not token:
            raise FeishuAuthError("飞书应用认证失败：响应里没有 tenant_access_token")
        expire = int(data.get("expire") or 7200)
        cls._token_cache[cache_key] = (token, now + max(60, expire - 60))
        return token

    # ---------- HTTP ----------
    @staticmethod
    def _json_or_error(resp: httpx.Response, action: str) -> Dict[str, Any]:
        try:
            data = resp.json()
        except Exception as exc:
            raise FeishuError(f"{action}：飞书返回非 JSON（HTTP {resp.status_code}）") from exc
        if resp.status_code >= 400 and not isinstance(data, dict):
            raise FeishuError(f"{action}：HTTP {resp.status_code}")
        return data

    @classmethod
    async def _request(cls, method: str, path: str, **kwargs: Any) -> Dict[str, Any]:
        token = await cls._get_tenant_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(
            base_url=cls.base_url(), timeout=30, trust_env=False
        ) as client:
            resp = await client.request(method, path, headers=headers, **kwargs)

        data = cls._json_or_error(resp, "飞书接口调用失败")
        code = data.get("code", 0)
        msg = data.get("msg") or data.get("message") or "未知错误"
        text = f"{msg} {data}".lower()

        if code != 0:
            if resp.status_code in (401, 403) or any(h in text for h in _PERMISSION_HINTS):
                raise FeishuPermissionError(
                    f"飞书无权限读取该文档：{msg}；请把应用加为文档协作者（知识库则加为空间成员）"
                )
            if resp.status_code == 404 or any(h in text for h in _NOT_FOUND_HINTS):
                raise FeishuNotFound(f"飞书文档不存在或应用无权访问：{msg}")
            raise FeishuError(f"飞书接口错误：{msg}（code={code}）")

        if resp.status_code >= 400:
            raise FeishuError(f"飞书接口错误：HTTP {resp.status_code}")
        return data

    # ---------- 文档解析 ----------
    @staticmethod
    def parse_url(url: str) -> tuple[str, str]:
        """返回 (类型, token)；类型为 docx / wiki。"""
        parsed = urlparse((url or "").strip())
        path = parsed.path or ""

        match = _DOCX_PATH_RE.search(path)
        if match:
            return "docx", match.group(1)

        match = _WIKI_PATH_RE.search(path)
        if match:
            return "wiki", match.group(1)

        if _DOCS_PATH_RE.search(path):
            raise FeishuUnsupported(
                "暂不支持旧版 /docs/ 链接；请使用新版 /docx/ 或 /wiki/ 链接，或先导出文件上传"
            )

        if _FILE_PATH_RE.search(path):
            raise FeishuUnsupported(
                "这是云盘附件链接（/file/），不是在线文档，接口读不到正文。"
                "请先在飞书里把文件「转为在线文档」，或新建文档粘贴内容后使用 /docx/ 链接"
            )

        if _OTHER_DOC_PATH_RE.search(path):
            raise FeishuUnsupported(
                "暂不支持表格/多维表格/思维笔记/幻灯片链接；请转为新版文档 /docx/，或导出后上传"
            )

        raise FeishuInvalidURL(
            "无法识别飞书文档链接；请粘贴形如 https://xxx.feishu.cn/docx/... 或 /wiki/... 的链接"
        )

    @classmethod
    async def fetch_docx_raw_content(cls, document_id: str) -> str:
        data = await cls._request(
            "GET", f"/docx/v1/documents/{document_id}/raw_content"
        )
        content = (data.get("data") or {}).get("content") or ""
        return content.strip()

    @classmethod
    async def fetch_docx_title(cls, document_id: str) -> str:
        """取文档标题；接口失败时退回一个可读的占位标题，不阻塞正文导入。"""
        try:
            data = await cls._request("GET", f"/docx/v1/documents/{document_id}")
            document = (data.get("data") or {}).get("document") or {}
            title = (document.get("title") or "").strip()
            if title:
                return title
        except FeishuError:
            pass
        return f"飞书文档 {document_id[:8]}"

    @classmethod
    async def resolve_wiki_node(cls, node_token: str) -> Dict[str, Any]:
        data = await cls._request(
            "GET",
            "/wiki/v2/spaces/get_node",
            params={"token": node_token, "obj_type": "wiki"},
        )
        node = (data.get("data") or {}).get("node") or {}
        if not node:
            raise FeishuNotFound("飞书知识库节点不存在或应用无权访问")
        return node

    @classmethod
    async def fetch_document_by_url(cls, url: str) -> FeishuDocument:
        """解析链接、拉正文并做长度上限处理。"""
        #先校验链接格式，再检查配置：链接写错时给出 400，而不是含糊的 503
        kind, token = cls.parse_url(url)
        cls._ensure_configured()

        if kind == "wiki":
            node = await cls.resolve_wiki_node(token)
            obj_type = (node.get("obj_type") or "").lower()
            obj_token = node.get("obj_token") or ""
            title = (node.get("title") or "").strip() or f"飞书文档 {token[:8]}"
            if obj_type != "docx":
                raise FeishuUnsupported(
                    f"知识库节点类型是 {obj_type or '未知'}，目前只支持新版文档 docx；"
                    "表格/多维表格请先导出后上传"
                )
            if not obj_token:
                raise FeishuNotFound("飞书知识库节点没有返回 obj_token")
            content = await cls.fetch_docx_raw_content(obj_token)
            return cls._build_document(title, obj_token, url, content, obj_type="docx")

        title = await cls.fetch_docx_title(token)
        content = await cls.fetch_docx_raw_content(token)
        return cls._build_document(title, token, url, content, obj_type="docx")

    @staticmethod
    def _build_document(
        title: str, doc_token: str, url: str, content: str, obj_type: str
    ) -> FeishuDocument:
        content = (content or "").strip()
        max_chars = max(1000, int(settings.feishu_max_doc_chars))
        truncated = len(content) > max_chars
        if truncated:
            content = content[:max_chars]
        return FeishuDocument(
            title=title.strip() or f"飞书文档 {doc_token[:8]}",
            doc_token=doc_token,
            url=url.strip(),
            content=content,
            obj_type=obj_type,
            truncated=truncated,
        )

    # ---------- 入库 ----------
    @classmethod
    async def import_document(cls, db: AsyncSession, url: str) -> Dict[str, Any]:
        """导入或重同步一篇飞书文档；重复调用是幂等的。"""
        document = await cls.fetch_document_by_url(url)
        source_file = f"{document.title}（飞书）"
        metadata = {
            "source": "feishu",
            "feishu_doc_token": document.doc_token,
            "feishu_url": document.url,
            "feishu_obj_type": document.obj_type,
            "title": document.title,
            "synced_at": datetime.now().isoformat(timespec="seconds"),
        }

        chunk_count = await VectorService.index_document(
            db=db,
            file_path=f"feishu://{document.doc_token}",
            file_name=source_file,
            pages=[(None, document.content)],
            user_id=settings.default_user_id,
            metadata=metadata,
            # 同一个飞书文档重同步时，先删旧块，避免标题/正文变化产生重复
            replace_metadata={"feishu_doc_token": document.doc_token},
        )

        return {
            "title": document.title,
            "doc_token": document.doc_token,
            "url": document.url,
            "source_file": source_file,
            "chunk_count": chunk_count,
            "char_count": len(document.content),
            "content_preview": document.content[:500],
            "truncated": document.truncated,
            "status": "indexed" if chunk_count else "empty",
        }
