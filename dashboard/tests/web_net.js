'use strict';
// 화면의 읽기와 전환이 순서를 지키는지 보는 하네스 - 응답을 손으로 붙잡았다 놓는 가짜 서버로 app.js 를 돌린다.
// 사용: node web_net.js <app.js> <사례 이름>  ->  stdout 에 사례가 남긴 JSON (판정은 test_web.py)
const fs = require('fs');
const vm = require('vm');

const stub = (() => {
  const p = new Proxy(function(){}, {
    get(_, k){ return k === Symbol.toPrimitive ? () => '' : k === 'then' ? undefined : p; },
    set(){ return true; }, apply(){ return p; }, construct(){ return p; },
  });
  return p;
})();
const on = {}, els = {}, toasts = [], writes = {}, timers = [], later = [], idle = [];
function element(id){
  return els[id] || (els[id] = new Proxy({}, {
    get(t, k){
      if(k === 'addEventListener') return (ev, fn) => { on[id + ':' + ev] = fn; };
      if(k === 'querySelector' && t.find) return t.find;
      if(k === 'querySelector' && !/^d(etail|t-)/.test(id)) return () => null;
      if(k === 'querySelectorAll') return () => [];
      if(k === 'showModal') return () => { t.open = true; };
      if(k === 'close') return () => { t.open = false; if(on[id + ':close']) on[id + ':close'](); };
      return k in t ? t[k] : k === 'textContent' || k === 'innerHTML' ? '' : k === '_html' || k === '_list' ? undefined : stub[k];
    },
    set(t, k, v){
      if(k === 'innerHTML') writes[id] = (writes[id] || 0) + 1;
      if(id === 'toast' && k === 'textContent') toasts.push(v);
      t[k] = v; return true;
    },
  }));
}
const doc = new Proxy({}, {
  get(t, k){
    if(k in t) return t[k];
    if(k === 'hidden') return false;
    if(k === 'getElementById') return element;
    if(k === 'addEventListener') return (ev, fn) => { const o = on['doc:' + ev]; on['doc:' + ev] = o ? e => { o(e); fn(e); } : fn; };
    if(k === 'querySelectorAll') return () => [];
    if(k === 'querySelector') return () => null;
    if(k === 'body') return {classList: stub, contains: () => true};
    return stub[k];
  },
});
let clock = 1.8e12;
class FakeDate extends Date { constructor(...a){ super(...(a.length ? a : [clock])); } static now(){ return clock; } }

// 서버: 주소마다 {data, etag, stale, at}. hold 에 있는 주소는 응답을 붙잡는다.
const waits = [];                                    // 바뀌기를 기다리는 요청(/api/watch)
const server = {}, reqs = [], held = [], hold = new Set(), dead = new Set();
const acct = (label, active) => ({label, has_token: true, active, default: false, usage_at: clock/1000 - 60,
  usage: {label, state: 'ok', org: 'f0', now: clock/1000, probe: {denied: null}, windows: {'5h': null, '7d': null}}});
