# 第 77 课：ask_knowledge_base MCP Tool

本课在 `mcp_server/server.py` 新增 `ask_knowledge_base(question)`，直接复用现有 `RAGPipeline.ask()`，保持 3 层调用结构，不重写检索、精排或回答校验逻辑。

```text
第 1 层：mcp_server/server.py → @mcp.tool() ask_knowledge_base(question)
            ↓ 异步线程等待（最多 60 秒）
第 2 层：mcp_server/server.py → query_knowledge_base(question)
            ↓ 注入 Server 固定的租户、读取级别和 policy 范围
第 3 层：agent_learning/rag/answering.py → RAGPipeline.ask(question, filters)
            ↓ knowledge_to_mcp：裁剪答案与引用、保留编号对应关系
content + structuredContent + isError
```

## 与未来 `search_docs` 的分工

- **`ask_knowledge_base`（本课实现）**：复用 `RAGPipeline.ask()`，内部包含混合召回、CrossEncoder 精排、LLM 回答和引用校验，输出是**“答案 + 引用”**，用于规则与制度问答。
- **`search_docs`（将来按需单独提供）**：若后续只需要返回原始文档证据切片而不由服务端调 LLM 总结，再单独新增工具，不把两类语义混在同一个名字里。

本工具不用于查询订单、支付或退款的实时状态；交易事实继续由 `get_order`、`get_payment`、`get_refund` 提供。

## Server 端固定权限与限制参数

对外 `inputSchema` 只公开 `question` 一个必填字符串参数；客户端传入 `tenant_id`、`max_security_level`、`doc_type` 等额外字段会被第 75 课中间件直接拒绝为 `INVALID_ARGUMENT`。

| 配置项 | 当前值 | 说明 |
|---|---|---|
| `TENANT_ID` | `"acme"` | 可信租户，由 Server 固定提供 |
| `SECURITY_LEVEL` | `1` | 最大可读密级，与 FastAPI / Agent 一致 |
| `RAG_DOC_TYPE` | `"policy"` | 只查制度规则，不把历史订单快照当作实时事实 |
| `MAX_ARGUMENT_CHARS` | `256` | 问题参数最大长度，沿用第 75 课统一校验 |
| `RAG_TOOL_TIMEOUT_SECONDS` | `60` 秒 | 单独放宽知识库工具等待上限；其他轻量工具仍保持 5 秒 |
| `MAX_ANSWER_CHARS` | `500` 字 | 回答正文字符上限，超长时裁剪并去除末尾残缺 `[编号` |
| `MAX_CITATIONS` | `3` 条 | 引用列表条数上限；超出编号在正文替换为 `[来源已省略]` |
| `MAX_EXCERPT_CHARS` | `120` 字 | 单条引用摘录上限，确保中文转义后稳在 16 KiB 以内 |

`RAGPipeline` 采用延迟初始化（`get_rag_pipeline()`），服务启动时不连接知识库也不加载本地向量模型；首次调用 `ask_knowledge_base` 时按 `local_files_only=True` 加载本机已有模型。

## 三种业务结果与失败边界

| 场景 | `status` | `citations` | `success` / `isError` | 说明 |
|---|---|---|---|---|
| 资料充足 | `answered` | 1 至 3 条，与正文 `[编号]` 严格对应 | `true` / `false` | 超出字数或条数上限时 `truncated=true` 并附 `notice` |
| 资料不足 | `insufficient_evidence` | `[]` | `true` / `false` | 明确拒答，不伪造答案或来源，不属于工具失败 |
| 无可用引用 / 校验不通过 | `invalid_answer` / `invalid_citations` / `no_usable_citations` | `[]` | `true` / `false` | 统一兜底为标准拒答文案，绝不放行无引用答案 |
| 数据库 / 模型故障 | — | — | `false` / `true` | 返回固定 `RAG_ERROR`；权限拒绝（`42501`）返回 `FORBIDDEN`，超时返回 `TOOL_TIMEOUT`，均不自动重试且不回显内部细节 |

## 调试断点与 Postman 示例

推荐断点位置：
- `mcp_server/server.py`：`ask_knowledge_base()`、`query_knowledge_base()`、`knowledge_to_mcp()`
- `src/agent_learning/rag/answering.py`：`RAGPipeline.ask()`

重启 MCP 服务：

```bash
.venv/bin/python -B main_mcp.py
```

POST 地址：`http://127.0.0.1:8001/mcp`

Headers：

| 名称 | 值 |
|---|---|
| Content-Type | application/json |
| Accept | application/json, text/event-stream |
| MCP-Protocol-Version | 2026-07-28 |
| Mcp-Method | tools/call |
| Mcp-Name | ask_knowledge_base |

Body（raw / JSON）：

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "ask_knowledge_base",
    "arguments": {"question": "差旅住宿标准是多少？"},
    "_meta": {
      "io.modelcontextprotocol/protocolVersion": "2026-07-28",
      "io.modelcontextprotocol/clientCapabilities": {}
    }
  }
}
```

可按需替换 `arguments` 观察不同场景：
- 资料充足：`{"question": "差旅住宿标准是多少？"}`（需本地 pgvector 知识库已入库且已配置 LLM Key）
- 资料不足：`{"question": "火星基地班车几点发车？"}`（预期 `status=insufficient_evidence`、`citations=[]`、`isError=false`）
- 拒绝越权字段：`{"question": "差旅标准", "tenant_id": "beta"}`（预期 `INVALID_ARGUMENT`）

执行 `tools/list` 时，当前共返回 6 个工具：`hello`、`greet`、`get_order`、`get_payment`、`get_refund`、`ask_knowledge_base`。

本次已通过临时离线替身与 TestClient 验证工具发现、Server 固定权限、资料充足、答案/引用超限裁剪与编号对应、资料不足、无可用引用、系统异常（`RAG_ERROR` / `FORBIDDEN`）及 16 KiB 体积安全线；未访问真实数据库或在线 LLM，未新增测试文件。
