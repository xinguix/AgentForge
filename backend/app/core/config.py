from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    project_name: str="AgentForge"
    env: str="dev"
    database_url: str  #从这个环境变量读取
    redis_url: str = "redis://redis:6379"
    upload_dir: str = "./uploads"

    deepseek_api_key: str
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    default_model: str = "deepseek-chat"
    default_user_id: str = "default_user"

    #Tavily 联网搜索：默认直连；只有填了 TAVILY_PROXY 才走代理
    tavily_api_key: str = ""
    tavily_proxy: str = ""

    #演示登录：固定账号 + Redis 会话 token（面试展示用）
    #这不是完整用户体系；所有登录成功的请求都映射到 default_user 共享工作区
    demo_username: str = "demo"
    demo_password: str = "agentforge-demo-2026"
    access_token_expire_minutes: int = 480

    #飞书文档接入（面试演示：单篇导入）
    #feishu=飞书中国版；lark=Lark 国际版；也可以填完整 base url
    feishu_app_id: str = ""
    feishu_app_secret: str = ""
    feishu_domain: str = "feishu"
    #单篇正文上限，避免超大文档把本地 embedding 拖死；超出会截断并在响应里标注
    feishu_max_doc_chars: int = 200000
    #后续整库同步再启用
    feishu_wiki_space_id: str = ""

    #向量通道阈值：标定实测相关块0.555~0.779，无关块≤0.447，取0.50居中留余量
    vector_similarity_threshold: float = 0.50
    #向量通道召回数：pgvector 先取这么多个，再按阈值过滤
    vector_recall_k: int = 20
    #精排：融合去重后进入 cross-encoder 的候选上限，以及最终保留数
    #注意：rerank_candidate_k 是精排预算，不是相关性阈值；真正的取舍在 rerank_top_k
    rerank_candidate_k: int = 20
    rerank_top_k: int = 5

    #混合检索：向量（语义）+ BM25（关键词）双通道召回，RRF 融合后再精排
    #hybrid_enabled=False 时退回纯向量检索，方便对比和回滚
    hybrid_enabled: bool = True
    bm25_top_k: int = 20          #BM25 通道召回候选数
    rrf_k: int = 60               #RRF 的排名平滑常数，通常取 60

    class Config:
        env_file = ".env"
        extra = "ignore"   #忽略多余的env变量

settings = Settings()