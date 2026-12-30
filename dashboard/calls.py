"""구독 프로바이더를 부른 기록: 어느 카드의 계정이, 어느 봇과 작업공간의 일로, 어떤 모델을 얼마나 썼나.

GPT(kind = openai)와 Antigravity(kind = agy)를 읽는다. 표와 칸과 응답은 kind 로 갈린다. 부른 세션은 callers.py 가 찾는다.

읽는 것(전부 읽기만 하고, 요청을 받은 자리가 아니라 뒤에서 이어 읽는다):
- opencodex 의 요청 기록(usage.jsonl): 요청마다 시각, 프로바이더, 모델, 토큰, 대화 번호(세션 id 의 해시)
- codex 세션 기록(sessions/**/*.jsonl): 첫 줄의 폴더, 응답마다의 토큰과 주간 창 초기화 시각
- agy 의 대화 기록(brain/<대화>/.system_generated/logs): 응답마다 시각, 모델, 토큰. 폴더는 conversation_summaries.db

지키는 것:
- 인증 파일은 열지 않는다. 계정은 주간 창의 초기화 시각으로 잇는다(links). 이을 근거가 없거나 서로 어긋나면 "계정 모름"이다.
- 못 읽은 것은 0 이 아니라 못 읽은 건수로, 단가를 모르는 모델은 0원이 아니라 단가 없는 토큰으로 남긴다.
- 프롬프트, 답, 메일은 저장하지 않는다. 형식이 어긋난 줄도 해시만 남긴다. 계정 id 는 해시로만 남긴다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import threading
import time
from datetime import datetime
from itertools import islice
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote

log = logging.getLogger("cct-dash.calls")

GPT = "openai"
AGY = "agy"                         # 로그인 계정이 기록에 없어 카드 하나로 센다
UNKNOWN = GPT + "-unknown"          # 카드로 잇지 못한 요청이 모이는 자리의 id
GPT_RE = re.compile(r"^(?:openai|chatgpt|openai-multi)(?:-(?:main|(p[0-9a-f]{6})))?$")
MAIL_RE = re.compile(r"[^/@]+@[^/]*")      # 메일로 이름을 지은 폴더(클라우드 동기화 등). 모양을 따지지 않고 그 폴더 이름을 통째로 가린다
MARK_RE = re.compile(r"^p[0-9a-f]{6}$")
NAME_RE = re.compile(r"^[\w.:/+ -]{1,80}$")       # 모델, 도구, 등급 이름. 메일처럼 생긴 글은 남기지 않는다
CHUNK = 32 << 20                    # 한 번에 이어 읽는 양 - 첫 적재가 다른 일을 오래 막지 않게 나눠 읽는다
TAIL = 8192                         # 읽은 자리 바로 앞의 이만큼이 그대로여야 이어 읽는다(한 줄보다 길어 요청 번호가 든다)
SESSIONS_IDLE = 600                 # 새 요청이 없어도 세션 기록이 바뀌었는지 보는 간격(초)
SESSIONS_GAP = 30                   # 세션 기록을 다시 훑는 최소 간격(초)
LATE = 900                          # 짝이 될 요청이 아직 없는 응답을 기다리는 한도(초)
MATCH_BACK = 7200                   # 응답 시각에서 요청 시작까지 거슬러 볼 한도(초)
FIRST_CALL = 30                     # 세션을 만든 계정과 견줄 첫 요청의 한도(세션 시작부터 초)
WEEK_MIN = 10080

# API 단가(USD / 1M 토큰): 입력, 출력, 캐시 읽기, 캐시 쓰기(30분), 그리고 긴 문맥(입력이 LONG 을 넘는 요청 전체)의 같은 네 값.
# 출처: https://developers.openai.com/api/docs/pricing.md 의 Standard 표, 2026-12-29 확인. None 은 표에 없는 값이다.
# Gemini 는 https://ai.google.dev/gemini-api/docs/pricing 의 Standard 표, 2026-12-29 확인. 출력 단가에 생각이 들어 있고 긴 문맥 할증이 없다.
PRICES_FROM = {GPT: {"name": "OpenAI", "url": "https://developers.openai.com/api/docs/pricing", "date": "2026-12-29"},
               AGY: {"name": "Google", "url": "https://ai.google.dev/gemini-api/docs/pricing", "date": "2026-12-29"}}
LONG = 272_000
PRICES: dict[str, tuple] = {
    "gpt-6.3-astra": ((8, 40, 0.40, 10), (16, 60, 0.80, 20)),
    "gpt-6.2-astra": ((8, 40, 0.40, 10), (16, 60, 0.80, 20)),
    "gpt-6.2-sol": ((2, 10, 0.10, 2.5), (4, 15, 0.20, 5)),
    "gpt-6.1-terra": ((1, 5, 0.05, 1.25), (2, 7.5, 0.10, 2.5)),
    "gpt-6.1-sol": ((2, 10, 0.10, 2.5), (4, 15, 0.20, 5)),
    "gpt-6-astra": ((10, 50, 1, 12.5), (20, 75, 2, 25)),
    "gpt-6-sol": ((2, 10, 0.20, 2.5), (4, 15, 0.40, 5)),
    "gpt-6-luna": ((0.10, 0.50, 0.01, 0.125), (0.20, 0.75, 0.02, 0.25)),
    "gpt-5.6-sol": ((5, 30, 0.5, 6.25), (10, 45, 1, 12.5)),
    "gpt-5.6-terra": ((2, 12, 0.2, 2.5), (4, 18, 0.4, 5)),
    "gpt-5.6-luna": ((0.2, 1.2, 0.02, 0.25), (0.4, 1.8, 0.04, 0.5)),
    "gpt-5.5": ((5, 30, 0.5, None), (10, 45, 1, None)),
    "gpt-5.4": ((2.5, 15, 0.25, None), (5, 22.5, 0.5, None)),
    "gpt-5.4-mini": ((0.75, 4.5, 0.075, None), None),
    "gpt-5.4-nano": ((0.2, 1.25, 0.02, None), None),
    "gpt-5.2": ((1.75, 14, 0.175, None), None),
    "gpt-5.1": ((1.25, 10, 0.125, None), None),
    **{name: (rates, rates) for name, rates in {
        "gemini-4-carbon": (4, 20, 0.20, None),
        "gemini-4-neon": (3, 15, 0.15, None),
        "gemini-4-hydrogen": (1.5, 7.5, 0.075, None),
        "gemini-helium": (1.5, 7.5, 0.075, None),
        "gemini-3.5-flash-lite": (0.30, 2.50, 0.03, None)}.items()},
}
PLAIN_TIERS = ("", "default", "auto", "standard")


def price(model: str, tier: str, i: int, cr: int, cw: int, o: int) -> float | None:
    """요청 하나의 API 환산 금액. i 는 캐시를 뺀 입력, o 는 추론을 포함한 출력이다. 단가를 모르면 None.

    모델 이름은 날짜 꼬리와 agy 가 붙인 생각 세기만 떼고 정확히 같을 때만 쓴다. 비슷한 이름의 단가로 어림하지 않는다.
    """
    rates = PRICES.get(re.sub(r"-\d{4}-\d{2}-\d{2}$|(?<=\w)-(?:low|medium|high|xhigh)$" if model.startswith("gemini-")
                              else r"-\d{4}-\d{2}-\d{2}$", "", model))
    if rates is None or tier not in PLAIN_TIERS:
        return None
    r = rates[1] if i + cr + cw > LONG else rates[0]
    if r is None or (cw and r[3] is None):
        return None
    return (i * r[0] + o * r[1] + cr * r[2] + cw * (r[3] or 0)) / 1e6


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key(path: Path) -> str:
    """표에 남길 파일 이름. 폴더 이름에 무엇이 들어 있을지 몰라 해시로만 남긴다."""
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def _tail(fh: Any, pos: int) -> str:
    """읽은 자리 바로 앞의 지문. 이것이 다르면 다른 내용으로 바뀐 파일이다."""
    fh.seek(max(0, pos - TAIL))
    return hashlib.sha256(fh.read(min(pos, TAIL))).hexdigest()


def _num(v: Any) -> int:
    if type(v) is not int or not 0 <= v < 1 << 40:
        raise ValueError("토큰 수가 아닙니다")
    return v


def _tokens(u: dict) -> tuple[int, int, int, int]:
    """usage -> (캐시를 뺀 입력, 캐시 읽기, 캐시 쓰기, 출력).

    원본의 입력에는 캐시가, 출력에는 추론이 이미 들어 있다. 그 관계가 어긋나면 형식이 바뀐 것이라 세지 않는다(ValueError).
    """
    total, out, cw = _num(u.get("inputTokens")), _num(u.get("outputTokens")), _num(u.get("cacheCreationInputTokens", 0))
    if "cacheReadInputTokens" in u:
        cr = _num(u["cacheReadInputTokens"])
    else:
        cr = _num(_num(u.get("cachedInputTokens")) - cw)
    if cr + cw > total or _num(u.get("reasoningOutputTokens", 0)) > out or u.get("totalTokens", total + out) != total + out:
        raise ValueError("토큰 수가 서로 맞지 않습니다")
    return total - cr - cw, cr, cw, out


ROW = ("uniq", "kind", "at", "mark", "conv", "client", "model", "tier", "used",
       "input", "cache_read", "cache_write", "output")


def parse_line(raw: bytes) -> tuple | None:
    """opencodex 기록 한 줄 -> ROW. GPT 가 아니면 None, 줄의 형식이 어긋나면 ValueError.

    used: ok(실측) | est(기록이 추정이라 했거나 캐시 수를 재지 못함) | none(토큰 기록 없음) | bad(토큰 칸을 못 읽음)
    """
    d = json.loads(raw)
    if not isinstance(d, dict) or not isinstance(d.get("provider"), str):
        raise ValueError("프로바이더 없음")
    hit = GPT_RE.match(d["provider"])
    if not hit:
        return None
    rid, ts = d.get("requestId"), d.get("timestamp")
    if not (isinstance(rid, str) and rid and type(ts) is int and 0 < ts < 1 << 43):
        raise ValueError("요청 ID나 시각 없음")

    def text(*names: str) -> str:
        got = next((d[n] for n in names if isinstance(d.get(n), str) and d[n]), "")
        return got if NAME_RE.match(got) else "?" if got else ""

    label = text("accountLogLabel")
    usage, used, tok = d.get("usage"), "none", (0, 0, 0, 0)
    if usage is not None or d.get("totalTokens"):
        try:
            tok = _tokens(usage if isinstance(usage, dict) else {})
            rough = usage.get("estimated") or d.get("usageStatus") == "estimated"
            used = "est" if rough or d.get("cacheProvenance") in ("synthesized", "unknown") else "ok"
        except ValueError:
            used = "bad"
    # 요청 번호도 남의 글이라 해시로만 남긴다(메일이 들어 있거나 앞부분만 같을 수 있다).
    # 해시로 만들 수 없는 글자(짝 없는 서로게이트)의 UnicodeEncodeError 도 ValueError 라 _read 가 그 줄만 못 읽은 줄로 센다
    return ("ocx:" + digest(rid), GPT, ts // 1000, hit[1] or (label if MARK_RE.match(label) else ""),
            text("conversationId"), text("clientName", "client"), text("servedModel", "resolvedModel", "model") or "?",
            text("responseServiceTier"), used, *tok)


def _stamp(raw: Any) -> float | None:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _response(raw: bytes) -> tuple | None:
    """세션 기록의 token_count 줄 -> (시각, 입력, 캐시 읽기, 출력, 주간 창 초기화 시각). 쓸 것이 없으면 None."""
    try:
        d = json.loads(raw)
        p = d["payload"]
        u, limits = p["info"]["last_token_usage"], p["rate_limits"]
        at = _stamp(d["timestamp"])
        # 한 번도 쓰지 않은 창(0%)의 초기화 시각은 부를 때마다 밀려서 계정의 표시가 못 된다
        win = next((w["resets_at"] for w in (limits.get("primary"), limits.get("secondary"))
                    if w and w["window_minutes"] == WEEK_MIN and w["used_percent"] > 0), None)
        total = _num(u["input_tokens"])
        # 토큰이 0 인 줄은 한도만 알리는 줄이다 - 토큰 기록 없는 요청과 짝지으면 안 된다
        if p["type"] != "token_count" or at is None or type(win) is not int or not 0 < win < 1 << 40 or not total:
            return None
        return at, total, _num(u["cached_input_tokens"]), _num(u["output_tokens"]), win
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


USED = ROW.index("used")
AGY_TOKENS = ("input_tokens", "cache_read_tokens", "output_tokens")


def parse_agy(raw: bytes, conv: str) -> tuple | None:
    """agy 대화 기록 한 줄 -> ROW. 모델의 응답이 아니면 None, 줄의 형식이 어긋나면 ValueError.

    GPT 와 달리 입력에 캐시 읽기가 들어 있지 않다. 출력에는 생각이 들어 있다(agy -p --output-format json 의 usage 와,
    같은 대화의 DB 에 적힌 생각 + 답 = 출력으로 확인).
    """
    d = json.loads(raw)
    if not isinstance(d, dict) or not isinstance(d.get("type"), str):
        raise ValueError("줄의 종류 없음")
    if d["type"] != "PLANNER_RESPONSE":
        if any(k in d for k in AGY_TOKENS):
            raise ValueError("토큰이 있는 처음 보는 줄")
        return None
    step, at, model = d.get("step_index"), _stamp(d.get("created_at")), d.get("model")
    if type(step) is not int or at is None or not 0 < at < 1 << 33:
        raise ValueError("순서나 시각 없음")
    used, tok = "none", (0, 0, 0)
    if any(k in d for k in AGY_TOKENS):
        try:
            used, tok = "ok", tuple(_num(d.get(k)) for k in AGY_TOKENS)       # type: ignore[assignment]
        except ValueError:
            used = "bad"
    # 같은 응답이 여러 파일에 겹쳐 적힌다. 응답 번호는 없는 줄이 있어 대화, 순서, 시각으로 가린다
    return ("agy:" + digest("%s %d %s" % (conv, step, d["created_at"])), AGY, int(at), "", conv, AGY,
            model if isinstance(model, str) and NAME_RE.match(model) else "?", "", used, tok[0], tok[1], 0, tok[2])


def put(conn: Any, rows: list[tuple]) -> tuple[set[int], set[str]]:
    """새 줄과 달라진 줄만 쓴다 -> (바뀐 시각들, 응답을 다시 찾을 대화들). 시각이나 토큰이나 대화가 고쳐진 요청은 전에 이은 창을 버린다."""
    ats: set[int] = set()
    again: set[str] = set()
    same = [ROW.index(n) for n in ("kind", "at", "conv", "input", "cache_read", "cache_write", "output")]
    for row in rows:
        *old, win = conn.execute("SELECT %s, win FROM call_log WHERE uniq = ?" % ", ".join(ROW), row[:1]).fetchone() or (None,)
        if tuple(old) != row:
            if old and any(old[n] != row[n] for n in same):
                win = None
                again |= {old[ROW.index("conv")], row[ROW.index("conv")]}
            conn.execute("INSERT OR REPLACE INTO call_log (%s, win) VALUES (%s, ?)" % (
                ", ".join(ROW), ", ".join("?" * len(ROW))), (*row, win))
            ats.update((row[2], old[2]) if old else (row[2],))
    return ats, again


class AgyLog:
    """agy 의 대화 기록을 이어 읽어 같은 표에 남긴다. 대화 내용과 제목은 읽어도 남기지 않는다."""

    def __init__(self, db: Any, cells: Any, root: str | Path):
        self.db, self.cells, self.root = db, cells, Path(root).expanduser()
        self.state = "reading"                     # ok | reading | missing | unreadable
        self.read_at: int | None = None
        self.folders_ok = True
        self.rev = 0                               # 폴더를 새로 알게 될 때마다 오른다
        self._seen: dict[str, tuple] = {}          # 파일 -> 끝까지 읽은 때의 (번호, 크기, 고친 시각)
        self._met: dict[str, int] = {}             # 이번에 뜬 뒤로 본 대화 -> 그때 열린 파일 수
        known = db.read("SELECT conv, cwd, started FROM call_sessions WHERE kind = ?", (AGY,))
        self._homes: dict[str, bool] = {c: cwd is not None for c, cwd, _at in known}
        self._undated = {c for c, _cwd, at in known if at is None}      # 첫 줄을 아직 못 읽은 대화
        self._db_sig: tuple | None = None

    def tick(self) -> int:
        """새로 붙은 것만 읽는다. 돌려주는 값은 새로 읽은 줄 수다."""
        count, lost, left = 0, 0, CHUNK
        try:
            with os.scandir(self.root / "brain") as found:
                names = sorted(e.name for e in found if e.is_dir(follow_symlinks=False) and re.fullmatch(r"[\w-]{1,80}", e.name))
        except OSError as exc:
            self.state = "missing" if isinstance(exc, FileNotFoundError) else "unreadable"
            return 0
        born: dict[str, int | None] = {}
        none = True                                # 기록 파일이 하나도 없다 - 쓴 적이 없거나 자리가 바뀌었다
        for name in names:
            conv, folder = digest(name)[:32], self.root / "brain" / name / ".system_generated" / "logs"
            try:
                # 두 파일에 같은 응답이 겹쳐 적히고, chunks 는 그것을 100KB 마다 자른 조각이다. 온전한 쪽을 읽고, 못 읽은 줄만 다른 쪽에서 찾는다
                full, spare = (self._stat(folder / n) for n in ("transcript_full.jsonl", "transcript.jsonl"))
                sig = (full, spare)
                none = none and not (full or spare)
                if not (full or spare) or self._seen.get(name) == sig:
                    continue                       # 기록을 아직 남기지 않았거나 그대로다
                if left <= 0:
                    break
                both = [(folder / n, st[1]) for n, st in (("transcript_full.jsonl", full), ("transcript.jsonl", spare)) if st]
                can = sorted((x for x in both if os.access(x[0], os.R_OK)), key=lambda x: not x[1])     # 빈 파일은 뒤로
                if len(can) < len(both):           # 읽히는 쪽만 읽고, 못 읽은 것이 있다고 알린다. 열리면 다시 본다
                    lost += 1
                if not can:
                    continue
                f, other = can[0][0], can[1][0] if len(can) > 1 else None
                # 다 읽은 뒤에(또는 서버가 꺼진 사이에) 어느 쪽이든 바뀌었거나 새로 열렸는데 못 읽은 것이 남아 있으면, 처음부터 다시 읽는다
                again = (self._seen.pop(name, None) is not None or self._met.get(name) != len(can)) and bool(
                    self.db.read("SELECT 1 FROM call_log WHERE conv = ? AND used = 'bad' LIMIT 1", (conv,)))
                lines, size, start, whole = self._read(f, conv, other, again)
                count, left = count + lines, left - size
                self._met[name] = len(can)
                if left > 0 and whole and len(can) == len(both):      # 다 못 읽었으면 다음 번에 이어 읽는다
                    self._seen[name] = sig
                if conv not in self._homes or start is not None and conv in self._undated:
                    born[name] = start
            except OSError:
                lost, none = lost + 1, False
        self._folders(born, names)
        self.state, self.read_at = "unreadable" if lost else "missing" if none else "ok" if left > 0 else "reading", int(time.time())
        return count

    @staticmethod
    def _stat(path: Path) -> tuple | None:
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError("일반 파일 아님")
        return st.st_ino, st.st_size, st.st_mtime_ns, st.st_mode

    @staticmethod
    def _twin(path: Path, pos: int, other: Path | None, conv: str) -> tuple | None:
        """path 의 pos 에서 시작하는 줄을 못 읽었을 때, 같은 내용을 적은 다른 파일의 같은 줄. 거기서도 못 읽으면 ValueError."""
        if other is None:
            raise ValueError("다른 파일 없음")
        with open(path, "rb") as fh:
            n = fh.read(pos).count(b"\n")
        with open(other, "rb") as fh:
            raw = next((x for i, x in enumerate(fh) if i == n), b"")
        return parse_agy(raw, conv)

    @staticmethod
    def _began(path: Path) -> float | None:
        with open(path, "rb") as fh:
            try:
                return _stamp(json.loads(fh.readline())["created_at"])
            except (ValueError, KeyError, TypeError, RecursionError):
                return None

    @staticmethod
    def _last(path: Path) -> tuple | None:
        """마지막 온전한 줄의 (순서, 시각). 줄이 너무 길거나 읽히지 않으면 None."""
        with open(path, "rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - 65536))
            head, _, line = fh.read().rpartition(b"\n")[0].rpartition(b"\n")
            try:
                d = json.loads(line) if head or size <= 65536 else {}
                return d["step_index"], d["created_at"]
            except (ValueError, KeyError, TypeError, RecursionError):
                return None

    def _read(self, path: Path, conv: str, other: Path | None, again: bool) -> tuple[int, int, int | None, bool]:
        """-> (읽은 줄 수, 읽은 크기, 첫 줄의 시각, 다 읽었나)"""
        with open(path, "rb") as fh:
            return self._read_open(path, fh, conv, other, again)

    def _read_open(self, path: Path, fh: Any, conv: str, other: Path | None, again: bool) -> tuple[int, int, int | None, bool]:
        key, st = _key(path), os.fstat(fh.fileno())
        ino, pos, tail = (self.db.read("SELECT ino, pos, tail FROM call_files WHERE path = ?", (key,)) or [(0, 0, "")])[0]
        fresh = again or not pos or ino != st.st_ino or pos > st.st_size or _tail(fh, pos) != tail
        if fresh:
            pos = 0                                # 처음이거나 다른 내용으로 바뀌었다. 같은 응답은 다시 읽어도 하나로 남는다
        first = self._began(path) or (self._began(other) if other else None)
        fh.seek(pos)
        # 못 읽은 줄의 시각: 앞줄의 시각이고, 이어 읽는 첫 줄이면 방금 적힌 줄이라 파일을 고친 시각이다
        begin, count, rows, last, whole = pos, 0, [], int(fresh and first or st.st_mtime), True
        told = dict(self.db.read("SELECT uniq, at FROM call_log WHERE conv = ? AND kind = ?", (conv, "?" + AGY)))
        for raw in fh:
            # 쓰는 중인 마지막 줄은 다음에 읽는다. 오래 그대로면 쓰다 죽은 줄이라, 읽어 보고 안 되면 못 읽은 줄로 센다.
            # 그래도 자리는 넘기지 않는다. 뒤늦게 이어 적히면 그 줄을 처음부터 다시 읽는다
            half = not raw.endswith(b"\n")
            if half and time.time() - st.st_mtime < LATE or pos - begin > CHUNK:
                whole = False
                if half and other:                 # 다른 파일에는 이미 다 적혔을 수 있다
                    try:
                        row = self._twin(path, pos, other, conv)
                        rows += [row] if row else []
                    except (ValueError, RecursionError):
                        pass
                break
            count += 1
            row, odd = None, False
            try:
                row = parse_agy(raw, conv)
                odd = row is not None and row[USED] == "bad"
            except (ValueError, RecursionError):
                odd = True
            if odd:
                try:
                    row = self._twin(path, pos, other, conv) or row
                except (ValueError, RecursionError):
                    uniq = "bad:" + digest("%s %d" % (key, pos))
                    row = row or (uniq, "?" + AGY, told.get(uniq, last), "", conv, "", "", "", "bad", 0, 0, 0, 0)
                    log.warning("agy 대화 기록 한 줄을 읽지 못했습니다. 형식이 다릅니다.")
            pos += 0 if half else len(raw)
            if row:
                rows.append(row)
                last = row[2]
        # 끝이 다르면 이 파일이 짧게 잘렸을 수 있다 - 나머지 줄은 다른 쪽에 있다
        if other and whole and (self._last(path) or 0) != self._last(other):
            fh.seek(0)
            done = sum(1 for raw in fh)
            with open(other, "rb") as more:
                for n, raw in enumerate(islice(more, done, None), done):
                    try:
                        row = parse_agy(raw, conv)
                    except (ValueError, RecursionError):
                        if not raw.endswith(b"\n"):
                            break                  # 쓰는 중이다. 주 파일에 적히면 그때 읽거나 센다
                        uniq = "bad:" + digest("%s +%d" % (key, n))
                        row = (uniq, "?" + AGY, told.get(uniq, last), "", conv, "", "", "", "bad", 0, 0, 0, 0)
                    if row:
                        rows.append(row)
                        last = row[2]
        with self.db.write() as conn:
            # 이번에 다시 읽은 줄의 옛 실패 표시를 지운다: 처음부터 읽었으면 전부, 아니면 전에 잘려 있던 첫 줄
            old = (conv, "?" + AGY, fresh, "bad:" + digest("%s %d" % (key, begin)))
            ats = {at for at, in conn.execute("SELECT at FROM call_log WHERE conv = ? AND kind = ? AND (? OR uniq = ?)", old)}
            conn.execute("DELETE FROM call_log WHERE conv = ? AND kind = ? AND (? OR uniq = ?)", old)
            ats |= put(conn, rows)[0]
            conn.execute("INSERT OR REPLACE INTO call_files (path, ino, pos, conv, mtime, tail) VALUES (?, ?, ?, ?, ?, ?)",
                         (key, st.st_ino, pos, conv, st.st_mtime_ns, _tail(fh, pos)))
        self.cells.note(ats)
        return count, pos - begin, int(first) if first else None, whole

    def _folders(self, born: dict[str, int | None], names: list[str]) -> None:
        """대화 -> 작업 폴더. 목록 DB 에서 폴더 칸만 읽는다(제목과 첫머리는 묻지 않는다)."""
        rows = [(digest(n)[:32], AGY, n, None, at, None, 1) for n, at in born.items()]
        lost = {digest(n)[:32]: n for n in names if not self._homes.get(digest(n)[:32])}
        f = self.root / "conversation_summaries.db"
        found: dict[str, str] = {}
        sig = None
        if lost:
            try:
                wal = Path(str(f) + "-wal")
                sig = tuple(st for st in map(self._stat, (f, wal)) if st)     # 링크면 PermissionError
                if sig != self._db_sig or born:
                    # WAL 방식의 DB 는 곁 파일이 없으면 읽기 전용으로 열리지 않는다. 그때는 쓰는 이가 없으므로 그대로 읽는다
                    conn = sqlite3.connect(f.absolute().as_uri() + ("?mode=ro" if wal.exists() else "?mode=ro&immutable=1"), uri=True, timeout=1)
                    ok = True
                    try:
                        for cid, uris in conn.execute("SELECT conversation_id, workspace_uris FROM conversation_summaries"):
                            try:
                                uri = next(iter(json.loads(uris or "[]") or ()), "")
                                if uri.startswith("file:///") and digest(cid)[:32] in lost:
                                    cwd = unquote(uri[7:])
                                    digest(cwd)    # 저장할 수 없는 글자가 있으면 ValueError
                                    found[digest(cid)[:32]] = MAIL_RE.sub("(메일)", cwd)
                            except (ValueError, TypeError, AttributeError, RecursionError):
                                ok = False         # 이 줄만 못 읽었다
                    finally:
                        conn.close()
                    self._db_sig, self.folders_ok = sig, ok
            except (OSError, sqlite3.Error):
                self.folders_ok = False            # 다음 번에 다시 본다
        if not rows and not found:
            return
        with self.db.write() as conn:
            conn.executemany("INSERT INTO call_sessions (conv, kind, sid, cwd, started, creator, root)"
                             " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(conv) DO UPDATE SET started = excluded.started", rows)
            conn.executemany("UPDATE call_sessions SET cwd = ? WHERE conv = ?", [(cwd, c) for c, cwd in found.items()])
        for conv, _kind, _sid, _cwd, at, *_rest in rows:
            self._homes.setdefault(conv, False)
            (self._undated.add if at is None else self._undated.discard)(conv)
        self._homes.update({c: True for c in found if c in self._homes})
        self.rev += 1


class CallLog:
    """기록을 이어 읽어 표에 남기고, 계정을 잇고, 화면에 낼 합계를 만든다.

    cards: () -> [(카드 id, 계정 해시, 주간 창 초기화 시각 | None)] - 연결된 GPT 카드
    """

    KINDS = (GPT, AGY)

    def __init__(self, db: Any, cells: Any, names: Any, log_path: str | Path | None,
                 sessions_dir: str | Path | None = None, cards: Callable[[], list[tuple]] = list,
                 agy_dir: str | Path | None = None, callers: Any = None):
        """cells, names: 옆 모듈 cells.py 와 projects.py. callers: callers.Callers | None."""
        self.db, self.names, self.cards_of = db, names, cards
        self.path = Path(log_path).expanduser() if log_path else None
        self.sessions_dir = Path(sessions_dir).expanduser() if sessions_dir else None
        with db.write() as conn:
            for sql in (
                    # 요청 하나. input 은 캐시를 뺀 입력, output 은 추론을 포함한 출력, win 은 그 응답이 알려 준 주간 창의 초기화
                    # 시각(0 = 응답끼리 어긋남). kind 가 '?' 인 줄은 형식이 어긋나 어느 프로바이더인지도 모르는 줄이다(내용 없이 해시만).
                    "CREATE TABLE IF NOT EXISTS call_log (uniq TEXT PRIMARY KEY, kind TEXT NOT NULL, at INTEGER NOT NULL,"
                    " mark TEXT NOT NULL, conv TEXT NOT NULL, client TEXT NOT NULL, model TEXT NOT NULL,"
                    " tier TEXT NOT NULL, used TEXT NOT NULL, input INTEGER NOT NULL, cache_read INTEGER NOT NULL,"
                    " cache_write INTEGER NOT NULL, output INTEGER NOT NULL, win INTEGER)",
                    "CREATE INDEX IF NOT EXISTS idx_call_at ON call_log(at)",
                    "CREATE INDEX IF NOT EXISTS idx_call_conv ON call_log(conv, at)",
                    "CREATE INDEX IF NOT EXISTS idx_call_win ON call_log(kind, mark, win) WHERE win IS NOT NULL",
                    # 대화 -> 시작한 세션과 폴더. root 가 아니면 하위 세션에서 본 것이라 본 세션이 나오면 덮는다
                    "CREATE TABLE IF NOT EXISTS call_sessions (conv TEXT PRIMARY KEY, kind TEXT NOT NULL,"
                    " sid TEXT NOT NULL, cwd TEXT, started INTEGER, creator TEXT, root INTEGER NOT NULL)",
                    "CREATE TABLE IF NOT EXISTS call_files (path TEXT PRIMARY KEY, ino INTEGER, pos INTEGER, conv TEXT,"
                    " mtime INTEGER, tail TEXT)",
                    # 카드가 본 주간 창. 창은 매주 바뀌므로 지난 창도 그 계정의 것으로 이으려면 남겨야 한다
                    "CREATE TABLE IF NOT EXISTS call_windows (acct TEXT, win INTEGER, PRIMARY KEY (acct, win))"):
                conn.execute(sql)
        self.cells = cells.CallCells(db, price)
        self._pos = json.loads(db.meta_get("calls_pos") or "null") or {"ino": 0, "pos": 0, "tail": ""}
        self._done: set[tuple] = set()                # 끝까지 읽은 옛 파일
        self._same: tuple | None = None               # 다 읽은 파일의 (번호, 크기, 고친 시각)
        self.state = "ok" if self.path else "off"      # ok | reading | missing | unreadable | off
        self.read_at: int | None = None
        self.sessions_ok = True
        self.links_rev = 0
        self._links: dict[tuple, str] = {}
        self._cards: list[tuple] | None = None
        self._convs: tuple[tuple, dict] | None = None  # 읽은 때의 판 번호, 대화 -> (세션, 폴더)
        self._behind = self.sessions_dir is not None   # 세션 기록을 다시 볼 까닭이 있다
        self._scanned = self.sessions_dir is None      # 뜬 뒤 세션 기록을 한 번은 훑었다. 그 전의 "계정 모름"은 아직 모르는 것이다
        self._late_until = 0.0                         # 새 요청의 응답 줄은 늦게 적힐 수 있어 이때까지는 계속 본다
        self._read_sessions_at = 0.0
        self._thread: threading.Thread | None = None
        self._closed = False
        self.agy = AgyLog(db, self.cells, agy_dir) if agy_dir else None
        self.callers = callers
        if callers is not None:
            callers.link()                             # 전에 읽어 둔 것으로 먼저 잇는다(표는 위에서 만들었다)
        self._woke: int | None = None                  # 부른 세션을 마지막으로 찾게 한 때의 칸 판 번호
        self.relink()

    def close(self) -> None:
        self._closed = True
        if self.callers is not None:
            self.callers.close()

    # -- 요청 기록
    def tick(self) -> None:
        """스케줄러가 몇 초마다 부른다. 새로 붙은 것만 읽고, 새 요청이 있으면 세션 기록을 뒤에서 이어 읽는다."""
        for read in (self.agy.tick if self.agy else None, self._tick_gpt if self.path else None):
            try:
                if read:
                    read()
            except Exception as exc:               # 남의 파일이라 무엇이 들어 있을지 모른다. 한쪽이 막혀도 다른 쪽은 읽는다
                log.warning("호출 기록 반영 실패: %s", type(exc).__name__)
        if self.callers is not None:
            rev = self.cells.sync()
            if rev != self._woke:
                self._woke = rev
                self.callers.wake()
            self.callers.tick()

    def _tick_gpt(self) -> None:
        self.ingest()
        cards = self.cards_of()
        if cards != self._cards:
            self._cards = cards
            seen = [(acct, win) for _id, acct, win in cards if win]
            with self.db.write() as conn:
                conn.executemany("INSERT OR IGNORE INTO call_windows (acct, win) VALUES (?, ?)", seen)
            self.relink()
        now = time.monotonic()
        gap = SESSIONS_GAP if self._behind or now < self._late_until else SESSIONS_IDLE
        # 요청 기록을 다 읽은 뒤에만 훑는다. 아니면 짝이 될 요청을 못 본 채 응답을 지나친다
        if (self.sessions_dir is not None and self.state == "ok" and now - self._read_sessions_at >= gap
                and not (self._thread and self._thread.is_alive())):
            self._behind = False
            self._thread = threading.Thread(target=self._sessions_quietly, name="calls-sessions", daemon=True)
            self._thread.start()

    def ingest(self) -> int:
        """요청 기록을 지난번 자리부터 읽는다. 돌려주는 값은 새로 읽은 줄 수다.

        파일이 바뀌었거나(번호), 줄었거나, 지난 자리 바로 앞이 다르면 처음부터 읽는다. 같은 요청은 한 번만 남는다.
        이름만 바뀐 옛 파일(회전)은 못 읽은 꼬리를 먼저 읽는다.
        """
        assert self.path is not None
        try:
            if self.path.is_symlink():
                raise PermissionError("심볼릭 링크는 따라가지 않습니다")
            fh = open(self.path, "rb")
        except FileNotFoundError:
            self.state = "missing"
            return 0
        except OSError:
            self.state = "unreadable"
            return 0
        with fh:
            st, count = os.fstat(fh.fileno()), 0
            same = (st.st_ino, st.st_size, st.st_mtime_ns)
            if same == self._same and self.state != "reading":
                self.state, self.read_at = "ok", int(time.time())
                return 0
            for old, key in self._rotated() if self._pos["ino"] != st.st_ino else ():
                try:
                    with open(old, "rb") as rest:
                        count += self._read(rest)
                except FileNotFoundError:
                    continue
                except OSError:
                    self.state = "unreadable"      # 건너뛰면 다시 읽을 길이 없다 - 열릴 때까지 여기서 기다린다
                    return count
                if self.state == "reading":
                    return count                   # 옛 파일이 남았다 - 다음 번에 이어 읽는다
                self._done.add(key)
            count += self._read(fh)
            self._same = same
            return count

    def _rotated(self) -> list[tuple[Path, tuple]]:
        """이름만 바뀐 옛 파일 중 아직 다 읽지 않은 것. 전에 읽던 파일이 먼저다. 이미 읽은 요청은 다시 읽어도 하나로 남는다."""
        found = []
        for f in self.path.parent.glob("usage-segments/*.jsonl"):       # type: ignore[union-attr]
            try:
                st = f.lstat()
            except OSError:
                continue
            key = (st.st_ino, st.st_size)
            if stat.S_ISREG(st.st_mode) and key not in self._done:
                found.append((st.st_ino != self._pos["ino"], st.st_mtime_ns, f, key))
        return [(f, key) for _first, _at, f, key in sorted(found)]

    def _read(self, fh: Any) -> int:
        st = os.fstat(fh.fileno())
        ino, size, start = st.st_ino, st.st_size, self._pos["pos"] if self._pos["ino"] == st.st_ino else 0

        if start and (start > size or _tail(fh, start) != self._pos["tail"]):
            start = 0                              # 그 자리에서 잘렸거나 다른 내용으로 바뀌었다
        fh.seek(start)
        pos, rows, count, bad = start, [], 0, 0
        last = int(time.time())
        for raw in fh:
            if not raw.endswith(b"\n") or pos - start > CHUNK:
                break                              # 쓰는 중인 마지막 줄은 다음에
            pos += len(raw)
            count += 1
            try:
                row = parse_line(raw)
            except (ValueError, RecursionError):
                bad += 1
                row = ("bad:" + hashlib.sha256(b"%d:" % pos + raw).hexdigest(), "?", last, *[""] * 5, "bad", 0, 0, 0, 0)
            if row:
                rows.append(row)
                last = row[2]                      # 시각을 모르는 줄은 앞줄의 시각에 둔다
        self._save(rows, {"ino": ino, "pos": pos, "tail": _tail(fh, pos)})
        self.state, self.read_at = "reading" if pos - start > CHUNK else "ok", int(time.time())
        if bad:
            log.warning("GPT 요청 기록 %d줄을 읽지 못했습니다. 형식이 다릅니다.", bad)
        return count

    def _save(self, rows: list[tuple], pos: dict) -> None:
        """새 줄과 달라진 줄만 쓰고, 그 칸만 다시 읽게 한다."""
        with self.db.write() as conn:
            ats, again = put(conn, rows)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('calls_pos', ?)", (json.dumps(pos),))
        self._pos = pos
        for conv in again - {""}:
            self._forget(conv)
        if ats:
            self.cells.note(ats)
            if self.sessions_dir is not None:
                self._behind, self._late_until = True, time.monotonic() + LATE

    # -- 세션 기록
    def _sessions_quietly(self) -> None:
        try:
            self.sessions_ok = self.read_sessions()
        except Exception as exc:                   # 남의 파일이라 무엇이 들어 있을지 모른다
            if not self._closed:
                self.sessions_ok = False
                log.warning("codex 세션 기록 읽기 실패: %s", type(exc).__name__)
        self._scanned = True
        self._behind = self._behind or not self.sessions_ok        # 못 연 것은 열릴 때까지 다시 본다
        self._read_sessions_at = time.monotonic()

    def read_sessions(self) -> bool:
        """새로 붙은 세션 기록에서 폴더와 주간 창만 읽는다. 대화 내용은 해석하지도 남기지도 않는다. 못 연 것이 있으면 False."""
        since = self.db.read("SELECT MIN(at) FROM call_log WHERE kind = ?", (GPT,))[0][0]
        if self.sessions_dir is None or since is None:
            return True
        lost, files = 0, []

        def blocked(exc: OSError) -> None:
            nonlocal lost
            lost += not isinstance(exc, FileNotFoundError) or exc.filename == str(self.sessions_dir)

        for folder, _dirs, names in os.walk(self.sessions_dir, onerror=blocked):
            files += [Path(folder, n) for n in names if n.endswith(".jsonl")]
        known = {path: rest for path, *rest in self.db.read("SELECT path, ino, pos, conv, mtime, tail FROM call_files")}
        for f in sorted(files):
            if self._closed:
                return True
            try:
                st = f.lstat()
                if not stat.S_ISREG(st.st_mode):
                    continue                       # 링크는 따라가지 않는다 - 다른 파일(인증 등)을 가리킬 수 있다
                ino, pos, conv, mtime, tail = known.get(_key(f), (0, 0, None, 0, ""))
                if st.st_mtime < since or (ino, pos, mtime) == (st.st_ino, st.st_size, st.st_mtime_ns):
                    continue
                with open(f, "rb") as fh:
                    # 크기는 그대로인데 고친 시각이 다르면 덧붙인 것이 아니라 고쳐 쓴 것이다
                    if pos and (ino != st.st_ino or pos >= st.st_size or _tail(fh, pos) != tail):
                        self._forget(conv, moved=True)
                        pos, conv = 0, None
                    self._read_session(f, fh, st, pos, conv)
            except FileNotFoundError:
                continue
            except OSError:
                lost += 1
        self.relink()
        if lost and self.sessions_ok:
            log.warning("codex 세션 기록의 파일이나 폴더 %d개를 열지 못했습니다", lost)
        return not lost

    def _forget(self, conv: str | None, moved: bool = False) -> None:
        """그 대화의 응답에서 얻은 창을 버리고, 세션 기록을 다음 번에 처음부터 읽는다. moved: 파일이 바뀌어 폴더도 버린다."""
        if conv is None:
            return
        with self.db.write() as conn:
            ats = [r[0] for r in conn.execute("SELECT at FROM call_log WHERE conv = ? AND win IS NOT NULL", (conv,))]
            conn.execute("UPDATE call_log SET win = NULL WHERE conv = ?", (conv,))
            if moved:
                conn.execute("DELETE FROM call_sessions WHERE conv = ?", (conv,))
            conn.execute("DELETE FROM call_files WHERE conv = ?", (conv,))
        self._behind = True
        self.cells.note(ats)
        with self.cells.lock:
            self._convs = None
            self.cells.names_rev += 1

    def _read_session(self, path: Path, fh: Any, st: os.stat_result, pos: int, conv: str | None) -> None:
        now = time.time()
        session, seen = None, []
        fh.seek(pos)
        if not pos:
            raw = fh.readline()
            if not raw.endswith(b"\n"):
                self._behind = self._behind or now - st.st_mtime < LATE      # 쓰는 중이다 - 다음에 다시 본다
                return
            pos = len(raw)
            try:
                p = json.loads(raw)["payload"]
                root, sid = p.get("session_id") or p["id"], p["id"]
                conv = digest(root)[:32]
                cwd, creator, began = p.get("cwd"), p.get("creator_account_id"), _stamp(p.get("timestamp"))
                digest("%s %s" % (root, cwd))      # 저장할 수 없는 글자가 있으면 ValueError
                if not re.fullmatch(r"[\w-]{1,80}", root):
                    raise ValueError("세션 ID가 아닙니다")
                cwd = MAIL_RE.sub("(메일)", cwd) if isinstance(cwd, str) else None
                session = (conv, GPT, root, cwd, int(began) if began else None,
                           digest(creator) if isinstance(creator, str) and creator else None, int(root == sid))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                conv = None                        # 첫 줄의 형식이 다르다 - 이 파일의 요청은 "대화 기록 없음"으로 남는다
        fh.seek(pos)
        for raw in fh:
            if not raw.endswith(b"\n"):
                self._behind = self._behind or now - st.st_mtime < LATE
                break
            got = _response(raw) if conv and b'"token_count"' in raw else None
            if got:
                seen.append((pos, *got))
            pos += len(raw)
        ats, st = [], os.fstat(fh.fileno())        # 읽는 사이에 붙은 줄은 크기가 달라 다음 번에 읽는다
        with self.db.write() as conn:
            if session:
                conn.execute(
                    "INSERT INTO call_sessions (conv, kind, sid, cwd, started, creator, root) VALUES (?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(conv) DO UPDATE SET sid=excluded.sid, cwd=excluded.cwd, started=excluded.started,"
                    " creator=excluded.creator, root=excluded.root WHERE excluded.root > call_sessions.root", session)
            for start, at, total, cached, out, win in seen:
                rows = conn.execute(
                    "SELECT rowid, at, win FROM call_log WHERE conv = ? AND at BETWEEN ? AND ?"
                    " AND input + cache_read + cache_write = ? AND cache_read = ? AND output = ? AND kind = ? LIMIT 2",
                    (conv, int(at) - MATCH_BACK, int(at) + 5, total, cached, out, GPT)).fetchall()
                if len(rows) == 1:                 # 둘이면 어느 요청의 응답인지 모른다
                    row, when, old = rows[0]
                    if old is None or old and abs(old - win) > 2:         # 다른 창을 말하는 응답이 또 있으면 0(어긋남)으로 둔다
                        conn.execute("UPDATE call_log SET win = ? WHERE rowid = ?", (win if old is None else 0, row))
                        ats.append(when)
                elif not rows and at > now - LATE:
                    pos, self._behind = start, True        # 요청 기록이 아직 안 왔다 - 여기부터 다시 읽는다
                    break
            conn.execute("INSERT OR REPLACE INTO call_files (path, ino, pos, conv, mtime, tail) VALUES (?, ?, ?, ?, ?, ?)",
                         (_key(path), st.st_ino, pos, conv, st.st_mtime_ns, _tail(fh, pos)))
        self.cells.note(ats)
        if session:
            with self.cells.lock:
                self._convs = None
                self.cells.names_rev += 1

    # -- 계정 잇기
    def relink(self) -> None:
        """(계정 표시, 주간 창) -> 카드 id. 같은 계정이라고 볼 근거끼리 묶고, 카드가 하나만 든 묶음만 그 카드로 본다.

        잇는 근거: 요청의 계정 표시와 그 응답의 주간 창 / 카드가 조회한 주간 창.
        버리는 근거: 표시 없는 요청(codex 본 계정)으로 시작한 세션을 만든 계정이 둘인 창, 또는 그 계정이 카드의 계정이 아닌 창.
        세션을 만든 계정(카드의 계정 id 와 같은 chatgpt_account_id)으로 잇지는 않는다. 만든 뒤에 계정을 바꿨을 수 있다.
        """
        makers: dict[int, set[str]] = {}
        for win, creator in self.db.read(
                "SELECT DISTINCT l.win, s.creator FROM call_sessions s JOIN call_log l ON l.conv = s.conv"
                " WHERE s.creator IS NOT NULL AND l.kind = ? AND l.mark = '' AND l.win > 0"
                " AND l.at BETWEEN s.started - 5 AND s.started + ?"
                " AND l.at = (SELECT MIN(at) FROM call_log WHERE conv = s.conv)", (GPT, FIRST_CALL)):
            makers.setdefault(win, set()).add(creator)
        marks = self.db.read("SELECT DISTINCT mark, win FROM call_log WHERE kind = ? AND win > 0", (GPT,))
        seen = self.db.read("SELECT acct, win FROM call_windows")
        cards: dict[str, str | None] = {}
        for pid, acct, _win in self._cards or ():
            cards[acct] = None if acct in cards else pid       # 두 카드의 계정 id 가 같으면 가를 근거가 없다
        wins = {win for _mark, win in marks if len(makers.get(win, ())) < 2}
        while True:
            groups = self._groups(marks, seen, wins)
            odd = {win for g in groups if len(g["card"]) == 1 for win in g["win"] if makers.get(win, set()) - g["card"]}
            if not odd:
                break
            wins -= odd                            # 어긋난 창을 빼고 다시 묶는다
        out: dict[tuple, str] = {}
        for g in groups:
            pid = cards.get(next(iter(g["card"]))) if len(g["card"]) == 1 else None
            if pid:
                out.update({(kind, x): pid for kind in ("mark", "win") for x in g[kind]})
        if out != self._links:
            self._links = out
            self.links_rev += 1

    @staticmethod
    def _groups(marks: list[tuple], seen: list[tuple], wins: set[int]) -> list[dict[str, set]]:
        """이어진 것끼리의 묶음: {"card": 계정들, "mark": 표시들, "win": 창들}. wins 에 든 창만 쓴다."""
        up: dict[tuple, tuple] = {}

        def find(x: tuple) -> tuple:
            while up.setdefault(x, x) != x:
                x = up[x]
            return x

        for mark, win in marks:
            if win in wins:
                up[find(("win", win))] = find(("mark", mark) if mark else ("win", win))
        for acct, win in seen:
            for near in {win + d for d in range(-2, 3)} & wins:      # 조회마다 초 단위로 조금 흔들린다
                up[find(("card", acct))] = find(("win", near))
        groups: dict[tuple, dict[str, set]] = {}
        for x in list(up):
            groups.setdefault(find(x), {"card": set(), "mark": set(), "win": set()})[x[0]].add(x[1])
        return list(groups.values())

    def card_of(self, mark: str, win: int | None) -> str:
        if win == 0:                               # 응답끼리 어긋난 요청은 표시가 있어도 믿지 않는다
            return UNKNOWN
        return self._links.get(("mark", mark) if mark else ("win", win), UNKNOWN)

    # -- 화면
    def _shown(self) -> str:
        return "reading" if self.state == "ok" and not self._scanned else self.state

    def version(self) -> tuple:
        agy, who = self.agy, self.callers
        return (self.cells.sync(), self.cells.names_rev, self.links_rev, self._shown(), self.sessions_ok,
                tuple(c[0] for c in self._cards or ()), agy and (agy.state, agy.folders_ok, agy.rev), who and (who.rev, who.ok))

    def where(self, conv: str) -> tuple[str | None, str | None, tuple[str, str] | None]:
        """대화 -> (세션, 폴더, (부른 세션, 등급) | None). self.cells.lock 을 잡고 부른다."""
        marks = (self.cells.names_rev, self.agy and self.agy.rev)
        if self._convs is None or self._convs[0] != marks:
            self._convs = marks, {c: rest for c, *rest in self.db.read("SELECT conv, sid, cwd FROM call_sessions")}
        sid, cwd = self._convs[1].get(conv) or (None, None)
        return sid, cwd, self.callers.of(conv) if self.callers is not None else None

    def _place(self, projects: Any, conv: str, client: str, at: int, tool: Callable[[str], str]) -> tuple[dict, str, str | None]:
        """대화 -> (프로젝트, 부른 곳을 어떻게 알았나(실측 | 추정 | 모름), 부른 봇)."""
        sid, cwd, who = self.where(conv)
        nolog = {"kind": "nolog", "key": "nolog:" + client, "label": self.names.NO_LOG + " · " + tool(client)}
        own = projects.resolve(sid, cwd, at, start=cwd) if sid else nolog
        if own["kind"] == "bot" or sid and projects.parent_of(sid, cwd):
            return own, self.names.GRADES[0], own.get("via")       # 폴더나 Orca 의 기록이 말해 준다
        if who is None:
            return own, self.names.GRADES[2], None
        p = projects.resolve(sid, cwd, at, start=cwd, parent=who[0])
        if p["kind"] in ("none", "temp"):
            p = own                                # 부른 세션도 이름 있는 곳에 있지 않다
        elif p["kind"] == "bot":
            return p, who[1], None                 # 줄 이름이 이미 그 봇이다
        return p, who[1], p.get("via")

    def source(self, usage: Any, kind: str, since: int, until: int) -> dict:
        oldest = self.db.read("SELECT MIN(at) FROM call_log WHERE kind = ?", (kind,))[0][0]
        lost = sum(a[0] for a in usage("?" + (AGY if kind == AGY else "")).span(since, until).values())
        if kind == AGY:
            agy = self.agy
            shown = (agy.state, agy.read_at, agy.folders_ok) if agy else ("off", None, True)
        else:
            shown = (self._shown(), self.read_at, self.sessions_ok)
        return {"state": shown[0], "read_at": shown[1], "since": oldest, "bad_lines": lost, "sessions_ok": shown[2]}

    def view(self, projects: Any, pid: str | None, days: int, tool: Callable[[str], str], now: int) -> dict:
        """pid 가 없으면 카드마다의 합계만, 있으면 그 카드의 프로젝트별 표와 모델별 표까지."""
        since, until = now - days * 86400, now + 86400      # 시계가 조금 앞선 기록까지. 클로드 쪽 집계와 같은 끝이다
        with self.cells.lock:
            self.cells.sync()

            def usage(kind: str) -> Any:
                return self.cells.view(kind, since)

            keys, kinds = self.cells.keys, (GPT, AGY) if pid is None else (AGY if pid == AGY else GPT,)
            sums = {p: _blank() for p in [c[0] for c in self._cards or ()] + [UNKNOWN] + [AGY] * (self.agy is not None)}
            places: dict[str, dict] = {}
            models: dict[str, dict] = {}
            grades = dict.fromkeys(self.names.GRADES, 0)
            for kind in kinds:
                calls = usage(kind)
                for k, total in calls.span(since, until).items():
                    mark, win, conv, client, model, used, priced = keys[k]
                    card = AGY if kind == AGY else self.card_of(mark, win)
                    _bump(sums.setdefault(card, _blank()), total, used, priced)
                    if card != pid:
                        continue
                    _bump(models.setdefault(model, _blank(model=model)), total, used, priced)
                    # 봇 폴더의 주인이 도중에 바뀌었으면 요청마다 가른다
                    for a in calls.messages(k, since, until) if projects.turns(total[6], total[7]) else (total,):
                        p, grade, bot = self._place(projects, conv, client, a[6], tool)
                        row = places.setdefault(p["key"], _blank(
                            project=p["label"], key=p["key"], kind=p["kind"], hint=p.get("hint"), task=p.get("task"),
                            callers={}, guessed=0))
                        _bump(row, a, used, priced)
                        grades[grade] += a[0]
                        if grade == self.names.GRADES[1] and p["key"].endswith("|headless"):
                            row["guessed"] += a[0]
                        if bot:
                            row["callers"][bot, grade] = row["callers"].get((bot, grade), 0) + a[0]
            sources = {kind: self.source(usage, kind, since, until) for kind in kinds}
            linked = sorted({*self._links.values(), *([AGY] if sources.get(AGY, {}).get("since") else [])})
        out = {"ok": True, "days": days, "linked": linked}
        if pid is None:
            return dict(out, sources=sources, source=sources[GPT], totals=sums)      # source 는 열려 있던 옛 화면이 읽는다
        for row in places.values():
            row["callers"] = [{"bot": b, "grade": g} for b, g in sorted(row["callers"], key=lambda x: -row["callers"][x])]
        rows = sorted(places.values(), key=lambda r: (-r["cost"], -_all(r), -r["requests"]))
        self.names.distinct_labels(rows)
        for row in rows:                           # 묶음 키와 덧붙임은 전체 경로라 응답에 싣지 않는다
            del row["key"], row["hint"]
        return dict(out, provider=pid, source=sources[kinds[0]], prices=PRICES_FROM[kinds[0]], summary=sums.get(pid) or _blank(),
                    projects=rows, grades=grades, callers_ok=self.callers is None or self.callers.ok,
                    models=sorted(models.values(), key=lambda r: (-r["cost"], -_all(r), -r["requests"])))


def _blank(**names: Any) -> dict:
    """requests = 요청 수, unpriced = 단가를 몰라 금액에 없는 토큰, rough = 추정이 섞인 요청, silent = 토큰 기록이 없는 요청,
    unread = 토큰 칸을 못 읽은 요청."""
    return dict(names, requests=0, input=0, output=0, cache_create=0, cache_read=0, cost=0.0,
                unpriced=0, rough=0, silent=0, unread=0)


def _all(row: dict) -> int:
    return row["input"] + row["output"] + row["cache_create"] + row["cache_read"]


def _bump(row: dict, a: list, used: str, priced: bool) -> None:
    for n, name in enumerate(("requests", "input", "output", "cache_create", "cache_read", "cost")):
        row[name] += a[n]
    if not priced:
        row["unpriced"] += sum(a[1:5])
    name = {"est": "rough", "none": "silent", "bad": "unread"}.get(used)
    if name:
        row[name] += a[0]
