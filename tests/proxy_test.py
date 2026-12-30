"""cct-proxy.py 시험 - 외부 네트워크 없음(루프백만). 가짜 upstream·가짜 지갑·임시 HOME.

uv run --with pytest pytest tests/proxy_test.py -q
"""

from __future__ import annotations

import gzip
import http.client
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PROXY = REPO / "cct-proxy.py"
TOK = {"a": "sk-ant-oat01-test-aaaa", "b": "sk-ant-oat01-test-bbbb", "c": "sk-ant-oat01-test-cccc"}

spec = importlib.util.spec_from_file_location("cctproxy", PROXY)
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_until(fn, timeout=10.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    raise AssertionError("시간 초과")


# ── 가짜 upstream ────────────────────────────────────────────────────
class Upstream:
    """요청을 기록하고, 토큰별 동작(rate_limit 집합)과 경로별 응답 방식을 흉내 낸다."""

    def __init__(self):
        self.requests: list[dict] = []
        self.limited: set[str] = set()
        self.cut429 = False                              # 한도 429 의 헤더만 보내고 본문 도중 끊는다
        self.bare429: set[str] = set()                   # 쿼타 헤더 없는 429(OAuth 클라이언트 신원 거부 등)
        self.gate = threading.Event()
        self.lock = threading.Lock()
        up = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _body(self):
                te = (self.headers.get("Transfer-Encoding") or "").lower()
                assert "chunked" not in te, "프록시는 upstream 에 길이로 보내야 한다"
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def handle_any(self):
                body = self._body()
                auth = self.headers.get("Authorization") or ""
                rec = {"method": self.command, "path": self.path, "headers": dict(self.headers.items()),
                       "auth": auth, "body": body}
                with up.lock:
                    up.requests.append(rec)
                tok = auth[7:] if auth.startswith("Bearer ") else ""
                util = {TOK["a"]: "0.11", TOK["b"]: "0.22", TOK["c"]: "0.33"}.get(tok, "0.5")
                common = [("anthropic-ratelimit-unified-7d-utilization", util),
                          ("anthropic-ratelimit-unified-7d-status", "allowed"),
                          ("request-id", "req_" + str(len(up.requests)))]
                if tok in up.bare429:
                    data = b'{"type":"error","error":{"type":"rate_limit_error","message":"Error"}}'
                    self.send_response(429)
                    self.send_header("x-should-retry", "true")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if tok in up.limited:
                    data = b'{"type":"error","error":{"type":"rate_limit_error"}}'
                    self.send_response(429)
                    self.send_header("anthropic-ratelimit-unified-7d-status", "rejected")
                    self.send_header("anthropic-ratelimit-unified-7d-reset", str(int(time.time()) + 3600))
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if up.cut429:
                        self.wfile.write(data[:5])
                        self.close_connection = True
                        return
                    self.wfile.write(data)
                    return
                p = self.path.split("?")[0]
                if p == "/json-cut":                                  # 길이를 알려 놓고 덜 보낸 채 정상 종료(FIN)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "100")
                    self.end_headers()
                    self.wfile.write(b'{"usage":1')
                    self.close_connection = True
                    return
                if p == "/sse-gated":
                    self.send_response(200)
                    for k, v in common:
                        self.send_header(k, v)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    ev1 = b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":7,"cache_read_input_tokens":3}}}\n\n'
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(ev1), ev1))
                    self.wfile.flush()
                    if not up.gate.wait(5):
                        return  # 클라이언트가 첫 이벤트를 못 받음(버퍼링) - 끊는다
                    ev2 = b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":5}}\n\n'
                    # 이벤트를 두 조각으로 나눠 보내 usage 파싱이 분할을 견디는지 본다
                    for part in (ev2[:20], ev2[20:]):
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    return
                if p in ("/overloaded", "/sse-error", "/sse-cut"):
                    bad = b'{"type":"error","error":{"type":"overloaded_error","message":"secret words"}}'
                    self.send_response(529 if p == "/overloaded" else 200)
                    for k, v in common:
                        self.send_header(k, v)
                    self.send_header("Content-Type", "application/json" if p == "/overloaded" else "text/event-stream")
                    if p == "/overloaded":
                        self.send_header("Content-Length", str(len(bad)))
                        self.end_headers()
                        self.wfile.write(bad)
                        return
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    ev = b'data: {"type":"message_start","message":{"usage":{"input_tokens":7}}}\n\n'
                    if p == "/sse-error":
                        ev += b"event: error\ndata: " + bad + b"\n\n"
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(ev), ev))
                    self.wfile.flush()
                    if p == "/sse-error":
                        self.wfile.write(b"0\r\n\r\n")
                    else:
                        self.close_connection = True                  # 끝 표시 없이 끊는다
                    return
                if p == "/gzip-json":
                    data = gzip.compress(b'{"id":"m","usage":{"input_tokens":4,"output_tokens":9}}')
                    self.send_response(200)
                    for k, v in common:
                        self.send_header(k, v)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if p == "/gzip-sse":
                    data = gzip.compress(b'data: {"type":"message_start","message":{"usage":{"input_tokens":2}}}\n\ndata: {"type":"message_delta","usage":{"output_tokens":6}}\n\n')
                    self.send_response(200)
                    for k, v in common:
                        self.send_header(k, v)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for i in range(0, len(data), 7):
                        part = data[i:i + 7]
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                    self.wfile.write(b"0\r\n\r\n")
                    return
                if p == "/empty":
                    self.send_response(204)
                    self.end_headers()
                    return
                data = json.dumps({"ok": True, "echo": body.decode(errors="replace"),
                                   "usage": {"input_tokens": 1, "output_tokens": 2}}).encode()
                self.send_response(200)
                for k, v in common:
                    self.send_header(k, v)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            do_GET = do_POST = do_HEAD = do_PUT = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tokens_seen(self) -> list[str]:
        with self.lock:
            return [r["auth"][7:] for r in self.requests]

    def close(self):
        self.server.shutdown()


