// 실제 Process GPT 화면에서 처음~끝: 사람 단계 폼의 파일 칸에 엑셀을 올리고 제출 → 다음 에이전트 단계가 그 파일을 작업 폴더에서 바로 연다.
// 손으로 돌리는 실제 환경 시험(pytest 가 모으지 않음, 2026-12-18 — 영상 회차).
//
// 필요한 것(모두 로컬 · 시험 테넌트):
//   - Process GPT 화면(vue3)을 빌드해 띄운 주소 UX_BASE_URL · 로컬 Supabase · completion · 엔진(폴링).
//   - 이 가지의 deepagents 를 폴링 켜고 띄운 것. 공용 deepagents(옛 코드)가 집어 가지 않게 시험 정의의 에이전트 단계는
//     orchestration='deepagents-sff' 이고, 이 가지 인스턴스는 server.AGENT_TYPE 만 그 이름으로 바꿔 띄운다(코드 수정 없음).
//   - 시험 정의(지어낸 회사 가나정밀 「충원 요청 검토」 · 에이전트 프로필 · 폼 2): tests/live/stage_form_file_ui_fixture.py sql | psql
//   - 시험 엑셀: tests/live/stage_form_file_ui_fixture.py xlsx <경로>
//
//   UX_BASE_URL=http://127.0.0.1:5291 UX_ACCOUNTS=<{admin:{email,password}}> SFF_XLSX=<엑셀> SFF_SHOTS=<사진 폴더> \
//   SFF_WORKSPACE=<deepagents 작업 폴더 뿌리>/oqtfix PW_MODULE=<playwright/index.mjs> [REC_DIR=<녹화 폴더>] node tests/live/stage_form_file_ui.mjs
//
// 확인하는 것: ① 제출 뒤 다음 단계 할 일이 시험 실행기(deepagents-sff)에 집힘 ② 그 인스턴스 작업 폴더 inputs/files/ 에 올린 엑셀이
// 같은 해시로 놓임 ③ 에이전트의 도구 호출이 그 경로를 연다(다른 곳을 찾지 않음) ④ 에이전트가 폼을 채워 단계를 끝냄.
// 사진: PC 1280(s01~s06) · 좁은 창 1024 밤 테마(w1) · 휴대폰 390(p1). 비밀번호 · 키는 출력하지 않는다.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { execFileSync } from 'node:child_process';

const BASE = process.env.UX_BASE_URL || 'http://127.0.0.1:5291';
const acc = JSON.parse(fs.readFileSync(process.env.UX_ACCOUNTS, 'utf8')).admin;
const XLSX = process.env.SFF_XLSX;
const SHOTS = process.env.SFF_SHOTS;
const WS = process.env.SFF_WORKSPACE;
const REC = process.env.REC_DIR || '';
const DB = process.env.SFF_DB_CONTAINER || 'supabase-db';
const PID = 'sff-staffing-review';
const { chromium } = await import(process.env.PW_MODULE || 'playwright');
fs.mkdirSync(SHOTS, { recursive: true });

const sql = (q) => execFileSync('docker', ['exec', DB, 'psql', '-U', 'postgres', '-d', 'postgres', '-Atc', q]).toString().trim();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms, what) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const v = await Promise.resolve().then(fn).catch(() => null);
    if (v) return v;
    await sleep(1000);
  }
  throw new Error('시간 초과: ' + what);
}
const results = [];
const check = (name, ok, detail = '') => { results.push({ name, ok: !!ok, detail }); console.log(ok ? '✓' : '✗', name, detail); };

// 녹화 시계(편집기 lib/edit.py 의 marks.json 모양)
const t0 = Date.now();
const marks = [];
const mark = (n) => { marks.push([n, +((Date.now() - t0) / 1000).toFixed(2)]); console.log(marks.at(-1)); if (REC) fs.writeFileSync(path.join(REC, 'marks.json'), JSON.stringify(marks)); };
if (REC) { fs.rmSync(REC, { recursive: true, force: true }); fs.mkdirSync(REC, { recursive: true }); }
// 가만히 있는 화면도 녹화 프레임이 쌓이게 하는 2px 점
const KA = `(() => { const go = () => { if (document.getElementById('__ka')) return; const st = document.createElement('style');
  st.textContent = '@keyframes __ka { 50% { transform: translateX(-1px) } }'; document.head.appendChild(st);
  const ka = document.createElement('div'); ka.id = '__ka'; ka.style.cssText = 'position:fixed;right:0;bottom:0;width:2px;height:2px;opacity:.02;pointer-events:none;z-index:2147483647;animation:__ka .5s steps(2) infinite';
  document.body.appendChild(ka) }; if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', go); else go(); })()`;

