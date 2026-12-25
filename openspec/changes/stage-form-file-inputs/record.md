# 기록 — stage-form-file-inputs

- PR: https://github.com/uengine-oss/process-gpt-deepagents/pull/22 (초안)
- 가지: `feat/stage-form-file-inputs` (origin/master 32c2b4d 에서)

## 원인

사람 단계 폼의 파일 칸(프론트 `FileField`)은 파일을 Storage `files` 버킷 `uploads/<시각>_<8자>.<확장자>` 로 올린다. 칸 값으로는 `{"name", "path", "fullPath"}` 만 남긴다. 엔진(폴링)은 다음 에이전트 단계 할 일의 본문 `[InputData]` 에 이 값을 그대로 싣는다.

deepagents 는 그 본문을 글로만 다뤘다. 큰 칸은 `inputs/*.md` 로 옮겼지만 파일 칸 값은 작아서 `{"path": "uploads/…"}` 글자로 건너갔다. 파일 자체는 다음 두 곳 어디에도 놓이지 않았다.

- 인스턴스 작업 폴더(샌드박스 `/workspace`).
- 지식 검색. memento 가 색인하는 것은 「소스 › 파일 추가」 파일과 완료 산출물 docx 뿐이다.

그래서 에이전트는 없는 파일을 셸 · `read_file` · 검색으로 찾아 헤맸다. 리허설 기록에서는 도구를 37번 부르고 약 6분 뒤 사람에게 「파일을 열 수 없다」고 물었다(`before-agent-searching-pc.png`).

(b) 색인과 (c) 작업 폴더 중 어느 쪽인지 정한 까닭은 design.md D1 에 있다. 폼 파일 칸 원본을 색인하는 길은 본래 설계에 없어서 (c) 로 정했다.

## 고친 것

- 새 모듈 `core/agents/form_files.py`. 판단만 하고, 내려받기 함수는 부르는 쪽이 넘긴다.
  - 파일 칸 값 알아보기: 객체의 `path · fullPath · url …` 이 `files` 버킷의 폼 파일 자리(`uploads/…`) 키나 그 자리의 Storage 주소이고 확장자가 있을 때만 파일로 본다. 같은 버킷의 다른 자리 · 바깥 주소는 건드리지 않는다. 주소로 직접 받지 않고 키만 뽑는다.
  - 목록 · 중첩 칸까지 찾는다. 같은 파일은 한 번만 받는다.
  - 파일 이름은 한글을 살리고 경로 조각을 걷어 낸다. 같은 이름 · 같은 내용의 파일이 이미 있으면(재실행 · 재작업) 그대로 쓰고, 내용이 다르면 「 (2)」를 붙인다. 50MB 상한을 둔다.
  - `[InputData]` 의 그 칸을 「첨부 파일 <이름> (<크기>) → /workspace/<인스턴스>/inputs/files/<이름>」으로 바꿔 적는다.
  - 실패하면 「첨부 파일 <이름> — 작업 폴더로 내려받지 못했습니다(까닭). 이 파일을 찾지 말고, 내용이 꼭 필요하면 담당자에게 다시 첨부해 달라고 요청하세요.」로 바꿔 적는다. 까닭은 예외 종류 · 상태 코드로 정한 짧은 글이다(저장소에 없음 · 읽을 권한 없음 · 시간 안에 받지 못함 · 파일이 너무 큼 · 작업 폴더에 쓰지 못함 · 저장소에서 받지 못함). 예외 원문은 로그에만 남긴다.
  - 파일은 임시 이름에 다 쓴 뒤 hard link 로 최종 이름에 내놓는다. 같은 인스턴스의 병렬 단계가 동시에 받아도 덜 쓰인 파일을 보거나 서로 덮어쓰지 않는다.
- `executor.py`
  - `_stage_input_files(text, instance_id)`: 이번 인스턴스 작업 폴더의 `inputs/` 아래 `files/` 로 내려받는다. 이 폴더는 큰 입력 칸을 `inputs/*.md` 로 두는 곳과 같다. 예외가 나면 원래 본문으로 돌아간다.
  - `_download_form_file(bucket, key)`: 에이전트 저장소 도구와 같은 클라이언트를 쓴다.
  - 할 일 실행(채팅이 아닌 실행)에서 `_offload_input_data` 앞에 부른다.
  - `_offload_input_data(…, attachments=N)`: 첨부가 있으면 머리 안내에 「첨부 파일 … → 경로를 직접 열고, 엑셀 · 한글 · PDF 는 형식에 맞는 방법으로, 다른 곳에서 찾지 말 것」을 더한다. 첨부가 없으면 예전 글 그대로다.
  - `_build_rework_message`: 피드백 재작업 메시지의 「원본 작업 지시」에도 같은 내려받기 · 바꿔 적기를 하고, 첨부가 있으면 같은 여는 법 안내(`_ATTACHMENT_NOTE`)를 붙인다. 채팅 재작업은 예전 그대로다.
