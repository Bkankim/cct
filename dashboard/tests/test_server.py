"""WP2 서버 테스트.

전부 FakeCct(픽스처) 경로로만 돈다. 실제 cct 호출·실계정 프로브는 0회다.
실행: cd ~/cct && uv run --with pytest pytest dashboard/tests -q
"""

from __future__ import annotations

import datetime
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
SERVER_PY = HERE.parent / "server.py"

_spec = importlib.util.spec_from_file_location("cct_dash_server", SERVER_PY)
srv = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(srv)

WRITE = {"X-CCT-Write": "1"}
FAKE_TOKEN = "sk-ant-oat01-FIXTUREONLY-0123456789abcdef"   # 픽스처용 가짜 값


class Client:
    def __init__(self, base: str):
        self.base = base

    def req(self, method: str, path: str, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:
                raw = resp.read().decode("utf-8")
                if not raw:
                    return resp.status, {}
                try:
                    return resp.status, json.loads(raw)
                except ValueError:
                    return resp.status, {"raw": raw}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"raw": raw}

    def get(self, path, headers=None):
        return self.req("GET", path, None, headers)

    def post(self, path, body=None, headers=None):
        return self.req("POST", path, body if body is not None else {}, headers)


@pytest.fixture(autouse=True)
def fresh_price_memo():
    """단가표를 바꿔 끼우는 시험이 있어 앞 시험의 메모가 남지 않게 한다."""
    srv.price_match.cache_clear()
    yield
    srv.price_match.cache_clear()


@pytest.fixture()
def app(tmp_path):
    cct = srv.FakeCct(FIXTURES, delay=0.0)
    state = srv.State(tmp_path / "cct-dash-state.json")
    application = srv.App(
        cct=cct,
        state=state,
        web_dir=tmp_path / "web",
        live_file=FIXTURES / "orca-usage-cache.json",
        bind="127.0.0.1",
        port=0,
        auto_tick=0.01,
    )
    application.fake_cct = cct
    yield application
    application.close()


@pytest.fixture()
def client(app):
    httpd = srv.make_server("127.0.0.1", 0, app)
    # poll_interval 기본값 0.5초는 teardown 마다 그대로 대기시간이 된다.
    thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield Client("http://127.0.0.1:%d" % app.port)
    finally:
        httpd.shutdown()
        httpd.server_close()


def used_cmds(app) -> list[str]:
    return [c["args"][0] for c in app.fake_cct.calls]


def calls_of(app, name: str) -> list[dict]:
    """쓰기 뒤에는 상태 재조립용 ls 가 뒤따르므로 이름으로 골라낸다."""
    return [c for c in app.fake_cct.calls if c["args"] and c["args"][0] == name]



def wait_state(client, done):
    """갱신은 시작만 하고 돌아온다 - 완료는 state 폴링으로 본다(화면과 같은 방식)."""
    for _ in range(200):
        code, body = client.get("/api/state")
        assert code == 200
        if done(body):
            return body
        time.sleep(0.02)
    pytest.fail("갱신이 끝나지 않았다")


def refresh_and_wait(client, body):
    code, out = client.post("/api/refresh", body)
    if code == 200:
        out = {**out, "state": wait_state(client, lambda st: not st["refreshing"])}
    return code, out


def prov_refresh_and_wait(client, body):
    code, out = client.post("/api/providers/refresh", body)
    if code == 200:
        out = {**out, "state": wait_state(
            client, lambda st: not any(x.get("refreshing") for x in st["providers"]))}
    return code, out


# ---------------------------------------------------------------- 파서

def test_parse_status():
    text = (
        "wallet: /Users/x/.claude/tokens.env\nmode: 600\naccounts: 7\n"
        "active: main\ndefault: main\nsticky: enabled\n"
        "claude: /Users/x/.local/bin/claude\nclaude-version: 2.1.270\n"
    )
    out = srv.parse_status(text)
    assert out["accounts"] == 7
    assert out["active"] == "main"
    assert out["claude_version"] == "2.1.270"
    assert out["mode"] == "600"


def test_parse_doctor():
    text = "PASS wallet: mode 600\nWARN lock: live mutation in progress\nFAIL active: unresolved label\n"
    items = srv.parse_doctor(text)
    assert [i["lv"] for i in items] == ["PASS", "WARN", "FAIL"]
    assert items[1]["msg"] == "lock: live mutation in progress"


def test_parse_ls_variants():
    text = (
        "  cct main   ← 활성\n"
        "  cct alt4\n"
        "  cct spare   (비어있음)\n"
        "  cct empty_active   (비어있음)   ← 활성\n"
        "  \x1b[31mcct colored\x1b[0m\n"
        "쓰레기 줄\n"
    )
    entries = srv.parse_ls(text)
    assert [e["label"] for e in entries] == ["main", "alt4", "spare", "empty_active", "colored"]
    assert entries[0]["active"] is True and entries[0]["has_token"] is True
    assert entries[2]["has_token"] is False and entries[2]["active"] is False
    assert entries[3]["has_token"] is False and entries[3]["active"] is True


def test_parse_usage_line_ok_and_error():
    line = '{"label":"main","state":"ok","org":"org_9f2a","now":1,"probe":null,"windows":null}'
    assert srv.parse_usage_line(line, "main")["state"] == "ok"
    assert srv.parse_usage_line("구독 사용량 안내\n", "main")["state"] == "parse_error"
    assert srv.parse_usage_line("", "main")["state"] == "parse_error"
    assert srv.parse_usage_line("[1,2]", "main")["state"] == "parse_error"
    assert srv.parse_usage_line('{"label":"main"}', "main")["windows"] is None


def test_mask():
    text = "before " + FAKE_TOKEN + " after"
    masked = srv.mask(text)
    assert FAKE_TOKEN not in masked
    assert "sk-ant-***" in masked
    assert masked.startswith("before ") and masked.endswith(" after")


def test_resolve_static_blocks_traversal(tmp_path):
    base = tmp_path / "web"
    base.mkdir()
    (base / "index.html").write_text("ok", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    assert srv.resolve_static(base, "/")[0] == (base / "index.html").resolve()
    assert srv.resolve_static(base, "/../secret.txt")[1] == "forbidden"
    assert srv.resolve_static(base, "/a/../../secret.txt")[1] == "forbidden"
    assert srv.resolve_static(base, "/none.css")[1] == "not_found"


# ---------------------------------------------------------------- 상태 파일

def test_state_file_mode_600_and_reload(tmp_path):
    path = tmp_path / "state.json"
    state = srv.State(path)
    state.set_check("main", "valid")
    state.bump_usage(2, 1)
    state.log_add("cct usage --json main", 0, 4180)
    state.save()
    assert (path.stat().st_mode & 0o777) == 0o600
    again = srv.State(path)
    assert again.account("main")["check"]["result"] == "valid"
    assert again.budget_view(30, None)["usage_probes"] == 2
    assert again.budget_view(30, None)["est_tokens"] == 2 * 33 + 11
    assert again.log_view()[0]["cmd"] == "cct usage --json main"


def test_state_rejects_below_floor_auto_min_on_load(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"settings": {"auto_min": 5}}), encoding="utf-8")
    assert srv.State(path).auto_min() == srv.DEFAULT_AUTO_MIN


# ---------------------------------------------------------------- /api/state

def test_api_state_schema(client, app):
    code, body = client.get("/api/state")
    assert code == 200
    assert sorted(body) == ["accounts", "alerts", "budget", "degraded", "doctor", "live", "log",
                            "providers", "refresh_failed", "refresh_started_at", "refreshed_at",
                            "refreshing", "refreshing_labels", "seq", "server", "settings", "status"]
    assert sorted(body["settings"]) == ["alert_crit", "alert_warn", "auto_min", "card_order", "hidden", "notify",
                                       "plan_usd", "show_titles"]
    assert body["settings"]["alert_warn"] == 65
    assert body["settings"]["alert_crit"] == 90
    assert body["settings"]["notify"] == "crit"
    assert sorted(body["alerts"]) == ["active", "events"]
    assert body["alerts"]["active"] == [] and body["alerts"]["events"] == []
    assert sorted(body["server"]) == ["bind", "boot", "cct_path", "fake", "started_at", "version"]
    assert body["server"]["fake"] is True
    assert sorted(body["status"]) == ["accounts", "active", "claude", "claude_version",
                                      "default", "mode", "sticky", "wallet"]
    assert sorted(body["doctor"]) == ["at", "items", "rc"]
    assert body["doctor"]["rc"] == 0
    assert body["doctor"]["items"][1]["msg"] == "structure: 7 account(s), annotations valid"
    assert [a["label"] for a in body["accounts"]] == [
        "main", "alt4", "alt5", "alt2", "alt4b", "team", "spare"]
    first = body["accounts"][0]
    assert sorted(first) == ["active", "check", "default", "has_token", "label", "plan",
                             "usage", "usage_at"]
    assert first["active"] is True and first["default"] is True
    assert body["accounts"][-1]["has_token"] is False
    assert sorted(body["budget"]) == ["auto_min", "check_probes", "day", "est_tokens",
                                      "floor_min", "next_auto_at", "prefetches", "usage_probes"]
    assert body["budget"]["floor_min"] == 15
    assert sorted(body["live"]) == ["at", "context_pct", "cost_usd", "five_hour",
                                    "label_guess", "model", "seven_day", "stale"]
    assert body["refreshing"] is False and body["refreshed_at"] is None
    assert isinstance(body["log"], list)


def test_api_state_does_not_probe(client, app):
    client.get("/api/state")
    client.get("/api/state")
    assert "usage" not in used_cmds(app)
    assert "check" not in used_cmds(app)
    assert app.state.budget_view(30, None)["usage_probes"] == 0


def test_snapshot_cache_limits_cct_calls(client, app):
    for _ in range(3):
        client.get("/api/state")
    # status/doctor/ls 각 1회씩만(5초 캐시)
    assert used_cmds(app).count("status") == 1
    assert used_cmds(app).count("doctor") == 1
    assert used_cmds(app).count("ls") == 1


# ---------------------------------------------------------------- 쓰기 게이트

@pytest.mark.parametrize("path,body", [
    ("/api/add", {"label": "newone", "token": FAKE_TOKEN}),
    ("/api/rm", {"label": "alt5"}),
    ("/api/rename", {"old": "alt5", "new": "alt6"}),
    ("/api/hide", {"label": "alt5", "hidden": True}),
    ("/api/card-order", {"labels": ["alt5"]}),
])
def test_write_gate_403(client, app, path, body):
    code, out = client.post(path, body)
    assert code == 403
    assert out["error"]["code"] == "write_disabled"
    assert used_cmds(app) == []          # cct 호출 자체가 없어야 한다


def test_read_endpoints_need_no_write_header(client):
    assert client.post("/api/use", {"label": "alt4"})[0] == 200
    assert client.post("/api/off")[0] == 200
    assert client.post("/api/settings", {"auto_min": 15})[0] == 200


# ---------------------------------------------------------------- add (토큰 취급)

def test_add_passes_token_only_on_stdin(client, app, tmp_path):
    code, out = client.post("/api/add", {"label": "newone", "token": FAKE_TOKEN}, WRITE)
    assert code == 200
    call = calls_of(app, "add")[-1]
    assert call["args"] == ["add", "newone"]                 # argv 에 토큰 없음
    assert FAKE_TOKEN not in " ".join(call["args"])
    assert call["stdin"] == FAKE_TOKEN + "\n"                # stdin 한 줄
    assert FAKE_TOKEN not in json.dumps(out, ensure_ascii=False)
    assert FAKE_TOKEN not in app.state.path.read_text(encoding="utf-8")
    assert all(FAKE_TOKEN not in entry["cmd"] for entry in out["state"]["log"])
    assert out["state"]["log"][0]["cmd"] == "cct add newone (stdin, 값 미기록)"
    assert "newone" in [a["label"] for a in out["state"]["accounts"]]


def test_add_overwrite_needs_second_stdin_line(client, app):
    code, out = client.post("/api/add", {"label": "main", "token": FAKE_TOKEN}, WRITE)
    assert code == 409 and out["error"]["code"] == "cct_failed"
    assert calls_of(app, "add")[-1]["stdin"] == FAKE_TOKEN + "\n"

    code, out = client.post("/api/add",
                            {"label": "main", "token": FAKE_TOKEN, "overwrite": True}, WRITE)
    assert code == 200
    assert calls_of(app, "add")[-1]["stdin"] == FAKE_TOKEN + "\ny\n"


def test_add_rejects_bad_label_and_empty_token(client):
    assert client.post("/api/add", {"label": "UPPER", "token": FAKE_TOKEN}, WRITE)[1]["error"]["code"] == "bad_label"
    assert client.post("/api/add", {"label": "usage", "token": FAKE_TOKEN}, WRITE)[1]["error"]["code"] == "bad_label"
    assert client.post("/api/add", {"label": "ok1", "token": ""}, WRITE)[1]["error"]["code"] == "bad_request"


# ---------------------------------------------------------------- 프로브

def test_refresh_single_then_too_soon(client, app):
    code, out = refresh_and_wait(client, {"label": "main"})
    assert code == 200
    assert out["started"] is True and out["targets"] == ["main"]
    account = [a for a in out["state"]["accounts"] if a["label"] == "main"][0]
    assert account["usage"]["state"] == "ok"
    assert account["usage"]["windows"]["7d_oi"]["utilization"] == 0.71
    assert account["usage_at"] is not None
    assert out["state"]["budget"]["usage_probes"] == 1
    assert out["state"]["budget"]["est_tokens"] == 33

    code, out = refresh_and_wait(client, {"label": "main"})
    assert code == 429 and out["error"]["code"] == "too_soon"


def test_refresh_all_counts_budget_and_fallback(client, app):
    code, out = refresh_and_wait(client, {"all": True})
    assert code == 200
    assert sorted(out["targets"]) == ["alt2", "alt4", "alt4b", "alt5", "main", "team"]
    budget = out["state"]["budget"]
    assert budget["usage_probes"] == 6                 # spare 는 토큰이 없어 제외
    assert budget["est_tokens"] == 6 * 33 + 2 * 11   # alt4·team 폴백
    states = {a["label"]: (a["usage"] or {}).get("state") for a in out["state"]["accounts"]}
    assert states["team"] == "no_response"
    assert states["spare"] is None
    assert states["alt2"] == "ok"


def test_refresh_rebases_reset_to_future(client):
    _, out = refresh_and_wait(client, {"label": "main"})
    account = [a for a in out["state"]["accounts"] if a["label"] == "main"][0]
    assert account["usage"]["windows"]["5h"]["reset"] > time.time()


def test_refresh_unknown_and_no_token(client):
    code, out = refresh_and_wait(client, {"label": "nope"})
    assert code == 404 and out["error"]["code"] == "unknown_label"
    code, out = refresh_and_wait(client, {"label": "spare"})
    assert code == 409 and out["error"]["code"] == "no_token"


def test_check_endpoint(client, app):
    app.fake_cct.usage_lines["team"].update(state="token_invalid")      # 401 을 받은 cct usage --json 의 답
    code, out = client.post("/api/check", {"label": "main"})
    assert code == 200 and out["result"] == "valid"
    assert sorted(out) == ["label", "ok", "result", "state"]
    assert out["state"]["budget"]["check_probes"] == 1 and out["state"]["budget"]["usage_probes"] == 0
    assert out["state"]["budget"]["est_tokens"] == srv.TOK_PER_USAGE
    assert [c["args"] for c in app.fake_cct.calls if "main" in c["args"]] == [["usage", "--json", "main"]]
    assert client.post("/api/check", {"label": "team"})[1]["result"] == "invalid"
    assert client.post("/api/check", {"label": "spare"})[1]["result"] == "missing"
    account = [a for a in client.get("/api/state")[1]["accounts"] if a["label"] == "team"][0]
    assert account["check"]["result"] == "invalid" and account["check"]["at"] > 0
    assert account["usage"] is None                  # 점검은 토큰만 판정한다. 사용률은 "갱신"이 적는다


@pytest.mark.parametrize("denied", ["429", "529", "403", "no_response"])
def test_check_does_not_blame_the_token_without_401(client, app, denied):
    """한도, 과부하, 모델 권한, 끊긴 연결은 토큰 탓이 아니다. 무효도 토큰 없음도 아닌 unknown 이다."""
    app.fake_cct.usage_lines["team"].update(state="no_response", windows=None, probe={"denied": denied, "fallback": True})
    code, out = client.post("/api/check", {"label": "team"})
    assert code == 200 and out["result"] == "unknown"
    assert out["state"]["log"][0]["note"] == "no_response"


def test_check_of_a_limited_account_is_valid(client, app):
    """한도를 다 쓴 계정도 토큰은 유효하다(예전 cct check 는 무효로 답했다)."""
    app.fake_cct.usage_lines["main"]["windows"]["7d"].update(utilization=1.0, status="rejected")
    assert client.post("/api/check", {"label": "main"})[1]["result"] == "valid"


def test_check_with_unreadable_answer_is_unknown(client, app, monkeypatch):
    for r in (srv.CctResult(124, "", "시간 초과 (60초)", 1, "cct usage --json main"), srv.CctResult(0, "not json", "", 1, "x")):
        monkeypatch.setattr(app.cct, "run", lambda *a, r=r, **k: r)
        assert app.cct.check("main")[0] == "unknown"


def test_fp_derives_duplicates(client):
    refresh_and_wait(client, {"all": True})
    code, out = client.post("/api/fp", {"label": "alt4"})
    assert code == 200
    assert out["fp"]["org"] == "org_4c1e"
    assert out["fp"]["dups"] == ["alt4b"]
    assert client.post("/api/fp", {"label": "spare"})[1]["error"]["code"] == "no_usage"


# ---------------------------------------------------------------- 전환·쓰기

def test_use_and_off(client, app):
    code, out = client.post("/api/use", {"label": "alt4"})
    assert code == 200
    assert out["hint"] == "열린 터미널: cct refresh"
    assert out["state"]["status"]["active"] == "alt4"
    assert [a["active"] for a in out["state"]["accounts"] if a["label"] == "alt4"] == [True]
    # sticky 가 꺼진 clean env 로는 use 가 rc 1 이므로 이 호출만 CCT_STICKY=1 을 쓴다.
    assert calls_of(app, "use")[-1]["args"] == ["use", "alt4"]

    code, out = client.post("/api/off")
    assert code == 200
    assert out["state"]["status"]["active"] == "none"
    assert all(a["active"] is False for a in out["state"]["accounts"])


def test_use_without_token_fails(client):
    code, out = client.post("/api/use", {"label": "spare"})
    assert code == 409 and out["error"]["code"] == "cct_failed"
    assert "토큰 없음" in out["error"]["message"]


def test_rm_and_rename(client, app):
    refresh_and_wait(client, {"label": "alt5"})
    code, out = client.post("/api/rm", {"label": "alt5"}, WRITE)
    assert code == 200
    assert "alt5" not in [a["label"] for a in out["state"]["accounts"]]
    assert app.state.account("alt5") == {}          # 캐시된 usage 도 같이 지운다

    code, out = client.post("/api/rename", {"old": "alt4b", "new": "alt4c"}, WRITE)
    assert code == 200
    labels = [a["label"] for a in out["state"]["accounts"]]
    assert "alt4c" in labels and "alt4b" not in labels

    code, out = client.post("/api/rm", {"label": "nope"}, WRITE)
    assert code == 409 and out["error"]["code"] == "cct_failed"


def test_rename_keeps_cached_usage(client, app):
    refresh_and_wait(client, {"label": "main"})
    client.post("/api/rename", {"old": "main", "new": "gv2"}, WRITE)
    assert app.state.account("gv2")["usage"]["label"] == "gv2"
    assert app.state.account("main") == {}


def test_hide_is_view_only_and_persists(client, app):
    code, out = client.post("/api/hide", {"label": "alt5", "hidden": True}, WRITE)
    assert code == 200
    assert out["state"]["settings"]["hidden"] == ["alt5"]
    assert "alt5" in [a["label"] for a in out["state"]["accounts"]]   # 지갑·목록은 그대로
    assert not set(used_cmds(app)) - {"status", "doctor", "ls"}       # 지갑을 바꾸는 cct 호출 0회
    assert srv.State(app.state.path).settings_view()["hidden"] == ["alt5"]

    code, out = client.post("/api/hide", {"label": "alt5", "hidden": "yes"}, WRITE)
    assert code == 400 and out["error"]["code"] == "bad_request"
    code, out = client.post("/api/hide", {"label": "Bad-Label", "hidden": True}, WRITE)
    assert code == 400

    code, out = client.post("/api/hide", {"label": "alt5", "hidden": False}, WRITE)
    assert code == 200 and out["state"]["settings"]["hidden"] == []


def test_hide_follows_rename_and_rm(client, app):
    client.post("/api/hide", {"label": "alt4b", "hidden": True}, WRITE)
    client.post("/api/rename", {"old": "alt4b", "new": "alt4c"}, WRITE)
    assert app.state.settings_view()["hidden"] == ["alt4c"]
    client.post("/api/rm", {"label": "alt4c"}, WRITE)
    assert app.state.settings_view()["hidden"] == []


def test_card_order_saves_view_only(client, app):
    code, out = client.post("/api/card-order", {"labels": ["team", "alt2"]}, WRITE)
    assert code == 200 and out["card_order"] == ["team", "alt2"]
    assert out["state"]["settings"]["card_order"] == ["team", "alt2"]
    assert not set(used_cmds(app)) - {"status", "doctor", "ls"}       # 폴백 순서·지갑은 안 건드린다
    assert srv.State(app.state.path).settings_view()["card_order"] == ["team", "alt2"]

    for bad in ({"labels": "team"}, {"labels": ["team", "team"]}, {"labels": ["Bad-1"]}, {}):
        code, out = client.post("/api/card-order", bad, WRITE)
        assert code == 400 and out["error"]["code"] == "bad_request"

    client.post("/api/rename", {"old": "alt2", "new": "alt2x"}, WRITE)
    assert app.state.settings_view()["card_order"] == ["team", "alt2x"]
    client.post("/api/rm", {"label": "team"}, WRITE)
    assert app.state.settings_view()["card_order"] == ["alt2x"]

    code, out = client.post("/api/card-order", {"reset": True}, WRITE)
    assert code == 200 and out["card_order"] == []


# ---------------------------------------------------------------- 설정·스케줄러

def test_settings_floor(client):
    code, out = client.post("/api/settings", {"auto_min": 5})
    assert code == 400 and out["error"]["code"] == "below_floor"
    code, out = client.post("/api/settings", {"auto_min": -1})
    assert code == 400 and out["error"]["code"] == "bad_request"
    code, out = client.post("/api/settings", {"auto_min": "30"})
    assert code == 400 and out["error"]["code"] == "bad_request"

    code, out = client.post("/api/settings", {"auto_min": 60})
    assert code == 200
    assert out["state"]["budget"]["auto_min"] == 60
    assert out["next_auto_at"] >= time.time() + 60 * 60 - 5

    code, out = client.post("/api/settings", {"auto_min": 0})
    assert code == 200 and out["state"]["budget"]["next_auto_at"] is None


