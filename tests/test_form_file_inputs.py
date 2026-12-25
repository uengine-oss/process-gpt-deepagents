"""앞 단계 폼 파일 칸의 파일이 에이전트 단계 작업 폴더로 내려받아지는지.

리허설에서 「소요 작업지(엑셀)」 파일 칸에 올린 파일이 다음 에이전트 단계에는
``{"path": "uploads/…xlsx"}`` 글자로만 건너가, 에이전트가 몇 분 동안 파일을 찾다가
「파일을 열 수 없다」고 사람에게 물었다. 이 시험은 판단(파일 값 찾기 · 바꿔 적기 · 실패 처리)과
executor 의 연결(내려받기 → 입력 머리 안내)을 네트워크 없이 확인한다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.agents import form_files as ff

XLSX_BYTES = b"PK\x03\x04fake-xlsx"


def _input(data: dict, head: str = "[Instruction]\n작업지를 검증한다.") -> str:
    return f"{head}\n\n[InputData]\n{json.dumps(data, ensure_ascii=False)}"


def _data_of(text: str) -> dict:
    m = ff._INPUT_DATA_RE.search(text)
    assert m, text
    return json.loads(m.group(1))


# ─── 파일 값 알아보기 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "value, expected",
    [
        ({"name": "작업지.xlsx", "path": "uploads/1797_ab12.xlsx", "fullPath": "uploads/1797_ab12.xlsx"},
         ("files", "uploads/1797_ab12.xlsx")),
        # supabase fullPath 는 버킷 이름을 앞에 붙이기도 한다
        ({"name": "a.pdf", "fullPath": "files/uploads/a1.pdf"}, ("files", "uploads/a1.pdf")),
        # 예전 공개 주소 · 서명 주소 — 주소로 받지 않고 버킷 · 키만 뽑는다
        ({"url": "http://127.0.0.1:54321/storage/v1/object/public/files/uploads/%EC%9E%91.xlsx"},
         ("files", "uploads/작.xlsx")),
        ({"signedUrl": "https://x.example/storage/v1/object/sign/files/uploads/b.docx?token=abc"},
         ("files", "uploads/b.docx")),
    ],
)
def test_storage_location_recognises_form_file_values(value, expected):
    assert ff.storage_location(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "uploads/1797_ab12.xlsx",                              # 글자만 — 파일 칸 값(객체)이 아님
        {"path": None, "name": None},                          # 올리기 실패로 비운 칸
        {"path": "인사혁신과"},                                 # 확장자 없는 path — 파일로 보지 않음
        {"path": "uploads/../secrets.txt"},                    # 상위 경로
        {"url": "https://example.com/report.pdf"},             # 바깥 주소 — 내려받지 않음
        {"url": "http://h/storage/v1/object/public/chat-images/a.png"},  # 다른 버킷
        {"path": "skills/other-tenant/SKILL.md"},              # 같은 버킷이라도 폼 파일 칸 자리(uploads/)가 아님
        {"url": "http://h/storage/v1/object/public/files/outputs/r.docx"},
        {"path": "팀/2025.v2"},                                 # 확장자처럼 보이는 일반 값
        {"url": "data:application/pdf;base64,AAAA"},
        {"department": "인사혁신과", "count": 12},
    ],
)
def test_storage_location_ignores_non_file_values(value):
    assert ff.storage_location(value) is None


def test_find_file_refs_covers_lists_and_nested_rows():
    data = {
        "proc_receive_form": {
            "work_sheet_file": {"name": "작업지.xlsx", "path": "uploads/1.xlsx"},
            "attachments": [{"name": "근거.pdf", "path": "uploads/2.pdf"}, {"name": "x", "path": None}],
            "rows": [{"line": 1, "evidence": {"name": "사진.png", "fullPath": "uploads/3.png"}}],
            "remarks": "작업지 접수",
        },
        "other_form": "문자열 폼",
    }
    refs = ff.find_file_refs(data)
    assert [(r.location, r.key, r.name) for r in refs] == [
        (("proc_receive_form", "work_sheet_file"), "uploads/1.xlsx", "작업지.xlsx"),
        (("proc_receive_form", "attachments", 0), "uploads/2.pdf", "근거.pdf"),
        (("proc_receive_form", "rows", 0, "evidence"), "uploads/3.png", "사진.png"),
    ]


def test_safe_file_name_keeps_korean_and_strips_paths():
    assert ff.safe_file_name("새솔사단_정원조정_소요제기_2026Q4.xlsx") == "새솔사단_정원조정_소요제기_2026Q4.xlsx"
    assert ff.safe_file_name("../../etc/passwd") == "passwd"
    assert ff.safe_file_name('a:b*c?.xlsx') == "a_b_c_.xlsx"
    assert ff.safe_file_name("", fallback="1.xlsx") == "1.xlsx"


# ─── 내려받기 · 바꿔 적기 ───────────────────────────────────────────────────────

def test_stage_form_files_downloads_into_inputs_and_rewrites_field(tmp_path):
    calls = []

    def download(bucket, key):
        calls.append((bucket, key))
        return XLSX_BYTES

    text = _input({"receive_form": {
        "work_sheet_file": {"name": "작업지.xlsx", "path": "uploads/1797_ab12.xlsx", "fullPath": "uploads/1797_ab12.xlsx"},
        "receive_date": "2026-12-12",
    }})
    new_text, staged = ff.stage_form_files(text, tmp_path, "/workspace/inst-1/inputs", download)

    assert calls == [("files", "uploads/1797_ab12.xlsx")]
    assert (tmp_path / "files" / "작업지.xlsx").read_bytes() == XLSX_BYTES
    assert [s.ok for s in staged] == [True]
    data = _data_of(new_text)
    assert data["receive_form"]["work_sheet_file"] == (
        "첨부 파일 작업지.xlsx (0.0 KB) → /workspace/inst-1/inputs/files/작업지.xlsx"
    )
    assert data["receive_form"]["receive_date"] == "2026-12-12"  # 다른 칸은 그대로
    assert new_text.startswith("[Instruction]\n작업지를 검증한다.")  # 앞 블록 유지


def test_same_file_twice_is_downloaded_once_and_names_do_not_collide(tmp_path):
    calls = []

    def download(bucket, key):
        calls.append(key)
        return key.encode()

    data = {"f": {
        "a": {"name": "같은이름.pdf", "path": "uploads/1.pdf"},
        "b": {"name": "같은이름.pdf", "path": "uploads/2.pdf"},
        "c": {"name": "같은이름.pdf", "path": "uploads/1.pdf"},
    }}
    _, staged = ff.stage_form_files(_input(data), tmp_path, "/workspace/i/inputs", download)
    assert calls == ["uploads/1.pdf", "uploads/2.pdf"]
    paths = [s.container_path for s in staged]
    assert paths[0] == paths[2] == "/workspace/i/inputs/files/같은이름.pdf"
    assert paths[1] == "/workspace/i/inputs/files/같은이름 (2).pdf"


def test_rerun_reuses_identical_file_and_numbers_a_changed_one(tmp_path):
    """재실행 · 피드백 재작업에서 같은 파일은 그대로 쓰고(쌓이지 않음), 내용이 바뀐 같은 이름만 번호를 붙인다."""
    text = _input({"f": {"s": {"name": "작업지.xlsx", "path": "uploads/1.xlsx"}}})
    _, first = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: XLSX_BYTES)
    _, again = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: XLSX_BYTES)
    assert first[0].container_path == again[0].container_path == "/w/inputs/files/작업지.xlsx"
    assert sorted(p.name for p in (tmp_path / "files").iterdir()) == ["작업지.xlsx"]

    _, changed = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: b"PK\x03\x04other")
    assert changed[0].container_path == "/w/inputs/files/작업지 (2).xlsx"
    assert (tmp_path / "files" / "작업지.xlsx").read_bytes() == XLSX_BYTES  # 앞 파일을 덮어쓰지 않음


class _StorageError(Exception):
    """저장소 클라이언트 예외 모양(status 속성)."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def test_failure_is_written_into_the_field_instead_of_a_path(tmp_path):
    def download(bucket, key):
        raise _StorageError("Object not found (http://10.0.0.5:8000/internal)", "404")

    text = _input({"f": {"sheet": {"name": "작업지.xlsx", "path": "uploads/missing.xlsx"}}})
    new_text, staged = ff.stage_form_files(text, tmp_path, "/workspace/i/inputs", download)
    assert [s.ok for s in staged] == [False]
    value = _data_of(new_text)["f"]["sheet"]
    assert value.startswith("첨부 파일 작업지.xlsx — 작업 폴더로 내려받지 못했습니다(저장소에 없음).")
    assert "찾지 말고" in value
    assert "10.0.0.5" not in value and "internal" not in value  # 예외 원문은 입력에 넣지 않음
    assert not (tmp_path / "files").exists() or not any((tmp_path / "files").iterdir())


