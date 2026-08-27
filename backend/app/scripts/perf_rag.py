"""
知识库检索链路压测（perf_rag.py）
--------------------------------
和 perf_health.py 的区别：health 只测网络/框架层（/health 直接 return dict，无业务）。
本脚本压的是真实的「知识库检索管道」——把 research.py 里的三步原样搬过来：

    1. embed   : bge-small-zh-v1.5 把 query 向量化（本地 CPU，SentenceTransformer 同步调用）
    2. sql     : pgvector 余弦相似度粗召回 Top-20（rerank_candidate_k）
    3. rerank  : 过 0.50 相似度阈值后，bge-reranker-base cross-encoder 逐对精排取 Top-5

目的：定位并发下的真实瓶颈，并给出可复现的数字，而不是凭记忆写结论。
embed / rerank 都是「进程内共享的单例模型 + 同步 CPU 推理」，asyncio 并发无法把它们
并行化（GIL + CPU 争用），所以吞吐会远低于 health——这正是简历里「瓶颈定位本地推理」的依据。

运行： docker compose exec backend python app/scripts/perf_rag.py   （或 make perf-rag）
"""
import asyncio
import statistics
import time

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.config import settings
from app.core.reranker import rerank_chunks, get_reranker_model
from app.models.document_chunk import DocumentChunk
from app.services.vector_service import get_embedding_model

# 压测用的 query 池：覆盖库里真实存在的主题，保证能召回到块、能触发 rerank
QUERIES = [
    "RAG 检索增强生成是什么",
    "pgvector 向量检索怎么用",
    "LangGraph 多智能体工作流",
    "项目技术栈怎么选型",
    "相似度阈值怎么标定",
    "交叉编码器精排原理",
]

# rerank 单查询 ~17s（本地 CPU cross-encoder），所以含 rerank 的调用只取小样本，
# 否则 50 次串行会跑十几分钟且毫无新信息；不含 rerank 的路径很便宜，跑大批。
STAGE_REPEATS = 3            # 分阶段耗时取中位数的样本数
RERANK_CONCURRENCY = 4       # 含 rerank 的"带载延迟"采样 worker 数（每个 1 次，共 4 次）
NORERANK_CONCURRENCY = 10    # 不含 rerank 的吞吐压测，对齐 perf_health 的 10 并发口径
NORERANK_PER_WORKER = 20     # 每个 worker 串行 20 次 → 200 次


async def retrieve(db, query, do_rerank=True):
    """复刻 research.py 的 KB 检索三步，返回 (总耗时ms, {分阶段ms}, 候选数)。"""
    t0 = time.perf_counter()

    # 1. embed（同步 CPU，阻塞事件循环——这就是并发打不满的原因）
    model = get_embedding_model()
    e0 = time.perf_counter()
    emb = model.encode([query], convert_to_numpy=True)[0].tolist()
    embed_ms = (time.perf_counter() - e0) * 1000

    # 2. pgvector 粗召回 Top-K
    s0 = time.perf_counter()
    stmt = (
        select(DocumentChunk,
               DocumentChunk.embedding.cosine_distance(emb).label("distance"))
        .where(DocumentChunk.user_id == settings.default_user_id)
        .order_by("distance")
        .limit(settings.rerank_candidate_k)
    )
    rows = (await db.execute(stmt)).all()
    chunks = [{
        "content": r.DocumentChunk.content,
        "score": round(1 - r.distance, 4),
    } for r in rows]
    sql_ms = (time.perf_counter() - s0) * 1000

    # 阈值过滤
    hits = [c for c in chunks if c.get("score", 0.0) >= settings.vector_similarity_threshold]

    # 3. rerank（cross-encoder 逐对打分，CPU FP32——通常是最重的一步）
    r0 = time.perf_counter()
    if do_rerank and hits:
        ranked = rerank_chunks(query, hits, top_k=settings.rerank_top_k)
    else:
        ranked = sorted(hits, key=lambda c: c["score"], reverse=True)[:settings.rerank_top_k]
    rerank_ms = (time.perf_counter() - r0) * 1000

    total_ms = (time.perf_counter() - t0) * 1000
    return total_ms, {"embed": embed_ms, "sql": sql_ms, "rerank": rerank_ms}, len(hits)


