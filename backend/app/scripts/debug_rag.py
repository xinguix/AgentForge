import asyncio
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.document_chunk import DocumentChunk
from app.services.vector_service import VectorService

async def main():
    async with AsyncSessionLocal() as db:
        # 1. RAG PDF 的块是否正常（向量是否全零、内容是否完整）
        stmt = select(DocumentChunk).where(DocumentChunk.source_file == "从零搭建生产级RAG.pdf")
        rows = (await db.execute(stmt)).scalars().all()
        print("RAG PDF 块数:", len(rows))
        for c in rows:
            emb = c.embedding if c.embedding is not None else []
            nonzero = sum(1 for x in emb if x != 0)
            meta = c.chunk_metadata or {}
            print(f"  块{meta.get('chunk_index')} 页{meta.get('page_number')} | 向量len={len(emb)} 非零数={nonzero} | {c.content[:22]!r}")

        # 2. top_k=10 看 RAG 块实际排名
        for q in ["RAG 检索增强生成是什么", "pgvector 向量检索怎么用"]:
            results = await VectorService.search_similar(db, q, top_k=10)
            print(f"\n问题: {q}")
            for r in results:
                mark = "★RAG" if "RAG" in r["source_file"] else "   "
                print(f"  {mark} {r['score']:.3f} | {r['source_file']} | {r['content'][:26]}")

asyncio.run(main())
