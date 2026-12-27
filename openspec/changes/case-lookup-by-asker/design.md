# 설계 — 건 찾기를 화면과 같은 기준으로

- 상태: 구현함(2026-12-27, 가지 `feat/case-lookup-by-asker`)
- 스펙: `specs/case-lookup/spec.md`

## Goals / Non-Goals

- Goals
  - 채팅의 건 찾기와 화면의 건 목록이 같은 기준으로 답한다.
  - 업무 단계를 맡은 에이전트가 자기 건의 앞 단계 결과를 읽는 일은 그대로다.
- Non-Goals
  - 건을 볼 수 있는 사람의 규칙 자체를 바꾸는 일.
  - 다른 저장소의 도구 서버(process-gpt-mcp)를 고치는 일.

## Decisions

### D1. 기준은 화면의 것을 쓴다

| 화면 | 관리자 | 보통 사람 |
|---|---|---|
| Lite 건 목록 · 보드 · 건 화면 (`server/lib/processes.js` 의 `INVOLVED`) | 회사의 모든 건 | 참여한 건, 단계를 맡은 건 |
| 본판 건 목록 (`getInstanceListByStatus`) | 자기 건. 관리 화면의 「전체 실행 인스턴스」는 모든 건 | 참여한 건 |
| 본판 받은 일 목록 (`SimpleInstanceList`) | 자기 건 | 참여한 건, 단계를 맡은 건 |

「볼 수 있는 건」은 한 목록에 기본으로 나오는 건이 아니라 그 사람에게 열려 있는 건이다. 그렇게 보면 두 제품이 같다. 보통 사람은 참여한 건과 단계를 맡은 건, 관리자는 회사의 모든 건이다(본판은 관리 화면에서). 그래서 Lite 의 `INVOLVED` 를 따르고, 관리자는 회사의 모든 건을 대상으로 한다.

세부가 다른 곳은 좁은 쪽으로 정했다.

- 하위 건: 본판은 상위 건을 열면 하위 건의 단계도 함께 보여 주고, Lite 는 건마다 따로 정한다 → 건마다 정한다.
- 담당 비교: Lite 의 목록은 담당 값의 일부가 같은지 보고, 업무 화면(`boards/permits.js` 의 `holds`)은 값 전체를 견준다 → 값 전체.
- 버린 건: 본판은 목록에 「삭제됨」으로 남기고, Lite 목록은 뺀다 → 뺀다.
- 관리자: 그 회사의 `users.is_admin` 만 본다. 스킬 도구 화면의 관리자 확인(`_is_tenant_admin`)은 역할 이름도 보지만, Lite 의 건 권한은 이 값만 본다.

### D2. 기준은 실행기가 정하고 도구는 읽기만 한다

`core/bpm/case_access.py` 의 `CaseViewer` 는 사람(`person_id`)이나 자기 건(`own_case_id`) 가운데 하나를 담는다. `executor.execute` 가 빈 값으로 시작하고 `_execute` 가 요청의 종류를 보고 정하며, 끝나면 되돌린다. 빈 값이면 도구가 거절한다.

- 대화: SDK 의 `tenant_auth.verify_token` 으로 토큰을 확인해 사용자 id 를 얻는다. 채팅 가드가 같은 함수로 확인한 뒤라 보통 캐시에 걸린다.
- 업무 단계 실행: 할 일 행의 루트 건.

고르지 않은 안: `_current_user` 를 그대로 쓰기. 업무 단계 실행에서도 담당(에이전트일 수 있고 쉼표 목록일 수 있음)이 들어가 대화와 구분할 수 없다. 실행의 종류를 함께 담는 값을 따로 두었다.

### D3. 업무 단계 실행은 자기 건만

사람이 대화 중이 아니므로 사람의 범위를 쓰지 않는다. 단계가 쓰는 자료는 자기 건과 하위 건의 결과다. 담당자가 볼 수 있는 건까지 넓히는 안은 누가 물은 것인지 정할 수 없어 고르지 않았다.

### D4. 건의 대화에서 앞 단계 결과 읽기

건의 대화는 대화 id 가 건 id 여서 `get_related_workitem_outputs` 가 대화에서도 동작한다. 대화에서는 같은 결과를 말을 건 사람 기준으로 거른다. 업무 단계 실행의 결과는 바뀌지 않는다.

