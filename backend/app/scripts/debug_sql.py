import asyncio
import numpy as np
from sqlalchemy import select
from app.core.database import AsyncSessionLocal
from app.models.document_chunk import DocumentChunk
from app.services.vector_service import get_embedding_model

async def main():
    model = get_embedding_model()
    query = "RAG 检索增强生成是什么"
    q_np = model.encode([query], convert_to_numpy=True)[0]   # numpy
    q_list = q_np.tolist()                                    # 模拟 search_similar 传参

    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(DocumentChunk).where(DocumentChunk.user_id == "default_user")
        )).scalars().all()

        # a. numpy 手算
        scored = []
        for c in rows:
            v = np.asarray(c.embedding, dtype=np.float32)
            sim = float(np.dot(q_np, v) / (np.linalg.norm(q_np) * np.linalg.norm(v)))
            scored.append((sim, c.source_file, c.content[:16]))
        scored.sort(reverse=True)
        print("=== a. numpy 手算 top5 ===")
        for sim, f, head in scored[:5]:
            print(f"  {sim:.4f} | {f} | {head}")

        # b. 同一向量 tolist() 走 SQL
        stmt = select(
            DocumentChunk,
            DocumentChunk.embedding.cosine_distance(q_list).label("distance")
        ).where(DocumentChunk.user_id == "default_user").order_by("distance").limit(5)
        rows2 = (await db.execute(stmt)).all()
        print("=== b. SQL(tolist向量) top5 ===")
        for row in rows2:
            print(f"  {1 - row.distance:.4f} | {row.DocumentChunk.source_file} | {row.DocumentChunk.content[:16]}")

        # c. q_list 转回 numpy 再手算（排除 numpy/list 精度差异）
        q2 = np.asarray(q_list, dtype=np.float32)
        scored2 = []
        for c in rows:
            v = np.asarray(c.embedding, dtype=np.float32)
            sim = float(np.dot(q2, v) / (np.linalg.norm(q2) * np.linalg.norm(v)))
            scored2.append((sim, c.source_file, c.content[:16]))
        scored2.sort(reverse=True)
        print("=== c. q_list转numpy手算 top5 ===")
        for sim, f, head in scored2[:5]:
            print(f"  {sim:.4f} | {f} | {head}")

asyncio.run(main())
