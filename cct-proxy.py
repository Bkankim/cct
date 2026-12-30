#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""cct 로컬 프록시 - 기기마다 하나. 런타임은 ANTHROPIC_BASE_URL 로 이 프록시를 본다.

들어온 요청의 자격 증명이 지갑 토큰(또는 이 기기의 client_key)이면 Authorization 만 "지금 전역 계정"의
토큰으로 바꿔 upstream(api.anthropic.com)으로 넘기고, 응답은 받는 즉시 흘려보낸다(무버퍼).
"지금 전역 계정"은 마스터(맥) 한 곳에서만 정한다. 원격 기기는 마스터로 나가는 long-poll 로 상태
(라벨 + 토큰 집합)를 받아 메모리에만 든다. 마스터가 없으면 마지막 상태로 계속 돈다.

명령:
  serve       로컬 프록시. 설정의 master 가 "local" 이면 마스터 역할을 겸한다(맥).
  restart     진행 중인 요청을 끊지 않고 새 코드로 교대한다(맥·리눅스). 임시 프로세스가 같은 포트를 받는 동안
              옛 프로세스가 하던 요청을 끝내고 내려간다.
  supervise   serve 를 자식으로 띄우고 죽으면 다시 띄운다(Windows 작업 스케줄러용).
  install-task / uninstall-task   Windows 작업 스케줄러 등록·해제.
  status      로컬 프록시 healthz 를 읽기 좋게 출력(토큰 없음).

토큰 값은 stdout·로그·파일 어디에도 쓰지 않는다. 설정 파일 기본 경로는 ~/.claude/cct-proxy.json.
설계와 프로토콜: docs/proxy-plan.md
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import select
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

VERSION = "1"
DEFAULT_PORT = 8781
DEFAULT_MASTER_PORT = 8782
DEFAULT_UPSTREAM = "https://api.anthropic.com"
LABEL_RE = re.compile(r"^[a-z0-9_]{1,64}$")
DEVICE_RE = re.compile(r"^[a-z0-9-]{1,32}$")
MODEL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-.]{8,512}$")
EPOCH_RE = re.compile(r"^[0-9a-f]{1,32}$")
OAUTH_BETA = "oauth-2025-04-20"
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "upgrade", "trailer",
       "proxy-authorization", "proxy-authenticate", "proxy-connection", "host"}
BLOCK_DEFAULT = 1800
LOG_MAX = 20 * 1024 * 1024               # 바쁜 날 5MB 는 하루를 못 채웠다 - 대시보드가 며칠 꺼져도 빈틈이 없게
POLL_WAIT = 25
SEEN_TTL = 86400
WATCH_SEC = 0.2          # 마스터가 상태 파일 stat 을 보는 간격(바뀌었을 때만 셸을 부른다)
PEER_LIVE_SEC = 45       # 이 안에 소식이 있던 기기만 "연결됨"으로 본다(롱폴 25초 + 여유)
# 로컬 클라이언트 소켓의 대기 상한. 다음 요청을 기다리는 쉼(keep-alive)에는 걸지 않는다 - 끊는 순간과 새 요청이
# 겹치면 클라이언트가 다시 보내게 된다. 쓰기 상한이 긴 것은 멈춰 둔(ctrl-Z) 클라이언트가 이미 값을 치른 응답을
# 이어 받을 수 있게 하기 위해서다.
BODY_TIMEOUT = 30        # 본문이 한 조각도 오지 않는 시간
BODY_DEADLINE = 600      # 본문 전체
WRITE_TIMEOUT = 3600
PAID_SCAN_SEC = 30       # 클라이언트가 끊은 뒤 입력 usage 가 실린 첫 이벤트를 기다리는 상한
PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{0,120}$")
RID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
FP_RE = re.compile(r"^[0-9a-f]{12}$")
LOG_KEYS = {"ts": int, "label": str, "fp": str, "device": str, "path": str, "rid": str, "model": str, "status": int,
            "dur_ms": int, "in": int, "out": int, "cr": int, "cw": int, "cw1h": int, "u5h": float, "u7d": float,
            "s5h": str, "s7d": str, "r5h": int, "r7d": int, "retry_from": str, "mode": str, "client": str, "sid": str, "parent": str, "err": str}
SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
# base URL 에 붙는 부모 세션 표시: /_cct/from/<세션ID>/v1/... - 여기서 떼고 upstream 에는 보내지 않는다
FROM_PREFIX = "/_cct/from/"
CAPS = ["from", "drain"]                 # healthz 로 알리는 기능(from: 훅이 부모 표시를 붙여도 된다, drain: restart 가 된다)
ERR_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_:.]{0,60}$")       # 오류의 종류 이름만. 메시지·본문은 남기지 않는다
DRAIN_MAX = 1800                         # 내려갈 때 진행 중인 요청을 기다리는 최대 시간(초)
BUILD = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]     # 지금 도는 코드가 어느 판인가
CLIENT_RE = re.compile(r"^[a-z0-9:._-]{1,32}$")
CC_UA_RE = re.compile(r"^claude-cli/[^ ]+ \(external, ([a-z0-9-]{1,20})[,)]")


def now() -> int:
    return int(time.time())


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def fp12(tok: str) -> str:
    return sha256_hex(tok)[:12]


def eprint(*a: Any) -> None:
    print(time.strftime("%Y-%m-%dT%H:%M:%S"), *a, file=sys.stderr, flush=True)


def expand(p: str) -> Path:
    return Path(os.path.expanduser(p))


def default_config_path() -> Path:
    return expand(os.environ.get("CCT_PROXY_CONFIG") or "~/.claude/cct-proxy.json")


def load_config(path: Path) -> dict:
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"설정 파일 없음: {path}")
    except (OSError, ValueError) as e:
        raise SystemExit(f"설정 파일 읽기 실패: {path}: {e}")
    if not isinstance(cfg, dict):
        raise SystemExit(f"설정 파일 형식 오류: {path}")
    cfg.setdefault("port", DEFAULT_PORT)
    cfg.setdefault("bind", ["127.0.0.1"])
    cfg.setdefault("master", "local")
    cfg.setdefault("master_port", DEFAULT_MASTER_PORT)
    cfg.setdefault("upstream", DEFAULT_UPSTREAM)
    cfg.setdefault("log", "~/.claude/cct-proxy-log.jsonl")
    cfg.setdefault("device", socket.gethostname().split(".")[0].lower())
    dev = re.sub(r"[^a-z0-9-]", "-", str(cfg["device"]).lower())[:32].strip("-") or "device"
    cfg["device"] = dev
    if isinstance(cfg["bind"], str):
        cfg["bind"] = [cfg["bind"]]
    return cfg


# ── 요청 로그 ──────────────────────────────────────────────────────────
class RequestLog:
    """jsonl 한 줄씩(mode 600). 5MB 를 넘으면 .1 로 한 세대만 돌린다. 토큰·본문은 넣지 않는다."""

    def __init__(self, path: Path | None):
        self.path = path
        self.lock = threading.Lock()

    @staticmethod
    def clean(obj: Any) -> dict | None:
        if not isinstance(obj, dict):
            return None
        out: dict = {}
        for k, typ in LOG_KEYS.items():
            v = obj.get(k)
            if v is None:
                continue
            if typ is float:
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    continue
                v = float(v)
            elif typ is int:
                if isinstance(v, bool) or not isinstance(v, int):
                    continue
            elif not isinstance(v, str) or len(v) > 200 or any(ord(c) < 32 for c in v):
                continue
            out[k] = v
        if "ts" not in out or "label" not in out or not LABEL_RE.match(out["label"]):
            return None
        for k, rx in (("path", PATH_RE), ("rid", RID_RE), ("fp", FP_RE), ("model", MODEL_RE), ("client", CLIENT_RE),
                      ("sid", SID_RE), ("parent", SID_RE), ("err", ERR_RE)):
            if k in out and not rx.match(out[k]):
                del out[k]
        return out

    def write(self, obj: dict) -> None:
        if self.path is None:
            return
        line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self.lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.is_symlink():
                    return
                if self.path.exists() and self.path.stat().st_size > LOG_MAX:
                    os.replace(self.path, str(self.path) + ".1")
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
                try:
                    os.write(fd, line.encode())
                finally:
                    os.close(fd)
                if os.name != "nt":
                    os.chmod(self.path, 0o600)
            except OSError as e:
                eprint("로그 쓰기 실패:", e)