### D5. 도구 서버가 같은 이름으로 주는 도구

채팅 루트는 이미 같은 이름의 도구를 빼고 이 서비스의 것을 쓴다. 업무 지정 · 프로필 · 하위 에이전트의 도구가 모두 거치는 `_load_mcp_tools_grouped` 에서 건 조회 도구의 이름을 이 서비스의 도구로 바꾼다. 서버 표시 · 숨김 · 허용 목록은 전과 같이 적용된다.

### D6. 목록 상한 100건

관리자의 대상은 회사 전체이므로 시작이 최근인 100건으로 끊는다. 끊었을 때만 `{"instances": […], "notice": …}` 모양이고, 보통은 전과 같은 배열이다.

관리자가 「내 건」을 물으면 `mine_only` 로 자기 건만 찾는다. 이 인자는 좁히기만 하고, 관리자가 아니면 차이가 없다.

## 여러 사용자 · 여러 대

기준은 contextvars 에 담겨 요청(asyncio task)마다 나뉜다. LangChain 은 동기 도구를 스레드로 넘길 때 컨텍스트를 복사하고, 하위 에이전트는 같은 컨텍스트에서 돈다. 서버에 남는 상태가 없어 어느 파드가 받아도 같다. 건 조회 한 번에 사용자 · 건 · 할 일 질의가 몇 번 더 나간다(id 100개마다 한 묶음).

```mermaid
flowchart LR
  C[채팅 요청] --> V[토큰에서 사람 확인] --> P[기준: 사람]
  W[업무 단계 실행] --> O[기준: 자기 건]
  P --> T[건 조회 도구]
  O --> T
  T -->|사람| R{관리자 · 참여자 · 단계 담당}
  T -->|자기 건| S[같은 루트의 건]
  T -->|기준 없음| N[거절]
```

```mermaid
classDiagram
  class CaseViewer {
    +person_id
    +own_case_id
  }
  class case_access {
    +set_case_viewer()
    +verified_person_id()
    +visible_case_ids()
    +list_person_cases()
    +list_own_cases()
  }
  class DeepAgentExecutor {
    +execute()
  }
  class 건조회도구 {
    +get_instance_list(process_id, mine_only)
    +get_todolist(instance_ids)
    +get_related_workitem_outputs()
  }
  DeepAgentExecutor --> case_access : 기준을 정함
  건조회도구 --> case_access : 기준을 읽음
  case_access --> CaseViewer
```

```mermaid
sequenceDiagram
  participant U as 사람
  participant E as 실행기
  participant A as 에이전트(하위 포함)
  participant T as 건 조회 도구
  participant D as DB
  U->>E: 채팅(토큰)
  E->>E: 토큰에서 사람을 확인해 기준으로
  E->>A: 턴 시작
  A->>T: get_instance_list()
  T->>D: 관리자 · 참여자 · 단계 담당으로 찾기
  D-->>T: 볼 수 있는 건
  T-->>A: 건 목록
  A-->>U: 답
  E->>E: 기준을 되돌림
  Note over E,T: 업무 단계 실행은 토큰 대신 할 일 행의 루트 건이 기준이다
```

배포 변화 없음: 새 서비스 · 환경 변수 · SQL 이 없다. Lite 와 본판도 바꾸지 않아 따로 배포해도 된다.

## Risks

- 화면의 기준이 바뀌면 `case_access.py` 도 함께 바꿔야 한다. 모듈 머리에 출처를 적었다.
- 한 사람이 맡은 단계가 1,000개를 넘으면 목록은 최근에 바뀐 1,000개에서 건을 찾고 더 있을 수 있다고 알린다. 프로세스를 정하면 그 프로세스의 단계에서 찾는다. 건을 짚은 조회는 담당 확인을 끝까지 읽는다.
- 할 일 · 결과의 행은 1,000개씩 끝까지 나누어 읽는다.
- 여러 사람이 있는 대화방에서도 답은 말을 건 사람의 기준으로 찾고, 그 답은 방의 다른 사람에게도 보인다. 방에 남은 답을 사람마다 가리는 일은 범위 밖이다.
