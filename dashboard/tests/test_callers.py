"""agy 대화 기록(calls.py 의 AgyLog)과 부른 세션 찾기(callers.py) 시험.

기록은 전부 여기서 지어낸다. 실제 기록 파일은 열지 않는다.
실행: uv run --with pytest pytest dashboard/tests/test_callers.py -q
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import time
from pathlib import Path

import pytest

from test_calls import DAY, HOUR, NOW, World, digest, html, iso, make_app, needs_node, nums, text  # noqa: F401
from test_calls import ca, srv

WORDS = {"codex": ["my-review"]}
BOT_SID, WORK_SID, HOME_SID = "bot-session-1", "work-session-1", "home-session-1"
CID = "00000000-0000-4000-a000-%012d"


class Agy(World):
    """agy 폴더, 껍데기 기록, Claude 대화 기록까지."""

    def __init__(self, tmp: Path):
        self.root, self.runs, self.claude = tmp / "agy", tmp / "state" / "calls.jsonl", tmp / "claude"
        for d in (self.root / "brain", self.root / "log", self.claude, self.runs.parent):
            d.mkdir(parents=True)
        self.words = tmp / "words.json"
        self.words.write_text(json.dumps(WORDS))
        self.hooks = tmp / "hooks.jsonl"
        self.hooks.write_text("".join(json.dumps({"session_id": s, "cwd": c}) + "\n" for s, c in (
            (BOT_SID, "/work/.orca/bots/helper"), (WORK_SID, "/work/orca/workspaces/shop/otter"), (HOME_SID, "/work"))))
        self.folders: dict[str, str | None] = {}
        self.uses = 0
        super().__init__(tmp)
        self.db.session_links_put([(WORK_SID, BOT_SID, "orca")])
        self.projects = srv.pj.Projects(self.db, home="/work", sessions_file=self.hooks)

    def open(self):
        self.who = srv.wh.Callers(self.db, self.runs, self.root / "log", self.claude, self.words)
        return ca.CallLog(self.db, srv.cl, srv.pj, self.log, self.sessions, cards=lambda: self.cards,
                          agy_dir=self.root, callers=self.who)

    def talk(self, n: int, *answers: dict, cwd: str | None = "/tmp/x", at: int = NOW - HOUR,
             files: tuple = ("transcript.jsonl", "transcript_full.jsonl"), mode: str = "w") -> Path:
        """대화 하나. answers: 응답마다 바꿀 칸."""
        cid = CID % n
        lines = [] if mode == "a" else [{"step_index": 0, "type": "USER_INPUT", "created_at": iso(at), "content": "PRIVATE words"}]
        for q, over in enumerate(answers):
            lines.append({**{"step_index": q + 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                             "created_at": iso(at + 10 * (q + 1)), "content": "PRIVATE words", "model": "gemini-4-neon-high",
                             "input_tokens": 1000, "cache_read_tokens": 4000, "output_tokens": 50}, **over})
        folder = self.root / "brain" / cid / ".system_generated" / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        raw = "".join(json.dumps({k: v for k, v in x.items() if v is not None}) + "\n" for x in lines)
        for name in files:
            with open(folder / name, mode, encoding="utf-8") as fh:
                fh.write(raw)
        self.folders[cid] = cwd
        self.summaries()
        return folder

    def summaries(self) -> None:
        f = self.root / "conversation_summaries.db"
        f.unlink(missing_ok=True)
        conn = sqlite3.connect(f)
        with conn:
            conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, preview TEXT, workspace_uris TEXT)")
            conn.executemany("INSERT INTO conversation_summaries VALUES (?, 'PRIVATE title', 'PRIVATE words', ?)",
                             [(c, json.dumps(["file://" + d] if d else [])) for c, d in self.folders.items()])
        conn.close()

    def shim(self, at: int, sid: str, pid: int, tool: str = "codex", conv: int | None = None) -> None:
        with open(self.runs, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": at, "session": sid, "pid": pid, "tool": tool}) + "\n")
        if conv is not None:
            (self.root / "log" / time.strftime("cli-%Y%m%d_%H%M%S.log", time.localtime(at + 1))).write_text(
                "I1229 Starting language server process with pid %d\nCreated conversation %s\n" % (pid, CID % conv))

    def bash(self, at: int, sid: str, command: str, name: str = "Bash") -> None:
        self.uses += 1
        with open(self.claude / (sid + ".jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"timestamp": iso(at), "sessionId": sid, "message": {"content": [
                {"type": "text", "text": "PRIVATE words"},
                {"type": "tool_use", "name": name, "id": "use-%d" % self.uses, "input": {"command": command}}]}}) + "\n")

    def read(self) -> None:
        super().read()
        if self.who._thread:
            self.who._thread.join()
        self.who.scan()

    def agy(self, days: int = 7) -> dict:
        return self.view("agy", days)


@pytest.fixture()
def w(tmp_path):
    world = Agy(tmp_path)
    yield world
    world.calls.close()
    for t in (world.calls._thread, world.who._thread):
        if t:
            t.join()
    world.db.close()


# ---------------------------------------------------------------- agy: 토큰과 금액

def test_cache_is_beside_the_input(w):
    """GPT 와 달리 입력에 캐시 읽기가 들어 있지 않다. 두 파일에 겹쳐 적힌 응답은 한 번만 센다."""
    folder = w.talk(1, {}, {"input_tokens": 200_000, "cache_read_tokens": 300_000})
    chunks = folder / "chunks" / "transcript_full"
    chunks.mkdir(parents=True)
    shutil.copy(folder / "transcript_full.jsonl", chunks / "00000001.jsonl")
    w.read()
    s = w.agy()["summary"]
    assert nums(s) == (2, 201_000, 304_000, 100)
    assert s["cost"] == pytest.approx((201_000 * 3 + 304_000 * 0.15 + 100 * 15) / 1e6)       # 긴 문맥 할증이 없다


@pytest.mark.parametrize("model,known", [("gemini-4-neon-high", True), ("gemini-4-neon-xhigh", True), ("gemini-4-neon", True),
                                         ("gemini-4-carbon-low", True), ("gemini-helium-medium", True), ("gemini-4-neon-new", False),
                                         ("gemini-4-neon-preview-high", False), ("claude-opus-4-6", False)])
def test_effort_is_not_part_of_the_price_name(model, known):
    assert (ca.price(model, "", 1000, 0, 0, 0) is not None) == known


def test_gpt_names_keep_their_tail():
    assert ca.price("gpt-6-sol-high", "", 1000, 0, 0, 0) is None


def test_only_one_file_is_enough(w):
    w.talk(1, {}, files=("transcript.jsonl",))
    w.read()
    assert w.agy()["summary"]["requests"] == 1
    w.talk(1, {}, {}, files=("transcript_full.jsonl",))       # 온전한 쪽이 뒤늦게 생겨도 하나로 센다
    w.calls.tick()
    assert w.agy()["summary"]["requests"] == 2


def test_new_answers_are_read_on(w):
    folder = w.talk(1, {})
    w.read()
    before = w.calls.cells.loads
    assert w.calls.agy.tick() == 0
    w.agy()
    f = folder / "transcript_full.jsonl"
    line = json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "created_at": iso(NOW - HOUR + 40), "model": "gemini-4-neon-high",
                       "input_tokens": 1, "cache_read_tokens": 2, "output_tokens": 3}) + "\n"
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(line[:40])
    w.calls.tick()
    assert w.agy()["summary"]["requests"] == 1             # 쓰는 중인 줄은 다음에
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(line[40:])
    assert w.calls.agy.tick() == 1
    assert nums(w.agy()["summary"]) == (2, 1001, 4002, 53) and w.calls.cells.loads <= before + 2


def test_rewritten_file_is_not_counted_twice(w):
    folder = w.talk(1, {}, {}, {})
    w.read()
    f = folder / "transcript_full.jsonl"
    f.write_text(f.read_text().replace('"output_tokens": 50', '"output_tokens": 90'))
    w.calls.tick()
    assert nums(w.agy()["summary"]) == (3, 3000, 12_000, 270)


def test_what_cannot_be_read_is_not_zero(w):
    folder = w.talk(1, {}, {"output_tokens": "many"}, {"input_tokens": None, "cache_read_tokens": None, "output_tokens": None},
                    {"type": "NEW_RESPONSE"}, {"created_at": "yesterday"})
    with open(folder / "transcript_full.jsonl", "a", encoding="utf-8") as fh:
        fh.write("{broken\n")
    w.read()
    v = w.agy()
    assert (v["summary"]["requests"], v["summary"]["unread"], v["summary"]["silent"], v["source"]["bad_lines"]) == (3, 1, 1, 3)
    assert w.view(ca.UNKNOWN)["source"]["bad_lines"] == 0      # 다른 프로바이더의 못 읽은 줄과 섞지 않는다


def test_line_cut_forever_is_told(w):
    """쓰다 죽은 마지막 줄은 조용히 빠지지 않는다. 온전하면 세고, 아니면 못 읽은 줄이다."""
    for n in (1, 2):
        f = w.talk(n, {}, {}, files=("transcript_full.jsonl",)) / "transcript_full.jsonl"
        f.write_text(f.read_text()[:-1 if n == 1 else -30])
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 0)
    for n in (1, 2):
        os.utime(w.root / "brain" / (CID % n) / ".system_generated" / "logs" / "transcript_full.jsonl", (NOW - DAY, NOW - DAY))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (3, 1)
    assert w.calls.agy.tick() == 0
    for n in (1, 2):                                       # 뒤늦게 이어 적혀도 한 번만 센다
        w.talk(n, {}, {}, files=("transcript_full.jsonl",))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (4, 0)


def test_other_file_fills_a_cut_line(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    f.write_text(f.read_text()[:-30])
    os.utime(f, (NOW - DAY, NOW - DAY))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 0) and w.calls.agy.tick() == 0


def test_other_file_that_is_also_short(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    spare = f.with_name("transcript.jsonl")
    whole = spare.read_text()
    f.write_text(f.read_text()[:-30])
    spare.write_text("".join(whole.splitlines(keepends=True)[:-1]))
    os.utime(f, (NOW - DAY, NOW - DAY))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (1, 1) and w.calls.agy.tick() == 0
    spare.write_text(whole)
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 0)


def test_other_file_fills_a_broken_line(w):
    f = w.talk(1, {}, {"output_tokens": 70}, {}) / "transcript_full.jsonl"
    lines = f.read_text().splitlines(keepends=True)
    f.write_text("".join([*lines[:2], "{broken\n", lines[3]]))
    w.calls.tick()
    assert (nums(w.agy()["summary"])[::3], w.agy()["source"]["bad_lines"]) == ((3, 170), 0)


def test_other_file_fills_bad_tokens_and_an_empty_file(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    lines = f.read_text().splitlines(keepends=True)
    f.write_text(lines[0] + json.dumps({**json.loads(lines[1]), "input_tokens": -1}) + "\n" + lines[2])
    (w.talk(2, {}) / "transcript_full.jsonl").write_text("")
    w.calls.tick()
    view = w.agy()
    assert (view["summary"]["requests"], view["summary"]["unread"], view["source"]["bad_lines"]) == (3, 0, 0)


def test_broken_line_added_today_to_an_old_talk(w):
    f = w.talk(1, {}, at=NOW - 20 * DAY, files=("transcript_full.jsonl",)) / "transcript_full.jsonl"
    w.calls.tick()
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("{broken\n")
    w.calls.tick()
    assert w.agy()["source"]["bad_lines"] == 1


def test_other_file_that_is_written_later(w):
    """주 파일의 깨진 줄을 지나간 뒤에 다른 파일의 같은 줄이 완성돼도 찾는다. 끝내 없으면 못 읽은 시각은 그대로다."""
    f = w.talk(1, {}, {}, at=NOW - 20 * DAY) / "transcript_full.jsonl"
    spare = f.with_name("transcript.jsonl")
    whole = spare.read_text()
    f.write_text("".join(f.read_text().splitlines(keepends=True)[:-1]))
    spare.write_text(f.read_text())
    w.calls.tick()
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("{broken\n")
    spare.write_text(whole[:-30])
    w.calls.tick()
    spare.write_text(whole[:-20])
    w.calls.tick()
    assert (w.agy(30)["summary"]["requests"], w.agy(7)["source"]["bad_lines"]) == (1, 1)
    spare.write_text(whole)
    w.calls.tick()
    assert (w.agy(30)["summary"]["requests"], w.agy(30)["source"]["bad_lines"]) == (2, 0)


def test_repaired_file_forgets_the_broken_line(w):
    f = w.talk(1, {}, {}, {}, files=("transcript_full.jsonl",)) / "transcript_full.jsonl"
    good = f.read_text()
    lines = good.splitlines(keepends=True)
    f.write_text("".join([*lines[:2], "{broken\n", lines[3]]))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 1)
    new = f.with_name("new")
    new.write_text(good)
    new.replace(f)
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (3, 0)


def test_nothing_is_made_in_the_agy_folder(w):
    w.talk(1, {})
    (w.root / "conversation_summaries.db").unlink()
    before = sorted(w.root.rglob("*"))
    w.read()
    assert sorted(w.root.rglob("*")) == before and w.agy()["source"]["sessions_ok"] is False


def test_old_agy_call_is_still_matched(w):
    """며칠 꺼져 있다 켜도 잇는다. 대화를 열지 않은 실행은 하루 뒤 그만 찾는다."""
    at = NOW - 9 * DAY
    w.talk(1, {}, at=at)
    w.shim(at - 2, BOT_SID, 102, "agy", conv=1)
    w.shim(at + 500, BOT_SID, 103, "agy")
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) == (BOT_SID, "실측")
    assert w.db.read("SELECT conv FROM call_runs WHERE pid = 103") == [("",)]

def test_start_time_that_comes_late(w):
    """첫 줄이 쓰이는 도중에 읽었어도, 나중에 대화가 열린 시각을 안다."""
    f = w.talk(1, {}, at=T, files=("transcript_full.jsonl",)) / "transcript_full.jsonl"
    whole = f.read_text()
    f.write_text(whole[:20])
    w.calls.tick()
    f.write_text(whole)
    w.calls.tick()
    assert w.db.read("SELECT started FROM call_sessions")[0][0] == T


def test_long_first_reading_keeps_every_folder(w, monkeypatch):
    """한 번에 다 못 읽어 나눠 읽어도 앞서 읽은 대화의 폴더를 잃지 않는다."""
    monkeypatch.setattr(ca, "CHUNK", 900)
    for n in range(4):
        w.talk(n, *[{}] * (n + 1), cwd="/work/p%d" % n)
    w.calls.tick()
    assert w.agy()["source"]["state"] == "reading"
    for _ in range(20):
        w.calls.tick()
    v = w.agy()
    assert v["source"]["state"] == "ok" and v["summary"]["requests"] == 10
    assert sorted(p["project"] for p in v["projects"]) == ["~/p%d" % n for n in range(4)]


@pytest.mark.skipif(os.name != "posix" or not os.geteuid(), reason="권한을 막을 수 없음")
def test_locked_and_missing_folders(w):
    logs = w.talk(1, {}).parent
    logs.chmod(0)
    w.calls.tick()
    assert w.agy()["source"]["state"] == "unreadable"
    logs.chmod(0o700)
    folder = w.talk(1, {})
    f = folder / "transcript_full.jsonl"
    f.chmod(0)
    w.calls.tick()
    assert w.agy()["source"]["state"] == "unreadable"
    f.chmod(0o600)
    w.calls.tick()
    assert w.agy()["source"]["state"] == "ok" and w.agy()["summary"]["requests"] == 1
    shutil.rmtree(w.root / "brain")
    w.calls.tick()
    v = w.agy()
    assert v["source"]["state"] == "missing" and v["source"]["since"] and v["summary"]["requests"] == 1


def test_gpt_log_missing_does_not_stop_agy(w):
    w.talk(1, {})
    w.calls.tick()                                         # usage.jsonl 이 없다
    assert w.calls.state == "missing" and w.agy()["summary"]["requests"] == 1


def test_claude_and_gpt_do_not_get_agy_costs(w):
    w.write(w.line())
    w.talk(1, {})
    w.read()
    t = w.view(None)["totals"]
    assert t[ca.UNKNOWN]["requests"] == 1 and t["agy"]["requests"] == 1
    assert {m["model"] for m in w.view(ca.UNKNOWN)["models"]} == {"gpt-6.3-astra"}


def test_link_in_place_of_a_transcript_is_not_followed(w):
    folder = w.talk(1, {})
    secret = w.tmp / "secret"
    (folder / "transcript_full.jsonl").rename(secret)
    (folder / "transcript_full.jsonl").symlink_to(secret)
    w.read()
    assert w.agy()["summary"]["requests"] == 0 and w.agy()["source"]["state"] == "unreadable"


# ---------------------------------------------------------------- agy: 폴더

def test_folder_names_match_the_claude_side(w):
    w.talk(1, {}, cwd="/work/.orca/bots/helper")
    w.talk(2, {}, cwd="/work/orca/workspaces/shop/otter")
    w.talk(3, {}, cwd=None)
    w.read()
    assert {(p["project"], p["kind"], p["task"]) for p in w.agy()["projects"]} == {
        ("helper bot", "bot", None), ("shop / otter", "workspace", "Fix login"), ("폴더 기록 없음", "none", None)}


def test_folder_that_comes_late(w):
    w.talk(1, {}, cwd=None)
    w.read()
    assert w.agy()["projects"][0]["kind"] == "none"
    w.folders[CID % 1] = "/work/%ED%95%9C%EA%B8%80%20dir"
    w.summaries()
    before = w.calls.version()
    w.calls.tick()
    assert w.agy()["projects"][0]["project"] == "~/한글 dir" and w.calls.version() != before


def test_broken_folder_list_is_told(w):
    w.talk(1, {})
    (w.root / "conversation_summaries.db").write_text("not a database, just text that is long enough to be read as one" * 20)
    w.read()
    assert w.agy()["source"]["sessions_ok"] is False and w.agy()["summary"]["requests"] == 1
    w.summaries()
    w.calls.tick()
    assert w.agy()["source"]["sessions_ok"] is True


@pytest.mark.parametrize("odd", ["null", "[", "3", "[3]"])
def test_one_odd_folder_row_does_not_hide_the_rest(w, odd):
    w.talk(1, {}, cwd="/work/a/b")
    conn = sqlite3.connect(w.root / "conversation_summaries.db")
    with conn:
        conn.execute("INSERT INTO conversation_summaries (rowid, conversation_id, workspace_uris) VALUES (-1, ?, ?)", (CID % 9, odd))
    conn.close()
    w.read()
    assert w.agy()["projects"][0]["project"] == "a/b" and w.agy()["source"]["sessions_ok"] is (odd == "null")


def test_broken_line_does_not_hide_the_caller(w):
    folder = w.talk(1, {}, at=T)
    f = folder / "transcript_full.jsonl"
    f.write_text("{broken\n" + f.read_text())
    os.utime(f, (T - 60, T - 60))
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) == (BOT_SID, "실측")


def test_folder_list_in_wal_mode(w):
    """agy 는 WAL 로 쓴다. 곁 파일이 있든 없든 읽는다."""
    w.talk(1, {}, cwd="/work/a/b")
    f = w.root / "conversation_summaries.db"
    conn = sqlite3.connect(f)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("UPDATE conversation_summaries SET workspace_uris = '[\"file:///work/c/d\"]'")
    conn.commit()
    w.read()
    assert w.agy()["projects"][0]["project"] == "c/d"
    conn.close()
    assert not Path(str(f) + "-wal").exists()
    w.talk(2, {}, cwd="/work/e/f")
    w.calls.tick()
    assert {p["project"] for p in w.agy()["projects"]} == {"c/d", "e/f"}


# ---------------------------------------------------------------- 부른 세션

T = NOW - 5 * HOUR


def callers(v: dict) -> dict:
    return {p["project"]: [(c["bot"], c["grade"]) for c in p["callers"]] for p in v["projects"]}


def gpt(w, sid: str, at: int, cwd: str | None = "/work/orca/workspaces/shop/otter", **over) -> None:
    w.write(w.line(sid=sid, at=at, **over))
    if cwd:
        w.session(sid, cwd, started=at)


def test_shim_names_the_bot(w):
    gpt(w, "a", T)
    w.shim(T - 2, BOT_SID, 101)
    w.talk(1, {}, at=T, cwd="/work/orca/workspaces/shop/otter")
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    w.read()
    for v in (w.view(ca.UNKNOWN), w.agy()):
        assert callers(v) == {"shop / otter": [("helper bot", "실측")]} and v["grades"] == {"실측": 1, "추정": 0, "모름": 0}


def test_shim_reaches_the_bot_through_the_worker(w):
    """봇이 띄운 작업공간 세션이 부르면 봇까지 거슬러 간다. 폴더도 세션 기록도 없는 호출은 부른 곳의 이름을 받는다."""
    gpt(w, "a", T, cwd=None)
    w.shim(T - 2, WORK_SID, 101)
    w.read()
    v = w.view(ca.UNKNOWN)
    assert callers(v) == {"shop / otter, 헤드리스": [("helper bot", "실측")]} and v["projects"][0]["guessed"] == 0


def test_agy_shim_needs_the_same_process(w):
    """시각이 가까워도 프로세스 번호가 다르면 그 로그의 대화가 아니다."""
    w.talk(1, {}, at=T)
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    log = next((w.root / "log").iterdir())
    log.write_text(log.read_text().replace("pid 102", "pid 1021"))
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) != (BOT_SID, "실측")


def test_agy_talk_with_two_callers_is_unknown(w):
    """다른 세션이 이어 부른 대화는 누구의 것인지 정하지 않는다."""
    w.talk(1, {}, at=T)
    w.shim(T - 5, BOT_SID, 102, "agy", conv=1)
    w.shim(T + 120, HOME_SID, 103, "agy", conv=1)
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) is None


def test_agy_talk_continued_through_the_shim_is_unknown(w):
    """껍데기 없이 연 대화를 이어 불렀으면, 앞의 응답은 그 세션의 것이 아니다."""
    w.talk(1, {}, at=T)
    w.shim(T + 1, BOT_SID, 77, "agy", conv=1)
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) is None


def test_terminal_call_is_a_candidate_too(w):
    """터미널에서 부른 대화를 곁의 세션 것으로 적지 않는다."""
    gpt(w, "a", T + 1)
    gpt(w, "b", T + 6)
    w.shim(T, BOT_SID, 101)
    w.shim(T + 5, "", 102)
    w.read()
    assert w.who.of(digest("b")[:32]) is None and w.who.of(digest("a")[:32]) == (BOT_SID, "추정")


def test_command_of_another_session_lowers_the_grade(w):
    gpt(w, "a", T)
    w.shim(T - 2, BOT_SID, 101)
    w.bash(T + 10, HOME_SID, "codex exec x")
    w.read()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "추정")


def test_locked_agy_log_folder_is_tried_again(w):
    w.talk(1, {}, at=T)
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    logs = w.root / "log"
    old = time.time() - 3 * DAY                            # 하루가 지난 실행은 못 찾으면 끝난 것으로 친다
    with w.db.write() as conn:
        conn.execute("INSERT INTO call_runs (uniq, at, sid, tool, pid) VALUES ('run:old', ?, ?, 'agy', 7)", (int(old), BOT_SID))
    logs.chmod(0)
    try:
        w.read()
        assert not w.who.ok and w.db.read("SELECT conv FROM call_runs WHERE uniq = 'run:old'") == [(None,)]
    finally:
        logs.chmod(0o700)
    w.who.scan()
    assert w.who.ok and w.who.of(digest(CID % 1)[:32]) == (BOT_SID, "실측")


def test_talks_without_any_transcript(w):
    """기록 없는 대화가 섞인 것은 보통이지만, 하나도 없으면 0 이 아니라 기록이 없는 것이다."""
    folder = w.talk(1, {})
    (w.root / "brain" / (CID % 2)).mkdir()
    w.calls.tick()
    assert w.calls.agy.state == "ok"
    for f in folder.iterdir():
        f.unlink()
    w.calls.tick()
    assert w.calls.agy.state == "missing"
    shutil.rmtree(w.root / "brain")
    (w.root / "brain").mkdir()
    w.calls.tick()
    assert w.calls.agy.state == "missing"


def test_other_file_fills_a_line_still_being_written(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    whole = f.read_text()
    f.write_text(whole[:-30])
    w.calls.tick()
    assert w.agy()["summary"]["requests"] == 2
    f.write_text(whole)
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 0)


def test_quiet_transcript_before_a_slow_answer_is_read(w):
    """첫 응답이 늦은 대화: 부른 뒤로 조용한 세션의 파일도 후보를 찾을 때 본다."""
    w.talk(1, {"created_at": iso(T + 90)}, at=T)
    w.bash(T - 10, BOT_SID, "agy -p x")
    w.bash(T - 5, HOME_SID, "agy -p y")
    os.utime(w.claude / (BOT_SID + ".jsonl"), (T - 10, T - 10))
    w.read()
    assert w.who.of(digest(CID % 1)[:32]) is None


def test_other_file_knows_more_than_the_main_one(w):
    """주 파일이 줄 끝에서 짧게 잘렸거나 첫 줄만 깨져도, 요청과 시작 시각을 다른 파일에서 찾는다."""
    f = w.talk(1, {}, {}, at=T) / "transcript_full.jsonl"
    whole = f.read_text()
    f.write_text(whole.splitlines(keepends=True)[0])
    g = w.talk(2, {}, at=T) / "transcript_full.jsonl"
    g.write_text("{broken\n" + "".join(g.read_text().splitlines(keepends=True)[1:]))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (3, 0)
    assert w.db.read("SELECT DISTINCT started FROM call_sessions WHERE kind = 'agy'") == [(T,)]
    f.write_text(whole)
    w.calls.tick()
    assert w.agy()["summary"]["requests"] == 3


def test_file_repaired_while_the_server_was_down(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    spare = f.with_name("transcript.jsonl")
    whole = f.read_text()
    for x in (f, spare):
        x.write_text(whole.splitlines(keepends=True)[0] + "{broken\n" + whole.splitlines(keepends=True)[2])
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (1, 1)
    spare.write_text(whole)
    w.calls.close()
    w.calls = w.open()
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 0)


@pytest.mark.parametrize("locked", ["transcript_full.jsonl", "transcript.jsonl"])
def test_one_of_the_two_files_is_locked(w, locked):
    folder = w.talk(1, {}, {})
    (folder / locked).chmod(0)
    try:
        for _ in range(2):
            w.calls.tick()
            assert (w.agy()["summary"]["requests"], w.calls.agy.state) == (2, "unreadable")
    finally:
        (folder / locked).chmod(0o600)
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.calls.agy.state) == (2, "ok")


def test_long_file_beside_a_locked_one_is_read_to_the_end(w, monkeypatch):
    monkeypatch.setattr(ca, "CHUNK", 600)
    folder = w.talk(1, *[{}] * 12)
    f = folder / "transcript.jsonl"
    lines = f.read_text().splitlines(keepends=True)
    f.write_text("".join([lines[0], "{broken\n", *lines[2:]]))
    (folder / "transcript_full.jsonl").chmod(0)
    try:
        for _ in range(20):
            w.calls.tick()
        assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (11, 1)
    finally:
        (folder / "transcript_full.jsonl").chmod(0o600)
    for _ in range(20):
        w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (12, 0)


def test_larger_main_file_that_misses_the_last_line(w):
    f = w.talk(1, {}, {}) / "transcript_full.jsonl"
    lines = f.read_text().splitlines(keepends=True)
    f.write_text(json.dumps({**json.loads(lines[0]), "content": "x" * 5000}) + "\n" + lines[1])
    w.calls.tick()
    assert w.agy()["summary"]["requests"] == 2


def test_broken_line_in_the_rest_of_the_other_file(w):
    f = w.talk(1, {}, {}, {}) / "transcript_full.jsonl"
    lines = f.read_text().splitlines(keepends=True)
    f.write_text("".join(lines[:2]))
    f.with_name("transcript.jsonl").write_text("".join([*lines[:2], "{broken\n", lines[3]]))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (2, 1)
    f.write_text("".join(lines))
    w.calls.tick()
    assert (w.agy()["summary"]["requests"], w.agy()["source"]["bad_lines"]) == (3, 0)


def test_files_locked_after_they_were_read(w):
    folder = w.talk(1, {})
    w.calls.tick()
    assert w.calls.agy.state == "ok"
    for f in folder.iterdir():
        f.chmod(0)
    w.calls.tick()
    assert w.calls.agy.state == "unreadable" and w.agy()["summary"]["requests"] == 1
    for f in folder.iterdir():
        f.chmod(0o600)
    w.calls.tick()
    assert w.calls.agy.state == "ok"


def test_links_are_not_followed(w):
    """이름 표와 폴더 목록이 다른 파일을 가리키는 링크면 열지 않는다."""
    w.talk(1, {}, cwd="/work/.orca/bots/helper")
    for f in (w.words, w.root / "conversation_summaries.db"):
        f.rename(w.tmp / ("away-" + f.name))
        f.symlink_to(w.tmp / ("away-" + f.name))
    w.calls.tick()
    assert not w.calls.agy.folders_ok and w.db.read("SELECT cwd FROM call_sessions") == [(None,)]
    assert not w.who._patterns()[0]["codex"].search("my-review x")


def test_agy_log_written_late(w):
    w.talk(1, {}, at=T)
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    log = next((w.root / "log").iterdir())
    log = log.rename(w.tmp / "away")
    w.read()
    log.rename(w.root / "log" / time.strftime("cli-%Y%m%d_%H%M%S.log", time.localtime(T)))
    w.who.scan()
    assert w.who.of(digest(CID % 1)[:32]) == (BOT_SID, "실측")


@pytest.mark.parametrize("runs,talks,want", [
    ([(-2, BOT_SID)], [0], "실측"),
    ([(-2, BOT_SID), (-1, BOT_SID)], [0, 1], "실측"),         # 한 세션이 나란히 둘을 불렀다
    ([(-2, BOT_SID), (-1, HOME_SID)], [0, 1], None),         # 두 세션이 겹치면 어느 쪽인지 모른다
    ([(-2, BOT_SID)], [0, 1], "추정"),                        # 기록 없는 호출이 섞였다
    ([(-2, BOT_SID), (17, BOT_SID)], [0, 1], "추정"),          # 둘째 기록보다 대화 둘이 먼저다
    ([(-2, BOT_SID), (3, BOT_SID)], [0, 5], "실측"),
    ([(-21, BOT_SID), (-20, BOT_SID)], [0, 0], "추정"),        # 20초 안의 기록은 하나뿐이다
    ([(1, BOT_SID)], [0], None),                             # 대화가 먼저 열렸다
    ([(-2, "")], [0], None),                                 # 터미널에서 부른 것
    ([(-90, BOT_SID)], [0], None),
    ([(5, BOT_SID)], [0], None)])
def test_codex_shim_is_sure_only_one_to_one(w, runs, talks, want):
    for n, at in enumerate(talks):
        gpt(w, "s%d" % n, T + at)
    for n, (at, sid) in enumerate(runs):
        w.shim(T + at, sid, 100 + n)
    w.read()
    assert w.who.of(digest("s0")[:32]) == (want and (BOT_SID, want))


def test_command_time_is_a_guess(w):
    gpt(w, "a", T)
    w.bash(T - 40, BOT_SID, "cd /x && codex exec --json 'do it'")
    w.talk(1, {}, at=T, cwd="/tmp/x")
    w.bash(T - 3, BOT_SID, "agy -p 'do it'")
    w.read()
    assert callers(w.view(ca.UNKNOWN)) == {"shop / otter": [("helper bot", "추정")]}
    v = w.agy()
    assert callers(v) == {"helper bot, 헤드리스": []} and v["projects"][0]["guessed"] == 1
    assert v["grades"] == {"실측": 0, "추정": 1, "모름": 0}


@pytest.mark.parametrize("at,sid,command,name", [
    (-61, BOT_SID, "codex exec x", "Bash"), (5, BOT_SID, "codex exec x", "Bash"),
    (-3, BOT_SID, "codex login status", "Bash"), (-3, BOT_SID, "cat codex.md; ls exec", "Bash"),
    (-3, BOT_SID, "codex exec x", "Write"), (-3, BOT_SID, "agy -p x", "Bash"), (-3, "../../x", "codex exec x", "Bash")])
def test_other_commands_are_not_candidates(w, at, sid, command, name):
    gpt(w, "a", T)
    if "/" in sid:
        w.bash(T + at, "file", command, name)
        f = w.claude / "file.jsonl"
        f.write_text(f.read_text().replace('"sessionId": "file"', '"sessionId": "%s"' % sid))
    else:
        w.bash(T + at, sid, command, name)
    w.read()
    assert w.who.of(digest("a")[:32]) is None and w.view(ca.UNKNOWN)["grades"]["모름"] == 1


def test_two_candidates_are_unknown(w):
    gpt(w, "a", T)
    w.bash(T - 40, BOT_SID, "codex exec x")
    w.bash(T - 10, HOME_SID, "codex exec y")
    w.read()
    assert callers(w.view(ca.UNKNOWN)) == {"shop / otter": []}


def test_two_candidates_without_a_call_number(w):
    gpt(w, "a", T)
    for sid in (BOT_SID, HOME_SID):
        w.bash(T - 5, sid, "codex exec x")
        f = w.claude / (sid + ".jsonl")
        f.write_text(re.sub(r'"id": "use-\d+", ', "", f.read_text()))
    w.read()
    assert callers(w.view(ca.UNKNOWN)) == {"shop / otter": []}


def test_words_table_finds_wrappers_and_change_rereads(w):
    gpt(w, "a", T)
    w.bash(T - 10, BOT_SID, "~/bin/my-review diff.txt")
    w.words.unlink()
    w.read()
    assert w.who.of(digest("a")[:32]) is None
    w.words.write_text(json.dumps(WORDS))
    w.who.scan()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "추정")
    w.words.write_text("{broken")                          # 고치는 중이다. 찾아 둔 것은 그대로 두고 알린다
    w.who.scan()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "추정") and not w.who.ok
    (w.claude / (BOT_SID + ".jsonl")).unlink()             # 원본이 지워진 뒤에 이름이 늘어도 남는다
    w.words.write_text(json.dumps({"codex": [*WORDS["codex"], "other-review"]}))
    w.who.scan()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "추정") and w.who.ok
    w.words.write_text(json.dumps({"codex": ["other-review"]}))
    w.who.scan()
    assert w.who.of(digest("a")[:32]) is None


def test_window_opened_by_hand_is_not_guessed(w):
    gpt(w, "a", T, clientName="orca_desktop")
    w.bash(T - 10, BOT_SID, "codex exec x")
    w.read()
    assert w.who.of(digest("a")[:32]) is None


def test_known_folder_beats_the_guess(w):
    gpt(w, "a", T, cwd="/work/.orca/bots/helper")
    w.bash(T - 10, HOME_SID, "codex exec x")
    w.read()
    v = w.view(ca.UNKNOWN)
    assert callers(v) == {"helper bot": []} and v["grades"]["실측"] == 1


def test_orca_parent_of_a_codex_worker(w, tmp_path):
    """Orca 는 도구마다 다른 칸에 세션 번호를 적는다."""
    orca = tmp_path / "orca"
    orca.mkdir()
    child, kid, parent = ("00000000-0000-4000-8000-0000000000%s" % x for x in ("a1", "a3", "a2"))
    for name, sql, rows in (
            ("agent-session-domain.db", "CREATE TABLE agent_session_records (session_id, record_json)",
             [(o, json.dumps({"providerHandleChain": [{"handle": h}]})) for o, h in (
                 ("o1", {"threadId": child}), ("o2", {"sessionId": parent}), ("o3", {"nativeId": kid}))]),
            ("orchestration.db", "CREATE TABLE dispatch_contexts (assignee_orca_session_id, creator_orca_session_id, created_at)",
             [("o1", "o2", 1), ("o3", "o2", 2)])):
        conn = sqlite3.connect(orca / name)
        with conn:
            conn.execute(sql)
            conn.executemany("INSERT INTO %s VALUES (%s)" % (sql.split()[2], ",".join("?" * len(rows[0]))), rows)
        conn.close()
    w.projects.orca = orca
    w.projects._read_dispatches()
    w.projects.reload()
    assert w.projects.parent_of(child) == parent and w.projects.parent_of(kid) == parent


def test_odd_records_do_not_stop_the_reading(w):
    gpt(w, "a", T)
    w.runs.write_text('{broken\n3\n{"at": "x", "session": 1, "pid": 2, "tool": "codex"}\n' + "[" * 100_000 + "\n"
                      '{"at": %d, "session": "x y", "pid": 5, "tool": "codex"}\n' % (T - 900))
    (w.claude / "odd.jsonl").write_text('"tool_use" "Bash" codex exec\n' + '{"tool_use": "Bash", "codex": 1}\n' + '{"half')
    w.shim(T - 2, BOT_SID, 101)
    w.read()
    assert w.who.ok and w.who.of(digest("a")[:32]) == (BOT_SID, "실측")


def test_pipe_in_place_of_the_run_log_does_not_hang(w):
    os.mkfifo(w.runs)
    gpt(w, "a", T)
    w.bash(T - 10, BOT_SID, "codex exec x")
    w.read()
    assert w.who.ok is False and w.who.of(digest("a")[:32]) == (BOT_SID, "추정")
    w.runs.unlink()
    w.shim(T - 2, BOT_SID, 101)
    w.who.scan()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "실측")
    w.runs.rename(w.tmp / "away")                          # 못 연 기록이 있는 동안에는 다른 후보를 놓쳤을 수 있다
    os.mkfifo(w.runs)
    w.who.scan()
    assert w.who.of(digest("a")[:32]) == (BOT_SID, "추정")
    assert w.view(ca.UNKNOWN)["callers_ok"] is False


def test_history_is_read_once(w, monkeypatch):
    gpt(w, "a", T)
    for n in range(5):
        w.bash(T - 10, "session-%d" % n, "codex exec x")
    w.read()
    opened = []
    real = srv.wh.Callers._tail
    monkeypatch.setattr(srv.wh.Callers, "_tail", staticmethod(lambda path, *a: opened.append(path.name) or real(path, *a)))
    w.who.scan()
    assert opened == []
    w.bash(T, "session-3", "codex exec x")
    w.who.scan()
    assert opened == ["session-3.jsonl"]
    again = Agy.open(w)                                    # 다시 떠도 처음부터 읽지 않는다
    again.callers.scan()
    assert opened == ["session-3.jsonl"]


def test_nobody_is_searched_while_nothing_new_comes(w):
    w.read()
    w.who._behind, w.who._late_until, w.who._thread = False, 0.0, None
    w.calls.tick()
    assert w.who._thread is None
    w.write(w.line())
    w.who._at = 0.0
    w.calls.tick()
    assert w.who._thread is not None


def test_nothing_private_is_kept_or_sent(w):
    gpt(w, "a", T)
    w.bash(T - 10, BOT_SID, "codex exec 'PRIVATE words' --mail someone@example.com")
    w.talk(1, {}, cwd="/work/Drive-someone@example.com/docs", at=T)
    w.shim(T - 2, BOT_SID, 102, "agy", conv=1)
    w.read()
    dump = "\n".join(w.db.conn.iterdump())
    assert "PRIVATE" not in dump and "someone@" not in dump
    sent = json.dumps([w.agy(), w.view(ca.UNKNOWN), w.view(None)], ensure_ascii=False)
    for secret in ("/work", BOT_SID, CID % 1, digest(CID % 1)[:32], str(w.tmp)):
        assert secret not in sent


# ---------------------------------------------------------------- 응답과 화면

def test_request_reads_no_file(w, monkeypatch):
    w.talk(1, {})
    a = make_app(w)
    a.calls.close()
    a.calls = w.calls
    w.read()
    a.api_calls({"provider": ["agy"]})
    monkeypatch.setattr("builtins.open", lambda *x, **k: pytest.fail("요청이 파일을 열었다"))
    monkeypatch.setattr(a.db, "read", lambda *x, **k: pytest.fail("바뀐 것이 없는데 DB 를 읽었다"))
    code = a.api_calls({"provider": ["agy"]})
    assert json.loads(code.raw)["summary"]["requests"] == 1


@needs_node
def test_agy_page(w, tmp_path):
    w.talk(1, {}, {"model": "gemini-new"}, cwd="/work/orca/workspaces/shop/otter", at=T)
    w.bash(T - 3, BOT_SID, "agy -p x")
    w.talk(2, {}, cwd="/tmp/x", at=T + 600)
    w.bash(T + 598, HOME_SID, "agy -p x")
    w.read()
    card = {"id": "agy", "kind": "agy", "name": "Antigravity", "connected": True, "usage": None}
    out = html(tmp_path, pages=[{"id": "agy", "data": w.agy(), "card": card}], cards=[[w.view(None), card]])
    page = text(out["pages"][0])
    assert "Fix login, 부른 봇 helper bot(추정)" in page and "단가 없음" in page and "Google 공개 단가 (2026-12-29 확인)" in page
    assert "agy 대화 기록에 있는 것만" in page and "opencodex" not in page and "계정 모름" not in page and "토큰이 이어진 곳" not in page
    assert "누가 불렀나: 실측 0건, 추정 3건, 모름 0건" in page
    mixed = json.loads(json.dumps(w.agy()))
    mixed["projects"] = [dict(mixed["projects"][0], callers=[{"bot": "A", "grade": "실측"}], requests=11, guessed=10)]
    many = json.loads(json.dumps(mixed))
    many["projects"][0]["callers"] = [{"bot": b, "grade": "추정" if b == "D" else "실측"} for b in "ABCD"]
    assert "외 1, 누가 불렀는지 일부 추정" in text(html(tmp_path, pages=[{"id": "agy", "data": many}])["pages"][0])
    assert "부른 봇 A, 누가 불렀는지 일부 추정" in text(html(tmp_path, pages=[{"id": "agy", "data": mixed}])["pages"][0])
    assert "7일 API 환산 $0.01 + 단가 없음" in text(out["cards"][0]) and 'href="#/provider/agy"' in out["cards"][0]


@needs_node
@pytest.mark.parametrize("break_it,words", [("state", "agy 대화 기록 폴더를 찾지 못했습니다"), ("folders", "대화 목록을 읽지 못했습니다"),
                                            ("callers", "부른 세션의 기록 일부를 읽지 못했습니다")])
def test_agy_page_says_what_is_missing(w, tmp_path, break_it, words):
    w.talk(1, {})
    w.read()
    data = w.agy()
    if break_it == "state":
        data["source"]["state"] = "missing"
    elif break_it == "folders":
        data["source"]["sessions_ok"] = False
    else:
        data["callers_ok"] = False
    assert words in text(html(tmp_path, pages=[{"id": "agy", "data": data}])["pages"][0])


def test_fake_mode_shows_every_grade(tmp_path):
    db = srv.DashDB()
    log, sessions, agy, *rest = srv.seed_fake_calls(tmp_path / "codex", BOT_SID, WORK_SID)
    who = srv.wh.Callers(db, *rest)
    calls = ca.CallLog(db, srv.cl, srv.pj, log, sessions, agy_dir=agy, callers=who)
    calls.agy.tick()
    calls.ingest()
    who.scan()
    v = calls.view(srv.pj.Projects(db, home="/work"), "agy", 30, str, NOW)
    assert all(v["grades"].values()) and v["summary"]["unpriced"] and v["source"]["state"] == "ok"
    db.close()
