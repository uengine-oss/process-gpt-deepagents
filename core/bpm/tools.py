"""core/bpm/tools.py — BPM DB 조회 도구 (로컬 전용).

MCP 서버의 단순 DB 조회 도구들을 딥 에이전트 로컬 tool로 이식한 모듈.
SERVICE_ROLE_KEY 로 RLS 를 우회하므로, 반드시 tenant_id 필터를 적용한다.
"""
from __future__ import annotations

import contextvars
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from langchain_core.tools import tool

from core.bpm import case_access
from core.bpm.process_start import (
    DUPLICATE_WINDOW_MINUTES,
    check_start_activity,
    describe_start,
    find_duplicate,
    normalize_form_key,
    normalize_role_mappings,
)
from core.storage.db import get_supabase

logger = logging.getLogger(__name__)

_current_tenant_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bpm_tenant_id", default=""
)
_current_root_proc_inst_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bpm_root_proc_inst_id", default=""
)
_current_workitem_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bpm_workitem_id", default=""
)
_current_proc_def_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "bpm_proc_def_id", default=""
)
# 대화 중인 사용자 — execute_process 가 누구 이름으로 시작하는지. build_agent 가 넣는다.
_current_user: contextvars.ContextVar[dict] = contextvars.ContextVar("bpm_user", default={})

#: 실행 엔진(completion) 주소. 배포에서는 서비스 주소(http://completion-service:8000)로 주입된다.
_COMPLETION_URL = os.getenv("COMPLETION_SERVICE_URL", "http://localhost:8000").rstrip("/")


def set_tenant_id(tenant_id: str) -> None:
    _current_tenant_id.set(tenant_id)


def set_user_context(user_context: Optional[dict]) -> None:
    """대화 중인 사용자(user_id · user_email · user_name · user_jwt)를 넣는다."""
    _current_user.set(dict(user_context or {}))


def set_process_context(
    root_proc_inst_id: str,
    workitem_id: str,
    proc_def_id: Optional[str] = None,
) -> None:
    """프로세스 모드 워크아이템 실행 컨텍스트를 주입한다.

    root_proc_inst_id, 현재 워크아이템 id, (선택) 현재 프로세스 정의 id 를 컨텍스트에
    설정한다. proc_def_id 는 기존 호출자와의 호환을 위해 선택 인자다 — 생략하면
    프로세스 정의 컨텍스트는 변경하지 않는다.
    """
    _current_root_proc_inst_id.set(root_proc_inst_id or "")
    _current_workitem_id.set(workitem_id or "")
    if proc_def_id is not None:
        _current_proc_def_id.set(proc_def_id or "")


def get_current_proc_def_id() -> str:
    """현재 실행 맥락의 프로세스 정의 id 를 반환한다(없으면 빈 문자열)."""
    return _current_proc_def_id.get()


def _require_tenant_id() -> str:
    tid = _current_tenant_id.get()
    if not tid:
        raise RuntimeError("tenant_id가 설정되지 않았습니다.")
    return tid


