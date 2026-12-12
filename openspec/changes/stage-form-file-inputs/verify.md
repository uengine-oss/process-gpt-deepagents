# 검증 — stage-form-file-inputs (2026-12-13 07:18 · 단계 A+B)

## 요약
proposal, 스펙 델타(`agent-step-inputs`, ADDED 2건), design, tasks, record와 바뀐 코드를 다시 읽었습니다. 코드는 `core/agents/form_files.py`와 `executor.py`의 `_stage_input_files` · `_download_form_file` · `_offload_input_data` · `_build_rework_message`입니다. 1회차에 지적한 것은 모두 반영되었습니다: 병렬 단계의 원자적 배치, 정해진 실패 까닭, 재작업 안내, 시간 초과, 관찰 가능한 시나리오. 모순이나 원칙 위반은 없습니다. 남은 큰 일은 폼 값에 적힌 키의 소유를 서버가 대조하는 것입니다. 이것은 design D6에 「위임 판단」으로 까닭과 함께 적혀 있어 ⚠️로 둡니다.

## A. 요구사항
| # | 항목 | 근거(파일 · 요구) | 판정 | 조치 제안 |
|---|---|---|---|---|
| A1 | proposal과 스펙 델타가 같은 말을 하는가 | proposal「What Changes」의 「공개 주소」는 spec 첫 요구와 D3에서 「`uploads/` 자리를 가리키는 Storage 주소」로 좁혀짐. 바깥 주소는 받지 않는다고 일관되게 적혀 있음 | ✅ | — |
| A1 | 지킬 수 있는 조건인가 | 시나리오「엑셀 작업지 …」 AND가 「입력만으로 경로를 알 수 있다 — live 시험(`--agent`)으로 확인」으로 바뀜. 관찰할 수 있음 | ✅ | — |
| A1 | 실패 까닭 목록과 코드가 맞는가 | spec 둘째 요구는 까닭 여섯 가지를 정해 둠. 코드에는 일곱 번째 글 `StageError("내려받은 내용이 파일이 아님")`이 있음(`form_files.py:222`) | ⚠️ | 그 경우를 「저장소에서 받지 못함」으로 적거나, spec 목록에 더하기 |
| A2 | 시나리오가 다루는 흐름 | 정상 · 재작업 · 파일 칸 없음 · 파일 아닌 값 · 저장소에 없음 · 일부 실패(상한 초과). 같은 일을 두 번(재실행 · 재작업)과 동시(병렬 단계)는 요구 글머리에 있음 | ✅ | — |
| A2 | 동시 · 권한 없음 · 시간 초과의 시나리오 | 병렬 단계는 요구 글머리와 design「여러 사용자 · 여러 대」에만 있고 GIVEN/WHEN/THEN 시나리오가 없음. 단위 시험은 있다고 함(record「병렬 단계가 먼저 둔 파일」) | ⚠️ | 병렬 단계 시나리오 한 줄 더하기(선택) |
| A3 | 보안: 서버가 키의 소유를 확인하는가 | D3·D4·D6: 버킷 · `uploads/` 자리 · 확장자 · `..`만 확인함. anon 클라이언트(`core/storage/db.py:32`)로 에이전트 도구 `download_file`과 같은 권한임. 테넌트 대조는 「위임 판단」으로 별도 change에 맡김 | ⚠️ | 별도 change에서 다룰 때 이 change를 연결하기 |
| A3 | 정보가 새는가 | `failure_reason`은 예외의 종류와 상태 코드만 보고, 원문은 로그에만 남김(`form_files.py:249-269`). 바깥 주소는 요청하지 않음(D3) | ✅ | — |
| A3 | 성능 · 한도 | 50MB 상한이 있음. 메모리 피크(동시 할 일 × 50MB)와 파일 수 상한이 없는 까닭이 Risks에 적혀 있음 | ⚠️ | 그대로 두어도 됨(문서에 까닭 있음) |
| A3 | 운영 설정 · 정리 · 여러 테넌트 | 새 환경 변수 없음. 테넌트 작업 폴더는 `tenant_workspace_root`(`core/skills/tools.py:66`)이고 contextvar로 테넌트를 구분함. 정리는 기존 규칙을 따름 | ✅ | — |
| A4 | 기존 스펙과의 충돌 | `openspec/specs/*/spec.md`가 없음(Glob 0건. 안내에는 1개라고 되어 있으나 찾지 못함). `agent-step-inputs`에는 e2e 결과만 있음. 새 capability(ADDED)이고 MODIFIED가 없음 | ✅ | — |
| A5 | 열린 다른 change와 겹치는가 | `openspec/changes/`에 이 change만 있음 | ✅ | — |

