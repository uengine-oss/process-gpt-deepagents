"""요청마다 「이것만 쓴다」는 도구 허용 목록(metadata.allowed_tool_servers · allowed_tools).

클라이언트(Process GPT Lite 의 메일 후속 작업처럼 사람이 지켜보지 않는 턴)가 그 턴에 쓸 MCP 서버와 도구 이름을 준다.
그러면 그 턴의 도구는 허용한 서버의 도구와 이름으로 허용한 도구뿐이다 — 에이전트 기본 도구(파일 · 할 일 · 서브에이전트 ·
사람에게 묻기 · 웹 페이지 읽기 …)도 이름으로 허용해야 보인다. 목록이 없으면 지금과 같고, 숨김 목록과 함께 오면 둘 다 적용되며
숨김이 이긴다. 모르는 이름은 무시한다. 기본 도구도 이름이 그대로 같으면 숨김 목록으로 뺄 수 있다(사람에게 묻는 도구 포함).
`GET /mcp/common` 은 이 키들을 `capabilities` 로 알린다.
"""
from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from starlette.applications import Starlette
from starlette.testclient import TestClient

import core.agents.agent as agent_mod
from core.agents.tool_policy import RequestToolPolicyMiddleware, filter_tools, policy_active, tool_permitted
from core.api.mcp_router import routes as mcp_routes
from core.llm.mcp import (
    _load_mcp_tools_grouped,
    allow_list,
    allowed_server_names,
    allowed_tool_names,
    mcp_server_of,
    reset_allowed,
    reset_hidden_servers,
    reset_hidden_tools,
    set_allowed,
    set_hidden_servers,
    set_hidden_tools,
)
from core.skills import tool_catalog


class _Tool:
    def __init__(self, name: str):
        self.name = name


class _FakeClient:
    """MultiServerMCPClient 대신: 서버마다 정해 둔 도구를 돌려주고, 어느 서버에 연결했는지 남긴다."""

    servers = {
        "pgpt-browser": ["browser_task"],
        "company-mail": ["send_email", "search_email"],
        "pgpt-folders": ["folder_put", "folder_find"],
    }
    connected: list = []

    def __init__(self, connections):
        _FakeClient.connected = sorted(connections)

    async def get_tools(self, server_name: str):
        return [_Tool(n) for n in self.servers[server_name]]


@pytest.fixture
def fake_client(monkeypatch):
    import langchain_mcp_adapters.client as client_mod

    monkeypatch.setattr(client_mod, "MultiServerMCPClient", _FakeClient)
    return _FakeClient


CFG = {"mcpServers": {name: {"url": f"http://{name}/mcp"} for name in _FakeClient.servers}}
ALL = list(_FakeClient.servers)


def _names(grouped: dict) -> dict[str, list[str]]:
    return {srv: [t.name for t in tools] for srv, tools in grouped.items()}


@pytest.fixture
def lists():
    """이 시험 동안 정한 목록을 끝나면 되돌린다."""
    tokens: list = []

    def set_lists(*, allowed=None, allowed_servers=None, hidden=(), hidden_servers=()):
        tokens.append(("a", set_allowed(allowed_servers, allowed)))
        tokens.append(("h", set_hidden_tools(frozenset(hidden))))
        tokens.append(("s", set_hidden_servers(frozenset(hidden_servers))))

    yield set_lists
    for kind, token in reversed(tokens):
        try:
            {"a": reset_allowed, "h": reset_hidden_tools, "s": reset_hidden_servers}[kind](token)
        except ValueError:
            # (비동기 시험은 복사한 컨텍스트에서 돈다 — 그때는 기본값으로 되돌린다)
            set_allowed(None, None), set_hidden_tools(frozenset()), set_hidden_servers(frozenset())


# ---------------------------------------------------------------------------
# 요청 metadata 읽기
# ---------------------------------------------------------------------------