const stateOf = active => ({server: {}, status: {active}, settings: {}, log: [], accounts: ['a', 'b', 'c'].map(l => acct(l, l === active))});
function put(path, data, more){ server[path] = Object.assign({data, etag: '"' + path + JSON.stringify(data).length + Math.random() + '"', at: clock/1000}, more); }
function answer(path, opt){                         // 요청을 받은 순간의 값으로 답을 정한다
  const s = server[path], inm = opt.headers['If-None-Match'];
  if(dead.has(path)) return () => Promise.reject(new Error('연결 끊김'));
  if(!s) return () => new Promise(() => {});
  if(s.last) dead.add(path);                         // 이 답까지만 나가고 끊긴다
  const same = inm && inm === s.etag, body = JSON.stringify(s.data), status = s.status || (same ? 304 : 200);
  const h = {'ETag': s.etag, 'X-CCT-As-Of': String(s.at), 'X-CCT-Stale': s.stale ? '1' : null};
  return () => Promise.resolve({ok: status < 300, status, headers: {get: k => h[k] || null},
    json: () => same ? Promise.reject(new Error('본문 없음')) : Promise.resolve(JSON.parse(body))});
}
const ctx = {
  document: doc, location: {search: '', hash: ''}, sessionStorage: stub, localStorage: stub, navigator: {},
  matchMedia: () => ({matches: true, addEventListener(){}}), requestAnimationFrame: () => 0, getComputedStyle: () => stub,
  requestIdleCallback: fn => { idle.push(fn); },
  AbortController,
  fetch: (path, opt) => {
    path = String(path);
    if(path.startsWith('/api/watch?')) return new Promise((res, rej) => {
      const w = {since: +/since=(\d+)/.exec(path)[1], use: /active=1/.test(path), res, rej, cut: false};
      opt.signal.addEventListener('abort', () => { w.cut = true; rej(new Error('중단')); });
      waits.push(w);
    });
    const go = answer(path, opt);
    reqs.push({m: opt.method, path, inm: opt.headers['If-None-Match'] || null, low: opt.priority === 'low'});
    if(!hold.has(path)) return go();
    return new Promise((res, rej) => held.push({path, free: () => go().then(res, rej)}));
  },
  setInterval: (fn, every) => { timers.push({fn, every}); return timers.length; }, clearInterval(){},
  setTimeout: (fn, ms) => { later.push({fn, ms}); return later.length; }, clearTimeout: id => { if(later[id-1]) later[id-1].fn = () => {}; },
  console, Math, Date: FakeDate, JSON, Promise, Intl, Object,
};
ctx.window = ctx;
ctx.addEventListener = (ev, fn) => { on['win:' + ev] = fn; };
ctx.scrollTo = () => {};
vm.createContext(ctx);
const flush = async () => { for(let i = 0; i < 40; i++) await new Promise(r => setImmediate(r)); };
const free = async path => { hold.delete(path); held.splice(0).forEach(h => h.path === path ? h.free() : held.push(h)); await flush(); };
const poll = async (every = 30e3) => { timers.filter(t => t.every === every).forEach(t => t.fn()); await flush(); };
const cards = () => String(element('cards').innerHTML);
const card = l => (cards().split('<article ').find(x => x.includes('data-l="' + l + '"')) || '');
const look = () => Object.fromEntries(['a', 'b', 'c'].map(l => [l, (/is-active/.test(card(l).split('>')[0]) ? 'active' : '') + (/is-pending/.test(card(l).split('>')[0]) ? 'pending' : '')]));
const button = (act, l) => { const b = {disabled: false, innerHTML: '', getAttribute: k => ({'data-act': act, 'data-l': l})[k] || null, hasAttribute: () => false,
  setAttribute(){}, removeAttribute(){}, classList: stub}; b.closest = s => s === 'button[data-act]' ? b : null; return b; };
const press = async (act, l) => { const b = button(act, l); on['doc:click']({target: b, preventDefault(){}, stopPropagation(){}}); await flush(); return b; };
const switchTo = async l => { await press('use', l); const asked = element('dlg-use').open; on['use-ok:click'].call(element('use-ok'), {}); await flush(); return asked; };
const boot = async b => { if(b) element('boot').textContent = JSON.stringify(b);
  vm.runInContext(fs.readFileSync(process.argv[2], 'utf8'), ctx, {filename: 'app.js'}); await flush(); };
const count = (m, path) => reqs.filter(r => r.m === m && r.path === path).length;
const ST = '/api/state', USE = '/api/use';
const detail = (req, more) => Object.assign({ok: true, label: 'b', days: 7, since: clock/1000 - 604800, summary: {requests: req, input: 0, output: 0, cache_create: 0, cache_read: 0, cost: 0, sessions: 0},
  plan: {usd: null, month_cost: 0, multiple: null, month_start: clock/1000 - 1e6}, window_kind: '7d', window_sec: 604800, bucket_sec: 900, buckets: [], ext_attr: {}, tracking_since: clock/1000 - 60, limits: [], estimated: {}, show_titles: false,
  windows: [], history: [], models: [], projects: [], origins: [], sessions: [], sessions_total: 0, top_cache: null, insights: {external_share: null, cache_read_share: null, limit_hits: 0}}, more);

// 번호가 붙은 상태. used 는 계정 a 의 5h 사용률이다.
const at = (seq, active, more, boot) => { const s = Object.assign(stateOf(active), {seq, refreshing: false, refreshing_labels: [], refresh_failed: []}, more);
  s.server = {boot: boot || 'one'}; if(more && 'used' in more) s.accounts[0].usage = {state: 'ok', source: 'proxy', windows: {'5h': {utilization: more.used, reset: clock/1000 + 900, status: 'allowed', at: clock/1000}}};
  return s; };
