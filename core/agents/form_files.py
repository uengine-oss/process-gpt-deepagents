"""core/agents/form_files.py — 앞 단계 폼의 파일 칸 파일을 에이전트 단계 작업 폴더로 내려받는다.

사람 단계 폼의 파일 칸은 파일을 Storage `files` 버킷에 올리고, 칸 값으로
``{"name": 원래 이름, "path": "uploads/…", "fullPath": "uploads/…"}`` 를 남긴다.
다음 에이전트 단계의 입력(``[InputData]``)에는 이 값만 실린다. 에이전트는 경로 글자만 받고,
파일은 작업 폴더에도 지식 검색에도 없다. 그래서 에이전트는 없는 파일을 몇 분 동안 찾다가
사람에게 「파일을 열 수 없다」고 묻게 된다.

그래서 에이전트 단계를 시작할 때 다음 일을 한다.

- 칸 값이 가리키는 파일을 그 인스턴스 작업 폴더의 ``inputs/files/`` 아래로 내려받아 둔다.
  이 자리는 큰 입력 칸을 ``inputs/*.md`` 로 옮겨 두는 곳과 같다.
- 입력의 그 칸을 작업 폴더 경로를 적은 글로 바꾼다.
- 내려받지 못하면 그 사실을 칸에 적는다. 에이전트가 찾느라 헤매지 않게 하기 위해서다.

이 모듈은 판단(어느 값이 파일인가 · 어디로 바꿔 적나)만 한다. 내려받기는 부르는 쪽이 넘기므로
단위 시험이 네트워크 없이 돈다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote

logger = logging.getLogger(__name__)

# 폼 파일 칸이 올리는 버킷과 키 앞머리(프론트 StorageBaseSupabase.uploadFile → files/uploads/<시각>_<8자>.<확장자>).
# 이 버킷 · 이 앞머리의 파일만 내려받는다. 같은 버킷의 다른 자리(스킬 · 산출물 등)와 바깥 주소는 건드리지 않는다.
FORM_FILE_BUCKET = "files"
FORM_FILE_PREFIX = "uploads/"
# 인스턴스 작업 폴더 inputs/ 아래에 둘 하위 폴더
STAGED_SUBDIR = "files"
# 한 파일 상한. 넘으면 내려받지 않고 실패로 적는다.
MAX_FILE_BYTES = 50 * 1024 * 1024

# 칸 값에서 저장소 경로를 찾을 키(프론트 FileField 가 남기는 이름 · 예전 이름)
_PATH_KEYS = ("path", "fullPath", "filePath", "file_path")
_URL_KEYS = ("url", "fileUrl", "publicUrl", "publicURL", "signedUrl")
# Storage 주소(공개 · 서명 · 인증)에서 버킷과 키를 뽑는다. 주소로 직접 내려받지는 않는다.
_STORAGE_URL_RE = re.compile(r"/storage/v1/object/(?:public|sign|authenticated)/([^/?#]+)/([^?#]+)")
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)
_INPUT_DATA_RE = re.compile(r"\[InputData\]\s*\n([\s\S]+?)(?=\n\[|\Z)")
_UNSAFE_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')

ATTACHED_PREFIX = "첨부 파일"


@dataclass
class FileRef:
    """입력 데이터 안에서 파일 하나를 가리키는 자리."""

    location: tuple  # data 안의 경로(키 · 목록 번호)
    bucket: str
    key: str
    name: str


@dataclass
class StagedFile:
    ref: FileRef
    container_path: str = ""
    size: int = 0
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.container_path) and not self.error


def _key_from_text(text: str) -> tuple[str, str] | None:
    s = text.strip()
    if not s:
        return None
    m = _STORAGE_URL_RE.search(s)
    if m:
        bucket, key = m.group(1), unquote(m.group(2)).strip("/")
    elif _SCHEME_RE.match(s) or s.lower().startswith("data:"):
        return None  # 바깥 주소 · data URL 은 우리 저장소 파일이 아니다
    else:
        bucket, key = FORM_FILE_BUCKET, s.lstrip("/")
        # supabase 가 돌려주는 fullPath 는 버킷 이름을 앞에 붙이기도 한다(files/uploads/…)
        if key.startswith(FORM_FILE_BUCKET + "/"):
            key = key[len(FORM_FILE_BUCKET) + 1:]
    if bucket != FORM_FILE_BUCKET or not key.startswith(FORM_FILE_PREFIX):
        return None
    if any(part in ("", ".", "..") for part in key.split("/")):
        return None
    # 파일 키에는 확장자가 있다 — 「path」를 가진 다른 객체(폴더 · 경로 표시 등)를 파일로 오인하지 않게
    if not Path(key).suffix:
        return None
    return bucket, key


def storage_location(value: Any) -> tuple[str, str] | None:
    """칸 값이 폼 파일 칸이 올린 Storage 파일을 가리키면 (버킷, 키), 아니면 None."""
    if not isinstance(value, dict):
        return None
    for k in _PATH_KEYS + _URL_KEYS:
        v = value.get(k)
        if isinstance(v, str):
            loc = _key_from_text(v)
            if loc:
                return loc
    return None


def _display_name(value: dict, key: str) -> str:
    for k in ("name", "originalFileName", "fileName", "file_name"):
        v = value.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return Path(key).name


def find_file_refs(data: Any) -> list[FileRef]:
    """입력 데이터(폼 id → 칸 → 값)에서 파일 값을 모두 찾는다. 목록 · 중첩 칸도 본다."""
    refs: list[FileRef] = []

    def walk(node: Any, path: tuple) -> None:
        loc = storage_location(node)
        if loc:
            refs.append(FileRef(location=path, bucket=loc[0], key=loc[1], name=_display_name(node, loc[1])))
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + (k,))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + (i,))

    if isinstance(data, dict):
        for k, v in data.items():
            walk(v, (k,))
    return refs


def safe_file_name(name: str, fallback: str = "file") -> str:
    """작업 폴더에 쓸 파일 이름. 한글은 그대로 두고 경로 구분자 · 제어 문자만 바꾼다."""
    base = Path(str(name or "")).name  # 경로가 섞여 와도 마지막 조각만
    cleaned = _UNSAFE_NAME_RE.sub("_", base).strip(" .")
    return (cleaned or fallback)[:120]


def _same_content(path: Path, data: bytes) -> bool:
    return path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data


def _claim(tmp: Path, final: Path, data: bytes) -> bool:
    """다 쓴 임시 파일을 ``final`` 이름으로 한 번에 내놓는다. 이미 그 이름이 있으면 False(덮어쓰지 않음).

    hard link 는 이미 있으면 실패하고, 다 쓴 파일만 보이게 한다 — 같은 인스턴스의 병렬 단계가 같은 파일을
    동시에 받아도 덜 쓰인 파일을 보거나 서로 덮어쓰지 않는다. link 를 못 쓰는 파일 시스템이면 배타 생성으로 쓴다.
    """
    try:
        os.link(tmp, final)
        return True
    except FileExistsError:
        return False
    except OSError:
        try:
            with open(final, "xb") as fh:
                fh.write(data)
            return True
        except FileExistsError:
            return False


def _place(dest: Path, name: str, data: bytes, taken: set[str]) -> str:
    """``dest`` 에 파일을 두고 그 이름을 돌려준다. 같은 이름 · 같은 내용의 파일이 이미 있으면(재실행 · 피드백 재작업 ·
    병렬 단계) 그것을 그대로 쓰고, 내용이 다르면 「이름 (2).확장자」처럼 번호를 붙여 덮어쓰지 않는다."""
    stem, suffix = Path(name).stem, Path(name).suffix
    tmp = dest / f".{uuid.uuid4().hex}.part"
    tmp.write_bytes(data)
    try:
        candidate, n = name, 2
        while True:
            if candidate not in taken:
                final = dest / candidate
                if _claim(tmp, final, data) or _same_content(final, data):
                    break
            candidate = f"{stem} ({n}){suffix}"
            n += 1
    finally:
        tmp.unlink(missing_ok=True)
    taken.add(candidate)
    return candidate


def stage_files(
    refs: list[FileRef],
    dest_dir: Path,
    container_base: str,
    download: Callable[[str, str], bytes],
) -> list[StagedFile]:
    """파일을 ``dest_dir/files/`` 로 내려받는다. 한 파일 실패가 다른 파일을 막지 않는다.

    같은 파일(버킷 · 키)을 여러 칸이 가리키면 한 번만 내려받는다.
    """
    if not refs:
        return []
    target = Path(dest_dir) / STAGED_SUBDIR
    base = f"{container_base.rstrip('/')}/{STAGED_SUBDIR}"
    done: dict[tuple[str, str], StagedFile] = {}
    taken: set[str] = set()
    out: list[StagedFile] = []
    for ref in refs:
        prev = done.get((ref.bucket, ref.key))
        if prev is not None:
            out.append(StagedFile(ref=ref, container_path=prev.container_path, size=prev.size, error=prev.error))
            continue
        staged = StagedFile(ref=ref)
        try:
            data = download(ref.bucket, ref.key)
            if not isinstance(data, (bytes, bytearray)):
                raise StageError("내려받은 내용이 파일이 아님")
            if len(data) > MAX_FILE_BYTES:
                raise StageError(f"파일이 너무 큼({len(data) // (1024 * 1024)}MB, 상한 {MAX_FILE_BYTES // (1024 * 1024)}MB)")
            target.mkdir(parents=True, exist_ok=True)
            fname = _place(target, safe_file_name(ref.name, Path(ref.key).name), bytes(data), taken)
            staged.container_path = f"{base}/{fname}"
            staged.size = len(data)
        except Exception as exc:  # 내려받기 · 쓰기 실패는 칸에 적고 계속한다
            staged.error = failure_reason(exc)
            logger.warning("폼 파일 내려받기 실패 | key=%s reason=%s err=%r", ref.key, staged.error, exc)
        done[(ref.bucket, ref.key)] = staged
        out.append(staged)
    return out


try:  # 저장소 클라이언트(httpx)의 시간 초과
    import httpx

    _TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (TimeoutError, httpx.TimeoutException)
except ImportError:  # pragma: no cover
    _TIMEOUT_ERRORS = (TimeoutError,)


class StageError(Exception):
    """이 모듈이 직접 정한 실패 까닭(입력에 그대로 적어도 되는 짧은 글)."""


def failure_reason(exc: BaseException) -> str:
    """입력에 적을 실패 까닭. 저장소 · 네트워크 예외의 원문(주소 · 내부 문구)은 입력에 넣지 않고 로그에만 남긴다.

    예외의 종류와 HTTP 상태 코드(구조)만 본다.
    """
    if isinstance(exc, StageError):
        return str(exc)
    if isinstance(exc, _TIMEOUT_ERRORS):
        return "시간 안에 받지 못함"
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    try:
        status = int(status) if status is not None else None
    except (TypeError, ValueError):
        status = None
    if status in (400, 404):
        return "저장소에 없음"
    if status in (401, 403):
        return "읽을 권한 없음"
    if isinstance(exc, OSError):
        return "작업 폴더에 쓰지 못함"
    return "저장소에서 받지 못함"


def _size_text(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(size, 1) / 1024:.1f} KB"


def staged_value_text(staged: StagedFile) -> str:
    """입력에서 파일 칸 자리에 대신 적을 글."""
    name = staged.ref.name
    if staged.ok:
        return f"{ATTACHED_PREFIX} {name} ({_size_text(staged.size)}) → {staged.container_path}"
    return (
        f"{ATTACHED_PREFIX} {name} — 작업 폴더로 내려받지 못했습니다({staged.error}). "
        "이 파일을 찾지 말고, 내용이 꼭 필요하면 담당자에게 다시 첨부해 달라고 요청하세요."
    )


def _set_at(data: Any, location: tuple, value: Any) -> None:
    node = data
    for step in location[:-1]:
        node = node[step]
    node[location[-1]] = value


def rewrite_input_data(text: str, staged: list[StagedFile]) -> str:
    """``[InputData]`` 블록에서 파일 칸 값을 작업 폴더 경로 글로 바꾼 본문을 돌려준다."""
    if not staged or not isinstance(text, str):
        return text
    m = _INPUT_DATA_RE.search(text)
    if not m:
        return text
    try:
        data = json.loads(m.group(1).strip())
    except (ValueError, TypeError):
        return text
    for s in staged:
        try:
            _set_at(data, s.ref.location, staged_value_text(s))
        except (KeyError, IndexError, TypeError):
            continue
    block = "[InputData]\n" + json.dumps(data, ensure_ascii=False)
    return text[: m.start()] + block + text[m.end():]


def stage_form_files(
    text: str,
    dest_dir: Path,
    container_base: str,
    download: Callable[[str, str], bytes],
) -> tuple[str, list[StagedFile]]:
    """본문의 ``[InputData]`` 에서 폼 파일을 찾아 내려받고, 바꿔 적은 본문과 결과 목록을 돌려준다.

    파일이 없거나 본문을 읽지 못하면 본문을 그대로 돌려준다.
    """
    if not isinstance(text, str) or "[InputData]" not in text:
        return text, []
    m = _INPUT_DATA_RE.search(text)
    if not m:
        return text, []
    try:
        data = json.loads(m.group(1).strip())
    except (ValueError, TypeError):
        return text, []
    refs = find_file_refs(data)
    if not refs:
        return text, []
    staged = stage_files(refs, dest_dir, container_base, download)
    return rewrite_input_data(text, staged), staged
