# 第 80 课：阶段 6（MCP）总验收与架构收口

本文件汇总第 71–79 课已落地的全部 MCP 能力，包括**工具清单、模块职责分工、直接函数 / FastAPI / MCP 三种调用方式选型对照、新旧协议复核与企业级安全边界验收清单**。

## 1. 工具清单与职责分工

### MCP Server 工具清单（`mcp_server/server.py`）

| 工具名 | 类别 | 入参 | 服务端固定边界 | 返回语义与上限 |
|---|---|---|---|---|
| `hello` | 基础演示（第 72 课） | 无（`{}`） | 无 | 返回问候文本，用于联通性核查 |
| `greet` | 基础演示（第 72 课） | `name`（1–256 字符） | 拒绝额外字段 | 返回指定姓名问候文本 |
| `get_order` | 业务只读（第 73 / 76 课） | `order_id` | `tenant_id="acme"`；数据源按 `BUSINESS_DATA_SOURCE=json\|postgres` | 订单不存在或跨租户均返回 `ORDER_UNAVAILABLE`（`isError=true`） |
| `get_payment` | 业务只读（第 74 / 76 课） | `order_id` | 同上；列表上限 `10` 条 | 返回列表，空列表为 `isError=false`；超出标明 `truncated=true` 与 `notice` |
| `get_refund` | 业务只读（第 74 / 76 课） | `order_id` | 同上；列表上限 `10` 条 | 返回列表，空列表为 `isError=false`；超出标明 `truncated=true` 与 `notice` |
| `ask_knowledge_base` | 知识库问答（第 77 课） | `question` | `tenant_id="acme"`、`max_security_level=1`、`doc_type="policy"`；等待上限 `60s` | 答案 ≤ 500 字、引用 ≤ 3 条、单条摘录 ≤ 120 字；资料不足或无可用引用走受控拒答（`isError=false`） |

### 进程内保留的敏感操作（不进入 MCP Server）

| 工具名 | 所在位置 | 职责边界 |
|---|---|---|
| `cancel_order` | `src/agent_learning/workflows/diagnosis_agent.py` | 始终留在 Agent 进程内；仅允许待支付订单，经由 LangGraph `interrupt()` 人工审批后执行模拟取消，不修改原始 JSON 或数据库 |

### 模块职责分工

```text
                     ┌────────────────────────────────────────┐
                     │          main_api.py（端口 8000）       │
                     │   AgentService / diagnosis_agent.py    │
                     │  - 进程内保留 cancel_order + interrupt  │
                     │  - TOOL_SOURCE=local -> 直接调用本地函数 │
                     │  - TOOL_SOURCE=mcp   -> McpToolAdapter │
                     └────────────────────┬───────────────────┘
                                          │ mcp_get_* -> get_* 映射
                                          │ 不可信数据信封 + 0 隐式降级
                                          ▼
                     ┌────────────────────────────────────────┐
                     │       src/agent_learning/mcp_client.py │
                     │  McpToolClient（基于 mcp==2.3.0 SDK）   │
                     │  - 连接/发现/调用/释放 + 超时管理        │
                     │  - 仅断连最多重连 1 次；其余错误 0 重试   │
                     └────────────────────┬───────────────────┘
                                          │ Streamable HTTP（主线）
                                          │ http://127.0.0.1:8001/mcp
                                          ▼
                     ┌────────────────────────────────────────┐
                     │         main_mcp.py（端口 8001）        │
                     │  mcp_server/server.py + controls.py    │
                     │  - 启动校验 BUSINESS_DATA_SOURCE        │
                     │  - 固定租户/密级/白名单校验/错误表/16KiB │
                     │  - 复用 business/tools.py & RAGPipeline │
                     └────────────────────────────────────────┘
```

## 2. 同一能力的三种调用方式对照

以“查询订单 `A1002`”为例，项目内同时保留了三种调用方式：

