# 설계 — 일의 「누가」를 로그인으로 확인한 사람으로

- 상태: 구현함(2026-12-27, 가지 `feat/actor-from-login`, `feat/case-lookup-by-asker` 위)
- 스펙: `specs/acting-person/spec.md`

## Goals / Non-Goals

- Goals
  - 채팅에서 하는 일의 사용자를 한 자리에서, 로그인으로 정한다.
  - 도구 서버의 건 찾기가 채팅과 같은 건을 돌려주고, 일을 새로 만드는 도구가 같은 사람을 쓴다.
  - 스킬 API 가 남기는 작성자와 요청자가 같은 사람이다.
  - 사람 없이 도는 업무 단계 실행은 그대로다.
- Non-Goals
  - 데이터베이스 권한 규칙, 공통 부품(process-gpt-agent-sdk).
  - 프로세스 실행 엔진(process-gpt-completion)의 API.

## Decisions

### D1. 사용자를 정하는 자리는 `core/identity.py` 하나

`executor._execute` 가 턴을 시작할 때 `chat_actor` 로 id · 메일 · 이름을 정하고, 그 값을 건 조회 기준, 스킬 도구, `build_agent` 의 `user_context`(→ `execute_process` · 프롬프트의 사용자 정보), 도구 서버 설정의 `{{user_email}}`, 도구 서버 인자에 넘긴다. 토큰 검증은 SDK 의 `tenant_auth.verify_token` 을 그대로 쓴다. 앞 change 의 `verified_person_id` 는 여기로 옮겼다.

- 메일: 토큰의 메일을 먼저 쓴다. 토큰은 인증 서버가 만든 값이다. 토큰에 메일이 없을 때만 `users` 를 읽는다.
- 이름: 화면과 기록(병합 요청의 요청자 이름, 커밋의 작성자 이름)에 남는 표시 이름이다. 누구인지는 id 와 메일로 정한다. 본문의 사용자가 같은 사람이면 화면이 준 이름을 쓴다. Lite 의 이름은 `users.username` 과 다를 수 있어, 늘 `users` 에서 읽으면 보이는 이름이 바뀐다.

### D2. 본문의 사용자가 다르면 로그인한 사람으로 진행한다

| 안 | 장점 | 단점 |
|---|---|---|
| **로그인한 사람으로 진행(고름)** | 결과가 본문에 좌우되지 않는다. 계정을 바꾼 뒤 남은 화면처럼 값이 늦게 따라온 경우에도 대화가 된다 | 화면의 값이 틀렸다는 것을 사용자는 모른다(서버 로그에는 남는다) |
| 요청을 거절 | 어긋남이 바로 드러난다 | 사용자가 고칠 수 없는 화면 문제로 대화가 막힌다 |

Lite 와 본판이 보내는 값은 두 가지가 같은 사람이라 보통은 차이가 없다.

로그인을 확인하지 못하면 사용자를 비운다. 채팅 경로는 가드가 먼저 401 로 답하므로 실제로는 거의 생기지 않는다. 이때 프로세스 시작은 거절되고, 토큰은 도구에 넘기지 않는다. 스킬 등록은 소유자가 필수라 실패하고 파일을 되돌린다(`tenant_skills.owner_id`).

### D3. 공통 부품은 바꾸지 않는다

SDK 의 가드에서 본문의 사용자를 고쳐 쓰는 안도 있다. 그러면 SDK 를 쓰는 다른 에이전트의 동작이 함께 바뀌고 판을 맞춰 배포해야 한다. 이 change 가 다루는 두 곳은 SDK 를 바꾸지 않고 맞출 수 있어 고르지 않았다. 다른 에이전트에는 영향이 없다.

### D4. 도구 서버의 인자는 시스템이 채운다

도구 서버에도 `execute_process` 가 있고 하위 에이전트가 쓸 수 있다. 이미 `user_jwt` 를 감추고 채우던 `inject_user_credentials` 가 대화에서는 사용자 값도 채운다. `user_jwt` 를 받는 도구에만 적용한다. 업무 단계 실행에는 토큰이 없어 전과 같다.

### D5. 도구 서버의 원천과 규칙

`process-gpt-mcp` 의 원천은 process-gpt-base-agent-langchain-react 저장소의 `process-gpt-mcp/` 폴더이고, PyPI 에 올린 판을 그 저장소의 이미지가 고정 판으로 설치한다(지금 0.3.2, 저장소의 `server.py` 와 줄바꿈만 다르고 같다). 그래서 그 저장소에 PR 을 따로 두고 0.3.3 으로 올렸다.

사람은 이미 모든 호출에 실려 오는 `user_jwt` 의 `sub` 다. 도구 서버는 서명을 스스로 확인하지 않는다. 모든 조회를 그 토큰으로 하고 PostgREST 가 서명과 기한을 확인하므로, 확인되지 않은 토큰으로는 결과가 나오지 않는다. 관리자 여부와 메일은 같은 토큰으로 `users` 를 읽는다.

규칙은 `core/bpm/case_access.py` 와 같은 내용을 비동기 HTTP 로 옮겼다. 두 저장소는 함께 설치되지 않아 코드를 나눠 쓸 수 없다. 대신 두 시험이 같은 자료와 기대값을 쓴다. 규칙이 바뀌면 두 곳을 함께 고친다.