async def worker(db, n, results, do_rerank):
    for i in range(n):
        q = QUERIES[i % len(QUERIES)]
        total, _, _ = await retrieve(db, q, do_rerank=do_rerank)
        results.append(total)


def summarize(lats):
    lats = sorted(lats)
    n = len(lats)
    return (f"p50={lats[n // 2]:.1f}ms  p95={lats[int(n * 0.95)]:.1f}ms  "
            f"max={lats[-1]:.1f}ms  avg={statistics.mean(lats):.1f}ms")


async def main():
    # 关掉 SQL echo，避免大批请求把日志刷屏
    try:
        from app.core.database import engine
        engine.echo = False
    except Exception:
        pass

    # 预热：一次完整检索即会把两个模型懒加载进来（embed 在第一步、reranker 在第三步），不计入测量
    print("加载本地模型（embed + rerank）预热中……")
    async with AsyncSessionLocal() as db:
        await retrieve(db, QUERIES[0])

        # —— 单请求分阶段耗时（各取中位数，看时间到底花在哪一步）——
        stages = {"embed": [], "sql": [], "rerank": []}
        cand_counts = []
        for i in range(STAGE_REPEATS):
            _, st, nc = await retrieve(db, QUERIES[i % len(QUERIES)])
            for k in stages:
                stages[k].append(st[k])
            cand_counts.append(nc)
        print("\n【单请求分阶段耗时 · 中位数】")
        print(f"  embed(bge-small 向量化) : {statistics.median(stages['embed']):.1f}ms")
        print(f"  sql(pgvector 粗召回)    : {statistics.median(stages['sql']):.1f}ms")
        print(f"  rerank(cross-encoder)   : {statistics.median(stages['rerank']):.1f}ms")
        print(f"  阈值后候选块数(触发精排): {statistics.median(cand_counts):.0f}")

        # —— 含 rerank：小样本带载延迟（串行 CPU 推理，并发几乎不加速）——
        full = []
        w0 = time.perf_counter()
        await asyncio.gather(*[worker(db, 1, full, True) for _ in range(RERANK_CONCURRENCY)])
        wall_full = time.perf_counter() - w0

        # —— 对照：去掉 rerank 的大批量吞吐（隔离精排对管道的影响）——
        nore = []
        w0 = time.perf_counter()
        await asyncio.gather(*[worker(db, NORERANK_PER_WORKER, nore, False)
                               for _ in range(NORERANK_CONCURRENCY)])
        wall_nore = time.perf_counter() - w0

        nf = len(full)
        print(f"\n【含 rerank · {RERANK_CONCURRENCY} 并发 × 1 请求 = {nf} 次（单请求延迟即接近吞吐上限）】")
        print("  " + summarize(full))
        print(f"  吞吐: {nf / wall_full:.2f} req/s (墙钟 {wall_full:.2f}s)")

        nn = len(nore)
        print(f"\n【对照 · 去掉 rerank：{NORERANK_CONCURRENCY} 并发 × {NORERANK_PER_WORKER} 请求 = {nn} 次】")
        print("  " + summarize(nore))
        print(f"  吞吐: {nn / wall_nore:.1f} req/s (墙钟 {wall_nore:.2f}s)")
        print(f"\n  → 精排是检索管道的绝对瓶颈：含 rerank 单请求 ~{statistics.median(stages['rerank']):.0f}ms，"
              f"去掉后只剩 ~{statistics.median(stages['embed'])+statistics.median(stages['sql']):.0f}ms"
              f"（本地 CPU cross-encoder 是并发下的主要瓶颈）")


asyncio.run(main())
