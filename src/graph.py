"""LangGraph 工作流组装与编译入口"""
import aiosqlite
from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import interrupt

from src.config import settings
from src.state import GovDocState
from src.agents.supervisor import supervisor_node
from src.agents.doc_writer import doc_writer_node
from src.agents.validator import validator_node
from src.agents.chat import chat_node
from src.textutil import clean_draft


MAX_RETRY = settings.max_retry


def route_after_supervisor(state: GovDocState) -> str:
    # 不是要写公文就走去 chat，别把闲聊硬套成通知
    return "chat" if state.get("kind") == "chat" else "doc_writer"


def route_after_validation(state: GovDocState) -> str:
    if state["validation_passed"]:
        return "finalize"
    if state.get("retry_count", 0) >= MAX_RETRY:
        # 自动重写额度用完还没过：开着 HITL 就交人工拍板，关掉就维持原来的“带标记直接输出”
        return "human_review" if settings.hitl_enabled else "finalize"
    return "retry"


def retry_node(state: GovDocState) -> dict:
    # 必须在回退边上做 +1，否则 retry_count 永远是 0，会无限重写
    return {
        "retry_count": state.get("retry_count", 0) + 1,
        "current_step": "retry_requested",
    }


def human_review_node(state: GovDocState) -> dict:
    """HITL 暂停点：自动校验没过、重试也用完，把稿子交给人决定怎么走。

    interrupt(payload) 在这里把图挂起，payload 由 api.py 推给前端；
    恢复时本节点从头再执行一遍，interrupt() 的返回值就是 /api/resume 传进来的 dict。
    节点里除了构造 payload 不能有副作用，否则重放会执行两次。
    """
    decision = interrupt({
        "doc_type": state.get("doc_type", ""),
        "draft": state.get("draft", ""),
        "feedback": state.get("validation_feedback", ""),
        "retry_count": state.get("retry_count", 0),
        "options": ["approve", "retry", "edit"],
    })

    if isinstance(decision, str):        # 兼容直接传 "approve" 这种裸字符串
        decision = {"action": decision}
    decision = decision or {}

    action = str(decision.get("action") or "approve").strip().lower()
    note = str(decision.get("note") or "").strip()
    text = str(decision.get("text") or "").strip()

    if action == "retry":
        # 人工要求再改一版：计数归零重新给满自动重试额度，人的意见当作新的校验意见带下去
        return {
            "human_action": "retry",
            "human_note": note,
            "retry_count": 0,
            "validation_feedback": note or state.get("validation_feedback", ""),
            "current_step": "human_retry",
        }

    if action == "edit" and text:
        # 人工改完的正文直接定稿，不再跑自动校验，finalize 里也不会二次清洗
        return {
            "human_action": "edit",
            "human_note": note,
            "draft": text,
            "validation_passed": True,
            "validation_feedback": "",
            "current_step": "human_edited",
        }

    return {
        "human_action": "approve",
        "human_note": note,
        "validation_passed": True,
        "current_step": "human_approved",
    }


def route_after_review(state: GovDocState) -> str:
    # 人工选了“再改一版”就回自动重写链路，其余（采用 / 人工改完）直接定稿
    return "retry" if state.get("human_action") == "retry" else "finalize"


def finalize_node(state: GovDocState) -> dict:
    if state.get("human_action") == "edit":
        body = (state.get("draft") or "").strip()   # 人工改过的正文原样输出，不再自动清洗
    else:
        body = clean_draft(state.get("draft", ""))
    if state.get("validation_passed"):
        final = body
    else:
        final = (
            f"【自动校验未通过，建议人工复核】\n\n"
            f"校验意见：{state.get('validation_feedback', '')}\n\n"
            f"初稿：\n{body}"
        )
    return {"final_output": final, "current_step": "finalized"}


def build_graph(checkpointer=None):
    builder = StateGraph(GovDocState)

    builder.add_node("supervisor", supervisor_node)
    builder.add_node("chat", chat_node)
    builder.add_node("doc_writer", doc_writer_node)
    builder.add_node("validator", validator_node)
    builder.add_node("retry", retry_node)
    builder.add_node("human_review", human_review_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "supervisor")
    builder.add_conditional_edges(
        "supervisor",
        route_after_supervisor,
        {
            # "键":“节点”    返回值为键   节点为之前创建的节点
            "chat": "chat",              # 普通问答：一次回答即结束
            "doc_writer": "doc_writer",  # 公文链路：检索 → 拟稿 → 校验
        },
    )
    builder.add_edge("chat", END)
    builder.add_edge("doc_writer", "validator")

    builder.add_conditional_edges(
        "validator",
        route_after_validation,
        {
            "retry": "retry",        # 先计数，再回到 doc_writer 重写
            "human_review": "human_review",   # 重试用完，挂起等人工处置
            "finalize": "finalize",
        },
    )
    builder.add_edge("retry", "doc_writer")

    # 人工处置完再决定：退回重写 or 直接定稿
    builder.add_conditional_edges(
        "human_review",
        route_after_review,
        {
            "retry": "retry",
            "finalize": "finalize",
        },
    )
    builder.add_edge("finalize", END)

    # checkpointer：用户传入的持久化方案     MemorySaver：基于内存的持久化方案     断点续接
    return builder.compile(checkpointer=checkpointer or MemorySaver())


graph = build_graph()

# 会话记忆落盘位置：重启服务后同一 thread_id 还能接着聊
CHECKPOINT_DB = settings.data_dir / ".index" / "checkpoints.sqlite"


async def init_persistent_graph():
    """把全局 graph 换成 SQLite 检查点版本；失败则由调用方退回内存模式"""
    global graph
    CHECKPOINT_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(str(CHECKPOINT_DB))
    saver = AsyncSqliteSaver(conn)
    await saver.setup()          # 首次运行自动建表
    graph = build_graph(saver)
    return graph