def test_a_list_turns_the_allow_list_on_and_no_key_leaves_it_off():
    assert allowed_server_names({"allowed_tool_servers": ["pgpt-browser", " ", 3]}) == frozenset({"pgpt-browser"})
    assert allowed_tool_names({"allowed_tools": []}) == frozenset(), "빈 목록은 아무것도 허용하지 않는 목록이다"
    assert allowed_tool_names({}) is None
    assert allowed_tool_names({"allowed_tools": "fetch_webpage"}) is None, "목록이 아니면 없는 것으로 본다"
    assert allowed_server_names(None) is None


def test_one_key_alone_makes_the_other_an_empty_list(lists):
    assert allow_list() is None and not policy_active()
    lists(allowed_servers=frozenset({"pgpt-browser"}))
    assert allow_list() == (frozenset({"pgpt-browser"}), frozenset())
    assert policy_active()


# ---------------------------------------------------------------------------
# MCP 도구 불러오기
# ---------------------------------------------------------------------------

async def test_only_the_allowed_server_is_connected(fake_client, lists):
    lists(allowed_servers=frozenset({"pgpt-browser"}), allowed=frozenset())
    grouped = await _load_mcp_tools_grouped(ALL, CFG)
    assert _names(grouped) == {"pgpt-browser": ["browser_task"]}
    assert fake_client.connected == ["pgpt-browser"], "허용하지 않은 서버에는 연결하지 않는다"
    assert mcp_server_of(grouped["pgpt-browser"][0]) == "pgpt-browser"


async def test_a_tool_allowed_by_name_comes_from_any_server(fake_client, lists):
    lists(allowed_servers=frozenset({"pgpt-browser"}), allowed=frozenset({"folder_find", "unknown_tool"}))
    grouped = await _load_mcp_tools_grouped(ALL, CFG)
    assert _names(grouped) == {"pgpt-browser": ["browser_task"], "pgpt-folders": ["folder_find"]}


async def test_hidden_wins_over_allowed(fake_client, lists):
    lists(allowed_servers=frozenset({"pgpt-browser", "company-mail"}), hidden=("send_email",), hidden_servers=("pgpt-browser",))
    grouped = await _load_mcp_tools_grouped(ALL, CFG)
    assert _names(grouped) == {"company-mail": ["search_email"]}


async def test_without_an_allow_list_every_server_loads_as_before(fake_client, lists):
    lists()
    grouped = await _load_mcp_tools_grouped(ALL, CFG)
    assert _names(grouped) == {name: tools for name, tools in _FakeClient.servers.items()}


async def test_the_allow_list_is_per_request(fake_client):
    """한 요청의 허용 목록이 같은 프로세스의 다른 요청에 번지지 않는다."""

    async def follow_turn():
        set_allowed(frozenset({"pgpt-browser"}), frozenset())
        await asyncio.sleep(0)
        return _names(await _load_mcp_tools_grouped(ALL, CFG))

    async def other_turn():
        await asyncio.sleep(0)
        return _names(await _load_mcp_tools_grouped(ALL, CFG))

    ours, theirs = await asyncio.gather(asyncio.create_task(follow_turn(), context=contextvars.copy_context()),
                                        asyncio.create_task(other_turn(), context=contextvars.copy_context()))
    assert ours == {"pgpt-browser": ["browser_task"]}
    assert set(theirs) == set(ALL)


# ---------------------------------------------------------------------------
# 기본 도구와 MCP 도구에 같은 규칙
# ---------------------------------------------------------------------------

def test_built_in_tools_need_their_exact_name(lists):
    lists(allowed_servers=frozenset({"pgpt-browser"}), allowed=frozenset({"fetch_webpage"}))
    assert tool_permitted("fetch_webpage")
    for name in ("read_file", "write_file", "execute", "task", "write_todos", "request_human_input", "browser_task"):
        assert not tool_permitted(name), name
    assert tool_permitted("browser_task", "pgpt-browser"), "허용한 서버의 도구"
    assert tool_permitted("pgpt-folders_fetch_webpage", "pgpt-folders"), "MCP 도구는 서버 이름이 붙은 꼴도 같은 이름"
    assert not tool_permitted("send_email", "company-mail")


