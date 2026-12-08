# 导入异步上下文管理器，用于在 MCP 启动阶段校验业务数据源配置。
from contextlib import asynccontextmanager
# 将业务结果字典转换成模型可以读取的 JSON 文字。
import json
# 使用简单正则提取答案中的 [编号] 引用标记，保证答案与引用对应。
import re
# 使用 SDK 支持的异步超时控制。
import anyio
# 协议错误使用 SDK 的异常类型。
from mcp import MCPError
# 导入固定版本 SDK 提供的 Server 类。
from mcp.server import MCPServer
# 使用 SDK 的结果对象，明确设置文字、结构化数据和失败标记。
from mcp.types import CallToolResult, INVALID_PARAMS
# SDK 在请求结构不合法时使用这个校验异常。
from pydantic import ValidationError
# 复用本课的普通校验、错误转换与只读等待函数。
from mcp_server import controls
# 复用现有配置加载函数，按需读取知识库与模型配置。
from agent_learning.core.config import load_settings
# 使用现有检索过滤对象，在服务端固定租户、密级与资料类型。
from agent_learning.core.models import SearchFilter
# 同名业务函数取别名，避免与下方 MCP 工具重名；实际按 BUSINESS_DATA_SOURCE 复用双数据源函数。
from agent_learning.business.tools import (
    ORDER_NOT_FOUND_ERROR,
    PERMISSION_DENIED_ERROR,
    QUERY_TIMEOUT_ERROR,
    create_business_store,
    get_order as query_order,
    get_payment as query_payment,
    get_refund as query_refund,
)


# 可信租户由 Server 提供，客户端和模型不能通过工具参数更换。
TENANT_ID = "acme"
# 可信读取密级由 Server 固定提供，与 FastAPI / Agent 保持一致。
SECURITY_LEVEL = 1
# 知识库工具只查规则制度资料，避免历史订单快照覆盖实时业务事实。
RAG_DOC_TYPE = "policy"
# 支付和退款每次最多返回 10 条，由 Server 固定提供。
MAX_RECORDS = 10
# 知识库答案字符上限，防止超长中文回复撑爆 MCP 16 KiB 结果上限。
MAX_ANSWER_CHARS = 500
# 知识库引用条数上限，由 Server 固定提供。
MAX_CITATIONS = 3
# 每条引用的原文摘录字符上限，保留核心出处同时控制体积。
MAX_EXCERPT_CHARS = 120
# 与知识库一致的统一拒答文案，资料不足或无可用引用时不伪造答案。
RAG_UNKNOWN = "不知道，现有资料不足以回答这个问题。"
# 缓存已创建的 RAGPipeline，首次调用知识库工具时才按需初始化。
_rag_pipeline = None


# 方法功能：在 MCP 服务启动阶段校验 BUSINESS_DATA_SOURCE 等配置，此处不连接数据库。
def validate_startup_config():
    # 非法 BUSINESS_DATA_SOURCE 在启动时立即抛 ValueError，与 FastAPI 行为保持一致。
    return create_business_store()


# 方法功能：MCP 应用启动生命周期，仅做配置校验，不执行建表或数据库连接。
@asynccontextmanager
async def mcp_lifespan(server: MCPServer):
    # 启动进入时立即检查业务数据源配置，防止错误配置潜伏到首次查询。
    validate_startup_config()
    # 配置有效后允许服务开始接收 MCP 请求。
    yield {}


# 创建 Server；这里只注册工具与启动生命周期，导入本文件时还不监听端口。
mcp: MCPServer = MCPServer("第72课 MCP Server", version="1.0.0", log_level="CRITICAL", lifespan=mcp_lifespan)


# tools/call 参数示例：{"name": "hello", "arguments": {}}
# 把下面的函数注册成无需参数的工具，说明会出现在 tools/list 中。
@mcp.tool(description="检查 MCP 工具能否正常调用，无需参数。")
# 声明普通 Python 函数，str 表示返回文字。
def hello() -> str:
    # SDK 会把返回文字转换成 MCP 工具结果。
    return "你好，MCP！"