# ── 환경 ─────────────────────────────────────────────────────────────
class Env:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.home = tmp / "home"
        (self.home / ".claude").mkdir(parents=True)
        self.wallet = self.home / ".claude" / "tokens.env"
        self.wallet.write_text("".join(f"CCT_TOKEN_{k.upper()}={v}\n" for k, v in TOK.items()))
        os.chmod(self.wallet, 0o600)
        # 프로브(cct usage)가 밖으로 나가지 않게 가짜 curl 을 PATH 앞에 둔다.
        self.bin = tmp / "bin"
        self.bin.mkdir()
        (self.bin / "curl").write_text("#!/bin/sh\nexit 7\n")
        os.chmod(self.bin / "curl", 0o755)
        self.procs: list[subprocess.Popen] = []
        # 셸의 cct 가 보는 마스터 설정. master() 가 같은 파일을 실제 포트로 다시 쓴다. 그전에는 아무도 듣지 않는 포트다
        # (기본 포트를 두면 이 기기에서 도는 실제 프록시를 부른다).
        self.cfg = self.write_cfg("master.json", {"port": free_port(), "master": "local"})

    def env(self, **extra) -> dict:
        e = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LC_ALL": "C",
             "CCT_ENV_FILE": str(self.wallet), "CCT_STICKY": "0",
             "CCT_FALLBACK_CCT_SH": str(REPO / "cct.sh"), "CCT_FALLBACK_TEST_PATH_TOOLS": "1",
             "CCT_FALLBACK_PROBE_SYNC": "1"}
        e.update(extra)
        return e

    def cct(self, *args: str, check=True) -> subprocess.CompletedProcess:
        r = subprocess.run(["bash", "-c", 'source "$1"; shift; cct "$@"', "t", str(REPO / "cct.sh"), *args],
                           env=self.env(CCT_PROXY_CONFIG=str(self.cfg)), capture_output=True, text=True, timeout=30)
        if check:
            assert r.returncode == 0, (r.stdout, r.stderr)
        return r

    def write_cfg(self, name: str, cfg: dict) -> Path:
        p = self.tmp / name
        p.write_text(json.dumps(cfg))
        os.chmod(p, 0o600)
        return p

    def start(self, cfg_path: Path) -> subprocess.Popen:
        logf = open(str(cfg_path) + ".stderr", "a")
        p = subprocess.Popen([sys.executable, str(PROXY), "serve", "--config", str(cfg_path)],
                             env=self.env(), stdout=logf, stderr=subprocess.STDOUT)
        self.procs.append(p)
        return p

    def master(self, up: Upstream, **kw) -> dict:
        port, mport = free_port(), free_port()
        cfg = {"port": port, "master": "local", "master_port": mport, "device": "mac",
               "upstream": f"http://127.0.0.1:{up.port}", "log": str(self.tmp / "mac-log.jsonl"),
               "wallet": str(self.wallet), "cct_fallback": str(REPO / "cct-fallback.sh")}
        cfg.update(kw)
        path = self.write_cfg(self.cfg.name, cfg)
        proc = self.start(path)
        self.wait_healthy(port, path)
        return {"port": port, "mport": mport, "proc": proc, "cfg": path}

    def wait_healthy(self, port: int, cfg_path: Path, timeout: float = 30.0) -> None:
        try:
            wait_until(lambda: health(port)["ok"], timeout=timeout)
        except AssertionError:
            err = Path(str(cfg_path) + ".stderr")
            raise AssertionError("프록시가 준비되지 않음. stderr:\n" + (err.read_text()[-3000:] if err.exists() else "(없음)"))

    def remote(self, up: Upstream, mport: int, dev: str) -> dict:
        out = self.tmp / f"{dev}-pair.json"
        self.cct("proxy", "pair", dev, "--master", f"http://127.0.0.1:{mport}", "--out", str(out))
        cfg = json.loads(out.read_text())
        port = free_port()
        cfg.update({"port": port, "upstream": f"http://127.0.0.1:{up.port}", "log": str(self.tmp / f"{dev}-log.jsonl")})
        path = self.write_cfg(f"{dev}.json", cfg)
        proc = self.start(path)
        self.wait_healthy(port, path)
        return {"port": port, "proc": proc, "cfg": cfg, "path": path}

    def close(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()


def health(port: int) -> dict:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("GET", "/_cct/healthz")
    return json.loads(c.getresponse().read())


def call(port: int, path="/v1/messages?beta=true", body=b'{"model":"claude-haiku-5-5","x":1}',
         tok=TOK["a"], method="POST", headers=None, conn=None):
    c = conn or http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Content-Type": "application/json", "anthropic-beta": "claude-code-20250219", "X-Keep": "yes"}
    if tok is not None:
        h["Authorization"] = "Bearer " + tok
    h.update(headers or {})
    c.request(method, path, body=body if method != "GET" else None, headers=h)
    r = c.getresponse()
    data = r.read()
    return r, data


@pytest.fixture
def env(tmp_path):
    if not Path("/bin/zsh").exists() and not Path("/bin/bash").exists():
        pytest.skip("셸 없음")
    e = Env(tmp_path)
    yield e
    e.close()


@pytest.fixture
def up():
    u = Upstream()
    yield u
    u.close()


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


# ── 0. 프록시를 깔기 전에 정한 활성 계정 ─────────────────────────────
def test_first_start_takes_the_active_account(env, up):
    """설정이 없는 기기의 cct use 는 활성 계정만 정한다. 프록시를 처음 켜면 그 계정이 전역 계정이 된다."""
    env.cfg.unlink()
    r = subprocess.run(["bash", "-c", 'source "$1"; cct use b', "t", str(REPO / "cct.sh")],
                       env=env.env(CCT_PROXY_CONFIG=str(env.cfg), CCT_STICKY="1"), capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    state = env.wallet.parent / "tokens.env.fallback" / "proxy"
    assert (env.wallet.parent / "cct-active").read_text().strip() == "b" and not state.exists()
    m = env.master(up)
    assert health(m["port"])["label"] == "b"
    call(m["port"])
    assert up.requests[-1]["auth"] == "Bearer " + TOK["b"]
    _epoch, version, label, _since, _at, reason = state.read_text().rstrip("\n").split("\t")
    assert (version, label, reason) == ("1", "b", "init")


# ── 1. 헤더 교체 ─────────────────────────────────────────────────────
def test_header_swap(env, up):
    env.cct("use", "b")
    m = env.master(up)
    r, data = call(m["port"], headers={"x-api-key": TOK["a"], "Accept-Encoding": "gzip, br, zstd"})
    assert r.status == 200
    req = up.requests[-1]
    hl = {k.lower(): v for k, v in req["headers"].items()}
    assert req["auth"] == "Bearer " + TOK["b"]
    assert "x-api-key" not in hl
    assert hl["anthropic-beta"] == "claude-code-20250219,oauth-2025-04-20"
    assert hl["x-keep"] == "yes"
    assert hl["accept-encoding"] == "gzip"
    assert req["path"] == "/v1/messages?beta=true"
    assert req["body"] == b'{"model":"claude-haiku-5-5","x":1}'


# ── 2. 스트리밍 무버퍼 ───────────────────────────────────────────────
def test_streaming_unbuffered(env, up):
    m = env.master(up)
    c = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=10)
    c.request("POST", "/sse-gated", body=b"{}", headers={"Authorization": "Bearer " + TOK["a"]})
    r = c.getresponse()
    assert r.status == 200
    first = r.read1(65536)
    assert b"message_start" in first  # 다음 이벤트는 우리가 신호를 줄 때까지 오지 않는다
    up.gate.set()
    rest = r.read()
    assert b"message_delta" in rest
    log = wait_until(lambda: [x for x in read_log(env.tmp / "mac-log.jsonl") if x.get("path") == "/sse-gated"])
    assert log[-1]["in"] == 7 and log[-1]["cr"] == 3 and log[-1]["out"] == 5


# ── 3. 응답·요청 재구성 ──────────────────────────────────────────────
def test_framing(env, up):
    m = env.master(up)
    c = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=10)
    # chunked 요청 본문 → upstream 에는 길이로
    c.putrequest("POST", "/v1/messages")
    c.putheader("Authorization", "Bearer " + TOK["a"])
    c.putheader("Transfer-Encoding", "chunked")
    c.endheaders()
    for part in (b'{"model":', b'"m"}'):
        c.send(b"%x\r\n%s\r\n" % (len(part), part))
    c.send(b"0\r\n\r\n")
    r = c.getresponse()
    body = json.loads(r.read())
    assert r.status == 200 and body["echo"] == '{"model":"m"}'
    # 같은 연결(keep-alive)로 HEAD, 204
    r, data = call(m["port"], method="HEAD", body=None, conn=c)
    assert r.status == 200 and data == b""
    r, data = call(m["port"], path="/empty", conn=c)
    assert r.status == 204 and data == b""
    r, data = call(m["port"], conn=c)
    assert r.status == 200 and json.loads(data)["ok"] is True


# ── 4. gzip 응답 usage ───────────────────────────────────────────────
def test_gzip_usage(env, up):
    m = env.master(up)
    r, data = call(m["port"], path="/gzip-json", headers={"Accept-Encoding": "gzip"})
    assert r.getheader("Content-Encoding") == "gzip"
    assert json.loads(gzip.decompress(data))["usage"]["output_tokens"] == 9
    r, data = call(m["port"], path="/gzip-sse")
    assert b"message_delta" in gzip.decompress(data)
    log = wait_until(lambda: len(read_log(env.tmp / "mac-log.jsonl")) >= 2 and read_log(env.tmp / "mac-log.jsonl"))
    by = {x["path"]: x for x in log}
    assert by["/gzip-json"]["in"] == 4 and by["/gzip-json"]["out"] == 9
    assert by["/gzip-sse"]["in"] == 2 and by["/gzip-sse"]["out"] == 6


# ── 5. 버전 순서 (단위) ──────────────────────────────────────────────
def snap(epoch="e1", version=1, label="a", **kw):
    s = {"epoch": epoch, "version": version, "label": label, "order": ["a", "b", "c"],
         "tokens": dict(TOK), "blocked": {}}
    s.update(kw)
    return s


def test_version_order():
    st = cp.State()
    assert st.apply(snap(version=3, label="a"))
    assert not st.apply(snap(version=2, label="b"))   # 작은 version 버림
    assert not st.apply(snap(version=3, label="b"))   # 같은 version 버림
    assert st.current()[0] == "a"
    assert not st.apply({"epoch": "e1", "version": 9, "unchanged": True})  # 토큰 없는 응답은 상태를 안 바꾼다
    assert st.apply(snap(epoch="e2", version=1, label="c"))  # 다른 epoch 는 받아들인다
    assert st.current()[0] == "c"
    assert st.after_429("c", {"c"})[0] == "a"         # 폴백 순서 첫 계정으로 옮기고 이 version 에 붙인다
    assert st.current()[0] == "a"
    assert st.apply(snap(epoch="e2", version=2, label="c"))
    assert st.current()[0] == "c"  # 새 스냅샷이 오면 override 를 버린다


