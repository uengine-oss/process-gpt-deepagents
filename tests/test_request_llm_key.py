"""요청한 사람의 모델 열쇠(머리 X-LLM-Key · X-LLM-Tags — core/llm/request_key.py).

모델 서비스 · 도구 서버 · 추적 서버는 이 시험이 띄운 로컬 HTTP 서버다. 열쇠는 모두 시험용으로 지어낸 값이다.
"""

import asyncio
import hashlib
import json
import logging
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import openai
import pytest

from core.llm.model import _build_model
from core.llm.model_ticket import reset_request_model, set_request_model
from core.llm.request_key import (
    BudgetExceededError, KeyNotUsableError, KeyRefusedError, LLMKeyMiddleware, ModelNotAllowedError, RequestKeyChatOpenAI,
    request_header_tags, request_llm_key,
)
from core.llm.usage_tags import labels_from_metadata, merge_labels

SERVER = "sk-server-0000000000000000"
KIM = "sk-pgpt-" + "Kim_" * 10
LEE = "sk-pgpt-" + "Lee-" * 10
HASH = hashlib.sha256(KIM.encode()).hexdigest()
OVER = {"error": {"message": f"ExceededBudget: User=u-1 in Team=pgpt-acme over budget. Key={HASH}", "type": "budget_exceeded", "code": "400"}}


def leaks(text) -> list[str]:
    """글에 남은 열쇠의 자취 — 값 · 해시 · 가린 꼴의 끝 네 글자. 실패해도 값을 찍지 않게 이름만 돌려준다."""
    text = text if isinstance(text, str) else str(text)
    return [n for n, v in (("kim", KIM), ("lee", LEE), ("hash", HASH), ("masked", "sk-...")) if v in text]