# tools/call 参数示例：{"name": "greet", "arguments": {"name": "小明"}}
# 把下面的函数注册成带参数的工具。
@mcp.tool(description="向指定的人打招呼；name 是对方的名字。")
# SDK 根据 name: str 生成必填字符串参数，不需要手写 inputSchema。
def greet(name: str) -> str:
    # 通过参数生成结果，方便观察 tools/call 如何执行函数。
    return f"你好，{name}！"


# 将业务函数返回的失败结果映射为固定 MCP 错误码，不回显内部错误原文。
def map_business_error_code(result: dict, default_code: str) -> str:
    # 边界已经给出明确错误码（如 PermissionError 转成的 FORBIDDEN）时直接保留。
    if result.get("error_code"):
        # 使用已分类的固定错误代码。
        return result["error_code"]
    # 读取业务层生成的固定提示文案，用于区分权限拒绝、超时与业务缺失。
    error_message = result.get("error")
    # 数据库只读账号权限不足时返回 FORBIDDEN，不自动重试。
    if error_message == PERMISSION_DENIED_ERROR:
        # 与直接抛出 PermissionError 的权限拒绝保持同一错误码。
        return "FORBIDDEN"
    # 数据库端查询超时时返回 TOOL_TIMEOUT，不自动重试。
    if error_message == QUERY_TIMEOUT_ERROR:
        # 与 MCP 等待超时使用同一错误分类。
        return "TOOL_TIMEOUT"
    # 订单工具仅在订单不存在或跨租户不可读时返回 ORDER_UNAVAILABLE。
    if default_code == "ORDER_UNAVAILABLE":
        # 数据库连接失败或配置缺失归入 BUSINESS_ERROR，避免误报成订单不存在。
        if error_message == ORDER_NOT_FOUND_ERROR:
            # 保持不存在与跨租户不可读的统一对外提示。
            return "ORDER_UNAVAILABLE"
        # 其他数据源错误走通用业务查询失败。
        return "BUSINESS_ERROR"
    # 支付与退款查询失败统一使用默认业务错误码。
    return default_code


# tools/call 参数示例：{"name": "get_order", "arguments": {"order_id": "A1002"}}
# 工具描述说明用途、参数含义和边界，便于模型正确选择。
@mcp.tool(description="按订单号只读查询当前租户的订单状态、金额和更新时间。order_id 是订单编号，例如 A1002。数据来源由服务端 BUSINESS_DATA_SOURCE（json 或只读 postgres）配置决定，结果中的 source 会标明来源。不用于查询支付、退款记录或取消订单；租户由 Server 固定提供。")
# 只有 order_id 是对外参数，租户、文件路径和数据库连接都不出现在 inputSchema 中。
async def get_order(order_id: str) -> CallToolResult:
    # 复用 business/tools.py 的同一个函数，按配置支持 JSON 与只读 PostgreSQL。
    result = await controls.read_query(query_order, order_id, TENANT_ID)
    # 区分订单不可读、权限拒绝、超时与数据源异常，均不回显内部原文。
    if not result["success"]:
        # 转换为固定错误表中的错误代码和文字。
        return controls.error_result(map_business_error_code(result, "ORDER_UNAVAILABLE"))
    # 业务成功结果保留原字段。
    return controls.make_result(result)


# 支付与退款共用列表截断和 MCP 结果转换，避免重复编写。
def records_to_mcp(result: dict) -> CallToolResult:
    # 查询失败不伪造空列表，也不回显原始错误文字。
    if not result["success"]:
        # 明确权限拒绝保留 FORBIDDEN，超时保留 TOOL_TIMEOUT，其余业务失败使用固定说明。
        return controls.error_result(map_business_error_code(result, "BUSINESS_ERROR"))
    # 复制外层字典，不改写业务函数返回的原结果。
    current = dict(result)
    # 业务函数已经按可信租户过滤，这里只读取当前租户的记录。
    records = current["data"]
    # 保留原顺序和记录字段，空列表切片后仍是空列表。
    current["data"] = records[:MAX_RECORDS]
    # 数量超过上限才算截断，恰好等于上限仍是完整结果。
    current["truncated"] = len(records) > MAX_RECORDS
    # 截断时给模型和调用方明确的文字提示。
    if current["truncated"]:
        # 提醒这些记录只是部分结果，不能当成完整列表或完整金额汇总。
        current["notice"] = f"仅返回前 {MAX_RECORDS} 条，结果已截断；不能据此判断全部记录或汇总金额。"
    # 文字与结构化数据使用同一份结果，空列表仍然表示成功。
    return controls.make_result(current)


