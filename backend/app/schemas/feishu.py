from pydantic import BaseModel, Field


class FeishuImportRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048, description="飞书文档链接")


class FeishuImportResponse(BaseModel):
    title: str
    doc_token: str
    url: str
    source_file: str
    chunk_count: int
    char_count: int
    content_preview: str
    truncated: bool = False
    status: str


class FeishuStatusResponse(BaseModel):
    configured: bool
    domain: str
    wiki_space_configured: bool = False
