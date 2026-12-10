import asyncio
import time

from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .reranker import rerank_chunks
from .database import AsyncSessionLocal
from .state import AgentState
from ..services.trace_service import TraceService
from ..services.vector_service import VectorService
from ..tools.search_tool import web_search
from ..schemas.plan import PlanStep
import json
import logging
from typing import Any, Dict, List

from ..services.bm25_service import BM25Service

logger = logging.getLogger(__name__)

async def research_node(state: AgentState, config: RunnableConfig) -> dict:
    """
    Research Agent:执行当前步骤的搜索任务
    :return: intermediate_steps 追加一条搜索记录，current_step_index推进1
    """
    start_time = time.time()
    task_id = state.get("task_id", "unknown")

    #瞬时错误重试前指数退避（1s->2s->4s,封顶8s）
    error_class = state.get("error_class")
    retry_count = state.get("retry_count", 0)
    if error_class == "transient" and retry_count > 0:
        delay = min(2 ** (retry_count - 1), 8)
        logger.info(f"transient 错误重试:退避{delay}s(retry_count={retry_count})")
        await asyncio.sleep(delay)

    db = config.get("configurable", {}).get("db")
    #读取当前计划
    plan = state.get("plan")
    input_data = {"plan_exists": plan is not None}
    try:
        if not plan:
            output_data = {"error": "没有可执行的计划"}
            raise ValueError("没有可执行的计划")

        current_idx = state.get("current_step_index", 0)
        steps = plan.steps

        #检查是否所有步骤都执行完了
        if current_idx >= len(steps):
            output_data = {"info": "所有步骤已执行完毕"}
            async with AsyncSessionLocal() as db_session:
                await TraceService.record_run(
                    db=db_session,
                    task_id=task_id,
                    node_name="research",
                    node_type="tool",
                    input_data=input_data,
                    output_data=output_data,
                    latency_ms=(time.time() - start_time) * 1000,
                    token_used=0,
                    status="success"
                )
            return {"intermediate_steps": [{"info": "所有步骤已执行完毕"}]}

        #获取当前步骤
        current_step: PlanStep = steps[current_idx]
        input_data["step_id"] = current_step.step_id
        input_data["step_description"] = current_step.description

        #防御性检查，如果当前步骤不是research类型，跳过（但保留接口）
        if current_step.agent_type != "research":
            output_data = {"skipped": "当前步骤不是research类型，直接跳过"}
            async with AsyncSessionLocal() as db_session:
                await TraceService.record_run(
                    db=db_session,
                    task_id=task_id,
                    node_name="research",
                    node_type="tool",
                    input_data=input_data,
                    output_data=output_data,
                    latency_ms=(time.time() - start_time) * 1000,
                    token_used=0,
                    status="success"
                )
            #不是研究任务，直接推进（留白给writer处理）
            return {"current_step_index": current_idx +1}

        #执行搜索
        query = current_step.description
        print(f"Research Agent 正在搜索: {query}")

        #工具白名单：tools为空 = 未配置 = 保持双查默认
        tools = (state.get("agent_config") or {}).get("tools") or []
        use_web = not tools or "web_search" in tools
        use_kb = not tools or "knowledge_base" in tools

        search_result = await hybrid_search(query, db, use_web=use_web, use_kb=use_kb)
        #格式化结果为结构化记录（方便Trace 可视化）
        step_record = {
            "step_id": current_step.step_id,
            "step_description": query,
            "search_result": search_result,
            "status": "completed"
        }

        output_data = {
            "step_record": step_record,
            "search_result_preview": search_result[:500]
        }
        # 记录成功轨迹
        async with AsyncSessionLocal() as db_session:
            await TraceService.record_run(
                db=db_session,
                task_id=task_id,
                node_name="research",
                node_type="tool",
                input_data=input_data,
                output_data=output_data,
                latency_ms=(time.time() - start_time) * 1000,
                token_used=0,
                status="success"
            )

        return {
            "intermediate_steps": [step_record],
            "current_step_index": current_idx + 1
        }

    except Exception as e:
        # 记录失败轨迹
        async with AsyncSessionLocal() as db_session:
            await TraceService.record_run(
                db=db_session,
                task_id=task_id,
                node_name="research",
                node_type="tool",
                input_data=input_data,
                latency_ms=(time.time() - start_time) * 1000,
                status="error",
                error=str(e)
            )
        raise