# tools/call 参数示例：{"name": "get_payment", "arguments": {"order_id": "A1002"}}
# 说明查询用途、参数和列表语义，避免被理解为执行支付。
@mcp.tool(description=f"按订单号只读查询当前租户的支付记录。order_id 是订单编号，例如 A1002。返回列表，空列表表示查询成功但无可读支付记录。最多返回 {MAX_RECORDS} 条，超出会标明截断。数据来源由服务端配置决定（json 或只读 postgres），结果中的 source 会标明来源；不执行支付或退款，租户由 Server 提供。")
# 对外仍然只接收订单号，不开放租户、条数或数据源参数。
async def get_payment(order_id: str) -> CallToolResult:
    # 原函数按配置查询当前租户的全部匹配支付记录。
    result = await controls.read_query(query_payment, order_id, TENANT_ID)
    # 统一限制返回条数，并转换成 MCP 结果。
    return records_to_mcp(result)


# tools/call 参数示例：{"name": "get_refund", "arguments": {"order_id": "A1002"}}
# 说明只查询退款记录，不会发起退款。
@mcp.tool(description=f"按订单号只读查询当前租户的退款记录。order_id 是订单编号，例如 A1002。返回列表，空列表表示查询成功但无可读退款记录。最多返回 {MAX_RECORDS} 条，超出会标明截断。数据来源由服务端配置决定（json 或只读 postgres），结果中的 source 会标明来源；不发起退款或取消订单，租户由 Server 提供。")
# 与支付工具使用相同的参数约定。
async def get_refund(order_id: str) -> CallToolResult:
    # 原函数按配置查询当前租户的全部匹配退款记录。
    result = await controls.read_query(query_refund, order_id, TENANT_ID)
    # 复用同一个列表转换函数。
    return records_to_mcp(result)


# 方法功能：按需创建并复用现有 RAGPipeline，启动服务时不连库也不加载模型。
def get_rag_pipeline():
    # 声明修改模块级缓存变量。
    global _rag_pipeline
    # 只在首次调用知识库工具时构造一次流程对象。
    if _rag_pipeline is None:
        # 延迟导入装配函数，避免启动 MCP 服务或仅查订单时提前加载重型依赖。
        from agent_learning.bootstrap import build_pipeline
        # 读取现有配置，不输出任何数据库地址或密钥。
        settings = load_settings()
        # 强制仅使用本机已有模型文件，不自动联网下载。
        settings.local_files_only = True
        _rag_pipeline = build_pipeline(settings)
    # 返回已准备好的问答流程对象。
    return _rag_pipeline


# 方法功能：使用 Server 端固定的租户与权限，复用现有 RAGPipeline.ask() 执行知识库问答。
def query_knowledge_base(question: str) -> dict:
    # 租户、读取级别和资料类型全部由 Server 固定提供，不接受客户端覆盖。
    filters = SearchFilter(
        tenant_id=TENANT_ID,
        max_security_level=SECURITY_LEVEL,
        doc_type=RAG_DOC_TYPE,
    )
    # 调用现有 RAGPipeline.ask()，其内部包含检索、精排、LLM 回答和引用校验。
    try:
        # 第 3 层直接进入已有的 RAGPipeline.ask()，保持调用链简单清晰。
        data = get_rag_pipeline().ask(question.strip(), filters)
        # 返回与业务查询一致的三字段字典，资料不足也算本次查询正常完成。
        return {"success": True, "data": data, "error": None}
    # 显式权限拒绝或数据库权限不足（42501）保留为 FORBIDDEN，不自动重试。
    except PermissionError:
        # 交由外层统一转为固定权限提示。
        raise
    # 其余数据库、模型或配置异常统一隐藏内部详情。
    except Exception as error:
        # PostgreSQL 权限拒绝错误码 42501 同样归类为权限不足。
        if getattr(error, "pgcode", None) == "42501":
            # 转为标准 PermissionError，让边界映射成 FORBIDDEN。
            raise PermissionError("无权读取知识库。") from None
        # 返回固定错误代码，不把 SQL、连接串或模型异常原文传给客户端。
        return {"success": False, "data": None, "error": None, "error_code": "RAG_ERROR"}


