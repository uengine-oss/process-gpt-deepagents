"""폼 파일 칸에 올린 파일이 실제로 에이전트 작업 폴더에 놓이는지 — 손으로 돌리는 실제 환경 확인(pytest 가 모으지 않음).

실제 Supabase(로컬) · 실제 Storage · 실제 샌드박스 컨테이너로 다음을 차례로 본다.

  1. 시험 테넌트 사용자로 로그인해, 프론트 파일 칸과 같은 방식으로 `files` 버킷 `uploads/…` 에 파일을 올린다.
  2. 엔진이 다음 에이전트 단계에 넘기는 모양 그대로 본문(``[InputData]`` 에 파일 칸 값)을 만든다.
  3. executor 의 실제 경로(`_stage_input_files` → `_offload_input_data`)로 내려받기 · 바꿔 적기를 한다.
  4. 그 테넌트의 샌드박스 컨테이너 안에서 작업 폴더 경로로 파일이 보이고 열리는지 본다.
  5. (`--agent`) 실제 모델이 바뀐 본문만 받고 그 파일을 열어 내용을 답하는지 본다.

todolist 할 일은 만들지 않는다(폴링하는 다른 deepagents 가 집어 가지 않게). 비밀번호 · 키는 출력하지 않는다.

    cd <process-gpt-deepagents> && .venv/bin/python tests/live/stage_form_file_live.py \\
        --accounts <계정 json(password · users[].email)> --email <시험 사용자> --tenant <시험 테넌트> \\
        --file <올릴 파일> --out <결과 폴더> [--agent] [--keep]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import os
import secrets
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _env():
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    url = os.environ["SUPABASE_URL"].rstrip("/")
    anon = os.environ["SUPABASE_ANON_KEY"]
    return url, anon


def _login(url: str, anon: str, email: str, password: str) -> str:
    import httpx

    r = httpx.post(f"{url}/auth/v1/token?grant_type=password", headers={"apikey": anon},
                   json={"email": email, "password": password}, timeout=20)
    r.raise_for_status()
    return r.json()["access_token"]


def _upload(url: str, anon: str, token: str, path: Path) -> str:
    """프론트 StorageBaseSupabase.uploadFile 과 같은 키 모양(uploads/<시각>_<8자>.<확장자>)으로 올린다."""
    import httpx

    key = f"uploads/{int(time.time() * 1000)}_{secrets.token_hex(4)}{path.suffix}"
    r = httpx.post(f"{url}/storage/v1/object/files/{key}",
                   headers={"apikey": anon, "Authorization": f"Bearer {token}", "x-upsert": "false",
                            "content-type": "application/octet-stream"},
                   content=path.read_bytes(), timeout=60)
    r.raise_for_status()
    return key


def _remove(url: str, anon: str, token: str, key: str) -> str:
    import httpx

    r = httpx.request("DELETE", f"{url}/storage/v1/object/files", headers={"apikey": anon, "Authorization": f"Bearer {token}"},
                      json={"prefixes": [key]}, timeout=20)
    return f"{r.status_code}"


READ_XLSX = r'''python3 - "$F" <<'PY'
import re, sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
shared = re.findall(r"<t[^>]*>([^<]*)</t>", z.read("xl/sharedStrings.xml").decode()) if "xl/sharedStrings.xml" in z.namelist() else []
sheet = z.read("xl/worksheets/sheet1.xml").decode()
for row in re.findall(r"<row[^>]*>(.*?)</row>", sheet)[:6]:
    cells = []
    for attrs, body in re.findall(r"<c([^>]*)>(.*?)</c>", row):
        v = re.search(r"<v>([^<]*)</v>", body)
        t = re.search(r"<t[^>]*>([^<]*)</t>", body)
        val = v.group(1) if v else (t.group(1) if t else "")
        if 't="s"' in attrs and val.isdigit():
            val = shared[int(val)]
        cells.append(val)
    print(" | ".join(cells))
PY'''


async def _agent_check(tenant: str, message: str, inst_ws: str) -> dict:
    """실제 모델이 바뀐 본문만 받고 작업 폴더의 파일을 여는지(운영과 같은 샌드박스 백엔드)."""
    from deepagents import create_deep_agent
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from core.agents.agent import _BASE_DIR, _SKILLS_DIR
    from core.llm.model import _build_model
    from core.sandbox.docker_sandbox import get_or_create_sandbox, set_workspace_scope

    backend = get_or_create_sandbox(tenant, workspace_host=_BASE_DIR / "workspace", skills_host=_SKILLS_DIR)
    set_workspace_scope(inst_ws)
    ask = (
        f"{message}\n\n"
        "[요청] 첨부된 작업지의 데이터 줄마다 직위코드 · 계급 · 현 정원 · 요청 정원을 표로 적어 주세요. "
        "작업지에 없는 값은 지어내지 마세요."
    )
    graph = create_deep_agent(model=_build_model(), tools=[], backend=backend, checkpointer=InMemorySaver(),
                              system_prompt="You are a helpful assistant. Reply in Korean.")
    t0 = time.time()
    state = await graph.ainvoke({"messages": [{"role": "user", "content": ask}]},
                                config={"configurable": {"thread_id": f"stage-live-{uuid.uuid4().hex[:6]}"}, "recursion_limit": 60})
    calls = [{"name": c["name"], "args": json.dumps(c.get("args") or {}, ensure_ascii=False)[:200]}
             for m in state["messages"] if isinstance(m, AIMessage) for c in (m.tool_calls or [])]
    return {"seconds": round(time.time() - t0, 1), "calls": calls, "answer": str(state["messages"][-1].content)[:2000]}


def _html(report: dict) -> str:
    esc = lambda s: html.escape(str(s))  # noqa: E731
    rows = "".join(f"<tr><th>{esc(k)}</th><td><pre>{esc(v)}</pre></td></tr>" for k, v in report["table"])
    return f"""<!doctype html><meta charset="utf-8"><title>{esc(report['title'])}</title>
