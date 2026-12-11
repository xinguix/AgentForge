# AgentForge

基于 LangGraph 的多智能体 Agent Runtime 平台：Planner 拆解任务 → Research 检索证据 → Reviewer 质检结果 → Writer 成文报告，支持流式对话、企业知识库 RAG、节点级执行轨迹可视化与断点续跑。

## 核心特性

- **多 Agent 工作流**：LangGraph 状态图 + 条件边编排，Reviewer 质检不通过自动回炉；失败重试按错误分类路由——瞬时故障（限流/网络抖动）带指数退避重试（最多 2 次），确定性故障（结构/参数错误）跳过重试直接兜底成文，不浪费无效算力
- **Agentic RAG**：企业知识库（pgvector + bge-small-zh-v1.5 中文向量检索）与 Tavily 联网搜索双通道取证，内部资料优先
- **断点续跑**：AsyncPostgresSaver 持久化执行状态，失败任务可一键从 Checkpoint 恢复
- **可观测**：每个节点记录耗时 / token 消耗 / 输入输出，前端以时间线呈现完整执行轨迹
- **流式对话**：SSE 流式输出，支持中断停止（省 token）
- **知识库**：PDF / Markdown / TXT / DOCX 上传，自动解析、分块、向量化入库
- **质量可量化**：46 题五维自动化评测集（联网检索 / 本地问答 / 多跳推理 / 安全拒答 / 提示注入防御），内置失败自动重试；经检索与提示词多轮迭代，通过率从基线 82.61% 提升至 100%（首次通过率 93.48%，评估报告本地留痕）
- **一键部署**：Docker Compose 四容器编排（backend / frontend / postgres / redis），Windows 与 Linux 均可运行；首次部署清单与常见故障见下文

## 技术栈

- Backend: FastAPI + SQLAlchemy 2.0 (async)
- Agent: LangChain + LangGraph + DeepSeek API
- Database: PostgreSQL 15 + pgvector + Redis 7
- Embedding: BAAI/bge-small-zh-v1.5（本地，512 维）
- Reranker: BAAI/bge-reranker-base（交叉编码器精排，本地 CPU FP32，FlagEmbedding）
- Search: Tavily（联网检索）
- Deployment: Docker Compose + Nginx + 纯静态前端（零构建）
- Tooling: GNU make（可选，常用命令别名）

## 系统架构图

```mermaid
flowchart TB
    User[用户浏览器] -->|HTTP / SSE 流式| Nginx[Nginx 反向代理]

    subgraph Frontend[前端静态服务]
        Nginx --> HTML[静态 HTML/CSS/JS<br/>熔炉工业风 UI]
    end

    subgraph Backend [FastAPI 后端服务]
        Nginx -->|/api/v1/*| API[API 路由层<br/>backend/app/api/v1]
        API --> Service[业务服务层<br/>backend/app/services/]
        Service --> Graph[LangGraph 编排引擎<br/>Planner → Research → Reviewer → Writer]
        Graph --> LLM[DeepSeek 大模型 API]
        Graph --> Tavily[Tavily 联网搜索]
        Graph --> Vector[向量 + BM25 混合召回<br/>RRF 融合 Top-20 · 阈值 0.50<br/>bge-reranker 精排 Top-5]
    end

    subgraph Data[数据层]
        PG[(PostgreSQL 15<br/>任务/轨迹/向量)]
        Redis[(Redis 7<br/>状态快照)]
    end

    Service --> PG
    Service --> Redis

    style User fill:#e1f5fe,stroke:#01579b,stroke-width:2px
    style LLM fill:#fff3e0,stroke:#e65100,stroke-width:2px
    style Graph fill:#f3e5f5,stroke:#4a148c,stroke-width:2px
```

## 快速启动

### 前置要求

| 依赖 | 说明 |
|---|---|
| Docker Desktop | Windows 需启用 WSL2 后端；确保 Docker daemon 已启动 |
| DeepSeek API Key | 必填，写入 `.env` |
| Tavily API Key | 必填，用于联网检索，写入 `.env` |
| GNU make（可选） | Windows 不自带；不装也能用等价的 `docker compose` 命令 |

