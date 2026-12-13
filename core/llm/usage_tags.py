"""LiteLLM 사용량 꼬리표 — 요청 metadata 의 `llm_tags` · `llm_user` 를 이 요청의 모델 호출마다 붙인다.

Process GPT Lite(change llm-usage-tags, 2026-12-13)는 모든 모델 호출에 기능 · 일 · 프로젝트 · 회사 꼬리표
(`feature:chat` · `job:schedule_run` · `project:<id>` · `tenant:<id>`)와 사람 id 를 달아 LiteLLM 이 꼬리표별로
토큰 · 비용을 모으게 한다. Lite 가 이 서비스에 일을 맡길 때도 같은 것을 요청 metadata 로 넘긴다(Lite lib/agentMeta.js
labelMeta). 이 서비스는 그 요청 동안 만드는 모델(core/llm/model.py `_build_model`)의 머리에 싣는다:

- `x-litellm-tags`: 쉼표로 이은 꼬리표 — LiteLLM 이 chat/completions · responses 어느 경로든 `metadata.tags`
  (`litellm_metadata.tags`)로 옮기고 사용 기록(`LiteLLM_SpendLogs.request_tags`) · 일별 꼬리표 집계
  (`LiteLLM_DailyTagSpend`)에 남긴다(LiteLLM v1.82.3 litellm_pre_call_utils.py add_request_tag_to_metadata).
- `x-litellm-end-user-id`: 사람 id — LiteLLM 의 end user(auth_utils.py get_end_user_id_from_request_body 가 먼저 읽는 머리).
  누구의 일도 아니면(회사의 일) `system`. LiteLLM v1.82.3 은 end user 를 대지 않은 호출에 그 키가 앞서 가졌던 end user 를
  붙인다(그 키의 캐시가 처음 본 end user — Lite LUT-E-01 에서 회사의 폴더 색인이 한 사람의 것으로 셈해졌다). 그래서 이
  서비스의 모델 호출은 늘 한 사람을 댄다 — 꼬리표가 없는 요청(본판 업무 실행)도 `system` 으로.

본문은 건드리지 않는다: LiteLLM 이 아닌 OpenAI 호환 끝점은 모르는 머리를 무시한다. 값은 id 와 정해진 낱말만 받는다 —
모양이 아니면 다듬지 않고 버린다(이름 · 주소 · 제목 · 본문이 꼬리표로 새지 않게). 요청이 꼬리표를 주지 않으면(본판 채팅 ·
업무 실행) 꼬리표 머리는 없고 end user 만 `system` 이다.
"""
from __future__ import annotations

import contextvars
import re
from typing import Any

# feature · job · project · tenant 네 가지, 값은 id 나 정해진 낱말(쉼표 · 공백 · @ 없음)
_TAG = re.compile(r"^(feature|job|project|tenant):[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_USER = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_MAX_TAGS = 8
# 누구의 일도 아닌 호출의 end user(회사의 일) — Lite lib/usage.js NO_ONE 과 같은 낱말
NO_ONE = "system"

_LABELS: contextvars.ContextVar[tuple[tuple[str, ...], str]] = contextvars.ContextVar("llm_labels", default=((), ""))


def labels_from_metadata(metadata: Any) -> tuple[tuple[str, ...], str]:
    """요청 metadata → (꼬리표들, 사람 id). 목록이 아니거나 모양이 아닌 값은 버린다."""
    if not isinstance(metadata, dict):
        return (), ""
    raw = metadata.get("llm_tags")
    tags: list[str] = []
    if isinstance(raw, list):
        for t in raw[: _MAX_TAGS * 2]:
            if isinstance(t, str) and _TAG.match(t.strip()) and t.strip() not in tags:
                tags.append(t.strip())
    user = metadata.get("llm_user")
    user = user.strip() if isinstance(user, str) and _USER.match(user.strip()) else ""
    return tuple(tags[:_MAX_TAGS]), user


def set_llm_labels(tags: tuple[str, ...] | list[str], user: str = "") -> contextvars.Token:
    return _LABELS.set((tuple(tags or ()), user or ""))


def reset_llm_labels(token: contextvars.Token) -> None:
    _LABELS.reset(token)


def llm_label_headers() -> dict[str, str]:
    """지금 요청의 꼬리표 → 모델 클라이언트 머리(없으면 빈 dict)."""
    tags, user = _LABELS.get()
    # end user 는 늘 댄다 — 이 서비스는 Lite · 다른 서비스와 한 키를 같이 쓰므로, 대지 않으면 그 키에 앞서 붙은 남의 사람으로 셈해진다
    out = {"x-litellm-end-user-id": user or NO_ONE}
    if tags:
        out["x-litellm-tags"] = ",".join(tags)
    return out
