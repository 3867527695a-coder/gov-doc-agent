"""一键启动：拉起 Ollama → 检查模型与索引 → 起 Web 服务 → 自动开浏览器

用法：
    python start.py            # 正常启动，并自动打开 http://127.0.0.1:8000/
    python start.py --no-browser
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.config import settings   # noqa: E402
from src.llm import is_local_llm  # noqa: E402

OK, BAD, WARN = "[OK]", "[!!]", "[--]"


# ---------------------------------------------------------------- 基础设施检查
def _http(url: str, timeout: float = 3.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _port_open(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) == 0


def _ollama_tags() -> dict | None:
    return _http(f"{settings.ollama_base_url.rstrip('/')}/api/tags")


def _launch_ollama() -> None:
    """Ollama 没跑就替用户拉起来（Windows 走托盘程序，其它系统走 ollama serve）"""
    if sys.platform == "win32":
        exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
        if exe.exists():
            subprocess.Popen([str(exe)], creationflags=subprocess.CREATE_NO_WINDOW)
            return
    try:
        subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        pass


def ensure_ollama() -> bool:
    if not is_local_llm():
        from src.llm import get_chat_model

        if not settings.openai_api_key:
            print(f"{BAD} LLM_PROVIDER=openai 但 OPENAI_API_KEY 为空，检查 .env")
            return False
        try:
            get_chat_model(temperature=0).invoke("ping")
            print(f"{OK} 云端模型 {settings.llm_model} 可用")
            return True
        except Exception as exc:
            print(f"{BAD} 云端模型不可用：{type(exc).__name__}: {exc}")
            return False

    if _ollama_tags() is not None:
        print(f"{OK} Ollama 已在运行（{settings.ollama_base_url}）")
    else:
        print(f"{WARN} Ollama 没在跑，正在自动启动…")
        _launch_ollama()
        for _ in range(20):
            time.sleep(1)
            if _ollama_tags() is not None:
                print(f"{OK} Ollama 已启动")
                break
        else:
            print(f"{BAD} Ollama 启动失败：请手动打开 Ollama（或执行 ollama serve）后重试")
            return False

    tags = _ollama_tags() or {}
    names = [m.get("name", "") for m in tags.get("models", [])]
    good = True
    for label, model in (("对话模型", settings.ollama_llm_model),
                         ("向量模型", settings.ollama_embed_model)):
        if any(n == model or n.split(":")[0] == model.split(":")[0] for n in names):
            print(f"{OK} {label} {model} 已就绪")
        else:
            print(f"{BAD} {label} {model} 未下载，执行：ollama pull {model}")
            good = False
    return good


def ensure_index() -> None:
    """没建过索引就自动建一次；已有索引或 pgvector 可用就跳过"""
    if settings.vector_backend == "keyword":
        print(f"{OK} 关键词检索模式，无需索引")
        return
    if settings.index_file.exists():
        print(f"{OK} 本地向量索引存在（{settings.index_file.relative_to(ROOT)}）")
        return
    if _port_open("127.0.0.1", 5433):
        print(f"{OK} 检测到 pgvector（5433）已监听，直接使用数据库里的索引")
        return
    print(f"{WARN} 还没有向量索引，自动建一次（约 1 分钟，只做这一次）…")
    code = subprocess.call([sys.executable, str(ROOT / "scripts" / "ingest_docs.py")], cwd=str(ROOT))
    if code != 0:
        print(f"{WARN} 自动建索引失败，服务仍会启动，检索会退到关键词模式")


def wait_and_open_browser(url: str, host: str, port: int) -> None:
    for _ in range(60):
        if _port_open(host, port):
            time.sleep(1.0)
            try:
                webbrowser.open(url)
            except Exception:
                pass
            return
        time.sleep(0.5)


# ---------------------------------------------------------------------- 主流程
def main() -> None:
    parser = argparse.ArgumentParser(description="公文智能生成系统 · 一键启动")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args()

    host, port = settings.api_host, settings.api_port
    url = f"http://{host}:{port}/"

    print("=" * 62)
    print(" 基于 Agent 的公文智能生成系统 · 一键启动")
    print("=" * 62)

    if _port_open(host, port):
        print(f"{BAD} 端口 {port} 已被占用，服务起不来")
        print("     ① 已有一个服务在跑：直接打开 " + url)
        print("     ② Docker 版占着端口：先执行 docker compose down（或 .\\docker-down.ps1）")
        print("     ③ 想换端口：改 .env 里的 API_PORT")
        return

    print("\n[1/3] 检查模型")
    llm_ok = ensure_ollama()

    print("\n[2/3] 检查知识库索引")
    ensure_index()

    print("\n[3/3] 启动 Web 服务")
    if not llm_ok:
        print(f"{WARN} 模型没准备好，页面能打开但对话会报错。先按上面的提示补模型，再重启")
    if not args.no_browser:
        threading.Thread(target=wait_and_open_browser, args=(url, host, port), daemon=True).start()
    print(f"{OK} 服务地址：{url}")
    print("    停止服务：在这个窗口按 Ctrl+C\n")

    import uvicorn

    uvicorn.run("src.api:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()