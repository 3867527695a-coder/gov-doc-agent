"""FastAPI 服务：SSE 流式对话 + docx 导出 + 健康检查"""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel

import src.graph as graphmod
from src.config import settings
from src.llm import embedding_name, model_name
from src.rag.prompts import STRATEGY_LABELS
from src.rag.retriever import backend_status
from src.export_docx import build_docx, suggest_filename
from src.textutil import clean_draft

WEB_DIR = Path(__file__).resolve().parents[1] / "web"


@asynccontextmanager
async def lifespan(app):
    # 会话记忆落盘：起服务时把 graph 换成 SQLite 检查点，挂了就退回内存
    try:
        await graphmod.init_persistent_graph()
        print(f"[ok] 会话记忆已落盘：{graphmod.CHECKPOINT_DB}")
    except Exception as exc:
        print(f"[warn] 会话持久化不可用，退回内存模式：{type(exc).__name__}: {exc}")
    yield


app = FastAPI(title="基于 Agent 的公文智能生成系统", version="1.0.0", lifespan=lifespan)


class ChatIn(BaseModel):
    message: str
    thread_id: str | None = None
    strategy: str | None = None


class ExportIn(BaseModel):
    text: str


class ResumeIn(BaseModel):
    thread_id: str
    action: str = "approve"      # approve 采用现稿 / retry 退回重写 / edit 采用人工改的正文
    text: str | None = None      # action=edit 时提交的正文
    note: str | None = None      # 补充要求，退回重写时作为新的校验意见


def sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/meta")
def meta():
    return {
        "model": model_name(),
        "embedding": embedding_name(),
        "strategies": [{"key": k, "label": v} for k, v in STRATEGY_LABELS.items()],
        "default_strategy": settings.writer_strategy,
        "max_retry": settings.max_retry,
        "vector": backend_status(),
    }


@app.get("/api/health")
def health():
    from langchain_ollama import ChatOllama  # noqa: F401  仅确认依赖存在

    status = {"model": model_name(), "vector": backend_status(), "ok": True}
    try:
        from src.llm import get_chat_model

        get_chat_model(temperature=0).invoke("ping")
        status["llm"] = "ok"
    except Exception as exc:
        status["ok"] = False
        status["llm"] = f"{type(exc).__name__}: {exc}"
        status["hint"] = "Ollama 没启动？在开始菜单打开 Ollama，或执行 ollama serve"
    return status


@app.post("/api/export")
def export(payload: ExportIn):
    data = build_docx(payload.text)
    name = suggest_filename(payload.text)
    from urllib.parse import quote

    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
    )


async def _run_stream(inp, config: dict, thread_id: str, start_event: dict | None = None):
    """把一次图执行转成 SSE 事件流，/api/chat 与 /api/resume 共用

    inp 传普通输入 dict 就是开新的一轮，传 Command(resume=...) 就是从 HITL 断点继续。
    """
    if start_event:
        yield sse(start_event)
    try:
        async for ev in graphmod.graph.astream_events(inp, config=config, version="v2"):
            kind = ev.get("event")
            node = (ev.get("metadata") or {}).get("langgraph_node")
            data = ev.get("data") or {}
            # 只认节点本身结束的事件，子链结束会重复推同一份结果
            if kind == "on_chain_end" and ev.get("name") != node:
                continue

            if kind == "on_chain_end" and node == "supervisor":
                out = data.get("output")
                if isinstance(out, dict) and out.get("doc_type"):
                    yield sse({
                        "type": "plan",
                        "kind": out.get("kind", "doc"),
                        "doc_type": out.get("doc_type"),
                        "task_plan": out.get("task_plan", []),
                    })

            elif kind == "on_chat_model_stream" and node in ("doc_writer", "chat"):
                chunk = data.get("chunk")
                text = getattr(chunk, "content", "") if chunk else ""
                if text:
                    yield sse({"type": "token", "text": text})

            elif kind == "on_chain_end" and node == "doc_writer":
                out = data.get("output")
                if isinstance(out, dict) and "citation_sources" in out:
                    yield sse({
                        "type": "retrieval",
                        "backend": out.get("retrieval_backend", ""),
                        "sources": out.get("citation_sources", []),
                    })

            elif kind == "on_chain_end" and node == "validator":
                out = data.get("output")
                if isinstance(out, dict) and "validation_passed" in out:
                    yield sse({
                        "type": "validation",
                        "passed": bool(out.get("validation_passed")),
                        "feedback": out.get("validation_feedback", ""),
                    })

            elif kind == "on_chain_end" and node == "retry":
                yield sse({"type": "retry"})

        snapshot = await graphmod.graph.aget_state(config)

        # 图停在 human_review（HITL）：不推 final，把待审稿子和校验意见交出去等人工处置
        if snapshot.next:
            vals = snapshot.values or {}
            yield sse({
                "type": "review",
                "doc_type": vals.get("doc_type", ""),
                "draft": clean_draft(vals.get("draft", "")),
                "feedback": vals.get("validation_feedback", ""),
                "retry_count": vals.get("retry_count", 0),
                "options": ["approve", "retry", "edit"],
            })
            yield sse({"type": "paused", "thread_id": thread_id})
            return

        state = snapshot.values or {}
        final = state.get("final_output", "") or state.get("draft", "")
        is_chat = state.get("kind") == "chat"
        yield sse({
            "type": "final",
            "kind": "chat" if is_chat else "doc",
            "text": final,
            "retry_count": state.get("retry_count", 0),
            "human_action": state.get("human_action", ""),
            # 普通问答不经过校验，这里给 None，前端据此不显示"未通过"
            "passed": None if is_chat else bool(state.get("validation_passed")),
            "feedback": "" if is_chat else state.get("validation_feedback", ""),
        })
        if final:
            # 助手回复要写回状态，否则下一轮模型看不到自己说过什么
            await graphmod.graph.aupdate_state(config, {"messages": [{"role": "assistant", "content": final[:2000]}]})
        yield sse({"type": "done"})
    except Exception as exc:
        yield sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})


def _sse_response(gen):
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/chat")
async def chat(payload: ChatIn):
    thread_id = payload.thread_id or uuid.uuid4().hex
    strategy = payload.strategy or settings.writer_strategy
    config = {"configurable": {"thread_id": thread_id}}

    inputs = {
        "user_request": payload.message,
        "writer_strategy": strategy,
        "retry_count": 0,
        "messages": [{"role": "user", "content": payload.message}],
    }

    return _sse_response(_run_stream(
        inputs, config, thread_id,
        {"type": "start", "thread_id": thread_id, "model": model_name(), "strategy": strategy},
    ))


@app.post("/api/resume")
async def resume(payload: ResumeIn):
    """人工审核后继续：Command(resume=...) 让图从 human_review 断点接着跑"""
    config = {"configurable": {"thread_id": payload.thread_id}}
    snapshot = await graphmod.graph.aget_state(config)

    if not snapshot.next:
        async def notice():
            yield sse({"type": "error", "message": "这个会话没有待审核的稿子（可能已定稿，或服务重启过），请重新生成。"})
        return _sse_response(notice())

    value = {
        "action": payload.action,
        "text": payload.text or "",
        "note": payload.note or "",
    }
    return _sse_response(_run_stream(
        Command(resume=value), config, payload.thread_id,
        {"type": "resume", "thread_id": payload.thread_id, "action": payload.action},
    ))


@app.delete("/api/session/{thread_id}")
async def drop_session(thread_id: str):
    """删掉一个会话在图里的检查点。前端删历史时顺手调一次，失败也不影响前端"""
    try:
        await graphmod.graph.checkpointer.adelete_thread(thread_id)
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")