# ── 상태 ───────────────────────────────────────────────────────────────
class State:
    """마스터가 정한 상태(epoch, version, label, order, tokens, blocked) + 이 기기의 로컬 판단.

    tokens 는 메모리에만 있다. seen 은 이 프로세스가 본 적 있는 토큰의 sha256 - 토큰 교체 뒤에도
    돌던 세션이 보내는 옛 토큰을 들어오는 자격 증명으로 계속 받기 위한 것이다(upstream 에는 안 씀).
    """

    def __init__(self, client_key: str | None = None):
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.epoch = ""
        self.version = -1
        self.label = ""
        self.order: list[str] = []
        self.tokens: dict[str, str] = {}
        self.fps: dict[str, str] = {}
        self.blocked: dict[str, int] = {}
        self.updated = 0
        self.reason = ""
        self.seen: dict[str, int] = {}  # sha256 → 집합에서 마지막으로 본 시각
        self.client_key_hash = sha256_hex(client_key) if client_key else None
        self.local_blocked: dict[str, int] = {}
        self.override: tuple[str, str, int] | None = None  # (label, epoch, version)
        self.master_status = "offline"
        self.since = now()

    @staticmethod
    def normalize(snap: dict) -> tuple[str, list[str], dict[str, str], dict[str, int]] | None:
        """스냅샷 내용(label, order, tokens, blocked)을 형식 검사해 정규화한다. tokens 가 없으면 None."""
        tokens = snap.get("tokens")
        if not isinstance(tokens, dict):
            return None
        clean_tokens = {k: v for k, v in tokens.items()
                        if isinstance(k, str) and LABEL_RE.match(k) and isinstance(v, str) and TOKEN_RE.match(v)}
        label = snap.get("label")
        if not isinstance(label, str) or not LABEL_RE.match(label):
            label = ""
        order = [x for x in (snap.get("order") or []) if isinstance(x, str) and x in clean_tokens]
        blocked = {}
        for k, v in (snap.get("blocked") or {}).items():
            if isinstance(k, str) and LABEL_RE.match(k) and isinstance(v, int) and not isinstance(v, bool):
                blocked[k] = v
        return label, order, clean_tokens, blocked

    def content(self) -> tuple:
        with self.lock:
            return self.label, list(self.order), dict(self.tokens), dict(self.blocked)

    # 마스터 응답을 적용한다. 적용했으면 True. (epoch, version) 규칙: epoch 가 다르거나 version 이 크다.
    def apply(self, snap: dict) -> bool:
        try:
            epoch = str(snap["epoch"])
            version = int(snap["version"])
        except (KeyError, TypeError, ValueError):
            return False
        if not EPOCH_RE.match(epoch):
            return False
        norm = self.normalize(snap)
        if norm is None:
            return False
        label, order, clean_tokens, blocked = norm
        with self.lock:
            if epoch == self.epoch and version <= self.version:
                return False
            self.epoch, self.version = epoch, version
            self.label = label
            self.order = order
            self.tokens = clean_tokens
            self.fps = {k: fp12(v) for k, v in clean_tokens.items()}
            self.blocked = blocked
            self.updated = int(snap.get("updated") or 0) if isinstance(snap.get("updated"), int) else 0
            self.reason = snap.get("reason") if isinstance(snap.get("reason"), str) else ""
            t = now()
            for v in clean_tokens.values():
                self.seen[sha256_hex(v)] = t
            self.seen = {h: ts for h, ts in self.seen.items() if t - ts <= SEEN_TTL}
            # 새 스냅샷을 받으면 로컬 override·로컬 막힘은 버린다(마스터가 막힘을 기록하고 전 기기를 맞췄다).
            self.override = None
            self.local_blocked = {}
            self.cond.notify_all()
            return True

    def public(self) -> dict:
        with self.lock:
            return {"epoch": self.epoch, "version": self.version, "label": self.current_label_locked(),
                    "master_label": self.label, "updated": self.updated, "reason": self.reason}

    def snapshot_for_wire(self) -> dict:
        with self.lock:
            return {"epoch": self.epoch, "version": self.version, "label": self.label,
                    "order": list(self.order), "tokens": dict(self.tokens), "fp": dict(self.fps),
                    "blocked": dict(self.blocked), "updated": self.updated, "reason": self.reason}

    def current_label_locked(self) -> str:
        if self.override and self.override[1] == self.epoch and self.override[2] == self.version:
            return self.override[0]
        return self.label

    def current(self) -> tuple[str, str | None]:
        with self.lock:
            lab = self.current_label_locked()
            return lab, self.tokens.get(lab)

    def current_v(self) -> tuple[str, str | None, int]:
        """current() 와 같되, 고른 시점의 version 도 함께(늦은 429 보고를 마스터가 거르게)."""
        with self.lock:
            lab = self.current_label_locked()
            return lab, self.tokens.get(lab), self.version

    def ok(self) -> bool:
        _, tok = self.current()
        return bool(tok)

    def accepts(self, cred: str) -> bool:
        if not cred:
            return False
        h = sha256_hex(cred)
        with self.lock:
            if self.client_key_hash and hmac.compare_digest(h, self.client_key_hash):
                return True
        return self.is_wallet_token(cred)

    def is_wallet_token(self, cred: str) -> bool:
        """지금 토큰 집합이거나, 집합에서 사라진 지 24시간 안의 토큰인가(client_key 는 아님)."""
        if not cred:
            return False
        h = sha256_hex(cred)
        t = now()
        with self.lock:
            if any(hmac.compare_digest(h, sha256_hex(x)) for x in self.tokens.values()):
                return True
            ts = self.seen.get(h)
            return ts is not None and t - ts <= SEEN_TTL

    def label_of_token(self, cred: str) -> str | None:
        with self.lock:
            for k, v in self.tokens.items():
                if hmac.compare_digest(v, cred):
                    return k
        return None

    def mark_blocked(self, label: str, fp: str, until: int) -> None:
        with self.lock:
            prev = self.local_blocked.get(label)
            if prev and prev[0] == fp:
                until = max(until, prev[1])
            self.local_blocked[label] = (fp, until)

    def _blocked_locked(self, lab: str, t: int) -> bool:
        b = self.blocked.get(lab)
        if b is not None and (b == 0 or b > t):
            return True
        lb = self.local_blocked.get(lab)
        return bool(lb and lb[1] > t and self.fps.get(lab) == lb[0])

    def _usable_locked(self, failed: str, tried: set[str], labels: list[str]) -> str | None:
        t = now()
        bad_toks = {self.tokens[x] for x in self.tokens if x == failed or x in tried or self._blocked_locked(x, t)}
        for lab in labels:
            if lab == failed or lab in tried or self._blocked_locked(lab, t):
                continue
            tok = self.tokens.get(lab)
            if not tok or tok in bad_toks:  # 막힌 라벨과 토큰이 같은 별칭도 건너뛴다(_cct_svc_pick_next 규칙)
                continue
            return lab
        return None

    def pick_next(self, failed: str, tried: set[str]) -> str | None:
        """폴백 목록 맨 앞부터: 실패·시도한 계정이 아니고, 막히지 않았고, 토큰이 있고, 실패 계정과 토큰이 다른 첫 계정."""
        with self.lock:
            return self._usable_locked(failed, tried, self.order)

    def after_429(self, failed: str, tried: set[str]) -> tuple[str, str, int] | None:
        """429 를 받은 요청을 다시 보낼 (라벨, 토큰, version). 쓸 계정이 없으면 None.

        요청이 떠 있는 동안 지금 계정이 바뀌었으면(사용자가 전환했거나 다른 요청의 429 가 먼저 옮겼으면) 폴백 순서가
        아니라 그 계정으로 간다 - 늦은 429 가 방금 고른 계정을 밀어내면 다른 대화까지 고르지 않은 계정에 캐시를
        다시 쓴다. 고르기와 override 기록을 한 잠금 안에서 해 그 사이에 온 전환을 덮지 않는다."""
        with self.lock:
            cur = self.current_label_locked()
            lab = self._usable_locked(failed, tried, [cur])
            if lab is None:
                lab = self._usable_locked(failed, tried, self.order)
                if lab is None:
                    return None
                self.override = (lab, self.epoch, self.version)
            return lab, self.tokens[lab], self.version

    def wait_change(self, epoch: str, after: int, timeout: float) -> None:
        end = time.monotonic() + timeout
        with self.cond:
            while self.epoch == epoch and self.version <= after:
                left = end - time.monotonic()
                if left <= 0:
                    return
                self.cond.wait(left)


