# 설계 — 에이전트가 쓴 모델도 그 사람의 사용량으로 세기

## Context

Process GPT Lite 는 일을 맡길 때 그 사람의 LiteLLM 가상 키와 꼬리표를 요청 머리 `X-LLM-Key` · `X-LLM-Tags` 로 보낸다(Lite `server/lib/llmKeys.js` 의 `agentHeaders`). SDK 의 채팅 핸들러는 요청 머리를 실행기에 넘기지 않으므로, 이 서비스가 머리를 읽어 모델까지 옮기는 길이 필요하다.

이어 쓰는 것
- 요청마다의 문맥 변수 → 요청마다 만드는 모델: `core/llm/usage_tags.py`(꼬리표)와 `core/llm/model_ticket.py`(고른 모델)가 이미 쓰는 길이다.
- 오류로 끝난 턴의 저장: `executor.py` 의 `_persist_chat_error_message`(그때까지의 답), `_sync_room_workspace`(작업 폴더).
- 대화를 맡은 서버로 넘기기: SDK `chat_owner`. 요청 머리를 그대로 옮긴다.

## Goals / Non-Goals

- 한다: 열쇠가 온 요청의 모델 호출을 모두 그 열쇠로 부른다. 한도 · 거절을 구분해 알린다. 열쇠를 남기지 않는다.
- 안 한다: 요금제와 한도의 값, Lite 의 화면, 외부 도구가 안에서 쓰는 모델, 지난 사용량을 다시 나누기.

## 구조

```mermaid
flowchart LR
  Lite["Lite [기존]"] -->|"X-LLM-Key · X-LLM-Tags"| MW["LLMKeyMiddleware [새로]"]
  MW -->|"꼴이 다르면 400"| Lite
  MW --> SDK["SDK 채팅 경로 [기존]"]
  MW -->|"문맥 변수"| KEY["요청의 열쇠 [새로]"]
  SDK --> EX["DeepAgentExecutor [기존에 더함]"]
  EX --> BM["_build_model [기존에 더함]"]
  KEY --> BM
  BM -->|"열쇠 있음"| RK["RequestKeyChatOpenAI [새로]"]
  BM -->|"열쇠 없음"| CO["ChatOpenAI [기존]"]
  RK --> LL["LiteLLM [기존]"]
  CO --> LL
```

#### 그림 설명

**무엇을 보나**: 머리로 온 열쇠가 어떤 길로 모델 호출까지 가는지 보여 준다. 먼저 볼 곳은 `_build_model` 이다. 여기서 어느 열쇠를 쓸지 갈린다. 프로세스 정의를 고치는 호출은 그림에 없다. `core/skills/tools.py` 의 `_repair_llm` 이 열쇠가 있으면 `_build_model` 로, 없으면 스킬 스크립트로 부른다(D1).

| 이름 | 무엇인가 | 상태 | 실제 이름 |
|---|---|---|---|
| Lite | 일을 맡기는 쪽. 두 머리를 이미 보낸다 | 기존 | process-gpt-lite `server/lib/agent.js` · `llmKeys.js` |
| LLMKeyMiddleware | 머리를 읽고 꼴을 확인해 문맥 변수에 두는 ASGI 미들웨어. 앱의 가장 바깥 | 새로 | `core/llm/request_key.py`, 거는 곳 `server.py` 의 `build_app` |
| SDK 채팅 경로 | `/chat/stream` 과 넘겨주기 · 테넌트 확인 | 기존 | `processgpt_agent_sdk` 의 `mount_chat_routes` |
| 요청의 열쇠 | 이 요청의 열쇠를 가린 채(SecretStr) 드는 문맥 변수 | 새로 | `core/llm/request_key.py` 의 `_REQUEST_KEY` |
| DeepAgentExecutor | 에이전트를 만들어 돌리는 실행기. 꼬리표 합치기, 한도로 끝났을 때의 처리를 더했다 | 기존에 더함 | `executor.py` |
| _build_model | 에이전트의 모델 객체를 만드는 함수 | 기존에 더함 | `core/llm/model.py` |
| RequestKeyChatOpenAI | 그 사람의 열쇠로 부르고, 오류에서 열쇠를 지우는 모델 | 새로 | `core/llm/request_key.py` |
| ChatOpenAI | 서버의 열쇠로 부르는 지금의 모델 | 기존 | `langchain_openai` |
| LiteLLM | 모델 프록시. 열쇠마다 쓴 양과 한도를 센다 | 기존 | `LLM_PROXY_URL` |

