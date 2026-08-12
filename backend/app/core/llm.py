from langchain_openai import ChatOpenAI
from langchain_core.callbacks import BaseCallbackHandler
from .config import settings

#全局变量，懒加载
_llm_instances: dict[str, ChatOpenAI] = {}

def get_llm(model_name: str | None = None) -> ChatOpenAI:
    """按模型名获取LLM实例（懒加载+按名缓存），不传则用全局默认模型"""
    model = model_name or settings.default_model
    if model not in _llm_instances:
        _llm_instances[model] = ChatOpenAI(
            model=model,
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            temperature=0.7,
            timeout=60,
            max_retries=2,
            model_kwargs={"extra_body": {"thinking": {"type": "disabled"}}}
        )
    return _llm_instances[model]

class TokenUsageHandler(BaseCallbackHandler):
    """按次累积LLM调用返回的token消耗，供节点记录到runs表"""

    def __init__(self) -> None:
        self.total_tokens = 0

    def on_llm_end(self, response, **kwargs) ->None:
        #**kwargs：回调框架传的额外参数，这里用不到
        usage = (response.llm_output or {}).get("token_usage") or {}
        total = usage.get("total_tokens")
        if total is None:
            # 流式调用（writer的astream）: llm_output为空，usage在最终消息的usage_metadata里
            msg = response.generations[0][0].message if response.generations else None
            total = (getattr(msg, "usage_metadata", None) or {}).get("total_tokens", 0)
        self.total_tokens += total