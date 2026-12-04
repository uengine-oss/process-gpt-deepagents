"""요청마다 정한 도구 목록을 에이전트의 모든 도구에 적용한다.

요청 metadata 의 네 키(core/llm/mcp.py)가 이 요청 동안 정해진다:
- `allowed_tool_servers` · `allowed_tools`(허용 목록): 하나라도 목록으로 오면 켜진다. 그 턴의 도구는 허용한 MCP 서버에서 온
  도구와 이름으로 허용한 도구뿐이다. 이름은 MCP 도구에도, 에이전트 기본 도구(파일 · 할 일 · 서브에이전트 · 사람에게 묻기 ·
  웹 페이지 읽기 …)에도 적용된다. 오지 않으면 지금과 같다.
- `hidden_tool_servers` · `hidden_tools`(숨김 목록): 허용 목록과 함께 오면 둘 다 적용되고 숨김이 이긴다. 에이전트 기본 도구는
  이름이 그대로 같을 때만 숨긴다(MCP 도구는 서버 이름이 앞에 붙은 꼴도 같은 도구로 본다).

MCP 도구는 불러올 때 이미 걸러진다(`_load_mcp_tools_grouped`). 여기서는 나머지 — executor 와 build_agent 가 붙이는 도구,
deepagents 의 미들웨어가 붙이는 도구(파일 · 할 일 · `task`), 스킬이 여는 도구 — 를 같은 규칙으로 거른다:
- `filter_tools`: build_agent 가 에이전트에 넘기기 전에 거른다(프롬프트의 도구 안내도 남은 도구에 맞춰진다).
- `RequestToolPolicyMiddleware`: 모델에 넘기는 도구에서 빼고, 그래도 그 이름으로 부르면 실행하지 않고 오류로 돌려준다.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.messages import ToolMessage

from core.llm.mcp import allow_list, hidden_lists, is_hidden_name, mcp_server_of

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


def _name(tool: Any) -> str:
    if isinstance(tool, dict):
        n = tool.get("name")
        return n if isinstance(n, str) else ""
    n = getattr(tool, "name", "")
    return n if isinstance(n, str) else ""


def policy_active() -> bool:
    """이 요청에 도구 목록(허용 또는 숨김)이 있는지."""
    hidden_servers, hidden_tools = hidden_lists()
    return allow_list() is not None or bool(hidden_servers or hidden_tools)


def tool_permitted(name: str, server: str | None = None) -> bool:
    """이 요청에서 이 도구를 쓸 수 있는지. server: 그 도구가 온 MCP 서버(에이전트 기본 도구는 None)."""
    hidden_servers, hidden_tools = hidden_lists()
    if server is not None:
        if server in hidden_servers or is_hidden_name(name, hidden_tools):
            return False
    elif name in hidden_tools:
        return False
    allow = allow_list()
    if allow is None:
        return True
    servers, tools = allow
    if server is not None:
        return server in servers or is_hidden_name(name, tools)
    return name in tools


def permitted(tool: Any) -> bool:
    return tool_permitted(_name(tool), None if isinstance(tool, dict) else mcp_server_of(tool))


def filter_tools(tools: list) -> list:
    """이 요청의 도구 목록에 맞는 도구만 남긴다(목록이 없으면 그대로)."""
    if not policy_active():
        return tools
    return [t for t in tools if permitted(t)]


class RequestToolPolicyMiddleware(AgentMiddleware[Any, Any, Any]):
    """이 요청의 허용 · 숨김 목록을 모델에 넘기는 도구와 도구 호출에 적용한다(목록이 없으면 아무것도 하지 않는다).

    deepagents 의 미들웨어가 붙이는 도구(파일 · 할 일 · `task`)도 모델 요청의 도구에 들어 있으므로 여기서 함께 빠진다.
    모델에 보이지 않은 이름을 모델이 그래도 부르면 실행하지 않고 「쓸 수 없는 도구」 오류로 돌려준다.
    """

    def _filtered(self, request: Any) -> Any:
        if not policy_active():
            return request
        tools = [t for t in request.tools if permitted(t)]
        return request if len(tools) == len(request.tools) else request.override(tools=tools)

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return handler(self._filtered(request))

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        return await handler(self._filtered(request))

    def _rejection(self, request: Any) -> ToolMessage | None:
        if not policy_active():
            return None
        name = str(request.tool_call.get("name") or "")
        tool = getattr(request, "tool", None)
        if tool_permitted(name, mcp_server_of(tool) if tool is not None else None):
            return None
        return ToolMessage(
            content=f"Error: {name} is not available in this request.",
            tool_call_id=request.tool_call.get("id") or "",
            name=name,
            status="error",
        )

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return self._rejection(request) or handler(request)

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        return self._rejection(request) or await handler(request)
