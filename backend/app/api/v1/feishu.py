import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.database import get_db
from ...schemas.feishu import (
    FeishuImportRequest,
    FeishuImportResponse,
    FeishuStatusResponse,
)
from ...services.feishu_service import FeishuError, FeishuService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/feishu", tags=["飞书文档"])


@router.get("/status", response_model=FeishuStatusResponse)
async def feishu_status():
    """前端据此决定是否启用飞书导入框；不暴露凭证。"""
    return FeishuStatusResponse(
        configured=FeishuService.is_configured(),
        domain=settings.feishu_domain,
        wiki_space_configured=bool(settings.feishu_wiki_space_id.strip()),
    )


@router.post("/import", response_model=FeishuImportResponse)
async def import_feishu_document(
    request: FeishuImportRequest,
    db: AsyncSession = Depends(get_db),
):
    """导入或重同步一篇飞书文档；重复调用是幂等的。"""
    try:
        return await FeishuService.import_document(db, request.url)
    except FeishuError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("飞书文档导入失败")
        raise HTTPException(status_code=500, detail=f"飞书文档导入失败：{exc}") from exc
