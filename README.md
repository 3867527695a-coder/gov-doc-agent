# 基于 Agent 的公文智能生成系统

用 LangGraph 把"写公文"拆成三个协作的 Agent：总控 Agent 判文种、拆任务，专项公文 Agent 检索政策规范后拟稿，校验 Agent 审格式与引用；校验不通过会把意见回传给写作 Agent 重写，最多两轮。全链路本地运行（Ollama + llama3.1），不依赖任何境外 API。

## 一、技术栈

| 层次 | 选型                                     | 说明                                 |
| --- |----------------------------------------|------------------------------------|
| 流程编排 | LangGraph 1.x                          | StateGraph + 条件边 + MemorySaver 检查点 |
| 大模型 | Ollama / llama3.1（也可以上自己api_key，下面有说明） | 本地推理，8GB 显存可全量上 GPU                |
| 向量检索 | bge-small-zh + pgvector / 本地 JSON 索引   | 三级降级，无 Docker 也能跑                  |
| 服务层 | FastAPI + SSE                          | 逐字流式推送生成过程（大模型生成）                  |
| 前端 | 单文件 HTML                               | 会话列表 / 阶段条 / 导出 Word（大模型生成）        |
| 导出 | python-docx                            | 按党政机关公文格式生成 .docx                  |
| 部署 | Dockerfile + docker-compose            | app + pgvector 两个容器  （大模型完成）       |

## 二、它是怎么跑起来的

用户输入一句话，先由总控 Agent 判断这是"要写公文"还是"普通提问"，走两条不同的链路：

```
用户一句话 → supervisor
   ├─ kind=chat ─→ chat（直接回答）──────────────────────→ 结束
   └─ kind=doc  ─→ doc_writer → validator
                                 ├─ 通过 ──────→ finalize → 结束
                                 ├─ 未通过 ───→ retry → doc_writer（最多重试 2 轮）
                                 └─ 重试用完 ─→ human_review ⏸ 人工处置 → finalize / retry
```

公文档的六个节点：

1. **supervisor（总控 Agent）**：判断是公文需求还是普通问答；是公文则定文种（通知 / 工作汇报 / 致辞），把任务拆成 2～4 个子任务，输出 JSON。
2. **doc_writer（专项公文 Agent）**：先按文种检索政策规范与模板，再按写作策略组装 Prompt 拟稿。
3. **validator（校验 Agent）**：规则硬校验 + 模型语义审查双保险。
4. **retry**：未通过则 `retry_count + 1`，带着校验意见回到 doc_writer 重写。
5. **human_review（人工审核）**：重试用完还没过，用 `interrupt()` 把图挂起，等人决定"采用 / 退回重写 / 改完定稿"。`HITL_ENABLED=0` 时跳过这个节点，退回"带提示直接输出"的老行为。
6. **finalize**：清洗正文（去开场白、去 Markdown、去重复稿）后输出。

**能问什么**：写通知 / 工作汇报 / 致辞走公文链路；其它问题（"通知和汇报有什么区别""这个系统怎么用""为什么要用 RAG"）走 chat 链路，直接当普通助手回答，不套公文格式、不做格式校验。分类先看规则（带"写一份 / 起草 / 帮我写"且提到文种才算写作需求；带问号、吗、怎么、区别这类算提问），规则拿不准才交给模型判，避免一句问话被硬套成通知。

三种写作策略（对应简历里的三种生成方式）：

| 策略 | key | 约束强度 |
| --- | --- | --- |
| 严格引用 | `strict` | 只允许引用材料里原样出现的法规全称，不得自造方案名、表名 |
| 整合改写 | `rewrite` | 法规名称须一致，表述可按公文逻辑重组 |
| 参考生成 | `reference` | 只借鉴结构与风格，涉及法规一律写"（待核实）" |

三级检索降级（任何一级可用即返回，不会因为没装数据库就报错）：

```
pgvector（5433 端口） → 本地向量索引（data/.index/vectors.json） → 关键词双字匹配
```

无论走哪一级，`data/policies/常用法律法规名录.txt` 都会整份追加进上下文——它是引用核对的白名单，只靠相似度检索容易漏，漏了模型写对也会被判成编造。

## 三、快速开始

