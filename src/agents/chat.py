"""普通问答节点：不是要写公文时，直接以助手身份回答（带多轮上下文）"""
from src.llm import get_chat_model
from src.state import GovDocState

CHAT_SYSTEM = """你是政务办公场景里的 AI 助手，部署在"公文智能生成系统"中与你对话。
回答要求：
- 用中文，口语化、条理清楚，200 字以内，能一句话说清就一句话。
- 用户如果问"你能做什么/怎么用"，说明本系统能写通知、工作汇报、致辞，其它问题可以直接问。
- 不要用公文格式，不要加标题、主送机关、落款，不要写成分条公文体。
- 不知道就直说不知道，不要编造政策条款和法规名称。
- 前面几轮聊过的内容要接着用，用户说"它/那个/再详细点"指的是上文。"""

# 最近 4 轮（用户+助手共 8 条）；小模型上下文只有 4k，塞太多反而答得乱
HISTORY_KEEP = 8
HISTORY_CHARS = 600        # 单条历史截断，避免长公文把上下文吃光


def _history(messages, keep: int = HISTORY_KEEP) -> list[dict]:
    """把历史转成 OpenAI 风格消息；最后一条是本轮输入，已由调用方追加，这里去掉"""
    out: list[dict] = []
    for msg in list(messages or [])[:-1][-keep:]:
        if isinstance(msg, dict):
            role, content = msg.get("role", ""), msg.get("content", "")
        else:
            role = getattr(msg, "type", "")
            content = getattr(msg, "content", "")
        content = str(content or "").strip()
        if content:
            out.append({
                "role": "user" if role in ("human", "user") else "assistant",
                "content": content[:HISTORY_CHARS],
            })
    return out


def chat_node(state: GovDocState) -> dict:
    model = get_chat_model(temperature=0.3)
    resp = model.invoke([
        {"role": "system", "content": CHAT_SYSTEM},
        *_history(state.get("messages")),
        {"role": "user", "content": state["user_request"]},
    ])
    text = (getattr(resp, "content", "") or "").strip()
    return {
        "kind": "chat",
        "final_output": text,
        "current_step": "chat_done",
    }