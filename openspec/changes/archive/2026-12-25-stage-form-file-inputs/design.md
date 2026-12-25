# 설계 — 앞 단계 폼 파일 칸의 파일을 에이전트 단계 작업 폴더로 전달

- 상태: 구현함(2026-12-13, 가지 `feat/stage-form-file-inputs`)
- 스펙: `specs/agent-step-inputs/spec.md`
- 증거: `openspec/specs/agent-step-inputs/e2e/results/stage-form-file-inputs/`

## Context

사람 단계 폼의 파일 칸(프론트 `FileField`)은 파일을 Storage `files` 버킷 `uploads/<시각>_<8자>.<확장자>` 로 올린다. 칸 값으로는 `{"name": 원래 이름, "path": "uploads/…", "fullPath": "uploads/…"}` 를 남긴다. 실행 엔진(폴링)은 다음 단계 할 일의 `query` 를 만들 때 이 값을 `[InputData]` JSON 에 그대로 싣는다.

deepagents 는 할 일을 실행할 때 `[InputData]` 의 큰 칸(500바이트 이상)을 인스턴스 작업 폴더 `inputs/*.md` 로 옮기고(`_offload_input_data`), 나머지 칸은 글로 보여 준다. 파일 칸 값은 작아서 `- work_sheet_file: {"path": "uploads/…"}` 글자로 건너갔다. 파일 자체는 어디에도 놓이지 않았다.

- 작업 폴더(샌드박스 `/workspace`)에 없다.
- 지식 검색(memento)에도 없다. 「실행 › 소스 › 파일 추가」로 올린 파일만 색인되어 `knowledge_doc_ids` 로 건너간다. 폼 파일 칸은 그 길을 타지 않는다.

리허설 기록에서 검증 에이전트는 저장소 경로를 셸로 찾다가 결국 사람에게 「파일을 열 수 없다」고 물었다. 그 사이 도구를 37번 불렀고 6분이 걸렸다(`before-agent-searching-pc.png`).

## Goals / Non-Goals

- Goals
  - 폼 파일 칸의 파일이 다음 에이전트 단계 작업 폴더에 놓인다.
  - 에이전트가 그 경로를 입력에서 바로 본다.
  - 실패하면 찾아 헤매지 않게 그 사실을 적는다.
- Non-Goals
  - 지식 검색(memento) 색인 방식 변경.
  - 「소스 › 파일 추가」 흐름.
  - 엑셀 · 한글 해석 도구 추가. 작업 폴더의 파일은 기존 도구로 연다 — 셸(`execute`)은 샌드박스의 python 으로 엑셀을 열고, 문서 구조 추출 도구는 docx · pdf 를 연다.
  - 채팅 턴. 채팅 첨부는 지금처럼 memento 색인(`extras.files`)과 이미지 입력으로 간다.

## Decisions

### D1. (c) 작업 폴더로 내려받기 — (b) 색인은 본래 설계가 아님

폼 파일 칸 파일을 색인하는 길이 본래 있었는지부터 확인했다.

| 살펴본 곳 | 하는 일 | 폼 파일 칸 원본을 다루나 |
|---|---|---|
| 폴링 `process_output` → memento `POST /process-output` | 완료된 할 일의 폼 값을 docx 로 바꿔 드라이브에 올리고 그 docx 를 색인 | 아니오. `file` 칸 원본은 보지 않는다. 드라이브 설정 · 임베딩이 있어야 돈다 |
| 폴링 `get_input_data_with_file_parsing` | 실행 방식이 `crewai-action` 일 때 긴 입력을 요약 | 아니오. 이름과 달리 파일을 읽지 않는다 |
| deepagents `knowledge_doc_ids` | 할 일의 「소스」(`proc_inst_source`)와 정의에 남긴 자료를 검색 범위로 | 아니오. 폼 칸 값은 소스가 아니다 |

(b)는 폼 제출 때 memento 가 색인하게 하는 길인데, 위 표처럼 현재 설계에 그런 길이 없다. 새로 만들려면 폴링 · memento 두 서비스를 바꿔야 하고 임베딩이 있어야 한다. 게다가 색인된 글은 검색 조각이라 엑셀 표의 줄 · 칸 구조가 흐려진다.

(c)는 deepagents 한 곳에서, 이미 단계 입력을 놓는 자리(`/workspace/<인스턴스>/inputs/`)에 원본을 그대로 둔다. 에이전트는 원본을 열어 줄 단위로 읽는다. 그래서 (c)로 정했다.

### D2. 판단은 순수 모듈, 내려받기는 넘겨받는다

