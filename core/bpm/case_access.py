"""core/bpm/case_access.py — 건(프로세스 인스턴스) 조회 도구가 누구 기준으로 건을 찾는지.

기준은 새로 만들지 않고 화면이 쓰는 것을 따른다(Process GPT Lite `server/lib/processes.js` 의 INVOLVED ·
canSeeInstance — 건 목록 · 프로세스 보드 · 건 화면이 모두 이것 하나를 읽는다). 건마다

    회사 관리자(users.is_admin)  또는  그 건의 참여자(participants)  또는  그 건에 단계(todolist)를 맡은 사람

이 볼 수 있다. 버린 건(is_deleted)은 목록에 나오지 않는다. 화면의 기준이 바뀌면 여기도 함께 바꾼다.

실행마다 조회 기준은 둘 중 하나다. 실행기(executor)가 턴을 시작할 때 정하고, 모델은 정하지 못한다.
  - 대화: 말을 건 사람(검증된 토큰의 사용자)
  - 업무 단계 실행: 사람이 대화 중이 아니므로, 그 단계가 든 건(같은 루트의 하위 건 포함)
어느 쪽도 아니면 건 조회 도구는 거절한다.
"""
from __future__ import annotations

import contextvars
import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)

#: `in` 조건 하나에 넣는 id 수(주소 길이 한도) · 한 번에 읽는 행 수(PostgREST 기본 상한)
_CHUNK = 100
_PAGE = 1000


@dataclass(frozen=True)
class CaseViewer:
    """건 조회의 기준. person_id 와 own_case_id 중 하나만 채운다."""

    person_id: str = ""
    own_case_id: str = ""


_viewer: contextvars.ContextVar[CaseViewer] = contextvars.ContextVar("bpm_case_viewer", default=CaseViewer())


def set_case_viewer(viewer: CaseViewer) -> contextvars.Token:
    return _viewer.set(viewer)


def reset_case_viewer(token: contextvars.Token) -> None:
    _viewer.reset(token)


def current_viewer() -> CaseViewer:
    return _viewer.get()


def verified_person_id(user_jwt: Optional[str]) -> str:
    """토큰을 검증해 얻은 사용자 id. 확인하지 못하면 빈 문자열(→ 건 조회 거절).

    채팅 경로의 가드가 이미 검증한 토큰이라 보통 SDK 캐시에 걸린다. 서명 키를 받아 올 수 있어 스레드에서 부른다.
    """
    token = str(user_jwt or "").strip()
    if not token:
        return ""
    from processgpt_agent_sdk import tenant_auth

    try:
        return str(tenant_auth.verify_token(token).get("sub") or "").strip()
    except Exception as e:  # noqa: BLE001 - 확인하지 못한 사람은 모르는 사람이다
        logger.warning("대화한 사람을 확인하지 못했습니다: %s", type(e).__name__)
        return ""


def _chunks(ids: Iterable[str]) -> list[list[str]]:
    unique = list(dict.fromkeys(str(i) for i in ids if i))
    return [unique[i:i + _CHUNK] for i in range(0, len(unique), _CHUNK)]


def _person(sb: Any, tenant_id: str, person_id: str) -> tuple[bool, set[str]]:
    """(이 회사의 관리자인가, 이 사람을 가리키는 값 — id 와 메일)."""
    rows = (
        sb.table("users").select("id,email,is_admin").eq("tenant_id", tenant_id).eq("id", person_id).execute()
    ).data or []
    keys = {person_id, *(str(r["email"]) for r in rows if r.get("email"))}
    return any(r.get("is_admin") is True for r in rows), keys


def _holds(todo: dict, keys: set[str]) -> bool:
    """단계의 담당(id 나 메일 하나, 또는 쉼표 목록)에 이 사람이 있는가 — 값 전체를 견준다."""
    return any(x.strip() in keys for x in str(todo.get("user_id") or "").split(","))


def read_all(query: Callable[[], Any]) -> list[dict]:
    """한 번에 읽는 상한을 넘는 결과를 끝까지 나누어 읽는다. query 는 차례가 정해진(유일한 열로 끝나는) 새 질의를 준다."""
    rows: list[dict] = []
    while True:
        page = query().range(len(rows), len(rows) + _PAGE - 1).execute().data or []
        rows += page
        if len(page) < _PAGE:
            return rows