def test_pick_next_skips_alias_and_blocked():
    st = cp.State()
    toks = dict(TOK, d=TOK["a"])  # d 는 a 의 별칭(같은 토큰)
    st.apply(snap(order=["a", "d", "b", "c"], tokens=toks, blocked={"b": int(time.time()) + 100}))
    assert st.pick_next("a", {"a"}) == "c"


def test_seen_token_expires():
    st = cp.State()
    st.apply(snap(version=1))
    old = TOK["a"]
    st.apply(snap(version=2, tokens={"b": TOK["b"], "c": TOK["c"]}, order=["b", "c"], label="b"))
    assert st.accepts(old)  # 집합에서 사라져도 24시간은 받는다
    st.seen[cp.sha256_hex(old)] -= cp.SEEN_TTL + 1
    assert not st.accepts(old)


# ── 6·9. 재접속, 마스터 없음 ─────────────────────────────────────────
def test_reconnect_and_master_down(env, up):
    m = env.master(up)
    r1 = env.remote(up, m["mport"], "pc1")
    assert health(r1["port"])["master"] == "connected"
    # 마스터를 내린다 → 원격은 마지막 상태로 계속 전달
    m["proc"].terminate()
    m["proc"].wait(5)
    wait_until(lambda: health(r1["port"])["master"] == "offline")
    r, _ = call(r1["port"], tok=r1["cfg"]["client_key"])
    assert r.status == 200 and up.requests[-1]["auth"] == "Bearer " + TOK["a"]
    # 마스터가 없는 동안 전역 계정을 바꾸고 마스터를 다시 올리면 현재 상태부터 받는다
    env.cct("use", "c")
    proc = env.start(m["cfg"])
    wait_until(lambda: health(m["port"])["ok"])
    wait_until(lambda: health(r1["port"])["label"] == "c", timeout=40)
    r, _ = call(r1["port"], tok=r1["cfg"]["client_key"])
    assert up.requests[-1]["auth"] == "Bearer " + TOK["c"]
    assert proc.poll() is None


# ── 7. 429 재시도 ────────────────────────────────────────────────────
def test_429_retry_and_report(env, up):
    m = env.master(up)
    up.limited.add(TOK["a"])
    r, data = call(m["port"])
    assert r.status == 200
    assert up.tokens_seen()[-2:] == [TOK["a"], TOK["b"]]  # 같은 요청을 b 로 다시
    assert up.requests[-1]["body"] == up.requests[-2]["body"]
    # 마스터가 a 를 막고 전역 계정을 b 로
    wait_until(lambda: health(m["port"])["master_label"] == "b")
    blocked = (env.wallet.parent / "tokens.env.fallback" / "blocked").read_text()
    assert blocked.startswith("a\t")
    log = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))
    assert log[-1]["label"] == "b" and log[-1]["retry_from"] == "a"


def test_429_without_quota_headers_is_not_account_limit(env, up):
    m = env.master(up)
    up.bare429.add(TOK["a"])
    r, data = call(m["port"])
    assert r.status == 429 and b"rate_limit_error" in data   # 그대로 돌려준다
    assert up.tokens_seen()[-1:] == [TOK["a"]] and len(up.requests) == 1   # 다른 계정으로 다시 보내지 않는다
    time.sleep(1.0)
    assert health(m["port"])["master_label"] == "a"          # 전역 계정 그대로
    assert not (env.wallet.parent / "tokens.env.fallback" / "blocked").exists() or \
        (env.wallet.parent / "tokens.env.fallback" / "blocked").read_text() == ""


def test_429_all_limited_returns_last(env, up):
    m = env.master(up)
    up.limited.update(TOK.values())
    r, data = call(m["port"])
    assert r.status == 429 and b"rate_limit_error" in data
    assert len(up.requests) == 3


# ── 8. 전 기기 맞춤 + 수동 전환이 열린 연결에 반영 ───────────────────
def test_global_sync(env, up):
    m = env.master(up)
    r1 = env.remote(up, m["mport"], "pc1")
    r2 = env.remote(up, m["mport"], "pc2")
    c2 = http.client.HTTPConnection("127.0.0.1", r2["port"], timeout=10)
    call(r2["port"], tok=r2["cfg"]["client_key"], conn=c2)
    assert up.requests[-1]["auth"] == "Bearer " + TOK["a"]
    # pc1 이 429 를 받으면 마스터가 a 를 막고 전역을 b 로 → pc2 도 b
    up.limited.add(TOK["a"])
    r, _ = call(r1["port"], tok=r1["cfg"]["client_key"])
    assert r.status == 200
    wait_until(lambda: health(r2["port"])["label"] == "b", timeout=15)
    call(r2["port"], tok=r2["cfg"]["client_key"], conn=c2)
    assert up.requests[-1]["auth"] == "Bearer " + TOK["b"]
    # 수동 전환 → 이미 열린 keep-alive 연결의 다음 요청이 새 토큰으로
    # cct use 는 적용을 기다렸다가 답하므로, 답한 때가 아니라 상태 파일에 쓴 때부터 잰다
    state = env.wallet.parent / "tokens.env.fallback" / "proxy"
    pool = ThreadPoolExecutor(1)
    use = pool.submit(env.cct, "use", "c")
    wait_until(lambda: state.read_text().split("\t")[2] == "c", step=0.005)
    t0 = time.monotonic()
    # 목표: 전환 뒤 마스터 1초 + 기기 1초 = 2초 안에 마스터·원격 모두 새 계정
    wait_until(lambda: health(m["port"])["label"] == "c" and health(r1["port"])["label"] == "c"
               and health(r2["port"])["label"] == "c", timeout=2.0, step=0.02)
    assert time.monotonic() - t0 < 2.0
    use.result(30)   # 명령이 실패했으면 여기서 그 예외가 난다
    pool.shutdown()
    call(r2["port"], tok=r2["cfg"]["client_key"], conn=c2)
    assert up.requests[-1]["auth"] == "Bearer " + TOK["c"]
    # 마스터 상태에 기기별 적용 버전이 남는다
    c = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=3)
    c.request("GET", "/_cct/status")
    st = json.loads(c.getresponse().read())
    assert set(st["peers"]) == {"pc1", "pc2"}
    # 원격 로그가 마스터 로그로 모인다(기기 이름은 마스터가 붙임)
    wait_until(lambda: any(x.get("device") == "pc2" for x in read_log(env.tmp / "mac-log.jsonl")), timeout=15)


# ── 10. 인증 ─────────────────────────────────────────────────────────
def test_auth(env, up):
    m = env.master(up)
    r, _ = call(m["port"], tok="sk-ant-oat01-nobody")
    assert r.status == 401
    r, _ = call(m["port"], tok=None)
    assert r.status == 401
    r, _ = call(m["port"], headers={"x-api-key": TOK["b"]})
    assert r.status == 400  # Bearer 와 x-api-key 가 다름
    n = len(up.requests)
    r, _ = call(m["port"], tok=None, headers={"x-api-key": "sk-ant-api03-userkey"})
    assert r.status == 200 and len(up.requests) == n + 1
    hl = {k.lower(): v for k, v in up.requests[-1]["headers"].items()}
    assert hl["x-api-key"] == "sk-ant-api03-userkey" and "authorization" not in hl
    # API 키는 429 여도 다른 계정으로 재시도하지 않는다(그 키 주인의 과금)
    up.limited.add("sk-ant-api03-userkey")
    n = len(up.requests)
    r, _ = call(m["port"], tok="sk-ant-api03-userkey")
    assert r.status == 429 and len(up.requests) == n + 1
    # 마스터 기기 키
    c = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=3)
    c.request("GET", "/_cct/master/state?after=-1", headers={"X-CCT-Device": "pc9", "X-CCT-Key": "x" * 64})
    assert c.getresponse().status == 401
    c = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=3)
    c.request("GET", "/_cct/master/state?after=-1", headers={"X-CCT-Device": "Bad Name", "X-CCT-Key": "x"})
    assert c.getresponse().status == 400