@pytest.mark.parametrize(
    "exc, reason",
    [
        (_StorageError("x", 403), "읽을 권한 없음"),
        (_StorageError("x", "401"), "읽을 권한 없음"),
        (_StorageError("x", 400), "저장소에 없음"),
        (TimeoutError("slow"), "시간 안에 받지 못함"),
        (PermissionError("denied /host/path"), "작업 폴더에 쓰지 못함"),
        (ff.StageError("파일이 너무 큼(60MB, 상한 50MB)"), "파일이 너무 큼(60MB, 상한 50MB)"),
        (RuntimeError("secret internal detail"), "저장소에서 받지 못함"),
    ],
)
def test_failure_reason_uses_kind_and_status_only(exc, reason):
    assert ff.failure_reason(exc) == reason


def test_failure_reason_recognises_http_client_timeout():
    httpx = pytest.importorskip("httpx")
    assert ff.failure_reason(httpx.ReadTimeout("read timed out")) == "시간 안에 받지 못함"


def test_parallel_step_already_placed_same_or_other_file(tmp_path):
    """같은 인스턴스의 다른 단계가 먼저 같은 이름을 둔 경우 — 같은 내용이면 그대로, 다르면 번호. 임시 파일은 남지 않음."""
    files = tmp_path / "files"
    files.mkdir()
    (files / "작업지.xlsx").write_bytes(XLSX_BYTES)
    text = _input({"f": {"s": {"name": "작업지.xlsx", "path": "uploads/1.xlsx"}}})
    _, same = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: XLSX_BYTES)
    assert same[0].container_path == "/w/inputs/files/작업지.xlsx"
    _, other = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: b"PK-other")
    assert other[0].container_path == "/w/inputs/files/작업지 (2).xlsx"
    assert sorted(p.name for p in files.iterdir()) == ["작업지 (2).xlsx", "작업지.xlsx"]  # .part 없음


