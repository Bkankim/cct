"""속도와 정확성 회귀 시험 - 시간이 아니라 질의 수, 읽은 행, 만든 횟수, 전송 크기로 잰다.

느려지는 길은 둘이다: 요청이 DB 나 셸을 다시 읽거나, 응답이 자료 양에 비례해 커지는 것. 둘 다 세면 드러난다.
빠른 대신 틀리지 않는지는 바뀐 곳만 고친 값과 처음부터 다시 만든 값을 견줘 본다.
실행: uv run --with pytest pytest dashboard/tests/test_speed.py -q
"""

from __future__ import annotations

import gzip
import http.client
import json
import random
import re
import sqlite3
import threading
import time
import types
from pathlib import Path

import pytest

import test_server as ts
from test_server import FIXTURES, app, client, fresh_price_memo  # noqa: F401  (fixture)

srv, pb = ts.srv, ts.srv.pb
NOW = int(time.time())        # load 를 쓰는 시험은 시계를 여기에 멈춘다
DAY = 86400
LABELS = ("main", "alt4", "alt5")
MODELS = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5")
FOLDERS = ("/work/a", "/work/b/c", "/work/orca/workspaces/shop/otter", "/work/.orca/bots/crew", "/work/.orca/bots/solo",
           "/tmp/x", None)
CREW = [("00000000-0000-4000-8000-00000000000a", "crew", "first", NOW - 12 * DAY),      # 한 폴더를 두 봇이 이어 썼다
        ("00000000-0000-4000-8000-00000000000b", "crew", "second", NOW),
        ("00000000-0000-4000-8000-00000000000c", "solo", "solo", NOW)]


class Load:
    """임의의 기록을 만든다. 같은 씨앗이면 같은 기록이다."""

    def __init__(self, tmp_path: Path, seed: int = 7):
        self.r, self.n = random.Random(seed), 0
        self.sessions_file = tmp_path / "sessions.jsonl"
        self.db_file = tmp_path / "dash.sqlite3"
        self.marks: list[dict] = []
        for k in range(40):
            self.mark("s%02d" % k, NOW - self.r.randrange(40 * DAY), self.r.choice(LABELS))

    def mark(self, sid: str, ts_: int, label: str) -> None:
        self.marks.append({"ts": ts_, "session_id": sid, "label": label})
        self.sessions_file.write_text("".join(json.dumps(m) + "\n" for m in self.marks), encoding="utf-8")

    def tokens(self, count: int, span: int = 38 * DAY) -> list[tuple]:
        out = []
        for _ in range(count):
            self.n += 1
            at = NOW - self.r.randrange(span)
            out.append(("m%d:req_%d" % (self.n, self.n), time.strftime("%Y-%m-%d", time.localtime(at)),
                        self.r.choice(MODELS), self.r.randrange(50), self.r.randrange(1, 900), self.r.randrange(400), 0,
                        self.r.randrange(90000), self.r.random() / 7, at, "s%02d" % self.r.randrange(40),
                        "proj%d" % self.r.randrange(5), self.r.choice(FOLDERS)))
        return out

    def caller(self) -> tuple[str | None, str | None]:
        """(부른 세션, 그 세션을 띄운 세션). 기록을 남기지 않는 호출은 호출마다 세션 번호가 다르다."""
        self.n += 1
        known = "s%02d" % self.r.randrange(40)
        return self.r.choice(((None, None), (known, None), ("h%d" % self.n, None), ("h%d" % self.n, known)))

    def proxied(self, tokens: list[tuple], extra: int = 0) -> list[tuple]:
        """대화 기록의 절반은 프록시를 거쳤고(끝난 시각은 조금 달라 옆 칸에 들기도 한다), extra 는 대화 기록이 없는 요청이다."""
        rows = [(t[0].split(":")[1], t[9] + self.r.randrange(-1500, 1500), t[2]) for t in tokens if self.r.random() < 0.5]
        for _ in range(extra):
            self.n += 1
            rows.append(("req_x%d" % self.n, NOW - self.r.randrange(38 * DAY), self.r.choice(MODELS)))
        out = []
        for rid, at, model in rows:
            r5, r7 = at - at % 18000 + 18000, at - at % (7 * DAY) + 7 * DAY
            out.append(("u" + rid, rid, at, self.r.choice(LABELS), self.r.choice(("mac", "box")), model,
                        self.r.choice(("swap", "pass")), 200, 5, self.r.randrange(500), self.r.randrange(9000), 40,
                        (at % 18000) / 18000, (at % (7 * DAY)) / (7 * DAY), r5, r7, "allowed", "allowed",
                        self.r.randrange(90000), self.r.choice((None, "tool")), *self.caller(),
                        self.r.choice((None, 0, 25, 40))))
        return out

    def app(self) -> "srv.App":
        return srv.App(cct=srv.FakeCct(FIXTURES, delay=0.0), state=srv.State(self.sessions_file.with_name("st.json")),
                       web_dir=ts.HERE.parent / "web", live_file=self.sessions_file.with_name("none"),
                       db=(db := srv.DashDB(self.db_file)), sessions_file=self.sessions_file,
                       projects=srv.pj.Projects(db, home="/work", sessions_file=self.sessions_file))


