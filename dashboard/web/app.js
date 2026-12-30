'use strict';
// cct 대시보드 프론트 - /api/state 를 폴링해 렌더하고, 버튼은 실제 엔드포인트를 호출한다.
// 표시 로직(중복 판정·게이지)은 클라이언트, 사실은 서버가 내려준다.
// 2026-09-16 Beszel 계열 UI 리팩터링: API·뷰모델·액션 계약은 그대로, 렌더만 교체했다.
// 2026-10-23 Bento 그리드: 모션은 값이 바뀐 요소에만 건다.
// 2026-12-27 메인 정리: 계정 카드 → 프로바이더 → 비용 → 접힌 상세. 진단은 문제가 있을 때만 한 줄로 보인다.
(function(){
var M = 60e3, H = 3600e3, D = 86400e3;
var RESERVED = ['help','ls','list','add','run','rm','rename','status','doctor','check','fp','who','usage','off','active','refresh','use','fallback','proxy'];
var COOLDOWN = 60;                // 서버의 COOLDOWN_SEC - 이 안에 다시 누르면 묻지 않는다
var WARN_AT = 65, CRIT_AT = 90;   // 사용률 임계 기본값 - 서버 settings 가 단일 출처(색·배지·macOS 알림 공용)
var S = null;          // 뷰모델
var RAW = null;        // 마지막 /api/state 원본
var HIST = null;       // /api/history 시리즈 {라벨: [[at,u5,u7,uf],...]}
var HIST_HOURS = 24;   // 스파크라인 범위(시간)
var TOK = null;        // 마지막 /api/tokens 응답
var TOK_DAYS = 30;     // 토큰 집계 기간(일) - 차트와 모델 표
var TOK30 = null;      // 비용 숫자용 30일 응답 - 기간이 30일보다 짧을 때만 따로 받는다
var tokTimer = null;   // 스캔 중 3초 폴링 타이머
var busy = false;

function el(id){ return document.getElementById(id); }
function esc(s){ return String(s).replace(/[&<>"]/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }
function pad(n){ return (n<10?'0':'')+n; }
function ms(sec){ return (sec===null||sec===undefined) ? null : sec*1000; }
function clock(ts, withDate){ var d=new Date(ts); var t=pad(d.getHours())+':'+pad(d.getMinutes()); return withDate ? pad(d.getMonth()+1)+'-'+pad(d.getDate())+' '+t : t; }
function remaining(ts){ var diff=ts-Date.now(); if(diff<=0) return '지남'; var d=Math.floor(diff/D), h=Math.floor(diff%D/H), m=Math.floor(diff%H/M); if(d>0) return d+'d'+h+'h'; if(h>0) return h+'h'+m+'m'; return m+'m'; }
function resetText(ts, withDate){ if(!ts) return '초기화 -'; return remaining(ts)+', '+clock(ts, withDate); }
function ago(ts){ if(!ts) return '-'; var s=Math.round((Date.now()-ts)/1000); if(s<60) return s+'초 전'; if(s<3600) return Math.round(s/60)+'분 전'; return Math.round(s/3600)+'시간 전'; }
// 지난 시간은 글자만 따로 고친다(tickAgo) - 시간이 흘렀다고 카드 전체를 다시 그리지 않게.
function agoTag(ts){ return ts ? '<b data-ago="'+ts+'">'+ago(ts)+'</b>' : '<b>-</b>'; }
function tickAgo(){ each(document, '[data-ago]', function(n){ var t = ago(+n.getAttribute('data-ago')); if(n.textContent !== t) n.textContent = t; }); }
// 잰 시각과 지난 시간만 다른 HTML 은 같은 것으로 본다. 프록시 값은 몇 초마다 시각만 새로워지는데,
// 그때마다 카드를 갈아 끼우면 누르던 단추가 사라진다. 시각은 syncAgo 가 그 자리에서 고친다.
function sameHtml(h){ return h.replace(/data-ago="\d+">[^<]*/g, 'data-ago>'); }
function syncAgo(root, html){
  var ts = html.match(/data-ago="\d+"/g);
  if(ts) each(root, '[data-ago]', function(n, i){
    var t = ts[i] && ts[i].slice(10, -1);
    if(t && n.getAttribute('data-ago') !== t){ n.setAttribute('data-ago', t); n.textContent = ago(+t); }
  });
}
// 내용이 그대로면 DOM 을 건드리지 않는다. 바꿨으면 true
function setHtml(host, html){
  var k = sameHtml(html);
  if(host._html === k){ syncAgo(host, html); return false; }
  host._html = k; host.innerHTML = html;
  return true;
}
// 자식을 [[키, HTML], ...] 와 맞춘다. 순서가 같으면 내용이 바뀐 자식만 갈아 끼운다.
function patchList(host, parts){
  var keys = parts.map(function(p){ return p[0]; }).join('\n'), now = parts.map(function(p){ return sameHtml(p[1]); });
  var was = host._list;
  if(was && was.keys === keys && host.children.length === parts.length){
    parts.forEach(function(p, i){ if(was.html[i] !== now[i]) host.children[i].outerHTML = p[1]; else syncAgo(host.children[i], p[1]); });
  } else host.innerHTML = parts.map(function(p){ return p[1]; }).join('');
  host._list = {keys: keys, html: now};
}
function pct(u){ return (u===null||u===undefined) ? '-' : Math.round(u*100)+'%'; }
function fmtTok(n){ n=n||0; if(n>=1e9) return (n>=1e10?Math.round(n/1e9):(n/1e9).toFixed(1))+'B'; if(n>=1e6) return (n>=1e7?Math.round(n/1e6):(n/1e6).toFixed(1))+'M'; if(n>=1e3) return (n>=1e4?Math.round(n/1e3):(n/1e3).toFixed(1))+'K'; return String(Math.round(n)); }
function usd(v){ v=v||0; return '$'+(v>=100 ? Math.round(v).toLocaleString('en-US') : v.toFixed(2)); }
function dstr(ts){ var d=new Date(ts); return d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate()); }
function acc(l){ if(!S) return null; return S.accounts.filter(function(x){ return x.label===l; })[0]; }
function fpKey(a){ return (a.org && a.w7 && a.w7.r) ? a.org+'|'+a.w7.r : null; }
function dupMap(){ var m={}; S.accounts.forEach(function(a){ var k=fpKey(a); if(k){ (m[k]=m[k]||[]).push(a.label); } }); return m; }
function validLabel(l){ if(!l) return '라벨이 비어 있습니다.'; if(!/^[a-z0-9_]+$/.test(l)) return '라벨은 영문 소문자, 숫자, _ 만 쓸 수 있습니다.'; if(RESERVED.indexOf(l)>=0) return l+' 라벨은 예약어(서브커맨드)라 쓸 수 없습니다.'; return ''; }
function writeOn(){ return el('chk-write').checked; }

// ── 모션 - 값이 바뀐 요소에만 재생한다 ─────────────────────────────
// 렌더가 innerHTML 재빌드라 CSS 전환이 저절로 걸리지 않는다. 키별 직전 값을 기억해 두고
// 달라진 요소에만 바 전환·카운트업·스파크 draw-on 을 건다. 60초 재렌더처럼
// 값이 그대로면 아무것도 움직이지 않는다. 처음 보는 키는 0 에서 출발한다(늦게 오는 응답도 같은 연출).
// 키는 영역 접두사(t: 토큰 · a: 계정 · p: 프로바이더)로 나눠 라벨과 겹치지 않게 한다.
var PREV = {};
var introDone = false, motionQ = false;
function reduced(){ return !!(window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches); }
function fmtNum(f, v){ return f==='usd' ? usd(v) : f==='pct' ? Math.round(v)+'%' : String(Math.round(v)); }
function tween(node, from, to, f){
  var t0 = null;
  function step(now){
    if(t0===null) t0 = now;
    var k = Math.min(1, (now-t0)/650), e = 1-Math.pow(1-k, 3);
    node.textContent = fmtNum(f, from+(to-from)*e);
    if(k<1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}
function each(root, sel, fn){ Array.prototype.forEach.call(root.querySelectorAll(sel), fn); }
// 한 프레임에 한 번만 돈다 - 렌더 함수 여러 곳에서 불러도 스캔은 한 번이다.
// rAF 는 페이인트 전에 돌아서 최종값이 한 번 비치는 깜빡임이 없다.
function motion(){
  if(motionQ) return;
  motionQ = true;
  requestAnimationFrame(function(){ motionQ = false; runMotion(); });
}
function runMotion(){
  var root = el('main'); if(!root || !S) return;
  var calm = reduced();
  // 바(width) · 막대(height): 직전 값에서 새 값으로 전환
  each(root, '[data-bk]', function(n){
    var prop = n.getAttribute('data-bp') || 'width', k = 'b:'+n.getAttribute('data-bk'), to = n.style[prop], from = PREV[k];
    PREV[k] = to;
    if(calm) return;
    if(from===undefined) from = '0%';
    if(from===to) return;
    n.style.transition = 'none'; n.style[prop] = from;
    void n.offsetWidth;
    n.style.transition = ''; n.style[prop] = to;
  });
  // 숫자: 직전 값에서 새 값까지 카운트
  each(root, '[data-nk]', function(n){
    var k = 'n:'+n.getAttribute('data-nk'), to = +n.getAttribute('data-nv'), from = PREV[k];
    PREV[k] = to;
    if(calm) return;
    if(from===undefined) from = 0;
    if(from!==to) tween(n, from, to, n.getAttribute('data-nf'));
  });
  // 스파크라인: 처음 나타나거나 데이터가 바뀌었을 때만 다시 그린다
  each(root, '[data-sk]', function(n){
    var k = 's:'+n.getAttribute('data-sk'), sig = n.getAttribute('data-sig'), from = PREV[k];
    PREV[k] = sig;
    if(!calm && from!==sig) n.classList.add('draw');
  });
  // 첫 로드 1회 - 타일이 차례로 들어온다
  if(!introDone){
    introDone = true;
    if(!calm) each(root, '.t', function(n, i){ n.style.setProperty('--i', Math.min(i, 24)); n.classList.add('rv'); });
  }
}

// ── API ───────────────────────────────────────────────────────────
// 읽기: 주소마다 마지막 응답을 메모리에 두고 ETag 로 묻는다. 그대로면(304) 본문을 다시 받지도 풀지도 않는다.
//   - 같은 주소를 이미 묻는 중이면 그 응답을 함께 쓴다.
//   - 쓰기(POST)가 끝나면 EPOCH 가 오른다. 그 앞에 보낸 읽기는 옛 상태일 수 있어 버리고 다시 묻는다 -
//     전환 전에 출발한 응답이 늦게 와서 전환 뒤 화면을 덮지 않는다.
//   - 서버가 옛 값을 먼저 줬으면(X-CCT-Stale) 잠시 뒤 한 번 더 묻는다.
var NET = {}, EPOCH = 0, READ_TIMEOUT = 20e3;
var FOLLOW = {};                         // 주소 -> 다시 읽어 화면에 반영하는 함수
function entry(path){ return NET[path] || (NET[path] = {tries: 0}); }
function api(path, body, low){ return body === undefined ? read(path, low) : write(path, body); }
function parse(r){
  return r.json().catch(function(){ return {error:{code:'bad_json',message:'응답을 해석할 수 없습니다 (HTTP '+r.status+')'}}; })
    .then(function(j){ if(!r.ok || (j && j.error)) throw new Error((j && j.error && j.error.message) || ('HTTP '+r.status)); return j; });
}
function headers(){ return writeOn() ? {'X-CCT-Write': '1'} : {}; }
function write(path, body){
  var h = headers(); h['Content-Type'] = 'application/json';
  return fetch(path, {method: 'POST', headers: h, body: JSON.stringify(body)}).then(parse)
    .then(function(j){ EPOCH++; return j; }, function(e){ EPOCH++; throw e; });   // 실패해도 일부는 바뀌었을 수 있다
}
function head(r, k){ return r.headers && r.headers.get ? r.headers.get(k) : null; }
function read(path, low){
  var n = entry(path);
  if(n.boot){ n.boot = false; settle(path, n); return Promise.resolve(n.data); }
  if(n.wait && n.wait.epoch === EPOCH) return n.wait.p;
  var epoch = EPOCH, h = headers(), opt = {method: 'GET', headers: h};
  if(n.etag && n.data) h['If-None-Match'] = n.etag;
  if(low) opt.priority = 'low';
  if(typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opt.signal = AbortSignal.timeout(READ_TIMEOUT);   // 답 없는 서버가 다음 읽기를 막지 않게
  var res, wait = {epoch: epoch};
  wait.p = fetch(path, opt).then(function(r){ res = r; return r.status === 304 && n.data ? n.data : parse(r); }).then(function(j){
    if(n.wait === wait) n.wait = null;
    if(epoch !== EPOCH) return read(path, low);
    n.data = j; n.etag = head(res, 'ETag'); n.err = null; n.okAt = Date.now();
    n.at = ms(+head(res, 'X-CCT-As-Of') || null) || n.okAt;
    n.stale = head(res, 'X-CCT-Stale') === '1';
    settle(path, n);
    return j;
  }, function(e){
    if(n.wait === wait) n.wait = null;
    if(epoch !== EPOCH) return read(path, low);
    n.err = e.message || '실패'; renderSources();
    throw e;
  });
  n.wait = wait;
  return wait.p;
}
function settle(path, n){
  if(!n.stale) n.tries = 0;
  else if(FOLLOW[path] && n.tries < 5) setTimeout(FOLLOW[path], 300*Math.pow(2, n.tries++));
  renderSources();
}
// index.html 이 실어 온 첫 화면 응답을 넣어 둔다 - 첫 읽기는 왕복 없이 끝난다.
function takeBoot(){
  var b;
  try { b = JSON.parse(el('boot').textContent); } catch(_){ return; }
  Object.keys(b || {}).forEach(function(p){
    NET[p] = {tries: 0, boot: true, data: b[p].data, etag: b[p].etag, at: b[p].as_of*1000, okAt: Date.now(), stale: b[p].stale};
  });
}
// 수집원 하나가 늦거나 죽어도 나머지는 그대로 보인다. 어느 값이 언제 것인지는 위쪽 한 줄로 알린다.
// 지금 화면이 쓰는 주소들. 기간을 바꾸면 주소도 바뀌고, 비용은 고른 기간과 30일을 함께 쓴다.
function sources(){
  return [['/api/state', '계정 상태'], ['/api/split', '출처'], ['/api/proxy', '전역 계정'], ['/api/services', '서비스'],
          ['/api/history?hours='+HIST_HOURS, '사용률 그래프'], ['/api/tokens?days='+TOK_DAYS, '비용'], ['/api/tokens?days=30', '비용 30일']];
}
function sourceNotes(net, degraded, now){
  var seen = {}, out = [];
  sources().forEach(function(s){
    var n = net[s[0]];
    if(!n || seen[s[0]]) return;
    seen[s[0]] = true;
    // 답은 왔어도 서버가 새로 읽지 못해 옛 값을 거듭 주는 때(stale)도 있다
    var late = n.at && now - n.at > 90e3 && (n.stale || s[0] === '/api/state');
    if(n.err || late) out.push(s[1]+(n.at ? ' '+ago(n.at)+' 값' : ' 불러오기 실패'));
  });
  return out.concat(degraded || []);
}
function renderSources(){
  var host = el('src-note'), rows = sourceNotes(NET, S && S.degraded, Date.now());
  host.hidden = !rows.length;
  setHtml(host, rows.length ? '늦은 값: '+esc(rows.join(', '))+' - 나머지는 지금 값' : '');
}

// ── /api/state → 뷰모델 ───────────────────────────────────────────
function win(w){ return w ? {u:w.utilization, r:ms(w.reset), s:w.status, at:ms(w.at)} : null; }
// cct status 는 활성 라벨이 없을 때 none/invalid 를 그대로 출력한다. 서버와 같은 규칙으로 정규화한다.
function label0(v){ return (v===null||v===undefined||v===''||v==='none'||v==='invalid'||v==='-') ? '' : v; }
function toView(st){
  var v = {
    server: st.server || {},
    status: {
      wallet: (st.status&&st.status.wallet)||'-', mode:(st.status&&st.status.mode)||'-',
      accounts:(st.status&&st.status.accounts)||0, active:label0(st.status&&st.status.active),
      def:label0(st.status&&st.status['default']), sticky:(st.status&&st.status.sticky)||'-',
      claude:(st.status&&st.status.claude_version)||'-'
    },
    budget: st.budget || {},
    refreshing: !!st.refreshing,
    degraded: st.degraded || [],
    settings: st.settings || {},
    providers: st.providers || [],
    doctor: (st.doctor && st.doctor.items) || [],
    log: (st.log||[]).map(function(x){ return {at:ms(x.at), cmd:x.cmd, rc:x.rc, ms:x.ms, note:x.note, n:x.n, first:x.first && ms(x.first)}; }),
    accounts: (st.accounts||[]).map(function(a){
      var u = a.usage || null, w = (u && u.windows) || {};
      var hid = ((st.settings && st.settings.hidden) || []).indexOf(a.label) >= 0;
      return {
        label: a.label, token: !!a.has_token, isActive: !!a.active, isDefault: !!a['default'],
        plan: a.plan || null,
        hidden: hid && !a.active,   // 활성 계정은 숨겨 두었어도 카드를 보인다
        ok: !!(u && u.state === 'ok'),
        state: u ? u.state : null,
        probeAt: ms(a.usage_at), org: u ? u.org : null, src: u ? u.source : null,
        asking: (st.refreshing_labels || []).indexOf(a.label) >= 0,
        denied: (u && u.probe) ? u.probe.denied : null,
        w5: win(w['5h']), w7: win(w['7d']), wf: win(w['7d_oi']),
        check: a.check ? {res:a.check.result, at:ms(a.check.at)} : null
      };
    })
  };
  v.accounts = sortByCardOrder(v.accounts, v.settings.card_order);
  // 임계값은 서버 설정이 단일 출처 - 미터 색과 카드 배지가 같은 값을 쓴다.
  if(typeof v.settings.alert_warn === 'number') WARN_AT = v.settings.alert_warn;
  if(typeof v.settings.alert_crit === 'number') CRIT_AT = v.settings.alert_crit;
  // 미터 트랙의 임계 눈금도 같은 값을 따른다
  document.documentElement.style.setProperty('--warn-at', WARN_AT+'%');
  document.documentElement.style.setProperty('--crit-at', CRIT_AT+'%');
  return v;
}

// 받은 상태를 화면의 것으로 삼는다. 같은 서버가 더 늦게 만든 상태를 이미 보이고 있으면 버리고 false -
// 폴링, 밀어 준 답, 단추의 응답이 서로 앞질러 와도 옛 값이 새 값을 덮지 않는다.
function accept(st){
  if(RAW && RAW.server && st.server){
    var a = RAW.server.boot, b = st.server.boot;       // 서버를 띄운 때(자릿수가 같은 16진수). 앞서 떴던 서버의 늦은 답도 옛 답이다
    if(a === b ? RAW.seq > st.seq : a > b) return false;
  }
  RAW = st; S = toView(st);
  return true;
}

// 저장한 카드 순서에 있는 라벨을 그 순서로 앞에 두고, 나머지는 서버가 준 순서 그대로 뒤에 붙인다.
function sortByCardOrder(list, order){
  var pos = {};
  (order || []).forEach(function(l, i){ pos[l] = i; });
  return list.map(function(a, i){ return {a:a, i:i}; }).sort(function(x, y){
    var px = x.a.label in pos ? pos[x.a.label] : Infinity, py = y.a.label in pos ? pos[y.a.label] : Infinity;
    return px === py ? x.i - y.i : px - py;
  }).map(function(x){ return x.a; });
}

// 활성 계정을 맨 앞에 둔다. 화면에서만 옮기고 저장한 카드 순서(S.accounts)는 그대로다 -
// 전환할 때마다 저장 순서가 바뀌면 안 된다.
function activeFirst(list){
  return list.filter(function(a){ return a.isActive; }).concat(list.filter(function(a){ return !a.isActive; }));
}

// 병목 창 기준 점수: 정의된 모든 창(5h/7d/7f) 중 가장 높은 사용률.
function headroom(a){
  var u = -1;
  [a.w5, a.w7, a.wf].forEach(function(w){
    if(w && w.u!==null && w.u!==undefined && w.u>u) u = w.u;
  });
  return u;
}
// ── 렌더 조각 ─────────────────────────────────────────────────────
// 사용률 임계값 3색: 65 미만 여유, 65~89 주의, 90 이상 위험.
function fillClass(p, w){ if(w && w.s==='rejected') return 'c'; if(p>=CRIT_AT) return 'c'; if(p>=WARN_AT) return 'w'; return ''; }
function statusNote(s){ return (s && s!=='allowed') ? s.replace('allowed_','') : ''; }

var WIN7F = '7일 프리미엄 (7f)';   // 카드의 7f 와 상세의 타일이 같은 창임을 알 수 있게 한 이름만 쓴다
// 미터 한 줄: [창][사용률][바][리셋까지 남은 시간 · 정확한 리셋 시각].
// 모든 카드가 같은 좌표에 같은 정보를 놓는다. 창 상태(allowed_warning/rejected)는
// 리셋 시각을 덮어쓰지 않고 창 이름·사용률의 색과 카드 배지, 툴팁으로 알린다.
// id 를 주면 모션 키가 붙어 값이 바뀔 때 바가 늘고 숫자가 센다.
function metric(key, w, withDate, id){
  if(!w || w.u===null || w.u===undefined){
    return naMetric(key, w ? '확인 불가' : '미지원', false);
  }
  var p = Math.min(100, Math.max(0, Math.round(w.u*100)));
  var note = statusNote(w.s);
  var sev = w.s==='rejected' ? ' bad' : (note ? ' warn' : '');
  var right = w.r ? resetText(w.r, withDate) : '초기화 -';
  var title = (key==='7f' ? WIN7F : key) + ' ' + p + '%' + (note ? ', 창 상태 ' + w.s : '')
    + ', ' + (w.r ? '초기화 ' + clock(w.r, true) : '초기화 정보 없음');
  var mk = id ? ' data-nk="'+esc(id)+'" data-nv="'+p+'" data-nf="pct"' : '';
  var bk = id ? ' data-bk="'+esc(id)+'"' : '';
  return '<div class="m" title="'+esc(title)+'"><span class="mk'+sev+'">'+key+'</span><span class="mv'+sev+'"'+mk+'>'+p+'%</span>'
       + '<span class="track"><i class="'+fillClass(p,w)+'"'+bk+' style="width:'+p+'%"></i></span>'
       + '<span class="mr">'+esc(right)+'</span></div>';
}
// 데이터가 없는 창은 가짜 숫자 대신 사유를 적는다.
function naMetric(key, why, flag){
  return '<div class="m"'+(key==='7f' ? ' title="'+WIN7F+'"' : '')+'><span class="mk">'+key+'</span><span class="mv na">-</span>'
       + '<span class="track na"></span><span class="mr'+(flag?' flag':'')+'">'+esc(why)+'</span></div>';
}

// ── 스파크라인 - /api/history 시리즈를 카드 폭 SVG 로 그린다 ─────────
// 텍스트 노드 없이 숫자 좌표만 쓴다(esc 규율). null 구간은 선을 끊는다.
function sparkPath(pts, idx, x0, span){
  var d = '', pen = false;
  for(var i=0;i<pts.length;i++){
    var u = pts[i][idx];
    if(u===null || u===undefined){ pen = false; continue; }
    var x = (pts[i][0]-x0)/span*240, y = 2+(1-Math.max(0,Math.min(1,u)))*30;
    d += (pen?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)+' ';
    pen = true;
  }
  return d ? d.trim() : '';
}
function sparkline(label){
  var pts = HIST && HIST[label];
  if(!pts || !pts.length) return '';          // 히스토리 없는 카드는 영역 자체를 만들지 않는다
  var span = HIST_HOURS*3600, x0 = Date.now()/1000 - span;
  var d5 = sparkPath(pts, 1, x0, span), d7 = sparkPath(pts, 2, x0, span);
  if(!d5 && !d7) return '';
  var yw = (2+(1-WARN_AT/100)*30).toFixed(1), yc = (2+(1-CRIT_AT/100)*30).toFixed(1);
  var rng = HIST_HOURS>=168 ? '7d' : HIST_HOURS+'h';
  return '<div class="spark" title="'+esc('최근 '+rng+' 사용률 - 하늘 7d, 연보라 5h, 가로선 임계값 '+WARN_AT+'/'+CRIT_AT+'%')+'">'
    + '<svg viewBox="0 0 240 34" preserveAspectRatio="none" aria-hidden="true" data-sk="a:'+esc(label)+'" data-sig="'+esc(rng+'|'+pts.length+'|'+pts[pts.length-1].join(','))+'">'
    + '<line class="gc" x1="0" y1="'+yc+'" x2="240" y2="'+yc+'"/>'
    + '<line class="gw" x1="0" y1="'+yw+'" x2="240" y2="'+yw+'"/>'
    + (d5 ? '<path class="sp5" d="'+d5+'"/>' : '')
    + (d7 ? '<path class="sp7" d="'+d7+'"/>' : '')
    + '</svg></div>';
}

// ── 렌더 ──────────────────────────────────────────────────────────
function renderTop(){
  var sv = S.server||{}, b = S.budget||{};
  el('conn').innerHTML = '<i class="dot '+(sv.fake?'fake':'live')+'"></i><span>'+(sv.fake?'픽스처 모드':'실계정 연결')
    + '</span>';
  // 실패한 조회도 시각(probeAt)은 남는다 - 값을 실제로 받은 시각만 "마지막 갱신"으로 보인다
  var probed = S.accounts.filter(function(a){ return a.ok && a.probeAt; }).map(function(a){ return a.probeAt; });
  var last = probed.length ? Math.max.apply(null, probed) : null;
  var n = S.accounts.filter(function(a){ return a.token; }).length;
  var perDay = b.auto_min ? Math.round(n * (24*60/b.auto_min)) : 0;
  el('tmeta').innerHTML = '<span class="item">마지막 갱신 <b>'+(last ? ago(last)+' '+clock(last,false) : '없음')+'</b></span>';
  el('probe-info').innerHTML = '오늘 프로브 <b>'+((b.usage_probes||0)+(b.check_probes||0))+'회, '+(b.est_tokens||0)+' tok</b> - '
    + (b.auto_min ? '자동 갱신 '+b.auto_min+'분'+(perDay ? ' <b>하루 '+perDay+'회</b>' : ' <b>대상 없음</b>') : '자동 갱신 <b>끔</b>');
  var sel = el('sel-auto'); if(String(b.auto_min) !== sel.value) sel.value = String(b.auto_min===undefined?0:b.auto_min);
  var rb = el('btn-refresh');
  rb.disabled = !!S.refreshing;
  rb.innerHTML = S.refreshing ? '<span class="spin"></span> 갱신 중' : '전체 갱신';
  el('cards-hint').innerHTML = '<code>cct usage --all</code> - 사용률 '+WARN_AT+'% 이상 ▲ 주의, '+CRIT_AT+'% 이상 ■ 위험';
}

// 진단(cct doctor) - 문제가 있을 때만 한 줄로 보이고, 펼치면 전체 결과와 cct status 요약이 나온다.
// 결과를 못 받은 것도 문제로 본다. 정상이면 줄 자체가 없다.
function diagLine(d){
  if(!d.length) return '<span class="badge bad">진단 실패</span><span class="dl-msg">cct doctor 결과를 받지 못했습니다</span>';
  var probs = d.filter(function(x){ return x.lv!=='PASS'; });
  if(!probs.length) return '';
  var bad = probs.filter(function(x){ return x.lv!=='WARN'; }), first = bad[0] || probs[0], nW = probs.length-bad.length;
  return (bad.length ? '<span class="badge bad">진단 실패 '+bad.length+'</span>' : '')
    + (nW ? '<span class="badge warn">진단 경고 '+nW+'</span>' : '')
    + '<span class="dl-msg">'+esc(first.msg)+(probs.length>1 ? ' 외 '+(probs.length-1)+'건' : '')+'</span>';
}

function checkWord(a){
  if(!a.check) return ['', '미확인'];
  return a.check.res==='valid' ? ['ok','유효'] : a.check.res==='invalid' ? ['bad','무효'] : ['warn','토큰 없음'];
}
// 토큰이 거부된 응답(401, token_invalid)만 무효다. 403 은 모델별 권한일 수 있고, 과부하나 연결 실패는 토큰 탓이 아니다.
// 조회 실패·토큰 무효 이름. 카드 배지와 숨긴 계정 줄이 같이 쓴다. 없으면 ''.
function failWord(a){
  if(!a.token) return '';
  if(a.state==='token_invalid') return '토큰 무효';
  if(a.state==='no_response') return '조회 실패';
  if(a.state==='parse_error') return '해석 실패';
  // 점검에서 무효였어도 그 뒤 조회가 성공했으면 지난 일이다
  if(a.check && a.check.res==='invalid' && !(a.ok && a.probeAt > a.check.at)) return '토큰 무효';
  return '';
}
function cardMenu(a){
  var dis = a.token ? '' : ' disabled';
  return '<details class="menu"><summary class="btn sm icon" title="계정 메뉴" aria-label="계정 메뉴" role="button">&#8943;</summary>'
    + '<div class="pop">'
    + '<button class="mi" type="button" data-act="check" data-l="'+esc(a.label)+'"'+dis+'>토큰 점검 <span class="mono">cct check</span></button>'
    + '<button class="mi" type="button" data-act="copy" data-l="'+esc(a.label)+'">명령 복사 <span class="mono">cct '+esc(a.label)+'</span></button>'
    + '<div class="sep write-only"></div>'
    + '<button class="mi write-only" type="button" data-act="rename" data-l="'+esc(a.label)+'">이름 변경</button>'
    + (a.isActive ? '' : '<button class="mi write-only" type="button" data-act="hide" data-l="'+esc(a.label)+'">카드 숨기기 <span class="mono">지갑 유지</span></button>')
    + '<button class="mi danger write-only" type="button" data-act="rm" data-l="'+esc(a.label)+'">계정 삭제</button>'
    + '</div></details>';
}
// 프로브 결과에 창이 하나라도 있는가. 5h 만 보면 안 된다 - 주간 차단 뒤 5h 창이 끝나면
// API 가 5h 를 빼고 7d 만 준다(2026-11-01 실측). 그때 7d 100%·차단이 "미확인"에 묻혔다.
function hasWin(a){ return !!(a.w5 || a.w7 || a.wf); }
// 카드의 "확인" 시각보다 먼저 잰 창은 따로 적는다. 프록시 헤더에는 7f 가 없어서 5h 와 7d 만 새로울 수 있다.
function oldWins(a){
  return [['5h',a.w5], ['7d',a.w7], ['7f',a.wf]].map(function(p){
    var w = p[1];
    if(!w || a.denied && p[0]==='7f' || w.at && w.at >= a.probeAt) return '';
    if(!w.at && !(p[0]==='7f' && a.src)) return '';           // 창마다 시각을 적기 전의 기록 - 카드의 시각과 같다
    return '<span class="mi">'+p[0]+' 값 '+(w.at ? agoTag(w.at) : '<b>시각 모름</b>')+'</span>';
  }).join('');
}
// noActive: 활성 계정이 없는 상태 - 그때는 기본 계정으로 실행된다
function accountCard(a, dups, noActive){
  var fail = failWord(a);
  var top = headroom(a);
  var sw = SWT && SWT.label === a.label ? SWT : null, moving = sw && sw.phase !== 'fail';
  var cls = 'acct t c2' + (a.isActive?' is-active':'') + (moving?' is-pending':'');
  var badges = moving ? '<span class="badge acc" role="status"><span class="spin"></span>'+(sw.phase==='wait' ? '앞 작업 뒤 전환' : sw.slow ? '아직 응답 없음, 계속 확인 중' : '전환 중')+'</span>' : '';
  if(a.asking) badges += '<span class="badge"><span class="spin" aria-hidden="true"></span>조회 중</span>';
  if(a.isActive) badges += '<span class="badge on">활성</span>';
  if(a.isDefault) badges += '<span class="badge">'+(noActive ? '활성 없음, 기본으로 실행' : '기본')+'</span>';
  if(a.plan && a.plan.name) badges += '<span class="badge plan" title="'+esc(a.plan.auto
      ? '자동 판정: 최근 조회에 '+(a.plan.window==='7d' ? '5h 창이 없습니다 (주간 한도만).' : '5h 창이 있습니다.')+' 상세에서 월 구독료를 입력하면 그 값을 씁니다.'
      : '월 구독료 설정 기준')+'">'+esc(a.plan.name)+(a.plan.auto ? '' : ' ✓')+'</span>';
  var rej = [['5h',a.w5],['7d',a.w7],['7f',a.wf]].filter(function(p){ return p[1] && p[1].s==='rejected'; })
                                                 .map(function(p){ return p[0]; });
  if(!a.token) badges += '<span class="badge">미등록</span>';
  else if(a.state==='token_invalid' || a.state==='no_response' || a.state==='parse_error') badges += '<span class="badge bad">'+fail+'</span>';
  else if(!a.probeAt || !hasWin(a)) badges += '<span class="badge">미확인</span>';
  else if(rej.length) badges += '<span class="badge bad">'+rej.join('/')+' 차단</span>';
  else if(top>=CRIT_AT/100) badges += '<span class="badge bad">'+pct(top)+' 소진</span>';
  else if(top>=WARN_AT/100) badges += '<span class="badge warn">'+pct(top)+' 사용</span>';
  if(fail==='토큰 무효' && a.state!=='token_invalid') badges += '<span class="badge bad">토큰 무효</span>';   // 차단·소진 배지를 가리지 않게 따로 붙인다
  var k = fpKey(a);
  if(k && dups[k].length>1){
    var others = dups[k].filter(function(l){ return l!==a.label; });
    badges += '<span class="badge warn" title="org, 7d_reset 값이 같으면 같은 계정입니다.">중복 '+esc(others.join(','))+'</span>';
  }

  var body, note = '';
  if(!a.token){
    body = naMetric('5h','미등록') + naMetric('7d','미등록') + naMetric('7f','미등록');
    note = '<div class="ac-note">지갑에 토큰이 없습니다. 편집 모드에서 등록하거나 터미널에서 실행하세요: <code>cct add '+esc(a.label)+'</code></div>';
  } else if(a.state==='no_response'){
    body = naMetric('5h','응답 실패') + naMetric('7d','응답 실패') + naMetric('7f','응답 실패');
    note = '<div class="ac-note bad">프로브 응답 실패'+(a.denied ? '('+esc(a.denied)+')' : '')+' - 사용률을 조회하지 못했습니다. 잠시 뒤 다시 갱신하세요. 계속 실패하면 토큰을 점검하세요.</div>';
  } else if(a.state==='token_invalid'){
    body = naMetric('5h','토큰 무효') + naMetric('7d','토큰 무효') + naMetric('7f','토큰 무효');
    note = '<div class="ac-note bad">토큰이 거부됐습니다(401). 재발급 후 <code>cct add '+esc(a.label)+'</code> 로 교체하세요. 그 전까지 전체 갱신은 이 계정을 건너뜁니다. 이 카드의 갱신을 누르면 다시 묻습니다.</div>';
  } else if(a.state==='parse_error'){
    body = naMetric('5h','해석 실패') + naMetric('7d','해석 실패') + naMetric('7f','해석 실패');
    note = '<div class="ac-note bad">usage 출력 해석 실패 - 서버 로그를 확인하세요.</div>';
  } else if(!hasWin(a)){
    body = naMetric('5h','미확인') + naMetric('7d','미확인') + naMetric('7f','미확인');
    note = '<div class="ac-note">아직 프로브하지 않았습니다. 갱신을 누르면 <code>cct usage</code> 를 실행합니다.</div>';
  } else {
    // 5h 가 빠진 건 미지원이 아니라 지금 열린 창이 없다는 뜻이다
    body = (a.w5 ? metric('5h', a.w5, false, 'a:'+a.label+':5h')
                 : naMetric('5h', a.plan && a.plan.window==='7d' ? '해당 없음 (주간 한도만)' : '창 없음', false))
         + metric('7d', a.w7, true, 'a:'+a.label+':7d');
    body += a.denied ? naMetric('7f', '프로브 거부 '+a.denied, true) : metric('7f', a.wf, true, 'a:'+a.label+':7f');
  }

  if(sw && sw.phase === 'fail') note += '<div class="ac-note bad" role="alert">'
    + (sw.unsure ? '전환됐는지 확인하지 못했습니다' : a.isActive ? '활성 계정은 바뀌었지만 전환 중 문제가 있었습니다' : '전환에 실패해 활성 계정은 그대로입니다')
    + ': '+esc(sw.msg)+'</div>';
  var probeTxt = a.probeAt ? agoTag(a.probeAt) : (a.token ? '<b>미확인</b>' : '<b>-</b>');
  var meta = '<div class="ac-meta"><span class="mi">조회 '+probeTxt+'</span>'+(hasWin(a) ? oldWins(a) : '')+'</div>';
  var dis = a.token ? '' : ' disabled';
  // sticky 활성 카드라도 전역 계정(429 폴백으로 옮겨 갔을 수 있다)이 다르면 전환 버튼을 낸다
  var force = a.isActive && !(PX && PX.installed && PX.epoch && PX.label && PX.label !== a.label);
  var act = '<div class="ac-act">'
    + (force
        ? '<button class="btn sm" data-act="fb-force" data-l="'+esc(a.label)+'" data-needs-write'+(writeOn() ? '' : ' disabled')+' title="실행 중인 세션을 이 계정으로 옮깁니다 (편집 모드)">강제 전환</button>'
        : '<button class="btn sm link-accent" data-act="use" data-l="'+esc(a.label)+'"'+(moving ? ' disabled' : dis)+'>'+(moving ? '전환 중' : '이 계정으로 전환')+'</button>')
    + '<button class="btn sm" data-act="usage" data-l="'+esc(a.label)+'"'+dis+' title="cct usage - 실제 호출로 프로브하므로 사용량을 소비합니다.">갱신</button>'
    + (force ? '<span class="hint write-hint">강제 전환은 편집 모드에서 쓸 수 있습니다.</span>' : '')
    + '</div>';
  return '<article class="'+cls+'" data-l="'+esc(a.label)+'" title="눌러서 '+esc(a.label)+' 상세 보기"><div class="ac-head">'
    + (a.isActive ? '' : '<button class="drag-h write-only" type="button" data-drag data-l="'+esc(a.label)+'" title="끌어서 순서 바꾸기 (Alt+화살표)" aria-label="'+esc(a.label)+' 카드 순서 옮기기 (Alt+화살표)">&#10303;</button>')
    + provLogo('claude')+'<a class="lbl" href="#/account/'+esc(a.label)+'" title="'+esc(a.label)+' 상세">'+esc(a.label)+'</a>'
    + '<span class="ac-badges">'+badges+'</span>'+cardMenu(a)+'</div>'
    + '<div class="ac-metrics">'+body+'</div>'+cardSplit(a)+sparkline(a.label)+note+meta+act+'</article>';
}
function addCard(){
  return '<article class="acct t c2 add"><div class="ac-head"><span class="lbl">새 계정</span>'
    + '<span class="ac-badges"><span class="badge">cct add</span></span></div>'
    + '<form id="form-add">'
    + '<input id="add-label" type="text" placeholder="라벨 (a-z0-9_)" autocomplete="off" required>'
    + '<input id="add-token" type="password" placeholder="setup-token (화면과 로그 미표시)" autocomplete="off" required>'
    + '<label class="swlabel"><input type="checkbox" id="add-ow"><span class="note">기존 라벨 덮어쓰기</span></label>'
    + '<div class="row"><button class="btn link-accent" type="submit">등록</button>'
    + '<span class="note">토큰은 stdin 으로만 전달하고 지갑 mode 600 을 유지합니다.</span></div>'
    + '</form></article>';
}
function renderCards(){
  if(detOpen()){ MAIN_OLD = true; return; }   // 상세를 보는 동안 가려진 카드는 돌아올 때 한 번만 그린다
  if(DRAG){ SKIPPED = true; return; }   // 끄는 중에는 카드를 다시 그리지 않는다(놓을 때 저장 응답으로 그린다)
  var host = el('cards');
  if(!S.accounts.length){
    host._list = null;
    if(S.degraded.indexOf('계정 목록') >= 0){
      host.innerHTML = '<div class="empty t c6"><b>계정 목록 읽기 실패</b><span><code>cct ls</code> 가 끝나지 않았습니다. 곧 다시 읽습니다.</span></div>';
      return;
    }
    host.innerHTML = '<div class="empty t c6"><b>등록된 계정이 없습니다</b>'
      + '<span>터미널에서 <code>cct add &lt;라벨&gt;</code> 로 setup-token 을 등록하면 여기에 카드가 생깁니다.</span></div>' + addCard();
    return;
  }
  var dups = dupMap(), noActive = !S.accounts.some(function(a){ return a.isActive; });
  var shown = activeFirst(S.accounts.filter(function(a){ return !a.hidden; }));
  var hidden = S.accounts.filter(function(a){ return a.hidden; });
  var strip = host.querySelector && host.querySelector('.hidden-strip');
  var open = !!(strip && strip.open);   // 주기 재렌더에도 펼친 상태를 유지한다
  var parts = shown.map(function(a){ return [a.label, accountCard(a, dups, noActive)]; }).concat([['+', addCard()]]);
  if(hidden.length) parts.push(['-', hiddenStrip(hidden, false)]);
  patchList(host, parts);
  if(open){ strip = host.querySelector('.hidden-strip'); if(strip) strip.open = true; }
  tickAgo(); syncWrite(host); motion();
}
// 숨긴 계정은 카드 대신 접힌 줄 하나로 남긴다. 되살리기는 편집 모드에서만 한다.
function hiddenStrip(list, open){
  if(!list.length) return '';
  var words = {};   // 접힌 줄에서도 실패를 종류별로 알 수 있게 한다
  list.forEach(function(a){ var f = failWord(a); if(f) words[f] = (words[f] || 0) + 1; });
  return '<details class="hidden-strip t c6"'+(open ? ' open' : '')+'><summary>숨긴 계정 '+list.length+'개'+Object.keys(words).map(function(f){ return ' <span class="badge bad">'+f+' '+words[f]+'</span>'; }).join('')+'</summary><ul>'
    + list.map(function(a){
        var fail = failWord(a);
        return '<li><a class="mono" href="#/account/'+esc(a.label)+'">'+esc(a.label)+'</a>'
          + (fail ? '<span class="badge bad">'+fail+'</span>' : '')
          + '<button class="btn sm ghost" type="button" data-act="unhide" data-l="'+esc(a.label)+'" data-needs-write'+(writeOn() ? '' : ' disabled')+'>다시 보이기</button></li>';
      }).join('')
    + '</ul><p class="hint write-hint">편집 모드에서 다시 보이게 할 수 있습니다 (⋯ → 편집 모드).</p></details>';
}

// ── 프로바이더(GPT·Grok·agy) - OAuth 온보딩 카드 + 사용률 미터 ───────────
// 사용량 조회는 메타데이터 GET 이라 소비 0. 로고는 인라인 SVG(외부 리소스 없음).
var PROV_LOGOS = {
  claude: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M4.709 15.955l4.72-2.647.08-.23-.08-.128H9.2l-.79-.048-2.698-.073-2.339-.097-2.266-.122-.571-.121L0 11.784l.055-.352.48-.321.686.06 1.52.103 2.278.158 1.652.097 2.449.255h.389l.055-.157-.134-.098-.103-.097-2.358-1.596-2.552-1.688-1.336-.972-.724-.491-.364-.462-.158-1.008.656-.722.881.06.225.061.893.686 1.908 1.476 2.491 1.833.365.304.145-.103.019-.073-.164-.274-1.355-2.446-1.446-2.49-.644-1.032-.17-.619a2.97 2.97 0 01-.104-.729L6.283.134 6.696 0l.996.134.42.364.62 1.414 1.002 2.229 1.555 3.03.456.898.243.832.091.255h.158V9.01l.128-1.706.237-2.095.23-2.695.08-.76.376-.91.747-.492.583.28.48.685-.067.444-.286 1.851-.559 2.903-.364 1.942h.212l.243-.242.985-1.306 1.652-2.064.73-.82.85-.904.547-.431h1.033l.76 1.129-.34 1.166-1.064 1.347-.881 1.142-1.264 1.7-.79 1.36.073.11.188-.02 2.856-.606 1.543-.28 1.841-.315.833.388.091.395-.328.807-1.969.486-2.309.462-3.439.813-.042.03.049.061 1.549.146.662.036h1.622l3.02.225.79.522.474.638-.079.485-1.215.62-1.64-.389-3.829-.91-1.312-.329h-.182v.11l1.093 1.068 2.006 1.81 2.509 2.33.127.578-.322.455-.34-.049-2.205-1.657-.851-.747-1.926-1.62h-.128v.17l.444.649 2.345 3.521.122 1.08-.17.353-.608.213-.668-.122-1.374-1.925-1.415-2.167-1.143-1.943-.14.08-.674 7.254-.316.37-.729.28-.607-.461-.322-.747.322-1.476.389-1.924.315-1.53.286-1.9.17-.632-.012-.042-.14.018-1.434 1.967-2.18 2.945-1.726 1.845-.414.164-.717-.37.067-.662.401-.589 2.388-3.036 1.44-1.882.93-1.086-.006-.158h-.055L4.132 18.56l-1.13.146-.487-.456.061-.746.231-.243 1.908-1.312-.006.006z"/></svg>',
  openai: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M22.2819 9.8211a5.9847 5.9847 0 0 0-.5157-4.9108 6.0462 6.0462 0 0 0-6.5098-2.9A6.0651 6.0651 0 0 0 4.9807 4.1818a5.9847 5.9847 0 0 0-3.9977 2.9 6.0462 6.0462 0 0 0 .7427 7.0966 5.98 5.98 0 0 0 .511 4.9107 6.051 6.051 0 0 0 6.5146 2.9001A5.9847 5.9847 0 0 0 13.2599 24a6.0557 6.0557 0 0 0 5.7718-4.2058 5.9894 5.9894 0 0 0 3.9977-2.9001 6.0557 6.0557 0 0 0-.7475-7.0729zm-9.022 12.6081a4.4755 4.4755 0 0 1-2.8764-1.0408l.1419-.0804 4.7783-2.7582a.7948.7948 0 0 0 .3927-.6813v-6.7369l2.02 1.1686a.071.071 0 0 1 .038.052v5.5826a4.504 4.504 0 0 1-4.4945 4.4944zm-9.6607-4.1254a4.4708 4.4708 0 0 1-.5346-3.0137l.142.0852 4.783 2.7582a.7712.7712 0 0 0 .7806 0l5.8428-3.3685v2.3324a.0804.0804 0 0 1-.0332.0615L9.74 19.9502a4.4992 4.4992 0 0 1-6.1408-1.6464zM2.3408 7.8956a4.485 4.485 0 0 1 2.3655-1.9728V11.6a.7664.7664 0 0 0 .3879.6765l5.8144 3.3543-2.0201 1.1685a.0757.0757 0 0 1-.071 0l-4.8303-2.7865A4.504 4.504 0 0 1 2.3408 7.8956zm16.5963 3.8558L13.1038 8.364 15.1192 7.2a.0757.0757 0 0 1 .071 0l4.8303 2.7913a4.4944 4.4944 0 0 1-.6765 8.1042v-5.6772a.79.79 0 0 0-.407-.667zm2.0107-3.0231l-.142-.0852-4.7735-2.7818a.7759.7759 0 0 0-.7854 0L9.409 9.2297V6.8974a.0662.0662 0 0 1 .0284-.0615l4.8303-2.7866a4.4992 4.4992 0 0 1 6.6802 4.66zM8.3065 12.863l-2.02-1.1638a.0804.0804 0 0 1-.038-.0567V6.0742a4.4992 4.4992 0 0 1 7.3757-3.4537l-.142.0805L8.704 5.459a.7948.7948 0 0 0-.3927.6813zm1.0976-2.3654l2.602-1.4998 2.6069 1.4998v2.9994l-2.5974 1.4997-2.6067-1.4997z"/></svg>',
  xai: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="m3.005 8.858 8.783 12.544h3.904L6.908 8.858zM6.905 15.825 3 21.402h3.907l1.951-2.788zM16.585 2l-6.75 9.64 1.953 2.79L20.492 2zM17.292 7.965v13.437h3.2V3.395z"/></svg>',
  agy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" aria-hidden="true"><path d="M3.5 20C7.5 18 8.5 4 12 4s4.5 14 8.5 16"/></svg>'
};
var PROV_STALE_MS = 15*M;      // usage_at 이 이보다 오래되면 자동 재조회
function provWin(w){
  if(!w || w.used_pct===null || w.used_pct===undefined) return null;
  return {u: w.used_pct/100, r: ms(w.reset_at), s: null};
}
// 칸 id(openai, openai-2 …)와 사양 종류(kind)는 다르다. 화면 모양은 종류로 가른다.
function provKind(p){ return p.kind || p.id; }
function provLogo(id){ return '<span class="plogo p-'+esc(id)+'">'+(PROV_LOGOS[id]||'')+'</span>'; }
function provJoinCard(p){
  var body;
  if(p.login_pending){
    body = '<span class="hint">브라우저에서 로그인을 진행 중입니다. 완료하면 이 카드에 사용률을 표시합니다.</span>'
      + '<form class="prov-code" data-p="'+esc(p.id)+'">'
      + '<input type="text" placeholder="화면에 코드가 나오면 붙여넣기" autocomplete="off">'
      + '<button class="btn sm" type="submit">확인</button></form>'
      + '<button class="btn sm ghost" data-act="prov-login" data-p="'+esc(p.id)+'">다시 시도</button>'
      + '<button class="btn sm ghost" data-act="prov-cancel" data-p="'+esc(p.id)+'">취소</button>';
  } else {
    body = '<button class="btn accent" data-act="prov-login" data-p="'+esc(p.id)+'">'+esc(p.name)+' 계정 연결</button>';
  }
  return '<article class="acct prov t c2"><div class="prov-join">'
    + provLogo(provKind(p))
    + '<span class="pname">'+esc(p.name)+'</span><span class="pvendor">'+esc(p.vendor)+'</span>'
    + body
    + (p.login_error ? '<span class="perr">'+esc(p.login_error)+'</span>' : '')
    + '<span class="pnote">브라우저 OAuth 로그인입니다. 토큰은 이 기기(mode 600)에만 저장합니다. 비공식 조회라 정책 변경 시 끊길 수 있습니다.</span>'
    + '</div></article>';
}
// agy 칸 - 로컬 CLI 가 준 두 묶음(5h·7d)을 보인다. OAuth 연결·해제가 없다.
function agyMetric(p, g, key, withDate){
  var w = (g.windows||{})[key], v = provWin(w);
  return v ? metric(key, v, withDate, 'p:'+p.id+':'+g.id+':'+key) : naMetric(key, w ? '확인 불가' : '미지원', false);
}
function agyCard(p){
  var err = p.usage_error || null, groups = (p.usage && p.usage.groups) || [];
  var label = err ? ({agy_missing:'미설치', agy_login:'로그인 필요', agy_timeout:'시간 초과', agy_format:'형식 오류'}[err.code] || '조회 실패') : '';
  var badges = p.refreshing ? '<span class="badge"><span class="spin" aria-hidden="true"></span>조회 중</span>' : '';
  if(err) badges += '<span class="badge '+(err.code==='agy_missing' ? '' : err.code==='agy_login' ? 'warn' : 'bad')+'">'+label+'</span>';
  var note = '';
  if(err){
    note = esc(err.message||'')
      + (err.code==='agy_login' ? '<br>맥 화면의 터미널에서 <code>agy login</code> 을 실행하세요. SSH 접속에서 한 로그인은 서버에 안 보일 수 있습니다.' : '')
      + (groups.length ? '<br>아래는 마지막 정상 값입니다 ('+clock(ms(p.usage_at), true)+').' : '');
    note = '<div class="ac-note'+(err.code==='agy_missing' || err.code==='agy_login' ? '' : ' bad')+'">'+note+'</div>';
  }
  var body = groups.map(function(g){
    return '<h3 class="mg">'+esc(g.name)+'</h3>' + agyMetric(p, g, '5h', false) + agyMetric(p, g, '7d', true);
  }).join('');
  if(!groups.length) body = naMetric('5h', label || '미확인', !!err) + naMetric('7d', label || '미확인', !!err);
  return '<article class="acct prov t c2"><div class="ac-head">'+provLogo('agy')
    + '<a class="lbl" href="#/provider/'+encodeURIComponent(p.id)+'" title="프로젝트별, 모델별 사용량 보기">'+esc(p.name)+'</a><span class="ac-badges">'+badges+'</span></div>'
    + note + '<div class="ac-metrics'+(err && groups.length ? ' old' : '')+'">'+body+'</div>'
    + '<div class="ac-meta"><span class="mi">'+(err ? '마지막 정상' : '조회')+' '+(p.usage_at?agoTag(ms(p.usage_at)):'<b>미확인</b>')+'</span>'
    + (err && err.at ? '<span class="mi">실패 '+agoTag(ms(err.at))+'</span>' : '') + pcCardLine(p.id) + '</div>'
    + '<div class="ac-act"><button class="btn sm" data-act="prov-refresh" data-p="'+esc(p.id)+'" title="로컬에서 agy usage 를 실행합니다. 몇 초 걸리며 사용량을 소비하지 않습니다."'+(p.refreshing ? ' disabled' : '')+'>갱신</button></div></article>';
}
function provCard(p){
  if(provKind(p)==='agy') return agyCard(p);
  if(!p.connected) return provJoinCard(p);
  var u = p.usage || null, w = (u && u.windows) || {};
  var badges = '';
  if(p.refreshing) badges += '<span class="badge"><span class="spin" aria-hidden="true"></span>조회 중</span>';
  if(u && u.plan) badges += '<span class="badge acc">'+esc(u.plan)+'</span>';
  if(p.usage_error) badges += '<span class="badge bad" title="'+esc(p.usage_error.message||'')+'">조회 실패</span>';
  var body, gpt = provKind(p)==='openai';
  if(gpt){
    var others = Object.keys(w).filter(function(k){ return k!=='5h' && k!=='7d'; });   // 처음 보는 길이의 창도 그 이름으로 보인다
    body = others.map(function(k){ return metric(esc(k), provWin(w[k]), true, 'p:'+p.id+':'+k); }).join('');
    if(w['7d'] || !others.length) body = metric('7d', provWin(w['7d']), true, 'p:'+p.id+':7d') + body;
    if(w['5h'] || !others.length) body = (w['5h'] || !w['7d'] ? metric('5h', provWin(w['5h']), false, 'p:'+p.id+':5h')
                                                              : naMetric('5h', '해당 없음 (주간 한도만)', false)) + body;
  } else {
    body = metric('wk', provWin(w['weekly']), true, 'p:'+p.id+':wk');
    if(u && u.products && u.products.length){
      body += '<div class="ac-note">'+u.products.map(function(x){
        return esc(x.name)+' '+esc(String(x.used_pct))+'%'; }).join(', ')+'</div>';
    }
  }
  if(!u && !p.usage_error) body = naMetric(gpt?'5h':'wk', '미확인', false);
  if(p.usage_error && !u) body = naMetric(gpt?'5h':'wk', '조회 실패', true);
  var meta = '<div class="ac-meta">'
    + '<span class="mi">조회 '+(p.usage_at?agoTag(ms(p.usage_at)):'<b>미확인</b>')+'</span>'
    + (p.email ? '<span class="mi">계정 <b>'+esc(p.email)+'</b></span>' : '')
    + (gpt ? pcCardLine(p.id) : '') + '</div>';
  var act = '<div class="ac-act">'
    + '<button class="btn sm" data-act="prov-refresh" data-p="'+esc(p.id)+'" title="메타데이터만 조회합니다. 사용량을 소비하지 않습니다."'+(p.refreshing ? ' disabled' : '')+'>갱신</button></div>';
  var menu = '<details class="menu"><summary class="btn sm icon" title="프로바이더 메뉴" aria-label="프로바이더 메뉴" role="button">&#8943;</summary><div class="pop">'
    + '<button class="mi danger" type="button" data-act="prov-logout" data-p="'+esc(p.id)+'" data-n="'+esc(p.name)+'">연결 해제</button></div></details>';
  return '<article class="acct prov t c2"'+(gpt ? ' data-p="'+esc(p.id)+'"' : '')+'><div class="ac-head">'+provLogo(provKind(p))
    + (gpt ? '<a class="lbl" href="#/provider/'+esc(p.id)+'" title="'+esc(p.name)+' 상세">'+esc(p.name)+'</a>' : '<span class="lbl">'+esc(p.name)+'</span>')
    + '<span class="ac-badges">'+badges+'</span>'+menu+'</div>'
    + '<div class="ac-metrics">'+body+'</div>'+meta+act+'</article>';
}
var PROV_SKIPPED = false;
function renderProviders(){
  var host = el('providers');
  if(!host) return;
  PROV_SKIPPED = !!host.querySelector('details[open]');   // 더보기 메뉴를 연 동안엔 미루고, 닫으면 그린다
  if(PROV_SKIPPED) return;
  var P = S.providers || [];
  setHtml(host, P.length ? P.map(provCard).join('')
    : '<div class="empty t c6"><b>프로바이더 추적이 꺼져 있습니다</b><span>서버를 --no-providers 없이 실행하면 GPT, Grok, Antigravity 카드가 보입니다.</span></div>');
  var rest = P.length && PC_SUMS && PC_SUMS.totals[PC_UNKNOWN];
  // 최근 7일에 없어도 더 긴 기간에는 있을 수 있어 길은 늘 남긴다
  setHtml(el('prov-rest'), rest && PC_SUMS.sources.openai.since ? '<a href="#/provider/'+PC_UNKNOWN+'">GPT (계정 모름)</a> 최근 '+PC_CARD_DAYS+'일 요청 '+rest.requests.toLocaleString('en-US')+'건'+(rest.requests ? ' - API 환산 '+pcBrief(rest, PC_SUMS.sources.openai) : '') : '');
}
var provPoll = null;
function startProvPoll(){
  // 로그인 콜백은 서버가 받으므로, 완료를 상태 폴링으로 감지한다(최대 2분).
  var ticks = 0;
  clearInterval(provPoll);
  provPoll = setInterval(function(){
    ticks++;
    var pending = S && S.providers.some(function(p){ return p.login_pending; });
    var joined = S && S.providers.every(function(p){ return !p.login_pending; });
    if(ticks>40 || (!pending && joined && ticks>1)){ clearInterval(provPoll); provPoll=null; }
    if(!busy) load(true).catch(function(){});
  }, 3e3);
}
// agy 조회는 서버가 뒤에서 돌린다 - 끝날 때까지만 상태를 짧게 다시 읽는다(최대 40초).
var agyPoll = null, agyManual = null;      // 수동 갱신 중이면 누를 때의 agyStamp()
function agyView(){ return S ? S.providers.filter(function(p){ return provKind(p)==='agy'; })[0] : null; }
// 마지막 성공·실패 시각. 값이 바뀌어야 이번 조회의 결과가 온 것이다.
function agyStamp(){ var p = agyView() || {}; return (p.usage_at||0)+'/'+((p.usage_error && p.usage_error.at)||0); }
function agyRefresh(btn){
  // 몇 초가 걸리므로 act() 의 전역 busy 를 잡지 않는다 - 다른 버튼은 그대로 쓸 수 있다.
  btn.disabled = true; agyManual = agyStamp();
  return api('/api/providers/refresh', {provider: 'agy', force: true})
    .then(function(res){ if(res.state && accept(res.state)) render(menuOpen()); startAgyPoll(); })
    .catch(function(e){ agyManual = null; btn.disabled = false; toast('사용률 갱신 실패: '+e.message, true); });
}
function agyPollEnd(){
  clearInterval(agyPoll); agyPoll = null;
  var p = agyView(), err = p && p.usage_error;
  if(agyManual!==null){
    if(agyManual===agyStamp()) toast('사용률 갱신 결과를 확인하지 못했습니다', true);
    else toast(err ? '사용률 갱신 실패: '+err.message : '사용률 갱신 완료', !!err);
  }
  agyManual = null;
}
function startAgyPoll(){
  var ticks = 0;
  clearInterval(agyPoll);
  agyPoll = setInterval(function(){
    var p = agyView();
    if(!(p && p.refreshing) || ++ticks>20) return agyPollEnd();
    if(!busy && !(pushed() && ticks%5)) load(true).catch(function(){});
  }, 2e3);
}
// 뒤에서 도는 갱신마다 추적을 하나씩 둔다 - 겹쳐 시작해도 앞선 갱신의 결과를 잃지 않는다.
// check(상태 원본)는 아직 도는 중이면 null, 끝났으면 {msg, bad}(msg 가 없으면 조용히 끝낸다)를 돌려준다.
var watches = [], watchTimer = null, watchLoading = false;
function watchRefresh(label, check, btn, seq){
  watches.push({label: label, check: check, btn: btn, ticks: 0, seq: seq});
  if(!watchTimer) watchTimer = setInterval(watchTick, 2e3);
}
function watchTick(){
  watches.forEach(function(w){ w.ticks++; });
  if(busy || watchLoading || pushed() && watches.every(function(w){ return w.ticks%5; })) return watchSettle(null);   // 바뀌면 서버가 바로 알려 준다
  watchLoading = true;
  var asked = watches.slice();   // 요청을 보낸 뒤에 시작한 갱신은 이 응답으로 판정하지 않는다(시작 전 상태일 수 있다)
  load(true).then(function(st){ watchLoading = false; watchSettle(st, asked); },
                  function(){ watchLoading = false; watchSettle(null); });
}
function watchSettle(st, asked){
  var msgs = [], bad = false, ended = false;
  watches = watches.filter(function(w){
    var r = st && (asked ? asked.indexOf(w)>=0 : st.seq >= w.seq) && w.check(st);
    if(!r && w.ticks < 60) return true;          // 최대 2분
    if(!r) r = w.label ? {msg: w.label+' 결과를 확인하지 못했습니다', bad: true} : {};
    if(w.btn) w.btn.disabled = false;
    if(r.msg){ msgs.push(r.msg); bad = bad || !!r.bad; }
    ended = true;
    return false;
  });
  if(!watches.length){ clearInterval(watchTimer); watchTimer = null; }
  if(!ended) return;
  renderTop();                                   // 헤더 버튼은 서버 상태를 다시 따른다
  loadHist();
  if(msgs.length) toast(msgs.join(' / '), bad);  // 토스트는 한 칸이라 함께 끝난 결과는 한 번에 보인다
}
// 갱신 버튼은 수집 완료를 기다리지 않는다 - act() 의 전역 busy 를 잡지 않아 다른 버튼도 쓸 수 있다.
function refreshAct(btn, label, fn, makeCheck){
  btn.disabled = true;
  return fn().then(function(res){
    var started = res.started !== false;
    if(!started) btn.disabled = false;
    accept(res.state); render();
    if(res.done){ btn.disabled = false; return toast(label+': 새로 물을 계정 없음 - '+known(res)); }
    if(!started) toast('이미 다른 갱신이 진행 중입니다. '+label+' 요청은 시작하지 않았습니다.', true);
    var check = makeCheck(res);
    // 시작하지 않은 요청은 화면만 따라가고 결과는 알리지 않는다.
    watchRefresh(started ? label : null, started ? check : function(st){ return check(st) && {}; }, started ? btn : null, res.state.seq);
    watchSettle(RAW);                              // 이 응답보다 먼저 온 상태가 이미 끝을 알렸을 수 있다
  }).catch(function(e){
    btn.disabled = false;
    toast(label+' 실패: '+e.message, true);
  });
}
// 묻지 않은 계정과 그 까닭. 새 값이 이미 있거나(프록시 헤더, 방금 한 조회) 토큰이 거부된 채 그대로다.
function known(res){
  return [['live', '방금 지나간 요청의 값 '], ['skipped', COOLDOWN+'초 안에 이미 조회 '], ['held', '토큰 무효 ']]
    .filter(function(p){ return (res[p[0]] || []).length; }).map(function(p){ return p[1]+res[p[0]].length+'개'; }).join(', ');
}
function accountsRefresh(btn, label, body){
  return refreshAct(btn, label, function(){ return api('/api/refresh', body); }, function(res){
    var targets = res.targets || [];
    return function(st){
      var run = st.refreshing_labels || [];
      if(res.started===false ? st.refreshing : targets.some(function(l){ return run.indexOf(l)>=0; })) return null;
      var failed = (st.refresh_failed || []).filter(function(l){ return targets.indexOf(l)>=0; });
      if(!failed.length) return {msg: label+' 완료'+(known(res) ? ' - 조회 생략: '+known(res) : '')};
      return {msg: label+(failed.length<targets.length ? ' 일부 실패: ' : ' 실패: ')+(body.label ? '사용률 응답을 받지 못했습니다' : failed.join(', ')), bad: true};
    };
  });
}
function providerRefresh(btn, pid){
  function find(list){ return (list || []).filter(function(p){ return p.id===pid; })[0]; }
  var label = ((find(S && S.providers) || {}).name || pid)+' 사용률 갱신';
  return refreshAct(btn, label, function(){ return api('/api/providers/refresh', {provider: pid, force: true}); }, function(){
    return function(st){
      var p = find(st.providers);
      if(p && p.refreshing) return null;
      if(!p || !p.connected) return {msg: label+' 중단: 연결 해제', bad: true};
      // 성공하면 usage_error 가 비므로, 남아 있으면 이번 조회의 실패다.
      return p.usage_error ? {msg: label+' 실패: '+p.usage_error.message, bad: true} : {msg: label+' 완료'};
    };
  });
}
function provAutoRefresh(){
  if(!S || S.server.fake) return;
  function old(p){ return !p.usage_at || Date.now()-ms(p.usage_at) > PROV_STALE_MS; }
  var others = S.providers.some(function(p){ return p.connected && provKind(p)!=='agy' && old(p); });
  var agy = agyView();
  // agy 만 낡았으면(미설치·로그인 안 됨이면 늘 그렇다) GPT·Grok 은 다시 부르지 않는다.
  if(!others && !(agy && old(agy))) return;
  api('/api/providers/refresh', others ? {force:false} : {provider:'agy', force:false}).catch(function(){})   // 한 칸이 실패해도 agy 는 돌고 있다
    .then(function(){ return load(true); })
    .then(function(){ watchRefresh(null, function(st){
      return (st.providers || []).some(function(p){ return p.refreshing; }) ? null : {}; }); })
    .catch(function(){});
}

function diagRow(x){
  var i = x.msg.indexOf(':');
  var nm = i>0 ? x.msg.slice(0,i) : x.lv.toLowerCase();
  var ds = i>0 ? x.msg.slice(i+1).trim() : x.msg;
  var ic = x.lv==='PASS' ? 'PASS' : x.lv==='WARN' ? 'WARN' : 'FAIL';
  return '<div class="diag-row '+x.lv+'"><span class="ic">'+ic+'</span><span class="nm">'+esc(nm)+'</span><span class="ds">'+esc(ds)+'</span></div>';
}
function renderDoctor(){
  var d = S.doctor, host = el('doctor'), line = diagLine(d);
  el('diag').hidden = !line;
  el('diag-line').innerHTML = line;
  var passes = d.filter(function(x){ return x.lv==='PASS'; });
  var probs  = d.filter(function(x){ return x.lv!=='PASS'; });
  var open = el('fold-pass') && el('fold-pass').open;
  host.innerHTML = probs.map(diagRow).join('')
    + (passes.length
        ? '<details class="fold" id="fold-pass"'+(open?' open':'')+'><summary>정상 '+passes.length+'개 보기</summary>'
          + '<div class="fold-body">'+passes.map(diagRow).join('')+'</div></details>'
        : '');
  var st = S.status;
  el('wallet-meta').innerHTML = [
    ['wallet', st.wallet], ['mode', st.mode], ['accounts', String(st.accounts)],
    ['active', st.active||'없음'], ['default', st.def||'-'], ['sticky', st.sticky], ['claude', st.claude]
  ].map(function(p){ return '<span class="kv">'+p[0]+' <b>'+esc(p[1])+'</b></span>'; }).join('');
}

function renderLog(){
  var L = S.log;
  var sum = el('logblock').querySelector('summary .hint');
  var bad = L.slice(0,12).filter(function(x){ return x.rc!==0; }).length;
  if(sum) sum.textContent = L.length ? '최근 ' + Math.min(L.length,12) + '건' + (bad ? ', 실패 '+bad+'건' : '') + ' - 토큰 값 미기록' : '기록 없음';
  setHtml(el('log'), L.length ? L.slice(0,12).map(function(x){
    var d=new Date(x.at);
    return '<li><span class="t">'+clock(x.at,false)+':'+pad(d.getSeconds())+'</span>'
      + '<span class="c"'+(x.n>1 && x.first ? ' title="'+esc(clock(x.first,false)+'부터 같은 결과 '+x.n+'번')+'"' : '')+'>'
      + esc(x.cmd)+(x.note ? ' - '+esc(x.note) : '')+(x.n>1 ? ' ×'+x.n : '')+'</span>'
      + '<span class="rc'+(x.rc===0?'':' bad')+'">rc '+x.rc+'</span>'
      + '<span class="ms">'+x.ms+'ms</span></li>';
  }).join('') : '<li><span class="c">기록 없음</span></li>');
}

// ── 임계·알림 설정 - 서버 검증이 최종, 실패하면 입력값을 원복한다 ────
function syncSettings(){
  var st = (S && S.settings) || {};
  [['in-warn','alert_warn',WARN_AT], ['in-crit','alert_crit',CRIT_AT]].forEach(function(p){
    var i = el(p[0]);
    if(i && document.activeElement!==i) i.value = (typeof st[p[1]]==='number') ? st[p[1]] : p[2];
  });
  var sn = el('sel-notify');
  if(sn && document.activeElement!==sn) sn.value = st.notify || 'crit';
}
function pushThresholds(){
  if(!S) return;
  var st = S.settings || {};
  var w = parseInt(el('in-warn').value, 10), c = parseInt(el('in-crit').value, 10);
  if(w===st.alert_warn && c===st.alert_crit) return;
  if(!(w>=1 && w<c && c<=99)){ toast('임계값은 1 <= 주의 < 위험 <= 99 범위여야 합니다.', true); syncSettings(); return; }
  api('/api/settings', {alert_warn:w, alert_crit:c}).then(function(r){
    if(r.state){ accept(r.state); render(menuOpen()); }
    toast('임계값 변경: 주의 '+w+'%, 위험 '+c+'%');
  }).catch(function(e){ toast('임계값 변경 실패: '+e.message, true); syncSettings(); });
}

// ── 토큰·비용 - ~/.claude/projects JSONL 로컬 집계(프로브 0회) ─────────
// 비용 숫자 3개와 일별 차트는 한 영역에, 모델 표는 접힌 상세에 그린다.
function zeroDay(){ return {entries:0,input:0,output:0,cache_create:0,cache_read:0,cost:0,unknown:0}; }
function dayTok(o){ return (o.input||0)+(o.output||0)+(o.cache_create||0)+(o.cache_read||0); }
function sumDays(byDate, nowT, from, n){
  var s = zeroDay();
  for(var i=from;i<from+n;i++){
    var dd = byDate[dstr(nowT-i*86400e3)];
    if(dd) ['entries','input','output','cache_create','cache_read','cost','unknown'].forEach(function(k){ s[k] += dd[k]||0; });
  }
  return s;
}
function costBig(nk, v){ return '<span class="big" data-nk="'+nk+'" data-nv="'+(v||0)+'" data-nf="usd">'+usd(v)+'</span>'; }
var ARROW = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 10V2M2.5 5.5 6 2l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
// K 가 없으면 사유만 적는다 - 값이 없을 때 $0 을 지어내지 않는다.
function renderTokKpis(K, why){
  var ids = [['kpi-today','오늘'], ['kpi-7d','최근 7일'], ['kpi-30d','최근 30일']];
  if(!K){
    ids.forEach(function(p){ el(p[0]).innerHTML = '<div class="cap"><span>'+p[1]+'</span></div><div class="big na">-</div><span class="sub">'+esc(why)+'</span>'; });
    return;
  }
  el('kpi-today').innerHTML = '<div class="cap"><span>오늘</span></div>'+costBig('t:today', K.today.cost)
    + '<span class="sub">'+fmtTok(dayTok(K.today))+' tok, 어제 '+usd(K.yest.cost)+'</span>';
  // 증감 배지: 최근 7일 대 그 이전 7일. 이전 7일이 0 이면 비교하지 않는다.
  var delta = '';
  if(K.prev7.cost>0){
    // 반올림해서 0% 면 증감 없음 - 화살표·주의색 없이 회색으로
    var cp = Math.round((K.w7.cost-K.prev7.cost)/K.prev7.cost*100);
    var dir = cp>0 ? 'up' : cp<0 ? 'down' : 'flat';
    delta = '<span class="delta '+dir+'" title="이전 7일 '+usd(K.prev7.cost)+' 대비">'+(cp ? ARROW : '')+(cp>0?'+':'')+cp+'%</span>';
  }
  el('kpi-7d').innerHTML = '<div class="cap"><span>최근 7일</span>'+delta+'</div>'+costBig('t:7d', K.w7.cost)
    + '<span class="sub">'+fmtTok(dayTok(K.w7))+' tok</span>';
  el('kpi-30d').innerHTML = '<div class="cap"><span>최근 30일</span></div>'+costBig('t:30d', K.w30.cost)
    + '<span class="sub">일 평균 '+usd(K.w30.cost/30)+', '+fmtTok(dayTok(K.w30))+' tok</span>';
}
function renderTokMeta(){
  var b = el('btn-tok-scan'), sc = el('tok-scanned');
  if(!TOK){ sc.textContent = ''; return; }
  b.hidden = !TOK.enabled;
  if(TOK.scanning){
    var pr = TOK.progress || {};
    b.disabled = true; b.innerHTML = '<span class="spin"></span> 스캔 중';
    sc.textContent = pr.total ? pr.done+'/'+pr.total : '';
  } else {
    b.disabled = false; b.innerHTML = '재스캔';
    sc.textContent = TOK.scanned_at ? '스캔 '+ago(ms(TOK.scanned_at)) : '';
  }
}
// 숫자 셋은 차트 기간과 상관없이 오늘·7일·30일이다. 30일 기록이 하나도 없으면 null.
function costNums(tok, tok30, nowT){
  var days = ((tok30 || tok).days || []), by = {};
  if(!days.length) return null;
  days.forEach(function(d){ by[d.date] = d; });
  return {today: sumDays(by, nowT, 0, 1), yest: sumDays(by, nowT, 1, 1), w7: sumDays(by, nowT, 0, 7),
          prev7: sumDays(by, nowT, 7, 7), w30: sumDays(by, nowT, 0, 30)};
}
// 단가표에 자기 항목이 없어 옛 버전 단가로 계산한 모델(서버의 estimated_from). 금액은 합계에 그대로 들어 있다.
// est: {모델: 단가를 빌린 모델}. 툴팁은 터치에서 안 보이므로 글자로 적는다.
function estLine(est){
  var seen = {};
  Object.keys(est).forEach(function(m){ seen[modelName(m)+'('+modelName(est[m])+' 단가로 계산)'] = 1; });
  var names = Object.keys(seen);
  return names.length ? '추정 단가 포함: '+esc(names.join(', ')) : '';
}
function estTag(row){ return row.estimated_from ? '<span class="est">추정 ('+esc(modelName(row.estimated_from))+' 단가)</span>' : ''; }
function renderCostEst(){
  var est = {};                            // 숫자 셋은 30일, 그래프는 고른 기간 - 둘 중 어디에 있어도 알린다
  [TOK, TOK30].forEach(function(t){ ((t && t.models) || []).forEach(function(m){ if(m.estimated_from) est[m.model] = m.estimated_from; }); });
  var p = el('cost-est'), line = estLine(est);
  p.innerHTML = line; p.hidden = !line;
}
function renderTok(){
  var host = el('tok-body'), hostM = el('tok-models');
  renderTokMeta(); renderCostEst();
  if(!TOK){
    host.innerHTML = hostM.innerHTML = '<p class="hint">불러오는 중…</p>';
    renderTokKpis(null, '불러오는 중'); return;
  }
  var T = TOK.total || zeroDay(), days = TOK.days || [], nowT = Date.now();
  var nums = costNums(TOK, TOK30, nowT);
  if(TOK.scanning && !T.entries){          // 고른 기간이 비어도 30일 숫자가 있으면 숫자는 남긴다
    var pr = TOK.progress || {};
    host.innerHTML = '<div class="tok-note"><span class="spin"></span> '+(nums ? '스캔 중' : '첫 스캔 중')+' ('+(pr.done||0)+'/'+(pr.total||0)+') - JSONL 파일을 읽고 있습니다</div>';
    hostM.innerHTML = '<p class="hint">스캔이 끝나면 표시됩니다</p>';
    renderTokKpis(nums, '첫 스캔 중'); motion(); return;
  }
  if(!days.length){
    host.innerHTML = '<p class="hint">'+(TOK.error ? '스캔 오류: '+esc(TOK.error)
      : '집계된 사용 기록이 없습니다. 재스캔으로 ~/.claude/projects 를 읽어 보세요.')+'</p>';
    hostM.innerHTML = '<p class="hint">집계 없음</p>';
    renderTokKpis(nums, TOK.error ? '스캔 오류' : '집계 기록 없음'); motion(); return;
  }
  var byDate = {}; days.forEach(function(d){ byDate[d.date] = d; });
  var dw = TOK.days_window || TOK_DAYS;
  renderTokKpis(nums, '집계 기록 없음');
  var maxC = 0; days.forEach(function(d){ if(d.cost>maxC) maxC = d.cost; });
  var bars = '';
  for(var j=dw-1;j>=0;j--){
    var ds = dstr(nowT-j*86400e3), dv = byDate[ds];
    var cost = dv ? dv.cost : 0;
    var tk = dv ? dayTok(dv) : 0;
    // 높이는 차트 높이 대비 % - 미디어쿼리로 차트가 낮아져도 넘치지 않는다
    var hp = (maxC>0 && cost>0) ? Math.max(1.5, Math.round(cost/maxC*1000)/10) : 0.8;
    bars += '<i class="'+(j===0?'now':'')+(cost>0?'':' zero')+'" data-bk="t:'+ds+'" data-bp="height" style="height:'+hp+'%" title="'
      + esc(ds+': '+usd(cost)+', '+fmtTok(tk)+' tok'+(dv&&dv.unknown ? ', 단가 없음 '+dv.unknown+'건' : '')
        +(dv&&(dv.models||[]).some(function(m){ return m.estimated_from; }) ? ', 추정 단가 포함' : ''))+'"></i>';
  }
  var cells = function(m, name){
    return '<td class="tm" title="'+esc(name)+'">'+esc(name)+estTag(m)+'</td>'
      + '<td>'+fmtTok(m.input)+'</td><td>'+fmtTok(m.output)+'</td>'
      + '<td class="cc">'+fmtTok(m.cache_create)+'</td><td class="cc">'+fmtTok(m.cache_read)+'</td>'
      + '<td class="cx">'+fmtTok((m.cache_create||0)+(m.cache_read||0))+'</td>'
      + '<td class="tc">'+usd(m.cost)+'</td>';
  };
  var big = (TOK.models||[])[0];           // 비용순 첫 줄 - 펼치기 전에도 무엇이 큰지 보이게 한다
  el('tok-sum').textContent = big ? '모델 '+TOK.models.length+'개, 가장 큰 몫 '+modelName(big.model)+' '+usd(big.cost)+' / '+usd(T.cost) : '집계 없음';
  var mrows = (TOK.models||[]).map(function(m){ return '<tr>'+cells(m, m.model)+'</tr>'; }).join('');
  host.innerHTML =
      '<div class="tok-chart">'+bars+'</div>'
    + '<div class="tok-axis"><span>'+esc(dstr(nowT-(dw-1)*86400e3).slice(5))+'</span><span>오늘</span></div>'
    + (T.unknown ? '<p class="hint tok-unk">단가 없는 항목 '+T.unknown+'건의 비용은 합계에서 제외합니다.</p>' : '')
    + (TOK.error ? '<p class="hint tok-unk">스캔 오류: '+esc(TOK.error)+'</p>' : '');
  hostM.innerHTML =
      '<table class="tok-table"><thead><tr><th>모델</th><th>입력</th><th>출력</th>'
    + '<th class="cc">캐시 쓰기</th><th class="cc">캐시 읽기</th><th class="cx">캐시</th><th>비용</th></tr></thead>'
    + '<tbody>'+mrows+'<tr class="sum">'+cells(T, '합계')+'</tr></tbody></table>';
  motion();
}

// ── 히스토리·토큰 로드 - 로컬 저장소만 읽는 GET, 프로브 0회 ──────────
// 기간을 바꾸면 전에 받은 그 기간의 값부터 그린다 - 못 받아도 위쪽 표시의 시각과 보이는 값이 같다.
function loadHist(){
  var hours = HIST_HOURS, path = '/api/history?hours='+hours;
  function draw(r){
    if(!r || hours !== HIST_HOURS || HIST === r.series) return;      // 기간을 또 바꿨거나 그대로다(304)
    HIST = r.series || {};
    if(S && !menuOpen()) renderCards();
    if(detOpen()) loadDetail();          // 조회 직후 상세의 사용률 기록도 갱신
  }
  draw(entry(path).data); renderSources();
  return api(path).then(draw).catch(function(){});
}
function loadTok(){
  var days = TOK_DAYS, paths = ['/api/tokens?days='+days].concat(days<30 ? ['/api/tokens?days=30'] : []);
  function draw(rs){
    if(days !== TOK_DAYS || !rs[0]) return;        // 기다리는 사이 기간을 또 바꿨다
    var same = TOK === rs[0] && TOK30 === (rs[1] || null);
    TOK = rs[0]; TOK30 = rs[1] || null;
    if(same) renderTokMeta(); else renderTok();
  }
  draw(paths.map(function(p){ return entry(p).data; })); renderSources();
  return Promise.all(paths.map(function(p){ return api(p); })).then(function(rs){
    if(days !== TOK_DAYS) return;
    draw(rs);
    clearTimeout(tokTimer);
    if(rs[0].scanning) tokTimer = setTimeout(loadTok, 3e3);   // 스캔이 도는 동안 3초 폴링
  }).catch(function(){});
}

// 숨긴 계정 줄은 세지 않는다 - 펼친 상태는 renderCards 가 유지하고, 펼쳐 둔 동안에도 카드는 갱신돼야 한다
function menuOpen(){ return !!document.querySelector('#cards details.menu[open]'); }
function render(skipCards){
  if(!S) return;
  renderTop();
  if(detOpen()){ MAIN_OLD = true; renderDetail(); syncWrite(); return; }   // 가려진 메인은 돌아올 때 그린다
  MAIN_OLD = false;
  syncSettings();
  SKIPPED = !!skipCards;
  if(!skipCards) renderCards();
  renderProviders(); renderDoctor(); renderLog();
  syncWrite();
  tickAgo();
  motion();
}

// ── 폴백 설정·강제 전환 (cct fallback, 프로브 0회) ────────────────────
// 쓰기가 필요한 버튼은 data-needs-write 로 표시하고 편집 모드가 아니면 비활성으로 둔다(보이기는 한다).
var FB = null;   // 마지막 /api/fallback
// 폴백 호출이 진행 중인 버튼은 aria-busy 로 표시하고, 자동 갱신 render() 가 다시 켜지 않게 한다(이중 제출 방지).
function isBusy(b){ return !!(b && b.getAttribute && b.getAttribute('aria-busy') === 'true'); }
function fbInflight(btn, p){
  btn.setAttribute('aria-busy', 'true'); btn.disabled = true;
  function done(){ btn.removeAttribute('aria-busy'); syncWrite(); }
  return p.then(function(r){ done(); return r; }, function(e){ done(); throw e; });
}
function syncWrite(root){
  var on = writeOn();
  each(root || document, '[data-needs-write]', function(b){ if(!isBusy(b)) b.disabled = !on; });
  if(el('dlg-fallback').open) fbSyncSave();
  if(el('dlg-switch').open) swSync();
}
function fbCanSave(included, write){ return !!write && included > 0; }
function fbUntil(b){ return b.until === 0 ? '무기한' : '해제 '+clock(b.until*1000, true); }
function fallbackList(data, write){
  var order = (data && data.order) || [];
  if(!order.length) return '<li class="hint">등록된 계정이 없습니다.</li>';
  var dis = write ? '' : ' disabled';
  return order.map(function(o){
    var l = esc(o.label);
    var blocked = o.blocked
      ? '<span class="badge bad" title="'+esc(o.blocked.reason)+'">막힘 - '+esc(fbUntil(o.blocked))+'</span>'
        + '<button class="btn sm ghost" type="button" data-fb="unblock" data-l="'+l+'" data-needs-write'+dis+'>막힘 해제</button>'
      : '';
    return '<li class="fb-row" data-l="'+l+'">'
      + '<label class="fb-inc"><input type="checkbox"'+(o.included ? ' checked' : '')+' aria-label="'+l+' 포함"><span class="mono">'+l+'</span></label>'
      + blocked
      + '<span class="fb-mv"><button class="btn sm icon" type="button" data-fb="up" aria-label="'+l+' 위로">&#8593;</button>'
      + '<button class="btn sm icon" type="button" data-fb="down" aria-label="'+l+' 아래로">&#8595;</button></span>'
      + '</li>';
  }).join('');
}
function switchList(data, write){
  var runs = (data && data.runs) || [];
  if(!runs.length) return '<li class="hint">cct 로 켠 실행 중인 세션이 없습니다.</li>';
  return runs.map(function(r){
    var id = esc(r.run);
    var pending = r.force ? ' <span class="badge acc">전환 대기 '+esc(r.force)+'</span>' : '';
    return '<li class="fb-row"><label class="fb-inc"><input type="checkbox" value="'+id+'"'+(write ? '' : ' disabled')+'>'
      + '<span class="mono">'+esc(r.label || '-')+'</span>'
      + '<span>'+esc(r.project || '-')+'</span>'
      + '<span class="hint">'+esc(r.session || id.slice(0, 8))+', '+esc(ago((r.last_active || 0)*1000))+'</span></label>'+pending+'</li>';
  }).join('');
}
// 서버 응답의 막힘 정보만 지금 화면(저장 전) 순서·포함에 덧입힌다. 서버에만 있는 계정은 서버 값으로 끝에, 사라진 계정은 뺀다.
function fbMergeBlocked(local, data){
  var byLabel = {}, seen = {}, order = [];
  ((data && data.order) || []).forEach(function(o){ byLabel[o.label] = o; });
  (local || []).forEach(function(l){
    var o = byLabel[l.label]; if(!o || seen[l.label]) return;
    seen[l.label] = true;
    order.push({label: l.label, included: !!l.included, blocked: o.blocked || null});
  });
  ((data && data.order) || []).forEach(function(o){ if(!seen[o.label]) order.push(o); });
  return {now: data && data.now, order: order, runs: (data && data.runs) || []};
}
function fbLocalOrder(){
  return Array.prototype.map.call(el('fb-list').querySelectorAll('li.fb-row'), function(li){
    var c = li.querySelector('input[type=checkbox]');
    return {label: li.getAttribute('data-l'), included: !!(c && c.checked)};
  });
}
function fbIncluded(){ return el('fb-list').querySelectorAll('input[type=checkbox]:checked').length; }
function fbSyncSave(){ var b = el('fb-save'); if(!isBusy(b)) b.disabled = !fbCanSave(fbIncluded(), writeOn()); }
function fbRender(data){
  FB = data;
  el('fb-list').innerHTML = fallbackList(data, writeOn());
  fbSyncSave();
}
function fbLoad(){
  return api('/api/fallback').then(fbRender).catch(function(e){
    el('fb-list').innerHTML = '<li class="hint">불러오기 실패: '+esc(e.message)+'</li>';
  });
}
// 순서 바꾸기는 노드를 새로 만들지 않고 옮긴다(포커스 유지). 바뀐 결과는 role=status 로 한 번 알린다.
function fbMove(li, dir, statusId){
  var list = li.parentNode;
  var rows = Array.prototype.slice.call(list.children);
  var i = rows.indexOf(li), j = i + dir;
  if(j < 0 || j >= rows.length) return;
  rows.splice(i, 1); rows.splice(j, 0, li);
  var move = Object.hasOwn(Element.prototype, 'moveBefore')
    ? function(n){ list.moveBefore(n, null); } : function(n){ list.append(n); };
  rows.forEach(move);
  el(statusId || 'fb-status').textContent = li.getAttribute('data-l')+' 항목을 '+(j+1)+'번째로 옮겼습니다.';
}
// ── 카드 끌어 옮기기 (편집 모드) ───────────────────────────────────
// 손잡이만 끈다(카드 본문은 누르면 상세, 휴대폰은 스크롤). 끄는 동안 카드는 제자리에서 포인터를 따라가고
// 놓을 자리는 표시선으로만 보인다. 놓을 때 한 번 옮기고 저장한다(가이드: drag-and-drop).
var DRAG = null;
function cardEls(){ return Array.prototype.slice.call(el('cards').querySelectorAll('article.acct[data-l]')); }
function cardMove(host, item, ref){
  if(Object.hasOwn(Element.prototype, 'moveBefore')) host.moveBefore(item, ref);
  else if(ref) ref.before(item); else host.insertBefore(item, el('cards').querySelector('article.acct.add'));
}
// 놓을 자리: 포인터에서 가장 가까운 카드의 앞/뒤. 같은 줄이면 가로, 아니면 세로로 가른다.
// 카드가 한 줄을 다 차지하는 1열 화면은 늘 세로로 가른다.
function cardDropSpot(items, item, x, y){
  var best = null, bd = Infinity, hw = el('cards').getBoundingClientRect().width;
  items.forEach(function(c){
    if(c === item) return;
    var r = c.getBoundingClientRect(), cx = r.left + r.width/2, cy = r.top + r.height/2;
    var d = Math.hypot(Math.max(r.left - x, 0, x - r.right), Math.max(r.top - y, 0, y - r.bottom));
    var vert = r.width >= hw * 0.9 || y < r.top || y > r.bottom;
    if(d < bd){ bd = d; best = {c: c, r: r, vert: vert, before: !c.classList.contains('is-active') && (vert ? y < cy : x < cx)}; }   // 활성 카드 앞에는 놓지 않는다
  });
  if(!best) return null;
  var idx = items.indexOf(best.c), ref = best.before ? best.c : (items[idx+1] || null);
  if(ref === item || (ref === null ? items[items.length-1] === item : items[items.indexOf(ref)-1] === item)) return {noop: true};
  return {ref: ref, r: best.r, before: best.before, vert: best.vert};
}
function cardMarker(spot){
  var host = el('cards');
  if(!spot || spot.noop){ host.removeAttribute('data-drop'); return; }
  var gap = parseFloat(getComputedStyle(host).columnGap) || 12, r = spot.r;
  host.setAttribute('data-drop', spot.vert ? 'y' : 'x');
  if(spot.vert){   // 카드 위/아래 틈에 가로선
    host.style.setProperty('--drop-x', r.left + 'px');
    host.style.setProperty('--drop-y', (spot.before ? r.top - gap/2 : r.bottom + gap/2) + 'px');
    host.style.setProperty('--drop-w', r.width + 'px');
  } else {         // 카드 왼쪽/오른쪽 틈에 세로선
    host.style.setProperty('--drop-x', (spot.before ? r.left - gap/2 : r.right + gap/2) + 'px');
    host.style.setProperty('--drop-y', r.top + 'px');
    host.style.setProperty('--drop-h', r.height + 'px');
  }
}
function cardDragUpdate(){
  var d = DRAG; if(!d) return;
  // 가로는 카드 영역 안에 묶는다 - 밖으로 나가면 모바일 브라우저가 넓어진 페이지를 축소해 보여 준다(실측)
  var dx = Math.max(d.minDx, Math.min(d.maxDx, d.x - d.x0));
  d.item.style.translate = dx + 'px ' + (d.y - d.y0 + scrollY - d.sy0) + 'px';
  d.spot = cardDropSpot(cardEls(), d.item, d.x, d.y);
  cardMarker(d.spot);
}
// 화면 끝 가까이 끌면 페이지를 굴린다(휴대폰에서 아래 카드까지 닿게)
function cardAutoScroll(t){
  var d = DRAG; if(!d) return;
  // 보이는 영역 기준(핀치 확대·주소창이 있어도 손가락이 닿는 아래 끝)
  var vv = window.visualViewport, top = vv ? vv.offsetTop : 0, bot = vv ? vv.offsetTop + vv.height : innerHeight;
  var zone = Math.min(80, (bot - top)/4), dt = d.t ? Math.min(t - d.t, 50) : 16, v = 0;
  d.t = t;
  if(d.y < top + zone) v = -(top + zone - d.y)/zone;
  else if(d.y > bot - zone) v = (d.y - (bot - zone))/zone;
  if(v){ scrollBy(0, Math.max(-1.5, Math.min(1.5, v)) * dt * 0.9); cardDragUpdate(); }
  d.raf = requestAnimationFrame(cardAutoScroll);
}
var DRAG_ENDED = 0;   // 끌기가 막 끝난 시각 - 뒤따르는 click 이 카드 상세를 열지 않게 한다
function cardDragEnd(commit){
  var d = DRAG; if(!d) return;
  DRAG = null; DRAG_ENDED = Date.now();
  cancelAnimationFrame(d.raf);
  document.documentElement.classList.remove('card-dragging');
  el('cards').removeAttribute('data-drop');
  var spot = commit ? d.spot : null, item = d.item;
  var before = item.getBoundingClientRect();
  item.style.translate = '';
  if(spot && !spot.noop){
    cardSaveMove(item.getAttribute('data-l'), spot.ref ? spot.ref.getAttribute('data-l') : null, item, spot.ref, before);
  } else {
    if(!commit) el('cards-status').textContent = '순서 바꾸기 취소';
    cardFlip([item], {}, before, item, function(){ item.classList.remove('lifted'); });
  }
}
// FLIP - 옮기기 전 자리(rects)에서 지금 자리로 미끄러지게 한다. 동작 줄이기 설정이면 바로 끝낸다.
function cardFlip(items, rects, liftedFrom, lifted, done){
  if(reduced()){ if(done) done(); return; }
  var anims = [];
  items.forEach(function(c){
    var r0 = c === lifted ? liftedFrom : rects[c.getAttribute('data-l')];
    if(!r0) return;
    var r1 = c.getBoundingClientRect(), dx = r0.left - r1.left, dy = r0.top - r1.top;
    if(!dx && !dy) return;
    anims.push(c.animate({translate: [dx+'px '+dy+'px', '0 0']}, {duration: 220, easing: 'cubic-bezier(.2,.8,.2,1)'}).finished.catch(function(){}));
  });
  Promise.all(anims).then(function(){ if(done) done(); });
}
// 숨긴 계정까지 담은 전체 순서에서 label 을 ref 앞(ref 가 없으면 마지막으로 보이는 카드 뒤)으로 옮긴다
function cardOrderAfterMove(labels, hidden, label, ref){
  var out = labels.filter(function(l){ return l !== label; });
  var i = ref ? out.indexOf(ref) : -1;
  if(i < 0){
    var lastShown = -1;
    out.forEach(function(l, k){ if(hidden.indexOf(l) < 0) lastShown = k; });
    i = lastShown + 1;
  }
  out.splice(i, 0, label);
  return out;
}
function cardSaveMove(label, refLabel, item, refEl, liftedFrom){
  var host = el('cards'), items = cardEls(), rects = {};
  items.forEach(function(c){ rects[c.getAttribute('data-l')] = c.getBoundingClientRect(); });
  cardMove(host, item, refEl); host._list = null;   // 손으로 옮긴 DOM 은 다음에 통째로 맞춘다
  item.scrollIntoView({block: 'nearest', inline: 'nearest'});
  var labels = S.accounts.map(function(a){ return a.label; });
  var hidden = S.accounts.filter(function(a){ return a.hidden; }).map(function(a){ return a.label; });
  var order = cardOrderAfterMove(labels, hidden, label, refLabel);
  var pos = cardEls().indexOf(item) + 1;
  var shown = new Promise(function(res){ cardFlip(cardEls(), rects, liftedFrom, item, res); })
    .then(function(){ item.classList.remove('lifted'); });
  el('cards-status').textContent = '';
  setTimeout(function(){ el('cards-status').textContent = label+' 카드를 '+pos+'번째로 옮겼습니다.'; }, 500);
  var saved = api('/api/card-order', {labels: order});
  return Promise.all([saved, shown]).then(function(rs){
    var r = rs[0];
    if(r.state){ accept(r.state); render(); }
  }).catch(function(e){
    toast('카드 순서 저장 실패: '+e.message, true);
    renderCards();   // 서버 순서로 되돌린다
  });
}
el('cards').addEventListener('pointerdown', function(e){
  var h = e.target.closest ? e.target.closest('[data-drag]') : null;
  if(!h || DRAG || e.button !== 0 || !e.isPrimary || !writeOn()) return;
  var item = h.closest('article.acct[data-l]'); if(!item) return;
  e.preventDefault();
  closeMenus(null);
  item.getAnimations().forEach(function(a){ a.finish(); });
  h.setPointerCapture(e.pointerId);
  var ir = item.getBoundingClientRect(), hr = el('cards').getBoundingClientRect();
  DRAG = {item: item, handle: h, id: e.pointerId, x0: e.clientX, y0: e.clientY, x: e.clientX, y: e.clientY,
          sy0: scrollY, spot: null, t: 0, raf: 0,
          minDx: Math.min(0, hr.left - ir.left), maxDx: Math.max(0, hr.right - ir.right)};
  document.documentElement.classList.add('card-dragging');
  item.classList.add('lifted');
  DRAG.raf = requestAnimationFrame(cardAutoScroll);
});
document.addEventListener('pointermove', function(e){
  if(!DRAG || e.pointerId !== DRAG.id) return;
  DRAG.x = e.clientX; DRAG.y = e.clientY;
  cardDragUpdate();
});
document.addEventListener('pointerup', function(e){ if(DRAG && e.pointerId === DRAG.id) cardDragEnd(true); });
document.addEventListener('pointercancel', function(e){ if(DRAG && e.pointerId === DRAG.id) cardDragEnd(false); });
el('cards').addEventListener('lostpointercapture', function(e){ if(DRAG && e.pointerId === DRAG.id) cardDragEnd(false); });
document.addEventListener('keydown', function(e){
  if(DRAG && e.key === 'Escape'){ e.preventDefault(); cardDragEnd(false); }
});
// 키보드: 손잡이에서 Alt+화살표로 한 칸씩 옮긴다(←↑ 앞으로, →↓ 뒤로). 같은 동작이 ⋯ → 카드 순서 창에도 있다.
el('cards').addEventListener('keydown', function(e){
  var h = e.target.closest ? e.target.closest('[data-drag]') : null;
  if(!h || !e.altKey || DRAG || !writeOn()) return;
  var dir = {ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1}[e.key]; if(!dir) return;
  e.preventDefault();
  var items = cardEls(), item = h.closest('article.acct[data-l]'), i = items.indexOf(item), j = i + dir;
  if(j < 0 || j >= items.length || items[j].classList.contains('is-active')) return;
  var ref = dir < 0 ? items[j] : (items[j+1] || null);
  var label = item.getAttribute('data-l');
  cardSaveMove(label, ref ? ref.getAttribute('data-l') : null, item, ref, item.getBoundingClientRect())
    .then(function(){ var nh = el('cards').querySelector('[data-drag][data-l="'+label+'"]'); if(nh) nh.focus({preventScroll: true}); });
});

// 카드 순서 창 - 행은 지금 화면 순서(S.accounts)를 그대로 쓴다. 숨긴 계정도 자리를 갖는다.
function cardOrderList(accounts){
  if(!accounts.length) return '<li class="hint">등록된 계정이 없습니다.</li>';
  return accounts.map(function(a){
    var l = esc(a.label);
    return '<li class="fb-row" data-l="'+l+'"><span class="mono">'+l+'</span>'
      + (a.hidden ? '<span class="badge">숨김</span>' : '')
      + '<span class="fb-mv"><button class="btn sm icon" type="button" data-co="up" aria-label="'+l+' 위로">&#8593;</button>'
      + '<button class="btn sm icon" type="button" data-co="down" aria-label="'+l+' 아래로">&#8595;</button></span></li>';
  }).join('');
}
function coSend(btn, body, msg){
  if(!writeOn()) return;
  fbInflight(btn, api('/api/card-order', body))
    .then(function(r){
      if(r.state){ accept(r.state); render(); }
      el('co-list').innerHTML = cardOrderList(S.accounts);
      toast(msg);
    })
    .catch(function(e){ toast('카드 순서 저장 실패: '+e.message, true); });
}
function swSelected(){
  return Array.prototype.map.call(el('sw-list').querySelectorAll('input[type=checkbox]:checked'), function(c){ return c.value; });
}
function swSync(){
  var on = writeOn(), runs = (FB && FB.runs) || [];
  if(!isBusy(el('sw-picked'))) el('sw-picked').disabled = !on || !swSelected().length;
  if(!isBusy(el('sw-all'))) el('sw-all').disabled = !on || !runs.length;
}
var SW_LABEL = '';
function openSwitch(label){
  SW_LABEL = label;
  el('sw-title').textContent = '강제 전환 → '+label;
  el('sw-list').innerHTML = '<li class="hint">불러오는 중…</li>';
  el('dlg-switch').showModal();
  swSync();
  api('/api/fallback').then(function(data){
    FB = data;
    el('sw-list').innerHTML = switchList(data, writeOn());
    swSync();
  }).catch(function(e){ el('sw-list').innerHTML = '<li class="hint">불러오기 실패: '+esc(e.message)+'</li>'; });
}
function swSend(btn, body){
  if(!writeOn()) return;
  fbInflight(btn, api('/api/fallback/switch', body)).then(function(r){
    var res = r.result || {}, n = (res.marked || []).length, sk = (res.skipped || []).length;
    toast(n+'개 세션 → '+SW_LABEL+' 전환 예약'+(sk ? ', '+sk+'개는 실행 중이 아니라 제외' : '')+' - 둘째 요청부터 적용', !r.ok);
    el('dlg-switch').close();
  }).catch(function(e){ toast('강제 전환 실패: '+e.message, true); swSync(); });
}

// ── 토스트·에러 ───────────────────────────────────────────────────
var tt;
function toast(m, bad, ms){ var t=el('toast'); t.textContent=m; t.className='toast show'+(bad?' bad':''); clearTimeout(tt); tt=setTimeout(function(){ t.className='toast'; }, ms || 3200); }
function showErr(m){
  var e=el('err');
  if(!m){ e.hidden=true; e.innerHTML=''; return; }
  e.hidden=false;
  e.innerHTML = '<b>서버 통신 실패</b><span>'+esc(m)+' - 로컬 서버(<span class="mono">uv run --script server.py</span>)가 실행 중인지 확인하세요. 화면 값은 마지막으로 받은 상태입니다.</span>';
  var dot = el('conn').querySelector('.dot'); if(dot) dot.className = 'dot off';
}

// ── 상태 로드 ─────────────────────────────────────────────────────
function load(quiet){
  loadSplit(); loadServices(); loadProxy();          // 서로 기다리지 않는다 - 하나가 늦어도 나머지는 먼저 보인다
  return api('/api/state').then(function(st){
    showErr('');
    if(RAW === st && S && !quietStale()){ tickAgo(); return st; }   // 그대로다(304)
    show(st, quiet);
    return RAW;
  }).catch(function(e){ showErr(e.message); throw e; });
}
function show(st, quiet){
  if(!accept(st) && !quietStale()) return;
  render(quiet && menuOpen());
  renderSources(); renderServices0(); renderProxy0();
}
// 바뀐 상태를 서버가 바로 밀어 준다. 본 번호(seq)를 들고 기다리다가 답이 오면 그리고 다시 기다린다.
// 보이는 탭만 기다린다. 30초 폴링은 그대로 두어 이 길이 끊겨도 값은 온다.
var WATCH = null, WATCH_FAILS = 0, WATCH_LATER = null;
var IDLE_MS = 2*M, INPUT_AT = Date.now();        // 화면을 쓰는 동안에만 서버가 GPT, Grok, agy 를 미리 읽는다
function inUse(){ return Date.now() - INPUT_AT < IDLE_MS; }
function pushed(){ return !!WATCH && !WATCH_FAILS; }
function unwatch(){
  var w = WATCH; WATCH = null;
  clearTimeout(WATCH_LATER); WATCH_LATER = null;
  if(w){ clearTimeout(w.timer); if(w.ctl) w.ctl.abort(); }
}
function watch(){
  if(WATCH || WATCH_LATER || document.hidden === true || !(RAW && RAW.server && RAW.server.boot)) return;
  var me = WATCH = {epoch: EPOCH, use: inUse(), ctl: typeof AbortController === 'undefined' ? null : new AbortController()};
  var boot = RAW.server.boot, seq = RAW.seq, opt = {method: 'GET', headers: headers(), priority: 'low'};
  if(me.ctl){ opt.signal = me.ctl.signal; me.timer = setTimeout(function(){ me.ctl.abort(); }, 40e3); }
  function end(fails){
    if(WATCH !== me) return false;                 // 숨은 탭이 끊었거나 새로 걸었다
    WATCH = null; WATCH_FAILS = fails; clearTimeout(me.timer);
    if(fails) WATCH_LATER = setTimeout(function(){ WATCH_LATER = null; watch(); }, Math.min(60e3, 1e3*Math.pow(2, fails)));
    return true;
  }
  fetch('/api/watch?boot='+boot+'&since='+seq+'&active='+(me.use ? 1 : 0), opt).then(parse).then(function(st){
    var fresh = !st.same && !(st.server.boot === boot && st.seq === seq);
    if(!end(st.same || fresh ? 0 : WATCH_FAILS+1)) return;      // 바뀐 것 없이 바로 온 답이면 물러선다 - 쉬지 않고 묻지 않게
    // 단추를 누르기 전에 만든 답은 누른 뒤 화면을 덮지 않는다
    if(fresh && me.epoch === EPOCH){
      showErr(''); show(st, true);
      watchSettle(st);
      var p = agyView();
      if(agyPoll && !(p && p.refreshing)) agyPollEnd();
    }
    if(!WATCH_FAILS) watch();
  }).catch(function(){ end(WATCH_FAILS+1); });
}
// 쉬다가 돌아오면 바로 알린다
function touched(){
  INPUT_AT = Date.now();
  if(WATCH && !WATCH.use){ unwatch(); watch(); }
}
// 같은 응답이어도 다시 그려야 하는 때: 메뉴를 열었거나 카드를 끌고 있어 지난번에 건너뛰었다
var SKIPPED = false;
function quietStale(){ return SKIPPED && !menuOpen() && !DRAG; }
function renderServices0(){ var h = el('svc-host'); if(!(h && h.querySelector('details[open]'))) renderServices(); }
function renderProxy0(){ var h = el('proxy-host'); if(!(h && h.querySelector('details[open]'))) renderProxy(); }
var QUEUED = null;                       // 다른 작업이 도는 동안 누른 전환(마지막 하나)
var QUEUE_MS = 10e3;                     // 이보다 오래 밀린 전환은 실행하지 않는다 - 잊었을 때 계정이 바뀌지 않게
function act(btn, label, fn){
  if(busy){ toast('앞 작업이 끝난 뒤 다시 눌러 주세요. '+label+' 요청은 시작하지 않았습니다.', true); return Promise.resolve(); }
  busy = true;
  var old = btn ? btn.innerHTML : null;
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span>'; }
  return fn().then(function(res){
    if(res && res.state){ accept(res.state); render(); } else { return load(); }
  }).then(function(){ toast(label+' 완료'); })
    .catch(function(e){ toast(label+' 실패: '+e.message, true); if(btn){ btn.disabled=false; btn.innerHTML=old; } })
    .then(function(){ busy=false; if(btn && document.body.contains(btn)){ btn.disabled=false; btn.innerHTML=old; } runQueued(); });
}
function runQueued(){
  var q = QUEUED; QUEUED = null;
  if(!q) return;
  if(Date.now() - q.at <= QUEUE_MS) return useRun(q.label, q.path);
  SWT = {label: q.label, phase: 'fail', msg: '앞 작업이 '+Math.round(QUEUE_MS/1000)+'초 넘게 걸려 시작하지 않았습니다. 다시 눌러 주세요'};
  if(S) renderCards();
}
function copy(s){ if(navigator.clipboard && navigator.clipboard.writeText){ navigator.clipboard.writeText(s).then(function(){ toast('복사 완료: '+s); }, function(){ toast(s); }); } else toast(s); }
function closeMenus(except){
  Array.prototype.forEach.call(document.querySelectorAll('details.menu[open]'), function(d){ if(d!==except) d.open = false; });
}

// ── 이벤트 ────────────────────────────────────────────────────────
document.addEventListener('click', function(e){
  var t = e.target;
  var sum = t.closest ? t.closest('details.menu>summary') : null;
  if(sum){ closeMenus(sum.parentNode); return; }
  if(!t.closest || !t.closest('details.menu')) closeMenus(null);

  var b = t.closest ? t.closest('button[data-act]') : null; if(!b) return;
  var a = b.getAttribute('data-act'), l = b.getAttribute('data-l');
  closeMenus(null);
  if(a==='prov-login'){
    var pid = b.getAttribute('data-p');
    return act(b, '로그인 시작', function(){
      return api('/api/providers/login', {provider: pid}).then(function(r){
        var url = r.login && r.login.auth_url;
        if(url){
          var w = window.open(url, '_blank');
          if(!w) toast('팝업이 차단되었습니다. 브라우저에서 팝업을 허용하세요.', true);
          startProvPoll();
        }
        return r;
      });
    });
  }
  if(a==='prov-refresh'){
    var pid2 = b.getAttribute('data-p');
    if(pid2==='agy') return agyRefresh(b);
    return providerRefresh(b, pid2);
  }
  if(a==='prov-cancel'){
    // 진행 중 로그인만 끝낸다(미연결 칸이라 지울 토큰이 없다). 같은 콜백 포트를 쓰는 다른 칸이 풀린다.
    var pidc = b.getAttribute('data-p');
    return act(b, '로그인 취소', function(){ return api('/api/providers/logout', {provider: pidc}); });
  }
  if(a==='prov-logout'){
    var pid3 = b.getAttribute('data-p'), pname3 = b.getAttribute('data-n') || pid3;
    if(!confirm(pname3+' 연결을 해제할까요?\n저장된 토큰을 삭제합니다. 다시 로그인해야 추적할 수 있습니다.')) return;
    return act(b, '연결 해제', function(){ return api('/api/providers/logout', {provider: pid3}); });
  }
  if(a==='copy'){ copy('cct '+l); return; }
  if(a==='fb-force'){ if(writeOn()) openSwitch(l); return; }
  if(a==='usage') return accountsRefresh(b, l+' 갱신', {label:l});
  if(a==='check') {
    var checked = false;
    return act(b, l+' 점검', function(){ return api('/api/check', {label:l}).then(function(r){ checked = true; return r; }); })
      .then(function(){ var ca = checked && acc(l), w = ca && checkWord(ca); if(w) toast(l+' 토큰 점검: '+w[1], w[0]!=='ok'); });
  }
  if(a==='use') return switchTo(b, l, '/api/use');
  if(a==='rename'){
    var n = prompt('새 라벨 (a-z0-9_)', l); if(n===null) return; n=n.trim().toLowerCase();
    var err = validLabel(n); if(err){ toast(err, true); return; }
    if(acc(n)){ toast(n+' 계정이 이미 있습니다.', true); return; }
    return act(b, '이름 변경', function(){ return api('/api/rename', {old:l, 'new':n}); });
  }
  if(a==='svc-fb'){
    if(!writeOn()) return;
    var fsvc = b.getAttribute('data-svc'), fon = b.getAttribute('data-on') === '1';
    return act(null, fsvc+' 429 폴백 '+(fon ? '켬' : '끔'), function(){
      return api('/api/svc-fallback', {service:fsvc, on:fon})
        .then(function(r){ SVC = r.services || SVC; renderServices(); return null; });
    });
  }
  if(a==='proxy-use') return switchTo(null, b.getAttribute('data-l'), '/api/proxy/use');
  if(a==='svc-use'){
    if(!writeOn()) return;
    var svc = b.getAttribute('data-svc');
    if(!confirm(l ? svc+' 서비스가 다음 호출부터 '+l+' 계정을 쓰게 할까요?' : svc+' 서비스의 계정 지정을 해제할까요?\n서비스 기본값(자체 설정)으로 돌아갑니다.')) return;
    return act(null, svc+' 계정 '+(l ? '→ '+l : '해제'), function(){
      return api('/api/svc-use', l ? {service:svc, label:l} : {service:svc, clear:true})
        .then(function(r){ SVC = r.services || SVC; renderServices(); return null; });
    });
  }
  if(a==='hide'){
    return act(b, l+' 카드 숨기기', function(){ return api('/api/hide', {label:l, hidden:true}); });
  }
  if(a==='unhide'){
    if(!writeOn()) return;
    return act(b, l+' 다시 보이기', function(){ return api('/api/hide', {label:l, hidden:false}); });
  }
  if(a==='rm'){
    if(!confirm(l+' 계정을 삭제할까요?\n지갑을 백업한 뒤 잠금 트랜잭션으로 삭제합니다.')) return;
    return act(b, l+' 삭제', function(){ return api('/api/rm', {label:l}); });
  }
});
document.addEventListener('keydown', function(e){
  if(e.key==='Escape'){ closeMenus(null); return; }
  // 임계 입력은 Enter 로도 저장한다(blur 위임 - 이중 발화 방지)
  if(e.key==='Enter' && e.target && (e.target.id==='in-warn' || e.target.id==='in-crit')) e.target.blur();
});
document.addEventListener('submit', function(e){
  if(e.target.classList && e.target.classList.contains('prov-code')){
    e.preventDefault();
    var pid = e.target.getAttribute('data-p');
    var input = e.target.querySelector('input');
    var codeVal = input.value.trim();
    if(!codeVal){ toast('코드가 비어 있습니다.', true); return; }
    input.value = '';
    var btn = e.target.querySelector('button[type=submit]');
    act(btn, '코드 확인', function(){ return api('/api/providers/code', {provider: pid, code: codeVal}); });
    return;
  }
  if(e.target.id!=='form-add') return; e.preventDefault();
  var l = el('add-label').value.trim().toLowerCase();
  var ow = el('add-ow').checked;
  var body = {label:l, token: el('add-token').value, overwrite: ow};
  el('add-token').value='';
  var err = validLabel(l); if(err){ toast(err, true); return; }
  if(!body.token){ toast('토큰이 비어 있습니다.', true); return; }
  var btn = e.target.querySelector('button[type=submit]');
  act(btn, l+' 등록', function(){ return api('/api/add', body); }).then(function(){ body.token=null; el('add-label').value=''; });
});
el('btn-refresh').addEventListener('click', function(){
  accountsRefresh(this, '전체 갱신', {all:true});
});
el('btn-off').addEventListener('click', function(){
  closeMenus(null);
  if(!confirm('cct off - 활성 계정을 해제할까요?\n라벨 없는 cct/claude 는 기본 계정으로 실행됩니다.')) return;
  act(null, '활성 해제', function(){ return api('/api/off', {}); });
});
el('sel-auto').addEventListener('change', function(){
  var v = +this.value;
  act(null, '자동 갱신 설정', function(){ return api('/api/settings', {auto_min:v}); })
    .then(function(){ toast(v===0 ? '자동 갱신 끔 - 수동 갱신만' : '자동 갱신 '+v+'분 (프로브가 사용량을 소비하므로 하한 15분)'); });
});
el('chk-write').addEventListener('change', function(){
  document.body.classList.toggle('write', this.checked);
  syncWrite();
  renderServices();
  try { sessionStorage.setItem('cct-write', this.checked ? '1':'0'); } catch(_){}
  toast(this.checked ? '편집 모드를 켰습니다. 토큰 값은 화면이나 로그에 표시하지 않습니다.' : '편집 모드를 껐습니다 (읽기 전용).');
});
el('sel-hist').addEventListener('change', function(){ HIST_HOURS = +this.value || 24; loadHist(); });
el('sel-tok-days').addEventListener('change', function(){ TOK_DAYS = +this.value || 30; loadTok(); });
el('btn-tok-scan').addEventListener('click', function(){
  this.disabled = true;
  api('/api/tokens/scan', {}).then(function(){ toast('재스캔 시작 - 디스크 읽기만, 프로브 0회'); return loadTok(); })
    .catch(function(e){ toast('재스캔 실패: '+e.message, true); renderTokMeta(); });
});
el('in-warn').addEventListener('blur', pushThresholds);
el('in-crit').addEventListener('blur', pushThresholds);
el('sel-notify').addEventListener('change', function(){
  var v = this.value, names = {off:'끔', crit:'위험만', warn:'주의부터'};
  api('/api/settings', {notify:v}).then(function(r){
    if(r.state) accept(r.state);
    toast('macOS 알림: '+(names[v]||v));
  }).catch(function(e){ toast('알림 설정 실패: '+e.message, true); syncSettings(); });
});

// ── GPT, Antigravity 상세 (#/provider/<카드>) ─────────────────────────────────────
// 서버가 읽은 요청 기록(/api/calls)을 프로젝트별, 모델별로 보인다. 응답 모양은 같고 기록의 이름과 설명만 다르다.
var PC_UNKNOWN = 'openai-unknown', PC_DAYS = 7, PC_SHOW = 10, PC_CARD_DAYS = 7;
var PC_ID = null, PC = null, PC_ERR = '', PC_ALL = {}, PC_SUMS = null, PC_STALE = false;   // 연 카드, 그 응답, 오류, 펼친 표, 카드마다의 합계, 합계를 새로 받지 못함
function detOpen(){ return !!(DET_LABEL || PC_ID || WK_OPEN); }
function pcPath(){ return '/api/calls?provider='+encodeURIComponent(PC_ID)+'&days='+PC_DAYS; }
function pcAgy(id){ return id === 'agy'; }
function pcLog(id){ return pcAgy(id) ? 'agy 대화 기록' : 'opencodex 요청 기록'; }
function pcTokens(r){ return r.input+r.cache_create+r.cache_read+r.output; }
function loadCalls(){
  return api('/api/calls?days='+PC_CARD_DAYS).then(function(r){ PC_SUMS = r; PC_STALE = false; }, function(){ PC_STALE = true; })
    .then(function(){ if(S && !detOpen()) renderProviders(); else MAIN_OLD = true; });      // 못 받은 이유는 상세에서 보인다
}
function loadPc(){
  var path = pcPath();
  return api(path).then(function(r){ if(PC_ID && path === pcPath()){ PC = r; PC_ERR = ''; renderPc(); } })
    .catch(function(e){ if(PC_ID && path === pcPath()){ PC_ERR = e.message; renderPc(); } });
}
// 기록을 지금 읽지 못하는 까닭. 읽고 있으면 빈 글
function pcTrouble(src, id){
  var last = src.read_at ? ' 아래는 '+mdhm(src.read_at*1000)+'까지 읽은 값입니다.' : src.since ? ' 아래는 전에 읽어 둔 값입니다.' : '';
  if(src.state === 'missing') return pcLog(id)+(pcAgy(id) ? ' 폴더를' : ' 파일을')+' 찾지 못했습니다.'+last;
  if(src.state === 'unreadable') return pcLog(id)+'을 읽지 못했습니다.'+last;
  if(src.state === 'off') return '요청 기록 읽기가 꺼져 있습니다 (--no-tokens).'+last;
  if(src.state === 'reading') return '기록을 읽는 중입니다. 아직 집계가 끝나지 않았습니다.';
  if(pcAgy(id)) return src.sessions_ok ? '' : 'agy 대화 목록을 읽지 못했습니다. 새 대화의 폴더를 잇지 못했습니다.';
  return src.sessions_ok ? '' : 'codex 세션 기록을 읽지 못했습니다. 새 요청의 봇, 작업 이름, 계정을 잇지 못했습니다.';
}
// 카드의 한 줄: 최근 7일 API 환산
function pcCardLine(id){
  if(!PC_SUMS) return PC_STALE ? '<span class="mi">'+PC_CARD_DAYS+'일 API 환산 <b>읽기 실패</b></span>' : '';
  var t = PC_SUMS.totals[id], src = PC_SUMS.sources[pcAgy(id) ? 'agy' : 'openai'], tied = t && PC_SUMS.linked.indexOf(id) >= 0, v;
  if(tied) v = pcBrief(t, src, id);
  else if(src.state === 'reading') v = '읽는 중';
  else if(pcTrouble(src, id) || src.bad_lines && !src.since) v = '읽기 실패';
  else v = (src.since && !pcAgy(id) ? '이어진 기록 없음' : '기록 없음')+(src.bad_lines ? ' (일부 읽기 실패)' : PC_STALE ? ' (갱신 실패)' : '');
  return '<span class="mi">'+PC_CARD_DAYS+'일 API 환산 <b>'+v+'</b></span>';
}
// 카드와 그 아래 한 줄에 적는 금액. 빠진 것이 있으면 온전한 합계처럼 보이지 않게 한다
function pcBrief(t, src, id){
  var lost = t.unread || src.bad_lines || pcTrouble(src, id);
  return pcTokens(t) || !lost ? pcCost(t)+(lost ? ' (일부 읽기 실패)' : PC_STALE ? ' (갱신 실패)' : '') : '읽기 실패';
}
// 금액 칸. 단가를 모르는 토큰은 0원으로 보이지 않게 따로 적는다
function pcCost(r){
  if(!r.unpriced) return pcTokens(r) ? usd(r.cost) : '-';
  return (r.cost ? usd(r.cost)+' + ' : '')+'단가 없음'+(r.cost ? ' '+fmtTok(r.unpriced) : '');
}
function pcNotes(r){
  return [r.unread ? '<span class="bad">토큰 읽기 실패 '+r.unread+'건</span>' : '', r.silent ? '토큰 기록 없음 '+r.silent+'건' : '',
          r.rough ? '토큰 수 어림 '+r.rough+'건' : ''].filter(Boolean).join(', ');
}
function pcTable(rows, key, title, name, sub){
  if(!rows.length) return '<p class="hint">이 기간에 이어진 요청이 없습니다.</p>';
  function td(label, v, cls){ return '<td role="cell" data-k="'+label+'"'+(cls ? ' class="'+cls+'"' : '')+'>'+v+'</td>'; }
  var rest = rows.length - PC_SHOW, heads = [title, '요청', '입력', '캐시 읽기', '출력', 'API 환산'];
  // 폰에서는 줄을 쌓아 보이느라 display 가 바뀐다. 표의 뜻이 사라지지 않게 role 을 함께 적는다
  return '<div class="dt-scroll" tabindex="0" role="region" aria-label="'+title+'별 표"><table class="tok-table dt-table pc-table" role="table"><thead><tr role="row">'
    + heads.map(function(h){ return '<th role="columnheader">'+h+'</th>'; }).join('')+'</tr></thead><tbody role="rowgroup">'
    + (PC_ALL[key] ? rows : rows.slice(0, PC_SHOW)).map(function(r){
      var known = pcTokens(r) > 0, blank = r.unread ? '읽기 실패' : '-', note = [esc(sub ? sub(r) : ''), pcNotes(r)].filter(Boolean).join(' - ');
      return '<tr role="row"><td role="rowheader" class="tm">'+esc(name(r))+(note ? '<small class="dim">'+note+'</small>' : '')+'</td>'
        + td('요청', r.requests.toLocaleString('en-US')) + td('입력', known ? fmtTok(r.input+r.cache_create) : blank)
        + td('캐시 읽기', known ? fmtTok(r.cache_read) : blank) + td('출력', known ? fmtTok(r.output) : blank)
        + td('API 환산', r.unread && !known ? blank : pcCost(r), 'tc') + '</tr>';
    }).join('') + '</tbody></table></div>'
    + (rest > 0 ? '<button class="btn sm ghost" type="button" data-pc-more="'+key+'" aria-expanded="'+!!PC_ALL[key]+'">'+(PC_ALL[key] ? '접기' : '나머지 '+rest+'개 펼치기')+'</button>' : '');
}
// 프로젝트 이름 아래 보조 글: 작업 이름과 띄운 봇. 부른 곳을 시각으로만 이었으면 추정이라 적고, 모르면 봇 자리를 비운다
function pcSub(r){
  var guess = !r.guessed ? '' : r.guessed < r.requests ? '누가 불렀는지 일부 추정' : '누가 불렀는지 추정';
  var who = callerTxt(r.callers, '부른 봇 ');
  return [r.task, who, who.indexOf('추정)') < 0 ? guess : ''].filter(Boolean).join(', ');
}
function pcCallers(){
  var g = PC.grades, all = GRADES.reduce(function(t, k){ return t+g[k]; }, 0);
  return (all ? '<p>누가 불렀나: '+GRADES.map(function(k){ return k+' '+g[k].toLocaleString('en-US')+'건'; }).join(', ')+'. ' : '<p>')
    + '실측은 폴더나 Orca의 파견 기록, '+(pcAgy(PC_ID) ? '호출 기록(cct-call)의 PID로 이은 것이고'
        : '호출 기록(cct-call)으로 이은 것입니다. 호출 기록은 호출 뒤 20초 안에 대화가 열리고 그사이에 다른 세션의 호출이 없을 때만 씁니다')+(pcAgy(PC_ID) ? ', ' : '. ')+'추정은 대화가 열리기 전 1분 안에 이 도구를 부른 세션이 하나뿐인 것입니다. 후보가 없거나 여럿이면 모름으로 두고 봇을 적지 않습니다.'
    + (PC.callers_ok ? '' : ' <span class="bad">부른 세션의 기록 일부를 읽지 못했습니다.</span>')+'</p>';
}
// 상세의 기간 단추
function daysSeg(who, now){
  return '<div class="dt-seg" role="group" aria-label="기간">'+[1, 7, 30].map(function(d){
    return '<button class="btn sm'+(now===d ? ' on' : '')+'" type="button" data-'+who+'-days="'+d+'" aria-pressed="'+(now===d)+'">'+daysTxt(d)+'</button>'; }).join('')+'</div>';
}
function daysTxt(d){ return d===1 ? '24시간' : d+'일'; }
function pcHtml(card){
  var agy = pcAgy(PC_ID), name = PC_ID === PC_UNKNOWN ? 'GPT (계정 모름)' : card ? card.name : PC_ID, usage = card && card.usage, w = usage && usage.windows || {};
  var seg = daysSeg('pc', PC_DAYS);
  var head = '<header class="topbar dt-top"><a class="dt-back" href="#">← 대시보드</a><div class="dt-acct">'+provLogo(agy ? 'agy' : 'openai')+'<h1>'+esc(name)+'</h1>'
    + (usage && usage.plan ? '<span class="badge acc">'+esc(usage.plan)+'</span>' : '')+'</div><div class="tctl">'+seg+'</div></header>';
  if(!PC) return head+'<p class="hint dt-loading">'+(PC_ERR ? '불러오기 실패: '+esc(PC_ERR) : '불러오는 중…')+'</p>';
  var t = PC.summary, src = PC.source, days = '최근 '+daysTxt(PC.days), span = days+', API 환산';
  var trouble = [PC_ERR ? '새 값을 불러오지 못했습니다: '+esc(PC_ERR) : '', esc(pcTrouble(src, PC_ID)),
                 src.bad_lines ? '형식이 달라 읽지 못한 줄이 '+src.bad_lines+'개 있습니다. '+(agy ? '' : '어느 계정인지 알 수 없어 ')+'아래 집계에서 뺐습니다.' : '',
                 PC_ID !== PC_UNKNOWN && !agy && src.since && PC.linked.indexOf(PC_ID) < 0 ? '이 카드의 계정으로 이을 근거를 아직 찾지 못했습니다. 0이 아니라 모르는 상태입니다. 요청은 <a href="#/provider/'+PC_UNKNOWN+'">계정 모름</a>에 있습니다.' : ''].filter(Boolean);
  var known = pcTokens(t) > 0, notes = pcNotes(t), blank = t.unread || trouble.length ? '미집계' : '-';
  return head + (trouble.length ? '<p class="pc-warn" role="status">'+trouble.join('<br>')+'</p>' : '')
    + '<div class="dt-tiles">' + (w['5h'] ? utilTile('5h', provWin(w['5h']), false) : '') + (w['7d'] ? utilTile('7d', provWin(w['7d']), true) : '')
    + tile('API 환산', !known ? blank : t.cost || !t.unpriced ? usd(t.cost) : '단가 없음', '', (known && t.unpriced ? '단가 없는 토큰 '+fmtTok(t.unpriced)+' 제외, ' : '')+'실제 청구액 아님')
    + tile('요청', t.requests || !trouble.length ? t.requests.toLocaleString('en-US') : blank, '', notes || days)
    + tile('토큰', known ? fmtTok(pcTokens(t)) : blank, '', !known ? days : '입력 '+fmtTok(t.input+t.cache_create)+', 캐시 읽기 '+fmtTok(t.cache_read)+', 출력 '+fmtTok(t.output)) + '</div>'
    + (PC_ID === PC_UNKNOWN ? '<p class="hint dt-foot">연결된 카드로 이을 근거가 없는 요청입니다. 카드에 없는 계정을 썼거나, 세션 기록을 남기지 않은 호출이거나, 거부된 요청입니다. 어느 계정인지 추측하지 않습니다.</p>' : '')
    + '<section class="panel"><div class="p-head"><h3>프로젝트별</h3><span class="hint">'+span+'</span></div><div class="p-body">'
    + pcTable(PC.projects, 'proj', '프로젝트', function(r){ return r.project; }, pcSub) + '</div></section>'
    + '<section class="panel"><div class="p-head"><h3>모델별</h3><span class="hint">'+span+'</span></div><div class="p-body">'
    + pcTable(PC.models, 'model', '모델', function(r){ return r.model; }) + '</div></section>'
    + '<div class="hint dt-foot"><p>이 맥의 '+pcLog(PC_ID)+'에 있는 것만 셉니다'+(src.since ? '('+mdhm(src.since*1000)+'부터)' : '')+'. 다른 기기, 웹, 앱에서 쓴 것은 여기에 없습니다. Claude 총액에도 더하지 않습니다.</p>'
    + (agy ? '<p>agy 기록에는 어느 계정으로 썼는지가 없습니다. 이 맥에서 계정을 바꿔 썼다면 그 기록까지 합한 값입니다.</p>'
           : '<p>응답의 주간 한도 초기화 시각이 카드 조회 값과 같은지로 계정을 가립니다. 인증 파일은 열지 않습니다.</p>')
    + pcCallers()
    + '<p>API 환산은 <a href="'+esc(PC.prices.url)+'" target="_blank" rel="noopener">'+esc(PC.prices.name)+' 공개 단가</a>('+esc(PC.prices.date)+' 확인)로 계산합니다. 입력에는 캐시 읽기가, 출력에는 추론 토큰이 겹치지 않게 한 번만 들어갑니다. '+(agy ? '캐시를 보관하는 요금은 기록에 없어 빠져 있습니다.' : '캐시 쓰기는 기록에 수가 있을 때만 더합니다.')+'</p>'
    + (t.rough ? '<p>토큰 수 어림: 기록이 캐시 읽기 수를 재지 못했거나 토큰 수를 어림한 요청입니다. 캐시 할인 없이 계산하므로 실제는 이보다 작을 수 있습니다.</p>' : '')+'</div>';
}
function renderPc(){
  setHtml(el('detail'), pcHtml(S && S.providers.filter(function(p){ return p.id === PC_ID; })[0]));
  tickAgo();
}
// ── 작업별 비용 (#/work) ─────────────────────────────────────
// 서버가 세 기록을 작업공간마다 모은 /api/work 를 그린다. 카드 상세와 같은 칸을 다르게 묶은 것이라 어디에도 더하지 않는다.
var WK_OPEN = false, WK = null, WK_ERR = '', WK_DAYS = 7, WK_ALL = false, WK_SHOW = 15;
var WK_COLS = [['claude', 'Claude'], ['openai', 'GPT'], ['agy', 'Antigravity']];
function wkPath(){ return '/api/work?days='+WK_DAYS+(WK_ALL ? '' : '&top='+WK_SHOW); }
// 이 기간에 받아 둔 답. 앞줄만 받은 것과 전체를 받은 것 가운데 새것
function wkSeen(){
  var few = NET['/api/work?days='+WK_DAYS+'&top='+WK_SHOW] || {}, all = NET['/api/work?days='+WK_DAYS] || {};
  return (all.okAt || 0) > (few.okAt || 0) ? all : few;
}
// 보이는 값이 방금 것이 아니면 그 시각을 적는다
function wkStamp(){
  var n = wkSeen();
  if(!WK || !n.at || !(WK_ERR || Date.now() - n.at > 10e3)) return '';
  return '<span class="dt-meta'+(WK_ERR ? ' bad">'+clock(n.at, true)+' 값' : '">'+agoTag(n.at)+' 값 - 불러오는 중')+'</span>';
}
function loadWk(){
  var path = wkPath();
  function mine(){ return WK_OPEN && path === wkPath(); }
  return api(path).then(function(r){ if(mine()){ WK = r; WK_ERR = ''; renderWk(); } })
    .catch(function(e){
      if(!mine()) return;
      WK_ERR = e.message;
      if(WK && WK.rows.length < WK.rows_total) WK_ALL = false;      // 나머지를 못 받았다 - 보이던 줄로 돌아간다
      renderWk();
    });
}
// 금액. 단가 없는 모델만 썼으면 0원 대신 그렇다고 적고, 그 토큰 수는 wkNotes 가 아래에 적는다
function wkCost(c){ return !c.tokens ? '-' : c.cost || !c.unpriced ? usd(c.cost) : '단가 없음'; }
function wkNotes(c){ return [c.guessed ? '그중 추정 '+usd(c.guessed) : '', c.unpriced ? '단가 없는 토큰 '+fmtTok(c.unpriced) : ''].filter(Boolean); }
function wkRow(r){
  var name = r.kind === 'work' ? r.task || r.place : r.kind === 'bot' ? '작업 없음' : r.kind === 'out' ? '작업공간과 봇 밖' : '모름';
  var note = r.kind === 'work' ? (r.task ? r.place : '') : r.kind === 'out' ? '다른 폴더나 서비스에서 쓴 것' : r.kind === 'unknown' ? '폴더도 부른 이도 기록에 없는 것' : '';
  function td(c, label, notes, cls){ return '<td role="cell"'+(cls || '')+' data-k="'+label+'">'+wkCost(c)+(notes.length ? '<small class="dim">'+notes.join('<br>')+'</small>' : '')+'</td>'; }
  return '<tr role="row"><td role="rowheader" class="tm">'+esc(name)+(note ? '<small class="dim">'+esc(note)+'</small>' : '')+'</td>'
    + '<td role="cell" class="wk-bot" data-k="부른 봇">'+(esc(callerTxt(r.bots, ' ').trim()) || '<span class="dim">'+(r.kind === 'unknown' ? '모름' : '기록 없음')+'</span>')+'</td>'
    + WK_COLS.map(function(c){ var v = r[c[0]]; return td(v, c[1], wkNotes({unpriced: v.unpriced})); }).join('')
    + td(r, '합계', wkNotes({guessed: r.guessed}), ' class="tc wk-sum"')+'</tr>';
}
function wkHtml(){
  var head = '<header class="topbar dt-top"><a class="dt-back" href="#">← 대시보드</a><div class="dt-acct"><h1>작업별 비용</h1>'+wkStamp()+'</div><div class="tctl">'+daysSeg('wk', WK_DAYS)+'</div></header>';
  if(!WK) return head+'<p class="hint dt-loading">'+(WK_ERR ? '불러오기 실패: '+esc(WK_ERR) : '불러오는 중…')+'</p>';
  var t = WK.total, rest = WK.rows_total - WK_SHOW, lost = WK.unknown, days = '최근 '+daysTxt(WK.days), from = Date.now()/1000 - WK.days*86400;
  function src(c){ return WK.sources[c[0]]; }
  var trouble = [WK_ERR ? '새 값을 불러오지 못했습니다: '+esc(WK_ERR) : '',
    WK.claude_ready ? '' : 'Claude 대화 기록을 아직 다 읽지 않았거나 읽기가 꺼져 있습니다(--no-tokens). Claude 비용이 실제보다 작을 수 있습니다.']
    .concat(WK_COLS.slice(1).map(function(c){
      var why = pcTrouble(src(c), c[0]), bad = src(c).bad_lines;
      return why || bad ? c[1]+': '+esc(why)+(bad ? ' 형식이 달라 읽지 못한 줄 '+bad+'개는 집계에서 뺐습니다.' : '') : '';
    })).filter(Boolean);
  function sum(name, c, note){
    return tile(name, wkCost(c), '', wkNotes(c).concat(c.unread ? '<span class="bad">토큰 읽기 실패 '+c.unread+'건</span>' : '', note).filter(Boolean).join(', ') || days);
  }
  return head + (trouble.length ? '<p class="pc-warn" role="status">'+trouble.join('<br>')+'</p>' : '')
    + '<div class="dt-tiles">'+sum('합계', Object.assign({}, t, {unread: 0}), lost ? '모름 '+wkCost(lost) : '')
    + WK_COLS.map(function(c){
        var s = src(c);
        return sum(c[1], t[c[0]], s && s.since > from ? mdhm(s.since*1000)+'부터의 기록' : '');
      }).join('')+'</div>'
    + '<section class="panel"><div class="p-head"><h3>작업</h3><span class="hint">'+days+', API 환산</span></div><div class="p-body">'
    + (WK.rows.length || lost ? '<div class="dt-scroll" tabindex="0" role="region" aria-label="작업별 비용 표"><table class="tok-table dt-table pc-table wk-table" role="table"><thead><tr role="row">'
        + ['작업', '부른 봇'].concat(WK_COLS.map(function(c){ return c[1]; }), '합계').map(function(h){ return '<th role="columnheader">'+h+'</th>'; }).join('')
        + '</tr></thead><tbody role="rowgroup">'+(WK_ALL ? WK.rows : WK.rows.slice(0, WK_SHOW)).concat(lost || []).map(wkRow).join('')+'</tbody></table></div>'
        : '<p class="hint">이 기간에 쓴 기록이 없습니다.</p>')
    + (rest > 0 ? '<button class="btn sm ghost" type="button" data-wk-more aria-expanded="'+WK_ALL+'">'+(WK_ALL ? '접기' : '나머지 '+rest+'개 펼치기')+'</button>' : '')
    + '</div></section><div class="hint dt-foot">'
    + '<p>작업은 Orca 작업공간 하나입니다. 작업공간에서 일하던 세션이 부른 것은 그 작업에 넣습니다. 봇이 작업공간 밖에서 쓴 것은 봇마다 "작업 없음"으로 모읍니다.</p>'
    + '<p>추정은 누가 불렀는지를 시각이나 출처표로 미루어 이은 비용입니다. 합계에 들어 있습니다. 모름은 나눠 넣지 않습니다.</p>'
    + '<p>각 상세의 비용을 작업별로 다시 묶은 것이라 다른 총액에 더하지 않습니다. Claude는 모든 계정 상세의 합이어서, 이 맥의 대화 기록만 세는 첫 화면의 비용과 다릅니다. 실제 청구액이 아닙니다.</p></div>';
}
function renderWk(){ setHtml(el('detail'), wkHtml()); tickAgo(); }
// ── 계정 상세 (#/account/<라벨>) ─────────────────────────────────────
// 세션 훅(cct-session-hook.sh) 기록으로 이 맥의 메시지를 계정에 귀속한 /api/account 를 그린다.
var DET = null, DET_LABEL = null, DET_RANGE = 24, DET_REQ = {};
var DET_SHOW = 10, DET_MORE = {};   // 긴 표 기본 노출 행 수 · 표별 펼침 상태(win: 기준 창 구간, ses: 세션)
var DET_STACK = 'model', DET_EXT = true, DET_LINE = true;   // 타임라인 필터: 쌓는 기준 · 외부 추정 · 사용률 선
var DET_DAYS = 7, WIN5 = 5*H;
var DET_ALL = false, DET_ERR = '', DET_DRAWN = null;   // 세션 전체를 받았는지 · 마지막 확인 실패 · 그래프로 그린 자료
var MAIN_OLD = false;                                 // 상세를 보는 동안 밀린 메인 화면 그리기
function detPath(l, all){ return '/api/account?label='+encodeURIComponent(l)+'&days='+DET_DAYS+(all ? '' : '&top='+DET_SHOW); }
function detWin(){ return DET && DET.window_sec ? DET.window_sec*1000 : WIN5; }      // 이 계정의 기준 창 길이(ms)
function detWinName(){ return DET && DET.window_kind === '7d' ? '7d' : '5h'; }
function modelName(m){
  var s = String(m||'').replace(/^claude-/, '').replace(/-\d{8}$/, '').split('-');
  if(!s[0]) return '-';
  return s[0].charAt(0).toUpperCase()+s[0].slice(1)+(s.length>1 ? ' '+s.slice(1).join('.') : '');
}
function modelColor(m){
  if(/opus/.test(m)) return 'var(--m-opus)';
  if(/sonnet/.test(m)) return 'var(--m-sonnet)';
  if(/haiku/.test(m)) return 'var(--m-haiku)';
  return 'var(--fg-dim)';
}
// ── 어디서 썼나 (세션 훅의 접속 출처 + 테일넷 기기 이름) ───────────────────
// 막대 폭은 기준 창(5h 또는 7d) 사용률 눈금(0-100%) 그대로다. 출처 몫 합 + 그 외 = 그 창의 최고 사용률.
var ORIGIN_LOCAL = 'Mac 직접', ORIGIN_UNKNOWN = 'Mac (출처 기록 전)';
var ORIGIN_PALETTE = ['#E8A87C', '#6FA04F', '#A07CC8', '#45B0A8', '#4E7FB8'];
function originColor(o){
  o = String(o).replace(/ · 원격$/, '');   // 장부의 원격 출처는 같은 기기의 세션과 같은 색
  if(o === ORIGIN_LOCAL) return 'var(--accent)';
  if(o === ORIGIN_UNKNOWN) return 'var(--fg-dim)';
  // 처음 본 순서대로 색을 준다 - 이름 해시는 기기 두 대가 같은 색에 걸렸다(laptop·desktop)
  if(!(o in ORIGIN_SEEN)) ORIGIN_SEEN[o] = Object.keys(ORIGIN_SEEN).length;
  return ORIGIN_PALETTE[ORIGIN_SEEN[o] % ORIGIN_PALETTE.length];
}
var ORIGIN_SEEN = {};
// parts: {실행 기기[ · 도구]: %p} - 프록시 기록의 사용률 증가분(측정), other: 그 외 %p(null = 기록 전이라 모름), peak: 0-1
// x: {untracked: 기록 시작 전에 이미 쓴 %p, est: {출처: 토큰으로 추정한 %p(프록시 기록 전 구간)},
//     extSplit: {장부 출처: 그 외 중 그 출처로 추정한 %p}}
function splitParts(parts, other, peak, x){
  x = x || {};
  var rows = [];
  var byVal = function(obj, extra){
    return Object.keys(obj || {}).map(function(o){ var r = {o: o, v: obj[o]}; for(var k in extra) r[k] = extra[k]; return r; })
      .filter(function(r){ return r.v >= 0.05; }).sort(function(a, b){ return b.v - a.v; });
  };
  if(x.untracked >= 0.05) rows.push({o: '기록 전', v: x.untracked, pre: true});
  rows = rows.concat(byVal(parts, {}), byVal(x.est, {est: true, tag: '추정'}));
  var est = x.extSplit || {}, estSum = 0;
  Object.keys(est).sort(function(a, b){ return est[b] - est[a]; }).forEach(function(o){
    estSum += est[o];
    if(est[o] >= 0.05) rows.push({o: o, v: est[o], est: true, tag: '장부 추정'});
  });
  var rest = (other === null || other === undefined) ? null : other - estSum;
  if(rest !== null && rest >= 0.05) rows.push({o: '그 외', v: rest, ext: true});
  if(!rows.length && peak > 0){
    // 출처를 하나도 모르면(기록 전에 끝난 창 등) 그 외(웹·앱)로 칠하지 않고 미상으로 둔다
    if(other === null || other === undefined) rows.push({o: '출처 미상', v: peak*100, pre: true, unknown: true});
    else rows.push({o: '그 외', v: peak*100, ext: true});
  }
  return rows;
}
function segStyle(r){
  if(r.ext) return '';
  if(r.pre) return 'background:var(--surface-3);box-shadow:inset 0 0 0 1px var(--line-strong)';
  if(r.est) return 'background:repeating-linear-gradient(135deg,'+originColor(r.o)+' 0 3px,transparent 3px 6px)';
  return 'background:'+originColor(r.o);
}
function splitBar(parts, other, peak, cls, x){
  var rows = splitParts(parts, other, peak, x);
  if(!rows.length) return '';
  var name = function(r){ return r.est ? r.o+' ('+r.tag+')' : r.o; };
  var num = function(r){ var n = Math.round(r.v); return n ? n+'%' : '1% 미만'; };
  var segs = rows.map(function(r){
    return '<i class="'+(r.ext ? 'ext' : '')+'" style="width:'+Math.min(100, r.v)+'%;'+segStyle(r)+'" title="'+esc(name(r))+' '+num(r)+'"></i>';
  }).join('');
  // 반올림해 0% 인 몫은 막대(툴팁)에만 남긴다
  var legend = rows.filter(function(r){ return Math.round(r.v) > 0; }).map(function(r){
    return '<span><i class="'+(r.ext ? 'ext' : '')+'" style="'+segStyle(r)+'"></i>'+esc(name(r))+' <b>'+Math.round(r.v)+'%</b></span>';
  }).join('');
  if((other === null || other === undefined) && !rows.some(function(r){ return r.unknown; })) legend += '<span class="dim" title="세션 기록(훅) 시작 전 구간이거나, 끝난 창이 아직 없어 1%당 토큰을 계산하지 못합니다(7d 창은 첫 주).">그 외 모름</span>';
  return '<div class="split '+(cls||'')+'"><div class="split-bar">'+segs+'</div>'+(legend ? '<div class="split-lg">'+legend+'</div>' : '')+'</div>';
}
// 외부 서비스 계정 지정(cct svc-ls, 오프라인). 서비스마다 상단 버튼 하나. 토큰은 오지 않는다.
var SVC = [];
function loadServices(){
  return api('/api/services').then(function(r){
    SVC = r.services || [];
    renderServices0();       // 메뉴의 계정 목록은 지갑에서 오므로 load() 도 상태를 받은 뒤 다시 그린다
  }).catch(function(){});
}
function svcLabelText(s){ return s.state === 'ok' ? s.label : s.state === 'unmatched' ? '지갑 불일치' : '미지정'; }
function renderServices(){
  var host = el('svc-host'); if(!host) return;
  var accs = (S && S.accounts || []).filter(function(a){ return a.token && !a.hidden; });
  host.innerHTML = servicesHtml(SVC, accs, writeOn());
}
// 서비스 버튼들(상단 바). svc = /api/services 행, accs = 고를 수 있는 계정, write = 편집 모드.
function servicesHtml(svc, accs, write){
  var dis = write ? '' : ' disabled';
  return (svc || []).map(function(s){
    var warn = s.state === 'unmatched', fb = s.fallback === true;
    var items = (accs || []).map(function(a){
      var cur = s.state === 'ok' && s.label === a.label;
      return '<button class="mi" type="button" data-act="svc-use" data-svc="'+esc(s.name)+'" data-l="'+esc(a.label)+'" data-needs-write'+dis
        + (cur ? ' aria-current="true"' : '')+'>'+esc(a.label)+(cur ? ' <span class="mono">지금</span>' : '')+'</button>';
    }).join('');
    return '<details class="menu svc"><summary class="btn'+(warn ? ' warn' : '')+'" role="button" title="'
      + esc(s.name+' 서비스가 쓸 계정을 고릅니다 (cct svc-use, 프로브 0회).'+(fb ? ' 429 때 cct 폴백 순서를 따릅니다.' : ''))+'">'
      + esc(s.name)+': '+esc(svcLabelText(s))+(fb ? ' ↻' : '')+'</summary><div class="pop">'
      + (warn ? '<p class="note">지정한 토큰이 지갑과 다릅니다(재발급 뒤 등). 다시 지정하세요.</p>' : '')
      + (items || '<p class="note">지정할 계정이 없습니다.</p>')
      + '<div class="sep"></div><button class="mi" type="button" role="menuitemcheckbox" aria-checked="'+(fb ? 'true' : 'false')
      + '" data-act="svc-fb" data-svc="'+esc(s.name)+'" data-on="'+(fb ? '0' : '1')+'" data-needs-write'+dis+'>'
      + (fb ? '✓ ' : '')+'429 때 폴백 순서 따르기 <span class="mono">cct 폴백</span></button>'
      + '<button class="mi" type="button" data-act="svc-use" data-svc="'+esc(s.name)+'" data-l="" data-needs-write'+dis+'>지정 해제 <span class="mono">서비스 기본값</span></button>'
      + '<p class="note">계정을 고르면 해당 서비스의 다음 호출부터 그 계정을 씁니다.'+(fb ? ' 429를 받으면 폴백 순서의 다음 계정으로 전환합니다.' : '')+(write ? '' : ' 편집 모드에서 바꿀 수 있습니다.')+'</p>'
      + '</div></details>';
  }).join('');
}

// "이 계정으로 전환" 하나(카드 버튼·프록시 띠 메뉴 공통): sticky + 프록시 전역 계정 + 헬퍼 모드 세션.
// 결과 안내(이 전환이 닿지 않는 런타임)는 토스트가 사라진 뒤에도 프록시 띠 메뉴에 남긴다.
var LAST_SWITCH = null;
// 전환의 화면 상태. 끝났다는 표시는 서버가 확인한 뒤에만 한다.
//   wait: 앞 작업이 끝나길 기다림, send: 서버가 처리 중, fail: 오류(일부만 바뀌었을 수 있다). 없으면 null
var SWT = null;
var ASK = null;                          // 확인창에서 묻는 전환 {label, path}
function switchTo(b, l, path){
  var px = PX && PX.installed && PX.epoch;
  ASK = {label: l, path: path};
  el('use-title').textContent = l+' 계정으로 전환할까요?';
  el('use-text').textContent = px
    ? '이 기기의 활성 계정과 전 기기 전역 계정을 함께 바꿉니다. 프록시를 거치는 런타임은 다음 요청부터 적용합니다. 서비스 지정 계정은 유지하고, 프롬프트 캐시는 새로 시작합니다.'
    : '활성 계정으로 기록합니다. 새 셸은 이 계정을 바로 씁니다. 열린 터미널은 cct refresh 가 필요합니다.';
  el('dlg-use').showModal();
}
// 갱신이나 다른 작업이 도는 중에 눌러도 버리지 않는다. 바로 "앞 작업 뒤 전환"을 보이고 끝나면 이어서 한다.
function useRun(l, path){
  if(busy){
    QUEUED = {label: l, path: path, at: Date.now()}; SWT = {label: l, phase: 'wait'};
    if(S) renderCards();
    return Promise.resolve();
  }
  var done = null, mine = SWT = {label: l, phase: 'send'};
  busy = true;
  if(S) renderCards();
  var slow = setTimeout(function(){ if(SWT === mine){ mine.slow = true; renderCards(); } }, 5e3);
  return api(path, {label: l}).then(function(r){
    done = r;
    if(r.proxy) PX = r.proxy;
    LAST_SWITCH = {label: l, notes: r.notes || []};
    SWT = null; accept(r.state);
    renderProxy(); render();
    if(S.degraded.length) load().catch(function(){});   // 전환은 됐지만 일부를 못 읽었다 - 30초를 기다리지 않는다
    impact(l);
    // 안내가 있으면 오래 띄운다. 끝났다는 말은 서버 응답 뒤인 여기서만 한다
    var extra = done.notes || [];
    toast((done.message || ('활성 계정: '+l))+(extra.length ? ' - '+extra.join(', ') : ' - 열린 터미널에서는 cct refresh'), false, extra.length ? 9000 : 0);
  }).catch(function(e){
    var bad = SWT = {label: l, phase: 'fail', msg: e.message, unsure: true};
    toast(l+' 계정 전환 실패: '+e.message, true);
    // 일부만 바뀌었거나 답만 끊겼을 수 있어 실제 상태를 다시 읽는다. 읽기 전에는 그대로라고 말하지 않는다
    return api('/api/state').then(function(st){ bad.unsure = false; accept(st); render(); }, function(){}).then(function(){ return load(); })
      .catch(function(){}).then(function(){ if(S) renderCards(); });
  }).then(function(){ clearTimeout(slow); busy = false; return runQueued(); });
}
// 전환이 확인된 순간만 한 번 멈칫하고 테두리가 퍼진다. 장식이라 처리나 다음 조작을 기다리게 하지 않는다(CSS 가 움직임 줄이기를 따른다).
function impact(l){
  each(el('cards'), 'article.acct.is-active', function(n){
    if(n.getAttribute('data-l') !== l) return;
    n.classList.add('hit');
    n.addEventListener('animationend', function(){ n.classList.remove('hit'); }, {once: true});
  });
}

// 로컬 프록시 전역 계정(cct proxy state, 오프라인). 설치 안 됐으면 버튼을 숨긴다. 토큰은 오지 않는다.
var PX = null;
function loadProxy(){
  return api('/api/proxy').then(function(r){
    var was = pxCardKey(PX);
    PX = r;
    renderProxy0();
    // 활성 카드의 "이 계정으로 전환"/"강제 전환" 버튼은 전역 계정(프록시 up 여부 무관)에 따라 달라진다
    if(was !== pxCardKey(PX) && S && !menuOpen()) renderCards();
  }).catch(function(){ var was = pxCardKey(PX); PX = null; renderProxy(); if(was && S && !menuOpen()) renderCards(); });
}
function pxCardKey(px){ return px && px.installed && px.epoch && px.label ? px.label : ''; }
function renderProxy(){
  var host = el('proxy-host'); if(!host) return;
  var accs = (S && S.accounts || []).filter(function(a){ return a.token && !a.hidden; });
  setHtml(host, proxyHtml(PX, accs, writeOn(), Math.floor(Date.now()/1000)));
}
// 기기 상태: 적용 (epoch, version)이 마스터와 같으면 적용됨, 다르면 대기, 마지막 접속 40초 넘으면 끊김.
function proxyPeerState(p, px, now){
  if(!p || !p.last_seen || now - p.last_seen > 40) return 'off';
  return (p.acked_epoch === px.epoch && p.acked === px.version) ? 'ok' : 'wait';
}
var PX_STATE_TEXT = {ok:'적용 완료', wait:'대기', off:'연결 끊김'};
function proxyHtml(px, accs, write, now){
  // 설치 안 됨·상태 파일 없음·프록시 응답 없음이면 숨긴다(스펙 3절)
  if(!px || !px.installed || !px.epoch || px.proxy !== 'up') return '';
  var dis = write ? '' : ' disabled';
  var down = false;
  var peers = (px.status && px.status.peers) || {};
  var alias = px.names || {};                    // 서버가 붙인 기기 별칭(로컬 표에 있는 기기만)
  var shown = function(n){ return alias[n] || n; };
  var names = Object.keys(peers).sort(function(a, b){ return shown(a).localeCompare(shown(b)); });
  var dots = names.map(function(n){
    var st = proxyPeerState(peers[n], px, now);
    return '<span class="pxdot '+st+'" aria-hidden="true"></span>';
  }).join('');
  var items = (accs || []).map(function(a){
    var cur = px.label === a.label;
    return '<button class="mi" type="button" data-act="proxy-use" data-l="'+esc(a.label)+'"'+(cur ? ' disabled aria-current="true"' : ' data-needs-write'+dis)+'>'
      + esc(a.label)+(cur ? ' <span class="mono">지금</span>' : '')+'</button>';
  }).join('');
  var dev = names.map(function(n){
    var st = proxyPeerState(peers[n], px, now);
    return '<p class="note pxrow"><span class="pxdot '+st+'" aria-hidden="true"></span>'+esc(shown(n))+' - '+PX_STATE_TEXT[st]+'</p>';
  }).join('');
  return '<details class="menu svc"><summary class="btn'+(down ? ' warn' : '')+'" role="button" title="'
    + esc('전 기기 전역 계정을 고릅니다 (cct proxy use, 프로브 0회) - v'+px.version+(px.reason ? ', '+px.reason : ''))+'">'
    + '전역: '+esc(px.label || '-')+(down ? ' (프록시 응답 없음)' : '')+dots+'</summary><div class="pop">'
    + (items || '<p class="note">고를 계정이 없습니다.</p>')
    + (dev ? '<div class="sep"></div>'+dev : '')
    + proxyErrorsHtml(px.errors)
    + '<p class="note">계정을 고르면 카드의 "이 계정으로 전환"과 같게 동작합니다. 이 기기의 활성 계정을 바꾸고, 프록시를 거치는 모든 기기의 런타임은 다음 요청부터 이 계정을 씁니다. 서비스 지정 계정은 유지합니다.'+(write ? '' : ' 편집 모드에서 바꿀 수 있습니다.')+'</p>'
    + switchNotesHtml(LAST_SWITCH)
    + '</div></details>';
}

// 최근 24시간에 실패한 요청(종류별). 부른 쪽이 스스로 끊은 것은 서버가 뺀다.
function proxyErrorsHtml(errs){
  if(!errs || !errs.length) return '';
  return '<div class="sep"></div><p class="note">최근 24시간 실패: '
    + errs.slice(0,4).map(function(e){ return esc(e.err)+' '+e.n+'건'; }).join(', ')+(errs.length>4 ? ' 외 '+(errs.length-4)+'종류' : '')+'</p>';
}
function switchNotesHtml(ls){
  if(!ls) return '';
  var rows = ls.notes || [];
  if(!rows.length) return '';
  return '<div class="sep"></div><p class="note">마지막 전환 → '+esc(ls.label)+'</p>'
    + rows.map(function(t){ return '<p class="note">'+esc(t)+'</p>'; }).join('');
}

var SPLIT = {};
function loadSplit(){
  return api('/api/split').then(function(r){
    var next = r.split || {};
    if(next === SPLIT || JSON.stringify(next) === JSON.stringify(SPLIT)) return;
    SPLIT = next;
    if(S && !menuOpen() && !DRAG) renderCards();
  }).catch(function(){});
}
function cardSplit(a){
  var sp = SPLIT[a.label];
  if(!sp || !(sp.peak > 0)) return '';
  return '<div class="ac-split"><span class="k">'+(sp.kind==='7d' ? '7d' : '5h')+' 출처</span>'
    + splitBar(sp.origins, sp.other, sp.peak, 'sm', {untracked: sp.untracked, est: sp.origins_est, extSplit: sp.ext_split})+'</div>';
}
function toneOf(p){ return p>=CRIT_AT ? 'bad' : p>=WARN_AT ? 'warn' : 'ok'; }
function hm(ts){ return clock(ts, false); }
function mdhm(ts){ var d=new Date(ts); return (d.getMonth()+1)+'/'+d.getDate()+' '+hm(ts); }
function durTxt(sec){ var h=Math.floor(sec/3600), m=Math.round(sec%3600/60); return h ? h+'시간 '+m+'분' : m+'분'; }
function detRoute(){
  var m = /^#\/account\/([a-z0-9_]+)$/.exec(location.hash), p = /^#\/provider\/([a-z0-9-]+)$/.exec(location.hash), w = location.hash === '#/work';
  el('main').hidden = !!(m || p || w); el('detail').hidden = !(m || p || w);
  if(w !== WK_OPEN){ WK_OPEN = w; WK_ALL = false; WK_ERR = ''; WK = w && wkSeen().data || null; if(w) window.scrollTo(0, 0); }
  if((p && p[1]) !== PC_ID){ PC_ID = p && p[1]; PC = PC_ID && (NET[pcPath()] || {}).data || null; PC_ERR = ''; PC_ALL = {}; if(p) window.scrollTo(0, 0); }
  if(!m) DET_LABEL = null;
  if(p || w){ loadDetail(); renderDetail(); return; }
  if(!m){ if(MAIN_OLD) render(); return; }
  if(DET_LABEL !== m[1]){
    DET_LABEL = m[1]; DET_REQ = {}; DET_MORE = {}; DET_ALL = false; DET_ERR = '';
    DET = (NET[detPath(m[1])] || {}).data || null;    // 전에 본 값이 있으면 그 시각과 함께 먼저 보이고 확인한다
    window.scrollTo(0, 0);
  }
  loadDetail(); renderDetail();            // 묻기 시작한 뒤에 그려야 "확인 중"이 보인다
}
function loadDetail(){
  if(WK_OPEN) return loadWk();
  if(PC_ID) return loadPc();
  var l = DET_LABEL, all = DET_ALL; if(!l) return Promise.resolve();
  var late = setTimeout(function(){ if(l === DET_LABEL) renderDetail(); }, 1500);   // 답이 늦으면 지금 값의 시각을 보인다
  return api(detPath(l, all)).finally(function(){ clearTimeout(late); }).then(function(r){
    if(l !== DET_LABEL || all !== DET_ALL) return;
    DET = r; DET_ERR = ''; renderDetail();
  }).catch(function(e){
    if(l !== DET_LABEL || all !== DET_ALL) return;
    DET_ERR = e.message;
    if(all && DET && DET.sessions.length < DET.sessions_total) DET_ALL = DET_MORE.ses = false;   // 나머지를 못 받았다 - 보이던 10줄과 그 시각으로 돌아간다
    renderDetail(); toast('상세 불러오기 실패: '+e.message, true);
  });
}
// 누를 것 같은 카드의 상세를 낮은 순위로 미리 받는다. 서버가 메모리에서 답하고 프로브는 없다.
function prefetch(l){
  var n = l && NET[detPath(l)];
  if(!l || (n && (n.wait || Date.now() - n.okAt < 5e3))) return;
  if(navigator.connection && navigator.connection.saveData === true) return;
  api(detPath(l), undefined, true).catch(function(){});
}
function detStamp(){
  var n = NET[detPath(DET_LABEL, DET_ALL)] || {}, at = n.at;
  if(!DET || !at) return '';
  if(DET_ERR) return '<span class="dt-meta bad">'+clock(at, true)+' 값 - 다시 확인하지 못했습니다</span>';
  return Date.now() - at > 10e3 && n.wait ? '<span class="dt-meta">'+agoTag(at)+' 값 - 불러오는 중</span>' : '';
}
function tile(k, v, bar, d){
  return '<div class="dt-tile"><span class="k">'+k+'</span><span class="v">'+v+'</span>'+(bar||'')+'<span class="d">'+d+'</span></div>';
}
function utilTile(name, w, withDate){
  if(!w || w.u===null || w.u===undefined) return tile(name, '-', '', '미확인');
  var p = Math.round(w.u*100);
  return tile(name+'<i class="st '+toneOf(p)+'"></i>', p+'<small>%</small>',
    '<div class="dt-bar"><i style="width:'+Math.min(100,p)+'%;background:var(--'+toneOf(p)+')"></i></div>',
    w.r ? '초기화 '+clock(w.r, withDate)+', '+remaining(w.r)+' 남음' : '초기화 -');
}
function detHead(a){
  var l = DET_LABEL, badges = '';
  if(a && a.isActive) badges += '<span class="badge acc"><i class="dot on"></i>활성</span>';
  if(a && a.isDefault) badges += '<span class="badge">기본</span>';
  var fail = a ? failWord(a) : '', ck = a ? checkWord(a) : null;
  if(fail) badges += '<span class="badge bad">'+fail+'</span>';
  if(a && a.w5 && a.w5.s==='rejected') badges += '<span class="badge bad">5h 차단</span>';
  var meta = a ? '<span class="dt-meta">org <b>'+esc(a.org||'-')+'</b>, 7d 초기화 <b>'+(a.w7&&a.w7.r?clock(a.w7.r,true):'-')
    +'</b>, 마지막 조회 <b>'+(a.probeAt?agoTag(a.probeAt):'-')
    +'</b>, 토큰 점검 <b class="'+ck[0]+'">'+ck[1]+'</b>'+(a.check&&a.check.at?' '+agoTag(a.check.at):'')+'</span>' : '';
  var dis = a && a.token ? '' : ' disabled';
  return '<header class="topbar dt-top"><a class="dt-back" href="#">← 대시보드</a>'
    + '<div class="dt-acct">'+provLogo('claude')+'<h1>'+esc(l)+'</h1>'+badges+meta+detStamp()+'</div>'
    + '<div class="tctl"><button class="btn sm" data-act="check" data-l="'+esc(l)+'"'+dis+'>토큰 점검</button>'
    + '<button class="btn sm" data-act="usage" data-l="'+esc(l)+'"'+dis+' title="사용률을 갱신합니다 (cct usage, 프로브라 사용량을 소비합니다).">갱신</button></div></header>';
}
function detTiles(a){
  var ins = DET ? DET.insights : {}, sum = DET ? DET.summary : null;
  var eta = ins && ins.eta_5h ? ms(ins.eta_5h) : null;
  var etaTile = eta
    ? tile(detWinName()+' 도달 예상', mdhm(eta), '', '최근 조회 두 번의 속도 유지 시')
    : tile(detWinName()+' 도달 예상', '-', '', '이 속도면 초기화 전에 닿지 않거나 조회 기록이 부족합니다.');
  return '<div class="dt-tiles">'
    + utilTile('5h', a && a.w5, false) + utilTile('7d', a && a.w7, true) + utilTile(WIN7F, a && a.wf, true)
    + etaTile + planTile(sum)
    + '</div>';
}
// 이번 달 API 환산과 월 구독료 대비 배수. 구독료는 계정별 설정(서버 state)에 둔다.
function planTile(sum){
  var p = DET && DET.plan;
  if(!p) return tile('이번 달 API 환산', '-', '', '불러오는 중');
  var mult = p.multiple===null || p.multiple===undefined ? '' : ', 구독료 대비 <b>'+p.multiple.toFixed(p.multiple<1 ? 2 : 1)+'배</b>';
  var form = '<form class="dt-plan"><span>월 구독료 $</span><input type="number" min="1" max="10000" step="1" value="'+(p.usd||'')+'" placeholder="미입력" aria-label="월 구독료(USD)">'
    + '<button class="btn sm" type="submit">저장</button></form>';
  return tile('이번 달 API 환산', usd(p.month_cost), '',
    (p.usd ? '구독료 $'+p.usd.toLocaleString('en-US')+mult : '구독료를 입력하면 배수를 보여줍니다')
    + (sum ? '<br>최근 '+DET_DAYS+'일 요청 '+sum.requests+', 세션 '+sum.sessions : '') + form);
}
// 사용률 선 + 모델별 토큰 막대 + 외부 사용 음영 + 한도 도달 점
// 장부 출처마다 SVG 빗금 패턴 id 를 하나씩 준다(출처 이름은 id 에 못 쓰는 글자가 있다)
var HATCH = {};
function hatchIds(src){ if(!(src in HATCH)) HATCH[src] = Object.keys(HATCH).length; return HATCH[src]; }
// 외부 사용을 토큰 단위로 15분 칸에 얹는다. 같은 창의 연속한 사용률 기록 두 점 사이에서
// (사용률 증가분 - 그 사이 이 맥 토큰을 %p 로 바꾼 값)을 1%당 토큰으로 되돌려 그 사이 칸들에 고르게 나눈다.
// 기록 간격이 길면 평평하게 퍼진다 - 언제가 아니라 그 구간에 대략 얼마인지를 보여 준다.
function extBuckets(hist, buckets, bsec, perPct){
  var out = {};
  if(!perPct) return out;
  var byAt = {};
  buckets.forEach(function(b){ byAt[b.at*1000] = b.tokens; });
  for(var i=1;i<hist.length;i++){
    var a = hist[i-1], b = hist[i];
    if(a.r !== b.r || !(b.u > a.u)) continue;
    var first = Math.floor(a.at/bsec)*bsec, slots = [], local = 0;
    for(var t = first; t < b.at; t += bsec){ slots.push(t); local += byAt[t] || 0; }
    var extPct = (b.u - a.u)*100 - local/perPct;
    if(extPct < 0.5 || !slots.length) continue;          // 0.5%p 미만은 추정 잡음으로 본다
    var per = extPct*perPct/slots.length;
    slots.forEach(function(t){ out[t] = (out[t] || 0) + per; });
  }
  return out;
}
function detChart(){
  var host = el('dt-chart'); if(!host || !DET) return;
  var W = Math.max(560, host.clientWidth), Hh = 250, L = 36, R = 8, T = 10, B = 24;
  var iw = W-L-R, ih = Hh-T-B, now = Date.now(), t0 = now - DET_RANGE*H;
  function X(t){ return L + (t-t0)/(now-t0)*iw; }
  function Y(u){ return T + ih - ih*Math.max(0, Math.min(1, u)); }
  var bsec = DET.bucket_sec*1000, bw = Math.max(1, bsec/(now-t0)*iw);
  var bk = DET.buckets.filter(function(b){ return b.at*1000 >= t0 - bsec; });
  var d7 = DET.window_kind === '7d', WINL = detWin();
  var hist = DET.history.map(function(h){ return {at:h[0]*1000, u:d7 ? h[2] : h[1], r:d7 ? h[5] : h[4]}; })
                        .filter(function(h){ return h.u!==null && h.u!==undefined && h.at >= t0 - WINL; });
  // 1%당 토큰은 끝난 창으로 잡았을 때만 쓴다(서버가 그 외를 미상으로 둔 경우와 같은 판단).
  // 기록 시작 전 증가는 출처를 알 수 없으니 그 직전 조회만 기준점으로 남기고 뺀다.
  var perPct = DET.insights && DET.insights.per_pct_basis === 'closed' ? DET.insights.tokens_per_pct : null;
  var tsMs = DET.tracking_since ? DET.tracking_since*1000 : null;
  var histExt = tsMs === null ? hist
    : hist.filter(function(h){ return h.at <= tsMs; }).slice(-1).concat(hist.filter(function(h){ return h.at > tsMs; }));
  var ext = DET_EXT ? extBuckets(histExt, DET.buckets, bsec, perPct) : {};
  var maxTok = 1;
  bk.forEach(function(b){ maxTok = Math.max(maxTok, b.tokens + (ext[b.at*1000] || 0)); });
  Object.keys(ext).forEach(function(t){ if(+t >= t0 - bsec && !bk.some(function(b){ return b.at*1000 === +t; })) maxTok = Math.max(maxTok, ext[t]); });
  var s = '';
  [0,.25,.5,.75,1].forEach(function(p){
    s += '<line x1="'+L+'" x2="'+(W-R)+'" y1="'+Y(p)+'" y2="'+Y(p)+'" stroke="var(--line-soft)"/>'
      + '<text x="'+(L-5)+'" y="'+(Y(p)+3.5)+'" fill="var(--fg-dim)" font-size="10" text-anchor="end">'+(p*100)+'%</text>';
  });
  // 외부 사용 음영: 같은 창의 연속 조회 사이 사용률이 올랐는데 그 사이 로컬 토큰이 0
  for(var i=1;i<hist.length && DET_EXT && !perPct;i++){   // 1%당 토큰을 모르면 예전처럼 구간 음영만
    var a = hist[i-1], b = hist[i];
    if(a.r !== b.r || b.u - a.u < 0.02 || b.at < t0) continue;
    var local = bk.some(function(x){ var t=x.at*1000; return t+bsec > a.at && t < b.at && x.tokens > 0; });
    if(!local) s += '<rect x="'+X(Math.max(a.at,t0))+'" y="'+T+'" width="'+Math.max(2, X(b.at)-X(Math.max(a.at,t0)))+'" height="'+ih+'" fill="var(--ext)"/>';
  }
  DET.windows.forEach(function(w){
    var st = (w.reset*1000) - WINL;
    if(st > t0) s += '<line x1="'+X(st)+'" x2="'+X(st)+'" y1="'+T+'" y2="'+(T+ih)+'" stroke="var(--line-strong)" stroke-dasharray="2 3"/>';
  });
  var slots = {};
  bk.forEach(function(b){ slots[b.at*1000] = b; });
  Object.keys(ext).forEach(function(t){ if(+t >= t0 - bsec && !slots[t]) slots[t] = {at: +t/1000, tokens: 0, models: {}, origins: {}}; });
  Object.keys(slots).forEach(function(t){
    var b = slots[t], x = X(b.at*1000), y0 = T+ih;
    var parts = DET_STACK === 'origin' ? (b.origins || {}) : b.models;
    var colorOf = DET_STACK === 'origin' ? originColor : modelColor;
    Object.keys(parts).sort().forEach(function(m){
      var h = ih*.55*parts[m]/maxTok; if(h <= 0) return; y0 -= h;
      s += '<rect x="'+(x+bw*.1)+'" y="'+y0+'" width="'+Math.max(1, bw*.8)+'" height="'+h+'" fill="'+colorOf(m)+'" opacity=".78"/>';
    });
    var e = ext[b.at*1000];
    if(e){
      // 장부에 그 시간 활동이 있던 출처가 있으면 그 출처 색 빗금, 없으면 그 외(노란 빗금)
      var srcs = (DET.ext_attr || {})[String(b.at)] || [];
      var per = e/Math.max(1, srcs.length);
      (srcs.length ? srcs : [null]).forEach(function(src){
        var he = ih*.55*per/maxTok; y0 -= he;
        var pid = src === null ? 'dt-hatch' : 'dt-hatch-'+hatchIds(src);
        s += '<rect x="'+(x+bw*.1)+'" y="'+y0+'" width="'+Math.max(1, bw*.8)+'" height="'+he+'" fill="url(#'+pid+')" stroke="'+(src === null ? 'var(--warn)' : originColor(src))+'" stroke-opacity=".55" stroke-width=".6"/>';
      });
    }
  });
  // 사용률 선: 창이 바뀌면 이전 창 초기화 시각에 0 으로 떨어뜨린다
  var pts = [], prev = null;
  hist.forEach(function(h){
    if(prev && h.r !== prev.r && prev.r && prev.r*1000 <= h.at){
      pts.push([prev.r*1000, prev.u], [prev.r*1000, 0], [Math.max(prev.r*1000, h.r*1000 - WINL), 0]);
    }
    pts.push([h.at, h.u]); prev = h;
  });
  if(prev) pts.push([prev.r && prev.r*1000 < now ? prev.r*1000 : now, prev.u]);
  pts = pts.filter(function(p){ return p[0] >= t0; });
  if(pts.length > 1 && DET_LINE)
    s += '<path d="'+pts.map(function(p,j){ return (j?'L':'M')+X(p[0]).toFixed(1)+' '+Y(p[1]).toFixed(1); }).join(' ')+'" fill="none" stroke="var(--fg)" stroke-width="1.5"/>';
  DET.windows.forEach(function(w){
    if(w.hit_at && w.hit_at*1000 >= t0) s += '<circle cx="'+X(w.hit_at*1000)+'" cy="'+Y(1)+'" r="4" fill="var(--bad)"><title>한도 도달 '+mdhm(w.hit_at*1000)+'</title></circle>';
  });
  var ticks = [];
  if(DET_RANGE <= 24){
    for(var t = Math.ceil(t0/(3*H))*(3*H); t < now; t += 3*H) ticks.push([t, pad(new Date(t).getHours())+':00']);
  } else {
    // 날짜 단위로 넘긴다 - 고정 24h 를 더하면 DST 해제일(25h)에 같은 자정으로 되돌아가 끝나지 않는다
    var d = new Date(t0); d.setHours(0,0,0,0); if(d.getTime() < t0) d.setDate(d.getDate()+1);
    for(; d.getTime() < now; d.setDate(d.getDate()+1)) ticks.push([d.getTime(), (d.getMonth()+1)+'/'+d.getDate()]);
  }
  ticks.forEach(function(k){
    s += '<text x="'+X(k[0])+'" y="'+(Hh-7)+'" fill="var(--fg-dim)" font-size="10" text-anchor="middle">'+k[1]+'</text>';
  });
  if(!hist.some(function(h){ return h.at >= t0; }))
    s += '<text class="dt-empty" x="'+(L+iw/2)+'" y="'+(T+18)+'" text-anchor="middle">이 기간에 사용률 조회 기록이 없습니다. 카드의 갱신이나 자동 갱신으로 쌓입니다.</text>';
  s += '<rect class="dt-hit" x="'+L+'" y="'+T+'" width="'+iw+'" height="'+ih+'" fill="transparent"/>';
  function hatch(id, color){
    return '<pattern id="'+id+'" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
      + '<rect width="5" height="5" fill="'+color+'" opacity=".14"/><line x1="0" y1="0" x2="0" y2="5" stroke="'+color+'" stroke-width="2" opacity=".8"/></pattern>';
  }
  var defs = '<defs>'+hatch('dt-hatch', 'var(--warn)')
    + Object.keys(HATCH).map(function(src){ return hatch('dt-hatch-'+HATCH[src], originColor(src)); }).join('')+'</defs>';
  host.innerHTML = '<svg width="'+W+'" height="'+Hh+'" viewBox="0 0 '+W+' '+Hh+'">'+defs+s+'</svg>';
  var hit = host.querySelector('.dt-hit'), tip = el('dt-tip');
  hit.onmousemove = function(e){
    var r = host.querySelector('svg').getBoundingClientRect(), t = t0 + (e.clientX - r.left - L)/iw*(now-t0);
    var b = bk.filter(function(x){ return x.at*1000 <= t && t < x.at*1000 + bsec; })[0];
    var h = null; hist.forEach(function(x){ if(x.at <= t) h = x; });
    var rows = '<b>'+mdhm(t)+'</b>'+(h ? ' - '+(d7 ? '7d ' : '5h ')+pct(h.u)+' <span class="hint">('+ago(h.at)+' 조회)</span>' : '');
    if(b){
      var tp = DET_STACK === 'origin' ? (b.origins || {}) : b.models;
      rows += '<br>'+Object.keys(tp).map(function(m){ return (DET_STACK === 'origin' ? esc(m) : modelName(m))+' '+fmtTok(tp[m]); }).join(', ')+' - '+usd(b.cost);
    }
    var eb = b ? ext[b.at*1000] : ext[Math.floor(t/bsec)*bsec];
    if(eb){
      var es = (DET.ext_attr || {})[String((b ? b.at*1000 : Math.floor(t/bsec)*bsec)/1000)] || [];
      rows += '<br><span class="warn">외부 사용 추정 ≈ '+fmtTok(eb)+'</span> <span class="hint">'
        + (es.length ? '- 장부 활동: '+es.map(esc).join(', ') : '(사용률 증가 중 이 맥 토큰으로 설명할 수 없는 몫, 장부 활동 없음 = 그 외)')+'</span>';
    }
    tip.innerHTML = rows; tip.hidden = false;
    tip.style.left = Math.min(e.clientX+12, innerWidth-260)+'px'; tip.style.top = (e.clientY+12)+'px';
  };
  hit.onmouseleave = function(){ tip.hidden = true; };
}
function detLegend(){
  var ms_ = {}, byOrigin = DET_STACK === 'origin';
  DET.buckets.forEach(function(b){ Object.keys(byOrigin ? (b.origins || {}) : b.models).forEach(function(m){ ms_[m] = 1; }); });
  return Object.keys(ms_).sort().map(function(m){
      return '<span><i class="sw" style="background:'+(byOrigin ? originColor(m) : modelColor(m))+'"></i>'+esc(byOrigin ? m : modelName(m))+'</span>'; }).join('')
    + (DET_LINE ? '<span><i class="sw" style="background:var(--fg)"></i>'+detWinName()+' 사용률</span>' : '')
    + (DET_EXT ? '<span><i class="sw ext"></i>외부 사용 추정'+(DET.insights && DET.insights.per_pct_basis === 'closed' ? ' (토큰 환산)' : ' (구간 표시)')+'</span>' : '')
    + '<span><i class="sw" style="background:var(--bad);border-radius:50%"></i>한도 도달</span>';
}
function detFilters(){
  return '<span class="dt-seg" role="group" aria-label="막대 쌓는 기준">'
    + '<button class="btn sm'+(DET_STACK==='model'?' on':'')+'" data-stack="model" aria-pressed="'+(DET_STACK==='model')+'">모델별</button>'
    + '<button class="btn sm'+(DET_STACK==='origin'?' on':'')+'" data-stack="origin" aria-pressed="'+(DET_STACK==='origin')+'">출처별</button></span>'
    + '<label class="swlabel"><input type="checkbox" data-chart="ext"'+(DET_EXT?' checked':'')+'><span>외부 사용 추정</span></label>'
    + '<label class="swlabel"><input type="checkbox" data-chart="line"'+(DET_LINE?' checked':'')+'><span>'+detWinName()+' 선</span></label>';
}
// 긴 표는 최근 DET_SHOW 행만 두고 나머지는 접는다. 펼침 상태는 재렌더에도 유지하고 계정이 바뀌면 초기화한다.
function moreRows(list, key){ return DET_MORE[key] ? list : list.slice(0, DET_SHOW); }
function moreRow(total, key, cols, rows){
  if(total <= DET_SHOW) return '';
  var rest = rows ? DET.summary.cost - rows.slice(0, DET_SHOW).reduce(function(t, r){ return t+r.cost; }, 0) : 0;
  var got = rows && DET_MORE[key] && rows.length < total;       // 펼쳤지만 나머지 줄이 아직 오는 중
  return '<tr class="dt-more"><td colspan="'+cols+'"><button class="btn sm ghost" type="button" data-more="'+key+'">'
    + (got ? '<span class="spin"></span> 나머지 '+(total-rows.length)+'개 불러오는 중' : DET_MORE[key] ? '접기' : '나머지 '+(total-DET_SHOW)+'개 펼치기'+(rest > 0.005 ? ' ('+usd(rest)+')' : ''))+'</button></td></tr>';
}
// 지금 열린 5h 창을 어디서 썼는지. 지난 창은 아래 구간 표의 막대로 본다.
function detOrigin(){
  var w = DET && (DET.windows || []).filter(function(x){ return x.active; })[0];
  var body;
  if(!w || !(w.peak > 0)) body = '<p class="hint">지금 열린 '+detWinName()+' 창의 사용률 기록이 없습니다. 대화 중이거나 갱신하면 나타납니다.</p>';
  else body = splitBar(w.origin_pct, w.external_pct, w.peak, 'lg', {untracked: w.untracked_pct, est: w.origin_est, extSplit: w.ext_split})
    + (DET.insights && DET.insights.per_pct_basis === 'active'
        ? '<p class="hint warn">끝난 '+detWinName()+' 창 기록이 아직 없어 그 외(웹, 앱 등)를 가를 수 없습니다. 기기별 몫은 기록 뒤 증가분을 토큰 비율로 나눈 값입니다.</p>' : '')
    + '<p class="hint">이 창 최고 '+Math.round(w.peak*100)+'%, 초기화 '+mdhm(w.reset*1000)
    + (w.proxy_from ? ' - 실선 = 프록시 기록의 사용률 증가분을 그사이 끝난 요청의 실행 기기와 도구별로 배분한 값('+mdhm(w.proxy_from*1000)+'부터)' : '')
    + ' - (추정) = '+(w.proxy_from ? '그 전 구간의 ' : '')+'이 맥 대화 기록 토큰을 1%당 토큰('+(DET.insights && DET.insights.tokens_per_pct ? fmtTok(DET.insights.tokens_per_pct) : '-')+')으로 나눈 추정 - 그 외 = 웹, 앱, 프록시 밖 실행</p>';
  return '<section class="panel"><div class="p-head"><h3>지금 '+detWinName()+' 창 출처</h3><span class="hint">출처 = 실행한 기기(SSH로 조작한 기기가 아닙니다), (장부 추정) = 토큰 장부에 그 시간 활동이 있던 출처</span></div><div class="p-body">'+body+'</div></section>';
}
function detWindows(){
  var all = DET.windows.filter(function(w){ return w.requests || w.peak > 0; });
  var rows = moreRows(all, 'win').map(function(w){
    var st = w.reset*1000 - detWin(), p = Math.floor(w.peak*100), ext = w.external_pct;
    var end = w.reset*1000;
    return '<tr><td class="tm">'+mdhm(st)+' - '+(detWin() > WIN5 ? mdhm(end) : hm(end))+(w.active?' <span class="badge acc">진행 중</span>':'')+'</td>'
      + '<td data-k="최고" class="'+toneOf(p)+'">'+p+'%</td>'
      + '<td data-k="한도">'+(w.hit_at?'<span class="badge bad">'+hm(w.hit_at*1000)+' 도달</span>':'<span class="dim">-</span>')+'</td>'
      + '<td data-k="세션">'+w.sessions+'</td><td data-k="로컬 토큰">'+fmtTok(w.input+w.output+w.cache_create+w.cache_read)+'</td>'
      + '<td class="dt-wsplit" data-k="출처">'+(w.peak > 0 ? splitBar(w.origin_pct, ext, w.peak, 'xs', {untracked: w.untracked_pct, est: w.origin_est, extSplit: w.ext_split}) : '<span class="dim">-</span>')+'</td>'
      + '<td data-k="API 환산">'+usd(w.cost)+'</td></tr>';
  }).join('');
  return rows ? '<div class="dt-scroll" tabindex="0" role="region" aria-label="'+detWinName()+' 창 기록 표"><table class="tok-table dt-table"><thead><tr><th>창</th><th>최고</th><th>한도</th><th>세션</th><th>로컬 토큰</th><th>출처 (그 외 = 웹, 앱 등)</th><th>API 환산</th></tr></thead><tbody>'+rows+moreRow(all.length, 'win', 7)+'</tbody></table></div>'
    : '<p class="hint">조회 기록이 없습니다. 카드에서 갱신하거나 자동 갱신을 켜면 쌓입니다.</p>';
}
function mixBar(models){
  var tot = 0; Object.keys(models).forEach(function(m){ tot += models[m]; });
  return '<span class="dt-mix">'+Object.keys(models).sort().map(function(m){
    return '<i style="width:'+(models[m]/tot*100)+'%;background:'+modelColor(m)+'" title="'+esc(modelName(m))+' '+models[m]+'건"></i>'; }).join('')+'</span>';
}
function reqTable(sid){
  var r = DET_REQ[sid];
  if(!r) return '<p class="hint">불러오는 중…</p>';
  if(!r.length) return '<p class="hint">요청 없음</p>';
  return '<table class="tok-table"><thead><tr><th>시각</th><th>모델</th><th>입력</th><th>캐시 쓰기</th><th>캐시 읽기</th><th>출력</th><th>API 환산</th></tr></thead><tbody>'
    + r.map(function(q){ return '<tr><td class="tm">'+mdhm(q.at*1000)+'</td><td>'+esc(modelName(q.model))+estTag(q)+'</td><td>'+fmtTok(q.input)+'</td><td>'+fmtTok(q.cache_create)
      +'</td><td>'+fmtTok(q.cache_read)+'</td><td>'+fmtTok(q.output)+'</td><td class="tc">'+usd(q.cost)+'</td></tr>'; }).join('')
    + '</tbody></table>';
}
function detSessions(){
  if(!DET.sessions.length) return '<p class="hint">이 계정에 귀속된 세션이 아직 없습니다. 세션 훅을 설치한 뒤 <code>cct</code> 로 실행한 세션부터 집계합니다.</p>';
  var now = Date.now();
  return '<div class="dt-scroll" tabindex="0" role="region" aria-label="세션 표"><table class="tok-table dt-table dt-ses"><thead><tr><th>시작</th><th>출처</th><th>작업</th><th>시간</th><th>모델</th><th>요청</th><th>입력</th><th>출력</th><th>캐시 읽기</th><th>API 환산</th><th>한도 오류</th></tr></thead><tbody>'
    + moreRows(DET.sessions, 'ses').map(function(s){
      var open = DET_REQ.hasOwnProperty(s.session) && DET_REQ['open:'+s.session];
      var live = now - s.end*1000 < 10*M;
      return '<tr class="dt-row'+(open?' open':'')+'" data-sid="'+esc(s.session)+'"><td class="tm"><span class="caret">▸</span> '+mdhm(s.start*1000)
        + ' <span class="dim">'+esc(s.session.slice(0,8))+'</span></td>'
        + '<td class="dt-org" data-k="출처"><span class="org-dot" style="background:'+originColor(s.origin||ORIGIN_UNKNOWN)+'"></span>'+esc(s.origin||ORIGIN_UNKNOWN)
        + (s.via ? ' <span class="dim" title="세션 훅이 읽은 SSH_CONNECTION 값입니다. SSH 셸에서 실행한 데몬(Orca 등)이 물려받은 값일 수도 있습니다.">SSH 표시 '+esc(s.via)+'</span>' : '')+'</td>'
        + '<td class="dt-task">'+(s.title ? '<b>'+esc(s.title)+'</b>' : '')
        + '<span class="tm dim">'+esc(s.project)+(s.task ? ', '+esc(s.task) : '')+(s.branch ? ', '+esc(s.branch) : '')
        + (s.bot ? ', 부른 봇 '+esc(s.bot) : '')+'</span></td>'
        + '<td data-k="시간">'+durTxt(s.end-s.start)+(live?' <span class="badge acc">진행 중</span>':'')+'</td><td data-k="모델">'+mixBar(s.models)+'</td>'
        + '<td data-k="요청">'+s.requests+'</td><td data-k="입력">'+fmtTok(s.input+s.cache_create)+'</td><td data-k="출력">'+fmtTok(s.output)+'</td><td data-k="캐시 읽기">'+fmtTok(s.cache_read)+'</td>'
        + '<td class="tc" data-k="API 환산">'+usd(s.cost)+'</td><td data-k="한도 오류" class="'+(s.limit_errors?'bad':'dim')+'">'+(s.limit_errors||'-')+'</td></tr>'
        + (open ? '<tr class="dt-sub"><td colspan="11"><div class="dt-req">'+reqTable(s.session)+'</div></td></tr>' : '');
    }).join('') + moreRow(DET.sessions_total || DET.sessions.length, 'ses', 11, DET.sessions) + '</tbody></table></div>';
}
// 프로젝트 이름 아래 보조 글: 작업 이름과 띄운 봇. 대화 기록에 없는 요청은 출처의 근거 등급과 부른 봇(봇의 등급은 따로 적는다)
var GRADES = ['실측', '추정', '모름'];
function gradeTxt(g){ return GRADES.filter(function(k){ return g[k] !== undefined; }).map(function(k){ return k+' '+usd(g[k]); }).join(', '); }
function callerTxt(list, word){
  var by = Object.create(null), names = [];
  list.forEach(function(c){ if(!by[c.bot]){ by[c.bot] = {}; names.push(c.bot); } by[c.bot][c.grade] = 1; });
  var txt = names.slice(0, 3).map(function(n){
    var g = by[n]; return n + (g['실측'] ? (g['추정'] || g['모름'] ? '(일부 추정)' : '') : g['추정'] ? '(추정)' : '(모름)'); });
  return txt.length ? (word || '부른 봇 ')+txt.join(', ')+(names.length > 3 ? ' 외 '+(names.length-3) : '') : '';
}
function projSub(r){
  if(Object.keys(r.grades || {}).length) return [gradeTxt(r.grades), callerTxt(r.callers || [])].filter(Boolean).join(' / ');
  return [r.task].concat((r.bots || []).length ? ['부른 봇 '+r.bots.join(', ')] : []).filter(Boolean).join(' / ');
}
function detProjects(){
  var all = DET.projects, rest = all.length - HB_SHOW;
  return hbars(all, function(r){ return r.project; }, function(){ return 'var(--bar)'; }, projSub, DET_MORE.proj ? all.length : HB_SHOW)
    + (rest > 0 ? '<button class="btn sm ghost" type="button" data-more="proj">'
        + (DET_MORE.proj ? '접기' : '나머지 '+rest+'개 펼치기 ('+usd(all.slice(HB_SHOW).reduce(function(t, r){ return t+r.cost; }, 0))+')')+'</button>' : '');
}
var HB_SHOW = 8;
function hbars(rows, key, colorOf, sub, show){
  if(!rows.length) return '<p class="hint">데이터 없음</p>';
  var max = Math.max.apply(null, rows.map(function(r){ return r.cost; })) || 1;
  return rows.slice(0, show || HB_SHOW).map(function(r){
    var note = sub ? sub(r) : '';
    return '<div class="dt-hb"><span class="lbl"'+(sub ? ' title="'+esc(key(r)+(note ? ': '+note : ''))+'"' : '')+'>'+esc(key(r))+estTag(r)
      + (note ? '<small class="dim">'+esc(note)+'</small>' : '')+'</span><div class="dt-bar big"><i style="width:'+(r.cost/max*100)+'%;background:'+colorOf(r)+'"></i></div><span class="val">'+usd(r.cost)+'</span></div>';
  }).join('');
}
function detInsights(){
  var ins = DET.insights, top = DET.top_cache;
  var hits = DET.windows.filter(function(w){ return w.hit_at; }).map(function(w){ return mdhm(w.hit_at*1000); });
  function card(k, v, d){ return '<div class="dt-card"><span class="k">'+k+'</span><span class="v">'+v+'</span><span class="d">'+d+'</span></div>'; }
  return card(detWinName()+' 창 1%당 토큰', ins.tokens_per_pct ? '≈ '+fmtTok(ins.tokens_per_pct) : '-', '로컬 사용이 있는 창 중 외부 사용이 가장 적은 창 기준, 캐시 읽기 포함')
    + card('외부 사용 비율', ins.external_share===null ? '-' : pct(ins.external_share), '끝난 '+detWinName()+' 창 사용률 중 이 맥 토큰으로 설명할 수 없는 몫 (웹, 앱, 다른 PC)')
    + card('캐시 읽기 비중', ins.cache_read_share===null ? '-' : pct(ins.cache_read_share), top ? '최대 세션 '+esc(top.session.slice(0,8))+' '+fmtTok(top.cache_read) : '세션 없음')
    + card('한도 도달', ins.limit_hits+'회', hits.length ? hits.slice(0,3).join(', ') : '최근 '+DET_DAYS+'일 없음');
}
function renderDetail(){
  if(WK_OPEN) return renderWk();
  if(PC_ID) return renderPc();
  var host = el('detail'); if(!DET_LABEL) return;
  if(host.contains(document.activeElement) && document.activeElement.tagName==='INPUT' && document.activeElement.type!=='checkbox') return;   // 입력 중엔 다시 그리지 않는다
  var a = acc(DET_LABEL);
  if(!DET){ setHtml(host, detHead(a)+'<p class="hint dt-loading">'+(DET_ERR ? '불러오기 실패: '+esc(DET_ERR) : '불러오는 중…')+'</p>'); return; }
  var est = estLine(DET.estimated || {});
  var seg = '<span class="dt-seg"><button class="btn sm'+(DET_RANGE===24?' on':'')+'" data-range="24">24시간</button>'
          + '<button class="btn sm'+(DET_RANGE===168?' on':'')+'" data-range="168">7일</button></span>';
  var fresh = setHtml(host, detHead(a) + detTiles(a) + (est ? '<p class="hint dt-foot">'+est+'</p>' : '') + detOrigin()
    + '<section class="panel"><div class="p-head"><h3>사용률과 토큰 타임라인</h3><span class="hint">선 = '+detWinName()+' 사용률(조회 시점), 막대 = 이 맥에서 '+esc(DET_LABEL)+' 계정으로 쓴 토큰(15분), 빗금 = 사용률 증가 중 이 맥 토큰으로 설명할 수 없는 몫(토큰 환산 추정)</span>'+seg+'</div>'
    + '<div class="dt-filters">'+detFilters()+'</div>'
    + '<div class="legend dt-legend">'+detLegend()+'</div><div class="p-body"><div class="dt-scroll" id="dt-chart"></div></div></section>'
    + '<section class="panel"><div class="p-head"><h3>'+detWinName()+' 창 기록</h3><span class="hint">초기화 시각마다 끊은 창, 최근 '+DET_DAYS+'일</span></div><div class="p-body">'+detWindows()+'</div></section>'
    + '<section class="panel"><div class="p-head"><h3>세션</h3><span class="hint">'+esc(DET_LABEL)+' 계정으로 실행한 세션입니다. 대화 내용은 표시하지 않습니다. 누르면 요청 단위로 펼칩니다.</span>'
    + '<label class="swlabel dt-titles" title="Claude Code가 붙인 세션 제목(대화 요약 한 줄)을 보여줍니다."><input type="checkbox" data-titles'+(DET.show_titles ? ' checked' : '')+'><span>세션 제목 보기</span></label></div><div class="p-body">'+detSessions()+'</div></section>'
    + '<div class="cols dt-cols"><section class="panel"><div class="p-head"><h3>출처</h3><span class="hint">최근 '+DET_DAYS+'일, API 환산</span></div><div class="p-body">'
    + hbars(DET.origins || [], function(r){ return r.origin; }, function(r){ return originColor(r.origin); }) + '</div></section>'
    + '<section class="panel"><div class="p-head"><h3>모델별</h3><span class="hint">최근 '+DET_DAYS+'일, API 환산</span></div><div class="p-body">'
    + hbars(DET.models, function(r){ return modelName(r.model); }, function(r){ return modelColor(r.model); }) + '</div></section>'
    + '<section class="panel"><div class="p-head"><h3>프로젝트별</h3><span class="hint">최근 '+DET_DAYS+'일, API 환산</span></div><div class="p-body">'
    + detProjects() + '</div></section></div>'
    + '<section class="panel"><div class="p-head"><h3>분석</h3><span class="hint">최근 '+DET_DAYS+'일, 추정치</span></div><div class="p-body dt-cards">'+detInsights()+'</div></section>'
    + '<p class="hint dt-foot">'+(DET.tracking_since ? '세션 기록 시작 '+mdhm(DET.tracking_since*1000)+' - ' : '세션 기록 없음 (훅 미설치) - ')
    + '이 맥 대화 기록(<code>cct</code> 로 실행한 세션)과 로컬 프록시 기록(다른 기기와 도구 포함)은 계정별로 나뉩니다. 웹, 앱 등 프록시 밖 사용은 사용률 선과 외부 사용 추정으로만 보입니다.</p>');
  tickAgo();
  if(fresh || DET_DRAWN !== DET){ DET_DRAWN = DET; detChart(); }
}
el('detail').addEventListener('click', function(e){
  var pm = e.target.closest('[data-pc-more]'), pd = e.target.closest('[data-pc-days]');
  if(pm){ var pk = pm.getAttribute('data-pc-more'); PC_ALL[pk] = !PC_ALL[pk]; renderPc(); return; }
  if(pd){ PC_DAYS = +pd.getAttribute('data-pc-days'); PC = (NET[pcPath()] || {}).data || null; PC_ERR = ''; loadPc(); renderPc(); return; }
  var wd = e.target.closest('[data-wk-days]');
  if(wd || e.target.closest('[data-wk-more]')){
    if(wd) WK_DAYS = +wd.getAttribute('data-wk-days'); else WK_ALL = !WK_ALL;
    if(wd) WK = wkSeen().data || null;      // 펼칠 때는 새 답이 올 때까지 보이던 줄을 둔다. 전에 받은 전체는 더 옛 값일 수 있다
    WK_ERR = ''; loadWk(); renderWk(); return;
  }
  var mb = e.target.closest('[data-more]');
  if(mb){ var mk = mb.getAttribute('data-more'); DET_MORE[mk] = !DET_MORE[mk]; renderDetail();
    if(mk === 'ses' && DET_MORE.ses && DET && DET.sessions.length < DET.sessions_total){ DET_ALL = true; loadDetail(); }   // 나머지 줄은 펼칠 때 받는다
    return; }
  var r = e.target.closest('[data-range]');
  if(r){ DET_RANGE = +r.getAttribute('data-range'); renderDetail(); return; }
  var st = e.target.closest('[data-stack]');
  if(st){ DET_STACK = st.getAttribute('data-stack'); renderDetail(); return; }
  var row = e.target.closest('tr.dt-row'); if(!row) return;
  var sid = row.getAttribute('data-sid'), key = 'open:'+sid;
  DET_REQ[key] = !DET_REQ[key];
  if(DET_REQ[key] && !DET_REQ.hasOwnProperty(sid)){
    DET_REQ[sid] = null;
    api('/api/account?label='+encodeURIComponent(DET_LABEL)+'&days='+DET_DAYS+'&session='+encodeURIComponent(sid))
      .then(function(res){ DET_REQ[sid] = res.requests; renderDetail(); })
      .catch(function(err){ DET_REQ[sid] = []; toast('요청 목록 불러오기 실패: '+err.message, true); renderDetail(); });
  }
  renderDetail();
});
el('detail').addEventListener('change', function(e){
  var t = e.target;
  if(t.matches && t.matches('input[data-chart]')){
    if(t.getAttribute('data-chart') === 'ext') DET_EXT = t.checked; else DET_LINE = t.checked;
    renderDetail(); return;
  }
  if(!t.matches || !t.matches('input[data-titles]')) return;
  var on = t.checked;
  api('/api/settings', {show_titles: on})
    .then(function(){ toast(on ? '세션 제목 표시 - Claude Code가 붙인 요약 한 줄' : '세션 제목 표시 해제'); return loadDetail(); })
    .catch(function(err){ t.checked = !on; toast('설정 저장 실패: '+err.message, true); });
});
el('detail').addEventListener('submit', function(e){
  if(!e.target.classList.contains('dt-plan')) return;
  e.preventDefault();
  var raw = e.target.querySelector('input').value.trim(), v = raw==='' ? null : +raw;
  if(v!==null && !(v>0 && v<=10000)){ toast('구독료는 1-10000 사이의 숫자로 입력하세요.', true); return; }
  var l = DET_LABEL;
  document.activeElement.blur();
  api('/api/settings', {plan_usd: {label: l, usd: v}})
    .then(function(){ toast(l+' 월 구독료 '+(v===null ? '해제' : '$'+v.toLocaleString('en-US'))); return loadDetail(); })
    .catch(function(err){ toast('구독료 저장 실패: '+err.message, true); });
});
// 카드 빈 곳(버튼·메뉴·폼 제외)을 누르면 상세로
el('cards').addEventListener('click', function(e){
  var t = e.target;
  if(Date.now() - DRAG_ENDED < 400) return;
  if(t.closest('button, a, details, form, input, label, select')) return;
  var card = t.closest('article.acct[data-l]'); if(!card) return;
  location.hash = '#/account/'+card.getAttribute('data-l');
});
el('providers').addEventListener('click', function(e){
  var card = e.target.closest('article.acct[data-p]');
  if(card && !e.target.closest('button, a, details, form, input')) location.hash = '#/provider/'+card.getAttribute('data-p');
});
// 손이 카드로 가는 동안 미리 받는다(마우스를 올릴 때, 누르기 시작할 때)
['pointerover', 'pointerdown', 'focusin'].forEach(function(ev){
  el('cards').addEventListener(ev, function(e){
    var card = e.target.closest && e.target.closest('article.acct[data-l]');
    if(card) prefetch(card.getAttribute('data-l'));
  }, {passive: true});
});
el('use-cancel').addEventListener('click', function(){ el('dlg-use').close(); });
el('use-ok').addEventListener('click', function(){
  var q = ASK; ASK = null;
  el('dlg-use').close();
  if(q) useRun(q.label, q.path);
});
window.addEventListener('hashchange', detRoute);
window.addEventListener('resize', function(){ if(DET && DET_LABEL) detChart(); });

// toggle 은 버블링하지 않아 캡처로 받는다
el('providers').addEventListener('toggle', function(){ if(PROV_SKIPPED && S) renderProviders(); }, true);

// 폴백 설정 창
el('btn-fallback').addEventListener('click', function(){
  el('dlg-fallback').showModal();
  fbLoad();
});
el('fb-close').addEventListener('click', function(){ el('dlg-fallback').close(); });
el('fb-list').addEventListener('change', fbSyncSave);
el('fb-list').addEventListener('click', function(e){
  var b = e.target.closest ? e.target.closest('button[data-fb]') : null; if(!b) return;
  var li = b.closest('li'), what = b.getAttribute('data-fb');
  if(what === 'up') return fbMove(li, -1);
  if(what === 'down') return fbMove(li, 1);
  if(what === 'unblock' && writeOn()){
    fbInflight(b, api('/api/fallback/unblock', {label: b.getAttribute('data-l')}))
      .then(function(r){ fbRender(fbMergeBlocked(fbLocalOrder(), r.fallback)); toast(b.getAttribute('data-l')+' 막힘 해제'); })
      .catch(function(e){ toast('막힘 해제 실패: '+e.message, true); });
  }
});
el('fb-save').addEventListener('click', function(){
  var labels = Array.prototype.map.call(el('fb-list').querySelectorAll('li.fb-row'), function(li){
    var c = li.querySelector('input[type=checkbox]'); return c && c.checked ? li.getAttribute('data-l') : null;
  }).filter(Boolean);
  if(!fbCanSave(labels.length, writeOn())) return;
  fbInflight(this, api('/api/fallback/order', {labels: labels}))
    .then(function(r){ fbRender(r.fallback); toast('폴백 순서 저장 완료. 실행 중인 세션은 다음 429 때부터 적용합니다.'); })
    .catch(function(e){ toast('폴백 순서 저장 실패: '+e.message, true); });
});
el('fb-reset').addEventListener('click', function(){
  if(!writeOn()) return;
  fbInflight(this, api('/api/fallback/order', {reset: true}))
    .then(function(r){ fbRender(r.fallback); toast('폴백 순서 되돌리기 완료 (이름순 전체 포함)'); })
    .catch(function(e){ toast('폴백 순서 되돌리기 실패: '+e.message, true); });
});
// 카드 순서 창
el('btn-card-order').addEventListener('click', function(){
  closeMenus(null);
  if(!S) return;
  el('co-list').innerHTML = cardOrderList(S.accounts);
  el('dlg-order').showModal();
});
el('co-close').addEventListener('click', function(){ el('dlg-order').close(); });
el('co-list').addEventListener('click', function(e){
  var b = e.target.closest ? e.target.closest('button[data-co]') : null; if(!b) return;
  fbMove(b.closest('li'), b.getAttribute('data-co') === 'up' ? -1 : 1, 'co-status');
});
el('co-save').addEventListener('click', function(){
  var labels = Array.prototype.map.call(el('co-list').querySelectorAll('li.fb-row'), function(li){ return li.getAttribute('data-l'); });
  coSend(this, {labels: labels}, '카드 순서 저장 완료');
});
el('co-reset').addEventListener('click', function(){ coSend(this, {reset: true}, '카드 순서 되돌리기 완료 (기본 순서)'); });
// 강제 전환 창
el('sw-cancel').addEventListener('click', function(){ el('dlg-switch').close(); });
el('sw-list').addEventListener('change', swSync);
el('sw-picked').addEventListener('click', function(){
  var runs = swSelected(); if(!runs.length) return;
  swSend(this, {label: SW_LABEL, runs: runs});
});
el('sw-all').addEventListener('click', function(){ swSend(this, {label: SW_LABEL, all: true}); });

// 테스트 하네스(tests/web_harness.js)가 window.__cctTest 를 미리 두면 렌더 함수를 노출한다.
if(window.__cctTest){
  window.__cctTest.sourceNotes = sourceNotes; window.__cctTest.patchList = patchList; window.__cctTest.sameHtml = sameHtml;
  window.__cctTest.toView = toView; window.__cctTest.accountCard = accountCard;
  window.__cctTest.fallbackList = fallbackList; window.__cctTest.switchList = switchList; window.__cctTest.fbCanSave = fbCanSave;
  window.__cctTest.fbMergeBlocked = fbMergeBlocked;
  window.__cctTest.syncWrite = syncWrite;
  window.__cctTest.servicesHtml = servicesHtml;
  window.__cctTest.proxyHtml = proxyHtml;
  window.__cctTest.provCard = provCard;
  window.__cctTest.callsHtml = function(c){ PC = c.data; PC_ID = c.id; PC_ERR = c.err || ''; PC_DAYS = c.data ? c.data.days : 7; PC_ALL = c.all || {}; return pcHtml(c.card); };
  window.__cctTest.workHtml = function(c){ WK = c.data; WK_ERR = c.err || ''; WK_ALL = !!c.all; WK_DAYS = c.data ? c.data.days : 7; return wkHtml(); };
  window.__cctTest.callsCard = function(sums, card, stale){ PC_SUMS = sums; PC_STALE = !!stale; return provCard(card); };
  window.__cctTest.hiddenStrip = hiddenStrip; window.__cctTest.diagLine = diagLine; window.__cctTest.activeFirst = activeFirst;
  window.__cctTest.costNums = costNums; window.__cctTest.cardDropSpot = cardDropSpot; window.__cctTest.cardMenu = cardMenu;
  window.__cctTest.cardOrderList = cardOrderList; window.__cctTest.splitBar = splitBar;
  window.__cctTest.detailHtml = function(det){ DET = det; DET_LABEL = 'main'; return {insights: detInsights(), windows: detWindows(), sessions: detSessions(), tiles: detTiles(null)}; };
  window.__cctTest.usd = usd; window.__cctTest.extBuckets = extBuckets; window.__cctTest.projectsHtml = function(det, more){ DET = det; DET_MORE = {proj: more}; return detProjects(); }; window.__cctTest.cardOrderAfterMove = cardOrderAfterMove;
}

// ── 기동 ──────────────────────────────────────────────────────────
var w0 = false;
try { w0 = sessionStorage.getItem('cct-write')==='1'; } catch(_){}
if(/[?&]write=1/.test(location.search)) w0 = true;
if(w0){ el('chk-write').checked = true; document.body.classList.add('write'); }
syncWrite();
takeBoot();
FOLLOW = {'/api/state': function(){ load(true).catch(function(){}); }, '/api/proxy': loadProxy, '/api/services': loadServices};
var first = load();
detRoute();
loadHist(); loadTok(); loadCalls();
['pointerdown', 'pointermove', 'keydown', 'wheel'].forEach(function(ev){ document.addEventListener(ev, touched, {passive: true}); });
first.then(function(){
  provAutoRefresh(); watch();
  // 첫 화면이 끝난 뒤 남는 시간에 보이는 계정의 상세를 하나씩 받아 둔다
  if(window.requestIdleCallback && !detOpen()) requestIdleCallback(function(){
    S.accounts.filter(function(a){ return a.token && !a.hidden; }).forEach(function(a){ prefetch(a.label); });
  }, {timeout: 3e3});
}).catch(function(){});
// 보이지 않는 탭은 묻지 않는다. 돌아오면 바로 한 번 읽는다.
function every(fn, gap){ setInterval(function(){ if(document.hidden !== true) fn(); }, gap); }
document.addEventListener('visibilitychange', function(){
  if(document.hidden === true) return unwatch();
  INPUT_AT = Date.now(); WATCH_FAILS = 0; watch();
  if(busy) return;
  tickAgo(); load(true).catch(function(){}); loadHist(); loadTok(); loadCalls();
  if(detOpen()){ loadDetail(); renderDetail(); }     // 답이 오기 전까지는 지난 값에 그 시각을 붙인다
});
every(function(){ if(!busy) load(true).then(watch, function(){}); if(detOpen()) loadDetail(); }, 30e3);
every(tickAgo, 5e3);
every(provAutoRefresh, 600e3);                                 // 프로바이더 10분 주기 - 소비 0
every(function(){ if(S){ renderTop(); renderTokMeta(); if(!menuOpen()){ renderCards(); renderProviders(); } tickAgo(); motion(); } }, 60e3);
every(function(){ if(PX && PX.installed) loadProxy(); }, 10e3);    // 전역 계정·기기 상태 10초 - 로컬 읽기만
every(loadCalls, 60e3);                                        // GPT 요청 기록 1분 주기 - 로컬 읽기만
every(loadHist, 300e3);                                        // 히스토리 5분 주기 - 로컬 sqlite 읽기만
every(function(){ if(!(TOK && TOK.scanning)) loadTok(); }, 600e3);   // 토큰 10분 주기
})();