def test_too_large_file_is_not_written(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "MAX_FILE_BYTES", 4)
    _, staged = ff.stage_form_files(
        _input({"f": {"s": {"name": "큰.xlsx", "path": "uploads/big.xlsx"}}}), tmp_path, "/w/inputs", lambda b, k: b"12345"
    )
    assert staged[0].error.startswith("파일이 너무 큼")


def test_one_file_too_large_does_not_stop_the_other(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "MAX_FILE_BYTES", 8)
    blobs = {"uploads/ok.xlsx": b"PK-small", "uploads/big.pdf": b"0123456789"}
    text = _input({"f": {"a": {"name": "작업지.xlsx", "path": "uploads/ok.xlsx"},
                         "b": {"name": "근거.pdf", "path": "uploads/big.pdf"}, "memo": "둘 첨부"}})
    new_text, staged = ff.stage_form_files(text, tmp_path, "/w/inputs", lambda b, k: blobs[k])
    assert [s.ok for s in staged] == [True, False]
    data = _data_of(new_text)["f"]
    assert data["a"] == "첨부 파일 작업지.xlsx (0.0 KB) → /w/inputs/files/작업지.xlsx"
    assert data["b"].startswith("첨부 파일 근거.pdf — 작업 폴더로 내려받지 못했습니다(파일이 너무 큼")
    assert data["memo"] == "둘 첨부"
    assert sorted(p.name for p in (tmp_path / "files").iterdir()) == ["작업지.xlsx"]


@pytest.mark.parametrize(
    "text",
    [
        "[Instruction]\n파일 없는 단계",                                        # [InputData] 없음
        _input({"f": {"department": "인사혁신과", "count": 12}}),               # 파일 칸 없음
        "[InputData]\n{깨진 json",                                             # 읽지 못하는 블록
    ],
)
def test_no_file_values_leave_text_untouched(tmp_path, text):
    def download(bucket, key):  # pragma: no cover - 불리면 실패
        raise AssertionError("파일이 없는데 내려받으려 함")

    new_text, staged = ff.stage_form_files(text, tmp_path, "/w/inputs", download)
    assert new_text == text and staged == []


# ─── executor 연결 ────────────────────────────────────────────────────────────

