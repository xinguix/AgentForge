import asyncio
import numpy as np
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.document_chunk import DocumentChunk
from app.services.vector_service import get_embedding_model

async def main():
    model = get_embedding_model()
    q = model.encode(["RAG 检索增强生成是什么"], convert_to_numpy=True)[0]

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(DocumentChunk).where(DocumentChunk.user_id == "default_user")
        )).scalars().all()

        scored = []
        for c in rows:
            v = np.asarray(c.embedding, dtype=np.float32)
            sim = float(np.dot(q, v) / (np.linalg.norm(q) * np.linalg.norm(v)))
            scored.append((sim, c.source_file, c.content[:18]))

        scored.sort(reverse=True)
        print("Python 手算相似度 top12:")
        for sim, f, head in scored[:12]:
            mark = "★RAG" if "RAG" in f else "   "
            print(f"  {mark} {sim:.4f} | {f} | {head}")

        # RAG 块在排名中的位置
        rag_ranks = [(i, s) for i, (s, f, _) in enumerate(scored) if "RAG" in f]
        print("\nRAG 块总排名:", rag_ranks)

asyncio.run(main())