const tell = async body => { const w = waits[waits.length-1]; w.res({ok: true, status: 200, json: () => Promise.resolve(JSON.parse(JSON.stringify(body)))}); await flush(); };
const lose = async () => { waits[waits.length-1].rej(new Error('끊김')); await flush(); };
const backoffs = () => later.filter(t => t.ms >= 2e3 && t.ms <= 60e3 && t.ms % 1e3 === 0 && ![3200, 5e3, 40e3].includes(t.ms));

const CASES = {
  async force_focus(){                   // ⋯ 메뉴의 강제 전환: 창을 닫거나 카드를 다시 그려도 포커스는 그 카드의 ⋯ 단추다
    const FB = '/api/fallback', got = [];
    element('cards').find = q => { const l = (/^article\[data-l="(\w+)"\] \.menu>summary$/.exec(q) || [])[1]; if(!l) return null;
      const m = {matches: s => s === '#cards .menu>summary', closest: () => ({getAttribute: () => l}),
        focus(){ got.push(l); doc.activeElement = m; on['cards:focusin']({target: m}); }};
      return m; };
    put(ST, at(1, 'a')); put(FB, {order: [], runs: []}); await boot(); const n = reqs.length;
    element('dlg-switch').open = element('chk-write').checked = false; await press('fb-force', 'a'); const shut = !element('dlg-switch').open && reqs.length === n;   // 편집 모드가 꺼져 있다
    element('chk-write').checked = true; await press('fb-force', 'a');
    const opened = element('dlg-switch').open, none = String(element('sw-list').innerHTML), asked = reqs.slice(n).map(r => r.path);
    await tell(at(2, 'a', {used: 0.42})); const during = got.length;
    on['sw-cancel:click'](); const closed = got.slice();
    doc.activeElement = Object.assign({}, doc.activeElement);
    const old = doc.activeElement, cards = element('cards'), html = cards.innerHTML;
    Object.defineProperty(cards, 'innerHTML', {get: () => html, set(){ doc.activeElement = null; }, configurable: true});   // 갈아 끼우면 포커스를 잃는다
    await tell(at(3, 'a', {used: 0.43})); return {shut, opened, none, asked, during, closed, redrawn: got.length, kept: doc.activeElement !== old && !!doc.activeElement, extra: reqs.length - n - asked.length};
  },
  async work_rest(){                     // 작업별 비용을 펼쳤다 접고, 값이 바뀐 뒤 다시 펼친다
    const cell = (cost, more) => Object.assign({cost, tokens: 10, guessed: 0, unpriced: 0, unread: 0}, more), none = cell(0, {tokens: 0});
    const src = {state: 'ok', since: 1, bad_lines: 0, sessions_ok: true}, few = '/api/work?days=7&top=15', all = '/api/work?days=7';
    const page = (cost, n) => ({ok: true, days: 7, claude_ready: true, sources: {openai: src, agy: src}, unknown: null, rows_total: 20,
      total: Object.assign(cell(cost), {claude: cell(cost), openai: none, agy: none}),
      rows: Array.from({length: n}, (_, k) => Object.assign(cell(1), {kind: 'work', task: 't' + k, place: 'p', bots: [], claude: cell(1), openai: none, agy: none}))});
    const html = () => String(element('detail').innerHTML), look = () => [(/class="v">([^<]*)/.exec(html()) || [])[1], html().includes('t19')];
    const toggle = async () => { on['detail:click']({target: {closest: s => s === '[data-wk-more]' ? {} : null}}); await flush(); };
    ctx.location.hash = '#/work'; put(few, page(10, 15)); put(all, page(20, 20)); await boot(); await toggle(); const opened = look();
    put(few, page(30, 15)); await toggle(); const folded = look();
    hold.add(all); dead.add(all); await toggle(); const waiting = [look()[0], html().includes('접기')]; await free(all); const failed = look(), said = html().includes('새 값 불러오기 실패');
    dead.delete(all); put(all, page(40, 20)); clock += 1e3; await toggle(); const again = look();
    dead.add(few); hold.add(few); clock += 60e3; ctx.location.hash = ''; on['win:hashchange'](); ctx.location.hash = '#/work'; on['win:hashchange'](); await flush();       // 돌아와도 본 것보다 옛 값은 없다
    const back = look(), asking = /1분 전<\/b> 값, 불러오는 중/.test(html());
    await free(few); return {opened, folded, waiting, failed, said, again, back, dated: [asking, /dt-meta bad">[^<]* 값</.test(html())]};
  },
  async pushed(){                        // 누른 갱신의 결과는 서버가 밀어 준 답으로 바로 보인다 - 다시 묻지 않는다
    put(ST, at(1, 'a')); await boot(); const n = count('GET', ST);
    put('/api/refresh', {ok: true, started: true, targets: ['a'], state: at(2, 'a', {refreshing: true, refreshing_labels: ['a']})}); await press('usage', 'a');
    const asking = card('a').includes('조회 중');
    await tell(at(2, 'a', {refreshing: true, refreshing_labels: ['a']})); await tell(at(3, 'a', {used: 0.42}));
    return {asking, shown: card('a').includes('42%'), done: toasts.slice(-1)[0], reads: count('GET', ST) - n, since: waits.map(w => w.since)};
  },
  async pushed_late(){                   // 전환 전에 만든 답이 전환 뒤에 도착한다
    put(ST, at(1, 'a')); await boot(); put(USE, {ok: true, state: at(2, 'b'), notes: [], message: 'ok'}); put(ST, at(2, 'b'));
    await switchTo('b'); await tell(at(2, 'a')); const after = look();
    await tell(at(3, 'c')); return {after, again: waits.length, next: look()};
  },
  async poll_behind(){                   // 먼저 떠난 읽기가 밀어 준 답보다 늦게 온다. 서버가 다시 떴으면 번호가 작아도 받는다
    put(ST, at(4, 'a')); await boot(); hold.add(ST); await poll(); await tell(at(5, 'b')); await free(ST); const after = look();
    await tell(at(0, 'c', null, 'two')); const restarted = look();
    put(ST, at(9, 'a', null, 'some')); await poll(); return {after, restarted, gone: look()};       // one 과 two 사이에 떴던 서버의 늦은 답
  },
  async push_lost(){                     // 끊기면 갈수록 뜸하게 다시 걸고, 바뀐 것 없이 바로 온 답에도 쉬지 않고 묻지 않는다
    put(ST, at(1, 'a')); await boot(); await lose(); const w = waits.length; await poll(); const early = waits.length - w;
    const one = backoffs(); one[0].fn(); await flush(); await lose(); const two = backoffs();
    two[1].fn(); await flush(); await tell(at(1, 'a')); const three = backoffs(), n = waits.length;
    three[2].fn(); await flush(); await tell({same: true, seq: 1});
    return {early, gaps: three.map(t => t.ms), before: n, healed: waits.length - n, polls: timers.some(t => t.every === 30e3)};
  },
  async push_hidden(){                   // 안 보이는 탭은 기다리지 않는다. 쉬는 화면은 쓰지 않는다고 알리고, 손대면 바로 알린다
    put(ST, at(1, 'a')); await boot(); const used = waits[0].use; doc.hidden = true; on['doc:visibilitychange']({}); await flush();
    const cut = waits[0].cut, n = waits.length; doc.hidden = false; on['doc:visibilitychange']({}); await flush(); const back = waits.length - n;
    clock += 121e3; await tell({same: true, seq: 1}); const idle = waits[waits.length-1]; on['doc:pointerdown']({target: element('x')}); await flush();
    return {used, cut, back, idle: idle.use, woke: idle.cut && waits[waits.length-1].use};
  },
  async known(){                         // 물을 것이 없으면 그 까닭을 말하고 기다리지 않는다
    put(ST, at(1, 'a')); await boot(); put('/api/refresh', {ok: true, started: false, done: true, targets: [], live: ['a'], skipped: ['b'], held: ['c'], state: at(2, 'a', {used: 0.42})});
    on['btn-refresh:click'].call(element('btn-refresh'), {}); await flush();
    return {shown: card('a').includes('42%'), said: toasts.slice(-1)[0], button: element('btn-refresh').disabled};
  },
  async age_only(){                      // 잰 시각만 새로우면 카드를 갈아 끼우지 않고 시각만 고친다(누르던 단추가 사라지지 않게)
    ctx.__cctTest = {}; await boot(); let swaps = 0;
    const b = {t: clock - 9e3, getAttribute(){ return String(this.t); }, setAttribute(k, v){ this.t = +v; }, textContent: '9초 전'};
    const child = {querySelectorAll: () => [b], set outerHTML(v){ swaps++; }}, host = {children: [child], set innerHTML(v){}};
    const html = (t, x) => [['a', '<p>' + x + '<b data-ago="' + t + '">' + t + '</b></p>']], T = ctx.__cctTest;
    T.patchList(host, html(clock - 9e3, 1)); T.patchList(host, html(clock - 2e3, 1)); const quiet = swaps;
    T.patchList(host, html(clock - 2e3, 2)); return {quiet, text: b.textContent, moved: b.t === clock - 2e3, swaps};
  },
  async unchanged(){                     // 그대로면 본문도 다시 안 받고 화면도 다시 안 그린다
    await boot(); const w = writes.cards, first = reqs.find(r => r.path === ST).inm;
    await poll(); await poll();
    const again = reqs.filter(r => r.path === ST).slice(1);
    const same = writes.cards - w;
    put(ST, stateOf('c')); await poll();
    return {first, asked: again.map(r => r.inm === again[0].inm && !!r.inm), rewrites: same, after: look()};
  },
  async late_read(){                     // 전환 전에 떠난 읽기가 전환 뒤에 도착한다
    await boot(); hold.add(ST); await poll();                      // 옛 상태를 담은 응답이 길에 있다
    put(USE, {ok: true, state: stateOf('b'), notes: [], message: 'ok'}); put(ST, stateOf('b'));
    const asked = await switchTo('b'), switched = look(), n = count('GET', ST);
    await free(ST);
    return {asked, switched, after: look(), reread: count('GET', ST) - n};
  },
  async pending(){                       // 서버가 답하기 전에는 끝난 것처럼 보이지 않는다
    await boot(); put(USE, {ok: true, state: stateOf('b'), notes: [], message: 'ok'}); hold.add(USE);
    await switchTo('b'); const during = look(), said = toasts.length, text = card('b');
    later.filter(t => t.ms === 5e3).forEach(t => t.fn()); const slow = card('b');
    put(ST, stateOf('b')); await free(USE);
    return {during, said, text: /전환 중/.test(text), slow: /응답 없음, 계속 확인 중/.test(slow), after: look(), toast: toasts.length};
  },
  async failed(){                        // 실패하면 활성 계정은 그대로고 이유가 카드에 남는다
    await boot(); put(USE, {error: {code: 'cct_failed', message: '잠금 <사용 중>'}}, {status: 409});
    await switchTo('b'); const after = look(), text = card('b');
    put(USE, {ok: true, state: stateOf('c'), notes: [], message: 'ok'}); put(ST, stateOf('c')); await switchTo('c'); const next = look();
    put(USE, {error: {code: 'cct_failed', message: '프록시'}}, {status: 502}); put(ST, stateOf('b')); await switchTo('b');   // 바뀌고 나서 난 오류
    const partly = [look(), card('b').includes('활성 계정은 변경'), cards().includes('활성 계정 유지')];
    dead.add(ST); await switchTo('c'); const unsure = card('c').includes('전환 여부 확인 실패'); dead.clear();
    return {partly, unsure, after, note: text.includes('전환 실패') && text.includes('잠금 &lt;사용 중&gt;'), toast: toasts.some(t => /전환 실패/.test(t)), next};
  },
  async answer_lost(){                   // 전환은 됐는데 답이 끊기고, 확인한 뒤 또 끊겨도 확인한 상태를 보인다
    await boot(); dead.add(USE); put(ST, stateOf('b'), {last: true}); await switchTo('b');
    return {after: look(), said: card('b').includes('활성 계정은 변경'), wrong: cards().includes('활성 계정 유지')};
  },
  async list_unread(){                   // 전환은 됐는데 목록을 못 읽었으면 '계정이 없다'고 하지 않고 바로 다시 읽는다
    await boot(); hold.add(ST); put(USE, {ok: true, state: Object.assign(stateOf('b'), {accounts: [], degraded: ['계정 목록']}), notes: [], message: 'ok'});
    put(ST, stateOf('b')); await switchTo('b'); const gap = cards(); await free(ST);
    return {said: gap.includes('계정 목록 읽기 실패'), wrong: gap.includes('등록된 계정이 없습니다'), after: look()};
  },
  async queued(){                        // 다른 작업이 도는 중에 누른 전환은 버리지 않고 이어서 한다
    await boot(); put('/api/check', {ok: true, state: stateOf('a')}); hold.add('/api/check');
    put(USE, {ok: true, state: stateOf('b'), notes: [], message: 'ok'});
    await press('check', 'a'); await switchTo('b');
    const during = look(), sent = count('POST', USE), text = /앞 작업 뒤 전환/.test(card('b'));
    put(ST, stateOf('b')); await free('/api/check');
    return {during, sent, text, sentAfter: count('POST', USE), after: look()};
  },
  async queue_expired(){                 // 너무 늦게 풀리면 잊었을 전환을 몰래 하지 않는다
    await boot(); put('/api/check', {ok: true, state: stateOf('a')}); hold.add('/api/check'); put(USE, {ok: true, state: stateOf('b')});
    await press('check', 'a'); await switchTo('b'); clock += 11e3; await free('/api/check');
    return {sent: count('POST', USE), after: look(), note: /미실행, 다시 시도/.test(card('b'))};
  },
  async booted(){                        // 첫 화면은 실려 온 값으로 왕복 없이 그린다
    const b = {}; [ST, '/api/split', '/api/proxy', '/api/services'].forEach(p => { b[p] = {data: server[p].data, etag: server[p].etag, as_of: clock/1000, stale: false}; });
    hold.add(ST); await boot(b); const drawn = look(), n = count('GET', ST);
    hold.delete(ST); await poll();
    return {drawn, before: n, after: count('GET', ST), inm: reqs.find(r => r.path === ST).inm === server[ST].etag};
  },
  async one_dead(){                      // 수집원 하나가 죽어도 나머지는 보이고 무엇이 늦었는지 적힌다
    await boot(); const quiet = element('src-note').innerHTML;
    dead.add('/api/split'); clock += 120e3; put(ST, stateOf('c')); await poll(); const note = element('src-note').innerHTML, drawn = look();
    dead.clear(); await poll();
    return {quiet, note, drawn, healed: element('src-note').innerHTML};
  },
  async stale(){                         // 서버가 옛 값을 먼저 줬으면 곧 다시 묻는다
    put(ST, stateOf('a'), {stale: true}); await boot(); const n = count('GET', ST), t = later.filter(x => x.ms === 300);
    put(ST, stateOf('b')); t.forEach(x => x.fn()); await flush();
    return {timers: t.length, before: n, after: count('GET', ST), now: look()};
  },
  async stuck(){                         // 서버가 계속 새로 읽지 못하면 옛 값이라고 적는다
    put('/api/services', {services: []}, {stale: true, at: clock/1000 - 600}); await boot();
    const note = element('src-note').innerHTML; put('/api/services', {services: []}); await poll();
    return {note, healed: element('src-note').innerHTML};
  },
  async other_period(){                  // 실패한 기간에서 다른 기간으로 옮기면 그 실패는 지금 화면의 일이 아니다
    put('/api/history?hours=24', {ok: true, hours: 24, series: {}}); dead.add('/api/history?hours=48'); put('/api/history?hours=24', {ok: true, hours: 24, series: {}});
    await boot(); const pick = async v => { const s = element('sel-hist'); s.value = v; on['sel-hist:change'].call(s, {target: s}); await flush(); };
    await pick('48'); const bad = element('src-note').innerHTML; await pick('24');
    const healed = element('src-note').innerHTML;
    // 옛 기간의 답이 늦게 와서 스스로 다시 읽고 실패해도, 지금 기간의 표시는 그대로다
    dead.clear(); put('/api/history?hours=48', {ok: true, hours: 48, series: {}}); hold.add('/api/history?hours=48'); await pick('48');
    put(USE, {ok: true, state: stateOf('b'), notes: [], message: 'ok'}); put(ST, stateOf('b')); await switchTo('b');
    await pick('24'); dead.add('/api/history?hours=48'); const n = count('GET', '/api/history?hours=48'); await free('/api/history?hours=48');
    return {bad: /사용률 그래프/.test(bad), healed, reread: count('GET', '/api/history?hours=48') - n, late: element('src-note').innerHTML};
  },
  async known_period(){                  // 다시 고른 기간을 못 받으면 그 기간의 지난 값을 그 시각과 함께 보인다
    const zero = {entries: 1, requests: 1, input: 1, output: 1, cache_create: 0, cache_read: 0, unknown: 0};
    const tok = (d, cost) => ({days_window: d, scanning: false, scanned_at: clock/1000, total: {...zero, cost}, days: [{...zero, date: '2027-01-15', cost, models: []}], models: [{...zero, model: 'claude-opus-5-6', cost}]});
    put('/api/tokens?days=7', tok(7, 7)); put('/api/tokens?days=30', tok(30, 30)); await boot();
    const pick = async v => { const s = element('sel-tok-days'); s.value = v; on['sel-tok-days:change'].call(s, {target: s}); await flush(); return element('tok-sum').textContent; };
    const seven = await pick('7'); await pick('30'); clock += 300e3; put('/api/tokens?days=30', tok(30, 31)); await poll(600e3);
    const thirty = element('tok-sum').textContent; dead.add('/api/tokens?days=7'); const again = await pick('7');
    return {differ: seven !== thirty, same: again === seven, note: element('src-note').innerHTML};
  },
  async detail_wakes(){                  // 상세를 연 채 숨겼다 돌아오면 바로 다시 묻고, 답이 올 때까지 지난 값의 시각을 적는다
    const p = '/api/account?label=b&days=7&top=10'; put(p, detail(11)); await boot(); ctx.location.hash = '#/account/b'; on['win:hashchange'](); await flush();
    const n = count('GET', p); clock += 3 * 3600e3; hold.add(p); put(p, detail(22)); on['doc:visibilitychange']({}); await flush();
    const at_once = String(element('detail').innerHTML); await free(p);
    return {asked: count('GET', p) - n, marked: /3시간 전<\/b> 값, 불러오는 중/.test(at_once), then: /요청 22/.test(String(element('detail').innerHTML))};
  },
  async rest_failed(){                   // 나머지 세션을 못 받으면 보이던 줄과 그 시각으로 돌아간다
    const p = '/api/account?label=b&days=7'; put(p + '&top=10', detail(11, {sessions_total: 30})); dead.add(p);
    await boot(); ctx.location.hash = '#/account/b'; on['win:hashchange'](); await flush();
    const more = async () => { on['detail:click']({target: {closest: s => s === '[data-more]' ? {getAttribute: () => 'ses'} : null}}); await flush(); return String(element('detail').innerHTML); };
    const html = await more(), n = count('GET', p); await more();
    return {asked: n, again: count('GET', p), waiting: /불러오는 중/.test(html), marked: /값, 다시 불러오기 실패/.test(html), toast: toasts.some(t => /상세 불러오기 실패/.test(t))};
  },
  async hidden(){                        // 안 보이는 탭은 묻지 않고, 돌아오면 바로 묻는다
    await boot(); doc.hidden = true; const n = reqs.length; for(const e of [10e3, 30e3, 300e3, 600e3]) await poll(e);
    const asleep = reqs.length - n; doc.hidden = false; on['doc:visibilitychange']({}); await flush();
    return {asleep, awake: reqs.length - n};
  },
  async detail_cached(){                 // 상세는 미리 받은 값을 바로 보이고, 오래됐으면 그 시각을 적고 확인한다
    const p = '/api/account?label=b&days=7&top=10'; put(p, detail(11)); await boot();
    const t = {closest: s => s === 'article.acct[data-l]' ? {getAttribute: () => 'b'} : null};
    on['cards:pointerdown']({target: t}); on['cards:focusin']({target: t}); await flush();
    const pre = reqs.filter(r => r.path === p);
    clock += 60e3; hold.add(p); put(p, detail(22)); ctx.location.hash = '#/account/b'; on['win:hashchange'](); await flush();
    const at_once = String(element('detail').innerHTML); await free(p); const then = String(element('detail').innerHTML);
    return {pre: pre.length, low: pre.every(r => r.low), at_once: /요청 11/.test(at_once), marked: /1분 전<\/b> 값, 불러오는 중/.test(at_once),
            then: /요청 22/.test(then), cleared: !/불러오는 중/.test(then)};
  },
};

(async () => {
  put(ST, stateOf('a')); put('/api/split', {ok: true, split: {}}); put('/api/proxy', {installed: false}); put('/api/services', {services: []});
  const out = await CASES[process.argv[3]]();
  process.stdout.write(JSON.stringify(out)); process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
