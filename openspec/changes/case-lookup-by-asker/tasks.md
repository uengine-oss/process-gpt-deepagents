## 1. 조사

- [x] 1.1 화면의 기준 확인 — Lite `INVOLVED` · `canSeeInstance` · `holds`, 본판 건 목록 · 받은 일 목록 · 관리 화면
- [x] 1.2 건을 찾는 도구와 그 도구가 붙는 길 확인 — 채팅 루트 · 업무 지정 · 프로필 · 하위 에이전트

## 2. 구현

- [x] 2.1 `core/bpm/case_access.py` — 조회 기준(사람 · 자기 건)과 볼 수 있는 건 찾기
- [x] 2.2 `get_instance_list` · `get_todolist` · `get_related_workitem_outputs` 를 그 기준으로, 사람을 고르는 인자 없앰
- [x] 2.3 `executor.py` — 요청마다 기준을 정하고 끝나면 되돌림
- [x] 2.4 `core/llm/mcp.py` — 도구 서버가 같은 이름으로 주는 건 조회 도구도 같은 것으로
- [x] 2.5 없앤 인자를 쓰던 프롬프트 · 스킬 확인 — 저장소 안에 없음

## 3. 시험

- [x] 3.1 `tests/test_case_lookup.py` — 사람 · 관리자 · 하위 건 · 업무 단계 · 동시 대화 · 하위 에이전트
- [x] 3.2 `tests/live/case_lookup_db.sh` — 같은 시험을 실제 PostgREST(새 시험 컨테이너)로
- [x] 3.3 전체 시험을 master 와 비교

## 4. 문서

- [x] 4.1 스펙 델타 · design.md · record.md