def test_settings_persist_across_restart(client, app, tmp_path):
    client.post("/api/settings", {"auto_min": 15})
    reloaded = srv.State(app.state.path)
    assert reloaded.auto_min() == 15


def test_no_auto_probe_right_after_start(app):
    app.start_scheduler()
    time.sleep(0.25)
    assert used_cmds(app) == []
    assert app.next_auto_at >= app.started_at + srv.FLOOR_MIN * 60


def test_scheduler_fires_only_after_next_auto_at(app):
    app.next_auto_at = int(time.time()) - 1
    app.start_scheduler()
    deadline = time.time() + 5
    while time.time() < deadline and "usage" not in used_cmds(app):
        time.sleep(0.05)
    assert used_cmds(app).count("usage") == 6
    assert app.next_auto_at > time.time()


# ---------------------------------------------------------------- live·정적·오류

def test_live_whitelist(client):
    code, body = client.get("/api/live")
    assert code == 200
    raw = json.dumps(body, ensure_ascii=False)
    for forbidden in ("cwd", "workspace", "transcript_path", "session_id",
                      "scratchpad_dir", "session_name", "not-a-real-path"):
        assert forbidden not in raw
    assert body["model"] == "Opus 5"
    assert body["context_pct"] == 62
    assert body["cost_usd"] == 4.18
    assert body["five_hour"]["used_percentage"] == 6
    assert body["label_guess"] == "main"
    assert body["stale"] is False


def test_live_missing_file_is_empty_object(tmp_path):
    live = srv.read_live(tmp_path / "없는파일.json")
    assert live["at"] is None and live["stale"] is True
    assert live["five_hour"] is None


def test_static_and_errors(client, app, tmp_path):
    code, out = client.get("/")
    assert code == 404 and out["error"]["code"] == "web_missing"
    web = Path(app.web_dir)
    web.mkdir(parents=True, exist_ok=True)
    (web / "index.html").write_text("<!doctype html><title>cct</title>", encoding="utf-8")
    code, _ = client.get("/")
    assert code == 200
    assert client.get("/api/nope")[1]["error"]["code"] == "not_found"
    assert client.post("/api/nope")[1]["error"]["code"] == "not_found"


def test_bad_json_body_does_not_echo_payload(client):
    request = urllib.request.Request(
        client.base + "/api/add", data=(b'{"token": "' + FAKE_TOKEN.encode() + b'"'),
        method="POST", headers={"Content-Type": "application/json", "X-CCT-Write": "1"})
    try:
        urllib.request.urlopen(request, timeout=10)
        raise AssertionError("400 이 와야 한다")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
    assert json.loads(raw)["error"]["code"] == "bad_json"
    assert FAKE_TOKEN not in raw


# ---------------------------------------------------------------- 실경로 계약(프로세스 미실행)

def test_build_env_is_clean(monkeypatch):
    monkeypatch.delenv("CCT_DEFAULT_LABEL", raising=False)
    cct = srv.Cct("/tmp/cct.sh", home="/tmp/fixture-home")
    env = cct.build_env()
    assert sorted(env) == ["CCT_STICKY", "CCT_SWITCH_BY", "HOME", "LC_ALL", "PATH", "TERM"]
    assert env["CCT_STICKY"] == "0" and env["LC_ALL"] == "C" and env["TERM"] == "dumb"
    assert env["PATH"].endswith("/tmp/fixture-home/.local/bin")   # cct status 가 claude 를 찾는 경로
    assert "CCT_STICKY" not in cct.build_env({"CCT_STICKY": None})
    assert cct.build_env({"CCT_STICKY": "1"})["CCT_STICKY"] == "1"


@pytest.mark.parametrize("bind", ["0.0.0.0", "::", ""])
def test_refuses_to_bind_every_interface(bind, capsys, monkeypatch):
    # 바깥 노출은 tailscale serve 가 맡는다. 거부가 사라지면 서버를 띄우지 않고 여기서 멈춘다.
    def started(*_args, **_kwargs):
        raise AssertionError("서버를 띄우려 했다")
    monkeypatch.setattr(srv, "FakeCct", started)
    assert srv.main(["--fake", "--bind", bind, "--port", "0"]) == 2
    assert "0.0.0.0, ::, 빈 주소" in capsys.readouterr().err


def test_base_env_passes_only_default_label(monkeypatch):
    # 기본 라벨이 main 이 아닌 설치에서 doctor 가 늘 "default: unresolved label" 로 실패하지 않게 한다
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR", "CCT_SKIP_PERMS"):
        monkeypatch.setenv(key, "x")
    cct = srv.Cct("/tmp/cct.sh", home="/tmp/fixture-home")
    monkeypatch.setenv("CCT_DEFAULT_LABEL", "alt4")
    env = cct.base_env()
    assert env["CCT_DEFAULT_LABEL"] == "alt4"
    assert sorted(env) == ["CCT_DEFAULT_LABEL", "CCT_STICKY", "CCT_SWITCH_BY", "HOME", "LC_ALL", "PATH", "TERM"]
    monkeypatch.setenv("CCT_DEFAULT_LABEL", "")
    assert "CCT_DEFAULT_LABEL" not in cct.base_env()
    monkeypatch.delenv("CCT_DEFAULT_LABEL")
    assert "CCT_DEFAULT_LABEL" not in cct.base_env()


def test_real_add_uses_zsh_f_and_stdin_only(monkeypatch):
    seen = {}

    class Proc:
        returncode = 0
        stdout = "✓ [main] 등록 완료\n"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["kwargs"] = kwargs
        return Proc()

    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    cct = srv.Cct("/tmp/cct.sh", home="/tmp/fixture-home")
    cct.add("main", FAKE_TOKEN, overwrite=True)

    assert seen["cmd"][:4] == ["/bin/zsh", "-f", "-c", 'source "$1"; shift; cct "$@"']
    assert seen["cmd"][4:] == ["cct-dash", "/tmp/cct.sh", "add", "main"]
    assert FAKE_TOKEN not in " ".join(seen["cmd"])          # argv 에 토큰 없음
    assert seen["kwargs"]["input"] == FAKE_TOKEN + "\ny\n"  # stdin 두 줄(덮어쓰기 y)
    assert "ANTHROPIC_BASE_URL" not in seen["kwargs"]["env"]
    assert seen["kwargs"]["timeout"] == srv.TIMEOUT_DEFAULT


def test_real_timeouts_and_sticky_override(monkeypatch):
    seen = []

    class Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(srv.subprocess, "run",
                        lambda cmd, **kw: (seen.append((cmd, kw)), Proc())[1])
    cct = srv.Cct("/tmp/cct.sh", home="/tmp/fixture-home")
    cct.usage("main")
    cct.check("main")
    cct.use("main")
    assert seen[0][1]["timeout"] == srv.TIMEOUT_USAGE == 60
    assert seen[1][1]["timeout"] == srv.TIMEOUT_USAGE        # 점검도 같은 조회라 같은 시간을 준다
    assert seen[0][0][-3:] == seen[1][0][-3:] == ["usage", "--json", "main"]
    # use 만 sticky 를 켠다(clean env 의 0 이면 활성 계정을 쓰지 않는다).
    assert seen[2][1]["env"]["CCT_STICKY"] == "1"
    assert "CCT_STICKY" not in srv.Cct("/tmp/cct.sh").build_env({"CCT_STICKY": None})


def test_real_timeout_is_rc_124(monkeypatch):
    def boom(cmd, **kwargs):
        raise srv.subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 1))

    monkeypatch.setattr(srv.subprocess, "run", boom)
    cct = srv.Cct("/tmp/cct.sh")
    result = cct.run(["status"])
    assert result.rc == 124 and "시간 초과" in result.err


# ---------------------------------------------------------------- 히스토리 (0.2.0)

def test_history_recorded_on_refresh_and_served(client):
    code, _ = refresh_and_wait(client, {"all": True})
    assert code == 200
    code, body = client.get("/api/history?hours=24")
    assert code == 200 and body["ok"] is True and body["hours"] == 24
    series = body["series"]
    assert set(series) == {"main", "alt4", "alt5", "alt2", "alt4b", "team"}
    assert "spare" not in series                     # no_token 은 프로브 대상이 아니다
    last = series["main"][-1]
    assert last[2] == pytest.approx(0.36)            # 픽스처 main 7d utilization
    assert last[1] == pytest.approx(0.06)
    assert series["team"][-1][1] is None             # no_response 는 값 없이 공백


def test_history_downsampled_to_max_points(app):
    now = srv.now_i()
    for i in range(1000):
        app.db.record_usage("main", {"state": "ok", "windows": {
            "5h": {"utilization": 0.5}, "7d": {"utilization": 0.5},
            "7d_oi": {"utilization": 0.5}}}, at=now - i * 60)
    series = app.db.history_series(24)
    assert 0 < len(series["main"]) <= srv.HIST_MAX_POINTS


def test_history_prunes_old_rows(app):
    old = srv.now_i() - (srv.HIST_RETAIN_DAYS + 5) * 86400
    app.db.record_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.5}}}, at=old)
    app.db.record_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.5}}})
    assert app.db.history_count() == 1


def test_history_bad_hours_is_400(client):
    code, body = client.get("/api/history?hours=abc")
    assert code == 400 and body["error"]["code"] == "bad_request"


# ---------------------------------------------------------------- 임계치 알림 (0.2.0)

def test_alerts_fire_on_refresh(client):
    refresh_and_wait(client, {"all": True})
    code, body = client.get("/api/state")
    assert code == 200
    active = {(a["label"], a["win"]): a for a in body["alerts"]["active"]}
    assert active[("alt2", "7d")]["level"] == "crit"     # status rejected
    assert active[("alt2", "7f")]["level"] == "crit"     # 0.98 >= 90
    assert active[("team", "probe")]["level"] == "crit"  # no_response
    assert active[("alt4", "5h")]["level"] == "warn"     # 0.82 >= 65
    assert active[("main", "7f")]["level"] == "warn"       # 0.71 >= 65
    assert ("main", "5h") not in active                    # 0.06
    assert ("spare", "probe") not in active              # no_token 은 알림 아님
    events = body["alerts"]["events"]
    assert any(e["label"] == "alt2" and e["level"] == "crit" for e in events)
    # 정렬: crit 가 warn 보다 앞
    levels = [a["level"] for a in body["alerts"]["active"]]
    assert levels == sorted(levels, key=lambda l: -srv.ALERT_RANK[l])


def test_alerts_no_refire_then_clear(client, app):
    refresh_and_wait(client, {"label": "alt4"})
    n_events = len(app.state.alerts_view(50)["events"])
    assert n_events >= 1
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt4"})       # 같은 수준 유지 - 재발화 없음
    assert len(app.state.alerts_view(50)["events"]) == n_events
    app.fake_cct.usage_lines["alt4"]["windows"]["5h"]["utilization"] = 0.1
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt4"})       # 임계 아래로 - 해소 이벤트
    view = app.state.alerts_view(50)
    assert not any(a["label"] == "alt4" for a in view["active"])
    assert view["events"][0]["level"] == "ok" and view["events"][0]["label"] == "alt4"


def test_alerts_survive_probe_that_did_not_measure(client, app, monkeypatch):
    """못 잰 창은 정상이 아니다 - 무응답이나 프리미엄 거부로 창이 안 보여도 켜진 알림을 해소하지 않는다."""
    def wins():
        return {a["win"]: a["level"] for a in app.state.alerts_view(50)["active"] if a["label"] == "alt2"}

    def oks():
        return [e for e in app.state.alerts_view(50)["events"] if e["label"] == "alt2" and e["level"] == "ok"]
    refresh_and_wait(client, {"label": "alt2"})
    assert wins()["7d"] == "crit" and wins()["7f"] == "crit"
    good = json.loads(json.dumps(app.fake_cct.usage_lines["alt2"]))
    app.fake_cct.usage_lines["alt2"].update(state="no_response", windows=None)
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt2"})
    assert wins() == {"7d": "crit", "7f": "crit", "probe": "crit"} and oks() == []
    cur = json.loads(json.dumps(good))                    # 프리미엄만 거부 - 7d 는 재서 정상, 7f 는 못 쟀다
    cur["probe"] = dict(cur.get("probe") or {}, denied="529", fallback=True)
    cur["windows"]["7d"].update(utilization=0.1, status="allowed")
    cur["windows"]["7d_oi"] = None
    app.fake_cct.usage_lines["alt2"].clear()
    app.fake_cct.usage_lines["alt2"].update(cur)
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt2"})
    assert wins() == {"7f": "crit"} and {e["win"] for e in oks()} == {"7d", "probe"}
    cur = json.loads(json.dumps(good))                    # 7d 는 모든 요금제에 있다 - 응답에 빠졌으면 못 잰 것이다
    refresh = lambda: (app._last_probe.clear(), refresh_and_wait(client, {"label": "alt2"}))
    app.fake_cct.usage_lines["alt2"].clear()
    app.fake_cct.usage_lines["alt2"].update(json.loads(json.dumps(good)))
    refresh()
    cur["windows"]["7d"] = None
    app.fake_cct.usage_lines["alt2"].update(json.loads(json.dumps(cur)))
    refresh()
    assert wins()["7d"] == "crit"
    cur["windows"]["7d_oi"] = None                        # 거부 없이 창만 빠져도 못 잰 것이다
    app.fake_cct.usage_lines["alt2"].update(json.loads(json.dumps(cur)))
    refresh()
    assert wins()["7f"] == "crit"
    app.fake_cct.usage_lines["alt2"].update(state="no_response", windows=None)
    reset = app.state.active_alert("alt2|7f")["reset"]
    monkeypatch.setattr(srv, "now_i", lambda: reset - 1)
    refresh()
    assert "7f" in wins()
    monkeypatch.setattr(srv, "now_i", lambda: reset + 1)  # 초기화된 창의 알림은 놓아 준다
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt2"})
    assert "7f" not in wins()


def test_alerts_escalation_refires(client, app):
    refresh_and_wait(client, {"label": "alt4"})       # warn 발화
    n_events = len(app.state.alerts_view(50)["events"])
    app.fake_cct.usage_lines["alt4"]["windows"]["5h"]["utilization"] = 0.95
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "alt4"})       # warn -> crit 승격 재발화
    view = app.state.alerts_view(50)
    assert len(view["events"]) == n_events + 1
    active = {(a["label"], a["win"]): a for a in view["active"]}
    assert active[("alt4", "5h")]["level"] == "crit"


def test_alert_notify_levels_and_no_secret(client, app):
    sent = []
    app.notifier = lambda title, msg: sent.append((title, msg))
    refresh_and_wait(client, {"label": "alt4"})       # warn - 기본 notify=crit 는 침묵
    assert sent == []
    refresh_and_wait(client, {"label": "alt2"})       # crit 2건(7d, 7f) 발송
    assert len(sent) == 2
    assert all("alt2" in msg for _, msg in sent)
    assert not any("sk-ant" in title + msg for title, msg in sent)
    code, _ = client.post("/api/settings", {"notify": "warn"})
    assert code == 200
    refresh_and_wait(client, {"label": "alt4b"})      # warn 도 발송
    assert len(sent) == 3
    client.post("/api/settings", {"notify": "off"})
    app.fake_cct.usage_lines["alt5"]["windows"]["5h"]["utilization"] = 0.99
    refresh_and_wait(client, {"label": "alt5"})
    assert len(sent) == 3                                # off 면 침묵


def test_alerts_hidden_for_label_gone_from_wallet(client, app):
    refresh_and_wait(client, {"label": "alt2"})
    # 지갑에서 주석 처리된 것처럼 cct ls 에서만 빠진다(대시보드 rm 경로 아님)
    app.fake_cct.accounts.pop("alt2")
    app.fake_cct.order.remove("alt2")
    app.invalidate()
    code, body = client.get("/api/state")
    assert code == 200
    assert not any(a["label"] == "alt2" for a in body["alerts"]["active"])
    # 상태는 보존 - 라벨이 돌아오면 다시 보인다
    assert any(k.startswith("alt2|") for k in app.state.data["alerts"]["active"])


def test_alerts_persist_across_restart(client, app):
    refresh_and_wait(client, {"label": "alt2"})
    reloaded = srv.State(app.state.path)
    assert any(k.startswith("alt2|") for k in reloaded.data["alerts"]["active"])


def test_settings_alert_thresholds(client, app):
    code, out = client.post("/api/settings", {"alert_warn": 90, "alert_crit": 70})
    assert code == 400 and out["error"]["code"] == "bad_threshold"
    code, out = client.post("/api/settings", {"alert_warn": 50, "alert_crit": 95})
    assert code == 200
    assert out["state"]["settings"]["alert_warn"] == 50
    assert out["state"]["settings"]["alert_crit"] == 95
    code, out = client.post("/api/settings", {"notify": "bogus"})
    assert code == 400 and out["error"]["code"] == "bad_request"
    code, out = client.post("/api/settings", {})
    assert code == 400
    code, out = client.post("/api/settings", {"alert_warn": True, "alert_crit": 95})
    assert code == 400
    reloaded = srv.State(app.state.path)
    assert reloaded.alert_conf()[:2] == (50, 95)


def test_custom_threshold_changes_alerts(client, app):
    code, _ = client.post("/api/settings", {"alert_warn": 30, "alert_crit": 60})
    assert code == 200
    refresh_and_wait(client, {"label": "main"})         # 7d 0.36 -> warn, 7f 0.71 -> crit
    active = {(a["label"], a["win"]): a for a in app.state.alerts_view()["active"]}
    assert active[("main", "7d")]["level"] == "warn"
    assert active[("main", "7f")]["level"] == "crit"


# ---------------------------------------------------------------- 토큰 집계 (0.2.0)

