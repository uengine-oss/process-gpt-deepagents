## 1. 원인 확인

- [x] 1.1 폼 파일 칸 값의 모양 확인 — 프론트 파일 칸이 `files` 버킷 `uploads/…` 에 올리고 `{name, path, fullPath}` 를 남김
- [x] 1.2 에이전트 단계 입력 확인 — `[InputData]` 에 그 값 글자만 실리고 파일은 작업 폴더 · 지식 검색 어디에도 없음
- [x] 1.3 (b) 색인 길이 본래 설계인지 확인 — memento `/process-output` · 폴링 `get_input_data_with_file_parsing` · `knowledge_doc_ids` 모두 폼 파일 칸 원본을 다루지 않음 → (c) 로 정함(design.md D1)

## 2. 구현

- [x] 2.1 `core/agents/form_files.py` — 파일 칸 값 알아보기(`files` 버킷 `uploads/` 자리 · 확장자 · Storage 주소에서 키만), 목록 · 중첩 칸 찾기, 안전한 파일 이름, 같은 파일 한 번만 받기, 같은 내용이면 그대로 쓰기 · 다르면 이름 겹침 번호, 50MB 상한
- [x] 2.2 `[InputData]` 의 그 칸을 「첨부 파일 이름 (크기) → /workspace/<인스턴스>/inputs/files/<이름>」으로 바꿔 적기, 실패하면 「내려받지 못함(까닭) · 찾지 말 것」
- [x] 2.3 `executor.py` — `_stage_input_files` · `_download_form_file`(에이전트 저장소 도구와 같은 클라이언트), 채팅이 아닌 실행에서 `_offload_input_data` 앞에 부름
- [x] 2.4 `_offload_input_data(…, attachments=N)` — 첨부가 있을 때만 머리 안내에 「첨부 파일」 여는 법 추가(없으면 예전 글 그대로)
- [x] 2.5 `_build_rework_message` — 피드백 재작업 「원본 작업 지시」에도 같은 내려받기 · 바꿔 적기 · 첨부 안내(spec-check 1회차 지적)
- [x] 2.6 실패 까닭을 정해진 짧은 글로(`failure_reason`, 예외 원문은 로그에만) · 임시 파일 + hard link 로 원자적 배치(spec-check 2회차 주의)

## 3. 시험 · 증거

- [x] 3.1 단위 시험 `tests/test_form_file_inputs.py` 38건(파일 값 알아보기 · 아닌 값 · 목록 · 중첩 · 바꿔 적기 · 같은 파일 · 이름 겹침 · 재실행 · 병렬 단계 · 실패 글 · 실패 까닭 · 상한 · 일부 실패 · 변화 없음 · executor 연결 · 재작업 메시지)
- [x] 3.2 전체 단위 시험을 master 와 비교 — 실패 목록이 같음(이 change 와 무관한 기존 실패 17건)
- [x] 3.3 실제 환경 확인 `tests/live/stage_form_file_live.py` — 시험 테넌트로 실제 Storage 에 올리고, 실제 샌드박스에서 열고, 실제 모델이 바뀐 본문만으로 파일을 읽음
- [x] 3.4 증거 사진 `openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs/`(고친 뒤 PC · 휴대폰 폭, 고치기 전 리허설 기록)

## 4. 문서

- [x] 4.1 스펙 델타 `specs/agent-step-inputs/spec.md`
- [x] 4.2 design.md · record.md · videos.md
