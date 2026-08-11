import asyncio
from app.core.database import AsyncSessionLocal
from app.core.research import hybrid_search

# 串场靶场: 一个已知相关 + 两个已知无关的问题, 验证相关性过滤生效
queries = [
    "新能源汽车行业竞争格局",  # 无关: 知识库只有 RAG/LangGraph/FastAPI 文档
    "二手车的市场规模",        # 无关
    "RAG 检索增强生成是什么",   # 相关
]

async def main():
    async with AsyncSessionLocal() as db:
        for q in queries:
            print(f"\n===== 问题: {q} =====")
            result = await hybrid_search(q, db)
            print(result[:1200])

asyncio.run(main())