def make_jsonl(path: Path, lines: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n", encoding="utf-8")


def entry(ts, model, i=100, o=50, cc=0, cr=0, mid="m1", rid="r1", **extra):
    """실로그와 같은 모양의 assistant 라인. cc 는 (5m, 1h) 튜플 또는 int(=구버전 총량)."""
    if isinstance(cc, tuple):
        cache = {"cache_creation_input_tokens": sum(cc),
                 "cache_creation": {"ephemeral_5m_input_tokens": cc[0],
                                    "ephemeral_1h_input_tokens": cc[1]}}
    else:
        cache = {"cache_creation_input_tokens": cc}
    e = {"type": "assistant", "timestamp": ts, "requestId": rid,
         "message": {"id": mid, "model": model,
                     "usage": {"input_tokens": i, "output_tokens": o,
                               "cache_read_input_tokens": cr, **cache}}}
    e.update(extra)
    return e


@pytest.fixture()
def pricing(monkeypatch):
    monkeypatch.setattr(srv, "PRICING", {
        "claude-known": {"input": 3.0, "output": 15.0,
                         "cache_write_5m": 3.75, "cache_write_1h": 6.0,
                         "cache_read": 0.3}})
    srv.price_match.cache_clear()
    return srv.PRICING


def test_parse_jsonl_rules_and_db_dedup(tmp_path, pricing):
    f = tmp_path / "p" / "s1.jsonl"
    make_jsonl(f, [
        {"type": "user", "message": {"role": "user"}},
        entry("2026-09-16T01:00:00Z", "claude-known-20260101", mid="a", rid="r1"),
        entry("2026-09-16T02:00:00Z", "claude-known-20260101", mid="a", rid="r1"),
        entry("2026-09-16T03:00:00Z", "<synthetic>", mid="b", rid="r2"),
        entry("2026-09-16T04:00:00Z", "claude-known-20260101", mid="c", rid="r3",
              isApiErrorMessage=True),
        entry("2026-09-16T05:00:00Z", "claude-unknown-1", mid="d", rid="r4"),
        entry("2026-09-16T06:00:00Z", "claude-known-20260101", mid="", rid=""),
        entry("2026-09-16T07:00:00Z", "claude-known-20260101", i=0, o=0, cc=0, cr=0,
              mid="e", rid="r5"),
    ])
    rows = srv.parse_claude_jsonl(f)
    assert len(rows) == 4                              # user/synthetic/에러/0토큰 제외, 중복은 남음
    db = srv.DashDB()
    db.add_entries(rows)
    assert db.tokens_count() == 3                      # uniq(id:requestId) 로 dedup
    known = [r for r in rows if r[0] == "a:r1"][0]
    assert known[8] == pytest.approx((100 * 3.0 + 50 * 15.0) / 1e6)
    unknown = [r for r in rows if r[2] == "claude-unknown-1"][0]
    assert unknown[8] is None                          # 단가 미상 - 비용 없음
    fallback = [r for r in rows if r[0].startswith("f:")]
    assert len(fallback) == 1                          # id 없는 엔트리는 파일 해시 키


def test_parse_jsonl_prefers_cost_usd(tmp_path, pricing):
    f = tmp_path / "s.jsonl"
    make_jsonl(f, [entry("2026-09-16T01:00:00Z", "claude-known-1", mid="a", rid="r1",
                         costUSD=1.23)])
    rows = srv.parse_claude_jsonl(f)
    assert rows[0][8] == pytest.approx(1.23)


def test_parse_jsonl_cache_split_pricing(tmp_path, pricing):
    f = tmp_path / "s.jsonl"
    make_jsonl(f, [
        entry("2026-09-16T01:00:00Z", "claude-known-1", i=0, o=0,
              cc=(1000, 2000), mid="a", rid="r1"),
        entry("2026-09-16T02:00:00Z", "claude-known-1", i=0, o=0,
              cc=3000, mid="b", rid="r2"),               # 분해 없음 - 5m 으로 간주
    ])
    rows = srv.parse_claude_jsonl(f)
    assert rows[0][5] == 1000 and rows[0][6] == 2000     # cache_5m / cache_1h
    assert rows[0][8] == pytest.approx((1000 * 3.75 + 2000 * 6.0) / 1e6)
    assert rows[1][5] == 3000 and rows[1][6] == 0
    assert rows[1][8] == pytest.approx(3000 * 3.75 / 1e6)


def test_local_date_is_local_tz():
    assert srv.local_date("2026-09-16T20:00:00.123Z") == time.strftime(
        "%Y-%m-%d", time.localtime(1789588800))
    assert srv.local_date(None) is None
    assert srv.local_date("nope") is None


def wait_scan(scanner, timeout=5.0):
    deadline = time.monotonic() + timeout
    while scanner.scanning and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not scanner.scanning


def test_scanner_incremental_and_global_dedup(tmp_path, pricing):
    root = tmp_path / "projects"
    f1 = root / "a" / "s1.jsonl"
    make_jsonl(f1, [entry("2026-09-16T01:00:00Z", "claude-known-1", mid="a", rid="r1")])
    db = srv.DashDB(tmp_path / "db.sqlite3")
    scanner = srv.TokenScanner(db, root)
    assert scanner.stale() is True
    assert scanner.kick(force=True) is True
    wait_scan(scanner)
    assert db.tokens_count() == 1 and scanner.scanned_at is not None
    assert scanner.progress == {"done": 1, "total": 1}
    scanner.kick(force=True)                           # 변경 없음 - 스킵돼도 결과 불변
    wait_scan(scanner)
    assert db.tokens_count() == 1
    with open(f1, "a", encoding="utf-8") as fh:        # append -> size 변화로 재파싱
        fh.write(json.dumps(entry("2026-09-16T02:00:00Z", "claude-known-1",
                                  mid="b", rid="r2")) + "\n")
    f2 = root / "b" / "s2.jsonl"                       # 다른 파일에 같은 엔트리(복제 세션)
    make_jsonl(f2, [entry("2026-09-16T01:00:00Z", "claude-known-1", mid="a", rid="r1")])
    scanner.kick(force=True)
    wait_scan(scanner)
    assert db.tokens_count() == 2                      # 전역 dedup


def test_pricing_change_recosts_without_dropping_history(tmp_path, pricing):
    # 원본 로그가 이미 지워진 행도 남아야 한다 - 이 DB 가 그 이력의 유일한 저장소다
    db = srv.DashDB(tmp_path / "db.sqlite3")
    db.add_entries([("x", "2026-09-16", "claude-known-1", 1000, 100, 0, 0, 0, 99.0)])
    db.set_file_meta(str(tmp_path / "gone.jsonl"), 1, 1)
    db.meta_set("pricing_version", "old")
    srv.TokenScanner(db, tmp_path / "none")
    assert db.tokens_count() == 1
    cost = db.conn.execute("SELECT cost FROM tokens_entries WHERE uniq='x'").fetchone()[0]
    assert cost == pytest.approx((1000 * 3.0 + 100 * 15.0) / 1e6)    # 지금 단가표로 다시 계산
    assert db.file_meta(str(tmp_path / "gone.jsonl")) is None          # 남은 로그는 다시 읽는다
    assert db.meta_get("pricing_version") == srv.pricing_version()


def test_tokens_payload_shape(app, pricing):
    # 조회 창(30일) 안에 들도록 오늘 기준 상대 날짜를 쓴다
    d1 = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    d2 = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
    app.db.add_entries([
        ("1", d1, "claude-known-1", 100, 50, 10, 40, 1000, 0.5),
        ("2", d1, "claude-known-1", 100, 50, 0, 0, 0, 0.25),
        ("3", d1, "claude-unknown", 10, 5, 0, 0, 0, None),
        ("4", d2, "claude-known-1", 1, 1, 0, 0, 0, 0.1),
    ])
    payload = app._tokens_payload(30)
    assert payload["ok"] is True and payload["scanning"] is False
    assert [d["date"] for d in payload["days"]] == [d1, d2]
    day = payload["days"][0]
    assert day["entries"] == 3 and day["cost"] == pytest.approx(0.75)
    assert day["unknown"] == 1
    assert day["models"][0]["cache_create"] == 50      # 5m+1h 합산 표시
    models = {m["model"]: m for m in payload["models"]}
    assert models["claude-known-1"]["cost"] == pytest.approx(0.85)
    assert models["claude-known-1"]["input"] == 201
    assert payload["total"]["entries"] == 4
    assert payload["total"]["unknown"] == 1


def test_tokens_endpoints(client, app, tmp_path):
    code, body = client.get("/api/tokens")
    assert code == 200 and body["ok"] is True
    assert body["scanning"] is False and body["days"] == []
    code, out = client.post("/api/tokens/scan")
    assert code == 409 and out["error"]["code"] == "scan_disabled"
    code, out = client.get("/api/tokens?days=abc")
    assert code == 400
    root = tmp_path / "projects"
    make_jsonl(root / "s.jsonl",
               [entry(iso(srv.now_i() - 3600), "claude-known-1", mid="a", rid="r1")])
    app.scanner = srv.TokenScanner(app.db, root)
    code, out = client.post("/api/tokens/scan")
    assert code == 200 and out["ok"] is True
    wait_scan(app.scanner)
    code, body = client.get("/api/tokens?days=7")
    assert code == 200 and body["days_window"] == 7
    assert body["total"]["entries"] == 1
    assert body["scanned_at"] is not None


def test_tokens_get_kicks_stale_scan(client, app, tmp_path):
    root = tmp_path / "projects"
    make_jsonl(root / "s.jsonl",
               [entry("2026-09-16T01:00:00Z", "claude-known-1", mid="a", rid="r1")])
    app.scanner = srv.TokenScanner(app.db, root)
    code, body = client.get("/api/tokens")               # scanned_at 없음 - 자동 kick
    assert code == 200
    wait_scan(app.scanner)
    assert app.db.tokens_count() == 1


def test_seed_fake_db_deterministic(app):
    srv.seed_fake_db(app.db, app.fake_cct)
    assert app.db.history_count() > 0
    payload = app._tokens_payload(30)
    assert payload["total"]["entries"] == 60             # 30일 x 2모델
    assert payload["enabled"] is False                   # 픽스처 - 재스캔 버튼 숨김
    assert payload["scanned_at"] is not None             # 시드 시각은 meta 폴백으로 노출
    series = app.db.history_series(48)
    assert "main" in series and len(series["main"]) > 10
    srv.seed_fake_db(app.db, app.fake_cct)               # 재기동 - 토큰은 리셋 후 재시드
    assert app._tokens_payload(30)["total"]["entries"] == 60


# ---------------------------------------------------------------- 프로바이더(GPT·Grok)

def test_state_providers_empty_when_off(client):
    code, body = client.get("/api/state")
    assert code == 200
    assert body["providers"] == []


def test_providers_routes_503_when_off(client):
    for path in ("/api/providers/login", "/api/providers/logout",
                 "/api/providers/refresh"):
        code, body = client.post(path, {"provider": "openai"})
        assert code == 503
        assert body["error"]["code"] == "providers_off"


def test_providers_fake_login_logout(client, app):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    code, body = client.get("/api/state")
    provs = {x["id"]: x for x in body["providers"]}
    assert provs["openai"]["connected"] is True
    assert provs["openai"]["usage"]["windows"]["5h"]["used_pct"] == 43
    assert provs["openai"]["usage"]["windows"]["5h"]["reset_at"] > time.time()
    assert provs["xai"]["connected"] is False
    # 응답 어디에도 자격증명 키가 없다
    raw = json.dumps(body)
    assert '"access"' not in raw and '"refresh_token"' not in raw

    code, body = client.post("/api/providers/login", {"provider": "xai"})
    assert code == 200 and body["login"]["fake"] is True
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["xai"]["connected"] is True

    code, body = client.post("/api/providers/logout", {"provider": "xai"})
    assert code == 200
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["xai"]["connected"] is False


def test_providers_bad_provider_400(client, app):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    for path in ("/api/providers/login", "/api/providers/logout"):
        code, body = client.post(path, {"provider": "nope"})
        assert code == 400 and body["error"]["code"] == "bad_provider"
    code, body = prov_refresh_and_wait(client, {"provider": 3})
    assert code == 400


def test_providers_real_manager_refresh_route(client, app, tmp_path):
    calls = []

    def fetch_ok(cred):
        calls.append(cred["access"])
        return {"windows": {"weekly": {"used_pct": 2.0, "reset_at": srv.now_i() + 3600}}}

    store = srv.pv.ProviderStore(tmp_path / "prov.json")
    store.update("xai", access="tok-x", refresh="ref-x", expires=srv.now_i() + 3600)
    app.providers = srv.pv.ProviderManager(
        store=store, fetchers={"openai": fetch_ok, "xai": fetch_ok})

    code, body = prov_refresh_and_wait(client, {"provider": "xai"})
    assert code == 200 and calls == ["tok-x"]
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["xai"]["usage"]["windows"]["weekly"]["used_pct"] == 2.0
    assert provs["xai"]["usage_error"] is None
    raw = json.dumps(body)
    assert "tok-x" not in raw and "ref-x" not in raw    # 토큰 값 미노출

    # 미연결 프로바이더 명시 갱신은 400
    code, body = prov_refresh_and_wait(client, {"provider": "openai"})
    assert code == 400 and body["error"]["code"] == "provider_not_connected"

    # provider 생략 - 연결된 것만 전부 갱신(쿨다운 무시는 force)
    code, body = prov_refresh_and_wait(client, {"force": True})
    assert code == 200 and len(calls) == 2

    # 실행 로그에 기록되지만 토큰은 없다
    log_cmds = [x["cmd"] for x in body["state"]["log"]]
    assert any(c.startswith("provider usage") for c in log_cmds)


def test_providers_second_gpt_slot_routes(client, app):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    code, body = client.get("/api/state")
    provs = {x["id"]: x for x in body["providers"]}
    assert [x["id"] for x in body["providers"]] == ["openai", "openai-2", "xai"]
    assert provs["openai-2"]["kind"] == "openai" and provs["openai-2"]["name"] == "GPT 2"
    assert provs["openai-2"]["connected"] is True

    code, body = client.post("/api/providers/logout", {"provider": "openai-2"})
    assert code == 200
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["openai-2"]["connected"] is False
    assert provs["openai"]["connected"] is True       # 첫 칸은 그대로

    code, body = client.post("/api/providers/login", {"provider": "openai-2"})
    assert code == 200
    code, body = prov_refresh_and_wait(client, {"provider": "openai-2"})
    assert code == 200

    code, body = client.post("/api/providers/login", {"provider": "openai-3"})
    assert code == 400 and "openai-2" in body["error"]["message"]


def test_providers_duplicate_account_is_409(app):
    exc = srv.pv.ProviderError("duplicate_account", "이미 연결됨")
    code, body = app._provider_err(exc)
    assert code == 409 and body["error"]["code"] == "provider_duplicate_account"


def test_providers_code_route(client, app):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    code, body = client.post("/api/providers/code", {"provider": "xai", "code": ""})
    assert code == 400 and body["error"]["code"] == "bad_code"
    code, body = client.post("/api/providers/code", {"provider": "xai", "code": "abc"})
    assert code == 200
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["xai"]["connected"] is True


def test_refresh_starts_in_background_and_dedupes(client, app):
    # 수집이 느려도 갱신 요청은 시작만 하고 바로 돌아온다. 완료는 state 폴링으로 본다.
    app.fake_cct.delay = 0.5
    client.get("/api/state")                       # 스냅샷 캐시를 데워 둔다
    t0 = time.monotonic()
    code, out = client.post("/api/refresh", {"all": True})
    assert code == 200 and time.monotonic() - t0 < 0.4
    assert out["started"] is True and out["state"]["refreshing"] is True
    assert out["state"]["refresh_started_at"] is not None
    assert out["state"]["refreshed_at"] is None    # 아직 완료 전 - 낡은 값임을 숨기지 않는다

    code, out = client.post("/api/refresh", {"all": True})
    assert code == 200 and out["started"] is False  # 진행 중이면 중복 시작 없음

    state = wait_state(client, lambda st: not st["refreshing"])
    assert state["refreshed_at"] >= state["refresh_started_at"]
    assert state["budget"]["usage_probes"] == 6     # 수집은 한 번만 돌았다


def test_refresh_state_names_running_labels(client, app):
    app.fake_cct.delay = 0.3
    client.get("/api/state")
    _, out = client.post("/api/refresh", {"label": "main"})
    assert out["state"]["refreshing_labels"] == ["main"]
    state = wait_state(client, lambda st: not st["refreshing"])
    assert state["refreshing_labels"] == [] and state["refresh_failed"] == []


def test_failed_refresh_does_not_look_fresh(client, app, monkeypatch):
    # 응답 없음도 예외도 실패다. 전부 실패하면 refreshed_at 을 올리지 않는다.
    app.fake_cct.usage_lines["main"].update(state="no_response", windows=None)
    _, out = refresh_and_wait(client, {"label": "main"})
    assert out["state"]["refreshed_at"] is None
    assert out["state"]["refresh_failed"] == ["main"]

    real = app.cct.usage

    def usage(label):
        if label == "alt2":
            raise RuntimeError("boom")
        return real(label)
    monkeypatch.setattr(app.cct, "usage", usage)
    _, out = refresh_and_wait(client, {"label": "alt2"})
    assert out["state"]["refreshed_at"] is None
    assert out["state"]["refresh_failed"] == ["alt2", "main"]

    # 하나라도 성공하면 완료 시각을 적고, 다시 성공한 라벨은 실패 목록에서 빠진다
    app.fake_cct.usage_lines["main"].update(state="ok")
    app._last_probe.clear()
    _, out = refresh_and_wait(client, {"all": True})
    assert out["state"]["refreshed_at"] is not None
    assert out["state"]["refresh_failed"] == ["alt2", "team"]   # team 은 픽스처가 응답 없음이다


def test_wallet_writes_wait_for_running_probe(client, app):
    # 수집 중에 지우면 늦게 끝난 프로브가 지운 기록을 되살린다
    app._running["main"] = claim = object()
    for path, body in (("/api/rm", {"label": "main"}), ("/api/rename", {"old": "main", "new": "gv2"})):
        code, out = client.post(path, body, WRITE)
        assert code == 409 and out["error"]["code"] == "busy"
    # 토큰을 덮어쓰면 옛 토큰의 프로브 결과가 새 등록의 값으로 남는다
    body = {"label": "main", "token": FAKE_TOKEN, "overwrite": True}
    code, out = client.post("/api/add", body, WRITE)
    assert code == 409 and out["error"]["code"] == "busy"
    assert not calls_of(app, "add")
    assert client.post("/api/rm", {"label": "alt5"}, WRITE)[0] == 200    # 수집과 무관한 라벨은 그대로
    app._release_refresh("main", claim)
    assert client.post("/api/rm", {"label": "main"}, WRITE)[0] == 200


def test_refresh_thread_start_failure_releases_lock(client, app, monkeypatch):
    def no_thread(*a, **kw):
        raise RuntimeError("can't start new thread")
    with monkeypatch.context() as m:
        m.setattr(srv.threading.Thread, "start", no_thread)
        with pytest.raises(RuntimeError):
            app._start_refresh(["main"])
    assert app.refreshing is False
    code, out = refresh_and_wait(client, {"label": "main"})
    assert code == 200 and out["started"] is True


def test_state_never_pairs_old_usage_with_idle(app):
    # 계정 값을 읽는 사이 수집이 끝나도 "옛 값 + 끝남"이 함께 나가지 않는다
    app.snapshot()
    app.refreshing = True
    real = app.state.account

    def account(label):
        rec = real(label)
        app.refreshing = False
        return rec
    app.state.account = account
    assert app.build_state()["refreshing"] is True


def test_providers_refresh_starts_in_background_and_dedupes(client, app, tmp_path):
    calls = []

    def fetch_slow(cred):
        calls.append(cred["access"])
        time.sleep(0.5)
        return {"windows": {"weekly": {"used_pct": 2.0, "reset_at": srv.now_i() + 3600}}}

    store = srv.pv.ProviderStore(tmp_path / "prov.json")
    store.update("xai", access="tok-x", refresh="ref-x", expires=srv.now_i() + 3600)
    app.providers = srv.pv.ProviderManager(
        store=store, fetchers={"openai": fetch_slow, "xai": fetch_slow})

    t0 = time.monotonic()
    code, out = client.post("/api/providers/refresh", {"provider": "xai"})
    assert code == 200 and time.monotonic() - t0 < 0.4
    assert out["started"] is True
    provs = {x["id"]: x for x in out["state"]["providers"]}
    assert provs["xai"]["refreshing"] is True and provs["xai"]["usage"] is None

    code, out = client.post("/api/providers/refresh", {"provider": "xai"})
    assert code == 200 and out["started"] is False

    state = wait_state(client, lambda st: not any(x.get("refreshing") for x in st["providers"]))
    provs = {x["id"]: x for x in state["providers"]}
    assert provs["xai"]["usage"]["windows"]["weekly"]["used_pct"] == 2.0
    assert provs["xai"]["usage_at"] is not None
    assert calls == ["tok-x"]                       # 조회는 한 번만 돌았다


def fake_agy(tmp_path, body):
    exe = tmp_path / "agy"
    exe.write_text("#!/bin/sh\n" + body)
    exe.chmod(0o755)
    return srv.pv.AgyUsage(srv.pv.ProviderStore(tmp_path / "prov.json"), exe=str(exe))


AGY_OK = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": [
    {"name": "Gemini Models", "buckets": [{"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.9}]}]}}})


def wait_agy(app):
    for _ in range(200):
        if not app.agy.view()["refreshing"]:
            return app.agy.view()
        time.sleep(0.05)
    pytest.fail("agy 조회가 끝나지 않았다")


def test_agy_route_does_not_block_state_or_other_cards(client, app, tmp_path):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    app.agy = fake_agy(tmp_path, "while [ ! -e '%s/go' ]; do sleep 0.05; done\necho '%s'\n" % (tmp_path, AGY_OK))
    app.agy.on_done = app._agy_done
    code, body = client.post("/api/providers/refresh", {"force": False})     # 자동 갱신은 시작만 시킨다
    assert code == 200
    provs = {x["id"]: x for x in body["state"]["providers"]}
    assert provs["agy"]["refreshing"] is True and provs["openai"]["connected"] is True
    code, body = client.get("/api/state")                                    # 조회 중에도 화면은 열린다
    assert code == 200 and body["providers"][-1]["refreshing"] is True
    code, body = client.post("/api/providers/refresh", {"provider": "agy", "force": True})
    assert code == 200 and body["state"]["providers"][-1]["refreshing"] is True   # 수동 갱신도 기다리지 않는다
    (tmp_path / "go").touch()
    wait_agy(app)
    code, body = client.get("/api/state")
    card = body["providers"][-1]
    assert card["usage"]["groups"][0]["windows"]["5h"]["used_pct"] == 10
    assert "provider usage agy" in [x["cmd"] for x in app.state.log_view()]


def test_agy_failure_on_card_and_no_login_route(client, app, tmp_path):
    app.providers = srv.pv.FakeProviderManager(FIXTURES)
    app.agy = fake_agy(tmp_path, "exit 1\n")
    code, body = client.post("/api/providers/refresh", {"provider": "agy"})
    assert code == 200
    err = wait_agy(app)["usage_error"]
    assert err["code"] == "agy_login" and "agy login" in err["message"]
    for path in ("/api/providers/login", "/api/providers/logout"):           # 로그인·해제는 범위 밖
        code, body = client.post(path, {"provider": "agy"})
        assert code == 400
    app.agy = None
    code, body = client.post("/api/providers/refresh", {"provider": "agy"})
    assert code == 400


def test_agy_repeated_login_error_logged_once_and_empty_post_keeps_cooldown(client, app, tmp_path):
    app.agy = fake_agy(tmp_path, 'echo "$1" >> "%s/calls"\nexit 1\n' % tmp_path)
    app.agy.on_done = app._agy_done
    for body in ({"provider": "agy", "force": True}, {"provider": "agy", "force": True}, {"provider": "agy"}, {}):
        client.post("/api/providers/refresh", body)
        wait_agy(app)
    assert (tmp_path / "calls").read_text().split().count("usage") == 2     # force 를 안 준 요청은 60초 간격을 지킨다
    assert [x["cmd"] for x in app.state.log_view()].count("provider usage agy") == 1


def test_sigterm_does_not_orphan_running_agy(tmp_path):
    exe = tmp_path / "agy"
    exe.write_text('#!/bin/sh\necho $$ > "%s/pid"\nexec sleep 30\n' % tmp_path)
    exe.chmod(0o755)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # 실지갑·실기록을 읽지 않게 HOME 을 비우고 토큰 스캔을 끈다. --agy 는 상대 경로로 준다.
    proc = subprocess.Popen(
        [sys.executable, str(SERVER_PY), "--port", str(port), "--no-tokens", "--agy", "./agy"],
        cwd=tmp_path, env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        req = urllib.request.Request("http://127.0.0.1:%d/api/providers/refresh" % port,
                                     data=b'{"provider": "agy"}', headers={"Content-Type": "application/json"})
        for _ in range(100):
            try:
                urllib.request.urlopen(req, timeout=5).close()
                break
            except OSError:
                time.sleep(0.05)
        pid_file = tmp_path / "pid"
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text().strip():
                break
            time.sleep(0.05)
        pid = int(pid_file.read_text())
        proc.terminate()
        assert proc.wait(10) == 0
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        pytest.fail("서버가 내려간 뒤에도 agy 가 남았다")
    finally:
        if proc.poll() is None:
            proc.kill()


def test_agy_fake_card(client, app):
    app.agy = srv.pv.FakeAgyUsage(FIXTURES)
    code, body = client.get("/api/state")
    card = body["providers"][-1]
    assert card["id"] == "agy" and len(card["usage"]["groups"]) == 2
    assert card["usage"]["groups"][0]["windows"]["5h"]["reset_at"] > time.time()


# ---------------------------------------------------------------- 계정별 상세 (0.4.0)
# 세션 훅(cct-session-hook.sh)이 남긴 {ts, session_id, label} 로 메시지를 계정에 귀속한다.

def iso(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(epoch))


def write_sessions(path: Path, rows: list) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def scan_into(app, root: Path) -> None:
    app.scanner = srv.TokenScanner(app.db, root)
    app.scanner.kick(force=True)
    wait_scan(app.scanner)


def test_account_attributes_sessions_by_hook_log(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p1" / "s-main.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=100, o=50, mid="a", rid="1",
              sessionId="s-main", cwd="/work/Hindsight-Crew"),
        entry(iso(t0 + 120), "claude-known-1", i=200, o=10, mid="b", rid="2",
              sessionId="s-main", cwd="/work/Hindsight-Crew"),
    ])
    make_jsonl(root / "p2" / "s-alt5.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=999, o=999, mid="c", rid="3",
              sessionId="s-alt5", cwd="/work/cct"),
    ])
    make_jsonl(root / "p3" / "s-none.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=777, o=777, mid="d", rid="4",
              sessionId="s-none", cwd="/work/vault"),
    ])
    sessions = tmp_path / "cct-sessions.jsonl"
    write_sessions(sessions, [
        {"ts": t0, "session_id": "s-main", "label": "main", "source": "startup"},
        {"ts": t0, "session_id": "s-alt5", "label": "alt5", "source": "startup"},
    ])
    app.sessions_file = sessions
    scan_into(app, root)

    code, body = client.get("/api/account?label=main&days=7")
    assert code == 200 and body["ok"] is True and body["label"] == "main"
    assert [s["session"] for s in body["sessions"]] == ["s-main"]
    s = body["sessions"][0]
    assert s["project"] == "work/Hindsight-Crew"
    assert s["requests"] == 2 and s["input"] == 300 and s["output"] == 60
    assert s["start"] == t0 + 60 and s["end"] == t0 + 120
    assert s["cost"] == pytest.approx((300 * 3.0 + 60 * 15.0) / 1e6)


