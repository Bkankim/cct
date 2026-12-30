'use strict';
// app.js 렌더 함수 테스트용 하네스 - 브라우저 없이 node vm 에서 app.js 를 불러온다.
// DOM·저장소·타이머는 무엇을 호출해도 조용히 받아 주는 스텁이다.
// 사용: node web_harness.js <app.js> <state.json>  ->  stdout 에 {label: 카드 HTML} JSON
const fs = require('fs');
const vm = require('vm');

function stub(){
  const fn = function(){ return p; };
  const p = new Proxy(fn, {
    get(_, k){
      if(k === Symbol.toPrimitive) return () => '';
      if(k === 'then') return undefined;   // Promise 로 오인되지 않게
      return p;
    },
    set(){ return true; },
    apply(){ return p; },
    construct(){ return p; },
  });
  return p;
}

const [appPath, statePath] = process.argv.slice(2);
const state = JSON.parse(fs.readFileSync(statePath, 'utf8'));
const s = stub();
const ctx = {
  document: s, location: {search: '', hash: ''}, sessionStorage: s, localStorage: s,
  navigator: s, matchMedia: s, requestAnimationFrame: s, getComputedStyle: s,
  fetch: () => new Promise(() => {}),
  setInterval: () => 0, setTimeout: () => 0, clearInterval: () => {}, clearTimeout: () => {},
  console, Math, Date, JSON, Promise, Intl,
};
ctx.window = ctx;
ctx.addEventListener = () => {};
ctx.__cctTest = {};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(appPath, 'utf8'), ctx, {filename: 'app.js'});

