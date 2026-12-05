"""专项公文 Agent：RAG 检索 + 拟稿生成"""
from src.state import GovDocState
from src.llm import get_chat_model
from src.config import settings
from src.rag.retriever import retrieve_context
from src.rag.prompts import WRITER_PROMPTS
from src.textutil import fix_refs


def _history_text(messages, keep: int = 4) -> str:
    """把多轮对话拼成一段简短上下文，供“刚才那份改短一点”这类追问使用"""
    if not messages:
        return ""
    lines = []
    for msg in list(messages)[-keep:]:
        if isinstance(msg, dict):
            role, content = msg.get("role", ""), msg.get("content", "")
        else:
            role = getattr(msg, "type", "")
            content = getattr(msg, "content", "")
        role = "用户" if role in ("human", "user") else "助手"
        content = str(content).strip()
        if content:
            lines.append(f"{role}：{content[:400]}")
    return "\n".join(lines)


def doc_writer_node(state: GovDocState) -> dict:
    # 1. 检索：先查政策规范与历史模板（按文种过滤），返回实际使用的后端
    query = f"{state['doc_type']} 写作规范 模板 {state['user_request']}"
    context, sources, backend = retrieve_context(
        query=query,
        doc_type=state["doc_type"],
        k=settings.top_k,
    )

    # 2. 按策略选择 Prompt：strict / rewrite / reference
    strategy = state.get("writer_strategy") or settings.writer_strategy
    prompt = WRITER_PROMPTS.get(strategy, WRITER_PROMPTS["strict"])

    chain = prompt | get_chat_model(temperature=0.3)
    draft = chain.invoke({
        "doc_type": state["doc_type"],
        "task_plan": "；".join(state["task_plan"]),
        "context": context or "（未检索到参考材料）",
        # 最后一条是本次用户输入，已在 user_request 里，历史里去掉避免重复
        "history": _history_text(list(state.get("messages") or [])[:-1]),
        "feedback": (state.get("validation_feedback") or "").strip() or "（无）",
        "user_request": state["user_request"],
    }).content

    # 3. 引用纠错：把写错一两个字的法规名改回材料中的标准名称
    draft = fix_refs(draft, context)

    return {
        "draft": draft,
        "retrieved_context": context,
        "citation_sources": sources,
        "retrieval_backend": backend,
        "current_step": "draft_done",
    }