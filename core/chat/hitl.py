"""HITL (Human-in-the-Loop) tool and interrupt payload utilities."""

from __future__ import annotations

import re

from typing import Any, Dict, List, Optional

from langchain_core.tools import StructuredTool
from langgraph.types import Interrupt, interrupt
from pydantic import BaseModel, ConfigDict, Field, model_validator


def normalize_hitl_payload(data: Any) -> Dict[str, Any]:
    """Normalize request_human_input args or interrupt values for UI emission."""
    try:
        args = AskUserArgs.model_validate(data if isinstance(data, dict) else {})
    except Exception:
        args = AskUserArgs()
    payload: Dict[str, Any] = {"question": args.question, "context": args.context}
    if args.options:
        payload["options"] = args.options
        payload["multi_select"] = bool(args.multi_select)
    return payload


def _interrupt_value_payload(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, Interrupt):
        return None
    payload = getattr(value, "value", None)
    if payload is None:
        return None
    if isinstance(payload, dict):
        return normalize_hitl_payload(payload)
    return {"raw": payload}


def _interrupts_payload(interrupts: Any) -> Optional[Dict[str, Any]]:
    if not interrupts:
        return None
    try:
        first = interrupts[0] if isinstance(interrupts, (list, tuple)) else interrupts
        return _interrupt_value_payload(first) or {"raw": interrupts}
    except Exception:
        return {"raw": interrupts}


def extract_interrupt_payload(result: Any) -> Optional[Dict[str, Any]]:
    """Extract interrupt payload from a LangGraph execution result dict."""
    if not isinstance(result, dict):
        return None
    interrupts = result.get("__interrupt__")
    return _interrupts_payload(interrupts)


def find_interrupt_payload(value: Any) -> Optional[Dict[str, Any]]:
    """Find a LangGraph interrupt payload in nested stream data.

    With subgraphs enabled, LangGraph may surface interrupts under update
    payloads or namespaced subgraph values rather than the final root values.
    """
    direct = extract_interrupt_payload(value)
    if direct:
        return direct
    direct_obj = _interrupt_value_payload(value)
    if direct_obj:
        return direct_obj
    if isinstance(value, dict):
        for item in value.values():
            found = find_interrupt_payload(item)
            if found:
                return found
    elif isinstance(value, (list, tuple)):
        for item in value:
            found = find_interrupt_payload(item)
            if found:
                return found
    return None


class AskUserArgs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str = Field(default="", description="사용자에게 물어볼 질문 또는 요청.")
    context: str = Field(default="", description="결정을 돕기 위한 배경 설명(선택). 구조화된 선택지는 context에 텍스트로 나열하지 말고 options 필드를 채워라.")
    options: List[Dict[str, str]] = Field(
        default_factory=list,
        description=(
            "질문에 정해진 선택지가 있을 때만 채운다(예: 진입 모드 3가지, 업종 4가지, "
            "구축할 프로세스 후보 등). 각 항목은 {\"label\": <선택지 이름>, "
            "\"description\": <1줄 설명, 선택>} 형태. 이 필드를 채우면 프런트엔드가 실제 "
            "라디오/체크박스 선택 UI를 그린다 — context 안에 번호나 불릿으로 선택지를 "
            "나열하는 것은 UI에 반영되지 않으니 하지 마라. 자유 응답만 필요한 질문(정성적 "
            "설명 요청 등)이면 비워둔다."
        ),
    )
    multi_select: bool = Field(
        default=False,
        description="options를 여러 개 동시에 고를 수 있게 할지 여부. 상호 배타적 선택(진입 모드 등)이면 false, 복수 공존 가능(BMC 채널·자원 등)이면 true.",
    )

    @model_validator(mode="before")
    @classmethod
    def _coalesce_question_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if str(out.get("question") or "").strip():
            return out
        for key in ("text", "message", "instruction", "prompt", "query", "task", "content"):
            v = out.get(key)
            if isinstance(v, str) and v.strip():
                out["question"] = v.strip()
                return out
        return out

    @model_validator(mode="after")
    def _ensure_question(self) -> AskUserArgs:
        if not (self.question or "").strip():
            object.__setattr__(
                self,
                "question",
                "추가 확인이 필요합니다. 원하시는 작업을 구체적으로 알려주세요.",
            )
        return self


