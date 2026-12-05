"""模型工厂：默认本地 Ollama，保留 OpenAI 兼容 API 作为备选"""
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel

from src.config import settings


def get_chat_model(temperature: float = 0.0, json_mode: bool = False) -> BaseChatModel:
    if settings.llm_provider.lower() == "ollama":
        from langchain_ollama import ChatOllama

        kwargs = {}
        if json_mode:
            kwargs["format"] = "json"
        else:
            # 小模型容易“写完一份再写一份”，用停止词兜住
            kwargs["stop"] = ["根据您的要求", "为您撰写", "以下是初稿", "以上内容仅供"]
        return ChatOllama(
            model=settings.ollama_llm_model,
            base_url=settings.ollama_base_url,
            temperature=temperature,
            num_predict=1024 if not json_mode else 512,
            **kwargs,
        )

    from langchain_openai import ChatOpenAI

    kwargs = {}
    # 开启后强制输出json
    if json_mode:
        kwargs["model_kwargs"] = {"response_format": {"type": "json_object"}}
    return ChatOpenAI(
        # todo 前四个参数对应所用模型才可
        model=settings.llm_model,
        temperature=temperature,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
        **kwargs,
    )


def get_embeddings() -> Embeddings:
    if settings.embedding_provider.lower() == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=settings.ollama_embed_model,
            base_url=settings.ollama_base_url,
        )

    from langchain_openai import OpenAIEmbeddings

    return OpenAIEmbeddings(
        model=settings.embedding_model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        check_embedding_ctx_length=False,
    )


def model_name() -> str:
    if settings.llm_provider.lower() == "ollama":
        return f"ollama:{settings.ollama_llm_model}"
    return f"{settings.llm_provider}:{settings.llm_model}"


def embedding_name() -> str:
    """当前实际使用的向量模型名，日志和 /api/meta 都用它，避免切换 provider 后还打印 Ollama 模型"""
    if settings.embedding_provider.lower() == "ollama":
        return f"ollama:{settings.ollama_embed_model}"
    return f"{settings.embedding_provider}:{settings.embedding_model}"


def is_local_llm() -> bool:
    return settings.llm_provider.lower() == "ollama"