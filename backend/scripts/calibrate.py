import asyncio
from ..app.core.database import AsyncSessionLocal
from ..app.services.vector_service import VectorService

queries = [
    "RAG 检索增强生成是什么",
    "pgvector 向量检索怎么用",
    "新能源汽车行业竞争格局",
    "LangGraph 多智能体工作流",
    "项目技术栈怎么选型",
    "二手车的市场规模",
]

async def main():
    async with AsyncSessionLocal() as db:
        for q in queries:
            results = await VectorService.search_similar(db, q, top_k=5)
            print(f"\n问题: {q}")
            for r in results:
                print(f"  {r['score']:.3f} | {r['source_file']} | {r['content'][:28]}")

asyncio.run(main())