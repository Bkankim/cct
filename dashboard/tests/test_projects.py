"""프로젝트 이름(projects.py) 시험. 봇·리포 이름은 모두 지어낸 중립 값이다."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from test_server import app, client, entry, iso, make_jsonl, pricing, scan_into, srv, wait_scan, write_sessions  # noqa: F401
from test_web import run_mode

pj = srv.pj
BOT_A = "00000000-0000-4000-8000-00000000000a"
BOT_B = "00000000-0000-4000-8000-00000000000b"
S_BOT = "10000000-0000-4000-8000-000000000001"
S_WORK = "10000000-0000-4000-8000-000000000002"
S_CHILD = "10000000-0000-4000-8000-000000000003"
O_BOT = "20000000-0000-4000-8000-000000000001"
O_WORK = "20000000-0000-4000-8000-000000000002"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".orca" / "bots").mkdir(parents=True)
    return h


def add_bot(home: Path, folder: str, bid: str, name: str) -> Path:
    d = home / ".orca" / "bots" / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / "bot.json").write_text(json.dumps({"id": bid, "name": name}), encoding="utf-8")
    return d


def orca_dbs(home: Path, sessions: dict[str, list[str]], pairs: list[tuple[str, str]]) -> None:
    """Orca 두 DB 의 필요한 칸만 흉내 낸다. sessions: Orca id -> Claude 세션 id 들, pairs: (워커, 띄운 쪽)."""
    c = sqlite3.connect(home / ".orca" / "agent-session-domain.db")
    c.execute("CREATE TABLE agent_session_records (session_id TEXT PRIMARY KEY, record_json TEXT)")
    for oid, sids in sessions.items():
        chain = [{"handle": {"provider": "claude", "sessionId": s}} for s in sids]
        c.execute("INSERT INTO agent_session_records VALUES (?, ?)", (oid, json.dumps({"providerHandleChain": chain})))
    c.commit(); c.close()
    c = sqlite3.connect(home / ".orca" / "orchestration.db")
    c.execute("CREATE TABLE dispatch_contexts (assignee_orca_session_id TEXT, creator_orca_session_id TEXT, created_at TEXT)")
    c.executemany("INSERT INTO dispatch_contexts VALUES (?, ?, '2026-01-01')", pairs)
    c.commit(); c.close()


def make(home: Path, db=None, orca=True, sessions=None):
    p = pj.Projects(db or srv.DashDB(), home=home, orca_dir=home / ".orca" if orca else None, sessions_file=sessions)
    p.refresh()
    return p


def test_bot_name_rename_delete_and_folder_reuse(home):
    d = add_bot(home, "bot-1", BOT_A, "old name")
    p = make(home)
    first = p.resolve("s", str(d))
    assert (first["label"], first["key"], first["via"]) == ("old name", "bot:" + BOT_A, None)
    add_bot(home, "bot-1", BOT_A, "new name")            # 이름 변경: 같은 키, 과거분도 새 이름
    p.refresh()
    again = p.resolve("s", str(d / "memory"))
    assert (again["label"], again["key"]) == ("new name", first["key"])
    seen = p.db.project_bots()[0][3]
    (d / "bot.json").unlink()
    d.rmdir()                                            # 지워짐: DB 에 남긴 이름으로
    p = make(home, p.db)
    assert p.resolve("s", str(d))["label"] == "new name (지워짐)"
    assert p.resolve("s", str(home / ".orca/bots/never-seen"))["label"] == "never-seen (지워짐)"
    p.db.conn.execute("UPDATE project_bots SET seen = ?", (seen - 1000,))
    add_bot(home, "bot-1", BOT_B, "other bot")           # 같은 폴더를 다른 봇이 이어 씀
    p.refresh()
    assert p.resolve("s", str(d), at=seen - 2000)["label"] == "new name (지워짐)"
    assert p.resolve("s", str(d), at=seen + 5)["label"] == "other bot"


def test_workspace_subfolders_join_and_same_name_repos_split(home):
    ws = home / "orca" / "workspaces"
    (home / ".orca" / "orca-usage-worktree-history.json").write_text(json.dumps({"schemaVersion": 1, "worktrees": [
        ["r1::" + str(ws / "shop" / "otter"), "Fix\n checkout "], ["r2::" + str(ws / "blog" / "otter"), "otter"],
        ["bad"], None]}), encoding="utf-8")
    p = make(home)
    shop = [p.resolve("s%d" % i, str(ws / "shop" / "otter" / sub)) for i, sub in enumerate(("", "src", "src/deep"))]
    assert {(x["key"], x["label"], x["task"]) for x in shop} == {
        ("dir:" + str(ws / "shop" / "otter"), "shop / otter", "Fix checkout")}      # 폴더가 없어도(지워짐) 풀린다
    blog = p.resolve("t", str(ws / "blog" / "otter"))
    assert blog["label"] == "blog / otter" and blog["key"] != shop[0]["key"] and blog["task"] is None


def test_git_repo_root_worktree_and_removed_folder(home):
    main = home / "code" / "shop"
    (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    (main / "src").mkdir()
    side = home / "code" / "shop-wt"
    side.mkdir()
    (side / ".git").write_text("gitdir: %s/.git/worktrees/wt\n" % main, encoding="utf-8")
    p = make(home)
    a, b = p.resolve("s", str(main)), p.resolve("s", str(main / "src"))
    assert a["key"] == b["key"] and a["label"] == "shop"
    assert p.resolve("s", str(side))["label"] == "shop / shop-wt"
    (side / ".git").unlink()
    side.rmdir()
    assert make(home, p.db).resolve("s", str(side))["label"] == "shop / shop-wt"
    assert p.resolve("s", str(home / "notes" / "2026" / "jan"))["label"] == "2026/jan"
    assert p.resolve("s", str(home))["label"] == "~"
    assert p.resolve("s", None)["label"] == pj.NO_FOLDER
    assert p.resolve("s", None, folder="legacy")["label"] == "legacy"


def test_session_that_leaves_bot_folder_stays_with_bot(home, tmp_path):
    d = add_bot(home, "bot-1", BOT_A, "helper")
    sessions = tmp_path / "sessions.jsonl"
    write_sessions(sessions, [{"ts": 1, "session_id": S_BOT, "label": "main", "cwd": str(d)},
                              {"ts": 9, "session_id": S_BOT, "label": "main", "cwd": "/elsewhere"},
                              {"ts": 1, "session_id": "home-one", "label": "main", "cwd": str(home)}])
    p = make(home, sessions=sessions)
    assert p.resolve(S_BOT, "/srv/other")["label"] == "helper"
    assert p.resolve("home-one", str(home / "a" / "b"))["label"] == "a/b"     # 홈에서 연 세션은 메시지마다의 폴더


def test_worker_and_headless_child_reach_the_bot(home, tmp_path):
    d = add_bot(home, "bot-1", BOT_A, "helper")
    ws = home / "orca" / "workspaces" / "shop" / "otter"
    sessions = tmp_path / "sessions.jsonl"
    write_sessions(sessions, [{"ts": 1, "session_id": S_BOT, "label": "main", "cwd": str(d)},
                              {"ts": 1, "session_id": S_WORK, "label": "main", "cwd": str(ws)}])
    orca_dbs(home, {O_BOT: [S_BOT], O_WORK: [S_WORK]}, [(O_WORK, O_BOT), (O_BOT, O_BOT)])
    p = make(home, sessions=sessions)
    work = p.resolve(S_WORK, str(ws))
    assert (work["label"], work["via"]) == ("shop / otter", "helper")
    # Claude 임시 폴더 경로에 든 세션 id 로 띄운 세션을 찾는다
    tmp = "/private/tmp/claude-501/-home-x/%s/scratchpad/run"
    assert p.resolve(S_CHILD, tmp % S_BOT)["label"] == "helper, " + pj.HEADLESS
    child = p.resolve(S_CHILD, tmp % S_WORK)
    assert (child["label"], child["via"]) == ("shop / otter, " + pj.HEADLESS, "helper")
    assert p.resolve(S_CHILD, "/tmp/x")["label"] == pj.TEMP_LABEL
    # 서로 부모인 기록이 있어도 끝난다
    p.db.session_links_put([(S_BOT, S_WORK, "orca"), (S_WORK, S_BOT, "orca")])
    p.reload()
    assert p.resolve(S_CHILD, "/tmp/x", parent=S_WORK)["via"] == "helper"


def test_child_of_a_reused_bot_folder_belongs_to_the_bot_of_that_time(home):
    """폴더 주인이 바뀌어도 묻는 순서와 상관없이 그 시각의 봇이 답이다."""
    d = add_bot(home, "bot-1", BOT_A, "first")
    p = make(home)
    p.db.add_entries([("m:r", "2026-01-01", "m", 1, 1, 0, 0, 0, 0.1, 100, S_BOT, "p", str(d))])
    p.db.conn.execute("UPDATE project_bots SET seen = 1000")
    add_bot(home, "bot-1", BOT_B, "second")
    p.refresh()
    asked = {at: p.resolve(S_CHILD, "/srv/x", at=at, parent=S_BOT)["via"] for at in (5000, 500, 6000, 1000, 1001)}
    assert asked == {5000: "second", 500: "first (지워짐)", 6000: "second", 1000: "first (지워짐)", 1001: "second"}
    assert p.era(500) == p.era(1000) != p.era(1001) == p.era(None)


def test_coordinator_id_in_brief_links_worker_when_dispatch_is_gone(home, tmp_path):
    d = add_bot(home, "bot-1", BOT_A, "helper")
    brief = {"type": "user", "sessionId": S_WORK, "message": {
        "content": "Your coordinator's Orca session ID is: orca_session_id:%s\nsecret body" % O_BOT}}
    f = tmp_path / "w.jsonl"
    make_jsonl(f, [brief, entry("2026-09-16T01:00:00Z", "m", sessionId=S_WORK, cwd="/x/y")])
    meta: dict = {}
    assert len(srv.parse_claude_jsonl(f, [], meta)) == 1
    db = srv.DashDB()
    db.add_session_meta(meta)
    assert db.session_parents() == {S_WORK: "orca:" + O_BOT}
    sessions = tmp_path / "sessions.jsonl"
    write_sessions(sessions, [{"ts": 1, "session_id": S_BOT, "label": "main", "cwd": str(d)}])
    orca_dbs(home, {O_BOT: [S_BOT]}, [])
    p = make(home, db, sessions=sessions)
    assert db.session_parents() == {S_WORK: S_BOT}
    assert p.resolve(S_WORK, "/x/y")["via"] == "helper"
    db.add_session_meta(meta)                           # 다시 스캔해도 찾은 값을 되돌리지 않는다
    assert db.session_parents() == {S_WORK: S_BOT}
    stored = [json.dumps(r) for t in ("session_meta", "session_links") for r in db.conn.execute("SELECT * FROM " + t)]
    assert stored and not [r for r in stored if "secret" in r]


@pytest.mark.parametrize("broken", ["absent", "garbage", "other-schema"])
def test_without_usable_orca_names_come_from_paths(home, broken):
    if broken == "absent":
        p = make(home / "no-orca-here")
    else:
        add_bot(home, "bot-1", BOT_A, "helper")
        for name in ("orca-usage-worktree-history.json", "orchestration.db", "agent-session-domain.db"):
            f = home / ".orca" / name
            if broken == "garbage" or name.endswith("json"):
                f.write_text("[]" if broken == "other-schema" else "not json", encoding="utf-8")
            else:
                sqlite3.connect(f).execute("CREATE TABLE x (y)").connection.close()
        p = make(home)
        assert p.resolve("s", str(home / ".orca/bots/bot-1"))["label"] == "helper"
    assert p.resolve("s", p.home + "/orca/workspaces/shop/otter")["label"] == "shop / otter"
    assert p.resolve("s", p.home + "/x/y")["label"] == "x/y"


def test_distinct_labels_adds_parent_only_when_ambiguous():
    rows = [{"project": "app", "key": "dir:/a/app", "hint": "~/a"}, {"project": "app", "key": "dir:/b/app", "hint": "~/b"},
            {"project": "solo", "key": "dir:/a/solo", "hint": "~/a"}]
    pj.distinct_labels(rows)
    assert [r["project"] for r in rows] == ["app (a)", "app (b)", "solo"]


@pytest.mark.parametrize("hints, marks", [
    (["/srv/acme/team-a/code", "/srv/acme/team-b/code", "/mnt/old/code"], ["team-a", "team-b", "old"]),
    (["~/team/code", "/srv/team/code"], ["~", "srv"]),
    (["/a/x", "/a/y", "/b/x"], ["x #1", "y", "x #3"]),
    (["/a/code", "/x/a/code"], ["#1", "x"]),
    (["", None], ["#1", "#2"]),
])
def test_distinct_labels_adds_one_folder_name_and_never_a_path(hints, marks):
    rows = [{"project": "api", "key": "k%d" % i, "hint": h} for i, h in enumerate(hints)]
    rows.append(dict(rows[0]))                                   # 같은 키의 두 줄은 같은 이름
    pj.distinct_labels(rows)
    names = [r["project"] for r in rows]
    assert names == ["api (%s)" % m for m in marks + marks[:1]]
    assert len(set(names)) == len(hints) and "/" not in "".join(names)


@pytest.mark.parametrize("cwd", ["//", "//example", "//example/deep", "/"])
def test_double_slash_path_does_not_hang(home, cwd):
    assert make(home).place(cwd)["kind"] == "dir"


@pytest.mark.parametrize("chain", [1, "x", {"handle": 1}, [1], [{"handle": 1}], [{"handle": {"sessionId": 1}}], None, "[" * 200000 + "]" * 200000])
def test_odd_orca_record_is_skipped_and_the_rest_is_read(home, chain):
    orca_dbs(home, {O_BOT: [S_BOT], O_WORK: [S_WORK]}, [(O_WORK, O_BOT)])
    with sqlite3.connect(home / ".orca/agent-session-domain.db") as c:
        assert c.execute("INSERT INTO agent_session_records (session_id, record_json) VALUES ('odd', ?)",
                         (json.dumps({"providerHandleChain": chain}),)).rowcount == 1
    assert make(home).db.session_parents() == {S_WORK: S_BOT}


def old_schema_db(path: Path, rows: list[tuple]) -> None:
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE tokens_entries (uniq TEXT PRIMARY KEY, date TEXT NOT NULL, model TEXT NOT NULL, input INTEGER,"
              " output INTEGER, cache_5m INTEGER, cache_1h INTEGER, cache_read INTEGER, cost REAL, at INTEGER,"
              " session TEXT, project TEXT, rid TEXT)")
    c.executemany("INSERT INTO tokens_entries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit(); c.close()


def test_rescan_fills_full_path_and_keeps_totals(tmp_path, pricing):
    t = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "a" / "s1.jsonl", [
        entry(iso(t), "claude-known-1", mid="a", rid="1", sessionId="s1", cwd="/w/shop/src"),
        entry(iso(t), "claude-known-1", mid="b", rid="2", sessionId="s-copy", cwd="/w/copied")])
    path = tmp_path / "old.sqlite3"
    cost = (100 * 3.0 + 50 * 15.0) / 1e6
    old_schema_db(path, [
        ("a:1", "2026-09-16", "claude-known-1", 100, 50, 0, 0, 0, cost, t, "s1", "src", "1"),
        ("b:2", "2026-09-16", "claude-known-1", 100, 50, 0, 0, 0, cost, t, "s2", "orig", "2"),    # 다른 세션이 원본
        ("c:3", "2026-09-16", "claude-known-1", 100, 50, 0, 0, 0, cost, t, "s3", "gone", "3")])   # 로그가 지워짐
    db = srv.DashDB(path)
    total = "SELECT COUNT(*), SUM(input), SUM(output), ROUND(SUM(cost), 9) FROM tokens_entries"
    before = db.conn.execute(total).fetchone()
    assert before[0] == 3
    scanner = srv.TokenScanner(db, root)
    scanner.kick(force=True)
    wait_scan(scanner)
    assert scanner.error is None
    assert db.conn.execute(total).fetchone() == before
    assert db.conn.execute("SELECT uniq, session, project, cwd FROM tokens_entries ORDER BY uniq").fetchall() == [
        ("a:1", "s1", "src", "/w/shop/src"), ("b:2", "s2", "orig", None), ("c:3", "s3", "gone", None)]


def test_account_projects_show_names_and_keep_totals(client, app, home, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    d = add_bot(home, "bot-1", BOT_A, "helper")
    ws = home / "orca" / "workspaces"
    (home / ".orca" / "orca-usage-worktree-history.json").write_text(json.dumps(
        {"worktrees": [["r::" + str(ws / "shop" / "otter"), "Fix checkout"]]}), encoding="utf-8")
    orca_dbs(home, {O_BOT: [S_BOT], O_WORK: [S_WORK]}, [(O_WORK, O_BOT)])
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "x.jsonl", [
        entry(iso(t0 + 1), "claude-known-1", mid="a", rid="1", sessionId=S_BOT, cwd=str(d)),
        entry(iso(t0 + 2), "claude-known-1", mid="b", rid="2", sessionId=S_WORK, cwd=str(ws / "shop" / "otter")),
        entry(iso(t0 + 3), "claude-known-1", mid="c", rid="3", sessionId=S_WORK, cwd=str(ws / "shop" / "otter" / "src")),
        entry(iso(t0 + 4), "claude-known-1", mid="d", rid="4", sessionId=S_CHILD, cwd=str(ws / "blog" / "otter"))])
    sessions = tmp_path / "s.jsonl"
    write_sessions(sessions, [{"ts": t0, "session_id": s, "label": "main"} for s in (S_BOT, S_WORK, S_CHILD)])
    app.sessions_file = sessions
    app.projects = pj.Projects(app.db, home=home, orca_dir=home / ".orca", sessions_file=sessions)
    app.scanner = srv.TokenScanner(app.db, root, projects=app.projects)
    app.scanner.kick(force=True)
    wait_scan(app.scanner)
    assert app.scanner.error is None
    app.db.proxy_add([srv.proxy_row({"ts": t0 + 5, "label": "main", "device": "pc", "rid": "9", "client": "cc:sdk-cli",
                                     "model": "claude-known-1", "in": 100, "out": 50, "status": 200})])
    code, body = client.get("/api/account?label=main&days=7")
    assert code == 200
    rows = {p["project"]: p for p in body["projects"]}
    assert {k: v["requests"] for k, v in rows.items()} == {
        "helper": 1, "shop / otter": 2, "blog / otter": 1, pj.NO_LOG + " · Claude CLI -p": 1}
    assert rows["shop / otter"]["task"] == "Fix checkout" and rows["shop / otter"]["bots"] == ["helper"]
    assert sum(p["cost"] for p in body["projects"]) == pytest.approx(body["summary"]["cost"]) and body["summary"]["cost"] > 0
    assert str(home) not in json.dumps(body, ensure_ascii=False)           # 전체 경로는 응답에 없다
    ses = {s["session"]: s for s in body["sessions"]}
    assert (ses[S_WORK]["project"], ses[S_WORK]["task"], ses[S_WORK]["bot"]) == ("shop / otter", "Fix checkout", "helper")


def test_projects_table_escapes_and_folds(tmp_path):
    rows = [{"project": "p%d" % i, "cost": 100.0 - i, "task": None, "bots": []} for i in range(10)]
    rows[0].update(project="<b>x", task="<i>t", bots=["helper"])
    out = run_mode(tmp_path, {"projects": rows}, "projects")
    assert "&lt;b&gt;x" in out["short"] and "&lt;i&gt;t · 띄운 봇 helper" in out["short"] and "<b>x" not in out["short"]
    assert "p7" in out["short"] and "p8" not in out["short"] and "나머지 2개 펼치기" in out["short"]
    assert "p9" in out["all"] and "접기" in out["all"]


def test_failed_orca_reader_is_logged_and_the_others_still_run(home, monkeypatch, caplog):
    add_bot(home, "bot-1", BOT_A, "helper")
    orca_dbs(home, {O_BOT: [S_BOT], O_WORK: [S_WORK]}, [(O_WORK, O_BOT)])
    monkeypatch.setattr(pj.Projects, "_read_worktrees", lambda self: 1 / 0)
    p = make(home)
    assert p.db.session_parents() == {S_WORK: S_BOT} and p.place(str(home / ".orca/bots/bot-1"))["label"] == "helper"
    assert [r.getMessage() for r in caplog.records] == ["바깥 자료 읽기 실패(<lambda>): ZeroDivisionError"]


def test_old_row_without_path_keeps_its_folder_name(home):
    d = add_bot(home, "bot-1", BOT_A, "helper")
    p = make(home)
    h = p.home
    assert p.resolve("s", None, 1, folder="blog", start=h)["label"] == "blog"
    assert p.resolve("s", None, 1, folder=os.path.basename(h), start=h)["label"] == os.path.basename(h) != "~"
    assert p.resolve("s", None, 1, folder="blog", start=h + "/w/blog")["key"] == "dir:" + h + "/w/blog"
    assert p.resolve("s", None, 1, folder="blog", start=str(d))["label"] == "helper"          # 봇에서 시작했으면 봇 몫
    assert p.resolve("s", h + "/w/x", 1, folder="blog", start=h)["label"] == "w/x"            # 경로를 알면 경로


@pytest.mark.parametrize("given", [".orca", "sub/../.orca", "../home/.orca", "../link/../.orca"])
def test_relative_orca_dir(home, monkeypatch, given):
    (home / "sub").mkdir()
    (home.parent / "link").symlink_to(home / "sub")
    d = add_bot(home, "bot-1", BOT_A, "helper")
    orca_dbs(home, {O_BOT: [S_BOT], O_WORK: [S_WORK]}, [(O_WORK, O_BOT)])
    monkeypatch.chdir(home)
    p = pj.Projects(srv.DashDB(), home=home, orca_dir=given)
    p.refresh()
    assert p.place(str(d))["label"] == "helper" and p.db.session_parents() == {S_WORK: S_BOT}


# ---------------------------------------------------------------- 대화 기록에 없는 프록시 요청

def px_line(rid: str, at: int, **kw) -> dict:
    return {"ts": at, "label": "main", "device": "mac", "status": 200, "dur_ms": 900, "mode": "swap", "path": "/v1/messages",
            "rid": rid, "model": "claude-known-1", "in": 100, "out": 50, "client": "cc:sdk-cli", **kw}


def write_lines(path: Path, lines: list[dict]) -> Path:
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lines), encoding="utf-8")
    return path


def src_line(rid: str, source: str, name: str, grade: str, bot=None, bot_grade=None, **kw) -> dict:
    return {"key": "r:" + rid, "source": source, "source_name": name, "grade": grade, "bot": bot, "bot_grade": bot_grade, **kw}


def test_requests_without_transcript_reach_session_bot_or_source(client, app, home, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    d = add_bot(home, "bot-1", BOT_A, "helper")
    root = tmp_path / "projects"
    make_jsonl(root / "a.jsonl", [entry(iso(t0), "claude-known-1", mid="a", rid="1", sessionId=S_BOT, cwd=str(d))])
    sessions = tmp_path / "sessions.jsonl"
    write_sessions(sessions, [{"ts": t0, "session_id": S_BOT, "label": "main", "cwd": str(d)}])
    log = write_lines(tmp_path / "px.jsonl", [
        px_line("aux", t0 + 1, sid=S_BOT, client="cc:orca"),                  # 봇 세션의 보조 호출
        px_line("kid1", t0 + 2, sid=S_CHILD, parent=S_BOT),                   # 봇이 띄운, 기록 없는 claude -p
        px_line("kid2", t0 + 3, sid=S_WORK, parent=S_CHILD),                  # 그 자식이 다시 띄운 것
        px_line("old1", t0 + 4), px_line("old2", t0 + 5), px_line("old3", t0 + 6), px_line("both", t0 + 7, sid=S_BOT),
        px_line("bare", t0 + 8, client="cc-compat"), px_line("lost", t0 + 9, sid=S_CHILD[:-1] + "9")])
    table = tmp_path / "sources" / "2026-01-01" / "attribution.jsonl"
    table.parent.mkdir(parents=True)
    write_lines(table, [src_line("old1", "eval", "answer check", "실측", "helper", "추정", session="secret-x"),
                        src_line("old2", "eval", "answer check", "추정", "helper", "추정"),
                        src_line("old3", "tidy", "notes", "실측"), src_line("both", "eval", "answer check", "추정"),
                        src_line("not-here", "eval", "answer check", "실측"),
                        src_line("bad1", "eval", "x", "확실"), src_line("bad2", "Bad Source!", "x", "실측"), {"key": 1}])
    before = table.read_bytes()
    app.projects = make(home, app.db, sessions=sessions)
    app.projects.sources_dir = tmp_path / "sources"
    app.sessions_file, app.proxy_log = sessions, log
    app.scanner = srv.TokenScanner(app.db, root, projects=app.projects)
    app.scanner.kick(force=True)
    wait_scan(app.scanner)
    assert app.scanner.error is None and app.db.conn.execute("SELECT COUNT(*) FROM request_sources").fetchone() == (5,)
    app._proxy_tick()
    st, body = client.get("/api/account?label=main&days=7")
    assert st == 200
    rows = {p["project"]: p for p in body["projects"]}
    assert {k: (v["requests"], {g: round(c, 9) for g, c in v["grades"].items()}) for k, v in rows.items()} == {
        "helper": (3, {}), "helper, " + pj.HEADLESS: (2, {}),
        "answer check": (2, {"실측": ONE, "추정": ONE}), "notes": (1, {"실측": ONE}),
        pj.NO_LOG + " · Claude 호환(gjc 등)": (1, {"모름": ONE}), pj.NO_LOG + " · Claude CLI -p": (1, {"모름": ONE})}
    # 출처가 실측이어도 봇의 등급은 추정으로 따로 간다
    assert [(c["bot"], c["grade"]) for c in rows["answer check"]["callers"]] == [("helper", "추정")]
    assert body["summary"]["cost"] == pytest.approx(10 * ONE) == sum(p["cost"] for p in body["projects"])
    assert body["summary"]["requests"] == 10 == sum(p["requests"] for p in body["projects"])
    ses = {s["session"]: s for s in body["sessions"]}
    assert ses[S_BOT]["requests"] == 3 and S_CHILD not in ses                 # 짧은 호출은 줄을 늘리지 않는다
    st, one = client.get("/api/account?label=main&days=7&session=" + S_BOT)
    assert [r["at"] for r in one["requests"]] == [t0, t0 + 1, t0 + 7]         # 세션 표의 요청 수와 같다
    text = json.dumps(body, ensure_ascii=False)
    assert str(home) not in text and "secret-x" not in text and S_CHILD not in text
    assert table.read_bytes() == before and sorted(p.name for p in table.parent.iterdir()) == ["attribution.jsonl"]


ONE = round((100 * 3.0 + 50 * 15.0) / 1e6, 9)


def test_source_table_is_read_once_replaced_when_changed_and_kept_when_gone(home, tmp_path, monkeypatch):
    f = tmp_path / "s" / "one" / "attribution.jsonl"
    f.parent.mkdir(parents=True)
    write_lines(f, [src_line("a", "eval", "check", "실측"), src_line("b", "eval", "check", "추정")])
    p = pj.Projects(srv.DashDB(), home=home, sources_dir=tmp_path / "s")
    stored = lambda: p.db.conn.execute("SELECT uniq, grade FROM request_sources ORDER BY uniq").fetchall()
    p.refresh()
    assert stored() == [("r:a", "실측"), ("r:b", "추정")]
    calls = []
    real = p.db.request_sources_put
    monkeypatch.setattr(p.db, "request_sources_put", lambda *a: (calls.append(a), real(*a)))
    p.refresh()
    assert calls == []                                                        # 안 바뀐 파일은 다시 읽지 않는다
    write_lines(f, [src_line("b", "eval", "check", "실측"), src_line("cc", "eval", "check", "모름")])
    p.refresh()
    assert len(calls) == 1 and stored() == [("r:b", "실측"), ("r:cc", "모름")]
    f.unlink()
    p.refresh()
    assert stored() == [("r:b", "실측"), ("r:cc", "모름")]


def test_old_log_lines_and_old_db_still_work(tmp_path):
    """다른 기기의 옛 프록시는 sid·parent 없이 적는다. 옛 DB 는 칸을 더하고 로그를 다시 읽어 채운다."""
    old = [px_line("x1", 100), px_line("x2", 101, dur_ms=None, client=None, device="pc-1")]
    for line in old:
        assert srv.proxy_row(line)[-2:] == (None, None)
    path = tmp_path / "db.sqlite3"
    db = srv.DashDB(path)
    # x0: 새 프록시가 적었지만 옛 대시보드가 sid·parent 를 버리고 적재한 줄
    log = write_lines(tmp_path / "px.jsonl", old + [px_line("x0", 99, sid=S_WORK, parent=S_BOT)])
    assert srv.proxy_ingest(db, log) == 3
    db.close()
    raw = sqlite3.connect(path)            # 옛 판이 남긴 DB 를 흉내 낸다 - 열려 있는 DashDB 의 변경 추적과 겹치지 않게 따로 연다
    with raw:
        for col in ("sid", "parent"):
            raw.execute("ALTER TABLE proxy_requests DROP COLUMN " + col)
        raw.execute("DELETE FROM session_links")
    raw.close()
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(px_line("x3", 102, sid=S_CHILD, parent=S_BOT)) + "\n")
        fh.write(json.dumps(px_line("x4", 103, sid="../etc", parent=5)) + "\n")
    db = srv.DashDB(path)
    srv.proxy_ingest(db, log)
    assert db.conn.execute("SELECT rid, device, sid, parent FROM proxy_requests ORDER BY rid").fetchall() == [
        ("x0", "mac", S_WORK, S_BOT), ("x1", "mac", None, None), ("x2", "pc-1", None, None), ("x3", "mac", S_CHILD, S_BOT), ("x4", "mac", None, None)]
    assert db.session_parents() == {S_WORK: S_BOT, S_CHILD: S_BOT}


def test_dispatch_record_wins_over_proxy_parent():
    db = srv.DashDB()
    db.session_links_put([(S_WORK, S_BOT, "orca"), (S_CHILD, "orca:" + O_BOT, "prompt")])
    db.links_changed = False
    db.session_links_put([(S_WORK, S_CHILD, "proxy"), (S_WORK, S_BOT, "orca")])
    assert db.session_parents()[S_WORK] == S_BOT and not db.links_changed     # 같은 값이면 이름 캐시를 비우지 않는다
    db.session_links_put([(S_CHILD, S_BOT, "proxy")])
    assert db.session_parents()[S_CHILD] == S_BOT and db.links_changed
    db.session_links_put([(S_CHILD, S_BOT, "orca")])                          # 부모가 같아도 근거는 파견 기록으로 오른다
    db.session_links_put([(S_CHILD, S_WORK, "proxy")])
    assert db.session_parents()[S_CHILD] == S_BOT


def test_projects_table_shows_source_grade_and_bot_grade_apart(tmp_path):
    rows = [{"project": "answer check", "cost": 5.0, "bots": [], "grades": {"추정": 2.0, "실측": 3.0},
             "callers": [{"bot": "helper", "grade": "추정", "cost": 5.0}]},
            {"project": "notes", "cost": 1.0, "bots": [], "grades": {"실측": 1.0},
             "callers": [{"bot": b, "grade": g, "cost": 1.0} for b, g in
                         (("a", "실측"), ("b", "실측"), ("b", "추정"), ("c", "모름"), ("d", "실측"))]},
            {"project": "x", "cost": 4.0, "bots": [], "grades": {"모름": 4.0}, "callers": []},
            {"project": "plain", "cost": 9.0, "bots": [], "grades": {}, "callers": []}]
    out = run_mode(tmp_path, {"projects": rows}, "projects")["all"]
    assert "대화 기록에 없는 요청 $10.00의 출처: 실측 $4.00 · 추정 $2.00 · 모름 $4.00" in out
    assert "실측 $3.00 · 추정 $2.00 · 부른 봇 helper(추정)" in out
    assert "실측 $1.00 · 부른 봇 a, b(일부 추정), c(모름) 외 1" in out
    assert "대화 기록에 없는 요청" not in run_mode(tmp_path, {"projects": rows[3:]}, "projects")["all"]
