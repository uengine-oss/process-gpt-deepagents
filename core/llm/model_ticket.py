"""요청 하나에만 다른 모델을 쓰게 하는 서명된 표 — 요청 metadata 의 `model_ticket`.

Process GPT Lite 의 「더 높은 모델로」(Lite change raise-model-and-learn)가 보낸다. 누가 어느 모델을 써도 되는지(요금제 · 하루 횟수 ·
회사 밖 모델 허락)는 Lite 서버가 보내기 직전에 확인하고, 그 결과를 서명해 넘긴다. 이 서비스는 서명 · 기한 · 이 요청의 사람과 회사와
대화 · 자기 허용 목록을 모두 확인한다. 이름만 적힌 요청은 받지 않는다.

    model_ticket = base64url(JSON) + "." + base64url(HMAC-SHA256(MODEL_TICKET_SECRET, base64url(JSON)))
    JSON = {"v": 1, "model": …, "user": …, "tenant": …, "conv": …, "exp": 초 단위 시각}

설정 둘 중 하나라도 비면 이 기능은 꺼져 있고 GET /mcp/common 의 capabilities 에 `model_ticket` 이 없다.
- MODEL_TICKET_SECRET   Lite 의 PRO_AGENT_MODEL_SECRET 과 같은 값(32자 이상)
- MODEL_ALLOW_LIST      쓸 수 있는 모델 이름(쉼표로 이음)
- MODEL_RESPONSES_LIST  그 가운데 /v1/responses 로 부를 모델(선택 — 도구 호출에 그 경로가 필요한 추론 모델)

표가 없는 요청은 지금과 같다(LLM_MODEL). 표가 있는데 맞지 않으면 기본 모델로 조용히 돌리지 않고 거절한다 — 올렸다고 해 놓고 같은
모델로 도는 일이 없어야 한다.
"""
from __future__ import annotations

import base64
import binascii
import contextvars
import hashlib
import hmac
import json
import os
import time
from typing import Any

CAPABILITY = "model_ticket"
_MIN_SECRET = 32
_MAX_TICKET = 4096

_MODEL: contextvars.ContextVar[str] = contextvars.ContextVar("request_model", default="")


class ModelTicketError(Exception):
    """맞지 않는 표 — 이 요청은 돌리지 않는다. 글에는 까닭의 이름만 담는다(표의 내용은 담지 않음)."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"model ticket refused: {reason}")
        self.reason = reason


def _names(env: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(n.strip() for n in os.getenv(env, "").split(",") if n.strip()))


def _secret() -> str:
    s = os.getenv("MODEL_TICKET_SECRET", "").strip()
    return s if len(s) >= _MIN_SECRET else ""


def allowed_models() -> tuple[str, ...]:
    """요청이 고를 수 있는 모델 이름(기능이 꺼져 있으면 빈 목록)."""
    return _names("MODEL_ALLOW_LIST") if _secret() else ()


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def model_from_metadata(metadata: Any, *, user: str, tenant: str, conv: str, now: float | None = None) -> str:
    """요청 metadata → 이 요청의 모델 이름. 표가 없으면 빈 글자, 맞지 않으면 ModelTicketError."""
    ticket = metadata.get("model_ticket") if isinstance(metadata, dict) else None
    if ticket is None:
        return ""
    allowed = allowed_models()
    if not allowed:
        raise ModelTicketError("not configured")
    if not isinstance(ticket, str) or len(ticket) > _MAX_TICKET or ticket.count(".") != 1:
        raise ModelTicketError("malformed")
    body, sig = ticket.split(".")
    want = hmac.new(_secret().encode(), body.encode("utf-8"), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(want, _b64(sig)):
            raise ModelTicketError("bad signature")
        claims = json.loads(_b64(body))
    except (binascii.Error, ValueError) as e:
        raise ModelTicketError("malformed") from e
    if not isinstance(claims, dict) or claims.get("v") != 1:
        raise ModelTicketError("malformed")
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= (time.time() if now is None else now):
        raise ModelTicketError("expired")
    for key, value in (("user", user), ("tenant", tenant), ("conv", conv)):
        if not value or claims.get(key) != value:
            raise ModelTicketError(f"other {key}")
    model = claims.get("model")
    if not isinstance(model, str) or model not in allowed:
        raise ModelTicketError("model not allowed")
    return model


def set_request_model(name: str) -> contextvars.Token:
    return _MODEL.set(str(name or ""))


def reset_request_model(token: contextvars.Token) -> None:
    _MODEL.reset(token)


def request_model() -> str:
    """이 요청이 고른 모델(없으면 빈 글자 — LLM_MODEL 을 쓴다). 하위 에이전트 · 팀 고르기도 같은 요청 안이라 같은 값을 읽는다."""
    return _MODEL.get()


def uses_responses_api(name: str) -> bool:
    return name in _names("MODEL_RESPONSES_LIST")