# 方法功能：裁剪单条引用摘录，保留来源定位字段同时避免撑爆结果体积上限。
def trim_citation(item: dict) -> dict:
    # 读取引用摘录文本，不存在时按空字符串处理。
    excerpt = item.get("excerpt", "")
    # 仅保留字符串类型摘录，防止异常类型混入结果。
    if not isinstance(excerpt, str):
        # 非字符串摘录置空，避免序列化异常。
        excerpt = ""
    # 去掉首尾多余空白。
    clean_excerpt = excerpt.strip()
    # 单条摘录超长时只保留开头核心片段并标明省略。
    if len(clean_excerpt) > MAX_EXCERPT_CHARS:
        # 末尾追加省略号，明确这只是部分摘录。
        clean_excerpt = clean_excerpt[:MAX_EXCERPT_CHARS] + "……"
    # 只输出客户端和模型需要的清晰来源字段。
    trimmed = {
        "number": item["number"],
        "title": item["title"],
        "source": item["source"],
        "excerpt": clean_excerpt,
    }
    # 原引用带有位置字典时保留页码、章节、起止位置等溯源信息。
    if isinstance(item.get("location"), dict):
        # 复制一份位置字典，不改写原对象。
        trimmed["location"] = dict(item["location"])
    # 返回整理后的单条引用。
    return trimmed