@contextmanager
def serve(answer):
    """answer(path, headers, body) → (상태, JSON 또는 SSE 줄 목록, 더할 머리)."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def _do(self):
            raw = self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.append({"path": self.path, "headers": dict(self.headers.items()), "raw": raw.decode("utf-8", "ignore")})
            status, out, *more = answer(self.path, self.headers, raw)
            sse = isinstance(out, list)
            data = ("".join(f"data: {json.dumps(c)}\n\n" for c in out) + "data: [DONE]\n\n" if sse else json.dumps(out)).encode()
            self.send_response(status)
            self.send_header("content-type", "text/event-stream" if sse else "application/json")
            self.send_header("content-length", str(len(data)))
            for k, v in (more[0] if more else {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PATCH = _do

        def log_message(self, *_a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}", seen
    finally:
        srv.shutdown()
        srv.server_close()


def says(body, text="", call=None):
    """chat/completions 의 답 — 요청이 stream 이면 SSE 로."""
    msg = {"role": "assistant", "content": text}
    if call:
        msg["tool_calls"] = [{"index": 0, "id": f"c-{call[0]}", "type": "function",
                              "function": {"name": call[0], "arguments": json.dumps(call[1])}}]
    base = {"id": "x", "created": 1, "model": body["model"]}
    end = "tool_calls" if call else "stop"
    if body.get("stream"):
        return 200, [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": msg, "finish_reason": None}]},
                     {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": end}]}]
    return 200, {**base, "object": "chat.completion", "choices": [{"index": 0, "message": msg, "finish_reason": end}]}


def bearer(seen):
    return [{f"Bearer {SERVER}": "server", f"Bearer {KIM}": "kim", f"Bearer {LEE}": "lee"}.get(s["headers"].get("Authorization"), "?")
            for s in seen]


@pytest.fixture
def proxy(monkeypatch):
    """LiteLLM 자리의 서버. `box["answer"]` 로 답을 바꾼다."""
    box = {"answer": lambda body: says(body, "ok")}
    with serve(lambda _p, _h, raw: box["answer"](json.loads(raw))) as (url, seen):
        monkeypatch.setenv("LLM_PROXY_URL", f"{url}/v1")
        monkeypatch.setenv("LLM_PROXY_API_KEY", SERVER)
        monkeypatch.setenv("LLM_MODEL", "low")
        for name in ("LLM_USE_RESPONSES_API", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
            monkeypatch.delenv(name, raising=False)
        box["seen"] = seen
        yield box


async def under(fn, headers):
    """이 머리로 온 요청 안에서 fn 을 돌린다(실제 미들웨어를 지난다)."""
    out = {}

    async def app(scope, receive, send):
        out["value"] = await fn()

    sent = []

    async def send(m):
        sent.append(m)

    await LLMKeyMiddleware(app)({"type": "http", "path": "/chat/stream", "headers": [(k.lower().encode(), v.encode()) for k, v in headers]}, None, send)
    return out.get("value"), sent


# --- 머리 읽기 ----------------------------------------------------------------


@pytest.mark.parametrize("headers", [
    [("X-LLM-Key", "")],
    [("X-LLM-Key", f"{KIM}\n")],
    [("X-LLM-Key", f"{KIM}\r\nX-Other: 1")],
    [("X-LLM-Key", f" {KIM}")],
    [("X-LLM-Key", f"Bearer {KIM}")],
    [("X-LLM-Key", "sk-short")],
    [("X-LLM-Key", "sk-" + "a" * 257)],
    [("X-LLM-Key", "sk-열쇠열쇠열쇠열쇠열쇠열쇠")],
    [("X-LLM-Key", KIM), ("X-LLM-Key", LEE)],
])
async def test_a_key_of_another_shape_is_refused_before_any_work(headers, caplog):
    caplog.set_level(logging.DEBUG)
    ran = []

    async def work():
        ran.append(1)

    _, sent = await under(work, headers)
    assert ran == [] and sent[0]["status"] == 400
    assert json.loads(sent[1]["body"]) == {"error": "invalid X-LLM-Key", "code": "invalid_llm_key"}
    assert leaks(caplog.text) == []


async def test_the_key_lives_only_in_its_request():
    async def look():
        return request_llm_key(), request_header_tags()

    (key, tags), _ = await under(look, [("X-LLM-Key", KIM), ("X-LLM-Tags", "feature:chat,user:u-1,pool:extra,이상한 값,x:1")])
    assert key.get_secret_value() == KIM and leaks(repr(key)) == []
    assert tags == ("feature:chat", "user:u-1", "pool:extra")
    assert await look() == (None, ())
    assert (await under(look, []))[0] == (None, ())


def test_header_and_body_tags_become_one_list():
    body = labels_from_metadata({"llm_tags": ["feature:chat", "user:u-1", "run:r-1"]})
    assert merge_labels(("feature:chat", "user:u-1", "pool:extra"), body) == ("feature:chat", "user:u-1", "pool:extra", "run:r-1")
    head = tuple(f"project:p{i}" for i in range(6))
    assert merge_labels(head, ("run:a", "run:b", "run:c")) == (*head, "run:a", "run:b")


# --- 어느 열쇠로 어디로 나가나 --------------------------------------------------


async def test_the_model_is_called_with_the_key_of_the_request(proxy):
    async def ask():
        return (await _build_model().ainvoke("hi")).content

    assert (await under(ask, [("X-LLM-Key", KIM)]))[0] == "ok"
    await under(ask, [])
    assert bearer(proxy["seen"]) == ["kim", "server"]


async def test_a_raised_model_goes_with_the_same_key(proxy):
    async def ask():
        token = set_request_model("high")
        try:
            await _build_model().ainvoke("hi")
        finally:
            reset_request_model(token)

    await under(ask, [("X-LLM-Key", KIM)])
    assert bearer(proxy["seen"]) == ["kim"] and json.loads(proxy["seen"][0]["raw"])["model"] == "high"


async def test_without_a_proxy_the_key_goes_nowhere(monkeypatch):
    monkeypatch.delenv("LLM_PROXY_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", SERVER)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SERVER)

    async def build():
        with pytest.raises(KeyNotUsableError):
            _build_model()
        return True

    assert (await under(build, [("X-LLM-Key", KIM)]))[0] is True


async def test_a_redirect_to_another_address_does_not_carry_the_key(proxy):
    with serve(lambda _p, _h, raw: says(json.loads(raw), "ok")) as (other, seen):
        proxy["answer"] = lambda _b: (307, {}, {"location": f"{other}/v1/chat/completions"})

        async def ask():
            await _build_model().ainvoke("hi")

        await under(ask, [("X-LLM-Key", KIM)])
    assert bearer(proxy["seen"]) == ["kim"]
    assert len(seen) == 1 and leaks(json.dumps(seen)) == []


async def test_requests_do_not_mix_even_in_threads_and_background_tasks(proxy):
    """동시에 도는 요청들이 하위 작업 · 스레드 · 요청이 끝난 뒤에도 도는 배경 작업에서 저마다의 열쇠로 부른다."""
    later = []

    def of(name):
        async def ask(where):
            await asyncio.sleep(0.01)
            await _build_model().ainvoke(f"{name}/{where}")

        async def work():
            later.append(asyncio.create_task(ask("background")))
            await asyncio.gather(
                asyncio.create_task(ask("task")),
                asyncio.to_thread(lambda: _build_model().invoke(f"{name}/thread")),
            )
        return work

    headers = {"kim": [("X-LLM-Key", KIM)], "lee": [("X-LLM-Key", LEE)], "server": []}
    await asyncio.gather(*(asyncio.create_task(under(of(n), h)) for _ in range(5) for n, h in headers.items()))
    await asyncio.gather(*later)
    said = [json.loads(s["raw"])["messages"][0]["content"] for s in proxy["seen"]]
    assert len(said) == 45
    assert [s.split("/")[0] for s in said] == bearer(proxy["seen"])


# --- 실제 에이전트 그래프 -------------------------------------------------------


@contextmanager
def agent_world(proxy):
    """루트 → 서브에이전트 → 도구 서버로 이어지는 deep agent, 그리고 LangSmith 자리의 서버."""
    from deepagents import create_deep_agent
    from langchain_core.tools import tool
    from langgraph.checkpoint.memory import InMemorySaver
    from langsmith import Client, tracing_context

    from core.agents.tool_retry import build_tool_retry_middleware

    with serve(lambda *_: (200, {"found": 1})) as (tools, tool_seen), serve(lambda *_: (200, {})) as (smith, traced):
        @tool
        async def look_up(q: str) -> str:
            """찾는다."""
            async with httpx.AsyncClient() as c:
                return (await c.get(f"{tools}/find", params={"q": q})).text

        saver = InMemorySaver()

        async def run(thread="t-1", said="시작"):
            graph = create_deep_agent(
                model=_build_model(), checkpointer=saver, middleware=[build_tool_retry_middleware()],
                subagents=[{"name": "helper", "description": "찾는 일", "system_prompt": "SUB", "tools": [look_up]}],
            )
            client = Client(api_url=smith, api_key="x", auto_batch_tracing=False)
            with tracing_context(enabled=True, client=client):
                final = None
                async for _ns, kind, data in graph.astream(
                    {"messages": [{"role": "user", "content": said}]}, {"configurable": {"thread_id": thread}},
                    stream_mode=["messages", "values"], subgraphs=True,
                ):
                    if kind == "values" and not _ns:
                        final = data
                return final["messages"][-1].content

        yield {"run": run, "saver": saver, "tools": tool_seen, "traced": traced}


def is_sub(body):
    return "SUB" in json.dumps(body["messages"][0])


def script(body):
    done = any(m["role"] == "tool" for m in body["messages"])
    if is_sub(body):
        return says(body, "찾음") if done else says(body, call=("look_up", {"q": "a"}))
    return says(body, "끝") if done else says(body, call=("task", {"description": "찾아 줘", "subagent_type": "helper"}))


async def test_subagents_use_the_key_and_it_is_left_nowhere(proxy, caplog):
    caplog.set_level(logging.DEBUG)
    proxy["answer"] = script
    with agent_world(proxy) as w:
        answer, _ = await under(w["run"], [("X-LLM-Key", KIM), ("X-LLM-Tags", "user:u-1")])
        assert answer == "끝"
        assert bearer(proxy["seen"]) == ["kim"] * 4  # 루트 둘, 서브에이전트 둘
        assert len(w["tools"]) == 1 and leaks(json.dumps(w["tools"])) == []
        assert len(w["traced"]) > 5 and leaks(json.dumps(w["traced"])) == []
        assert leaks(repr(w["saver"].storage) + repr(w["saver"].writes) + repr(w["saver"].blobs)) == []
        # 같은 대화를 다음 요청이 이으면 그 요청의 열쇠로 돈다
        await under(lambda: w["run"](said="이어서"), [("X-LLM-Key", LEE)])
        await under(lambda: w["run"](said="또"), [])
    assert bearer(proxy["seen"])[4:] == ["lee", "server"]
    assert leaks(caplog.text) == []


@pytest.mark.parametrize("where", ["root", "sub"])
async def test_a_spent_limit_ends_the_run_without_the_server_key(proxy, caplog, where):
    caplog.set_level(logging.DEBUG)

    def answer(body):
        spent = any(m["role"] == "tool" for m in body["messages"]) and is_sub(body) is (where == "sub")
        return (400, OVER) if spent else script(body)

    proxy["answer"] = answer
    with agent_world(proxy) as w:
        async def run():
            with pytest.raises(BudgetExceededError) as e:
                await w["run"]()
            logging.getLogger("test").error("실패", exc_info=e.value)
            return e.value

        err, _ = await under(run, [("X-LLM-Key", KIM)])
        assert err.__cause__ is None and err.__context__ is None
        # 서브에이전트에서 닿아도 그 일을 다시 시키지 않는다
        assert bearer(proxy["seen"]) == ["kim"] * (3 if where == "sub" else 4)
        assert len(w["tools"]) == 1
        assert leaks(json.dumps(w["traced"])) == []
        kept = repr(w["saver"].storage) + repr(w["saver"].writes) + repr(w["saver"].blobs)
        assert "BudgetExceededError" in kept and leaks(kept) == []
    assert leaks(caplog.text) == []


# --- 오류 ----------------------------------------------------------------------


def refusal(status, message, kind=None, code=None):
    return status, {"error": {"message": message, "type": kind, "code": code or str(status)}}


@pytest.mark.parametrize("answer, kind", [
    ((400, OVER), BudgetExceededError),
    ((429, OVER), BudgetExceededError),
    (refusal(401, f"Authentication Error, Invalid proxy server token passed. Received API Key = sk-...im_, Key Hash (Token) ={HASH}",
             "token_not_found_in_db"), KeyRefusedError),
    (refusal(401, "key not allowed to access model. This key can only access models=['low']", "key_model_access_denied"), ModelNotAllowedError),
    (refusal(403, "team not allowed to access model", "team_model_access_denied"), ModelNotAllowedError),
    (refusal(429, f"Rate limit exceeded for api_key: {HASH}. Limit type: requests"), openai.RateLimitError),
    (refusal(400, f"This model's maximum context length is 10. {KIM}", code="context_length_exceeded"), openai.BadRequestError),
    (refusal(401, "글에 key_model_access_denied 가 있어도 종류로만 본다", "auth_error"), KeyRefusedError),
    (refusal(400, f"messages: budget_exceeded 라는 낱말을 설명해 줘 {KIM}"), openai.BadRequestError),
    (refusal(500, f"Internal server error {HASH}"), openai.InternalServerError),
])
@pytest.mark.parametrize("how", ["invoke", "stream", "ainvoke", "astream"])
async def test_refusals_are_told_apart_and_carry_no_key(proxy, monkeypatch, answer, kind, how):
    import traceback

    monkeypatch.setattr("openai._base_client.BaseClient._calculate_retry_timeout", lambda *_a, **_k: 0)
    proxy["answer"] = lambda _b: answer

    async def ask():
        m = _build_model()
        assert isinstance(m, RequestKeyChatOpenAI)
        with pytest.raises(kind) as e:
            if how == "invoke":
                m.invoke("hi")
            elif how == "ainvoke":
                await m.ainvoke("hi")
            elif how == "stream":
                list(m.stream("hi"))
            else:
                [c async for c in m.astream("hi")]
        return e.value

    err, _ = await under(ask, [("X-LLM-Key", KIM)])
    assert leaks("".join(traceback.format_exception(err)) + repr(err) + repr(getattr(err, "body", ""))) == []
    assert set(bearer(proxy["seen"])) == {"kim"}


@pytest.mark.parametrize("stream", [False, True])
async def test_the_responses_path_is_the_same(proxy, monkeypatch, stream):
    monkeypatch.setenv("LLM_USE_RESPONSES_API", "true")
    proxy["answer"] = lambda _b: (400, OVER)

    async def ask():
        with pytest.raises(BudgetExceededError):
            m = _build_model()
            [c async for c in m.astream("hi")] if stream else await m.ainvoke("hi")

    await under(ask, [("X-LLM-Key", KIM)])
    assert bearer(proxy["seen"]) == ["kim"] and proxy["seen"][0]["path"] == "/v1/responses"


async def test_too_long_is_still_known_as_too_long(proxy):
    """대화를 줄이는 미들웨어가 알아보는 오류의 종류는 그대로다."""
    from langchain_core.exceptions import ContextOverflowError

    proxy["answer"] = lambda _b: refusal(400, "context_length_exceeded", code="context_length_exceeded")

    async def ask():
        with pytest.raises(ContextOverflowError):
            await _build_model().ainvoke("hi")
        return True

    assert (await under(ask, [("X-LLM-Key", KIM)]))[0]


async def test_choosing_a_team_uses_the_key_and_does_not_go_on_past_a_limit(proxy, monkeypatch):
    from core.agents import team

    async def directory(_t):
        return []

    monkeypatch.setattr(team, "auto_team_enabled", lambda: True)
    monkeypatch.setattr(team, "load_agent_directory", directory)
    monkeypatch.setattr(team, "team_candidates", lambda _d: [{"id": "a", "username": "a", "goal": "g"}])
    proxy["answer"] = lambda _b: (400, OVER)

    async def choose():
        with pytest.raises(BudgetExceededError):
            await team.choose_team(tenant_id="acme", activity_name="n", instruction="i")

    await under(choose, [("X-LLM-Key", KIM)])
    assert bearer(proxy["seen"]) == ["kim"]


@pytest.mark.parametrize("spent", [False, True])
async def test_repairing_a_process_definition_uses_the_key(proxy, tmp_path, monkeypatch, spent):
    """턴 끝에 프로세스 정의를 고치는 호출도 그 사람의 열쇠와 꼬리표로 나가고, 한도에 닿으면 삼키지 않는다."""
    from core.llm.usage_tags import reset_llm_labels, set_llm_labels
    from core.skills import tools
    from tests.test_process_generation_validation import _valid_definition

    good = _valid_definition()
    broken = {**good, "elements": [e for e in good["elements"] if e["elementType"] != "Sequence"]}
    path = tmp_path / "process-definition.json"
    path.write_text(json.dumps(broken), encoding="utf-8")
    monkeypatch.setattr(tools, "_resolve_ws_path", lambda _p: path)
    proxy["answer"] = lambda body: (400, OVER) if spent else says(body, json.dumps(good))

    async def repair():
        token = set_llm_labels(("feature:chat", "user:u-1"))
        try:
            return json.loads(await asyncio.to_thread(tools.validate_process_definition.invoke, {"path": str(path)}))
        finally:
            reset_llm_labels(token)

    async def ends():
        with pytest.raises(BudgetExceededError):
            await repair()

    out, _ = await under(ends if spent else repair, [("X-LLM-Key", KIM)])
    assert spent or (out["repaired"] is True and out["iterations"] >= 1)
    assert proxy["seen"] and set(bearer(proxy["seen"])) == {"kim"}
    assert proxy["seen"][0]["headers"]["x-litellm-tags"] == "feature:chat,user:u-1"


async def test_other_paths_do_not_read_the_key():
    seen = []

    async def app(_s, _r, _send):
        seen.append(request_llm_key())

    await LLMKeyMiddleware(app)({"type": "http", "path": "/skills/x", "headers": [(b"x-llm-key", KIM.encode())]}, None, None)
    assert seen == [None]


async def test_a_subagent_with_its_own_model_uses_the_model_of_the_request():
    from core.agents.subagents import _build_subagents

    async def build():
        return (await _build_subagents([{"username": "a", "model": "openai:other"}]))[0][0]

    assert "model" not in (await under(build, [("X-LLM-Key", KIM)]))[0]
    assert (await under(build, []))[0]["model"] == "openai:other"


# --- 서버 ----------------------------------------------------------------------


async def test_the_chat_request_carries_the_key_to_the_run(proxy, monkeypatch, caplog):
    """실제 앱(server.build_app)과 SDK 의 채팅 경로 — 실행은 다른 task 에서 돌고, 스트림의 오류에 까닭의 이름이 있다."""
    import server
    from processgpt_agent_sdk import ProcessGPTAgentServer, chat_mode, processgpt_agent_framework as fw

    caplog.set_level(logging.DEBUG)

    class Executor:
        async def execute(self, context, queue):
            assert leaks(str(context.get_context_data())) == []
            await _build_model().ainvoke(context.get_user_input())

        async def cancel(self, *_a):
            pass

    async def nothing(*_a, **_k):
        return None

    monkeypatch.setattr(fw, "initialize_db", lambda: None)
    monkeypatch.setattr(chat_mode.ChatRequestContext, "prepare_context", nothing)
    app = server.build_app(ProcessGPTAgentServer(agent_executor=Executor(), agent_type="t", tenant_auth=False))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        async def chat(n, headers):
            return await c.post("/chat/stream", json={"message": n, "conversation_id": f"c-{n}"}, headers=headers)

        names = {"kim": {"X-LLM-Key": KIM}, "lee": {"X-LLM-Key": LEE}, "server": {}}
        res = await asyncio.gather(*(chat(n, h) for n, h in names.items()))
        assert [r.status_code for r in res] == [200, 200, 200]
        said = [json.loads(s["raw"])["messages"][0]["content"] for s in proxy["seen"]]
        assert sorted(said) == ["kim", "lee", "server"] and said == bearer(proxy["seen"])

        proxy["answer"] = lambda _b: (400, OVER)
        over = (await chat("kim", names["kim"])).text
        assert "BudgetExceededError: quota_exceeded" in over and leaks(over) == []
        assert (await chat("kim", {"X-LLM-Key": "no"})).status_code == 400
    assert leaks(caplog.text) == []


async def test_the_executor_tells_the_reason_and_keeps_the_work(monkeypatch):
    """한도로 끝난 채팅: 오류 사건에 code 가 있고, 그때까지의 답은 저장되고, 작업 폴더를 올린다. 다른 오류는 전과 같다."""
    import executor
    from processgpt_agent_sdk.chat_mode import ChatRequest, ChatRequestContext

    async def nothing(*_a, **_k):
        return None

    sent, kept, synced = [], [], []

    class Streamer:
        async def send_json(self, p):
            sent.append(p)

        async def send_text(self, _t):
            pass

    class Queue:
        async def enqueue_event(self, _e):
            pass

    class Graph:
        def __init__(self, err):
            self.err = err

        async def aget_state(self, *_a, **_k):
            return None

        async def astream(self, *_a, **_k):
            from langchain_core.messages import AIMessageChunk

            yield (), "messages", (AIMessageChunk(content="여기까지 했어요", id="m"), {})
            raise self.err

    async def persist(_c, **k):
        kept.append(k)

    async def sync(*a, **_k):
        synced.append(a[1])

    # DB 는 닿지 않는 주소다(conftest) — 되물으며 쉬는 시간만 없앤다
    monkeypatch.setattr("postgrest._sync.request_builder.time.sleep", lambda _s: None)
    monkeypatch.setattr(executor, "seed_local_system_skills", lambda: None)
    monkeypatch.setattr(executor, "prefetch_git_skills", nothing)
    monkeypatch.setattr(executor, "_persist_chat_error_message", persist)
    monkeypatch.setattr(executor, "_sync_room_workspace", sync)

    async def run(err):
        async def build(*_a, **_k):
            return Graph(err), [], []

        monkeypatch.setattr(executor, "build_agent", build)
        ctx = ChatRequestContext(ChatRequest(message="hi", conversation_id="c-1", tenant_id="acme", user_uid="u-1"), streamer=Streamer())
        await executor.DeepAgentExecutor().execute(ctx, Queue())
        return [p for p in sent if p.get("type") == "error"].pop()

    event = await run(BudgetExceededError())
    assert event["code"] == "quota_exceeded" and "BudgetExceededError" in event["error"]
    assert kept[-1]["partial_text"] == "여기까지 했어요" and synced == ["c-1"]
    event = await run(RuntimeError("다른 까닭"))
    assert "code" not in event and synced == ["c-1"]

    # 에이전트를 만들 때 끝나도(모델 프록시가 없는 서버) 같은 꼴로 알리고 저장한다
    async def refuse(*_a, **_k):
        raise KeyNotUsableError()

    monkeypatch.setattr(executor, "build_agent", refuse)
    ctx = ChatRequestContext(ChatRequest(message="hi", conversation_id="c-2", tenant_id="acme", user_uid="u-1"), streamer=Streamer())
    await executor.DeepAgentExecutor().execute(ctx, Queue())
    assert sent[-1]["type"] == "error" and sent[-1]["code"] == "llm_key_refused"
    assert "KeyNotUsableError" in kept[-1]["error_text"]