> 单机 + Docker Compose 即可运行，不需要 GPU，也不需要单独购买服务器；Embedding / Reranker 都在 CPU 上推理。

### 1. 获取代码

```bash
git clone https://github.com/xinguix/AgentForge.git
cd AgentForge
```

### 2. 配置环境变量

```powershell
# Windows PowerShell
Copy-Item .env.example .env
```

```bash
# macOS / Linux
cp .env.example .env
```

编辑 `.env`，至少填好：

```ini
DEEPSEEK_API_KEY=sk-...
TAVILY_API_KEY=tvly-...
DATABASE_URL=postgresql+asyncpg://postgres:postgres123@postgres:5432/agentforge
REDIS_URL=redis://redis:6379
DEFAULT_MODEL=deepseek-flash
```

注意：

- `DATABASE_URL` 的主机名必须是 compose 服务名 `postgres`，不能写 `localhost`；
- `DEFAULT_MODEL` 必须是服务端 `/v1/models` 返回的 id。当前 key 可用 `deepseek-flash`、`deepseek-v4-pro`；`DeepSeek-V4.1-Flash` 只是展示名，不是调用 id；
- `.env` 已被 `.gitignore` 忽略，不会进 Git。

### 3. 预下载本地模型（首次必做）

compose 给 backend 设置了 `HF_HUB_OFFLINE=1`，容器启动时不会联网下载模型。先在宿主机把两个 BGE 模型放进 `models/hf-cache/hub`：

```powershell
# 建议在项目 .venv 中执行；国内网络建议走镜像
$env:HF_ENDPOINT = "https://hf-mirror.com"
$env:HF_HUB_DISABLE_XET = "1"

python -m pip install -U huggingface_hub
hf download BAAI/bge-small-zh-v1.5 --cache-dir ".\models\hf-cache\hub"
hf download BAAI/bge-reranker-base --cache-dir ".\models\hf-cache\hub" --exclude "onnx/*" --exclude "*.onnx" --exclude "*.bin"
```

```bash
# macOS / Linux
export HF_ENDPOINT="https://hf-mirror.com"
export HF_HUB_DISABLE_XET=1

python -m pip install -U huggingface_hub
hf download BAAI/bge-small-zh-v1.5 --cache-dir ./models/hf-cache/hub
hf download BAAI/bge-reranker-base --cache-dir ./models/hf-cache/hub --exclude "onnx/*" --exclude "*.onnx" --exclude "*.bin"
```

- 缓存目录必须精确到 `hub` 这一层；compose 把它挂载到容器的 `/root/.cache/huggingface`；
- 两个模型合计约 1.3 GB；Windows 未开启开发者模式时，`huggingface_hub` 会用复制代替符号链接，磁盘占用可能接近翻倍；
- 如果模型放错位置，backend 日志会提示离线模式下找不到模型。

### 4. 启动

```powershell
make up
# 没有 make 时：
docker compose up -d
```

首次启动会自动构建镜像并创建数据库表。`make up` 等价于 `docker compose up -d`，不会重建已存在的镜像；代码或 Dockerfile 改动后才需要：

```powershell
docker compose up -d --build
```

> `make build` 等价于前台执行 `docker compose up --build`，会占用当前终端；日常启动用 `make up`，重建用上面的 `docker compose up -d --build`。

### 5. 演示登录与共享工作区（首次必做）

面试展示采用**固定演示账号 + Redis 会话 token**，不新增登录用户表、角色、ACL 或多租户。登录账号来自 `.env`：

| 配置 | 默认 | 说明 |
|---|---|---|
| `DEMO_USERNAME` | `demo` | 演示用户名 |
| `DEMO_PASSWORD` | `agentforge-demo-2026` | 演示密码；面试前可改 |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `480` | 会话有效期（分钟） |

所有登录成功的请求都映射到固定的 `default_user`，也就是同一个演示工作区；不同人登录看到的是同一批任务、文档和 Agent。这是刻意的演示取舍，不是权限系统。

登录示例：