def test_client_key_and_pass_mode(env, up):
    m = env.master(up)
    r1 = env.remote(up, m["mport"], "pc1")
    ck = r1["cfg"]["client_key"]
    r, _ = call(r1["port"], tok=ck)
    assert r.status == 200
    # pass 모드: client_key 는 거부, 지갑 토큰은 그대로 전달
    r, _ = call(r1["port"], path="/_cct/pass/v1/messages", tok=ck)
    assert r.status == 401
    r, _ = call(r1["port"], path="/_cct/pass/v1/messages?beta=true", tok=TOK["c"])
    assert r.status == 200
    assert up.requests[-1]["auth"] == "Bearer " + TOK["c"] and up.requests[-1]["path"] == "/v1/messages?beta=true"
    log = wait_until(lambda: [x for x in read_log(env.tmp / "pc1-log.jsonl") if x.get("mode") == "pass"])
    assert log[-1]["mode"] == "pass" and log[-1]["label"] == "c"


# ── 12. 로그 ─────────────────────────────────────────────────────────
def test_log_no_secrets(env, up):
    m = env.master(up)
    call(m["port"], path="/v1/messages?beta=true&secret=zzz")
    line = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))[-1]
    raw = (env.tmp / "mac-log.jsonl").read_text()
    for t in TOK.values():
        assert t not in raw
    assert "zzz" not in raw
    assert line["path"] == "/v1/messages" and line["model"] == "claude-haiku-5-5"
    assert line["u7d"] == 0.11 and line["rid"].startswith("req_") and len(line["fp"]) == 12
    assert line["in"] == 1 and line["out"] == 2
    assert oct((env.tmp / "mac-log.jsonl").stat().st_mode & 0o777) == "0o600"


def test_master_log_batch_dedupe_and_validation(env, up):
    m = env.master(up)
    out = env.tmp / "p.json"
    env.cct("proxy", "pair", "pc7", "--master", "http://x:1", "--out", str(out))
    key = json.loads(out.read_text())["device_key"]
    good = {"ts": 1, "label": "a", "status": 200, "path": "/v1/messages", "device": "spoof"}
    bad = {"ts": 1, "label": "BAD LABEL"}
    body = json.dumps({"batch": "b1", "lines": [good, bad, {"ts": 2, "label": "b", "path": "/x?y=1"}]})
    for _ in range(2):
        c = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=3)
        c.request("POST", "/_cct/master/log", body=body,
                  headers={"X-CCT-Device": "pc7", "X-CCT-Key": key, "Content-Type": "application/json"})
        assert c.getresponse().status == 200
    lines = [x for x in read_log(env.tmp / "mac-log.jsonl") if x.get("device") == "pc7"]
    assert len(lines) == 2  # 재전송은 한 번만, 잘못된 줄은 버림
    assert all(x["device"] == "pc7" for x in lines)
    assert "path" not in lines[1]  # 쿼리가 섞인 경로는 버림


def test_no_tokens_means_not_ok(tmp_path, up):
    e = Env(tmp_path)
    try:
        e.wallet.write_text("")
        port, mport = free_port(), free_port()
        cfg = e.write_cfg("m.json", {"port": port, "master": "local", "master_port": mport,
                                     "upstream": f"http://127.0.0.1:{up.port}", "log": str(tmp_path / "l.jsonl"),
                                     "wallet": str(e.wallet), "cct_fallback": str(REPO / "cct-fallback.sh")})
        e.start(cfg)
        h = wait_until(lambda: health(port))
        assert h["ok"] is False
        r, _ = call(port, tok=TOK["a"])
        assert r.status == 401  # 지갑이 비면 받을 토큰도 없다
    finally:
        e.close()


@pytest.mark.skipif(shutil.which("zsh") is None and not Path("/bin/zsh").exists(), reason="zsh 없음")
def test_snapshot_shape(env):
    r = subprocess.run([str(REPO / "cct-fallback.sh"), "proxy-snapshot"], env=env.env(),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    s = json.loads(r.stdout)
    assert s["label"] == "a" and s["version"] == 1 and s["reason"] == "init"
    assert s["order"] == ["a", "b", "c"] and s["tokens"] == TOK
    assert len(s["epoch"]) == 16


def test_external_wallet_edit_propagates(env, up):
    m = env.master(up)
    r1 = env.remote(up, m["mport"], "pc1")
    v0 = health(r1["port"])["version"]
    # cct 밖에서 지갑을 직접 고친다(version 을 올리는 길목을 거치지 않음)
    env.wallet.write_text(env.wallet.read_text().replace(TOK["a"], "sk-ant-oat01-test-a2a2"))
    wait_until(lambda: health(r1["port"])["version"] > v0, timeout=10)
    call(r1["port"], tok=r1["cfg"]["client_key"])
    assert up.requests[-1]["auth"] == "Bearer sk-ant-oat01-test-a2a2"
    time.sleep(1.5)
    v1 = health(m["port"])["version"]
    time.sleep(1.5)
    assert health(m["port"])["version"] == v1  # 한 번만 올리고 멈춘다(무한 bump 없음)


def test_identity_when_client_refuses_gzip(env, up):
    m = env.master(up)
    for acc in ("identity", "gzip;q=0, identity"):
        call(m["port"], headers={"Accept-Encoding": acc})
        hl = {k.lower(): v for k, v in up.requests[-1]["headers"].items()}
        assert hl["accept-encoding"] == "identity", acc


def test_master_acked_only_from_after(env, up):
    m = env.master(up)
    out = env.tmp / "p.json"
    env.cct("proxy", "pair", "pc8", "--master", "http://x:1", "--out", str(out))
    key = json.loads(out.read_text())["device_key"]
    hdr = {"X-CCT-Device": "pc8", "X-CCT-Key": key}

    def get(q):
        c = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=5)
        c.request("GET", "/_cct/master/state?" + q, headers=hdr)
        return json.loads(c.getresponse().read())

    def peer():
        c = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=3)
        c.request("GET", "/_cct/status")
        return json.loads(c.getresponse().read())["peers"]["pc8"]

    snap = get("after=-1&wait=0")
    assert "tokens" in snap and "acked" not in peer()   # 재접속 응답만으로는 적용됨이 아니다
    get("epoch=%s&after=%d&wait=0" % (snap["epoch"], snap["version"]))
    p = peer()
    assert p["acked"] == snap["version"] and p["acked_epoch"] == snap["epoch"]


def test_remote_log_kept_until_master_accepts(env, up):
    st = cp.State()
    r = cp.Remote({"master": "http://127.0.0.1:1", "device": "pc9", "device_key": "k"}, st)
    calls = []

    def fake_req(method, path, body=None, timeout=10):
        calls.append(path)
        return (503, None) if len(calls) == 1 else (200, {"ok": True})
    r._req = fake_req
    st.master_status = "connected"
    r.ship_log({"ts": 1, "label": "a"})
    import threading as _t
    _t.Thread(target=r.ship_loop, daemon=True).start()
    r.wake.set()
    wait_until(lambda: len(calls) >= 1)
    time.sleep(0.2)
    assert len(r.logbuf) == 1                            # 503 이면 버퍼에 남는다
    r.wake.set()
    wait_until(lambda: len(r.logbuf) == 0, timeout=8)    # 다음 주기에 200 → 비움


def test_master_acks_before_long_wait(env, up):
    m = env.master(up)
    out = env.tmp / "p.json"
    env.cct("proxy", "pair", "pc7", "--master", "http://x:1", "--out", str(out))
    key = json.loads(out.read_text())["device_key"]
    hdr = {"X-CCT-Device": "pc7", "X-CCT-Key": key}
    c = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=5)
    c.request("GET", "/_cct/master/state?after=-1&wait=0", headers=hdr)
    snap = json.loads(c.getresponse().read())

    def long_poll():
        c2 = http.client.HTTPConnection("127.0.0.1", m["mport"], timeout=30)
        c2.request("GET", "/_cct/master/state?epoch=%s&after=%d&wait=5" % (snap["epoch"], snap["version"]), headers=hdr)
        c2.getresponse().read()
    threading.Thread(target=long_poll, daemon=True).start()

    def acked():
        c3 = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=3)
        c3.request("GET", "/_cct/status")
        return json.loads(c3.getresponse().read())["peers"]["pc7"].get("acked") == snap["version"]
    wait_until(acked, timeout=2)                         # 긴 대기(5초)가 끝나기 전에 적용됨


