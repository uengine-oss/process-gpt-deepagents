"""대화에서 하는 일의 사용자는 로그인으로 확인한 사람이다(core/identity.py). 업무 단계 실행은 그 단계의 담당 그대로다."""

from __future__ import annotations

import asyncio
import json
import time
import types

import jwt
import pytest

import core.identity as identity
import core.llm.mcp as mcp_mod
import executor as executor_mod
from core.bpm import tools as bpm
from core.bpm.case_access import CaseViewer, current_viewer
from core.identity import Actor, chat_actor
from core.skills import tools as skill_tools

ANA = "00000000-0000-0000-0000-0000000000a1"
BEN = "00000000-0000-0000-0000-0000000000b2"
AGENT = "00000000-0000-0000-0000-0000000000f6"
SECRET = "test-jwt-secret-0123456789abcdef-32b"
MEMBERS = {ANA: {"username": "ana", "email": "ana@company.example"}, BEN: {"username": "ben", "email": "ben@company.example"}}


class _NoDB:
    """무엇을 물어도 빈 결과를 주는 저장소 — 시험이 개발 맥의 실제 DB 에 닿지 않게 한다."""

    data: list = []

    def __getattr__(self, _name):
        return self

    def __call__(self, *_a, **_k):
        return self


@pytest.fixture(autouse=True)
def login(monkeypatch):
    from processgpt_agent_sdk import database, tenant_auth

    import core.storage.db as db

    monkeypatch.setattr(db, "_client", _NoDB())
    monkeypatch.setattr(db, "_storage_client", _NoDB())
    monkeypatch.setattr(database, "_supabase_client", _NoDB())

    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    tenant_auth.clear_caches()
    monkeypatch.setattr(identity, "_member", lambda tenant_id, person: MEMBERS[person] if tenant_id == "t1" else {})
    yield
    tenant_auth.clear_caches()


def _token(person, email=None, **claims):
    return jwt.encode({"sub": person, "exp": int(time.time()) + 3600, **({"email": email} if email else {}), **claims}, SECRET, algorithm="HS256")


@pytest.mark.parametrize("token, said, expected", [
    # 본문과 로그인이 같은 사람: 화면이 준 이름을 그대로 쓴다
    ((ANA, "ana@login.example"), (ANA, "아나"), Actor(ANA, "ana@login.example", "아나")),
    # 본문에 사용자가 없음
    ((ANA, "ana@login.example"), ("", "아나"), Actor(ANA, "ana@login.example", "아나")),
    # 본문이 다른 사람: 로그인한 사람으로, 이름도 그 사람 것으로
    ((ANA, "ana@login.example"), (BEN, "벤"), Actor(ANA, "ana@login.example", "ana")),
    # 토큰에 메일이 없음
    ((ANA, None), (ANA, "아나"), Actor(ANA, "ana@company.example", "아나")),
    ((ANA, None), (BEN, "벤"), Actor(ANA, "ana@company.example", "ana")),
])
def test_the_person_is_the_one_who_logged_in(token, said, expected):
    assert chat_actor(_token(*token), "t1", said_id=said[0], said_name=said[1]) == expected


@pytest.mark.parametrize("token", [None, "", "not-a-token", _token(ANA, exp=1)])
def test_nobody_is_assumed_when_the_login_cannot_be_confirmed(token):
    assert chat_actor(token, "t1", said_id=ANA, said_name="아나") == Actor()


def test_a_failed_member_lookup_keeps_the_person(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)

    def down():
        raise RuntimeError("db down")

    monkeypatch.setattr("core.storage.db.get_supabase", down)
    assert chat_actor(_token(ANA), "t1", said_id=ANA, said_name="아나") == Actor(ANA, "", "아나")


# ---- 한 요청이 정하는 값 ----


def _chat(person, *, says=None, name="", streamer=object(), token=None):
    from processgpt_agent_sdk.chat_mode import ChatRequest, ChatRequestContext

    return ChatRequestContext(ChatRequest(
        message="시작해 줘", tenant_id="t1", conversation_id=f"room-{person or 'x'}", user_uid=says or person, user_name=name,
        user_email="from-the-body@example.com", user_jwt=token if token is not None else _token(person, "me@login.example"),
    ), streamer=streamer)


class _Step:
    """업무 단계 실행(예약 · 폴링 · 서버 사이 호출) — 토큰이 없다."""

    task_id, context_id = "w1", "case-1"

    def __init__(self, user_id, users=()):
        self.row = {"tenant_id": "t1", "id": "w1", "proc_inst_id": "case-1", "root_proc_inst_id": "case-1", "user_id": user_id}
        self.extras = {"request_kind": "process", "users": list(users)}

    def get_context_data(self):
        return {"row": self.row, "extras": self.extras}

    def get_user_input(self):
        return "단계"


