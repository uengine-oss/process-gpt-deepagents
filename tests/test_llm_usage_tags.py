"""LiteLLM 사용량 꼬리표(요청 metadata.llm_tags · llm_user → 모델 클라이언트 머리).

Process GPT Lite(change llm-usage-tags, 2026-12-13)가 일을 맡길 때 넘기는 기능 · 일 · 프로젝트 · 회사 꼬리표와 사람 id 를, 이
요청 동안 만드는 모델이 LiteLLM 에 `x-litellm-tags` · `x-litellm-end-user-id` 머리로 싣는다. 값은 id 와 정해진 낱말만 —
모양이 아니면 버린다. 요청이 꼬리표를 주지 않으면 꼬리표 머리는 없고 end user 만 `system`(같은 키의 앞선 사람으로 셈해지지 않게).
"""
from __future__ import annotations

import contextvars

import pytest

from core.llm.usage_tags import labels_from_metadata, llm_label_headers, reset_llm_labels, set_llm_labels

PERSON = "8f0c2a8e-3b1d-4c55-9a7e-1f2d3c4b5a6e"
ROOM = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


def test_labels_from_metadata_keeps_ids_and_words_only():
    tags, user = labels_from_metadata({
        "llm_tags": ["feature:chat", "job:schedule_run", f"project:{ROOM}", "tenant:uengine", "feature:chat",
                     "name:김철수", "feature:메일", "project:a,b", "tenant:kim@corp.com", 3, ""],
        "llm_user": PERSON,
    })
    assert tags == ("feature:chat", "job:schedule_run", f"project:{ROOM}", "tenant:uengine")
    assert user == PERSON
    # 주소는 사람 id 가 아니다 — 다듬지 않고 버린다
    assert labels_from_metadata({"llm_tags": "feature:chat", "llm_user": "kim@corp.com"}) == ((), "")
    assert labels_from_metadata(None) == ((), "")
    assert labels_from_metadata({}) == ((), "")


def test_headers_follow_the_request_and_reset():
    # 꼬리표가 없는 요청(본판 업무 실행): 꼬리표 머리는 없고 end user 는 system — 같은 키의 앞선 사람으로 셈해지지 않게
    assert llm_label_headers() == {"x-litellm-end-user-id": "system"}
    token = set_llm_labels(("feature:mail", "job:mail_poll", "tenant:uengine"), PERSON)
    try:
        assert llm_label_headers() == {
            "x-litellm-tags": "feature:mail,job:mail_poll,tenant:uengine",
            "x-litellm-end-user-id": PERSON,
        }
    finally:
        reset_llm_labels(token)
    assert llm_label_headers() == {"x-litellm-end-user-id": "system"}


@pytest.mark.asyncio
async def test_requests_do_not_share_labels():
    import asyncio

    async def one(tags, user):
        set_llm_labels(tags, user)
        await asyncio.sleep(0.01)
        return llm_label_headers()

    a, b = await asyncio.gather(
        asyncio.create_task(one(("feature:chat",), PERSON), context=contextvars.copy_context()),
        asyncio.create_task(one(("feature:mission", "job:schedule_run"), ""), context=contextvars.copy_context()),
    )
    assert a == {"x-litellm-tags": "feature:chat", "x-litellm-end-user-id": PERSON}
    # 사람이 없는 요청(회사의 일)도 end user 를 댄다 — 대지 않으면 LiteLLM 이 그 키의 앞선 end user 를 붙인다
    assert b == {"x-litellm-tags": "feature:mission,job:schedule_run", "x-litellm-end-user-id": "system"}


def test_build_model_carries_the_labels(monkeypatch):
    from core.llm import model as model_mod

    monkeypatch.setenv("LLM_PROXY_URL", "http://litellm-proxy:4000/v1")
    monkeypatch.setenv("LLM_PROXY_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    token = set_llm_labels(("feature:chat", f"project:{ROOM}", "tenant:uengine"), PERSON)
    try:
        m = model_mod._build_model()
        assert m.default_headers["x-litellm-tags"] == f"feature:chat,project:{ROOM},tenant:uengine"
        assert m.default_headers["x-litellm-end-user-id"] == PERSON
    finally:
        reset_llm_labels(token)
    # 꼬리표가 없는 요청(본판 채팅 · 업무 실행): 꼬리표 머리는 없고 end user 는 system
    plain = model_mod._build_model().default_headers or {}
    assert "x-litellm-tags" not in plain and plain.get("x-litellm-end-user-id") == "system"