def test_master_not_ready_is_503_and_remote_backs_off():
    st = cp.State()
    r = cp.Remote({"master": "http://127.0.0.1:1", "device": "pc6", "device_key": "k"}, st)
    calls = []

    def fake_req(method, path, body=None, timeout=10):
        calls.append(path)
        return 200, {"epoch": "zz", "version": 3, "label": "", "tokens": {}}   # 적용할 수 없는 스냅샷
    r._req = fake_req
    threading.Thread(target=r.poll_loop, daemon=True).start()
    time.sleep(1.5)
    assert len(calls) <= 3, len(calls)                   # 쉬지 않고 다시 묻지 않는다


def test_remote_reconnect_same_version_returns_to_long_poll():
    st = cp.State()
    snap = {"epoch": "ab", "version": 4, "label": "a", "order": ["a"], "tokens": {"a": TOK["a"]}, "blocked": {}}
    assert st.apply(dict(snap))
    r = cp.Remote({"master": "http://127.0.0.1:1", "device": "pc4", "device_key": "k"}, st)
    calls = []

    def fake_req(method, path, body=None, timeout=10):
        calls.append(path)
        if len(calls) > 1:
            time.sleep(0.5)
        return 200, dict(snap)                           # 재접속: 이미 가진 version 의 전체 스냅샷
    r._req = fake_req
    threading.Thread(target=r.poll_loop, daemon=True).start()
    wait_until(lambda: len(calls) >= 2, timeout=3)
    assert "after=4" in calls[1] and "wait=25" in calls[1], calls[1]   # 백오프 없이 롱폴(적용 확인 포함)


def test_remote_log_overflow_keeps_unsent_lines():
    st = cp.State()
    r = cp.Remote({"master": "http://127.0.0.1:1", "device": "pc5", "device_key": "k"}, st)
    for i in range(r.logbuf.maxlen):
        r.ship_log({"ts": i, "label": "a"})
    sent = []

    def fake_req(method, path, body=None, timeout=10):
        if path == "/_cct/master/log":
            if not sent:
                for j in range(50):                      # 전송 중 새 줄 50개(버퍼가 차 있어 왼쪽이 밀려남)
                    r.ship_log({"ts": 100000 + j, "label": "new"})
            sent.append(body["lines"])
        return 200, {"ok": True}
    r._req = fake_req
    st.master_status = "connected"
    threading.Thread(target=r.ship_loop, daemon=True).start()
    r.wake.set()
    wait_until(lambda: len(r.logbuf) == 0, timeout=8)
    shipped = [ln["ts"] for b in sent for ln in b]
    assert all(100000 + j in shipped for j in range(50))  # 새 줄은 하나도 잃지 않는다


def test_server_bind_skips_reverse_dns(monkeypatch):
    def boom(*a):
        raise AssertionError("getfqdn called")
    monkeypatch.setattr(socket, "getfqdn", boom)        # 느린 DNS 에서 healthz 가 늦게 뜨던 원인(CI macOS)
    s = cp.Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
    try:
        assert s.server_name == "127.0.0.1" and s.server_port > 0
    finally:
        s.server_close()


def test_task_settings_lift_time_limit_and_battery():
    cmd = cp.task_settings_cmd()
    ps = cmd[-1]
    assert cmd[0] == "powershell" and "Set-ScheduledTask -TaskName cct-proxy" in ps
    assert "-ExecutionTimeLimit ([TimeSpan]::Zero)" in ps                 # 기본 72시간 제한 해제
    assert "-AllowStartIfOnBatteries" in ps and "-DontStopIfGoingOnBatteries" in ps


def test_uninstall_kills_supervise_tree():
    ps = cp.supervise_kill_cmd()[-1]
    assert "*cct-proxy.py*supervise*" in ps and "taskkill.exe /F /T" in ps   # serve 를 다시 띄우는 supervise 까지


# ── 클라이언트 종류(요청 헤더) - UA 원문·세션 ID 값은 남기지 않는다 ─────────────
def test_client_kind_table():
    ck = cp.client_kind
    sid = {"x-claude-code-session-id": "abc"}
    assert ck({"User-Agent": "claude-cli/2.1.339 (external, orca, agent-sdk/0.3.330)", **sid}) == "cc:orca"
    assert ck({"user-agent": "claude-cli/2.1.339 (external, sdk-cli)", **sid}) == "cc:sdk-cli"
    assert ck({"User-Agent": "claude-cli/2.1.339 (external, cli)", **sid}) == "cc:cli"
    # gjc 실측: Claude CLI UA 를 흉내 내지만 세션 헤더가 없다 - 하나로 묶고 더 나누지 않는다
    assert ck({"User-Agent": "claude-cli/2.1.337 (external, cli)"}) == "cc-compat"
    assert ck({"User-Agent": "Bun/1.4.0"}) == "bun"
    assert ck({"User-Agent": "Anthropic/JS 0.74.0"}) == "anthropic"
    assert ck({}) is None
    assert ck({"User-Agent": "   "}) is None
    assert ck({"User-Agent": "claude-cli/2 (external, ORCA\x01)", **sid}) == "cc-compat"   # 형식 밖 entrypoint
    assert ck({"User-Agent": "x" * 200}) == "x" * 24


def test_log_records_client_kind_not_raw_ua(env, up):
    m = env.master(up)
    ua = "claude-cli/9.9.9 (external, orca, agent-sdk/0.1)"
    call(m["port"], headers={"User-Agent": ua, "x-claude-code-session-id": "sess-secret-1"})
    line = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))[-1]
    raw = (env.tmp / "mac-log.jsonl").read_text()
    assert line["client"] == "cc:orca"
    assert "9.9.9" not in raw and "sess-secret-1" not in raw and "sid" not in line      # UUID 모양이 아닌 값은 버린다
    assert cp.RequestLog.clean({"ts": 1, "label": "a", "client": "Bad Value!"}).get("client") is None
    assert cp.RequestLog.clean({"ts": 1, "label": "a", "client": "cc:orca"})["client"] == "cc:orca"


# ── 전환과 늦은 429, 대기의 끝, 기록 유실 (2026-12-29) ───────────────
def slow_upstream(up, header="X-Slow"):
    """header 가 있는 요청만 gate 가 열릴 때까지 답을 미룬다. 도착하면 arrived 가 켜진다."""
    gate, arrived = threading.Event(), threading.Event()
    H = up.server.RequestHandlerClass
    orig = H.handle_any

    def do_post(self):
        if self.headers.get(header):
            arrived.set()
            assert gate.wait(20)
        return orig(self)
    H.do_POST = do_post
    return gate, arrived


def test_switch_answer_means_applied(env, up):
    """`cct use` 가 답한 뒤 시작한 첫 요청은 새 계정으로 간다(기다리지 않으면 상태 파일 감시 간격만큼 옛 계정)."""
    m = env.master(up)
    n = 0
    for lab in ("b", "c", "a", "c", "b"):
        r = subprocess.run(["bash", "-c", 'source "$1"; cct use "$2"', "t", str(REPO / "cct.sh"), lab],
                           env=env.env(CCT_PROXY_CONFIG=str(m["cfg"])), capture_output=True, text=True, timeout=30)
        assert r.returncode == 0 and "⚠️" not in r.stdout, (r.stdout, r.stderr)
        call(m["port"])
        assert up.requests[-1]["auth"] == "Bearer " + TOK[lab]
        n += 1
    assert n == 5 and len(up.requests) == 5


def test_late_429_follows_the_users_switch(env, up):
    """a 로 떠난 요청이 429 를 받기 전에 사용자가 c 로 옮겼으면 폴백 순서 첫 계정(b)이 아니라 c 로 간다."""
    m = env.master(up)
    gate, arrived = slow_upstream(up)
    up.limited.add(TOK["a"])
    got = {}

    def late():
        c = http.client.HTTPConnection("127.0.0.1", m["port"], timeout=30)
        got["status"] = call(m["port"], headers={"X-Slow": "1"}, conn=c)[0].status
    th = threading.Thread(target=late)
    th.start()
    assert arrived.wait(10)
    env.cct("use", "c")
    wait_until(lambda: health(m["port"])["label"] == "c")
    gate.set()
    th.join(20)
    assert got["status"] == 200
    for _ in range(3):
        call(m["port"])
    toks = up.tokens_seen()
    assert toks[0] == TOK["a"] and toks[1:] == [TOK["c"]] * 4