# 「이 프로세스에 추가할 항목을 골라주세요」(bpmn-process-generation-skill 의 후보 선택) 질문인가.
_CANDIDATE_QUESTION = re.compile(r"추가할\s*항목을\s*골라|pick the items to add", re.IGNORECASE)
# 아무것도 고르지 않았을 때 프론트가 보내는 답(건너뛰기 · 빈 제출) — 「없음」, 「(없음)」, 「선택 없음」 등
_NOTHING_PICKED = re.compile(
    r"^\(?\s*(없음|선택\s*없음|응답\s*없음|건너뜀|건너뛰기|none|nothing|skip(ped)?|no)\s*\)?[.!]?$",
    re.IGNORECASE,
)


def explain_empty_candidate_answer(question: str, answer: str) -> str:
    """후보 선택에 아무것도 고르지 않은 답을 모델이 오해하지 않게 풀어 쓴다.

    「없음」 한 낱말만 돌려주면 모델이 후보를 그대로 만드는 회차가 있었다(VM 2026-11-10, 3장 프롬프트:
    「없음」에 답한 뒤 스킬 「영업 제안서 작성 자동화」를 만들었다). 스킬 문서(03-elicit-artifacts)는
    "아무것도 안 고르면 그 종류는 건너뛴다"고 하지만, 답만 보고는 '후보가 없다'는 뜻인지 '고르지 않았다'는
    뜻인지 갈린다. 그래서 고르지 않았다는 사실과 할 일을 답에 적어 돌려준다. 다른 질문·다른 답은 그대로다.
    """
    text = str(answer or "").strip()
    if not _CANDIDATE_QUESTION.search(str(question or "")):
        return str(answer)
    if text and not _NOTHING_PICKED.match(text):
        return str(answer)
    if re.search(r"pick the items to add", str(question or ""), re.IGNORECASE):
        return (
            f"{text or 'None'} — the user picked none of the suggested items. Do not create any skill, "
            "agent or DMN (no files, no manifest entries, no references in the definition). "
            "Still create the forms and reference info, then continue."
        )
    return (
        f"{text or '없음'} — 사용자가 제안한 항목을 하나도 고르지 않았습니다. 스킬·에이전트·DMN 은 만들지 않습니다"
        "(파일도, manifest 항목도, 정의 안의 참조도 만들지 않는다). 폼과 참조정보는 그대로 만들고 다음 단계로 진행하세요."
    )


def _ask_user_impl(
    question: str,
    context: str = "",
    options: Optional[List[Dict[str, str]]] = None,
    multi_select: bool = False,
) -> str:
    payload: Dict[str, Any] = {"question": question, "context": context}
    if options:
        payload["options"] = options
        payload["multi_select"] = bool(multi_select)
    response = interrupt(payload)
    if isinstance(response, dict):
        answer = response.get("answer", str(response))
    else:
        answer = str(response)
    return explain_empty_candidate_answer(question, answer)


