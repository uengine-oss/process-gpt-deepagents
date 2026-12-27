"""요청한 사람의 모델 열쇠 — 요청 머리 `X-LLM-Key` · `X-LLM-Tags`.

Process GPT Lite 는 일을 맡길 때 그 사람의 LiteLLM 가상 키와 꼬리표를 머리로 보낸다(Lite server/lib/llmKeys.js agentHeaders). 이
서비스는 그 요청 동안 만드는 모델(core/llm/model.py — 루트 · 서브에이전트 · 팀 고르기)을 그 열쇠로 부른다. 그래서 쓴 양이 그 사람과
회사에 쌓이고, 한도도 LiteLLM 이 그 사람의 것으로 본다.

- 열쇠가 없는 요청(본판 채팅 · 업무 실행)은 LLM_PROXY_API_KEY 를 쓴다.
- 열쇠가 온 요청은 끝까지 그 열쇠만 쓴다. 한도에 닿거나 열쇠가 거절되면 서버의 열쇠로 바꾸지 않고 그 일을 끝낸다.
- 열쇠는 LLM_PROXY_URL 로만 나간다. 프록시 주소가 없으면 다른 끝점으로 보내지 않고 거절한다.
- 열쇠는 이 요청의 문맥 변수와 모델 객체에만 있다(SecretStr). 저장하지 않는다. 다른 서버가 이어받은 일은 서버의 열쇠로 돈다.

LiteLLM 의 거절 글에는 열쇠의 끝 네 글자나 해시가 들어 있을 수 있다. 오류 글은 기록 · 추적 · 체크포인트 · 화면으로 퍼지므로, 모델을
떠나기 전에(RequestKeyChatOpenAI) 지운다.
"""
from __future__ import annotations

import contextvars
import hashlib
import re
from typing import Any

import openai
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from starlette.responses import JSONResponse

from .usage_tags import labels_from_metadata

KEY_HEADER = b"x-llm-key"
TAGS_HEADER = b"x-llm-tags"

# LiteLLM 가상 키의 꼴. 줄바꿈 · 공백 · 한글 등이 든 값은 다듬지 않고 거절한다(fullmatch — `$` 는 끝의 줄바꿈을 봐준다).
_KEY = re.compile(r"sk-[A-Za-z0-9_-]{16,256}")

_REQUEST_KEY: contextvars.ContextVar[SecretStr | None] = contextvars.ContextVar("request_llm_key", default=None)
_REQUEST_TAGS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("request_llm_tags", default=())


class RequestKeyError(Exception):
    """요청의 열쇠로 모델을 쓸 수 없어 이 일을 끝낸다. 글은 정해진 문장뿐이다(모델 서비스의 말을 옮기지 않음).

    Lite 는 오류 글의 이름과 상태 번호로 종류를 알아본다(server/lib/modelErrors.js): `BudgetExceededError` 나 401 · 403 이면
    「요금제 · 한도」 까닭으로 보고 저절로 다시 보내지 않는다. `code` 는 Lite 의 오류 이름과 같다(llmKeys.js).
    """

    code = "llm_key_refused"


class BudgetExceededError(RequestKeyError):
    code = "quota_exceeded"

    def __init__(self) -> None:
        super().__init__("quota_exceeded - 모델 사용 한도에 닿아 멈췄습니다. 여기까지 한 일은 그대로 있습니다.")


class ModelNotAllowedError(RequestKeyError):
    code = "model_not_allowed"

    def __init__(self) -> None:
        super().__init__("Error code: 403 - model_not_allowed - 이 열쇠로는 이 모델을 쓸 수 없습니다.")


class KeyRefusedError(RequestKeyError):
    def __init__(self) -> None:
        super().__init__("Error code: 401 - llm_key_refused - 모델 서비스가 이 요청의 열쇠를 받아들이지 않았습니다.")


class KeyNotUsableError(RequestKeyError):
    def __init__(self) -> None:
        super().__init__("Error code: 401 - llm_key_refused - 이 서버에는 요청의 열쇠를 쓸 모델 프록시(LLM_PROXY_URL)가 없습니다.")


def request_llm_key() -> SecretStr | None:
    """이 요청의 열쇠(없으면 None). 서브에이전트 · 스레드 · 배경 작업도 같은 요청의 문맥이라 같은 값을 읽는다."""
    return _REQUEST_KEY.get()


def request_header_tags() -> tuple[str, ...]:
    """머리로 온 꼬리표(본문 metadata.llm_tags 와 합쳐 쓴다 — executor)."""
    return _REQUEST_TAGS.get()