**흐름과 관계**: Lite 의 요청이 미들웨어에 닿으면 열쇠의 꼴을 본다. 다르면 400 으로 끝난다. 맞으면 문맥 변수에 두고 SDK 로 넘긴다. SDK 는 실행기를 새 asyncio task 로 돌리는데, task 는 만들 때의 문맥을 물려받으므로 열쇠도 따라간다. 실행기가 루트 · 서브에이전트의 모델을 만들 때 `_build_model` 이 문맥에서 열쇠를 읽는다. 요청이 끝나면 미들웨어가 문맥 변수를 되돌린다.

**왜 이렇게**: 이미 꼬리표와 고른 모델이 지나는 길과 같아 새 통로가 없다(D1).

```mermaid
sequenceDiagram
  participant L as Lite [기존]
  participant E as 실행기 [기존에 더함]
  participant S as 서브에이전트 [기존에 더함]
  participant M as RequestKeyChatOpenAI [새로]
  participant P as LiteLLM [기존]
  L->>E: 일 맡김(열쇠)
  E->>S: task 도구로 일부를 맡김
  S->>M: 모델 호출
  M->>P: 그 사람의 열쇠로
  P-->>M: 거절(budget_exceeded)
  M-->>S: BudgetExceededError(정해진 문장)
  S-->>E: 도구 결과로 바꾸지 않고 그대로 올림
  E->>E: 답 · 작업 폴더 저장
  E-->>L: error(code quota_exceeded)
```

#### 그림 설명

**무엇을 보나**: 서브에이전트가 일하는 도중 한도에 닿으면 어떻게 끝나는지 보여 준다. LiteLLM 의 글이 `RequestKeyChatOpenAI` 를 넘지 못하는 곳을 먼저 본다.

| 이름 | 무엇인가 | 상태 | 실제 이름 |
|---|---|---|---|
| Lite | 일을 맡긴 쪽. 오류 글의 이름으로 종류를 알아본다 | 기존 | process-gpt-lite `server/lib/modelErrors.js` |
| 실행기 | 오류를 받아 저장하고 스트림에 알린다. `code` 와 작업 폴더 올리기를 더했다 | 기존에 더함 | `executor.py` 의 `_execute` |
| 서브에이전트 | `task` 도구 안에서 도는 에이전트. 따로 정한 모델을 건너뛰는 갈래와, 도구 재시도에서 이 오류를 그대로 올리는 규칙을 더했다 | 기존에 더함 | `core/agents/subagents.py` · `tool_retry.py` |
| RequestKeyChatOpenAI | 오류를 바꾸거나 열쇠의 자취를 지우는 모델 | 새로 | `core/llm/request_key.py` 의 `_own_error` |
| LiteLLM | 모델 프록시 | 기존 | `LLM_PROXY_URL` |

**흐름과 관계**: 거절은 모델 안에서 정해진 문장의 `BudgetExceededError` 로 바뀐다. 도구 재시도 미들웨어(`core/agents/tool_retry.py`)는 다른 도구 오류를 한 번 더 해 보고 모델에 돌려주지만, 이 오류는 그대로 올린다. 실행기는 그때까지의 답과 작업 폴더를 남기고 `code` 가 든 오류를 보낸다. 루트의 호출이 거절되면 서브에이전트 단계만 빠지고 나머지는 같다. 서버의 열쇠로 돌아가는 길은 없다. 에이전트를 만들기도 전에 끝나면(프록시가 없는 서버) `execute` 가 같은 꼴의 `error` 사건을 보낸다. 채팅의 끝은 이 사건으로 정해지므로 작업 상태 사건은 따로 보내지 않는다.

**왜 이렇게**: 도구 결과로 바꾸면 까닭이 사라지고 같은 일을 다시 시키게 된다(D4).

