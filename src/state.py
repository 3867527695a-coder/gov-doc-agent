"""LangGraph 共享状态定义"""
from typing import TypedDict, Literal, Annotated, Sequence

from langgraph.graph.message import add_messages


class GovDocState(TypedDict, total=False):
    # 输入
    user_request: str                       # 用户的公文需求
    kind: Literal["doc", "chat"]            # 总控判定：公文写作 / 普通问答
    doc_type: Literal["通知", "工作汇报", "致辞"]  # 由总控 Agent 判定
    writer_strategy: str                    # strict / rewrite / reference

    # 总控 Agent 产出
    task_plan: list[str]                    # 拆解后的子任务
    current_step: str                       # 当前执行到哪一步

    # 检索 / RAG 产出
    retrieved_context: str                  # 检索到的政策/模板片段
    citation_sources: list[str]             # 引用来源（用于“严格引用”策略）
    retrieval_backend: str                  # pgvector / local / keyword

    # 专项公文 Agent 产出
    draft: str                              # 公文初稿

    # 校验 Agent 产出
    validation_passed: bool
    validation_feedback: str
    retry_count: int                        # 重试计数，防止无限循环

    # 人工审核（HITL）产出
    human_action: str                       # approve 采用现稿 / retry 退回重写 / edit 采用人工改的正文
    human_note: str                         # 人工补充的要求，退回重写时当作新的校验意见

    # 最终输出
    final_output: str
    messages: Annotated[Sequence[dict], add_messages]