def test_after_429_unit():
    st = cp.State()
    st.apply(snap(version=1, label="a"))
    assert st.after_429("a", {"a"})[0] == "b" and st.current()[0] == "b"       # 그 자리에서 폴백
    assert st.after_429("a", {"a"})[0] == "b"                                   # 동시에 떠 있던 요청도 같은 계정
    st.apply(snap(version=2, label="c"))
    lab, tok, v = st.after_429("a", {"a"})
    assert (lab, tok, v) == ("c", TOK["c"], 2) and st.override is None          # 전환된 계정, override 없음
    st.mark_blocked("c", cp.fp12(TOK["c"]), int(time.time()) + 100)
    assert st.after_429("a", {"a"})[0] == "b"                                   # 지금 계정도 막혔으면 폴백 순서
    assert st.after_429("b", {"a", "b", "c"}) is None                           # 다 써 봤으면 끝(무한 재시도 없음)


def raw_post(port: int, clen: int, body: bytes, path: bytes = b"/sse-gated") -> socket.socket:
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(b"POST " + path + b" HTTP/1.1\r\nHost: x\r\nX-Slow: 1\r\nAuthorization: Bearer " + TOK["a"].encode()
              + b"\r\nContent-Length: %d\r\n\r\n" % clen + body)
    return s


@pytest.mark.parametrize("path,used", [(b"/sse-gated", {"in": 7, "cr": 3}), (b"/plain", {"in": 1, "out": 2})])
def test_client_reset_before_headers_is_still_logged(env, up, path, used):
    """클라이언트가 답을 받기 전에 끊어도 upstream 은 입력을 처리했다 - 쓴 양과 함께 한 줄이 남는다."""
    import struct
    m = env.master(up)
    gate, arrived = slow_upstream(up)
    body = b'{"model":"claude-haiku-5-5"}'
    s = raw_post(m["port"], len(body), body, path)
    assert arrived.wait(10)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))   # RST 로 끊는다
    s.close()
    time.sleep(0.2)
    gate.set()
    log = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))
    assert len(log) == 1 and {k: log[0][k] for k in ("in", "out", "cr") if k in log[0]} == used
    assert log[0]["err"] == "client_closed" and health(m["port"])["inflight"] == 0


def chunked_post(port: int, body: bytes) -> socket.socket:
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(b"POST /x HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + TOK["a"].encode()
              + b"\r\nTransfer-Encoding: chunked\r\n\r\n" + body)
    return s


def test_truncated_body_is_not_sent(env, up):
    m = env.master(up)
    s = raw_post(m["port"], 500, b'{"model":')
    s.shutdown(socket.SHUT_WR)
    assert b" 400 " in s.recv(4096).split(b"\r\n")[0]
    s.close()
    s = socket.create_connection(("127.0.0.1", m["port"]), timeout=10)
    s.sendall(b"POST /x HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + TOK["a"].encode()
              + b"\r\nTransfer-Encoding: chunked\r\n\r\n20\r\nabc")
    s.shutdown(socket.SHUT_WR)
    assert b" 400 " in s.recv(4096).split(b"\r\n")[0]
    s.close()
    s = chunked_post(m["port"], b"2\r\n{}\r\n0\r\n")           # 끝맺음 빈 줄이 없다
    s.shutdown(socket.SHUT_WR)
    assert b" 400 " in s.recv(4096).split(b"\r\n")[0]
    s.close()
    assert up.requests == []
    assert call(m["port"])[0].status == 200 and len(up.requests) == 1