ask_user = StructuredTool.from_function(
    func=_ask_user_impl,
    # 프론트엔드(HITL 패널 감지)·프롬프트·executor resume 이 모두 `request_human_input` 이름을 기대한다.
    # (incoming merge 가 `ask_user` 로 바꿔 이름이 어긋나면서 에이전트가 도구를 못 불러 텍스트로 폴백하던 문제 수정.)
    name="request_human_input",
    description=(
        "사람 개입(HITL)이 필요할 때 호출하는 도구. "
        "명시적 인간 승인, 민감 정보 확인, 모호한 요청 명확화, 선택지 제시 등 "
        "모든 사용자 입력이 필요한 상황에서 사용한다. "
        # 요청대로 할 수 없을 때(Lite 실험: 이 약속이 없으면 막힌 에이전트가 말로 멈추거나 다른 것으로
        # 대신했고, 있으면 18/18 이 이 도구로 물었다). 질문 문구는 정하지 않는다 — 같은 질문이 이어지면
        # is_duplicate_hitl_request 가 억제한다.
        "요청(함께 받은 계획이 있으면 그 계획까지)을 요청받은 대로 할 수 없을 때도 이 도구로 묻는다 — "
        "찾는 자료가 없음, 파일이 열리지 않음, 권한이 없음, 필요한 도구가 없음 등으로 막혔거나 "
        "요청이 정한 방법을 바꾸거나 요청과 다른 자료·결과물을 써야 할 것 같으면, 다른 것으로 대신하지 말고 "
        "최종 답변으로 알리고 끝내지도 말고 이 도구로 묻고 답을 기다린다. "
        "이렇게 막혀서 물을 때는 context 에 무슨 일이 있었는지와 왜 요청대로 못 하는지를 적고, "
        "options 에 고를 수 있는 길 2~3가지를 반드시 채운다(options 가 없으면 사람이 고를 길이 화면에 "
        "나오지 않는다). "
        # 다른 도구로 같은 결과를 내는 일까지 물으면 COMPLETE 워크아이템이 괜히 멈춘다.
        "요청의 뜻을 그대로 지키는 작은 다듬기(검색어 바꾸기, 단계 나누기·합치기, 같은 결과를 내는 다른 도구 "
        "쓰기)는 묻지 않고 해도 된다. "
        # 스킬이 그 상황을 따로 정한 경우(bpmn 13-identified-process: 흐름 변경 요청은 채팅으로 답한다,
        # 12-deepagents-execution: 멈춤은 정확히 2곳, bsc: 도구가 없으면 그 단계를 건너뛴다).
        "로딩된 스킬이 그 상황의 처리(묻지 않기·건너뛰기·채팅으로 답하기)를 정해 두었으면 스킬을 따른다. "
        "정해진 선택지 중 고르게 하는 질문이면 options 파라미터를 채워라 — "
        "그냥 프로즈로 나열하면 화면에 선택 UI로 반영되지 않는다. "
        "단, **로딩된 스킬(SKILL.md)이 question 텍스트 형식을 명시했다면 그 형식을 그대로 따른다** "
        "(예: bpmn-process-generation-skill 의 `[스킬]`/`[에이전트]`/`[DMN]` 섹션 + `• 라벨: 설명`). "
        "그 형식도 프런트엔드가 선택 UI로 렌더하며, 스킬은 선택 결과를 그 형식으로 되받아 처리한다. "
        # 위 '막혀서 물을 때' 의 options 규칙이 스킬 질문으로 번지지 않게(실측: 초안 승인에 승인/반려 options 를
        # 붙여 Classic 의 승인/반려 + 자유 수정 패널이 선택 목록으로 바뀐 회차가 있었다). 바로 위 「정해진
        # 선택지 → options」 일반 규칙은 건드리지 않는다(bsc 진입 모드처럼 선택지를 묻는 스킬 질문은 그대로 options).
        "막혀서 물을 때의 「options 2~3가지를 반드시 채운다」는 스킬이 question 형식을 정해 둔 질문"
        "(bpmn-process-generation-skill 의 초안 승인·후보 선택 등)에는 적용하지 않는다 — 그런 질문은 스킬이 "
        "정한 인자 그대로 묻는다. "
        "내부에서 LangGraph interrupt()를 발생시켜 그래프 실행을 일시 중단한다. "
        "단, GitHub 토큰·GitHub 인증 정보는 시스템이 자동으로 관리하므로 "
        "이 도구로 요청하지 마세요."
    ),
    args_schema=AskUserArgs,
    return_direct=False,
)


def get_hitl_tools() -> list[Any]:
    return [ask_user]


# ---------------------------------------------------------------------------
# 워크아이템 HITL 규칙
# ---------------------------------------------------------------------------

