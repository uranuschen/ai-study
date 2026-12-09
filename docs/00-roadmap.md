# 当前学习范围

以项目已经实现的内容为准，截至第 70 课的核心能力统一通过 `main_api.py` 提供。原 Python 与课程资料保留用于对照，不逐个包装成 HTTP 接口。

| 已学内容 | 当前实现 |
|---|---|
| Python / LLM / Tool Calling 基础 | 普通类、函数、字典、模型客户端与工具协议 |
| RAG 加载、切分、Embedding、版本与入库 | `rag/`，提供预览和显式入库接口 |
| 混合检索、过滤、精排、引用、拒答 | `RAGPipeline.ask()`，返回答案与引用 |
| 单节点、双节点 State、条件路由 | 独立基础课程 API；另有两个最简暂停 / 恢复演示接口 |
| 第 60–61 课业务 Tool 与固定工作流 | JSON 订单、支付、退款查询和固定流程 API |
| 第 62–64 课 Agent / 重试 / RAG Tool | 综合诊断图，模型按需调用业务与知识库 Tool |
| 第 65 课 Checkpoint | 可选工具前暂停，使用同一会话恢复 |
| 第 66 课 Memory | 保留完整历史轮次，按轮数和字符上限裁剪 |
| 第 67 课人工确认 | 当前审批编号绑定模拟取消请求，明确批准 / 拒绝 |
| 第 69 课追踪 | 按用户要求从当前程序移除 |
| 第 70 课综合诊断 | 会话、查询、规则引用、有限重试、执行限制与审批贯通 |
| 第 71 课 MCP 概念 | `main_mcp_basics.py`，对照直接函数、function calling、MCP 与三种原语；版本台账见第 71 课文档 |
| 第 72 课 MCP Server | `main_mcp.py` 启动 Streamable HTTP，注册 hello / greet，并验证新旧协议调用 |
| 第 73 课订单 MCP Tool | 复用 JSON get_order，Server 固定租户，映射文字、结构化结果与业务失败标记 |
| 第 74 课支付退款 MCP Tools | 复用 get_payment / get_refund，保留列表与空列表成功语义，固定上限与截断提示 |
| 第 75 课校验与错误 | 字符串必填、类型、额外字段校验；HTTP / JSON-RPC / Tool 分类；固定错误与等待、结果大小限制 |
| 第 76 课业务数据库 Tool | `BUSINESS_DATA_SOURCE=json\|postgres` 切换数据源；固定 SQL、参数绑定、租户过滤、只读事务；待审阅 `biz.*` SQL 文本 |
| 第 77 课知识库 MCP Tool | `ask_knowledge_base` 复用 `RAGPipeline.ask()`，返回答案与引用；固定权限、字数与引用上限、编号对应与受控拒答 |
| 第 78 课 MCP Client | `src/agent_learning/mcp_client.py` 与 `main_mcp_client.py`，用 `mcp==2.3.0` Client 调用四个业务 Tool，对照 HTTP / stdio 与新旧协议，支持超时、错误分类与有限 1 次重连 |
| 第 79 课 Agent 接入 MCP | `TOOL_SOURCE=local\|mcp` 显式切换，MCP 工具转 function calling（`mcp_*` 映射），不可信数据包裹与清洗，`cancel_order` 保留进程内审批，停服不隐式降级本地 |
| 第 80 课阶段 6 验收 | `main_stage6_demo.py` 与验收文档，完成工具清单、职责分工、直接函数 / FastAPI / MCP 对照、新旧协议兼容与安全边界核验 |

当前不保留用量费用统计、执行日志、追踪事件或测试文件。最大执行机会与上下文字符上限只用于结束流程，不作为统计返回。阶段 6（MCP）已收口，后续进入模型微调阶段。

[当前 API 与目录](../README.md) · [调用与断点](20-fastapi.md) · [第 71 课 MCP 概念](21-mcp-basics.md) · [第 72 课 MCP Server](22-mcp-server.md) · [第 73 课订单 Tool](23-mcp-get-order.md) · [第 74 课支付退款](24-mcp-payment-refund.md) · [第 75 课校验错误](25-mcp-validation-errors.md) · [第 76 课业务数据库 Tool](26-business-postgres-tool.md) · [第 77 课知识库 Tool](27-mcp-ask-knowledge-base.md) · [第 78 课 MCP Client](28-mcp-client.md) · [第 79 课 Agent 接入 MCP](29-agent-mcp-tools.md) · [第 80 课阶段 6 验收](30-stage6-mcp-acceptance.md) · [后续业务与 MCP 设计](09-workflow-mcp-design.md)
