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
    #标定实测，相关块0.555-0779，无关块《=0.447，取0.50居中留余量
    vector_similarity_threshold: float = 0.50

    class Config:
        env_file = ".env"
        extra = "ignore"   #忽略多余的env变量

settings = Settings()