def test_account_resume_switch_and_breakdowns(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s-x.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=100, o=0, mid="a", rid="1",
              sessionId="s-x", cwd="/w/alpha"),
        entry(iso(t0 + 200), "claude-known-2", i=100, o=0, mid="b", rid="2",
              sessionId="s-x", cwd="/w/alpha"),             # alt5 로 이어 연 뒤
    ])
    make_jsonl(root / "p" / "s-y.jsonl", [
        entry(iso(t0 + 300), "claude-known-2", i=10, o=0, cr=1000, mid="c", rid="3",
              sessionId="s-y", cwd="/w/beta"),
    ])
    sessions = tmp_path / "cct-sessions.jsonl"
    write_sessions(sessions, [
        {"ts": t0, "session_id": "s-x", "label": "main", "source": "startup"},
        {"ts": t0 + 100, "session_id": "s-x", "label": "alt5", "source": "resume"},
        {"ts": t0 + 250, "session_id": "s-y", "label": "main", "source": "startup"},
    ])
    app.sessions_file = sessions
    scan_into(app, root)

    _, main = client.get("/api/account?label=main")
    _, alt5 = client.get("/api/account?label=alt5")
    assert main["summary"]["requests"] == 2 and alt5["summary"]["requests"] == 1
    assert main["summary"]["sessions"] == 2
    assert main["summary"]["input"] == 110 and main["summary"]["cache_read"] == 1000
    assert {m["model"]: m["requests"] for m in main["models"]} == {
        "claude-known-1": 1, "claude-known-2": 1}
    assert {p["project"]: p["requests"] for p in main["projects"]} == {"w/alpha": 1, "w/beta": 1}
    assert main["models"][0]["cost"] >= main["models"][-1]["cost"]      # 비용 큰 순


def test_account_splits_window_by_origin_and_titles(client, app, tmp_path, pricing):
    now = srv.now_i()
    ra, rc = now - 20 * 3600, now + 3 * 3600                      # 끝난 창(기준) + 진행 중
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "a.jsonl", [
        entry(iso(ra - 100), "claude-known-1", i=1000, o=0, mid="a", rid="1",
              sessionId="s-old", cwd="/w/a"),                       # 기준 창: 1000토큰 = 10%
    ])
    make_jsonl(root / "p" / "b.jsonl", [
        {"type": "ai-title", "sessionId": "s-mac", "aiTitle": "첫 제목"},
        entry(iso(now - 900), "claude-known-1", i=2000, o=0, mid="b", rid="2",
              sessionId="s-mac", cwd="/w/cct", gitBranch="feat/x"),
        {"type": "ai-title", "sessionId": "s-mac", "aiTitle": "  고친   제목 "},
    ])
    make_jsonl(root / "p" / "c.jsonl", [
        entry(iso(now - 800), "claude-known-1", i=1000, o=0, mid="c", rid="3",
              sessionId="s-pc", cwd="/w/blog", gitBranch="HEAD"),
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": now - 30 * 3600, "session_id": "s-old", "label": "main", "source": "startup"},
        {"ts": now - 1000, "session_id": "s-mac", "label": "main", "source": "startup", "origin": "local"},
        {"ts": now - 1000, "session_id": "s-pc", "label": "main", "source": "startup",
         "origin": "ssh:100.64.0.2"},
        {"ts": now - 500, "session_id": "s-pc", "label": "main", "source": "resume",
         "origin": "local"},                                         # resume 전(now-800) 메시지는 laptop 그대로
    ])
    app.sessions_file = tmp_path / "s.jsonl"
    app.peers = srv.PeerNames({"100.64.0.2": "laptop"})
    app.db.record_usage("main", usage5(0.10, ra), at=ra - 50)
    app.db.record_usage("main", usage5(0.45, rc), at=now - 60)      # 지금 창 45% = 로컬 30% + 그 외 15%
    scan_into(app, root)

    _, body = client.get("/api/account?label=main&days=3")
    w = next(x for x in body["windows"] if x["active"])
    # '어디서' = 실행 기기. 이 맥 대화 기록은 SSH 출처와 상관없이 이 맥이고, SSH 는 보조 칸(via)으로만 남는다.
    # 프록시 기록이 없으니 기기별 몫은 전부 토큰 추정(origin_est), 측정(origin_pct)은 비어 있다.
    assert w["origin_pct"] == {} and w["proxy_from"] is None
    assert w["origin_est"] == {"Mac 직접": pytest.approx(30.0)}
    assert w["external_pct"] == pytest.approx(15.0)
    ses = {x["session"]: x for x in body["sessions"]}
    assert ses["s-mac"]["origin"] == "Mac 직접" and ses["s-pc"]["origin"] == "Mac 직접"
    assert ses["s-pc"]["via"] == "laptop" and ses["s-mac"]["via"] is None
    assert ses["s-old"]["origin"] == "Mac 직접" and ses["s-old"]["via"] is None
    assert ses["s-mac"]["branch"] == "feat/x" and ses["s-pc"]["branch"] is None   # HEAD 는 버린다
    assert ses["s-mac"]["title"] is None and body["show_titles"] is False        # 기본은 제목을 내지 않는다
    assert {o["origin"] for o in body["origins"]} == {"Mac 직접"}

    client.post("/api/settings", {"show_titles": True})
    _, body = client.get("/api/account?label=main&days=3")
    ses = {x["session"]: x for x in body["sessions"]}
    assert ses["s-mac"]["title"] == "고친 제목"                      # 뒤 줄이 이기고 공백은 접는다
    assert client.post("/api/settings", {"show_titles": "yes"})[0] == 400

    code, sp = client.get("/api/split")
    assert code == 200 and sp["split"]["main"]["peak"] == pytest.approx(0.45)
    assert sp["split"]["main"]["origins"] == {} and sp["split"]["main"]["proxy_from"] is None
    assert sp["split"]["main"]["origins_est"]["Mac 직접"] == pytest.approx(30.0)
    assert sp["split"]["main"]["other"] == pytest.approx(15.0)


def usage7(u7, r7):
    """Ultra 요금제 응답 모양 - 5h 창이 없고 7d 만 온다."""
    return {"state": "ok", "windows": {"5h": None, "7d": {"utilization": u7, "reset": r7}}}


def test_ultra_account_splits_seven_day_window(client, app, tmp_path, pricing):
    # 7d 창이 기록 시작 전에 열려 이미 30% 를 썼다. 그 뒤 +20%p 만 출처별로 나눈다.
    # 끝난 창이 없으면 1%당 토큰을 지금 창 자신으로 잡게 되므로 그 외는 0 이 아니라 미상이어야 한다.
    now = srv.now_i()
    r7 = now + 4 * 86400                                   # 3일 전에 열린 창
    t0 = now - 10 * 3600                                   # 세션 기록 시작
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "a.jsonl", [
        entry(iso(now - 3600), "claude-known-1", i=5000, o=0, mid="a", rid="1",
              sessionId="s1", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": t0, "session_id": "s1", "label": "main", "source": "startup", "origin": "local"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage7(0.30, r7), at=t0 - 600)       # 기록 시작 직전 조회
    app.db.record_usage("main", usage7(0.50, r7), at=now - 60)
    scan_into(app, root)
    _, body = client.get("/api/account?label=main&days=3")
    assert body["window_kind"] == "7d" and body["window_sec"] == 7 * 86400
    w = next(x for x in body["windows"] if x["active"])
    assert w["kind"] == "7d" and w["peak"] == pytest.approx(0.50)
    assert w["untracked_pct"] == pytest.approx(30.0)            # 기록 전에 쓴 몫은 따로 뗀다
    assert w["origin_est"]["Mac 직접"] == pytest.approx(20.0)   # 기록 뒤 증가분을 기기별로(추정)
    assert w["external_pct"] is None                            # 끝난 창이 없어 그 외는 미상
    assert body["insights"]["per_pct_basis"] == "active"
    code, sp = client.get("/api/split")
    assert sp["split"]["main"]["kind"] == "7d" and sp["split"]["main"]["untracked"] == pytest.approx(30.0)


def test_plan_badge_auto_and_manual(client, app):
    now = srv.now_i()
    app.db.record_usage("main", usage7(0.3, now + 86400), at=now - 60)
    app.db.record_usage("alt5", usage5(0.1, now + 3600), at=now - 60)
    _, st = client.get("/api/state")
    plans = {a["label"]: a["plan"] for a in st["accounts"]}
    assert plans["main"] == {"name": "Ultra", "auto": True, "window": "7d"}
    assert plans["alt5"] == {"name": "Max", "auto": True, "window": "5h"}
    client.post("/api/settings", {"plan_usd": {"label": "main", "usd": 100}})
    client.post("/api/settings", {"plan_usd": {"label": "alt5", "usd": 20}})
    app.invalidate()
    _, st = client.get("/api/state")
    plans = {a["label"]: a["plan"] for a in st["accounts"]}
    assert plans["main"]["name"] == "Max" and plans["main"]["auto"] is False   # 설정이 자동 판정을 이긴다
    assert plans["alt5"]["name"] == "$20"


def test_window_kind_follows_latest_probe():
    # 요금제를 바꾼 날부터 따라간다 - 예전 조회에 5h 가 있어도 마지막 조회에 없으면 7d
    old = (1, 0.2, 0.1, None, 100, 200)
    new = (2, None, 0.3, None, None, 200)
    assert srv.window_kind([old]) == "5h"
    assert srv.window_kind([old, new]) == "7d"
    assert srv.window_kind([]) == "5h"


def test_ledger_attributes_external_use_to_active_source(client, app, tmp_path, pricing):
    now = srv.now_i()
    ra, rc = now - 20 * 3600, now + 3 * 3600
    t_ext = now - 2 * 3600                                  # 외부 사용이 오른 구간
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(ra - 100), "claude-known-1", i=1000, o=0, mid="a", rid="1",
              sessionId="s", cwd="/w/a"),                    # 기준 창: 1000토큰 = 10%
    ])
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 40 * 3600, "session_id": "s",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage5(0.10, ra), at=ra - 50)
    app.db.record_usage("main", usage5(0.05, rc), at=t_ext - 900)
    app.db.record_usage("main", usage5(0.25, rc), at=t_ext + 900)  # 로컬 토큰 0, +20%p 전부 외부
    log = tmp_path / "cct-token-log.jsonl"
    log.write_text("\n".join(json.dumps(x) for x in [
        {"ts": t_ext - 1200, "label": "main", "from": "ssh:100.64.0.2", "caller": "Aside Daemon"},
        {"ts": t_ext, "label": "alt5", "from": "local", "caller": "zsh"},          # 다른 계정
        {"ts": "bad", "label": "main", "from": "local"},                           # 깨진 줄
        {"ts": t_ext, "label": "main", "from": "ssh:1.2.3.4; x", "caller": "zsh"},  # 형식 밖
    ]) + "\nnot json\n", encoding="utf-8")
    app.token_log = log
    scan_into(app, root)
    _, body = client.get("/api/account?label=main&days=3")
    w = next(x for x in body["windows"] if x["active"])
    assert w["external_pct"] == pytest.approx(25.0)
    assert set(w["ext_split"]) == {"Aside (맥)"}                 # Aside 가 SSH 로 시켜도 맥에서 돈 것
    # 두 조회 사이에 관측된 +20%p 만 붙인다 - 첫 조회 전 5%p 는 시점을 몰라 바깥으로 남는다
    assert w["ext_split"]["Aside (맥)"] == pytest.approx(20.0)
    assert any("Aside (맥)" in v for v in body["ext_attr"].values())
    assert app.ledger_source({"from": "ssh:100.64.0.2", "caller": "zsh"}) == "SSH 100.64.0.2 · 원격"


def test_rescan_fills_empty_columns_of_existing_rows(tmp_path, pricing):
    # 옛 스키마 DB 의 행(at·session 비어 있음)은 로그를 다시 읽을 때 칸만 채워진다(지우지 않는다)
    db = srv.DashDB(tmp_path / "db.sqlite3")
    db.add_entries([("a:1", "2026-09-16", "claude-known-1", 10, 1, 0, 0, 0, 0.1)])
    db.add_entries([("a:1", "2026-09-16", "claude-known-1", 10, 1, 0, 0, 0, 0.1, 1700, "s1", "proj")])
    row = db.conn.execute("SELECT at, session, project FROM tokens_entries WHERE uniq='a:1'").fetchone()
    assert row == (1700, "s1", "proj") and db.tokens_count() == 1
    db.add_entries([("a:1", "2026-09-16", "claude-known-1", 10, 1, 0, 0, 0, 0.1, 9999, "s2", "other")])
    row = db.conn.execute("SELECT at, session FROM tokens_entries WHERE uniq='a:1'").fetchone()
    assert row == (1700, "s1")                                  # 채워진 칸은 덮어쓰지 않는다


def test_duplicate_key_keeps_the_completed_response(tmp_path):
    # 포크된 서브에이전트 로그가 부모 응답을 출력 도중 상태(출력 8)로 담는다 - 읽는 순서와 상관없이 완성본을 남긴다
    for order in ((8, 7226), (7226, 8)):
        db = srv.DashDB(tmp_path / ("db%d.sqlite3" % order[0]))
        for out in order:
            db.add_entries([("m:r", "2026-11-13", "claude-known-1", 3, out, 0, 0, 1000, out / 1e6)])
        row = db.conn.execute("SELECT output, cost FROM tokens_entries WHERE uniq='m:r'").fetchone()
        assert row == (7226, pytest.approx(7226 / 1e6))


def test_external_slots_subtract_local_by_message_time():
    # 10:01 10% -> 10:05 20%, 로컬 10,000 토큰은 뒤 조회 뒤(10:12)에만 - 증가분 10%p 는 전부 외부
    base = 1_700_000_100 - 1_700_000_100 % 900
    samples = [(base + 60, 0.10), (base + 300, 0.20)]
    local = [(base + 720, 10_000)]
    slots = srv.external_slots(samples, local, 1000)
    assert sum(slots.values()) == pytest.approx(10.0)
    assert sum(srv.external_slots(samples, [(base + 200, 10_000)], 1000).values()) == 0   # 사이에 쓴 건 뺀다


def test_ledger_attributes_even_without_local_calibration(client, app, tmp_path):
    # 로컬 사용이 한 번도 없는 계정(장부 출처만 쓰는 계정)도 장부 귀속은 돼야 한다
    now = srv.now_i()
    rc = now + 3 * 3600
    t1 = now - 2 * 3600
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 40 * 3600, "session_id": "other",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("alt5", usage5(0.10, rc), at=t1 - 900)
    app.db.record_usage("alt5", usage5(0.30, rc), at=t1 + 900)
    log = tmp_path / "cct-token-log.jsonl"
    log.write_text(json.dumps({"ts": t1 - 1200, "label": "alt5", "from": "local",
                               "caller": "Aside Daemon"}) + "\n", encoding="utf-8")
    app.token_log = log
    _, body = client.get("/api/account?label=alt5&days=3")
    w = next(x for x in body["windows"] if x["active"])
    assert body["insights"]["tokens_per_pct"] is None
    assert w["ext_split"].get("Aside (맥)") == pytest.approx(20.0)


def test_external_unknown_when_token_scan_off(client, app, tmp_path):
    now = srv.now_i()
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 6 * 3600, "session_id": "x",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage5(0.30, now + 3600), at=now - 60)
    app.tokens_enabled = False                                  # --no-tokens: requests=0 이 '안 씀'이 아니다
    _, body = client.get("/api/account?label=main")
    assert body["windows"][0]["external_pct"] is None
    app.tokens_enabled = True
    app.scanner = srv.TokenScanner(app.db, tmp_path / "none", enabled=False)   # 스캔이 한 번도 안 끝남
    _, body = client.get("/api/account?label=main")
    assert body["windows"][0]["external_pct"] is None


def test_account_hides_windows_that_ended_before_the_period(client, app, tmp_path):
    now = srv.now_i()
    old_r7, cur_r7 = now - 10 * 86400, now + 4 * 86400        # 10일 전에 끝난 창, 지금 창
    app.sessions_file = tmp_path / "s.jsonl"
    write_sessions(app.sessions_file, [])
    app.db.record_usage("main", usage7(1.0, old_r7), at=old_r7 - 3600)
    app.db.record_usage("main", usage7(0.2, cur_r7), at=now - 60)
    _, body = client.get("/api/account?label=main&days=7")
    assert [w["reset"] for w in body["windows"]] == [cur_r7]
    assert body["insights"]["limit_hits"] == 0                  # 기간 밖 한도 도달은 세지 않는다


def test_window_kind_skips_weekly_blocked_probe():
    # 주간 한도에 막힌 Max 도 5h 창이 빠진다 - 7d 100% 조회만 보고 Ultra 로 단정하지 않는다
    max_ok = (1, 0.2, 0.6, None, 100, 200)
    blocked = (2, None, 1.0, None, None, 200)
    assert srv.window_kind([max_ok, blocked]) == "5h"
    assert srv.window_kind([blocked]) == "7d"


def test_tailnet_names_prefer_machine_name():
    data = {"Self": {"HostName": "mac", "DNSName": "mac.tail.ts.net.", "TailscaleIPs": ["100.64.0.1"]},
            "Peer": {"a": {"HostName": "laptop", "DNSName": "laptop.tail.ts.net.", "TailscaleIPs": ["100.64.0.2"]},
                     "b": {"HostName": "laptop", "DNSName": "laptop-1.tail.ts.net.", "TailscaleIPs": ["100.64.0.3"]},
                     "c": {"HostName": "DESKTOP-ABC123", "DNSName": "home-pc.tail.ts.net.",
                           "TailscaleIPs": ["100.64.0.4"]},
                     "d": {"HostName": "nodns", "TailscaleIPs": ["100.64.0.5"]}}}
    assert srv.tailnet_names(data) == {"100.64.0.1": "mac", "100.64.0.2": "laptop", "100.64.0.3": "laptop-1",
                                       "100.64.0.4": "home-pc", "100.64.0.5": "nodns"}


def test_peer_names_runs_tailscale_as_cli(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["env"] = kw.get("env") or {}
        class R:
            returncode = 0
            stdout = json.dumps({"Self": {"DNSName": "mac.t.ts.net.", "TailscaleIPs": ["100.64.0.1"]}})
        return R()
    monkeypatch.setattr(srv.shutil, "which", lambda b: "/bin/tailscale")
    monkeypatch.setattr(srv.subprocess, "run", fake_run)
    assert srv.PeerNames()._load() == {"100.64.0.1": "mac"}
    assert seen["env"].get("TAILSCALE_BE_CLI") == "1"   # 앱 번들 CLI 가 launchd 에서 GUI 를 띄우지 않게


def test_session_origins_loader_rejects_bad_values(tmp_path):
    f = tmp_path / "s.jsonl"
    write_sessions(f, [
        {"ts": 1, "session_id": "a", "label": "main", "origin": "ssh:100.64.0.9"},
        {"ts": 1, "session_id": "b", "label": "main", "origin": "ssh:1.2.3.4; rm -rf"},
        {"ts": 1, "session_id": "c", "label": "main"},
    ])
    got = srv.load_session_origins(f)
    assert got == {"a": [(1, "ssh:100.64.0.9")], "b": [(1, None)], "c": [(1, None)]}
    # resume 한 기기는 그 뒤 메시지에만 - 앞 메시지는 처음 출처(없으면 미상) 그대로
    marks = [(100, None), (200, "ssh:100.64.0.9"), (300, "local")]
    assert [srv.origin_at(marks, t) for t in (150, 250, 350, 50)] == [None, "ssh:100.64.0.9", "local", None]
    names = srv.PeerNames({})
    assert names.name("ssh:100.64.0.9") == "SSH 100.64.0.9" and names.name(None) == "Mac (출처 기록 전)"


def test_account_bad_label_and_no_log(client, app):
    code, body = client.get("/api/account?label=BAD!")
    assert code == 400 and body["error"]["code"] == "bad_label"
    code, body = client.get("/api/account?label=main")                # 훅 기록 없음
    assert code == 200 and body["sessions"] == [] and body["summary"]["requests"] == 0


def test_account_rate_limit_events(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s-main.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", mid="a", rid="1", sessionId="s-main", cwd="/w/a"),
        entry(iso(t0 + 90), "<synthetic>", i=0, o=0, mid="e1", rid="e1", sessionId="s-main",
              cwd="/w/a", isApiErrorMessage=True, error="rate_limit",
              quotaLimits={"status": "rejected", "rateLimitType": "five_hour",
                           "resetsAt": t0 + 7200}),
    ])
    make_jsonl(root / "p" / "s-other.jsonl", [
        entry(iso(t0 + 95), "<synthetic>", i=0, o=0, mid="e2", rid="e2", sessionId="s-o",
              cwd="/w/a", isApiErrorMessage=True, error="rate_limit",
              quotaLimits={"status": "rejected", "rateLimitType": "seven_day",
                           "resetsAt": t0 + 9000}),
    ])
    sessions = tmp_path / "cct-sessions.jsonl"
    write_sessions(sessions, [
        {"ts": t0, "session_id": "s-main", "label": "main", "source": "startup"},
        {"ts": t0, "session_id": "s-o", "label": "alt5", "source": "startup"},
    ])
    app.sessions_file = sessions
    scan_into(app, root)
    _, main = client.get("/api/account?label=main")
    assert main["limits"] == [{"at": t0 + 90, "session": "s-main", "kind": "five_hour",
                             "resets_at": t0 + 7200}]
    assert main["sessions"][0]["limit_errors"] == 1
    assert main["summary"]["requests"] == 1                     # 에러 줄은 토큰 집계 제외


def usage5(u5, r5, u7=0.5):
    return {"state": "ok", "windows": {"5h": {"utilization": u5, "reset": r5},
                                       "7d": {"utilization": u7, "reset": r5 + 86400}}}


def test_account_windows_and_timeline(client, app, tmp_path, pricing):
    now = srv.now_i()
    r_old, r_cur = now - 3600, now + 4 * 3600 + 1800     # 지난 창(끝남) / 진행 중 창(겹치지 않음)
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(r_old - 4000), "claude-known-1", i=1000, o=0, mid="a", rid="1",
              sessionId="s", cwd="/w/a"),
        entry(iso(r_old - 3000), "claude-known-1", i=1000, o=0, mid="b", rid="2",
              sessionId="s", cwd="/w/a"),
        entry(iso(now - 600), "claude-known-2", i=500, o=0, mid="c", rid="3",
              sessionId="s", cwd="/w/a"),
        entry(iso(r_old - 2000), "<synthetic>", i=0, o=0, mid="e", rid="e",
              sessionId="s", cwd="/w/a", isApiErrorMessage=True, error="rate_limit",
              quotaLimits={"rateLimitType": "five_hour", "resetsAt": r_old}),
    ])
    sessions = tmp_path / "cct-sessions.jsonl"
    write_sessions(sessions, [{"ts": r_old - 18000, "session_id": "s", "label": "main",
                               "source": "startup"}])
    app.sessions_file = sessions
    for at, u in ((r_old - 5000, 0.10), (r_old - 2500, 1.0), (r_old - 100, 1.0)):
        app.db.record_usage("main", usage5(u, r_old), at=at)
    app.db.record_usage("main", usage5(0.30, r_cur), at=now - 60)
    app.db.record_usage("alt5", usage5(0.99, r_cur), at=now - 60)   # 다른 계정은 무관
    scan_into(app, root)

    _, body = client.get("/api/account?label=main&days=2")
    wins = body["windows"]
    assert [w["reset"] for w in wins] == [r_cur, r_old]              # 최근 창 먼저
    cur, old = wins
    assert cur["start"] == r_cur - 18000 and cur["active"] is True
    assert cur["peak"] == pytest.approx(0.30) and cur["hit_at"] is None
    assert cur["requests"] == 1 and cur["input"] == 500
    assert old["peak"] == pytest.approx(1.0) and old["active"] is False
    assert old["hit_at"] == r_old - 2500           # 100% 기록과 첫 한도 에러 중 이른 쪽
    assert old["requests"] == 2 and old["sessions"] == 1

    assert [h[0] for h in body["history"]] == [r_old - 5000, r_old - 2500, r_old - 100,
                                               now - 60]
    buckets = body["buckets"]
    assert body["bucket_sec"] == 900
    assert sum(b["tokens"] for b in buckets) == 2500
    assert all(b["at"] % 900 == 0 for b in buckets)
    assert {m for b in buckets for m in b["models"]} == {"claude-known-1", "claude-known-2"}


