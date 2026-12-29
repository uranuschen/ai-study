# ai-study — 项目基线与长期记忆

## 1. 项目概览与核心入口

- **本地路径**：`/Users/uranuschen/ai-study`
- **权威协作约束**：见根目录 `AGENTS.md`（严禁 Git/SVN、严禁删目录、严禁读取 `.env` 与 `~/.pgpass`、不新增 test 文件、不自动调用外部 LLM API 或下载模型）。
- **核心入口**：
  - `main_api.py`：FastAPI 主入口（API + Service 分层）
  - `src/agent_learning/workflows/`：核心图与工作流实现
  - `main_ingest.py` / `main_ask.py` / `main_workflow.py`：简短手动入口
  - `main_mcp.py`、`mcp_server/server.py`、`mcp_server/controls.py`：MCP Server 入口、工具与校验控制
  - `sql/`：现有表结构权威 SQL
  - `old/`、`python_basic/`、`rag/`、`文档/`：历史对照备份，不作为新程序入口

## 2. 当前课程与功能基线摘要

- **截至第 70 课**：FastAPI 统一提供 RAG 预览/入库/问答、业务查询、基础图、固定订单流程与综合 Agent。
- **第 72～75 课（MCP Server）**：已接入 `hello` / `greet`、`get_order`、`get_payment` / `get_refund` 及入参校验与错误响应控制（文档见 `docs/22-mcp-server.md` ～ `docs/25-mcp-validation-errors.md`）。
- **待后续逐课实现**：RAG 的 MCP Tool、MCP Client、真实业务库 Tool 与微调。

## 3. 长期沉淀结论（后续按需补充）

> 后续会话中确认的课程推进状态、调试结论或设计取舍，统一补充在此处或按专题拆分到 `references/` 下的独立 `.md`。

- **数学概念讲解偏好**：讲解模型原理、Loss、梯度、注意力等概念时，避免直接甩抽象数学公式/符号（如 `-\ln(p)`、偏导符号）；若必须提到符号，须配大白话文字说明，并给一个用简单具体数字就能看懂的小例子（类似“2+3=5、权重 0.5 算得 2.5、误差 (5-2.5) 平方=6.25”）。
- **阶段 9（微调）当前基线**：阶段 6（MCP，至第 80 课）已收口，阶段 7–8 暂缓，直接进入阶段 9；沿用现有订单/支付/退款（JSON/PG）与制度知识库做极简四字段微调，算力优先使用 Google AI Pro 自带 Colab，`.ipynb` 归档在根目录 `finetune/`（已完成并归档第 101–103 课）。
