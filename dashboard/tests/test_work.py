"""작업별 비용(work.py) 시험: 세로 합이 각 상세의 합과 같은가, 줄을 바르게 가르는가, 추정과 모름, 만든 응답 다시 쓰기, 화면.

기록은 전부 여기서 지어낸다. 실제 기록 파일은 열지 않는다.
실행: uv run --with pytest pytest dashboard/tests/test_work.py -q
"""

from __future__ import annotations

import json
import random
import subprocess
import time
import types

import pytest

from test_callers import BOT_SID, HOME_SID, WORK_SID, Agy
from test_calls import ACCT, DAY, FIXTURES, HOUR, NOW, W1, ca, needs_node, srv, text, ts
from test_speed import CREW, MODELS, busy, load, same  # noqa: F401  (fixture)

COLUMNS = ("claude", "openai", "agy")
LABELS = ("main", "alt4", "alt5")
OTHER_SID = "other-work-session"


@pytest.fixture()
def clock(monkeypatch):
    monkeypatch.setattr(srv, "now_i", lambda: NOW)
    monkeypatch.setattr(srv, "today_str", lambda: time.strftime("%Y-%m-%d", time.localtime(NOW)))
    monkeypatch.setattr(srv.pb, "time", types.SimpleNamespace(time=lambda: float(NOW), monotonic=time.monotonic))


def open_app(w: Agy) -> "srv.App":
    prov = srv.pv.FakeProviderManager(FIXTURES)
    prov.gpt_accounts = lambda: w.cards
    a = srv.App(cct=srv.FakeCct(FIXTURES, delay=0.0), state=srv.State(w.tmp / "st.json"), web_dir=ts.HERE.parent / "web",
                live_file=w.tmp / "none", db=w.db, projects=w.projects, providers=prov, sessions_file=w.tmp / "marks.jsonl",
                codex_log=w.log, codex_dir=w.sessions, agy_dir=w.root,
                callers=srv.wh.Callers(w.db, w.runs, w.root / "log", w.claude, w.words))
    a.calls.callers.scan()
    for _ in range(2):                             # 두 번째는 첫 읽기가 새로 안 대화의 부른 이를 잇는다
        a.calls.tick()
        if a.calls._thread:
            a.calls._thread.join()
        a.calls.read_sessions()
        a.calls.callers.scan()
    return a


class Claude:
    """클로드의 대화 기록과 프록시 기록."""

    def __init__(self, w: Agy):
        self.w, self.n, self.marks = w, 0, {}

    def said(self, sid: str, cwd: str | None, cost: float | None, label: str | None = "main", at: int = NOW - HOUR,
             model: str = "claude-opus-5-6", tokens: int = 1000) -> None:
        self.n += 1
        if label:
            self.marks[sid] = label
            (self.w.tmp / "marks.jsonl").write_text("".join(
                json.dumps({"ts": NOW - 40 * DAY, "session_id": s, "label": x}) + "\n" for s, x in self.marks.items()))
        self.w.db.add_entries([("m%d:req_%d" % (self.n, self.n), "2026-12-01", model, tokens, 0, 0, 0, 0, cost, at, sid, "x", cwd)])

    def proxied(self, sid: str | None = None, parent: str | None = None, source: tuple | None = None, label: str = "main",
                out: int = 100_000, model: str = "claude-opus-5-6", at: int = NOW - HOUR) -> float:
        self.n += 1
        uniq = "r:px%d" % self.n
        self.w.db.proxy_add([(uniq, "px%d" % self.n, at, label, "mac", model, "swap", 200, 0, out, 0, 0,
                              *(None,) * 6, 0, "tool", sid, parent, None)])
        if source:
            self.w.db.request_sources_put("t%d" % self.n, [(uniq, *source)], ("k%d" % self.n, "0"))
        return srv.proxy_cost(model, 0, out, 0, 0, None)


def details(a, days: int) -> dict:
    """각 상세가 화면에 내는 합계 금액의 합."""
    get = lambda body: json.loads(body.raw)["summary"]["cost"]
    q = {"days": [str(days)]}
    return {"claude": sum(get(a.api_account({"label": [x], **q})) for x in LABELS),
            "openai": sum(get(a.api_calls({"provider": [p], **q})) for p in (*ACCT, ca.UNKNOWN)),
            "agy": get(a.api_calls({"provider": [ca.AGY], **q}))}