def test_hiding_a_built_in_tool_removes_it_without_an_allow_list(lists):
    lists(hidden=("request_human_input",))
    assert not tool_permitted("request_human_input")
    assert tool_permitted("read_file") and tool_permitted("send_email", "company-mail")
    assert tool_permitted("x_request_human_input"), "기본 도구는 이름이 그대로 같을 때만"


def test_filter_tools_keeps_everything_without_lists(lists):
    lists()
    tools = [_Tool("read_file"), _Tool("request_human_input")]
    assert filter_tools(tools) is tools


def _request(names):
    calls = []

    def override(**kw):
        calls.append(kw)
        return SimpleNamespace(tools=kw["tools"], override=override)

    return SimpleNamespace(tools=[_Tool(n) for n in names] + [{"name": "write_todos"}], override=override), calls


def test_the_middleware_takes_the_tools_out_of_the_model_request(lists):
    lists(allowed=frozenset({"fetch_webpage"}))
    request, _ = _request(["fetch_webpage", "read_file", "task"])
    seen = RequestToolPolicyMiddleware().wrap_model_call(request, lambda r: [getattr(t, "name", None) or t["name"] for t in r.tools])
    assert seen == ["fetch_webpage"]


def test_the_middleware_leaves_the_request_alone_without_lists(lists):
    lists()
    request, calls = _request(["read_file", "task"])
    assert RequestToolPolicyMiddleware().wrap_model_call(request, lambda r: r) is request
    assert calls == []


def test_a_call_to_a_tool_not_on_the_list_is_not_run(lists):
    lists(allowed=frozenset({"fetch_webpage"}))
    ran = []
    req = SimpleNamespace(tool_call={"name": "write_file", "id": "c1", "args": {}}, tool=None)
    out = RequestToolPolicyMiddleware().wrap_tool_call(req, lambda r: ran.append(r) or "ran")
    assert isinstance(out, ToolMessage) and out.status == "error" and "write_file" in out.content
    assert ran == []
    ok = SimpleNamespace(tool_call={"name": "fetch_webpage", "id": "c2", "args": {}}, tool=None)
    assert RequestToolPolicyMiddleware().wrap_tool_call(ok, lambda r: "ran") == "ran"


def test_subagents_are_dropped_unless_task_is_allowed(lists):
    spec = {"name": "researcher", "description": "d", "system_prompt": "p"}
    lists(allowed=frozenset({"fetch_webpage"}))
    assert agent_mod._subagents_under_policy([spec]) == []


def test_allowed_task_brings_subagents_under_the_same_lists(lists):
    spec = {"name": "researcher", "description": "d", "system_prompt": "p"}
    lists(allowed=frozenset({"task", "read_file"}))
    out = agent_mod._subagents_under_policy([spec])
    assert [s["name"] for s in out] == ["researcher", "general-purpose"]
    assert all(any(isinstance(m, RequestToolPolicyMiddleware) for m in s["middleware"]) for s in out)


def test_subagents_are_untouched_without_lists(lists):
    lists()
    spec = {"name": "researcher", "description": "d", "system_prompt": "p"}
    assert agent_mod._subagents_under_policy([spec]) == [spec]


# ---------------------------------------------------------------------------
# GET /mcp/common 이 알린다
# ---------------------------------------------------------------------------

def test_mcp_common_advertises_the_tool_list_keys():
    body = TestClient(Starlette(routes=mcp_routes)).get("/mcp/common").json()
    assert set(body["capabilities"]) == {"allowed_tool_servers", "allowed_tools", "hidden_tool_servers", "hidden_tools"}
    assert body["max_list_names"] == 50
    assert body["servers"] == []


# ---------------------------------------------------------------------------
# 실제 build_agent · deepagents 그래프로: 모델에 보이는 도구와 부른 도구
# ---------------------------------------------------------------------------

