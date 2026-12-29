"""LiteLLM 사용량 꼬리표 — 요청 metadata 의 `llm_tags` 를 이 요청의 모델 호출마다 붙인다.

Process GPT Lite(change llm-usage-tags, 2026-12-13)는 모든 모델 호출에 기능 · 일 · 프로젝트 · 회사 · 사람 꼬리표
(`feature:chat` · `job:schedule_run` · `project:<id>` · `tenant:<id>` · `user:<id>`, 사람이 없으면 `user:system`)를 달아
LiteLLM 이 꼬리표별로 토큰 · 비용을 모으게 한다. Lite 가 이 서비스에 일을 맡길 때도 같은 꼬리표를 요청 metadata 로 넘긴다
(Lite lib/agentMeta.js labelMeta). 이 서비스는 그 요청 동안 만드는 모델(core/llm/model.py `_build_model`)의 머리에 싣는다:

- `x-litellm-tags`: 쉼표로 이은 꼬리표 — LiteLLM 이 chat/completions · responses 어느 경로든 `metadata.tags`
  (`litellm_metadata.tags`)로 옮기고 사용 기록(`LiteLLM_SpendLogs.request_tags`) · 일별 꼬리표 집계
  (`LiteLLM_DailyTagSpend`)에 남긴다(LiteLLM v1.82.3 litellm_pre_call_utils.py add_request_tag_to_metadata).

사람은 LiteLLM 의 end user 가 아니라 `user:` 꼬리표다(2026-12-13 사용자 결정 — 채팅). 운영은 가상 키 하나를 Lite · 이 서비스 ·
다른 서비스가 같이 쓰는데, LiteLLM v1.82.3 은 end user 를 대지 않은 호출에 그 키의 인증 캐시가 처음 본 end user 를 붙인다
(Lite LUT-E-01). end user 를 대기 시작하면 다른 서비스의 호출까지 한 사람의 것으로 셈해지므로, end user 는 대지 않는다.

본문은 건드리지 않는다: LiteLLM 이 아닌 OpenAI 호환 끝점은 모르는 머리를 무시한다. 값은 id 와 정해진 낱말만 받는다 —
모양이 아니면 다듬지 않고 버린다(이름 · 주소 · 제목 · 본문이 꼬리표로 새지 않게). 요청이 꼬리표를 주지 않으면(본판 채팅 ·
업무 실행) 머리도 없다.
"""
from __future__ import annotations

import contextvars
import re
from typing import Any

# feature · job · project · tenant · user · run(실행 하나의 비용 — Lite change raise-model-and-learn) · pool(회사의 추가 사용량으로
# 나간 호출 — `pool:extra`) 일곱 가지, 값은 id 나 정해진 낱말(쉼표 · 공백 · @ 없음)
_TAG = re.compile(r"^(feature|job|project|tenant|user|run|pool):[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MAX_TAGS = 8

_LABELS: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar("llm_labels", default=())


def labels_from_metadata(metadata: Any) -> tuple[str, ...]:
    """요청 metadata → 꼬리표들. 목록이 아니거나 모양이 아닌 값은 버린다."""
    if not isinstance(metadata, dict):
        return ()
    raw = metadata.get("llm_tags")
    tags: list[str] = []
    if isinstance(raw, list):
        for t in raw[: _MAX_TAGS * 2]:
            if isinstance(t, str) and _TAG.match(t.strip()) and t.strip() not in tags:
                tags.append(t.strip())
    return tuple(tags[:_MAX_TAGS])


def merge_labels(*groups: tuple[str, ...]) -> tuple[str, ...]:
    """머리(X-LLM-Tags)와 본문(metadata.llm_tags)으로 온 꼬리표를 하나로 — 같은 것은 한 번만."""
    return tuple(dict.fromkeys(t for g in groups for t in g))[:_MAX_TAGS]


def set_llm_labels(tags: tuple[str, ...] | list[str]) -> contextvars.Token:
    return _LABELS.set(tuple(tags or ()))


def reset_llm_labels(token: contextvars.Token) -> None:
    _LABELS.reset(token)


def llm_label_headers() -> dict[str, str]:
    """지금 요청의 꼬리표 → 모델 클라이언트 머리(없으면 빈 dict)."""
    tags = _LABELS.get()
    return {"x-litellm-tags": ",".join(tags)} if tags else {}