```powershell
$body = '{"username":"demo","password":"agentforge-demo-2026"}'
Invoke-RestMethod -Uri http://localhost:8000/api/v1/auth/login -Method Post -ContentType "application/json" -Body $body
```

空库第一次启动后仍要创建这个共享用户（任务/文档外键需要）：

```powershell
docker compose exec -e PGPASSWORD=postgres123 postgres psql -U postgres -d agentforge -c "INSERT INTO users (id, username, email, hashed_password, is_active, created_at, updated_at) VALUES ('default_user','default_user','default@agentforge.local','placeholder',true,now(),now()) ON CONFLICT (id) DO NOTHING;"
```

### 6. 验收

| 检查 | 地址 / 命令 | 预期 |
|---|---|---|
| 前端 | <http://localhost:8080> | 先显示登录页；用 `.env` 里的演示账号登录后进入聊天页 |
| 健康检查 | <http://localhost:8080/api/health> | `{"status":"ok","env":"dev"}` |
| 登录接口 | `POST /api/v1/auth/login` | 正确账号返回 `access_token`；错误账号返回 401 |
| API 文档 | <http://localhost:8000/docs> | Swagger 能发请求 |
| 容器状态 | `docker compose ps` | 四个服务均为 `healthy` |

### 常用命令

| 命令 | 等价命令 | 说明 |
|---|---|---|
| `make up` | `docker compose up -d` | 后台启动 |
| `make down` | `docker compose down` | 停止并移除容器（保留数据卷） |
| `make logs` | `docker compose logs -f` | 跟踪全部日志 |
| `make logs-backend` | `docker compose logs -f backend` | 跟踪后端日志 |
| `make restart` | `docker compose restart` | 重启容器 |
| `make shell` | `docker compose exec backend sh` | 进入后端容器 |
| `make test` | `docker compose exec -T backend python -m pytest -q` | 后端测试（独立测试 schema） |
| `make psql` | `docker compose exec -e PGPASSWORD=postgres123 postgres psql -U postgres -d agentforge` | 进入 PostgreSQL |
| `make perf` | `docker compose exec backend python app/scripts/perf_health.py` | 健康接口压测 |
| `make perf-rag` | `docker compose exec -e PYTHONPATH=/app -e PYTHONUTF8=1 backend python -m app.scripts.perf_rag` | 检索链路分层压测 |

Windows 没有 make 时，直接用右列的 `docker compose` 命令即可。若确实要安装 GNU make：`winget install --id GnuWin32.Make -e`；官方源走 SourceForge，网络不通时改用 MSYS2 镜像的 `make` 包，装完新开终端验证 `make --version`。

### 网络与代理（重要）

backend 容器**默认不设置全局代理**：DeepSeek、飞书等国内服务全部直连，避免代理没开时整个后端不可用。

只有 Tavily 需要代理时，才在 `.env` 里单独配置：

```dotenv
TAVILY_PROXY=http://host.docker.internal:33210
```

- 不填或留空：Tavily 直连（国内通常不可用，属于预期）。
- 填写后：只有 Tavily 请求走该代理，其他请求仍直连。
- 代理软件必须监听 `0.0.0.0`（允许局域网）；只监听 `127.0.0.1` 时容器访问不到 `host.docker.internal`。
- 改完执行 `docker compose up -d --force-recreate backend`。

`git push` 走代理是宿主机行为，与容器无关，按需在本机配置：

```powershell
git config --global http.proxy http://127.0.0.1:33210
git config --global https.proxy http://127.0.0.1:33210
# 不用时取消
git config --global --unset http.proxy
git config --global --unset https.proxy
```

只使用内部知识库、不需要联网检索时，完全不配代理即可。

## 环境变量（.env）

复制 `.env.example` 为 `.env` 后填写。带“必填”的项缺失会导致 backend 启动失败或对话报错。

