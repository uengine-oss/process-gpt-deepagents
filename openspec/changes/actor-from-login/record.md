# 기록 — actor-from-login

- PR: https://github.com/uengine-oss/process-gpt-deepagents/pull/26
- 가지: `feat/actor-from-login` (`feat/case-lookup-by-asker` 위)
- 함께 가는 PR: https://github.com/uengine-oss/process-gpt-base-agent-langchain-react/pull/3 (도구 서버 · 초안)

## 한 일

일을 하는 사람의 기준을 로그인으로 확인한 사람 하나로 맞췄다.

- 채팅에서 시작한 프로세스, 만들고 발행한 스킬, 병합 요청, 평가 기록이 로그인한 사람의 것이 된다. 건 조회도 같은 자리에서 정한다(`core/identity.py`).
- 대화 중에 부르는 도구 서버의 도구에도 시스템이 그 사람을 채운다.
- 업무 단계 실행은 그 단계의 담당 그대로다.
- 도구 서버 `process-gpt-mcp` 의 건 목록 · 할 일 찾기가 채팅과 같은 기준이다(0.3.3). 프로세스 시작과 프로세스 만들기 할 일도 로그인한 사람으로 만든다.
- 화면에서 스킬 파일을 고치거나 지울 때의 커밋 작성자와 병합 요청자가 로그인한 사람이다.
- 시험의 DB 주소를 닿지 않는 곳으로 고정했다.

## 병합 순서

1. `case-lookup-by-asker` — https://github.com/uengine-oss/process-gpt-deepagents/pull/25
2. 이 change 의 PR
3. 도구 서버 PR 병합 → `process-gpt-mcp` 0.3.3 을 PyPI 에 올림 → 그 저장소 `Dockerfile` 의 고정 판을 0.3.3 으로 → 이미지 태그를 process-gpt-k8s 에 반영

2와 3은 서로 기다리지 않는다. SQL · 환경 변수 변경은 없다. Lite · 본판도 바꿀 것이 없다.

## 남은 범위

- `uvx process-gpt-mcp` 의 판을 고정하는 일.

## 공통 부품

process-gpt-agent-sdk 는 바꾸지 않았다. 이를 쓰는 다른 에이전트에는 영향이 없다.

## 시험

- `python -m pytest tests/test_actor_from_login.py tests/test_no_shared_db.py -q` → 28 passed
- `tests/live/case_lookup_db.sh`(앞 change 의 건 조회) → 48 passed
- 전체: 앞 가지 15 failed · 967 passed · 35 skipped, 이 가지 15 failed · 995 passed · 35 skipped. 실패 15건은 두 쪽이 같다.
- 도구 서버: `pytest tests` → 73 passed · 58 skipped, `tests/live/case_lookup_db.sh` → 116 passed(새로 띄운 Postgres 16 · PostgREST 12.2.12, 토큰 검증과 권한 규칙을 켬). 끝나면 컨테이너를 지운다.
- 도구 서버를 붙여 쓰는 다른 에이전트(업무 도우미): 그 저장소의 단위 시험 17 passed. 그 에이전트의 실제 연결 코드로 새 도구 서버를 띄워 세 사람(같은 사용자 · 본문이 다른 사용자 · 관리자)과 토큰 없는 호출을 불러 채팅과 같은 목록을 받았다. 프로세스 시작도 같은 방법으로 불러, 넘긴 값이 달라도 로그인한 사람으로 시작하고 토큰이 없으면 전과 같은 안내를 받는 것을 보았다(데이터베이스와 실행 엔진은 대역).
- 코드를 일부러 틀리게 고쳐(채팅 4가지 · 도구 서버 2가지) 시험이 모두 실패하는 것을 보았다.
- 실제 모델과의 대화, 배포된 화면과 이미지에서의 확인은 하지 않았다.

## 검증 파일

`verify.md` 는 커밋하지 않고 작업 트리에만 둔다. 판정은 아래 「검증」 줄에 있다.

## 영상

영상 없음 — 화면이 바뀌지 않는다. 일을 하는 사람으로 기록되는 값의 출처만 바뀐다.
- 검증 · 2026-12-27 15:14 · 단계 A+B · 고칠 것 1 · 물을 것 0 → 곧바로 구현하는 change — 계획 검토 없이: 고칠 것은 구현자가 고치고, 물을 것은 오케스트레이터가 사용자에게 (verify.md)
- 검증 · 2026-12-27 15:19 · 단계 A+B · 통과 (verify.md)
- 검증 · 2026-12-27 15:20 · 단계 A+B · 통과 (verify.md)


- 검증 · 2026-12-27 15:22 · 단계 A+B · 통과 (verify.md)


- 검증 · 2026-12-27 15:34 · 단계 A+B · 통과 (verify.md)
- 검증 · 2026-12-27 15:36 · 단계 A+B · 통과 (verify.md)

## 검수 요청

- 검수 요청 · 2026-12-27 15:37