前置两样东西：**Python 3.10 以上**、**Ollama**。数据库不是必需的，没有 Docker 会自动降级到本地索引。

**第 1 步：拉模型**、或者启动ollama进程服务

```bash
ollama pull llama3.1                        # 对话模型，约 4.9GB
ollama pull quentinz/bge-small-zh-v1.5      # 向量模型，512 维，约 95MB
ollama list                                 # 两个都在就继续
```

**第 2 步：装依赖**

```bash
cd 基于Agent的公文智能生成系统
python -m pip install -r requirements.txt
```

macOS / Linux 把 `python` 换成 `python3`。建议先建虚拟环境（`python -m venv .venv` 再激活），省得污染系统环境。

**第 3 步：配置文件**

不用手动建。首次运行代码会自动把 `.env.example` 复制成 `.env`，默认值就是本机 Ollama + 8000 端口，能直接跑。要改模型时才需要动它。

**第 4 步：建索引（可选，但强烈建议）**

```bash
python scripts/ingest_docs.py
```

看到 `[local] 入库完成，写入 12 条` 就说明语义检索可用了。跳过这步也能跑，会自动用关键词检索，只是召回质量差一点。

**第 5 步：启动（只跑这一个文件）**

```bash
python start.py
```

它会自己做完四件事：Ollama 没开就替你拉起来 → 检查两个模型在不在 → 没建索引就自动建一次 → 起 Web 服务并**自动打开浏览器**。看到 `服务地址：http://127.0.0.1:8000/` 就可以用了，停止服务按 `Ctrl+C`。

不想自动开浏览器就加 `--no-browser`。`run.py` 是同一个入口的旧名字，跑它效果完全一样。

## 四、在 PyCharm 里启动（推荐）

给别人演示时最省事的方式，全程点鼠标，不用记命令。

**1. 打开项目**

`File → Open`，选 **`基于Agent的公文智能生成系统`** 这一层目录（也就是能看到 `run.py`、`requirements.txt` 的那一层）。选到上一层会导致 `ModuleNotFoundError: No module named 'src'`。

**2. 配解释器**

`File → Settings → Project → Python Interpreter → Add Interpreter → Add Local Interpreter`，选 `Virtualenv Environment` → `New`，Base interpreter 挑 3.11 或 3.12，Location 用默认的 `.venv`，确定。之后解释器名显示 `.venv` 就对了。

**3. 装依赖**

依赖包在`requirements.txt`，直接在pycharm中执行该文件即可

**4. 建运行配置**

项目里已经自带一个运行配置 `.run/启动服务.run.xml`，正常情况下打开项目后右上角下拉框里直接就有 **「启动服务」**，选中它、点绿色三角即可，第 4 步可以跳过。

如果没有（比如打开层级变了、或用了别的 IDE），手工建：右上角运行按钮左侧的下拉框 → `Edit Configurations…` → `+` → `Python`，只填三项：

- Script path：选项目里的 `start.py`（跑 `run.py` 也一样）
- Parameters：留空
- Working directory：项目根（默认就是）
- Python interpreter：选第 2 步建的 `.venv`

命名成 `启动服务` 保存。

**5. 点绿色三角**

控制台先打印自检四行，最后一行是 `服务地址：http://127.0.0.1:8000`，按住 Ctrl 点链接即可打开页面。停止服务点红色方块，或控制台里 `Ctrl+C`。

**顺带两个可选的运行配置**

| 想干什么 | Script path | Parameters |
| --- | --- | --- |
| 只调 Prompt，不起服务 | `main.py` | 留空（一次生成，打印文种/校验/正文） |
| 直接跑 uvicorn（等价于 run.py，跳过自检） | 改用 `Module name` 填 `uvicorn` | `src.api:app --host 127.0.0.1 --port 8000` |

## 五、其他启动方式

**命令行起 uvicorn（最裸的方式，不做任何自检）**

```bash
python -m uvicorn src.api:app --host 127.0.0.1 --port 8000
```

**命令行交互（不启服务，直接对话）**

```bash
python main.py                 # 进入交互模式：一行一行问，输入空行或 exit 退出
python main.py "写一份关于春节放假安排的通知"        # 只跑一次，跑完退出，可在main.py中修改提问的问题
python main.py --strategy rewrite                # 换写作策略（strict / rewrite / reference）
```

