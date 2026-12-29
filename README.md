# process-gpt-deepagents

Process-GPT 의 딥 에이전트 실행체. 사용자의 요청을 받아 **샌드박스 컨테이너 안에서**
도구를 돌려 프로세스 정의·스킬·문서 같은 산출물을 만든다. 일은 두 군데로 들어온다.

| 입구 | 무엇 | 끄는 법 |
|---|---|---|
| `POST /chat/stream` | 화면의 채팅방에서 직접 — 토큰·도구·산출물을 SSE 로 돌려준다 | — |
| todolist 폴링 | 프로세스 워크아이템. SDK 가 큐를 긁어 같은 실행체에 넘긴다 | `DEEPAGENTS_PROCESS_POLLING=false` |

## 시작 방법

### 필요한 것

| | 왜 |
|---|---|
| Python 3.13 (`uv` 권장) | `.python-version` · `uv.lock` 기준 |
| **Docker 데몬** | 에이전트의 파일 작업과 코드 실행은 전부 샌드박스 컨테이너에서 돈다. 없으면 도구가 통째로 멎는다 |
| Supabase | 대화 이력(`chats`) · 워크아이템 · 스킬 등록. 로컬 인스턴스든 원격이든 상관없다 |
| LLM | `LLM_PROXY_URL`+`LLM_PROXY_API_KEY` 를 쓰거나, `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` 를 직접 준다. 모델 이름은 `LLM_MODEL` |
| memento (`:8005`) | **산출물 보관소.** 문서·이미지는 여기를 거쳐 비공개 버킷에 들어가고 서명 주소로 나간다. 없으면 파일을 만들어도 받을 길이 없다 |

### 1. 설치

```bash
uv sync                 # 또는: uv venv && uv pip install -r requirements.txt
cp .env.example .env    # 아래 값을 채운다
```

`.env` 에서 최소한 이 다섯 가지는 채워야 돈다 — `SUPABASE_URL` · `SUPABASE_KEY` ·
`LLM_MODEL` · LLM 자격증명(프록시 또는 API 키) · `MEMENTO_BASE_URL`.
나머지 항목의 뜻은 `.env.example` 에 주석으로 적혀 있다.

### 2. 띄우기

```bash
uv run python server.py
```

```
서버 시작: http://0.0.0.0:8888/chat/stream (todolist 폴링 켬)
```

포트는 `HOST`/`PORT` 로 바꾼다(기본 `0.0.0.0:8888`). 살아 있는지는 `/health` 로 본다 —
응답의 `busy` 는 지금 턴이 도는 중인지를 알린다(배포 도구가 파드를 내릴 때 참고한다).

```bash
curl -s localhost:8888/health
```

### 3. 화면에서 써 보기

`process-gpt-vue3` 를 `npm run dev` 로 띄우면(`:8088`) `/process-gpt-deepagents/**` 를
`127.0.0.1:8888` 로 프록시한다. 홈(`/definition-map`) 하단 채팅에서 에이전트를
**딥 에이전트**로 바꾸고 보내면 이 서버로 들어온다.

### 4. 샌드박스는 어디에 무엇을 두는가

에이전트가 만지는 파일은 호스트의 두 디렉터리가 컨테이너로 마운트된 것이다.

| 호스트 | 컨테이너 | |
|---|---|---|
| `workspace/` | `/workspace` (rw) | 방마다 `.bpmn/<room>/` 아래로 격리된다. 산출물이 여기 생긴다 |
| `skills/` | `/skills/<스킬>` (ro) | 스킬별로 따로 마운트한다 |

컨테이너 이름은 테넌트당 하나(`deepagent-sandbox-<tenant>`)이고 이미지는
`SANDBOX_IMAGE`(기본 `python:3.13-slim`)다. 전용 브리지 네트워크를 쓰는 이유는
`.env.example` 의 MTU 주석에 적어 뒀다 — 기본 브리지로는 GKE 등에서 `git clone` 이
매달리다 죽는다.

### 테스트

```bash
uv run pytest -q
```