- 독립 검증(spec-check) 1회차 지적 「재작업 길에서 내려받지 않음」 · 「design 문구 불일치」를 고쳤다. 같은 회차의 주의 항목도 반영했다: 키를 `uploads/` 로 좁힘 · 같은 파일 다시 쓰기 · 일부 실패 시나리오 · 시간 제한 · 크기 확인 시점을 design 에 적음.
- 독립 검증 2회차: 고칠 것 0 · 물을 것 1(폼 값에 적힌 키의 소유를 서버가 대조할지). 주의 항목을 반영했다 — 실패 까닭을 정해진 글로 바꾸고 예외 원문은 로그에만, 병렬 단계의 원자적 파일 배치, 재작업 안내, 시간 초과 · 일부 실패 시나리오, 스펙 조건을 관찰 가능한 말로. 물을 것은 design D6 「위임 판단」으로 적었다: 이번 change 는 에이전트 저장소 도구와 같은 권한에 머물고, 키 소유 대조는 조정자에게 보고해 별도 change 로 정한다.

## 시험

- 단위: `.venv/bin/python -m pytest tests/test_form_file_inputs.py -q` → 38 passed.
  - 확인한 것: 파일 값 알아보기 4 · 아닌 값 11 · 목록 · 중첩 · 이름 · 바꿔 적기 · 같은 파일 · 이름 겹침 · 재실행 때 같은 파일 다시 씀 · 병렬 단계가 먼저 둔 파일 · 실패 글(예외 원문 숨김) · 실패 까닭 8 · 상한 · 일부만 실패 · 변화 없음 3 · executor 연결 2 · 피드백 재작업 메시지 1.
- 전체 단위: `.venv/bin/python -m pytest tests -q --ignore=tests/live`.
  - master 32c2b4d: 17 failed · 896 passed · 14 skipped.
  - 이 가지: 17 failed · 934 passed · 14 skipped.
  - 실패 목록은 두 쪽이 같다. 실패 17건은 master 에서도 나는 기존 실패로 이 change 와 무관하다. 예를 들어 `tests/test_input_data_offload.py` 6건은 시험이 모듈 속성을 바꾸려다 TypeError 로 실패한다.
- 실제 환경(폴링을 끈 deepagents 시험 인스턴스, 시험 테넌트 `oqtfix`, 실제 Storage · 실제 샌드박스 컨테이너 · 회사 게이트웨이 모델):
  `.venv/bin/python tests/live/stage_form_file_live.py --accounts <시험 계정 파일> --email <시험 관리자> --tenant oqtfix --file <시험 작업지 xlsx> --out openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs --agent`
  - 프론트 파일 칸과 같은 키로 `files/uploads/1797112510346_88c8185a.xlsx`(6,468바이트)를 올렸다.
  - 내려받은 1건이 호스트 작업 폴더 `<WORKSPACE>/oqtfix/<인스턴스>/inputs/files/` 에 놓였다. sha256 이 원본과 같다.
  - 에이전트가 받는 본문의 파일 칸이 `/workspace/<인스턴스>/inputs/files/<이름>` 으로 바뀌었다. `uploads/` 글자는 남지 않았다.
  - 샌드박스 안에서 그 경로로 파일이 보이고 열렸다(exit 0). 표 네 줄 P510 · P231 · P411 · P512 가 나왔다.
  - 실제 모델은 바뀐 본문만 받았다. 도구 4번(ls · execute ×3)으로 14.5초 만에 네 줄을 정확히 표로 답했다(고치기 전 리허설: 37번 · 약 6분 · 사람에게 물음).
  - 올린 시험 파일은 끝에 지웠다(200). todolist 할 일은 만들지 않았다. 폴링하는 다른 deepagents 가 집어 가지 않게 하기 위해서다.
  - 검증 지적을 고친 뒤(키 좁힘 · 재작업 길 · 실패 까닭 · 원자적 배치) 같은 명령을 모델 확인 없이 다시 돌려 통과를 확인했다(staged=1 · sandbox exit 0 · 정리 200). 사진은 첫 회차 결과다.
  - 실제 저장소에서 없는 키를 받으면 `StorageApiError` 404 → 까닭 「저장소에 없음」으로 적히는 것을 확인했다(읽기만 함).
