from pydantic import BaseModel
from typing import Optional

class ChatRequest(BaseModel):
    message: str
    system_prompt: Optional[str] = None  #允许前端自定义系统提示词
    temperature: Optional[float] = 0.7
    agent_id: Optional[str] = None

class ChatResponse(BaseModel):
    answer: str
    model: str
    token_usage: Optional[dict] = None