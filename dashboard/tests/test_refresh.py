"""갱신을 누른 때부터 새 값이 보일 때까지의 길을 지키는 시험.

- 이미 아는 새 값(프록시 헤더)이 있으면 묻지 않는다. 없는 창(7f)을 있는 것처럼 새것으로 보지 않는다.
- 값은 창마다 잰 시각으로 견준다. 늦게 온 옛 답이 새 값을 덮지 않는다.
- 끝난 계정부터 바로 알린다. 답이 없는 계정 하나가 나머지를 막지 않는다.
- 미리 하는 조회는 사용량을 쓰지 않는 것만, 화면을 쓰는 동안만, 상한 안에서만 한다.
실행: uv run --with pytest pytest dashboard/tests/test_refresh.py -q
"""

from __future__ import annotations

import json
import threading
import time

import pytest

import test_server as ts
from test_server import (FAKE_TOKEN, WRITE, app, calls_of, client, fresh_price_memo,  # noqa: F401  (fixture)
                         refresh_and_wait, wait_state, write_proxy_log)

srv, pb, pv = ts.srv, ts.srv.pb, ts.srv.pv


def until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def window(u, reset, at=None):
    return {"utilization": u, "reset": reset, "status": "allowed", **({} if at is None else {"at": at})}


def ok(label="main", **windows):
    return {"label": label, "state": "ok", "windows": windows}