- 사진(`openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs/`). UI 변화가 없어 시험 결과 화면을 찍었다.
  - `stage-form-file-live-pc.png`(1440): 고친 뒤 — 올린 파일 · 바꾸기 전/뒤 본문 · 샌드박스에서 연 결과 · 실제 모델 확인.
  - `stage-form-file-live-mobile.png`(390): 같은 결과의 휴대폰 폭.
  - `before-agent-searching-pc.png`: 고치기 전 리허설 기록(읽기만 함) — 파일 칸 값 글자만 받은 에이전트가 찾아 헤매다 사람에게 물음. 이번 결함과 상관없는 다른 실행 폴더를 살펴본 도구 호출 3줄은 공개 기록에서 뺐다(호출 수 37번에는 들어 있음, 원본은 조정자 쪽에 둠).
  - 원자료: `stage-form-file-live.json` · `.html`, `before-agent-searching.html`.

- **12-18 실제 Process GPT 화면에서 처음부터 끝까지 진행한 시험(영상 회차)** — 폼 제출 → 엔진 → 이 가지 deepagents 의 에이전트 단계까지 실제 화면에서 실행했다.
  - 화면: process-gpt-vue3 를 빌드해 `vite preview`(:5291)로 띄웠다(빌드 원본은 main 에 설정 화면 수정만 더한 `feat/mcp-import-all-servers` 작업 트리 — 이 change 와 무관). 로컬 Supabase · completion(:8197, `DEFAULT_TENANT_ID=oqtfix`) · 엔진(공용 폴링)에 붙였다.
  - deepagents: 이 가지 코드를 폴링을 켠 상태로 :8898 에 띄웠다. 공용 deepagents(옛 코드, 폴링 켬)가 `deepagents` 할 일을 테넌트와 관계없이 가져가므로, 시험 정의의 에이전트 단계는 시험 실행기 이름을 `deepagents-sff` 로 지정하고 이 인스턴스도 그 이름으로 폴링하게 했다(`tests/live/stage_form_file_ui_server.py` — `server.AGENT_TYPE` 만 바꿨으며, 제품 코드는 수정하지 않았다).
  - 시험 정의 · 에이전트 프로필 · 시험 엑셀: `tests/live/stage_form_file_ui_fixture.py`(가상의 회사 가나정밀 「충원 요청 검토」 — 충원 요청 접수(파일 칸) → 충원 요청 검토 에이전트).
  - 실행: `UX_BASE_URL=… UX_ACCOUNTS=<계정 파일> SFF_XLSX=<엑셀> SFF_SHOTS=<사진 폴더> SFF_WORKSPACE=<작업 폴더>/oqtfix PW_MODULE=<playwright> node tests/live/stage_form_file_ui.mjs` → **6/6 통과**했다.
    - 제출 뒤 다음 단계의 할 일을 시험 실행기가 가져갔다(agent_orch=deepagents-sff).
    - 올린 엑셀이 인스턴스 작업 폴더 `inputs/files/가나정밀_2027상반기_충원요청.xlsx` 에 저장되었으며, 해시는 원본과 같았다(sha256 c26cd936…).
    - 에이전트는 도구 호출 5번(이전 단계 산출물 조회 · ls 작업 폴더 · read_file xlsx 스킬 · ls `inputs/files` · execute openpyxl)으로 해당 경로를 열었고 `uploads/` 를 찾지 않았다. 할 일을 가져온 뒤 완료하기까지 약 18초가 걸렸다.
    - 에이전트가 폼을 채워 단계를 완료했다(확인한 줄 5 · 증감 합계 9 · 5번 줄 사유 없음).
    - 창 너비 1024 의 어두운 테마 · 휴대폰 너비 390 에서도 결과 화면(에이전트 작업 요약)이 열렸다.
  - 사진 `openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs/real-app-1218/` — PC 1280: `s01-definition` · `s02-start-form-filled` · `s03-kanban-agent-working` · `s04-agent-result` · `s05-agent-log-ls`(ls 결과에 작업 폴더 경로가 표시되었다) · `s06-result-form`, 좁은 창의 어두운 테마: `w1-result-narrow-dark`, 휴대폰: `p1-result-phone`, 원자료 `stage-form-file-ui.json`. 모두 직접 열어 확인했다.
  - 녹화 전 탐색 회차에서 모델이 계산 오류를 넣어 둔 줄(4번 줄의 증감을 틀리게 적었다)을 맞다고 판단한 일이 있어, 시연 엑셀에는 「사유가 빈 줄」 하나만 두었다 — 이는 파일 전달과 무관한 모델의 판단 품질 문제이다.
  - 녹화 중 확인한 문제(이 change 와 무관하며, 수정하지 않았다): vue3 의 어두운 테마에서 읽기 전용 폼 칸이 밝은 바탕에 밝은 글자로 표시되어 값이 거의 보이지 않았고(`w1`), BPMN 도구 막대가 레인 이름을 가렸다. `vite preview` 는 `/definition` · `/instance` 프록시가 화면 주소(`/definition-map` · `/instancelist/…`)까지 처리해 새로 열면 500 오류가 발생했으므로, 시험용 preview 설정에서만 index.html 로 연결했다(개발 서버에서는 spaFallbackPlugin 이 이미 처리하고 있었다).
  - 시험 뒤 정리: 시험 정의 · 폼 · 에이전트 프로필 · 인스턴스 · 할 일 · 이벤트, 올린 시험 파일(Storage), 인스턴스 작업 폴더를 지웠다(아래 「영상」의 삭제 관련 항목).

