"""总控 Agent：任务拆解与路由"""
import json
import re

from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser

from src.state import GovDocState
from src.llm import get_chat_model


ALLOWED_DOC_TYPES = ["通知", "工作汇报", "致辞"]
DEFAULT_PLAN = ["梳理政策依据与背景", "明确范围与具体要求", "按公文格式成文"]

# 用户一句话进来，先分清是"要写公文"还是"普通提问"，否则闲聊也会被硬套成通知
DOC_HINTS = ("写一份", "写一篇", "写一段", "写个", "帮我写", "起草", "拟一份", "草拟",
             "撰写", "出一份", "生成一份")
DOC_NOUNS = ("通知", "汇报", "致辞", "公文", "讲话稿", "请示", "批复", "纪要")
QUESTION_HINTS = ("？", "?", "吗", "请问", "怎么", "如何", "为什么", "什么是", "区别",
                  "能不能", "可以吗", "介绍一下", "讲讲", "是什么", "有哪些")

SUPERVISOR_PROMPT = ChatPromptTemplate.from_messages([
    ("system", """你是政务办公助手的总控调度 Agent。先判断用户这句话属于哪一类：
- 需要写一份完整公文（通知 / 工作汇报 / 致辞）→ kind 填 "doc"
- 其他一切（提问、解释概念、问系统用法、闲聊）→ kind 填 "chat"

kind 为 doc 时，再判断公文类型（只能填 通知 / 工作汇报 / 致辞），并把写作任务拆成 2-4 个有序子任务。
kind 为 chat 时，doc_type 填 "无"，task_plan 填空数组。

严格输出 JSON，键名必须是 kind、doc_type、task_plan：
{{"kind": "doc", "doc_type": "通知", "task_plan": ["子任务1", "子任务2"]}}
{{"kind": "chat", "doc_type": "无", "task_plan": []}}"""),
    ("human", "用户需求：{user_request}"),
])


def _rule_kind(text: str) -> str:
    """不依赖模型的兜底判断：asks 里带"写/起草"+文种算需求，纯问句算问答"""
    text = text or ""
    wants_doc = any(h in text for h in DOC_HINTS) and any(n in text for n in DOC_NOUNS)
    if wants_doc:
        return "doc"
    if any(h in text for h in DOC_HINTS) and len(text) <= 30 and not any(q in text for q in QUESTION_HINTS):
        return "doc"          # 短句"写个表扬信"这类没有文种名的也算写作
    if any(q in text for q in QUESTION_HINTS):
        return "chat"
    return ""


def _guess_kind(user_request: str, raw_kind: str) -> str:
    """规则优先，规则判断不了再看模型给的 kind，都没有就按问句兜底"""
    rule = _rule_kind(user_request)
    if rule:
        return rule
    if raw_kind in ("doc", "chat"):
        return raw_kind
    return "chat"


def _invoke_plan(user_request: str) -> dict:
    chain = SUPERVISOR_PROMPT | get_chat_model(temperature=0, json_mode=True) | JsonOutputParser()
    try:
        return chain.invoke({"user_request": user_request})
    except Exception:
        # 部分 OpenAI 兼容服务不认 response_format=json_object，退回普通调用再手工抠 JSON
        resp = (SUPERVISOR_PROMPT | get_chat_model(temperature=0)).invoke({"user_request": user_request})
        content = getattr(resp, "content", "") or str(resp)
        match = re.search(r"\{.*\}", content, re.S)
        if not match:
            return {}
        try:
            return json.loads(match.group(0))
        except Exception:
            return {}


def supervisor_node(state: GovDocState) -> dict:
    result = _invoke_plan(state["user_request"])
    kind = _guess_kind(state["user_request"], str(result.get("kind") or "").strip().lower())

    if kind == "chat":
        return {
            "kind": "chat",
            "doc_type": "通知",          # 占位，走不到公文链路
            "task_plan": [],
            "current_step": "supervisor_done",
            "retry_count": 0,
        }

    doc_type = result.get("doc_type") or "通知"
    if doc_type not in ALLOWED_DOC_TYPES:
        doc_type = "通知"
    task_plan = result.get("task_plan") or DEFAULT_PLAN
    if isinstance(task_plan, str):      # 模型偶尔把子任务写成一整句
        task_plan = [task_plan]

    return {
        "kind": "doc",
        "doc_type": doc_type,
        "task_plan": task_plan,
        "current_step": "supervisor_done",
        "retry_count": 0,
    }