@pytest.fixture()
def load(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "now_i", lambda: NOW)
    # 만들어 둔 응답의 수명도 같은 시계로 본다 - 아니면 앞 시험들이 30초 넘게 걸린 기계에서 처음부터 만료돼 있다
    monkeypatch.setattr(pb, "time", types.SimpleNamespace(time=lambda: float(NOW), monotonic=time.monotonic))
    monkeypatch.setattr(srv, "today_str", lambda: time.strftime("%Y-%m-%d", time.localtime(NOW)))
    return Load(tmp_path)


@pytest.fixture()
def busy(load):
    """기록이 들어 있는 서버."""
    a = load.app()
    a.load = load
    a.db.project_bots_put(CREW)
    a.db.session_links_put([("s%02d" % k, "s%02d" % (k + 7), "orca") for k in range(12)])
    a.projects.reload()
    first = load.tokens(3000)
    a.db.add_entries(first)
    a.db.proxy_add(load.proxied(first, 400))
    for k in range(200):
        a.db.record_usage(load.r.choice(LABELS), {"state": "ok", "windows": {
            "5h": {"utilization": k % 40 / 40, "reset": NOW + 900}, "7d": {"utilization": k / 200, "reset": NOW + DAY}}},
            at=NOW - (200 - k) * 1200)
    yield a
    a.close()


def everything(a) -> dict:
    out = {"split": a._split_payload(), "tokens": a._tokens_payload(30)}
    for label in LABELS:
        for days in (1, 7, 30):
            out["%s/%d" % (label, days)] = a._account_payload(label, days)
    return json.loads(json.dumps(out))