def test_account_insights(client, app, tmp_path, pricing):
    now = srv.now_i()
    ra, rb, rc = now - 30 * 3600, now - 20 * 3600, now + 3 * 3600    # 끝난 창 2개 + 진행 중
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(ra - 100), "claude-known-1", i=1000, o=0, mid="a", rid="1",
              sessionId="s", cwd="/w/a"),                         # A: 1000토큰 -> 10%
        entry(iso(rb - 100), "claude-known-1", i=1000, o=0, mid="b", rid="2",
              sessionId="s", cwd="/w/a"),                         # B: 1000토큰 -> 30%
        entry(iso(now - 700), "claude-known-1", i=0, o=0, cr=3000, mid="c", rid="3",
              sessionId="s", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 40 * 3600, "session_id": "s",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage5(0.10, ra), at=ra - 50)
    app.db.record_usage("main", usage5(0.30, rb), at=rb - 50)
    app.db.record_usage("main", usage5(0.20, rc), at=now - 1200)
    app.db.record_usage("main", usage5(0.40, rc), at=now - 600)
    scan_into(app, root)

    _, body = client.get("/api/account?label=main&days=3")
    ins = body["insights"]
    assert ins["tokens_per_pct"] == pytest.approx(100.0)           # 가장 순수한 창(A) 기준
    wins = {w["reset"]: w for w in body["windows"]}
    assert wins[ra]["external_pct"] == pytest.approx(0.0)
    assert wins[rb]["external_pct"] == pytest.approx(20.0)         # 30% 중 10% 만 로컬
    assert ins["external_share"] == pytest.approx(20.0 / 40.0)     # 끝난 창 기준
    assert ins["eta_5h"] == now - 600 + 1800                       # 최근 두 점 기울기
    assert ins["cache_read_share"] == pytest.approx(3000 / 5000)
    assert ins["limit_hits"] == 0


def test_account_session_requests(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=10, o=5, cc=(100, 0), cr=1000, mid="a",
              rid="1", sessionId="s", cwd="/w/a"),
        entry(iso(t0 + 120), "claude-known-1", i=20, o=6, mid="b", rid="2",
              sessionId="s", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": t0, "session_id": "s", "label": "main", "source": "startup"},
        {"ts": t0 + 90, "session_id": "s", "label": "alt5", "source": "resume"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)
    code, body = client.get("/api/account?label=main&session=s")
    assert code == 200
    assert body["requests"] == [{"at": t0 + 60, "model": "claude-known-1", "input": 10,
                                 "output": 5, "cache_create": 100, "cache_read": 1000,
                                 "cost": pytest.approx((10 * 3 + 5 * 15 + 100 * 3.75
                                                        + 1000 * 0.3) / 1e6),
                                 "estimated_from": "claude-known"}]
    code, body = client.get("/api/account?label=main&session=bad/../x")
    assert code == 400


def test_account_window_without_local_use_is_all_external(client, app, tmp_path):
    now = srv.now_i()
    r = now + 3600
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 6 * 3600, "session_id": "other",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"                        # 훅은 설치돼 있음
    app.db.record_usage("alt5", usage5(0.23, r), at=now - 5400)
    app.db.record_usage("alt5", usage5(1.0, r), at=now - 600)
    _, body = client.get("/api/account?label=alt5")
    assert body["insights"]["tokens_per_pct"] is None              # 보정할 로컬 창 없음
    assert body["windows"][0]["external_pct"] == pytest.approx(100.0)


def test_account_windows_before_hook_are_unknown(client, app, tmp_path):
    now = srv.now_i()
    r_old, r_cur = now - 20 * 3600, now + 3600
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 16200, "session_id": "s",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage5(0.40, r_old), at=r_old - 100)   # 훅 기록 전 창
    app.db.record_usage("main", usage5(0.10, r_cur), at=now - 60)
    _, body = client.get("/api/account?label=main")
    wins = {w["reset"]: w for w in body["windows"]}
    assert wins[r_old]["external_pct"] is None                       # 귀속 불가 - 추정 안 함
    assert wins[r_cur]["external_pct"] == pytest.approx(10.0)
    assert body["tracking_since"] == now - 16200
    assert body["insights"]["external_share"] is None


def month_start_epoch() -> int:
    t = time.localtime()
    return int(time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1)))


def test_plan_price_setting_and_month_multiple(client, app, tmp_path, pricing):
    ms = month_start_epoch()
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(ms - 3600), "claude-known-1", i=0, o=100000, mid="a", rid="1",
              sessionId="s", cwd="/w/a"),                         # 지난달 - 제외
        entry(iso(ms + 60), "claude-known-1", i=0, o=200000, mid="b", rid="2",
              sessionId="s", cwd="/w/a"),                         # 이번 달 $3.00
    ])
    write_sessions(tmp_path / "s.jsonl", [{"ts": ms - 7200, "session_id": "s",
                                           "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)

    _, body = client.get("/api/account?label=main&days=60")
    assert body["plan"] == {"usd": None, "month_cost": pytest.approx(3.0), "multiple": None}

    code, out = client.post("/api/settings", {"plan_usd": {"label": "main", "usd": 20}})
    assert code == 200 and out["settings"]["plan_usd"] == {"main": 20}
    _, body = client.get("/api/account?label=main&days=60")
    assert body["plan"]["usd"] == 20 and body["plan"]["multiple"] == pytest.approx(0.15)

    for bad in ({"label": "BAD!", "usd": 20}, {"label": "main", "usd": -1},
                {"label": "main", "usd": "20"}, {"label": "main", "usd": 100000}):
        code, _ = client.post("/api/settings", {"plan_usd": bad})
        assert code == 400
    code, out = client.post("/api/settings", {"plan_usd": {"label": "main", "usd": None}})
    assert code == 200 and out["settings"]["plan_usd"] == {}                 # 해제

    client.post("/api/settings", {"plan_usd": {"label": "main", "usd": 200}})
    again = srv.State(app.state.path)                                         # 재기동 후 유지
    assert again.settings_view()["plan_usd"] == {"main": 200}


def _passive_setup(app, tmp_path, sid="s", label="main", five=42, seven=7):
    now = srv.now_i()
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 3 * 3600, "session_id": "s",
                                           "label": label, "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    live = tmp_path / "statusline.json"
    live.write_text(json.dumps({
        "session_id": sid, "model": {"display_name": "Opus"},
        "rate_limits": {"five_hour": {"used_percentage": five, "resets_at": now + 3600},
                        "seven_day": {"used_percentage": seven, "resets_at": now + 86400}}}),
        encoding="utf-8")
    app.live_file = live
    app.next_auto_at = None                                  # 전체 자동 갱신은 꺼 둔다
    return now


def wait_account_usage(app, label, timeout=1.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        usage = app.state.account(label).get("usage")
        if usage and usage.get("source") == "statusline":
            return usage
        time.sleep(0.05)
    return None


def test_statusline_updates_session_account_without_probe(app, tmp_path):
    app.state.set_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.1, "reset": 1, "status": "allowed"},
        "7d_oi": {"utilization": 0.33, "reset": 2, "status": "allowed"}}})
    now = _passive_setup(app, tmp_path)
    app.start_scheduler()
    usage = wait_account_usage(app, "main")
    assert usage is not None
    w = usage["windows"]
    assert w["5h"]["utilization"] == pytest.approx(0.42) and w["5h"]["reset"] == now + 3600
    assert w["7d"]["utilization"] == pytest.approx(0.07)
    assert w["7d_oi"]["utilization"] == pytest.approx(0.33)      # statusline 에 없는 창은 유지
    assert calls_of(app, "usage") == []                           # 실호출 0회
    assert [h[0] for h in app.db.label_history("main", now - 60)] != []
    n = app.db.history_count()
    time.sleep(0.2)
    assert app.db.history_count() == n                            # 파일이 그대로면 다시 안 적는다


def test_statusline_unknown_session_or_label_ignored(app, tmp_path):
    _passive_setup(app, tmp_path, sid="other")                    # 훅 기록에 없는 세션
    app.start_scheduler()
    assert wait_account_usage(app, "main", timeout=0.5) is None
    _passive_setup(app, tmp_path, label="ghost")                  # 지갑에 없는 라벨
    assert wait_account_usage(app, "ghost", timeout=0.5) is None
    assert calls_of(app, "usage") == []


def test_statusline_older_than_last_probe_is_ignored_and_dated_by_mtime(app, tmp_path):
    now = _passive_setup(app, tmp_path, five=99)
    os.utime(app.live_file, (now - 7200, now - 7200))          # 2시간 전에 쓰인 캐시
    app.state.set_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.2, "reset": now + 100, "status": "allowed"}}})   # 방금 프로브
    app.start_scheduler()
    assert wait_account_usage(app, "main", timeout=0.5) is None   # 더 새 프로브를 덮지 않는다
    app.state.set_usage("main", {"state": "ok", "windows": {}}, at=now - 9000)     # 프로브가 더 옛날
    app._passive_seen = None
    usage = wait_account_usage(app, "main")
    assert usage is not None and app.state.account("main")["usage_at"] == now - 7200
    assert [h[0] for h in app.db.label_history("main", now - 8000)] == [now - 7200]


def test_reserved_names_are_not_labels():
    # 목록이 cct.sh·app.js 와 같은지는 tests/repo_test.py 가 본다. 여기서는 서버가 그 목록으로 거부하는지만 본다.
    assert srv.RESERVED and not [name for name in srv.RESERVED if srv.valid_label(name)]


# ---------------------------------------------------------------- 폴백

RUN_A = "a1b2c3d4e5f60718"
RUN_B = "0f1e2d3c4b5a6978"


def test_fallback_get_fake(client):
    code, body = client.get("/api/fallback")
    assert code == 200
    labels = [(e["label"], e["included"]) for e in body["order"]]
    # 지갑에 있는데 order 에 없는 spare 는 끝에 포함으로 붙는다
    assert labels == [("main", True), ("alt4", True), ("alt5", True), ("alt2", False),
                      ("alt4b", True), ("team", True), ("spare", True)]
    blocked = {e["label"]: e["blocked"] for e in body["order"]}
    assert blocked["alt5"]["reason"] == "rate_limit" and blocked["alt5"]["until"] > body["now"]
    assert blocked["main"] is None
    runs = {r["run"]: r for r in body["runs"]}
    assert set(runs) == {RUN_A, RUN_B}
    assert runs[RUN_B]["label"] == "alt4" and runs[RUN_B]["project"] == "api-server"
    assert [h["reason"] for h in runs[RUN_B]["history"]] == ["start", "rate_limit"]
    assert all("/" not in (r["project"] or "") for r in body["runs"])


def test_fallback_writes_need_write_header(client):
    for path, payload in (("/api/fallback/order", {"reset": True}),
                          ("/api/fallback/switch", {"label": "main", "all": True}),
                          ("/api/fallback/unblock", {"label": "alt5"})):
        code, body = client.post(path, payload)
        assert code == 403, path
        assert body["error"]["code"] == "write_disabled"


def test_fallback_order_fake(client, app):
    code, body = client.post("/api/fallback/order", {"labels": ["alt4", "main"]}, WRITE)
    assert code == 200 and body["ok"] is True
    order = [(e["label"], e["included"]) for e in body["fallback"]["order"]]
    assert order[:2] == [("alt4", True), ("main", True)]
    assert all(inc is False for _, inc in order[2:])
    assert calls_of(app, "fallback")[-1]["args"] == ["fallback", "order", "alt4", "main", "--json"]
    code, body = client.post("/api/fallback/order", {"reset": True}, WRITE)
    assert code == 200
    assert [e["label"] for e in body["fallback"]["order"]] == sorted(
        ["main", "alt4", "alt5", "alt2", "alt4b", "team", "spare"])
    assert all(e["included"] for e in body["fallback"]["order"])
    for bad in ({"labels": []}, {"labels": ["main", "main"]}, {"labels": ["Bad!"]},
                {"labels": "main"}, {}, {"labels": ["fallback"]}):
        code, body = client.post("/api/fallback/order", bad, WRITE)
        assert code == 400, bad


def test_fallback_switch_and_unblock_fake(client, app):
    code, body = client.post("/api/fallback/switch", {"label": "team", "runs": [RUN_A]}, WRITE)
    assert code == 200 and body["ok"] is True
    assert body["result"] == {"label": "team", "marked": [RUN_A], "skipped": []}
    forced = {r["run"]: r["force"] for r in body["fallback"]["runs"]}
    assert forced[RUN_A] == "team" and forced[RUN_B] is None
    code, body = client.post("/api/fallback/switch", {"label": "main", "all": True}, WRITE)
    assert code == 200 and sorted(body["result"]["marked"]) == sorted([RUN_A, RUN_B])
    code, body = client.post("/api/fallback/switch", {"label": "main", "runs": ["ffffffffffffffff"]}, WRITE)
    assert code == 200 and body["ok"] is False and body["result"]["skipped"] == ["ffffffffffffffff"]
    code, body = client.post("/api/fallback/switch", {"label": "alt5", "all": True}, WRITE)
    assert code == 409    # 막힌 계정
    for bad in ({"label": "main"}, {"label": "main", "runs": []}, {"label": "main", "runs": ["x"]},
                {"label": "main", "runs": [RUN_A], "all": True}):
        code, _ = client.post("/api/fallback/switch", bad, WRITE)
        assert code == 400, bad
    code, body = client.post("/api/fallback/unblock", {"label": "alt5"}, WRITE)
    assert code == 200
    assert {e["label"]: e["blocked"] for e in body["fallback"]["order"]}["alt5"] is None


def test_fallback_real_cct_contract(tmp_path):
    """서버 파서와 실제 cct.sh 출력의 계약 - 임시 HOME·가짜 토큰, 네트워크 없음."""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    wallet = home / ".claude" / "tokens.env"
    wallet.write_text("CCT_TOKEN_ALPHA=fake-a\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n"
                      "CCT_TOKEN_BETA=fake-b\n#cctlabel:CCT_TOKEN_BETA=beta\n", encoding="utf-8")
    os.chmod(wallet, 0o600)
    cct = srv.Cct(HERE.parent.parent / "cct.sh", home=home)
    data, r = cct.fallback_show()
    assert r.rc == 0, r.err
    assert [e["label"] for e in data["order"]] == ["alpha", "beta"] and data["runs"] == []
    data, r = cct.fallback_order(["beta"])
    assert r.rc == 0, r.err
    assert [(e["label"], e["included"]) for e in data["order"]] == [("beta", True), ("alpha", False)]
    data, r = cct.fallback_switch("beta", ["0123456789abcdef"])
    assert r.rc == 1 and data == {"label": "beta", "marked": [], "skipped": ["0123456789abcdef"]}
    data, r = cct.fallback_unblock("beta")
    assert r.rc == 0 and data["order"][0]["blocked"] is None
    assert "fake-a" not in json.dumps(data)


def test_fallback_accepts_existing_legacy_reserved_label(client, app):
    # 예약어가 되기 전에 등록한 'fallback' 라벨도 지갑에 있으면 순서·해제·전환 대상으로 받는다.
    fake = app.fake_cct
    fake.accounts["fallback"] = {"has_token": True}
    fake.order.append("fallback")
    code, body = client.post("/api/fallback/order", {"labels": ["fallback", "main"]}, WRITE)
    assert code == 200, body
    assert body["fallback"]["order"][0] == {"label": "fallback", "included": True, "blocked": None}
    code, body = client.post("/api/fallback/unblock", {"label": "fallback"}, WRITE)
    assert code == 200, body
    code, body = client.post("/api/fallback/switch", {"label": "fallback", "runs": [RUN_A]}, WRITE)
    assert code == 200 and body["result"]["marked"] == [RUN_A], body
    # 새 등록(add)은 여전히 예약어를 거부한다
    code, body = client.post("/api/add", {"label": "fallback", "token": "x"}, WRITE)
    assert code == 400


@pytest.mark.parametrize("model,tokens,usd", [
    ("claude-opus-5-6", {"input": 10**6}, 4.0),
    ("claude-opus-5-6", {"output": 10**6}, 20.0),
    ("claude-opus-5-6", {"cache_5m": 10**6}, 5.0),
    ("claude-opus-5-6", {"cache_1h": 10**6}, 8.0),
    ("claude-opus-5-6", {"cache_read": 10**6}, 0.2),
    ("claude-sonnet-5-6", {"input": 10**6}, 2.0),
    ("claude-sonnet-5-6", {"output": 10**6}, 10.0),
    ("claude-sonnet-5-6", {"cache_5m": 10**6}, 2.5),
    ("claude-sonnet-5-6", {"cache_1h": 10**6}, 4.0),
    ("claude-sonnet-5-6", {"cache_read": 10**6}, 0.1),
    ("claude-opus-5-5", {"input": 10**6}, 4.0),          # 5.5 는 5 와 단가가 다르다 - 자기 항목이 이겨야 한다
    ("claude-opus-5-20260101", {"input": 10**6}, 5.0),
    ("claude-sonnet-5-5", {"cache_read": 10**6}, 0.1),
    ("claude-fable-5-2", {"output": 10**6}, 40.0),
    ("claude-fable-5-20260301", {"output": 10**6}, 50.0),   # 날짜 앞자리를 5.2 의 2 로 읽지 않는다
    ("claude-opus-4-8", {"output": 10**6}, 25.0),
    ("claude-opus-4-1-20250805", {"input": 10**6}, 15.0),
    ("claude-haiku-5-5", {"input": 50_000, "cache_read": 40_000}, 0.0054),   # 10만 이하 기본 단가
    ("claude-haiku-5-5", {"input": 50_000, "cache_read": 60_000}, 0.028),    # 10만 초과는 요청 전체가 장문 단가
])
def test_pricing_table_current_models(model, tokens, usd):
    assert srv.entry_cost(model, tokens, None) == pytest.approx(usd)


@pytest.mark.parametrize("model,source", [
    ("claude-opus-5-7", "claude-opus-5"),                 # 새 버전이 옛 항목으로 떨어졌다
    ("claude-opus-5-7-20270301", "claude-opus-5"),
    ("claude-opus-5-7[1m]", "claude-opus-5"),
    ("claude-opus-5-10", "claude-opus-5"),
    ("claude-opus-50", "claude-opus-5"),
    ("claude-sonnet-4-7", "claude-sonnet-4"),
    ("claude-opus-5-mini", "claude-opus-5"),              # 같은 버전으로 확인되지 않는 이름
    ("claude-opus-5-6", None),
    ("claude-haiku-4-5-20251001", None),                  # 날짜
    ("claude-haiku-4-5@20251001", None),
    ("claude-opus-4-20250514", None),
    ("claude-fable-5-20260301", None),
    ("claude-fable-5-20", "claude-fable-5-2"),
    ("claude-opus-4-0", None),                            # 별칭
    ("claude-sonnet-5-latest", None),
    ("claude-opus-5-6[1m]", None),
    ("claude-opus-4-1-20250805", None),                   # 공식 가격표에 자기 줄이 있는 옛 모델
    ("claude-sonnet-4-5-20250929", None),
    ("claude-sonnet-4-6", None),
    ("claude-nova-1", None), ("gpt-6", None), ("", None),  # 단가 미상은 추정이 아니다
])
def test_estimated_from(model, source):
    assert srv.estimated_from(model) == source


def test_tokens_payload_marks_estimates_and_keeps_them_in_total(app):
    today = datetime.date.today().isoformat()
    tok = {"input": 10**6}
    app.db.add_entries([(m, today, m, 10**6, 0, 0, 0, 0, srv.entry_cost(m, tok, None))
                        for m in ("claude-opus-5-7", "claude-opus-5-6", "claude-nova-1")])
    body = app._tokens_payload(30)
    assert body["total"]["cost"] == pytest.approx(5.0 + 4.0)      # 옛 단가 금액도 합계에 남는다
    assert body["total"]["unknown"] == 1
    for rows in (body["models"], body["days"][0]["models"]):
        assert {r["model"]: r.get("estimated_from") for r in rows} == {
            "claude-opus-5-7": "claude-opus-5", "claude-opus-5-6": None, "claude-nova-1": None}


def test_adding_price_entry_recosts_history_and_clears_estimate(app, tmp_path, monkeypatch):
    today = datetime.date.today().isoformat()
    model = "claude-opus-5-7"
    app.db.add_entries([("x", today, model, 10**6, 0, 0, 0, 0, srv.entry_cost(model, {"input": 10**6}, None))])
    app.db.meta_set("pricing_version", srv.pricing_version())
    before = app._tokens_payload(30)
    assert before["total"]["cost"] == pytest.approx(5.0)
    assert before["models"][0]["estimated_from"] == "claude-opus-5"
    monkeypatch.setitem(srv.PRICING, model, srv._p(3.0, 15.0, 0.1))
    srv.price_match.cache_clear()
    srv.TokenScanner(app.db, tmp_path / "none")                    # 다음 기동
    after = app._tokens_payload(30)
    assert after["total"]["cost"] == pytest.approx(3.0)
    assert "estimated_from" not in after["models"][0]


def test_account_marks_estimates(client, app, tmp_path):
    now = srv.now_i()
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(now - 60), "claude-opus-5-7", mid="a", rid="1", sessionId="s", cwd="/w/a"),
        entry(iso(now - 50), "claude-opus-5-6", mid="b", rid="2", sessionId="s", cwd="/w/a")])
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 3600, "session_id": "s", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)
    want = {"claude-opus-5-7": "claude-opus-5", "claude-opus-5-6": None}
    _, body = client.get("/api/account?label=main&days=7")
    assert body["estimated"] == {"claude-opus-5-7": "claude-opus-5"}
    assert {m["model"]: m.get("estimated_from") for m in body["models"]} == want
    _, body = client.get("/api/account?label=main&days=7&session=s")
    assert {r["model"]: r.get("estimated_from") for r in body["requests"]} == want