def work(a, days: int = 7, **q) -> dict:
    return json.loads(a.api_work({"days": [str(days)], **{k: [str(v)] for k, v in q.items()}}).raw)


def lines(v: dict) -> list[dict]:
    return v["rows"] + [v["unknown"]] * bool(v["unknown"])


def check_sums(a, days: int) -> dict:
    """세 열의 세로 합 = 각 상세의 합, 줄의 가로 합 = 합계."""
    v, want = work(a, days), details(a, days)
    for c in COLUMNS:
        assert sum(r[c]["cost"] for r in lines(v)) == pytest.approx(want[c], abs=1e-9), c
        assert v["total"][c]["cost"] == pytest.approx(want[c], abs=1e-9), c
    assert v["total"]["cost"] == pytest.approx(sum(want.values()), abs=1e-9)
    for r in lines(v):
        assert r["cost"] == pytest.approx(sum(r[c]["cost"] for c in COLUMNS))
        assert 0 <= r["guessed"] <= r["cost"] + 1e-9
    return v


def row(v: dict, kind: str, bot: str | None = None, place: str | None = None) -> dict:
    got = [r for r in lines(v) if r["kind"] == kind and (bot is None or bot in {b["bot"] for b in r["bots"]})
           and (place is None or r["place"] == place)]
    assert len(got) == 1, (kind, bot, place, len(got))
    return got[0]


@pytest.fixture()
def w(tmp_path, clock):
    world = Agy(tmp_path)
    world.apps = []
    yield world
    for a in world.apps:
        a.close()
        for t in (a.calls._thread, a.calls.callers._thread):
            if t:
                t.join()
    world.calls.close()


def opened(w: Agy) -> "srv.App":
    w.apps.append(open_app(w))
    return w.apps[-1]


# ---------------------------------------------------------------- 줄 가르기

def test_each_dollar_lands_on_the_line_that_ordered_it(w):
    c = Claude(w)
    w.db.session_links_put([(WORK_SID, BOT_SID, "orca"), ("child", WORK_SID, "orca")])
    c.said(WORK_SID, "/work/orca/workspaces/shop/otter", 1.0)
    c.said("child", "/tmp/x", 2.0, label="alt4")                                  # 작업공간의 세션이 띄운 임시 폴더 세션
    c.said(BOT_SID, "/work/.orca/bots/helper", 4.0)
    c.said(BOT_SID, "/work/orca/workspaces/shop/otter", 8.0)                      # 봇이 작업공간 폴더로 옮겨 가 쓴 것은 봇의 것이다
    c.said(HOME_SID, "/work/notes", 16.0)
    c.said("lost", "/tmp/y", 32.0)
    c.said("loner", "/work/orca/workspaces/shop/crab", 64.0)                      # 띄운 봇의 기록이 없는 작업공간
    c.said("nobody", "/work/notes", 128.0, label=None)                            # 어느 계정인지 모르면 어느 상세에도 없다
    child = c.proxied(sid="h1", parent=WORK_SID)
    sure = c.proxied(source=("eval", "check", "추정", "helper bot", "실측"))         # 무엇인지는 추정이어도 봇은 실측이다
    maybe = c.proxied(source=("eval", "check", "실측", "helper bot", "추정"), out=200_000)
    stray = c.proxied(source=("tool", "tool", "실측", None, None), out=300_000)
    nolog = c.proxied(out=400_000)
    named = c.proxied(sid="loner", source=("eval", "check", "실측", "gone bot", "추정"))      # 자리는 세션이, 봇은 출처표가 안다
    w.projects.reload()
    v = check_sums(opened(w), 7)
    otter, bot = row(v, "work", place="shop / otter"), row(v, "bot", "helper bot")
    assert (otter["task"], otter["bots"]) == ("Fix login", [{"bot": "helper bot", "grade": "실측"}])
    assert otter["cost"] == pytest.approx(3.0 + child) and not otter["guessed"]
    assert bot["cost"] == pytest.approx(12.0 + sure + maybe) and bot["guessed"] == pytest.approx(maybe)
    assert {b["grade"] for b in bot["bots"]} == {"실측", "추정"}
    crab = row(v, "work", place="shop / crab")
    assert crab["cost"] == pytest.approx(64.0 + named) and (crab["bots"], crab["task"]) == ([{"bot": "gone bot", "grade": "추정"}], None)
    assert not crab["guessed"]
    assert row(v, "out")["cost"] == 16.0
    assert v["unknown"]["cost"] == pytest.approx(32.0 + stray + nolog) and not v["unknown"]["guessed"]
    costs = [r["cost"] for r in v["rows"]]
    assert costs == sorted(costs, reverse=True) and "unknown" not in {r["kind"] for r in v["rows"]}