`GITHUB_TOKEN` 이 없으면 스킬 저장소 API 테스트(`tests/test_github_skill_repo_api.py`
등)는 실패한다 — 그 밖의 실패는 진짜 실패다.

### 번들 시스템 스킬

`system-skills/process-gpt-system/` 의 스킬은 기동 때 `{SKILLS_DIRS}/process-gpt-system/` 로 복사돼
(`core/skills/local_system_skills.py`) **모든 테넌트**의 스킬 목록에 실린다. 에이전트는 description 을 보고
고른 스킬의 SKILL.md 를 `read_file` 로 읽는다(`metadata.include_tools` 의 도구는 관리자가 스킬 전용으로 지정했을 때 그 뒤에 보인다).

| 스킬 | 언제 |
|---|---|
| `bpmn-process-generation-skill` · `process-execution` · `bsc-strategy-interview` | 프로세스 설계 · 만들어 둔 프로세스 실행 · BSC 전략 인터뷰 |
| `stock-price-lookup` · `youtube-public-data` | 주가·지수 시세, 유튜브 공개 정보(키·연결 없이) |
| `connected-services` | 메일·캘린더·드라이브·Slack·GitHub·Notion 같은 바깥 서비스(연결 도구 → 공개 자료 → 내장 브라우저, 못 하면 빠진 연결 안내) |
| `hwpx-document` | 한글(.hwpx) 파일 만들기·양식 채우기 |
| `ieumoffice-live-edit` | 채팅 옆 이음오피스 편집기에 열린 문서를 그 화면에서 고치기 |
| `cadcraft-drawing` · `vectorcraft-graphics` · `photocraft-editing` · `soundcraft-audio` · `filmcraft-video` | ArtCraft 앱 도구로 도면·벡터·이미지·오디오·영상 |

이음오피스·ArtCraft 스킬은 Process GPT Lite 의 MCP 도구에 기댄다. 본문 첫 줄이 「이 도구들이 목록에 없으면 이 스킬을 쓰지 않는다」라
그 도구가 없는 테넌트에서는 쓰이지 않는다. 형식은 `tests/test_lite_knowledge_skills.py` 가, 고르는 정확도는
`tests/skill_selection_eval/`(개발·보류 문항 + LLM 채점기, 맨 위 주석에 쓰는 법)가 본다.

### 자주 막히는 자리

| 증상 | 원인 |
|---|---|
| 문서를 만들었다는데 받을 수 없다 | memento 가 안 떠 있거나 `MEMENTO_BASE_URL` 이 틀렸다 |
| `save-to-storage` 가 500, 로그에 `Bucket not found` | 산출물이 들어갈 **비공개 `artifacts` 버킷**이 없다. Supabase 에 만든다 |
| 하루 지난 방에서 받기를 누르면 404 | 산출물 카탈로그 등록이 실패해 `/artifact-url` 재발급이 막힌 것. memento 쪽 `knowledge_files.path` 컬럼이 있는지 본다 |
| 도구가 하나도 안 돌고 멎는다 | Docker 데몬이 없거나 권한이 없다 |
| 채팅은 되는데 워크아이템을 안 집는다 | `DEEPAGENTS_PROCESS_POLLING` 이 꺼져 있다 |

## 채팅 인프라는 SDK 가 소유한다

`/chat/stream`, `/chat/stream/attach`, `/chat/stop`, `/chat/steer`, `/health` 는 모두
`process-gpt-agent-sdk` 가 마운트한다(`server.py` 의 `mount_chat_routes`).
이 저장소에 남은 채팅 관련 코드는 에이전트 로직뿐이다.

| 이 저장소가 갖는 것 | 무엇 |
|---|---|
| `DeepAgentExecutor.should_supersede()` | 새 turn 이 이전 turn 을 대체하는지 이어가는지(HITL) |
| `DeepAgentExecutor.steer()` | 수정 지시를 지금 받을 수 있는지 판정한다(사람 확인 대기 중이면 거절) |
| `core/agents/steering.py` | 돌고 있는 실행의 다음 모델 판단에 그 지시를 얹는다(아래) |
| `core/chat/event_tap.py` | 이벤트를 흘려보내며 채팅방 컨텍스트로 증분 저장 |
| `core/chat/chat_room.py`, `hitl.py`, `activity.py` 등 | 채팅방 컨텍스트·HITL·활동 기록 |