`core/agents/form_files.py` 는 다음 판단만 한다.

- 어느 값이 파일 칸 값인가.
- 어디로 내려받아 어떤 글로 바꿔 적나.

내려받기 함수는 부르는 쪽(executor)이 넘긴다. 그래서 단위 시험이 네트워크 없이 돈다. executor 에는 세 가지만 더했다.

- `_stage_input_files`: 작업 폴더 경로를 정하고 내려받기 함수를 이어 준다. 할 일 실행(채팅이 아닌 실행)에서 `_offload_input_data` 앞에 부른다.
- `_offload_input_data(…, attachments=N)`: 머리 안내에 「첨부 파일」을 여는 법을 더한다.
- `_build_rework_message`: 피드백 재작업 메시지를 만든다. 「원본 작업 지시」에도 `_stage_input_files` 를 거쳐, 재작업에서도 파일 칸이 작업 폴더 경로로 보인다. 첨부가 있으면 처음 실행과 같은 안내(`_ATTACHMENT_NOTE`)를 끝에 붙인다. 이 길은 원래부터 큰 칸을 파일로 옮기지 않으므로 그 동작은 그대로 둔다.

### D3. 파일 칸 값 알아보기 — 버킷 · 자리 · 확장자로 좁힌다

다음 조건을 모두 만족할 때만 파일로 본다.

- 객체(dict)이고, `path · fullPath · filePath · file_path · url · fileUrl · publicUrl · signedUrl` 가운데 하나가 다음 중 하나다.
  - `files` 버킷의 폼 파일 자리 키(`uploads/…`). 프론트 파일 칸(`StorageBaseSupabase.uploadFile`)은 늘 이 자리에 올린다.
  - 그 자리를 가리키는 Storage 주소(`/storage/v1/object/{public|sign|authenticated}/files/uploads/…`).
- 키에 확장자가 있다.
- 키에 `..` 가 없다.

글자 하나만 있는 값, 확장자 없는 `path`(부서 이름 같은 값), `uploads/` 가 아닌 같은 버킷의 다른 자리(스킬 · 산출물 등), 다른 버킷, 바깥 주소, `data:` 는 그대로 둔다. 폼 파일 칸이 올리지 않은 자리의 파일은 칸 값을 고쳐 넣어도 내려받지 않는다. Storage 주소라도 주소로 직접 받지 않는다. 버킷 · 키만 뽑아 저장소 클라이언트로 받는다. 그래서 칸 값으로 바깥 주소를 넣어도 서버가 그곳에 요청하지 않는다.

### D4. 내려받기 클라이언트 — 에이전트 저장소 도구와 같은 클라이언트

에이전트용 `download_file` · `download_knowledge_docs` 와 같은 `get_storage_supabase()` 를 쓴다. 더 넓은 권한의 키는 쓰지 않는다 — 에이전트가 이미 도구로 할 수 있는 일보다 넓히지 않기 위해서다.

### D5. 실패는 칸에 적고 실행은 계속

다음 경우에는 그 칸을 「내려받지 못함(까닭) · 찾지 말고 필요하면 다시 첨부를 요청」으로 바꾸고 계속한다.

- 내려받기가 실패한 경우.
- 50MB 상한을 넘은 경우.
- 쓰기가 실패한 경우.
- 시간 안에 받지 못한 경우. 저장소 클라이언트의 기본 시간 제한(20초)이 걸린다. 채팅 첨부 이미지와 같은 값이다.

까닭은 예외의 종류와 HTTP 상태 코드만 보고 정해진 짧은 글로 적는다(`failure_reason`): 저장소에 없음(400 · 404) · 읽을 권한 없음(401 · 403) · 시간 안에 받지 못함 · 파일이 너무 큼 · 작업 폴더에 쓰지 못함 · 저장소에서 받지 못함. 저장소 예외의 원문에는 주소나 내부 문구가 들어갈 수 있으므로 모델 입력에 넣지 않고 로그에만 남긴다.

한 파일의 실패가 다른 파일이나 단계 실행을 막지 않는다. 모듈 밖에서 예외가 나도 원래 본문으로 돌아간다.

### D6. 키 소유 확인 — 위임 판단: 이번에는 넓히지 않고 따로 다룬다

내려받는 키는 폼 값에 적힌 `files/uploads/…` 이다. 이 change 는 그 키를 받을 때 에이전트 저장소 도구(`download_file`)와 같은 클라이언트 · 같은 확인만 한다. 그래서 에이전트가 이미 도구로 할 수 있는 일보다 넓어지지 않는다.

