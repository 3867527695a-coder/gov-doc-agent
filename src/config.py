"""配置：模型、向量库、提示词参数"""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

# 首次运行没有 .env 时自动从模板生成一份，别人拉下来就能直接跑
_ENV, _EXAMPLE = ROOT / ".env", ROOT / ".env.example"
if not _ENV.exists() and _EXAMPLE.exists():
    _ENV.write_text(_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")

# 从env中加载api_key
load_dotenv(ROOT / ".env")


@dataclass
class Settings:
    # todo 各个模型
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_llm_model: str = os.getenv("OLLAMA_LLM_MODEL", "llama3.1:8b")

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4o-mini")
    request_timeout: float = float(os.getenv("REQUEST_TIMEOUT", "180"))
    max_retries: int = int(os.getenv("MAX_RETRIES", "1"))

    # ---- todo Embedding ----
    embedding_provider: str = os.getenv("EMBEDDING_PROVIDER", "ollama")
    ollama_embed_model: str = os.getenv("OLLAMA_EMBED_MODEL", "bge-m3")
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")

    # ---- todo 检索 ----
    # auto = pgvector 优先 → 本地向量库 → 关键词，逐级降级
    vector_backend: str = os.getenv("VECTOR_BACKEND", "auto")
    database_url: str = os.getenv(
        "DATABASE_URL", "postgresql+psycopg://postgres:postgres@127.0.0.1:5433/gov_doc"
    )
    top_k: int = int(os.getenv("TOP_K", "3"))

    # ---- todo 生成 ----
    # strict 严格引用 / rewrite 整合改写 / reference 参考生成
    writer_strategy: str = os.getenv("WRITER_STRATEGY", "strict")
    max_retry: int = int(os.getenv("MAX_RETRY", "2"))
    # ---- 人工审核（HITL） ----
    # 1 = 自动校验未通过且重试用完时挂起等人工处置；0 = 保持“带提示直接输出”
    hitl_enabled: bool = os.getenv("HITL_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")

    # ---- 服务 ----
    api_host: str = os.getenv("API_HOST", "127.0.0.1")
    api_port: int = int(os.getenv("API_PORT", "8000"))

    # ---- 路径 ----
    root: Path = ROOT
    data_dir: Path = ROOT / "data"
    index_file: Path = ROOT / "data" / ".index" / "vectors.json"


settings = Settings()