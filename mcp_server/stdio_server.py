from pathlib import Path
import sys


# 允许从任意工作目录作为子进程启动，保证 mcp_server 与 src 下的模块均可导入。
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))
if str(BASE_DIR / "src") not in sys.path:
    sys.path.insert(0, str(BASE_DIR / "src"))

from mcp_server.server import mcp, validate_startup_config


# stdio 模式的极简服务端入口：由 MCP Client 作为子进程拉起，通过 stdin/stdout 传输 JSON-RPC。
# 重要限制：stdout 专用于 MCP 协议帧，绝对不要在这里使用 print() 输出普通文本或日志。
if __name__ == "__main__":
    # 进入协议循环前先校验 BUSINESS_DATA_SOURCE 等配置；若报错会写到 stderr 并退出，不污染 stdout。
    validate_startup_config()
    mcp.run(transport="stdio")