async def _run(monkeypatch, *contexts):
    """실제 execute 를 build_agent 앞까지 돌리고, 그때 정해진 사용자 값을 모은다. 여럿이면 동시에 돈다."""
    seen, everyone = {}, asyncio.Barrier(len(contexts))

    class _Built(Exception):
        pass

    async def build_agent(**kw):
        await everyone.wait()
        who = kw["user_context"]
        seen[kw["conversation_id"]] = {
            "id": who["user_id"], "email": who["user_email"], "name": who["user_name"],
            "skill_owner": skill_tools._current_user_id.get(), "viewer": current_viewer(), "person": mcp_mod._REQUEST_PERSON.get(), "token": bool(who["user_jwt"] or mcp_mod._REQUEST_USER_JWT.get()),
        }
        raise _Built

    async def none(*_a, **_k):
        return None

    async def sources(*_a, **_k):
        return [], []

    monkeypatch.setattr(executor_mod, "build_agent", build_agent)
    monkeypatch.setattr(executor_mod, "prefetch_git_skills", none)
    monkeypatch.setattr(executor_mod, "seed_local_system_skills", lambda: 0)
    monkeypatch.setattr(executor_mod, "resolve_skill_sources", sources)
    monkeypatch.setattr(executor_mod, "fetch_tenant_mcp", lambda _t: {})
    monkeypatch.setattr(executor_mod, "load_activity_root_agent", lambda **_k: None)
    monkeypatch.setattr(executor_mod, "get_workitem_checkpointer", none)

    class _Queue:
        async def enqueue_event(self, _event):
            pass

    async def one(context):
        try:
            await executor_mod.DeepAgentExecutor().execute(context, _Queue())
        except _Built:
            pass
        assert mcp_mod._REQUEST_PERSON.get() == {}, "요청이 끝나면 되돌린다"

    await asyncio.gather(*(asyncio.create_task(one(c)) for c in contexts))
    return seen


def _is(person, email, name):
    return {
        "id": person, "email": email, "name": name, "skill_owner": person, "viewer": CaseViewer(person_id=person),
        "person": {"user_uid": person, "user_email": email, "username": name}, "token": bool(person),
    }


async def test_a_chat_acts_as_the_person_who_logged_in(monkeypatch):
    seen = await _run(monkeypatch, _chat(ANA, says=BEN, name="벤"), _chat(BEN, name="벤"))
    assert seen[f"room-{ANA}"] == _is(ANA, "me@login.example", "ana")
    assert seen[f"room-{BEN}"] == _is(BEN, "me@login.example", "벤")


async def test_a_chat_without_streaming_too(monkeypatch):
    seen = await _run(monkeypatch, _chat(ANA, says=BEN, name="벤", streamer=None))
    assert list(seen.values()) == [_is(ANA, "me@login.example", "ana")]


@pytest.mark.parametrize("token", ["", "not-a-token", _token(ANA, exp=1)])
async def test_a_chat_with_an_unconfirmed_login_acts_as_nobody(monkeypatch, token):
    seen = await _run(monkeypatch, _chat("", says=BEN, name="벤", token=token))
    assert list(seen.values()) == [_is("", "", "")]


@pytest.mark.parametrize("assignee", [AGENT, f"{AGENT},{BEN}"])
async def test_a_step_run_keeps_its_assignee(monkeypatch, assignee):
    step = _Step(assignee, users=[{"id": BEN, "name": "벤", "email": "ben@x"}, {"id": AGENT, "name": "담당", "email": "agent@x"}])
    seen = await _run(monkeypatch, step)
    assert list(seen.values()) == [{
        "id": assignee, "email": "agent@x", "name": "담당", "skill_owner": assignee,
        "viewer": CaseViewer(own_case_id="case-1"), "person": {}, "token": False,
    }]


# ---- 일을 하는 도구 ----