def test_calls_follow_the_session_that_made_them(w):
    """부른 세션이 작업공간에서 일하던 것이면 GPT 와 Antigravity 의 금액도 그 작업에 붙는다."""
    t0 = NOW - 5 * HOUR
    for n, (sid, cwd) in enumerate((("a", "/work/orca/workspaces/shop/otter"), ("b", "/tmp/x"), ("c", "/tmp/x"), ("d", "/work/notes"))):
        w.write(w.line(at=t0 + n * 1000 + 5, sid=sid, i=1000 * (n + 1)))
        w.session(sid, cwd, [], started=t0 + n * 1000)
    w.bash(t0 - 5, WORK_SID, "codex exec hi")                 # a: 자기 폴더가 작업공간이다. 봇만 추정이다
    w.bash(t0 + 995, WORK_SID, "codex exec hi")               # b: 부른 세션의 작업, 추정
    w.shim(t0 + 9000, BOT_SID, 77, tool="agy", conv=1)        # 실측
    w.talk(1, {}, at=t0 + 9002)
    w.talk(2, {}, {}, at=t0 + 20)
    a = opened(w)
    v = check_sums(a, 7)
    gpt = lambda i: ca.price("gpt-6.3-astra", "default", i - 400, 400, 0, 50)
    otter = row(v, "work")
    assert otter["openai"]["cost"] == pytest.approx(gpt(1000) + gpt(2000))
    assert otter["openai"]["guessed"] == pytest.approx(gpt(2000)) == otter["guessed"]
    assert otter["bots"] == [{"bot": "helper bot", "grade": "추정"}]
    assert row(v, "out")["openai"]["cost"] == pytest.approx(gpt(4000)) and v["unknown"]["openai"]["cost"] == pytest.approx(gpt(3000))
    bot = row(v, "bot")
    assert bot["agy"]["cost"] > 0 and not bot["guessed"] and v["unknown"]["agy"]["cost"] == pytest.approx(2 * bot["agy"]["cost"])


def test_a_caller_in_a_plain_folder_is_not_unknown(w):
    """작업공간도 봇도 아닌 폴더의 세션이 불렀으면 모름이 아니라 "작업공간과 봇 밖"이다. 시각으로 이었으면 추정이다."""
    c = Claude(w)
    child = c.proxied(sid="h1", parent=HOME_SID)
    w.hooks.write_text(w.hooks.read_text() + json.dumps({"session_id": HOME_SID + "x", "cwd": "/work/notes"}) + "\n")
    t0 = NOW - 5 * HOUR
    w.shim(t0, HOME_SID, 77, tool="agy", conv=1)              # 실측
    w.talk(1, {}, at=t0 + 2)
    w.talk(2, {}, at=t0 + 3000)
    w.bash(t0 + 2995, HOME_SID + "x", "agy -p hi")            # 추정
    v = check_sums(opened(w), 7)
    r = row(v, "out")
    assert r["claude"]["cost"] == pytest.approx(child) and v["unknown"] is None
    assert r["agy"]["cost"] > 0 and r["guessed"] == r["agy"]["guessed"] == pytest.approx(r["agy"]["cost"] / 2)


def test_models_without_a_price_show_tokens_only(w):
    c = Claude(w)
    c.said(WORK_SID, "/work/orca/workspaces/shop/otter", None, model="claude-odd-1", tokens=700)
    c.said(WORK_SID, "/work/orca/workspaces/shop/otter", 1.0, tokens=300)
    w.write(w.line(sid="a", model="gpt-new", i=1000, o=50), w.line(sid="a", usage={"in": 1}))
    w.session("a", "/work/orca/workspaces/shop/otter")
    v = check_sums(opened(w), 7)
    r = row(v, "work")
    assert (r["claude"]["cost"], r["claude"]["tokens"], r["claude"]["unpriced"]) == (1.0, 1000, 700)
    assert (r["openai"]["cost"], r["openai"]["unpriced"], r["openai"]["unread"]) == (0.0, 1050, 1)
    assert (r["unpriced"], v["total"]["unpriced"]) == (1750, 1750)