def same(a, b, path="") -> list[str]:
    """다른 곳들. 금액은 더한 차례가 달라 생기는 끝자리(1e-9)만 봐준다."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [x for k in sorted(a.keys() | b.keys()) for x in (
            same(a[k], b[k], path + "." + k) if k in a and k in b else [path + "." + k + " 없음"])]
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return ["%s 길이 %d != %d" % (path, len(a), len(b))]
        return [x for n, (p, q) in enumerate(zip(a, b)) for x in same(p, q, "%s[%d]" % (path, n))]
    if isinstance(a, float) or isinstance(b, float):
        ok = a is not None and b is not None and abs(a - b) <= 1e-9 * max(1.0, abs(a))
        return [] if ok else ["%s %r != %r" % (path, a, b)]
    return [] if a == b else ["%s %r != %r" % (path, a, b)]


def scanned(a, rows: list[tuple]) -> None:
    """스캔 한 번: 기록을 더하고, 끝날 때 이름을 다시 읽는다(띄운 세션의 시작 폴더가 바뀌었을 수 있다)."""
    a.db.add_entries(rows)
    a.projects.reload()


def as_if_restarted(a) -> dict:
    fresh = a.load.app()
    try:
        return everything(fresh)
    finally:
        fresh.close()


# ---------------------------------------------------------------- 정확성: 바뀐 곳만 고친 값 = 처음부터 센 값

def test_incremental_equals_rebuild(busy):
    load, db = busy.load, busy.db
    want = as_if_restarted(busy)
    assert sum(want["%s/30" % l]["summary"]["requests"] for l in LABELS) > 1000      # 빈 자료로 통과하지 않게
    assert same(everything(busy), want) == []
    rows = [p for l in LABELS for p in want["%s/30" % l]["projects"]]
    assert {"bot", "workspace", "dir", "temp", "nolog"} <= {p["kind"] for p in rows}      # 이름 풀기도 견준다
    assert {"first (지워짐)", "second", "solo"} <= {b for p in rows for b in [*p["bots"], p["project"]]}

    def late():                          # 한참 전 시각의 기록이 늦게 온다
        rows = load.tokens(60)
        scanned(busy, rows)
        db.proxy_add(load.proxied(rows, 20))

    def grown():                         # 같은 응답의 완성본이 온다(출력이 커진다)
        rows = db.conn.execute("SELECT uniq, date, model, input, output, cache_5m, cache_1h, cache_read, cost, at,"
                               " session, project FROM tokens_entries ORDER BY uniq LIMIT 40").fetchall()
        db.add_entries([(*r[:4], r[4] + 500, *r[5:8], r[8] + 0.5, *r[9:]) for r in rows])

    def paired():                        # 대화 기록이 먼저 있고 프록시 기록이 나중에 온다 - 계정이 바뀐다
        rows = db.conn.execute("SELECT uniq, date, model, input, output, cache_5m, cache_1h, cache_read, cost, at"
                               " FROM tokens_entries WHERE rid NOT IN (SELECT rid FROM proxy_requests)"
                               " ORDER BY uniq LIMIT 80").fetchall()
        db.proxy_add(load.proxied(rows))

    def logged():                        # 프록시 기록이 먼저 있고 대화 기록이 나중에 온다 - 대화 기록 없는 몫에서 빠진다
        rows = db.conn.execute("SELECT rid, at, model FROM proxy_requests WHERE rid LIKE 'req_x%'"
                               " ORDER BY rid LIMIT 80").fetchall()
        assert len(rows) == 80
        db.add_entries([("l:" + rid, time.strftime("%Y-%m-%d", time.localtime(at - 1800)), model, 1, 1, 0, 0, 0, 0.1,
                         at - 1800, "s05", "proj1") for rid, at, model in rows])

    def recost():
        with db._lock, db.conn:
            db.conn.execute("UPDATE tokens_entries SET cost = cost * 1.5 WHERE model = ?", (MODELS[0],))

    def deleted():
        with db._lock, db.conn:
            db.conn.execute("DELETE FROM proxy_requests WHERE at < ?", (NOW - 20 * DAY,))

    def relabel():
        for k in range(6):               # 이어 연 세션이 다른 계정으로 바뀐다
            load.mark("s%02d" % k, NOW - 3 * DAY, LABELS[k % 3])

    def sourced():                       # 대화 기록이 없는 요청의 출처를 나중에 안다
        rows = db.conn.execute("SELECT uniq FROM proxy_requests WHERE rid LIKE 'req_x%' ORDER BY rid DESC LIMIT 60").fetchall()
        assert len(rows) == 60
        db.request_sources_put("t", [(u, "hook", "Hook", "측정", "second", "측정") for (u,) in rows], ("t", "1"))

    def split_later():                   # 옛 줄에 캐시 쓰기의 1시간 몫이 나중에 채워진다 - 단가가 달라진다
        rows = db.conn.execute("SELECT * FROM proxy_requests WHERE cache_write_1h IS NULL AND rid LIKE 'req_x%'"
                               " ORDER BY rid LIMIT 60").fetchall()
        assert len(rows) == 60 and db.proxy_add([(*r[:22], 40) for r in rows]) == 60

    def first_known():                   # 더 이른 메시지가 와서 세션의 시작 폴더가 바뀐다
        at = NOW - 45 * DAY
        db.add_entries([("e%d:req_e%d" % (k, k), time.strftime("%Y-%m-%d", time.localtime(at)), MODELS[0], 1, 1, 0, 0, 0,
                         0.1, at, "s%02d" % k, "proj1", "/work/.orca/bots/solo") for k in range(40)])
        busy.projects.reload()           # 스캔이 끝날 때마다 하는 일 - 띄운 세션의 시작 폴더도 다시 본다

    def opened():                        # 새 세션 둘: 하나는 기록이 있고, 하나는 프록시 기록만 먼저 왔다
        load.mark("n1", NOW - 5 * DAY, "main")
        db.add_entries([message("n1", 2 * DAY, "/work/a")])
        db.proxy_add([(*r[:2], NOW - DAY, "main", *r[4:20], sid, None) for r, sid in
                      zip(load.proxied([], 6), ("n1", "n2") * 3)])

    def reached_back():                  # 읽어 둔 구간 안에서 그 두 세션의 더 이른 메시지가 온다
        db.add_entries([message(sid, 3 * DAY, "/work/.orca/bots/solo") for sid in ("n1", "n2")])

    def message(sid, ago, cwd):
        load.n += 1
        return ("o%d:req_o%d" % (load.n, load.n), time.strftime("%Y-%m-%d", time.localtime(NOW - ago)), MODELS[0],
                1, 1, 0, 0, 0, 0.1, NOW - ago, sid, "proj1", cwd)

    def renamed():                       # 봇 이름이 바뀌고 띄운 세션을 새로 안다
        db.project_bots_put([(CREW[2][0], "solo", "renamed", NOW)])
        db.session_links_put([("s%02d" % k, "s%02d" % (k - 5), "orca") for k in range(20, 30)])
        busy.projects.reload()

    def history():                       # 지나간 시각의 조회 기록이 끼어든다
        for k in range(10):
            db.record_usage("main", {"state": "ok", "windows": {"7d": {"utilization": k / 10, "reset": NOW + DAY}}},
                            at=NOW - 3 * DAY + k * 60)

    before = want
    for step in (late, grown, paired, logged, sourced, split_later, first_known, opened, reached_back, renamed, recost, deleted, relabel, history, late):
        step()
        got, want = everything(busy), as_if_restarted(busy)
        assert same(got, want) == [], step.__name__
        assert same(want, before) != [], "%s 가 아무것도 바꾸지 않았다" % step.__name__
        before = want


def test_failed_read_does_not_leave_a_smaller_total(busy, monkeypatch):
    want = everything(busy)
    scanned(busy, busy.load.tokens(50))
    real, calls = busy.db.usage_rows, []

    def broken(a, b):
        calls.append(a)
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(busy.db, "usage_rows", broken)
    for _ in range(60):                  # 바뀐 칸이 여럿이라 한 번 실패로는 하나만 잃는다
        with pytest.raises(sqlite3.OperationalError):
            busy._account_payload("main", 30)
    assert len(calls) == 60
    monkeypatch.setattr(busy.db, "usage_rows", real)
    got = everything(busy)
    assert same(got, as_if_restarted(busy)) == []
    assert same(got, want) != []


def test_write_from_another_process_is_picked_up(busy):
    before = everything(busy)
    other = srv.DashDB(busy.load.db_file)
    other.add_entries(busy.load.tokens(50))
    other.close()
    assert busy.db.touched_elsewhere() is True and busy.db.touched_elsewhere() is False
    busy.cells.forget()                                    # 스케줄러가 하는 일
    busy.projects.reload()
    got = everything(busy)
    assert same(got, as_if_restarted(busy)) == [] and same(got, before) != []


# ---------------------------------------------------------------- 질의 수와 읽은 행

class Meter:
    """DB 로 가는 질의와 돌아온 행을 센다."""

    def __init__(self, a, monkeypatch):
        self.sql: list[str] = []
        self.rows = 0
        for conn in {a.db.conn, a.db._reader}:
            conn.set_trace_callback(self.sql.append)
        for name in ("read", "usage_rows", "daily_rows"):
            monkeypatch.setattr(a.db, name, self._counted(getattr(a.db, name)))

    def _counted(self, fn):
        def inner(*args):
            got = fn(*args)
            self.rows += sum(map(len, got)) if isinstance(got, tuple) else len(got)
            return got
        return inner

    def take(self) -> tuple[int, int]:
        got = len(self.sql), self.rows
        self.sql.clear()
        self.rows = 0
        return got


VIEWS = [("split",), ("history", 24), ("tokens", 30)] + [("account", l, d, 10) for l in LABELS for d in (7, 30)]


def test_unchanged_view_runs_no_sql(busy, monkeypatch):
    m = Meter(busy, monkeypatch)
    first = [busy._publish(v).etag for v in VIEWS]
    queries, rows = m.take()
    assert queries > 0 and rows > 1000 and busy.published.builds == len(VIEWS)      # 처음에는 정말 읽는다
    for _ in range(5):
        assert [busy._publish(v).etag for v in VIEWS] == first
    assert m.take() == (0, 0)
    assert busy.published.builds == len(VIEWS)


def test_one_new_message_reads_only_its_cell(busy, monkeypatch):
    everything(busy)
    row = busy.load.tokens(1, span=600)[0]
    m = Meter(busy, monkeypatch)
    loads = busy.cells.loads
    busy.db.add_entries([row])
    label = srv.label_at(srv.load_sessions(busy.sessions_file)[row[10]], row[9])
    before = busy._account_payload(label or "main", 7)["summary"]["requests"]
    queries, rows = m.take()
    assert before > 0 and busy.cells.loads - loads == 1     # 15분 칸 하나
    assert 0 < rows <= 40                                   # 3천 줄 중 그 칸의 줄만
    assert queries <= 40                                    # 쓰기, 트리거, 읽기를 다 더해서


def test_viewed_range_uses_an_index(busy):
    plans = []
    for sql, args in (("SELECT * FROM tokens_entries WHERE at >= ? AND at < ?", (NOW - 900, NOW)),
                      ("SELECT * FROM proxy_requests WHERE at >= ? AND at < ?", (NOW - 900, NOW)),
                      ("SELECT * FROM history WHERE label = ? AND at >= ? ORDER BY at, src", ("main", NOW - 900))):
        plans += [r[3] for r in busy.db.read("EXPLAIN QUERY PLAN " + sql, args)]
    assert len(plans) == 3 and all(p.startswith("SEARCH") for p in plans), plans


def test_failed_requests_are_found_without_reading_the_rest(busy):
    """화면이 10초마다 묻는 24시간 실패 집계는 실패한 줄만 읽는다."""
    seen: list[str] = []
    busy.db._reader.set_trace_callback(seen.append)
    busy.db.proxy_add([("f%d" % k, "f%d" % k, NOW - 60, "main", "mac", MODELS[0], "swap", 529, *(None,) * 14) for k in range(3)])
    assert busy.db.proxy_errors(NOW - DAY) == [{"err": "http_529", "n": 3, "last": NOW - 60}]
    plan = [r[3] for r in busy.db.read("EXPLAIN QUERY PLAN " + seen[0])]
    assert plan[0].startswith("SEARCH proxy_requests USING INDEX idx_proxy_failed"), plan


def test_price_table_is_searched_once_per_model(busy):
    everything(busy)
    seen = srv.price_match.cache_info()
    assert 0 < seen.misses <= len(MODELS) and seen.hits > 500


def test_reused_bot_folder_is_split_at_the_turn(load):
    """세션 하나가 봇 폴더의 주인이 바뀐 시각을 걸쳐도 메시지마다 그 시각의 봇 몫이다."""
    a, turn = load.app(), CREW[0][3]
    a.db.project_bots_put(CREW)
    a.projects.reload()
    load.mark("long", NOW - 30 * DAY, "main")
    a.db.add_entries([("k%d:r%d" % (k, k), "2026-01-01", MODELS[0], 1, 1, 0, 0, 0, 1.0, turn + step, "long", "crew",
                       "/work/.orca/bots/crew") for k, step in enumerate((-9000, -5, 0, 1, 700, 9000, 99999))])
    got = {p["project"]: (p["requests"], p["cost"]) for p in a._account_payload("main", 30)["projects"]}
    a.close()
    assert got == {"first (지워짐)": (3, 3.0), "second": (4, 4.0)}


def test_middle_owner_is_not_swallowed_by_equal_ends(load):
    """가운데 구간의 봇만 이름이 다르고 양 끝은 같아도, 띄운 봇과 창의 세션 수를 메시지마다의 뜻으로 센다."""
    a = load.app()
    a.db.project_bots_put([("00000000-0000-4000-8000-00000000000%d" % k, "crew", name, NOW - ago * DAY)
                           for k, name, ago in ((1, "x", 6), (2, "y", 4), (3, "x", 2), (4, "z", 0))])
    a.db.record_usage("main", {"state": "ok", "windows": {"7d": {"utilization": 0.5, "reset": NOW + 3600}}}, at=NOW - 60)
    a.db.add_entries([("b:b", "2026-01-01", MODELS[0], 1, 1, 0, 0, 0, 0, NOW - 30 * DAY, "boss", "crew", "/work/.orca/bots/crew")])
    a.db.session_links_put([("kid", "boss", "orca")])
    a.projects.reload()
    a.db.proxy_add([("p%d" % k, "p%d" % k, NOW - ago * DAY - 60, "main", "mac", MODELS[0], "swap", 200, 100, 0, 0, 0, None, None,
                     None, None, None, None, 5, "tool", "h", "boss") for k, ago in enumerate((6, 5, 3))])
    a.db.add_entries([("k%d:r%d" % (k, k), "2026-01-01", MODELS[0], 1, 1, 0, 0, 0, 1.0, NOW - ago * DAY - 60, "kid", "a", "/work/a")
                      for k, ago in enumerate((6, 5, 3))])
    load.mark("kid", NOW - 30 * DAY, "main")
    d = a._account_payload("main", 7)
    a.close()
    assert [sorted(p["bots"]) for p in d["projects"] if p["requests"] == 3] == [["x (지워짐)", "y (지워짐)"]]
    rows = {s["session"] for s in d["sessions"]}
    assert len(rows) == 4 and d["windows"][0]["sessions"] == 4      # kid 하나, 부른 봇이 셋인 헤드리스


def test_names_are_resolved_once_per_caller(busy, monkeypatch):
    """기록을 남기지 않는 호출은 호출마다 키가 다르다 - 줄이 하나 늘 때마다 전부 다시 풀면 안 된다."""
    calls = []
    real = busy.projects.resolve
    monkeypatch.setattr(busy.projects, "resolve", lambda *a, **k: calls.append(1) or real(*a, **k))
    busy._account_payload("main", 30)
    assert len(calls) > 300
    calls.clear()
    row = busy.load.proxied([], 1)[0]
    busy.db.proxy_add([(*row[:2], NOW - 60, "main", *row[4:])])
    busy._account_payload("main", 30)
    assert len(calls) <= 2


def test_new_name_reaches_a_finished_answer(busy):
    """금액이 그대로여도 봇 이름이 바뀌면 만들어 둔 응답을 다시 쓰지 않는다."""
    name = ("account", "main", 30, 0)
    assert b'"solo"' in busy._publish(name).raw
    busy.db.project_bots_put([(CREW[2][0], "solo", "renamed", NOW)])
    busy.projects.reload()
    raw = busy._publish(name).raw
    assert b'"renamed"' in raw and b'"solo"' not in raw


def test_trim_empties_the_key_table_too(busy):
    busy._account_payload("main", 30)
    assert busy.cells.trim(NOW - 40 * DAY) is False and len(busy.cells.keys) > 300      # 쓰는 구간은 그대로 둔다
    assert busy.cells.trim(NOW - 5 * DAY) is True and busy.cells.keys == []
    assert same(everything(busy), as_if_restarted(busy)) == []


# ---------------------------------------------------------------- 전송 크기, ETag, 첫 화면

@pytest.fixture()
def http_app(busy):
    httpd = srv.make_server("127.0.0.1", 0, busy)
    threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()

    def get(path: str, **headers):
        c = http.client.HTTPConnection("127.0.0.1", busy.port, timeout=20)
        c.request("GET", path, headers={k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r, raw
    busy.get = get
    yield busy
    httpd.shutdown()
    httpd.server_close()


def test_account_view_size_does_not_follow_session_count(http_app):
    sizes = {}
    for sessions in (30, 1500):
        rows = [("big%d-%d:r" % (sessions, k), time.strftime("%Y-%m-%d"), MODELS[0], 1, 9, 0, 0, 0, 0.01, NOW - 60 - k,
                 "big%d" % k, "proj") for k in range(sessions)]
        for k in range(sessions):
            http_app.load.marks.append({"ts": NOW - 4000, "session_id": "big%d" % k, "label": "main"})
        http_app.load.mark("last", NOW - 4000, "main")
        http_app.db.add_entries(rows)
        r, raw = http_app.get("/api/account?label=main&days=7&top=10", Accept_Encoding="gzip")
        body = json.loads(gzip.decompress(raw))
        assert r.status == 200 and len(body["sessions"]) == 10 and body["sessions_total"] >= sessions
        sizes[sessions] = len(raw)
    assert sizes[1500] < sizes[30] * 1.2, sizes
    assert sizes[1500] < 30_000, sizes


def test_top_sessions_add_up_with_the_rest(busy):
    full, top = busy._account_payload("main", 30), busy._account_payload("main", 30, 10)
    assert len(full["sessions"]) > 10 == len(top["sessions"])
    assert top["sessions"] == full["sessions"][:10] and top["sessions_total"] == len(full["sessions"])
    assert top["summary"] == full["summary"]
    assert abs(sum(s["cost"] for s in full["sessions"]) - full["summary"]["cost"]) < 1e-9
    big = max(full["sessions"], key=lambda s: s["cache_read"])
    assert top["top_cache"]["cache_read"] == big["cache_read"]


def test_etag_304_has_no_body_and_changes_with_the_data(http_app):
    for path in ("/api/state", "/api/split", "/api/history?hours=24", "/api/tokens?days=30",
                 "/api/account?label=main&days=7&top=10", "/api/proxy", "/api/services"):
        r, raw = http_app.get(path)
        assert r.status == 200 and raw and r.getheader("ETag"), path
        assert r.getheader("Cache-Control") == "no-store", path      # 계정 자료는 디스크에 남기지 않는다
        again, empty = http_app.get(path, If_None_Match=r.getheader("ETag"))
        assert (again.status, empty) == (304, b""), path
    path = "/api/account?label=main&days=7&top=10"
    old = http_app.get(path)[0].getheader("ETag")
    http_app.load.mark("fresh", NOW - 100, "main")
    http_app.db.add_entries([("x:req_new", time.strftime("%Y-%m-%d"), MODELS[0], 1, 1, 0, 0, 0, 1.0, NOW - 50, "fresh", "p")])
    r, raw = http_app.get(path, If_None_Match=old)
    assert r.status == 200 and r.getheader("ETag") != old and raw


def boot_of(html: str) -> dict:
    found = re.findall(r'<script type="application/json" id="boot">(.*?)</script>', html, re.S)
    assert len(found) == 1
    return json.loads(found[0])


def test_first_page_carries_its_data(http_app):
    http_app._warm()
    r, raw = http_app.get("/", Accept_Encoding="gzip")
    html = gzip.decompress(raw).decode("utf-8")
    boot = boot_of(html)
    assert set(boot) == {"/api/state", "/api/split", "/api/history?hours=24", "/api/tokens?days=30",
                         "/api/proxy", "/api/services"}
    for path, item in boot.items():                 # 실어 보낸 값과 따로 부른 값이 같다
        got = http_app.get(path)
        assert item["etag"] == got[0].getheader("ETag") and item["data"] == json.loads(got[1]), path
    assert len(raw) < 60_000 and r.getheader("Cache-Control") == "no-store"
    asset = re.search(r'src="(app\.js\?v=[0-9a-f]+)"', html)
    assert asset
    js, _ = http_app.get("/" + asset.group(1))
    assert "immutable" in js.getheader("Cache-Control")
    assert "immutable" not in http_app.get("/app.js")[0].getheader("Cache-Control")


def test_boot_data_cannot_close_its_script_tag(http_app):
    evil = "</script><script>alert(1)</script><!--"
    http_app.state.data["log"].insert(0, {"at": NOW, "cmd": evil, "rc": 0, "ms": 1})
    http_app.snapshot()
    html = http_app.get("/")[1].decode("utf-8")
    assert "alert(1)" in html and evil not in html
    assert boot_of(html)["/api/state"]["data"]["log"][0]["cmd"] == evil


# ---------------------------------------------------------------- 부분 실패

def test_one_dead_part_leaves_the_rest_visible(http_app, monkeypatch):
    def dead(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(http_app.db, "recent_window", dead)
    monkeypatch.setattr(http_app, "_split_payload", dead)
    r, raw = http_app.get("/api/state")
    body = json.loads(raw)
    assert r.status == 200 and body["accounts"] and body["degraded"] == ["요금제"]
    r, raw = http_app.get("/api/split")
    assert r.status == 500 and json.loads(raw)["error"]["code"] == "internal"
    assert http_app.get("/api/history?hours=24")[0].status == 200


def test_page_opens_while_the_db_is_dead(http_app, monkeypatch):
    http_app._warm()
    whole = boot_of(http_app.get("/")[1].decode("utf-8"))

    def dead(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(http_app.db, "take_dirty", dead)
    monkeypatch.setattr(http_app.db, "proxy_errors", dead)
    r, raw = http_app.get("/")
    assert r.status == 200 and "/api/proxy" in whole
    assert set(boot_of(raw.decode("utf-8"))) == {"/api/state", "/api/services"}


# ---------------------------------------------------------------- 동시 실행: 선형성, 한 번만 만들기, 멈추지 않음

def finish(threads: list[threading.Thread], sec: float = 20) -> None:
    for t in threads:
        t.daemon = True              # 멈춘 스레드가 있으면 매달리지 않고 실패로 끝나게
        t.start()
    end = time.monotonic() + sec
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    assert not [t for t in threads if t.is_alive()], "끝나지 않은 스레드가 있다"


def wait_for(grows: list, more: int, sec: float = 5) -> None:
    """다른 스레드가 이 목록에 more 개를 더할 때까지. 느린 기계에서도 쓰기와 읽기가 정말 엇갈리게 한다."""
    want, end = len(grows) + more, time.monotonic() + sec
    while len(grows) < want and time.monotonic() < end:
        time.sleep(0.001)


def test_published_is_built_once_for_a_crowd():
    p, gate, builds = pb.Published(), threading.Event(), []

    def build():
        gate.wait(5)
        builds.append(1)
        return {"n": len(builds)}, time.time() + 60
    got = []
    ts_ = [threading.Thread(target=lambda: got.append(p.get("a", lambda: 1, build).raw)) for _ in range(12)]
    threading.Timer(0.1, gate.set).start()
    finish(ts_)
    assert len(got) == 12 and len(set(got)) == 1 and len(builds) == 1


def test_change_during_a_build_is_not_hidden():
    p, box = pb.Published(), {"v": 1}

    def build():
        v = box["v"]
        box["v"] = 2                            # 만드는 사이 자료가 바뀐다
        return v, time.time() + 60
    assert [p.get("a", lambda: box["v"], build).raw for _ in range(2)] == [b"1", b"2"]


def test_published_answer_is_never_older_than_the_request():
    """쓰기가 이어지는 동안 읽어도, 요청이 시작될 때 이미 끝난 쓰기는 반드시 답에 들어 있다."""
    p, box, stop, bad, reads = pb.Published(), {"v": 0}, threading.Event(), [], []

    def build():
        v = box["v"]
        time.sleep(0.0005)
        return {"v": v}, time.time() + 60

    def write():
        for _ in range(200):
            box["v"] += 1
            time.sleep(0.001)
        stop.set()

    def read():
        last = 0
        while not stop.is_set():
            time.sleep(0.0003)
            floor = box["v"]
            v = json.loads(p.get("a", lambda: box["v"], build).raw)["v"]
            reads.append(v)
            if v < floor or v < last:
                bad.append((floor, last, v))
            last = v
    finish([threading.Thread(target=write), *(threading.Thread(target=read) for _ in range(6))])
    assert len(set(reads)) > 10 and bad == []


def test_watched_read_that_began_before_a_switch_is_dropped():
    box, started, release = {"v": "old"}, threading.Event(), threading.Event()

    def read():
        v = box["v"]
        if v == "old":
            started.set()
            release.wait(5)
        return v
    w, got, late = pb.Watched(read, lambda: 0, 60), [], []
    early = threading.Thread(target=lambda: late.append(w.get()))
    early.start()
    assert started.wait(5)
    box["v"] = "new"
    w.invalidate()                              # 전환이 끝났다
    finish([threading.Thread(target=lambda: got.append(w.get()[0]))], 3)
    assert got == ["new"]                       # 옛 읽기가 아직 도는데도 기다리지 않는다
    release.set()
    early.join(5)
    assert not early.is_alive() and w.get()[0] == "new"
    assert [x[0] for x in late] == ["new"]      # 전환과 겹친 요청도 버린 값을 들고 나가지 않는다


def test_watched_answers_even_if_switches_never_stop():
    n = [0]

    def read():
        n[0] += 1
        w.invalidate()
        return n[0]
    w = pb.Watched(read, lambda: 0, 60)
    value, _at, stale = w.get()
    assert value == 2 and n[0] == 2 and stale   # 한 번만 다시 읽고, 또 겹친 값은 옛 값이라고 알린다


def test_watched_broken_check_does_not_lock_the_reader():
    def good(value):
        checks.append(value)
        raise RuntimeError("판정 실패")
    checks, got = [], []
    w = pb.Watched(lambda: 1, lambda: 0, 0.0, good)
    assert w.get()[2] and w.get()[2]            # 판정 못 한 값은 옛 값이라고 알리고, 뒤에서 다시 읽는다
    wait_for(checks, 2 - len(checks))
    finish([threading.Thread(target=lambda: got.append(w.get(fresh=True)[0]))], 5)
    assert got == [1]


def test_watched_serves_old_value_with_its_time_then_refreshes():
    n, slow = [0], threading.Event()

    def read():
        n[0] += 1
        if n[0] > 1:
            slow.wait(5)
        return n[0]
    w = pb.Watched(read, lambda: 0, 0.0)
    first = w.get()
    crowd = []
    finish([threading.Thread(target=lambda: crowd.append(w.get())) for _ in range(8)])
    assert [c[0] for c in crowd] == [1] * 8                  # 느린 읽기를 기다리지 않는다
    assert all(c[1] == first[1] and c[2] for c in crowd)     # 읽은 시각은 옛것 그대로, 다시 읽는 중
    slow.set()
    for _ in range(200):
        if w._made[0] == 2:
            break
        time.sleep(0.01)
    assert w._made[0] == 2 and n[0] == 2                     # 여덟이 물어도 한 번만 다시 읽었다


def test_watched_failed_refresh_keeps_last_good_value():
    seq = iter(["good", "bad", "bad", "back"])
    w = pb.Watched(lambda: next(seq), lambda: 0, 0.0, good=lambda v: v != "bad")
    first = w.get()
    seen = []
    for _ in range(300):
        got = w.get()
        seen.append(got[0])
        if got[0] == "back":
            break
        assert got[1] == first[1] and got[2]                 # 실패하는 동안 새 시각을 붙이지 않는다
        time.sleep(0.01)
    assert seen[0] == "good" and seen[-1] == "back" and "bad" not in seen


def test_watched_failed_value_gives_way_to_a_newer_one():
    seq, end = iter(["bad"]), time.monotonic() + 5
    w = pb.Watched(lambda: next(seq, "bad: 일부는 읽음"), lambda: 0, 60, good=lambda v: "bad" not in v)
    assert w.get()[0] == "bad"
    while w.get()[0] == "bad" and time.monotonic() < end:      # 지킬 값이 없으면 덜 실패한 새 값이라도 받는다
        time.sleep(0.01)
    assert w.get()[0] == "bad: 일부는 읽음" and w.get()[2]


def test_watched_reader_crash_does_not_block_others():
    n = [0]

    def read():
        n[0] += 1
        if n[0] == 1:
            time.sleep(0.05)
            raise RuntimeError("죽음")
        return "ok"
    w, got = pb.Watched(read, lambda: 0, 60), []

    def one():
        try:
            got.append(w.get()[0])
        except RuntimeError:
            got.append("crash")
    finish([threading.Thread(target=one) for _ in range(6)], 10)
    assert sorted(got) == ["crash"] + ["ok"] * 5


def test_reads_during_switches_never_go_back(client, app):  # noqa: F811
    """전환과 읽기를 함께 돌린다. 전환 응답을 받은 뒤 시작한 읽기는 그 전환(또는 더 뒤의 것)을 보인다."""
    done, bad, reads = [], [], []
    order = ["alt4", "main", "alt2"] * 4
    stop = threading.Event()

    def switch():
        for label in order:
            code, body = client.post("/api/use", {"label": label})
            if code != 200 or [a["label"] for a in body["state"]["accounts"] if a["active"]] != [label]:
                bad.append(("switch", label, code))
            done.append(label)
            wait_for(reads, 5)
        stop.set()

    def read():
        conn = http.client.HTTPConnection("127.0.0.1", app.port, timeout=20)      # 연결 하나로 - 포트를 다 쓰지 않게
        while not stop.is_set():
            time.sleep(0.002)
            k = len(done)
            conn.request("GET", "/api/state")
            body = json.loads(conn.getresponse().read())
            active = [a["label"] for a in body["accounts"] if a["active"]]
            reads.append(active)
            # 읽는 동안 다음 전환이 끝났을 수 있으므로 k-1 번째 이후 어느 것이든 맞다
            if k and active not in [[x] for x in order[k - 1:]]:
                bad.append(("read", k, active))
    finish([threading.Thread(target=switch), *(threading.Thread(target=read) for _ in range(4))], 40)
    assert len(done) == len(order) and len(reads) >= 5 * len(order) and bad == []


@pytest.mark.parametrize("name, missed", [("doctor", "진단"), ("ls", "계정 목록")])
def test_switch_survives_another_command_timing_out(client, app, monkeypatch, name, missed):  # noqa: F811
    def state():
        r = app.api_state()
        return json.loads(r.raw), r.stale

    def active(body):
        return [x["label"] for x in body["accounts"] if x["active"]]
    assert active(state()[0]) != ["alt4"]                                  # 옛 값이 만들어져 있다
    real, dead = getattr(app.cct, name), srv.CctResult(124, "", "시간 초과", 1, "cct")
    monkeypatch.setattr(app.cct, name, lambda: ({"at": 0, "rc": 124, "items": []} if name == "doctor" else [], dead))
    code, body = client.post("/api/use", {"label": "alt4"})
    assert code == 200 and body["state"]["status"]["active"] == "alt4" and body["state"]["degraded"] == [missed]
    got, stale = state()
    assert got["status"]["active"] == "alt4" and got["degraded"] == [missed] and stale      # 못 읽은 것은 못 읽었다고 알린다
    monkeypatch.setattr(app.cct, name, real)
    end = time.monotonic() + 3                                             # ttl(5초)을 기다리지 않고 낫는다
    while state()[1] and time.monotonic() < end:
        time.sleep(0.05)
    got, stale = state()
    assert active(got) == ["alt4"] and got["degraded"] == [] and not stale


def test_totals_stay_whole_while_writes_arrive(busy):
    """쓰는 동안 만든 응답도 어느 한 시점의 합계여야 한다: 세션 합 = 전체 합, 건수는 줄지 않는다."""
    load, stop, bad, seen = busy.load, threading.Event(), [], []

    def write():
        for _ in range(30):
            rows = load.tokens(20, span=5 * DAY)
            scanned(busy, rows)
            wait_for(seen, 1)
        stop.set()

    def read(label):
        last = 0
        while not stop.is_set():
            d = json.loads(busy._publish(("account", label, 30, 0)).raw)
            n = d["summary"]["requests"]
            seen.append(n)
            if sum(s["requests"] for s in d["sessions"]) != n or n < last:
                bad.append((label, last, n))
            last = n
    finish([threading.Thread(target=write), *(threading.Thread(target=read, args=(l,)) for l in LABELS)], 60)
    assert len(set(seen)) > 5 and bad == []
    assert same(everything(busy), as_if_restarted(busy)) == []


def test_concurrent_switches_answer_for_themselves(app, monkeypatch):  # noqa: F811
    """두 전환이 겹쳐도 각 응답의 활성 계정은 자기가 고른 계정이다."""
    real = app.cct.use

    def slow(label):
        got = real(label)
        time.sleep(0.01)
        return got
    monkeypatch.setattr(app.cct, "use", slow)
    got = []

    def one(label):
        for _ in range(8):
            code, body = app.api_use({"label": label})
            got.append((label, code, [a["label"] for a in body["state"]["accounts"] if a["active"]]))
    finish([threading.Thread(target=one, args=(l,)) for l in ("main", "alt4", "alt2")])
    assert len(got) == 24 and [g for g in got if g[1] != 200 or g[2] != [g[0]]] == []