交互模式会一直等你输入，每次输出文种、检索后端、校验结果和正文；单次出错不会退出，可以继续改需求再问。适合调 Prompt 或给别人演示"不打开浏览器也能用"。

**Docker Compose（可选，需要宿主机已装 Docker）**

```bash
docker compose up -d --build                       # 起 app + pgvector 两个容器
docker compose exec app python scripts/ingest_docs.py   # 容器内建索引（首次）
docker compose ps                                  # 两个都是 healthy 即可
```

然后照样打开 <http://127.0.0.1:8000>。容器里通过 `host.docker.internal:11434` 访问宿主机的 Ollama，所以宿主机必须先装 Ollama 并拉好模型；Linux 上 `extra_hosts` 已在 compose 里配好。数据库容器把 5432 映射到宿主 5433（避开本机默认的 5432），`.env` 里的 `DATABASE_URL` 已按这个端口写好，所以本机 Python 版和 Docker 版可以共用同一个向量库。

Docker 版和本机 Python 版抢同一个 8000 端口，切换前先 `docker compose down`。

## 六、用云端模型（有 API Key 的情况）

本地 Ollama 只是因为我没有api_key。只要对方服务是 **OpenAI 兼容接口**（阿里百炼、DeepSeek、智谱、Kimi、OpenAI 官方、vLLM 自建都算），改 `.env` 里几个值就能用（键已写好，只改值并打开注释），连 Ollama 都可以不装。

先理解两个独立开关：`LLM_PROVIDER` 管对话模型，`EMBEDDING_PROVIDER` 管向量模型，可以混搭。

| 组合 | LLM_PROVIDER | EMBEDDING_PROVIDER | 适用场景 |
| --- | --- | --- | --- |
| 全本地（默认） | ollama | ollama | 不联网、数据不出本机，需要显卡 |
| 对话上云 + 向量本地 | openai | ollama | 推荐。一次公文只调 3～5 次对话模型，向量化只在建库时发生，省钱且质量最好 |
| 全云 | openai | openai | 连 Ollama 都不装，但每次重建索引都要付 embedding 费用 |

**第 1 步：在 `.env` 里填 key 和地址**

阿里百炼（通义千问）：

```ini
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-你的key
OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL=qwen-plus

EMBEDDING_PROVIDER=openai
EMBEDDING_MODEL=text-embedding-v3
```

DeepSeek（注意它没有 embedding 接口，向量仍走本地 Ollama）：

```ini
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-你的key
OPENAI_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat

EMBEDDING_PROVIDER=ollama
OLLAMA_EMBED_MODEL=quentinz/bge-small-zh-v1.5
```

智谱 GLM：

```ini
LLM_PROVIDER=openai
OPENAI_API_KEY=你的key
OPENAI_BASE_URL=https://open.bigmodel.cn/api/paas/v4
LLM_MODEL=glm-4-flash

EMBEDDING_PROVIDER=openai
EMBEDDING_MODEL=embedding-3
```

OpenAI 官方：

```ini
LLM_PROVIDER=openai
OPENAI_API_KEY=sk-你的key
OPENAI_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini

EMBEDDING_PROVIDER=openai
EMBEDDING_MODEL=text-embedding-3-small
```

变量名沿用 `OPENAI_` 只是历史原因（底层是 langchain 的通用 OpenAI 客户端），填任何兼容服务都能用。

**第 2 步：重建索引（换了 embedding 就必须做）**

```bash
python scripts/ingest_docs.py
```

不同 embedding 维度不同（bge-small 512、text-embedding-v3 1024、text-embedding-3-small 1536），pgvector 旧表的维度对不上会直接插入失败。脚本现在会先删表再按当前模型的维度重建，所以不用手工清库。看到 `[pgvector] 入库完成，写入 12 条` 即可。

**第 3 步：启动**

还是 `python run.py`。自检会自动改成测云端（不再报"Ollama 连不上"），`/api/meta` 和页面徽标会显示成 `openai:qwen-plus` 这种格式。

**Docker 版怎么改**

容器不读项目里的 `.env`，要用 compose 里的变量（已改成 `${LLM_PROVIDER:-ollama}` 形式，也可以直接写在项目 `.env` 里让 compose 读），改完 `docker compose up -d`：