| 维度 | 直接函数调用 | FastAPI HTTP API | MCP（Streamable HTTP / stdio） |
|---|---|---|---|
| 项目示例 | `agent_learning.business.tools.get_order()` | `GET http://127.0.0.1:8000/api/orders/A1002` | `POST http://127.0.0.1:8001/mcp`（`tools/call: get_order`） |
| 延迟与复杂度 | 最低，进程内零网络开销 | 低，标准 RESTful JSON 接口 | 略高于直接函数（含工具发现与协议封装） |
| 跨语言 / 跨客户端复用 | 仅限同一 Python 进程 | 面向任意前端、移动端或微服务（强契约） | **面向多个外部 AI 客户端 / Agent / IDE 统一发现与调用** |
| 动态发现能力 | 无（编译/编码期写死） | 依赖 OpenAPI/Swagger 文档 | **内置 `tools/list`，AI 客户端按标准 schema 自动发现工具** |
| 适用场景 | 单个 Python 应用内部编排、固定工作流 | 业务系统对外服务（如 Spring Boot 订单/支付接口） | 跨团队、跨 AI 客户端（Cursor、IDE、多 Agent 平台）复用工具能力 |
| 企业级落地建议 | 内部模块优先直调，不必强加 MCP | 核心业务系统仍以 REST/RPC 微服务为权威来源 | 用 MCP 作为 AI 接入适配层，包装只读业务接口或知识库，不替代核心业务服务 |

## 3. 阶段 6 核心验收清单

| 验收项 | 验收标准与当前落地情况 |
|---|---|
| 1. 工具描述 | 4 个业务 Tool 的 `description` 明确用途、参数示例、数据源与边界（明确区分只读查询与写操作、问答与纯检索） |
| 2. 参数校验 | `guard_request` 中间件统一校验工具存在性、必填项、非空字符串类型、长度 `≤ 256`、`additionalProperties: false`，不回显非法输入 |
| 3. 租户与权限隔离 | `TENANT_ID="acme"`、`SECURITY_LEVEL=1`、`RAG_DOC_TYPE="policy"` 全部由 Server 固定提供，不出现在 `inputSchema`；数据库使用 `biz_ro` 只读账户与显式只读事务；审批节点在 `mcp` 模式下二次核对 `tenant_id` |
| 4. 错误分类与重试边界 | 区分 `http`（`401/403` `HTTP_AUTH_FAILED`）、`protocol`（`MCPError`）、`tool`（`isError=true` 白名单错误码）、`timeout`、`connection`；客户端仅对断连最多重连 1 次，其余错误一律 0 重试 |
| 5. 超时控制 | Server：轻量工具 `5s`、知识库 `60s` + DB `statement_timeout=4000ms`；Client：轻量工具 `10s`、知识库 `65s`（`connect ≤ 3s`） |
| 6. 结果大小与截断 | 支付/退款最多 `10` 条并带 `truncated`/`notice`；知识库答案 `≤ 500` 字、引用 `≤ 3` 条、摘录 `≤ 120` 字且编号一一对应；序列化总结果 `≤ 16 KiB`，超限返回固定 `RESULT_TOO_LARGE` |
| 7. 无隐式本地降级 & 不可信数据 | `TOOL_SOURCE=mcp` 时 MCP 停服或报错直接以 `mcp_error` 受控结束，绝不回退本地工具；返回内容经白名单字段清洗并用 `untrusted_external_data: true` 信封包裹 |
| 8. 新旧协议兼容 | 同一 `main_mcp.py` 同时通过 `mcp==2.3.0` 支持主协议 `2026-07-28`（`server/discover` + `_meta`）与兼容协议 `2025-11-25`（`initialize` 会话与释放） |

## 4. 一键演示与本机联调入口

1. **零外网依赖一键验收演示**（直接函数 vs FastAPI vs MCP、新旧协议、`local` vs `mcp` 诊断一致、进程内 `cancel_order` 审批、停掉 MCP 无隐式降级）：
   ```bash
   .venv/bin/python -B main_stage6_demo.py
   ```
   也可在 VS Code 调试栏选择 **“运行阶段6验收演示（第79-80课）”** 按 F5 单步跟踪。
2. **本机双服务真实联调（FastAPI `8000` + MCP `8001`）**：
   - 终端 1：`.venv/bin/python -B main_mcp.py`
   - 终端 2：`TOOL_SOURCE=mcp .venv/bin/python -B main_api.py`
   - 客户端独立验证：`.venv/bin/python -B main_mcp_client.py`（或 `MCP_CLIENT_DEMO_MODE=compare` 对照 HTTP、旧协议与 `stdio`）。
