import asyncio
from contextlib import AsyncExitStack
import os
from pathlib import Path
import sys

import anyio
import httpx2
from mcp import MCPError
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, get_default_environment
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CONNECTION_CLOSED, Implementation, REQUEST_TIMEOUT

from agent_learning.core.config import load_settings


# 轻量工具与工具发现的默认客户端等待超时（略高于服务端 5 秒上限）。
DEFAULT_TIMEOUT_SECONDS = 10.0
# 知识库问答包含检索与模型调用，客户端等待超时略高于服务端 60 秒上限。
RAG_TIMEOUT_SECONDS = 65.0
# 仅在建连失败或传输断连时最多重连 1 次；其余错误一律 0 重试。
MAX_RECONNECT_ATTEMPTS = 1
# 第 78 课重点验证的四个业务工具名称。
BUSINESS_TOOL_NAMES = (
    "get_order",
    "get_payment",
    "get_refund",
    "ask_knowledge_base",
)

# 客户端仅信任白名单内的工具错误码与固定中文说明，不透传服务端任意原文。
ALLOWED_TOOL_ERROR_CODES = {
    "INVALID_ARGUMENT": "工具参数无效，请检查必填项、字符串类型、长度和额外字段。",
    "ORDER_UNAVAILABLE": "订单不存在或不可读取。",
    "BUSINESS_ERROR": "业务查询失败，请检查输入或数据源。",
    "RAG_ERROR": "知识库查询失败，请检查数据库或模型配置。",
    "FORBIDDEN": "无权执行此查询，请联系管理员。",
    "TOOL_TIMEOUT": "工具调用超时，本次未自动重试。",
    "RESULT_TOO_LARGE": "工具结果超过大小限制，请缩小查询范围。",
    "TOOL_ERROR": "工具执行失败，请检查服务配置。",
}

# 客户端自身与协议层的固定安全错误说明。
CLIENT_ERROR_MESSAGES = {
    "HTTP_AUTH_FAILED": "MCP 服务拒绝访问（HTTP 401/403），本次未重试。",
    "HTTP_FAILED": "MCP HTTP 服务返回异常状态，本次未重试。",
    "CLIENT_TIMEOUT": "等待 MCP 响应超时，本次未自动重试。",
    "CONNECTION_FAILED": "无法连接 MCP 服务或连接已中断，已停止重连。",
    "PROTOCOL_ERROR": "MCP 协议请求失败，请检查协议版本、方法名或参数结构。",
    "CLIENT_ERROR": "MCP 客户端调用失败，请检查服务状态或输入参数。",
}

# 常见 JSON-RPC 协议错误码的固定中文说明。
PROTOCOL_CODE_MESSAGES = {
    -32600: "MCP 请求结构无效。",
    -32601: "MCP 协议方法不存在。",
    -32602: "MCP 工具不存在或请求参数结构无效。",
    -32020: "MCP HTTP 请求头与请求正文不匹配。",
    -32022: "客户端与服务端不支持相同的 MCP 协议版本。",
}

# 属于传输建连失败或中途断连的异常类型（明确排除超时与协议错误）。
CONNECTION_ERROR_TYPES = (
    httpx2.ConnectError,
    httpx2.NetworkError,
    httpx2.RemoteProtocolError,
    httpx2.CloseError,
    ConnectionError,
    BrokenPipeError,
    ProcessLookupError,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
    anyio.EndOfStream,
)


# 安全关闭异步资源栈，防止损坏连接的清理异常打断重连或退出。
async def _safe_close(exit_stack: AsyncExitStack | None) -> None:
    if exit_stack is None:
        return
    try:
        await exit_stack.aclose()
    except Exception:
        pass


