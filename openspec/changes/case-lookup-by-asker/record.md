# 기록 — case-lookup-by-asker

- PR: https://github.com/uengine-oss/process-gpt-deepagents/pull/25
- 가지: `feat/case-lookup-by-asker` (origin/master c605ead 에서)

## 한 일

건 찾기를 화면과 같은 기준으로 맞췄다. 기준과 출처는 design.md D1 에 있다.

- 건 목록 · 할 일과 결과 · 앞 단계 결과 도구가 말을 건 사람 기준으로 찾는다. 도구 이름은 그대로이고, 사람을 고르는 인자는 없다.
- 업무 단계를 맡은 에이전트는 자기 건과 하위 건을 읽는다.
- 업무 · 프로필 · 하위 에이전트에 지정한 도구 서버의 같은 이름 도구도 같은 기준이다.

## 시험

- `python -m pytest tests/test_case_lookup.py -q` → 27 passed · 21 skipped(실제 PostgREST 로 도는 것).
- `tests/live/case_lookup_db.sh` → 48 passed. Postgres 16 · PostgREST 12.2.12 시험 컨테이너를 새로 띄우고 끝나면 지운다. 운영 · 공용 DB 는 쓰지 않았다.
- 전체: master 15 failed · 940 passed · 14 skipped, 이 가지 15 failed · 967 passed · 35 skipped. 실패 15건은 두 쪽이 같고 이 change 와 무관하다.
- 실제 모델로 돌린 대화와 배포된 화면의 확인은 하지 않았다.

## 정한 것

- 관리자 범위: 두 제품 모두 관리자에게 회사의 모든 건을 여는 화면이 있어 그대로 따랐다(design.md D1). 구현자가 정한 것이며 첫 검증의 물음은 이것으로 닫았다.

## 영상

영상 없음 — 화면이 바뀌지 않는다. 채팅이 답에 쓰는 건의 범위만 Lite 화면과 같아진다.
- 검증 · 2026-12-27 14:09 · 단계 A+B · 고칠 것 2 · 물을 것 1 → 곧바로 구현하는 change — 계획 검토 없이: 고칠 것은 구현자가 고치고, 물을 것은 오케스트레이터가 사용자에게 (verify.md)
- 검증 · 2026-12-27 14:13 · 단계 A+B · 통과 (verify.md)
- 검증 · 2026-12-27 14:14 · 단계 A+B · 고칠 것 1 · 물을 것 0 → 곧바로 구현하는 change — 계획 검토 없이: 고칠 것은 구현자가 고치고, 물을 것은 오케스트레이터가 사용자에게 (verify.md)
- 검증 · 2026-12-27 14:17 · 단계 A+B · 고칠 것 0 · 물을 것 1 → 곧바로 구현하는 change — 계획 검토 없이: 고칠 것은 구현자가 고치고, 물을 것은 오케스트레이터가 사용자에게 (verify.md)
- 검증 · 2026-12-27 14:19 · 단계 A+B · 통과 (verify.md)

## 검수 요청

- 검수 요청 · 2026-12-27 14:22