# ── 마스터 (맥) ────────────────────────────────────────────────────────
class Master:
    """상태 파일·지갑을 지켜보다가 바뀌면 cct-fallback.sh proxy-snapshot 으로 스냅샷을 받는다.

    지갑 해석은 cct.sh 에만 있다(파이썬으로 다시 짜지 않는다). 이 클래스는 그 출력을 받아 나눠 줄 뿐이다.
    """

    def __init__(self, cfg: dict, state: State, log: RequestLog):
        self.cfg = cfg
        self.state = state
        self.log = log
        self.env_file = expand(cfg.get("wallet") or os.environ.get("CCT_ENV_FILE") or "~/.claude/tokens.env")
        self.fb_script = expand(cfg.get("cct_fallback") or "~/.claude/cct-fallback.sh")
        self.fb_dir = Path(str(self.env_file) + ".fallback")
        self.devices_file = self.fb_dir / "proxy-devices"
        self.peers: dict[str, dict] = {}
        self.peers_lock = threading.Lock()
        self.batches: collections.OrderedDict = collections.OrderedDict()
        self._sig: tuple | None = None
        self.refresh_lock = threading.Lock()

    def env(self) -> dict:
        home = os.environ.get("HOME") or str(Path.home())
        e = {"HOME": home, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin",
             "LC_ALL": "C", "CCT_STICKY": "0", "CCT_ENV_FILE": str(self.env_file)}
        for k in ("CCT_FALLBACK_TEST_PATH_TOOLS", "CCT_FALLBACK_PROBE_SYNC", "CCT_FALLBACK_NOW",
                  "CCT_FALLBACK_CCT_SH", "CCT_ACTIVE_FILE"):
            if k in os.environ:
                e[k] = os.environ[k]
        if os.environ.get("CCT_FALLBACK_TEST_PATH_TOOLS") == "1":
            e["PATH"] = os.environ.get("PATH", e["PATH"])
        return e

    def call(self, *args: str, timeout: int = 20) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.fb_script), *args], env=self.env(), capture_output=True,
                              text=True, timeout=timeout, stdin=subprocess.DEVNULL)

    def _signature(self) -> tuple:
        sig = []
        for p in (self.env_file, self.fb_dir / "proxy", self.fb_dir / "order", self.fb_dir / "blocked",
                  self.devices_file):
            try:
                st = p.stat()
                sig.append((st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                sig.append(None)
        return tuple(sig)

    def _content_differs(self, snap: dict) -> bool:
        with self.state.lock:
            if str(snap.get("epoch")) != self.state.epoch or snap.get("version") != self.state.version:
                return False
        norm = State.normalize(snap)
        return norm is not None and norm != self.state.content()

    def refresh(self, force: bool = False, _retry: bool = False) -> bool:
        with self.refresh_lock:
            sig = self._signature()
            if not force and sig == self._sig:
                return False
            try:
                r = self.call("proxy-snapshot")
            except (OSError, subprocess.SubprocessError) as e:
                eprint("스냅샷 실패:", type(e).__name__)
                return False
            if r.returncode != 0:
                eprint("스냅샷 실패: rc", r.returncode, (r.stderr or "").strip()[:200])
                return False
            try:
                snap = json.loads(r.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                eprint("스냅샷 JSON 오류")
                return False
            # 부르기 전의 서명을 남긴다. 부른 뒤에 다시 찍으면 스냅샷을 읽은 뒤에 쓴 전환을 본 것으로 쳐서 다음 변경이
            # 있을 때까지 놓친다. 스냅샷 자신이 파일을 만들었으면 다음 감시에서 한 번 더 부르고 멎는다.
            self._sig = sig
            was = self.state.label or "-"
            changed = self.state.apply(snap)
            if not changed and not _retry and self._content_differs(snap):
                # cct 밖에서 지갑을 고쳐 version 은 그대로인데 내용이 다르다 - version 을 올리고 다시 읽는다.
                try:
                    self.call("proxy-bump")
                except (OSError, subprocess.SubprocessError):
                    return False
                self._sig = None
                self.refresh_lock.release()
                try:
                    return self.refresh(force=True, _retry=True)
                finally:
                    self.refresh_lock.acquire()
            if changed:
                eprint(f"상태 v{self.state.version} {was} -> {self.state.label or '-'} ({self.state.reason})")
            return changed

    def watch(self) -> None:
        while True:
            try:
                self.refresh()
            except Exception as e:  # 감시 루프는 죽지 않는다
                eprint("감시 오류:", type(e).__name__)
            time.sleep(WATCH_SEC)

    def device_ok(self, device: str, key: str) -> bool:
        if not DEVICE_RE.match(device or "") or not key:
            return False
        h = sha256_hex(key)
        try:
            lines = self.devices_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False
        ok = False
        for line in lines:
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0] == device and hmac.compare_digest(parts[1], h):
                ok = True
        return ok

    def seen_peer(self, device: str, ip: str, epoch: str | None = None, version: int | None = None) -> None:
        with self.peers_lock:
            p = self.peers.setdefault(device, {})
            p["last_seen"] = now()
            if epoch is not None and version is not None and version >= 0:
                p["acked_epoch"] = epoch
                p["acked"] = version

    def peers_public(self) -> dict:
        with self.peers_lock:
            return {k: dict(v) for k, v in self.peers.items()}

    def pending(self, epoch: str, version: int) -> int:
        """지금 연결된 기기 가운데 이 version 을 아직 적용했다고 알리지 않은 수(전환 명령이 기다린다)."""
        t = now()
        with self.peers_lock:
            return sum(1 for p in self.peers.values() if t - p.get("last_seen", 0) <= PEER_LIVE_SEC
                       and (p.get("acked_epoch") != epoch or p.get("acked", -1) < version))

    def report_429(self, label: str, at: int, fp: str, v: int) -> None:
        if not LABEL_RE.match(label) or not FP_RE.match(fp or ""):
            return
        try:
            r = self.call("proxy-429", label, str(at), fp, str(max(v, 0)), timeout=30)
            if r.returncode != 0:
                eprint("proxy-429 rc", r.returncode)
        except (OSError, subprocess.SubprocessError) as e:
            eprint("proxy-429 실패:", type(e).__name__)
        self.refresh(force=True)


# ── 원격 (마스터 구독) ─────────────────────────────────────────────────
class Remote:
    def __init__(self, cfg: dict, state: State):
        self.cfg = cfg
        self.state = state
        self.base = str(cfg["master"]).rstrip("/")
        self.device = cfg["device"]
        self.key = cfg.get("device_key") or ""
        self.logbuf: collections.deque = collections.deque(maxlen=2000)
        self.log_lock = threading.Lock()
        self.log_dropped = 0                 # 버퍼가 차서 왼쪽에서 밀려난 줄 수(전송 중인 batch 를 깎는다)
        self.reports: collections.deque = collections.deque(maxlen=200)
        self.wake = threading.Event()

    def _req(self, method: str, path: str, body: dict | None = None, timeout: float = 10) -> tuple[int, Any]:
        u = urllib.parse.urlsplit(self.base)
        cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        conn = cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=timeout)
        try:
            data = json.dumps(body).encode() if body is not None else None
            hdrs = {"X-CCT-Device": self.device, "X-CCT-Key": self.key, "Accept": "application/json"}
            if data is not None:
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=data, headers=hdrs)
            r = conn.getresponse()
            raw = r.read()
            try:
                payload = json.loads(raw) if raw else None
            except ValueError:
                payload = None
            return r.status, payload
        finally:
            conn.close()

    def poll_loop(self) -> None:
        backoff = 1.0
        first = True
        while True:
            epoch, after = (self.state.epoch, self.state.version)
            if first:
                after = -1
            q = urllib.parse.urlencode({"epoch": epoch or "-", "after": after, "wait": 0 if first else POLL_WAIT})
            try:
                status, payload = self._req("GET", "/_cct/master/state?" + q, timeout=POLL_WAIT + 15)
            except (OSError, http.client.HTTPException) as e:
                if self.state.master_status != "offline":
                    eprint("마스터 연결 끊김:", type(e).__name__)
                self.state.master_status = "offline"
                first = True
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if status == 401:
                if self.state.master_status != "unauthorized":
                    eprint("마스터가 기기 키를 거부했습니다(401). 마지막 상태를 유지합니다.")
                self.state.master_status = "unauthorized"
                first = True
                time.sleep(60)
                continue
            if status != 200 or not isinstance(payload, dict):
                self.state.master_status = "offline"
                first = True
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            backoff = 1.0
            if self.state.master_status != "connected":
                eprint("마스터 연결 완료")
            self.state.master_status = "connected"
            first = False
            if not payload.get("unchanged"):
                was = self.state.label or "-"
                if self.state.apply(payload):
                    eprint(f"상태 v{self.state.version} {was} -> {self.state.label or '-'} ({self.state.reason})")
                elif not (str(payload.get("epoch")) == self.state.epoch and isinstance(payload.get("version"), int)
                          and self.state.version >= 0 and payload["version"] <= self.state.version):
                    # 적용할 수 없는 스냅샷(형식 오류 등) - 바로 다시 묻지 않고 쉰다(마스터 폭주 방지).
                    # 이미 가진 version 의 재접속 응답은 정상이다 - 그대로 롱폴로 돌아가 적용 확인을 보낸다.
                    first = True
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30)

    def ship_loop(self) -> None:
        while True:
            self.wake.wait(5)
            self.wake.clear()
            if self.state.master_status != "connected":
                continue
            while self.reports:
                rep = self.reports[0]
                try:
                    st, _ = self._req("POST", "/_cct/master/report", rep)
                except (OSError, http.client.HTTPException):
                    break
                self.reports.popleft()
                if st != 200:
                    eprint("막힘 보고 거부:", st)
            while self.logbuf:
                with self.log_lock:
                    batch = [self.logbuf[i] for i in range(min(200, len(self.logbuf)))]
                    dropped0 = self.log_dropped
                try:
                    st, _ = self._req("POST", "/_cct/master/log", {"batch": self._batch_id(batch), "lines": batch})
                except (OSError, http.client.HTTPException):
                    break
                if st != 200:
                    break                    # 200 을 받기 전에는 버퍼에서 지우지 않는다(다음 주기에 다시)
                with self.log_lock:
                    # 전송 중 넘침으로 이미 밀려난 batch 줄만큼 덜 지운다(뒤에 들어온 안 보낸 줄을 지키기 위해).
                    n = max(0, len(batch) - (self.log_dropped - dropped0))
                    for _ in range(n):
                        if self.logbuf:
                            self.logbuf.popleft()

    def report_429(self, label: str, at: int, fp: str, v: int) -> None:
        self.reports.append({"label": label, "status": 429, "at": at, "fp": fp, "v": v})
        self.wake.set()

    @staticmethod
    def _batch_id(batch: list) -> str:
        return hashlib.sha256(json.dumps(batch, sort_keys=True).encode()).hexdigest()[:24]

    def ship_log(self, line: dict) -> None:
        with self.log_lock:
            if len(self.logbuf) == self.logbuf.maxlen:
                self.log_dropped += 1
            self.logbuf.append(line)


