"""检索层：pgvector → 本地向量库 → 关键词，三级降级，任一级可用即可返回"""
from __future__ import annotations

import re
import socket

from langchain_core.documents import Document

from src.config import settings
from src.rag.store import build_store


# 与 scripts/ingest_docs.py 保持一致
FILE_DOC_TYPES = {
    "policies/通知写作要求.txt": ["通知"],
    "templates/工作汇报模板.txt": ["工作汇报"],
    "policies/公文格式规范.txt": ["通知", "工作汇报", "致辞"],
    "policies/常用法律法规名录.txt": ["通知", "工作汇报", "致辞"],
}

_STORES: dict[str, object] = {}


def _order() -> list[str]:
    mode = settings.vector_backend.lower()
    if mode == "pgvector":
        return ["pgvector", "local", "keyword"]
    if mode == "local":
        return ["local", "keyword"]
    if mode == "keyword":
        return ["keyword"]
    return ["pgvector", "local", "keyword"]      # auto


def _format(docs: list[Document]) -> tuple[str, list[str]]:
    parts, sources = [], []
    for i, doc in enumerate(docs, start=1):
        source = doc.metadata.get("source", "未知来源")
        parts.append(f"[片段{i} | 来源：{source}]\n{doc.page_content}")
        sources.append(source)
    return "\n\n".join(parts), sources


# ---------------- 关键词兜底 ----------------
_PUNCT = re.compile(r"[\s，。、；：！？“”‘’（）《》〈〉【】,.;:!?\"'()\[\]<>_—\-]")


def _split_chunks(text: str, size: int = 300) -> list[str]:
    chunks: list[str] = []
    for para in re.split(r"\n\s*\n", text.strip()):
        para = para.strip()
        if not para:
            continue
        if len(para) <= size:
            chunks.append(para)
        else:
            for i in range(0, len(para), size):
                chunks.append(para[i:i + size])
    return chunks


def _bigrams(text: str) -> set[str]:
    text = _PUNCT.sub("", text)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def _keyword_retrieve(query: str, doc_type: str, k: int) -> tuple[str, list[str]]:
    q = _bigrams(query)
    if not q:
        return "", []
    # 按文件分组打分，再轮转取前 k 条，避免 3 条全来自同一个文件
    by_file: dict[str, list[tuple[float, str]]] = {}
    for rel_path, doc_types in FILE_DOC_TYPES.items():
        if doc_type not in doc_types or rel_path == LEGAL_FILE:
            continue        # 名录在 retrieve_context 里整份追加，这里不再参与打分
        path = settings.data_dir / rel_path
        if not path.exists():
            continue
        for chunk in _split_chunks(path.read_text(encoding="utf-8")):
            c = _bigrams(chunk)
            by_file.setdefault(path.name, []).append((len(q & c) / len(q), chunk))

    for items in by_file.values():
        items.sort(key=lambda x: x[0], reverse=True)

    picked: list[tuple[float, str, str]] = []
    rounds = max((len(v) for v in by_file.values()), default=0)
    for i in range(rounds):
        for name, items in by_file.items():
            if i < len(items) and len(picked) < k:
                score, chunk = items[i]
                picked.append((score, chunk, name))
    if not picked:
        return "", []

    # 分数全为 0 说明完全没命中关键词，退回各文件首个片段兜底
    if all(s == 0 for s, _, _ in picked):
        picked = [(0.0, t, n) for (_, t, n) in picked]
    picked.sort(key=lambda x: x[0], reverse=True)
    return _format([Document(page_content=t, metadata={"source": s}) for _, t, s in picked])


# ---------------- 法规白名单 ----------------
# 名录文件是引用核对基准，每次都要全文带上，否则模型写对了也会被判定为编造
LEGAL_FILE = "policies/常用法律法规名录.txt"


def _whitelist() -> str:
    path = settings.data_dir / LEGAL_FILE
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8").strip()


# ---------------- 主入口 ----------------
def retrieve_context(query: str, doc_type: str, k: int | None = None) -> tuple[str, list[str], str]:
    """返回 (上下文, 引用来源, 实际使用的检索后端)"""
    ctx, sources, backend = _retrieve(query, doc_type, k)
    extra = _whitelist()
    if extra:
        ctx = f"{ctx}\n\n[片段 | 来源：常用法律法规名录.txt]\n{extra}" if ctx else extra
        sources = list(dict.fromkeys([*sources, "常用法律法规名录.txt"]))
    return ctx, sources, backend


def _retrieve(query: str, doc_type: str, k: int | None = None) -> tuple[str, list[str], str]:
    k = k or settings.top_k
    errors: list[str] = []

    for name in _order():
        if name == "keyword":
            ctx, src = _keyword_retrieve(query, doc_type, k)
            if ctx:
                return ctx, src, "keyword"
            errors.append("keyword: 召回为空")
            continue

        try:
            if name == "local" and not settings.index_file.exists():
                raise RuntimeError("本地向量索引还没建立，先执行 python scripts/ingest_docs.py")
            if name == "pgvector" and not _pg_reachable():
                # 端口没通就别让 psycopg 去连，否则要卡两分钟才超时
                raise RuntimeError("pgvector 未启动（5433 未监听）")
            if name not in _STORES:
                _STORES[name] = build_store(name)
            docs = _STORES[name].search(query, doc_type, k)
            # 名录整份追加，向量库里的同名片段去掉，避免重复喂给模型
            docs = [d for d in docs if d.metadata.get("source") != "常用法律法规名录.txt"] or docs
            if not docs:
                raise RuntimeError("召回为空")
            ctx, src = _format(docs)
            return ctx, src, name
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            _STORES.pop(name, None)

    print("[warn] 检索全部失败：\n  " + "\n  ".join(errors))
    return "", [], "none"


def _pg_reachable(timeout: float = 0.6) -> bool:
    """只看端口通不通，不建连接、不加载模型，保证健康检查秒回"""
    m = re.search(r"@([^/:]+):(\d+)/", settings.database_url or "")
    if not m:
        return False
    try:
        with socket.create_connection((m.group(1), int(m.group(2))), timeout=timeout):
            return True
    except OSError:
        return False


def backend_status() -> dict:
    """给界面/健康检查用：当前哪一级可用（纯轻量探测，不加载向量模型）"""
    pg = _pg_reachable()
    info = {
        "configured": settings.vector_backend,
        "pgvector": pg,
        "local": settings.index_file.exists(),
        "indexed": settings.index_file.exists(),
        "embedding_model": settings.ollama_embed_model,
    }
    info["active"] = "pgvector" if pg else ("local" if info["local"] else "keyword")
    return info