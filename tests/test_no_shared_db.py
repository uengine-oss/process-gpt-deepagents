"""시험은 공용 DB 에 닿지 않는다 — conftest 가 접속 정보를 닿지 않는 주소로 고정한다."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_loading_the_app_keeps_the_unreachable_address(tmp_path):
    """상위 폴더의 .env 와 셸에 다른 주소가 있어도, 앱과 SDK 를 불러온 뒤의 주소는 그대로다."""
    (tmp_path / ".env").write_text("SUPABASE_URL=http://elsewhere\nSUPABASE_KEY_URL=http://elsewhere\nDB_HOST=elsewhere\n")
    code = (
        "import sys, os; sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']; import conftest\n"
        "import processgpt_agent_sdk, core.storage.db\n"
        "import dotenv; dotenv.load_dotenv(os.path.join(os.getcwd(), '.env'), override=True)\n"
        "print(os.environ['SUPABASE_URL'], os.environ['SUPABASE_KEY_URL'], repr(os.environ['DB_HOST']))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(ROOT)], cwd=tmp_path, capture_output=True, text=True, timeout=120,
        env={**os.environ, "SUPABASE_URL": "http://elsewhere", "DB_HOST": "elsewhere"},
    )
    assert out.stdout.split() == ["http://127.0.0.1:9", "http://127.0.0.1:9", "''"], out.stderr[-500:]


def test_the_db_client_cannot_connect():
    import httpx

    from core.storage.db import get_supabase

    with pytest.raises(httpx.TransportError):
        get_supabase().table("users").select("id").limit(1).execute()