# ── 응답 분석(usage·사용률) ───────────────────────────────────────────
def client_kind(headers: Any) -> str | None:
    """요청 헤더 -> 클라이언트 종류(대시보드 "어디서"의 도구 구분). UA 원문·버전은 남기지 않는다.
    세션 ID 는 따로 남긴다(session_id - 대화 기록이 없는 호출을 부른 세션까지 잇기 위해, 2026-12-29 결정).

    2026-12-08 실측: Claude Code 는 `claude-cli/<ver> (external, <entrypoint>[, ...])` 와 x-claude-code-session-id 를
    보낸다(entrypoint: cli, sdk-cli = `claude -p`, orca, sdk-py ...). gjc 는 같은 UA 를 흉내 내되 세션 헤더가 없다 -
    그런 도구는 cc-compat 하나로 묶고 더 나누지 않는다(Aside 헤더는 실측하지 않았다). 그 밖은 UA 첫 제품 이름만.
    """
    get = headers.get
    ua = (get("User-Agent") or get("user-agent") or "").strip()
    if not ua:
        return None
    if ua.startswith("claude-cli/"):
        has_sid = bool(get("x-claude-code-session-id") or get("X-Claude-Code-Session-Id"))
        m = CC_UA_RE.match(ua)
        return "cc:" + m.group(1) if (m and has_sid) else "cc-compat"
    name = re.sub(r"[^a-z0-9._-]", "", ua.split()[0].split("/")[0].lower())[:24]
    return name or None


def session_id(headers: Any) -> str | None:
    """Claude Code 가 보낸 세션 ID(UUID 모양일 때만)."""
    sid = (headers.get("x-claude-code-session-id") or headers.get("X-Claude-Code-Session-Id") or "").strip().lower()
    return sid if SID_RE.match(sid) else None


def split_parent(path: str) -> tuple[str, str | None]:
    """/_cct/from/<세션ID>/<나머지> -> (/<나머지>, 세션ID). 모양이 어긋나면 그대로 돌려준다(404 가 된다)."""
    if not path.startswith(FROM_PREFIX):
        return path, None
    sid, sep, rest = path[len(FROM_PREFIX):].partition("/")
    return ("/" + rest, sid) if sep and SID_RE.match(sid) else (path, None)


def ratelimit_fields(headers: http.client.HTTPMessage) -> dict:
    out: dict = {}
    for w in ("5h", "7d"):
        u = headers.get(f"anthropic-ratelimit-unified-{w}-utilization")
        s = headers.get(f"anthropic-ratelimit-unified-{w}-status")
        r = headers.get(f"anthropic-ratelimit-unified-{w}-reset")
        try:
            if u is not None:
                out[f"u{w}"] = float(u)
        except ValueError:
            pass
        if s and re.match(r"^[a-z_]{1,20}$", s):
            out[f"s{w}"] = s
        if r and r.isdigit():
            out[f"r{w}"] = int(r)
    return out


def quota_rejected(headers: http.client.HTTPMessage) -> bool:
    """계정 쿼타 소진 429 인가. unified 상태가 rejected 인 창이 있을 때만 그렇다.

    쿼타 헤더가 없는 429(예: Claude Code 신원 없는 OAuth 요청을 upstream 이 rate_limit_error 로 거부)는
    계정 문제가 아니다 - 막고 넘기면 요청 하나가 모든 계정을 차례로 막고 전역 계정을 옮긴다(2026-12-07 실측)."""
    for k, v in headers.items():
        k = k.lower()
        if k.startswith("anthropic-ratelimit-unified") and k.endswith("status") and v.strip() == "rejected":
            return True
    return False


def block_until(headers: http.client.HTTPMessage) -> int:
    """429 응답 헤더로 막힘 해제 시각: 거부(rejected) 창 reset 중 늦은 값 → 통합 reset → retry-after → 지금+30분."""
    t = now()
    best = 0
    for w in ("5h", "7d", "7d_oi", "7d_opus", "7d_sonnet"):
        if headers.get(f"anthropic-ratelimit-unified-{w}-status") == "rejected":
            r = headers.get(f"anthropic-ratelimit-unified-{w}-reset") or ""
            if r.isdigit():
                best = max(best, int(r))
    if not best:
        r = headers.get("anthropic-ratelimit-unified-reset") or ""
        if r.isdigit():
            best = int(r)
    if not best:
        ra = headers.get("retry-after") or ""
        if ra.isdigit():
            best = t + int(ra)
    return best if best > t else t + BLOCK_DEFAULT


def accepts_gzip(value: str) -> bool:
    """Accept-Encoding 에 q>0 인 gzip(또는 *)이 있는가."""
    for part in value.split(","):
        bits = [b.strip() for b in part.split(";")]
        name = bits[0].lower()
        if name not in ("gzip", "*"):
            continue
        q = 1.0
        for b in bits[1:]:
            if b.lower().startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        if q > 0:
            return True
    return False


class UsageScanner:
    """응답 본문을 그대로 흘려보내면서 usage 만 뽑는다. gzip 이면 사본을 풀어 읽는다(본문은 저장하지 않음).

    SSE: message_start 의 message.usage(입력·캐시), message_delta 의 usage(출력 누적값 - 마지막 값으로 덮어씀).
    JSON: 끝에서 최상위 usage.
    """

    def __init__(self, ctype: str, encoding: str):
        self.kind = "sse" if "text/event-stream" in ctype else ("json" if "json" in ctype else "")
        self.dec = None
        if encoding == "gzip":
            self.dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self.dec = zlib.decompressobj()
        elif encoding:
            self.kind = ""  # br·zstd 등은 읽지 않는다(upstream 에 gzip 만 요청하므로 오지 않아야 한다)
        self.buf = b""
        self.json_parts: list[bytes] = []
        self.json_size = 0
        self.usage: dict = {}
        self.error = ""                        # 본문의 error.type(예: overloaded_error). 메시지는 읽지 않는다
        self.broken = False

    def _take(self, u: Any) -> None:
        if not isinstance(u, dict):
            return
        for src, dst in (("input_tokens", "in"), ("output_tokens", "out"),
                         ("cache_read_input_tokens", "cr"), ("cache_creation_input_tokens", "cw")):
            v = u.get(src)
            if isinstance(v, int) and not isinstance(v, bool):
                self.usage[dst] = v
        # 캐시 쓰기는 5분(1.25배)과 1시간(2배)의 단가가 다르다 - 합(cw)만 남기면 금액을 적게 센다.
        split = u.get("cache_creation")
        v = split.get("ephemeral_1h_input_tokens") if isinstance(split, dict) else None
        if isinstance(v, int) and not isinstance(v, bool):
            self.usage["cw1h"] = v

    def _take_error(self, obj: Any) -> None:
        e = obj.get("error") if isinstance(obj, dict) else None
        t = e.get("type") if isinstance(e, dict) else None
        if isinstance(t, str) and ERR_RE.match(t):
            self.error = t

    def _plain(self, chunk: bytes) -> bytes:
        if self.dec is None or self.broken:
            return b"" if self.broken else chunk
        try:
            return self.dec.decompress(chunk, 8 << 20)
        except zlib.error:
            self.broken = True
            return b""

    def feed(self, chunk: bytes) -> None:
        if not self.kind:
            return
        data = self._plain(chunk)
        if self.kind == "sse":
            self.buf += data
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                if line.startswith(b"data:") and b'"error"' in line[:40]:     # 200 으로 시작한 뒤 중간에 온 오류
                    try:
                        self._take_error(json.loads(line[5:].strip()))
                    except ValueError:
                        pass
                elif line.startswith(b"data:") and b'"usage"' in line:
                    try:
                        obj = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("type") == "message_start":
                        self._take((obj.get("message") or {}).get("usage"))
                    elif obj.get("type") == "message_delta":
                        self._take(obj.get("usage"))
            if len(self.buf) > 1 << 20:
                self.buf = b""
        elif self.json_size < 4 << 20:
            self.json_parts.append(data)
            self.json_size += len(data)

    def finish(self) -> dict:
        if self.kind == "json" and self.json_parts and self.json_size < 4 << 20:
            try:
                obj = json.loads(b"".join(self.json_parts))
                if isinstance(obj, dict):
                    self._take(obj.get("usage"))
                    self._take_error(obj)
            except ValueError:
                pass
        return self.usage