## 수정 지시(스티어링)는 진행 중인 실행에 얹는다

작업 중에 사용자가 방향을 바꾸면, 실행을 취소하거나 다시 시작하지 않고 **돌고 있는
실행의 다음 모델 판단에** 그 지시를 얹는다. 요청 형태와 이벤트(`steer_accepted` /
`steer_applied`)는 SDK 가 소유하고, 이 저장소는 **언제 얹을지**를 정한다
(`core/agents/steering.py` 의 `SteeringMiddleware`).

얹는 자리는 `abefore_model` — 모델 노드 바로 앞이다. 도구가 도는 동안에는 이 훅이
불리지 않으므로 **도구를 중간에 끊지 않고**, 도구 호출과 결과가 반드시 짝지어진
지점이라 정합성을 따로 지킬 필요가 없다(짝이 깨지면 모델 API 자체가 그 대화를
거절한다). 반영이 늦어지는 만큼이 곧 남은 도구 실행 시간이다.

모델이 도구를 부르지 않고 답을 내놓으면 그 턴은 끝나고, 그 뒤로는 훅이 다시 불리지
않는다. 그래서 `aafter_model` 에서 한 번 더 확인해 남은 지시가 있으면 모델 노드로
되돌리고(`jump_to`), 없으면 그때 대기열을 닫는다 — 닫은 뒤의 접수 요청은 SDK 가
거절한다. **`@hook_config(can_jump_to=["model"])` 가 없으면 langchain 이 `jump_to` 를
조용히 무시한다** — 지시를 집어 가 놓고 반영은 안 되는 제일 나쁜 결과가 된다.

사람 확인(`request_human_input`)으로 멈춰 있는 방은 돌고 있는 실행이 없어 얹을 곳이
없다. `DeepAgentExecutor.steer()` 가 `awaiting_human_input` 으로 거절하고, 사용자는 그
질문에 답하는 기존 경로로 방향을 바꾼다.

미들웨어는 루트에만 붙는다. 하위 에이전트가 도는 동안 접수된 지시는 제어가 루트로
돌아온 뒤 반영된다 — 늦어질 뿐 유실되지 않는다.

## 운영 전제: 여러 파드가 대화를 나눠 받는다

진행 중인 turn 의 상태(SSE 구독자, 실행 중인 task, 수정 지시 접수함)는 프로세스
메모리에 있다. `asyncio.Task.cancel()` 은 그 task 를 만든 프로세스 안에서만
가능하므로, **진행 중인 turn 이 있는 대화의 요청은 그 turn 을 돌리는 파드에 닿아야 한다.**

SDK 의 넘겨주기(`process-gpt-agent-sdk` 0.12.0 `chat_owner`)가 그 전제를 만든다. 턴을
시작한 파드가 Redis 에 `chat:owner:{대화}` = 자기 주소를 적어 두고, 다른 파드에 떨어진
재접속 · 중지 · 수정 지시 · 같은 방의 새 질문을 그 파드로 그대로 넘긴다. 진행 중인 turn 이
없으면 어느 파드든 처리한다 — 대화 맥락은 Postgres 체크포인터와 채팅 이력에 있다.

```bash
CHAT_OWNER_FORWARDING=redis
REDIS_URL=redis://process-gpt-deepagents-redis:6379/0   # 또는 CHAT_OWNER_REDIS_URL
CHAT_OWNER_ADDRESS=http://$(POD_IP):8888                # 없으면 http://$POD_IP:$PORT
```

