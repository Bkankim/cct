"""GPT 요청 기록(calls.py) 시험: 이어 읽기, 토큰과 금액, 계정 잇기, 부른 곳, 화면.

기록은 전부 여기서 지어낸다. 실제 기록 파일과 인증 파일은 열지 않는다.
실행: uv run --with pytest pytest dashboard/tests/test_calls.py -q
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

import test_server as ts
from test_server import FIXTURES, app, client, fresh_price_memo  # noqa: F401  (fixture)

srv, ca = ts.srv, ts.srv.ca
NOW = int(time.time())
HOUR, DAY = 3600, 86400
W1, W2, W3 = NOW + 2 * DAY, NOW + 3 * DAY, NOW - 3 * DAY        # 주간 창 초기화 시각
ACCT = {"openai": "acct-one", "openai-2": "acct-two"}
BOT = ("00000000-0000-4000-8000-000000000001", "helper", "helper bot", NOW)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class World:
    """요청 기록 파일, 세션 기록 폴더, 카드 둘."""

    def __init__(self, tmp: Path, cards: tuple = (("openai", digest("acct-one"), W1), ("openai-2", digest("acct-two"), W2))):
        self.tmp, self.log, self.sessions = tmp, tmp / "usage.jsonl", tmp / "sessions"
        self.sessions.mkdir()
        self.cards, self.n = list(cards), 0
        self.db = srv.DashDB(tmp / "dash.sqlite3")
        self.db.project_bots_put([BOT])
        self.db.project_places_put([("/work/orca/workspaces/shop/otter", None, "Fix login")])
        self.projects = srv.pj.Projects(self.db, home="/work")
        self.calls = self.open()

    def open(self):
        return ca.CallLog(self.db, srv.cl, srv.pj, self.log, self.sessions, cards=lambda: self.cards)

    def line(self, at: int = NOW - HOUR, sid: str | None = "s1", provider: str = "openai", model: str = "gpt-6.3-astra",
             i: int = 1000, c: int = 400, o: int = 50, r: int = 20, **over) -> dict:
        self.n += 1
        d = {"requestId": "req-%d" % self.n, "timestamp": at * 1000, "provider": provider, "model": model,
             "servedModel": model, "clientName": "codex_exec", "responseServiceTier": "default", "status": 200,
             "usageStatus": "reported", "cacheProvenance": "observed",
             "usage": {"inputTokens": i, "cachedInputTokens": c, "cacheReadInputTokens": c, "cacheCreationInputTokens": 0,
                       "outputTokens": o, "reasoningOutputTokens": r, "totalTokens": i + o}}
        if sid:
            d["conversationId"] = digest(sid)[:32]
        d.update(over)
        return {k: v for k, v in d.items() if v is not None}

    def write(self, *lines, mode: str = "a") -> None:
        with open(self.log, mode, encoding="utf-8") as fh:
            for x in lines:
                fh.write(x if isinstance(x, str) else json.dumps(x) + "\n")

    def session(self, sid: str, cwd: str | None, answers: list[tuple] = (), creator: str | None = None, root: str | None = None,
                started: int = NOW - HOUR - 5, used: float = 10.0) -> Path:
        """answers: (끝난 시각, 입력, 캐시, 출력, 창)"""
        meta = {"id": sid, "session_id": root or sid, "cwd": cwd, "timestamp": iso(started), "creator_account_id": creator}
        out = [{"timestamp": iso(started), "type": "session_meta", "payload": meta}]
        for at, i, c, o, win in answers:
            out.append({"timestamp": iso(at), "type": "event_msg", "payload": {
                "type": "token_count", "info": {"last_token_usage": {"input_tokens": i, "cached_input_tokens": c, "output_tokens": o}},
                "rate_limits": {"primary": {"window_minutes": 300, "used_percent": 1.0, "resets_at": NOW + 60},
                                "secondary": {"window_minutes": 10080, "used_percent": used, "resets_at": win}}}})
        f = self.sessions / (sid + ".jsonl")
        f.write_text("".join(json.dumps(x) + "\n" for x in out), encoding="utf-8")
        return f

    def read(self) -> None:
        self.calls.tick()
        if self.calls._thread:
            self.calls._thread.join()
        self.calls.read_sessions()

    def view(self, pid: str | None = "openai", days: int = 7, calls=None) -> dict:
        return (calls or self.calls).view(self.projects, pid, days, lambda c: srv.client_name(c) or "도구 모름", NOW)


@pytest.fixture()
def w(tmp_path):
    world = World(tmp_path)
    yield world
    world.calls.close()
    if world.calls._thread:
        world.calls._thread.join()
    world.db.close()


def nums(row: dict) -> tuple:
    return tuple(row[k] for k in ("requests", "input", "cache_read", "output"))


# ---------------------------------------------------------------- 토큰과 금액

def test_cache_and_reasoning_are_counted_once(w):
    """입력에는 캐시가, 출력에는 추론이 이미 들어 있다."""
    w.write(w.line(i=1_000_000 // 4, c=100_000, o=10_000, r=9_000, provider="openai-pa1b2c3"))
    w.read()
    s = w.view(ca.UNKNOWN)["summary"]
    assert nums(s) == (1, 150_000, 100_000, 10_000)
    assert s["cost"] == pytest.approx((150_000 * 8 + 100_000 * 0.40 + 10_000 * 40) / 1e6)


def test_long_context_price_applies_to_the_whole_request():
    assert ca.price("gpt-6.3-astra", "default", 272_000, 0, 0, 0) == pytest.approx(272_000 * 8 / 1e6)
    assert ca.price("gpt-6.3-astra", "default", 1, 272_000, 0, 100) == pytest.approx((16 + 272_000 * 0.8 + 100 * 60) / 1e6)


def test_cache_write_has_its_own_price():
    assert ca.price("gpt-6-luna", "", 0, 0, 1000, 0) == pytest.approx(1000 * 0.125 / 1e6)
    assert ca.price("gpt-5.5", "", 0, 0, 1000, 0) is None        # 표에 캐시 쓰기 단가가 없다


@pytest.mark.parametrize("model,tier", [("gpt-7-new", "default"), ("gpt-6.3-astra-mini", "default"),
                                        ("gpt-6.3-astra", "priority"), ("gpt-6.3-astra", "flex")])
def test_unknown_price_is_not_zero(w, model, tier):
    w.write(w.line(model=model, responseServiceTier=tier), w.line())
    w.read()
    v = w.view(ca.UNKNOWN)
    assert v["summary"]["unpriced"] == 1050 and v["summary"]["cost"] > 0
    assert {m["model"]: m["unpriced"] for m in v["models"]}[model] >= 1050


def test_dated_model_name_uses_the_same_price():
    assert ca.price("gpt-6-luna-2026-07-01", "default", 1000, 0, 0, 0) == ca.price("gpt-6-luna", "default", 1000, 0, 0, 0)


def test_other_providers_are_left_out(w):
    w.write(w.line(provider="muse"), w.line(provider="unknown"), w.line(provider="openai-compatible"),
            w.line(provider="xai", model="gpt-6.3-astra"), w.line())
    w.read()
    assert w.db.read("SELECT COUNT(*) FROM call_log") == [(1,)]


# ---------------------------------------------------------------- 못 읽은 것

@pytest.mark.parametrize("usage", [
    {"inputTokens": "1000", "cachedInputTokens": 0, "outputTokens": 5},
    {"inputTokens": 1000, "outputTokens": 5},                                         # 캐시 칸이 사라졌다
    {"inputTokens": 100, "cachedInputTokens": 400, "outputTokens": 5},                # 입력에 캐시가 안 들어 있다
    {"inputTokens": 100, "cachedInputTokens": 0, "outputTokens": 5, "reasoningOutputTokens": 9},
    {"inputTokens": 100, "cachedInputTokens": 0, "outputTokens": 5, "totalTokens": 400},
    {"inputTokens": 1 << 63, "cachedInputTokens": 0, "outputTokens": 0},              # DB 에 넣을 수 없는 수
    {"input_tokens": 100}, [], "x"])
def test_changed_token_fields_are_unread_not_zero(w, usage):
    w.write(w.line(usage=usage))
    w.read()
    s = w.view(ca.UNKNOWN)["summary"]
    assert (s["requests"], s["unread"], s["silent"], s["cost"]) == (1, 1, 0, 0)


def test_line_without_usage_is_silent(w):
    w.write(w.line(usage=None, usageStatus="unreported", status=429, provider="openai-pa1b2c3"))
    w.read()
    s = w.view(ca.UNKNOWN)["summary"]
    assert (s["requests"], s["silent"], s["unread"]) == (1, 1, 0)


@pytest.mark.parametrize("over", [{"cacheProvenance": "synthesized"}, {"usageStatus": "estimated"}])
def test_guessed_tokens_are_marked(w, over):
    w.write(w.line(**over), w.line())
    w.read()
    assert w.view(ca.UNKNOWN)["summary"]["rough"] == 1


def test_broken_lines_are_counted_without_keeping_them(w, caplog):
    w.write(w.line(), '{"requestId": "x", "secret words\n', "[1]\n", '{"provider": "openai"}\n', w.line())
    with caplog.at_level(logging.WARNING):
        w.read()
    v = w.view(ca.UNKNOWN)
    assert v["source"]["bad_lines"] == 3 and v["summary"]["requests"] == 2
    assert "secret" not in caplog.text and "secret" not in "\n".join(w.db.conn.iterdump())


def test_request_ids_are_kept_as_hashes(w):
    """앞부분이 같은 긴 번호는 다른 요청이고, 저장할 수 없는 글자가 있는 줄은 그 줄만 못 읽는다."""
    w.write(w.line(requestId="x" * 130 + "a"), w.line(requestId="x" * 130 + "b"), w.line(requestId="who@example.com"),
            w.line(requestId="\ud800"), w.line())
    w.session("s1", "/work/\ud800")
    w.read()
    v = w.view(ca.UNKNOWN)
    assert v["summary"]["requests"] == 4 and v["source"]["bad_lines"] == 1 and w.calls.sessions_ok
    assert not any("@" in u for u, in w.db.read("SELECT uniq FROM call_log"))


def test_missing_file_is_not_zero(w):
    w.calls.tick()
    assert w.view()["source"]["state"] == "missing"
    w.write(w.line())
    w.read()
    assert w.view()["source"]["state"] == "ok"
    os.unlink(w.log)
    w.calls.tick()
    v = w.view(ca.UNKNOWN)
    assert v["source"]["state"] == "missing" and v["summary"]["requests"] == 1        # 읽어 둔 값은 남는다


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="권한으로 막을 수 없는 환경")
def test_unreadable_file_is_told(w):
    w.write(w.line())
    w.log.chmod(0)
    w.calls.tick()
    assert w.view()["source"]["state"] == "unreadable"


# ---------------------------------------------------------------- 이어 읽기

def test_reads_only_the_new_tail(w, monkeypatch):
    w.write(*(w.line() for _ in range(50)))
    assert w.calls.ingest() == 50
    assert w.calls.ingest() == 0
    w.write(w.line())
    seen = []
    real = ca.parse_line
    monkeypatch.setattr(ca, "parse_line", lambda raw: seen.append(raw) or real(raw))
    assert w.calls.ingest() == 1 and len(seen) == 1


def test_half_written_last_line_waits(w):
    whole = json.dumps(w.line()) + "\n"
    w.write(w.line(), whole[:40])
    assert w.calls.ingest() == 1
    w.write(whole[40:])
    assert w.calls.ingest() == 1
    v = w.view(ca.UNKNOWN)
    assert v["summary"]["requests"] == 2 and v["source"]["bad_lines"] == 0


def test_replaced_file_is_read_again_without_double_counting(w):
    old = [w.line() for _ in range(5)]
    w.write(*old)
    w.calls.ingest()
    part = w.tmp / "new"
    part.write_text("".join(json.dumps(x) + "\n" for x in [*old[3:], w.line()]), encoding="utf-8")
    os.replace(part, w.log)                 # 앞부분을 덜어 내고 새 파일로 바꾼다
    w.calls.ingest()
    assert w.view(ca.UNKNOWN)["summary"]["requests"] == 6


def test_file_rewritten_in_place_is_read_from_the_start(w):
    w.write(*(w.line() for _ in range(3)))
    w.calls.ingest()
    w.write(*(w.line() for _ in range(9)), mode="w")       # 같은 파일 번호, 더 긴 다른 내용
    w.calls.ingest()
    w.write(w.line(), mode="w")                            # 더 짧은 내용
    w.calls.ingest()
    assert w.view(ca.UNKNOWN)["summary"]["requests"] == 13


def test_rotated_file_keeps_its_unread_tail(w):
    w.write(w.line())
    w.calls.ingest()
    w.write(w.line(), w.line())
    (w.tmp / "usage-segments").mkdir()
    os.replace(w.log, w.tmp / "usage-segments" / "1.pending.jsonl")
    w.calls.ingest()                                       # 새 파일이 아직 없다
    w.write(w.line())
    w.calls.ingest()
    assert w.view(ca.UNKNOWN)["summary"]["requests"] == 4


def test_two_rotations_while_closed(w):
    seg = w.tmp / "usage-segments"
    seg.mkdir()
    w.write(w.line())
    w.calls.ingest()
    for n in range(2):
        w.write(w.line(), w.line())
        os.replace(w.log, seg / ("%d.pending.jsonl" % n))
        os.utime(seg / ("%d.pending.jsonl" % n), (NOW - n, NOW - n))       # 고친 시각의 차례는 믿지 않는다
    w.write(w.line())
    again = w.open()
    if os.name == "posix" and os.geteuid():
        (seg / "1.pending.jsonl").chmod(0)
        again.ingest()
        assert again.state == "unreadable"                 # 못 연 조각을 건너뛰고 정상이라 하지 않는다
        (seg / "1.pending.jsonl").chmod(0o600)
    again.ingest()
    assert w.view(ca.UNKNOWN, calls=again)["summary"]["requests"] == 6


def test_same_size_replacement_is_noticed(w):
    a, b = w.line(), w.line()
    w.write(a)
    w.calls.ingest()
    w.write(b, mode="w")
    os.utime(w.log, (NOW + 5, NOW + 5))
    w.calls.ingest()
    assert w.view(ca.UNKNOWN)["summary"]["requests"] == 2


def test_corrected_request_moves_and_loses_its_old_link(w):
    linked(w, ("a", "openai", W1, None))
    fixed = w.line(at=NOW - 3 * DAY, sid="b", i=777)
    fixed["requestId"] = "req-1"
    w.view()
    w.write(fixed)
    w.calls.ingest()
    assert requests(w) == {"openai": 0, "openai-2": 0, ca.UNKNOWN: 1}


def test_moved_request_leaves_its_old_answer(w):
    linked(w, ("a", "openai", W1, None))
    w.write(dict(w.line(sid="a", at=NOW - 60), requestId="req-1"))
    w.calls.ingest()
    w.calls.read_sessions()
    assert requests(w)[ca.UNKNOWN] == 1


def test_corrected_model_keeps_its_link(w):
    linked(w, ("a", "openai", W1, None))
    w.write(dict(w.line(sid="a"), requestId="req-1", servedModel="gpt-6.1-terra"))
    w.calls.ingest()
    assert requests(w)["openai"] == 1 and w.view()["models"][0]["model"] == "gpt-6.1-terra"


def test_corrected_tokens_look_for_their_answer_again(w):
    w.write(w.line(sid="a", i=900))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.read()
    assert requests(w)["openai"] == 0
    w.write(dict(w.line(sid="a"), requestId="req-1"))
    w.calls.ingest()
    w.calls.read_sessions()
    assert requests(w)["openai"] == 1


def test_reread_touches_only_what_changed(w):
    old = [w.line(at=NOW - n * HOUR) for n in range(1, 30)]
    w.write(*old)
    w.calls.ingest()
    w.view(ca.UNKNOWN)
    before = w.calls.cells.loads
    (w.tmp / "new").write_text("".join(json.dumps(x) + "\n" for x in [*old, w.line()]), encoding="utf-8")
    os.replace(w.tmp / "new", w.log)
    w.calls.ingest()
    assert w.view(ca.UNKNOWN)["summary"]["requests"] == 30 and w.calls.cells.loads == before + 1


def test_restart_continues_from_the_saved_place(w):
    w.write(w.line(), w.line())
    w.calls.ingest()
    again = w.open()
    assert again.ingest() == 0
    w.write(w.line())
    assert again.ingest() == 1


def test_big_file_is_read_in_pieces(w, monkeypatch):
    monkeypatch.setattr(ca, "CHUNK", 2000)
    w.write(*(w.line() for _ in range(40)))
    w.calls.ingest()
    assert w.calls.state == "reading"
    for _ in range(40):
        w.calls.ingest()
    w.calls._sessions_quietly()
    v = w.view(ca.UNKNOWN)
    assert v["source"]["state"] == "ok" and v["summary"]["requests"] == 40


def test_changed_cells_equal_a_full_rebuild(w):
    """조금씩 늘려 가며 고친 합계가 처음부터 다시 만든 합계와 같다."""
    r = random.Random(3)
    for step in range(12):
        w.write(*(w.line(at=NOW - r.randrange(6 * DAY), sid="s%d" % r.randrange(5), c=r.randrange(900), o=r.randrange(1, 99), r=0,
                         provider=r.choice(("openai", "openai-pa1b2c3")), model=r.choice(("gpt-6.3-astra", "gpt-x")))
                  for _ in range(20)))
        w.calls.ingest()
        kept, fresh = w.view(ca.UNKNOWN), w.view(ca.UNKNOWN, calls=w.open())
        for part in ("summary", "projects", "models"):
            a, b = ([dict(x, cost=round(x["cost"], 9)) for x in ([v[part]] if part == "summary" else v[part])] for v in (kept, fresh))
            key = lambda x: json.dumps(x, sort_keys=True)
            assert sorted(a, key=key) == sorted(b, key=key), (step, part)
    assert w.calls.cells.loads < 12 * 7 * 96               # 바뀐 칸만 다시 읽었다


# ---------------------------------------------------------------- 계정 잇기

def linked(w, *rows) -> None:
    """rows: (세션, 프로바이더, 창, 세션을 만든 계정). 요청 하나와 그 응답 한 줄씩."""
    for n, (sid, provider, win, creator) in enumerate(rows):
        i = 1000 + n
        w.write(w.line(sid=sid, provider=provider, i=i))
        w.session(sid, "/work/a", [(NOW - HOUR + 30, i, 400, 50, win)], creator)
    w.read()


def requests(w) -> dict[str, int]:
    return {k: v["requests"] for k, v in w.view(None)["totals"].items()}


def test_week_reset_ties_a_request_to_the_card(w):
    linked(w, ("a", "openai", W1, None), ("b", "openai-pa1b2c3", W2, None), ("c", "openai", W3, None))
    assert requests(w) == {"openai": 1, "openai-2": 1, ca.UNKNOWN: 1}


def test_label_carries_to_requests_without_a_session(w):
    linked(w, ("b", "openai-pa1b2c3", W2, None))
    w.write(w.line(sid=None, provider="openai-pa1b2c3"), w.line(sid=None, provider="openai"),
            w.line(sid=None, provider="openai", accountLogLabel="pa1b2c3"))
    w.calls.ingest()
    assert requests(w) == {"openai": 0, "openai-2": 3, ca.UNKNOWN: 1}


def test_session_maker_alone_does_not_link(w):
    """세션을 만든 계정이 카드의 계정이어도, 카드가 그 창을 본 적이 없으면 잇지 않는다. 만든 뒤에 계정을 바꿨을 수 있다."""
    linked(w, ("a", "openai", W3, "acct-one"), ("b", "openai", W3, "acct-one"))
    assert requests(w) == {"openai": 0, "openai-2": 0, ca.UNKNOWN: 2}


def test_card_remembers_windows_it_saw(w):
    linked(w, ("a", "openai", W1, None))
    w.cards[0] = ("openai", digest("acct-one"), W1 + 7 * DAY)       # 다음 주
    w.calls.tick()
    assert requests(w)["openai"] == 1


def test_conflicting_evidence_is_unknown(w):
    """같은 표시가 두 카드의 창에 나오면 어느 쪽도 믿지 않는다."""
    linked(w, ("a", "openai-pa1b2c3", W1, None), ("b", "openai-pa1b2c3", W2, None))
    assert requests(w) == {"openai": 0, "openai-2": 0, ca.UNKNOWN: 2}


def test_window_with_two_makers_is_not_used(w):
    linked(w, ("a", "openai", W1, "acct-one"), ("b", "openai", W1, "acct-other"))       # 카드가 본 창이어도
    assert requests(w)[ca.UNKNOWN] == 2


def test_session_made_by_another_account_is_a_conflict(w):
    """카드가 본 창이어도, 그 창에서 세션을 만든 계정이 카드의 계정이 아니면 믿지 않는다."""
    linked(w, ("a", "openai", W1, "acct-other"), ("b", "openai", W2, "acct-two"))
    assert requests(w) == {"openai": 0, "openai-2": 1, ca.UNKNOWN: 1}


def test_conflicting_window_does_not_take_the_others_down(w):
    linked(w, ("a", "openai-pa1b2c3", W1, None), ("b", "openai-pa1b2c3", W3, None), ("c", "openai", W3, "acct-other"))
    assert requests(w) == {"openai": 2, "openai-2": 0, ca.UNKNOWN: 1}


def test_untouched_window_is_not_evidence(w):
    """0% 인 창의 초기화 시각은 부를 때마다 밀린다."""
    w.write(w.line(sid="a"))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)], used=0.0)
    w.read()
    assert requests(w)[ca.UNKNOWN] == 1


def test_limit_only_answer_does_not_link_a_rejected_request(w):
    w.write(w.line(sid="a", usage=None, status=429))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 0, 0, 0, W1)])
    w.read()
    assert requests(w)[ca.UNKNOWN] == 1


def test_disconnected_card_goes_back_to_unknown(w):
    linked(w, ("a", "openai", W1, None))
    w.cards = w.cards[1:]
    w.calls.tick()
    assert requests(w) == {"openai-2": 0, ca.UNKNOWN: 1}


def test_provider_gives_hashed_accounts(tmp_path):
    store = srv.pv.ProviderStore(tmp_path / "p.json")
    week = lambda pct: {"windows": {"7d": {"used_pct": pct, "reset_at": W1}}}
    store.update("openai", access="t", account_id="acct-one", usage=week(5))
    store.update("openai-2", access="t", account_id="acct-two", usage=week(0))
    store.update("xai", access="t", account_id="acct-x")
    assert srv.pv.ProviderManager(store).gpt_accounts() == [("openai", digest("acct-one"), W1), ("openai-2", digest("acct-two"), None)]


# ---------------------------------------------------------------- 부른 곳

def test_projects_use_the_same_names_as_claude(w):
    folders = {"bot": "/work/.orca/bots/helper/sub", "ws": "/work/orca/workspaces/shop/otter/src", "tmp": "/tmp/x"}
    for sid, cwd in folders.items():
        w.write(w.line(sid=sid))
        w.session(sid, cwd)
    w.write(w.line(sid="nobody"))
    w.read()
    v = w.view(ca.UNKNOWN)
    assert {p["project"]: (p["kind"], p["task"]) for p in v["projects"]} == {
        "helper bot": ("bot", None), "shop / otter": ("workspace", "Fix login"), "임시 폴더": ("temp", None),
        "대화 기록 없음 · codex exec": ("nolog", None)}
    assert v["reach"] == {"bot": 1050, "workspace": 1050, "temp": 1050, "nolog": 1050}


def test_child_session_counts_for_its_root(w):
    """검토 같은 하위 세션의 요청은 본 세션의 대화 번호로 적힌다. 본 세션 기록이 나중에 보여도 그 폴더를 따른다."""
    w.write(w.line(sid="root"))
    w.session("a-child", "/tmp/x", root="root")
    w.read()
    assert w.view(ca.UNKNOWN)["projects"][0]["kind"] == "temp"
    w.session("root", "/work/.orca/bots/helper")
    w.calls.read_sessions()
    assert w.view(ca.UNKNOWN)["projects"][0]["project"] == "helper bot"


@pytest.mark.parametrize("late", [5, 300])
def test_answer_waits_for_its_request(w, late):
    """응답이 세션 기록에 먼저 적히고 요청 기록이 뒤따라와도 잇는다."""
    w.write(w.line(at=NOW - HOUR, sid="other"))
    w.session("a", "/work/a", [(time.time() - late, 1000, 400, 50, W1)])
    w.read()
    assert w.calls._behind                                 # 다음 번에 다시 본다
    w.write(w.line(at=NOW - late - 20, sid="a"))
    w.calls.ingest()
    w.calls.read_sessions()
    assert requests(w)["openai"] == 1


def test_answer_written_after_the_scan_is_found(w, monkeypatch):
    """요청을 읽고 세션을 훑은 뒤에 응답이나 세션 파일이 생겨도, 새 요청 없이 다음 번에 잇는다."""
    monkeypatch.setattr(ca, "SESSIONS_GAP", 0)
    w.write(w.line(sid="a"))
    w.read()
    assert requests(w)["openai"] == 0
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.calls.tick()
    w.calls._thread.join()
    assert requests(w)["openai"] == 1


def test_first_seconds_are_reading_not_zero(w):
    """뜬 직후 세션 기록을 훑기 전에는 "이어진 요청 0건"이 아니라 읽는 중이다."""
    w.write(w.line(sid="a"))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.calls.ingest()
    before = w.calls.version()
    assert w.view(None)["source"]["state"] == "reading"
    w.read()
    assert w.view(None)["source"]["state"] == "ok" and w.calls.version() != before


def test_missing_session_folder_is_looked_for_again(w):
    w.write(w.line(sid="a"))
    shutil.rmtree(w.sessions)
    w.calls.ingest()
    w.calls._behind = False
    w.calls._sessions_quietly()
    assert w.calls._behind and not w.calls.sessions_ok


def test_replaced_session_file_drops_what_it_said(w):
    """세션 파일이 다른 파일로 바뀌면 전에 이은 계정과 폴더를 버리고 다시 읽는다. 같은 대화의 하위 세션 것도."""
    w.write(w.line(sid="a"), w.line(sid="a", at=NOW - HOUR + 100, i=2000))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.session("kid", "/work/a", [(NOW - HOUR + 130, 2000, 400, 50, W1)], root="a")
    w.read()
    assert requests(w)["openai"] == 2
    new = w.session("a.new", "/work/.orca/bots/helper", [(NOW - HOUR + 30, 1000, 400, 50, W2)], root="a")
    new.write_text(new.read_text().replace('"id": "a.new"', '"id": "a"'))
    new.replace(w.sessions / "a.jsonl")
    w.calls.read_sessions()
    assert w.calls._behind                                 # 하위 세션은 다음 번에
    w.calls.read_sessions()
    assert requests(w) == {"openai": 1, "openai-2": 1, ca.UNKNOWN: 0}
    assert w.view("openai-2")["projects"][0]["project"] == "helper bot"


def test_session_file_rewritten_in_place(w):
    """번호와 크기가 그대로여도 내용이 바뀌면 다시 읽는다."""
    w.write(w.line(sid="a"))
    f = w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    with open(f, "a", encoding="utf-8") as fh:             # 끝의 지문만으로는 앞이 바뀐 것을 모른다
        fh.write("{}\n" * 9000)
    w.read()
    old, ino = f.read_text(), f.stat().st_ino
    f.write_text(old.replace(str(W1), str(W2)))
    os.utime(f, (NOW + 9, NOW + 9))
    assert (f.stat().st_ino, f.stat().st_size) == (ino, len(old))
    w.calls.read_sessions()
    w.calls.read_sessions()
    assert requests(w) == {"openai": 0, "openai-2": 1, ca.UNKNOWN: 0}


def test_session_file_rewritten_and_longer(w):
    linked(w, ("a", "openai", W1, None))
    f = w.sessions / "a.jsonl"
    new = f.read_text().replace(str(W1), str(W2)) + "{}\n" * 10
    f.write_text(new)
    w.calls.read_sessions()
    assert requests(w) == {"openai": 0, "openai-2": 1, ca.UNKNOWN: 0}
    assert w.view("openai-2")["projects"][0]["kind"] != "nolog"


def test_sessions_wait_while_the_log_is_unreadable(w, monkeypatch):
    """요청 기록을 못 여는 동안 응답을 지나치면 나중에 읽힌 요청이 짝을 잃는다."""
    monkeypatch.setattr(ca, "SESSIONS_GAP", 0)
    w.write(w.line(sid="old"))
    w.read()
    w.write(w.line(sid="a"))
    kept = w.log.rename(w.tmp / "away")
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.calls._thread = None
    w.calls.tick()
    assert w.calls.state == "missing" and w.calls._thread is None
    kept.rename(w.log)
    w.calls.tick()
    w.calls._thread.join()
    assert requests(w)["openai"] == 1


def test_two_cards_with_one_account_id_are_not_guessed(w):
    w.cards[1] = ("openai-2", digest("acct-one"), W2)
    linked(w, ("a", "openai", W1, None), ("b", "openai", W2, None))
    assert requests(w) == {"openai": 0, "openai-2": 0, ca.UNKNOWN: 2}


def test_half_written_answer_waits(w):
    w.write(w.line(sid="a"))
    f = w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    whole = f.read_bytes()
    f.write_bytes(whole[:-30])
    w.read()
    assert w.calls._behind and requests(w)["openai"] == 0
    f.write_bytes(whole)
    w.calls.read_sessions()
    assert requests(w)["openai"] == 1


def test_answers_that_disagree_are_not_evidence(w):
    """토큰이 같은 응답이 서로 다른 창을 말하면, 먼저 적힌 쪽을 고르지 않는다."""
    w.write(w.line(sid="a"), w.line(sid="b", i=3000))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1), (NOW - HOUR + 40, 1000, 400, 50, W2), (NOW - HOUR + 50, 1000, 400, 50, W1)])
    w.session("b", "/work/a", [(NOW - HOUR + 30, 3000, 400, 50, W1), (NOW - HOUR + 40, 3000, 400, 50, W1 + 1)])
    w.read()
    assert requests(w) == {"openai": 1, "openai-2": 0, ca.UNKNOWN: 1}


def test_disagreeing_answers_beat_the_label(w):
    linked(w, ("a", "openai-pa1b2c3", W1, None))
    w.write(w.line(sid="b", provider="openai-pa1b2c3", i=3000))
    w.session("b", "/work/a", [(NOW - HOUR + 30, 3000, 400, 50, W1), (NOW - HOUR + 40, 3000, 400, 50, W3)])
    w.calls.ingest()
    w.calls.read_sessions()
    assert requests(w) == {"openai": 1, "openai-2": 0, ca.UNKNOWN: 1}


def test_fake_mode_leaves_real_records_alone(w, tmp_path):
    linked(w, ("a", "openai", W1, None))
    log, sessions = srv.seed_fake_calls(w.db, tmp_path / "codex")
    assert not log.exists() and not sessions.exists() and requests(w)["openai"] == 1


def test_idle_scan_notices_a_replaced_session(w, monkeypatch):
    linked(w, ("a", "openai", W1, None))
    w.calls._behind, w.calls._late_until, w.calls._thread = False, 0.0, None
    w.calls.tick()
    assert w.calls._thread is None                         # 볼 까닭이 없으면 자주 훑지 않는다
    monkeypatch.setattr(ca, "SESSIONS_IDLE", 0)
    w.calls.tick()
    assert w.calls._thread is not None


def test_twin_requests_are_not_guessed(w):
    """토큰 수까지 같은 두 요청이면 어느 쪽의 응답인지 모른다."""
    w.write(w.line(sid="a"), w.line(sid="a", at=NOW - HOUR + 10))
    w.session("a", "/work/a", [(NOW - HOUR + 30, 1000, 400, 50, W1), (NOW - HOUR + 40, 1000, 400, 50, W2)])
    w.read()
    assert requests(w)[ca.UNKNOWN] == 2


def test_links_and_locked_session_files(w):
    w.write(w.line(sid="a"))
    secret = w.tmp / "auth.json"
    secret.write_text(json.dumps({"payload": {"id": "a", "session_id": "a", "cwd": "/work/.orca/bots/helper"}}) + "\n")
    (w.sessions / "link.jsonl").symlink_to(secret)
    w.read()
    assert w.view(ca.UNKNOWN)["projects"][0]["kind"] == "nolog"       # 링크는 열지 않았다
    if os.name == "posix" and os.geteuid():
        for blocked in (w.session("b", "/work/a"), w.sessions):
            blocked.chmod(0)
            w.calls._sessions_quietly()
            assert w.view()["source"]["sessions_ok"] is False
            blocked.chmod(0o700)
            w.calls._sessions_quietly()
            assert w.view()["source"]["sessions_ok"] is True


def test_odd_session_files_are_skipped(w):
    w.write(w.line(sid="a"))
    w.session("a", "/work/.orca/bots/helper", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    (w.sessions / "0.jsonl").write_text("{broken\n" + '{"payload": {"type": "token_count"}}\n')
    (w.sessions / "1.jsonl").write_text('{"payload": 3}\n"token_count"\n')
    (w.sessions / "2.jsonl").write_text('{"half')
    deep = '{"token_count":' + "[" * 200_000 + "\n"
    (w.sessions / "3.jsonl").write_text(deep)
    f = w.sessions / "a.jsonl"
    f.write_text(deep.join(f.read_text().splitlines(keepends=True)))
    w.read()
    assert w.calls.sessions_ok and w.view()["projects"][0]["project"] == "helper bot"


# ---------------------------------------------------------------- 응답과 새는 것

def test_nothing_private_is_stored_or_sent(w):
    w.write(w.line(sid="x", clientName="someone@example.com", model="someone@example.com"))
    w.write(w.line(sid="sess-private", prompt="PRIVATE words", email="someone@example.com", accountEmail="someone@example.com"))
    f = w.session("sess-private", "/work/orca/workspaces/shop/otter", [(NOW - HOUR + 30, 1000, 400, 50, W1)], "acct-one")
    w.session("someone@example.com", "/work/a")
    w.session("other", "/work/Drive-someone@example.com/docs")
    w.session("other2", "/work/someone@example.한국/docs")
    w.session("other3", "/work/someone@[127.0.0.1]/docs")
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "message", "payload": {"text": 'PRIVATE "token_count" words'}}) + "\n")
    w.read()
    dump = "\n".join(w.db.conn.iterdump())
    assert "PRIVATE" not in dump and "someone@" not in dump and "acct-one" not in dump
    sent = json.dumps([w.view(), w.view(None)], ensure_ascii=False)
    assert w.view()["summary"]["requests"] == 1
    for secret in ("/work", "sess-private", digest("sess-private")[:32], digest("acct-one"), str(W1)):
        assert secret not in sent


def make_app(w) -> "srv.App":
    prov = srv.pv.FakeProviderManager(FIXTURES)
    prov.gpt_accounts = lambda: w.cards
    return srv.App(cct=srv.FakeCct(FIXTURES, delay=0.0), state=srv.State(w.tmp / "st.json"), web_dir=ts.HERE.parent / "web",
                   live_file=w.tmp / "none", db=w.db, projects=w.projects, providers=prov, codex_log=w.log, codex_dir=w.sessions)


def test_request_never_reads_the_files(w, monkeypatch):
    """화면의 읽기는 표만 본다. 자료가 그대로면 표도 읽지 않는다."""
    w.write(w.line())
    a = make_app(w)
    a.calls.tick()
    a.calls._thread.join()
    a.api_calls({"provider": [ca.UNKNOWN]})
    monkeypatch.setattr("builtins.open", lambda *x, **k: pytest.fail("요청이 파일을 열었다"))
    monkeypatch.setattr(a.db, "read", lambda *x, **k: pytest.fail("바뀐 것이 없는데 DB 를 읽었다"))
    assert json.loads(a.api_calls({"provider": [ca.UNKNOWN]}).raw)["summary"]["requests"] == 1


def test_one_new_request_reloads_one_cell(w):
    w.write(*(w.line(at=NOW - n * HOUR) for n in range(1, 60)))
    a = make_app(w)
    a.calls.tick()
    a.api_calls({"provider": [ca.UNKNOWN]})
    before = a.calls.cells.loads
    w.write(w.line(at=NOW - 5 * HOUR))
    a.calls.tick()
    got = json.loads(a.api_calls({"provider": [ca.UNKNOWN]}).raw)
    assert got["summary"]["requests"] == 60 and a.calls.cells.loads == before + 1


def test_claude_totals_do_not_move(w):
    a = make_app(w)
    before = a.cells.sync(), a.api_tokens({}).raw
    w.write(w.line())
    a.calls.tick()
    assert (a.cells.sync(), a.api_tokens({}).raw) == before


@pytest.mark.parametrize("query,code", [("?provider=xai", 400), ("?provider=nope", 400), ("?days=x", 400),
                                        ("?provider=openai&days=999", 200), ("", 200)])
def test_api_checks_its_input(client, query, code):
    assert client.get("/api/calls" + query)[0] == code


def test_fake_mode_fills_both_cards(tmp_path):
    db = srv.DashDB(tmp_path / "f.sqlite3")
    for _ in range(2):                                      # 다시 켜도 같은 양이다
        log, sessions = srv.seed_fake_calls(db, tmp_path / "codex")
        calls = ca.CallLog(db, srv.cl, srv.pj, log, sessions, cards=srv.pv.FakeProviderManager(FIXTURES).gpt_accounts)
        calls.tick()
        calls._thread.join()
        calls.read_sessions()
        got = calls.view(srv.pj.Projects(db, home="/work"), None, 30, str, NOW)["totals"]
        assert all(got[p]["requests"] for p in ("openai", "openai-2", ca.UNKNOWN))
        assert got["openai-2"]["unpriced"] and got["openai"]["silent"] + got[ca.UNKNOWN]["silent"]
        assert sum(x["requests"] for x in got.values()) == sum(1 for _ in open(log, encoding="utf-8"))


# ---------------------------------------------------------------- 화면

def html(tmp_path: Path, **state) -> dict:
    p = tmp_path / "calls.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    r = subprocess.run(["node", str(ts.HERE / "web_harness.js"), str(ts.HERE.parent / "web" / "app.js"), str(p), "calls"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")


def text(raw: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))


@needs_node
def test_page_tells_unknown_from_zero(w, tmp_path):
    w.write(w.line(sid="a"), w.line(sid="a", i=2000, model="gpt-new"), w.line(sid="a", usage={"in": 1}, model="gpt-odd"), "broken\n")
    w.session("a", "/work/orca/workspaces/shop/otter", [(NOW - HOUR + 30, 1000, 400, 50, W1)])
    w.read()
    other = w.view(ca.UNKNOWN)
    mine = w.view()
    page, own, none = html(tmp_path, pages=[{"id": ca.UNKNOWN, "data": other}, {"id": "openai", "data": mine}, {"id": "openai-2", "data": w.view("openai-2")}])["pages"]
    assert "단가 없음" in text(page) and "토큰 못 읽음 1건" in text(page) and "$0.00" not in text(page)
    assert "못 읽은 줄이 1개" in text(page) and "다른 기기, 웹, 앱" in text(page) and "2026-12-29 확인" in text(page)
    assert "shop / otter" in own and "Fix login" in own and 'aria-pressed="true">7일' in own
    assert "0 이 아니라 모르는 것" in text(none)


@needs_node
@pytest.mark.parametrize("state,words", [("missing", "파일을 찾지 못했습니다"), ("unreadable", "읽지 못했습니다"),
                                         ("reading", "아직 다 차지 않았습니다"), ("off", "꺼져 있습니다")])
def test_page_says_why_it_has_no_numbers(w, tmp_path, state, words):
    w.calls.tick()
    data = w.view()
    data["source"]["state"] = state
    page = text(html(tmp_path, pages=[{"id": "openai", "data": data}])["pages"][0])
    assert words in page and "$0.00" not in page and "입력 0" not in page


@needs_node
def test_card_line(w, tmp_path):
    card = {"id": "openai", "kind": "openai", "name": "GPT", "connected": True, "usage": None}
    w.calls.tick()
    empty = w.view(None)
    linked(w, ("a", "openai", W1, None))
    full = w.view(None)
    part, none, odd, early = (json.loads(json.dumps(x)) for x in (full, full, empty, empty))
    early["source"].update(state="reading")
    part["totals"]["openai"]["unread"] = 1
    none["totals"]["openai"].update(unread=1, input=0, cache_read=0, output=0, cost=0)
    odd["source"].update(state="ok", bad_lines=3)
    cards = html(tmp_path, cards=[[empty, card], [full, card], [full, dict(card, id="openai-2")], [None, card],
                                  [part, card], [none, card], [odd, card], [early, card]])["cards"]
    assert "7일 API 환산 읽는 중" in text(cards.pop())
    lost = json.loads(json.dumps(full))
    lost["source"]["state"] = "unreadable"
    empty["source"].update(state="ok", sessions_ok=True)
    two = dict(card, id="openai-2")
    odd = text(" / ".join(html(tmp_path, cards=[[lost, two], [full, card, True], [full, two, True], [None, card, True], [empty, card, True]])["cards"]))
    assert re.findall(r"7일 API 환산 (.+?) (?:갱신|/)", odd.replace("(갱신 실패)", "(실패)")) == [
        "못 읽음", "$0.01 (실패)", "이어진 기록 없음 (실패)", "못 읽음", "기록 없음 (실패)"]
    assert "$0.01 (못 읽은 것 있음)" in text(cards[4])
    assert all("7일 API 환산 못 읽음" in text(c) for c in cards[5:])
    assert "7일 API 환산 못 읽음" in text(cards[0])
    assert "7일 API 환산 $0.01" in text(cards[1]) and 'href="#/provider/openai"' in cards[1]
    assert "이어진 기록 없음" in text(cards[2])
    assert "API 환산" not in cards[3]


@needs_node
def test_names_are_escaped(w, tmp_path):
    w.write(w.line(model="<img src=x>", clientName="<b>x</b>"))
    w.read()
    page = html(tmp_path, pages=[{"id": ca.UNKNOWN, "data": w.view(ca.UNKNOWN)}])["pages"][0]
    assert "<img" not in page and "<b>x</b>" not in page