```yaml
LLM_PROVIDER: openai
OPENAI_API_KEY: sk-你的key
OPENAI_BASE_URL: https://dashscope.aliyuncs.com/compatible-mode/v1
LLM_MODEL: qwen-plus
```

**三条注意**

- 公文内容会发到服务方。涉密、内部未公开材料不要走公有云，换回本地 Ollama 或自建 vLLM。
- 部分兼容服务不认 `response_format=json_object`。总控 Agent 已经做了降级：JSON 模式失败会自动用普通模式再解析一遍，不影响使用。
- 想切回本地：两个 provider 都改回 `ollama`，再重跑一次 ingest（维度又变回去）。

## 七、目录与文件功能

```
基于Agent的公文智能生成系统/
├── start.py                 一键启动：拉 Ollama + 查模型 + 建索引 + 起服务 + 开浏览器
├── run.py                   旧入口，等价于 start.py
├── main.py                  CLI 入口：单次生成或交互对话，不起 Web 服务
├── requirements.txt         依赖清单
├── .env / .env.example      运行配置（前者不入库）
├── Dockerfile               应用镜像（python:3.11-slim + 国内 pip 源 + HEALTHCHECK）
├── docker-compose.yml       app + pgvector 两容器编排，端口 8000 / 5433
├── docker-up.ps1            Windows 本机专用：一键启 Ollama + WSL + compose（见附录）
├── docker-down.ps1          Windows 本机专用：一键停止（保留 pgdata 数据卷）
├── .run/启动服务.run.xml    PyCharm 运行配置，打开项目即可直接点运行
│
├── data/                    知识库（RAG 的"检索侧"素材）
│   ├── policies/
│   │   ├── 通知写作要求.txt        通知的缘由/事项/执行要求三段式规范
│   │   ├── 公文格式规范.txt        标题、主送机关、层次序数、落款等格式要点
│   │   └── 常用法律法规名录.txt    13 部常用法规全称，作为引用一致性基准
│   └── templates/
│       └── 工作汇报模板.txt        工作汇报的章节骨架
│
├── scripts/
│   └── ingest_docs.py       离线入库：切块(300/重叠40)+打 doc_type 标签+写向量库
│
├── src/
│   ├── config.py            配置中心：读 .env（绝对路径，PyCharm 下也能读到）
│   ├── llm.py               模型工厂：ChatOllama / OpenAI 兼容二选一，含停止词配置
│   ├── state.py             GovDocState：全流程共享状态定义
│   ├── textutil.py          正文清洗 + 规则校验（编造引用、Markdown、重复稿）
│   ├── graph.py             工作流组装：六节点（含 HITL 挂起）+ 条件边 + SQLite 会话检查点
│   ├── api.py               FastAPI：SSE 流式对话、人工审核续跑、健康检查、docx 导出
│   ├── export_docx.py       公文格式排版导出（A4、方正小标宋、仿宋_GB2312、28 磅行距）
│   ├── agents/
│   │   ├── supervisor.py    总控 Agent：判公文/问答、定文种、拆子任务
│   │   ├── chat.py          普通问答节点：带最近 4 轮上下文直接回答
│   │   ├── doc_writer.py    专项公文 Agent：检索 + 按策略拟稿
│   │   └── validator.py     校验 Agent：规则 + 模型双审，输出修改意见
│   └── rag/
│       ├── store.py         向量库抽象：PgVectorStore / LocalVectorStore
│       ├── retriever.py     三级降级检索 + 健康探测
│       └── prompts.py       三套写作 Prompt + 策略中文名
│
└── web/
    └── index.html           对话界面：会话列表、阶段条、运行详情、导出 Word
```

几个文件的关键点：

