import re

from sqlalchemy.engine import row
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete, func
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sentence_transformers import SentenceTransformer
import numpy as np
from typing import Dict, List,Any, Optional
import asyncio

from ..models.document_chunk import DocumentChunk
from ..core.config import settings
from .bm25_service import invalidate_bm25_index

#1.全局单例Embedding 模型（懒加载）
_embedding_model = None

def get_embedding_model():
    """获取本地Embedding 模型单例"""
    global _embedding_model
    if _embedding_model is None:
        #使用CPU加载BGE-small模型
        #注意：首次加载会下载约400MB的模型文件
        _embedding_model = SentenceTransformer('BAAI/bge-small-zh-v1.5', device='cpu')
    return _embedding_model

#2.分块器配置
def get_text_splitter():
    """获取文本分块器"""
    return RecursiveCharacterTextSplitter(
        chunk_size=500,  #每块最多500字符
        chunk_overlap=50,  #重叠50字符，保证上下文连贯
        #分隔符
        separators=[
            "\n#", "\n##", "\n###", #优先识别markdown的标题
            "\n\n", "\n", "。", "!","?"," ",""
        ]
    )

#3.核心业务逻辑
class VectorService:

    @staticmethod
    async def index_document(
        db: AsyncSession,
        file_path: str,
        file_name: str,
        pages: List[tuple[int, str]],
        user_id: str = settings.default_user_id,
        metadata: Dict[str, Any] = None,
        replace_metadata: Optional[Dict[str, str]] = None,
    ) -> int:
        """
        将文档内容分块、向量化、存入数据库
        返回：插入的块数量

        replace_metadata：可选，按 metadata 键值删除旧块后再写入。
        飞书重同步用它按 feishu_doc_token 做幂等替换；删除和插入在同一个事务里。
        """
        #1.分块
        splitter = get_text_splitter()
        model = get_embedding_model()

        chunk_objs = []
        chunk_index = 0
        for page_no, page_text in pages:
            if not page_text:
                continue
            chunks = splitter.split_text(page_text)
            if not chunks:
                continue

            #3.批量生成向量（一次性算完所有段落，比逐条快）
            #bge建议检索时给query加"query："前缀，但索引阶段用默认即可
            embeddings = model.encode(chunks, convert_to_numpy=True)
            #convert_to_numpy=True：返回numpy数组（而非PyTorch张量），后面好转成list

            #4.构造数据库对象并批量插入
            for chunk_text, embedding_vector in zip(chunks, embeddings):
                #zip：把文本和向量按位置配对（第1段文本↔第1个向量）
                #提取markdown标题：块内可能有多个标题，取最后一个（粒度最细的小节）
                heading = None
                for _m in re.finditer(r"^#{1,6}\s+(.+)$", chunk_text, re.MULTILINE):
                    heading = _m.group(1).strip()
                chunk_metadata = {"page_number": page_no, "chunk_index": chunk_index, "heading": heading}
                if metadata:
                    chunk_metadata.update(metadata)
                chunk_objs.append(DocumentChunk(
                    source_file=file_name,
                    user_id=user_id,
                    content=chunk_text,
                    chunk_metadata=chunk_metadata,
                    embedding=embedding_vector.tolist(),  #numpy数组转成python列表
                ))
                chunk_index += 1

        if not chunk_objs:
            #飞书文档被清空时也要删掉旧块，否则旧答案会残留在知识库里
            if replace_metadata:
                await db.execute(VectorService._replace_filter(user_id, replace_metadata))
                await db.commit()
                await invalidate_bm25_index(user_id)
            return 0

        if replace_metadata:
            #删除旧版本和插入新版本在同一个事务里，避免重同步中途失败留下空知识库
            await db.execute(VectorService._replace_filter(user_id, replace_metadata))

        db.add_all(chunk_objs)
        #add_all批量注册对象，commit时一次性写库（比逐条插入快）
        await db.commit()

        #新块入库后 BM25 索引立即失效，下一次查询自动重建，避免关键词召回漏掉新文档
        await invalidate_bm25_index(user_id)

        return len(chunk_objs)

    @staticmethod
    def _replace_filter(user_id: str, replace_metadata: Dict[str, str]):
        """构造按 metadata 键值删除旧块的 where 条件。"""
        conditions = [
            DocumentChunk.chunk_metadata.op("->>")(key) == value
            for key, value in replace_metadata.items()
        ]
        return delete(DocumentChunk).where(
            DocumentChunk.user_id == user_id,
            *conditions,
        )

    @staticmethod
    async def search_similar(
            db: AsyncSession,
            query: str,
            user_id: str = settings.default_user_id,
            top_k: int = 3
    ) -> List[str]:
        """向量检索： 根据用户问题，在知识库中查找最相关的文档片段"""
        # 1.将用户问题向量化
        model = get_embedding_model()
        query_embeddings = model.encode([query], convert_to_numpy=True)[0].tolist()

        # 2.执行pgvector 的余弦相似度搜索
        # 使用<->操作符（余弦距离）
        stmt = select(
            DocumentChunk,
            DocumentChunk.embedding.cosine_distance(query_embeddings).label("distance")
        ).where(
            DocumentChunk.user_id == user_id,
        ).order_by("distance"
        ).limit(top_k)

        result = await db.execute(stmt)
        rows = result.all()
        #返回 id：混合检索要按 chunk_id 去重，而不是按内容字符串
        return [{"id": row.DocumentChunk.id,
                 "content" : row.DocumentChunk.content,
                 "source_file" : row.DocumentChunk.source_file,
                 "page_number" : (row.DocumentChunk.chunk_metadata or {}).get("page_number"),
                 "heading" : (row.DocumentChunk.chunk_metadata or {}).get("heading"),
                 "score": round(1 - row.distance, 4) #保留4位小数
                 }
                for row in rows
                ]

    @staticmethod
    async def list_documents(db: AsyncSession, user_id: str = settings.default_user_id) -> List[dict]:
        """列出该用户已入库的所有文档（文件名聚合）"""
        stmt = select(
            DocumentChunk.source_file,
            func.count(DocumentChunk.id).label("chunk_count"),
            func.sum(func.length(DocumentChunk.content)).label("total_chars"),
            func.max(DocumentChunk.created_at).label("last_time"),
            #目前来源信息只存在 chunk metadata 里，按文件聚合时取任意一条即可
            func.max(DocumentChunk.chunk_metadata.op("->>")("source")).label("source"),
            func.max(DocumentChunk.chunk_metadata.op("->>")("feishu_url")).label("source_url"),
        ).where(
            DocumentChunk.user_id == user_id
        ).group_by(
            DocumentChunk.source_file
        ).order_by(
            func.max(DocumentChunk.created_at).desc()
        )
        result = await db.execute(stmt)
        rows = result.all()
        return [
            {
                "file_name": row.source_file,
                "chunk_count": row.chunk_count,
                "total_chars": int(row.total_chars or 0),
                "last_time": row.last_time.strftime("%Y-%m-%d %H:%M:%S") if row.last_time else "",
                "source": row.source or "upload",
                "url": row.source_url or "",
            }
            for row in rows
        ]

    @staticmethod
    async def delete_document(db: AsyncSession, source_file: str, user_id: str = settings.default_user_id) -> int:
        """删除某个文档的全部向量分块，返回删除的块数"""
        stmt = delete(DocumentChunk).where(
            DocumentChunk.source_file == source_file,
            DocumentChunk.user_id == user_id
        )
        result = await db.execute(stmt)
        await db.commit()

        #删除后同步清掉 BM25 缓存，否则内存索引里仍留着已删除文档
        await invalidate_bm25_index(user_id)

        return result.rowcount or 0