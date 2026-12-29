"""LiteLLM 사용량 꼬리표(요청 metadata.llm_tags → 모델 클라이언트 머리 x-litellm-tags).

Process GPT Lite(change llm-usage-tags, 2026-12-13)가 일을 맡길 때 넘기는 기능 · 일 · 프로젝트 · 회사 · 사람 꼬리표를, 이
요청 동안 만드는 모델이 LiteLLM 에 `x-litellm-tags` 머리로 싣는다. 사람은 `user:<id>` 꼬리표이고 LiteLLM 의 end user 는
대지 않는다(2026-12-13 사용자 결정 — 공유 키에서 다른 서비스와 섞이지 않게). 값은 id 와 정해진 낱말만 — 모양이 아니면 버린다.
요청이 주지 않으면 머리도 없다(본판 채팅 · 업무 실행은 그대로).
"""
from __future__ import annotations

import contextvars

import pytest

from core.llm.usage_tags import labels_from_metadata, llm_label_headers, reset_llm_labels, set_llm_labels

PERSON = "8f0c2a8e-3b1d-4c55-9a7e-1f2d3c4b5a6e"
ROOM = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


def test_labels_from_metadata_keeps_ids_and_words_only():
    tags = labels_from_metadata({
        "llm_tags": ["feature:chat", "job:schedule_run", f"project:{ROOM}", "tenant:uengine", f"user:{PERSON}", "feature:chat",
                     "name:김철수", "feature:메일", "project:a,b", "tenant:kim@corp.com", "user:kim@corp.com", 3, ""],
    })
    assert tags == ("feature:chat", "job:schedule_run", f"project:{ROOM}", "tenant:uengine", f"user:{PERSON}")
    assert labels_from_metadata({"llm_tags": [f"run:{ROOM}", "run:회의"]}) == (f"run:{ROOM}",)
    # 목록이 아니면 꼬리표 없음
    assert labels_from_metadata({"llm_tags": "feature:chat"}) == ()
    assert labels_from_metadata(None) == ()
    assert labels_from_metadata({}) == ()


def test_headers_follow_the_request_and_reset():
    # 꼬리표가 없는 요청(본판 업무 실행): 머리가 없다 — end user 도 대지 않는다
    assert llm_label_headers() == {}
    token = set_llm_labels(("feature:mail", "job:mail_poll", "tenant:uengine", f"user:{PERSON}"))
    try:
        assert llm_label_headers() == {"x-litellm-tags": f"feature:mail,job:mail_poll,tenant:uengine,user:{PERSON}"}
    finally:
        reset_llm_labels(token)
    assert llm_label_headers() == {}


@pytest.mark.asyncio
async def test_requests_do_not_share_labels():
    import asyncio

    async def one(tags):
        set_llm_labels(tags)
        await asyncio.sleep(0.01)
        return llm_label_headers()

    a, b = await asyncio.gather(
        asyncio.create_task(one(("feature:chat", f"user:{PERSON}")), context=contextvars.copy_context()),
        asyncio.create_task(one(("feature:mission", "job:schedule_run", "user:system")), context=contextvars.copy_context()),
    )
    assert a == {"x-litellm-tags": f"feature:chat,user:{PERSON}"}
    assert b == {"x-litellm-tags": "feature:mission,job:schedule_run,user:system"}


def test_build_model_carries_the_labels(monkeypatch):
    from core.llm import model as model_mod

    monkeypatch.setenv("LLM_PROXY_URL", "http://litellm-proxy:4000/v1")
    monkeypatch.setenv("LLM_PROXY_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    token = set_llm_labels(("feature:chat", f"project:{ROOM}", "tenant:uengine", f"user:{PERSON}"))
    try:
        m = model_mod._build_model()
        assert m.default_headers["x-litellm-tags"] == f"feature:chat,project:{ROOM},tenant:uengine,user:{PERSON}"
        assert "x-litellm-end-user-id" not in m.default_headers
    finally:
        reset_llm_labels(token)
    # 꼬리표가 없는 요청(본판 채팅 · 업무 실행): 머리를 싣지 않는다
    plain = model_mod._build_model().default_headers or {}
    assert "x-litellm-tags" not in plain and "x-litellm-end-user-id" not in plain
