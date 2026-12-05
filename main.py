"""命令行入口：不进浏览器也能连续对话（也支持一条命令跑一次）"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from langgraph.types import Command

from src.graph import graph
from src.rag.prompts import STRATEGY_LABELS


def _review(result: dict, cfg: dict) -> dict:
    """HITL：图停在 human_review 时就地问一句，再用 Command(resume=...) 接着跑"""
    while result.get("__interrupt__"):
        intr = (result.get("__interrupt__") or [None])[0]
        data = getattr(intr, "value", None) or {}
        print("\n" + "-" * 60)
        print("【人工审核】自动校验未通过、重试用完，请处置：")
        print(f"校验意见：{data.get('feedback') or '（无）'}")
        print("-" * 60)
        print((data.get("draft") or "").strip())
        print("-" * 60)

        try:
            choice = input("a=采用这份稿  r=退回重写  e=手工改（直接粘贴新正文）  回车默认 a > ").strip().lower()
        except EOFError:
            choice = ""

        if choice.startswith("r"):
            try:
                note = input("补充要求（可留空）> ").strip()
            except EOFError:
                note = ""
            payload = {"action": "retry", "note": note}
        elif choice.startswith("e"):
            print("粘贴改好的正文，单独一行 . 结束：")
            lines = []
            try:
                while True:
                    line = input()
                    if line.strip() == ".":
                        break
                    lines.append(line)
            except EOFError:
                pass
            payload = {"action": "edit", "text": "\n".join(lines)}
        else:
            payload = {"action": "approve"}

        result = graph.invoke(Command(resume=payload), config=cfg)

    return result


def run(user_input: str, strategy: str = "strict") -> dict:
    print(f"\n用户需求：{user_input}")
    print(f"写作策略：{STRATEGY_LABELS.get(strategy, strategy)}")
    print("Agent 正在处理中，请稍候...\n")

    cfg = {"configurable": {"thread_id": "cli"}}
    result = _review(graph.invoke(
        {
            "user_request": user_input,
            "writer_strategy": strategy,
            "retry_count": 0,
        },
        config=cfg,
    ), cfg)

    print("=" * 60)
    if result.get("kind") == "chat":
        print("类型：普通问答")
    else:
        print(f"文种：{result.get('doc_type')}  |  检索：{result.get('retrieval_backend')}  |  "
              f"校验：{'通过' if result.get('validation_passed') else '未通过'}  |  重试：{result.get('retry_count', 0)}")
    print("=" * 60)
    print(result.get("final_output", ""))
    if result.get("citation_sources"):
        print("\n引用来源：" + "、".join(dict.fromkeys(result["citation_sources"])))
    return result


def repl(strategy: str = "strict") -> None:
    """交互模式：一行一行问，直到输入空行 / exit"""
    print("=" * 60)
    print(" 公文智能生成系统 · 命令行交互模式")
    print(" 直接描述需求即可写公文；问别的问题也会正常回答")
    print(f" 当前策略：{STRATEGY_LABELS.get(strategy, strategy)}（加 --strategy rewrite 可切换）")
    print(" 输入 exit 或直接回车退出")
    print("=" * 60)

    while True:
        try:
            text = input("\n需求> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text or text.lower() in ("exit", "quit", "q", "退出"):
            break
        try:
            run(text, strategy)
        except Exception as exc:          # 单次失败不退出，方便继续调整需求
            print(f"\n[出错] {type(exc).__name__}: {exc}")

    print("已退出。")


def main() -> None:
    parser = argparse.ArgumentParser(description="公文智能生成系统 · 命令行入口")
    parser.add_argument("message", nargs="?", help="直接给一句需求，跑完退出；不给则进入交互模式")
    parser.add_argument("--strategy", default="strict", choices=list(STRATEGY_LABELS.keys()),
                        help="写作策略：strict 严格引用 / rewrite 整合改写 / reference 参考生成")
    args = parser.parse_args()

    if args.message:
        run(args.message, args.strategy)
    else:
        repl(args.strategy)


if __name__ == "__main__":
    main()