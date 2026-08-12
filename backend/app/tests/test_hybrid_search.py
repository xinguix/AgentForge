"""
D3/D4 回归风险锁定：检索阈值过滤 + 工具白名单通道开关。
这三个用例不需要真联网（web 被 fake_web 替换），也不依赖外部 API。
"""
import uuid

from sqlalchemy import delete, select

from app.core.config import settings
from app.core.research import hybrid_search
from app.models.document_chunk import DocumentChunk
from app.services.vector_service import get_embedding_model


async def _seed_document_chunks(db, texts, source_file="test_kb.md"):
    """用真实 BGE 模型向量化并写入测试库（与生产 index_document 同一模型，分数可信）"""
    model = get_embedding_model()
    embeddings = model.encode(texts, convert_to_numpy=True)
    for i, (text_content, emb) in enumerate(zip(texts, embeddings)):
        db.add(DocumentChunk(
            id=str(uuid.uuid4()),
            source_file=source_file,
            user_id=settings.default_user_id,
            content=text_content,
            chunk_metadata={"page_number": 1, "chunk_index": i},
            embedding=emb.tolist(),
        ))
    await db.commit()


async def test_threshold_filters_irrelevant(db_session, fake_web):
    """阈值过滤：相关查询命中知识库，无关查询整批低于阈值被过滤"""
    await _seed_document_chunks(db_session, [
        "RAG 检索增强生成（Retrieval-Augmented Generation）结合向量检索与大语言模型，"
        "先检索相关文档片段，再作为上下文生成回答，解决大模型知识陈旧与幻觉问题。",
        "LangGraph 通过图结构编排 LLM 应用的执行流程，用状态机管理节点之间的条件分支与循环。",
    ])

    # 相关查询 → 应命中知识库块
    result = await hybrid_search("RAG 检索增强生成是什么", db_session, use_web=True, use_kb=True)
    assert "【企业内部知识库】" in result
    assert "test_kb.md" in result

    # 无关查询（标定实测相似度 <= 0.447 < 阈值 0.50）→ 整批过滤
    result = await hybrid_search("二手车的市场规模", db_session, use_web=True, use_kb=True)
    assert "【企业内部知识库】未找到相关内容" in result


async def test_whitelist_web_only(db_session, fake_web):
    """工具白名单 web-only：只走联网通道，知识库通道不开（fake_web 恰好证明调用发生）"""
    await _seed_document_chunks(db_session, [
        "RAG 检索增强生成（Retrieval-Augmented Generation）结合向量检索与大语言模型。",
    ])

    # 知识库里明明有数据，但 kb 通道被关 → 输出里不能出现知识库章节
    result = await hybrid_search("RAG 是什么", db_session, use_web=True, use_kb=False)
    assert "【互联网搜索结果】" in result
    assert "【企业内部知识库】" not in result
    assert len(fake_web) == 1  # web 通道被调用了


async def test_whitelist_kb_only(db_session, fake_web):
    """工具白名单 kb-only：只走知识库通道，web 通道根本没开（fake_web 零调用）"""
    await _seed_document_chunks(db_session, [
        "RAG 检索增强生成（Retrieval-Augmented Generation）结合向量检索与大语言模型。",
    ])

    result = await hybrid_search("RAG 是什么", db_session, use_web=False, use_kb=True)
    assert "【企业内部知识库】" in result
    assert "【互联网搜索结果】" not in result
    assert fake_web == []  # web 通道零调用，白名单互斥生效