## 확인할 것

- **폼 값에 적힌 키의 소유를 서버가 대조할지(독립 검증 「물을 것」).** 이번 change 는 에이전트 저장소 도구와 같은 클라이언트 · 같은 확인에 머문다(design D6). 대조 방식(폼 제출 기록과 대조 · 업로드 키에 테넌트 앞머리)은 프론트 · 저장소 규칙 · 엔진에 걸쳐 별도 change 로 정한다. 조정자에게 보고했다.
- **인스턴스 사이 작업 폴더 읽기.** 리허설에서 한 인스턴스의 에이전트가 같은 테넌트의 다른 인스턴스 산출물을 열어 보았다. 실행 격리 결함으로 본다.
  - 원인 분석과 처리 방안은 조정자에게 따로 보고했고, 별도 change 로 다룬다.
  - 이 change 의 내려받기는 이번 인스턴스 폴더에만 쓰므로 이 문제를 넓히지 않는다.
- **이 저장소의 `.gitignore` 에 `openspec/` 이 있다.** 그래서 change 폴더와 증거 사진은 `git add -f` 로 넣었다. 이 저장소에서 openspec 문서를 추적할지는 관리자가 정할 일이다. 추적하지 않기로 하면 이 PR 에서 openspec 파일만 빼면 된다.
- **폴링을 포함한 전체 흐름 시험** — 12-18 에 시험 실행기 이름(`deepagents-sff`)으로 전체 흐름을 실행해 통과했다(위 「시험」). 실행기 이름을 `deepagents` 로 유지한 채 공용 폴링으로 실행하는 시험은 아직 하지 않았다. 운영 중인 시험 랩의 deepagents(폴링 켬)를 멈추지 않기로 했기 때문이다.
  - 필요한 창: 약 10~15분. 그 동안 랩의 deepagents 를 이 가지 코드로 바꿔 띄운다.
  - 시험 테넌트에서 「파일 칸이 있는 사람 단계 → 에이전트 단계」 인스턴스 하나를 돌리고, 끝나면 원래 deepagents 로 되돌린다.
- 엑셀은 샌드박스에서 여는 방법에 기댄다. 실측에서 모델은 라이브러리를 설치하고 열었다. 샌드박스 이미지에 기본으로 넣을지는 따로 정할 일이다.

## 남은 것

- `[InputData]` 블록을 찾는 정규식이 `_offload_input_data` · 채팅 첨부 이미지 · `form_files` 에 따로 있다. 지식 문서 내려받기(`download_knowledge_docs`)와 파일 받기 반복문도 둘이다. 공용 함수로 모으는 일은 후속으로 남긴다(design.md 「Risks」).
- 실행기 이름을 `deepagents` 로 유지한 채 공용 폴링까지 포함해 전체 흐름을 시험하는 일이 남았다(위 「확인할 것」의 시간). 시험 실행기 이름으로는 12-18 에 통과했다.
- 검증 · 2026-12-13 07:13 · 단계 A+B · 고칠 것 0 · 물을 것 1 → 곧바로 구현하는 change — 계획 검토 없이: 고칠 것은 구현자가 고치고, 물을 것은 오케스트레이터가 사용자에게 (verify.md)
- 검증 · 2026-12-13 07:18 · 단계 A+B · 통과 (verify.md)



## 영상