def test_same_names_stay_apart(w):
    """이름이 같은 두 봇과, 작업 이름이 같은 두 작업공간은 다른 줄이다."""
    w.db.project_bots_put([("00000000-0000-4000-8000-000000000009", "twin", "helper bot", NOW)])
    w.db.project_places_put([("/work/orca/workspaces/shop/crab", None, "Fix login")])
    w.projects.reload()
    c = Claude(w)
    c.said("t1", "/work/.orca/bots/twin", 1.0)
    c.said("t2", "/work/.orca/bots/helper", 2.0)
    c.said("t3", "/work/orca/workspaces/shop/crab", 3.0)
    c.said("t4", "/work/orca/workspaces/shop/otter", 4.0)
    v = check_sums(opened(w), 7)
    assert [r["cost"] for r in v["rows"]] == [4.0, 3.0, 2.0, 1.0]
    assert len({r["bots"][0]["bot"] for r in v["rows"] if r["kind"] == "bot"}) == 2
    assert "/work" not in json.dumps(v)                       # 응답에 경로를 싣지 않는다


def test_a_folder_that_changed_hands_is_split_by_time(w):
    """한 봇 폴더를 다른 봇이 이어 썼으면, 이어진 세션 하나의 금액도 그때의 봇에게 나눈다."""
    w.db.project_bots_put(CREW)
    w.projects.reload()
    c = Claude(w)
    for cost, days in ((1.0, 20), (2.0, 1)):
        c.said("long", "/work/.orca/bots/crew", cost, at=NOW - days * DAY)
        w.write(w.line(at=NOW - days * DAY, sid="a", i=int(cost) * 1000))
    w.session("a", "/work/.orca/bots/crew", started=NOW - 20 * DAY - 5)
    v = check_sums(opened(w), 30)
    old, new = row(v, "bot", "first (지워짐)"), row(v, "bot", "second")
    assert (old["claude"]["cost"], new["claude"]["cost"]) == (1.0, 2.0) and 0 < old["openai"]["cost"] < new["openai"]["cost"]


def test_a_name_taken_over_by_a_new_bot_goes_by_time(w):
    """지운 봇의 이름을 새 봇이 이어 써도, 출처표의 이름은 그때 살아 있던 봇을 가리킨다."""
    w.db.project_bots_put([("00000000-0000-4000-8000-00000000000%d" % n, "nest%d" % n, "reborn", NOW - d * DAY) for n, d in ((7, 10), (8, 0))])
    c = Claude(w)
    c.n = 50
    old, new = (c.proxied(source=("eval", "check", "실측", "reborn", "실측"), out=n, at=NOW - d * DAY) for n, d in ((100_000, 20), (300_000, 1)))
    w.projects.reload()
    v = check_sums(opened(w), 30)
    assert [r["cost"] for r in v["rows"]] == pytest.approx([new, old]) and len({r["bots"][0]["bot"] for r in v["rows"]}) == 2


def test_top_cuts_lines_but_not_totals(w):
    c = Claude(w)
    for n in range(8):
        c.said("w%d" % n, "/work/orca/workspaces/shop/n%d" % n, n + 1.0)
    c.said("lost", "/tmp/y", 100.0)
    a = opened(w)
    full, cut = work(a), work(a, top=3)
    assert cut["rows"] == full["rows"][:3] and len(full["rows"]) == cut["rows_total"] == 8
    assert (cut["total"], cut["unknown"]) == (full["total"], full["unknown"]) and full["total"]["cost"] == 136.0
    assert {a.api_work(q)[0] for q in ({"top": ["0"]}, {"top": ["²"]}, {"top": ["9" * 5000]}, {"top": ["1001"]}, {"days": ["x"]})} == {400}


# ---------------------------------------------------------------- 임의의 기록: 세로 합, 바뀐 곳만 고친 값

