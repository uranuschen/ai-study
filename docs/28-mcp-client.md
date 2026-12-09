# 第 78 课：编写 MCP Client 与 HTTP / stdio 对照

本课使用固定版本 `mcp==2.3.0` 的官方客户端 `mcp.client.Client` 做一层薄封装，统一完成**连接、发现工具、调用四个业务 Tool、错误分类、超时控制、有限重连与资源释放**，同时对照 **Streamable HTTP** 与 **stdio** 两种传输方式，以及主协议 `server/discover`（`2026-07-28`）与旧协议 `initialize`（`2025-11-25`）。

本课不手写 HTTP 协议帧或 JSON-RPC 拼装，也不改写第 72–77 课已实现的 MCP Server 工具逻辑。

## 文件与 3 层调用结构

```text
main_mcp_client.py                 第 1 层：手动运行与 HTTP / stdio / 内存对照入口
src/agent_learning/
  core/config.py                   新增 MCP_SERVER_URL（默认 http://127.0.0.1:8001/mcp）
  mcp_client.py                    第 2 层：McpToolClient 薄封装（超时、有限重连、安全错误分类）
mcp_server/
  stdio_server.py                  极简 stdio 服务端入口（仅供 stdio 对照，不动 main_mcp.py）
```

整条调用链严格控制在 **3 层以内**：

```text
第 1 层：main_mcp_client.py（或第 79 课的 Agent）
         ↓  调用 client.list_tools() / client.call_tool(...) / client.run_session(...)
第 2 层：src/agent_learning/mcp_client.py（McpToolClient）
         ↓  通过 AsyncExitStack 打开连接、设置超时、分类异常、必要时最多重连 1 次
第 3 层：mcp==2.3.0 SDK（Client + streamable_http_client / StdioServerParameters / 内存 Server）
```

> 架构说明：客户端模块 `src/agent_learning/mcp_client.py` **不反向导入 `mcp_server/`**，仅维护已知工具错误码白名单和固定中文说明，保证客户端与服务端解耦，方便第 79 课 Agent 直接复用。

## 配置与启动运行

### 1. 默认 Streamable HTTP 模式（推荐主线）

先启动已有 MCP Server（占用 `127.0.0.1:8001/mcp`）：

```bash
.venv/bin/python -B main_mcp.py
```

再新开终端运行第 78 课客户端（默认连接 `MCP_SERVER_URL`，未配置时为 `http://127.0.0.1:8001/mcp`）：

```bash
.venv/bin/python -B main_mcp_client.py
```

也可以在 VS Code 的“运行和调试”中先选 **“启动 MCP”**，再选 **“运行 MCP Client（第78课）”** 按 F5 单步调试。

默认会依次调用四个业务 Tool 与两个典型错误案例：
- `get_order`（`{"order_id": "A1002"}`）
- `get_payment`（`{"order_id": "A1002"}`）
- `get_refund`（`{"order_id": "A1002"}`）
- `ask_knowledge_base`（`{"question": "差旅住宿标准是多少？"}`）
- `get_order`（`{"order_id": "A9999"}` —— 观察工具失败 `isError=true` 与 `ORDER_UNAVAILABLE`）
- `unknown_tool_demo`（`{}` —— 观察协议错误 `MCPError` 与 `-32602`）

> 若本机未配置知识库或想跳过在线 LLM 问答，可临时关闭 `ask_knowledge_base`：
> ```bash
> MCP_DEMO_INCLUDE_RAG=false .venv/bin/python -B main_mcp_client.py
> ```

### 2. 切换 stdio / memory / compare 对照模式

不用命令行解析器，直接通过环境变量或修改 `main_mcp_client.py` 顶部的 `DEMO_MODE` 切换：

```bash
# stdio 子进程模式（无需先起 main_mcp.py，客户端自动拉起 mcp_server/stdio_server.py）
MCP_CLIENT_DEMO_MODE=stdio MCP_DEMO_INCLUDE_RAG=false .venv/bin/python -B main_mcp_client.py

# 内存模式（直连 MCPServer 对象，不走网络端口，适合离线核查工具行为）
MCP_CLIENT_DEMO_MODE=memory MCP_DEMO_INCLUDE_RAG=false .venv/bin/python -B main_mcp_client.py

# 综合对照（同时运行 HTTP 2026-07-28、HTTP 2025-11-25 旧协议与 stdio 子进程；需先启动 main_mcp.py）
MCP_CLIENT_DEMO_MODE=compare MCP_DEMO_INCLUDE_RAG=false .venv/bin/python -B main_mcp_client.py
```

## 主协议与旧协议对照

