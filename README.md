# AgentForge

基于 LangGraph 的多智能体 Agent Runtime 平台：Planner 拆解任务 → Research 检索证据 → Reviewer 质检结果 → Writer 成文报告，支持流式对话、企业知识库 RAG、节点级执行轨迹可视化与断点续跑。

## 核心特性

- **多 Agent 工作流**：LangGraph 状态图 + 条件边编排，Reviewer 质检不通过自动回炉；失败重试按错误分类路由——瞬时故障（限流/网络抖动）带指数退避重试（最多 2 次），确定性故障（结构/参数错误）跳过重试直接兜底成文，不浪费无效算力
- **Agentic RAG**：企业知识库（pgvector + bge-small-zh-v1.5 中文向量检索）与 Tavily 联网搜索双通道取证，内部资料优先
- **断点续跑**：AsyncPostgresSaver 持久化执行状态，失败任务可一键从 Checkpoint 恢复
- **可观测**：每个节点记录耗时 / token 消耗 / 输入输出，前端以时间线呈现完整执行轨迹
- **流式对话**：SSE 流式输出，支持中断停止（省 token）
- **知识库**：PDF / Markdown / TXT / DOCX 上传，自动解析、分块、向量化入库
- **质量可量化**：46 题五维自动化评测集（联网检索 / 本地问答 / 多跳推理 / 安全拒答 / 提示注入防御），内置失败自动重试；经检索与提示词多轮迭代，通过率从基线 82.61% 提升至 100%（首次通过率 93.48%，29 份评估报告留痕）

## 技术栈

- Backend: FastAPI + SQLAlchemy 2.0 (async)
- Agent: LangChain + LangGraph + DeepSeek API
- Database: PostgreSQL 15 + pgvector + Redis 7
- Embedding: BAAI/bge-small-zh-v1.5（本地，512 维）
- Reranker: BAAI/bge-reranker-base（交叉编码器精排，本地 CPU FP32，FlagEmbedding）
- Search: Tavily（联网检索）
- Deployment: Docker Compose + Nginx + 纯静态前端（零构建）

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
        Graph --> Vector[pgvector 检索<br/>粗召回 Top-20 · 阈值 0.50<br/>bge-reranker 精排 Top-5]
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

- Docker Desktop
- DeepSeek API key、Tavily API key

### 启动步骤

1. **克隆项目**

   ```bash
   git clone https://github.com/xinguix/AgentForge.git
   cd AgentForge
   ```

2. **配置环境变量**：编辑 `.env`，至少填入 API key（完整键名见下方「环境变量」）

   ```
   DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxx
   TAVILY_API_KEY=tvly-xxxxxxxxxxxxxxxx
   ```

3. **一键启动**

   ```bash
   make build        # 等价于 docker compose up -d --build
   ```

4. **访问**

   - 前端页面: http://localhost:8080
   - API 文档: http://localhost:8000/docs

常用命令：`make logs`（全量日志）、`make logs-backend`、`make restart`、`make clean`（停服务保留数据）、`make shell`（进入 backend 容器）、`make perf`（健康接口压测）。

## 环境变量（.env）

| 键 | 说明 |
|----|------|
| `DEEPSEEK_API_KEY` | DeepSeek API 密钥（必填） |
| `DEEPSEEK_BASE_URL` | DeepSeek 接口地址，默认 `https://api.deepseek.com/v1` |
| `DEFAULT_MODEL` | 默认模型（代码默认 `deepseek-chat`，实际运行由 `.env` 覆盖为 `deepseek-v4-flash`） |
| `TAVILY_API_KEY` | Tavily 搜索密钥（必填） |
| `DATABASE_URL` | PostgreSQL 连接串（compose 已配好） |
| `REDIS_URL` | Redis 连接串（compose 已配好） |
| `UPLOAD_DIR` | 文档上传目录，默认 `./uploads` |
| `PROJECT_NAME` / `ENV` | 项目名 / 运行环境 |

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/health` | 健康检查（nginx 映射到后端 `/health`） |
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
| POST | `/api/v1/agents/` | 创建 Agent |
| GET | `/api/v1/agents/` | Agent 列表 |
| DELETE | `/api/v1/agents/{id}` | 删除 Agent |

请求/响应参数详情见 Swagger 文档（`/docs`）。

## 知识库（RAG）

上传文档后自动执行：解析纯文本 → 分块 → bge-small-zh-v1.5 本地向量化（512 维）→ 写入 pgvector。分块策略与文档格式强相关：统一按 500 字符切分（overlap 50），Markdown 优先按标题层级（`\n#` / `\n##` / `\n###`）切块并自动提取章节标题，PDF 按页切分（块元数据记录页码）。