def local_proxy(up, monkeypatch, **const):
    """상수를 바꿔 볼 수 있게 이 프로세스 안에서 띄운 프록시."""
    for k, v in const.items():
        monkeypatch.setattr(cp, k, v)
    st = cp.State()
    st.apply(snap())
    cfg = {"upstream": f"http://127.0.0.1:{up.port}", "device": "mac"}
    srv = cp.Server(("127.0.0.1", 0), cp.make_handler(cp.Proxy(cfg, st, cp.RequestLog(None), None, None)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_stalled_upload_ends_but_idle_keepalive_and_slow_answer_live(up, monkeypatch):
    srv = local_proxy(up, monkeypatch, BODY_TIMEOUT=0.5)
    port = srv.server_address[1]
    try:
        s = raw_post(port, 500, b'{"model":')       # 올리다 멈춤(끊지는 않음)
        t0 = time.monotonic()
        with s.makefile("rb") as f:
            got = f.read()                         # 답이 오고 연결이 닫힐 때까지
        assert b" 400 " in got.split(b"\r\n")[0] and 0.4 < time.monotonic() - t0 < 5
        s.close()
        # 본문 상한보다 오래 쉰 연결과 오래 걸리는 응답은 끊지 않는다
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        assert call(port, conn=c)[0].status == 200
        time.sleep(1.0)
        gate, arrived = slow_upstream(up)
        threading.Timer(1.0, gate.set).start()
        assert call(port, headers={"X-Slow": "1"}, conn=c)[0].status == 200 and arrived.is_set()
    finally:
        srv.shutdown()


@pytest.mark.parametrize("start,drip", [(None, b" "), (b"2\r\n{}\r\n0\r\n", b"X: a\r\n"), (b"", b"1")])
def test_trickled_body_has_a_total_deadline(up, monkeypatch, start, drip):
    srv = local_proxy(up, monkeypatch, BODY_TIMEOUT=5, BODY_DEADLINE=0.6)
    try:
        port = srv.server_address[1]
        s = raw_post(port, 500, b"{") if start is None else chunked_post(port, start)
        t0 = time.monotonic()
        s.settimeout(0.1)
        got, reset = b"", False
        while time.monotonic() - t0 < 5 and not got:
            try:
                s.sendall(drip)
                got = s.recv(4096)
            except TimeoutError:
                pass
            except OSError:                        # 닫힌 뒤에 보낸 조각 때문에 답을 못 읽을 수 있다
                reset = True
                break
        assert time.monotonic() - t0 < 4 and up.requests == [] and (reset or b" 400 " in got)
    finally:
        srv.shutdown()


def test_body_that_ends_after_the_deadline_is_not_sent(up, monkeypatch):
    srv = local_proxy(up, monkeypatch, BODY_TIMEOUT=5, BODY_DEADLINE=0.6)
    try:
        port = srv.server_address[1]
        for s, last in ((chunked_post(port, b"2\r\n{}\r\n0\r\n\r"), b"\n"), (raw_post(port, 2, b"{"), b"}")):
            time.sleep(1)
            s.sendall(last)
            assert b" 400 " in s.recv(4096).split(b"\r\n")[0]
            s.close()
        assert up.requests == []
    finally:
        srv.shutdown()


def test_usage_keeps_1h_cache_write_share():
    sc = cp.UsageScanner("text/event-stream", "")
    sc.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":2,"cache_creation_input_tokens":100,'
            b'"cache_creation":{"ephemeral_5m_input_tokens":30,"ephemeral_1h_input_tokens":70}}}}\n\n')
    sc.feed(b'data: {"type":"message_delta","usage":{"output_tokens":5}}\n\n')
    assert sc.finish() == {"in": 2, "cw": 100, "cw1h": 70, "out": 5}
    line = cp.RequestLog.clean({"ts": 1, "label": "a", "cw": 100, "cw1h": 70})
    assert line["cw1h"] == 70                        # 원격 기기 줄도 마스터가 버리지 않는다
    sc = cp.UsageScanner("application/json", "")
    sc.feed(b'{"usage":{"input_tokens":1,"cache_creation_input_tokens":9}}')
    assert sc.finish() == {"in": 1, "cw": 9}         # 나눈 값이 없으면 0 이 아니라 없음


def test_switch_during_a_snapshot_is_not_lost(env, monkeypatch):
    """감시가 스냅샷을 읽는 사이에 쓴 전환도 다음 감시에서 적용된다. 바뀐 것이 없으면 셸을 다시 부르지 않는다."""
    for k, v in env.env().items():
        monkeypatch.setenv(k, v)
    st = cp.State()
    mst = cp.Master({"wallet": str(env.wallet), "cct_fallback": str(REPO / "cct-fallback.sh")}, st, cp.RequestLog(None))
    env.cct("use", "a")
    mst.refresh()
    assert st.label == "a"
    real, calls = mst.call, []

    def call(*a, **k):
        calls.append(a)
        r = real(*a, **k)
        if len(calls) == 1:
            env.cct("use", "c")
        return r
    monkeypatch.setattr(mst, "call", call)
    env.cct("use", "b")
    for _ in range(3):
        mst.refresh()
    assert st.label == "c" and len(calls) == 2


def test_health_counts_connected_peers_behind(env, up):
    m = env.master(up)
    assert health(m["port"])["pending"] == 0
    r1 = env.remote(up, m["mport"], "pc1")
    wait_until(lambda: health(m["port"])["pending"] == 0 and health(r1["port"])["label"] == "a")
    r1["proc"].terminate()
    r1["proc"].wait(5)
    env.cct("use", "b")
    wait_until(lambda: health(m["port"])["label"] == "b")
    assert health(m["port"])["pending"] == 1         # 방금까지 연결돼 있던 기기가 아직 적용하지 않았다
    mst = cp.Master({"wallet": str(env.wallet)}, cp.State(), cp.RequestLog(None))
    mst.peers["pc1"] = {"last_seen": int(time.time()) - cp.PEER_LIVE_SEC - 5}
    assert mst.pending("e1", 1) == 0                 # 떠난 기기는 전환을 붙들지 않는다


SID = "10000000-0000-4000-8000-000000000001"
PARENT = "10000000-0000-4000-8000-000000000002"


def test_split_parent_table():
    sp = cp.split_parent
    assert sp(f"/_cct/from/{PARENT}/v1/messages?beta=true") == ("/v1/messages?beta=true", PARENT)
    assert sp(f"/_cct/from/{PARENT}/_cct/pass/v1/messages") == ("/_cct/pass/v1/messages", PARENT)
    assert sp("/v1/messages") == ("/v1/messages", None)
    for bad in (f"/_cct/from/{PARENT}", "/_cct/from/x/v1/messages", "/_cct/from/", f"/_cct/from/{PARENT.upper()[:-1]}G/v1"):
        assert sp(bad) == (bad, None)


def test_session_and_parent_are_logged_and_never_sent_upstream(env, up):
    m = env.master(up)
    assert "from" in health(m["port"])["caps"]
    mine = {"x-claude-code-session-id": SID, "User-Agent": "claude-cli/9.9.9 (external, sdk-cli)",
            "X-Custom": "user value"}
    r, _ = call(m["port"], path=f"/_cct/from/{PARENT}/v1/messages?beta=true", headers=mine)
    assert r.status == 200
    call(m["port"], headers=mine)                                             # 부모 표시가 없는 요청
    call(m["port"], path=f"/_cct/from/{SID}/v1/messages", headers=mine)       # 자기 자신은 부모가 아니다
    r, _ = call(m["port"], path=f"/_cct/from/{PARENT}/_cct/pass/v1/messages", headers=mine)
    assert r.status == 200
    log = wait_until(lambda: (lambda x: x if len(x) == 4 else None)(read_log(env.tmp / "mac-log.jsonl")))
    assert [(x.get("sid"), x.get("parent"), x["path"], x["mode"]) for x in log] == [
        (SID, PARENT, "/v1/messages", "swap"), (SID, None, "/v1/messages", "swap"),
        (SID, None, "/v1/messages", "swap"), (SID, PARENT, "/v1/messages", "pass")]
    assert [x["path"] for x in up.requests] == ["/v1/messages?beta=true"] * 2 + ["/v1/messages"] * 2
    for rec in up.requests:                                                   # 부모는 경로, 헤더, 본문 어디에도 없다
        assert PARENT not in json.dumps([rec["path"], rec["headers"]]) and PARENT.encode() not in rec["body"]
        assert "_cct" not in rec["path"] and rec["headers"]["X-Custom"] == "user value"


def test_malformed_parent_path_is_404_and_not_forwarded(env, up):
    m = env.master(up)
    for bad in ("/_cct/from/nope/v1/messages", f"/_cct/from/{PARENT}"):
        assert call(m["port"], path=bad)[0].status == 404
    assert up.requests == []
    r, data = call(m["port"], path=f"/_cct/from/{PARENT}/_cct/healthz", method="GET")
    assert r.status == 200 and json.loads(data)["ok"]                         # 상태 확인도 같은 base URL 로 된다


def test_remote_ships_session_and_parent(env, up):
    m = env.master(up)
    w = env.remote(up, m["mport"], "win-a")
    call(w["port"], path=f"/_cct/from/{PARENT}/v1/messages", headers={"x-claude-code-session-id": SID})
    got = wait_until(lambda: [x for x in read_log(env.tmp / "mac-log.jsonl") if x["device"] == "win-a"], timeout=20)
    assert (got[0]["sid"], got[0]["parent"]) == (SID, PARENT)
    clean = cp.RequestLog.clean({"ts": 1, "label": "a", "sid": "x", "parent": "../../etc"})
    assert clean == {"ts": 1, "label": "a"}


# ── 로그: 무엇이 왜 실패했는가 ───────────────────────────────────────
def test_failures_are_logged_with_kind_only(env, up):
    m = env.master(up)
    for path in ("/overloaded", "/sse-error", "/v1/messages"):
        call(m["port"], path=path)
    with pytest.raises((http.client.HTTPException, OSError)):
        call(m["port"], path="/sse-cut")
    log = wait_until(lambda: (lambda x: x if len(x) == 4 else None)(read_log(env.tmp / "mac-log.jsonl")))
    assert [(x["path"], x["status"], x.get("err"), x.get("in")) for x in log] == [
        ("/overloaded", 529, "overloaded_error", None), ("/sse-error", 200, "overloaded_error", 7),
        ("/v1/messages", 200, None, log[2].get("in")), ("/sse-cut", 200, "upstream_closed:IncompleteRead", 7)]
    assert "secret words" not in (env.tmp / "mac-log.jsonl").read_text()


def test_short_body_is_an_upstream_failure_and_closes_the_client(env, up):
    m = env.master(up)
    t0 = time.monotonic()
    with pytest.raises(http.client.IncompleteRead):                           # 나머지를 하염없이 기다리지 않는다
        call(m["port"], path="/json-cut")
    assert time.monotonic() - t0 < 5
    line = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))[0]
    assert (line["status"], line["err"]) == (200, "upstream_closed:IncompleteRead")


def test_quota_429_cut_in_the_body_still_switches_and_is_logged(env, up):
    m = env.master(up)
    up.limited, up.cut429 = {TOK["a"]}, True
    r, _ = call(m["port"], path="/v1/messages")
    assert r.status == 200                                                    # 한도 판단은 헤더로 끝났다 - 다음 계정으로
    up.limited = set(TOK.values())
    r, data = call(m["port"], path="/v1/messages")
    assert r.status == 429 and json.loads(data)["error"]["type"] == "rate_limit_error"
    log = wait_until(lambda: (lambda x: x if len(x) == 2 else None)(read_log(env.tmp / "mac-log.jsonl")))
    assert log[0]["retry_from"] == "a" and "err" not in log[0]
    assert (log[1]["status"], log[1]["err"]) == (429, "upstream_closed:IncompleteRead")


def test_upstream_connect_failure_is_in_request_log(env, up):
    m = env.master(up, upstream=f"http://127.0.0.1:{free_port()}")
    r, _ = call(m["port"], path="/v1/messages")
    assert r.status == 502
    line = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))[0]
    assert (line["status"], line["err"], line["label"], line["model"]) == (
        502, "connect:ConnectionRefusedError", "a", "claude-haiku-5-5")
    err = Path(str(m["cfg"]) + ".stderr").read_text()
    assert "upstream 연결 실패: ConnectionRefusedError label=a model=claude-haiku-5-5" in err and TOK["a"] not in err