class _Model(BaseChatModel):
    script: list = []
    tool_names: list = []
    bound: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound = [getattr(t, "name", None) or t.get("name") or t["function"]["name"] for t in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.tool_names.append(set(self.bound))
        step = len(self.tool_names)
        calls = self.script[step - 1] if step <= len(self.script) else []
        if not calls:
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="끝"))])
        tool_calls = [{"name": n, "args": a, "id": f"c{step}-{i}"} for i, (n, a) in enumerate(calls)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=tool_calls))])


@tool
def browser_task(goal: str) -> str:
    """브라우저로 할 일(시험용 대역)."""
    return "읽음"


@pytest.fixture
def env(tmp_path, monkeypatch):
    from deepagents.backends.filesystem import FilesystemBackend

    (tmp_path / "skills").mkdir()
    backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
    model = _Model(script=[], tool_names=[])

    def _no_git(_tenant_id):
        raise RuntimeError("no git provider in tests")

    monkeypatch.setattr(agent_mod, "get_or_create_sandbox", lambda *a, **k: backend)
    monkeypatch.setattr(agent_mod, "_build_model", lambda: model)
    monkeypatch.setattr(agent_mod, "_SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(agent_mod, "_get_skills", lambda *a, **k: [])
    monkeypatch.setattr(agent_mod, "_get_git_provider", _no_git)
    monkeypatch.setattr(tool_catalog, "load_skill_only_tools", lambda *_a, **_k: frozenset())
    return model, tmp_path


async def _run(model, script):
    model.script = script
    mcp_tool = browser_task.model_copy()
    mcp_tool.metadata = {"mcp_server": "pgpt-browser"}
    graph, _, _ = await agent_mod.build_agent(tenant_id="t-allow", checkpointer=InMemorySaver(), is_chat=True, extra_tools=[mcp_tool])
    return await graph.ainvoke({"messages": [HumanMessage("요청")]}, config={"configurable": {"thread_id": "t"}})


async def test_the_model_sees_only_the_allowed_tools(env, lists):
    model, _ = env
    lists(allowed_servers=frozenset({"pgpt-browser"}), allowed=frozenset({"fetch_webpage"}))
    await _run(model, [[]])
    assert model.tool_names[0] == {"browser_task", "fetch_webpage"}


async def test_a_call_outside_the_list_is_answered_with_an_error_and_writes_nothing(env, lists):
    model, root = env
    lists(allowed_servers=frozenset({"pgpt-browser"}), allowed=frozenset())
    out = await _run(model, [[("write_file", {"file_path": "/notes/x.md", "content": "x"})], []])
    errors = [m for m in out["messages"] if isinstance(m, ToolMessage) and m.status == "error"]
    assert errors and "write_file" in errors[0].content
    assert not (root / "notes" / "x.md").exists()


async def test_hidden_request_human_input_is_gone_and_the_rest_stays(env, lists):
    model, _ = env
    lists(hidden=("request_human_input",))
    await _run(model, [[]])
    seen = model.tool_names[0]
    assert "request_human_input" not in seen
    assert {"read_file", "write_file", "task", "browser_task", "fetch_webpage"} <= seen


async def test_without_lists_the_turn_has_every_tool_as_before(env, lists):
    model, _ = env
    lists()
    await _run(model, [[]])
    assert {"request_human_input", "read_file", "write_file", "task", "browser_task", "fetch_webpage"} <= model.tool_names[0]


def test_the_executor_reads_the_allow_list_before_any_mcp_load():
    src = (Path(agent_mod.__file__).resolve().parents[2] / "executor.py").read_text(encoding="utf-8")
    set_at = src.index("set_allowed(_allowed_servers, _allowed_tools)")
    assert set_at < src.index("fetch_tenant_mcp, tenant_id) if tenant_id else {}")
    assert set_at < src.index("await load_chat_root_tools(tenant_mcp)")
    assert set_at < src.index("graph, _, _sub_mcp_tools_meta = await build_agent(")
    assert "reset_allowed(allowed)" in src