def test_executor_stages_then_offload_header_explains_attachments(tmp_path, monkeypatch):
    import executor
    from core.skills import tools

    monkeypatch.setattr(tools, "WORKSPACE_ROOT", tmp_path)
    token = tools._current_tenant_id.set("oqtfix")
    monkeypatch.setattr(executor, "_download_form_file", lambda bucket, key: XLSX_BYTES)
    try:
        inst = "735610ad-2799-469f-8e2e-867329d76832.f40d0d70-b0ab-8ac2-14ce-262a335561f6"
        text = _input({"receive_form": {
            "work_sheet_file": {"name": "새솔사단_작업지.xlsx", "path": "uploads/1797089937123_e6acca4f.xlsx"},
            "receive_remarks": "새솔사단 작업지 접수",
        }})
        staged_text, count = executor._stage_input_files(text, inst)
        assert count == 1
        ws = executor._sanitize_ws_name(inst, 64)
        host_file = tmp_path / "oqtfix" / ws / "inputs" / "files" / "새솔사단_작업지.xlsx"
        assert host_file.read_bytes() == XLSX_BYTES

        out = executor._offload_input_data(staged_text, inst, attachments=count)
        assert f"- work_sheet_file: \"첨부 파일 새솔사단_작업지.xlsx (0.0 KB) → /workspace/{ws}/inputs/files/새솔사단_작업지.xlsx\"" in out
        assert "uploads/1797089937123_e6acca4f.xlsx" not in out  # 저장소 경로 글자는 더 이상 건너가지 않는다
        assert "작업 폴더에 내려받아 둔 것입니다" in out
        assert "파일이 아니므로 read_file 로 읽지 말고" not in out
    finally:
        tools._current_tenant_id.reset(token)


def test_executor_without_files_keeps_existing_header(tmp_path, monkeypatch):
    import executor
    from core.skills import tools

    monkeypatch.setattr(tools, "WORKSPACE_ROOT", tmp_path)
    token = tools._current_tenant_id.set("oqtfix")
    try:
        text = _input({"f": {"department": "인사혁신과"}})
        staged_text, count = executor._stage_input_files(text, "inst-1")
        assert (staged_text, count) == (text, 0)
        out = executor._offload_input_data(staged_text, "inst-1", attachments=count)
        assert "이전 단계에서 입력한 값입니다. 파일이 아니므로 read_file 로 읽지 말고" in out
    finally:
        tools._current_tenant_id.reset(token)


def test_feedback_rework_message_also_points_at_workspace_file(tmp_path, monkeypatch):
    """피드백 재작업 메시지의 [원본 작업 지시] 에서도 파일 칸은 작업 폴더 경로로 보인다(같은 파일은 다시 쓰지 않음)."""
    import executor
    from core.skills import tools

    monkeypatch.setattr(tools, "WORKSPACE_ROOT", tmp_path)
    token = tools._current_tenant_id.set("oqtfix")
    monkeypatch.setattr(executor, "_download_form_file", lambda bucket, key: XLSX_BYTES)
    try:
        inst = "inst-rework"
        text = _input({"receive_form": {"work_sheet_file": {"name": "작업지.xlsx", "path": "uploads/9_ab.xlsx"}}})
        executor._stage_input_files(text, inst)  # 처음 실행
        msg = executor._build_rework_message("3행 근거를 다시 보세요", text, inst, True)
        assert msg.startswith("[재작업 요청 — 피드백]\n3행 근거를 다시 보세요\n\n[원본 작업 지시]\n")
        assert "첨부 파일 작업지.xlsx (0.0 KB) → /workspace/inst-rework/inputs/files/작업지.xlsx" in msg
        assert "uploads/9_ab.xlsx" not in msg
        assert msg.rstrip().endswith(executor._ATTACHMENT_NOTE)  # 재작업에도 첨부 파일 여는 법을 붙인다
        files = sorted(p.name for p in (tmp_path / "oqtfix" / inst / "inputs" / "files").iterdir())
        assert files == ["작업지.xlsx"]

        # 채팅 재작업은 예전 그대로(내려받지 않음)
        assert executor._build_rework_message("피드백", text, inst, False) == (
            f"[재작업 요청 — 피드백]\n피드백\n\n[원본 작업 지시]\n{text}"
        )
    finally:
        tools._current_tenant_id.reset(token)