- **src/config.py**：`load_dotenv(ROOT / ".env")` 用绝对路径。PyCharm 默认把工作目录设成项目根，相对路径会读不到 `.env`，进而回落到 `api.openai.com` 空 key，表现为"卡在 Agent 正在处理中"直到超时。
- **src/graph.py**：`retry` 是独立节点，专门做 `retry_count + 1`。如果把计数写在条件边里，`retry_count` 永远是 0，会无限重写。
- **src/retriever.py**：先探测端口再建连接。直接让 psycopg 去连没开的 5433，要等两分钟才超时，表现就是"生成卡住"。
- **src/textutil.py**：`clean_draft` 负责去开场白、去 Markdown、去开头重复标题、截断"写完一份又写一份"；`rule_check` 是确定性校验，不依赖模型判断。
- **src/agents/validator.py**：最终通过条件是"规则无问题且模型判定通过"；引用是否合规以规则为准，模型把材料里有的法规误判成编造时会被纠正。
- **scripts/ingest_docs.py**：同一份规范对多个文种生效时按文种各存一份，否则 `filter={"doc_type": ...}` 会召回不全。

## 八、接口

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/` | 对话页面 |
| GET | `/api/meta` | 模型名、可用策略、当前检索后端 |
| GET | `/api/health` | Ollama 连通性 + 一次真实 ping |
| POST | `/api/chat` | SSE 流式生成，事件：start / plan（含 kind=doc/chat）/ retrieval / token / validation / retry / review / paused / final / done |
| POST | `/api/resume` | 人工审核后继续：`action=approve` 采用现稿、`retry` 退回重写、`edit` 采用人工改的正文；同样走 SSE |
| POST | `/api/export` | 传正文，返回排好版的 docx |
| DELETE | `/api/session/{thread_id}` | 删掉该会话在检查点里的记忆（前端删历史时顺手调用） |

## 九、会话记忆（多轮上下文）

两种对话都带上下文，靠 `thread_id` 串起来：网页里一个会话就是一个 `thread_id`。

**存在哪**

| 内容 | 位置 | 作用 |
| --- | --- | --- |
| 对话状态（`messages` 等） | `data/.index/checkpoints.sqlite` | 真正喂给模型的历史，**重启服务不丢** |
| 会话列表与正文 | 浏览器 `localStorage` 的 `govdoc.sessions.v1` | 只管左侧列表显示，清缓存就没了 |

`src/graph.py` 的 `init_persistent_graph()` 会在服务启动时把 checkpointer 从 `MemorySaver` 换成 `AsyncSqliteSaver`；这一步失败会打一行 `[warn]` 并退回内存模式，服务照常能用，只是重启后忘事。

**记住多少**

- 最近 4 轮（用户 + 助手共 8 条），单条截断 600 字：`src/agents/chat.py` 的 `HISTORY_KEEP` / `HISTORY_CHARS`
- 公文链路同样取最近 4 条：`src/agents/doc_writer.py` 的 `_history_text`
- 助手回复入库时截到 2000 字：`src/api.py` 末尾的 `aupdate_state`

所以"刚才那份改短一点""第二种再说详细"能听懂；隔了五六轮再回头指代就接不上了。

**想清空记忆**

单个会话：鼠标移到左侧会话名上，点右边的 `×`。它会同时删掉浏览器里的列表项，和后端 `checkpoints.sqlite` 里那个 `thread_id` 的检查点（走 `DELETE /api/session/{thread_id}`），删完这个会话的历史就接不上了。

全部清掉：停掉服务，删 `data/.index/checkpoints.sqlite`（连带 `-wal`、`-shm`）即可，下次启动自动重建。前端列表另算：浏览器 F12 → Application → Local Storage 里删 `govdoc.sessions.v1`。

## 十、人工审核（HITL）

自动校验没过、`MAX_RETRY` 也用完之后，图不再硬输出半成品，而是停在 `human_review` 节点等人处置。

**怎么停**

`human_review_node` 里调 `interrupt(payload)`：LangGraph 抛中断，payload 存进 checkpoint，图停在 `(human_review,)`。`/api/chat` 的 SSE 会推一个 `review` 事件（待审正文、校验意见、重试次数），紧跟 `paused`，然后**不发 `final`**——页面不显示成品，只弹审核面板。

**怎么继续**

`POST /api/resume` 收 `{thread_id, action, text?, note?}`，用 `Command(resume=...)` 把值送回中断点，`interrupt()` 的返回值就是它：

| action | 行为 |
| --- | --- |
| `approve` | 采用现稿直接 `finalize`，不再带"未通过"提示 |
| `retry` | `retry_count` 归零、`note` 当新的校验意见，回 `doc_writer` 再写一版（人工驱动的，不占自动额度） |
| `edit` | 用传来的正文替换 `draft`，跳过自动校验直接定稿；`finalize` 对人工改过的正文不再做清洗 |

节点里除构造 payload 外没有任何副作用——恢复时该节点会从头重跑一遍，写文件、发请求这类动作必须自己保证幂等。

**关掉**

`.env` 里 `HITL_ENABLED=0`，`route_after_validation` 退回老路：重试用完带着"【自动校验未通过，建议人工复核】"直接输出。

**命令行也能用**

`python main.py` 跑到挂起时会打印校验意见和整篇初稿，再问 `a/r/e`：a 采用、r 补一句要求退回重写、e 粘贴改好的正文（单独一行 `.` 结束）。没有交互终端（EOF）时按 a 处理。

## 十一、常见问题

**页面右上角显示"服务未启动"，发消息没反应**

先看浏览器地址栏：

- 如果是 `file:///.../web/index.html`，说明是双击 html 打开的，这种打开方式没有后端。请在项目里跑 `python run.py`（或 PyCharm 里运行「启动服务」），然后访问 `http://127.0.0.1:8000/`。页面检测到 `file://` 会直接给出这条提示。
- 如果地址是 8000，但服务其实没起来：多半是端口被占。`run.py` 现在会自己检查，遇到占用会打印三种原因（旧进程没退 / Docker 版在跑 / 改 `API_PORT`）。手工排查：`netstat -ano | findstr :8000`，找到 PID 后结束进程，或 `docker compose down`。