def _json(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _err(msg: str) -> str:
    return _json({"error": msg})


# ---------------------------------------------------------------------------
# 1. get_current_user
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_current_user(email: str) -> str:
    """사용자 이메일로 식별 정보(user_uid, username, role 등)를 조회한다.

    execute_process 전에 user_uid 확보가 필요할 때 사용한다.

    Args:
        email: 조회할 사용자 이메일 주소.
    """
    tenant_id = _require_tenant_id()
    try:
        resp = (
            get_supabase()
            .table("users")
            .select("id,email,username,role,profile,is_admin,is_agent")
            .eq("tenant_id", tenant_id)
            .eq("email", email)
            .execute()
        )
        data = resp.data
        if data:
            u = data[0]
            return _json({
                "user_uid": u.get("id"),
                "user_email": u.get("email"),
                "username": u.get("username"),
                "role": u.get("role", "user"),
                "profile": u.get("profile"),
                "is_admin": u.get("is_admin", False),
                "is_agent": u.get("is_agent", False),
            })
        return _err(f"이메일 '{email}'에 해당하는 사용자를 찾을 수 없습니다.")
    except Exception as e:
        logger.error("[get_current_user] %s", e)
        return _err(str(e))


# ---------------------------------------------------------------------------
# 2. get_process_list
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_process_list(type: Optional[str] = None) -> str:
    """현재 테넌트의 프로세스 또는 비즈니스 규칙 정의 목록(id, name, type)을 조회한다.

    사용자가 기존 프로세스에 대해 질문하거나 실행 요청했을 때 대상 프로세스 식별용으로 사용한다.
    사용자가 비즈니스 규칙(DMN)에 대해 질문할 때는 type='dmn'으로 호출한다.

    Args:
        type: 'bpmn'이면 프로세스만, 'dmn'이면 비즈니스 규칙만 조회. 미지정 시 전체 조회.
    """
    tenant_id = _require_tenant_id()
    try:
        q = (
            get_supabase()
            .table("proc_def")
            .select("id,name,type")
            .eq("tenant_id", tenant_id)
        )
        if type:
            q = q.eq("type", type)
        resp = q.execute()
        return _json(resp.data)
    except Exception as e:
        logger.error("[get_process_list] %s", e)
        return _err(str(e))


# ---------------------------------------------------------------------------
# 3. get_process_detail
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_process_detail(process_id: str) -> str:
    """특정 프로세스 정의 또는 비즈니스 규칙 상세를 조회한다.

    프로세스(bpmn)는 definition(JSON)을, 비즈니스 규칙(dmn)은 bpmn 컬럼의 DMN XML을 반환한다.
    실행 전 역할 담당자 검증에 사용한다. 결과의 start_activities 가 시작 단계이며,
    execute_process 의 activity_id 와 get_form_fields 의 form_key 는 여기 값을 그대로 쓴다.

    Args:
        process_id: 프로세스 또는 규칙 정의 ID.
    """
    tenant_id = _require_tenant_id()
    try:
        resp = (
            get_supabase()
            .table("proc_def")
            .select("id,name,type,definition,bpmn")
            .eq("tenant_id", tenant_id)
            .eq("id", process_id)
            .execute()
        )
        data = resp.data
        if not data:
            return _err("프로세스 또는 규칙을 찾을 수 없습니다.")
        row = data[0]
        if row.get("type") == "dmn":
            return _json({
                "id": row["id"],
                "name": row.get("name"),
                "type": "dmn",
                "dmn_xml": row.get("bpmn"),
            })
        return _json({
            "id": row["id"],
            "name": row.get("name"),
            "type": row.get("type"),
            "definition": row.get("definition"),
            "start_activities": describe_start(row.get("definition")),
        })
    except Exception as e:
        logger.error("[get_process_detail] %s", e)
        return _err(str(e))


# ---------------------------------------------------------------------------
# 4. get_form_fields
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_form_fields(form_key: str) -> str:
    """form_key에 해당하는 폼 정의(fields_json 포함)를 조회한다.

    execute_process 전에 필수 입력 항목과 타입을 확인할 때 사용한다.

    Args:
        form_key: 폼 정의 ID.
    """
    tenant_id = _require_tenant_id()
    form_key = normalize_form_key(form_key)
    try:
        resp = (
            get_supabase()
            .table("form_def")
            .select("*")
            .eq("tenant_id", tenant_id)
            .eq("id", form_key)
            .execute()
        )
        data = resp.data
        if data:
            return _json(data[0])
        return _err("폼을 찾을 수 없습니다.")
    except Exception as e:
        logger.error("[get_form_fields] %s", e)
        return _err(str(e))


# ---------------------------------------------------------------------------
# 5. get_instance_list
# ---------------------------------------------------------------------------
#: 한 번에 돌려주는 건 수(시작이 최근인 것부터). 관리자는 회사의 모든 건이 대상이라 상한을 둔다.
INSTANCE_LIST_MAX = 100

_UNKNOWN_VIEWER = "누구 기준으로 건을 찾아야 하는지 확인할 수 없어 조회하지 않았습니다."
_LOOKUP_FAILED = "건을 조회하지 못했습니다. 잠시 뒤 다시 시도하세요."


@tool(parse_docstring=True)
def get_instance_list(process_id: Optional[str] = None, mine_only: bool = False) -> str:
    """지금 대화한 사람이 볼 수 있는 프로세스 인스턴스(건) 목록을 조회한다.

    화면의 건 목록과 같은 기준이다(참여한 건 · 단계를 맡은 건, 회사 관리자는 모든 건). 사람은 시스템이
    정하므로 지정하지 않는다. 업무 단계를 실행하는 중이면 그 단계가 든 건과 하위 건을 돌려준다.
    process_id를 주면 특정 프로세스로 필터링하며,
    반환된 proc_inst_id는 get_todolist 입력으로 사용한다.

    Args:
        process_id: 특정 프로세스로 필터링 (선택).
        mine_only: 회사 관리자가 「내 건」을 물었을 때 true — 관리자 자신이 참여하거나 단계를 맡은 건만. 다른 사람에게는 차이가 없다.
    """
    tenant_id = _require_tenant_id()
    viewer = case_access.current_viewer()
    try:
        if viewer.person_id:
            rows, more = case_access.list_person_cases(
                get_supabase(), tenant_id, viewer.person_id,
                process_id=process_id, limit=INSTANCE_LIST_MAX, mine_only=mine_only,
            )
            if more:
                return _json({
                    "instances": rows,
                    "notice": f"건이 더 있을 수 있습니다. 최근 {len(rows)}건만 실었습니다. process_id 로 좁혀 다시 조회하세요.",
                })
            return _json(rows)
        if viewer.own_case_id:
            return _json(case_access.list_own_cases(
                get_supabase(), tenant_id, viewer.own_case_id, process_id=process_id
            ))
        return _err(_UNKNOWN_VIEWER)
    except Exception as e:
        logger.error("[get_instance_list] %s", e)
        return _err(_LOOKUP_FAILED)


# ---------------------------------------------------------------------------
# 6. get_todolist
# ---------------------------------------------------------------------------
def _todos_of(tenant_id: str, column: str, ids: list[str]) -> list[dict]:
    sb = get_supabase()
    return case_access.read_all(
        lambda: sb.table("todolist").select("*").eq("tenant_id", tenant_id).in_(column, ids).order("start_date").order("id")
    )


@tool(parse_docstring=True)
def get_todolist(instance_ids: list[str]) -> str:
    """instance_ids의 활동 목록과 각 활동 output(실행 결과)을 조회한다.

    실행 결과/진행 상태 확인의 최종 단계에서 사용한다. 하위 건의 활동도 함께 돌려준다.
    지금 대화한 사람이 볼 수 있는 건만 나온다(get_instance_list 와 같은 기준). 업무 단계를 실행하는
    중이면 그 단계가 든 건과 하위 건만 나온다.

    Args:
        instance_ids: 프로세스 인스턴스 ID 목록.
    """
    tenant_id = _require_tenant_id()
    ids = list(dict.fromkeys(str(i) for i in instance_ids or [] if i))
    if not ids:
        return _err("instance_ids가 비어있습니다.")
    viewer = case_access.current_viewer()
    if not (viewer.person_id or viewer.own_case_id):
        return _err(_UNKNOWN_VIEWER)
    try:
        # 루트로 찾은 것(하위 건 포함)에 건 자신으로 찾은 것을 더한다 — 하위 건의 id 를 받았거나 루트가 비어 있는 행.
        by_id = {t.get("id"): t for t in _todos_of(tenant_id, "root_proc_inst_id", ids)}
        by_id.update((t.get("id"), t) for t in _todos_of(tenant_id, "proc_inst_id", ids))
        todos = sorted(by_id.values(), key=lambda t: (t.get("start_date") is None, str(t.get("start_date") or "")))

        if viewer.person_id:
            # 화면은 건마다 볼 수 있는지 정한다 — 하위 건의 단계도 그 하위 건을 볼 수 있을 때만 싣는다.
            seen = case_access.visible_case_ids(
                get_supabase(), tenant_id, viewer.person_id, [*ids, *(t.get("proc_inst_id") for t in todos)]
            )
            todos = [t for t in todos if t.get("proc_inst_id") in seen]
        else:
            todos = [t for t in todos if viewer.own_case_id in (t.get("root_proc_inst_id"), t.get("proc_inst_id"))]
            seen = {viewer.own_case_id, *(t.get("proc_inst_id") for t in todos)}
        missing = [i for i in ids if i not in seen]
        if not todos and len(missing) == len(ids):
            return _err("볼 수 있는 건을 찾지 못했습니다. get_instance_list 로 건을 먼저 확인하세요.")

        result: dict = {}
        for todo in todos:
            def_id = todo.get("proc_def_id", "unknown")
            inst_id = todo.get("proc_inst_id", "unknown")
            if def_id not in result:
                result[def_id] = {"processDefinitionId": def_id, "instances": {}}
            if inst_id not in result[def_id]["instances"]:
                result[def_id]["instances"][inst_id] = {"instanceId": inst_id, "activities": []}
            result[def_id]["instances"][inst_id]["activities"].append({
                "activityId": todo.get("activity_id"),
                "activityName": todo.get("activity_name"),
                "status": todo.get("status"),
                "startDate": todo.get("start_date"),
                "endDate": todo.get("end_date"),
                "userId": todo.get("user_id"),
                "output": todo.get("output"),
            })
        if missing:
            result["not_found_instance_ids"] = missing
        return _json(result)
    except Exception as e:
        logger.error("[get_todolist] %s", e)
        return _err(_LOOKUP_FAILED)


# ---------------------------------------------------------------------------
# 7. get_related_workitem_outputs
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_related_workitem_outputs() -> str:
    """워크아이템을 수행 시, 같은 루트 프로세스의 이전 완료 워크아이템 output을 입력 데이터로 쓰고 싶을 때 호출한다.

    인자 없이 호출한다. 현재 실행 중인 워크아이템과 같은 root_proc_inst_id를 가지면서
    output이 채워진(완료된) 다른 워크아이템들을 end_date 최근순(최신 완료 먼저)으로 반환한다.
    현재 워크아이템 자신과 아직 output이 없는 워크아이템은 결과에서 제외한다.
    실행 결과/진행 상태를 최종 확인할 때는 이 도구 대신 get_todolist 를 사용한다.
    """
    root_proc_inst_id = _current_root_proc_inst_id.get()
    if not root_proc_inst_id:
        return _err("현재 워크아이템의 root_proc_inst_id를 확인할 수 없습니다.")
    tenant_id = _require_tenant_id()
    viewer = case_access.current_viewer()
    if not (viewer.person_id or viewer.own_case_id):
        return _err(_UNKNOWN_VIEWER)
    current_workitem_id = _current_workitem_id.get()
    try:
        sb = get_supabase()

        def finished():
            q = (
                sb.table("todolist")
                .select("*")
                .eq("tenant_id", tenant_id)
                .eq("root_proc_inst_id", root_proc_inst_id)
                .not_.is_("output", "null")
            )
            if current_workitem_id:
                q = q.neq("id", current_workitem_id)
            return q.order("end_date", desc=True).order("id")

        todos = case_access.read_all(finished)
        if viewer.person_id:
            # 건의 대화(대화 id = 건 id)에서 부른 것 — 업무 단계 실행이 아니므로 말을 건 사람 기준으로 싣는다.
            seen = case_access.visible_case_ids(
                sb, tenant_id, viewer.person_id, (t.get("proc_inst_id") for t in todos)
            )
            todos = [t for t in todos if t.get("proc_inst_id") in seen]
        activities = [
            {
                "workitemId": todo.get("id"),
                "procInstId": todo.get("proc_inst_id"),
                "activityId": todo.get("activity_id"),
                "activityName": todo.get("activity_name"),
                "endDate": todo.get("end_date"),
                "output": todo.get("output"),
            }
            for todo in todos
        ]
        return _json(activities)
    except Exception as e:
        logger.error("[get_related_workitem_outputs] %s", e)
        return _err(_LOOKUP_FAILED)


# ---------------------------------------------------------------------------
# 8. get_organization
# ---------------------------------------------------------------------------
@tool(parse_docstring=True)
def get_organization() -> str:
    """테넌트 조직도(부서/팀/구성원 구조)를 조회한다.

    조직/팀 구성 질문에 대해 단독으로 호출하면 된다.
    """
    tenant_id = _require_tenant_id()
    try:
        resp = (
            get_supabase()
            .table("configuration")
            .select("value")
            .eq("tenant_id", tenant_id)
            .eq("key", "organization")
            .execute()
        )
        data = resp.data
        if data:
            value = data[0].get("value", {})
            chart = value.get("chart", value) if isinstance(value, dict) else value
            return _json(chart)
        return _err("조직도 정보를 찾을 수 없습니다.")
    except Exception as e:
        logger.error("[get_organization] %s", e)
        return _err(str(e))


# ---------------------------------------------------------------------------
# 9. execute_process
# ---------------------------------------------------------------------------
def _definition_of(tenant_id: str, process_definition_id: str) -> Optional[dict]:
    """프로세스 정의(definition). 읽지 못하면 None — 호출부는 검증 없이 진행한다."""
    try:
        resp = (
            get_supabase()
            .table("proc_def")
            .select("definition")
            .eq("tenant_id", tenant_id)
            .eq("id", process_definition_id)
            .execute()
        )
        definition = resp.data[0].get("definition") if resp.data else None
        if isinstance(definition, str):
            definition = json.loads(definition)
        return definition if isinstance(definition, dict) else None
    except Exception as e:  # noqa: BLE001 - 정의를 못 읽어도 실행 자체는 막지 않는다
        logger.warning("[execute_process] 정의 조회 실패(%s): %s", process_definition_id, e)
        return None


def _recent_start(
    tenant_id: str, process_definition_id: str, activity_id: str, user_uid: str, form_key: str, form_values: Any
) -> Optional[str]:
    """같은 사용자가 같은 정의 · 시작 단계 · 첫 폼 값으로 방금 시작한 인스턴스 id."""
    since = (datetime.now(timezone.utc) - timedelta(minutes=DUPLICATE_WINDOW_MINUTES)).isoformat()
    try:
        resp = (
            get_supabase()
            .table("todolist")
            .select("proc_inst_id,output,updated_at")
            .eq("tenant_id", tenant_id)
            .eq("proc_def_id", process_definition_id.lower())
            .eq("activity_id", activity_id)
            .eq("user_id", user_uid)
            .gte("updated_at", since)
            .order("updated_at", desc=True)
            .limit(20)
            .execute()
        )
        return find_duplicate(resp.data or [], form_key, form_values)
    except Exception as e:  # noqa: BLE001 - 확인하지 못하면 중복 방지 없이 진행한다
        logger.warning("[execute_process] 최근 실행 조회 실패: %s", e)
        return None


@tool(parse_docstring=True)
def execute_process(
    process_definition_id: str,
    activity_id: str,
    form_key: str,
    form_values: dict,
    role_mappings: Optional[list] = None,
    allow_duplicate: bool = False,
) -> str:
    """프로세스를 새로 시작한다(인스턴스 1개 생성). 요청 한 건당 정확히 한 번만 호출한다.

    activity_id/form_key 는 get_process_detail 의 start_activities(시작 단계) 값이어야 한다 —
    뒤 단계로 호출하면 거절된다(뒤 단계는 엔진이 이어서 진행한다). 같은 사용자가 같은 프로세스를
    같은 첫 폼 값으로 방금(10분 안) 시작했다면 새로 만들지 않고 already_started=true 와 그 인스턴스를
    돌려준다. 이 도구의 성공 결과(process_instance_id)를 받기 전에는 실행했다고 말하지 않는다.
    처음 실행하기 전에 process-execution 스킬을 읽고 그 순서(역할 배정·시작 폼)를 따른다.

    Args:
        process_definition_id: 프로세스 정의 ID.
        activity_id: 시작 단계 액티비티 ID(start_activities 의 activity_id).
        form_key: 시작 단계 폼 ID(start_activities 의 form_key).
        form_values: 시작 폼에 넣을 값. 키는 get_form_fields 의 fields_json key.
        role_mappings: 역할 배정. [{"name": "<정의의 역할명>", "endpoint": "<사용자 uid>"}]. 빠진 역할은 정의 기본값으로 채운다.
        allow_duplicate: 사용자가 같은 값으로 한 번 더 실행해 달라고 분명히 말한 경우에만 true.
    """
    import httpx

    tenant_id = _require_tenant_id()
    user = _current_user.get() or {}
    user_uid = str(user.get("user_id") or "")
    user_email = str(user.get("user_email") or "")
    if not user_uid or not user_email:
        return _err("현재 사용자 정보를 알 수 없어 실행할 수 없습니다.")

    form_key = normalize_form_key(form_key)
    definition = _definition_of(tenant_id, process_definition_id)

    rejected = check_start_activity(definition, activity_id)
    if rejected:
        logger.warning("[execute_process] 시작 단계가 아님: %s", activity_id)
        return _json(rejected)

    if not allow_duplicate:
        existing = _recent_start(tenant_id, process_definition_id, activity_id, user_uid, form_key, form_values)
        if existing:
            return _json({
                "process_instance_id": existing,
                "already_started": True,
                "message": "같은 값으로 방금 시작한 인스턴스가 있어 새로 만들지 않았습니다. "
                "이 인스턴스를 안내하고 execute_process 를 다시 호출하지 마세요.",
            })

    start_role = next(
        (a["role"] for a in describe_start(definition) if a["activity_id"] == activity_id), ""
    )
    process_instance_id = f"{process_definition_id}.{uuid.uuid4()}"
    input_data = {
        "process_definition_id": process_definition_id.lower(),
        "process_instance_id": process_instance_id,
        "activity_id": activity_id,
        "form_values": {form_key: form_values or {}},
        "role_mappings": normalize_role_mappings(
            role_mappings, definition, user_uid=user_uid, start_role=start_role
        ),
        "answer": "",
        "user_id": user_uid,
        "username": str(user.get("user_name") or user_email),
        "email": user_email,
        "tenant_id": tenant_id,
        "version_tag": "major",
        "version": None,
        "source_list": [],
    }
    headers = {
        # completion 은 테넌트를 X-Forwarded-Host 의 첫 라벨로 가린다(regression_client 와 같다).
        "X-Forwarded-Host": tenant_id,
        "subdomain": tenant_id,
        "Content-Type": "application/json",
    }
    if user.get("user_jwt"):
        headers["Authorization"] = f"Bearer {user['user_jwt']}"
    try:
        with httpx.Client(timeout=60.0) as client:
            response = client.post(f"{_COMPLETION_URL}/complete", json={"input": input_data}, headers=headers)
        if response.status_code >= 400:
            return _err(f"실행 API 가 {response.status_code} 를 돌려줬습니다: {response.text[:300]}")
        result = response.json() if response.content else {}
    except Exception as e:  # noqa: BLE001
        logger.error("[execute_process] %s", e)
        return _err(f"실행 API 호출 실패: {e}")

    if not isinstance(result, dict):
        result = {"result": result}
    result["process_instance_id"] = process_instance_id
    result["message"] = "프로세스를 시작했습니다. 이후 단계는 엔진이 진행합니다."
    return _json(result)


# ---------------------------------------------------------------------------
# 도구 목록 export
# ---------------------------------------------------------------------------
#: 건을 찾는 도구. MCP 서버가 같은 이름으로 주는 것 대신 늘 이것을 쓴다(core/llm/mcp.py) — 어느 에이전트에서
#: 부르든 같은 기준으로 찾는다.
CASE_LOOKUP_TOOLS = {t.name: t for t in (get_instance_list, get_todolist, get_related_workitem_outputs)}


def get_bpm_tools() -> list:
    return [
        get_current_user,
        get_process_list,
        get_process_detail,
        get_form_fields,
        get_instance_list,
        get_todolist,
        get_related_workitem_outputs,
        get_organization,
        execute_process,
    ]