# 方法功能：将 RAG 问答结果裁剪并转换成 MCP 结果，保留答案与引用的对应关系且不伪造来源。
def knowledge_to_mcp(result: dict) -> CallToolResult:
    # 数据库故障、模型异常或权限拒绝直接返回固定错误，不伪造拒答或答案。
    if not result.get("success"):
        # 保留 FORBIDDEN 等明确错误码，其余知识库异常统一映射为 RAG_ERROR。
        return controls.error_result(result.get("error_code", "RAG_ERROR"))
    # 取出 RAGPipeline.ask() 返回的业务字典。
    payload = result.get("data")
    # 内部返回结构异常时归入知识库系统错误。
    if not isinstance(payload, dict):
        # 避免把残缺对象当成正常知识库结果。
        return controls.error_result("RAG_ERROR")
    # 读取原始状态、答案和引用列表。
    status = payload.get("status")
    # 读取原始回答文字。
    raw_answer = payload.get("answer")
    # 读取原始引用列表。
    raw_citations = payload.get("citations")
    # 资料不足属于正常业务完成，不是工具执行失败（isError=false）。
    if status == "insufficient_evidence":
        # 保留明确拒答文案，不返回任何伪造引用。
        safe_answer = raw_answer.strip() if isinstance(raw_answer, str) and raw_answer.strip() else RAG_UNKNOWN
        # 组装标准的知识库拒答结果。
        return controls.make_result({
            "success": True,
            "data": {
                "answer": safe_answer,
                "citations": [],
                "status": "insufficient_evidence",
                "source": "knowledge_base",
            },
            "error": None,
            "truncated": False,
        })
    # 先收集结构合法的候选引用，按编号建立字典便于和正文核对。
    valid_citations = {}
    # 只有列表形态的引用才进入检查。
    if isinstance(raw_citations, list):
        # 逐条核对编号、标题和来源，过滤掉残缺引用。
        for item in raw_citations:
            # 每条引用必须是字典。
            if not isinstance(item, dict):
                # 跳过无效项。
                continue
            # 编号必须是正整数（排除布尔值）。
            number = item.get("number")
            # 检查编号、标题和来源都合法。
            if type(number) is not int or number < 1:
                # 跳过非法编号。
                continue
            # 标题和来源必须是非空字符串。
            if not isinstance(item.get("title"), str) or not item["title"].strip():
                # 缺少标题的引用不能作为可靠来源。
                continue
            # 来源路径或标识必须存在。
            if not isinstance(item.get("source"), str) or not item["source"].strip():
                # 缺少来源的引用不能作为可靠来源。
                continue
            # 相同编号保留先出现的一条。
            if number not in valid_citations:
                # 存入编号映射表。
                valid_citations[number] = item
    # 整理原始回答文本。
    clean_answer = raw_answer.strip() if isinstance(raw_answer, str) else ""
    # 提取原始回答中实际出现且存在于候选引用中的有效编号（按出现顺序去重）。
    original_numbers = []
    # 逐个检查正文里的 [编号] 标记。
    for match in re.findall(r"\[(\d+)\]", clean_answer):
        # 转成整数编号。
        number = int(match)
        # 只保留在合法引用表里且尚未记录的编号。
        if number in valid_citations and number not in original_numbers:
            # 保持正文出现的先后顺序。
            original_numbers.append(number)
    # 非 answered、回答为空或没有任何可用引用时，统一兜底拒答，绝不伪造答案或来源。
    if status != "answered" or not clean_answer or not original_numbers:
        # 原状态是 invalid_answer / invalid_citations 时保留，否则标为 no_usable_citations。
        fallback_status = status if status in ("invalid_answer", "invalid_citations") else "no_usable_citations"
        # 无可用引用同样属于受控拒答，不是系统崩溃。
        return controls.make_result({
            "success": True,
            "data": {
                "answer": RAG_UNKNOWN,
                "citations": [],
                "status": fallback_status,
                "source": "knowledge_base",
            },
            "error": None,
            "truncated": False,
        })
    # 记录本次是否发生答案截断或引用条数截断。
    answer_truncated = False
    # 默认引用未超限。
    citations_truncated = False
    # 准备最终展示的正文。
    final_answer = clean_answer
    # 超出答案字符上限时按字符数裁剪，留出 2 个字符给省略号并清理末尾残缺的 [编号 片段。
    if len(final_answer) > MAX_ANSWER_CHARS:
        # 先按上限减省略号长度截取前段文字，保证截断后总长度不超过 MAX_ANSWER_CHARS。
        clipped = final_answer[:MAX_ANSWER_CHARS - 2]
        # 去掉末尾可能被腰斩的 “[” 或 “[12” 残缺标记。
        clipped = re.sub(r"\[\d*$", "", clipped).rstrip()
        # 末尾加上省略号标明正文不完整。
        final_answer = clipped + "……"
        # 标记正文发生截断。
        answer_truncated = True
    # 重新检查裁剪后的正文里实际保留了哪些有效引用编号。
    kept_in_answer = []
    # 按出现顺序收集裁剪后正文里的有效编号。
    for match in re.findall(r"\[(\d+)\]", final_answer):
        # 转成整数便于对照。
        number = int(match)
        # 只保留合法且未重复的编号。
        if number in valid_citations and number not in kept_in_answer:
            # 记录当前正文真正引用到的来源编号。
            kept_in_answer.append(number)
    # 极端情况：正文超过上限且所有 [编号] 原来都在截断位置之后，保留前几条原始有效引用并给提示。
    if not kept_in_answer:
        # 从原始有效编号中保留前 MAX_CITATIONS 条作为主要来源。
        kept_numbers = original_numbers[:MAX_CITATIONS]
        # 若原有效引用超过上限，同时标记引用截断。
        citations_truncated = len(original_numbers) > MAX_CITATIONS
    # 常规情况：优先只保留裁剪后正文里真正提到的引用编号，并限制最多 MAX_CITATIONS 条。
    else:
        # 取前 MAX_CITATIONS 个编号与正文保持对应。
        kept_numbers = kept_in_answer[:MAX_CITATIONS]
        # 如果裁剪后正文里提到的引用数仍超过上限，把超出上限的编号替换成明确省略提示。
        if len(kept_in_answer) > MAX_CITATIONS:
            # 标记引用条数发生截断。
            citations_truncated = True
            # 逐个替换超限编号，避免正文里出现 citations 列表查不到的悬空数字。
            for dropped in kept_in_answer[MAX_CITATIONS:]:
                # 用中文说明替代被省略的编号，保证剩余 [编号] 与 citations 严格一一对应。
                final_answer = final_answer.replace(f"[{dropped}]", "[来源已省略]")
    # 如果正文里还混有不在 valid_citations 里的越界编号，也一并清理避免误导。
    for match in set(re.findall(r"\[(\d+)\]", final_answer)):
        # 转换成整数检查是否属于最终保留列表。
        number = int(match)
        # 不在最终引用列表里的数字标记不能悬空留在正文。
        if number not in kept_numbers:
            # 替换为明确提示，不伪造对应来源。
            final_answer = final_answer.replace(f"[{number}]", "[来源已省略]")
    # 按最终保留的编号顺序生成裁剪后的引用列表。
    final_citations = [trim_citation(valid_citations[number]) for number in kept_numbers]
    # 答案截断或引用条数超限都属于结果截断。
    truncated = answer_truncated or citations_truncated
    # 构造返回给客户端和模型的统一结果字典。
    response_data = {
        "success": True,
        "data": {
            "answer": final_answer,
            "citations": final_citations,
            "status": "answered",
            "source": "knowledge_base",
        },
        "error": None,
        "truncated": truncated,
    }
    # 发生截断时附上清晰提示，提醒不要脑补被省略的规则细节。
    if truncated:
        # 明确说明本次答案或引用已按服务端上限裁剪。
        response_data["notice"] = f"知识库回答或引用已按上限裁剪（答案最多 {MAX_ANSWER_CHARS} 字，引用最多 {MAX_CITATIONS} 条），请勿补全被省略的内容。"
    # 同时输出文字与结构化数据，isError 为 false。
    return controls.make_result(response_data)