def hitl_tools_enabled(*, agent_mode: str, is_chat: bool) -> bool:
    """사람에게 묻는 도구를 줄 것인가.

    채팅은 준다. 워크아이템은 COMPLETE(에이전트가 제출까지 맡음)일 때만 준다 —
    DRAFT 는 어차피 사람이 초안을 검토한다. 물으면 SDK 가 작업을 HUMAN_ASKED 로
    두고, 답(feedback)이 오면 다시 집혀 interrupt 를 그 답으로 재개한다.

    워크아이템에 이 도구가 없으면 모델은 질문을 평문 최종 답변으로 내고, COMPLETE
    에서는 그 질문이 산출물로 SUBMITTED 되어 프로세스가 다음 단계로 넘어간다.
    """
    mode = str(agent_mode or "").upper()
    if mode == "DRAFT":
        return False
    return bool(is_chat) or mode == "COMPLETE"


def workitem_resume_answer(
    *,
    is_chat: bool,
    has_pending_interrupt: bool,
    human_answer: str,
    latest_feedback: str,
    run_state: dict,
) -> tuple[str, dict]:
    """워크아이템이 사람의 답을 받아 다시 집혔을 때 재개에 쓸 (답, run_state).

    워크아이템 경로에는 프론트가 human_response_answer/run_state 를 실어 주지 않고,
    답은 feedback 의 마지막 항목으로 온다. 재개 대기 중인 interrupt 가 있으면 그
    원문을 답으로 삼는다 — 새 메시지로 넣으면 응답 없는 request_human_input 호출이
    남은 대화에 덧붙여진다. 해당하지 않으면 받은 값을 그대로 돌려준다.
    """
    if is_chat or not has_pending_interrupt or human_answer or not latest_feedback:
        return human_answer, run_state
    return latest_feedback, {
        **(run_state or {}),
        "pending_field": (run_state or {}).get("pending_field") or "human_response",
        "tool_name": "request_human_input",
    }


def records_human_answered(*, is_chat: bool) -> bool:
    """재개할 때 human_answered 상태 이벤트를 낼 것인가.

    채팅에서만 낸다. events.event_type enum 에 human_answered 가 없어, 워크아이템
    경로에서 내면 같은 묶음의 이벤트까지 저장에 실패해 사라진다. 답은 화면이
    human_response 로 이미 남긴다.
    """
    return bool(is_chat)


# ---------------------------------------------------------------------------
# HITL 상태 유틸리티
# ---------------------------------------------------------------------------

def _normalize_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.strip().split()).lower()


def is_duplicate_hitl_request(
    previous_run_state: dict,
    *,
    question: str,
    pending_field: str,
) -> bool:
    """중복된 HITL 요청인지 확인한다 (같은 필드·같은 질문이 이미 pending 상태).

    ⚠️ 비교는 `question` 만으로 한다 — 프론트가 되돌려주는 `run_state.last_question` 에
    질문만 담기기 때문이다(본문까지 합쳐 비교하면 절대 일치하지 않아 억제가 무력화된다).
    그 대신 프로세스 생성 스킬의 컨설팅 승인처럼 **질문 문구가 고정된** 경우에는, 초안만
    바뀐 정상 재질문도 여기서 True 가 될 수 있다. 그래서 억제 분기는 턴을 조용히 끝내지
    않고 질문 본문을 어시스턴트 메시지로 남긴다(executor `_emit_human_asked`) — 사용자는
    바뀐 초안을 그대로 보고 다시 답할 수 있다.
    """
    if not isinstance(previous_run_state, dict):
        return False
    prev_field = str(previous_run_state.get("pending_field") or "").strip().lower()
    if not prev_field:
        return False
    if prev_field != str(pending_field or "").strip().lower():
        return False
    prev_question = _normalize_text(previous_run_state.get("last_question"))
    now_question = _normalize_text(question)
    return bool(prev_question and now_question and prev_question == now_question)
