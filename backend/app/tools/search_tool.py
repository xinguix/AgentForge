from langchain_community.tools.tavily_search import TavilySearchResults
import asyncio

#初始化搜索工具（单例，复用连接）
_search_instance = None

def get_search_tool():
    """获取搜索工具单例"""
    global _search_instance
    if _search_instance is None:
        _search_instance = TavilySearchResults(max_results=3)
    return _search_instance

#瞬时错误特征词：出现这些说明重试大概率成功
_TRANSIENT_MARKERS = ("429", "rate limit", "timeout", "timed out", "connection", "temporarily") #temporarily:暂时的

def classify_error(e: Exception) -> str:
    """错误分类：transient=瞬时故障（限流、网络波动）; deterministic=确定性故障（重试必然复现）"""
    text = f"{type(e).__name__}: {e}".lower()
    return "transient" if any(m in text for m in _TRANSIENT_MARKERS) else "deterministic"

async def web_search(query: str, max_results: int = 3) -> str:
    """
    异步执行web搜索（封装异步调用）
    Args:
        query:搜索关键词
        max_results:最大结果数（工具单次返回条数）
    return:
        搜索结果的文本摘要
    """
    tool = get_search_tool()

    #Tavily工具原生支持异步，直接await不阻塞事件循环
    try:
        results = await tool.ainvoke(query)
        if not results:
            return "未搜索到相关内容"
        parts = []
        for i, item in enumerate(results, 1):
            title = item.get("title", "")
            content = item.get("content", "")
            url = item.get("url", "")
            parts.append(f"{i}. {title}\n{content}\n来源：{url}")
        return "\n\n".join(parts)
    except Exception as e:
        error_class = classify_error(e)
        return f"[{error_class}]搜索失败：{str(e)}。请检查网络或稍后重试。"