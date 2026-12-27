'use strict';
// 갱신 버튼 흐름 시험용 하네스 - 가짜 서버·타이머·클릭으로 app.js 의 실제 클릭 처리를 돌린다.
// 사용: node web_refresh.js <app.js> <steps.json>  ->  stdout 에 {toasts, posts, disabled} JSON
// steps: [{state}|{reply}|{click}|{auto}|{tick}] 를 차례로 실행한다.
//   state: 이후 GET /api/state 가 돌려줄 값, reply: 다음 POST 의 응답(state 는 자동으로 붙는다),
//   click: {id} 또는 {act, l, p}, tick: 2초 타이머를 몇 번 돌릴지, auto: 10분 주기 자동 조회를 한 번,
//   tok: {기간: /api/tokens 응답}, open: 열려 있는 details('menu'|'strip'|'prov'|''), poll: 30초 자동 갱신을 한 번,
//   days: 비용 기간 선택, toggle: 프로바이더 메뉴 toggle 이벤트, snap: 이 이름으로 화면 조각의 HTML 을 out.snaps 에 남긴다,
//   row: 상세 화면에서 누를 세션 ID,
//   acct: /api/account 응답(첫 단계에 주면 계정 a 의 상세 화면으로 연다),
//   hold: true 면 이후 GET /api/state 응답을 붙잡고, false 면 붙잡은 응답을 보낸다
const fs = require('fs');
const vm = require('vm');

const stub = (() => {
  const p = new Proxy(function(){}, {
    get(_, k){ return k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : p; },
    set(){ return true; }, apply(){ return p; }, construct(){ return p; },
  });
  return p;
})();
const out = {toasts: [], posts: [], disabled: null, last: null, snaps: {}};
let open = null, tok = null, acct = null, provToggle = null, daysChange = null;   // open 이 null 이면 예전처럼 스텁이 답한다
const clicks = {};                       // 요소 id(문서는 '') -> 클릭 처리기
const els = {};
function element(id){
  return els[id] || (els[id] = new Proxy({}, {
    get(t, k){
      if(k === 'addEventListener') return (ev, fn) => { if(ev === 'click') clicks[id] = fn; if(ev === 'toggle' && id === 'providers') provToggle = fn;
        if(ev === 'change' && id === 'sel-tok-days') daysChange = fn; };
      if(k === 'querySelector' && id === 'providers' && open !== null) return () => open === 'prov' ? stub : null;
      return k in t ? t[k] : stub[k];
    },
    set(t, k, v){
      t[k] = v;
      if(id === 'toast' && k === 'textContent') out.toasts.push({text: v, bad: false});
      if(id === 'toast' && k === 'className' && / bad/.test(v)) out.toasts[out.toasts.length-1].bad = true;
      return true;
    },
  }));
}
let state = {}, hold = false, held = [], replies = [], timers = new Map(), seq = 0;
const doc = new Proxy({}, {
  get(_, k){
    if(k === 'getElementById') return element;
    if(k === 'addEventListener') return (ev, fn) => { if(ev === 'click') clicks[''] = clicks[''] || fn; };
    if(k === 'querySelectorAll') return () => [];
    if(k === 'querySelector' && open !== null) return sel => !/^#cards details/.test(sel) ? null
      : open === 'menu' || (open === 'strip' && !/\.menu/.test(sel)) ? stub : null;
    if(k === 'body') return {classList: stub, contains: () => true};
    return stub[k];
  },
});
const reply = (body, ok) => Promise.resolve({ok, status: ok ? 200 : 500,
  json: () => Promise.resolve(JSON.parse(JSON.stringify(body)))});
const ctx = {
  document: doc, location: {search: '', hash: ''}, sessionStorage: stub, localStorage: stub,
  navigator: stub, matchMedia: () => ({matches: true, addEventListener(){}}), requestAnimationFrame: () => 0,
  getComputedStyle: () => stub,
  fetch: (path, opt) => {
    if(opt.method === 'POST'){
      out.posts.push(path);
      const r = replies.shift() || {ok: true};
      return reply(r.error ? r : Object.assign({state}, r), !r.error);
    }
    const td = /^\/api\/tokens\?days=(\d+)/.exec(path);
    if(td && tok) return reply(tok[td[1]], true);
    if(acct && /^\/api\/account\?/.test(path)) return reply(/&session=/.test(path) ? {requests: acct.requests} : acct, true);
    if(path !== '/api/state') return new Promise(() => {});
    const r = JSON.parse(JSON.stringify(state));
    return hold ? new Promise(res => held.push(() => res(reply(r, true)))) : reply(r, true);
  },
  setInterval: (fn, every) => { timers.set(++seq, {fn, every}); return seq; },
  clearInterval: (id) => { timers.delete(id); }, setTimeout: () => 0, clearTimeout: () => {},
  console, Math, Date, JSON, Promise, Intl,
};
ctx.window = ctx;
ctx.addEventListener = ctx.scrollTo = () => {};
vm.createContext(ctx);
const flush = async () => { for(let i = 0; i < 40; i++) await new Promise(r => setImmediate(r)); };

(async () => {
  const steps = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
  const first = steps.shift();
  state = first.state; tok = first.tok || null; acct = first.acct || null;
  if(acct) ctx.location.hash = '#/account/a';
  if('open' in first) open = first.open;
  vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx, {filename: 'app.js'});
  await flush();
  for(const step of steps){
    if(step.state) state = step.state;
    if('open' in step) open = step.open;
    if('hold' in step){ hold = step.hold; if(!hold){ held.splice(0).forEach(f => f()); await flush(); } }
    if(step.reply) replies.push(step.reply);
    if(step.click){
      const c = step.click, attrs = {'data-act': c.act, 'data-l': c.l, 'data-p': c.p};
      const btn = c.id ? element(c.id) : {disabled: false, innerHTML: '', getAttribute: k => attrs[k] || null,
        hasAttribute: k => !!attrs[k], setAttribute(){}, removeAttribute(){}, classList: stub};
      btn.closest = sel => sel === 'button[data-act]' && !c.id ? btn : null;
      clicks[c.id || ''].call(btn, {target: btn, preventDefault(){}, stopPropagation(){}});
      await flush();
      out.disabled = !!btn.disabled;
    }
    if(step.row){                            // 상세의 세션 행을 눌러 요청 목록을 편다
      const row = {getAttribute: () => step.row};
      clicks.detail({target: {closest: sel => sel === 'tr.dt-row' ? row : null}}); await flush();
    }
    if(step.poll){ [...timers.values()].filter(t => t.every === 30e3).forEach(t => t.fn()); await flush(); }
    if(step.days){ daysChange.call({value: String(step.days)}); await flush(); }
    if(step.toggle){ provToggle(); await flush(); }
    if(step.auto){ [...timers.values()].filter(t => t.every === 600e3).forEach(t => t.fn()); await flush(); }
    for(let i = 0; i < (step.tick || 0); i++){
      [...timers.values()].filter(t => t.every === 2e3).forEach(t => t.fn());
      await flush();
    }
    if(step.snap) out.snaps[step.snap] = Object.fromEntries(['cards', 'providers', 'tok-body', 'tok-models', 'cost-est', 'kpi-30d', 'detail'].map(
      id => [id, String(element(id).innerHTML)]).concat([['cost-est-hidden', element('cost-est').hidden === true]]));
  }
  out.last = (/마지막 갱신 <b>([^<]*)/.exec(element('tmeta').innerHTML) || [])[1];
  process.stdout.write(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
