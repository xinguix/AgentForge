import logging
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI
from sqlalchemy import text

from .core.auth import require_auth
from .core.config import settings
from .core.database import engine, Base
from .core.redis_client import get_redis, close_redis
from .core.graph import get_graph, get_postgres_checkpointer
from .models import *
from .api.v1 import agents, auth, chat, tasks, documents, feishu

#配置日志（PyCharm底部的Run窗口会显示这些彩色日志）
logging.basicConfig(level=logging.INFO,format='%(asctime)s - %(levelname)s - %(message)s')
#配置了控制台输出级别（info）和格式（时间-级别-消息）
#info:一个比print更专业的输出工具，方便控制是否显示、输出到文件、以及区分严重程度
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    #启动时：创建pgvector扩展和全部表
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    logger.info(f"{settings.project_name}数据库检查/创建完成")

    #启动前预热Redis
    try:
        redis_client = await get_redis()
        await redis_client.ping()
        #ping：Redis心跳检测，正常返回PONG
        logger.info("Redis 连接成功")
    except Exception as e:
        logger.error(f"Redis连接失败：{e}")

    #初始化Postgres Checkpointer
    try:
        checkpointer = await get_postgres_checkpointer()
        logger.info("Postgres Checkpointer就绪")
    except Exception as e:
        logger.error(f"Checkpointer初始化失败:{e}")

    logging.info("正在编译LangGraph工作流...")
    graph = await get_graph()
    logging.info(f"LangGraph编译完成，节点数:{len(graph.nodes)}")

    yield  #服务开始运行
    #关闭后：释放Redis连接池
    await close_redis()
    logger.info("Redis连接已释放")

    #关闭后：释放数据库连接池
    await engine.dispose()
    logger.info(f"{settings.project_name}数据库连接已释放")

app = FastAPI(title=settings.project_name,lifespan=lifespan)

#演示登录：/auth/login 公开，其余业务路由统一要求 Bearer token
app.include_router(auth.router, prefix="/api/v1")
app.include_router(agents.router, prefix="/api/v1", dependencies=[Depends(require_auth)])
app.include_router(chat.router, prefix="/api/v1", dependencies=[Depends(require_auth)])
app.include_router(tasks.router, prefix="/api/v1", dependencies=[Depends(require_auth)])
app.include_router(documents.router, prefix="/api/v1", dependencies=[Depends(require_auth)])
app.include_router(feishu.router, prefix="/api/v1", dependencies=[Depends(require_auth)])

@app.get("/health")
async def health_check():
    return{"status":"ok","env": settings.env}