const T = ctx.__cctTest;
// 폴백 화면 모드: node web_harness.js <app.js> <fallback.json> fallback  ->  {list, listRead, sessions, canSave}
if(process.argv[4] === 'fallback'){
  process.stdout.write(JSON.stringify({
    list: T.fallbackList(state, true), listRead: T.fallbackList(state, false),
    sessions: T.switchList(state, true),
    canSave: [T.fbCanSave(0, true), T.fbCanSave(2, false), T.fbCanSave(2, true)],
    merged: T.fbMergeBlocked([{label: 'alt2', included: true}, {label: 'main', included: false}, {label: 'gone', included: true}], state),
  }));
  process.exit(0);
}
// 서비스 버튼 모드: state = {svc: [...], accs: [...]}  ->  {write, read} HTML
if(process.argv[4] === 'services'){
  process.stdout.write(JSON.stringify({ write: T.servicesHtml(state.svc, state.accs, true),
                                        read: T.servicesHtml(state.svc, state.accs, false) }));
  process.exit(0);
}
// 프록시 버튼 모드: state = {px, accs, now}  ->  {write, read} HTML
if(process.argv[4] === 'proxy'){
  process.stdout.write(JSON.stringify({ write: T.proxyHtml(state.px, state.accs, true, state.now),
                                        read: T.proxyHtml(state.px, state.accs, false, state.now) }));
  process.exit(0);
}
// 프로바이더 카드 모드: state = [provider view, ...]  ->  {id: 카드 HTML}
if(process.argv[4] === 'providers'){
  const out = {};
  state.forEach(p => { out[p.id] = T.provCard(p); });
  process.stdout.write(JSON.stringify(out));
  process.exit(0);
}
// GPT 상세와 카드의 한 줄: state = {pages: [{id, data, err, card, all}, ...], cards: [[합계 응답, 카드], ...]}
if(process.argv[4] === 'calls'){
  process.stdout.write(JSON.stringify({ pages: (state.pages || []).map(p => T.callsHtml(p)),
                                        cards: (state.cards || []).map(c => T.callsCard(c[0], c[1], c[2])) }));
  process.exit(0);
}
// 작업별 비용: state = {pages: [{data, err, all}, ...]}  ->  [HTML, ...]
if(process.argv[4] === 'work'){
  process.stdout.write(JSON.stringify((state.pages || []).map(p => T.workHtml(p))));
  process.exit(0);
}
// 쓰기 버튼 동기화 모드: 진행 중(aria-busy) 버튼은 다시 켜지 않아야 한다
if(process.argv[4] === 'syncwrite'){
  const mk = (busy) => ({ disabled: true, getAttribute: (k) => (k === 'aria-busy' && busy) ? 'true' : null,
                          hasAttribute: (k) => k === 'aria-busy' && busy });
  const idle = mk(false), inflight = mk(true);
  T.syncWrite({ querySelectorAll: () => [idle, inflight] });
  process.stdout.write(JSON.stringify({ idle: idle.disabled, inflight: inflight.disabled }));
  process.exit(0);
}
// 끌어 옮긴 뒤 전체 순서 계산: state 가 곧 [labels, hidden, label, ref] 사례 배열이다
if(process.argv[4] === 'ordermove'){
  process.stdout.write(JSON.stringify(state.map(c => T.cardOrderAfterMove(c[0], c[1], c[2], c[3]))));
  process.exit(0);
}
// 외부 추정 칸: state = {hist, buckets, bsec, perPct}
if(process.argv[4] === 'ext'){
  process.stdout.write(JSON.stringify(T.extBuckets(state.hist, state.buckets, state.bsec, state.perPct)));
  process.exit(0);
}
// 출처 막대: state = [[parts, other, peak], ...]
if(process.argv[4] === 'split'){
  process.stdout.write(JSON.stringify(state.map(c => T.splitBar(c[0], c[1], c[2], '', c[3]))));
  process.exit(0);
}
// 프로젝트별 표: state = {projects: [...]}  ->  {short, all}
if(process.argv[4] === 'projects'){
  process.stdout.write(JSON.stringify({ short: T.projectsHtml(state, false), all: T.projectsHtml(state, true) }));
  process.exit(0);
}
// 계정 상세 조각과 금액 표기: state = {dets: [상세 응답, ...], usd: [값, ...]}
if(process.argv[4] === 'detail'){
  process.stdout.write(JSON.stringify({ dets: state.dets.map(d => T.detailHtml(d)), usd: state.usd.map(v => T.usd(v)) }));
  process.exit(0);
}
// 비용 숫자: state = {cases: [[tok, tok30], ...], now}
if(process.argv[4] === 'cost'){
  process.stdout.write(JSON.stringify(state.cases.map(c => T.costNums(c[0], c[1], state.now))));
  process.exit(0);
}
// 놓을 자리: 카드 셋(활성, b, c)을 가로로 놓고 c 를 끌어 활성 카드 앞쪽(왼쪽 끝)에 둔다
if(process.argv[4] === 'drop'){
  const mk = (id, left, active) => ({ id, classList: { contains: k => active && k === 'is-active' },
    getBoundingClientRect: () => ({ left, right: left+100, top: left, bottom: left+100, width: 100, height: 100 }) });
  const items = [mk('a', 0, state.active), mk('b', 110, false), mk('c', 220, false)];
  const spot = T.cardDropSpot(items, items[2], 1, 1);
  process.stdout.write(JSON.stringify(spot.ref && spot.ref.id));
  process.exit(0);
}
// 진단 한 줄: state = [[{lv, msg}, ...], ...]
if(process.argv[4] === 'diag'){
  process.stdout.write(JSON.stringify(state.map(d => T.diagLine(d))));
  process.exit(0);
}
if(state.proxy) T.setProxy(state.proxy);
const v = T.toView(state);
// 화면에 놓이는 순서: 활성 먼저, 나머지는 저장한 카드 순서. saved 는 저장 순서 그대로여야 한다
if(process.argv[4] === 'order'){
  process.stdout.write(JSON.stringify({ shown: T.activeFirst(v.accounts).map(a => a.label), saved: v.accounts.map(a => a.label) }));
  process.exit(0);
}
// 상세 머리글: {라벨: HTML}
if(process.argv[4] === 'dethead'){
  process.stdout.write(JSON.stringify(Object.fromEntries(v.accounts.map(a => [a.label, T.detHead(a)]))));
  process.exit(0);
}
// 숨김 모드: {hidden: 숨김 라벨, strip: 접힌 줄 HTML, menus: {라벨: ⋯ 메뉴 HTML}}
if(process.argv[4] === 'hidden'){
  const hid = v.accounts.filter(a => a.hidden);
  const menus = {};
  v.accounts.forEach(a => { menus[a.label] = T.cardMenu(a); });
  process.stdout.write(JSON.stringify({ hidden: hid.map(a => a.label), strip: T.hiddenStrip(hid, false), menus }));
  process.exit(0);
}
// renderCards 의 dupMap 과 같은 규칙(org|7d_reset)으로 중복 맵을 만든다
const dups = {};
v.accounts.forEach(a => {
  const k = (a.org && a.w7 && a.w7.r) ? a.org + '|' + a.w7.r : null;
  if(k) (dups[k] = dups[k] || []).push(a.label);
});
const out = {};
v.accounts.forEach(a => { out[a.label] = T.accountCard(a, dups, !v.accounts.some(x => x.isActive)); });
process.stdout.write(JSON.stringify(out));
