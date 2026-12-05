"""向量库抽象：pgvector（Docker）与本地向量库共用一套接口，可随时切换"""
from __future__ import annotations

import json

import numpy as np
from langchain_core.documents import Document

from src.config import settings
from src.llm import get_embeddings

COLLECTION = "gov_docs"


def _filter_by_type(items, doc_type: str, k: int):
    return [i for i in items if i.metadata.get("doc_type") == doc_type][:k]


class PgVectorStore:
    """生产链路：pgvector。docker compose 起 pgvector/pgvector:pg17 即可用"""

    backend = "pgvector"

    def __init__(self) -> None:
        from langchain_postgres import PGVector

        dsn = settings.database_url
        if "connect_timeout" not in dsn:
            dsn += ("&" if "?" in dsn else "?") + "connect_timeout=3"
        self._store = PGVector(
            embeddings=get_embeddings(),
            collection_name=COLLECTION,
            connection=dsn,
            use_jsonb=True,
        )
        # 首次连接空库时表与 collection 都不存在，add/search 会报 Collection not found，
        # 这里先建表再确保 collection 存在（幂等）
        self._ensure()

    def _ensure(self) -> None:
        self._store.create_tables_if_not_exists()
        try:
            self._store.get_collection()
        except Exception:
            self._store.create_collection()

    def add(self, docs: list[Document]) -> int:
        if not docs:
            return 0
        ids = self._store.add_documents(docs)
        return len(ids)

    def search(self, query: str, doc_type: str, k: int) -> list[Document]:
        return self._store.similarity_search(
            query=query,
            k=k,
            filter={"doc_type": doc_type},   # 按文种过滤，减少无关召回
        )

    def reset_collection(self) -> None:
        try:
            self._store.delete_collection()
        except Exception:
            pass
        # 换 embedding 模型后维度会变（512 → 1024 等），旧表带着旧维度会让插入直接报错，
        # 所以这里连表一起删掉，再按当前模型的维度重建
        try:
            self._store.drop_tables()
        except Exception:
            pass
        self._ensure()


class LocalVectorStore:
    """无 Docker 时的等价方案：embedding 存本地 JSON，余弦相似度检索"""

    backend = "local"

    def __init__(self) -> None:
        self._file = settings.index_file
        self._items: list[dict] = []
        if self._file.exists():
            try:
                self._items = json.loads(self._file.read_text(encoding="utf-8"))
            except Exception:
                self._items = []

    def add(self, docs: list[Document]) -> int:
        if not docs:
            return 0
        emb = get_embeddings()
        vectors = emb.embed_documents([d.page_content for d in docs])
        self._items = [
            {"content": d.page_content, "metadata": d.metadata, "vector": v}
            for d, v in zip(docs, vectors)
        ]
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(
            json.dumps(self._items, ensure_ascii=False), encoding="utf-8"
        )
        return len(self._items)

    def search(self, query: str, doc_type: str, k: int) -> list[Document]:
        if not self._items:
            return []
        q = np.asarray(get_embeddings().embed_query(query), dtype=float)
        q_norm = np.linalg.norm(q) + 1e-9
        scored = []
        for item in self._items:
            if item["metadata"].get("doc_type") != doc_type:
                continue
            v = np.asarray(item["vector"], dtype=float)
            sim = float(q @ v / (q_norm * (np.linalg.norm(v) + 1e-9)))
            scored.append((sim, item))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            Document(page_content=i["content"], metadata=i["metadata"])
            for _, i in scored[:k]
        ]

    def reset_collection(self) -> None:
        self._items = []
        if self._file.exists():
            self._file.unlink()


_STORE = None


def build_store(backend: str | None = None):
    """按配置创建向量库实例（不做连通性探测）"""
    name = (backend or settings.vector_backend).lower()
    if name == "pgvector":
        return PgVectorStore()
    return LocalVectorStore()


def get_store(backend: str | None = None):
    global _STORE
    key = backend or settings.vector_backend
    if _STORE is None or getattr(_STORE, "_key", None) != key:
        _STORE = build_store(key)
        _STORE._key = key
    return _STORE