> 2026-09 ~ 2026-11 에는 대화마다 런너 Pod 를 띄우는 `process-gpt-session-router` 가 이
> 전제를 만들었다. 새 대화와 30분 쉰 대화마다 Pod 기동(16~40초)을 기다려야 했고, 그
> 동안 화면에 아무것도 오지 않았다. 서버형 에이전트는 한 프로세스가 여러 대화를 처리하도록
> 만들어져 있으므로(샌드박스는 테넌트당 하나, 맥락은 체크포인터) 다시 공유 파드로 돌렸다
> (process-gpt `docs/decisions/2026-11.md` D-1111-10). CLI 에이전트(codex, cliagents)는
> 여전히 대화별 Pod 를 쓴다.
>
> 넘겨주기를 켜지 않고 여러 레플리카로 띄우면 재접속 · 중지 · 수정 지시가 조용히 깨진다 —
> 요청이 그 turn 을 들고 있지 않은 파드에 떨어지면 "활성 스트림 없음" 으로 답한다.

### 채팅이 아닌 경로

`/skills/*` 와 `/api/internal/workspace-file` 은 세션에 매이지 않는다. 게이트웨이에서 이 경로들은
라우터를 거치지 않고 기존 Deployment 로 보낸다.

에이전트 **산출물**은 이 경로로 내주지 않는다. 채팅이든 폼(worklist)이든 SDK 의 공용
규약을 타고 비공개 버킷에 보관되며, 주소는 한 시간짜리 서명 주소다
(`core/chat/artifacts.py`). 예전에는 파일 내용을 이 서버(또는 Redis)에 담고 토큰 주소를
내줬는데, 그 시간이 지나거나 파드가 바뀌면 파일을 영영 받을 수 없었다.

## 공통 MCP 서버

Process GPT Lite 의 기본 도구(공유 폴더 · 패널 앱 · 프로세스 개선 · ArtCraft 앱 다섯 · 이음오피스 편집기)처럼
**모든 테넌트의 에이전트가 써야 하는 MCP 서버**는 테넌트마다 `tenants.mcp` 에 넣지 않고 이 서버의 환경
설정으로 한 번 준다. `fetch_tenant_mcp` 가 테넌트 설정에 합치므로 채팅 실행 · 업무(액티비티) 실행 ·
스킬 도구 카탈로그가 모두 같은 목록을 본다(`core/llm/mcp.py`).

| 변수 | 값 |
|---|---|
| `COMMON_MCP_SERVERS` | `mcpServers` 와 같은 모양의 JSON — `{이름: {url, type, headers, enabled, …}}`. `{"mcpServers": {...}}` 로 감싸도 된다 |
| `COMMON_MCP_SERVERS_FILE` | 그 JSON 을 담은 파일 경로(ConfigMap 을 마운트한 자리) |

- 둘 다 주면 합치고, 이름이 겹치면 `COMMON_MCP_SERVERS` 가 이긴다.
- 한 번만 파싱한다. 파일은 수정 시각 · 크기가 바뀌면 다음 요청에서 다시 읽는다 — ConfigMap 을
  디렉터리로 마운트하면(`subPath` 없이) 고친 값이 파드 재시작 없이 들어온다. 환경 변수는 파드를 다시 띄워야 바뀐다.
- JSON 이 잘못되면 내용은 남기지 않고 경고 한 줄만 남긴 뒤 무시한다(헤더에 비밀이 들어 있을 수 있다).
- **테넌트 항목이 이긴다.** 같은 이름이 `tenants.mcp` 에 있으면 그 항목을 쓴다. `url` · `command` 가 없는
  항목은 공통 항목 위에 덮어쓰므로, 한 테넌트만 끄려면 `"pgpt-photocraft": {"enabled": false}` 한 줄이면 된다.
- 헤더 · env 의 `{{user_jwt}}` · `{{user_email}}` 은 테넌트 항목처럼 요청한 사용자 값으로 바뀐다. 값이 없는
  요청(예: 사용자 토큰 없이 도는 업무)에서는 그 서버를 부르지 않고 뺀다(`[MCP] skip … but the request has none`).