도구 서버에는 「자기 건」 기준이 없다. 토큰 없이 부르는 업무 단계 실행은 전부터 안내만 받았고 그대로다.

`user_uid` 인자는 남겨 두고 쓰지 않는다. 지우면 예전 호출부의 호출이 인자 오류로 실패한다.

### D6. 도구 서버에서 일을 새로 만드는 도구

`execute_process` · `create_pdf2bpmn_workitem` · `create_consulting_process_workitem` 은 시작하기 전에 `user_jwt` 로 `users` 의 자기 행을 읽어 사람을 정한다. PostgREST 가 이때 토큰을 확인한다. 사람이 정해지지 않으면 아무것도 만들지 않는다. 메일과 이름도 그 행에서 온다. 호출부가 준 `username` 은 같은 사람일 때만 보여 줄 이름으로 쓴다. 호출마다 조회가 하나 는다.

역할 배정(`role_mappings`)은 시작하는 사람이 단계를 맡길 사람을 고르는 값이라 그대로 둔다. 토큰 없이 부르는 호출은 전부터 시작할 수 없었고, 같은 안내를 받는다.

### D7. 스킬 API 의 작성자와 요청자

라우트 가드가 확인한 사용자(`request_user_id`)로 정하고, 이름과 메일은 `users` 에서 읽는다(`core/identity.py` 의 `request_actor`). 본문의 `author_*` · `requester_*` 는 받되 쓰지 않는다. 채팅(D1)과 달리 본문의 이름을 쓰지 않는 까닭은 커밋 기록에 남는 값이고, 화면이 보내는 본문에 비교할 사용자 id 가 없기 때문이다. `users` 를 읽지 못하면 요청자는 id 만 남고 커밋은 저장소 계정으로 남는다.

### D8. 시험의 접속 정보

SDK 는 불러올 때 상위 폴더의 `.env` 까지 찾아 읽는다. `tests/conftest.py` 가 어떤 모듈보다 먼저 그 읽기를 끄고 DB 주소를 닿지 않는 곳으로 고정한다. 실제 PostgREST 시험은 자기 컨테이너 주소를 `CASE_LOOKUP_POSTGREST_URL` 로 받을 때만 돈다.

## 여러 사용자 · 여러 대

사용자 값은 contextvars 로 요청(asyncio task)마다 나뉘고, 요청마다 새로 정한다. 건 조회 기준과 도구 서버 인자의 값은 끝나면 되돌린다. 서버에 남는 상태가 없어 어느 파드가 받아도 같다. 토큰 검증은 가드의 캐시에 걸리고, `users` 조회는 본문의 사용자가 다르거나 토큰에 메일이 없을 때만 한 번 더 나간다. 도구 서버는 목록 한 번에 조회가 1번에서 3~4번으로 는다.

배포 변화: 새 환경 변수 · SQL · 서비스는 없다.

```mermaid
classDiagram
  class Actor { id; email; name }
  class identity { chat_actor(토큰, 회사, 본문 값) Actor; request_actor(확인된 id, 회사) Actor }
  class DeepAgentExecutor { _execute() }
  class CaseViewer { person_id; own_case_id }
  class 요청별값 { 스킬 도구의 사용자; user_context; _REQUEST_PERSON }
  class inject_user_credentials
  DeepAgentExecutor --> identity : 채팅일 때
  identity --> Actor
  DeepAgentExecutor --> CaseViewer
  DeepAgentExecutor --> 요청별값
  inject_user_credentials --> 요청별값 : 도구 서버 인자
```

```mermaid
sequenceDiagram
  participant U as 화면 · 예약 실행
  participant G as 채팅 가드(SDK)
  participant E as 실행기
  participant I as core/identity.py
  participant T as 도구
  U->>G: 요청 + 로그인 토큰
  G->>E: 토큰 확인 뒤 전달
  E->>I: 토큰 · 본문의 사용자
  I-->>E: 로그인한 사람(id · 메일 · 이름)
  E->>T: 그 사람으로 프로세스 시작 · 스킬 등록 · 건 조회
  T-->>U: 결과
```

```mermaid
flowchart LR
  C[채팅 · 예약 실행] --> I[로그인 토큰 확인<br/>core/identity.py]
  I --> P[프로세스 시작]
  I --> S[스킬 등록 · 발행]
  I --> L[건 조회]
  I --> M[도구 서버 인자]
  H[화면의 스킬 API] --> R[커밋 작성자 · 병합 요청자<br/>request_actor]
  W[업무 단계 실행] --> A[단계의 담당]
  M --> T[process-gpt-mcp]
  O[다른 에이전트] --> T
  T --> D[같은 기준의 건]
  T --> N[로그인한 사람으로 새 일]
```

## 병합과 반영 순서

1. `case-lookup-by-asker`(PR #25)
2. 이 change
3. 도구 서버 PR. 병합 → PyPI 0.3.3 → 이미지의 고정 판 → k8s

2와 3은 서로 기다리지 않아도 된다. 이 서비스는 도구 서버의 건 찾기와 프로세스 시작 대신 자기 도구를 쓴다. 다만 이 서비스는 `uvx process-gpt-mcp` 를 판 고정 없이 부르므로, 0.3.3 을 올리면 새로 뜨는 파드부터 그 판을 받을 수 있다. 되돌릴 때는 PyPI 에서 0.3.3 을 내리고(yank) 이미지의 고정 판을 0.3.2 로 둔다.
