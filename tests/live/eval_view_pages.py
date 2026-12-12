"""그림만 든 PDF 를 실제 모델이 직접 보고 답하는지 — 실제 모델 평가(pytest 가 모으지 않는 파일, 손으로 돌린다).

2026-12-12 운영(Lite 「AI 광고 자판기」): 슬라이드 PDF 가 그림뿐이라 모델이 OCR 로 갔다가 멈췄다(core/chat/page_view.py).
운영과 같은 모델 설정(LLM_PROXY_URL · LLM_PROXY_API_KEY · LLM_MODEL — core/llm/model.py _build_model)과 같은 미들웨어
(PageViewMiddleware · ToolContentBlockSanitizerMiddleware)로 create_deep_agent 를 만들고, tests/fixtures/pages/slides-ko.pdf
(지어낸 가나정밀 기획안 3쪽, 글자 층 없음)를 작업 공간에 둔 채 묻는다. 사례마다
  - 모델이 read_file 또는 view_pages 로 그 PDF 를 열었는가(execute 로 tesseract 를 부르지 않았는가)
  - 답에 기대한 말(숫자 · 이름)이 있는가
를 본다. 모두 맞으면 통과. 키는 환경 변수로만 받고 출력하지 않는다.

    cd <process-gpt-deepagents> && LLM_PROXY_URL=… LLM_PROXY_API_KEY=… LLM_MODEL=claude-opus-5-5 \\
      .venv/bin/python tests/live/eval_view_pages.py [--n 3]
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CASES = [
    {"ask": "/workspace/slides-ko.pdf 슬라이드에서 자판기 한 대의 월 광고비는 얼마야? 숫자만 답해.", "want": ["14,000"]},
    {"ask": "/workspace/slides-ko.pdf 를 읽고, 첫 달 목표 자판기 대수와 발표자 이름을 알려 줘.", "want": ["30", "윤가람"]},
    {"ask": "/workspace/slides-ko.pdf 2쪽의 시스템 구성 세 가지를 차례로 적어 줘.", "want": ["입력", "처리기", "출력"]},
]


async def one(case: dict) -> dict:
    from deepagents import create_deep_agent
    from deepagents.backends.filesystem import FilesystemBackend
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from core.chat import page_view as pv
    from core.llm.model import _build_model
    from core.llm.tool_content_sanitizer import ToolContentBlockSanitizerMiddleware

    root = Path(tempfile.mkdtemp())
    (root / "workspace").mkdir()
    shutil.copy(ROOT / "tests/fixtures/pages/slides-ko.pdf", root / "workspace/slides-ko.pdf")
    backend = FilesystemBackend(root_dir=root, virtual_mode=True)
    pv.use_backend(backend)
    try:
        graph = create_deep_agent(
            model=_build_model(), tools=[pv.view_pages], backend=backend, checkpointer=InMemorySaver(),
            system_prompt="You are a helpful assistant. Reply in Korean.",
            middleware=[pv.PageViewMiddleware(), ToolContentBlockSanitizerMiddleware()],
        )
        state = await graph.ainvoke({"messages": [{"role": "user", "content": case["ask"]}]}, config={"configurable": {"thread_id": "eval"}})
    finally:
        pv.use_backend(None)
        shutil.rmtree(root, ignore_errors=True)
    calls = [c["name"] for m in state["messages"] if isinstance(m, AIMessage) for c in (m.tool_calls or [])]
    answer = str(state["messages"][-1].content)
    opened = any(n in ("read_file", "view_pages") for n in calls)
    ocr = any(n == "execute" for n in calls)
    missing = [w for w in case["want"] if w not in answer]
    return {"ask": case["ask"], "calls": calls, "opened": opened, "ocr": ocr, "missing": missing, "ok": opened and not ocr and not missing, "answer": answer[:300]}


async def main(n: int) -> int:
    rows = []
    for run in range(1, n + 1):
        for case in CASES:
            r = await one(case)
            rows.append(r)
            print(f"{'ok  ' if r['ok'] else 'FAIL'} run {run} calls={r['calls']} missing={r['missing']} :: {r['answer'][:120]!r}")
    good = sum(1 for r in rows if r["ok"])
    print(f"\n{len(rows)}건 중 {good}건 맞음 — {'통과' if good == len(rows) else '미달'}")
    return 0 if good == len(rows) else 1


if __name__ == "__main__":
    n = int(sys.argv[sys.argv.index("--n") + 1]) if "--n" in sys.argv else 1
    raise SystemExit(asyncio.run(main(n)))
