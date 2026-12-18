"""실제 화면 시험(tests/live/stage_form_file_ui.mjs)용 — 이 저장소의 deepagents 를 시험 실행기 이름으로 띄운다(코드 수정 없음).

같은 DB 를 쓰는 다른 deepagents(폴링 켬)가 agent_orch='deepagents' 할 일을 테넌트와 상관없이 집어 가므로, 시험 정의의 에이전트 단계는
orchestration='deepagents-sff' 로 두고 이 인스턴스는 그 이름으로 폴링한다. 실행기 · 내려받기 · 샌드박스는 이 저장소 코드 그대로다.

    HOST=127.0.0.1 PORT=8898 DEEPAGENTS_PROCESS_POLLING=true .venv/bin/python tests/live/stage_form_file_ui_server.py
"""
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))
import server  # noqa: E402

server.AGENT_TYPE = os.environ.get("SFF_AGENT_TYPE", "deepagents-sff")
asyncio.run(server.main())
