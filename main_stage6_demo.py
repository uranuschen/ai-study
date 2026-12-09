import json
import os
from pathlib import Path
import sys


# 根目录直接 Run / Debug 时也能找到 src 与 mcp_server 下的模块。
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR / "src"))

# 本演示脚本默认使用本地 JSON 样例离线演示，不访问真实数据库或在线 LLM。
os.environ.setdefault("BUSINESS_DATA_SOURCE", "json")
os.environ.setdefault("LOCAL_FILES_ONLY", "true")

from fastapi.testclient import TestClient
import httpx2

from agent_learning.business.tools import JsonBusinessStore, get_order as direct_get_order
from agent_learning.core.models import SearchFilter
from agent_learning.mcp_client import McpToolClient
from agent_learning.services.agent_service import AgentService
from agent_learning.services.order_service import OrderService
from agent_learning.workflows.mcp_adapter import McpToolAdapter
import main_api
import mcp_server.server as mcp_server_mod


# 离线演示用知识库替身：模拟 RAGPipeline.ask() 返回带引用的规则答案。
class DemoRagPipeline:
    def ask(self, question: str, filters: SearchFilter) -> dict:
        return {
            "status": "answered",
            "answer": "一线城市住宿每人每晚不超过 600 元，退款处理中需等待原路退回 [1]。",
            "citations": [
                {
                    "number": 1,
                    "title": "差旅与退款规则说明（演示）",
                    "source": "财务部/规则制度/2026",
                    "excerpt": "一线城市住宿每人每晚不超过 600 元；退款状态为处理中时不等同于已到账。",
                    "location": {"section": "第1章 总则", "start": 0, "end": 42},
                }
            ],
        }


# 离线演示用确定性模型替身：按传入工具列表自动适配 local 工具名与 mcp_* 工具名。
class DemoToolModel:
    def chat_with_tools(self, messages: list, tools: list) -> dict:
        names = [item["function"]["name"] for item in tools]
        prefix = "mcp_" if "mcp_get_order" in names else ""
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        last_user = [m["content"] for m in messages if m["role"] == "user"][-1]

        # 场景 1：取消待支付订单 A1001 -> 始终调用本地进程内 cancel_order 触发人工审批。
        if "取消" in last_user and "A1001" in last_user:
            if not tool_msgs:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{
                        "id": "call_cancel_1",
                        "type": "function",
                        "function": {"name": "cancel_order", "arguments": json.dumps({"order_id": "A1001"})},
                    }],
                }
            return {"role": "assistant", "content": f"已完成模拟取消（工具模式：{prefix or 'local_'}，原始业务数据未修改）。"}

        # 场景 2：诊断订单 A1002 -> 依次查订单、支付、退款与知识库规则，最后总结事实。
        steps = [
            (f"{prefix}get_order", {"order_id": "A1002"}),
            (f"{prefix}get_payment", {"order_id": "A1002"}),
            (f"{prefix}get_refund", {"order_id": "A1002"}),
            (f"{prefix}ask_knowledge_base", {"question": "退款处理中是否表示已到账？"}),
        ]
        if len(tool_msgs) < len(steps):
            step_name, step_args = steps[len(tool_msgs)]
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "id": f"call_step_{len(tool_msgs) + 1}",
                    "type": "function",
                    "function": {"name": step_name, "arguments": json.dumps(step_args, ensure_ascii=False)},
                }],
            }

        # 解析前面查到的事实（mcp 模式从不可信信封的 result 中读取，local 模式直接读取）。
        facts = []
        for msg in tool_msgs:
            raw = json.loads(msg["content"])
            payload = raw["result"] if isinstance(raw, dict) and raw.get("untrusted_external_data") else raw
            facts.append(payload)
        order = facts[0]["data"]
        payments = facts[1]["data"]
        refunds = facts[2]["data"]
        return {
            "role": "assistant",
            "content": (
                f"订单 {order['order_id']} 状态为 {order['status']}（金额 {order['amount']} {order['currency']}，"
                f"来源 {order['source']}），支付记录 {len(payments)} 条，退款记录 {len(refunds)} 条；"
                "按规则退款处理中不代表已到账 [1]。"
            ),
        }