# ── 로컬 프록시 핸들러 ────────────────────────────────────────────────
class Proxy:
    def __init__(self, cfg: dict, state: State, log: RequestLog, master: Master | None, remote: Remote | None):
        self.cfg = cfg
        self.state = state
        self.log = log
        self.master = master
        self.remote = remote
        u = urllib.parse.urlsplit(cfg["upstream"])
        self.up_scheme = u.scheme or "https"
        self.up_host = u.hostname or "api.anthropic.com"
        self.up_port = u.port or (443 if self.up_scheme == "https" else 80)
        self.up_hostheader = self.up_host if u.port is None else f"{self.up_host}:{u.port}"
        self.ssl_ctx = ssl.create_default_context()
        self.count_lock = threading.Lock()
        self.inflight = 0
        self.draining = False
        self.started = now()

    def enter(self) -> None:
        with self.count_lock:
            self.inflight += 1

    def leave(self) -> None:
        with self.count_lock:
            self.inflight -= 1

    def connect(self) -> http.client.HTTPConnection:
        if self.up_scheme == "https":
            return http.client.HTTPSConnection(self.up_host, self.up_port, timeout=600, context=self.ssl_ctx)
        return http.client.HTTPConnection(self.up_host, self.up_port, timeout=600)

    def report_429(self, label: str, fp: str, v: int) -> None:
        if self.master is not None:
            threading.Thread(target=self.master.report_429, args=(label, now(), fp, v), daemon=True).start()
        elif self.remote is not None:
            self.remote.report_429(label, now(), fp, v)

    def record(self, line: dict) -> None:
        self.log.write(line)
        if self.remote is not None:
            self.remote.ship_log(line)

    def health(self) -> dict:
        pub = self.state.public()
        pending = self.master.pending(pub["epoch"], pub["version"]) if self.master is not None else 0
        return {"ok": self.state.ok(), "label": pub["label"], "master_label": pub["master_label"],
                "epoch": pub["epoch"], "version": pub["version"], "pending": pending, "device": self.cfg["device"],
                "master": "local" if self.master is not None else self.state.master_status,
                "since": self.state.since, "reason": pub["reason"], "pid": os.getpid(), "v": VERSION,
                "caps": CAPS, "build": BUILD, "started": self.started, "inflight": self.inflight}


def make_handler(px: Proxy):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "cct-proxy"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # 기본 접근 로그 끔(경로에 비밀 없음이지만 소음)
            pass

        def _json(self, code: int, obj: Any, extra: dict | None = None) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self._last_response()
            self.end_headers()
            self.wfile.write(data)

        def _last_response(self) -> None:
            """내려가는 중이면 이 연결의 다음 요청이 새 프로세스로 가게 한다."""
            if px.draining:
                self.send_header("Connection", "close")
                self.close_connection = True

        def _err(self, code: int, etype: str, msg: str) -> None:
            self._json(code, {"type": "error", "error": {"type": etype, "message": "cct-proxy: " + msg}})

        def _read_exact(self, n: int, end: float) -> bytes | None:
            """n 바이트. 그 전에 끊기면 None. 조금씩 계속 보내는 클라이언트도 end 에서 끝난다."""
            parts, left = [], n
            while left > 0:
                chunk = self.rfile.read1(min(left, 1 << 20))
                if not chunk:
                    return None
                if time.monotonic() > end:
                    raise TimeoutError("본문 읽기 시간 초과")
                parts.append(chunk)
                left -= len(chunk)
            return b"".join(parts)

        def _read_line(self, end: float) -> bytes | None:
            """chunked 의 짧은 줄 하나. 끝나기 전에 끊기거나 너무 길면 None."""
            line = b""
            while not line.endswith(b"\n"):
                c = self.rfile.read(1)
                if not c or len(line) >= 8192:
                    return None
                if time.monotonic() > end:
                    raise TimeoutError("본문 읽기 시간 초과")
                line += c
            return line

        def _read_body(self) -> bytes | None:
            """요청 본문. 보내다 끊긴 본문은 None - upstream 에 보내지 않는다."""
            end = time.monotonic() + BODY_DEADLINE
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                parts = []
                while True:
                    line = self._read_line(end)
                    if line is None:
                        return None
                    try:
                        n = int(line.split(b";", 1)[0].strip(), 16)
                    except ValueError:
                        return None
                    if n == 0:
                        while True:
                            t = self._read_line(end)
                            if t is None:       # 끝맺음 빈 줄 전에 끊겼다
                                return None
                            if t in (b"\r\n", b"\n"):
                                break
                        break
                    part = self._read_exact(n, end)
                    if part is None:
                        return None
                    parts.append(part)
                    if self._read_line(end) not in (b"\r\n", b"\n"):
                        return None
                return b"".join(parts)
            n = int(self.headers.get("Content-Length") or 0)
            return self._read_exact(n, end)

        def _cred(self) -> str | None:
            """자격 증명 하나. Bearer 와 x-api-key 가 둘 다 있고 값이 다르면 None(모호함)."""
            a = self.headers.get("Authorization") or ""
            bearer = a[7:].strip() if a[:7].lower() == "bearer " else ""
            xkey = (self.headers.get("x-api-key") or "").strip()
            if bearer and xkey and not hmac.compare_digest(bearer, xkey):
                return None
            return bearer or xkey

        def _loopback(self) -> bool:
            return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def do_GET(self) -> None:
            self._any()

        def do_POST(self) -> None:
            self._any()

        def do_PUT(self) -> None:
            self._any()

        def do_DELETE(self) -> None:
            self._any()

        def do_PATCH(self) -> None:
            self._any()

        def do_HEAD(self) -> None:
            self._any()

        def _any(self) -> None:
            path, self.parent = split_parent(self.path)
            if path.startswith("/_cct/") and not path.startswith("/_cct/pass/"):
                return self._internal(path)
            px.enter()
            try:
                self._receive(path)
            finally:
                px.leave()

        def _receive(self, path: str) -> None:
            self.connection.settimeout(BODY_TIMEOUT)
            try:
                body = self._read_body()
            except (OSError, ValueError):   # 시간 초과·끊김·깨진 길이
                body = None
            self.connection.settimeout(WRITE_TIMEOUT)
            try:
                self._handle(path, body)
            except OSError:                 # 응답을 받을 클라이언트가 이미 없다
                self.close_connection = True
            finally:
                try:
                    self.connection.settimeout(None)
                except OSError:
                    pass

        def _handle(self, path: str, body: bytes | None) -> None:
            if body is None:
                self.close_connection = True
                return self._err(400, "invalid_request_error", "요청 본문 읽기 실패")
            mode = "swap"
            up_path = path
            if path.startswith("/_cct/pass/"):
                mode = "pass"
                up_path = path[len("/_cct/pass"):]
            cred = self._cred()
            if cred is None:
                return self._err(400, "invalid_request_error", "Authorization과 x-api-key 값이 서로 다릅니다.")
            if cred.startswith("sk-ant-api"):
                mode = "passthrough"  # API 키는 그 키 주인의 과금이다 - 바꾸지 않고 넘긴다
            elif mode == "pass":
                if not px.state.is_wallet_token(cred):
                    return self._err(401, "authentication_error", "지갑에 없는 자격 증명")
            elif not px.state.accepts(cred):
                return self._err(401, "authentication_error", "지갑에 없는 자격 증명")
            self._forward(mode, up_path, body, cred)

        def _internal(self, path: str) -> None:
            u = urllib.parse.urlsplit(path)
            if u.path == "/_cct/healthz" and self.command in ("GET", "HEAD"):
                return self._json(200, px.health())
            if u.path == "/_cct/status" and self.command == "GET":
                if not self._loopback():
                    return self._err(403, "permission_error", "루프백 접근만 허용합니다.")
                h = px.health()
                if px.master is not None:
                    h["peers"] = px.master.peers_public()
                    with px.state.lock:
                        h["order"] = list(px.state.order)
                        h["blocked"] = dict(px.state.blocked)
                with px.state.lock:
                    h["local_blocked"] = dict(px.state.local_blocked)
                return self._json(200, h)
            return self._err(404, "not_found_error", "없는 경로")

        def _upstream_headers(self, mode: str, tok: str | None, body: bytes) -> dict:
            conn_named = {x.strip().lower() for x in (self.headers.get("Connection") or "").split(",") if x.strip()}
            hdrs: dict[str, str] = {}
            for k, v in self.headers.items():
                lk = k.lower()
                if lk in HOP or lk in conn_named or lk in ("content-length", "accept-encoding"):
                    continue
                if mode == "swap" and lk in ("authorization", "x-api-key"):
                    continue
                hdrs[k] = v
            hdrs["Host"] = px.up_hostheader
            # usage 를 읽을 수 있게 gzip 만 받는다(Claude Code 는 br·zstd 도 보낸다 - 2026-12-07 실측).
            # 클라이언트가 gzip 을 허용하지 않았으면 압축 없이 받는다.
            hdrs["Accept-Encoding"] = "gzip" if accepts_gzip(self.headers.get("Accept-Encoding") or "") else "identity"
            if body or self.command in ("POST", "PUT", "PATCH"):
                hdrs["Content-Length"] = str(len(body))
            if mode == "swap" and tok:
                hdrs = {k: v for k, v in hdrs.items() if k.lower() != "authorization"}
                hdrs["Authorization"] = "Bearer " + tok
                beta_key = next((k for k in hdrs if k.lower() == "anthropic-beta"), None)
                if beta_key is None:
                    hdrs["anthropic-beta"] = OAUTH_BETA
                elif OAUTH_BETA not in [x.strip() for x in hdrs[beta_key].split(",")]:
                    hdrs[beta_key] = hdrs[beta_key] + "," + OAUTH_BETA
            return hdrs

        def _forward(self, mode: str, up_path: str, body: bytes, cred: str) -> None:
            t0 = time.monotonic()
            model = ""
            if body[:1] == b"{":
                try:
                    m = json.loads(body).get("model")
                    if isinstance(m, str) and MODEL_RE.match(m):
                        model = m
                except (ValueError, AttributeError):
                    pass
            tried: set[str] = set()
            retry_from = ""
            if mode == "swap":
                label, tok, pick_v = px.state.current_v()
                if not tok:
                    return self._err(503, "api_error", "쓸 계정 토큰이 없습니다. 마스터 상태를 아직 받지 못했습니다.")
            else:
                label = px.state.label_of_token(cred) or ""
                tok, pick_v = None, -1
            while True:
                conn = px.connect()
                try:
                    conn.putrequest(self.command, up_path, skip_host=True, skip_accept_encoding=True)
                    for hk, hv in self._upstream_headers(mode, tok, body).items():
                        conn.putheader(hk, hv)
                    conn.endheaders(body if body else None)
                    resp = conn.getresponse()
                except (OSError, http.client.HTTPException) as e:
                    conn.close()
                    kind = type(e).__name__
                    eprint(f"upstream 연결 실패: {kind} label={label or '-'} model={model or '-'} "
                           f"{int((time.monotonic() - t0) * 1000)}ms")
                    self._log(label, tok or (cred if mode == "pass" else None), up_path, model, None, t0, {},
                              retry_from, mode, "connect:" + kind)
                    return self._err(502, "api_error", "upstream 연결 실패")
                if resp.status == 429 and mode == "swap" and tok and quota_rejected(resp.headers):
                    cut429 = ""
                    try:
                        raw429 = resp.read()
                    except (OSError, http.client.HTTPException) as e:      # 한도 판단은 헤더로 끝났다 - 본문은 없어도 된다
                        raw429, cut429 = b"", "upstream_closed:" + type(e).__name__
                    conn.close()
                    until = block_until(resp.headers)
                    fp = fp12(tok)
                    px.state.mark_blocked(label, fp, until)
                    px.report_429(label, fp, pick_v)
                    tried.add(label)
                    eprint(f"429 label={label} until={until}")
                    nxt = px.state.after_429(label, tried)
                    if nxt:
                        retry_from = retry_from or label
                        label, tok, pick_v = nxt
                        continue
                    # 쓸 계정이 없다 - 마지막 429 를 그대로 돌려준다.
                    if cut429:
                        cut = cut429
                        try:
                            self._err(429, "rate_limit_error", "한도 도달")
                        except OSError:                    # 받는 쪽도 끊었다 - upstream 이 끊은 사실은 적는다
                            self.close_connection = True
                    else:
                        cut = self._relay_buffered(resp, raw429)
                    self._log(label, tok, up_path, model, resp, t0, {}, retry_from, mode, cut or "rate_limit_error")
                    return
                try:
                    usage, err = self._relay_stream(resp)
                finally:
                    conn.close()
                if resp.status == 401 and mode == "swap":
                    eprint(f"upstream 401 label={label} - 자동 전환 생략")
                self._log(label, tok or (cred if mode == "pass" else None), up_path, model, resp, t0, usage, retry_from, mode, err)
                return

        def _resp_headers(self, resp: http.client.HTTPResponse, length: int | None) -> None:
            self.send_response_only(resp.status, resp.reason)
            named = {x.strip().lower() for x in (resp.getheader("Connection") or "").split(",") if x.strip()}
            for k, v in resp.getheaders():
                if k.lower() in HOP or k.lower() in named or k.lower() == "content-length":
                    continue
                self.send_header(k, v)
            if length is not None:
                self.send_header("Content-Length", str(length))
            else:
                self.send_header("Transfer-Encoding", "chunked")
            self._last_response()
            self.end_headers()

        def _relay_buffered(self, resp: http.client.HTTPResponse, raw: bytes) -> str:
            try:
                self._resp_headers(resp, len(raw))
                if self.command != "HEAD":
                    self.wfile.write(raw)
                self.wfile.flush()
            except OSError:
                self.close_connection = True
                return "client_closed"
            return ""

        def _relay_stream(self, resp: http.client.HTTPResponse) -> tuple[dict, str]:
            """(usage, 오류 종류). 종류: 본문의 error.type, client_closed(받는 쪽이 끊음), upstream_closed:<예외>."""
            ctype = (resp.getheader("Content-Type") or "").lower()
            enc = (resp.getheader("Content-Encoding") or "").lower().strip()
            scan = UsageScanner(ctype, enc)
            clen = resp.getheader("Content-Length")
            chunked = (resp.getheader("Transfer-Encoding") or "").lower().find("chunked") >= 0
            length = int(clen) if (clen and clen.isdigit() and not chunked) else None
            got = 0
            err = "client_closed"                    # 아래에서 읽는 동안만 upstream 쪽 실패로 바꾼다
            try:
                if self.command == "HEAD" or resp.status in (204, 304):
                    self._resp_headers(resp, length if length is not None else 0)
                    self.wfile.flush()
                    return {}, ""
                self._resp_headers(resp, length)
                while True:
                    err = "upstream_closed"
                    chunk = resp.read1(65536)
                    err = "client_closed"
                    if not chunk:
                        if length is not None and got < length:    # read1 은 덜 온 채 닫혀도 예외를 내지 않는다
                            err = "upstream_closed"
                            raise http.client.IncompleteRead(b"", length - got)
                        break
                    got += len(chunk)
                    scan.feed(chunk)
                    if length is not None:
                        self.wfile.write(chunk)
                    else:
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                if length is None:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                err = ""
            except (OSError, http.client.HTTPException) as e:
                self.close_connection = True
                if err == "upstream_closed":
                    err += ":" + type(e).__name__
                else:
                    self._scan_paid_input(resp, scan)
            usage = scan.finish()
            return usage, err or scan.error

        def _scan_paid_input(self, resp: http.client.HTTPResponse, scan: UsageScanner) -> None:
            """클라이언트가 첫 이벤트 전에 끊었어도 upstream 은 입력(캐시 쓰기 포함)을 이미 처리했다. 그 양이 실린
            첫 이벤트까지만 읽어 기록에 남긴다. 그 뒤에는 바로 닫아 출력을 더 쓰지 않는다. 비스트림 응답은 헤더가
            왔을 때 생성이 이미 끝났으므로 남은 본문을 끝까지 읽는다."""
            if not scan.kind or scan.usage:
                return
            end = time.monotonic() + PAID_SCAN_SEC
            try:
                sock = getattr(getattr(resp.fp, "raw", None), "_sock", None)
                if sock is None:
                    return
                while not scan.usage and time.monotonic() < end:
                    sock.settimeout(max(0.05, end - time.monotonic()))
                    chunk = resp.read1(65536)
                    if not chunk:
                        return
                    scan.feed(chunk)
            except (OSError, ValueError, http.client.HTTPException):
                pass

        def _log(self, label: str, tok: str | None, path: str, model: str, resp: http.client.HTTPResponse | None,
                 t0: float, usage: dict, retry_from: str, mode: str, err: str = "") -> None:
            if not label or mode == "passthrough":
                return
            line: dict = {"ts": now(), "label": label, "device": px.cfg["device"], "status": resp.status if resp is not None else 502,
                          "dur_ms": int((time.monotonic() - t0) * 1000), "mode": mode}
            p = urllib.parse.urlsplit(path).path
            if PATH_RE.match(p):
                line["path"] = p
            rid = (resp.getheader("request-id") or "") if resp is not None else ""
            if RID_RE.match(rid):
                line["rid"] = rid
            if tok:
                line["fp"] = fp12(tok)
            if model:
                line["model"] = model
            line.update(usage)
            if resp is not None:
                line.update(ratelimit_fields(resp.headers))
            if ERR_RE.match(err):
                line["err"] = err
            if retry_from:
                line["retry_from"] = retry_from
            client = client_kind(self.headers)
            if client and CLIENT_RE.match(client):
                line["client"] = client
            sid = session_id(self.headers)
            if sid:
                line["sid"] = sid
            if self.parent and self.parent != sid:
                line["parent"] = self.parent
            px.record(line)

    return H