`mcp==2.3.0` 的 `Client` 通过 `mode` 参数自动处理协议协商，不需要手写两套客户端：

| 构造参数 | 协议版本 | 建连方式 | 说明 |
|---|---|---|---|
| `mode="auto"`（默认） | `2026-07-28` | 先发送 `server/discover` 探测版本与能力，后续每次请求在 `_meta` 自动携带协议版本与能力信息 | 主协议，无状态请求更适合 HTTP 网关与多实例部署 |
| `mode="legacy"` | `2025-11-25` | 发送 `initialize` + `notifications/initialized` 建立有状态会话，退出时关闭会话 | 旧协议对照，验证 SDK 向下兼容能力 |

可在 `McpToolClient(mode="auto")` 与 `McpToolClient(mode="legacy")` 返回结果的 `protocol_version` 字段直观看到协商结果（`2026-07-28` 与 `2025-11-25`）。

## Streamable HTTP 与 stdio 对照

| 维度 | Streamable HTTP（企业开发主线） | stdio（本地工具对照） |
|---|---|---|
| 通信载体 | 本机或远程 HTTP POST（`http://127.0.0.1:8001/mcp`） | 客户端拉起本地子进程，通过 `stdin` / `stdout` 管道收发 JSON-RPC |
| 进程与部署 | Server 独立常驻运行，可被多个 Agent / 微服务共用，易放网关与统一鉴权 | 每个客户端独享一个本地子进程，多见于 IDE / 桌面端本地插件 |
| 生命周期管理 | 退出 `async with` 时关闭 `httpx2.AsyncClient` 与会话 | 退出 `async with` 时关闭管道并终止子进程，避免残留僵尸进程 |
| 日志输出边界 | `print()` 写到 Server 自己的终端，不影响 HTTP 响应 | **`stdout` 是协议专用通道，绝不能向 `stdout` 执行 `print()`**，异常或提示只能走 `stderr` |
| 第 79 课 Agent 使用方式 | **主线仅接入 Streamable HTTP**，保持架构清晰 | 仅保留极简对照脚本，不给 Agent 增加双传输复杂度 |

## 错误分类、超时与有限重连边界

客户端严格区分五类失败，且**仅对连接建连失败或中途断连做最多 1 次重连**，绝不对认证、权限、业务失败或超时盲目重试：

| 失败层级 (`layer`) | 常见触发场景 | 返回 `error_code` | 客户端重试次数 |
|---|---|---|---|
| `tool` | 服务端返回 `isError=true`（如订单不存在、参数错误、`FORBIDDEN`、`TOOL_TIMEOUT`、`BUSINESS_ERROR`、`RAG_ERROR`、`RESULT_TOO_LARGE`） | 仅接收白名单固定错误码，未知一律归为 `TOOL_ERROR` | **0 次** |
| `protocol` | SDK 抛出 `MCPError`（如未知工具 `-32602`、未知方法 `-32601`、请求头不匹配 `-32020`） | 协议错误码字符串（如 `"-32602"`） | **0 次** |
| `http` | 接入层返回 `HTTP 401/403` 或其他非 2xx 非协议响应 | `HTTP_AUTH_FAILED` / `HTTP_FAILED` | **0 次** |
| `timeout` | 客户端等待超过设定秒数（默认轻量工具 `10s`，`ask_knowledge_base` `65s`） | `CLIENT_TIMEOUT` | **0 次** |
| `connection` | 目标端口未启动、连接被拒绝、网络/管道中途断开 | `CONNECTION_FAILED` | **最多重连 1 次**（总尝试最多 2 次） |

客户端超时略大于服务端等待上限（服务端轻量 `5s` / 知识库 `60s`，客户端默认 `10s` / `65s`），确保优先收到服务端明确的 `TOOL_TIMEOUT`；当网络卡死或服务端无响应时，再由客户端超时兜底结束。

## 推荐调试断点

| 观察目标 | 文件与位置 |
|---|---|
| 1. 切换演示模式与 4 个业务调用参数 | `main_mcp_client.py`：`build_demo_calls()`、`run_single_mode()` |
| 2. SDK 建连、HTTP 响应状态钩子与协议协商 | `src/agent_learning/mcp_client.py`：`McpToolClient._open_sdk_client()` |
| 3. 单次工具调用、有限 1 次重连判断 | `src/agent_learning/mcp_client.py`：`McpToolClient._call_tool_async()` |
| 4. `isError` 白名单校验与异常分级分类 | `src/agent_learning/mcp_client.py`：`_parse_call_result()`、`_classify_exception()` |
| 5. `stdio` 子进程服务端启动与配置校验 | `mcp_server/stdio_server.py` |