def test_client_disconnect_is_one_log_field_not_a_traceback(env, up):
    m = env.master(up)
    s = socket.create_connection(("127.0.0.1", m["port"]))                    # 요청 도중에 끊는다
    s.sendall(f"GET /sse-gated HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOK['a']}\r\n\r\n".encode())
    s.recv(4096)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\0\0\0\0\0\0\0")
    s.close()
    up.gate.set()
    line = wait_until(lambda: read_log(env.tmp / "mac-log.jsonl"))[0]
    assert (line["path"], line["err"], line["in"]) == ("/sse-gated", "client_closed", 7)
    for _ in range(3):                                                        # 다음 요청을 기다리던 연결을 끊는다
        s = socket.create_connection(("127.0.0.1", m["port"]))
        s.sendall(b"GET /_cct/healthz HTTP/1.1\r\nHost: x\r\n\r\n")
        s.recv(4096)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\x01\0\0\0\0\0\0\0")
        s.close()
    assert health(m["port"])["inflight"] == 0
    err = Path(str(m["cfg"]) + ".stderr").read_text()
    assert "시작 pid=" in err and "Traceback" not in err and "Reset" not in err


def test_real_handler_bug_still_leaves_a_traceback(capsys):
    try:
        raise KeyError("x")
    except KeyError:
        cp.Server.handle_error(None, None, None)
    err = capsys.readouterr().err
    assert "핸들러 예외: KeyError" in err and "Traceback" in err
    try:
        raise ConnectionResetError
    except ConnectionResetError:
        cp.Server.handle_error(None, None, None)
    assert capsys.readouterr().err == ""


# ── 교대: 진행 중인 요청을 끊지 않는다 ───────────────────────────────
def test_restart_keeps_streams_and_accepts_new_requests(env, up):
    m = env.master(up)
    old = health(m["port"])
    revived: list = []

    def keepalive():                                                          # launchd 처럼 끝나면 다시 띄운다
        m["proc"].wait()
        revived.append(env.start(m["cfg"]))
    threading.Thread(target=keepalive, daemon=True).start()

    got: dict = {}

    def stream():
        got["r"], got["data"] = call(m["port"], path="/sse-gated")
    t = threading.Thread(target=stream)
    t.start()
    wait_until(lambda: health(m["port"])["inflight"] == 1)
    rs = subprocess.Popen([sys.executable, str(PROXY), "restart", "--config", str(m["cfg"])], env=env.env(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    errf = Path(str(m["cfg"]) + ".stderr")
    n = 0
    seen = set()
    end = time.monotonic() + 40
    while up.gate.is_set() is False:                                          # 옛 프로세스가 스트림을 붙든 동안
        if rs.poll() is not None or time.monotonic() > end:                   # 교대가 실패했으면 기다리지 말고 알린다
            rs.kill()
            pytest.fail("교대가 진행되지 않음: " + rs.stdout.read() + errf.read_text())
        r, _ = call(m["port"])
        assert r.status == 200
        seen.add(health(m["port"])["pid"])
        n += 1
        if len(seen - {old["pid"]}) and n > 20 and "종료 요청 pid=%d" % old["pid"] in errf.read_text():
            assert m["proc"].poll() is None and t.is_alive()                  # 아직 내려가지 않았다
            up.gate.set()
        time.sleep(0.02)                                                      # 쉬지 않고 부르면 기기의 임시 포트가 바닥난다
    t.join(10)
    assert got["r"].status == 200 and b"message_delta" in got["data"]         # 끊기지 않고 끝까지 받았다
    while rs.poll() is None:
        assert call(m["port"])[0].status == 200
        n += 1
        time.sleep(0.02)
    out = rs.stdout.read()
    assert rs.returncode == 0 and "교대 끝" in out, out
    wait_until(lambda: revived and health(m["port"])["pid"] == revived[0].pid)
    assert n > 20 and revived[0].pid != old["pid"]
    side = Path(f"{m['cfg']}.standby.log")                                    # 맥의 서비스 로그가 없는 기기
    assert "(교대용 임시)" in side.read_text() and side.stat().st_mode & 0o777 == 0o600
    wait_until(lambda: not Path(f"{m['cfg']}.standby").exists())
    err = errf.read_text()
    assert "진행 중 1건 대기" in err and "끊긴 요청 0건" in err


def test_restart_killed_midway_or_run_twice_cuts_nothing(env, up):
    m = env.master(up)
    old = health(m["port"])["pid"]
    errf = Path(str(m["cfg"]) + ".stderr")
    revived: list = []

    def keepalive():
        m["proc"].wait()
        revived.append(env.start(m["cfg"]))
    threading.Thread(target=keepalive, daemon=True).start()
    got: dict = {}
    t = threading.Thread(target=lambda: got.update(zip(("r", "data"), call(m["port"], path="/sse-gated"))))
    t.start()
    wait_until(lambda: health(m["port"])["inflight"] == 1)
    cmd = [sys.executable, str(PROXY), "restart", "--config", str(m["cfg"])]
    temp_log = Path(env.env()["HOME"], "Library/Logs/cct-proxy.log")            # 임시 프로세스의 기록은 서비스 로그로 간다
    temp_log.parent.mkdir(parents=True, exist_ok=True)
    temp_log.touch()
    rs = subprocess.Popen(cmd, env=env.env(), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    wait_until(lambda: f"종료 요청 pid={old}" in errf.read_text())
    r = subprocess.run(cmd, env=env.env(), capture_output=True, text=True, timeout=10)       # 겹쳐 부르면 두 번째 신호를 보내지 않는다
    assert r.returncode == 1 and "이미 교대 중" in r.stderr
    rs.kill()                                                                 # 기다리던 쪽이 죽었다
    rs.wait()
    r = subprocess.run(cmd, env=env.env(), capture_output=True, text=True, timeout=10)
    assert r.returncode == 1 and "프록시 서비스 아님" in r.stderr
    assert m["proc"].poll() is None and t.is_alive()
    up.gate.set()
    t.join(10)
    assert got["r"].status == 200 and b"message_delta" in got["data"]
    assert "(교대용 임시)" in temp_log.read_text()
    # 새 서비스가 뜨면 임시는 부른 쪽 없이도 내려간다
    assert not Path(f"{m['cfg']}.standby.log").exists()                       # 서비스 로그가 있으면 거기에 적는다
    wait_until(lambda: " 종료 pid=" in temp_log.read_text() and revived and health(m["port"])["pid"] == revived[0].pid,
               timeout=20)


def test_standby_without_an_account_never_opens_the_port(env):
    port = free_port()                                                        # 마스터에 닿지 못하는 원격 기기
    cfg = env.write_cfg("lost.json", {"port": port, "master": f"http://127.0.0.1:{free_port()}", "device": "win-a",
                                      "client_key": "k" * 43})
    p = subprocess.Popen([sys.executable, str(PROXY), "serve", "--standby", "--config", str(cfg)], env=env.env(),
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        time.sleep(1.5)
        assert p.poll() is None, p.stdout.read()
        with pytest.raises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), timeout=1)
    finally:
        p.terminate()
        assert p.wait(5) == 1


def test_service_waits_for_an_account_while_a_standby_holds_the_port(env):
    port = free_port()
    cfg = env.write_cfg("lost.json", {"port": port, "master": f"http://127.0.0.1:{free_port()}", "device": "win-a",
                                      "client_key": "k" * 43})
    temp = subprocess.Popen(["sleep", "30"])                                  # 포트를 받고 있는 임시
    Path(f"{cfg}.standby").write_text(str(temp.pid))
    env.start(cfg)
    time.sleep(1.5)
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=1)
    temp.kill()
    temp.wait()
    assert wait_until(lambda: json.loads(call(port, path="/_cct/healthz", method="GET")[1]))["ok"] is False   # 임시가 없으면 평소대로 연다


def test_restart_refuses_a_proxy_that_cannot_drain(env, tmp_path, capsys, monkeypatch):
    path = env.write_cfg("x.json", {"port": free_port(), "master": "local"})
    args = type("A", (), {"config": str(path)})
    killed = []
    monkeypatch.setattr(cp.os, "kill", lambda *a: killed.append(a))
    assert cp.restart(args) == 1 and "프록시 미실행" in capsys.readouterr().err
    monkeypatch.setattr(cp, "healthz", lambda cfg: {"ok": True, "pid": 999999, "caps": ["from"]})
    assert cp.restart(args) == 1 and "진행 중인 요청 중단" in capsys.readouterr().err and killed == []
    for pid in (0, 1, -5, True, os.getpid(), "7", None):                      # 0 과 음수는 프로세스 묶음 전체를 뜻한다
        monkeypatch.setattr(cp, "healthz", lambda cfg, pid=pid: {"ok": True, "pid": pid, "caps": ["drain"]})
        assert cp.restart(args) == 1 and "프록시 미실행" in capsys.readouterr().err and killed == []