```mermaid
classDiagram
  class LLMKeyMiddleware["LLMKeyMiddleware [새로]"]
  class ChatOpenAI["ChatOpenAI [기존]"]
  class RequestKeyChatOpenAI["RequestKeyChatOpenAI [새로]"]
  class RequestKeyError["RequestKeyError [새로]"] {
    +code
  }
  class BudgetExceededError["BudgetExceededError [새로]"]
  class ModelNotAllowedError["ModelNotAllowedError [새로]"]
  class KeyRefusedError["KeyRefusedError [새로]"]
  class KeyNotUsableError["KeyNotUsableError [새로]"]
  class build_model["_build_model [기존에 더함]"]
  ChatOpenAI <|-- RequestKeyChatOpenAI
  RequestKeyError <|-- BudgetExceededError
  RequestKeyError <|-- ModelNotAllowedError
  RequestKeyError <|-- KeyRefusedError
  RequestKeyError <|-- KeyNotUsableError
  LLMKeyMiddleware ..> build_model : 문맥 변수로 열쇠
  build_model ..> RequestKeyChatOpenAI : 만든다
  build_model ..> KeyNotUsableError : 프록시가 없으면
  RequestKeyChatOpenAI ..> RequestKeyError : 거절을 바꿔 던진다
```

#### 그림 설명

**무엇을 보나**: 새로 생긴 클래스와 끝나는 까닭의 갈래를 보여 준다. 먼저 볼 곳은 `RequestKeyError` 다. 실행기와 도구 재시도는 이 하나만 알아보면 된다.

| 이름 | 무엇인가 | 상태 | 실제 이름 |
|---|---|---|---|
| LLMKeyMiddleware | 머리의 열쇠를 요청의 문맥에 둔다 | 새로 | `core/llm/request_key.py` |
| _build_model | 모델을 만드는 함수(클래스가 아니다). 그림에서는 `build_model` 로 이었다 | 기존에 더함 | `core/llm/model.py` |
| ChatOpenAI | OpenAI 꼴의 모델 | 기존 | `langchain_openai` |
| RequestKeyChatOpenAI | 그 사람의 열쇠로 부르는 모델 | 새로 | `core/llm/request_key.py` |
| RequestKeyError | 요청의 열쇠로 모델을 쓸 수 없어 끝낸다. `code` 를 든다 | 새로 | `core/llm/request_key.py` |
| BudgetExceededError | 한도. `quota_exceeded` | 새로 | 같은 파일 |
| ModelNotAllowedError | 그 열쇠로 쓸 수 없는 모델. `model_not_allowed` | 새로 | 같은 파일 |
| KeyRefusedError | 모델 서비스가 받아들이지 않은 열쇠. `llm_key_refused` | 새로 | 같은 파일 |
| KeyNotUsableError | 열쇠를 보낼 모델 프록시가 없는 서버. `llm_key_refused` | 새로 | 같은 파일 |

**흐름과 관계**: 미들웨어와 `_build_model` 은 서로 부르지 않고 문맥 변수로만 잇는다. `_build_model` 은 열쇠가 있으면 `RequestKeyChatOpenAI` 를 만들고, 프록시가 없으면 `KeyNotUsableError` 를 던진다. 모델은 거절을 받으면 나머지 셋 가운데 하나를 던진다.

**왜 이렇게**: 끝내는 규칙은 하나로 두고 알리는 까닭만 나눈다(D4).

## Decisions

### D1. 문맥 변수 + 요청마다 만드는 모델

모델은 요청마다 `_build_model` 에서 만들어진다. 만들 때 열쇠를 넣으면 그 모델의 호출은 스트리밍 · 재시도까지 모두 그 열쇠로 나간다. asyncio task 와 `asyncio.to_thread` 는 문맥을 물려받고, 요청이 끝난 뒤에도 도는 배경 작업은 시작할 때의 사본을 가진다.

일할 팀을 고르는 호출(`core/agents/team.py`)도 같은 문맥을 읽는다. 지금은 채팅이 아닌 업무 단계에서만 돌아 열쇠가 오지 않는다. 열쇠가 오게 되면 막혔을 때 혼자 진행하지 않고 끝내도록 맞춰 두었다.

턴 끝에 프로세스 정의를 고치는 호출(`core/skills/tools.py` 의 `validate_process_definition`)은 스킬 스크립트가 환경 변수의 열쇠로 직접 부른다. 열쇠가 온 요청에서는 그 대신 `_build_model` 로 부른다(`_repair_llm`). 스크립트를 따로 돌릴 때의 동작은 그대로다.

고르지 않은 안
- httpx 훅으로 호출마다 머리를 바꾸기: 모델을 여러 요청이 나눠 쓸 때 필요한 방법이다. 지금은 나눠 쓰지 않고, 훅은 주소를 가리지 않아 돌려보낸 곳에도 실릴 수 있다.
- 본문 metadata 로 받기: 본문은 실행기의 문맥 자료(`extras`)로 퍼져 저장과 기록에 닿는다. Lite 도 머리로 보낸다.