# tools/call 参数示例：{"name": "ask_knowledge_base", "arguments": {"question": "差旅住宿标准是多少？"}}
# 明确说明本工具包含检索与 LLM 回答，输出为答案和引用，不是纯文档检索工具。
@mcp.tool(description=f"查询企业知识库制度与规则，返回答案与引用来源。question 是规则类问题，例如：差旅住宿标准是多少？本工具复用 RAGPipeline.ask()，内部包含检索、精排与 LLM 回答，输出是“答案+引用”，不是只返回原始文档切片的检索工具（将来需要仅返回证据时再单独提供 search_docs）。答案最多 {MAX_ANSWER_CHARS} 字、引用最多 {MAX_CITATIONS} 条；资料不足或无可用引用时会明确拒答，不伪造答案或来源。不用于查询订单、支付或退款实时状态；租户与读取权限由 Server 固定提供。")
# 只公开 question 参数，租户、读取级别和文档类型全部由 Server 固定提供。
async def ask_knowledge_base(question: str) -> CallToolResult:
    # 异步线程等待现有同步 RAG 问答，超时与权限错误在边界统一处理。
    result = await controls.read_query(query_knowledge_base, question)
    # 限制答案字符数和引用条数，保持答案与引用对应，并转换为 MCP 结果。
    return knowledge_to_mcp(result)


