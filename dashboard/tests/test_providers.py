"""providers.py 테스트.

실계정·실엔드포인트 호출은 0회다. 토큰 교환은 로컬 가짜 토큰 서버,
사용량 파싱은 2026-09 실캡처 형태의 픽스처 dict 로 검증한다.
실행: cd ~/cct && uv run --with pytest pytest dashboard/tests -q
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PROVIDERS_PY = HERE.parent / "providers.py"

_spec = importlib.util.spec_from_file_location("cct_dash_providers", PROVIDERS_PY)
pv = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(pv)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def fake_jwt(payload: dict) -> str:
    head = b64url(json.dumps({"alg": "none"}).encode())
    body = b64url(json.dumps(payload).encode())
    return "%s.%s.sig" % (head, body)


# 2026-09 실캡처와 같은 형태(값은 합성)
WHAM_USAGE = {
    "plan_type": "plus",
    "email": "User@Example.com",
    "rate_limit": {
        "allowed": True,
        "primary_window": {"used_percent": 43, "limit_window_seconds": 18000,
                           "reset_after_seconds": 12452, "reset_at": 1789776322},
        "secondary_window": {"used_percent": 24, "limit_window_seconds": 604800,
                             "reset_after_seconds": 44365, "reset_at": 1789808235},
    },
}
XAI_BILLING = {
    "config": {
        "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY",
                          "start": "2026-09-17T08:15:08.459639+00:00",
                          "end": "2026-09-24T08:15:08.459639+00:00"},
        "creditUsagePercent": 2.0,
        "productUsage": [{"product": "GrokBuild", "usagePercent": 2.0}],
    },
}


# ---------------------------------------------------------------- 단위

def test_pkce_challenge_matches_verifier():
    verifier, challenge = pv.make_pkce()
    assert len(verifier) >= 43
    assert challenge == b64url(hashlib.sha256(verifier.encode()).digest())
    assert pv.make_pkce()[0] != verifier


def test_decode_jwt_payload_roundtrip_and_garbage():
    assert pv.decode_jwt_payload(fake_jwt({"sub": "u1"})) == {"sub": "u1"}
    assert pv.decode_jwt_payload("not-a-jwt") == {}
    assert pv.decode_jwt_payload("a.!!!.c") == {}


def test_extract_account_id_priority():
    chat = fake_jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acc-1"}})
    assert pv.extract_account_id(chat, None) == "acc-1"
    assert pv.extract_account_id(fake_jwt({"sub": "user-9"}), None) == "user-9"
    assert pv.extract_account_id(None, None) is None


def test_parse_openai_usage_real_shape():
    out = pv.parse_openai_usage(WHAM_USAGE)
    assert out["plan"] == "plus"
    assert out["email"] == "user@example.com"
    assert out["windows"]["5h"] == {"used_pct": 43, "reset_at": 1789776322}
    assert out["windows"]["7d"] == {"used_pct": 24, "reset_at": 1789808235}


def test_parse_openai_usage_names_windows_by_length():
    def names(primary, secondary=None):
        win = lambda sec: None if sec is None else {"used_percent": 7, "reset_at": 1, **({"limit_window_seconds": sec} if sec else {})}
        return list(pv.parse_openai_usage({"rate_limit": {"primary_window": win(primary),
                                                          "secondary_window": win(secondary)}})["windows"])
    assert names(604800) == ["7d"]                 # 주간 한도만 있는 계정은 첫 창이 7d 다
    assert names(18000, 604800) == ["5h", "7d"]
    assert names(2592000) == ["30d"] and names(10800) == ["3h"]
    assert names(0, 0) == ["5h", "7d"]             # 길이가 없으면 자리로 정한다


def test_parse_openai_usage_rejects_empty():
    with pytest.raises(pv.ProviderError):
        pv.parse_openai_usage({"rate_limit": {}})
    with pytest.raises(pv.ProviderError):
        pv.parse_openai_usage({})


def test_parse_xai_usage_real_shape():
    out = pv.parse_xai_usage(XAI_BILLING)
    weekly = out["windows"]["weekly"]
    assert weekly["used_pct"] == 2.0
    # 2026-09-24T08:15:08+00:00 의 epoch
    assert weekly["reset_at"] == 1790237708
    assert out["products"] == [{"name": "GrokBuild", "used_pct": 2.0}]


def test_parse_xai_usage_percent_defaults_to_zero():
    data = {"config": {"currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY",
                                         "end": "2026-09-24T00:00:00+00:00"}}}
    assert pv.parse_xai_usage(data)["windows"]["weekly"]["used_pct"] == 0.0


def test_store_mode_600_and_roundtrip(tmp_path):
    store = pv.ProviderStore(tmp_path / "prov.json")
    store.update("openai", access="tok", refresh="ref", expires=123)
    assert (tmp_path / "prov.json").stat().st_mode & 0o777 == 0o600
    again = pv.ProviderStore(tmp_path / "prov.json")
    assert again.get("openai")["refresh"] == "ref"
    again.drop("openai")
    assert pv.ProviderStore(tmp_path / "prov.json").get("openai") == {}


def test_creds_from_token_response_validates():
    with pytest.raises(pv.ProviderError):
        pv.creds_from_token_response({"expires_in": 10})
    cred = pv.creds_from_token_response(
        {"access_token": fake_jwt({"sub": "u", "email": "A@B.C"}), "expires_in": 60})
    assert cred["refresh"] == ""
    assert cred["email"] == "a@b.c"
    assert cred["account_id"] == "u"
    # 회전 안 된 refresh 는 fallback 유지
    cred = pv.creds_from_token_response({"access_token": "x.y.z"}, refresh_fallback="keep")
    assert cred["refresh"] == "keep"


# ---------------------------------------------------------------- 가짜 토큰 서버

class FakeTokenServer:
    """authorization_code·refresh_token grant 를 흉내낸다."""

    def __init__(self):
        self.requests: list[dict] = []
        self.account = "user-1"            # 발급 토큰의 sub(계정 식별자) - 칸 중복 시험용
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                form = dict((k, v[0]) for k, v in
                            urllib.parse.parse_qs(self.rfile.read(length).decode()).items())
                outer.requests.append(form)
                grant = form.get("grant_type")
                body = {
                    "access_token": fake_jwt({"sub": outer.account, "email": "t@x.ai",
                                              "exp": int(time.time()) + 3600}),
                    "refresh_token": "rot-%d" % len(outer.requests),
                    "expires_in": 3600,
                }
                if grant not in ("authorization_code", "refresh_token"):
                    self.send_response(400)
                    self.end_headers()
                    return
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d/token" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def token_server():
    server = FakeTokenServer()
    yield server
    server.close()


def make_spec(token_url: str, port: int = 0) -> dict:
    return {"name": "T", "vendor": "test", "auth_url": "https://auth.invalid/authorize",
            "token_url": token_url, "client_id": "cid-test", "scope": "openid",
            "callback_host": "127.0.0.1", "callback_port": port,
            "callback_path": "/cb", "extra_auth_params": {"originator": "cct_test"}}


def manager_with(tmp_path, token_server, fetcher=None):
    spec = make_spec(token_server.url)
    store = pv.ProviderStore(tmp_path / "prov.json")
    fetchers = {"t": fetcher or (lambda cred: {"windows": {"5h": {"used_pct": 1}}})}
    return pv.ProviderManager(store=store, specs={"t": spec}, fetchers=fetchers)


def browser_get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


# ---------------------------------------------------------------- 플로우

def test_login_flow_end_to_end(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        out = mgr.start_login("t")
        session = mgr._sessions["t"]
        assert "code_challenge=" in out["auth_url"]
        assert "state=" + session.state in out["auth_url"]
        assert "originator=cct_test" in out["auth_url"]

        code, page = browser_get(session.redirect_uri + "?code=abc&state=" + session.state)
        assert code == 200 and "연결 완료" in page
        assert session.done.wait(5) and session.error is None

        rec = mgr.store.get("t")
        assert rec["refresh"].startswith("rot-")
        assert rec["account_id"] == "user-1"
        sent = token_server.requests[0]
        assert sent["grant_type"] == "authorization_code"
        assert sent["code"] == "abc"
        assert sent["redirect_uri"] == session.redirect_uri
        # 연결 직후 사용량이 채워졌다(_after_login)
        assert rec["usage"] == {"windows": {"5h": {"used_pct": 1}}}
        view = mgr.view()[0]
        assert view["connected"] is True
        assert "access" not in view and "refresh" not in view
    finally:
        mgr.close()


def test_login_rejects_state_mismatch_and_error_param(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.start_login("t")
        session = mgr._sessions["t"]
        code, page = browser_get(session.redirect_uri + "?code=abc&state=WRONG")
        assert code == 400
        assert mgr.store.get("t") == {}
        assert not session.done.is_set()          # 세션은 계속 대기(재시도 가능)

        code, _ = browser_get(session.redirect_uri + "?error=access_denied&state=" + session.state)
        assert code == 200
        assert session.done.wait(5) and "거부" in session.error
        assert mgr.store.get("t") == {}
        assert not token_server.requests
    finally:
        mgr.close()


def test_login_port_busy(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.start_login("t")
        taken = mgr._sessions["t"]._httpd.server_address[1]
        spec2 = make_spec(token_server.url, port=taken)
        mgr2 = pv.ProviderManager(store=pv.ProviderStore(tmp_path / "p2.json"),
                                  specs={"t": spec2}, fetchers={"t": lambda c: {}})
        with pytest.raises(pv.ProviderError) as err:
            mgr2.start_login("t")
        assert err.value.code == "port_busy"
    finally:
        mgr.close()


def test_refresh_rotates_and_persists(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.store.update("t", access="old", refresh="orig", expires=pv.now_i() - 10)
        mgr.refresh_usage("t", force=True)
        rec = mgr.store.get("t")
        assert rec["refresh"] == "rot-1"          # 회전된 refresh 가 저장됨
        assert rec["expires"] > pv.now_i()
        assert token_server.requests[0]["grant_type"] == "refresh_token"
        assert token_server.requests[0]["refresh_token"] == "orig"
        assert rec["usage_at"] is not None
    finally:
        mgr.close()


def test_refresh_usage_records_error_without_token(tmp_path, token_server):
    def boom(cred):
        raise pv.ProviderError("http_401", "HTTP 401")
    mgr = manager_with(tmp_path, token_server, fetcher=boom)
    try:
        secret = "sk-SECRET-TOKEN-VALUE"
        mgr.store.update("t", access=secret, refresh="r", expires=pv.now_i() + 3600)
        with pytest.raises(pv.ProviderError):
            mgr.refresh_usage("t", force=True)
        rec = mgr.store.get("t")
        assert rec["usage_error"]["code"] == "http_401"
        assert secret not in json.dumps(rec["usage_error"])  # 오류 기록에 토큰 미포함
        view = [x for x in mgr.view() if x["id"] == "t"][0]
        assert view["usage_error"]["code"] == "http_401"
    finally:
        mgr.close()


def test_refresh_usage_cooldown(tmp_path, token_server):
    calls = []
    mgr = manager_with(tmp_path, token_server,
                       fetcher=lambda cred: calls.append(1) or {"windows": {}})
    try:
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600)
        mgr.refresh_usage("t", force=True)
        mgr.refresh_usage("t")                    # 쿨다운 - 실제 호출 없음
        assert len(calls) == 1
        mgr.refresh_usage("t", force=True)
        assert len(calls) == 2
    finally:
        mgr.close()


def test_logout_drops_credential(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.store.update("t", access="a", refresh="r", expires=1)
        mgr.logout("t")
        assert mgr.store.get("t") == {}
        assert mgr.view()[0]["connected"] is False
    finally:
        mgr.close()


def slow_manager(tmp_path, token_server, **kw):
    """조회가 gate 를 열 때까지 멈추는 매니저 - (매니저, 조회 시작 신호, gate)."""
    entered, gate = threading.Event(), threading.Event()

    def fetch(cred):
        entered.set()
        assert gate.wait(5)
        if kw.get("boom"):
            raise kw["boom"]
        return {"windows": {}, "email": "demo@example.com"}
    return manager_with(tmp_path, token_server, fetcher=fetch), entered, gate


def wait_idle(mgr):
    for _ in range(250):
        if not any(p["refreshing"] for p in mgr.view()):
            return
        time.sleep(0.02)
    pytest.fail("조회 중 표시가 풀리지 않았다")


@pytest.mark.parametrize("boom", [None, pv.ProviderError("http_500", "HTTP 500")])
def test_logout_during_fetch_leaves_nothing(tmp_path, token_server, boom):
    mgr, entered, gate = slow_manager(tmp_path, token_server, boom=boom)
    done = threading.Event()
    try:
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600, connected_at=1)
        assert mgr.start_refresh_usage("t", force=True, on_done=lambda e, ms: done.set())
        assert entered.wait(5)
        mgr.logout("t")
        gate.set()
        assert done.wait(5)
        assert mgr.store.get("t") == {}
        assert "t" not in json.loads(mgr.store.path.read_text())
    finally:
        gate.set()
        mgr.close()


def test_logout_during_token_rotation_does_not_revive(tmp_path, token_server, monkeypatch):
    mgr = manager_with(tmp_path, token_server)
    real = pv.refresh_credential

    def rotate(spec, refresh):
        cred = real(spec, refresh)
        mgr.logout("t")                              # 새 토큰을 받은 직후 연결 해제
        return cred
    monkeypatch.setattr(pv, "refresh_credential", rotate)
    try:
        mgr.store.update("t", access="old", refresh="orig", expires=1, connected_at=1)
        mgr.refresh_usage("t", force=True)
        assert mgr.store.get("t") == {}
        assert mgr.view()[0]["connected"] is False
    finally:
        mgr.close()


def test_reconnect_during_fetch_keeps_new_credential_and_fetches_it(tmp_path, token_server):
    seen, entered, gate, done = [], threading.Event(), threading.Event(), threading.Event()

    def fetch(cred):
        seen.append(cred["access"])
        if cred["access"] == "old":
            entered.set()
            assert gate.wait(5)
        return {"windows": {}, "plan": cred["access"]}
    mgr = manager_with(tmp_path, token_server, fetcher=fetch)
    try:
        mgr.store.update("t", access="old", refresh="r", expires=pv.now_i() + 3600, connected_at=1)
        mgr.start_refresh_usage("t", force=True, on_done=lambda e, ms: done.set())
        assert entered.wait(5)
        mgr.logout("t")
        mgr.store.update("t", access="new", refresh="r2", expires=pv.now_i() + 3600, connected_at=2)
        mgr._after_login("t")                        # 옛 조회가 안 끝났어도 새 계정을 바로 조회한다
        gate.set()
        assert done.wait(5)
        assert seen == ["old", "new"]
        rec = mgr.store.get("t")
        assert rec["access"] == "new" and rec["usage"]["plan"] == "new"
    finally:
        gate.set()
        mgr.close()


def test_start_marks_refreshing_before_thread_runs(tmp_path, token_server, monkeypatch):
    mgr, _, gate = slow_manager(tmp_path, token_server)
    held = []
    monkeypatch.setattr(pv.threading.Thread, "start", lambda self: held.append(self))
    try:
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600)
        assert mgr.start_refresh_usage("t", force=True) is True
        assert mgr.view()[0]["refreshing"] is True     # 스레드가 아직 안 돌아도 표시가 켜져 있다
        assert mgr.start_refresh_usage("t", force=True) is False
        gate.set()
        held[0].run()
        assert mgr.view()[0]["refreshing"] is False
    finally:
        mgr.close()


def test_thread_start_failure_releases_slot(tmp_path, token_server, monkeypatch):
    mgr = manager_with(tmp_path, token_server)

    def no_thread(self):
        raise RuntimeError("can't start new thread")
    try:
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600)
        with monkeypatch.context() as m:
            m.setattr(pv.threading.Thread, "start", no_thread)
            with pytest.raises(pv.ProviderError):
                mgr.start_refresh_usage("t", force=True)
        assert mgr.view()[0]["refreshing"] is False
    finally:
        mgr.close()


def test_unexpected_exception_is_recorded_and_reported(tmp_path, token_server):
    mgr, _, gate = slow_manager(tmp_path, token_server, boom=ValueError("secret-detail"))
    got = []
    try:
        gate.set()
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600)
        mgr.start_refresh_usage("t", force=True, on_done=lambda e, ms: got.append(e))
        wait_idle(mgr)
        err = mgr.view()[0]["usage_error"]
        assert "ValueError" in err["message"] and "secret-detail" not in err["message"]
        for _ in range(100):
            if got:
                break
            time.sleep(0.02)
        assert got and got[0] is not None
    finally:
        mgr.close()


def test_view_never_pairs_old_values_with_idle(tmp_path, token_server):
    """view 가 값을 읽는 사이 조회가 끝나도 "옛 값 + 끝남"이 나가지 않는다(화면이 성공·실패를 잘못 읽는다)."""
    mgr, entered, gate = slow_manager(tmp_path, token_server, boom=pv.ProviderError("http_500", "HTTP 500"))
    done = threading.Event()
    try:
        mgr.store.update("t", access="a", refresh="r", expires=pv.now_i() + 3600)
        mgr.start_refresh_usage("t", force=True, on_done=lambda e, ms: done.set())
        assert entered.wait(5)
        real = mgr.store.get

        def get_then_finish(pid):
            rec = real(pid)
            if not gate.is_set():
                gate.set()
                assert done.wait(5)
            return rec
        mgr.store.get = get_then_finish
        item = mgr.view()[0]
        assert item["refreshing"] or item["usage_error"]
    finally:
        gate.set()
        mgr.close()


def test_unknown_provider(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        with pytest.raises(pv.ProviderError):
            mgr.start_login("nope")
        with pytest.raises(pv.ProviderError):
            mgr.logout("nope")
    finally:
        mgr.close()


# ---------------------------------------------------------------- 픽스처 모드

def test_fake_manager(tmp_path):
    fx = tmp_path / "providers.json"
    fx.write_text(json.dumps({
        "openai": {"connected": True, "email": "demo@example.com",
                   "usage": {"plan": "plus", "windows": {
                       "5h": {"used_pct": 43, "reset_at": pv.now_i() + 12000},
                       "7d": {"used_pct": 24, "reset_at": pv.now_i() + 400000}}}},
        "xai": {"connected": False},
    }))
    mgr = pv.FakeProviderManager(tmp_path)
    view = {x["id"]: x for x in mgr.view()}
    assert view["openai"]["connected"] is True
    assert view["openai"]["usage"]["windows"]["5h"]["used_pct"] == 43
    assert view["xai"]["connected"] is False
    assert mgr.start_login("xai")["fake"] is True
    assert {x["id"]: x for x in mgr.view()}["xai"]["connected"] is True
    mgr.logout("xai")
    assert {x["id"]: x for x in mgr.view()}["xai"]["connected"] is False


def test_real_default_specs_shape():
    for pid in ("openai", "xai"):
        spec = pv.SPECS[pid]
        assert spec["client_id"] and spec["scope"] and spec["callback_port"] > 0
    assert pv.SPECS["openai"]["callback_port"] == 1455
    assert pv.SPECS["xai"]["callback_port"] == 56121


def test_submit_code_manual_fallback(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.start_login("t")
        with pytest.raises(pv.ProviderError) as err:
            mgr.submit_code("t", "   ")
        assert err.value.code == "bad_code"
        mgr.submit_code("t", "manual-abc")
        rec = mgr.store.get("t")
        assert rec["refresh"].startswith("rot-")
        assert token_server.requests[0]["code"] == "manual-abc"
        assert rec["usage"] == {"windows": {"5h": {"used_pct": 1}}}   # on_done 사용량 채움
        assert mgr._sessions["t"].done.is_set()
    finally:
        mgr.close()


def test_submit_code_accepts_full_redirect_url(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        mgr.start_login("t")
        session = mgr._sessions["t"]
        mgr.submit_code("t", session.redirect_uri + "?code=from-url&state=" + session.state)
        assert token_server.requests[0]["code"] == "from-url"
    finally:
        mgr.close()


def test_submit_code_without_login(tmp_path, token_server):
    mgr = manager_with(tmp_path, token_server)
    try:
        with pytest.raises(pv.ProviderError) as err:
            mgr.submit_code("t", "abc")
        assert err.value.code == "no_login"
    finally:
        mgr.close()


# ---------------------------------------------------------------- 같은 종류 칸 여러 개

def manager_two_slots(tmp_path, token_server, store_name="prov.json"):
    """같은 사양 종류 "k" 를 쓰는 칸 두 개(k, k-2). 사용량 조회는 종류 기준 fetcher 하나."""
    calls: list[str] = []

    def fetch(cred):
        calls.append(cred["access"])
        return {"windows": {"5h": {"used_pct": len(calls)}}}

    mgr = pv.ProviderManager(
        store=pv.ProviderStore(tmp_path / store_name),
        specs={"k": make_spec(token_server.url)},
        fetchers={"k": fetch},
        slots={"k": {"kind": "k"}, "k-2": {"kind": "k", "name": "K 2"}})
    return mgr, calls


def login_via_callback(mgr, slot):
    mgr.start_login(slot)
    session = mgr._sessions[slot]
    code, page = browser_get(session.redirect_uri + "?code=c&state=" + session.state)
    assert session.done.wait(5)
    return session, code, page


def test_second_slot_login_usage_logout(tmp_path, token_server):
    mgr, calls = manager_two_slots(tmp_path, token_server)
    try:
        token_server.account = "acc-A"
        s1, code, _ = login_via_callback(mgr, "k")
        assert code == 200 and s1.error is None
        token_server.account = "acc-B"
        s2, code, _ = login_via_callback(mgr, "k-2")
        assert code == 200 and s2.error is None

        r1, r2 = mgr.store.get("k"), mgr.store.get("k-2")
        assert r1["account_id"] == "acc-A" and r2["account_id"] == "acc-B"
        assert r1["access"] != r2["access"]

        view = {x["id"]: x for x in mgr.view()}
        assert [x["id"] for x in mgr.view()] == ["k", "k-2"]
        assert view["k"]["kind"] == view["k-2"]["kind"] == "k"
        assert view["k"]["name"] == "T" and view["k-2"]["name"] == "K 2"
        assert view["k-2"]["connected"] is True and "access" not in view["k-2"]

        # 사용량 조회는 칸 자격증명으로, 쿨다운도 칸마다 따로
        calls.clear()
        mgr.refresh_usage("k-2", force=True)
        assert calls == [r2["access"]]
        mgr.refresh_usage("k")                     # k 는 _after_login 이후 쿨다운 중
        mgr.refresh_usage("k-2")
        assert calls == [r2["access"]]
        assert mgr.store.get("k-2")["usage"] == {"windows": {"5h": {"used_pct": 1}}}

        mgr.logout("k-2")
        assert mgr.store.get("k-2") == {}
        assert mgr.store.get("k")["account_id"] == "acc-A"
        view = {x["id"]: x for x in mgr.view()}
        assert view["k"]["connected"] is True and view["k-2"]["connected"] is False
    finally:
        mgr.close()


def test_same_account_in_two_slots_rejected(tmp_path, token_server):
    mgr, _ = manager_two_slots(tmp_path, token_server)
    try:
        token_server.account = "acc-A"
        login_via_callback(mgr, "k")
        before = mgr.store.get("k")

        session, code, page = login_via_callback(mgr, "k-2")
        assert code == 409 and "다른 카드에 연결된 계정" in page
        assert "연결된 계정" in session.error and "T" in session.error
        assert mgr.store.get("k-2") == {}                 # 새 자격증명은 버렸다
        assert mgr.store.get("k") == before               # 기존 칸은 그대로
        assert {x["id"]: x for x in mgr.view()}["k-2"]["login_error"] == session.error

        # 수동 코드 경로도 같은 검사를 거친다
        mgr.start_login("k-2")
        with pytest.raises(pv.ProviderError) as err:
            mgr.submit_code("k-2", "manual")
        assert err.value.code == "duplicate_account"
        assert mgr.store.get("k-2") == {}
        assert mgr._sessions["k-2"].error == err.value.message
    finally:
        mgr.close()


def test_relogin_same_slot_same_account_allowed(tmp_path, token_server):
    mgr, _ = manager_two_slots(tmp_path, token_server)
    try:
        token_server.account = "acc-A"
        login_via_callback(mgr, "k")
        session, code, _ = login_via_callback(mgr, "k")   # 같은 칸 재로그인은 중복이 아니다
        assert code == 200 and session.error is None
    finally:
        mgr.close()


def test_second_slot_login_while_first_pending_is_port_busy(tmp_path, token_server):
    mgr, _ = manager_two_slots(tmp_path, token_server)
    try:
        mgr.start_login("k")
        first = mgr._sessions["k"]
        with pytest.raises(pv.ProviderError) as err:
            mgr.start_login("k-2")
        assert err.value.code == "port_busy"
        assert "T 로그인 진행 중" in err.value.message
        assert "k-2" not in mgr._sessions
        # 먼저 시작한 로그인은 깨지지 않고 끝까지 간다
        assert first.alive
        code, _ = browser_get(first.redirect_uri + "?code=c&state=" + first.state)
        assert code == 200 and first.done.wait(5) and first.error is None
        # 끝난 뒤에는 둘째 칸 로그인을 시작할 수 있다
        token_server.account = "acc-B"
        assert "auth_url" in mgr.start_login("k-2")
    finally:
        mgr.close()


def test_legacy_store_file_reads_as_first_gpt_slot(tmp_path):
    # 칸이 하나뿐이던 때의 저장 파일 - 키 "openai" 그대로
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps({"openai": {
        "access": "a", "refresh": "r", "expires": pv.now_i() + 3600,
        "account_id": "acc-old", "email": "old@example.com", "connected_at": 1,
        "usage": {"windows": {"5h": {"used_pct": 5}}}, "usage_at": 2, "usage_error": None}}))
    mgr = pv.ProviderManager(store=pv.ProviderStore(path))
    try:
        view = mgr.view()
        assert [x["id"] for x in view] == ["openai", "openai-2", "xai"]
        by = {x["id"]: x for x in view}
        assert by["openai"]["connected"] is True
        assert by["openai"]["email"] == "old@example.com"
        assert by["openai"]["usage"]["windows"]["5h"]["used_pct"] == 5
        assert by["openai-2"]["connected"] is False
        assert by["openai"]["kind"] == by["openai-2"]["kind"] == "openai"
        assert by["openai"]["name"] == "GPT" and by["openai-2"]["name"] == "GPT 2"
        assert by["xai"]["kind"] == "xai"
    finally:
        mgr.close()


def test_real_slots_share_openai_spec():
    assert pv.PROVIDER_IDS == ("openai", "openai-2", "xai")
    for slot, meta in pv.SLOTS.items():
        assert meta["kind"] in pv.SPECS and meta["kind"] in pv.FETCHERS
    assert pv.SLOTS["openai"]["kind"] == pv.SLOTS["openai-2"]["kind"] == "openai"


def test_fake_manager_second_gpt_slot(tmp_path):
    fx = tmp_path / "providers.json"
    fx.write_text(json.dumps({
        "openai": {"connected": True, "email": "a@example.com"},
        "openai-2": {"connected": True, "email": "b@example.com",
                     "usage": {"windows": {"5h": {"used_pct": 8, "reset_in": 60}}}},
    }))
    mgr = pv.FakeProviderManager(tmp_path)
    view = {x["id"]: x for x in mgr.view()}
    assert view["openai-2"]["connected"] is True
    assert view["openai-2"]["kind"] == "openai" and view["openai-2"]["name"] == "GPT 2"
    assert view["openai-2"]["usage"]["windows"]["5h"]["reset_at"] > pv.now_i()
    mgr.logout("openai-2")
    assert {x["id"]: x for x in mgr.view()}["openai-2"]["connected"] is False
    assert mgr.start_login("openai-2")["fake"] is True
    with pytest.raises(pv.ProviderError):
        mgr.logout("openai-3")


def test_stale_error_callback_does_not_end_other_slot_login(tmp_path, token_server):
    # 두 칸이 콜백 포트를 나눠 쓴다 - 예전 탭의 취소 콜백(state 다름)은 지금 로그인을 끝내지 않는다
    mgr, _ = manager_two_slots(tmp_path, token_server)
    try:
        mgr.start_login("k-2")
        session = mgr._sessions["k-2"]
        code, _ = browser_get(session.redirect_uri + "?error=access_denied&state=OLD")
        assert code == 400 and not session.done.is_set()
        code, _ = browser_get(session.redirect_uri + "?error=access_denied")
        assert code == 400 and not session.done.is_set()
    finally:
        mgr.close()


def test_refresh_all_continues_after_one_slot_fails(tmp_path, token_server):
    seen = []

    def fetch(cred):
        seen.append(cred["access"])
        if cred["access"] == "bad":
            raise pv.ProviderError("http_401", "HTTP 401")
        return {"windows": {}}

    mgr = pv.ProviderManager(
        store=pv.ProviderStore(tmp_path / "prov.json"),
        specs={"k": make_spec(token_server.url)}, fetchers={"k": fetch},
        slots={"k": {"kind": "k"}, "k-2": {"kind": "k", "name": "K 2"}})
    try:
        mgr.store.update("k", access="bad", refresh="r", expires=pv.now_i() + 3600)
        mgr.store.update("k-2", access="good", refresh="r", expires=pv.now_i() + 3600)
        with pytest.raises(pv.ProviderError):
            mgr.refresh_usage(force=True)               # 첫 칸 실패는 알리되
        assert sorted(seen) == ["bad", "good"]          # 둘째 칸도 조회했다(함께 묻는다)
        assert mgr.store.get("k")["usage_error"]["code"] == "http_401"
        assert mgr.store.get("k-2")["usage_at"] is not None
    finally:
        mgr.close()


def two_gated(tmp_path, token_server):
    """두 칸이 저마다 자기 문이 열릴 때까지 기다리는 매니저."""
    mgr, _ = manager_two_slots(tmp_path, token_server)
    gates = {"k": threading.Event(), "k-2": threading.Event()}
    for pid in gates:
        mgr.store.update(pid, access="tok-" + pid, refresh="r", expires=pv.now_i() + 3600)
    real = mgr._fetch_one

    def fetch_one(pid):
        assert gates[pid].wait(5)
        return real(pid)
    mgr._fetch_one = fetch_one
    return mgr, gates


def test_slots_are_asked_together_and_finish_separately(tmp_path, token_server):
    mgr, gates = two_gated(tmp_path, token_server)
    seen, done = [], threading.Event()
    mgr.on_change = lambda: seen.append([p["id"] for p in mgr.view() if p["refreshing"]])
    assert mgr.start_refresh_usage(force=True, on_done=lambda e, ms: done.set())
    gates["k-2"].set()                       # 뒤 칸이 먼저 끝난다 - 앞 칸을 기다리지 않고 풀린다
    for _ in range(250):
        if ["k"] in seen:
            break
        time.sleep(0.01)
    assert seen[0] == ["k", "k-2"] and ["k"] in seen and not done.is_set()
    gates["k"].set()
    assert done.wait(5) and seen[-1] == []


def test_slots_are_freed_when_fetch_threads_cannot_start(tmp_path, token_server, monkeypatch):
    mgr, gates = two_gated(tmp_path, token_server)
    claims = mgr._claim(None, True)

    class NoThreads(pv.ThreadPoolExecutor):
        def submit(self, *a, **kw):
            raise RuntimeError("can't start new thread")
    monkeypatch.setattr(pv, "ThreadPoolExecutor", NoThreads)
    assert mgr._run_claims(claims).code == "usage_failed"
    assert not any(p["refreshing"] for p in mgr.view()) and mgr._claim(None, True)


def test_press_joins_quiet_fetch_and_shows_it(tmp_path, token_server):
    mgr, gates = two_gated(tmp_path, token_server)
    changes = []
    mgr.on_change = lambda: changes.append(1)
    assert mgr.start_refresh_usage("k", quiet=True, force=True)
    assert changes == [] and not mgr.view()[0]["refreshing"]          # 단추를 막지 않는다
    assert mgr.start_refresh_usage("k", force=False) is False         # 자동 조회는 겹쳐 묻지도, 드러내지도 않는다
    assert not mgr.view()[0]["refreshing"]
    assert mgr.start_refresh_usage("k", force=True) is True
    assert mgr.view()[0]["refreshing"] and changes == [1]
    gates["k"].set()
    wait_idle(mgr)
    assert mgr.view()[0]["usage_at"] and len(changes) == 2


def test_logout_cancels_pending_login_and_frees_other_slot(tmp_path, token_server):
    mgr, _ = manager_two_slots(tmp_path, token_server)
    try:
        mgr.start_login("k")
        with pytest.raises(pv.ProviderError):
            mgr.start_login("k-2")
        mgr.logout("k")                                  # 진행 중 카드의 "취소"
        assert "auth_url" in mgr.start_login("k-2")
    finally:
        mgr.close()


# ---------------------------------------------------------------- agy (Antigravity CLI)
# 실제 agy 는 부르지 않는다. 셸 스크립트로 만든 가짜 agy 를 쓴다.

def agy_payload() -> dict:
    # 2026-12 실응답과 같은 형태(값은 합성)
    def b(bid, window, left, reset=None):
        out = {"id": bid, "name": "x", "window": window, "remaining_fraction": left}
        return {**out, "reset_time": reset} if reset else out
    return {"status": "SUCCESS", "usage": {"total_tokens": 0}, "command": {"name": "usage", "data": {"groups": [
        {"name": "Gemini Models", "buckets": [b("gemini-weekly", "weekly", 0.63, "2027-01-02T03:04:05Z"),
                                              b("gemini-5h", "5h", 1, "2027-01-01T03:04:05Z")]},
        {"name": "Claude and GPT models", "buckets": [b("3p-weekly", "weekly", 0.5, "2027-01-03T03:04:05Z"),
                                                      b("3p-5h", "5h", 0)]}]}}}


def make_agy(tmp_path: Path, usage: str = "", login: str = "exit 0") -> str:
    """usage·login 은 셸 조각. 부를 때마다 calls 파일에 인자를 한 줄 남긴다."""
    (tmp_path / "out.json").write_text(json.dumps(agy_payload()))
    exe = tmp_path / "agy"
    exe.write_text('#!/bin/sh\nD="%s"\necho "$*" >> "$D/calls"\ncase "$1" in\nusage) %s ;;\nlogin) %s ;;\nesac\n'
                   % (tmp_path, usage or 'cat "$D/out.json"', login))
    exe.chmod(0o755)
    return str(exe)


def agy_calls(tmp_path: Path) -> list[str]:
    f = tmp_path / "calls"
    return f.read_text().splitlines() if f.exists() else []


def make_usage(tmp_path: Path, exe: str, **kw):
    return pv.AgyUsage(pv.ProviderStore(tmp_path / "prov.json"), exe=exe, **kw)


def test_agy_parse_flips_remaining_to_used():
    out = pv.parse_agy_usage(json.dumps(agy_payload()))
    gem, third = out["groups"]
    assert (gem["id"], gem["name"]) == ("gemini", "Gemini Models")
    assert gem["windows"]["7d"] == {"used_pct": 37.0, "reset_at": 1798859045}
    assert gem["windows"]["5h"]["used_pct"] == 0
    assert third["id"] == "3p" and third["windows"]["7d"]["used_pct"] == 50
    assert third["windows"]["5h"] == {"used_pct": 100}           # reset_time 없음


def test_agy_parse_missing_fraction_is_unknown_not_full():
    data = agy_payload()
    for g in data["command"]["data"]["groups"]:
        for b in g["buckets"]:
            del b["remaining_fraction"]
    out = pv.parse_agy_usage(json.dumps(data))
    assert [w["used_pct"] for g in out["groups"] for w in g["windows"].values()] == [None] * 4


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(status="ERROR"),
    lambda d: d.pop("command"),
    lambda d: d.update(command=[]),
    lambda d: d["command"]["data"].update(groups=[]),
    lambda d: d["command"]["data"].update(groups=[None, {"buckets": "x"}, {"buckets": [1, {"window": []}]}]),
    lambda d: d["command"]["data"]["groups"][0]["buckets"][0].update(remaining_fraction="0.5"),
    lambda d: d["command"]["data"]["groups"][0]["buckets"][0].update(remaining_fraction=63),
    lambda d: d["command"]["data"]["groups"][0]["buckets"][0].update(remaining_fraction=True),
    lambda d: d["command"]["data"]["groups"][0]["buckets"][0].update(remaining_fraction=float("nan")),
])
def test_agy_parse_rejects_other_shapes(mutate):
    data = agy_payload()
    mutate(data)
    with pytest.raises(pv.ProviderError) as e:
        pv.parse_agy_usage(json.dumps(data))
    assert e.value.code == "agy_format"


@pytest.mark.parametrize("text", ["", "not json", "[]", "null", "[" * 100000])
def test_agy_parse_rejects_non_json(text):
    with pytest.raises(pv.ProviderError) as e:
        pv.parse_agy_usage(text)
    assert e.value.code == "agy_format"


def test_agy_refresh_stores_usage_only(tmp_path):
    agy = make_usage(tmp_path, make_agy(tmp_path))
    done = []
    agy.on_done = lambda err, ms: done.append(err)
    agy.refresh(force=True, wait=True)
    v = agy.view()
    assert v["connected"] is True and v["usage_error"] is None and v["refreshing"] is False
    assert v["usage"]["groups"][0]["windows"]["7d"]["used_pct"] == 37.0
    assert done == [None]
    assert agy_calls(tmp_path) == ["usage --json"]               # 성공하면 로그인 확인은 안 부른다
    saved = json.loads((tmp_path / "prov.json").read_text())
    assert set(saved) == {"agy"} and set(saved["agy"]) == {"usage", "usage_at", "usage_error"}
    # 재기동 뒤에도 마지막 값이 보인다
    assert make_usage(tmp_path, "/nope").view()["usage"] == v["usage"]


@pytest.mark.parametrize("usage,login,code", [
    ("echo 'user@example.com' >&2; exit 1", "exit 1", "agy_login"),
    ("echo 'user@example.com' >&2; exit 3", "exit 0", "agy_failed"),
    ("echo 'user@example.com'", "exit 0", "agy_format"),
    ("echo 'user@example.com'", "exit 1", "agy_login"),
    ("exec sleep 30", "exit 1", "agy_login"),
    ("exec sleep 30", "exit 0", "agy_timeout"),
])
def test_agy_failures_are_distinct_and_keep_last_good(tmp_path, caplog, usage, login, code):
    agy = make_usage(tmp_path, make_agy(tmp_path))
    agy.refresh(force=True, wait=True)
    good = agy.view()
    make_agy(tmp_path, usage, login)
    agy.usage_timeout = 0.5 if "sleep" in usage else 10
    with pytest.raises(pv.ProviderError) as e:
        agy.refresh(force=True, wait=True)
    v = agy.view()
    assert e.value.code == code == v["usage_error"]["code"]
    assert v["usage"] == good["usage"] and v["usage_at"] == good["usage_at"]
    assert v["connected"] is (code != "agy_login")
    # agy 출력 원문(이메일)은 저장·로그·화면 어디에도 없다
    assert "user@example.com" not in (tmp_path / "prov.json").read_text() + caplog.text + json.dumps(v)
    # 회복하면 오류가 지워진다
    make_agy(tmp_path)
    agy.usage_timeout = 10
    agy.refresh(force=True, wait=True)
    assert agy.view()["usage_error"] is None


def test_agy_missing(tmp_path):
    agy = make_usage(tmp_path, str(tmp_path / "none"))
    with pytest.raises(pv.ProviderError) as e:
        agy.refresh(force=True, wait=True)
    assert e.value.code == "agy_missing" and agy.view()["connected"] is False


def test_agy_timeout_kills_children_too(tmp_path):
    agy = make_usage(tmp_path, make_agy(tmp_path, 'sleep 30 & echo $! > "$D/pid"; wait'), usage_timeout=1)
    with pytest.raises(pv.ProviderError):
        agy.refresh(force=True, wait=True)
    pid = int((tmp_path / "pid").read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("시간 초과 뒤에도 자식 프로세스가 남았다")


def test_agy_lingering_child_does_not_block(tmp_path):
    # 결과를 낸 뒤 stdout 을 쥔 자식을 남겨도 시간 초과로 보지 않는다
    agy = make_usage(tmp_path, make_agy(tmp_path, 'sleep 3 & cat "$D/out.json"'), usage_timeout=2)
    agy.refresh(force=True, wait=True)
    assert agy.view()["usage_error"] is None


def test_agy_single_flight_background_and_cooldown(tmp_path):
    exe = make_agy(tmp_path, 'while [ ! -e "$D/go" ]; do sleep 0.05; done; cat "$D/out.json"')
    agy = make_usage(tmp_path, exe)
    t0 = time.monotonic()
    agy.refresh()                                                # 자동 갱신 - 기다리지 않는다
    assert time.monotonic() - t0 < 1 and agy.view()["refreshing"] is True
    joined = [threading.Thread(target=agy.refresh, kwargs={"force": True, "wait": True}) for _ in range(3)]
    for t in joined:
        t.start()
    (tmp_path / "go").touch()
    for t in joined:
        t.join(10)
        assert not t.is_alive()
    assert agy.view()["refreshing"] is False and agy.view()["usage"]
    n = len(agy_calls(tmp_path))
    assert n <= 2                                                # 늦게 뜬 스레드가 한 번 더 돌 수는 있어도 3번은 아니다
    agy.refresh(force=False, wait=True)                          # 60초 안의 자동 갱신은 건너뛴다
    assert len(agy_calls(tmp_path)) == n


def test_agy_press_joins_quiet_run(tmp_path):
    exe = make_agy(tmp_path, 'while [ ! -e "$D/go" ]; do sleep 0.02; done; cat "$D/out.json"')
    agy = make_usage(tmp_path, exe)
    changes = []
    agy.on_change = lambda: changes.append(agy.view()["refreshing"])
    agy.refresh(quiet=True)
    assert agy.view()["refreshing"] is False and changes == []
    run = agy._run
    agy.refresh(force=True)
    assert agy._run is run and changes == [True]
    (tmp_path / "go").touch()
    assert run.done.wait(5)
    agy.refresh(wait=True)
    assert agy.view()["usage"] and changes[1] is False and len(agy_calls(tmp_path)) == 1


def test_agy_close_stops_running_process(tmp_path):
    agy = make_usage(tmp_path, make_agy(tmp_path, "exec sleep 30"))
    agy.refresh(force=True)
    for _ in range(100):
        if agy._proc is not None:
            break
        time.sleep(0.02)
    run = agy._run
    agy.close()
    assert run.done.wait(5)
    agy.refresh(force=True, wait=True)                           # 닫힌 뒤에는 실행하지 않는다
    assert agy._run is None


def test_find_agy_uses_home_local_bin_with_short_path(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")                  # launchd 서버처럼 짧은 PATH
    monkeypatch.setattr(pv, "AGY_FALLBACK_PATHS", pv.AGY_FALLBACK_PATHS[:1])
    assert pv.find_agy() is None
    (tmp_path / ".local/bin").mkdir(parents=True)
    exe = make_agy(tmp_path / ".local/bin")
    assert pv.find_agy() == exe
    agy = make_usage(tmp_path, None)
    agy.refresh(force=True, wait=True)
    assert agy.view()["connected"] is True


def test_agy_env_has_no_server_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_SERVICE_TOKEN", "s3cret")
    monkeypatch.setenv("SSH_CONNECTION", "keep")
    agy = make_usage(tmp_path, make_agy(tmp_path, 'env > "$D/env"; cat "$D/out.json"'))
    agy.refresh(force=True, wait=True)
    env = (tmp_path / "env").read_text()
    assert "SOME_SERVICE_TOKEN" not in env and "SSH_CONNECTION=keep" in env


def test_agy_shares_store_with_provider_manager(tmp_path):
    store = pv.ProviderStore(tmp_path / "prov.json")
    store.update("openai", access="a", refresh="r", expires=1)
    mgr = pv.ProviderManager(store)
    pv.AgyUsage(store, exe=make_agy(tmp_path)).refresh(force=True, wait=True)
    saved = json.loads((tmp_path / "prov.json").read_text())
    assert saved["openai"]["access"] == "a" and saved["agy"]["usage"]
    assert "agy" not in [x["id"] for x in mgr.view()]
    mgr.close()