### D2. 열쇠가 오면 그 열쇠만 쓴다

한도에 닿았을 때 서버의 열쇠로 바꾸면 한도가 뜻을 잃는다. 프록시 주소가 없는 서버에서도 다른 끝점으로 보내지 않고 거절한다. 에이전트에 따로 정한 모델 이름(`users.model`)은 deepagents 가 자기 방식으로 모델을 만들어 서버의 설정으로 나가므로, 열쇠가 온 요청에서는 쓰지 않는다. 이름을 프록시의 모델 이름으로 바꾸는 표가 없어 짐작해 옮기지도 않았다.

### D3. 고른 모델도 그 사람의 열쇠로

`model_ticket` 은 어느 모델을 쓸지만 정하고, 열쇠는 언제나 요청한 사람의 것이다. 모델을 올린 비용이 바로 그 사람에게 세야 할 비용이다. 그 열쇠가 그 모델을 쓸 수 없으면 `model_not_allowed` 로 끝난다. 표를 내준 쪽이 열쇠의 모델 목록에도 그 모델을 넣어야 한다.

### D4. 오류는 모델을 떠나기 전에 다듬는다

LiteLLM 의 거절 글에는 열쇠의 해시나 끝 네 글자가 들 수 있다. 오류 글은 콜백(추적) · 체크포인트 · 기록 · 화면으로 퍼지므로 가장 안쪽인 모델에서 지운다.
- 한도 · 모델 권한 · 열쇠 거절은 정해진 문장의 우리 오류로 바꾼다. 원래 오류를 달지 않는다.
- 나머지는 오류의 종류를 그대로 두고 자취만 지운다. 대화를 줄이는 미들웨어와 Lite 가 종류를 보고 움직이기 때문이다.
- 까닭은 LiteLLM 이 주는 오류의 종류(`budget_exceeded` · `…model_access_denied`)와 상태 번호(401 · 403)로만 가른다. 글은 읽지 않는다. 한도의 상태 번호는 LiteLLM 판에 따라 400 이거나 429 라서 종류로 본다.
- 오류의 이름은 Lite 가 지금 읽는 것에 맞췄다(`BudgetExceededError` · 401 · 403 은 「요금제 · 한도」 까닭, 저절로 다시 보내지 않음). `code` 는 Lite 의 `llmKeys.js` 와 같은 이름이다.

### D5. 꼴이 다른 열쇠는 400

버리고 서버의 열쇠로 돌리면 보낸 쪽이 모른다. 미들웨어는 `/chat/stream` 에서만 열쇠를 읽는다. 스킬 병합 검증처럼 다른 경로가 배경에서 부르는 모델은 지금처럼 서버의 열쇠로 돈다.

## 여러 사용자 · 여러 대

- 열쇠는 요청의 문맥에만 있어 동시에 도는 요청끼리 섞이지 않는다. 프로세스에 모아 두는 곳이 없다.
- 대화를 맡은 서버로 넘길 때 요청 머리가 함께 가므로 그 서버도 같은 열쇠로 부른다. Redis 에는 주인의 주소만 있다.
- 서버가 죽어 다른 서버가 이어받은 일은 열쇠가 다시 오지 않으므로 서버의 열쇠로 돈다.

## 배포

배포 변화 없음. 새 설정 · 서비스 · 저장소가 없다. 앞단의 중계 서버가 두 머리를 넘기는지만 확인한다. 머리를 모르는 앞 판은 서버의 열쇠로 돈다. 보내는 쪽은 지금도 머리를 늘 보내고 지원 여부에 따라 달리 할 일이 없어 `GET /mcp/common` 의 `capabilities` 에는 더하지 않았다.

## Risks / Trade-offs

- 이 서비스 앞의 중계 서버가 두 머리를 넘기지 않으면 서버의 열쇠로 돈다. 중계 서버를 함께 맞춰야 한다.
- 한도로 끝난 턴에서는 작업 폴더를 올리는 시간만큼 오류 알림이 늦는다.
- 꼬리표는 지금처럼 머리 `x-litellm-tags` 로만 보낸다. 모델 요청의 본문은 바꾸지 않는다.

## 되돌리기

저장 꼴이 바뀌지 않는다. 앞 판으로 되돌리면 머리를 읽지 않고 서버의 열쇠로 돈다.