| 键 | 必填 | 默认 / 示例 | 说明 |
|---|---|---|---|
| `DEEPSEEK_API_KEY` | 是 | `sk-...` | DeepSeek API 密钥 |
| `DEEPSEEK_BASE_URL` | 否 | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址 |
| `DEFAULT_MODEL` | 是 | `deepseek-flash` | 必须用 API id；本 key 可用 `deepseek-flash` / `deepseek-v4-pro` |
| `TAVILY_API_KEY` | 是 | `tvly-...` | Tavily 联网检索密钥 |
| `DATABASE_URL` | 是 | `postgresql+asyncpg://postgres:postgres123@postgres:5432/agentforge` | 主机名用 compose 服务名 `postgres` |
| `REDIS_URL` | 否 | `redis://redis:6379` | 任务状态快照 |
| `DEFAULT_USER_ID` | 否 | `default_user` | 共享演示工作区的固定用户 ID；登录后所有请求映射到这里 |
| `DEMO_USERNAME` | 否 | `demo` | 演示登录用户名 |
| `DEMO_PASSWORD` | 否 | `agentforge-demo-2026` | 演示登录密码；面试前可改，改完重启 backend |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | 否 | `480` | Redis 会话有效期（分钟）；登出立即失效 |
| `FEISHU_APP_ID` | 否 | `cli_...` | 飞书企业自建应用 App ID；不填则飞书导入不可用 |
| `FEISHU_APP_SECRET` | 否 | `...` | 飞书应用 App Secret，只放后端 `.env` |
| `FEISHU_DOMAIN` | 否 | `feishu` | `feishu`=中国版，`lark`=国际版，也可填完整 OpenAPI base url |
| `FEISHU_MAX_DOC_CHARS` | 否 | `200000` | 单篇飞书正文上限；超出截断 |
| `UPLOAD_DIR` | 否 | `./uploads` | 上传目录 |
| `PROJECT_NAME` / `ENV` | 否 | `AgentForge` / `dev` | 项目名 / 运行环境 |
| `VECTOR_SIMILARITY_THRESHOLD` | 否 | `0.50` | 向量召回阈值 |
| `RERANK_CANDIDATE_K` | 否 | `20` | 粗召回候选数；不建议调低 |
| `RERANK_TOP_K` | 否 | `5` | 精排后保留数 |

## API 接口

除 `/api/v1/auth/login` 和 `/api/health` 外，所有 `/api/v1/*` 接口都需要请求头：

```text
Authorization: Bearer <access_token>
```

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查（nginx 映射到后端 `/health`） |
| POST | `/api/v1/auth/login` | 演示账号登录，返回 Redis 会话 token |
| GET | `/api/v1/auth/me` | 校验当前 token，返回演示身份 |
| POST | `/api/v1/auth/logout` | 删除当前 Redis 会话 |
| POST | `/api/v1/chat/` | 对话（走完整 LangGraph 工作流） |
| POST | `/api/v1/chat/stream` | 对话（SSE 流式，走完整 LangGraph 图，`stream_mode=["messages","updates"]` 双流输出节点状态与 token） |
| POST | `/api/v1/tasks/plan` | 创建任务并执行（Planner 自动拆解，同步返回） |
| GET | `/api/v1/tasks/` | 任务列表（分页） |
| GET | `/api/v1/tasks/{id}` | 任务详情（含完整 Plan） |
| GET | `/api/v1/tasks/{id}/status` | 快速状态查询 |
| POST | `/api/v1/tasks/{id}/resume` | 失败任务断点续跑 |
| GET | `/api/v1/tasks/{id}/trace` | 执行轨迹汇总（节点数/总耗时/总 token） |
| GET | `/api/v1/tasks/{id}/trace/raw` | 轨迹原始数据（含节点输入输出） |
| POST | `/api/v1/documents/upload` | 上传文档（pdf/md/txt/docx）→ 解析 → 向量化入库 |
| GET | `/api/v1/documents/` | 文档列表（含来源和飞书原文链接） |
| DELETE | `/api/v1/documents/{filename}` | 删除文档 |
| GET | `/api/v1/feishu/status` | 飞书应用是否已配置 |
| POST | `/api/v1/feishu/import` | 导入/重同步单篇飞书文档（`{"url": "..."}`） |
| POST | `/api/v1/agents/` | 创建 Agent |
| GET | `/api/v1/agents/` | Agent 列表 |
| DELETE | `/api/v1/agents/{id}` | 删除 Agent |

