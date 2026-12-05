"""离线向量化入库：切块 + 打 metadata + 写入向量库"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from langchain_core.documents import Document                                  # noqa: E402

from src.config import settings                                                # noqa: E402
from src.llm import embedding_name                                             # noqa: E402
from src.rag.store import build_store                                          # noqa: E402

DATA_DIR = ROOT / "data"

# 文件 -> 适用的公文类型。
# 公文格式规范对三种文种都适用，所以入库时按文种各存一份，
# 这样检索时 filter={"doc_type": ...} 才能同时召回规范与专项要求。
FILE_DOC_TYPES = {
    "policies/通知写作要求.txt": ["通知"],
    "templates/工作汇报模板.txt": ["工作汇报"],
    "policies/公文格式规范.txt": ["通知", "工作汇报", "致辞"],
    "policies/常用法律法规名录.txt": ["通知", "工作汇报", "致辞"],
}

# 这几个文件本身就是“要点清单”，整份入库比切碎更合适
WHOLE_FILE = {"policies/常用法律法规名录.txt"}


def split_text(text: str, size: int = 300, overlap: int = 40) -> list[str]:
    """按空行分段再按长度切块，不依赖 langchain_text_splitters（它会间接拉起 transformers）"""
    chunks: list[str] = []
    buf = ""
    for para in re.split(r"\n\s*\n", (text or "").strip()):
        para = para.strip()
        if not para:
            continue
        if len(buf) + len(para) + 1 <= size:
            buf = f"{buf}\n{para}".strip()
            continue
        if buf:
            chunks.append(buf)
        if len(para) <= size:
            buf = para
        else:
            buf = ""
            step = max(size - overlap, 1)
            for i in range(0, len(para), step):
                piece = para[i:i + size].strip()
                if piece:
                    chunks.append(piece)
    if buf:
        chunks.append(buf)
    return [c for c in chunks if c]


def load_documents() -> list[Document]:
    docs: list[Document] = []
    for rel_path, doc_types in FILE_DOC_TYPES.items():
        path = DATA_DIR / rel_path
        if not path.exists():
            print(f"[skip] 文件不存在：{path}")
            continue
        text = path.read_text(encoding="utf-8")
        chunks = [text.strip()] if rel_path in WHOLE_FILE else split_text(text)
        for chunk in chunks:
            for doc_type in doc_types:
                docs.append(
                    Document(
                        page_content=chunk,
                        metadata={"source": path.name, "doc_type": doc_type, "path": rel_path},
                    )
                )
        print(f"[ok] {rel_path}：{len(chunks)} 个片段 x {len(doc_types)} 个文种")
    return docs


def main() -> None:
    docs = load_documents()
    if not docs:
        print("没有可入库的文档，检查 data/ 目录")
        return

    print(f"\n共 {len(docs)} 条待写入 | backend={settings.vector_backend} | embedding={embedding_name()}")

    targets: list[str] = []
    if settings.vector_backend in ("auto", "local"):
        targets.append("local")
    if settings.vector_backend in ("auto", "pgvector"):
        targets.insert(0, "pgvector")
    if settings.vector_backend == "keyword":
        print("keyword 模式不需要入库，直接读 data/ 下的 txt")
        return

    ok = False
    for name in targets:
        try:
            store = build_store(name)
            store.reset_collection()
            n = store.add(docs)
            print(f"[{name}] 入库完成，写入 {n} 条")
            ok = True
            if settings.vector_backend == "auto":
                break        # auto 模式下写入成功的那一级就够了
        except Exception as exc:
            print(f"[{name}] 入库失败：{type(exc).__name__}: {exc}")

    if not ok:
        if settings.embedding_provider.lower() == "ollama":
            print(f"\n全部后端入库失败。请确认 Ollama 已启动且已 ollama pull {settings.ollama_embed_model}；"
                  "需要 pgvector 时先 docker compose up -d db")
        else:
            print(f"\n全部后端入库失败。请检查 OPENAI_API_KEY / OPENAI_BASE_URL 是否正确，"
                  f"以及 {settings.embedding_model} 是否是服务方支持的 embedding 模型")
        print("提示：换了 embedding 模型后维度会变，pgvector 需要重跑本脚本（会自动删表重建）")


if __name__ == "__main__":
    main()