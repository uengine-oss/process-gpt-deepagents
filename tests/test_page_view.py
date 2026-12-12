"""PDF 쪽 · 그림 파일을 모델이 직접 보게 하는 길(core/chat/page_view.py).

2026-12-12 운영(Lite 「AI 광고 자판기」): 그림으로 된 슬라이드 PDF 13쪽을 read_file 로 열자 위생 미들웨어가
「텍스트로 읽을 수 없는 내용」 안내로 바꿨고, 모델은 샌드박스 OCR(한국어 데이터 없음)로 갔다가 멈췄다.
여기서는 쪽 그림이 도구 결과 바로 뒤의 사용자 메시지(image 블록)로 모델에 가는지를 가짜 모델로 확인한다.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pymupdf
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_openai.chat_models.base import _convert_message_to_dict
from langgraph.checkpoint.memory import InMemorySaver

from core.chat import page_view as pv
from core.llm.tool_content_sanitizer import ToolContentBlockSanitizerMiddleware, sanitize_tool_message

FONT = "/System/Library/Fonts/Supplemental/AppleGothic.ttf"


def _image_only_pdf(pages: int, size=(1280, 720)) -> bytes:
    """쪽마다 글을 그림(JPEG)으로만 넣은 PDF — 글자 층이 없다(NotebookLM 슬라이드처럼)."""
    out = pymupdf.open()
    for n in range(1, pages + 1):
        src = pymupdf.open()
        page = src.new_page(width=size[0], height=size[1])
        page.draw_rect(page.rect, color=None, fill=(0.96, 0.95, 0.92))
        if Path(FONT).exists():
            page.insert_font(fontname="kr", fontfile=FONT)
            page.insert_text((60, 120), f"{n}쪽 · AI 광고 자판기", fontname="kr", fontsize=40)
        else:
            page.insert_text((60, 120), f"page {n}", fontsize=40)
        jpg = page.get_pixmap(dpi=72).tobytes("jpeg")
        dst = out.new_page(width=size[0], height=size[1])
        dst.insert_image(dst.rect, stream=jpg)
    return out.tobytes()


def _png(w: int, h: int) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    pix.clear_with(200)
    return pix.tobytes("png")


def _jpeg_size(data: bytes) -> tuple[int, int]:
    pix = pymupdf.Pixmap(data)
    return pix.width, pix.height


# ---------------------------------------------------------------------------
# 쪽 고르기 · 그리기
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("spec,total,want", [
    ("", 3, [1, 2, 3]),
    ("", 30, list(range(1, 21))),
    ("3", 13, [3]),
    ("1-5", 13, [1, 2, 3, 4, 5]),
    ("2,4,7-9", 13, [2, 4, 7, 8, 9]),
    ("11-", 13, [11, 12, 13]),
    ("5-3", 13, [3, 4, 5]),
    ("12-40", 13, [12, 13]),
    ("1-100", 100, list(range(1, 21))),
])
def test_parse_pages(spec, total, want):
    assert pv.parse_pages(spec, total) == want


@pytest.mark.parametrize("spec", ["abc", "40", "20-30"])
def test_parse_pages_refuses_what_is_not_there(spec):
    with pytest.raises(pv.PageViewError):
        pv.parse_pages(spec, 13)


def test_render_image_only_pdf_pages_as_jpeg_long_side():
    data = _image_only_pdf(3)
    r = pv.render_pages(data, "/workspace/slides.pdf")
    assert (r.total, r.shown, r.kind) == (3, [1, 2, 3], "pdf")
    assert all(img[:3] == b"\xff\xd8\xff" for img in r.images)
    assert _jpeg_size(r.images[0]) == (pv.LONG_SIDE, 882)


def test_render_small_pdf_page_is_enlarged_but_capped():
    data = _image_only_pdf(1, size=(595, 842))  # A4 세로(72pt)
    w, h = _jpeg_size(pv.render_pages(data, "/w/a4.pdf").images[0])
    assert h == pv.LONG_SIDE and 1100 <= w <= 1110


def test_render_picture_is_not_enlarged_and_big_one_is_shrunk():
    small = pv.render_pages(_png(400, 300), "/w/s.png")
    assert (small.total, small.kind) == (1, "image")
    assert _jpeg_size(small.images[0]) == (400, 300)
    big = pv.render_pages(_png(4000, 3000), "/w/b.png")
    assert _jpeg_size(big.images[0]) == (pv.LONG_SIDE, 1176)


def test_render_refuses_locked_damaged_and_other_formats():
    doc = pymupdf.open()
    doc.new_page()
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    with pytest.raises(pv.PageViewError, match="암호"):
        pv.render_pages(locked, "/w/locked.pdf")
    with pytest.raises(pv.PageViewError, match="열지 못했어요"):
        pv.render_pages(b"not a pdf", "/w/broken.pdf")
    with pytest.raises(pv.PageViewError, match="형식"):
        pv.render_pages(b"x", "/w/memo.m4a")


# ---------------------------------------------------------------------------
# 모델에 가는 모양
# ---------------------------------------------------------------------------

def test_command_puts_pages_in_a_user_message_after_a_text_tool_result():
    r = pv.render_pages(_image_only_pdf(13), "/workspace/slides.pdf", "1-10")
    cmd = pv.page_command(r, tool_name="view_pages", tool_call_id="c1")
    tool_msg, media = cmd.update["messages"]
    assert isinstance(tool_msg, ToolMessage) and tool_msg.tool_call_id == "c1"
    assert isinstance(tool_msg.content, str)
    assert "전체 13쪽 중 1-10쪽" in tool_msg.content and "OCR" in tool_msg.content
    assert 'pages="11-13"' in tool_msg.content
    assert isinstance(media, HumanMessage)
    assert media.additional_kwargs[pv.MEDIA_KEY] and media.additional_kwargs["read_file_media_result"]
    images = [b for b in media.content if b["type"] == "image"]
    assert len(images) == 10 and images[0]["mime_type"] == "image/jpeg"
    assert base64.b64decode(images[0]["base64"])[:3] == b"\xff\xd8\xff"
    # OpenAI 호환(chat/completions — 운영 LiteLLM)으로 바뀐 모양: 도구 결과는 글, 그림은 user 메시지의 image_url
    assert _convert_message_to_dict(tool_msg)["role"] == "tool"
    sent = _convert_message_to_dict(media)
    assert sent["role"] == "user"
    assert [b["type"] for b in sent["content"]].count("image_url") == 10
    assert sent["content"][2]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_keep_recent_pages_turns_older_pictures_into_a_note():
    first = pv.page_command(pv.render_pages(_image_only_pdf(13), "/workspace/a.pdf"), tool_name="view_pages", tool_call_id="c1").update["messages"]
    second = pv.page_command(pv.render_pages(_image_only_pdf(13), "/workspace/b.pdf"), tool_name="view_pages", tool_call_id="c2").update["messages"]
    msgs = [AIMessage(content="", tool_calls=[{"name": "view_pages", "args": {}, "id": "c1"}]), *first,
            AIMessage(content="", tool_calls=[{"name": "view_pages", "args": {}, "id": "c2"}]), *second]
    kept = pv.keep_recent_pages(msgs)
    assert kept[5] is second[1]  # 최근 13쪽은 그대로
    note = kept[2]
    assert [b["type"] for b in note.content] == ["text"]
    assert "/workspace/a.pdf 의 1-13쪽 그림은 앞에서 보았습니다" in note.content[0]["text"]
    assert 'pages="1-13"' in note.content[0]["text"]
    assert msgs[2] is first[1]  # 원본(대화 상태)은 바꾸지 않는다


def test_pictures_move_after_every_tool_result_of_the_same_answer():
    cmd = pv.page_command(pv.render_pages(_png(100, 100), "/workspace/x.png"), tool_name="view_pages", tool_call_id="c1")
    tool_msg, media = cmd.update["messages"]
    other = ToolMessage(content="ok", tool_call_id="c2", name="ls")
    ai = AIMessage(content="", tool_calls=[{"name": "view_pages", "args": {}, "id": "c1"}, {"name": "ls", "args": {}, "id": "c2"}])
    assert pv.place_after_tool_results([ai, tool_msg, media, other]) == [ai, tool_msg, other, media]


def test_sanitizer_points_a_pdf_at_view_pages():
    msg = ToolMessage(content=[{"type": "file", "base64": "JVBERi0=", "mime_type": "application/pdf"}], tool_call_id="c",
                      name="read_file", additional_kwargs={"read_file_path": "/workspace/s.pdf"})
    text = sanitize_tool_message(msg).content[0]["text"]
    assert 'view_pages(file_path="/workspace/s.pdf")' in text
    assert "깨졌을" not in text


# ---------------------------------------------------------------------------
# 가짜 모델로 한 턴 — create_deep_agent + 운영과 같은 미들웨어
# ---------------------------------------------------------------------------

class _Model(BaseChatModel):
    """정해 둔 도구 호출을 차례로 내고, 받은 요청을 모두 기록한다."""

    calls: list = []
    requests: list = []

    @property
    def _llm_type(self) -> str:
        return "page-view-probe"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self.requests.append(list(messages))
        step = len(self.requests) - 1
        if step < len(self.calls):
            msg = AIMessage(content="", tool_calls=self.calls[step])
        else:
            msg = AIMessage(content="슬라이드를 읽었어요.")
        return ChatResult(generations=[ChatGeneration(message=msg)])


async def _run(tmp_path: Path, files: dict[str, bytes], calls: list) -> _Model:
    from deepagents import create_deep_agent
    from deepagents.backends.filesystem import FilesystemBackend

    (tmp_path / "workspace").mkdir()
    for name, data in files.items():
        (tmp_path / "workspace" / name).write_bytes(data)
    backend = FilesystemBackend(root_dir=tmp_path, virtual_mode=True)
    pv.use_backend(backend)
    try:
        model = _Model(calls=calls, requests=[])
        graph = create_deep_agent(model=model, tools=[pv.view_pages], backend=backend, checkpointer=InMemorySaver(), system_prompt="sys",
                                  middleware=[pv.PageViewMiddleware(), ToolContentBlockSanitizerMiddleware()])
        await graph.ainvoke({"messages": [{"role": "user", "content": "슬라이드 내용으로 설계해 줘"}]}, config={"configurable": {"thread_id": "t"}})
        return model
    finally:
        pv.use_backend(None)


def _sent(messages) -> list[dict]:
    return [_convert_message_to_dict(m) for m in messages if m.type in ("tool", "human")]


async def test_read_file_on_an_image_pdf_shows_the_pages(tmp_path: Path):
    """운영에서 모델이 한 그대로 read_file 로 PDF 를 연다 → 두 번째 요청에 쪽 그림이 user 메시지로."""
    model = await _run(tmp_path, {"slides.pdf": _image_only_pdf(13)},
                       [[{"name": "read_file", "args": {"file_path": "/workspace/slides.pdf"}, "id": "r1"}]])
    sent = _sent(model.requests[1])
    tool = next(d for d in sent if d["role"] == "tool")
    assert isinstance(tool["content"], str) and "전체 13쪽 중 1-13쪽" in tool["content"]
    assert "텍스트로 읽을 수 없는" not in tool["content"]
    user = sent[-1]
    assert user["role"] == "user"
    assert sum(1 for b in user["content"] if b.get("type") == "image_url") == 13


async def test_view_pages_with_a_parallel_call_and_a_second_look(tmp_path: Path):
    """한 응답에 view_pages 와 ls 를 함께 → 그림은 두 도구 결과 뒤. 다음에 다른 13쪽을 보면 앞의 13쪽은 글 안내로."""
    model = await _run(tmp_path, {"a.pdf": _image_only_pdf(13), "b.pdf": _image_only_pdf(13)}, [
        [{"name": "view_pages", "args": {"file_path": "/workspace/a.pdf"}, "id": "v1"},
         {"name": "ls", "args": {"path": "/workspace"}, "id": "l1"}],
        [{"name": "view_pages", "args": {"file_path": "/workspace/b.pdf", "pages": "1-13"}, "id": "v2"}],
    ])
    second = _sent(model.requests[1])
    assert [d["role"] for d in second[-3:]] == ["tool", "tool", "user"]
    third = _sent(model.requests[2])
    images = [sum(1 for b in d["content"] if isinstance(b, dict) and b.get("type") == "image_url") for d in third if d["role"] == "user" and isinstance(d["content"], list)]
    assert sum(images) == 13
    assert any("a.pdf 의 1-13쪽 그림은 앞에서 보았습니다" in str(d["content"]) for d in third if d["role"] == "user")


async def test_view_pages_missing_file_is_a_tool_error(tmp_path: Path):
    model = await _run(tmp_path, {}, [[{"name": "view_pages", "args": {"file_path": "/workspace/none.pdf"}, "id": "v1"}]])
    tool = [m for m in model.requests[1] if isinstance(m, ToolMessage)][-1]
    assert tool.status == "error" and "찾지 못했어요" in tool.content


def test_root_agent_gets_view_pages_and_the_skill_is_bundled():
    from core.agents.agent import root_service_tools

    assert "view_pages" in [getattr(t, "name", "") for t in root_service_tools(is_chat=True)]
    skill = Path(__file__).parent.parent / "system-skills/process-gpt-system/media-reading/SKILL.md"
    head = skill.read_text(encoding="utf-8").split("---")[1]
    assert "name: media-reading" in head and "view_pages" in skill.read_text(encoding="utf-8")