@pytest.fixture()
def crowd(busy, tmp_path_factory):  # noqa: F811
    """test_speed 의 임의 클로드 기록 위에 GPT 와 Antigravity 의 임의 기록까지. 봇 폴더의 주인이 도중에 바뀐다."""
    r, db = random.Random(3), busy.db
    folders = ("/work/orca/workspaces/shop/otter", "/work/orca/workspaces/shop/crab", "/work/.orca/bots/crew", "/work/a", "/tmp/x", None)
    convs = ["c%02d" % n for n in range(60)]
    with db.write() as conn:
        conn.executemany("INSERT INTO call_sessions (conv, kind, sid, cwd, started, creator, root) VALUES (?, ?, ?, ?, ?, NULL, 1)",
                         [(c, "openai", "codex-" + c, r.choice(folders), NOW - 30 * DAY) for c in convs[:45]])
    busy.calls.callers = types.SimpleNamespace(rev=0, ok=True, close=lambda: None, tick=lambda: None, wake=lambda: None, of={
        c: ("s%02d" % r.randrange(40), r.choice(("실측", "추정"))) for c in convs if r.random() < 0.6}.get)
    busy.calls.agy = types.SimpleNamespace(state="ok", read_at=NOW, folders_ok=True, rev=0)
    busy.db.request_sources_put("t", [(u, "eval", "check", "실측", r.choice(("first", "second", "solo", "gone bot", None)),
                                       r.choice(("실측", "추정", "모름"))) for (u,) in db.read("SELECT uniq FROM proxy_requests")
                                      if r.random() < 0.5], ("k", "0"))
    busy.projects.reload()

    def more(count: int, span: int = 38 * DAY) -> None:
        rows = []
        for _ in range(count):
            busy.load.n += 1
            kind = r.choice(("openai", "openai", "agy"))
            model = r.choice(("gpt-6.3-astra", "gpt-new") if kind == "openai" else ("gemini-4-neon-high", "gemini-new"))
            rows.append(("call%d" % busy.load.n, kind, NOW - r.randrange(span), "", r.choice(convs), "codex_exec", model, "default",
                         r.choice(("ok", "est")), r.randrange(9000), r.randrange(90000), 0, r.randrange(900), None))
        with db.write() as conn:
            conn.executemany("INSERT INTO call_log (uniq, kind, at, mark, conv, client, model, tier, used, input, cache_read,"
                             " cache_write, output, win) VALUES (" + ",".join("?" * 14) + ")", rows)
        busy.calls.cells.note([x[2] for x in rows])
    busy.more = more
    more(900)
    return busy


def test_columns_add_up_to_the_detail_pages(crowd):
    for days in (1, 7, 30):
        v = check_sums(crowd, days)
        assert all(v["total"][c]["cost"] > 0 for c in COLUMNS)
    assert {r["kind"] for r in lines(v)} == {"work", "bot", "out", "unknown"} and v["total"]["guessed"] > 0
    assert {"first (지워짐)", "second", "solo", "gone bot"} <= {b["bot"] for r in v["rows"] for b in r["bots"]}


def test_changed_records_give_the_same_as_a_fresh_start(crowd):
    before = work(crowd, 30)
    rows = crowd.load.tokens(80)
    crowd.db.add_entries(rows)
    crowd.db.proxy_add(crowd.load.proxied(rows, 40))
    crowd.more(60)
    crowd.projects.reload()
    after = check_sums(crowd, 30)
    assert after["total"]["cost"] > before["total"]["cost"]
    crowd.cells.forget()
    crowd.calls.cells.forget()
    crowd.published = srv.pb.Published()
    crowd.works._known = (None, {})
    assert same(work(crowd, 30), after) == []


def test_unchanged_view_reads_nothing_and_builds_once(crowd, monkeypatch):
    first = crowd.api_work({"days": ["7"], "top": ["15"]})
    builds, loads = crowd.published.builds, (crowd.cells.loads, crowd.calls.cells.loads)
    with monkeypatch.context() as m:
        m.setattr(crowd.db, "read", lambda *x, **k: pytest.fail("바뀐 것이 없는데 DB 를 읽었다"))
        assert crowd.api_work({"days": ["7"], "top": ["15"]}) is first and crowd.published.builds == builds
    crowd.more(1, span=HOUR)                                  # GPT 나 Antigravity 의 새 기록 하나
    assert crowd.api_work({"days": ["7"], "top": ["15"]}) is not first
    assert (crowd.cells.loads - loads[0], crowd.calls.cells.loads - loads[1]) == (0, 1)
    second = crowd.api_work({"days": ["7"], "top": ["15"]})
    crowd.db.add_entries(crowd.load.tokens(1, span=HOUR))     # 클로드의 새 기록 하나
    assert crowd.api_work({"days": ["7"], "top": ["15"]}) is not second
    assert (crowd.cells.loads - loads[0], crowd.calls.cells.loads - loads[1]) == (1, 1)


