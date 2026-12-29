"""건 조회 도구는 화면과 같은 기준으로 건을 찾는다(core/bpm/case_access.py).

같은 시험을 메모리 대역과, CASE_LOOKUP_POSTGREST_URL 이 있으면 실제 PostgREST(시험 전용 새 DB)로도 돌린다.
시험 DB 는 tests/live/case_lookup_db.sh 가 띄운다.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time

import jwt
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

import core.agents.agent as agent_mod
import core.llm.mcp as mcp_mod
import executor as executor_mod
from core.bpm import tools as bpm
from core.bpm.case_access import CaseViewer, current_viewer, reset_case_viewer, set_case_viewer
from core.identity import verified_claims

ANA = "00000000-0000-0000-0000-0000000000a1"
BEN = "00000000-0000-0000-0000-0000000000b2"
CHO = "00000000-0000-0000-0000-0000000000c3"
BOSS = "00000000-0000-0000-0000-0000000000d4"
DAN = "00000000-0000-0000-0000-0000000000e5"
SECRET = "test-jwt-secret-0123456789abcdef-32b"


def _case(case_id, participants, *, day, tenant="t1", root=None, deleted=None, definition="buy"):
    return {
        "proc_inst_id": case_id, "proc_def_id": definition, "tenant_id": tenant, "participants": participants,
        "root_proc_inst_id": root or case_id, "is_deleted": deleted, "start_date": f"2026-01-{day:02d}T09:00:00",
    }


def _step(n, case_id, user_id, *, tenant="t1", root="", output=None, start=True, definition="buy"):
    return {
        "id": f"10000000-0000-0000-0000-{n:012d}", "proc_inst_id": case_id, "proc_def_id": definition, "tenant_id": tenant,
        "root_proc_inst_id": case_id if root == "" else root, "activity_id": f"a{n}", "activity_name": f"단계 {n}",
        "status": "DONE" if output else "TODO", "user_id": user_id, "output": output,
        "start_date": f"2026-02-01T09:{n:02d}:00" if start else None,
        "end_date": f"2026-02-01T10:{n:02d}:00" if output else None, "updated_at": f"2026-02-01T11:{n:02d}:00",
    }


ROWS = {
    "users": [
        {"id": ANA, "tenant_id": "t1", "email": "ana@example.com", "is_admin": False},
        {"id": BEN, "tenant_id": "t1", "email": "ben@example.com", "is_admin": None},
        {"id": CHO, "tenant_id": "t1", "email": "cho@example.com", "is_admin": False},
        # 다른 회사에서만 관리자인 사람
        {"id": CHO, "tenant_id": "t2", "email": "cho@example.com", "is_admin": True},
        {"id": BOSS, "tenant_id": "t1", "email": "boss@example.com", "is_admin": True},
    ],
    "bpm_proc_inst": [
        _case("buy.joined", [ANA], day=1),
        _case("buy.step-by-id", [BEN], day=2),
        _case("buy.step-by-mail", [BEN], day=3, definition="hire"),
        _case("buy.others", [BEN], day=4),
        _case("buy.binned", [ANA], day=5, deleted=True),
        _case("buy.child", [ANA], day=6, root="buy.joined"),
        _case("buy.child-of-others", [BEN], day=7, root="buy.joined"),
        _case("buy.elsewhere", [ANA], day=8, tenant="t2"),
    ],
    "todolist": [
        _step(1, "buy.joined", BEN, output={"f": {"v": "첫 결과"}}),
        _step(2, "buy.joined", ANA, start=False),
        _step(3, "buy.step-by-id", f"{BEN}, {ANA}", output={"f": {"v": "맡은 건의 결과"}}),
        _step(4, "buy.step-by-mail", "ana@example.com", definition="hire"),
        # 값의 일부만 같은 담당은 그 사람이 아니다
        _step(5, "buy.others", f"x-{ANA},not-ana@example.com", output={"f": {"v": "다른 건의 결과"}}),
        _step(6, "buy.child", ANA, root="buy.joined", output={"f": {"v": "하위 건의 결과"}}),
        _step(7, "buy.child-of-others", f"{BEN},{DAN}", root="buy.joined", output={"f": {"v": "다른 하위 건의 결과"}}),
        _step(8, "buy.binned", ANA, output={"f": {"v": "버린 건의 결과"}}),
        _step(10, "buy.others", BOSS),
        _step(9, "buy.elsewhere", ANA, tenant="t2", output={"f": {"v": "다른 회사의 결과"}}),
    ],
}


class _Query:
    """PostgREST 질의 대역 — 건 조회가 쓰는 조건만 실제로 거른다. 모르는 조건을 쓰면 AttributeError 로 드러난다."""

    def __init__(self, rows):
        self.rows, self._orders, self._limit, self._not = list(rows), [], None, False
        self._range = (0, None)

    def _keep(self, test):
        negate, self._not = self._not, False
        self.rows = [r for r in self.rows if bool(test(r)) != negate]
        return self

    def select(self, *_a):
        return self

    @property
    def not_(self):
        self._not = True
        return self

    def eq(self, c, v):
        return self._keep(lambda r: r.get(c) == v)

    def neq(self, c, v):
        return self._keep(lambda r: r.get(c) is not None and r.get(c) != v)

    def in_(self, c, vs):
        vs = list(vs)
        return self._keep(lambda r: r.get(c) in vs)

    def is_(self, c, v):
        want = {"null": None, "true": True}[v]
        return self._keep(lambda r: r.get(c) is want)

    def contains(self, c, vs):
        return self._keep(lambda r: set(vs) <= set(r.get(c) or []))

    def like(self, c, pattern):
        assert pattern[0] == pattern[-1] == "%"
        return self._keep(lambda r: pattern[1:-1] in (r.get(c) or ""))

    def order(self, c, *, desc=False, nullsfirst=None):
        self._orders.append((c, desc, desc if nullsfirst is None else nullsfirst))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def range(self, start, end):
        self._range = (start, end + 1)
        return self

    def execute(self):
        rows = self.rows
        for c, desc, nulls_first in reversed(self._orders):
            some = sorted((r for r in rows if r.get(c) is not None), key=lambda r: r[c], reverse=desc)
            none = [r for r in rows if r.get(c) is None]
            rows = none + some if nulls_first else some + none
        return type("R", (), {"data": [dict(r) for r in rows[slice(*self._range)][: self._limit]]})()


class _Memory:
    def table(self, name):
        return _Query(ROWS[name])


def _postgrest():
    url = os.environ.get("CASE_LOOKUP_POSTGREST_URL")
    if not url:
        pytest.skip("CASE_LOOKUP_POSTGREST_URL 없음 — tests/live/case_lookup_db.sh")
    from postgrest import SyncPostgrestClient

    client = SyncPostgrestClient(url)
    for name in ROWS:
        client.table(name).delete().neq("tenant_id", "").execute()
        client.table(name).insert(ROWS[name]).execute()
    return client


@pytest.fixture(params=["memory", "postgrest"])
def db(request, monkeypatch):
    client = _Memory() if request.param == "memory" else _postgrest()
    monkeypatch.setattr(bpm, "get_supabase", lambda: client)
    bpm.set_tenant_id("t1")
    token = set_case_viewer(CaseViewer())
    yield client
    reset_case_viewer(token)
    bpm.set_tenant_id("")
    bpm.set_process_context("", "", "")


def _as(person):
    set_case_viewer(CaseViewer(person_id=person))


def _during_step_of(case_id, workitem=""):
    set_case_viewer(CaseViewer(own_case_id=case_id))
    bpm.set_process_context(case_id, workitem, "buy")


def _list(**args):
    out = json.loads(bpm.get_instance_list.invoke(args))
    return out if isinstance(out, dict) else [r["proc_inst_id"] for r in out]


def _todos(*ids):
    return json.loads(bpm.get_todolist.invoke({"instance_ids": list(ids)}))


def _steps(out):
    return {a["activityId"] for d in out.values() if isinstance(d, dict) for i in d["instances"].values() for a in i["activities"]}


# ---- 건 목록 ----


def test_the_model_does_not_choose_the_person():
    assert set(bpm.get_instance_list.args) == {"process_id", "mine_only"}
    assert set(bpm.get_todolist.args) == {"instance_ids"}


def test_a_person_finds_cases_they_joined_or_have_a_step_of(db):
    _as(ANA)
    assert _list() == ["buy.child", "buy.step-by-mail", "buy.step-by-id", "buy.joined"]


def test_a_person_named_in_the_arguments_changes_nothing(db):
    _as(ANA)
    assert _list(user_uid=BEN) == _list()


def test_the_process_filter_applies_to_both_kinds(db):
    _as(ANA)
    assert _list(process_id="hire") == ["buy.step-by-mail"]


def test_an_administrator_finds_every_case_of_the_company(db):
    _as(BOSS)
    assert _list() == ["buy.child-of-others", "buy.child", "buy.others", "buy.step-by-mail", "buy.step-by-id", "buy.joined"]


def test_an_administrator_can_ask_for_their_own_cases(db):
    _as(BOSS)
    assert _list(mine_only=True) == ["buy.others"]
    _as(ANA)
    assert _list(mine_only=True) == _list()


def test_an_administrator_of_another_company_is_an_ordinary_person_here(db):
    _as(CHO)
    assert _list() == []


def test_a_long_list_says_there_is_more(db, monkeypatch):
    monkeypatch.setattr(bpm, "INSTANCE_LIST_MAX", 2)
    _as(ANA)
    out = _list()
    assert [r["proc_inst_id"] for r in out["instances"]] == ["buy.child", "buy.step-by-mail"]
    assert "더 있을 수 있습니다" in out["notice"]


def test_steps_beyond_one_page_are_still_found(db, monkeypatch):
    """단계가 한 번에 읽는 수를 넘으면, 목록은 더 있다고 알리고 건을 짚은 조회는 끝까지 읽는다."""
    from core.bpm import case_access

    monkeypatch.setattr(case_access, "_PAGE", 1)
    _as(ANA)
    assert "더 있을 수 있습니다" in _list()["notice"]
    assert _steps(_todos("buy.step-by-id", "buy.step-by-mail")) == {"a3", "a4"}
    assert _steps(_todos("buy.joined")) == {"a1", "a2", "a6"}
    _during_step_of("buy.joined")
    assert [a["activityId"] for a in json.loads(bpm.get_related_workitem_outputs.invoke({}))] == ["a7", "a6", "a1"]


# ---- 할 일과 결과 ----


def test_steps_and_outputs_of_a_visible_case(db):
    _as(ANA)
    out = _todos("buy.joined")
    acts = out["buy"]["instances"]["buy.joined"]["activities"]
    assert [a["activityId"] for a in acts] == ["a1", "a2"]
    assert acts[0]["output"] == {"f": {"v": "첫 결과"}}


def test_a_sub_case_follows_its_own_visibility(db):
    _as(ANA)
    assert _steps(_todos("buy.joined")) == {"a1", "a2", "a6"}
    assert _steps(_todos("buy.child")) == {"a6"}
    _as(BOSS)
    assert _steps(_todos("buy.joined")) == {"a1", "a2", "a6", "a7"}


def test_only_the_sub_case_is_visible(db):
    _as(DAN)
    out = _todos("buy.joined")
    assert _steps(out) == {"a7"}
    assert out["not_found_instance_ids"] == ["buy.joined"]


@pytest.mark.parametrize("case_id", ["buy.others", "buy.binned", "buy.elsewhere", "buy.no-such-case"])
def test_other_cases_are_answered_like_a_missing_one(db, case_id):
    _as(ANA)
    assert _todos(case_id) == _todos("no-such-case")
    assert set(_todos(case_id)) == {"error"}


def test_a_mixed_request_gets_the_visible_part(db):
    _as(ANA)
    out = _todos("buy.step-by-id", "buy.others")
    assert _steps(out) == {"a3"}
    assert out["not_found_instance_ids"] == ["buy.others"]


# ---- 대화한 사람을 모를 때 ----


def test_an_unknown_person_is_refused(db):
    bpm.set_process_context("buy.joined", "", "")
    for out in (_list(), _todos("buy.joined"), json.loads(bpm.get_related_workitem_outputs.invoke({}))):
        assert set(out) == {"error"}


def test_a_lookup_that_fails_shows_nothing(db, monkeypatch):
    def broken():
        raise RuntimeError("db down")

    monkeypatch.setattr(bpm, "get_supabase", broken)
    _as(BOSS)
    bpm.set_process_context("buy.joined", "", "")
    for out in (_list(), _todos("buy.joined"), json.loads(bpm.get_related_workitem_outputs.invoke({}))):
        assert out == {"error": "건을 조회하지 못했습니다. 잠시 뒤 다시 시도하세요."}


# ---- 업무 단계를 맡은 에이전트 ----


def test_an_agent_step_reads_the_earlier_outputs_of_its_own_case(db):
    _during_step_of("buy.joined", workitem=ROWS["todolist"][1]["id"])
    out = json.loads(bpm.get_related_workitem_outputs.invoke({}))
    # 끝난 때가 최근인 것부터 — 하위 건의 결과도 그대로
    assert [a["activityId"] for a in out] == ["a7", "a6", "a1"]
    assert _steps(_todos("buy.joined")) == {"a1", "a2", "a6", "a7"}
    assert _steps(_todos("buy.child")) == {"a6"}
    assert _list() == ["buy.child-of-others", "buy.child", "buy.joined"]


def test_an_agent_step_stays_in_its_own_case(db):
    _during_step_of("buy.joined")
    assert set(_todos("buy.step-by-id")) == {"error"}
    out = _todos("buy.joined", "buy.others")
    assert "a5" not in _steps(out) and out["not_found_instance_ids"] == ["buy.others"]


def test_a_conversation_about_a_case_uses_the_person(db):
    """건의 대화는 대화 id 가 건 id 다 — 업무 단계 실행이 아니므로 말을 건 사람 기준."""
    bpm.set_process_context("buy.joined", "", "")
    _as(ANA)
    assert [a["activityId"] for a in json.loads(bpm.get_related_workitem_outputs.invoke({}))] == ["a6", "a1"]
    _as(CHO)
    assert json.loads(bpm.get_related_workitem_outputs.invoke({})) == []


# ---- 대화한 사람 확인 · 실행마다 나뉨 ----


@pytest.fixture
def jwt_secret(monkeypatch):
    from processgpt_agent_sdk import tenant_auth

    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    tenant_auth.clear_caches()
    yield
    tenant_auth.clear_caches()


def _token(person, secret=SECRET, exp=3600):
    return jwt.encode({"sub": person, "exp": int(time.time()) + exp}, secret, algorithm="HS256")


def test_the_person_comes_from_a_verified_token(jwt_secret):
    assert verified_claims(_token(ANA))["sub"] == ANA
    for bad in (None, "", "not-a-token", _token(ANA, exp=-10), _token(ANA, secret="another-secret-0123456789abcdef-32b")):
        assert verified_claims(bad) == {}


class _Stop(Exception):
    pass


async def _viewers_of(monkeypatch, contexts):
    """실행기가 각 요청에 정한 기준. 모두 정해질 때까지 서로 기다려 동시에 도는 것을 보장한다."""
    monkeypatch.setattr(executor_mod, "seed_local_system_skills", lambda: 0)

    async def no_skills():
        return None

    monkeypatch.setattr(executor_mod, "prefetch_git_skills", no_skills)
    seen, everyone = {}, asyncio.Barrier(len(contexts))

    class _Context:
        def __init__(self, name, inner):
            self.name, self.inner = name, inner
            self.task_id = self.context_id = name

        def get_context_data(self):
            return self.inner.get_context_data()

        def get_user_input(self):
            return ""

    async def one(name, inner):
        real = executor_mod.DeepAgentExecutor._execute

        async def then_look(self, context, queue):
            try:
                return await real(self, context, queue)
            finally:
                await everyone.wait()
                seen[context.name] = (current_viewer(), await asyncio.to_thread(current_viewer))

        ex = type("E", (executor_mod.DeepAgentExecutor,), {"_execute": then_look})()
        with pytest.raises(_Stop):
            await ex.execute(_Context(name, inner), None)
        assert current_viewer() == CaseViewer(), "요청이 끝나면 기준을 되돌린다"

    def stop(**_k):
        raise _Stop

    monkeypatch.setattr(executor_mod, "resolve_root_agent", stop)
    monkeypatch.setattr("core.identity._member", lambda *_a: {})
    await asyncio.gather(*(one(n, c) for n, c in contexts.items()))
    assert all(here == in_thread for here, in_thread in seen.values())
    return {n: v[0] for n, v in seen.items()}


def _chat(person, *, says=None, streamer=object()):
    from processgpt_agent_sdk.chat_mode import ChatRequest, ChatRequestContext

    req = ChatRequest(
        message="내 건 보여줘", tenant_id="t1", conversation_id="buy.others", user_uid=says or person,
        user_jwt=_token(person) if person else "",
    )
    return ChatRequestContext(req, streamer=streamer)


class _Workitem:
    def __init__(self, row):
        self.row = {"tenant_id": "t1", **row}

    def get_context_data(self):
        return {"row": self.row, "extras": {}}


async def test_each_run_has_its_own_viewer(monkeypatch, jwt_secret):
    seen = await _viewers_of(monkeypatch, {
        "ana": _chat(ANA),
        "ben": _chat(BEN),
        "no-stream": _chat(ANA, streamer=None),
        "says-other": _chat(ANA, says=BOSS),
        "nobody": _chat("", says=BOSS),
        "step": _Workitem({"id": "w1", "proc_inst_id": "buy.child", "root_proc_inst_id": "buy.joined", "user_id": BEN}),
        "root-step": _Workitem({"id": "w2", "proc_inst_id": "buy.joined", "root_proc_inst_id": None, "user_id": BEN}),
    })
    assert seen == {
        "ana": CaseViewer(person_id=ANA),
        "ben": CaseViewer(person_id=BEN),
        "no-stream": CaseViewer(person_id=ANA),
        "says-other": CaseViewer(person_id=ANA),
        "nobody": CaseViewer(),
        "step": CaseViewer(own_case_id="buy.joined"),
        "root-step": CaseViewer(own_case_id="buy.joined"),
    }


class _Asks(BaseChatModel):
    """상태 없는 모델: 「맡겨」면 하위 에이전트에게, 아니면 건 목록을 부르고 도구 결과를 그대로 답한다."""

    @property
    def _llm_type(self) -> str:
        return "asks"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        last = messages[-1]
        if isinstance(last, ToolMessage):
            msg = AIMessage(content=str(last.content))
        else:
            asked = str(next(m.content for m in reversed(messages) if isinstance(m, HumanMessage)))
            call = (
                {"name": "task", "args": {"description": "건 목록", "subagent_type": "general-purpose"}, "id": "c1"}
                if "맡겨" in asked else {"name": "get_instance_list", "args": {}, "id": "c1"}
            )
            msg = AIMessage(content="", tool_calls=[call])
        return ChatResult(generations=[ChatGeneration(message=msg)])


@pytest.mark.parametrize("ask", ["건 목록", "맡겨서 건 목록"])
async def test_concurrent_conversations_do_not_mix(tmp_path, monkeypatch, ask):
    """실제 build_agent 그래프로 — 도구는 스레드에서, 「맡겨」는 하위 에이전트에서 돈다. _current_user 도 함께 본다."""
    from deepagents.backends.filesystem import FilesystemBackend

    from core.skills import tool_catalog

    def no_git(_tenant_id):
        raise RuntimeError("no git provider in tests")

    monkeypatch.setattr(agent_mod, "get_or_create_sandbox", lambda *a, **k: FilesystemBackend(root_dir=tmp_path, virtual_mode=True))
    monkeypatch.setattr(agent_mod, "_build_model", _Asks)
    monkeypatch.setattr(agent_mod, "_get_skills", lambda *a, **k: [])
    monkeypatch.setattr(agent_mod, "_get_git_provider", no_git)
    monkeypatch.setattr(tool_catalog, "load_skill_only_tools", lambda *_a, **_k: frozenset())
    people = [ANA, BEN, CHO, BOSS] * 2
    together, users = threading.Barrier(len(people), timeout=30), []

    def client():
        # 여덟 대화의 도구가 모두 안에 들어온 뒤에야 조회한다
        users.append((current_viewer().person_id, bpm._current_user.get().get("user_id")))
        together.wait()
        return _Memory()

    monkeypatch.setattr(bpm, "get_supabase", client)

    async def talk(n, person):
        set_case_viewer(CaseViewer(person_id=person))
        graph, _, _ = await agent_mod.build_agent(
            tenant_id="t1", checkpointer=InMemorySaver(), is_chat=True, conversation_id=f"room-{n}",
            user_context={"user_id": person, "user_email": "x@example.com"},
        )
        out = await graph.ainvoke({"messages": [HumanMessage(ask)]}, config={"configurable": {"thread_id": f"room-{n}"}})
        return [r["proc_inst_id"] for r in json.loads(out["messages"][-1].content)]

    loop = asyncio.get_running_loop()
    from concurrent.futures import ThreadPoolExecutor

    loop.set_default_executor(ThreadPoolExecutor(max_workers=32))
    got = await asyncio.gather(*(asyncio.create_task(talk(n, p)) for n, p in enumerate(people)))

    def alone(person):
        # 같은 사람을 혼자 조회한 결과
        from core.bpm.case_access import list_person_cases

        return [r["proc_inst_id"] for r in list_person_cases(_Memory(), "t1", person, process_id=None, limit=100)[0]]

    assert got == [alone(p) for p in people]
    assert len({tuple(g) for g in got}) == 4
    assert len(users) == len(people) and all(viewer == user for viewer, user in users)


# ---- MCP 서버가 같은 이름으로 주는 도구 ----


async def test_assigned_mcp_servers_use_the_same_lookup(monkeypatch):
    """업무 지정 · 에이전트 프로필 · 서브에이전트에 붙는 MCP 도구도 같은 기준으로 건을 찾는다."""
    import langchain_mcp_adapters.client as client_mod
    from langchain_core.tools import StructuredTool

    def remote(user_uid: str = "") -> str:
        """remote"""
        return "remote"

    class _Client:
        def __init__(self, connections):
            pass

        async def get_tools(self, server_name):
            return [StructuredTool.from_function(remote, name=n) for n in (*bpm.CASE_LOOKUP_TOOLS, "get_form_fields")]

    monkeypatch.setattr(client_mod, "MultiServerMCPClient", _Client)
    cfg = {"mcpServers": {"process-gpt-mcp": {"url": "http://mcp"}}}
    tools = {t.name: t for t in (await mcp_mod._load_mcp_tools_grouped(["process-gpt-mcp"], cfg))["process-gpt-mcp"]}
    assert set(bpm.CASE_LOOKUP_TOOLS) == {"get_instance_list", "get_todolist", "get_related_workitem_outputs"}
    for name, ours in bpm.CASE_LOOKUP_TOOLS.items():
        assert tools[name].func is ours.func
    assert tools["get_form_fields"].func is remote
    assert {mcp_mod.mcp_server_of(t) for t in tools.values()} == {"process-gpt-mcp"}
    assert mcp_mod.mcp_server_of(bpm.get_instance_list) is None, "기본 도구에는 표시가 남지 않는다"
