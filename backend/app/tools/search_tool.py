"""Tavily 联网搜索：默认直连，只有配置了 TAVILY_PROXY 时才走代理。

这样后端容器不需要全局 HTTP(S)_PROXY，飞书、DeepSeek 等国内服务不会被代理拖垮。
"""
import httpx

from ..core.config import settings

_TAVILY_URL = "https://api.tavily.com/search"

#瞬时错误特征词：出现这些说明重试大概率成功
_TRANSIENT_MARKERS = (
    "429",
    "rate limit",
    "timeout",
    "timed out",
    "connection",
    "temporarily",
)


def classify_error(e: Exception) -> str:
    """错误分类：transient=瞬时故障（限流、网络波动）; deterministic=确定性故障（重试必然复现）"""
    text = f"{type(e).__name__}: {e}".lower()
    return "transient" if any(m in text for m in _TRANSIENT_MARKERS) else "deterministic"


def _tavily_proxy() -> str:
    """只有显式配置 TAVILY_PROXY 才走代理；空字符串表示直连。"""
    return (settings.tavily_proxy or "").strip()


async def web_search(query: str, max_results: int = 3) -> str:
    """
    异步执行 Tavily 搜索。
    Args:
        query: 搜索关键词
        max_results: 最大结果数
    return:
        搜索结果的文本摘要
    """
    api_key = (settings.tavily_api_key or "").strip()
    if not api_key:
        return "[deterministic]搜索失败：未配置 TAVILY_API_KEY。"

    payload = {
        "api_key": api_key,
        "query": query,
        "max_results": max_results,
        "search_depth": "advanced",
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }

    try:
        #trust_env=False：不继承容器全局代理，避免飞书/国内服务被误伤
        async with httpx.AsyncClient(
            timeout=30,
            trust_env=False,
            proxy=_tavily_proxy() or None,
        ) as client:
            resp = await client.post(_TAVILY_URL, json=payload)
        resp.raise_for_status()
        results = resp.json().get("results") or []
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
