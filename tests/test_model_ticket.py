"""요청 하나에만 다른 모델을 쓰게 하는 서명된 표(metadata.model_ticket — core/llm/model_ticket.py)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json

import pytest

from core.llm.model_ticket import (
    ModelTicketError, model_from_metadata, request_model, reset_request_model, set_request_model,
)

SECRET = "test-secret-" + "x" * 32
WHO = {"user": "u-1", "tenant": "acme", "conv": "c-1"}
NOW = 1_800_000_000


def ticket(secret=SECRET, **over):
    claims = {"v": 1, "model": "high", **WHO, "exp": NOW + 300, **over}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    sig = base64.urlsafe_b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return {"model_ticket": f"{body}.{sig}"}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("MODEL_TICKET_SECRET", SECRET)
    monkeypatch.setenv("MODEL_ALLOW_LIST", "mid, high,mid")


def test_no_ticket_is_the_default_model(on):
    assert model_from_metadata({}, **WHO, now=NOW) == ""
    assert model_from_metadata(None, **WHO, now=NOW) == ""


def test_a_good_ticket(on):
    assert model_from_metadata(ticket(), **WHO, now=NOW) == "high"


def test_the_ticket_lite_makes(on):
    # Lite server/lib/raise/ticket.js 가 같은 값으로 만든 표(두 저장소의 약속 — Lite 쪽 시험도 같은 글자를 본다)
    made = ("eyJ2IjoxLCJtb2RlbCI6ImhpZ2giLCJ1c2VyIjoidS0xIiwidGVuYW50IjoiYWNtZSIsImNvbnYiOiJjLTEiLCJleHAiOjE4MDAwMDAzMDB9"
            ".%s")
    body = made.split(".")[0]
    sig = base64.urlsafe_b64encode(hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    assert model_from_metadata({"model_ticket": made % sig}, **WHO, now=NOW) == "high"


@pytest.mark.parametrize(("meta", "reason"), [
    (ticket(secret="y" * 40), "bad signature"),
    (ticket(exp=NOW), "expired"),
    (ticket(exp=True), "expired"),
    (ticket(user="u-2"), "other user"),
    (ticket(tenant="other"), "other tenant"),
    (ticket(conv="c-2"), "other conv"),
    (ticket(model="secret-model"), "model not allowed"),
    (ticket(model=["high"]), "model not allowed"),
    (ticket(v=2), "malformed"),
    ({"model_ticket": "a.b.c"}, "malformed"),
    ({"model_ticket": "!!.??"}, "bad signature"),
    ({"model_ticket": {"model": "high"}}, "malformed"),
    ({"model_ticket": ""}, "malformed"),
])
def test_a_bad_ticket_is_refused_never_the_default(on, meta, reason):
    with pytest.raises(ModelTicketError) as e:
        model_from_metadata(meta, **WHO, now=NOW)
    assert e.value.reason == reason


@pytest.mark.parametrize("env", [{}, {"MODEL_TICKET_SECRET": SECRET}, {"MODEL_ALLOW_LIST": "high"},
                                 {"MODEL_TICKET_SECRET": "short", "MODEL_ALLOW_LIST": "high"}])
def test_off_unless_both_are_set(monkeypatch, env):
    for k in ("MODEL_TICKET_SECRET", "MODEL_ALLOW_LIST"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert model_from_metadata({}, **WHO, now=NOW) == ""
    with pytest.raises(ModelTicketError) as e:
        model_from_metadata(ticket(), **WHO, now=NOW)
    assert e.value.reason == "not configured"


@pytest.mark.asyncio
async def test_common_list_says_whether_tickets_are_read(monkeypatch):
    from core.api.mcp_router import get_common_mcp_servers

    monkeypatch.delenv("MODEL_TICKET_SECRET", raising=False)
    off = json.loads((await get_common_mcp_servers(None)).body)
    assert "model_ticket" not in off["capabilities"] and "models" not in off
    monkeypatch.setenv("MODEL_TICKET_SECRET", SECRET)
    monkeypatch.setenv("MODEL_ALLOW_LIST", "mid,high")
    monkeypatch.setenv("LLM_MODEL", "low")
    res = json.loads((await get_common_mcp_servers(None)).body)
    assert "model_ticket" in res["capabilities"]
    assert res["models"] == {"current": "low", "allowed": ["mid", "high"]}
    assert SECRET not in json.dumps(res)


def test_the_request_model_is_built_and_only_for_it(monkeypatch):
    from core.llm import model as model_mod

    monkeypatch.setenv("LLM_PROXY_URL", "http://litellm-proxy:4000/v1")
    monkeypatch.setenv("LLM_PROXY_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "low")
    monkeypatch.setenv("LLM_USE_RESPONSES_API", "true")
    monkeypatch.setenv("MODEL_RESPONSES_LIST", "high")
    assert model_mod._build_model().model_name == "low"
    for name, responses in (("high", True), ("mid", None)):
        token = set_request_model(name)
        try:
            m = model_mod._build_model()
            assert m.model_name == name and m.use_responses_api is responses
        finally:
            reset_request_model(token)
    m = model_mod._build_model()
    assert m.model_name == "low" and m.use_responses_api is True


@pytest.mark.asyncio
async def test_requests_do_not_share_the_model():
    async def one(name):
        set_request_model(name)
        await asyncio.sleep(0.01)
        # 하위 작업(서브에이전트)도 같은 값을 읽는다
        return await asyncio.create_task(child())

    async def child():
        return request_model()

    assert await asyncio.gather(*(asyncio.create_task(one(n)) for n in ("high", "", "mid"))) == ["high", "", "mid"]


@pytest.mark.asyncio
async def test_tool_start_says_read_only_only_when_the_tool_does():
    from core.chat.callbacks import ToolTrackingCallback

    sent = []

    class S:
        async def send_json(self, p):
            sent.append(p)

    cb = ToolTrackingCallback(streamer=S(), push_ctx=lambda p: None)
    for i, md in enumerate(({"readOnlyHint": True}, {"readOnlyHint": False}, {"readOnlyHint": None}, None)):
        await cb.on_tool_start({"name": f"t{i}"}, "{}", run_id=i, metadata=md)
    assert [p.get("read_only", "-") for p in sent] == [True, False, "-", "-"]


@pytest.mark.asyncio
async def test_the_executor_reads_the_ticket_of_the_chat_request(on, monkeypatch):
    """채팅 요청 그대로(SDK ChatRequestContext): 맞는 표면 그 모델로 이어 가고, 남의 표면 아무 일도 하기 전에 끝난다."""
    import time

    import executor
    from processgpt_agent_sdk.chat_mode import ChatRequest, ChatRequestContext

    async def nothing():
        return None

    class Reached(Exception):
        pass

    seen = []

    def reached(**_):
        seen.append(request_model())
        raise Reached

    monkeypatch.setattr(executor, "seed_local_system_skills", lambda: None)
    monkeypatch.setattr(executor, "prefetch_git_skills", nothing)
    monkeypatch.setattr(executor, "resolve_root_agent", reached)

    def ctx(metadata, user="u-1"):
        return ChatRequestContext(ChatRequest(message="hi", conversation_id="c-1", tenant_id="acme", user_uid=user, metadata=metadata))

    fresh = ticket(exp=time.time() + 300)
    for metadata, model in ((fresh, "high"), ({}, "")):
        with pytest.raises(Reached):
            await executor.DeepAgentExecutor().execute(ctx(metadata), None)
        assert seen.pop() == model
        assert request_model() == ""
    with pytest.raises(ModelTicketError):
        await executor.DeepAgentExecutor().execute(ctx(fresh, user="u-2"), None)
    assert seen == []