def test_account_estimate_covers_month_cost_outside_days(client, app, tmp_path, monkeypatch):
    # 이번 달 금액은 조회 기간보다 길 수 있다 - 기간 밖 추정 모델도 알린다
    now = month_start_epoch() + 25 * 86400
    monkeypatch.setattr(srv, "now_i", lambda: now)
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(now - 20 * 86400), "claude-opus-5-7", mid="a", rid="1", sessionId="s", cwd="/w/a")])
    write_sessions(tmp_path / "s.jsonl", [{"ts": now - 21 * 86400, "session_id": "s", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)
    _, body = client.get("/api/account?label=main&days=1")
    assert body["models"] == [] and body["plan"]["month_cost"] > 0
    assert body["estimated"] == {"claude-opus-5-7": "claude-opus-5"}


def test_account_estimate_covers_proxy_only_month_cost(client, app, tmp_path, monkeypatch):
    now = month_start_epoch() + 25 * 86400
    monkeypatch.setattr(srv, "now_i", lambda: now)
    log = tmp_path / "proxy.jsonl"
    write_proxy_log(log, [{"ts": now - 20 * 86400, "label": "main", "rid": "r", "device": "pc-one",
                           "model": "claude-opus-5-7", "status": 200, "in": 1000, "out": 100}])
    assert srv.proxy_ingest(app.db, log) == 1
    _, body = client.get("/api/account?label=main&days=1")
    assert body["models"] == [] and body["plan"]["month_cost"] > 0
    assert body["estimated"] == {"claude-opus-5-7": "claude-opus-5"}


@pytest.mark.parametrize("reset_after,shown", [(300, False), (900, True)])
def test_account_estimate_only_for_amounts_on_screen(client, app, tmp_path, monkeypatch, reset_after, shown):
    # 지난달 요청이라 그 창이 표에 남을 때만 화면의 금액에 든다(조회 시작 = 월초 + 600초)
    ms = month_start_epoch()
    monkeypatch.setattr(srv, "now_i", lambda: ms + 600 + 86400)
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(ms - 1800), "claude-opus-5-7", mid="a", rid="1", sessionId="s", cwd="/w/a")])
    write_sessions(tmp_path / "s.jsonl", [{"ts": ms - 3600, "session_id": "s", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)
    app.db.record_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.2, "reset": ms + reset_after}}}, at=ms - 60)
    _, body = client.get("/api/account?label=main&days=1")
    assert body["plan"]["month_cost"] == 0 and body["models"] == []
    assert any(w["cost"] > 0 for w in body["windows"]) is shown
    assert body["estimated"] == ({"claude-opus-5-7": "claude-opus-5"} if shown else {})


# ---------------------------------------------------------------- 외부 서비스 기록 폴더

SVC_TOP_KEYS = {"type", "timestamp", "sessionId", "requestId", "uuid", "isApiErrorMessage", "error",
                "model", "costUSD", "cwd", "gitBranch", "quotaLimits"}
SVC_MSG_KEYS = {"id", "model", "usage"}
SVC_QUOTA_KEYS = {"rateLimitType", "resetsAt"}


def svc_strip(obj: dict) -> dict:
    """README 규약의 화이트리스트대로 줄을 줄인다(내보내는 쪽이 할 일을 시험에서 흉내)."""
    out = {k: v for k, v in obj.items() if k in SVC_TOP_KEYS}
    if isinstance(obj.get("message"), dict):
        out["message"] = {k: v for k, v in obj["message"].items() if k in SVC_MSG_KEYS}
    if isinstance(out.get("quotaLimits"), dict):
        out["quotaLimits"] = {k: v for k, v in out["quotaLimits"].items() if k in SVC_QUOTA_KEYS}
    return out


def svc_full_lines(sid: str, at: int, i: int = 2000) -> list:
    """본문이 든 원본 모양: 사용자 줄, 본문이 든 assistant 줄, 제목, 한도 에러."""
    a = entry(iso(at), "claude-known-1", i=i, o=40, cc=(10, 5), cr=300, mid="m-" + sid,
              rid="r-" + sid, sessionId=sid, cwd="/tmp/hindsight-x", gitBranch="main",
              uuid="u-" + sid, toolUseResult={"stdout": "secret body"})
    a["message"]["content"] = [{"type": "text", "text": "secret body"}]
    return [
        {"type": "user", "sessionId": sid, "timestamp": iso(at - 5),
         "message": {"role": "user", "content": "secret prompt"}},
        a,
        {"type": "ai-title", "sessionId": sid, "aiTitle": "secret title"},
        entry(iso(at + 30), "<synthetic>", i=0, o=0, mid="e-" + sid, rid="e-" + sid,
              sessionId=sid, cwd="/tmp/hindsight-x", isApiErrorMessage=True, error="rate_limit",
              uuid="ue-" + sid,
              quotaLimits={"status": "rejected", "rateLimitType": "five_hour",
                           "resetsAt": at + 7200}),
    ]


def make_service(base: Path, name: str, files: dict, sessions: list) -> Path:
    d = base / name
    for rel, lines in files.items():
        make_jsonl(d / "projects" / rel, [svc_strip(l) for l in lines])
    d.mkdir(parents=True, exist_ok=True)
    write_sessions(d / "sessions.jsonl", sessions)
    return d


def test_service_whitelist_copy_parses_same(tmp_path, pricing):
    full = tmp_path / "full" / "s1.jsonl"
    lines = svc_full_lines("s1", srv.now_i() - 600)
    make_jsonl(full, lines)
    copy = tmp_path / "copy" / "s1.jsonl"
    make_jsonl(copy, [svc_strip(l) for l in lines])
    ev_full, ev_copy = [], []
    rows_full = srv.parse_claude_jsonl(full, ev_full, {})
    rows_copy = srv.parse_claude_jsonl(copy, ev_copy, {})
    assert rows_full and rows_full == rows_copy
    assert ev_full and ev_full == ev_copy
    assert "secret" not in copy.read_text(encoding="utf-8")


def test_service_usage_attributed_as_own_origin(client, app, tmp_path, pricing):
    now = srv.now_i()
    ra, rc = now - 20 * 3600, now + 3 * 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "a.jsonl", [
        entry(iso(ra - 100), "claude-known-1", i=1000, o=0, mid="a", rid="1",
              sessionId="s-old", cwd="/w/a"),                    # 기준 창: 1000토큰 = 10%
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": now - 30 * 3600, "session_id": "s-old", "label": "main", "source": "startup"},
    ])
    svc = tmp_path / "cct-services"
    make_service(svc, "svcdemo",
                 {"hindsight-claude-code-a/-tmp-x/s-svc.jsonl": svc_full_lines("s-svc", now - 900),
                  "hindsight-claude-code-b/-tmp-x/s-early.jsonl":
                      svc_full_lines("s-early", now - 40 * 3600, i=100)},
                 [{"ts": now - 906, "session_id": "s-svc", "label": "main",
                   "origin": "svc:svcdemo"},
                  {"ts": now - 40 * 3600 - 6, "session_id": "s-early", "label": "main",
                   "origin": "svc:svcdemo"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.services_dir = svc
    app.db.record_usage("main", usage5(0.10, ra), at=ra - 50)
    app.db.record_usage("main", usage5(0.45, rc), at=now - 60)
    app.scanner = srv.TokenScanner(app.db, root, services_dir=svc)
    app.scanner.kick(force=True)
    wait_scan(app.scanner)

    _, body = client.get("/api/account?label=main&days=3")
    name = "svcdemo" + srv.SERVICE_SUFFIX
    org = {o["origin"]: o for o in body["origins"]}
    assert name in org
    o = org[name]
    assert o["input"] + o["output"] + o["cache_create"] + o["cache_read"] == (2000 + 100) + 2 * (40 + 15 + 300)   # 두 서비스 세션 모두 3일 안
    ses = {x["session"]: x for x in body["sessions"]}
    assert ses["s-svc"]["origin"] == name and ses["s-svc"]["project"] == name   # 임시 폴더에서 부른 서비스
    assert {"at": now - 870, "session": "s-svc", "kind": "five_hour",
            "resets_at": now - 900 + 7200} in body["limits"]
    # 서비스 기록이 호스트보다 이르게 시작해도 기록 시작 시점은 호스트 훅 기록이다
    assert body["tracking_since"] == now - 30 * 3600
    w = next(x for x in body["windows"] if x["active"])
    assert w["origin_est"][name] > 0
    _, sp = client.get("/api/split")
    assert sp["split"]["main"]["origins_est"][name] > 0


def test_service_sessions_rules(client, app, tmp_path, pricing):
    now = srv.now_i()
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "h.jsonl", [
        entry(iso(now - 500), "claude-known-1", i=10, o=0, mid="h", rid="h",
              sessionId="s-host", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": now - 1000, "session_id": "s-host", "label": "main", "source": "startup",
         "origin": "svc:svcdemo"},                                 # 훅 기록의 svc: 는 형식 밖
    ])
    svc = tmp_path / "cct-services"
    make_service(svc, "svcdemo",
                 {"t/-x/s-bad.jsonl": svc_full_lines("s-bad", now - 400),
                  "t/-x/s-dup.jsonl": svc_full_lines("s-dup", now - 300)},
                 [{"ts": now - 2000, "session_id": "s-host", "label": "alt5",
                   "origin": "svc:svcdemo"},                       # 호스트 기록이 이긴다
                  {"ts": now - 406, "session_id": "s-bad", "label": "main",
                   "origin": "svc:other"},                         # 폴더 이름과 다르면 무시
                  {"ts": now - 306, "session_id": "s-dup", "label": "main",
                   "origin": "svc:svcdemo"}])
    make_service(svc, "zsvc", {}, [{"ts": now - 306, "session_id": "s-dup", "label": "alt5",
                                    "origin": "svc:zsvc"}])       # 이름순 첫 서비스만
    app.sessions_file = tmp_path / "s.jsonl"
    app.services_dir = svc
    app.scanner = srv.TokenScanner(app.db, root, services_dir=svc)
    app.scanner.kick(force=True)
    wait_scan(app.scanner)

    _, main = client.get("/api/account?label=main")
    _, alt5 = client.get("/api/account?label=alt5")
    ses = {x["session"]: x for x in main["sessions"]}
    assert set(ses) == {"s-host", "s-dup"}
    assert ses["s-host"]["origin"] == srv.ORIGIN_LOCAL           # 출처 기록 전 훅이어도 실행 기기는 이 맥
    assert ses["s-dup"]["origin"] == "svcdemo" + srv.SERVICE_SUFFIX
    assert alt5["sessions"] == []
    _, one = client.get("/api/account?label=main&session=s-dup")
    assert len(one["requests"]) == 1


def test_service_dirs_skip_symlinks(tmp_path):
    now = srv.now_i()
    real = tmp_path / "real"
    make_service(real, "svcdemo", {"t/-x/s1.jsonl": svc_full_lines("s1", now)},
                 [{"ts": now - 6, "session_id": "s1", "label": "main", "origin": "svc:svcdemo"}])
    good = tmp_path / "good"
    make_service(good, "okay", {"t/-x/s2.jsonl": svc_full_lines("s2", now)},
                 [{"ts": now - 6, "session_id": "s2", "label": "main", "origin": "svc:okay"}])
    assert [p.name for p in srv.service_jsonl_files(good)] == ["s2.jsonl"]
    assert set(srv.load_service_sessions(good)[0]) == {"s2"}

    root_link = tmp_path / "root-link"
    root_link.symlink_to(real)                                  # 루트가 심링크
    assert srv.service_dirs(root_link) == []

    (good / "linked").symlink_to(real / "svcdemo")              # 서비스 폴더가 심링크
    assert [n for n, _ in srv.service_dirs(good)] == ["okay"]

    p2 = tmp_path / "p2"
    (p2 / "pj").mkdir(parents=True)
    (p2 / "pj" / "projects").symlink_to(real / "svcdemo" / "projects")   # projects 가 심링크
    (p2 / "pj" / "sessions.jsonl").symlink_to(real / "svcdemo" / "sessions.jsonl")  # sessions 가 심링크
    assert srv.service_jsonl_files(p2) == []
    assert srv.load_service_sessions(p2) == ({}, {})

    p3 = tmp_path / "p3"
    (p3 / "pk" / "projects" / "t").mkdir(parents=True)
    (p3 / "pk" / "projects" / "t" / "f.jsonl").symlink_to(real / "svcdemo" / "projects" / "t" / "-x" / "s1.jsonl")
    (p3 / "pk" / "projects" / "sub").symlink_to(real / "svcdemo" / "projects" / "t")  # 하위 폴더가 심링크
    assert srv.service_jsonl_files(p3) == []


# -- 외부 서비스 계정 지정 (cct svc-ls / svc-use) ------------------------------------------

def test_services_list_fake(client):
    code, body = client.get("/api/services")
    assert code == 200
    assert body["services"] == [{"name": "memsvc", "label": "main", "state": "ok", "fallback": False}]


def test_svc_use_requires_write_header(client, app):
    code, body = client.post("/api/svc-use", {"service": "memsvc", "label": "alt2"})
    assert code == 403 and body["error"]["code"] == "write_disabled"
    assert not any(c["args"][:1] == ["svc-use"] for c in app.fake_cct.calls)


def test_svc_use_fake_updates_state(client, app):
    code, body = client.post("/api/svc-use", {"service": "memsvc", "label": "alt2"}, WRITE)
    assert code == 200 and body["ok"] is True
    assert body["services"] == [{"name": "memsvc", "label": "alt2", "state": "ok", "fallback": False}]
    assert app.fake_cct.calls[-2]["args"] == ["svc-use", "memsvc", "alt2"]
    code, body = client.get("/api/services")
    assert body["services"][0]["label"] == "alt2"


def test_svc_use_clear_and_bad_input(client):
    code, body = client.post("/api/svc-use", {"service": "memsvc", "clear": True}, WRITE)
    assert code == 200 and body["services"] == [{"name": "memsvc", "label": None, "state": "unset", "fallback": False}]
    code, body = client.post("/api/svc-use", {"service": "Bad!", "label": "main"}, WRITE)
    assert code == 400
    code, body = client.post("/api/svc-use", {"service": "memsvc", "label": "No-Good"}, WRITE)
    assert code == 400
    code, body = client.post("/api/svc-use", {"service": "memsvc"}, WRITE)
    assert code == 400
    code, body = client.post("/api/svc-use", {"service": "nosuch", "label": "main"}, WRITE)
    assert code == 409


def test_svc_use_response_has_no_token(client):
    assert client.post("/api/add", {"label": "fresh", "token": FAKE_TOKEN}, WRITE)[0] == 200
    code, body = client.post("/api/svc-use", {"service": "memsvc", "label": "fresh"}, WRITE)
    assert code == 200
    assert FAKE_TOKEN not in json.dumps(body)


def test_cct_passes_expanded_services_dir(tmp_path):
    cct = srv.Cct("/x/cct.sh", home=tmp_path, services_dir="~/svc-root")
    assert cct.base_env()["CCT_SERVICES_DIR"] == str(Path("~/svc-root").expanduser())
    assert "CCT_SERVICES_DIR" not in srv.Cct("/x/cct.sh", home=tmp_path).base_env()


def test_svc_fallback_requires_write_header(client, app):
    code, body = client.post("/api/svc-fallback", {"service": "memsvc", "on": True})
    assert code == 403 and body["error"]["code"] == "write_disabled"
    assert not any(c["args"][:1] == ["svc-fallback"] for c in app.fake_cct.calls)


def test_svc_fallback_fake_toggles(client, app):
    code, body = client.post("/api/svc-fallback", {"service": "memsvc", "on": True}, WRITE)
    assert code == 200 and body["services"][0]["fallback"] is True
    assert ["svc-fallback", "memsvc", "on"] in [c["args"] for c in app.fake_cct.calls]
    code, body = client.get("/api/services")
    assert body["services"][0]["fallback"] is True
    code, body = client.post("/api/svc-fallback", {"service": "memsvc", "on": False}, WRITE)
    assert code == 200 and body["services"][0]["fallback"] is False
    assert client.post("/api/svc-fallback", {"service": "memsvc", "on": "yes"}, WRITE)[0] == 400
    assert client.post("/api/svc-fallback", {"service": "Bad!", "on": True}, WRITE)[0] == 400
    assert client.post("/api/svc-fallback", {"service": "nosuch", "on": True}, WRITE)[0] == 409


def test_svc_ls_keeps_only_boolean_fallback():
    class R:
        rc, out, err, ms, cmd = 0, "", "", 0, "cct svc-ls --json"
    cct = srv.Cct("/x/cct.sh")
    r = R()
    r.out = ('{"name":"a","label":"main","state":"ok","fallback":true}\n'
             '{"name":"b","label":null,"state":"unset","fallback":"yes"}\n'
             '{"name":"c","label":null,"state":"unset"}\n')
    cct.run = lambda *a, **k: r
    rows, _ = cct.svc_ls()
    assert [x["fallback"] for x in rows] == [True, False, False]


# ---------------------------------------------------------------- 로컬 프록시 (docs/proxy-plan.md 3절)
# 프록시 요청 로그(cct-proxy-log.jsonl)의 rid 는 upstream request-id = 대화 기록 requestId 다.

def write_proxy_log(path: Path, rows: list, mode: str = "w") -> None:
    with open(path, mode, encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def test_proxy_api_state_and_use(client, app):
    code, body = client.get("/api/proxy")
    assert code == 200 and body["installed"] is True and body["label"] == "main"
    assert set(body["status"]["peers"]) == {"pc-one", "pc-two"}
    code, _ = client.post("/api/proxy/use", {"label": "alt4"})
    assert code == 403                                            # 편집 모드 게이트
    code, body = client.post("/api/proxy/use", {"label": "alt4"}, WRITE)
    assert code == 200 and body["ok"] is True and body["proxy"]["label"] == "alt4"
    assert body["proxy"]["version"] == 8
    code, body = client.post("/api/proxy/use", {"label": "alt5"}, WRITE)
    assert code != 200                                            # 막힌 계정(픽스처 alt5)
    code, body = client.post("/api/proxy/use", {"label": "BAD"}, WRITE)
    assert code == 400
    app.fake_cct.proxy_installed = False
    code, body = client.get("/api/proxy")
    assert code == 200 and body["installed"] is False


def test_proxy_reattributes_messages_by_request_id(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "s.jsonl", [
        entry(iso(t0 + 60), "claude-known-1", i=100, o=10, mid="a", rid="req_1", sessionId="s", cwd="/w/a"),
        entry(iso(t0 + 120), "claude-known-1", i=200, o=20, mid="b", rid="req_2", sessionId="s", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [{"ts": t0, "session_id": "s", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    scan_into(app, root)
    log = tmp_path / "proxy.jsonl"
    write_proxy_log(log, [
        {"ts": t0 + 60, "label": "main", "rid": "req_1", "device": "mac", "status": 200, "in": 100, "out": 10},
        {"ts": t0 + 120, "label": "alt4", "rid": "req_2", "device": "mac", "status": 200, "in": 200, "out": 20,
         "retry_from": "main"},
    ])
    assert srv.proxy_ingest(app.db, log) == 2
    code, body = client.get("/api/account?label=main&days=7")
    assert body["summary"]["requests"] == 1 and body["summary"]["input"] == 100
    code, body = client.get("/api/account?label=alt4&days=7")
    assert body["summary"]["requests"] == 1 and body["summary"]["input"] == 200
    assert [s["session"] for s in body["sessions"]] == ["s"]     # main 으로 시작한 세션도 alt4 화면에
    code, body = client.get("/api/account?label=alt4&session=s")
    assert [r["input"] for r in body["requests"]] == [200]


def test_proxy_unmatched_lines_count_as_device_share(client, app, tmp_path, pricing):
    t0 = srv.now_i() - 600
    log = tmp_path / "proxy.jsonl"
    write_proxy_log(log, [
        {"ts": t0, "label": "main", "rid": "req_far", "device": "pc-one", "model": "claude-known-1",
         "status": 200, "in": 1000, "out": 100},
        {"ts": t0 + 1, "label": "main", "device": "pc-one", "status": 200, "in": 5, "out": 5},  # rid 없음
        {"ts": t0 + 2, "label": "main", "rid": "req_pass", "device": "mac", "mode": "pass",
         "status": 200, "in": 9999, "out": 9999},                                             # 서비스가 셈
        {"ts": t0 + 3, "label": "BAD LABEL", "rid": "x"},                                      # 버림
    ])
    assert srv.proxy_ingest(app.db, log) == 3
    code, body = client.get("/api/account?label=main&days=7")
    origins = {o["origin"]: o for o in body["origins"]}
    assert origins["pc-one"]["requests"] == 2                    # 도구(client)가 없는 옛 줄은 기기 이름만
    assert origins["pc-one"]["input"] == 1005
    assert body["summary"]["input"] == 1005


def test_proxy_unmatched_prices_1h_cache_writes(client, app, tmp_path, monkeypatch):
    """캐시 쓰기의 1시간 몫(cw1h)은 2배 단가, 나머지는 1.25배. 값이 없는 옛 줄은 전부 5분 단가 그대로다."""
    monkeypatch.setattr(srv, "PRICING", {"m-one": srv._p(4.0, 20.0, 0.2)})
    t = srv.now_i() - 600
    log = tmp_path / "proxy.jsonl"
    sid = "10000000-0000-4000-8000-000000000001"
    base = {"ts": t, "label": "main", "device": "pc-one", "model": "m-one", "status": 200, "cw": 1_000_000, "sid": sid}

    def cost_of(**kw):
        write_proxy_log(log, [dict(base, **kw)])
        app.db.conn.execute("DELETE FROM proxy_requests")
        app.db.conn.execute("DELETE FROM meta WHERE key LIKE 'proxy_log_pos:%'")
        assert srv.proxy_ingest(app.db, log) == 1
        body = client.get("/api/account?label=main&days=7")[1]
        assert body["summary"]["requests"] == 1 and body["summary"]["cache_create"] == 1_000_000
        reqs = client.get("/api/account?label=main&days=7&session=" + sid)[1]["requests"]     # 세션 안 요청 목록도 같다
        assert len(reqs) == 1 and reqs[0]["cache_create"] == 1_000_000
        assert round(reqs[0]["cost"], 6) == round(body["summary"]["cost"], 6)
        return round(body["summary"]["cost"], 6)
    assert cost_of(rid="q_old") == 5.0                            # 4 x 1.25
    assert cost_of(rid="q_1h", cw1h=1_000_000) == 8.0             # 4 x 2
    assert cost_of(rid="q_mix", cw1h=400_000) == 6.2
    assert cost_of(rid="q_zero", cw1h=0) == 5.0
    assert cost_of(rid="q_bad", cw1h=9_000_000) == 8.0            # 합보다 큰 몫은 합까지만


def test_device_names_table(tmp_path):
    f = tmp_path / "names.json"
    dn = srv.DeviceNames(f)
    assert dn.get("Host-A") == "Host-A"                          # 파일 없으면 그대로
    f.write_text(json.dumps({"Host-A": "a-pc", "host-b": " b  pc ", "bad": 3, "long": "x" * 40}))
    assert dn.get("host-a") == "a-pc" and dn.get("HOST-A") == "a-pc"   # 대소문자 무시
    assert dn.get("host-b") == "b pc"                            # 공백 정리
    assert dn.get("bad") == "bad" and dn.get("long") == "long"   # 잘못된 값·너무 긴 별칭은 무시
    f.write_text("{broken")
    os.utime(f, (1, 1))
    assert dn.get("host-a") == "host-a"                          # 깨지면 표 없음과 같다


def test_device_names_apply_to_origins_and_proxy(client, app, tmp_path, pricing):
    f = tmp_path / "names.json"
    f.write_text(json.dumps({"pc-one": "one-pc", "laptop": "lap"}))
    app.device_names = srv.DeviceNames(f)
    assert app.origin_name("local") == srv.ORIGIN_LOCAL
    app.peers = srv.PeerNames({"100.64.0.2": "laptop", "100.64.0.3": "desktop"})
    assert app.origin_name("ssh:100.64.0.2") == "lap"            # 테일넷 이름에 별칭
    assert app.origin_name("ssh:100.64.0.3") == "desktop"        # 표에 없으면 지금 규칙
    assert app.origin_name("svc:hindsight").endswith(srv.SERVICE_SUFFIX)
    log = tmp_path / "proxy.jsonl"
    write_proxy_log(log, [{"ts": srv.now_i() - 60, "label": "main", "device": "pc-one", "status": 200,
                           "in": 10, "out": 1}])
    srv.proxy_ingest(app.db, log)
    code, body = client.get("/api/account?label=main&days=7")
    assert "one-pc" in {o["origin"] for o in body["origins"]}    # 프록시 행도 기기 별칭
    code, body = client.get("/api/proxy")
    assert body["names"] == {"pc-one": "one-pc"}                 # 표에 있는 기기만


def test_proxy_first_ingest_reads_rotated_file(app, tmp_path):
    log = tmp_path / "proxy.jsonl"
    t = srv.now_i()
    write_proxy_log(Path(str(log) + ".1"), [{"ts": t, "label": "main", "rid": "o%d" % i, "in": 1} for i in range(2)])
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "n0", "in": 1}])
    assert srv.proxy_ingest(app.db, log) == 3                     # 대시보드보다 먼저 회전했어도 .1 을 읽는다
    assert srv.proxy_ingest(app.db, log) == 0


def test_proxy_log_rotation_keeps_everything_once(app, tmp_path):
    log = tmp_path / "proxy.jsonl"
    t = srv.now_i()
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "r%d" % i, "in": 1} for i in range(3)])
    assert srv.proxy_ingest(app.db, log) == 3
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "r3", "in": 1}], mode="a")
    os.replace(log, str(log) + ".1")                               # 회전: 끝에 한 줄 더 쓰인 뒤
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "r4", "in": 1}])
    assert srv.proxy_ingest(app.db, log) == 2                     # .1 의 남은 줄 + 새 파일
    assert srv.proxy_ingest(app.db, log) == 0
    log.write_text("")                                            # 그 자리에서 잘림(크기 < offset → 처음부터)
    assert srv.proxy_ingest(app.db, log) == 0
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "r5", "in": 1}])
    assert srv.proxy_ingest(app.db, log) == 1
    n = app.db.conn.execute("SELECT COUNT(*) FROM proxy_requests").fetchone()[0]
    assert n == 6


