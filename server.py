import os
import sys

# --- Windows cp949 회피: 전체 프로세스를 Python UTF-8 모드로 강제 ---
# Windows 기본 로케일(cp949)에서는 MCP stdio 서브프로세스 stdout(UTF-8 JSON-RPC)·
# 파일 IO 등을 디코드할 때 "'cp949' codec can't decode byte 0xe2 ..." 오류가 난다.
# UTF-8 모드(-X utf8)가 아니면, 같은 인자에 -X utf8 을 붙여 자식 프로세스로 재실행하고
# 그 종료코드를 그대로 전파한다. (execv 대신 subprocess: uv run / Windows 에서 안전)
if os.name == "nt" and sys.flags.utf8_mode == 0:
    import subprocess

    os.environ["PYTHONUTF8"] = "1"
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(subprocess.call([sys.executable, "-X", "utf8", *sys.argv]))

import asyncio
import logging

import uvicorn
from dotenv import load_dotenv
from starlette.applications import Starlette

from processgpt_agent_sdk import ProcessGPTAgentServer

from core.api.mcp_router import routes as mcp_routes
from core.api.skills_router import routes as skills_routes
from core.api.skill_tools_router import routes as skill_tools_routes
from core.api.workspace_file import routes as workspace_file_routes
from core.llm.request_key import LLMKeyMiddleware
from core.skills.local_system_skills import seed_local_system_skills
from core.storage.checkpointer import ensure_checkpointer_ready
from executor import DeepAgentExecutor

load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 키가 있을 때만 추적을 켠다. 명시한 LANGSMITH_TRACING=false 가 이긴다.
if os.getenv("LANGSMITH_API_KEY"):
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_ENDPOINT", "https://api.smith.langchain.com")

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8888"))
AGENT_TYPE = "deepagents"
# todolist 폴링을 이 프로세스가 맡을지.
#
# 세션당 파드 배포에서는 꺼야 한다. 켜 두면 대화마다 뜨는 파드가 전부 워크아이템
# 소비자가 되어, 유휴 TTL 로 회수될 파드가 남의 일을 집어간다 — 그 파드가 사라지면
# 집어간 일도 같이 멎는다. 폴링은 수명이 긴 워크로드 하나가 맡는다
# (codex 는 CODEX_PROCESS_POLLING 과 process-gpt-codex-worker 로 같은 일을 한다).
PROCESS_POLLING = os.environ.get("DEEPAGENTS_PROCESS_POLLING", "true").strip().lower() not in (
    "false", "0", "no",
)

def build_app(server: ProcessGPTAgentServer) -> Starlette:
    app = Starlette(routes=[
        *skills_routes,
    *skill_tools_routes,
        *workspace_file_routes,
        # GET /mcp/common — 켜진 공통 MCP 서버 이름만(주소·헤더 없음). /health 처럼 인증 없이 연다.
        *mcp_routes,
    ])
    # 채팅 인프라 한 벌(/chat/stream · 재접속 · 중지 · /health)을 SDK 가 통째로 건다.
    # 유휴 SSE 하트비트와 테넌트 가드 미들웨어도 여기 포함된다. 이 저장소에 남은
    # 채팅 코드는 에이전트 로직(HITL 판단, 채팅방 컨텍스트 저장)뿐이다.
    #
    # 여러 파드가 대화를 나눠 받을 때는 CHAT_OWNER_FORWARDING=redis 로 SDK 의 넘겨주기를
    # 켠다 — 진행 중인 턴이 있는 대화의 재접속 · 중지 · 수정 지시 · 새 질문이 그 턴을
    # 돌리는 파드로 간다(README 「운영 전제」).
    #
    # /health 의 busy 필드는 지금 턴이 도는 중인지를 알린다 — 턴이 도는 파드를 내리면
    # 대화가 그대로 끊긴다.
    server.mount_chat_routes(
        app,
        health_path="/health",
        # worktree: 방 브랜치를 펼치고 턴 끝에 커밋한다(core/storage/worktree.py). Lite 가 이걸 보고
        # '이어서 작업'을 브랜치 위에서 돌릴지, 예전처럼 첨부로 넘길지 정한다.
        health_extra=lambda: {"agent_type": AGENT_TYPE, "worktree": True},
    )
    # 요청한 사람의 모델 열쇠(X-LLM-Key · X-LLM-Tags — core/llm/request_key.py). 나중에 더한 것이 바깥이라, 넘겨주기와 테넌트
    # 가드보다 먼저 꼴이 틀린 열쇠를 거절한다.
    app.add_middleware(LLMKeyMiddleware)
    return app


async def main() -> None:
    # DB_* 가 설정됐는데 체크포인트 저장소에 붙지 못하면 기동하지 않는다. 메모리
    # 저장으로 뜨면 재개·사람 답변이 다른 파드에서 반영되지 않는다(조용한 고장).
    await ensure_checkpointer_ready()

    try:
        synced = await asyncio.to_thread(seed_local_system_skills)
        logger.info("local-system-skills: 기동 시 %d개 스킬 시딩", synced)
    except Exception:
        logger.exception("local-system-skills: 기동 시 시딩 실패, 번들 시스템 스킬 없이 계속 진행")

    server = ProcessGPTAgentServer(
        agent_executor=DeepAgentExecutor(),
        agent_type=AGENT_TYPE,
        # 본문 tenant_id 가 executor → _get_skills(tenant_id) → 컨테이너 스킬 마운트까지
        # 그대로 흘러가므로 SDK 가드로 앞단에서 검증한다.
        tenant_auth=True,
    )

    app = build_app(server)

    uvicorn_server = uvicorn.Server(
        uvicorn.Config(app, host=HOST, port=PORT, log_level="info")
    )

    logger.info(
        "서버 시작: http://%s:%d/chat/stream (todolist 폴링 %s)",
        HOST, PORT, "켬" if PROCESS_POLLING else "끔",
    )

    all_tasks = [asyncio.create_task(uvicorn_server.serve())]
    if PROCESS_POLLING:
        all_tasks.append(asyncio.create_task(server.run()))

    # 어느 한쪽이 SIGINT/SIGTERM 으로 종료되면 나머지 task 도 취소한다.
    done, pending = await asyncio.wait(all_tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    logger.info("서버 종료 완료")


if __name__ == "__main__":
    asyncio.run(main())