# 展开 Python 3.11 / anyio TaskGroup 包装的异常组，拿到最内层真实异常。
def _unwrap_exceptions(error: BaseException) -> list[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        leaves = []
        for sub_error in error.exceptions:
            leaves.extend(_unwrap_exceptions(sub_error))
        return leaves
    return [error]


# 判断是否属于客户端等待超时（超时不允许自动重试，防止重复执行或放大延迟）。
def _is_timeout_error(leaves: list[BaseException]) -> bool:
    for leaf in leaves:
        if isinstance(leaf, (TimeoutError, httpx2.TimeoutException)):
            return True
        if isinstance(leaf, MCPError) and leaf.code == REQUEST_TIMEOUT:
            return True
    return False


# 判断是否属于可做有限重连的连接建连失败或传输中断。
def _is_connection_error(leaves: list[BaseException]) -> bool:
    for leaf in leaves:
        if isinstance(leaf, (TimeoutError, httpx2.TimeoutException)):
            continue
        if isinstance(leaf, MCPError):
            # SDK 用 -32000 明确表示底层连接已关闭，属于连接中断。
            if leaf.code == CONNECTION_CLOSED:
                return True
            continue
        if isinstance(leaf, CONNECTION_ERROR_TYPES):
            return True
    return False


# 按安全边界将客户端异常归类，明确区分 HTTP、超时、连接中断与 JSON-RPC 协议错误。
def _classify_exception(error: BaseException, last_http_status: int | None) -> dict:
    leaves = _unwrap_exceptions(error)
    # 接入层 401/403 认证鉴权拒绝绝不重试。
    if last_http_status in (401, 403):
        return {
            "layer": "http",
            "error_code": "HTTP_AUTH_FAILED",
            "error": CLIENT_ERROR_MESSAGES["HTTP_AUTH_FAILED"],
            "can_reconnect": False,
        }
    if _is_timeout_error(leaves):
        return {
            "layer": "timeout",
            "error_code": "CLIENT_TIMEOUT",
            "error": CLIENT_ERROR_MESSAGES["CLIENT_TIMEOUT"],
            "can_reconnect": False,
        }
    if _is_connection_error(leaves):
        return {
            "layer": "connection",
            "error_code": "CONNECTION_FAILED",
            "error": CLIENT_ERROR_MESSAGES["CONNECTION_FAILED"],
            "can_reconnect": True,
        }
    # 检查 SDK 抛出的 JSON-RPC 协议错误；同时识别 SDK 转换的非 2xx HTTP 错误。
    for leaf in leaves:
        if isinstance(leaf, MCPError):
            is_http_fallback = (
                leaf.code == -32603
                and last_http_status is not None
                and (last_http_status < 200 or last_http_status >= 300)
                and getattr(leaf.error, "message", "") == "Server returned an error response"
            )
            if is_http_fallback:
                return {
                    "layer": "http",
                    "error_code": "HTTP_FAILED",
                    "error": CLIENT_ERROR_MESSAGES["HTTP_FAILED"],
                    "can_reconnect": False,
                }
            message = PROTOCOL_CODE_MESSAGES.get(leaf.code, CLIENT_ERROR_MESSAGES["PROTOCOL_ERROR"])
            return {
                "layer": "protocol",
                "error_code": str(leaf.code),
                "error": message,
                "can_reconnect": False,
            }
    return {
        "layer": "client",
        "error_code": "CLIENT_ERROR",
        "error": CLIENT_ERROR_MESSAGES["CLIENT_ERROR"],
        "can_reconnect": False,
    }


# 将 SDK 返回的 CallToolResult 整理成统一字典，并严格区分工具 isError 失败与正常结果。
def _parse_call_result(
    tool_name: str,
    call_result,
    transport: str,
    protocol_version: str | None,
    attempts: int,
) -> dict:
    text_parts = []
    for block in call_result.content or []:
        block_text = getattr(block, "text", None)
        if isinstance(block_text, str):
            text_parts.append(block_text)
    merged_text = "\n".join(text_parts)
    structured = call_result.structured_content
    structured_copy = dict(structured) if isinstance(structured, dict) else None

    # 工具层失败（isError=True）属于业务/参数/权限错误，一律不重试，且仅接收白名单错误码。
    if call_result.is_error:
        raw_code = structured_copy.get("error_code") if isinstance(structured_copy, dict) else None
        safe_code = raw_code if isinstance(raw_code, str) and raw_code in ALLOWED_TOOL_ERROR_CODES else "TOOL_ERROR"
        return {
            "success": False,
            "tool_name": tool_name,
            "transport": transport,
            "protocol_version": protocol_version,
            "is_error": True,
            "layer": "tool",
            "error_code": safe_code,
            "error": ALLOWED_TOOL_ERROR_CODES[safe_code],
            "text": merged_text,
            "structured_content": structured_copy,
            "attempts": attempts,
        }

    return {
        "success": True,
        "tool_name": tool_name,
        "transport": transport,
        "protocol_version": protocol_version,
        "is_error": False,
        "layer": "success",
        "error_code": None,
        "error": None,
        "text": merged_text,
        "structured_content": structured_copy,
        "attempts": attempts,
    }


# stdio 子进程默认仅追加透传这些非密钥运行开关，绝不透传密钥或数据库连接串。
STDIO_SAFE_ENV_KEYS = (
    "BUSINESS_DATA_SOURCE",
    "BUSINESS_DATA_FILE",
    "LOCAL_FILES_ONLY",
    "PYTHONDONTWRITEBYTECODE",
)


# 构造 stdio 对照所需的子进程启动参数，默认指向项目内的 mcp_server/stdio_server.py。
def create_stdio_server_params(
    python_executable: str | None = None,
    script_path: str | Path | None = None,
    env: dict[str, str] | None = None,
) -> StdioServerParameters:
    project_root = Path(__file__).resolve().parents[2]
    target_script = Path(script_path) if script_path is not None else project_root / "mcp_server" / "stdio_server.py"
    if env is None:
        child_env = get_default_environment()
        for key in STDIO_SAFE_ENV_KEYS:
            if key in os.environ:
                child_env[key] = os.environ[key]
    else:
        child_env = env
    return StdioServerParameters(
        command=python_executable or sys.executable,
        args=["-B", str(target_script)],
        env=child_env,
        cwd=project_root,
    )


# 薄封装 MCP Client：统一通过 mcp==2.3.0 SDK 管理连接、发现、调用、超时、有限重连与释放。
class McpToolClient:
    def __init__(
        self,
        server_url: str | None = None,
        mode: str = "auto",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        rag_timeout_seconds: float = RAG_TIMEOUT_SECONDS,
        max_reconnects: int = MAX_RECONNECT_ATTEMPTS,
        in_memory_server=None,
        stdio_params: StdioServerParameters | None = None,
        http_transport=None,
    ):
        if in_memory_server is not None and stdio_params is not None:
            raise ValueError("in_memory_server 与 stdio_params 不能同时传入")
        if timeout_seconds <= 0 or rag_timeout_seconds <= 0:
            raise ValueError("超时秒数必须大于 0")
        if max_reconnects < 0:
            raise ValueError("max_reconnects 不能小于 0")
        if not isinstance(mode, str) or not mode.strip():
            raise ValueError("mode 必须是非空字符串，例如 auto 或 legacy")

        self.mode = mode.strip()
        self.timeout_seconds = float(timeout_seconds)
        self.rag_timeout_seconds = float(rag_timeout_seconds)
        self.max_reconnects = int(max_reconnects)
        self.in_memory_server = in_memory_server
        self.stdio_params = stdio_params
        self.http_transport = http_transport
        self.client_info = Implementation(name="agent-learning-mcp-client", version="1.0.0")

        # 确定本次传输方式；默认走 Streamable HTTP，内存与 stdio 仅作为可选对照或核查模式。
        if self.in_memory_server is not None:
            self.transport_name = "memory"
            self.server_url = None
        elif self.stdio_params is not None:
            self.transport_name = "stdio"
            self.server_url = None
        else:
            self.transport_name = "streamable_http"
            url = server_url if server_url is not None else load_settings().mcp_server_url
            url = str(url).strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("server_url 必须以 http:// 或 https:// 开头")
            self.server_url = url

    # 按工具类型选择等待超时，避免知识库问答被短超时误中断。
    def _timeout_for_tool(self, tool_name: str, override: float | None = None) -> float:
        if override is not None:
            if override <= 0:
                raise ValueError("timeout_seconds 必须大于 0")
            return float(override)
        if tool_name == "ask_knowledge_base":
            return self.rag_timeout_seconds
        return self.timeout_seconds

    # 通过 SDK 建立连接并交给 AsyncExitStack 管理释放；HTTP 模式顺便记录状态码用于安全错误分类。
    async def _open_sdk_client(
        self,
        exit_stack: AsyncExitStack,
        timeout_seconds: float,
        status_box: dict,
    ) -> Client:
        if self.in_memory_server is not None:
            target = self.in_memory_server
        elif self.stdio_params is not None:
            target = self.stdio_params
        else:
            # 仅记录最近一次 HTTP 状态码，用于区分 401/403 认证拒绝与普通协议错误。
            async def record_response_status(response):
                status_box["status_code"] = response.status_code

            http_timeout = httpx2.Timeout(timeout_seconds, connect=min(timeout_seconds, 3.0))
            http_kwargs = {
                "timeout": http_timeout,
                "event_hooks": {"response": [record_response_status]},
            }
            if self.http_transport is not None:
                http_kwargs["transport"] = self.http_transport
            http_client = await exit_stack.enter_async_context(httpx2.AsyncClient(**http_kwargs))
            target = streamable_http_client(self.server_url, http_client=http_client)

        return await exit_stack.enter_async_context(
            Client(
                target,
                mode=self.mode,
                read_timeout_seconds=timeout_seconds,
                client_info=self.client_info,
            )
        )

    # 发现服务端全部可用工具，同时返回协商出的协议版本与服务端信息。
    def list_tools(self, timeout_seconds: float | None = None) -> dict:
        wait_seconds = self.timeout_seconds if timeout_seconds is None else float(timeout_seconds)
        if wait_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        return asyncio.run(self._list_tools_async(wait_seconds))

    async def _list_tools_async(self, timeout_seconds: float) -> dict:
        max_attempts = 1 + self.max_reconnects
        for attempt in range(1, max_attempts + 1):
            status_box = {"status_code": None}
            try:
                async with AsyncExitStack() as exit_stack:
                    sdk_client = await self._open_sdk_client(exit_stack, timeout_seconds, status_box)
                    result = await sdk_client.list_tools()
                    tools = []
                    for tool in result.tools:
                        tools.append({
                            "name": tool.name,
                            "description": tool.description or "",
                            "input_schema": dict(tool.input_schema),
                        })
                    server_name = sdk_client.server_info.name if sdk_client.server_info else None
                    return {
                        "success": True,
                        "transport": self.transport_name,
                        "mode": self.mode,
                        "protocol_version": sdk_client.protocol_version,
                        "server_name": server_name,
                        "tools": tools,
                        "attempts": attempt,
                        "layer": "success",
                        "error_code": None,
                        "error": None,
                    }
            except BaseException as error:
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                info = _classify_exception(error, status_box["status_code"])
                # 仅在建连失败或连接断开时允许做有限重连，其余错误立刻停止。
                if info["can_reconnect"] and attempt < max_attempts:
                    continue
                return {
                    "success": False,
                    "transport": self.transport_name,
                    "mode": self.mode,
                    "protocol_version": None,
                    "server_name": None,
                    "tools": [],
                    "attempts": attempt,
                    "layer": info["layer"],
                    "error_code": info["error_code"],
                    "error": info["error"],
                }

    # 调用单个 MCP 工具，解析协议错误与 isError，并执行有限的连接恢复策略。
    def call_tool(
        self,
        name: str,
        arguments: dict | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name 必须是非空字符串")
        if arguments is not None and not isinstance(arguments, dict):
            raise ValueError("arguments 必须是字典或 None")
        wait_seconds = self._timeout_for_tool(name, timeout_seconds)
        return asyncio.run(self._call_tool_async(name, arguments or {}, wait_seconds))

    async def _call_tool_async(self, name: str, arguments: dict, timeout_seconds: float) -> dict:
        max_attempts = 1 + self.max_reconnects
        for attempt in range(1, max_attempts + 1):
            status_box = {"status_code": None}
            try:
                async with AsyncExitStack() as exit_stack:
                    sdk_client = await self._open_sdk_client(exit_stack, timeout_seconds, status_box)
                    call_result = await sdk_client.call_tool(
                        name,
                        arguments,
                        read_timeout_seconds=timeout_seconds,
                    )
                    return _parse_call_result(
                        tool_name=name,
                        call_result=call_result,
                        transport=self.transport_name,
                        protocol_version=sdk_client.protocol_version,
                        attempts=attempt,
                    )
            except BaseException as error:
                if isinstance(error, (KeyboardInterrupt, SystemExit)):
                    raise
                info = _classify_exception(error, status_box["status_code"])
                if info["can_reconnect"] and attempt < max_attempts:
                    continue
                return {
                    "success": False,
                    "tool_name": name,
                    "transport": self.transport_name,
                    "protocol_version": None,
                    "is_error": False,
                    "layer": info["layer"],
                    "error_code": info["error_code"],
                    "error": info["error"],
                    "text": "",
                    "structured_content": None,
                    "attempts": attempt,
                }

    # 在单次连接内完成“连接 -> 发现工具 -> 顺序调用多个工具 -> 释放”，适合 stdio 与演示对照。
    def run_session(self, calls: list[tuple[str, dict]], timeout_seconds: float | None = None) -> dict:
        return asyncio.run(self._run_session_async(calls, timeout_seconds))

    async def _run_session_async(self, calls: list[tuple[str, dict]], timeout_seconds: float | None) -> dict:
        base_timeout = self.timeout_seconds if timeout_seconds is None else float(timeout_seconds)
        if base_timeout <= 0:
            raise ValueError("timeout_seconds 必须大于 0")
        # 整场会话的超时预算覆盖可能包含的知识库问答，避免 HTTP 客户端过早断开。
        session_timeout = base_timeout
        for tool_name, _ in calls:
            session_timeout = max(session_timeout, self._timeout_for_tool(tool_name, timeout_seconds))

        reconnects_used = 0
        exit_stack = None
        sdk_client = None
        status_box = {"status_code": None}
        protocol_version = None
        server_name = None
        tool_names = []
        results = []

        try:
            # 1. 建立连接并完成一次工具发现；若建连失败则最多重连 max_reconnects 次。
            while True:
                status_box = {"status_code": None}
                exit_stack = AsyncExitStack()
                try:
                    sdk_client = await self._open_sdk_client(exit_stack, session_timeout, status_box)
                    listed = await sdk_client.list_tools()
                    protocol_version = sdk_client.protocol_version
                    server_name = sdk_client.server_info.name if sdk_client.server_info else None
                    tool_names = [tool.name for tool in listed.tools]
                    break
                except BaseException as error:
                    await _safe_close(exit_stack)
                    exit_stack = None
                    sdk_client = None
                    if isinstance(error, (KeyboardInterrupt, SystemExit)):
                        raise
                    info = _classify_exception(error, status_box["status_code"])
                    if info["can_reconnect"] and reconnects_used < self.max_reconnects:
                        reconnects_used += 1
                        continue
                    return {
                        "success": False,
                        "transport": self.transport_name,
                        "mode": self.mode,
                        "protocol_version": None,
                        "server_name": None,
                        "tool_names": [],
                        "results": [],
                        "reconnects_used": reconnects_used,
                        "layer": info["layer"],
                        "error_code": info["error_code"],
                        "error": info["error"],
                    }

            # 2. 复用同一个连接顺序调用每个工具；仅在传输断连时重建连接并最多恢复一次。
            for tool_name, arguments in calls:
                step_timeout = self._timeout_for_tool(tool_name, timeout_seconds)
                step_attempts = 0
                while True:
                    step_attempts += 1
                    status_box["status_code"] = None
                    try:
                        call_result = await sdk_client.call_tool(
                            tool_name,
                            arguments or {},
                            read_timeout_seconds=step_timeout,
                        )
                        results.append(
                            _parse_call_result(
                                tool_name=tool_name,
                                call_result=call_result,
                                transport=self.transport_name,
                                protocol_version=sdk_client.protocol_version,
                                attempts=step_attempts,
                            )
                        )
                        break
                    except BaseException as error:
                        if isinstance(error, (KeyboardInterrupt, SystemExit)):
                            raise
                        actual_error = error
                        # SDK 后台传输任务报错时会先用 CancelledError 取消当前调用，关闭旧连接才能拿到根因异常。
                        if isinstance(error, asyncio.CancelledError):
                            try:
                                await exit_stack.aclose()
                            except BaseException as close_error:
                                actual_error = close_error
                            finally:
                                exit_stack = None
                                sdk_client = None
                        info = _classify_exception(actual_error, status_box["status_code"])
                        if info["can_reconnect"] and reconnects_used < self.max_reconnects:
                            reconnects_used += 1
                            await _safe_close(exit_stack)
                            status_box = {"status_code": None}
                            exit_stack = AsyncExitStack()
                            try:
                                sdk_client = await self._open_sdk_client(exit_stack, session_timeout, status_box)
                                protocol_version = sdk_client.protocol_version
                                continue
                            except BaseException as reconnect_error:
                                await _safe_close(exit_stack)
                                exit_stack = None
                                sdk_client = None
                                if isinstance(reconnect_error, (KeyboardInterrupt, SystemExit)):
                                    raise
                                reconnect_info = _classify_exception(reconnect_error, status_box["status_code"])
                                results.append({
                                    "success": False,
                                    "tool_name": tool_name,
                                    "transport": self.transport_name,
                                    "protocol_version": None,
                                    "is_error": False,
                                    "layer": reconnect_info["layer"],
                                    "error_code": reconnect_info["error_code"],
                                    "error": reconnect_info["error"],
                                    "text": "",
                                    "structured_content": None,
                                    "attempts": step_attempts + 1,
                                })
                                return {
                                    "success": False,
                                    "transport": self.transport_name,
                                    "mode": self.mode,
                                    "protocol_version": protocol_version,
                                    "server_name": server_name,
                                    "tool_names": tool_names,
                                    "results": results,
                                    "reconnects_used": reconnects_used,
                                    "layer": reconnect_info["layer"],
                                    "error_code": reconnect_info["error_code"],
                                    "error": reconnect_info["error"],
                                }
                        results.append({
                            "success": False,
                            "tool_name": tool_name,
                            "transport": self.transport_name,
                            "protocol_version": protocol_version,
                            "is_error": False,
                            "layer": info["layer"],
                            "error_code": info["error_code"],
                            "error": info["error"],
                            "text": "",
                            "structured_content": None,
                            "attempts": step_attempts,
                        })
                        # 若旧连接已因不可恢复的传输/HTTP 异常关闭，结束本次会话避免后续步骤空转。
                        if sdk_client is None:
                            return {
                                "success": False,
                                "transport": self.transport_name,
                                "mode": self.mode,
                                "protocol_version": protocol_version,
                                "server_name": server_name,
                                "tool_names": tool_names,
                                "results": results,
                                "reconnects_used": reconnects_used,
                                "layer": info["layer"],
                                "error_code": info["error_code"],
                                "error": info["error"],
                            }
                        break

            return {
                "success": True,
                "transport": self.transport_name,
                "mode": self.mode,
                "protocol_version": protocol_version,
                "server_name": server_name,
                "tool_names": tool_names,
                "results": results,
                "reconnects_used": reconnects_used,
                "layer": "success",
                "error_code": None,
                "error": None,
            }
        finally:
            # 无论正常完成还是中途报错，退出时必定释放 HTTP 客户端或关闭 stdio 子进程。
            await _safe_close(exit_stack)