- `process-gpt-mcp` 기본 주입은 그대로다. 공통 목록에 같은 이름이 있으면 그 항목이 쓰인다.
- `GET /mcp/common` 은 켜진 공통 서버의 **이름만** 돌려준다 — `{"servers": ["pgpt-folders", …]}`. 주소 · 헤더 ·
  env 는 내보내지 않으며 `/health` 처럼 인증 없이 열려 있다(클러스터 안에서만 닿는다). Lite 서버가 자기
  `/api/config` 에 "도구가 에이전트에 연결돼 있는지"를 알리려고 부른다. 같은 응답의 `capabilities` · `max_list_names` 는
  [요청마다 쓸 도구 정하기](#요청마다-쓸-도구-정하기)를 본다.

Process GPT Lite 서버(클러스터 안)의 도구를 모두 붙이는 예 — `type` 은 Lite 가 `tenants.mcp` 에 넣던 항목과 같은
`streamable-http` 다.

```json
{
  "pgpt-folders":   {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/folders",   "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-panelapps": {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/panelapps", "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-improve":   {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/improve",   "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-cadcraft":    {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/cadcraft",    "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-vectorcraft": {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/vectorcraft", "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-photocraft":  {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/photocraft",  "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-soundcraft":  {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/soundcraft",  "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-filmcraft":   {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/filmcraft",   "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}},
  "pgpt-ieumoffice-live-editor": {"url": "http://process-gpt-lite-server.default.svc.cluster.local:8787/mcp/ieumoffice-live-editor", "type": "streamable-http", "headers": {"Authorization": "Bearer {{user_jwt}}"}}
}
```

Kubernetes 에서는 이 JSON 을 `process-gpt-deepagents-config` ConfigMap 의 `COMMON_MCP_SERVERS` 키로 넣으면
(Deployment 가 `envFrom` 으로 읽는다) 다음 롤아웃부터 붙는다. 재시작 없이 바꾸고 싶으면 별도 ConfigMap 을
디렉터리로 마운트하고 `COMMON_MCP_SERVERS_FILE` 로 그 파일을 가리킨다.

```bash
curl -s localhost:8888/mcp/common   # {"servers": ["pgpt-cadcraft", "pgpt-filmcraft", …]}
```

## 요청마다 쓸 도구 정하기

채팅 요청(A2A)의 `metadata` 에 도구 목록을 넣으면 그 턴에서 에이전트가 쓸 도구를 정할 수 있다. 목록은 해당 요청에만 적용되며,
요청이 끝나면 원래대로 돌아간다(`executor.py` · `core/llm/mcp.py` · `core/agents/tool_policy.py`).

| 키 | 값 | 뜻 |
|---|---|---|
| `allowed_tool_servers` | MCP 서버 이름 목록 | 이 서버의 도구만 쓴다 |
| `allowed_tools` | 도구 이름 목록 | 이 이름의 도구만 쓴다 — MCP 도구와 에이전트 기본 도구 모두 |
| `hidden_tool_servers` | MCP 서버 이름 목록 | 이 서버의 도구는 쓰지 않는다 |
| `hidden_tools` | 도구 이름 목록 | 이 이름의 도구는 쓰지 않는다 |

- **허용 목록**은 `allowed_tool_servers` · `allowed_tools` 중 하나라도 목록으로 받으면 켜진다. 그 턴에는 허용한 서버의
  MCP 도구와 이름으로 허용한 도구만 쓴다. 빠진 쪽은 빈 목록으로 보므로, 둘 다 비어 있으면 도구 없이 답한다. 두 키가 모두 없거나
  둘 다 목록이 아니면 지금처럼 모든 도구를 쓴다.
- **숨김 목록**은 허용 목록과 함께 받아도 그대로 적용되며, 둘이 겹치면 숨김 목록을 따른다.
- 이름 맞추기: MCP 도구는 서버 이름이 앞에 붙은 형태(`<server>_<tool>` 등)도 같은 도구로 본다. 에이전트 기본 도구는 이름이
  정확히 같아야 한다. 모르는 이름은 오류 없이 무시한다. 목록마다 앞의 50개까지만 읽는다.
- **에이전트 기본 도구**(이 서비스와 deepagents 가 스스로 붙이는 도구)에도 같은 규칙이 적용된다. 예: `fetch_webpage`,
  `request_human_input`(사람에게 묻기), `ls` · `read_file` · `write_file` · `edit_file` · `delete` · `glob` · `grep` ·
  `execute`(샌드박스 파일 · 명령), `write_todos`, `task`(서브에이전트). 예를 들어 `hidden_tools` 에 `request_human_input` 을
  넣으면 그 턴의 모델에는 사람에게 묻는 도구가 보이지 않는다.
- **서브에이전트**: `task` 를 쓸 수 없으면 서브에이전트를 넘기지 않는다. 쓸 수 있으면 서브에이전트(자동으로 붙는 범용
  서브에이전트 포함)에도 같은 목록이 적용된다.
- `allowed_tools` 가 비어 있으면 허용한 서버가 아닌 MCP 서버에는 연결하지 않는다.
- 모델에 보이지 않는 도구를 모델이 호출하더라도 실행하지 않고 「이 요청에서 쓸 수 없는 도구」라는 오류를 돌려준다.

```json
{"metadata": {"allowed_tool_servers": ["pgpt-browser"], "allowed_tools": ["fetch_webpage"], "hidden_tools": ["request_human_input"]}}
```

이 키를 모르는 예전 서비스는 목록을 무시하고 모든 도구를 쓴다. 따라서 클라이언트는 목록을 보내기 전에 `GET /mcp/common` 의
`capabilities` 로 이 서비스가 해당 키를 읽는지 확인한다. `max_list_names` 는 목록마다 읽는 이름 수다.

```bash
curl -s localhost:8888/mcp/common
# {"servers": ["pgpt-folders", …],
#  "capabilities": ["allowed_tool_servers", "allowed_tools", "hidden_tool_servers", "hidden_tools"],
#  "max_list_names": 50}
```

## 요청마다 모델 고르기(서명된 표)

채팅 요청의 `metadata.model_ticket` 에 서명된 표를 넣으면 그 요청만 다른 모델로 돈다(루트 · 서브에이전트 · 팀 고르기 모두).
Process GPT Lite 의 「더 높은 모델로」가 쓴다. 표의 꼴과 확인하는 것은 `core/llm/model_ticket.py` 머리말에 있다.

| 설정 | 뜻 | 기본값 |
|---|---|---|
| `MODEL_TICKET_SECRET` | 서명 비밀(32자 이상, 보내는 쪽과 같은 값) | 빈 값 = 꺼짐 |
| `MODEL_ALLOW_LIST` | 고를 수 있는 모델 이름(쉼표로 이음) | 빈 값 = 꺼짐 |
| `MODEL_RESPONSES_LIST` | 그 가운데 `/v1/responses` 로 부를 모델 | 빈 값 |

- 켜져 있으면 `GET /mcp/common` 의 `capabilities` 에 `model_ticket` 이 있고 `models` 에 지금 모델과 고를 수 있는 모델이 있다. 클라이언트는
  이것을 보고 표를 보낸다. 예전 서비스는 표를 모르므로, 확인하지 않고 보내면 기본 모델로 돈다.
- 표가 없으면 `LLM_MODEL` 을 쓴다. 표가 맞지 않으면(서명 · 기한 · 다른 사람 · 다른 대화 · 목록에 없는 모델) 돌리지 않고 오류로 끝낸다.
- `tool_start` 사건에는 MCP 도구가 스스로 읽기 전용인지 밝힌 경우에만 `read_only` 가 실린다.

## 요청한 사람의 모델 열쇠(X-LLM-Key)

채팅 요청(`/chat/stream`)의 머리에 LiteLLM 가상 키를 `X-LLM-Key` 로 보내면, 그 요청의 모델 호출(루트 · 서브에이전트 · 팀 고르기 · 프로세스 정의 고치기)이 모두 그 열쇠로 나간다
(`core/llm/request_key.py`). 쓴 양과 한도가 그 사람과 회사의 것이 된다. 꼬리표는 `X-LLM-Tags`(쉼표로 이음)로 함께 보낼 수 있고, 본문의
`metadata.llm_tags` 와 합쳐진다. Process GPT Lite 가 `PRO_LLM_KEYS=litellm` 일 때 두 머리를 보낸다.

- 머리가 없으면 `LLM_PROXY_API_KEY` 를 쓴다.
- 머리가 있으면 그 열쇠만 쓴다. 한도에 닿거나 열쇠가 거절되면 서버의 열쇠로 바꾸지 않고 그 일을 끝낸다. `LLM_PROXY_URL` 이 없으면 거절한다.
- 「요청마다 모델 고르기」로 고른 모델도 그 사람의 열쇠로 부른다. 그 열쇠가 그 모델을 쓸 수 있어야 한다.
- 에이전트에 따로 정한 모델은 이때 쓰지 않는다. 서브에이전트도 이 요청의 모델로 돈다.
- 꼬리표는 합쳐서 8개까지 싣는다. 머리의 것을 먼저 담는다.
- 꼴이 다른 열쇠(`sk-` 뒤에 영문 · 숫자 · `_` · `-` 16~256자가 아닌 값, 두 번 온 머리)는 아무 일도 하기 전에 400 으로 거절한다.
- 열쇠는 저장하지 않는다. 다음 요청은 열쇠를 다시 보내야 한다.
- 이 서비스 앞의 중계 서버는 두 머리를 그대로 넘겨야 한다.

끝난 까닭은 스트림의 `error` 사건에서 구분한다.

| 까닭 | `code` | `error` 글에 든 이름 |
|---|---|---|
| 한도에 닿음 | `quota_exceeded` | `BudgetExceededError` |
| 이 열쇠로 쓸 수 없는 모델 | `model_not_allowed` | `Error code: 403` |
| 열쇠를 받아들이지 않음 | `llm_key_refused` | `Error code: 401` |

## 모델 호출의 사용량 꼬리표(LiteLLM)

채팅 요청의 `metadata` 에 `llm_tags`(꼬리표 목록)를 넣으면, 그 요청 동안 만드는 모델(루트 · 서브에이전트 · 팀 고르기)이 LiteLLM 에
머리 `x-litellm-tags` 로 싣는다(`core/llm/usage_tags.py` · `core/llm/model.py`). LiteLLM 은 꼬리표별로 토큰과 비용을 모은다(사용 기록
`request_tags`, 일별 꼬리표 집계). Process GPT Lite 가 일을 맡길 때 기능 · 일 · 프로젝트 · 회사 · 사람 꼬리표를 넘긴다(Lite change
`llm-usage-tags`, 보는 법은 Lite 의 `docs/llm-usage-tags/README.md`).

```json
{"metadata": {"llm_tags": ["feature:mission", "job:schedule_run", "tenant:uengine", "user:8f0c2a8e-3b1d-4c55-9a7e-1f2d3c4b5a6e"]}}
```

- 꼬리표는 `feature:` · `job:` · `project:` · `tenant:` · `user:` · `run:`(실행 하나의 비용) · `pool:`(회사의 추가 사용량으로 나간 호출) 일곱 가지만, 값은 id 나 정해진 낱말(영문 · 숫자 · `.` `_` `-`, 쉼표 ·
  공백 · `@` 없음)만 받는다. 꼴이 아니면 다듬지 않고 버린다.
- 사람은 `user:<id>` 꼬리표다(사람이 없으면 Lite 가 `user:system`). LiteLLM 의 end user(`x-litellm-end-user-id` · `user` 필드)는 대지 않는다
  (2026-12-13 사용자 결정): 운영은 가상 키 하나를 여러 서비스가 같이 쓰고, LiteLLM v1.82.3 은 end user 를 대지 않은 호출에 그 키가
  처음 본 end user 를 붙이므로, end user 를 대면 다른 서비스의 호출까지 한 사람의 것으로 셈해진다.
- 꼬리표가 없는 요청(본판 채팅 · 업무 실행)은 머리가 없다.
- 본문은 건드리지 않는다 — LiteLLM 이 아닌 끝점은 이 머리를 무시한다.