class LLMKeyMiddleware:
    """머리의 열쇠와 꼬리표를 이 요청의 문맥에 둔다. 순수 ASGI — 핸들러가 띄우는 실행 task 가 이 문맥을 물려받는다.

    맨 바깥에 건다. SDK 의 넘겨주기(chat_owner)는 요청 머리를 그대로 옮기므로, 대화를 맡은 다른 파드도 같은 열쇠를 받는다.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = scope.get("headers") or []
        keys = [v.decode("latin-1") for k, v in headers if k.lower() == KEY_HEADER]
        if keys and (len(keys) > 1 or not _KEY.fullmatch(keys[0])):
            # 값은 답에도 기록에도 적지 않는다
            await JSONResponse({"error": "invalid X-LLM-Key", "code": "invalid_llm_key"}, status_code=400)(scope, receive, send)
            return
        raw = [t for k, v in headers if k.lower() == TAGS_HEADER for t in v.decode("latin-1").split(",")]
        key = _REQUEST_KEY.set(SecretStr(keys[0]) if keys else None)
        tags = _REQUEST_TAGS.set(labels_from_metadata({"llm_tags": raw}))
        try:
            await self.app(scope, receive, send)
        finally:
            _REQUEST_TAGS.reset(tags)
            _REQUEST_KEY.reset(key)


# ---------------------------------------------------------------------------
# 모델 — 오류 글에서 열쇠를 지우고, 한도와 거절을 구분한다
# ---------------------------------------------------------------------------

# LiteLLM 이 거절 글에 적는 꼴: 가린 열쇠(sk-...abcd)와 열쇠의 SHA-256
_TRACES = re.compile(r"sk-[A-Za-z0-9_.*-]{3,}|\b[0-9a-f]{64}\b")
_BUDGET = re.compile(r"\s*(Authentication Error, )?(Budget has been exceeded|ExceededBudget|ExceededTokenBudget)")
_MODEL = re.compile(r"model_access_denied|not allowed to access model|can only access models")


def _redact(value: Any, secret: str) -> Any:
    if isinstance(value, str):
        out = value.replace(secret, "[key]").replace(hashlib.sha256(secret.encode()).hexdigest(), "[key]")
        return _TRACES.sub("[key]", out)
    if isinstance(value, dict):
        return {_redact(k, secret): _redact(v, secret) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_redact(v, secret) for v in value)
    return value


def _own_error(e: Exception, secret: str) -> Exception:
    """모델 호출의 오류 → 밖으로 내보낼 오류. 한도 · 거절은 정해진 문장으로 바꾸고, 나머지는 종류를 그대로 둔 채 열쇠만 지운다."""
    if isinstance(e, openai.APIError):
        kind, message = str(e.type or ""), str(e.message or "")
        status = getattr(e, "status_code", None)
        if kind == "budget_exceeded" or (
            _BUDGET.match(message) or _BUDGET.match(str((e.body or {}).get("message") or "") if isinstance(e.body, dict) else "")
        ):
            return BudgetExceededError()
        if status in (401, 403):
            return ModelNotAllowedError() if _MODEL.search(f"{kind} {message}") else KeyRefusedError()
    seen: set[int] = set()
    link: BaseException | None = e
    while link is not None and id(link) not in seen:
        seen.add(id(link))
        link.args = _redact(link.args, secret)
        for name in ("message", "body"):
            if hasattr(link, name):
                setattr(link, name, _redact(getattr(link, name), secret))
        link = link.__cause__ or link.__context__
    return e


class RequestKeyChatOpenAI(ChatOpenAI):
    """요청한 사람의 열쇠로 부르는 ChatOpenAI. 다른 것은 오류뿐이다(_own_error).

    바꾼 오류는 except 밖에서 던진다 — 안에서 던지면 원래 오류가 __context__ 로 따라가 기록에 함께 찍힌다.
    """

    def _own(self, e: Exception) -> Exception:
        return _own_error(e, self.openai_api_key.get_secret_value())

    def _generate(self, *args: Any, **kwargs: Any):
        try:
            return super()._generate(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            err = self._own(e)
        raise err

    async def _agenerate(self, *args: Any, **kwargs: Any):
        try:
            return await super()._agenerate(*args, **kwargs)
        except Exception as e:  # noqa: BLE001
            err = self._own(e)
        raise err

    def _stream(self, *args: Any, **kwargs: Any):
        try:
            yield from super()._stream(*args, **kwargs)
            return
        except Exception as e:  # noqa: BLE001
            err = self._own(e)
        raise err

    async def _astream(self, *args: Any, **kwargs: Any):
        try:
            async for chunk in super()._astream(*args, **kwargs):
                yield chunk
            return
        except Exception as e:  # noqa: BLE001
            err = self._own(e)
        raise err
