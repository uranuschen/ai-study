import json
import os
from pathlib import Path
import sys


# 根目录直接 Run / Debug 时也能找到 src 与 mcp_server 下的模块。
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR / "src"))

from agent_learning.mcp_client import McpToolClient, create_stdio_server_params


# 演示模式开关（不用命令行解析器，改这里或设置环境变量即可切换）：
# - "http"   ：连接本地已启动的 main_mcp.py（Streamable HTTP，默认主线）
# - "stdio"  ：自动拉起 mcp_server/stdio_server.py 子进程，通过标准输入输出通信
# - "memory" ：内存通道直连 MCPServer 对象，不走网络端口
# - "compare"：同时对照 HTTP、stdio，以及主协议（2026-07-28）与旧协议（2025-11-25）
DEMO_MODE = os.getenv("MCP_CLIENT_DEMO_MODE", "http").strip().lower()
# 是否包含第 4 个业务工具 ask_knowledge_base（会实际查知识库并调用 LLM，离线演练可设为 false）。
INCLUDE_KNOWLEDGE_BASE = os.getenv("MCP_DEMO_INCLUDE_RAG", "true").strip().lower() == "true"


# 构造本次要调用的业务工具与典型错误案例列表。
def build_demo_calls(include_rag: bool) -> list[tuple[str, dict]]:
    calls = [
        ("get_order", {"order_id": "A1002"}),
        ("get_payment", {"order_id": "A1002"}),
        ("get_refund", {"order_id": "A1002"}),
    ]
    if include_rag:
        calls.append(("ask_knowledge_base", {"question": "差旅住宿标准是多少？"}))
    # 追加两个典型错误案例，直观对照工具失败（isError=True）与协议错误（MCPError）。
    calls.append(("get_order", {"order_id": "A9999"}))
    calls.append(("unknown_tool_demo", {}))
    return calls


# 以易读的 JSON 片段打印单次会话结果，方便在控制台或断点处核对字段。
def print_session_summary(title: str, summary: dict) -> None:
    print(f"\n=== {title} ===")
    print(
        f"transport={summary['transport']} | mode={summary['mode']} | "
        f"protocol_version={summary['protocol_version']} | "
        f"server={summary['server_name']} | reconnects_used={summary['reconnects_used']}"
    )
    if not summary["success"]:
        print(f"会话失败：layer={summary['layer']}, error_code={summary['error_code']}, error={summary['error']}")
        return
    print(f"发现工具（{len(summary['tool_names'])} 个）：{summary['tool_names']}")
    for item in summary["results"]:
        status_label = "成功" if item["success"] else f"失败({item['layer']}/{item['error_code']})"
        print(f"\n- 工具 {item['tool_name']} -> {status_label}（尝试 {item['attempts']} 次，is_error={item['is_error']}）")
        if item["structured_content"] is not None:
            print("  structured_content:", json.dumps(item["structured_content"], ensure_ascii=False))
        elif item["error"]:
            print("  error:", item["error"])
        elif item["text"]:
            print("  text:", item["text"])


# 演示单个传输模式下的完整生命周期：连接 -> 发现 -> 调用业务 Tool 与错误案例 -> 释放。
def run_single_mode(mode_name: str, include_rag: bool) -> None:
    calls = build_demo_calls(include_rag)
    if mode_name == "http":
        client = McpToolClient(mode="auto")
        print_session_summary("Streamable HTTP（主协议 auto -> 2026-07-28）", client.run_session(calls))
        return
    if mode_name == "stdio":
        # 注意：stdio 服务端会把 stdout 当成协议管道，任何额外 print 都会破坏通信。
        client = McpToolClient(stdio_params=create_stdio_server_params(), mode="auto")
        print_session_summary("stdio 子进程（主协议 auto -> 2026-07-28）", client.run_session(calls))
        return
    if mode_name == "memory":
        from mcp_server.server import mcp

        client = McpToolClient(in_memory_server=mcp, mode="auto")
        print_session_summary("内存通道（主协议 auto -> 2026-07-28）", client.run_session(calls))
        return
    raise ValueError("MCP_CLIENT_DEMO_MODE 只能是 http、stdio、memory 或 compare")


# 对照演示：Streamable HTTP vs stdio，以及主协议 server/discover（2026-07-28）vs 旧协议 initialize（2025-11-25）。
def run_compare_demo(include_rag: bool) -> None:
    calls = build_demo_calls(include_rag)
    # 1. Streamable HTTP 主协议（auto 会通过 server/discover 协商到 2026-07-28）。
    http_modern = McpToolClient(mode="auto")
    print_session_summary("对照 1：Streamable HTTP + 主协议（server/discover -> 2026-07-28）", http_modern.run_session(calls))

    # 2. Streamable HTTP 旧协议（legacy 会执行 initialize 握手协商到 2025-11-25）。
    http_legacy = McpToolClient(mode="legacy")
    print_session_summary(
        "对照 2：Streamable HTTP + 旧协议（initialize -> 2025-11-25）",
        http_legacy.run_session([("get_order", {"order_id": "A1002"})]),
    )

    # 3. stdio 子进程对照（只拉起一次子进程顺序执行，退出时自动释放子进程）。
    stdio_client = McpToolClient(stdio_params=create_stdio_server_params(), mode="auto")
    print_session_summary(
        "对照 3：stdio 子进程 + 主协议（2026-07-28）",
        stdio_client.run_session([
            ("get_order", {"order_id": "A1002"}),
            ("get_payment", {"order_id": "A1002"}),
            ("get_refund", {"order_id": "A1002"}),
        ]),
    )


if __name__ == "__main__":
    if DEMO_MODE == "compare":
        run_compare_demo(INCLUDE_KNOWLEDGE_BASE)
    else:
        run_single_mode(DEMO_MODE, INCLUDE_KNOWLEDGE_BASE)
