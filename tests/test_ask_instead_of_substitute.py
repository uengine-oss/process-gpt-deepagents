"""요청대로 할 수 없을 때는 다른 것으로 대신하지 않고 사람에게 묻는다(Classic·Lite 공통).

Lite 는 계획 블록에 이 약속을 덧붙여 보냈고(실험: 막힌 에이전트가 18/18 이 도구로 물었다), Classic 은
아무것도 보내지 않는다. 그래서 규칙을 deepagents 자체에 둔다 — 묻는 법(context·options)은
`request_human_input` 설명에, 재시도 규칙의 마지막 문장은 도구 이름 없이 시스템 프롬프트에.

실제 `build_agent` 조립을 쓰고, 모델만 매 요청의 시스템 프롬프트와 바인딩된 도구 이름을 기록하는
가짜로 바꾼다.
"""

from __future__ import annotations

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

import core.agents.agent as agent_mod
from core.chat.hitl import ask_user
from core.skills import tool_catalog


# --- 1. 도구 설명 ----------------------------------------------------------------

def test_description_covers_departure_from_the_request():
    d = ask_user.description
    assert "요청받은 대로 할 수 없을 때도 이 도구로 묻는다" in d
    # 함께 받은 계획도 기준이다(Lite) — 계획이 없으면 요청 자체가 기준(Classic).
    assert "함께 받은 계획이 있으면 그 계획까지" in d
    for cause in ("찾는 자료가 없음", "파일이 열리지 않음", "권한이 없음", "필요한 도구가 없음"):
        assert cause in d
    # 「다른 방법」은 요청이 정한 방법을 바꾸는 것만 — 같은 결과를 내는 다른 도구는 묻지 않는다
    # (COMPLETE 워크아이템이 괜히 멈추지 않게).
    assert "요청이 정한 방법을 바꾸거나 요청과 다른 자료·결과물" in d
    assert "다른 방법·자료·결과물" not in d
    assert "다른 것으로 대신하지 말고" in d
    assert ("작은 다듬기(검색어 바꾸기, 단계 나누기·합치기, 같은 결과를 내는 다른 도구 쓰기)는 "
            "묻지 않고 해도 된다") in d


def test_skill_that_decides_the_situation_wins():
    """스킬이 그 상황을 정해 둔 경우(묻지 않기·건너뛰기·채팅으로 답하기)는 스킬을 따른다.

    bpmn 13-identified-process: 흐름 변경 요청은 request_human_input 없이 채팅으로 답한다.
    bpmn 12-deepagents-execution: 멈춤은 정확히 2곳. bsc: 도구가 없으면 그 단계를 건너뛴다.
    """
    d = ask_user.description
    rule = "로딩된 스킬이 그 상황의 처리(묻지 않기·건너뛰기·채팅으로 답하기)를 정해 두었으면 스킬을 따른다"
    assert rule in d
    # 막혀서 묻는 문단 안에 있다(다음 문단인 일반 options 규칙보다 앞).
    assert d.index("요청받은 대로 할 수 없을 때도") < d.index(rule) < d.index("정해진 선택지 중 고르게 하는 질문이면")


def test_departure_question_requires_context_and_options():
    d = ask_user.description
    assert "막혀서 물을 때는 context 에 무슨 일이 있었는지와 왜 요청대로 못 하는지" in d
    # options 가 없으면 Classic 채팅 패널은 승인/반려로 떨어져 길을 고를 수 없다.
    assert "options 에 고를 수 있는 길 2~3가지를 반드시 채운다" in d
    # 스키마에도 options 가 그대로 있다.
    assert "options" in ask_user.args


def test_skill_question_format_still_wins():
    """bpmn-process-generation 스킬처럼 질문 형식을 정한 스킬은 그 형식을 따른다 — 새 문장이 덮지 않는다."""
    d = ask_user.description
    rule = "로딩된 스킬(SKILL.md)이 question 텍스트 형식을 명시했다면 그 형식을 그대로 따른다"
    assert rule in d
    # 「단, …」 예외가 새 문장 뒤에 와서 새 문장까지 함께 걸린다.
    assert d.index(rule) > d.index("요청받은 대로 할 수 없을 때도")
    # 막혀서 물을 때의 options 규칙은 스킬이 형식을 정한 질문(초안 승인 = 승인/반려 + 자유 수정 패널)에
    # 번지지 않는다.
    exempt = ("막혀서 물을 때의 「options 2~3가지를 반드시 채운다」는 스킬이 question 형식을 정해 둔 질문"
              "(bpmn-process-generation-skill 의 초안 승인·후보 선택 등)에는 적용하지 않는다")
    assert exempt in d
    assert d.index(exempt) > d.index("options 에 고를 수 있는 길")


def test_choices_still_go_to_options():
    """일반 규칙(정해진 선택지 → options)은 그대로다 — bsc 진입 모드 같은 선택 질문의 options 를 빼지 않는다."""
    d = ask_user.description
    assert "정해진 선택지 중 고르게 하는 질문이면 options 파라미터를 채워라" in d
    # 예외는 막혀서 물을 때의 규칙에만 걸린다 — options 를 비우라는 일반 금지는 없다.
    assert "options 를 채우지 않는다" not in d
    assert "options 를 쓰라고 하지 않았으면" not in d