## B. 설계
| # | 항목 | 근거(파일 · 모듈) | 판정 | 조치 제안 |
|---|---|---|---|---|
| B1 | 작업 폴더 · 저장소 클라이언트 재사용 | `_instance_ws_dir` · `_sanitize_ws_name`(`executor.py:1100-1111`)과 `get_storage_supabase`(`executor.py:1206-1210`)를 다시 씀 | ✅ | — |
| B1 | 내려받기 반복문 · `[InputData]` 파서가 겹침 | `download_knowledge_docs`(`core/storage/storage.py:390`)와 반복문이 겹침. `[InputData]` 정규식은 `form_files.py:49` · `executor.py:1133` · `core/chat/input_images.py`에 있고, `core/deterministic/replay.py:114`도 같은 블록을 폄. design「Risks」에 후속으로 적혀 있음 | ⚠️ | 후속 change에서 공용 함수로 모을 때 `replay.py`도 포함하기 |
| B2 | 기존 계약과 충돌하는가 | 첨부가 0개면 머리 안내가 예전 글 그대로임(`executor.py:1193-1198`). 채팅 턴은 손대지 않음(`if not is_chat`, `executor.py:1768`). 재작업은 `stage_files=not is_chat`(`:1752`) | ✅ | — |
| B2 | 같은 상태를 두 곳에서 다루는가 | 폼 파일은 `inputs/files/`, 큰 칸은 `inputs/*.md`로 자리가 나뉨. 임시 파일 + hard link로 덮어쓰지 않음(`_claim`, `form_files.py:155-172`) | ✅ | — |
| B3 | 뜻을 코드로 정하지 않는다 | 정규식은 Storage 주소 · scheme · 파일 이름 문자 · `[InputData]` 블록 같은 구조만 봄. 실패 까닭도 예외 종류 · 상태 코드만 봄 | ✅ | — |
| B3 | design 형식 | classDiagram · sequenceDiagram · 「배포 변화 없음」 · 「여러 사용자 · 여러 대일 때」 절이 다 있음 | ✅ | — |
| B3 | 권한은 서버가 확인 | A3과 같은 지적. 에이전트 도구보다 넓히지 않음(D4)과 대조 위임(D6)의 까닭이 적혀 있음 | ⚠️ | A3과 같음 |
| B3 | 공개 저장소에 쓰는 것 | design「결과」에 「지어낸 시험 테넌트 oqtfix」로 적혀 있음. 계정 · 이메일은 자리표시자임 | ✅ | — |
| B4 | 요구와 설계 · 코드가 맞는가 | 목록 · 중첩 칸(`find_file_refs`), 같은 키는 한 번만 받기(`done`), 같은 내용이면 그대로 쓰기 · 번호 붙이기(`_place`), 재작업 칸 바꾸기 + 안내(`executor.py:1238-1250`), 실패해도 계속이 모두 있음 | ✅ | — |
| B4 | 시간 제한 20초 | D5는 「저장소 클라이언트 기본값 20초」라고 함. 코드에서 timeout을 직접 정하지 않아 라이브러리 기본값에 기댐. 값은 확인 못 함 | ⚠️ | 라이브러리 기본값에 기댄다는 것을 D5에 적거나, 클라이언트 옵션으로 정해 두기 |

## 고칠 것
없음

## 사람에게 물을 것
없음(키 소유를 서버가 대조하는 문제는 1회차에 물었고, design D6 「위임 판단」에 적혀 조정자 · 별도 change로 넘어가 있음)

판정: 통과

<!-- spec-check · 2026-12-13 07:18 · 단계 all · 모델 opus · 64초 · docs=497967bf5cc08582 · 이 파일은 spec-check.py 가 씀 — 손으로 판정을 바꾸지 않는다 -->
