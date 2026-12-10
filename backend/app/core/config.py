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