def test_description_does_not_fix_a_question_wording():
    """질문 문구를 정해 두면 같은 질문 억제(is_duplicate_hitl_request)에 정상 재질문이 걸린다."""
    d = ask_user.description
    assert "question 에는" not in d
    assert "?」" not in d and '?"' not in d


# --- 2. 재시도 규칙 -------------------------------------------------------------

def test_retry_rule_keeps_retrying_then_asks_without_substituting():
    r = agent_mod._MCP_RETRY_RULES
    assert "인자를 고쳐 즉시 다시 호출한다" in r
    assert "실패를 그대로 사용자에게 보고하고 멈추지 말 것" in r
    assert "요청을 요청받은 대로 할 수 없게 되면, 요청이 정한 방법을 바꾸거나 다른 자료·결과물로 대신하지 말고" in r
    assert "어떻게 할지 묻는다" in r
    # 같은 프롬프트가 묻는 도구 없는 DRAFT 에도 실린다 — 이름을 적지 않는다.
    assert "request_human_input" not in r
    for prompt in (agent_mod.DEFAULT_SYSTEM_PROMPT, agent_mod.CUSTOM_PROFILE_SYSTEM_PROMPT):
        assert r in prompt
        assert "request_human_input" not in prompt


# --- 실제 조립 -----------------------------------------------------------------

class _RecordingModel(BaseChatModel):
    """도구를 부르지 않고 바로 끝내며, 시스템 프롬프트와 바인딩된 도구 이름을 기록한다."""

    model_name: str = "scripted"
    bound: list = []
    seen_system: list = []
    seen_tools: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        self.bound = [getattr(t, "name", None) or t.get("name") or t["function"]["name"] for t in tools]
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.seen_system.append("\n".join(str(m.content) for m in messages if m.type == "system"))
        self.seen_tools.append(list(self.bound))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="끝"))])


@pytest.fixture
def env(tmp_path, monkeypatch):
    from deepagents.backends.filesystem import FilesystemBackend

    backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
    model = _RecordingModel(bound=[], seen_system=[], seen_tools=[])
    monkeypatch.setattr(agent_mod, "get_or_create_sandbox", lambda *a, **k: backend)
    monkeypatch.setattr(agent_mod, "_build_model", lambda: model)
    monkeypatch.setattr(tool_catalog, "load_skill_only_tools", lambda *_a, **_k: frozenset())
    monkeypatch.delenv("TODO_LIST_FOR_ALL_MODELS", raising=False)
    return model


async def _turn(model, *, agent_mode="", is_chat=True):
    graph, _, _ = await agent_mod.build_agent(
        tenant_id="t-ask-rule",
        checkpointer=InMemorySaver(),
        skill_sources=([], []),
        agent_mode=agent_mode,
        is_chat=is_chat,
    )
    await graph.ainvoke({"messages": [HumanMessage("안녕")]}, config={"configurable": {"thread_id": "t"}})
    return model.seen_system[-1], model.seen_tools[-1]


@pytest.mark.parametrize("agent_mode, is_chat", [("", True), ("COMPLETE", False)])
async def test_tool_and_rule_reach_the_model_when_asking_is_possible(env, agent_mode, is_chat):
    system, tools = await _turn(env, agent_mode=agent_mode, is_chat=is_chat)
    assert "request_human_input" in tools
    assert "사람에게 묻는 도구가 있으면 그 도구로 묻는다" in system


async def test_draft_prompt_names_no_missing_tool(env):
    """DRAFT 워크아이템에는 묻는 도구가 없다 — 프롬프트도 그 이름을 부르지 않는다."""
    system, tools = await _turn(env, agent_mode="DRAFT", is_chat=False)
    assert "request_human_input" not in tools
    assert "request_human_input" not in system
    # 규칙 자체(대신하지 않기)는 그대로 실린다.
    assert "요청이 정한 방법을 바꾸거나 다른 자료·결과물로 대신하지 말고" in system


# --- 3. 할 일 목록 스위치(기본 꺼짐) -----------------------------------------------

def test_todo_switch_parses_env(monkeypatch):
    monkeypatch.delenv("TODO_LIST_FOR_ALL_MODELS", raising=False)
    assert agent_mod.todo_list_for_all_models() is False
    for on in ("1", "true", "YES", " on "):
        monkeypatch.setenv("TODO_LIST_FOR_ALL_MODELS", on)
        assert agent_mod.todo_list_for_all_models() is True
    for off in ("", "0", "false", "no"):
        monkeypatch.setenv("TODO_LIST_FOR_ALL_MODELS", off)
        assert agent_mod.todo_list_for_all_models() is False


async def test_todo_tool_off_by_default(env):
    _, tools = await _turn(env)
    assert "write_todos" not in tools


async def test_todo_tool_for_any_model_when_switched_on(env, monkeypatch):
    monkeypatch.setenv("TODO_LIST_FOR_ALL_MODELS", "1")
    _, tools = await _turn(env)
    assert tools.count("write_todos") == 1


@pytest.mark.parametrize("switch", ["", "1"])
async def test_codex_model_gets_one_todo_tool_either_way(env, monkeypatch, switch):
    """codex 하네스 프로필이 이미 붙이는 모델이면 스위치를 켜도 같은 자리를 바꿔 끼울 뿐 두 번 붙지 않는다."""
    env.model_name = "openai:gpt-5.2-codex"
    monkeypatch.setenv("TODO_LIST_FOR_ALL_MODELS", switch)
    _, tools = await _turn(env)
    assert tools.count("write_todos") == 1
