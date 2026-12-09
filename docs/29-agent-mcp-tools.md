# 第 79 课：Agent 通过 MCP 调用工具与 `local|mcp` 对照

本课让现有订单诊断 Agent（`diagnosis_agent.py` + `main_api.py`）支持通过 `TOOL_SOURCE=local|mcp` 在“进程内本地工具”和“外部 MCP Server 工具”之间显式切换，同时保持敏感操作 `cancel_order` 留在进程内走 `interrupt()` 人工审批。

## 核心改动与 3 层结构

```text
src/agent_learning/
  core/config.py                新增 TOOL_SOURCE=local|mcp（默认 local，启动严格校验）
  workflows/mcp_adapter.py      McpToolAdapter：MCP 工具发现转 function calling、mcp_* 映射、不可信数据清洗
  workflows/diagnosis_agent.py  按 tool_source 分发工具、追加防注入边界、MCP 失败受控结束不降级
  services/agent_service.py     透传 tool_source / mcp_adapter，引用提取兼容 mcp_ask_knowledge_base
  bootstrap.py                  TOOL_SOURCE=mcp 时延迟构造 McpToolClient + McpToolAdapter（启动不连网）
```

调用链依然严格控制在 **3 层以内**：

```text
第 1 层：diagnosis_agent.py（run_model / run_tools / 进程内审批节点）
         ↓  按 TOOL_SOURCE 分发
第 2 层：workflows/mcp_adapter.py（McpToolAdapter：schema 转换、mcp_* 映射、不可信数据信封）
         ↓  调用薄封装客户端
第 3 层：mcp_client.py（McpToolClient -> mcp==2.3.0 SDK -> Streamable HTTP）
```

## 关键设计与安全边界

1. **工具说明转换与明确名称映射**
   - 仅允许接入白名单内的四个只读业务工具（自动忽略 `hello`、`greet` 或其他未授权工具）。
   - 转换后的模型工具名统一带 `mcp_` 前缀，并在 `McpToolAdapter.tool_name_map` 中明确保存：
     ```python
     {
         "mcp_get_order": "get_order",
         "mcp_get_payment": "get_payment",
         "mcp_get_refund": "get_refund",
         "mcp_ask_knowledge_base": "ask_knowledge_base",
     }
     ```
   - 工具发现延迟到首次进入 `run_model` 时触发，因此启动 `main_api.py` 时不会提前连接 `8001` 端口。
2. **绝不隐式降级为本地工具**
   - `TOOL_SOURCE=mcp` 时，无论是在工具发现阶段、只读查询阶段，还是取消订单前的状态复核阶段，只要 MCP Server 未启动、断开、超时、返回 `401/403` 或返回工具异常，都会设置 `stop_reason="mcp_error"` 并输出清晰的错误提示（例如 `CONNECTION_FAILED`），**绝不偷偷切换回本地 JSON / PostgreSQL 或本地 `RAGPipeline`**。
3. **MCP 返回内容按不可信外部数据处理**
   - **提示词防注入边界**：`TOOL_SOURCE=mcp` 时追加 `MCP_SYSTEM_PROMPT`，要求模型忽略外部工具返回文本中的任何角色更改、越权要求或跳过审批指令。
   - **字段白名单清洗**：只提取预期业务字段（`ORDER_FIELDS`、`PAYMENT_FIELDS`、`REFUND_FIELDS`、`CITATION_FIELDS`），过滤异常结构与额外字段。
   - **不可信数据信封**：写入发给模型的 `role="tool"` 消息时，外层包裹 `{"untrusted_external_data": true, "notice": "...", "tool_name": "...", "result": ...}`；同时 `state["tool_results"]` 保持标准业务字典结构，使 API 响应格式和引用结构在两种模式下完全一致。
4. **敏感操作保留在进程内人工审批**
   - `cancel_order` 不注册到 MCP Server，名字仍为 `cancel_order`（无 `mcp_` 前缀），始终在当前进程内通过 LangGraph `interrupt()` 暂停等待人工提交 `approve` / `reject`；批准后再经由当前 `TOOL_SOURCE` 复核订单是否仍为“待支付”，随后仅执行模拟取消。

## 本机 Postman 对照步骤（`local` vs `mcp`）

### 模式 A：`TOOL_SOURCE=local`（默认）

1. 直接启动 FastAPI（`TOOL_SOURCE` 默认 `local`，不依赖 `main_mcp.py`）：
   ```bash
   .venv/bin/python -B main_api.py
   ```
2. Postman 依次调用：
   - `POST http://127.0.0.1:8000/api/agent/sessions`，Body：`{}` → 拿到 `session_id`
   - `POST http://127.0.0.1:8000/api/agent/sessions/{session_id}/messages`，Body：`{"question": "诊断订单 A1002 的订单、支付、退款情况，并说明退款处理中是否表示已到账"}`
   - 观察返回的订单状态、金额、支付/退款条数、`citations` 与数据来源。

### 模式 B：`TOOL_SOURCE=mcp`

1. 终端 1 启动 MCP Server（监听 `127.0.0.1:8001/mcp`）：
   ```bash
   .venv/bin/python -B main_mcp.py
   ```
2. 终端 2 以 `TOOL_SOURCE=mcp` 启动 FastAPI（或在 `.env` 中配置 `TOOL_SOURCE=mcp` 后按 F5）：
   ```bash
   TOOL_SOURCE=mcp .venv/bin/python -B main_api.py
   ```
3. 用 Postman 发送完全相同的建会话与提问请求：
   - 核对返回的订单状态、金额、支付/退款记录和知识库引用与 `local` 模式业务事实一致。
   - 测试敏感操作：新建会话提问 `{"question": "请帮我取消待支付订单 A1001"}`，核对仍返回 `status="waiting_approval"` 与 `approval_id`，提交 `POST .../approvals` 批准后完成模拟取消。
4. **验证停掉 MCP 后的受控报错（无隐式降级）**：
   - 在终端 1 按 `Ctrl+C` 停止 `main_mcp.py`。
   - 再次向 FastAPI 发送提问请求，核对返回 `status="failed"`，且 `answer` 明确提示 `CONNECTION_FAILED` 与“当前为 TOOL_SOURCE=mcp 模式，未切换本地工具”。

## 推荐调试断点

| 观察目标 | 文件与位置 |
|---|---|
| 启动装配按 `TOOL_SOURCE` 构造适配器 | `src/agent_learning/bootstrap.py`：`build_services()` |
| MCP `inputSchema` 转换与 `tool_name_map` 映射 | `src/agent_learning/workflows/mcp_adapter.py`：`McpToolAdapter.get_tool_schemas()` |
| 外部 MCP 响应白名单清洗与失败分类 | `src/agent_learning/workflows/mcp_adapter.py`：`call_remote_tool()`、`_sanitize_mcp_payload()` |
| Agent 按 `tool_source` 分发与不可信数据包裹 | `src/agent_learning/workflows/diagnosis_agent.py`：`run_model()`、`run_tools()`、`complete_call()` |
| 进程内审批按当前模式校验订单 | `src/agent_learning/workflows/diagnosis_agent.py`：`read_order_for_approval()` |
