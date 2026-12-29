# 项目专属记忆指路（ai-study）

- 本项目（`/Users/uranuschen/ai-study`）的跨会话持久化记忆统一沉淀在项目内专属 Skill `ai-study-context`（`.agents/skills/ai-study-context/`），与其他项目完全隔离；既有强约束规则以项目根目录 `AGENTS.md` 为准。
- 凡涉及本项目课程进度、RAG / FastAPI / LangGraph 工作流 / MCP Server 架构设计、接口约定、历史排查结论或后续课程规划时，优先按需加载 `ai-study-context`。
- 当用户要求沉淀或更新本项目记忆时，直接维护 `.agents/skills/ai-study-context/references/` 下的对应专题文档并在 `SKILL.md` 登记，严禁记录 `.env`、`~/.pgpass` 或任何敏感凭据。