const browser = await chromium.launch({ headless: true, args: ['--use-gl=angle', '--ignore-gpu-blocklist'] });
// 로그인은 녹화 밖 창에서
const lctx = await browser.newContext({ viewport: { width: 1280, height: 720 }, locale: 'ko-KR' });
const lp = await lctx.newPage();
await lp.goto(`${BASE}/auth/login`);
await lp.locator('input[type="password"]').waitFor({ timeout: 60000 });
await lp.locator('input[type="text"], input[type="email"]').first().fill(acc.email);
await lp.locator('input[type="password"]').first().fill(acc.password);
await lp.locator('button').filter({ hasText: /^\s*(로그인|Sign In|Log In|Login)\s*$/i }).first().click();
await lp.waitForURL((u) => !u.pathname.startsWith('/auth/'), { timeout: 60000 });
await lp.waitForTimeout(2000);
const state = await lctx.storageState();
await lctx.close();

const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 }, deviceScaleFactor: REC ? 1.5 : 1, locale: 'ko-KR', timezoneId: 'Asia/Seoul', storageState: state,
  ...(REC ? { recordVideo: { dir: path.join(REC, 'main'), size: { width: 1920, height: 1080 } } } : {}) });
await ctx.addInitScript(KA);
const page = await ctx.newPage();
mark('main:open');
const shot = async (name, p = page) => { await sleep(400); await p.screenshot({ path: path.join(SHOTS, `${name}.png`) }); };
let todoId = '';
const report = { when: new Date().toISOString() };
let inst = '';
try {
  // 1. 정의 체계도 → 「충원 요청 검토」
  await page.goto(`${BASE}/definition-map`);
  const card = page.locator('.v-main').getByText('충원 요청 검토', { exact: true }).first();
  await card.waitFor({ timeout: 60000 });
  await sleep(2500);
  mark('home');
  await card.hover(); await sleep(600);
  await card.click();
  const run = page.locator('.sub-process-start-btn .v-btn').filter({ hasText: /^\s*실행\s*$/ }).first();
  await run.waitFor({ timeout: 60000 });
  await sleep(3000);
  mark('def');
  await shot('s01-definition');
  // 2. 실행 → 첫 단계 폼(파일 칸)
  await run.click();
  const fileInput = page.locator('.form-file-field input[type=file]').first();
  await fileInput.waitFor({ state: 'attached', timeout: 60000 });
  await sleep(3000);
  mark('start');
  await fileInput.setInputFiles(XLSX);
  await page.getByText(path.basename(XLSX)).first().waitFor({ timeout: 20000 });
  await sleep(2500);
  mark('file');
  await page.locator('input[type=date]').first().fill('2027-01-05');
  await sleep(600);
  const ta = page.locator('textarea').first();
  await ta.click();
  await page.keyboard.type('2027년 상반기 부서별 충원 요청 접수', { delay: 60 });
  await sleep(800);
  await page.getByText('엑셀 파일이 첨부됐는가').first().click();
  await sleep(1500);
  mark('filled');
  await shot('s02-start-form-filled');
  // 3. 제출 → 인스턴스(칸반)
  await page.locator('.v-btn').filter({ hasText: /^\s*제출 완료\s*$/ }).first().click();
  await page.waitForURL(/\/instancelist\//, { timeout: 60000 });
  mark('submitted');
  inst = await until(() => sql(`select proc_inst_id from todolist where tenant_id='oqtfix' and proc_def_id='${PID}' and activity_id='receive_request' order by start_date desc limit 1`), 30000, '인스턴스');
  // 4. 엔진이 다음 단계 할 일을 만들고, 이 가지 deepagents 가 집는다
  const claimed = await until(() => {
    const r = sql(`select id||'|'||coalesce(agent_orch,'')||'|'||coalesce(consumer,'')||'|'||coalesce(draft_status::text,'') from todolist where proc_inst_id='${inst}' and activity_id='review_request' and draft_status is not null`);
    return r || null;
  }, 300000, '에이전트 단계가 집힘');
  const [tid, orch, consumer] = claimed.split('|');
  todoId = tid;
  mark('agent.claimed');
  check('다음 단계 할 일이 시험 실행기에 집힘', orch === 'deepagents-sff' && consumer, `agent_orch=${orch} consumer=${consumer}`);
  await sleep(2500);
  await shot('s03-kanban-agent-working');
  // 5. 진행 중 카드 → 에이전트 단계 화면 · 「에이전트에 맡기기」 탭(작업 기록)
  const working = page.locator('.v-main').getByText('충원 요청 검토', { exact: true }).first();
  await working.hover(); await sleep(500);
  await working.click();
  await page.waitForURL(/\/todolist\//, { timeout: 30000 });
  await sleep(2500);
  mark('agent.open');
  await page.locator('.v-tab').filter({ hasText: /에이전트에 맡기기/ }).first().click();
  await sleep(1500);
  mark('agent.tab');
  const firstTool = await until(() => sql(`select data->>'tool' || ' ' || coalesce(data->'args'->>'path', data->'args'->>'file_path', data->'args'->>'command', '') from events where todo_id='${todoId}' and event_type='tool_usage_started' order by timestamp limit 1`), 240000, '첫 도구 호출');
  mark('agent.tool1');
  const done = await until(() => /^(SUBMITTED|DONE|COMPLETED)$/.test(sql(`select status from todolist where id='${todoId}'`)) || null, 420000, '에이전트 단계 끝');
  mark('agent.done');
  // 6. 확인 — 작업 폴더의 파일 · 도구 호출 · 폼 결과
  const want = crypto.createHash('sha256').update(fs.readFileSync(XLSX)).digest('hex');
  const staged = path.join(WS, inst, 'inputs', 'files', path.basename(XLSX));
  const got = fs.existsSync(staged) ? crypto.createHash('sha256').update(fs.readFileSync(staged)).digest('hex') : '';
  check('올린 엑셀이 인스턴스 작업 폴더 inputs/files/ 에 같은 해시로 놓임', got === want, `${path.relative(WS, staged)} sha256 ${got.slice(0, 12)}…`);
  const paths = sql(`select coalesce(data->'args'->>'path', data->'args'->>'file_path', '') || ' ' || coalesce(data->'args'->>'command', '') from events where todo_id='${todoId}' and event_type='tool_usage_started' order by timestamp`);
  const tools = sql(`select count(*) from events where todo_id='${todoId}' and event_type='tool_usage_started'`);
  check('에이전트 도구 호출이 그 작업 폴더 경로를 연다', paths.includes(`/workspace/${inst}/inputs/files`) && !/uploads\//.test(paths), `도구 ${tools}번 · 첫 호출 ${firstTool.split('\n')[0].slice(0, 120)}`);
  const out = sql(`select output::text from todolist where id='${todoId}'`);
  check('에이전트가 폼을 채워 단계를 끝냄', /total_rows/.test(out) && /check_rows/.test(out), out.slice(0, 300));
  Object.assign(report, { inst, todo: todoId, staged: path.relative(WS, staged), sha256: got, tools: +tools, tool_args: paths.split('\n'), output: JSON.parse(out || '{}') });
  // 7. 끝난 화면 — 작업 기록의 도구 결과 · 채운 폼
  await page.reload();
  await page.locator('.v-tab').filter({ hasText: /에이전트에 맡기기/ }).first().waitFor({ timeout: 60000 });
  await sleep(2500);
  mark('result');
  await shot('s04-agent-result');
  await page.locator('.v-tab').filter({ hasText: /에이전트에 맡기기/ }).first().click();
  await sleep(1500);
  const lsRow = page.getByText('ls 도구 사용 완료').first();
  await lsRow.scrollIntoViewIfNeeded();
  await sleep(1200);
  mark('log');
  const view = lsRow.locator('xpath=following::*[normalize-space()="결과 보기"][1]');
  if (await view.count()) { await view.click().catch(() => {}); }
  await sleep(2500);
  mark('log.ls');
  await shot('s05-agent-log-ls');
  const exec = page.getByText('execute 도구 사용 완료').last().locator('xpath=following::*[normalize-space()="결과 보기"][1]');
  if (await exec.count()) { await exec.scrollIntoViewIfNeeded(); await exec.click().catch(() => {}); }
  await sleep(3000);
  mark('log.exec');
  await page.locator('.v-tab').filter({ hasText: /^\s*프로세스\s*$/ }).first().click().catch(() => {});
  const summary = page.getByText('부서별 검토 요약').first();
  await summary.scrollIntoViewIfNeeded();
  await sleep(2500);
  mark('form');
  await shot('s06-result-form');
  await sleep(4000);
  mark('end');
} finally {
  const v = page.video();
  await ctx.close();
  if (v && REC) { fs.renameSync(await v.path(), path.join(REC, 'main.webm')); fs.rmSync(path.join(REC, 'main'), { recursive: true, force: true }); }
  if (REC) mark('main:closed');
}
// 8. 좁은 창 밤 테마 · 휴대폰 폭 — 같은 에이전트 단계 화면
for (const [name, viewport, dark] of [['w1-result-narrow-dark', { width: 1024, height: 768 }, true], ['p1-result-phone', { width: 390, height: 844 }, false]]) {
  if (!todoId) break;
  const c = await browser.newContext({ viewport, locale: 'ko-KR', storageState: state });
  if (dark) await c.addInitScript(() => localStorage.setItem('pg-appearance', 'dark'));
  const q = await c.newPage();
  await q.goto(`${BASE}/todolist/${todoId}`);
  await q.getByText('에이전트 작업 요약').first().waitFor({ timeout: 60000 }).catch(() => {});
  await sleep(3000);
  await shot(name, q);
  check(`${name} 화면에 에이전트 작업 요약이 보임`, await q.getByText('에이전트 작업 요약').first().isVisible().catch(() => false));
  await c.close();
}
await browser.close();
fs.writeFileSync(path.join(SHOTS, 'stage-form-file-ui.json'), JSON.stringify({ ...report, results }, null, 1));
const bad = results.filter((r) => !r.ok);
console.log(`${results.length - bad.length}/${results.length} 통과`);
process.exit(bad.length ? 1 : 0);