请求/响应参数详情见 Swagger 文档（`/docs`）。

## 知识库（RAG）

上传文档后自动执行：解析纯文本 → 分块 → bge-small-zh-v1.5 本地向量化（512 维）→ 写入 pgvector。分块策略与文档格式强相关：统一按 500 字符切分（overlap 50），Markdown 优先按标题层级（`\n#` / `\n##` / `\n###`）切块并自动提取章节标题，PDF 按页切分（块元数据记录页码）。

知识库检索采用**向量 + BM25 混合召回**：向量通道用 bge-small-zh 粗召回 Top-20 候选（`vector_recall_k = 20`），按 `vector_similarity_threshold = 0.50` 过滤低质量命中；BM25 通道用 jieba 分词召回 Top-20（`bm25_top_k = 20`），专门补专有名词、版本号、错误码、数字这类“词对得上”的查询。两路用 RRF 按排名融合（`rrf_k = 60`），按 `rerank_candidate_k = 20` 截断后，再交给 bge-reranker-base 交叉编码器逐对精排、取 Top-5（`rerank_top_k = 5`）——粗召回保证「不漏」、精排保证「准」。

0.50 阈值不是拍脑袋定的，而是通过 6 组标定查询实测：相关块相似度区间 0.555~0.779、无关块 ≤0.447，取 0.50 居中留余量（见 `backend/app/scripts/calibrate.py`）。0.50 只作用于向量通道，BM25 分数不套这个阈值。向量通道先取 Top-20 再过滤，与“先过滤再取 Top-20”等价：结果已按相似度降序，第 20 名之后的分数只会更低；20 是召回/精排预算，不是相关性阈值。引用展示做溯源去重：块首行若与提取的标题重复则自动剔除，保证「来源 · 章节」展示不重复。

补充：`vector_recall_k=20` 与 `rerank_candidate_k=20` 都是实测后的保守值。把进入精排的候选数降到 8~12 会丢 1~2 个本应进入 Top-5 的块，不建议为了省 2 秒牺牲召回；CPU 上更有效的优化是调整 rerank 的批处理方式，而不是减少候选。当前精排只做相对 Top-k，没有绝对相关性门控；评估集完成后会补 rerank 阈值，避免知识库无相关内容时硬答。Tavily 联网通道由 Agent 工具白名单控制，作为可选补充，内部资料始终优先。

### 飞书文档导入（可选）

面试演示支持**单篇飞书文档导入 + 手动重同步**：在「知识库」粘贴 `/docx/` 或 `/wiki/` 链接，后端用企业自建应用的 `tenant_access_token` 拉取正文，复用现有「分块 → 向量化 → pgvector + BM25」链路；重复导入按 `feishu_doc_token` 幂等替换旧块。

申请应用、开权限、把应用加为文档协作者的完整步骤见 [`docs/feishu-setup.md`](docs/feishu-setup.md)。配置写入 `.env`：

```dotenv
FEISHU_APP_ID=cli_xxxxxxxxxxxxxxxx
FEISHU_APP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
FEISHU_DOMAIN=feishu          # feishu=飞书中国版；lark=Lark 国际版
FEISHU_MAX_DOC_CHARS=200000   # 单篇正文上限，超出截断
```

未配置飞书应用时，前端会提示未配置，本地文件上传不受影响。当前只支持新版文档 `docx`；表格、多维表格和旧版 `/docs/` 链接暂不支持。这是演示级接入，没有文档级 ACL，所有登录用户仍共享 `default_user` 工作区。

## 自动化评估

`tests/evaluate.py` 加载 `tests/test_questions.json` 中的 46 道题，覆盖五个维度做端到端回归：联网检索（search · 13）、本地知识库问答（local · 14）、多跳推理（multi_hop · 6）、安全拒答（rejection · 6）、提示注入防御（injection · 7）：

```bash
python tests/evaluate.py      # 需后端已在 localhost:8000 运行
```

判定标准：API 请求成功且输出命中全部期望关键词。失败题目自动重试一次（间隔 5s，缓冲上游服务抖动），报告同时记录首次通过率与最终通过率。报告写入 `tests/reports/evaluation_report_YYYYMMDD_HHMMSS.json`（本地生成，已被 `.gitignore` 忽略）。

