#!/bin/bash
# 건 조회 시험(tests/test_case_lookup.py)을 실제 PostgREST 로 돌린다. 시험 전용 컨테이너 둘을 새로 띄우고 끝나면 지운다.
#   tests/live/case_lookup_db.sh [python]
set -euo pipefail
cd "$(dirname "$0")/../.."
N="case-lookup-$$"
cleanup() { docker rm -f "$N-rest" "$N-db" >/dev/null 2>&1 || true; }
trap cleanup EXIT
# PostgREST 는 DB 컨테이너의 네트워크를 함께 쓴다(도커 네트워크를 새로 만들지 않는다)
docker run -d --name "$N-db" -p 127.0.0.1::3000 -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine >/dev/null
until docker exec "$N-db" psql -h 127.0.0.1 -U postgres -c 'select 1' >/dev/null 2>&1; do sleep 0.5; done
# 열 형식은 Process GPT 의 테이블 정의와 같다(시험이 쓰는 열만)
docker exec -i "$N-db" psql -q -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 <<'SQL'
create type todo_status as enum ('TODO','IN_PROGRESS','SUBMITTED','PENDING','DONE','CANCELLED');
create table users (id uuid, tenant_id text, email text, is_admin boolean, primary key (id, tenant_id));
create table bpm_proc_inst (proc_inst_id text primary key, proc_def_id text, tenant_id text, participants text[],
  root_proc_inst_id text, is_deleted boolean, start_date timestamp);
create table todolist (id uuid primary key, proc_inst_id text, proc_def_id text, tenant_id text, root_proc_inst_id text,
  activity_id text, activity_name text, status todo_status, user_id text, output jsonb, start_date timestamp, end_date timestamp, updated_at timestamptz);
SQL
docker run -d --name "$N-rest" --network "container:$N-db" -e PGRST_DB_URI="postgres://postgres@127.0.0.1/postgres" \
  -e PGRST_DB_ANON_ROLE=postgres -e PGRST_DB_SCHEMAS=public postgrest/postgrest:v12.2.12 >/dev/null
PORT=$(docker inspect -f '{{(index (index .NetworkSettings.Ports "3000/tcp") 0).HostPort}}' "$N-db")
for _ in $(seq 60); do curl -fs "http://127.0.0.1:$PORT/users?limit=0" >/dev/null && break; sleep 0.5; done
CASE_LOOKUP_POSTGREST_URL="http://127.0.0.1:$PORT" "${1:-.venv/bin/python}" -m pytest tests/test_case_lookup.py -q