# SDK 在收到消息后先进入这里；不自行实现 HTTP 或 JSON-RPC 解析。
async def guard_request(ctx, call_next):
    # 请求结构和协议错误使用固定文案，工具错误使用固定业务结果。
    try:
        # 工具发现仍由 SDK 生成，只补充本课的参数约束。
        if ctx.method == "tools/list":
            # 取得 SDK 生成的协议字典。
            result = await call_next(ctx)
            # 每个工具都公开相同的额外字段策略。
            for tool in result["tools"]:
                # 不允许未声明的参数。
                tool["inputSchema"]["additionalProperties"] = False
                # 本课所有参数都是短字符串。
                for rule in tool["inputSchema"].get("properties", {}).values():
                    # 参数的长度约束与实际校验一致。
                    rule.update({"minLength": 1, "maxLength": controls.MAX_ARGUMENT_CHARS})
            # 返回原工具列表，不改变注册方式。
            return result
        # 其他协议方法仍由 SDK 处理。
        if ctx.method != "tools/call":
            # 未知方法的协议异常会由下面统一处理。
            return await call_next(ctx)
        # ctx.params 是 SDK 提供的原始方法参数。
        params = ctx.params
        # 请求结构无效时交回 SDK 校验，避免误判为业务失败。
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            # SDK 负责必需的协议结构校验。
            return await call_next(ctx)
        # 省略或 null arguments 都按没有工具参数处理。
        arguments = params.get("arguments")
        # 缺少参数时使用空字典，随后仍检查必填字段。
        if arguments is None:
            # 不默认补入业务字段。
            arguments = {}
        # arguments 整体必须是对象。
        if not isinstance(arguments, dict):
            # 这是调用请求结构错误，不是对象内字段类型错误。
            raise MCPError(code=INVALID_PARAMS, message="请求结构无效。")
        # 从 SDK 的注册结果查找工具，避免另写工具名配置表。
        schema = None
        # SDK 的普通方法调用不会再次进入消息中间件。
        for tool in await mcp.list_tools():
            # 找到本次调用的参数定义。
            if tool.name == params["name"]:
                # 使用库已经生成的 schema。
                schema = tool.input_schema
                # 找到后不再继续查找。
                break
        # SDK 默认把未知工具当成工具失败，本课明确归为协议错误。
        if schema is None:
            # 不回显客户端提交的工具名称。
            raise MCPError(code=INVALID_PARAMS, message="工具不存在。")
        # 对象内的必填、类型、额外字段属于工具参数校验。
        if not controls.valid_arguments(arguments, schema):
            # 中间件返回的是协议字典，使用 SDK 的公开序列化方法。
            return controls.error_result("INVALID_ARGUMENT").model_dump(mode="json", by_alias=True, exclude_none=True)
        # 知识库问答包含检索和 LLM 调用，使用 60 秒等待上限；其余轻量工具保持 5 秒。
        timeout_seconds = controls.RAG_TOOL_TIMEOUT_SECONDS if params["name"] == "ask_knowledge_base" else controls.TOOL_TIMEOUT_SECONDS
        # 限制等待时间，不记录耗时或调用日志。
        try:
            # 只读工具使用可取消等待的线程调用。
            with anyio.fail_after(timeout_seconds):
                # 执行 SDK 校验和真正的工具函数。
                result = await call_next(ctx)
        # 超时只结束等待，不强制终止底层只读线程。
        except TimeoutError:
            # 返回固定错误，客户端不能自动重试。
            return controls.error_result("TOOL_TIMEOUT").model_dump(mode="json", by_alias=True, exclude_none=True)
        # SDK 或工具返回的任意失败都必须通过固定错误表。
        if result.get("isError"):
            # 本项目工具的错误代码位于结构化结果中。
            data = result.get("structuredContent")
            # SDK 的普通工具错误可能没有结构化数据。
            code = data.get("error_code") if isinstance(data, dict) else "TOOL_ERROR"
            # 不转发 SDK 错误里的输入值或自定义异常文字。
            result = controls.error_result(code).model_dump(mode="json", by_alias=True, exclude_none=True)
        # 同时计算两份内容，按当前 HTTP 编码方式计入中文转义后的字节。
        size = len(json.dumps(result, ensure_ascii=True, separators=(",", ":")).encode("utf-8"))
        # 超限时返回一个小的固定错误，不截断 JSON 字符串。
        if size > controls.MAX_RESULT_BYTES:
            # 避免把不完整结果当作完整回答。
            return controls.error_result("RESULT_TOO_LARGE").model_dump(mode="json", by_alias=True, exclude_none=True)
        # 返回已经通过边界检查的工具结果。
        return result
    # SDK 的结构校验异常不能带着输入值直接返回。
    except ValidationError:
        # 固定错误文本，不返回校验异常详情。
        raise MCPError(code=INVALID_PARAMS, message="请求结构无效。") from None
    # 协议错误保留代码，去掉任意原文和 data。
    except MCPError as error:
        # 这里只区分方法不存在、参数无效和其他协议失败。
        message = "协议请求失败。"
        # 未知协议方法使用标准代码。
        if error.code == -32601:
            # 不把客户端提交的方法名带回响应。
            message = "协议方法不存在。"
        # 非法调用结构与未知工具都属于无效参数。
        elif error.code == INVALID_PARAMS:
            # 保留统一分类，不泄露原始参数。
            message = "请求结构无效或工具不存在。"
        # 显式不转发 error.data。
        raise MCPError(code=error.code, message=message) from None
    # 未预期错误也不输出异常原文或堆栈。
    except Exception:
        # 用标准内部错误代码结束本次协议请求。
        raise MCPError(code=-32603, message="服务处理失败。") from None


# 使用 SDK 的公开中间件入口，工具仍按原来的装饰器注册。
mcp.middleware.append(guard_request)
