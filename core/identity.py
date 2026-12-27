"""core/identity.py — 대화의 사용자(누가 이 일을 하는가)를 로그인으로 확인한 사람으로 정한다.

프로세스 시작 · 스킬 등록 · 건 조회처럼 사람이 드러나는 일은 모두 이것 하나를 쓴다. 요청 본문의 사용자 값은
화면이 보여 줄 이름을 얻는 데만 쓴다. 업무 단계 실행에는 말을 건 사람이 없으므로 쓰지 않는다(executor 참고).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Actor:
    """일을 하는 사람. 확인하지 못했으면 모두 빈 값이다."""

    id: str = ""
    email: str = ""
    name: str = ""


def verified_claims(user_jwt: Optional[str]) -> dict:
    """검증한 토큰의 내용. 확인하지 못하면 빈 dict.

    채팅 경로의 가드가 이미 검증한 토큰이라 보통 SDK 캐시에 걸린다. 서명 키를 받아 올 수 있어 스레드에서 부른다.
    """
    token = str(user_jwt or "").strip()
    if not token:
        return {}
    from processgpt_agent_sdk import tenant_auth

    try:
        return tenant_auth.verify_token(token) or {}
    except Exception as e:  # noqa: BLE001 - 확인하지 못한 사람은 모르는 사람이다
        logger.warning("대화한 사람을 확인하지 못했습니다: %s", type(e).__name__)
        return {}


def _member(tenant_id: str, person_id: str) -> dict:
    from core.storage.db import get_supabase

    try:
        rows = (
            get_supabase().table("users").select("username,email")
            .eq("tenant_id", tenant_id).eq("id", person_id).limit(1).execute()
        ).data or []
    except Exception as e:  # noqa: BLE001 - 이름 · 메일을 모를 뿐 사람은 정해졌다
        logger.warning("사용자 정보를 읽지 못했습니다: %s", type(e).__name__)
        return {}
    return rows[0] if rows else {}


def chat_actor(user_jwt: Optional[str], tenant_id: str, *, said_id: Any = "", said_name: Any = "") -> Actor:
    """대화의 사용자. said_* 는 요청 본문의 값이다.

    id 와 메일은 토큰에서 온다(토큰에 메일이 없으면 회사 사용자 정보에서). 본문의 이름은 본문의 사용자가 같은 사람일 때만 쓴다.
    """
    claims = verified_claims(user_jwt)
    person_id = str(claims.get("sub") or "").strip()
    if not person_id:
        return Actor()
    said_id = str(said_id or "").strip()
    same = said_id in ("", person_id)
    if not same:
        logger.warning("요청 본문의 사용자가 로그인한 사람과 달라 로그인한 사람으로 진행합니다")
    email = str(claims.get("email") or "").strip()
    name = str(said_name or "").strip() if same else ""
    if not (email and same):
        member = _member(tenant_id, person_id)
        email = email or str(member.get("email") or "").strip()
        name = name or str(member.get("username") or "").strip()
    return Actor(person_id, email, name)


def request_actor(user_id: str, tenant_id: str) -> Actor:
    """HTTP 요청의 사용자. user_id 는 라우트 가드가 토큰에서 확인한 값(request_user_id)이고, 이름과 메일은 회사 사용자 정보다."""
    person_id = str(user_id or "").strip()
    if not person_id:
        return Actor()
    member = _member(tenant_id, person_id)
    email = str(member.get("email") or "").strip()
    return Actor(person_id, email, str(member.get("username") or "").strip() or email)