# 1. 对照同一能力的三种调用方式：直接函数 vs FastAPI vs MCP。
def demo_three_ways() -> None:
    print("\n=== 1. 同一能力对照：直接函数 vs FastAPI vs MCP（查询 A1002） ===")
    store = JsonBusinessStore()
    direct = direct_get_order("A1002", "acme", store=store)

    demo_services = {"orders": OrderService("acme", store.data_file, business_store=store)}
    with TestClient(main_api.create_app(services=demo_services)) as http_client:
        api_res = http_client.get("/api/orders/A1002").json()

    mcp_client = McpToolClient(in_memory_server=mcp_server_mod.mcp, mode="auto")
    mcp_res = mcp_client.call_tool("get_order", {"order_id": "A1002"})
    legacy_res = McpToolClient(in_memory_server=mcp_server_mod.mcp, mode="legacy").call_tool("get_order", {"order_id": "A1002"})

    print("直接函数：", direct["data"])
    print("FastAPI ：", api_res["data"])
    print(f"MCP 主协议({mcp_res['protocol_version']})：", mcp_res["structured_content"]["data"])
    print(f"MCP 旧协议({legacy_res['protocol_version']})：", legacy_res["structured_content"]["data"])


# 2. 对照 Agent 的 local 与 mcp 两种模式：事实一致、进程内审批、停掉 MCP 不降级本地。
def demo_agent_local_vs_mcp() -> None:
    print("\n=== 2. Agent 双模式对照：TOOL_SOURCE=local vs TOOL_SOURCE=mcp ===")
    store = JsonBusinessStore()
    pipeline = DemoRagPipeline()
    mcp_server_mod._rag_pipeline = pipeline
    filters = SearchFilter(tenant_id="acme", max_security_level=1, doc_type="policy")
    model = DemoToolModel()

    # local 模式
    local_agent = AgentService(model, pipeline, filters, store.data_file, business_store=store, tool_source="local")
    s_local = local_agent.create_session()["session_id"]
    local_diag = local_agent.ask(s_local, "诊断订单 A1002 并说明退款规则")

    # mcp 模式（使用内存 MCPServer；真实部署时改为 McpToolClient(server_url="http://127.0.0.1:8001/mcp")）
    mcp_adapter = McpToolAdapter(McpToolClient(in_memory_server=mcp_server_mod.mcp, mode="auto"))
    mcp_agent = AgentService(
        model, pipeline, filters, store.data_file,
        business_store=store, tool_source="mcp", mcp_adapter=mcp_adapter,
    )
    s_mcp = mcp_agent.create_session()["session_id"]
    mcp_diag = mcp_agent.ask(s_mcp, "诊断订单 A1002 并说明退款规则")

    print("local 诊断回答：", local_diag["answer"])
    print("mcp   诊断回答：", mcp_diag["answer"])
    print("MCP 工具名称映射：", mcp_adapter.tool_name_map)
    print("引用条数对照：", len(local_diag["citations"]), "vs", len(mcp_diag["citations"]))

    # 3. 进程内 cancel_order 审批（在 mcp 模式下依然通过 interrupt 审批，不走 MCP Server）
    print("\n=== 3. 敏感操作 cancel_order 保留在进程内走人工审批 ===")
    s_approve = mcp_agent.create_session()["session_id"]
    waiting = mcp_agent.ask(s_approve, "帮我取消待支付订单 A1001")
    print("审批等待状态：", waiting["status"], "| approval:", waiting["approval"])
    approved = mcp_agent.approve(s_approve, waiting["approval"]["approval_id"], "approve")
    print("人工批准后：", approved["status"], "| answer:", approved["answer"])

    # 4. 停止 MCP（连接拒绝）时，TOOL_SOURCE=mcp 必须如实报错并受控结束，绝不隐式降级本地
    print("\n=== 4. 停止 MCP 后的受控失败（无隐式本地降级） ===")

    def refused(request):
        raise httpx2.ConnectError("MCP server stopped")

    down_client = McpToolClient(server_url="http://127.0.0.1:8001/mcp", http_transport=httpx2.MockTransport(refused))
    down_agent = AgentService(
        model, pipeline, filters, store.data_file,
        business_store=store, tool_source="mcp", mcp_adapter=McpToolAdapter(down_client),
    )
    s_down = down_agent.create_session()["session_id"]
    down_res = down_agent.ask(s_down, "诊断订单 A1002")
    print("停服后状态：", down_res["status"])
    print("停服后提示：", down_res["answer"])


if __name__ == "__main__":
    demo_three_ways()
    demo_agent_local_vs_mcp()