def test_proxy_tick_sets_live_usage_and_suppresses_statusline(app, tmp_path):
    now = _passive_setup(app, tmp_path, five=99, seven=99)        # statusline 은 main 에 99% 라고 함
    cfg = tmp_path / "cct-proxy.json"
    cfg.write_text("{}")
    log = tmp_path / "proxy.jsonl"
    write_proxy_log(log, [{"ts": now, "label": "alt4", "rid": "q1", "device": "mac", "status": 200,
                           "u7d": 0.31, "r7d": now + 86400, "s7d": "allowed"}])
    app.proxy_log, app.proxy_config_path = log, cfg
    app.start_scheduler()
    deadline, usage = time.time() + 2, None
    while time.time() < deadline:
        usage = app.state.account("alt4").get("usage")
        if usage and usage.get("source") == "proxy":
            break
        time.sleep(0.05)
    assert usage is not None and usage["source"] == "proxy"
    assert usage["windows"]["7d"]["utilization"] == pytest.approx(0.31)
    time.sleep(0.2)
    main = app.state.account("main").get("usage") or {}
    assert main.get("source") != "statusline"                    # 프록시가 돌면 statusline 은 쓰지 않는다
    assert calls_of(app, "usage") == []
    # 라이브 카드에도 statusline 값을 내보내지 않는다(build_state·api_live 둘 다)
    st, live = app.api_live()
    assert st == 200 and live["five_hour"] is None and live["label_guess"] is None and live.get("proxy") is True
    state = app.build_state()
    assert state["live"]["five_hour"] is None and state["live"]["label_guess"] is None


# ---------------------------------------------------------------- 프록시 사용률 증가분 배분
# 행: at = 응답 끝(초), dur_ms, u/r = 그 응답 헤더의 사용률(0-1)·초기화 시각(없으면 None), w = 가중치, name = 기기·도구
def prow(at, u=None, r=10**9, w=0.0, name="mac", dur_ms=0):
    return {"at": at, "dur_ms": dur_ms, "u": u, "r": r if u is not None else None, "w": w, "name": name}


def test_proxy_attr_splits_rise_by_weight():
    R = 10**9
    rows = [prow(100, 0.10),                                  # 첫 관측 = 기준점(배분 없음)
            prow(150, w=3, name="mac · Orca"), prow(160, w=1, name="pc"),
            prow(200, 0.12)]
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["from"] == 100 and a["base"] == pytest.approx(0.10) and a["last"] == pytest.approx(0.12)
    assert a["shares"] == {"mac · Orca": pytest.approx(1.5), "pc": pytest.approx(0.5)}
    assert a["outside"] == pytest.approx(0.0)


def test_proxy_attr_ignores_stale_lower_header():
    R = 10**9
    rows = [prow(100, 0.10), prow(150, w=1, name="a"), prow(200, 0.11),
            prow(205, w=1, name="b"), prow(210, 0.105),         # 늦게 온 옛 헤더 - 무시, 경계도 그대로
            prow(250, w=1, name="c"), prow(300, 0.12)]
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["shares"] == {"a": pytest.approx(1.0), "b": pytest.approx(0.5), "c": pytest.approx(0.5)}
    assert a["last"] == pytest.approx(0.12)


def test_proxy_attr_long_request_counts_after_it_ends():
    # 긴 요청 L 은 100초에 시작(헤더 0.10)해 600초에 끝난다. 290초 오름은 그 전에 끝난 S 몫, L 은 그 뒤 오름 몫.
    R = 10**9
    rows = [prow(600, 0.10, w=4, name="L", dur_ms=500_000),
            prow(280, w=1, name="S"), prow(400, 0.11, dur_ms=110_000),   # 헤더 시각 290
            prow(700, 0.12)]
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["from"] == pytest.approx(100)
    assert a["shares"] == {"S": pytest.approx(1.0), "L": pytest.approx(1.0)}


def test_proxy_attr_rise_without_requests_is_outside():
    R = 10**9
    rows = [prow(100, 0.10), prow(200, 0.13), prow(250, w=2, name="a"), prow(300, 0.14),
            prow(400, w=1, name="late")]                       # 마지막 오름 뒤 끝난 요청은 아직 안 보인 몫
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["outside"] == pytest.approx(3.0)
    assert a["shares"] == {"a": pytest.approx(1.0)}


def test_proxy_attr_reset_starts_new_window():
    W = 7 * 86400
    R1 = 10**9
    R2 = R1 + W
    rows = [prow(R1 - 500, 0.50, r=R1), prow(R1 - 100, w=1, name="old"), prow(R1 - 50, 0.51, r=R1),
            prow(R1 + 100, w=1, name="new"), prow(R1 + 200, 0.02, r=R2),
            prow(R1 + 250, 0.51, r=R1),                         # 옛 창의 늦은 헤더 - 무시
            prow(R1 + 300, w=1, name="new2"), prow(R1 + 400, 0.03, r=R2 + 3)]   # 지터 3초는 같은 창
    out = srv.proxy_window_attr(rows, W)
    assert out[R1]["shares"] == {"old": pytest.approx(1.0)}
    # 새 창 첫 관측이 창 시작(R1) 바로 뒤라 그 2%p 는 창 시작 뒤 끝난 요청 몫
    assert out[R2]["base"] == pytest.approx(0.0) and out[R2]["from"] == R1
    assert out[R2]["shares"] == {"new": pytest.approx(2.0), "new2": pytest.approx(1.0)}


def test_proxy_attr_late_first_header_in_new_window_is_baseline():
    # 앞 창을 본 적이 있어도 새 창 첫 헤더가 창 시작보다 한참 뒤면(그 사이 웹·프록시 없는 PC 사용 가능)
    # 첫 값 50%p 를 그때 끝난 작은 요청 하나에 몰지 않고 기준점으로만 둔다.
    W = 7 * 86400
    R1 = 10**9
    R2 = R1 + 3 * W
    rows = [prow(R1 - 500, 0.10, r=R1),
            prow(R2 - W + 2 * 86400, w=0.01, name="mac"), prow(R2 - W + 2 * 86400 + 60, 0.50, r=R2)]
    a = srv.proxy_window_attr(rows, W)[R2]
    assert a["base"] == pytest.approx(0.50) and a["shares"] == {} and a["outside"] == 0


def test_proxy_attr_first_window_without_prior_is_baseline():
    W = 7 * 86400
    R = 10**9
    rows = [prow(R - 1000, w=5, name="x"), prow(R - 900, 0.40, r=R)]
    a = srv.proxy_window_attr(rows, W)[R]
    assert a["base"] == pytest.approx(0.40) and a["shares"] == {} and a["outside"] == 0


def test_proxy_weight_is_api_cost(pricing):
    # cache_read 는 단가 0.1배 - 캐시 읽기 100만 토큰이 출력 10만 토큰보다 가볍다(원토큰 합이면 반대)
    cr = srv.proxy_weight("claude-known-1", 0, 0, 1_000_000, 0)
    out = srv.proxy_weight("claude-known-1", 0, 100_000, 0, 0)
    assert cr == pytest.approx(0.3) and out == pytest.approx(1.5)
    assert srv.proxy_weight("claude-known-1", 0, 0, 0, 1_000_000) == pytest.approx(6.0)  # 쓰기는 1h 단가
    assert srv.proxy_weight("mystery", 0, 0, 1_000_000, 0) > 0                          # 단가 없어도 0 은 아니다


def test_proxy_columns_backfill_on_old_db(tmp_path):
    # 0.x DB: proxy_requests 에 dur_ms·client 칸이 없다. 새 칸을 만들면 로그를 처음부터 다시 읽어 채운다.
    import sqlite3
    dbp = tmp_path / "old.sqlite3"
    log = tmp_path / "proxy.jsonl"
    t = srv.now_i()
    write_proxy_log(log, [{"ts": t, "label": "main", "rid": "q1", "in": 1, "dur_ms": 4200, "client": "cc:orca",
                           "cw": 9, "cw1h": 7}])
    c = sqlite3.connect(dbp)
    c.execute("CREATE TABLE proxy_requests (uniq TEXT PRIMARY KEY, rid TEXT, at INTEGER NOT NULL,"
              " label TEXT NOT NULL, device TEXT, model TEXT, mode TEXT, status INTEGER, input INTEGER,"
              " output INTEGER, cache_read INTEGER, cache_write INTEGER, u5 REAL, u7 REAL, r5 INTEGER,"
              " r7 INTEGER, s5 TEXT, s7 TEXT)")
    c.execute("INSERT INTO proxy_requests (uniq, rid, at, label, input) VALUES ('r:q1', 'q1', ?, 'main', 1)", (t,))
    c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT INTO meta VALUES (?, ?)", ("proxy_log_pos:" + str(log), "%d:%d" % (log.stat().st_ino, log.stat().st_size)))
    c.commit()
    c.close()
    db = srv.DashDB(dbp)
    srv.proxy_ingest(db, log)
    row = db.conn.execute("SELECT dur_ms, client, cache_write_1h FROM proxy_requests WHERE uniq='r:q1'").fetchone()
    assert row == (4200, "cc:orca", 7)
    assert srv.proxy_ingest(db, log) == 0                         # 다시 읽어도 바뀐 행 없음
    db.close()