def _held_case_ids(
    sb: Any, tenant_id: str, keys: set[str], *, case_ids: Optional[list[str]] = None, process_id: Optional[str] = None
) -> tuple[set[str], bool]:
    """이 사람이 단계를 맡은 건의 id · 더 있을 수 있는지.

    case_ids 를 주면 그 건들의 단계를 끝까지 읽고, 아니면 최근에 바뀐 단계 _PAGE 개에서 찾는다.
    """
    found: set[str] = set()
    more = False
    for key in keys:
        def steps(key=key):
            q = (
                sb.table("todolist").select("proc_inst_id,user_id")
                .eq("tenant_id", tenant_id).like("user_id", f"%{key}%")
            )
            if case_ids is not None:
                q = q.in_("proc_inst_id", case_ids)
            if process_id:
                q = q.eq("proc_def_id", process_id)
            return q.order("updated_at", desc=True).order("id")

        if case_ids is not None:
            rows = read_all(steps)
        else:
            rows = steps().limit(_PAGE).execute().data or []
            more = more or len(rows) >= _PAGE
        found |= {str(t["proc_inst_id"]) for t in rows if t.get("proc_inst_id") and _holds(t, keys)}
    return found, more


def visible_case_ids(sb: Any, tenant_id: str, person_id: str, case_ids: Iterable[str]) -> set[str]:
    """`case_ids` 가운데 이 사람이 볼 수 있는 건."""
    chunks = _chunks(case_ids)
    if not (person_id and chunks):
        return set()
    admin, keys = _person(sb, tenant_id, person_id)
    visible: set[str] = set()
    for chunk in chunks:
        rows = (
            sb.table("bpm_proc_inst").select("proc_inst_id,participants,is_deleted")
            .eq("tenant_id", tenant_id).in_("proc_inst_id", chunk).execute()
        ).data or []
        rest: list[str] = []
        for r in rows:
            if r.get("is_deleted"):
                continue
            case_id = str(r["proc_inst_id"])
            if admin or person_id in (r.get("participants") or []):
                visible.add(case_id)
            else:
                rest.append(case_id)
        if rest:
            visible |= _held_case_ids(sb, tenant_id, keys, case_ids=rest)[0]
    return visible


def list_person_cases(
    sb: Any, tenant_id: str, person_id: str, *, process_id: Optional[str], limit: int, mine_only: bool = False
) -> tuple[list[dict], bool]:
    """이 사람이 볼 수 있는 건(시작이 최근인 것부터 limit 개) · 더 있을 수 있는지.

    mine_only 면 관리자도 참여한 건과 단계를 맡은 건만.
    """

    def cases():
        q = sb.table("bpm_proc_inst").select("*").eq("tenant_id", tenant_id)
        return q.eq("proc_def_id", process_id) if process_id else q

    def newest(q) -> list[dict]:
        q = q.not_.is_("is_deleted", "true").order("start_date", desc=True, nullsfirst=False).order("proc_inst_id")
        return q.limit(limit + 1).execute().data or []

    admin, keys = _person(sb, tenant_id, person_id)
    more = False
    if admin and not mine_only:
        rows = newest(cases())
    else:
        by_id = {str(r["proc_inst_id"]): r for r in newest(cases().contains("participants", [person_id]))}
        held, more = _held_case_ids(sb, tenant_id, keys, process_id=process_id)
        for chunk in _chunks(held - by_id.keys()):
            by_id.update((str(r["proc_inst_id"]), r) for r in newest(cases().in_("proc_inst_id", chunk)))
        rows = _newest_first(by_id.values())
    return rows[:limit], more or len(rows) > limit


def list_own_cases(sb: Any, tenant_id: str, own_case_id: str, *, process_id: Optional[str]) -> list[dict]:
    """업무 단계가 든 건과 그 하위 건."""
    by_id: dict[str, dict] = {}
    for column in ("proc_inst_id", "root_proc_inst_id"):
        q = sb.table("bpm_proc_inst").select("*").eq("tenant_id", tenant_id).eq(column, own_case_id)
        if process_id:
            q = q.eq("proc_def_id", process_id)
        by_id.update((str(r["proc_inst_id"]), r) for r in q.execute().data or [])
    return _newest_first(by_id.values())


def _newest_first(rows: Iterable[dict]) -> list[dict]:
    ordered = sorted(rows, key=lambda r: str(r.get("proc_inst_id") or ""))
    return sorted(ordered, key=lambda r: str(r.get("start_date") or ""), reverse=True)