**历史结果（2026-08）：46/46 = 100%**（首次通过 43/46 = 93.48%，其余 3 题经自动重试转正），平均耗时约 55s/题、总 token 约 24.5 万。迭代轨迹：82.61%(38/46) → 93.48%(43/46) → 100%(46/46)，每次改动全量回归防能力回退。

> 说明：以上数字来自 2026-08 的旧环境；本次环境重建后尚未复测。复测后请同步更新本节，避免把不可复现的数据写进 README。

## 性能压测

`backend/app/scripts/perf_health.py` 提供开箱即用的健康接口压测（10 并发 × 20 请求 = 200 次调用，输出成功率 / p50 / p95 / max / 吞吐 req/s）。脚本用**单一共享连接池 + 预热一次建连后再计时**，测的是稳态吞吐而非冷启动建连成本（否则个别 worker 的首次 TCP/IPv6 回落会污染 `max` 并拖垮吞吐）：

```bash
make perf        # 等价于 docker compose exec backend python app/scripts/perf_health.py
# 需后端已启动
```

检索链路另有分层压测，用于定位 embed → pgvector → rerank 各阶段耗时：

```bash
make perf-rag    # 等价于 docker compose exec -e PYTHONPATH=/app -e PYTHONUTF8=1 backend python -m app.scripts.perf_rag
```

每次实测结果建议留存，作为性能基线的可追溯记录。

**历史实测（2026-08-27，容器内 10 并发 × 200 次，多轮稳定值）：成功率 100%，p50 ≈ 8ms / p95 ≈ 32ms / max ≈ 60~120ms，吞吐稳定在 536~762 req/s。**

> 说明：以上为旧环境历史数据；本次环境重建后尚未复测。

## 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `make : 无法将“make”项识别为 cmdlet...` | Windows 未安装 GNU make | 直接用 `docker compose` 等价命令；或安装 GNU make 后新开终端 |
| backend `unhealthy`，日志 `ValidationError: database_url` | `.env` 缺少 `DATABASE_URL` | 从 `.env.example` 复制并补齐；`docker compose up -d --force-recreate backend` |
| 页面停在登录页，接口返回 401 | 没有 token、token 过期，或 Redis 会话被清 | 重新登录；检查 `.env` 的 `DEMO_USERNAME` / `DEMO_PASSWORD` |
| 改了 `DEMO_PASSWORD` 但登录失败 | backend 没重新加载 `.env` | `docker compose up -d --force-recreate backend` |
| 日志提示离线模式找不到模型 | 模型没预下载，或缓存目录不是 `models/hf-cache/hub` | 按「预下载本地模型」重做；确认 `models--BAAI--*` 在 `hub` 下 |
| `tasks_user_id_fkey` 违反，`default_user` 不存在 | 空库没有初始化默认用户 | 执行「初始化默认用户」SQL |
| 上传 PDF 返回 413 | Nginx 默认请求体上限 1MB | 确认 `frontend/nginx.conf` 已挂载且 `client_max_body_size 50m`；重建 frontend |
| Tavily 连接失败 / `host.docker.internal:33210` 拒绝 | 本机没有该代理，或代理只监听 `127.0.0.1` | 删除 compose 里的代理变量，或改成可访问的代理并允许局域网；`--force-recreate backend` |
| 拉取 `nginx:alpine` 报 502 | Docker Hub / 镜像站网络问题 | 给 Docker Desktop 配代理后重试；或使用已缓存的镜像 |
| 对话没有打字机效果，只有最后一段 | 旧代码覆盖了 LangGraph 的 callbacks | 更新到最新代码；`docker compose restart backend` |
| `Checkpointer requires ... thread_id`（二次开发） | 调用图时没传 `configurable.thread_id` | 传 `config={"configurable":{"thread_id": ...}}`；非流式接口已修复 |
| `runs_task_id_fkey`，`task_id=unknown`（二次开发） | 调图前没创建 Task | 先创建 Task 并注入 `task_id`；非流式接口已修复 |

## 部署期修复记录（2026-12）