def test_names_change_without_new_records(crowd):
    """봇 이름이나 부른 세션이 바뀌면 새 기록이 없어도 다시 만든다."""
    assert "solo" in {b["bot"] for r in work(crowd, 30)["rows"] for b in r["bots"]}
    crowd.db.project_bots_put([(CREW[2][0], CREW[2][1], "renamed", NOW)])
    crowd.projects.reload()
    # 출처표의 옛 이름은 이름만의 줄로 남는다
    assert "renamed" in {b["bot"] for r in work(crowd, 30)["rows"] for b in r["bots"]}
    before = work(crowd, 30)
    crowd.calls.callers.of, crowd.calls.callers.rev = (lambda conv: None), 1
    assert work(crowd, 30)["total"]["openai"]["guessed"] == 0 < before["total"]["openai"]["guessed"]


# ---------------------------------------------------------------- 화면

def html(tmp_path, *pages: dict) -> list[str]:
    p = tmp_path / "work.json"
    p.write_text(json.dumps({"pages": pages}), encoding="utf-8")
    r = subprocess.run(["node", str(ts.HERE / "web_harness.js"), str(ts.HERE.parent / "web" / "app.js"), str(p), "work"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@needs_node
def test_page_shows_guesses_inside_and_unknown_last(w, tmp_path):
    c = Claude(w)
    for n in range(20):
        c.said("w%d" % n, "/work/orca/workspaces/shop/n%02d" % n, n + 1.0)
    c.said("lost", "/tmp/y", 1000.0)
    c.said("odd", "/work/orca/workspaces/shop/odd", None, model="claude-odd-1", tokens=5000)
    c.proxied(source=("eval", "check", "실측", "<b>bot", "추정"))
    a = opened(w)
    cut, full, failed, empty = html(tmp_path, {"data": work(a, top=15)}, {"data": work(a), "all": True}, {"data": None, "err": "끊김"},
                                    {"data": dict(work(a, top=15), rows=[], rows_total=0, unknown=None, claude_ready=False)})
    assert "나머지 7개 펼치기" in cut and "접기" in full and "<b>bot" not in full and "&lt;b&gt;bot(추정)" in full
    for page in (cut, full):
        body = page[page.index("<tbody"):page.index("</tbody>")].split("</tr>")
        assert "모름" in body[-2] and "$1,000" in body[-2]              # 접혀 있어도 모름은 맨 아래에 있다
    assert "그중 추정 $" in text(cut) and "모름 $1,000" in text(cut[:cut.index("<table")])
    assert "단가 없음" in text(full) and "단가 없는 토큰 5" in text(full) and "$0.00" not in text(full)
    assert "불러오기 실패: 끊김" in failed
    assert "이 기간 사용 기록 없음" in empty and "읽기가 끝나지 않았거나" in empty


@needs_node
def test_opening_the_rest_never_brings_back_an_older_answer():
    """접은 동안 바뀐 값이, 다시 펼칠 때 전에 받아 둔 전체 목록으로 되돌아가지 않는다."""
    r = subprocess.run(["node", str(ts.HERE / "web_net.js"), str(ts.HERE.parent / "web" / "app.js"), "work_rest"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"opened": ["$20.00", True], "folded": ["$30.00", False], "waiting": ["$30.00", True],
                                    "failed": ["$30.00", False], "said": True, "again": ["$40.00", True], "back": ["$40.00", False], "dated": [True, True]}


@needs_node
def test_page_says_what_it_could_not_read(w, tmp_path):
    w.write(w.line(sid="a", usage={"in": 1}), "broken\n")
    a = opened(w)
    a.calls.path.unlink()
    a.calls.tick()
    if a.calls._thread:
        a.calls._thread.join()
    page = text(html(tmp_path, {"data": work(a)})[0])
    assert "GPT: opencodex 요청 기록 파일을 찾지 못했습니다" in page and "못 읽은 줄 1개" in page and "토큰 읽기 실패 1건" in page