**搜到的回答是"公文"而不是正常回答**

说明这句话被判成了写作需求。只要句子里有"写一份 / 起草 / 帮我写"并提到文种就会走公文链路；想聊天就直接问，别带这些词。

**卡在"Agent 正在处理中"很久，最后报 `httpx ConnectTimeout` / `api.openai.com`**
没读到 `.env`，配置回落到 OpenAI 默认地址。检查 `.env` 是否存在、`LLM_PROVIDER` 是否为 `ollama`；与切片、GPU 都无关。

**报 `Connection refused 11434`**
Ollama 服务没起。开始菜单打开 Ollama，或执行 `ollama serve`。注意 `ollama app.exe` 装了不一定开机自启。

**接了云端 API 之后报 401 / 404**

- `401 Incorrect API key`：key 填错，或 `OPENAI_BASE_URL` 不是兼容模式地址——百炼必须带 `/compatible-mode/v1`，只写域名会 404。
- `404 model not found`：`LLM_MODEL` 名字写错，或该账号没开通这个模型。
- 改完 `.env` 必须重启服务，配置只在启动时读一次。
- Docker 版不受 `.env` 直接控制，改 `docker-compose.yml` 里的环境变量（或在项目根 `.env` 写好让 compose 读），再 `docker compose up -d`。

**检索一直显示 keyword**
索引没建（跑 `python scripts/ingest_docs.py`），或向量模型没下载完（`ollama pull quentinz/bge-small-zh-v1.5`）。关键词检索结果可用，只是召回质量差一些。

**首次请求要等十几秒**
第一次调用要把 5.5GB 模型加载进显存，之后单次生成约 10 秒（RTX 4060 Laptop 实测 55～68 字/秒）。

**需要 GPU 吗**
推荐，4060显卡跑8B模型除第一次加载10秒左右后续结果都是秒出，换cpu速度会慢很多。模型跑在 Ollama 服务里，`ollama ps` 显示 `100% GPU` 就说明已经在显卡上了；8GB 显存跑 8B Q4 刚好够。

**Docker 起不来**

先看 `docker compose ps` 是否两个都 healthy：

- `Cannot connect to the Docker daemon`：Docker 服务没启动（Windows/macOS 打开 Docker Desktop；Linux 执行 `sudo systemctl start docker`）。
- 容器 healthy 但一对话就 `Connection refused 11434`：容器没连上宿主机的 Ollama。确认宿主机 Ollama 在跑，并允许来自容器的访问——本机 Windows + WSL2 的做法见附录。
- 拉镜像 `i/o timeout`：国内网络访问 Docker Hub 需要配置镜像加速，或改用 `docker compose build` 时指定可用源。