async def test_a_process_started_in_a_chat_is_started_by_that_person(monkeypatch):
    posted = []

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, json=None, headers=None):
            posted.append(json["input"])
            return types.SimpleNamespace(status_code=200, content=b"{}", json=lambda: {}, text="{}")

    import httpx

    seen = await _run(monkeypatch, _chat(ANA, says=BEN, name="벤"))
    who = next(iter(seen.values()))
    monkeypatch.setattr(httpx, "Client", _Client)
    monkeypatch.setattr(bpm, "_definition_of", lambda *_a: None)
    monkeypatch.setattr(bpm, "_recent_start", lambda *_a: None)
    bpm.set_tenant_id("t1")
    bpm.set_user_context({"user_id": who["id"], "user_email": who["email"], "user_name": who["name"]})
    args = {"process_definition_id": "p", "activity_id": "a", "form_key": "f", "form_values": {}}
    json.loads(bpm.execute_process.invoke(args))
    assert [(p["user_id"], p["email"], p["username"]) for p in posted] == [(ANA, "me@login.example", "ana")]

    bpm.set_user_context({"user_id": "", "user_email": "", "user_name": ""})
    assert "error" in json.loads(bpm.execute_process.invoke(args)) and len(posted) == 1


def _remote(props, required=()):
    from langchain_core.tools import StructuredTool

    got = []

    async def call(runtime=None, **arguments):
        got.append(arguments)
        return "ok", None

    schema = {"type": "object", "properties": {k: {"type": "string"} for k in props}, "required": list(required)}
    return StructuredTool(name="execute_process", description="d", args_schema=schema, coroutine=call,
                          response_format="content_and_artifact"), got


async def test_a_tool_server_gets_the_person_from_the_system():
    person = {"user_uid": ANA, "user_email": "me@login.example", "username": ""}
    tool, got = _remote(("user_jwt", "user_uid", "user_email", "username", "form"), ("user_uid", "form"))
    ours = mcp_mod.inject_user_credentials(tool, "jwt", person)
    assert set(ours.args_schema["properties"]) == {"form"} and ours.args_schema["required"] == ["form"]
    await ours.ainvoke({"form": "x", "user_uid": BEN, "username": "벤"})
    assert got == [{"form": "x", "user_jwt": "jwt", "user_uid": ANA, "user_email": "me@login.example"}]


async def test_other_tools_and_step_runs_keep_their_arguments():
    # 토큰을 받지 않는 도구의 메일은 다른 뜻일 수 있다(초대할 사람 등)
    invite, _ = _remote(("user_email",))
    assert mcp_mod.inject_user_credentials(invite, "jwt", {"user_uid": ANA, "user_email": "a@x"}) is invite
    tool, got = _remote(("user_jwt", "user_uid"))
    await mcp_mod.inject_user_credentials(tool, "jwt", {}).ainvoke({"user_uid": AGENT})
    assert got == [{"user_uid": AGENT, "user_jwt": "jwt"}]


# --- 스킬 파일의 커밋 작성자 · 병합 요청의 요청자 ----------------------------------------------------------------


@pytest.mark.parametrize("member, name, email", [
    ({"username": "아나", "email": "ana@example.com"}, "아나", "ana@example.com"),
    ({"username": "", "email": "ana@example.com"}, "ana@example.com", "ana@example.com"),
    ({}, "", ""),
])
@pytest.mark.parametrize("method, path, git_call", [
    ("POST", "/skills/s1/commit", "update_file"),
    ("DELETE", "/skills/s1/files/SKILL.md", "delete_file"),
])
def test_the_requester_of_a_skill_change_is_the_login(monkeypatch, method, path, git_call, member, name, email):
    from unittest.mock import MagicMock

    from conftest import TEST_USER_ID
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from core import identity
    from core.api import skills_router

    git = MagicMock(username="owner")
    git.detect_default_branch.return_value = "main"
    git.list_branches.return_value = [{"name": "main"}]
    git.create_pull_request.return_value = {"number": 1, "html_url": "http://git/1"}
    git.update_file.return_value = git.delete_file.return_value = {"sha": "c"}
    git.get_repo_html_url.return_value = "http://git"
    recorded, asked = [], []
    monkeypatch.setattr(skills_router, "_get_provider", lambda _t: git)
    monkeypatch.setattr(skills_router, "_record_resource_pr_sync", lambda **k: (recorded.append(k), ""))
    monkeypatch.setattr(identity, "_member", lambda *a: asked.append(a) or member)

    answer = TestClient(Starlette(routes=skills_router.routes)).request(method, path, json={
        "tenant_id": "t1", "file_path": "SKILL.md", "content": "x", "requester_id": "someone-else",
        "requester_name": "다른 이름", "author_name": "다른 이름", "author_email": "other@example.com",
    })

    assert answer.status_code == 200 and answer.json()["pr_recorded"] is True
    assert asked == [("t1", TEST_USER_ID)]
    assert (recorded[0]["requester_id"], recorded[0]["requester_name"]) == (TEST_USER_ID, name)
    assert getattr(git, git_call).call_args.args[-2:] == (name or None, email or None)