- 데모(실제 화면 · 대역은 시험 실행기 이름뿐): https://youtu.be/ZMDiz8LKVvc (1:34, 일부 공개, 가로 1920×1080). 실제 Process GPT 화면(로컬 Supabase · completion · 엔진)에 시험 관리자로 로그인해 정의 체계도 → 「충원 요청 검토」 → 실행 → 파일 칸에 「가나정밀_2027상반기_충원요청.xlsx」 첨부 및 접수일 · 비고 · 체크포인트 입력 → 제출 → 인스턴스 칸반(검토 단계 「에이전트 작업중」) → 검토 단계의 「에이전트에 맡기기」 작업 기록(도구 호출이 하나씩 추가되었다) → 결과 · ls 결과의 `/workspace/<인스턴스>/inputs/files/…xlsx` → 에이전트가 채운 폼(확인한 줄 5 · 증감 합계 9 · 5번 줄 사유 없음)을 보여 주었다. 에이전트 단계는 이 가지 deepagents 가 맡도록 시험 실행기 이름을 `deepagents-sff` 로 지정했다(나레이션 첫 부분 · 설명에 밝혔다). 그 밖에 대역을 사용한 부분은 없다. 나레이션은 로컬 Qwen3-TTS(안치윤 복제)로 제작했다.
- 구현 설명: https://youtu.be/mTJ-_VhoeVE (3:02, 일부 공개). 문제(리허설 기록을 다시 그린 슬라이드) → 수정 위치((b) 색인 대신 (c) 작업 폴더를 선택한 내용을 담은 표) → 구성(새 모듈 form_files.py · executor) → 흐름(바꾸기 전 · 뒤 · 실패) → 새로 정한 내용 · 독립 검토에서 수정한 내용을 담은 표 → 실제 화면(시험 사진 s02 · s05 · s06 · p1 확대) → 시험 결과 · 수행하지 않은 항목 → 맺음 순서로 설명했다. 나레이션은 로컬 Qwen3-TTS 로 제작했다.
- 원본 폴더: `pgpt-pro/demo/product/stage-form-file-inputs-demo-ko/`(녹화는 `tests/live/stage_form_file_ui.mjs` 를 `REC_DIR` 로 실행하면서 진행했다 — 한 번의 실행으로 시험과 녹화를 함께 했다) · `pgpt-pro/demo/explain/`(slug `stage-form-file-inputs-ko`)이다.
- 장면 사진: `openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs-demo-ko-frame-01~05.webp`(접수 폼 · 칸반 · 작업 기록 · 작업 폴더 경로 · 채운 폼). 시험 사진은 `stage-form-file-inputs/real-app-1218/` 에 있다(위 「시험」).
- 12-15 공장 회차 영상(시험 결과 화면 사진 + macOS 목소리)은 쓰지 않았다. 해당 영상의 로컬 사본(`factory-1215/media/stage-form-file-inputs/`)은 제작 파일 삭제 대상이다.

- 제작 파일 삭제 · 2026-12-18 23:25 · 지운 곳 28곳 · 약 207MB — `pgpt-pro/demo/product/stage-form-file-inputs-demo-ko/`(녹화 · 편집 · 나레이션 · 최종본), `pgpt-pro/demo/explain/` 의 `diagrams/stage-form-file-inputs-ko-*.html` · `extra/stage-form-file-inputs-ko-*.png` · `narration/stage-form-file-inputs-ko/` · `preview/stage-form-file-inputs-ko/` · `out/00-stage-form-file-inputs-ko.*` · `scripts/stage-form-file-inputs-ko.json`, 12-15 공장 사본 `factory-1215/media/stage-form-file-inputs/`, scratch(`worktrees/pgfix-1213/scratch/sff-video/` · 두 change 가 같이 쓴 녹화용 앱 빌드 `mi-video/` · 준비 확인 스크립트), 인스턴스 작업 폴더 `workspace/oqtfix/sff-staffing-review.*` 2곳. 두 링크 모두 oEmbed 200 · 일부 공개 · 구독자 알림 끔을 확인하고 링크를 push(a20a125)한 뒤 지웠다. git 이 추적하는 시험 사진 · 장면 사진 · 시험 스크립트는 남겼다. 시험 데이터(시험 정의 · 폼 · 에이전트 프로필 · 인스턴스 · 할 일 · 이벤트 · 채팅 · 실행 이력)와 올린 시험 엑셀 3개(Storage)도 지우고 남은 행 0 을 확인했다. 띄운 서버(deepagents :8898 · vite preview :5291 · completion :8197)는 내렸다.

## 영상 요청

- 영상 요청 · 2026-12-18 04:11 · PO · (글 없음)
- 영상 · 2026-12-18 21:13 · 만드는 중 · 에이전트가 실제 앱 화면으로 녹화(12-17 규칙)

## 검수 요청

- 검수 요청 · 2026-12-25 09:48