def make_master_handler(master: Master, state: State, log: RequestLog):
    class M(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60                       # 기기 프록시는 요청마다 새로 연결한다 - 멈춘 연결을 붙들지 않는다
        server_version = "cct-proxy-master"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _json(self, code: int, obj: Any) -> None:
            data = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _auth(self) -> str | None:
            dev = self.headers.get("X-CCT-Device") or ""
            key = self.headers.get("X-CCT-Key") or ""
            if not DEVICE_RE.match(dev):
                self._json(400, {"error": "bad device"})
                return None
            if not master.device_ok(dev, key):
                self._json(401, {"error": "unauthorized"})
                return None
            return dev

        def do_GET(self) -> None:
            u = urllib.parse.urlsplit(self.path)
            if u.path != "/_cct/master/state":
                return self._json(404, {"error": "not found"})
            dev = self._auth()
            if dev is None:
                return
            q = urllib.parse.parse_qs(u.query)
            epoch = (q.get("epoch") or ["-"])[0]
            try:
                after = int((q.get("after") or ["-1"])[0])
                wait = max(0, min(POLL_WAIT, int((q.get("wait") or ["0"])[0])))
            except ValueError:
                return self._json(400, {"error": "bad query"})
            with state.lock:
                ready = bool(state.epoch) and state.version >= 0
            if not ready:
                # 마스터가 아직 유효한 상태를 못 읽었다 - 적용할 수 없는 스냅샷을 주지 않는다(원격은 백오프).
                return self._json(503, {"error": "master state not ready"})
            if after >= 0:
                # 이 요청의 after 는 기기가 이미 적용한 version 이다 - 긴 대기 전에 적용 확인을 남긴다.
                master.seen_peer(dev, self.client_address[0], epoch, after)
            if wait:
                state.wait_change(epoch, after, wait)
            with state.lock:
                same = state.epoch == epoch and state.version <= after
            if same:
                master.seen_peer(dev, self.client_address[0], epoch, after)
                return self._json(200, {"epoch": state.epoch, "version": state.version, "unchanged": True})
            snap = state.snapshot_for_wire()
            # 적용 확인은 다음 요청의 after 로 받는다(after=-1 재접속 응답을 적용됨으로 치지 않는다)
            master.seen_peer(dev, self.client_address[0], epoch, after if after >= 0 else None)
            return self._json(200, snap)

        def _body(self) -> Any:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 2 << 20:
                return None
            try:
                return json.loads(self.rfile.read(n))
            except ValueError:
                return None

        def do_POST(self) -> None:
            u = urllib.parse.urlsplit(self.path)
            if u.path not in ("/_cct/master/report", "/_cct/master/log"):
                return self._json(404, {"error": "not found"})
            dev = self._auth()
            if dev is None:
                return
            body = self._body()
            if not isinstance(body, dict):
                return self._json(400, {"error": "bad body"})
            master.seen_peer(dev, "")
            if u.path == "/_cct/master/report":
                label, at, fp, v = body.get("label"), body.get("at"), body.get("fp"), body.get("v")
                if (body.get("status") != 429 or not isinstance(label, str) or not isinstance(at, int)
                        or not isinstance(fp, str) or not isinstance(v, int) or isinstance(v, bool)):
                    return self._json(400, {"error": "bad report"})
                eprint(f"막힘 보고 device={dev} label={label}")
                threading.Thread(target=master.report_429, args=(label, at, fp, v), daemon=True).start()
                return self._json(200, {"ok": True})
            lines = body.get("lines")
            batch = body.get("batch")
            if not isinstance(lines, list) or len(lines) > 200 or not isinstance(batch, str) or not RID_RE.match(batch):
                return self._json(400, {"error": "bad lines"})
            key = dev + ":" + batch
            with master.peers_lock:
                if key in master.batches:
                    return self._json(200, {"ok": True, "written": 0, "duplicate": True})
                master.batches[key] = 1
                while len(master.batches) > 1000:
                    master.batches.popitem(last=False)
            n = 0
            for raw in lines:
                c = RequestLog.clean(raw)
                if c is None:
                    continue
                c["device"] = dev
                log.write(c)
                n += 1
            return self._json(200, {"ok": True, "written": n})

    return M


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    allow_reuse_port = True              # 교대할 때 새 프로세스가 같은 포트를 먼저 연다(Windows 에는 없는 옵션이라 무시된다)
    request_queue_size = 64

    def handle_error(self, request: Any, client_address: Any) -> None:
        """기본 동작은 시각 없는 traceback 이다. 받는 쪽이 연결을 끊은 것은 오류가 아니다 - 요청 도중이었으면 요청
        로그에 err=client_closed 로 남고, 다음 요청을 기다리던 연결이면 남길 것이 없다. 그 밖은 진짜 결함이라 다 적는다."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            return
        eprint("핸들러 예외:", type(exc).__name__)
        traceback.print_exc(file=sys.stderr)

    def finish_backlog(self) -> None:
        """accept 를 멈춘 뒤 이미 줄 서 있던 연결을 마저 받는다(닫으면 RST 로 끊긴다)."""
        self.timeout = 0
        for _ in range(self.request_queue_size):
            if not select.select([self.socket], [], [], 0)[0]:
                break
            self.handle_request()

    def server_bind(self) -> None:
        # HTTPServer.server_bind 는 socket.getfqdn() 으로 역방향 DNS 를 조회한다 - DNS 가 느린 기기(CI macOS 러너 실측)에서
        # 수십 초 멈춰 healthz 가 늦게 뜬다. 루프백 주소만 쓰므로 이름 조회 없이 묶는다.
        import socketserver
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), int(port)


class Server6(Server):
    address_family = socket.AF_INET6


def run_file(cfg_path: Path) -> Path:
    """지금 서비스로 도는 프로세스의 pid 와 판. restart 가 새 프로세스가 떴는지 보는 데만 쓴다."""
    return Path(str(cfg_path) + ".run")


def serve(cfg: dict, cfg_path: Path, standby: bool = False) -> int:
    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        def on_term(signum: int, _frame: Any) -> None:
            if stop.is_set():
                os._exit(0)                  # 두 번째 신호는 기다리지 않는다
            stop.set()
        signal.signal(signal.SIGTERM, on_term)
        signal.signal(signal.SIGINT, on_term)
    log_path = cfg.get("log")
    log = RequestLog(expand(log_path) if log_path else None)
    is_master = cfg["master"] == "local"
    state = State(None if is_master else cfg.get("client_key"))
    master = remote = None
    if is_master:
        master = Master(cfg, state, log)
        master.refresh(force=True)
        threading.Thread(target=master.watch, daemon=True, name="watch").start()
    else:
        remote = Remote(cfg, state)
        threading.Thread(target=remote.poll_loop, daemon=True, name="poll").start()
        threading.Thread(target=remote.ship_loop, daemon=True, name="ship").start()
    before = read_run(cfg_path)

    def wait_ready() -> None:                         # 쓸 계정을 받을 때까지(원격은 마스터가 있어야 한다)
        while not state.ok() and not stop.wait(0.1):
            pass
    if not standby:
        # 교대 중이면 임시가 포트를 받고 있다. 계정을 받기 전에 끼어들면 임시가 처리할 요청에 503 을 낸다.
        temp = standby_pid(cfg_path)
        while temp and alive(temp) and not state.ok() and not stop.wait(0.1):
            pass
        if stop.is_set():
            return 0
    else:
        wait_ready()                                  # 계정 없이 포트를 열면 옛 프로세스가 처리할 요청을 나눠 받아 503 을 낸다
        if stop.is_set():
            return 1
    px = Proxy(cfg, state, log, master, remote)
    servers = []
    for addr in cfg["bind"]:
        cls = Server6 if ":" in addr else Server
        servers.append(cls((addr, int(cfg["port"])), make_handler(px)))
    if master is not None:
        servers.append(Server(("127.0.0.1", int(cfg["master_port"])), make_master_handler(master, state, log)))
    for s in servers:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    eprint(f"시작 pid={os.getpid()} build={BUILD}{' (교대용 임시)' if standby else ''} "
           f"device={cfg['device']} port={cfg['port']} master={'local' if is_master else cfg['master']}")
    wait_ready()                                      # 서비스도 쓸 계정을 받은 뒤에야 준비됐다고 적는다
    if standby and not stop.is_set():
        try:
            write_private(standby_file(cfg_path), str(os.getpid()))
            print("ready", flush=True)
        except OSError:                               # 부른 쪽이 먼저 죽었다
            stop.set()
    elif not stop.is_set():
        try:
            write_private(run_file(cfg_path), json.dumps({"pid": os.getpid(), "build": BUILD, "started": px.started}))
        except OSError as e:
            eprint("실행 표시 쓰기 실패:", type(e).__name__)
    t0 = time.monotonic()
    while not stop.wait(0.5 if standby else 1):
        # 임시는 스스로 물러난다 - restart 를 부른 쪽이 중간에 죽어도 옛 코드가 포트에 남지 않는다.
        if standby:
            run = read_run(cfg_path)
            if run and (run != before or time.monotonic() - t0 > DRAIN_MAX + 60) and alive(run["pid"]):
                break
    drain(px, servers)
    if standby and standby_pid(cfg_path, own=True) == os.getpid():
        standby_file(cfg_path).unlink(missing_ok=True)
    return 0


def standby_file(cfg_path: Path) -> Path:
    return Path(f"{cfg_path}.standby")


def standby_pid(cfg_path: Path, own: bool = False) -> int | None:
    """교대용 임시 프로세스의 pid. 없으면 None."""
    try:
        pid = int(standby_file(cfg_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return pid if own or real_pid(pid) else None


def read_run(cfg_path: Path) -> dict | None:
    try:
        run = json.loads(run_file(cfg_path).read_text(encoding="utf-8"))
        return run if real_pid(run["pid"]) and isinstance(run["build"], str) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def real_pid(pid: Any) -> bool:
    """신호를 보내도 되는 다른 프로세스 하나의 번호인가. 0 과 음수는 프로세스 묶음 전체를 뜻한다."""
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 1 and pid != os.getpid()


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def write_private(path: Path, text: str) -> None:
    tmp = Path(f"{path}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def drain(px: Proxy, servers: list[Server]) -> None:
    """새 연결을 그만 받고, 하던 요청이 끝날 때까지 기다린다. 이어서 0 이어야 끝낸다(살아 있던 연결로 막 온 요청)."""
    px.draining = True
    for s in servers:
        s.shutdown()
        s.finish_backlog()
        s.server_close()
    eprint(f"종료 요청 pid={os.getpid()} - 진행 중 {px.inflight}건 대기")
    t0, idle = time.monotonic(), 0
    while time.monotonic() - t0 < DRAIN_MAX:
        idle = idle + 1 if px.inflight == 0 else 0
        if idle >= 4:
            break
        time.sleep(0.2)
    eprint(f"종료 pid={os.getpid()} - {time.monotonic() - t0:.0f}초 대기, 끊긴 요청 {px.inflight}건")


def healthz(cfg: dict) -> dict | None:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(cfg["port"]), timeout=2)
        conn.request("GET", "/_cct/healthz")
        h = json.loads(conn.getresponse().read())
        return h if isinstance(h, dict) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None


def restart(args: argparse.Namespace) -> int:
    """임시 프로세스를 먼저 띄우고, 옛 프로세스가 하던 요청을 끝내면 서비스 관리자(launchd·systemd)가 새로 띄운다."""
    if os.name == "nt":
        print("restart 명령은 macOS, Linux 전용입니다.", file=sys.stderr)
        return 2
    import fcntl
    path = expand(args.config) if args.config else default_config_path()
    cfg = load_config(path)
    # 교대가 겹치면 두 번째 종료 신호가 기다리던 프로세스를 바로 죽인다 - 한 번에 하나만.
    lock = open(f"{path}.restart.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("❌ 이미 교대 중입니다.", file=sys.stderr)
        return 1
    old = healthz(cfg)
    if not old or not real_pid(old.get("pid")):
        print("❌ 실행 중인 프록시가 없습니다.", file=sys.stderr)
        return 1
    if "drain" not in (old.get("caps") or []):
        print("❌ 현재 실행 중인 버전은 진행 중인 요청을 마치고 종료하는 기능을 지원하지 않습니다. 다시 시작하면 진행 중인 요청이 끊깁니다.", file=sys.stderr)
        return 1
    run = read_run(path) or {}
    if (run.get("pid"), run.get("started")) != (old["pid"], old.get("started")):
        print("❌ 응답한 프로세스가 프록시 서비스가 아닙니다. 앞선 교대가 아직 끝나지 않았거나 준비 전일 수 있습니다. 잠시 뒤 다시 시도하세요.", file=sys.stderr)
        return 1
    log = expand("~/Library/Logs/cct-proxy.log")      # 맥의 서비스 로그. 없으면(리눅스) 설정 옆에 따로 남긴다
    if not log.exists():
        log = Path(f"{path}.standby.log")
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as err:
        temp = subprocess.Popen([sys.executable, os.path.abspath(__file__), "serve", "--standby", "--config", str(path)],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, start_new_session=True)
    assert temp.stdout is not None
    ready = False
    try:
        ready = bool(select.select([temp.stdout], [], [], 30)[0]) and temp.stdout.readline().strip() == b"ready"
    finally:
        if not ready:                     # 기다리다 Ctrl-C 를 받아도 임시를 남기지 않는다
            temp.kill()
    if not ready:
        print(f"❌ 임시 프로세스가 준비되지 않았습니다. 기존 프로세스는 그대로 둡니다. 원인 로그: {log}", file=sys.stderr)
        return 1
    print(f"임시 pid={temp.pid} 준비를 마쳤습니다. 기존 pid={old['pid']} 프로세스에 종료를 요청합니다. 진행 중인 요청이 끝나기를 기다립니다.", flush=True)
    os.kill(old["pid"], signal.SIGTERM)
    end = time.monotonic() + DRAIN_MAX + 60
    while time.monotonic() < end:
        new = read_run(path)
        if new and new["pid"] != old["pid"] and alive(new["pid"]):
            print(f"✓ 교대 완료. 새 pid={new['pid']} build={new['build']} (임시 프로세스는 진행 중인 요청을 마치고 스스로 종료합니다)")
            return 0
        time.sleep(0.5)
    print(f"⚠️  프록시 서비스가 다시 시작되지 않았습니다. 임시 pid={temp.pid} 프로세스가 요청을 계속 처리합니다.", file=sys.stderr)
    return 1


def supervise(args: argparse.Namespace) -> int:
    backoff = 1.0
    cmd = [sys.executable, os.path.abspath(__file__), "serve"]
    if args.config:
        cmd += ["--config", args.config]
    while True:
        t0 = time.monotonic()
        rc = subprocess.call(cmd)
        eprint(f"serve 종료 rc={rc} - 재시작")
        if time.monotonic() - t0 > 60:
            backoff = 1.0
        time.sleep(backoff)
        backoff = min(backoff * 2, 30)


def task_cmd(args: argparse.Namespace) -> list[str]:
    import shutil
    uvw = args.uv or shutil.which("uvw") or ""
    if not uvw or not os.path.isabs(uvw):
        raise SystemExit("uvw 절대 경로를 찾지 못했습니다. --uv <uvw.exe 경로> 옵션으로 지정하세요.")
    script = os.path.abspath(__file__)
    tr = f'"{uvw}" run --script "{script}" supervise'
    if args.config:
        tr += f' --config "{os.path.abspath(os.path.expanduser(args.config))}"'
    return ["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED", "/TN", "cct-proxy", "/TR", tr]


def install_task(args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("install-task 명령은 Windows 전용입니다. macOS에서는 cct proxy install 명령을 사용하세요.", file=sys.stderr)
        return 2
    rc = subprocess.call(task_cmd(args))
    if rc == 0:
        # schtasks 기본값은 실행 시간 72시간 제한과 배터리 시 시작 안 함·중지다 - supervise 가 3일 뒤 끊기지 않게 푼다.
        if subprocess.call(task_settings_cmd()) != 0:
            print("⚠ 작업 설정(시간 제한, 배터리)을 바꾸지 못했습니다. 72시간 뒤 멈출 수 있습니다.", file=sys.stderr)
        subprocess.call(["schtasks", "/Run", "/TN", "cct-proxy"])
    return rc


def supervise_kill_cmd() -> list[str]:
    script = os.path.basename(os.path.abspath(__file__))
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*" + script + "*supervise*' } | "
          "ForEach-Object { & taskkill.exe /F /T /PID $_.ProcessId | Out-Null }")
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]


def task_settings_cmd() -> list[str]:
    ps = ("$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries "
          "-DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew; "
          "Set-ScheduledTask -TaskName cct-proxy -Settings $s | Out-Null")
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]


def uninstall_task(args: argparse.Namespace) -> int:
    if os.name != "nt":
        print("uninstall-task 명령은 Windows 전용입니다.", file=sys.stderr)
        return 2
    subprocess.call(["schtasks", "/End", "/TN", "cct-proxy"])
    rc = subprocess.call(["schtasks", "/Delete", "/F", "/TN", "cct-proxy"])
    # /End 는 작업의 첫 프로세스(uvw)만 끝낸다 - python supervise 가 남아 serve 를 다시 띄운다(실측). 트리째 끝낸다.
    subprocess.call(supervise_kill_cmd())
    # supervise 를 끝내도 serve 자식이 남을 수 있다 - healthz 의 pid 로 찾아 끝낸다.
    try:
        cfg = load_config(expand(args.config) if args.config else default_config_path())
        conn = http.client.HTTPConnection("127.0.0.1", int(cfg["port"]), timeout=2)
        conn.request("GET", "/_cct/healthz")
        h = json.loads(conn.getresponse().read())
        pid = h.get("pid")
        if isinstance(pid, int) and pid > 0 and h.get("device") == cfg["device"]:
            subprocess.call(["taskkill", "/F", "/PID", str(pid)])
    except (OSError, ValueError, SystemExit, http.client.HTTPException):
        pass
    return rc


def status(args: argparse.Namespace) -> int:
    cfg = load_config(expand(args.config) if args.config else default_config_path())
    try:
        conn = http.client.HTTPConnection("127.0.0.1", int(cfg["port"]), timeout=2)
        conn.request("GET", "/_cct/healthz")
        r = conn.getresponse()
        h = json.loads(r.read())
    except (OSError, ValueError, http.client.HTTPException) as e:
        if args.json:
            print(json.dumps({"ok": False, "error": type(e).__name__}))
        else:
            print(f"프록시 응답 없음 (127.0.0.1:{cfg['port']}): {type(e).__name__}")
        return 1
    if args.json:
        print(json.dumps(h, ensure_ascii=False))
    else:
        print(f"계정 {h.get('label') or '-'}  v{h.get('version')}  마스터 {h.get('master')}  기기 {h.get('device')}  ok={h.get('ok')}")
    return 0 if h.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cct-proxy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "supervise", "restart", "status", "install-task", "uninstall-task"):
        p = sub.add_parser(name)
        p.add_argument("--config")
        if name == "serve":
            p.add_argument("--standby", action="store_true", help=argparse.SUPPRESS)      # restart 가 띄우는 임시 프로세스
        if name == "status":
            p.add_argument("--json", action="store_true")
        if name == "install-task":
            p.add_argument("--uv", help="uvw.exe 경로 (기본 PATH의 uvw)")
    a = ap.parse_args(argv)
    if a.cmd == "serve":
        path = expand(a.config) if a.config else default_config_path()
        return serve(load_config(path), path, a.standby)
    if a.cmd == "restart":
        return restart(a)
    if a.cmd == "supervise":
        return supervise(a)
    if a.cmd == "status":
        return status(a)
    if a.cmd == "install-task":
        return install_task(a)
    if a.cmd == "uninstall-task":
        return uninstall_task(a)
    return 2


if __name__ == "__main__":
    sys.exit(main())