def test_account_window_measured_by_proxy_usage(client, app, tmp_path, pricing):
    # 7d 창: 기록 시작 전 30%, 프록시 기록 시작(첫 헤더) 40%, 프록시 마지막 48%, 프로브 최고 50%.
    # 측정 구간 8%p 는 그 사이 끝난 요청의 실행 기기·도구에, 그 전 10%p 는 토큰 추정(빗금)으로.
    now = srv.now_i()
    r7 = now + 4 * 86400
    t0 = now - 10 * 3600
    cfg = tmp_path / "cct-proxy.json"
    cfg.write_text(json.dumps({"device": "mac-dev"}))
    app.proxy_config_path = cfg
    names = tmp_path / "names.json"
    names.write_text(json.dumps({"mac-dev": "my-mac"}))
    app.device_names = srv.DeviceNames(names)
    app.peers = srv.PeerNames({"100.64.0.9": "gamepc"})
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "a.jsonl", [
        entry(iso(now - 7000), "claude-known-1", i=5000, o=0, mid="a", rid="j1", sessionId="s1", cwd="/w/a"),
    ])
    write_sessions(tmp_path / "s.jsonl", [
        {"ts": t0, "session_id": "s1", "label": "main", "source": "startup", "origin": "ssh:100.64.0.9"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage7(0.30, r7), at=t0 - 600)
    app.db.record_usage("main", usage7(0.50, r7), at=now - 60)
    scan_into(app, root)
    log = tmp_path / "proxy.jsonl"
    base = {"label": "main", "status": 200, "model": "claude-known-1"}
    write_proxy_log(log, [
        dict(base, ts=now - 5000, rid="p0", device="mac-dev", client="cc:orca", u7d=0.40, r7d=r7, dur_ms=0),
        dict(base, ts=now - 4000, rid="p1", device="mac-dev", client="cc:orca", out=300_000),      # 비용 4.5
        dict(base, ts=now - 3500, rid="p2", device="pc-one", client="cc:cli", out=100_000),        # 비용 1.5
        dict(base, ts=now - 3000, rid="p3", device="mac-dev", client="cc:orca", u7d=0.44, r7d=r7),
        dict(base, ts=now - 2000, rid="p4", device="pc-one", client="cc-compat", out=100_000),
        dict(base, ts=now - 1000, rid="p5", device="mac-dev", client="cc:orca", u7d=0.48, r7d=r7),
    ])
    srv.proxy_ingest(app.db, log)
    _, body = client.get("/api/account?label=main&days=3")
    w = next(x for x in body["windows"] if x["active"])
    assert w["proxy_from"] == now - 5000
    assert w["origin_pct"] == {"my-mac · Orca": pytest.approx(3.0), "pc-one · Claude CLI": pytest.approx(1.0),
                               "pc-one · Claude 호환(gjc 등)": pytest.approx(4.0)}
    assert set(w["origin_est"]) == {"my-mac"}                   # 측정 전 이 맥 대화 기록(SSH 출처여도 이 맥)
    assert 0 < w["origin_est"]["my-mac"] <= 12.0 + 1e-6         # 측정 전 10%p + 마지막 오름 뒤 2%p 안
    assert w["external_pct"] is None                            # 끝난 창이 없어 측정 전 구간의 그 외는 미상
    ses = {x["session"]: x for x in body["sessions"]}
    assert ses["s1"]["origin"] == "my-mac" and ses["s1"]["via"] == "gamepc"
    # 대화 기록 없는 프록시 요청의 세션 행은 기기·도구마다 따로
    assert ses["proxy-pc-one-cc-cli"]["origin"] == "pc-one · Claude CLI"
    assert ses["proxy-pc-one-cc-compat"]["origin"] == "pc-one · Claude 호환(gjc 등)"
    code, rq = client.get("/api/account?label=main&session=proxy-pc-one-cc-cli")
    assert code == 200 and rq["requests"] == []                  # 눌러도 400 이 아니다
    _, sp = client.get("/api/split")
    assert sp["split"]["main"]["origins"]["my-mac · Orca"] == pytest.approx(3.0)
    assert sp["split"]["main"]["proxy_from"] == now - 5000


def test_proxy_attr_rounding_carries_to_next_rise():
    # 사용률은 1% 단위다. 요청 셋이 0.3%p 씩 써도 첫 두 요청 뒤 헤더는 0.10 그대로 - 오름이 보이는 순간
    # 그 1%p 는 직전 오름 뒤 끝난 요청 전부(셋)에 나뉜다(앞 구간을 쪼개 보정하지 않는다).
    R = 10**9
    rows = [prow(100, 0.10),
            prow(150, w=1, name="a"), prow(160, 0.10),
            prow(170, w=1, name="b"), prow(180, 0.10),
            prow(190, w=1, name="c"), prow(200, 0.11)]
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["shares"] == {"a": pytest.approx(1 / 3), "b": pytest.approx(1 / 3), "c": pytest.approx(1 / 3)}


def test_proxy_attr_missing_dur_uses_end_time():
    # 회전으로 dur_ms 를 못 채운 옛 행: 관측 시각 = 끝 시각. 같은 초에 끝난 요청은 그 오름에 든다.
    R = 10**9
    rows = [prow(100, 0.10), prow(200, w=1, name="a"),
            {"at": 200, "dur_ms": None, "u": 0.12, "r": R, "w": 0.0, "name": "x"}]
    a = srv.proxy_window_attr(rows, 7 * 86400)[R]
    assert a["shares"] == {"a": pytest.approx(2.0)}


def test_account_window_after_last_rise_stays_estimated(client, app, tmp_path, pricing):
    # 프록시가 첫 관측(base 40%)과 오름 한 번(44%)만 보고 그 뒤 이 라벨을 못 봤다(프록시를 끄고 직결).
    # 마지막 오름 뒤 이 맥 직결 메시지는 '그 외(웹·앱)'가 아니라 이 맥 추정 몫이다. 측정 경계 시각에 끝난
    # 요청(dur_ms 없는 첫 관측 행)도 어디선가는 센다.
    now = srv.now_i()
    r7 = now + 4 * 86400
    t0 = now - 20 * 3600
    root = tmp_path / "projects"
    make_jsonl(root / "p" / "a.jsonl", [
        entry(iso(now - 15 * 3600), "claude-known-1", i=0, o=200_000, mid="a", rid="j0", sessionId="s1", cwd="/w"),
        entry(iso(now - 1000), "claude-known-1", i=0, o=200_000, mid="b", rid="j1", sessionId="s1", cwd="/w"),
    ])
    write_sessions(tmp_path / "s.jsonl", [{"ts": t0, "session_id": "s1", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    # 끝난 창(1%당 토큰 기준): 이 맥 출력 100k = 1%p
    old = r7 - 7 * 86400
    make_jsonl(root / "p" / "old.jsonl", [
        entry(iso(old - 3600), "claude-known-1", i=0, o=1_000_000, mid="o", rid="jo", sessionId="s0", cwd="/w")])
    write_sessions(tmp_path / "s.jsonl", [{"ts": old - 8000, "session_id": "s0", "label": "main", "source": "startup"},
                                          {"ts": t0, "session_id": "s1", "label": "main", "source": "startup"}])
    app.db.record_usage("main", usage7(0.0, old), at=old - 9000)
    app.db.record_usage("main", usage7(0.10, old), at=old - 60)
    app.db.record_usage("main", usage7(0.50, r7), at=now - 60)       # 직결 뒤 프로브가 본 최고
    scan_into(app, root)
    log = tmp_path / "proxy.jsonl"
    base = {"label": "main", "status": 200, "model": "claude-known-1", "device": "pc-one"}
    write_proxy_log(log, [
        dict(base, ts=now - 9000, rid="p0", u7d=0.40, r7d=r7, out=100_000),     # dur_ms 없음: h = 끝 = from
        dict(base, ts=now - 8000, rid="p1", out=100_000),
        dict(base, ts=now - 7000, rid="p2", u7d=0.44, r7d=r7, dur_ms=0),
    ])
    srv.proxy_ingest(app.db, log)
    _, body = client.get("/api/account?label=main&days=3")
    w = next(x for x in body["windows"] if x["active"])
    assert w["origin_pct"] == {"pc-one": pytest.approx(4.0)}
    # 창이 기록 시작 뒤에 열려 기록 전 몫은 0. 측정 밖 = 첫 관측 전 40%p + 마지막 오름(44) 뒤 프로브 50 까지 6%p
    assert w["untracked_pct"] == pytest.approx(0.0)
    est = w["origin_est"]
    assert est.get("Mac 직접", 0) > 0                             # 직결 메시지(now-1000)가 이 맥 추정에 남는다
    assert sum(est.values()) <= 46.0 + 1e-6
    assert w["external_pct"] == pytest.approx(46.0 - sum(est.values()), abs=1e-6)
    assert "pc-one" in est                                        # 경계 시각(from)에 끝난 p0 도 추정에서 센다


def test_account_window_measured_never_exceeds_peak(client, app, tmp_path, pricing):
    # (1) 측정이 기록 시작보다 먼저 시작: 기록 전 몫은 첫 관측값(10%)까지만, 그 뒤 30%p 는 측정 몫.
    # (2) 늦게 적재돼 히스토리에 없는 헤더(46%)가 프로브 최고(40%)보다 높으면 최고를 46% 로 본다.
    now = srv.now_i()
    r7 = now + 4 * 86400
    t_track = now - 3000
    write_sessions(tmp_path / "s.jsonl", [{"ts": t_track, "session_id": "s1", "label": "main", "source": "startup"}])
    app.sessions_file = tmp_path / "s.jsonl"
    app.db.record_usage("main", usage7(0.40, r7), at=t_track - 10)    # 기록 시작 직전 조회 40%
    log = tmp_path / "proxy.jsonl"
    base = {"label": "main", "status": 200, "model": "claude-known-1", "device": "pc-one", "dur_ms": 0}
    write_proxy_log(log, [
        dict(base, ts=now - 9000, rid="p0", u7d=0.10, r7d=r7),
        dict(base, ts=now - 8000, rid="p1", out=100_000),
        dict(base, ts=now - 7000, rid="p2", u7d=0.40, r7d=r7),
        dict(base, ts=now - 2000, rid="p3", out=100_000),
        dict(base, ts=now - 1000, rid="p4", u7d=0.46, r7d=r7),
    ])
    srv.proxy_ingest(app.db, log)
    _, body = client.get("/api/account?label=main&days=3")
    w = next(x for x in body["windows"] if x["active"])
    assert w["peak"] == pytest.approx(0.46)
    assert w["untracked_pct"] == pytest.approx(10.0)
    assert sum(w["origin_pct"].values()) == pytest.approx(36.0)
    total = w["untracked_pct"] + sum(w["origin_pct"].values()) + sum(w["origin_est"].values()) + (w["external_pct"] or 0)
    assert total <= 46.0 + 1e-6


# ---------------------------------------------------------------- 사용률 기록 출처 (2026-12-11)
# 실데이터: statusline 캐시가 세션 시작 라벨에 낡은 7d 값(0.48)을 붙여 같은 history 에 쓰면서
# 프록시·직접 조회 값(0.83)과 번갈아 기록됐다. 출처를 칸으로 나누고 statusline 은 프록시 설치 때 쓰지 않는다.

def _history_rows(app, label):
    with app.db._lock:
        return app.db.conn.execute(
            "SELECT at, src, u7 FROM history WHERE label=? ORDER BY at, src", (label,)).fetchall()


def test_history_keeps_source_and_same_second_rows(app):
    now = srv.now_i()
    w = {"7d": {"utilization": 0.83, "reset": now + 86400, "status": "allowed"}}
    app.db.record_usage("main", {"state": "ok", "windows": w}, at=now - 10, src="proxy")
    app.db.record_usage("main", {"state": "ok", "windows": dict(w)}, at=now - 10, src="probe")
    rows = _history_rows(app, "main")
    assert [(r[0], r[1]) for r in rows] == [(now - 10, "probe"), (now - 10, "proxy")]   # 같은 초도 덮지 않음


def test_history_migrates_old_table_without_source(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE history (at INTEGER NOT NULL, label TEXT NOT NULL, state TEXT,"
              " u5 REAL, u7 REAL, uf REAL, r5 INTEGER, r7 INTEGER, rf INTEGER, PRIMARY KEY (at, label))")
    now = srv.now_i()
    c.execute("INSERT INTO history VALUES (?, 'main', 'ok', NULL, 0.5, NULL, NULL, ?, NULL)", (now - 60, now + 9))
    c.commit()
    c.close()
    db = srv.DashDB(path)
    try:
        with db._lock:
            rows = db.conn.execute("SELECT at, label, src, u7 FROM history").fetchall()
        assert rows == [(now - 60, "main", None, 0.5)]                 # 옛 행은 출처 없음으로 보존
        db.record_usage("main", {"state": "ok", "windows": {"7d": {"utilization": 0.6, "reset": now + 9}}},
                        at=now - 60, src="probe")
        assert db.history_count() == 2
    finally:
        db.close()
    db = srv.DashDB(path)                                              # 두 번째 열기는 그대로
    try:
        assert db.history_count() == 2
    finally:
        db.close()


def test_history_migration_is_one_transaction(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE history (at INTEGER NOT NULL, label TEXT NOT NULL, state TEXT,"
              " u5 REAL, u7 REAL, uf REAL, r5 INTEGER, r7 INTEGER, rf INTEGER, PRIMARY KEY (at, label))")
    c.execute("INSERT INTO history VALUES (1, 'main', 'ok', NULL, 0.5, NULL, NULL, 9, NULL)")
    c.commit()
    c.close()
    real = sqlite3.connect

    class Boom(sqlite3.Connection):
        def execute(self, sql, *a):
            if sql.startswith("INSERT INTO history (at"):
                raise sqlite3.OperationalError("disk full")      # RENAME·CREATE 뒤 복사에서 죽음
            return super().execute(sql, *a)

    monkeypatch.setattr(srv.sqlite3, "connect", lambda *a, **k: real(*a, factory=Boom, **k))
    with pytest.raises(sqlite3.OperationalError):
        srv.DashDB(path)
    monkeypatch.setattr(srv.sqlite3, "connect", real)
    db = srv.DashDB(path)                                              # 다시 열면 이전이 처음부터 다시 돈다
    try:
        with db._lock:
            rows = db.conn.execute("SELECT at, label, src, u7 FROM history").fetchall()
            old = db.conn.execute("SELECT name FROM sqlite_master WHERE name='history_old'").fetchall()
        assert rows == [(1, "main", None, 0.5)] and old == []
    finally:
        db.close()


def test_statusline_ignored_when_proxy_installed_even_if_idle(app, tmp_path):
    cfg = tmp_path / "cct-proxy.json"
    cfg.write_text('{"master": "local"}', encoding="utf-8")
    app.proxy_config_path = cfg
    app.proxy_log = tmp_path / "proxy.jsonl"                           # 비어 있음 = 최근 프록시 요청 없음(밤)
    now = _passive_setup(app, tmp_path, seven=48)
    app._passive_tick()
    assert app.state.account("main").get("usage") is None
    assert _history_rows(app, "main") == []
    assert now > 0


def test_statusline_lower_value_in_same_window_is_stale(app, tmp_path):
    now = _passive_setup(app, tmp_path, five=10, seven=48)
    r7 = now + 86400
    app.state.set_usage("main", {"state": "ok", "windows": {
        "7d": {"utilization": 0.83, "reset": r7, "status": "allowed"}}}, at=now - 9000)
    app._passive_tick()
    w = app.state.account("main")["usage"]["windows"]
    assert w["7d"]["utilization"] == pytest.approx(0.83)              # 같은 창에서 낮은 값은 낡은 값
    assert w["5h"]["utilization"] == pytest.approx(0.10)              # 새로 아는 창은 반영
    assert [r[1] for r in _history_rows(app, "main")] == ["statusline"]


def test_statusline_only_stale_windows_records_nothing(app, tmp_path):
    now = _passive_setup(app, tmp_path, five=10, seven=48)
    app.state.set_usage("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.2, "reset": now + 3600, "status": "allowed"},
        "7d": {"utilization": 0.83, "reset": now + 86400, "status": "allowed"}}}, at=now - 9000)
    app._passive_tick()
    assert app.state.account("main")["usage_at"] == now - 9000         # 덮지 않음
    assert _history_rows(app, "main") == []


# ---------------------------------------------------------------- 전환 하나 (2026-12-11)
# "이 계정으로 전환"이 sticky 만 바꾸고 프록시 전역 계정은 그대로라 실행 중 런타임이 429 폴백 계정을 계속 썼다.

def test_use_switches_proxy_global_and_sticky(client, app):
    code, out = client.post("/api/use", {"label": "alt4"})
    assert code == 200, out
    assert out["proxy"]["label"] == "alt4" and out["proxy"]["reason"] == "use"
    assert out["state"]["status"]["active"] == "alt4"
    assert out["lines"][0].startswith("✓ 활성: alt4")
    assert out["notes"][0].startswith("✓ 전역 계정 → alt4")                  # cct 출력 둘째 줄부터가 notes
    assert any("memsvc" in n and "지정 계정" in n for n in out["notes"])     # svc-use 서비스는 그대로
    assert any("cct refresh" in n for n in out["notes"])                     # 이미 받은 토큰 안내


def test_use_blocked_account_changes_nothing(client, app):
    before = dict(app.fake_cct.proxy)
    code, out = client.post("/api/use", {"label": "alt5"})                  # 픽스처에서 막힌 계정
    assert code == 409 and "막힘" in out["error"]["message"]
    assert app.fake_cct.proxy == before and app.fake_cct.active == "main"


def test_use_partial_failure_shows_stderr(client, app):
    fake = app.fake_cct
    real = fake._proxy_switch
    fake._proxy_switch = lambda label: (1, "", "❌ 폴백 잠금 실패")        # sticky 뒤 전역 전환만 실패
    try:
        code, out = client.post("/api/use", {"label": "alt4"})
    finally:
        fake._proxy_switch = real
    assert code == 409 and "폴백 잠금 실패" in out["error"]["message"]
    assert "✓" not in out["error"]["message"]


def test_proxy_use_is_same_switch(client, app):
    code, out = client.post("/api/proxy/use", {"label": "alt4"}, WRITE)
    assert code == 200, out
    assert out["proxy"]["label"] == "alt4" and app.fake_cct.active == "alt4"
    assert calls_of(app, "use")[-1]["args"] == ["use", "alt4"]


def test_use_without_proxy_keeps_old_behavior(client, app):
    app.fake_cct.proxy_installed = False
    code, out = client.post("/api/use", {"label": "alt5"})                  # 프록시가 없으면 막힘과 무관
    assert code == 200 and out["state"]["status"]["active"] == "alt5"
    assert out["proxy"]["installed"] is False
    assert not any("cct refresh" in n for n in out["notes"])


def test_use_real_cct_contract(tmp_path):
    """실제 cct.sh 로 /api/use 경로: 전역 상태 파일과 sticky 가 함께 바뀐다(임시 HOME·가짜 토큰, 네트워크 없음)."""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    wallet = home / ".claude" / "tokens.env"
    wallet.write_text("CCT_TOKEN_ALPHA=fake-a\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n"
                      "CCT_TOKEN_BETA=fake-b\n#cctlabel:CCT_TOKEN_BETA=beta\n", encoding="utf-8")
    os.chmod(wallet, 0o600)
    cfg = home / ".claude" / "cct-proxy.json"
    cfg.write_text('{"port": 1, "master": "local", "wallet": "%s"}' % wallet, encoding="utf-8")
    cct = srv.Cct(HERE.parent.parent / "cct.sh", home=home, proxy_config=cfg)
    state = srv.State(tmp_path / "st.json")
    app = srv.App(cct=cct, state=state, web_dir=tmp_path / "web", live_file=tmp_path / "none.json",
                  bind="127.0.0.1", port=0, auto_tick=60)
    httpd = srv.make_server("127.0.0.1", 0, app)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    c = Client("http://127.0.0.1:%d" % app.port)
    try:
        code, out = c.post("/api/use", {"label": "beta"})                       # 실제 HTTP POST 한 번
        assert code == 200, out
        st = (home / ".claude" / "tokens.env.fallback" / "proxy").read_text().split("\t")
        assert st[2] == "beta" and st[5].strip() == "use"
        assert (home / ".claude" / "cct-active").read_text().strip() == "beta"
        assert out["proxy"]["label"] == "beta" and out["proxy"]["installed"] is True
        assert isinstance(out["notes"], list)
        assert any("프록시 응답 없음" in n for n in out["notes"])                 # 포트 1 = 프록시 없음 - cct 출력 둘째 줄부터
        assert any("cct refresh" in n for n in out["notes"])
        blk = home / ".claude" / "tokens.env.fallback" / "blocked"
        blk.write_text("alpha\t%d\trate_limit\t1\tabcdefabcdef\tr1\n" % (srv.now_i() + 999))
        os.chmod(blk, 0o600)
        code, out = c.post("/api/use", {"label": "alpha"})
        assert code == 409 and "막힘" in out["error"]["message"]
        assert (home / ".claude" / "cct-active").read_text().strip() == "beta"
        assert (home / ".claude" / "tokens.env.fallback" / "proxy").read_text().split("\t")[2] == "beta"
        assert "fake-a" not in json.dumps(out) and "fake-b" not in json.dumps(out)
    finally:
        httpd.shutdown()
        httpd.server_close()
        app.close()


def test_use_requires_json_content_type(app, client):
    req = urllib.request.Request(client.base + "/api/use", data=b'{"label": "alt4"}', method="POST")
    req.add_header("Content-Type", "text/plain")          # 교차 출처 단순 요청 모양
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 415
    assert app.fake_cct.active == "main" and app.fake_cct.proxy["label"] == "main"
    assert calls_of(app, "use") == []


# ---------------------------------------------------------------- 로그: 잘못 남던 것과 빠졌던 것

def test_access_log_keeps_writes_errors_and_slow_reads_only(client, caplog, monkeypatch):
    caplog.set_level("INFO", logger=srv.log.name)
    assert client.get("/api/state")[0] == 200
    assert client.get("/api/nothing-here")[0] == 404
    client.req("POST", "/api/settings", {"notify": "warn"}, {"X-CCT-Write": "1"})
    lines = [r.getMessage() for r in caplog.records]
    assert not any("/api/state" in x for x in lines)             # 되풀이되는 성공한 읽기는 남지 않는다
    assert any("/api/nothing-here" in x and " 404 " in x for x in lines)
    assert any("POST /api/settings" in x and x.endswith("ms") for x in lines)
    monkeypatch.setattr(srv, "SLOW_REQUEST_MS", 0)
    client.get("/api/state")
    assert any("/api/state" in r.getMessage() for r in caplog.records)


def test_server_error_log_ignores_disconnects_but_keeps_bugs(client, app, caplog):
    httpd = srv.make_server("127.0.0.1", 0, app)
    caplog.set_level("INFO", logger=srv.log.name)
    try:
        for exc in (BrokenPipeError(), ConnectionResetError(), TimeoutError(), KeyError("bug")):
            try:
                raise exc
            except Exception:
                httpd.handle_error(None, ("127.0.0.1", 1))
    finally:
        httpd.server_close()
    assert [(r.levelname, r.exc_info[0]) for r in caplog.records] == [("ERROR", KeyError)]


def test_proxy_latest_orders_by_header_time_and_settles_parallel_requests():
    db, now = srv.DashDB(), int(time.time())
    R = now + 3000

    def add(n, end, u, dur=0, reset=R, status="allowed"):
        row = srv.proxy_row({"ts": end, "label": "alt2", "rid": "q%d" % n, "device": "mac", "status": 200,
                             "dur_ms": dur * 1000, "u5h": u, "r5h": reset, "s5h": status})
        assert db.proxy_add([row]) == 1

    add(1, now - 300, 0.90)
    add(2, now - 100, 0.60, dur=590)                     # 10분 전에 시작한 긴 응답이 나중에 끝났다 - 옛 값
    assert db.proxy_latest(now - 3600)["alt2"][:2] == (now - 300, 0.90)
    add(3, now - 60, 0.91)
    add(4, now - 58, 0.89)                               # 동시에 떠 있던 요청의 조금 낮은 값
    assert db.proxy_latest(now - 3600)["alt2"][:2] == (now - 58, 0.91)
    add(5, now - 5, 0.02, reset=R + 18000)               # 새 창은 낮아도 바로 따른다
    at, u5, u7, r5, r7, s5, *_ = db.proxy_latest(now - 3600)["alt2"]
    assert (at, u5, u7, r5, r7, s5) == (now - 5, 0.02, None, R + 18000, None, "allowed")


def test_alert_does_not_flap_on_parallel_responses(app, tmp_path):
    app.snapshot()
    now, path = int(time.time()), tmp_path / "px.jsonl"
    app.proxy_log = path
    write_proxy_log(path, [])
    for i, u in enumerate((0.91, 0.89, 0.91, 0.89, 0.90)):
        write_proxy_log(path, [{"ts": now - 20 + i, "label": "alt4", "rid": "f%d" % i, "device": "mac", "status": 200,
                                "dur_ms": 500, "u5h": u, "r5h": now + 3000, "s5h": "allowed"}], mode="a")
        app._proxy_tick()
    events = [e for e in app.state.alerts_view(50)["events"] if e["label"] == "alt4"]
    assert [e["level"] for e in events] == ["crit"]


def test_alert_clear_says_reset_or_current_value(app):
    now = int(time.time())

    def usage(u, reset):
        return {"state": "ok", "windows": {"5h": {"utilization": u, "reset": reset, "status": "allowed"}}}

    app._update_alerts("main", usage(0.95, now + 3000))
    app._update_alerts("main", usage(0.30, now + 3000))
    ev = app.state.alerts_view(1)["events"][0]
    assert (ev["level"], ev["util"], ev.get("why")) == ("ok", 0.30, None)         # 걸렸던 때의 0.95 가 아니다
    app._update_alerts("main", usage(0.95, now + 3000))
    app._update_alerts("main", usage(0.01, now + 3000 + 18000))
    ev = app.state.alerts_view(1)["events"][0]
    assert (ev["level"], ev["util"], ev["why"]) == ("ok", 0.01, "reset")


def test_alert_of_an_idle_account_ends_with_its_window(app):
    now = int(time.time())
    app._update_alerts("main", {"state": "ok", "windows": {
        "5h": {"utilization": 0.95, "reset": now - 1, "status": "allowed"},
        "7d": {"utilization": 0.95, "reset": now + 900, "status": "allowed"}}})
    assert len(app.state.alerts_view()["active"]) == 2
    app._expire_alerts()
    view = app.state.alerts_view()
    assert [a["win"] for a in view["active"]] == ["7d"]          # 아직 안 끝난 창은 그대로 둔다
    assert view["events"][0]["win"] == "5h" and view["events"][0]["why"] == "reset"


def test_probe_failure_alert_names_the_cause(app):
    sent = []
    app.notifier = lambda _t, msg: sent.append(msg)
    for state in ("token_invalid", "no_response", "parse_error"):
        app._update_alerts("main", {"state": "ok", "windows": {}})
        app._update_alerts("main", {"state": state, "windows": None})
    assert len(sent) == 3
    assert "401" in sent[0] and "토큰 무효 여부 미확인" in sent[1] and "해석 실패" in sent[2]
    assert app.state.alerts_view(1)["events"][0]["status"] == "parse_error"
    app._update_alerts("main", {"state": "ok", "windows": {}})
    app._update_alerts("main", {"state": "no_response", "windows": None, "probe": {"denied": "403"}})
    assert sent[3].endswith("(403)") and "네트워크" not in sent[3] and "(" not in sent[1]     # 답이 왔으면 그 코드를 적는다


def test_run_log_merges_repeated_lookups_but_not_actions(tmp_path):
    state = srv.State(tmp_path / "s.json")
    state.log_add("cct use main", 0, 5)
    for _ in range(300):                                                 # 보관 수(200)보다 많이
        state.log_add("cct usage --json main", 0, 7)
        state.log_add("provider usage all", 0, 9)
    state.log_add("cct usage --json main", 0, 7, note="token_invalid")   # 결과가 바뀌면 새 줄
    state.log_add("cct usage --json main", 0, 7)
    state.log_add("cct use main", 0, 5)
    rows = [(x["cmd"], x.get("n"), x.get("note")) for x in state.log_view()]
    assert rows == [("cct use main", None, None), ("cct usage --json main", None, None),
                    ("cct usage --json main", None, "token_invalid"), ("provider usage all", 300, None),
                    ("cct usage --json main", 300, None), ("cct use main", None, None)]
    old = state.data["log"][3]
    old["first"] -= 2 * 86400                                            # 날이 바뀌면 합치지 않는다
    state.log_add("provider usage all", 0, 9)
    assert state.log_view()[0].get("n") is None


def test_probe_log_line_carries_the_failure_state(client, app):
    app.fake_cct.usage_lines["main"].update(state="token_invalid", windows=None)
    refresh_and_wait(client, {"label": "main"})
    assert [x["note"] for x in app.state.log_view() if "usage" in x["cmd"]] == ["token_invalid"]


def test_scan_logs_first_summary_and_new_broken_lines_once(tmp_path, pricing, caplog):
    caplog.set_level("INFO", logger=srv.log.name)
    f = tmp_path / "p" / "s1.jsonl"
    make_jsonl(f, [entry("2026-09-16T01:00:00Z", "claude-known-20260101", mid="a", rid="r1")])
    with open(f, "a", encoding="utf-8") as fh:
        fh.write('{"message": {"usage": broken\n{"message": {"usage": 아직 쓰는 중')
    scanner = srv.TokenScanner(srv.DashDB(), tmp_path)

    def scan():
        caplog.clear()
        scanner._scan()
        return [(r.levelname, r.getMessage()) for r in caplog.records]

    (level, text), = scan()
    assert level == "WARNING" and "바뀐 1개" in text and "깨진 1줄" in text
    assert scan() == []                                                  # 바뀐 것이 없다
    with open(f, "a", encoding="utf-8") as fh:
        fh.write("}}\n")                                                 # 쓰던 줄이 깨진 채 끝났다
    (level, text), = scan()
    assert level == "WARNING" and "깨진 1줄" in text                  # 앞서 알린 줄은 다시 세지 않는다


def test_proxy_ingest_reports_skipped_lines_and_keeps_error_kinds(client, app, tmp_path, caplog):
    caplog.set_level("INFO", logger=srv.log.name)
    now, path = int(time.time()), tmp_path / "px.jsonl"
    base = {"label": "main", "device": "mac"}
    write_proxy_log(path, [
        {**base, "ts": now, "rid": "e1", "status": 529, "err": "overloaded_error", "cw": 30, "cw1h": 20},
        {**base, "ts": now, "rid": "e2", "status": 529, "err": "overloaded_error"},
        {**base, "ts": now, "status": 502, "err": "connect:gaierror"},
        {**base, "ts": now, "rid": "e4", "status": 404},                              # 종류가 없던 옛 줄
        {**base, "ts": now, "rid": "e5", "status": 200, "err": "client_closed"},      # 부른 쪽이 끊음 - 실패가 아니다
        {**base, "ts": now, "rid": "e6", "status": 400, "err": "문장이 들어온 이상한 값"},
        {**base, "ts": now, "rid": "e7", "status": 200},
        {**base, "ts": now - 90000, "rid": "e8", "status": 500, "err": "api_error"}])
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("깨진 줄\n")
    assert srv.proxy_ingest(app.db, path) == 8
    assert [r.getMessage() for r in caplog.records if r.levelname == "WARNING"] == ["프록시 기록 1줄 제외(다른 형식)"]
    assert app.db.conn.execute("SELECT cache_write, cache_write_1h, err FROM proxy_requests WHERE rid = 'e1'").fetchone() == (
        30, 20, "overloaded_error")
    errs = client.get("/api/proxy")[1]["errors"]
    assert errs[0] == {"err": "overloaded_error", "n": 2, "last": now}
    assert {e["err"]: e["n"] for e in errs} == {"overloaded_error": 2, "connect:gaierror": 1, "http_404": 1, "http_400": 1}


def test_rebuild_is_logged_for_an_old_db_only(tmp_path, caplog):
    caplog.set_level("INFO", logger=srv.log.name)
    db = srv.DashDB(tmp_path / "d.sqlite3")
    srv.TokenScanner(db, tmp_path / "none")
    assert caplog.records == []                                                  # 처음 만드는 DB
    db.proxy_add([srv.proxy_row({"ts": 1, "label": "main", "rid": "a1"})])
    db.meta_set("pricing_version", "old")
    with db.conn:
        db.conn.execute("DROP INDEX idx_proxy_failed")
        db.conn.execute("ALTER TABLE proxy_requests DROP COLUMN err")
    db.close()
    srv.TokenScanner(srv.DashDB(tmp_path / "d.sqlite3"), tmp_path / "none")
    assert [r.getMessage().split(", ")[0] for r in caplog.records] == ["프록시 기록 표에 열 추가", "단가표나 집계 형식 변경"]


def test_source_commit_is_short_hash_or_dash(monkeypatch):
    assert srv.source_commit() == "-" or 7 <= len(srv.source_commit()) <= 40

    def missing(*_a, **_k):
        raise FileNotFoundError
    monkeypatch.setattr(srv.subprocess, "run", missing)
    assert srv.source_commit() == "-"
