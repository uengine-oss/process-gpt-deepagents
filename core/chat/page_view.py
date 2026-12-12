"""PDF 쪽 · 그림 파일을 모델이 직접 보게 한다 — Claude Code 의 Read 가 PDF · 그림을 그대로 보여 주는 것과 같은 길.

배경(2026-12-12 운영, Lite 「AI 광고 자판기」 대화): 슬라이드 PDF 13쪽이 모두 그림이라 꺼낼 글이 없었다.
`read_file` 은 PDF 를 `file` 블록으로 돌려주는데, OpenAI 호환 채팅 API 는 도구 결과의 `file` 블록을 받지 않아
`ToolContentBlockSanitizerMiddleware` 가 「텍스트로 읽을 수 없는 내용」 안내로 바꾼다(그러지 않으면 방이 400 으로 멈춘다).
모델은 쪽을 볼 길이 없어 샌드박스 OCR(tesseract — 한국어 데이터 없음)을 돌렸고, 결과가 깨져 계획 1단계에서 멈췄다
(「그림을 직접 보는 것도 이 환경에서는 안 돼요」). 같은 PDF 를 Claude Code 에서 Read 하면 쪽이 그대로 보여 바로 읽는다.

그래서 쪽을 그림(JPEG, 긴 변 1568px)으로 그려 **도구 결과 바로 뒤의 사용자 메시지**에 싣는다.
- 그림은 사용자 메시지에만 싣는다: OpenAI 호환 API 는 도구 결과(role tool)의 그림을 받지 않고(Claude 는 받지만 운영은
  모델을 바꿔 가며 쓴다), deepagents 도 동영상 프레임을 같은 방식(`read_file_media_result`)으로 싣는다.
- `view_pages(file_path, pages)` 도구와, PDF · 그림 파일을 연 `read_file` 을 같은 길로 보낸다(PageViewMiddleware).
  모델이 늘 하던 대로 read_file 로 PDF 를 열어도 쪽이 보인다.
- 한 번에 20쪽까지(Claude Code 의 Read 와 같다). 나머지는 pages 로 이어 본다.
- 모델 요청에는 최근 KEEP_PAGES 쪽의 그림만 남긴다(대화 상태는 그대로) — 쪽 그림이 매 요청마다 다시 실려 비용이
  끝없이 늘지 않게. 오래된 쪽은 「앞에서 봤다 — 다시 보려면 view_pages」 글로 바뀐다.
- 파일은 샌드박스(백엔드)에서 읽는다: 에이전트가 받아 둔 경로(/workspace/…)만. 주소를 받아 서버가 대신 내려받지 않는다.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import logging
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Annotated, Any, Callable

from langchain.agents.middleware.types import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import InjectedToolCallId, tool
from langgraph.types import Command

logger = logging.getLogger(__name__)

# 한 번에 보여 주는 쪽 수의 상한(Claude Code 의 Read 와 같은 20쪽)
MAX_PAGES = 20
# 모델 요청에 그림으로 남기는 최근 쪽 수(그 앞의 쪽 그림은 글 안내로 바뀐다)
KEEP_PAGES = 20
# 쪽 그림의 긴 변(px) — Claude 가 줄이지 않고 받는 크기, 슬라이드 · A4 의 한글이 읽힌다
LONG_SIDE = 1568
# 작은 PDF 쪽을 키우는 상한(A4 72pt → 약 1.9배). 그림 파일은 키우지 않는다.
MAX_ZOOM = 2.0
JPEG_QUALITY = 80
MAX_FILE_BYTES = 50 * 1024 * 1024

PDF_SUFFIXES = frozenset({".pdf"})
IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"})
SUFFIXES = PDF_SUFFIXES | IMAGE_SUFFIXES

# deepagents 가 read_file 의 그림 메시지에 다는 표지 — 같은 표지를 달면 deepagents 도 도구 결과 묶음 뒤로 옮기고,
# 모델 API 가 그림을 거절하면(ModelInvalidRequestError) 글 안내로 바꿔 다시 보낸다(filesystem.py _replace_rejected_file_content).
_DEEPAGENTS_MEDIA_KEY = "read_file_media_result"
# 이 모듈이 만든 쪽 그림 메시지의 표지(쪽 수 예산 · 위치를 이 모듈이 직접 챙긴다)
MEDIA_KEY = "page_view_media"


class PageViewError(ValueError):
    """사람이 읽을 까닭이 담긴 실패(도구 결과 글로 그대로 돌려준다)."""


@dataclass
class Rendered:
    path: str
    total: int
    shown: list[int]
    images: list[bytes] = field(default_factory=list)
    kind: str = "pdf"


def is_page_file(path: str) -> bool:
    return PurePosixPath(str(path or "")).suffix.lower() in SUFFIXES


def parse_pages(spec: str, total: int) -> list[int]:
    """「3」 · 「1-5」 · 「2,4,7-9」 · 「11-」 → 1부터 센 쪽 번호(있는 쪽만, 순서대로, 겹치지 않게).

    비었으면 첫 쪽부터 MAX_PAGES 쪽. 범위를 벗어난 쪽은 빼고, 남는 것이 없으면 PageViewError.
    """
    text = str(spec or "").strip()
    if not text:
        return list(range(1, min(total, MAX_PAGES) + 1))
    wanted: list[int] = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        lo, sep, hi = part.partition("-")
        try:
            start = int(lo) if lo else 1
            end = (int(hi) if hi else total) if sep else start
        except ValueError:
            raise PageViewError(f"pages 를 읽지 못했어요: {spec!r} — 「3」, 「1-5」, 「2,4,7-9」처럼 주세요.") from None
        if start > end:
            start, end = end, start
        for n in range(max(1, start), min(total, end) + 1):
            if n not in wanted:
                wanted.append(n)
    if not wanted:
        raise PageViewError(f"그런 쪽이 없어요: {spec!r} (전체 {total}쪽)")
    return wanted[:MAX_PAGES]


def render_pages(data: bytes, path: str, pages: str = "") -> Rendered:
    """PDF 의 쪽 · 그림 파일을 JPEG(긴 변 LONG_SIDE)로 그린다. 여러 쪽 TIFF(팩스)는 쪽마다 한 장."""
    import pymupdf

    suffix = PurePosixPath(path).suffix.lower()
    if suffix not in SUFFIXES:
        raise PageViewError(f"쪽을 그림으로 볼 수 있는 형식이 아니에요: {path} (PDF · png · jpg · gif · webp · bmp · tiff)")
    if len(data) > MAX_FILE_BYTES:
        raise PageViewError(f"파일이 너무 커요({len(data) // (1024 * 1024)}MB, 최대 {MAX_FILE_BYTES // (1024 * 1024)}MB): {path}")
    try:
        doc = pymupdf.open(stream=data, filetype=suffix.lstrip("."))
    except Exception as exc:  # 손상 · 형식 불일치
        raise PageViewError(f"파일을 열지 못했어요(손상됐거나 형식이 다를 수 있어요): {path} — {exc}") from None
    try:
        if doc.needs_pass:
            raise PageViewError(f"암호가 걸린 PDF 라 쪽을 볼 수 없어요: {path}. 암호를 푼 파일을 사람에게 부탁하세요.")
        total = doc.page_count
        if total < 1:
            raise PageViewError(f"쪽이 없는 파일이에요: {path}")
        shown = parse_pages(pages, total)
        is_pdf = suffix in PDF_SUFFIXES
        # 그림 파일의 쪽 크기는 해상도(dpi)로 줄여 잡힌다(96dpi 그림 400px → 300pt) — 원래 픽셀보다 키우지 않도록 그 배율까지만
        native = MAX_ZOOM
        if not is_pdf:
            try:
                native = pymupdf.Pixmap(data).width / (doc[0].rect.width or 1)
            except Exception:  # GIF · WebP 처럼 Pixmap 이 바로 못 여는 형식: 흔한 96dpi 로 본다
                native = 96 / 72
        images: list[bytes] = []
        for n in shown:
            page = doc[n - 1]
            longest = max(page.rect.width, page.rect.height) or 1
            zoom = min(LONG_SIDE / longest, native)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            images.append(pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY))
        return Rendered(path=path, total=total, shown=shown, images=images, kind="pdf" if is_pdf else "image")
    finally:
        doc.close()


def _ranges(nums: list[int]) -> str:
    """[1,2,3,5,7,8] → "1-3, 5, 7-8"."""
    out: list[str] = []
    start = prev = None
    for n in nums:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if start != prev else f"{start}")
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if start != prev else f"{start}")
    return ", ".join(out)


def _rest(r: Rendered) -> str:
    after = [n for n in range(1, r.total + 1) if n > max(r.shown)]
    return f"{after[0]}-{min(r.total, after[0] + MAX_PAGES - 1)}" if after else ""


def page_command(r: Rendered, *, tool_name: str, tool_call_id: str) -> Command:
    """도구 결과(글) + 바로 뒤 사용자 메시지(쪽 그림)."""
    unit = "쪽" if r.kind == "pdf" or r.total > 1 else "장"
    head = (
        f"{r.path}: 전체 {r.total}{unit} 중 {_ranges(r.shown)}{unit}을 그림으로 바로 다음 메시지에 실었습니다. "
        "그림을 직접 보고 읽으세요 — 글자 인식(OCR)이나 다른 도구가 필요 없습니다. "
        "읽은 내용은 쪽 번호와 함께 메모해 두세요(오래된 쪽 그림은 뒤의 요청에서 빠집니다)."
    )
    rest = _rest(r)
    if rest:
        head += f" 나머지 쪽은 view_pages(file_path=\"{r.path}\", pages=\"{rest}\") 처럼 이어 보세요(한 번에 {MAX_PAGES}쪽까지)."
    tool_message = ToolMessage(
        content=head,
        name=tool_name,
        tool_call_id=tool_call_id,
        additional_kwargs={"read_file_path": r.path, "pages_shown": r.shown, "pages_total": r.total},
        status="success",
    )
    blocks: list[dict[str, Any]] = [{"type": "text", "text": f"[{tool_name}] {r.path} — {_ranges(r.shown)}{unit} (전체 {r.total}{unit})"}]
    for n, jpg in zip(r.shown, r.images):
        if len(r.shown) > 1:
            blocks.append({"type": "text", "text": f"{n}{unit}"})
        blocks.append({"type": "image", "base64": base64.b64encode(jpg).decode("ascii"), "mime_type": "image/jpeg"})
    media = HumanMessage(
        content=blocks,
        additional_kwargs={
            MEDIA_KEY: True,
            _DEEPAGENTS_MEDIA_KEY: True,
            "read_file_path": r.path,
            "read_file_tool_call_id": tool_call_id,
            "pages_shown": r.shown,
        },
    )
    logger.info("[page-view] %s %s pages=%s/%s bytes=%s", tool_name, r.path, _ranges(r.shown), r.total, sum(len(i) for i in r.images))
    return Command(update={"messages": [tool_message, media]})


# ---------------------------------------------------------------------------
# 파일 읽기 — 이 실행의 백엔드(샌드박스)에서
# ---------------------------------------------------------------------------

_backend_override: list[Any] = []


def use_backend(backend: Any) -> None:
    """시험 · 도구 단독 실행용: 샌드박스 대신 쓸 백엔드(없으면 core/skills/tools.py 의 이 실행 샌드박스)."""
    _backend_override[:] = [backend] if backend is not None else []


def _backend() -> Any:
    if _backend_override:
        return _backend_override[0]
    from core.skills.tools import _current_sandbox

    return _current_sandbox.get()


def _read_bytes(path: str) -> tuple[str, bytes]:
    from deepagents.backends.utils import validate_path

    try:
        norm = validate_path(path)
    except ValueError as exc:
        raise PageViewError(f"경로를 쓸 수 없어요: {path} — {exc}") from None
    backend = _backend()
    if backend is None:
        raise PageViewError("작업 공간(샌드박스)이 없어 파일을 읽을 수 없어요.")
    in_scope = getattr(backend, "_in_workspace_scope", None)
    if callable(in_scope) and not in_scope(norm):
        raise PageViewError(f"이번 실행에서 열 수 없는 경로예요: {norm} — 다른 실행의 산출물입니다.")
    got = backend.download_files([norm])[0]
    if got.error or got.content is None:
        raise PageViewError(f"파일을 찾지 못했어요: {norm} ({got.error or 'empty'}). 주소로 받은 파일이면 먼저 작업 공간에 내려받으세요.")
    return norm, got.content


def view(path: str, pages: str, *, tool_name: str, tool_call_id: str) -> Command | ToolMessage:
    try:
        norm, data = _read_bytes(path)
        return page_command(render_pages(data, norm, pages), tool_name=tool_name, tool_call_id=tool_call_id)
    except PageViewError as exc:
        return ToolMessage(content=f"Error: {exc}", name=tool_name, tool_call_id=tool_call_id, status="error")


@tool
async def view_pages(
    file_path: str,
    pages: str = "",
    tool_call_id: Annotated[str, InjectedToolCallId] = "",
) -> Command | ToolMessage:
    """[쪽 보기] PDF 의 쪽이나 그림 파일(png · jpg · gif · webp · bmp · tiff)을 그림으로 직접 봅니다 — Claude Code 의 Read 처럼.

    글이 그림으로 들어 있는 PDF(스캔 · 슬라이드 · NotebookLM 슬라이드), 사진 속 글 · 표 · 도면을 읽을 때 쓰세요.
    pdftotext 같은 글 꺼내기가 빈 결과를 내면 OCR(tesseract) 대신 늘 이 도구를 먼저 씁니다 — 모델이 한국어를 그대로 읽습니다.
    쪽 그림은 이 도구의 결과 바로 다음 메시지로 옵니다.

    Args:
        file_path: 작업 공간의 파일 경로(예: /workspace/uploads/…/slides.pdf). 주소로 받은 파일은 먼저 작업 공간에 내려받으세요.
        pages: 볼 쪽 — "3", "1-5", "2,4,7-9", "11-". 비우면 첫 쪽부터 20쪽. 한 번에 20쪽까지.
    """
    return await asyncio.to_thread(view, file_path, pages, tool_name="view_pages", tool_call_id=tool_call_id)


# ---------------------------------------------------------------------------
# 미들웨어 — read_file 로 연 PDF · 그림도 같은 길로, 쪽 그림의 위치와 예산
# ---------------------------------------------------------------------------


def _is_media(message: Any) -> bool:
    return isinstance(message, HumanMessage) and bool((message.additional_kwargs or {}).get(MEDIA_KEY))


def place_after_tool_results(messages: list) -> list:
    """쪽 그림 메시지를 그것이 속한 도구 결과 묶음 뒤로 — 한 응답에서 도구를 여럿 부르면 그 결과가 모두 먼저 와야 한다."""
    out: list = []
    i = 0
    while i < len(messages):
        message = messages[i]
        out.append(message)
        i += 1
        if not isinstance(message, AIMessage) or not message.tool_calls:
            continue
        batch: list = []
        while i < len(messages) and (isinstance(messages[i], ToolMessage) or _is_media(messages[i])):
            batch.append(messages[i])
            i += 1
        out.extend(m for m in batch if isinstance(m, ToolMessage))
        out.extend(m for m in batch if _is_media(m))
    return out


def keep_recent_pages(messages: list, keep: int = KEEP_PAGES) -> list:
    """최근 keep 쪽의 그림만 남기고, 그 앞의 쪽 그림 메시지는 글 안내로 바꾼 사본(대화 상태는 그대로)."""
    budget = keep
    out = list(messages)
    for idx in range(len(out) - 1, -1, -1):
        m = out[idx]
        if not _is_media(m):
            continue
        count = sum(1 for b in m.content if isinstance(b, dict) and b.get("type") == "image")
        if count <= budget:
            budget -= count
            continue
        extra = m.additional_kwargs or {}
        shown = extra.get("pages_shown") or []
        path = extra.get("read_file_path") or "(파일)"
        note = (
            f"[{path} 의 {_ranges(list(shown))}쪽 그림은 앞에서 보았습니다. 다시 봐야 하면 "
            f"view_pages(file_path=\"{path}\", pages=\"{_ranges(list(shown)).replace(' ', '')}\") 를 부르세요.]"
        )
        out[idx] = m.model_copy(update={"content": [{"type": "text", "text": note}]})
        budget = 0
    return out


class PageViewMiddleware(AgentMiddleware):
    """read_file 로 연 PDF · 그림을 view_pages 와 같은 길(쪽 그림 → 사용자 메시지)로 보내고, 모델 요청의 쪽 그림을 정리한다."""

    @staticmethod
    def _intercept(request: Any) -> tuple[str, str] | None:
        call = request.tool_call
        if call.get("name") != "read_file":
            return None
        path = str((call.get("args") or {}).get("file_path") or "")
        return (path, call.get("id") or "") if is_page_file(path) else None

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        hit = self._intercept(request)
        if hit is None:
            return handler(request)
        return view(hit[0], "", tool_name="read_file", tool_call_id=hit[1])

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        hit = self._intercept(request)
        if hit is None:
            return await handler(request)
        return await asyncio.to_thread(view, hit[0], "", tool_name="read_file", tool_call_id=hit[1])

    @staticmethod
    def _prepare(request: Any) -> Any:
        messages = keep_recent_pages(place_after_tool_results(list(request.messages)))
        return dataclasses.replace(request, messages=messages) if messages != list(request.messages) else request

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return handler(self._prepare(request))

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return await handler(self._prepare(request))