async def _retrieve_knowledge_chunks(query: str, db: AsyncSession, user_id: str) -> tuple[List[Dict[str, Any]], bool]:
    """
    知识库召回：
    - hybrid_enabled=True：向量（语义）+ BM25（关键词）双通道，RRF 融合后进 rerank；
    - hybrid_enabled=False：退回纯向量检索，行为与改造前完全一致。

    注意：
    1. 0.50 是余弦相似度阈值，只作用于向量通道，BM25 分数不能套用这个阈值。
    2. 向量通道先取 vector_recall_k 个再按阈值过滤；因为结果已按相似度降序，
       第 N 名之后的分数只会更低，所以这与“先阈值过滤再取 Top-N”等价。
    3. rerank_candidate_k 是进入精排的预算上限，不是相关性阈值；
       真正的取舍发生在 rerank_top_k。
    返回 (候选块, 知识库是否有候选)，第二个值用来保留“有文档但都不相关”的提示语义。
    """
    dense_chunks = await VectorService.search_similar(
        db, query, user_id, top_k=settings.vector_recall_k
    )
    dense_hits = [
        c for c in dense_chunks
        if c.get("score", 0.0) >= settings.vector_similarity_threshold
    ]
    has_candidates = bool(dense_chunks)

    if not settings.hybrid_enabled:
        return dense_hits, has_candidates

    bm25_chunks = await BM25Service.search(db, query, user_id, top_k=settings.bm25_top_k)
    has_candidates = has_candidates or bool(bm25_chunks)
    fused = _rrf_fuse({"dense": dense_hits, "bm25": bm25_chunks}, k=settings.rrf_k)
    #融合结果仍限制在 rerank_candidate_k 量级，避免候选翻倍拖慢 CPU 精排
    return fused[:settings.rerank_candidate_k], has_candidates


def _rrf_fuse(ranked_channels: Dict[str, List[Dict[str, Any]]], k: int = 60) -> List[Dict[str, Any]]:
    """
    RRF（倒数排名融合）：只看每个块在各通道里的名次，不直接相加原始分数。
    这样 BM25 分数（0~几十）和余弦相似度（0~1）的量纲差异不会让某一路单方面主导。
    """
    fused_scores: Dict[str, float] = {}
    chunks_by_id: Dict[str, Dict[str, Any]] = {}
    matched_channels: Dict[str, List[str]] = {}

    for channel, chunks in ranked_channels.items():
        for rank, chunk in enumerate(chunks, start=1):
            #向量和 BM25 都已返回 id；兜底用 source_file+content 保证不会因缺 id 崩掉
            chunk_id = chunk.get("id") or f"{chunk.get('source_file', '')}\x00{chunk.get('content', '')}"
            fused_scores[chunk_id] = fused_scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
            if chunk_id not in chunks_by_id:
                chunks_by_id[chunk_id] = dict(chunk)
                matched_channels[chunk_id] = []
            matched_channels[chunk_id].append(channel)

    ordered = sorted(fused_scores.items(), key=lambda item: item[1], reverse=True)
    fused: List[Dict[str, Any]] = []
    for chunk_id, rrf_score in ordered:
        item = chunks_by_id[chunk_id]
        item["rrf_score"] = round(rrf_score, 6)
        item["score"] = item["rrf_score"]  #兼容原有 score 字段，方便 Trace 查看
        item["matched_channels"] = matched_channels[chunk_id]
        fused.append(item)
    return fused


async def hybrid_search(query: str, db: AsyncSession, user_id: str=settings.default_user_id, use_web: bool = True, use_kb: bool=True) -> str:
    """
    混合检索：按开关决定检索通道（联网、知识库、双查），返回整合后的文本摘要。
    知识库通道内部再分向量与 BM25 两路召回，RRF 融合后统一交给 rerank 精排。
    """
    results =[]
    web_result = None
    internal_chunks = None
    knowledge_available = False
    if use_web and use_kb:
        web_result, (internal_chunks, knowledge_available) = await asyncio.gather(
            web_search(query, max_results=2),
            _retrieve_knowledge_chunks(query, db, user_id),
        )
    elif use_web:
        web_result = await web_search(query, max_results=2)
    elif use_kb:
        internal_chunks, knowledge_available = await _retrieve_knowledge_chunks(query, db, user_id)

    if use_kb and (internal_chunks or knowledge_available):
        hits = rerank_chunks(query, internal_chunks or [], top_k=settings.rerank_top_k)
        if hits:
            results.append("【企业内部知识库】")
            for chunk in hits:
                source = chunk.get("source_file")
                page_no = chunk.get("page_number")
                heading = chunk.get("heading")
                content = chunk.get("content")

                first_line = content.split("\n", 1)[0]
                if heading and first_line.lstrip("# ").strip() == heading:
                    content = content.split("\n", 1)[1].strip() if "\n" in content else ""
                source_part = source or "未知文件"
                if page_no:
                    source_part += f" 第{page_no}页"
                if heading:
                    source_part += f" · {heading}"
                results.append(f"- [{source_part}] {content}")
        else:
            results.append("【企业内部知识库】未找到相关内容")
    if web_result and not web_result.startswith("搜索失败"):
        results.append("【互联网搜索结果】")
        results.append(web_result[:2000])

    if not results:
        return "未找到相关信息，请检查网路或上传更多文档。"

    return "\n".join(results)