@pytest.fixture()
def proxied(app, tmp_path):
    """프록시 기록에 한 줄을 더하는 함수. 시각은 지금부터 ago 초 전에 온 헤더다."""
    log, lines = tmp_path / "proxy.jsonl", []
    app.proxy_log = log
    write_proxy_log(log, [])

    def add(label="main", ago=0, u5=0.5, u7=0.6, **over):
        now = int(time.time())
        lines.append({"ts": now - ago, "label": label, "rid": "r%d" % len(lines), "device": "mac", "status": 200,
                      "u5h": u5, "r5h": now // 18000 * 18000 + 18000, "s5h": "allowed",
                      "u7d": u7, "r7d": now // 604800 * 604800 + 604800, "s7d": "allowed", **over})
        write_proxy_log(log, lines)
    return add


def probed(app, label="main", ago=0, **windows):
    """직접 조회가 남긴 기록. 7f 까지 있다."""
    at = int(time.time()) - ago
    app.state.observe(label, ok(label, **(windows or {"5h": window(0.1, at + 9000), "7d": window(0.2, at + 90000),
                                                      "7d_oi": window(0.3, at + 90000)})), at)


# ---------------------------------------------------------------- 창마다 잰 시각

def test_late_probe_does_not_cover_newer_header(app):
    now = int(time.time())
    app.state.observe("main", {**ok(**{"5h": window(0.5, now + 100, now - 2)}), "source": "proxy"}, now - 2, partial=True)
    # 30초 전에 떠난 조회가 이제야 돌아왔다 - 5h 는 헤더가 더 새롭고, 헤더에 없던 창은 이 조회가 안다
    got = app.state.observe("main", ok(**{"5h": window(0.4, now + 100), "7d_oi": window(0.3, now + 900)}), now - 30)
    assert got["windows"]["5h"]["utilization"] == 0.5 and got["windows"]["5h"]["at"] == now - 2
    assert got["windows"]["7d_oi"] == window(0.3, now + 900, now - 30)
    assert app.state.account("main")["usage_at"] == now - 2


def test_older_header_does_not_cover_newer_probe(app):
    now = int(time.time())
    probed(app, ago=5)
    old = {**ok(**{"5h": window(0.05, now + 9000), "7d": window(0.05, now + 90000)}), "source": "proxy"}
    assert app.state.observe("main", old, now - 6, partial=True) is None
    assert app.state.account("main")["usage"]["windows"]["5h"]["utilization"] == 0.1


def test_failed_probe_keeps_value_measured_after_it_left(app):
    now = int(time.time())
    probed(app, ago=100)
    fail = {"label": "main", "state": "no_response", "windows": None}
    app.state.observe("main", {**ok(**{"5h": window(0.5, now + 100)}), "source": "proxy"}, now - 2, partial=True)
    assert app.state.observe("main", fail, now - 30) is None
    assert app.state.account("main")["usage"]["state"] == "ok"
    # 거꾸로, 실패보다 먼저 잰 헤더가 나중에 적재돼도 실패를 가리지 않는다
    assert app.state.observe("main", fail, now)["state"] == "no_response"
    late = {**ok(**{"5h": window(0.5, now + 100)}), "source": "proxy"}
    assert app.state.observe("main", late, now - 1, partial=True) is None
    assert app.state.account("main")["usage"]["state"] == "no_response"
    # 새 헤더와 함께 왔어도, 고른 값이 실패보다 먼저 잰 것이면 마찬가지다
    late["windows"]["5h"]["at"] = now - 1
    assert app.state.observe("main", late, now + 1, partial=True) is None


def test_older_header_does_not_revive_a_closed_window(app):
    now = int(time.time())
    app.state.observe("main", ok(**{"5h": None, "7d": window(0.2, now + 90000)}), now - 5)      # 5h 창이 없다는 답
    old = {**ok(**{"5h": window(0.9, now + 9)}), "source": "proxy"}
    assert app.state.observe("main", old, now - 60, partial=True) is None
    assert app.state.observe("main", old, now, partial=True)["windows"]["5h"]["at"] == now


def test_closed_window_stays_closed_in_a_record_without_full_at(app):
    # 옛 상태 파일의 직접 조회(5h 만 있다) 뒤에 5h 헤더가 오고, 그 앞에 잰 7d 헤더가 늦게 온다
    now = int(time.time())
    app.state.data["accounts"]["main"] = {"usage": ok(**{"5h": window(0.2, now + 900)}), "usage_at": now - 20}
    header = lambda **w: {**ok(**w), "source": "proxy"}                                     # noqa: E731
    app.state.observe("main", header(**{"5h": window(0.3, now + 900)}), now - 10, partial=True)
    assert app.state.observe("main", header(**{"7d": window(0.9, now + 90000)}), now - 30, partial=True) is None


def test_header_before_the_failure_does_not_hide_one_after_it(app, proxied):
    proxied(ago=30, u5=0.9)
    app.state.observe("main", {"label": "main", "state": "no_response", "windows": None}, int(time.time()) - 20)
    proxied(ago=10, u5=0.7)
    app._proxy_tick()
    got = app.state.account("main")["usage"]
    assert got["state"] == "ok" and got["windows"]["5h"]["utilization"] == 0.7


def test_header_leaves_premium_window_with_its_own_time(client, app, proxied):
    probed(app, ago=4000)
    proxied()
    app._proxy_tick()
    w = client.get("/api/state")[1]["accounts"][0]["usage"]["windows"]
    now = time.time()
    assert w["5h"]["utilization"] == 0.5 and now - w["5h"]["at"] < 5
    assert w["7d_oi"]["utilization"] == 0.3 and now - w["7d_oi"]["at"] >= 4000      # 새 시각을 붙이지 않는다


def test_premium_window_from_older_record_has_no_time(app):
    # 창마다 시각을 적기 전의 상태 파일: 프록시가 덮은 기록의 7f 는 언제 잰 것인지 알 수 없다
    now = int(time.time())
    app.state.set_usage("main", {**ok(**{"5h": window(0.1, now + 9), "7d_oi": window(0.3, now + 9)}), "source": "proxy"}, at=now - 50)
    got = app.state.observe("main", {**ok(**{"5h": window(0.2, now + 9)}), "source": "proxy"}, now, partial=True)
    assert "at" not in got["windows"]["7d_oi"] and got["windows"]["5h"]["at"] == now


def test_each_window_keeps_time_of_header_that_carried_it():
    db, now = srv.DashDB(), int(time.time())
    for n, (at, w) in enumerate(((now - 90, {"u5h": 0.4, "r5h": now + 900}), (now - 10, {"u7d": 0.5, "r7d": now + 9000}))):
        db.proxy_add([srv.proxy_row({"ts": at, "label": "main", "rid": "w%d" % n, "status": 200, **w})])
    assert db.proxy_latest(now - 600)["main"][7:9] == (now - 90, now - 10)


def test_settled_value_keeps_its_own_time():
    # 잇달아 온 헤더 가운데 높은 값을 고르면 시각도 그 헤더의 것이다 - 그 사이의 직접 조회를 덮지 않게
    db, now = srv.DashDB(), int(time.time())
    for n, (at, u) in enumerate(((now - 4, 0.8), (now - 2, 0.5))):
        db.proxy_add([srv.proxy_row({"ts": at, "label": "main", "rid": "s%d" % n, "status": 200, "u5h": u, "r5h": now + 900})])
    got = db.proxy_latest(now - 600)["main"]
    assert got[1] == 0.8 and got[7] == now - 4 and got[9] == now - 2


def test_higher_header_logged_late_still_counts(app, proxied):
    # 먼저 잰 80% 응답이 오래 걸려, 뒤에 잰 75% 보다 늦게 적힌다. 같은 창에서 사용률은 줄지 않는다
    shown = lambda: app.state.account("main")["usage"]["windows"]["5h"]["utilization"]         # noqa: E731
    proxied(ago=10, u5=0.75)
    app._proxy_tick()
    proxied(ago=1, dur_ms=30_000, u5=0.80)
    app._proxy_tick()
    assert shown() == 0.80
    # 같은 초에 직접 조회한 더 높은 값을, 다시 읽은 옛 줄이 끌어내리지 않는다
    seen = app.state.account("main")["usage"]["windows"]["5h"]
    app.state.observe("main", ok(**{"5h": window(0.9, seen["reset"])}), seen["at"])
    proxied(label="alt4")
    app._proxy_tick()
    assert shown() == 0.9
    # 그 사이에 직접 조회한 값은 더 옛 헤더가 덮지 못한다
    now = int(time.time())
    reset = app.state.account("main")["usage"]["windows"]["5h"]["reset"]
    app.state.observe("main", ok(**{"5h": window(0.6, reset)}), now - 5)
    late = {**ok(**{"5h": window(0.8, reset)}), "source": "proxy"}
    assert app.state.observe("main", late, now - 20, partial=True) is None and shown() == 0.6
    # 직접 조회 뒤에 새 헤더가 한 번 더 왔어도 마찬가지다
    app.state.observe("main", {**ok(**{"5h": window(0.61, reset)}), "source": "proxy"}, now - 3, partial=True)
    assert app.state.observe("main", late, now - 20, partial=True) is None and shown() == 0.61


def test_newer_lower_value_waits_until_values_settle(app):
    # 상태 표시줄이 60% 를 알린 직후에 온 55% 헤더는 함께 떠 있던 요청의 것이다. 오래 이어지면 받아들인다
    now = int(time.time())
    def seen(u, at, shift=0):
        app.state.observe("main", {**ok(**{"5h": window(u, now + 3600 + shift)}), "source": "proxy"}, at, partial=True)
        return app.state.account("main")["usage"]["windows"]["5h"]["utilization"]
    assert seen(0.60, now - 300) == 0.60 and seen(0.55, now - 299) == 0.60
    assert seen(0.55, now - 298, shift=2) == 0.60                     # 초기화 시각이 몇 초 흔들려도 같은 창이다
    assert seen(0.62, now - 297) == 0.62
    assert seen(0.55, now - 297 + srv.UTIL_SETTLE_SEC + 1) == 0.55
    assert seen(0.01, now, shift=5 * 3600) == 0.01                    # 새 창은 바로 받는다
    assert seen(0.99, now - 10) == 0.01                               # 늦게 적힌 지난 창의 값은 아니다


def test_settling_limit_does_not_add_up(app, proxied):
    # 기록에서 고른 값(110초 때의 50%)을 화면 값과 또 견줄 때도 한도는 마지막으로 잰 때부터 한 번만 센다
    shown = []
    for ago, used in ((200, 0.9), (90, 0.5), (70, 0.4)):
        proxied(ago=ago, u5=used)
        app._proxy_tick()
        shown.append(app.state.account("main")["usage"]["windows"]["5h"]["utilization"])
    assert shown == [0.9, 0.9, 0.5]


def test_other_window_does_not_end_the_wait(app, proxied):
    # 7d 만 실린 응답이 뒤에 와도 5h 를 마지막으로 잰 때는 그대로다
    now = int(time.time())
    probed(app, ago=200, **{"5h": window(0.9, now // 18000 * 18000 + 18000)})
    for ago, used in ((90, 0.5), (70, None)):
        proxied(ago=ago, u5=used)
        app._proxy_tick()
        seen = app.state.account("main")["usage"]["windows"]["5h"]
        assert seen["utilization"] == 0.9 and "last" not in seen


@pytest.mark.parametrize("older_record", [False, True])
def test_header_before_the_probe_does_not_hide_one_after_it(app, proxied, older_record):
    # 직접 조회(50%) 앞의 90% 헤더가 뒤에 온 70% 헤더를 가리지 않는다
    now = int(time.time())
    proxied(ago=30, u5=0.9)
    probed(app, ago=20, **{"5h": window(0.5, now // 18000 * 18000 + 18000)})
    if older_record:                                                  # full_at 을 적기 전의 상태 파일
        del app.state.data["accounts"]["main"]["full_at"]
    proxied(ago=10, u5=0.7)
    app._proxy_tick()
    assert app.state.account("main")["usage"]["windows"]["5h"]["utilization"] == 0.7


def test_statusline_updates_the_window_it_knows_better(app, tmp_path):
    now = ts._passive_setup(app, tmp_path, five=42, seven=1)
    app.state.observe("main", ok(**{"5h": window(0.1, now + 3600, now - 60), "7d": window(0.5, now + 86400, now + 60)}), now - 60)
    app._passive_tick()
    w = app.state.account("main")["usage"]["windows"]
    assert w["5h"]["utilization"] == pytest.approx(0.42) and w["7d"]["utilization"] == 0.5


# ---------------------------------------------------------------- 묻지 않아도 되는 계정

def test_refresh_uses_fresh_header_without_asking(client, app, proxied):
    probed(app, ago=300)
    proxied(ago=3)                              # 마지막 적재 뒤에 끝난 요청 - 누른 때 읽는다
    code, out = client.post("/api/refresh", {"all": True})
    assert code == 200 and "main" in out["live"] and "main" not in out["targets"]
    main = out["state"]["accounts"][0]
    assert main["usage"]["windows"]["5h"]["utilization"] == 0.5 and time.time() - main["usage_at"] < 10
    wait_state(client, lambda st: not st["refreshing"])
    assert not [c for c in calls_of(app, "usage") if "main" in c["args"]]


@pytest.mark.parametrize("body, premium_ago, asks", [
    ({"all": True}, 300, False), ({"all": True}, 1000, True),         # 전체 갱신은 7f 를 15분까지 그대로 둔다
    ({"label": "main"}, 300, True), ({"label": "main"}, 30, False)])  # 카드를 직접 누르면 7f 도 1분 안이어야 한다
def test_premium_window_decides_whether_to_ask(client, app, proxied, body, premium_ago, asks):
    probed(app, ago=premium_ago)
    proxied()
    code, out = refresh_and_wait(client, body)
    assert code == 200 and ("main" in out["targets"]) is asks
    assert bool([c for c in calls_of(app, "usage") if "main" in c["args"]]) is asks


def test_account_never_asked_about_premium_is_asked(client, app, proxied):
    # 헤더에는 7f 가 없다. 프록시만 쓰는 계정이 7f 를 영영 모르는 일이 없어야 한다
    proxied()
    _, out = refresh_and_wait(client, {"label": "main"})
    assert out["targets"] == ["main"]
    now = int(time.time())
    app.state.observe("alt4", ok("alt4", **{"5h": window(0.1, now + 9000)}), now - 1000)     # 물었더니 7f 가 없었다
    proxied(label="alt4", ago=1)
    app._last_probe.clear()
    app._proxy_tick()
    assert app._triage(["alt4"])[0] == ["alt4"]
    app.state.data["accounts"]["alt4"]["full_at"] = now - 800
    assert app._triage(["alt4"])[2] == ["alt4"]


def test_only_known_values_answers_done_at_once(client, app, proxied):
    probed(app, ago=20)
    proxied()
    client.get("/api/state")
    app.fake_cct.delay = 5                      # 셸을 한 번이라도 부르면 5초가 걸린다
    t0 = time.monotonic()
    code, out = client.post("/api/refresh", {"label": "main"})
    assert code == 200 and out["done"] is True and out["started"] is False and out["live"] == ["main"]
    assert out["state"]["refreshing"] is False and calls_of(app, "usage") == []
    assert time.monotonic() - t0 < 4


def test_rejected_token_is_not_asked_again_until_wallet_changes(client, app):
    app.fake_cct.usage_lines["main"].update(state="token_invalid", windows=None)
    asked = lambda: len([c for c in calls_of(app, "usage") if "main" in c["args"]])       # noqa: E731
    refresh_and_wait(client, {"all": True})
    assert asked() == 1
    app._last_probe.clear()
    _, out = refresh_and_wait(client, {"all": True})
    assert out["held"] == ["main"] and asked() == 1
    app._last_probe.clear()
    refresh_and_wait(client, {"label": "main"})                     # 직접 누르면 다시 묻는다
    assert asked() == 2
    app._last_probe.clear()
    app.fake_cct.wallet_sig = lambda: [99]                          # 지갑이 바뀌었다
    refresh_and_wait(client, {"all": True})
    assert asked() == 3
    app._last_probe.clear()
    app.state.data["accounts"]["main"]["invalid"]["at"] -= srv.INVALID_RETRY_SEC + 1
    refresh_and_wait(client, {"all": True})                         # 하루가 지나면 한 번 더 묻는다
    assert asked() == 4


def test_token_replaced_during_probe_is_asked_again(app):
    app.fake_cct.usage_lines["main"].update(state="token_invalid", windows=None)
    sig, real = [1], app.cct.usage
    app.cct.wallet_sig = lambda: list(sig)

    def usage(label):
        sig[0] = 2                              # 옛 토큰으로 묻는 사이 새 토큰을 넣었다
        return real(label)
    app.cct.usage = usage
    app._run_refresh(["main"])
    app._last_probe.clear()
    assert app._triage(["main"])[0] == ["main"]


def test_real_wallet_signature_follows_file(tmp_path, monkeypatch):
    wallet = tmp_path / "tokens.env"
    monkeypatch.setenv("CCT_ENV_FILE", str(wallet))
    cct = srv.Cct(cct_path=str(tmp_path / "cct.sh"), home=tmp_path)
    monkeypatch.setattr(cct, "base_env", lambda: {"CCT_ENV_FILE": str(wallet)})
    assert cct.wallet_sig() is None
    wallet.write_text("A=1\n")
    one = cct.wallet_sig()
    assert one and one == cct.wallet_sig()
    wallet.write_text("A=22\n")
    assert cct.wallet_sig() != one


def test_auto_refresh_skips_known_accounts(app, proxied):
    probed(app, ago=30)
    proxied()
    app.state.mark_invalid("alt4", app.cct.wallet_sig())
    app.state.set_usage("alt4", {"label": "alt4", "state": "token_invalid"})
    app._proxy_tick()
    app.next_auto_at = 1
    app.start_scheduler()
    assert until(lambda: calls_of(app, "usage"))
    assert until(lambda: not app.refreshing)
    asked = {c["args"][-1] for c in calls_of(app, "usage")}
    assert "alt2" in asked and not asked & {"main", "alt4"}


# ---------------------------------------------------------------- 끝난 것부터

def gate(app, slow):
    """slow 계정의 답을 손으로 놓을 때까지 붙잡는다."""
    go, real = threading.Event(), app.cct.usage

    def usage(label):
        if label == slow:
            go.wait(10)
        return real(label)
    app.cct.usage = usage
    return go


def test_finished_accounts_show_while_one_is_still_waiting(client, app):
    go = gate(app, "alt2")
    try:
        code, out = client.post("/api/refresh", {"all": True})
        assert code == 200 and out["started"]
        st = wait_state(client, lambda s: s["refreshing_labels"] == ["alt2"])
        by = {a["label"]: a for a in st["accounts"]}
        assert by["main"]["usage"]["state"] == "ok" and by["alt2"]["usage"] is None
        # 기다리는 계정이 있어도 다른 계정은 다시 갱신할 수 있고, 같은 계정은 두 번 묻지 않는다
        app._last_probe.clear()
        assert client.post("/api/refresh", {"label": "main"})[1]["started"] is True
        assert client.post("/api/refresh", {"label": "alt2"})[1]["started"] is False
    finally:
        go.set()
    wait_state(client, lambda s: not s["refreshing"])
    assert len([c for c in calls_of(app, "usage") if "alt2" in c["args"]]) == 1


def test_choosing_and_starting_are_one_step(app):
    # 물을 계정으로 고른 뒤 멈칫하는 사이 다른 요청이 그 계정을 다 물어도 또 묻지 않는다
    real, others = app._triage, []

    def triage(labels, direct=False):
        got = real(labels, direct)
        if not others:
            others.append(threading.Thread(target=lambda: [j.result() for j in app._refresh(labels)[0].values()]))
            others[0].start()
            others[0].join(0.3)
        return got
    app._triage = triage
    for job in app._refresh(["main"])[0].values():
        job.result()
    others[0].join(5)
    assert until(lambda: not app.refreshing) and len(calls_of(app, "usage")) == 1


def test_switch_during_refresh_keeps_both(client, app):
    go = gate(app, "main")
    try:
        client.post("/api/refresh", {"label": "main"})
        code, out = client.post("/api/use", {"label": "alt4"})
        assert code == 200 and out["state"]["status"]["active"] == "alt4"
        assert out["state"]["refreshing_labels"] == ["main"]
    finally:
        go.set()
    st = wait_state(client, lambda s: not s["refreshing"])
    by = {a["label"]: a for a in st["accounts"]}
    assert st["status"]["active"] == "alt4" and by["alt4"]["active"] and by["main"]["usage"]["state"] == "ok"


def test_refresh_answer_carries_switch_made_meanwhile(client, app):
    # 갱신이 계정 목록을 읽은 뒤 전환이 끝났다. 답에는 전환 뒤의 활성 계정이 있어야 한다
    client.get("/api/state")
    real = app._refresh

    def refresh(labels, direct=False):
        assert app.api_use({"label": "alt4"})[0] == 200
        return real(labels, direct)
    app._refresh = refresh
    _, out = client.post("/api/refresh", {"label": "main"})
    assert out["state"]["status"]["active"] == "alt4"


def test_state_from_old_wallet_list_has_older_number(app):
    # 옛 목록을 들고 있는 사이 전환이 끝나면, 그 목록으로 만든 상태의 번호가 전환 뒤 번호보다 작아야 버려진다
    app.snapshot()
    real = app._snap.get

    def get(*a, **kw):
        got = real(*a, **kw)
        app._snap.get = real
        app.api_use({"label": "alt4"})
        return got
    app._snap.get = get
    old, new = json.loads(app.api_state().raw), app.build_state()
    assert old["status"]["active"] == "main" and new["status"]["active"] == "alt4"
    assert old["seq"] < new["seq"]


def test_overlapping_saves_leave_readable_state(app):
    def save():
        for _ in range(30):
            app.state.save()
    crew = [threading.Thread(target=save) for _ in range(6)]
    errors = []
    hook, threading.excepthook = threading.excepthook, lambda a: errors.append(a.exc_value)
    try:
        for t in crew:
            t.start()
        for t in crew:
            t.join()
    finally:
        threading.excepthook = hook
    assert errors == [] and "accounts" in json.loads(app.state.path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 바뀌는 순간 알리기

def watch(client, st, **over):
    q = {"boot": st["server"]["boot"], "since": st["seq"], "active": 0, **over}
    return client.get("/api/watch?" + "&".join("%s=%s" % kv for kv in q.items()))


def test_watch_wakes_when_a_probe_lands(client, app):
    _, st = client.get("/api/state")
    got = []
    t = threading.Thread(target=lambda: got.append(watch(client, st)))
    t.start()
    assert until(lambda: app.pulse.waiting == 1) and not got
    app._run_refresh(["main"])
    t.join(5)
    code, new = got[0]
    assert code == 200 and new["seq"] > st["seq"] and "accounts" in new


def test_watch_wakes_again_when_the_running_probe_ends(client, app):
    go = gate(app, "main")
    _, out = client.post("/api/refresh", {"label": "main"})
    got = []
    t = threading.Thread(target=lambda: got.append(watch(client, out["state"])))
    t.start()
    assert until(lambda: app.pulse.waiting == 1)
    go.set()                                    # 시작을 이미 본 화면은 끝날 때 다시 깨어난다
    t.join(5)
    assert got[0][1].get("refreshing_labels") == [] and got[0][1]["accounts"][0]["usage"]["state"] == "ok"


def test_watch_answers_at_once_when_behind_or_restarted(client, app):
    _, st = client.get("/api/state")
    app.pulse.bump()
    assert watch(client, st)[1]["seq"] == st["seq"] + 1
    _, now = client.get("/api/state")
    assert watch(client, now, boot="0" * 12)[1]["accounts"]           # 다른 서버의 번호와 견주지 않는다


def test_watch_times_out_quietly_and_limits_waiters(client, app, monkeypatch):
    monkeypatch.setattr(srv, "WATCH_SEC", 0.05)
    _, st = client.get("/api/state")
    assert watch(client, st)[1] == {"same": True, "seq": st["seq"]}
    monkeypatch.setattr(app.pulse, "MAX_WAITING", 0)
    code, out = watch(client, st)
    assert code == 503 and out["error"]["code"] == "too_many"


def test_close_frees_waiting_screens(app):
    got = []
    t = threading.Thread(target=lambda: got.append(app.pulse.wait(app.pulse.seq, 30)))
    t.start()
    assert until(lambda: app.pulse.waiting == 1)
    app.pulse.close()
    t.join(2)
    assert got == [False]


def test_state_number_is_read_before_values(app):
    # 값을 읽는 사이 바뀐 것이 있으면 이 응답의 번호는 그 바뀜보다 앞이어야 화면이 다시 받는다
    app.snapshot()
    real = app.state.account

    def account(label):
        rec = real(label)
        app.pulse.bump()
        return rec
    before, app.state.account = app.pulse.seq, account
    assert app.build_state()["seq"] == before


def test_header_reaches_watching_screen_without_a_press(client, app, proxied, monkeypatch):
    monkeypatch.setattr(srv, "FOLLOW_SEC", 0.01)
    monkeypatch.setattr(srv, "FOLLOW_GAP_SEC", 0.0)
    app._auto_tick = 60                         # 5초마다 도는 스케줄러가 아니라 기록 파일을 보는 길로 온다
    app.start_scheduler()
    _, st = client.get("/api/state")
    got = []
    t = threading.Thread(target=lambda: got.append(watch(client, st)))
    t.start()
    assert until(lambda: app.pulse.waiting == 1)
    proxied(u5=0.77)
    t.join(5)
    assert got and got[0][1]["accounts"][0]["usage"]["windows"]["5h"]["utilization"] == 0.77
    assert calls_of(app, "usage") == []


def test_same_header_value_does_not_wake_screens_every_time(app, proxied):
    proxied(ago=20)
    app._proxy_tick()
    seq, rows = app.pulse.seq, app.db.history_count()
    proxied(ago=18)
    app._proxy_tick()
    assert app.pulse.seq == seq and app.db.history_count() == rows
    proxied(ago=17, u5=0.51)                    # 값이 움직이면 바로 알린다
    app._proxy_tick()
    assert app.pulse.seq == seq + 1 and app.db.history_count() == rows + 1


def test_same_value_after_a_failure_wakes_the_screen(app, proxied):
    # 실패한 카드가 되살아난 것은 사용률이 그대로여도 바뀐 것이다
    proxied(ago=4)
    app._proxy_tick()
    app.state.observe("main", {"label": "main", "state": "http_error", "windows": {}}, int(time.time()) - 3)
    proxied(ago=2)
    seq = app.pulse.seq
    app._proxy_tick()
    assert app.state.account("main")["usage"]["state"] == "ok" and app.pulse.seq == seq + 1


def test_failure_cannot_land_between_reading_and_storing(app, proxied, monkeypatch):
    proxied(ago=4)
    app._proxy_tick()
    proxied(ago=1)
    account, reads, landed = app.state.account, [], []
    fail = threading.Thread(target=lambda: landed.append(app.state.observe(
        "main", {"label": "main", "state": "http_error", "windows": {}}, int(time.time()) - 2)))
    def reading(label):
        got = account(label)
        reads.append(label)
        if reads.count("main") == 2:                  # 카드가 실패였는지 읽은 직후
            fail.start()
            fail.join(0.2)
        return got
    monkeypatch.setattr(app.state, "account", reading)
    app._proxy_tick()
    fail.join(3)
    assert landed == [None] and account("main")["usage"]["state"] == "ok"      # 더 새 헤더 뒤라 실패는 보이지 않는다


def test_concurrent_ticks_load_each_line_once(app, proxied):
    for n in range(40):
        proxied(ago=40 - n)
    crew = [threading.Thread(target=app._proxy_tick) for _ in range(8)]
    for t in crew:
        t.start()
    for t in crew:
        t.join()
    assert app.db.conn.execute("SELECT COUNT(*) FROM proxy_requests").fetchone()[0] == 40


def test_press_does_not_wait_long_for_running_tick(app, proxied):
    assert app._proxy_lock.acquire()
    try:
        t0 = time.monotonic()
        app._proxy_tick(wait=0.05)
        assert time.monotonic() - t0 < 5
    finally:
        app._proxy_lock.release()


# ---------------------------------------------------------------- 사용량을 쓰지 않는 조회를 미리 하기

class Source:
    """프로바이더와 agy 자리에 끼우는 가짜. 부른 것만 센다."""

    def __init__(self, *ids):
        self.ids, self.calls, self.at, self.fail = ids, [], 0, None
        self.on_done = self.on_change = None

    def slot(self, pid):
        return {"id": pid, "kind": pid, "connected": True, "refreshing": False, "usage_at": self.at}

    def view(self):
        return [self.slot(p) for p in self.ids]

    def start_refresh_usage(self, provider=None, force=False, on_done=None, quiet=False):
        self.calls.append((provider, quiet))
        on_done(self.fail, 1)
        return True

    def close(self):
        pass


@pytest.fixture()
def shelf(app, monkeypatch):
    src, clock = Source("openai", "xai"), [1000.0]
    app.providers, app.agy = src, None
    monkeypatch.setattr(srv.time, "monotonic", lambda: clock[0])
    src.clock = clock
    app.state.bump_spared(1000)

    def tick(sec=0):
        clock[0] += sec
        app._active_at = clock[0]
        app._prefetch_tick()
        return len(src.calls)
    src.tick = tick
    yield src
    monkeypatch.undo()


def test_prefetch_only_while_screen_is_in_use(app, shelf):
    app._active_at = float("-inf")
    app._prefetch_tick()
    assert shelf.calls == []
    assert shelf.tick() == 2 and shelf.calls == [("openai", True), ("xai", True)]
    assert shelf.tick(srv.PREFETCH_SEC - 1) == 2 and shelf.tick(2) == 4
    shelf.clock[0] += srv.PREFETCH_SEC + srv.WATCH_SEC          # 그 뒤로 화면이 조용하다
    app._prefetch_tick()
    assert len(shelf.calls) == 4 and calls_of(app, "usage") == []


def test_prefetch_backs_off_after_failures_and_recovers(app, shelf):
    shelf.ids, shelf.fail = ("openai",), pv.ProviderError("http_500", "HTTP 500")
    assert shelf.tick() == 1
    assert shelf.tick(srv.PREFETCH_SEC + 1) == 1 and shelf.tick(srv.PREFETCH_SEC) == 2      # 두 배
    assert shelf.tick(srv.PREFETCH_SEC * 4 - 1) == 2 and shelf.tick(2) == 3                 # 네 배
    app._prefetch["openai"][1] = 50
    assert shelf.tick(srv.PREFETCH_MAX_GAP - 1) == 3                                        # 끝없이 늘지는 않는다
    shelf.fail = None
    assert shelf.tick(2) == 4 and shelf.tick(srv.PREFETCH_SEC + 1) == 5


def test_prefetch_stops_at_daily_limit(app, shelf, monkeypatch):
    monkeypatch.setattr(srv, "PREFETCH_DAY_MAX", 3)
    for _ in range(5):
        shelf.tick(srv.PREFETCH_SEC + 1)
    assert len(shelf.calls) == 3 and app.build_state()["budget"]["prefetches"] == 3
    app.state.data["budget"]["day"] = "2000-01-01"
    app.state.bump_spared(1000)
    assert shelf.tick(srv.PREFETCH_SEC + 1) == 5


def test_prefetch_count_is_written_before_asking(app, shelf, monkeypatch):
    # 묻자마자 꺼져도 다시 떴을 때 쓴 횟수를 안다
    kept, ask = [], app.providers.start_refresh_usage
    def asking(*a, **k):
        kept.append(json.loads(app.state.path.read_text())["budget"]["prefetches"])
        return ask(*a, **k)
    monkeypatch.setattr(app.providers, "start_refresh_usage", asking, raising=False)
    shelf.tick()
    assert kept == [1, 2]


def test_prefetch_never_exceeds_probes_spared_today(app, shelf):
    # 외부 조회 합이 늘지 않게, 묻지 않고 넘긴 프로브만큼만 미리 읽는다
    app.state.data["budget"]["spared"] = 0
    assert shelf.tick() == 0
    app.state.mark_invalid("alt4", app.cct.wallet_sig())
    app.state.set_usage("alt4", {"label": "alt4", "state": "token_invalid"})
    for _ in range(3):
        assert app._triage(["alt4"])[3] == ["alt4"]
    assert app.state.data["budget"]["spared"] == 1                    # 잇달아 누른 것은 한 번이다
    app._spared.clear()
    app._running["alt4"] = object()                                   # 이미 묻는 중이면 아낀 것이 아니다
    app._triage(["alt4"])
    del app._running["alt4"]
    assert app.state.data["budget"]["spared"] == 1
    assert shelf.tick(srv.PREFETCH_SEC + 1) == 1 and shelf.tick(srv.PREFETCH_SEC + 1) == 1


def test_prefetch_skips_recent_values(app, shelf):
    shelf.at = int(time.time()) - 10
    assert shelf.tick() == 0


def test_watch_marks_screen_in_use_only_when_told(client, app, monkeypatch):
    monkeypatch.setattr(srv, "WATCH_SEC", 0.01)
    _, st = client.get("/api/state")
    watch(client, st)
    assert app._active_at == float("-inf")
    watch(client, st, active=1)
    assert app._active_at > 0