키가 이번 테넌트 · 인스턴스의 것인지 서버가 대조하는 일(폼 제출 기록과 대조, 또는 업로드 키에 테넌트 앞머리를 두는 일)은 프론트 업로드 · 저장소 규칙 · 엔진에 걸친다. 그래서 이 결함 수정에 섞지 않고 조정자에게 보고해 별도 change 로 정한다(record.md 「확인할 것」).

## 고르지 않은 안

| 안 | 고르지 않은 까닭 |
|---|---|
| (b) 폼 제출 때 memento 가 파일 칸 파일을 색인 | 본래 설계에 없는 길이다. 폴링 · memento 두 서비스를 바꿔야 하고 임베딩 · 드라이브 설정이 있어야 한다. 엑셀의 표 구조가 검색 조각으로 흐려진다 |
| 프롬프트에 「파일은 Storage `uploads/…` 에 있다 — `download_file` 도구로 받으라」고만 안내 | 모델이 도구를 골라 부르는 데 기대야 하고, 리허설처럼 찾아 헤맬 수 있다. 실행 전에 확실히 놓아 두는 편이 결정적이다 |
| 엑셀을 글(markdown 표)로 바꿔 `inputs/*.md` 에 둠 | 형식마다 변환기가 필요하고 원본의 시트 · 서식 정보를 잃는다. 원본을 두고 에이전트가 형식에 맞게 열게 한다 |

## 재사용한 것

- `_instance_ws_dir` · `_sanitize_ws_name`: 인스턴스 작업 폴더 자리. `inputs/*.md` 와 같은 규칙이다.
- `core.storage.db.get_storage_supabase`: 에이전트 저장소 도구와 같은 클라이언트.
- `_offload_input_data` 의 본문 · 머리 안내 틀. 파일이 없으면 안내 글이 바뀌지 않는다.
- `[InputData]` 블록을 찾는 규칙. `core/chat/input_images.py` · `_offload_input_data` 와 같은 패턴이다.

## 여러 사용자 · 여러 대일 때

- 파일은 그 할 일을 실행하는 파드의 테넌트 작업 폴더(`<WORKSPACE>/<tenant>/<instance>/inputs/files/`)에 놓인다. 내려받기 · 에이전트 실행이 같은 실행(같은 파드) 안에서 차례로 일어나므로 파드 사이 공유 저장소가 없어도 된다.
- 다른 파드가 같은 인스턴스의 다음 단계를 맡으면, 그 단계도 자기 입력의 파일 칸을 자기 작업 폴더로 다시 받는다.
- 테넌트 작업 폴더는 테넌트마다 따로 마운트된다. 다른 테넌트의 샌드박스에는 보이지 않는다.
- 같은 인스턴스의 병렬 단계(병렬 게이트웨이 뒤 두 에이전트 단계)가 같은 파일을 동시에 받을 수 있다. 파일은 임시 이름(`.<무작위>.part`)에 다 쓴 뒤 hard link 로 최종 이름에 한 번에 내놓는다. 이미 그 이름이 있으면 link 가 실패하므로 덮어쓰지 않는다. 다른 단계가 덜 쓰인 파일을 보는 일도 없다. link 를 못 쓰는 파일 시스템이면 배타 생성(`xb`)으로 쓴다.
- 재실행 · 피드백 재작업 때 같은 이름 · 같은 내용의 파일이 이미 있으면 그 파일을 그대로 쓴다. 파일이 쌓이지 않는다. 내용이 다르면 「이름 (2).확장자」처럼 번호를 붙인다. 앞 실행의 파일을 덮어쓰지 않는다.
- 작업 폴더 정리는 기존 인스턴스 작업 폴더 규칙을 따른다(`inputs/*.md` 와 같음). 이 change 는 정리 규칙을 바꾸지 않는다.

## 그림

```mermaid
classDiagram
    class DeepAgentExecutor {
      <<module executor.py>>
      +execute(context)
      -_stage_input_files(text, instance_id) (text, int)
      -_download_form_file(bucket, key) bytes
      -_offload_input_data(text, instance_id, attachments) text
      -_build_rework_message(feedback, original, instance_id, stage) text
    }
    class form_files {
      <<module core/agents/form_files.py>>
      +storage_location(value) (bucket, key)?
      +find_file_refs(data) FileRef[]
      +stage_files(refs, dest_dir, container_base, download) StagedFile[]
      +rewrite_input_data(text, staged) text
      +stage_form_files(text, dest_dir, container_base, download) (text, StagedFile[])
    }
    class FileRef {
      location
      bucket
      key
      name
    }
    class StagedFile {
      ref
      container_path
      size
      error
      +ok
    }
    class StorageClient {
      <<supabase storage>>
      +download(key) bytes
    }
    class InstanceWorkspace {
      <<host dir = sandbox /workspace>>
      테넌트/인스턴스/inputs — 큰 칸 .md
      테넌트/인스턴스/inputs/files — 폼 파일 원본
    }
    DeepAgentExecutor --> form_files : 판단을 맡김
    form_files --> FileRef
    form_files --> StagedFile
    DeepAgentExecutor --> StorageClient : 내려받기 함수
    form_files --> InstanceWorkspace : 파일을 씀
```