检索时内部知识库与 Tavily 联网搜索**双通道并行**（`asyncio.gather`），内部资料优先作为回答依据，联网结果仅作补充。知识库检索采用**两阶段漏斗**：先用 bge-small-zh 向量粗召回 Top-20 候选（`rerank_candidate_k = 20`），再按相似度阈值过滤掉低质量命中（`vector_similarity_threshold = 0.50`），最后交给 bge-reranker-base 交叉编码器对 `query`-`chunk` 逐对精排、截断取 Top-5（`rerank_top_k = 5`）——粗召回保证「不漏」、精排保证「准」。0.50 阈值不是拍脑袋定的，而是通过 6 组标定查询实测：相关块相似度区间 0.555~0.779、无关块 ≤0.447，取 0.50 居中留余量（见 `backend/app/scripts/calibrate.py`）。引用展示做溯源去重：块首行若与提取的标题重复则自动剔除，保证「来源 · 章节」展示不重复。

## 自动化评估

`tests/evaluate.py` 加载 `tests/test_questions.json` 中的 46 道题，覆盖五个维度做端到端回归：联网检索（search · 13）、本地知识库问答（local · 14）、多跳推理（multi_hop · 6）、安全拒答（rejection · 6）、提示注入防御（injection · 7）：

```bash
python tests/evaluate.py      # 需后端已在 localhost:8000 运行
```

判定标准：API 请求成功且输出命中全部期望关键词。失败题目自动重试一次（间隔 5s，缓冲上游服务抖动），报告同时记录首次通过率与最终通过率。报告写入 `tests/reports/evaluation_report_YYYYMMDD_HHMMSS.json`。

**最新结果：46/46 = 100%**（首次通过 43/46 = 93.48%，其余 3 题经自动重试转正），平均耗时约 55s/题、总 token 约 24.5 万，详见 `tests/reports/evaluation_report_20260825_234355.json`。迭代轨迹：82.61%(38/46) → 93.48%(43/46) → 100%(46/46)，每次改动全量回归防能力回退。

## 性能压测

`backend/app/scripts/perf_health.py` 提供开箱即用的健康接口压测（10 并发 × 20 请求 = 200 次调用，输出成功率 / p50 / p95 / max / 吞吐 req/s）。脚本用**单一共享连接池 + 预热一次建连后再计时**，测的是稳态吞吐而非冷启动建连成本（否则个别 worker 的首次 TCP/IPv6 回落会污染 `max` 并拖垮吞吐）：

```bash
make perf        # 等价于 docker compose exec backend python app/scripts/perf_health.py
# 需后端已启动
```

每次实测结果建议留存（`> perf_health_$(date +%Y%m%d).log`），作为性能基线的可追溯记录。
**最新实测（2026-08-27，容器内 10 并发 × 200 次，多轮稳定值）：成功率 100%，p50 ≈ 8ms / p95 ≈ 32ms / max ≈ 60~120ms，吞吐稳定在 536~762 req/s。**

## 项目结构

```
AgentForge/
|--backend/
|  |--app/
|  |   |--api/v1/            # 路由层（agents/chat/tasks/documents）
|  |   |--core/              # 配置、数据库、LangGraph 图、LLM、四个 Agent 节点
|  |   |--models/            # SQLAlchemy ORM（users/agent/tasks/runs/messages/document_chunks）
|  |   |--schemas/           # Pydantic 请求/响应
|  |   |--services/          # 业务逻辑（任务、轨迹、对话、向量、文档解析）
|  |   |--tools/             # Tavily 搜索封装
|  |   |--scripts/           # 标定/压测/调试脚本（calibrate、perf_health 等）
|  |   |--tests/             # pytest 集成测试（独立 schema 隔离，4 用例）
|  |--Dockerfile
|--frontend/
|  |--html/                  # 前端（index.html + css/ + js/，纯静态）
|  |--Dockerfile
|  |--nginx.conf             # 反向代理 /api/ → backend
|--tests/                    # 自动化评估（evaluate.py + test_questions.json 46 题 + reports/）
|--docs/decisions.md         # 架构决策记录（ADR）
|--Makefile                  # 常用命令入口
|--docker-compose.yml
|--.env
```

## Roadmap

- [x] Multi-Agent Workflow（Planner → Research → Reviewer → Writer）
- [x] Agentic RAG（pgvector + BGE Embedding，内部资料优先）
- [x] Trace 可视化（节点时间线 + token/耗时统计）
- [x] Rerank（BGE 交叉编码器精排：向量粗召回 Top-20 → 0.50 阈值过滤 → bge-reranker-base 精排取 Top-5，提升 Top-K 命中率）
- [x] 错误分类重试（失败按 transient / deterministic 路由：瞬时故障带指数退避重试，确定性故障跳过重试直接兜底，runs 表保留根因日志）
- [ ] Tool Registry（工具注册与调用）
