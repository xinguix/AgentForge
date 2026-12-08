import logging
from tabnanny import check
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langchain_core.messages import HumanMessage, AIMessage ,SystemMessage
from langgraph.graph import StateGraph, START, END
from typing import Literal

from .reviewer import review_node
from .state import AgentState
from .llm import get_llm
from .writer import writer_node
from ..core.config import settings
from .planner import planner_node
from .research import research_node

logger = logging.getLogger(__name__)
#初始化LLM(复用单例)
llm = get_llm()
MAX_RETRIES = 2
_checkpointer = None

async def get_postgres_checkpointer():
    """获取Postgres checkpointer单例(持久化到数据库)"""
    global _checkpointer
    if _checkpointer is None:
        pool = AsyncConnectionPool(
            settings.database_url.replace("postgresql+asyncpg://", "postgresql://"),
            kwargs={"autocommit": True, "prepare_threshold": 0},
            open=False,
        )
        await pool.open()
        _checkpointer = AsyncPostgresSaver(pool)
        await _checkpointer.setup()
    return _checkpointer


#1.节点1：Agent调用
async def agent_node(state: AgentState) -> dict:
    """
    核心Agent节点：接收当前messages，调用LLM，返回新的AIMessage
    返回值会通过reducer(operator.add)自动追加到state['messages']末尾
    """
    raw_messages = state.get("messages",[])
    logger.info(f"DEBUG: raw_messages = {raw_messages}")
    #取出所有历史消息（兼容消息嵌套）
    flat_messages = []
    for m in raw_messages:
       if isinstance(m, list):
           flat_messages.extend(m)
       else:
           flat_messages.append(m)
    logger.debug(f"展平后消息列表 = {flat_messages}")
    #2.如果没有系统消息，加一个默认的（这是防御性编程）

    if not any(isinstance(m, SystemMessage) for m in flat_messages):
        flat_messages = [SystemMessage(content="你是一个专业、严谨的AI助手，请准确回答用户的问题。")] + flat_messages

    #3.异步调用LLM（注意：这里传入的是BaseMessage列表，Langchain自动识别）
    try:
        response = await llm.ainvoke(flat_messages)
    except Exception as e:
        logger.error(f"LLM调用失败：{e}")
        raise

    #4.返回更新（只返回新增的AI消息，LangGraph自动append）
    return {"messages": [response]}

#节点二：路由决策
def should_continue(state: AgentState) -> Literal["research", "reviewer", "writer", END]:
    """
    条件边：还有步骤就按类型路由到research/reviewer，全部执行完进writer
    """
    plan = state.get("plan")
    if not plan:
        return END

    current_idx = state.get("current_step_index", 0)
    steps = plan.steps

    if current_idx >= len(steps):
        return "writer"

    current_step = steps[current_idx]

    if current_step.agent_type == "research":
        retry_count = state.get("retry_count", 0)
        if retry_count >= MAX_RETRIES:
            return "writer"
        return "research"
    elif current_step.agent_type == "reviewer":
        return "reviewer"
    else:
        return "research"

def route_after_reviewer(state: AgentState) -> Literal["research", "writer"]:
    """
    Reviewer后的条件边：pass→回research推进下一步；fail/retry且未超限→重试；超限→writer
    """
    status = state.get("review_status", "pass")
    retry_count = state.get("retry_count", 0)
    error_class = state.get("error_class")

    if status == "pass":
        #审查通过：回research节点跳过reviewer步骤（research节点会把索引+1推进）
        return "research"
    if error_class == "deterministic":
        #确定性错误：重跑必然复现，直接兜底成文，省下无效重试
        return "writer"
    if retry_count < MAX_RETRIES:
        return "research"
    return "writer"

#构建图
def build_agent_graph(checkpointer):
    #1.创建状态图（指定状态类型）
    workflow = StateGraph(AgentState)
    #2.添加节点
    workflow.add_node("planner", planner_node)
    workflow.add_node("research", research_node)
    workflow.add_node("reviewer", review_node)
    workflow.add_node("writer", writer_node)
    #注意：agent节点已废弃（曾被注释掉add_node），如需通用对话节点请重新启用

    workflow.add_edge(START, "planner")
    workflow.add_edge("planner", "research")

    #条件边：research执行完后，决定是继续下一个research 还是结束
    workflow.add_conditional_edges(
        "research",
        should_continue,
        {
            "research": "research",
            #如果还有研究步骤，循环
            "reviewer": "reviewer",
            "writer": "writer",
            END: END   #否则结束
        }
    )

    #Reviewer的条件边（决定是重试还是结束）
    workflow.add_conditional_edges(
        "reviewer",
        route_after_reviewer,
        {
            "research": "research", #重试
            "writer": "writer"  #通过后进入Write
        }
    )

    workflow.add_edge("writer", END)

    #3.编译（编译时传入checkpointer）
    graph = workflow.compile(checkpointer=checkpointer)
    return graph

#全局单例图（启动时编译一次，和LLM一样复用）
_compiled_graph = None

async def get_graph():
    """获取编译好的图（单例）"""
    global _compiled_graph
    if _compiled_graph is None:
        checkpointer = await get_postgres_checkpointer()
        _compiled_graph = build_agent_graph(checkpointer)
    return _compiled_graph