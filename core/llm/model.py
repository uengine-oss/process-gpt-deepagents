import os

from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

from .model_ticket import request_model, uses_responses_api
from .request_key import KeyNotUsableError, RequestKeyChatOpenAI, request_llm_key
from .usage_tags import llm_label_headers


def _use_responses_api() -> bool | None:
    # 추론 모델은 chat/completions 에서 도구 호출을 거부하므로 /v1/responses 로 보낸다(opt-in).
    # 끄면 None 으로 둬 langchain-openai 기본 판단을 그대로 따른다.
    # 요청이 고른 모델(core/llm/model_ticket.py)은 그 모델의 목록(MODEL_RESPONSES_LIST)만 본다 — 기본 모델의 설정과 다를 수 있다.
    chosen = request_model()
    if chosen:
        return True if uses_responses_api(chosen) else None
    if os.getenv("LLM_USE_RESPONSES_API", "").strip().lower() in ("true", "1", "yes"):
        return True
    return None


def _build_model():
    proxy_url = os.getenv("LLM_PROXY_URL")
    proxy_key = os.getenv("LLM_PROXY_API_KEY")
    llm_model = request_model() or os.getenv("LLM_MODEL")

    # 이 요청의 LiteLLM 사용량 꼬리표(요청 metadata llm_tags — core/llm/usage_tags.py): 모델은 요청마다 만들어지므로
    # 그 요청의 것만 실린다. 요청이 주지 않으면 머리도 없다.
    label_headers = llm_label_headers() or None

    # 요청한 사람의 열쇠(머리 X-LLM-Key — core/llm/request_key.py)가 왔으면 그 열쇠로만 부른다. 고른 모델(model_ticket)도 같은 열쇠다.
    # 아래 다른 열쇠나 다른 끝점으로 넘어가지 않는다.
    person_key = request_llm_key()
    if person_key is not None:
        if not proxy_url:
            raise KeyNotUsableError()
        return RequestKeyChatOpenAI(
            model=llm_model or "gpt-4o",
            base_url=proxy_url,
            api_key=person_key,
            timeout=180,
            max_retries=2,
            use_responses_api=_use_responses_api(),
            default_headers=label_headers,
        )

    if proxy_url and proxy_key:
        return ChatOpenAI(
            model=llm_model or "gpt-4o",
            base_url=proxy_url,
            api_key=proxy_key,
            timeout=180,
            max_retries=2,
            use_responses_api=_use_responses_api(),
            default_headers=label_headers,
        )

    if os.getenv("ANTHROPIC_API_KEY"):
        return ChatAnthropic(
            model_name=llm_model or "claude-sonnet-4-6",
            api_key=os.getenv("ANTHROPIC_API_KEY"),
            timeout=180,
            max_retries=2,
        )

    if os.getenv("OPENAI_API_KEY"):
        return ChatOpenAI(
            model=llm_model or "gpt-4o",
            api_key=os.getenv("OPENAI_API_KEY"),
            timeout=180,
            max_retries=2,
            use_responses_api=_use_responses_api(),
            default_headers=label_headers,
        )

    raise ValueError(
        "No LLM credentials found. "
        "Set LLM_PROXY_URL+LLM_PROXY_API_KEY, ANTHROPIC_API_KEY, or OPENAI_API_KEY."
    )