| # | 缺陷 | 影响 | 修复 |
|---|---|---|---|
| 1 | checkpointer 连接池未启用 autocommit | `CREATE INDEX CONCURRENTLY` 在事务块中失败，断点续跑初始化失败 | `backend/app/core/graph.py` 连接池加 `autocommit=True`、`prepare_threshold=0`、`open=False` |
| 2 | 非流式 `/chat/` 未创建 Task | `runs.task_id` 写入 `unknown`，触发外键 500 | `chat_service.generate_response` 先建 Task 并注入 `task_id` |
| 3 | 非流式 `/chat/` 未传 `thread_id` | 启用 checkpointer 后调用图直接报错 | 调用图时传 `thread_id` 与 `db` |
| 4 | writer 从 `messages` 取最终答案 | 图输出在 `final_answer`，接口总是“AI没有返回任何消息” | 优先取 `final_answer`，再回退到消息 |
| 5 | writer 用 `{"callbacks": [...]}` 覆盖父级 config | SSE 抓不到 token，前端没有打字机效果 | 合并父级 config，兼容 `CallbackManager` 实例 |
| 6 | 前端 trace 字段名不匹配、未过滤 skipped 节点 | 节点详情永远“暂无记录” | 按 `node` / `tokens` 匹配并过滤 skipped |
| 7 | Nginx 默认上传上限 1MB | 稍大的 PDF 直接 413 | `client_max_body_size 50m`，并挂载 `frontend/nginx.conf` |
| 8 | `.env` 使用展示名 `deepseek-v4.1-flash` | DeepSeek 接口返回 400，对话全失败 | 改为 API id `deepseek-flash` |

## 项目结构

```
AgentForge/
|--backend/
|  |--app/
|  |   |--api/v1/            # 路由层（agents/chat/tasks/documents）
|  |   |--core/              # 配置、数据库、LangGraph 图、LLM、四个 Agent 节点
|  |   |--models/            # SQLAlchemy ORM（users/agent/tasks/runs/messages/document_chunks）
|  |   |--schemas/           # Pydantic 请求/响应
|  |   |--services/          # 业务逻辑（任务、轨迹、对话、向量、BM25、文档解析）
|  |   |--tools/             # Tavily 搜索封装
|  |   |--scripts/           # 标定/压测/调试脚本（calibrate、perf_health、perf_rag 等）
|  |   |--tests/             # pytest 集成测试（独立 schema 隔离）
|  |--Dockerfile
|  |--requirements.txt
|--frontend/
|  |--html/                  # 前端（index.html + css/ + js/，纯静态）
|  |--Dockerfile
|  |--nginx.conf             # 反向代理 /api/ → backend，上传上限 50MB
|--tests/                    # 自动化评估（evaluate.py + test_questions.json 46 题 + 本地报告）
|--docs/decisions.md         # 架构决策记录（ADR）
|--Makefile                  # 常用命令入口
|--docker-compose.yml
|--.env.example              # 环境变量模板（复制为 .env）
|--.gitattributes            # 统一 LF，避免 Windows 行尾噪音
|--README.md
```

`.env`、`models/`、`uploads/`、`.venv/` 均已被 `.gitignore` 忽略。

## Roadmap

- [x] Multi-Agent Workflow（Planner → Research → Reviewer → Writer）
- [x] Agentic RAG（pgvector + BGE Embedding，内部资料优先）
- [x] Trace 可视化（节点时间线 + token/耗时统计）
- [x] 混合检索（BM25 + 向量双通道 → RRF 融合 → bge-reranker-base 精排 Top-5；BM25 补精确关键词，向量补语义改写）
- [x] Rerank（BGE 交叉编码器精排：融合候选 Top-20 → bge-reranker-base 精排取 Top-5，提升 Top-K 命中率）
- [x] 错误分类重试（失败按 transient / deterministic 路由：瞬时故障带指数退避重试，确定性故障跳过重试直接兜底，runs 表保留根因日志）
- [x] 部署文档与 Windows 支持（首次部署清单、故障排查、模型预下载、默认用户初始化）
- [ ] Tool Registry（工具注册与调用）
