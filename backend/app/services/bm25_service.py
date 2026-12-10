"""BM25 关键词召回（稀疏检索）。

和向量检索的分工：
- 向量：按语义找，能处理同义改写，但对 p95、版本号、专有名词不敏感；
- BM25：按词找，精确命中关键词，但不懂同义词。

BM25 索引放在进程内存里。当前知识库是百级文档块，重建成本很低；
上传/删除文档时调用 invalidate_bm25_index() 让缓存失效，下一次查询自动重建。
"""
import asyncio
import logging
import re
from typing import Any, Dict, List, Optional

import jieba
from rank_bm25 import BM25Okapi
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..models.document_chunk import DocumentChunk

logger = logging.getLogger(__name__)

# 英文/数字/版本号整体保留，例如 p95、RAG、v1.5、bge-reranker-base
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._+#-]*|\d+(?:\.\d+)*")
# 连续中文交给 jieba 分词
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")

# 只去掉高频虚词/疑问词；不要把“检索、精排、通过率”这类实词删掉
_STOPWORDS = {
    "的", "了", "是", "在", "和", "与", "及", "或", "等", "这", "那",
    "有", "对", "为", "从", "到", "中", "上", "下", "里", "外",
    "我们", "你", "我", "他", "她", "它", "吗", "呢", "啊", "吧",
    "什么", "怎么", "如何", "多少", "为什么", "哪些", "哪个", "一下",
    "一个", "可以", "需要", "进行", "通过", "使用", "以及", "并且",
    "但是", "因为", "所以", "如果", "就是", "还是", "已经", "没有",
    "不是", "这个", "那个", "这些", "那些", "其中", "然后", "现在",
    "时候", "问题", "内容", "方法", "方面", "情况",
}

_index_lock = asyncio.Lock()
_indexes: Dict[str, "_BM25Index"] = {}


class _BM25Index:
    """一个用户的一份内存索引。"""

    def __init__(self, chunks: List[Dict[str, Any]], bm25: Optional[BM25Okapi]):
        self.chunks = chunks
        self.bm25 = bm25


def tokenize(text: str) -> List[str]:
    """BM25 的中文分词入口，索引和查询必须使用同一套规则。"""
    if not text:
        return []

    text = text.lower()
    tokens: List[str] = []

    # 英文/数字先整体抽出来，避免 jieba 把 p95 切成 p + 95
    for match in _ASCII_TOKEN_RE.finditer(text):
        tokens.append(match.group(0))

    # 中文用搜索模式，会同时产出“向量 / 检索 / 向量检索”这类重叠词，召回更好
    for match in _CJK_RE.finditer(text):
        for token in jieba.lcut_for_search(match.group(0)):
            token = token.strip()
            if len(token) < 2:
                continue
            if token in _STOPWORDS:
                continue
            tokens.append(token)

    return tokens


async def invalidate_bm25_index(user_id: Optional[str] = None) -> None:
    """让索引失效；user_id 为空表示清空全部用户。"""
    async with _index_lock:
        if user_id is None:
            _indexes.clear()
        else:
            _indexes.pop(user_id, None)


async def _build_index(db: AsyncSession, user_id: str) -> _BM25Index:
    # 只取 BM25 需要的列，不把 512 维 embedding 读进内存
    stmt = select(
        DocumentChunk.id,
        DocumentChunk.content,
        DocumentChunk.source_file,
        DocumentChunk.chunk_metadata,
    ).where(DocumentChunk.user_id == user_id)
    rows = (await db.execute(stmt)).all()

    chunks: List[Dict[str, Any]] = []
    corpus: List[List[str]] = []
    for row in rows:
        tokens = tokenize(row.content)
        if not tokens:
            continue
        metadata = row.chunk_metadata if isinstance(row.chunk_metadata, dict) else {}
        chunks.append({
            "id": row.id,
            "content": row.content,
            "source_file": row.source_file,
            "page_number": metadata.get("page_number"),
            "heading": metadata.get("heading"),
        })
        corpus.append(tokens)

    if not corpus:
        logger.info("BM25 索引为空：user_id=%s 没有可分词的知识块", user_id)
        return _BM25Index([], None)

    logger.info("BM25 索引构建完成：user_id=%s, chunks=%d", user_id, len(corpus))
    return _BM25Index(chunks, BM25Okapi(corpus))


async def _get_index(db: AsyncSession, user_id: str) -> _BM25Index:
    index = _indexes.get(user_id)
    if index is not None:
        return index

    async with _index_lock:
        # 双重检查：等锁期间可能已有别的协程建好
        index = _indexes.get(user_id)
        if index is None:
            index = await _build_index(db, user_id)
            _indexes[user_id] = index
    return index


class BM25Service:
    @staticmethod
    async def search(
        db: AsyncSession,
        query: str,
        user_id: str = settings.default_user_id,
        top_k: int = settings.bm25_top_k,
    ) -> List[Dict[str, Any]]:
        """返回按 BM25 分数降序排列的候选块，字段与向量检索保持兼容。"""
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        index = await _get_index(db, user_id)
        if index.bm25 is None:
            return []

        scores = index.bm25.get_scores(query_tokens)
        ranked = sorted(enumerate(scores), key=lambda item: item[1], reverse=True)

        hits: List[Dict[str, Any]] = []
        for idx, score in ranked[:max(1, top_k)]:
            # BM25Okapi 对高频词可能给 0/负分，这种候选没有召回价值
            if score <= 0:
                break
            hit = dict(index.chunks[idx])
            hit["score"] = round(float(score), 4)
            hit["channel"] = "bm25"
            hits.append(hit)
        return hits