```mermaid
sequenceDiagram
    participant P as 폴링(엔진)
    participant DB as todolist
    participant X as deepagents executor
    participant F as form_files
    participant S as Storage(files)
    participant W as 인스턴스 작업 폴더
    participant A as 에이전트(모델 + 샌드박스)

    P->>DB: 다음 단계 할 일 query = [InputData]{파일 칸: {name, path: uploads/…}}
    X->>DB: 할 일 집기(fetch_pending_task)
    X->>F: stage_form_files(query, inputs 폴더, /workspace/<inst>/inputs, download)
    F->>F: find_file_refs — 파일 칸 값만 고름(버킷 · uploads/ 자리 · 확장자)
    loop 파일마다(같은 키는 한 번)
        F->>S: download(files, uploads/…)
        alt 성공
            S-->>F: 바이트
            F->>W: inputs/files/<원래 이름> 쓰기(같은 내용이 있으면 그대로 씀)
        else 실패 · 50MB 초과
            F-->>F: 「내려받지 못함(까닭)」 기록
        end
    end
    F-->>X: 바꿔 적은 본문 + 결과
    X->>X: _offload_input_data(…, attachments=N) — 「첨부 파일 → 경로」 머리 안내
    X->>A: 사용자 메시지(파일 칸 = /workspace/<inst>/inputs/files/<이름>)
    A->>W: 그 경로의 파일을 열어 읽음(셸 · 문서 도구)
    A-->>X: 단계 결과
    Note over X,F: 피드백 재작업이면 _build_rework_message 가 「원본 작업 지시」에 같은 내려받기 · 바꿔 적기를 한다
```

배포 변화 없음: 새 서비스 · 환경 변수 · 버킷 · 권한이 없다. 이미 쓰던 Storage 클라이언트와 작업 폴더를 그대로 쓴다.

## Risks / Trade-offs

- 큰 파일을 단계마다 내려받는다. 크기는 받은 뒤에 견준다. 저장소 클라이언트의 내려받기가 내용을 한 번에 돌려주기 때문이다. 50MB 상한을 넘으면 쓰지 않고 버린다. 파일 칸은 보통 업무 문서 한두 개라 시작 지연은 크지 않다(실측: 6.3KB 엑셀 즉시). 한 단계의 파일 수 · 합계 상한은 두지 않았다. 폼에 파일 칸이 몇 개뿐이기 때문이다. 메모리는 한 파일씩 받고 쓴 뒤 놓으므로, 한 파드의 최대치는 「동시에 도는 할 일 수 × 50MB」 정도다.
- 엑셀은 샌드박스에서 여는 방법(파이썬 라이브러리 설치 등)에 기대야 한다. 실측에서 모델은 `openpyxl` 을 설치하고 열었다(14.5초). 해석 도구를 따로 두는 일은 범위 밖이다.
- 내려받기는 에이전트 저장소 도구와 같은 클라이언트 · 같은 버킷만 쓴다. 새 권한 · 새 키를 더하지 않는다.

- `[InputData]` 블록을 찾는 정규식이 `_offload_input_data` · 채팅 첨부 이미지 · 이 모듈에 따로 있다. 이 change 는 기존 두 곳을 건드리지 않으려고 같은 패턴을 썼다. 공용 함수 하나로 모으는 일은 후속으로 남긴다(record.md 「남은 것」). 지식 문서 내려받기(`download_knowledge_docs`)와 파일 받기 반복문을 합치는 일도 같다.

## 결과

- 실측(지어낸 시험 테넌트 oqtfix, 실제 Storage · 샌드박스 · 회사 게이트웨이 모델): 올린 엑셀이 `inputs/files/` 에 같은 해시로 놓였다. 에이전트는 바뀐 본문만 받고 도구 4번 · 14.5초 만에 네 줄을 정확히 표로 답했다.
- 고치기 전 리허설 기록은 도구 37번 · 6분 뒤 사람에게 물음이었다.
