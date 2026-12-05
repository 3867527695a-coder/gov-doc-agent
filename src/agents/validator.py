"""校验 Agent：LLM 语义审查 + 规则硬校验，双保险"""
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import JsonOutputParser

from src.state import GovDocState
from src.llm import get_chat_model
from src.textutil import clean_draft, rule_check, all_refs_in_context


VALIDATOR_PROMPT = ChatPromptTemplate.from_messages([
    ("system", """你是政务公文校验 Agent。检查以下初稿是否满足：
1. 格式要素齐全（标题、主送机关、正文、落款）。
2. 引用一致性：正文中出现的法律法规、文件名称，必须能在参考材料中原样找到，否则视为编造。
   注意方向：只查"正文提到但材料没有"，材料里有而正文没引用，不算问题。
3. 语言符合党政机关公文风格，无口语化、无 Markdown 标记、无"以上仅供参考"之类套话。
4. 正文不得复述参考材料的编号、来源标注或条款原文。

严格输出 JSON，键名必须是 passed 和 feedback：
{{"passed": true, "feedback": "不通过时只列需要改的具体问题，用分号隔开，不超过 60 字；通过时为空字符串"}}
不要输出分析过程、不要复述检查条目。"""),
    ("human", """公文类型：{doc_type}
参考材料：
{context}
初稿：
{draft}"""),
])


def validator_node(state: GovDocState) -> dict:
    # 校验对象是“清洗后、真正会输出”的正文，避免把会被自动清掉的 Markdown 当成问题
    draft = clean_draft(state.get("draft", ""))
    context = state.get("retrieved_context", "") or ""

    # 1. 规则硬校验（不依赖模型，避免模型自己给自己放水）
    issues = rule_check(draft, context, state.get("doc_type", ""))

    # 2. LLM 语义审查
    chain = VALIDATOR_PROMPT | get_chat_model(temperature=0, json_mode=True) | JsonOutputParser()
    result = chain.invoke({
        "doc_type": state["doc_type"],
        "context": context or "（无）",
        "draft": draft,
    })

    llm_passed = bool(result.get("passed", False))
    llm_feedback = str(result.get("feedback") or "")
    llm_feedback = " ".join(llm_feedback.split())[:200]   # 折叠空白，防止小模型输出大段排版噪声

    feedback = llm_feedback
    if issues:
        feedback = "；".join(issues) + ("；" + llm_feedback if llm_feedback else "")

    passed = bool(llm_passed and not issues)

    # 模型对“引用”的判断不可靠，经常把材料里明明有的法规判成没有。
    # 引用是否合规以确定性规则为准：规则没挑出问题、且正文所有引用都能在材料里找到，
    # 而模型只是在挑引用的刺（没提风格/格式问题）时，按通过处理。
    CITE_WORDS = ("参考材料", "材料中", "材料里", "编造", "原样", "引用", "条款")
    STYLE_WORDS = ("口语", "Markdown", "加粗", "标题", "要素", "主送", "落款", "格式", "重复", "套话", "复述")
    if (not passed) and not issues and all_refs_in_context(draft, context):
        if any(w in llm_feedback for w in CITE_WORDS) and not any(w in llm_feedback for w in STYLE_WORDS):
            passed = True
            feedback = ""

    return {
        "validation_passed": passed,
        "validation_feedback": feedback,
        "current_step": "validation_done",
    }