---
name: ai-study-context
description: >-
  本项目（ai-study，/Users/uranuschen/ai-study）的专属跨会话学习与工程记忆。
  凡涉及本项目的课程实现进度、RAG 入库与问答、FastAPI 入口（main_api.py）、LangGraph 工作流与 Agent
  （src/agent_learning/workflows/）、MCP Server（main_mcp.py、mcp_server/）、PostgreSQL 只读表结构约定，
  或查看/补充本项目历史结论时，必须先按需读取本技能及对应 references 文档。
---

# ai-study 专属记忆（ai-study-context）

本技能仅服务于 `/Users/uranuschen/ai-study` 项目，通过项目内标准目录 `.agents/skills/` 自动发现，与其他项目完全隔离。本项目下所有新旧会话均共享本目录沉淀的记忆。

## 使用说明

1. 所有操作必须严格遵守项目根目录 `AGENTS.md` 中的安全、数据库只读、代码风格与版本控制禁令（禁止 Git/SVN、禁止删除目录、禁止读取 `.env` 与 `~/.pgpass`）。
2. 根据用户当前问题，按需读取 `references/` 下对应专题文档，以及 `docs/` 中的课程设计文档。
3. 当用户要求“将本次结论沉淀/更新到本项目记忆”时，优先更新下方对应专题文档；若是全新专题（如新课程阶段、MCP Client、微调笔记），在 `references/` 下新建独立 `.md` 并在下表登记。

## 专属记忆索引

| 专题 | 文档路径 | 适用场景 |
| --- | --- | --- |
| 项目基线与课程进度记忆 | [project-memory.md](./references/project-memory.md) | 入口架构、已实现课程基线、待续课程方向与历史结论沉淀 |

## 记忆维护原则

- **只记定论**：仅沉淀已确认的架构边界、课程里程碑、接口规范与避坑结论，不贴对话流水账。
- **按专题拆分**：单文档过长时按模块（如 RAG、Workflow、MCP）拆分到 `references/` 子文档，保持按需读取、节省 Token。
- **严禁敏感信息**：不得写入任何数据库密码、API Key、`.env` 或 `~/.pgpass` 内容。