<style>body{{font-family:-apple-system,'Apple SD Gothic Neo',sans-serif;margin:24px;background:#f7f8fa;color:#222}}
h1{{font-size:20px}} table{{border-collapse:collapse;width:100%;background:#fff}} th{{width:220px;text-align:left;vertical-align:top;
background:#eef2f7;padding:8px;border:1px solid #d7dde5;font-size:13px}} td{{padding:8px;border:1px solid #d7dde5}}
pre{{margin:0;white-space:pre-wrap;word-break:break-all;font-size:12.5px;line-height:1.45}} .ok{{color:#0a7a35;font-weight:600}}
.bad{{color:#b3261e;font-weight:600}}</style>
<h1>{esc(report['title'])}</h1><p class="{'ok' if report['ok'] else 'bad'}">{esc(report['verdict'])}</p><table>{rows}</table>"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--accounts", required=True)
    ap.add_argument("--email", required=True)
    ap.add_argument("--tenant", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--agent", action="store_true")
    ap.add_argument("--keep", action="store_true", help="올린 시험 파일을 Storage 에 남김")
    a = ap.parse_args()

    url, anon = _env()
    password = json.loads(Path(a.accounts).read_text(encoding="utf-8"))["password"]
    src = Path(a.file)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    token = _login(url, anon, a.email, password)
    key = _upload(url, anon, token, src)
    value = {"name": src.name, "path": key, "fullPath": key}
    inst = f"00000000-0000-4000-8000-{uuid.uuid4().hex[:12]}.stage-live"
    original = (
        "[Description]\n정원 검증 에이전트가 첨부된 작업지를 읽고 줄마다 검증한다.\n\n"
        "[Instruction]\n첨부된 소요 작업지(엑셀)를 읽고 줄마다 검증합니다.\n\n"
        "[InputData]\n" + json.dumps({"receive_worksheet_form": {"work_sheet_file": value, "receive_date": "2026-12-13",
                                                                 "receive_remarks": "시험 작업지 접수"}}, ensure_ascii=False)
    )

    import executor
    from core.skills import tools
    from core.sandbox.docker_sandbox import get_or_create_sandbox, set_workspace_scope
    from core.agents.agent import _BASE_DIR, _SKILLS_DIR

    tools._current_tenant_id.set(a.tenant)
    staged_text, count = executor._stage_input_files(original, inst)
    final = executor._offload_input_data(staged_text, inst, attachments=count)
    ws_name = executor._sanitize_ws_name(inst, 64)
    host_dir = tools.tenant_workspace_root() / ws_name / "inputs" / "files"
    files = sorted(host_dir.glob("*")) if host_dir.exists() else []
    host_file = files[0] if files else None
    digest_src = hashlib.sha256(src.read_bytes()).hexdigest()[:16]
    digest_ws = hashlib.sha256(host_file.read_bytes()).hexdigest()[:16] if host_file else "-"

    container_dir = f"/workspace/{ws_name}/inputs/files"
    backend = get_or_create_sandbox(a.tenant, workspace_host=_BASE_DIR / "workspace", skills_host=_SKILLS_DIR)
    set_workspace_scope(f"/workspace/{ws_name}")
    cmd = f'cd {container_dir} && ls -la && F="$(ls | head -1)" && echo "--- $F" && ' + READ_XLSX
    sandbox = backend.execute(cmd)

    agent = asyncio.run(_agent_check(a.tenant, final, f"/workspace/{ws_name}")) if a.agent else None

    removed = "남김(--keep)" if a.keep else _remove(url, anon, token, key)
    ok = bool(count == 1 and host_file and digest_src == digest_ws and sandbox.exit_code == 0 and key not in final)
    report = {
        "title": "폼 파일 칸 → 에이전트 작업 폴더 (실제 Storage · 실제 샌드박스)",
        "ok": ok,
        "verdict": ("통과 — 파일이 작업 폴더에 놓이고 입력은 그 경로를 가리킨다" if ok else "실패"),
        "table": [
            ("시험 테넌트 · 인스턴스", f"{a.tenant} · {inst}"),
            ("1. 올린 파일(프론트 파일 칸과 같은 키)", f"files/{key}  ({src.name}, {src.stat().st_size} bytes, sha256 {digest_src}…)"),
            ("2. 엔진이 넘기는 본문(바꾸기 전)", original),
            ("3. 에이전트가 받는 본문(바꾼 뒤)", final),
            ("호스트 작업 폴더", f"{host_file}  (sha256 {digest_ws}…)" if host_file else "(없음)"),
            ("4. 샌드박스 안에서 연 결과", f"exit={sandbox.exit_code}\n{sandbox.output}"),
            ("5. 실제 모델 확인", json.dumps(agent, ensure_ascii=False, indent=1) if agent else "(건너뜀 — --agent 없이 돌림)"),
            ("시험 파일 정리(Storage)", removed),
        ],
    }
    (out / "stage-form-file-live.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "stage-form-file-live.html").write_text(_html(report), encoding="utf-8")
    print(f"{'ok' if ok else 'FAIL'} staged={count} sandbox_exit={sandbox.exit_code} → {out / 'stage-form-file-live.html'}")
    if agent:
        print(f"agent {agent['seconds']}s calls={[c['name'] for c in agent['calls']]}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
