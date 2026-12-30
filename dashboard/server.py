#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""cct 대시보드 백엔드 (WP2).

실행:
    uv run --script dashboard/server.py --bind 127.0.0.1 --port 8790
    uv run --script dashboard/server.py --fake --port 8799   # 픽스처 모드(실프로브 0회)

원칙(PLAN.md 6 양보 불가):
- 표준 라이브러리만 쓴다(의존성 0).
- 토큰 값은 응답·로그·예외 메시지·argv 어디에도 남기지 않는다. cct 로는 stdin 으로만 넘긴다.
- 127.0.0.1 바인드만 허용한다. 테일넷 노출은 tailscale serve 가 맡는다.
- 쓰기 엔드포인트(add/rm/rename/hide/card-order)는 X-CCT-Write: 1 헤더가 없으면 403.
- 자동갱신 하한 15분은 서버가 강제한다. 기동 직후 자동 프로브는 하지 않는다.

HTTP 응답 형태(프론트 WP3 계약):
- 성공 2xx: {"ok": true, "state": {...PLAN 4.3 스키마...}, ...엔드포인트별 부가 필드}
- 실패 4xx/5xx: {"error": {"code": "<snake_case>", "message": "<한국어>"}}
"""

from __future__ import annotations

import argparse
import bisect
import functools
import gzip
import hashlib
import json
import logging
import math
import mimetypes
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import parse_qs, urlsplit

VERSION = "0.4.0"

# 정책 상수
FLOOR_MIN = 15          # 자동갱신 하한(분). 서버가 강제한다.
DEFAULT_AUTO_MIN = 30   # 자동갱신 기본값(분)
COOLDOWN_SEC = 60       # 같은 라벨 재프로브 최소 간격(초)
LOG_MAX = 200           # 실행 로그 보관 수
LOG_MERGE = ("cct usage", "provider usage")   # 되풀이되는 조회 - 같은 결과면 하루 한 줄로 합친다
SLOW_REQUEST_MS = 2000  # 이보다 오래 걸린 읽기는 접근 로그에 남긴다
SLOW_SCAN_SEC = 10      # 이보다 오래 걸린 토큰 스캔은 요약을 남긴다
LIVE_STALE_SEC = 600    # statusline 캐시가 이보다 오래되면 stale
SNAPSHOT_TTL = 5.0      # 셸 명령으로 읽는 값(status/doctor/ls, proxy, fallback, services)을 다시 읽는 간격(초)
VIEW_TTL = 30           # 만들어 둔 응답의 수명(초). 자료가 그대로여도 '최근 7일'의 앞 끝은 움직인다
VIEWED_SEC = 180        # 이 안에 누가 본 화면만 미리 만든다
MAX_BODY = 64 * 1024    # 요청 바디 상한
# 수집 중에 지우거나 이름·토큰을 바꾸면 늦게 끝난 프로브가 옛 계정의 값을 그 라벨에 남긴다
PROBING_MSG = "'%s' 를 갱신하는 중입니다 - 끝난 뒤 다시 시도하세요"
PROBE_WORKERS = 10      # usage 프로브 병렬도 - 답이 없는 계정 몇이 자리를 오래 잡아도 나머지가 줄을 서지 않게

# 갱신을 누르면 묻기 전에 이미 아는 값부터 본다
HEADER_FRESH_SEC = 60   # 프록시 헤더 값이 이 안이면 새로 묻지 않는다(COOLDOWN_SEC 과 같은 기준. 같은 때의 직접 조회와 값이 같다)
SIDE_FRESH_SEC = 900    # 헤더에 없는 창(7f)은 전체 갱신에서 이만큼까지 그대로 둔다. 카드를 직접 누르면 HEADER_FRESH_SEC
INVALID_RETRY_SEC = 86400   # 토큰이 그대로여도 하루에 한 번은 다시 묻는다(잠깐의 401 이 영영 남지 않게)
WATCH_SEC = 25          # /api/watch 가 바뀜을 기다리는 최대 시간
FOLLOW_SEC = 0.25       # 보는 화면이 있을 때 프록시 기록 파일을 확인하는 간격
FOLLOW_GAP_SEC = 1.0    # 그 기록을 적재하는 최소 간격
AGE_PUSH_SEC = 5        # 값은 그대로고 잰 시각만 새로울 때 화면에 알리는 최소 간격
PREFETCH_SEC = 120      # 화면을 쓰는 동안 사용량을 쓰지 않는 조회(GPT, Grok, agy)를 미리 하는 간격
PREFETCH_MAX_GAP = 3600     # 실패가 이어지면 간격을 두 배씩 늘려 여기까지
PREFETCH_DAY_MAX = 80      # 미리 하는 조회의 하루 상한(칸 하나 = 1회). 그날 묻지 않고 넘긴 프로브 수도 넘지 않는다 - 외부 조회 합이 늘지 않게

# cct 호출 타임아웃(초)
TIMEOUT_USAGE = 60      # curl 25초 x 2 + 여유
TIMEOUT_CHECK = 45
TIMEOUT_DEFAULT = 15

# 프로브 1회 토큰: 입력 + 출력 1 (입력은 2026-12-29 count_tokens 실측. 프리미엄 32, 폴백 10)
TOK_PER_USAGE = 33
TOK_PER_FALLBACK = 11
TOK_PER_CHECK = 1

# 히스토리·알림·토큰 분석 (0.2.0)
HIST_RETAIN_DAYS = 90        # 사용률 히스토리 보관 일수
HIST_MAX_POINTS = 240        # /api/history 라벨당 최대 점 수(초과 시 버킷 평균)
ALERT_WARN_DEFAULT = 65      # 주의 임계(%) - 프론트 색 임계와 같은 기본값
ALERT_CRIT_DEFAULT = 90      # 위험 임계(%)
ALERT_EVENTS_MAX = 50        # 알림 이력 보관 수
NOTIFY_DEFAULT = "crit"      # macOS 알림 수준: off | crit | warn
NOTIFY_LEVELS = ("off", "crit", "warn")
ALERT_RANK = {"warn": 1, "crit": 2}
TOKENS_RESCAN_SEC = 600      # JSONL 재스캔 최소 간격(초)
TOKENS_DAYS_MAX = 120        # /api/tokens 조회 상한(일)
TOKENS_DAYS_DEFAULT = 30

TOKEN_RE = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
LS_RE = re.compile(r"^\s*cct (\S+)(\s+\(비어있음\))?(\s+← 활성)?\s*$")
DOCTOR_RE = re.compile(r"^(PASS|WARN|FAIL) (.+)$")
LABEL_RE = re.compile(r"^[a-z0-9_]+$")
SESSION_RE = re.compile(r"^[A-Za-z0-9-]{1,80}$")
RUN_RE = re.compile(r"^[0-9a-f]{16}$")      # cct 폴백 런 ID

# cct 예약어(라벨로 쓸 수 없다). use 는 WP1 에서 추가되는 서브커맨드다.
RESERVED = {
    "help", "ls", "list", "add", "run", "rm", "rename", "status", "doctor",
    "check", "fp", "who", "usage", "off", "active", "refresh", "use", "fallback", "proxy",
}
PROXY_DEVICE_RE = re.compile(r"^[a-z0-9-]{1,32}$")
PROXY_CLIENT_RE = re.compile(r"^[a-z0-9:._-]{1,32}$")   # cct-proxy.py CLIENT_RE 와 같다
# 프록시가 기록한 클라이언트 종류(cct-proxy.py client_kind) -> 화면 이름. 표에 없는 cc:<entrypoint> 는 그 이름,
# 그 밖(UA 제품 이름)은 그대로. cc-compat = Claude CLI UA 를 흉내 내되 세션 헤더가 없는 도구(실측은 gjc 뿐, 같은 모양의 다른 도구도 여기 묶인다) - 더 나누지 않는다.
CLIENT_NAMES = {"cc:cli": "Claude CLI", "cc:sdk-cli": "Claude CLI -p", "cc:orca": "Orca",
                "cc:sdk-py": "Agent SDK", "cc:sdk-ts": "Agent SDK", "cc-compat": "Claude 호환(gjc 등)",
                "codex_exec": "codex exec", "codex_cli": "Codex CLI", "orca_desktop": "Orca"}


def client_name(client: str | None) -> str | None:
    if not client:
        return None
    if client in CLIENT_NAMES:
        return CLIENT_NAMES[client]
    return client[3:] if client.startswith("cc:") else client


def device_id(raw: Any) -> str:
    """cct-proxy.py load_config 와 같은 규칙의 기기 이름(설정에 device 가 없으면 호스트명에서)."""
    if not isinstance(raw, str) or not raw:
        raw = socket.gethostname().split(".")[0].lower()
    return re.sub(r"[^a-z0-9-]", "-", raw.lower())[:32].strip("-") or "device"

# statusline 캐시에서 읽어도 되는 최상위 필드만(경로·세션 식별자 노출 금지, PLAN 2.3)
LIVE_KEYS = ("rate_limits", "model", "context_window", "cost", "version")

log = logging.getLogger("cct-dash")


def _load_sibling(name: str, filename: str):
    """옆 파일(providers.py, projects.py, cells.py, published.py, calls.py, callers.py, work.py)을 파일 경로로 로드한다.

    server.py 자체가 importlib 로 로드되는 테스트 환경에서도 sys.path 에
    의존하지 않도록 같은 방식으로 옆 파일을 읽는다. 이미 로드돼 있으면 재사용.
    """
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).resolve().parent / filename
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pv = _load_sibling("cct_dash_providers", "providers.py")
pj = _load_sibling("cct_dash_projects", "projects.py")
cl = _load_sibling("cct_dash_cells", "cells.py")
pb = _load_sibling("cct_dash_published", "published.py")
ca = _load_sibling("cct_dash_calls", "calls.py")
wh = _load_sibling("cct_dash_callers", "callers.py")
wk = _load_sibling("cct_dash_work", "work.py")


def mask(text: str) -> str:
    """토큰 형태 문자열을 가린다. 저장·로그·응답 직전에 항상 통과시킨다."""
    if not text:
        return ""
    return TOKEN_RE.sub("sk-ant-***", text)


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def now_i() -> int:
    return int(time.time())


def today_str() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


CARD_ORDER_MAX = 200


def clean_card_order(labels: list) -> list[str]:
    """카드 순서 목록에서 형식이 틀린 값과 중복을 빼고 앞에서부터 CARD_ORDER_MAX 개만 남긴다."""
    out: list[str] = []
    for label in labels:
        if isinstance(label, str) and LABEL_RE.match(label) and label not in out:
            out.append(label)
    return out[:CARD_ORDER_MAX]


def label_format_ok(label: Any) -> bool:
    """지갑에 이미 있는 라벨을 가리킬 때의 검사 - 형식만 본다(예약어가 되기 전에 등록한 라벨도 통과)."""
    return isinstance(label, str) and bool(LABEL_RE.match(label))


def valid_label(label: Any) -> bool:
    """새로 등록할 수 있는 라벨인지 - 형식과 예약어를 함께 본다."""
    return isinstance(label, str) and bool(LABEL_RE.match(label)) and label not in RESERVED


# 조회 실패의 원인별 문구. 할 일이 서로 달라 뭉뚱그리지 않는다(401 만 토큰 문제다).
PROBE_FAIL_TEXT = {
    "token_invalid": "토큰 무효(401) - 다시 발급해 교체",
    "no_response": "사용률을 재지 못함 - 토큰이 무효인지는 확인 못 함",
    "parse_error": "조회 출력 해석 실패 - 서버 로그 확인",
}


def alert_text(item: dict) -> str:
    """알림 센터·이력용 한 줄. 라벨·창·퍼센트만 담는다(토큰·경로 없음)."""
    label, win, level = item.get("label"), item.get("win"), item.get("level")
    if win == "probe":
        text = PROBE_FAIL_TEXT.get(item.get("status"), PROBE_FAIL_TEXT["no_response"])
        return "%s %s" % (label, text) + (" (%s)" % item["code"] if item.get("code") else "")
    util = item.get("util")
    pct = ("%d%%" % round(util * 100)) if isinstance(util, (int, float)) else "-"
    if item.get("status") == "rejected":
        return "%s %s 창 차단(rejected) - 리셋까지 대기" % (label, win)
    kind = "위험" if level == "crit" else "주의"
    return "%s %s %s - %s 임계 초과" % (label, win, pct, kind)


# ---------------------------------------------------------------- 파서

def parse_status(text: str) -> dict:
    """cct status 의 'key: value' 줄을 PLAN 4.3 status 객체로."""
    out: dict[str, Any] = {
        "wallet": None, "mode": None, "accounts": None, "active": None,
        "default": None, "sticky": None, "claude": None, "claude_version": None,
    }
    for line in strip_ansi(text).splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "claude-version":
            key = "claude_version"
        if key not in out:
            continue
        if key == "accounts" and value.isdigit():
            out[key] = int(value)
        else:
            out[key] = value
    return out


def parse_doctor(text: str) -> list[dict]:
    """cct doctor 의 'PASS|WARN|FAIL <area>: <message>' 줄 목록."""
    items = []
    for line in strip_ansi(text).splitlines():
        m = DOCTOR_RE.match(line.strip())
        if m:
            items.append({"lv": m.group(1), "msg": m.group(2).strip()})
    return items


def parse_ls(text: str) -> list[dict]:
    """cct ls 의 비 TTY 출력을 [{label, has_token, active}] 로."""
    entries = []
    for line in strip_ansi(text).splitlines():
        m = LS_RE.match(line.rstrip())
        if not m:
            continue
        entries.append({
            "label": m.group(1),
            "has_token": m.group(2) is None,
            "active": m.group(3) is not None,
        })
    return entries


def parse_json_tail(text: str) -> dict | None:
    """cct --json 출력의 마지막 비지 않은 줄을 JSON 객체로. 실패하면 None."""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    if not lines:
        return None
    try:
        obj = json.loads(lines[-1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def parse_usage_line(text: str, label: str) -> dict:
    """cct usage --json 의 NDJSON 첫 줄을 파싱한다. 실패하면 state=parse_error."""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            break
        if not isinstance(obj, dict):
            break
        obj.setdefault("label", label)
        obj.setdefault("state", "parse_error")
        obj.setdefault("org", None)
        obj.setdefault("now", now_i())
        obj.setdefault("probe", None)
        obj.setdefault("windows", None)
        return obj
    return {
        "label": label, "state": "parse_error", "org": None, "now": now_i(),
        "probe": None, "windows": None,
    }


def read_live(path: str | Path, fake: bool = False) -> dict:
    """statusline 캐시를 화이트리스트 필드만 읽는다(경로·세션 식별자 제외).

    파일이 없거나 깨졌으면 같은 키를 가진 빈 객체를 돌려준다(프론트 분기 단순화).
    """
    empty = {
        "at": None, "stale": True, "label_guess": None, "model": None,
        "context_pct": None, "cost_usd": None, "five_hour": None, "seven_day": None,
    }
    try:
        p = Path(path)
        raw = json.loads(p.read_text(encoding="utf-8"))
        mtime = int(p.stat().st_mtime)
    except (OSError, ValueError):
        return empty
    if not isinstance(raw, dict):
        return empty
    data = {k: raw.get(k) for k in LIVE_KEYS}
    rl = data.get("rate_limits") or {}
    if not isinstance(rl, dict):
        rl = {}
    delta = 0
    at = mtime
    if fake:
        # 픽스처 모드: 리셋 시각을 현재 시각 기준으로 옮겨 화면이 그럴듯하게 보이도록 한다.
        base = raw.get("_fixture_now")
        if isinstance(base, int) and base > 0:
            delta = now_i() - base
        at = now_i() - 40

    def window(key: str):
        w = rl.get(key)
        if not isinstance(w, dict):
            return None
        reset = w.get("resets_at")
        if isinstance(reset, int):
            reset += delta
        return {"used_percentage": w.get("used_percentage"), "resets_at": reset}

    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    ctx = data.get("context_window") if isinstance(data.get("context_window"), dict) else {}
    cost = data.get("cost") if isinstance(data.get("cost"), dict) else {}
    return {
        "at": at,
        "stale": (now_i() - at) > LIVE_STALE_SEC,
        "label_guess": None,  # 호출자가 status.active 로 채운다
        "model": model.get("display_name"),
        "context_pct": ctx.get("used_percentage"),
        "cost_usd": cost.get("total_cost_usd"),
        "five_hour": window("five_hour"),
        "seven_day": window("seven_day"),
    }


# ---------------------------------------------------------------- 히스토리·토큰 저장소

# 모델 단가 (USD / MTok). 날짜 같은 꼬리를 떼고 최장 프리픽스로 찾는다(price_match)
# (claude-opus-4-5-20251101 -> claude-opus-4-5).
# 세대가 바뀌면 단가도 바뀌므로 새 모델은 값이 옛 항목과 같아도 꼭 자기 항목을 둔다 - 없으면 짧은
# 프리픽스(claude-opus-5-7 -> claude-opus-5)의 옛 단가로 계산되고 화면에 "추정"으로 표시된다(estimated_from).
# 캐시 쓰기는 5m(1.25x input)/1h(2x input)를 분리 과금한다 - 실측상 cache write 의
# 85~100% 가 1h 라서 5m 단가 일괄 적용(ccusage/LiteLLM 방식)은 큰 과소평가가 된다.
# long: 프롬프트(input+캐시 쓰기+캐시 읽기)가 over 토큰을 넘는 요청에 쓰는 단가(Haiku 5.5).
# 단가표가 바뀌면 pricing_version 이 달라져 다음 스캔에서 전체 재집계된다.
# 출처: https://platform.claude.com/docs/en/about-claude/pricing (2026-12-27 원문 확인).
#       Mythos 계열은 모델 ID 공시를 못 찾아 넣지 않았다.
def _p(inp: float, out: float, read: float) -> dict[str, float]:
    return {"input": inp, "output": out, "cache_write_5m": inp * 1.25,
            "cache_write_1h": inp * 2, "cache_read": read}


PRICING: dict[str, dict[str, Any]] = {
    "claude-fable-5-2": _p(8.0, 40.0, 0.2),
    "claude-fable-5-1": _p(10.0, 50.0, 0.25),
    "claude-fable-5": _p(10.0, 50.0, 1.0),
    "claude-opus-5-6": _p(4.0, 20.0, 0.2),
    "claude-opus-5-5": _p(4.0, 20.0, 0.2),
    "claude-opus-5": _p(5.0, 25.0, 0.5),
    "claude-opus-4-8": _p(5.0, 25.0, 0.5),
    "claude-opus-4-7": _p(5.0, 25.0, 0.5),
    "claude-opus-4-6": _p(5.0, 25.0, 0.5),
    "claude-opus-4-5": _p(5.0, 25.0, 0.5),
    "claude-opus-4-1": _p(15.0, 75.0, 1.5),
    "claude-opus-4": _p(15.0, 75.0, 1.5),
    "claude-sonnet-5-6": _p(2.0, 10.0, 0.1),
    "claude-sonnet-5-5": _p(2.0, 10.0, 0.1),
    "claude-sonnet-5": _p(2.0, 10.0, 0.2),
    "claude-sonnet-4-6": _p(3.0, 15.0, 0.3),
    "claude-sonnet-4-5": _p(3.0, 15.0, 0.3),
    "claude-sonnet-4": _p(3.0, 15.0, 0.3),
    "claude-haiku-5-5": {**_p(0.1, 0.5, 0.01), "long": {"over": 100_000, **_p(0.5, 2.5, 0.05)}},
    "claude-haiku-4-5": _p(1.0, 5.0, 0.1),
}


PLAN_USD_MAX = 10000          # 계정 월 구독료 입력 상한(USD)


def valid_plan_usd(v: Any) -> bool:
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and 0 < v <= PLAN_USD_MAX)


def month_start(now: int) -> int:
    """로컬 타임존 기준 이번 달 1일 0시(epoch)."""
    t = time.localtime(now)
    return int(time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1)))


# 3: 세션 제목·브랜치, 4: 중복 키는 완성본(출력이 큰 쪽), 5: 폴더 전체 경로(cwd) - 올리면 비용 재계산과 로그 재스캔
TOKENS_SCHEMA = 5
ACCOUNT_BUCKET_SEC = 900       # 계정 상세 타임라인 막대 1칸(15분)
WINDOW_5H_SEC = 5 * 3600


def pricing_version() -> str:
    """단가표 지문. 값이 바뀌면 토큰 집계를 처음부터 다시 만든다."""
    # 스키마 버전도 섞는다 - 행 모양이 바뀌면(2: at·session·project 추가) 전체 재집계.
    payload = json.dumps({"pricing": PRICING, "schema": TOKENS_SCHEMA}, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


# 모델 ID 끝에 이것이 붙어도 같은 버전이다: -0 별칭, 날짜(-20251001, @20251001), -latest, [1m]
SAME_VERSION_RE = re.compile(r"(-0)?([-@]\d{8}|-latest)?(\[1m\])?$")


@functools.lru_cache(maxsize=512)          # 모델은 몇 가지뿐인데 메시지마다 묻는다. 단가표는 실행 중 바뀌지 않는다
def price_match(model: str) -> tuple[str | None, bool]:
    """(단가표 항목 이름, 추정 여부). 가장 긴 프리픽스가 이기고, 이름이 항목과 똑같지 않으면 추정이다.

    같은 버전 표기는 먼저 떼어 낸다 - claude-fable-5-20260301 이 claude-fable-5-2 에 걸리지 않게.
    """
    name = SAME_VERSION_RE.sub("", model)
    key = max((k for k in PRICING if name.startswith(k)), key=len, default=None)
    return key, key is not None and key != name


def estimated_from(model: str) -> str | None:
    """자기 항목이 없어 다른 버전의 단가로 계산한 모델이면 그 항목 이름, 아니면(정확·단가 미상) None.

    저장하지 않고 읽을 때 판정한다 - 단가표에 항목을 더하면 표시도 함께 사라진다.
    """
    key, estimated = price_match(model)
    return key if estimated else None


def mark_estimate(row: dict) -> dict:
    """추정 단가 모델의 행에만 estimated_from 을 붙인다."""
    src = estimated_from(row["model"] or "")
    if src:
        row["estimated_from"] = src
    return row


def proxy_tokens(i: Any, o: Any, cr: Any, cw: Any, cw1h: Any) -> dict[str, int]:
    """프록시 요청 한 줄의 토큰. 1시간 몫을 남기지 않은 옛 줄(NULL)은 예전처럼 전부 5분 단가다 - 지난 금액이 그대로다."""
    c1h = min(int(cw1h or 0), int(cw or 0))
    return {"input": int(i or 0), "output": int(o or 0), "cache_5m": int(cw or 0) - c1h, "cache_1h": c1h,
            "cache_read": int(cr or 0)}


def entry_cost(model: str, tokens: dict[str, int], cost_usd: Any) -> float | None:
    """엔트리 1건의 비용(USD). 로그의 costUSD 를 우선하고, 없으면 단가표로 계산한다."""
    if isinstance(cost_usd, (int, float)) and not isinstance(cost_usd, bool):
        return float(cost_usd)
    key, _ = price_match(model)
    if key is None:
        return None
    price = PRICING[key]
    long = price.get("long")
    if isinstance(long, dict):
        prompt = sum(tokens.get(k, 0) for k in ("input", "cache_5m", "cache_1h", "cache_read"))
        if prompt > long.get("over", 0):
            price = long
    return (
        tokens.get("input", 0) * price.get("input", 0.0)
        + tokens.get("output", 0) * price.get("output", 0.0)
        + tokens.get("cache_5m", 0) * price.get("cache_write_5m", 0.0)
        + tokens.get("cache_1h", 0) * price.get("cache_write_1h", 0.0)
        + tokens.get("cache_read", 0) * price.get("cache_read", 0.0)
    ) / 1e6


class DashDB:
    """사용률 히스토리와 JSONL 토큰 집계 저장소(sqlite, 표준 라이브러리만).

    ":memory:" 는 연결마다 다른 DB 가 되므로 연결 1개를 락으로 감싸 공유한다.
    파일 DB 는 상태 파일과 같은 규칙으로 ~/.claude/ 아래(mode 600)에만 둔다.
    """

    def __init__(self, path: str | Path = ":memory:"):
        self.is_file = str(path) != ":memory:"
        self.links_changed = False       # 부모 세션이 새로 이어졌다 - 이름 캐시를 다시 만들 때 지운다
        self.path = str(Path(path).expanduser()) if self.is_file else ":memory:"
        self._lock = threading.RLock()
        if self.is_file:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock, self.conn:
            if self.is_file:
                self.conn.execute("PRAGMA journal_mode=WAL")
            # src = 값의 출처(probe 직접 조회 | proxy 응답 헤더 | statusline 캐시). 출처마다 따로 남겨 같은 초의
            # 다른 출처가 서로 덮지 않게 한다. 0.4 이하 DB(src 없음, PK (at, label))는 표를 다시 만들어 옮긴다 -
            # 옛 행의 출처는 알 수 없어 NULL 로 둔다.
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS history ("
                " at INTEGER NOT NULL, label TEXT NOT NULL, state TEXT,"
                " u5 REAL, u7 REAL, uf REAL, r5 INTEGER, r7 INTEGER, rf INTEGER, src TEXT,"
                " PRIMARY KEY (at, label, src))")
            hcols = {r[1] for r in self.conn.execute("PRAGMA table_info(history)")}
            if "src" not in hcols:
                # 표 바꾸기는 한 트랜잭션으로 - sqlite3 레거시 모드는 DDL 앞에서 BEGIN 을 열지 않아, 중간에 죽으면
                # 빈 새 표만 남고 다음 기동은 src 가 있어 이전을 건너뛴다.
                if self.conn.in_transaction:
                    self.conn.commit()
                self.conn.execute("BEGIN IMMEDIATE")
                self.conn.execute("DROP INDEX IF EXISTS idx_history_at")
                self.conn.execute("ALTER TABLE history RENAME TO history_old")
                self.conn.execute(
                    "CREATE TABLE history ("
                    " at INTEGER NOT NULL, label TEXT NOT NULL, state TEXT,"
                    " u5 REAL, u7 REAL, uf REAL, r5 INTEGER, r7 INTEGER, rf INTEGER, src TEXT,"
                    " PRIMARY KEY (at, label, src))")
                self.conn.execute(
                    "INSERT INTO history (at, label, state, u5, u7, uf, r5, r7, rf, src)"
                    " SELECT at, label, state, u5, u7, uf, r5, r7, rf, NULL FROM history_old")
                self.conn.execute("DROP TABLE history_old")
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_at ON history(at)")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS tokens_files ("
                " path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER)")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS tokens_entries ("
                " uniq TEXT PRIMARY KEY, date TEXT NOT NULL, model TEXT NOT NULL,"
                " input INTEGER, output INTEGER, cache_5m INTEGER, cache_1h INTEGER,"
                " cache_read INTEGER, cost REAL)")
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(tokens_entries)")}
            for col, typ in (("at", "INTEGER"), ("session", "TEXT"), ("project", "TEXT"), ("cwd", "TEXT")):
                if col not in cols:     # 0.3 이하 DB - 새 칸은 로그를 다시 읽을 때 채운다(add_entries)
                    self.conn.execute("ALTER TABLE tokens_entries ADD COLUMN %s %s" % (col, typ))
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tokens_date ON tokens_entries(date)")
            self.conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tokens_session ON tokens_entries(session)")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS limit_events ("
                " uniq TEXT PRIMARY KEY, at INTEGER, session TEXT, kind TEXT,"
                " resets_at INTEGER)")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            # 로컬 프록시 요청 로그(cct-proxy-log.jsonl) 적재본. rid = upstream request-id = 대화 기록 requestId.
            # rid 가 없는 줄은 합성 키(uniq)로 넣고 기기 몫에만 센다. 토큰 값·본문은 원래 없다.
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS proxy_requests ("
                " uniq TEXT PRIMARY KEY, rid TEXT, at INTEGER NOT NULL, label TEXT NOT NULL,"
                " device TEXT, model TEXT, mode TEXT, status INTEGER, input INTEGER, output INTEGER,"
                " cache_read INTEGER, cache_write INTEGER, u5 REAL, u7 REAL, r5 INTEGER, r7 INTEGER,"
                " s5 TEXT, s7 TEXT)")
            pcols = {r[1] for r in self.conn.execute("PRAGMA table_info(proxy_requests)")}
            added = (("dur_ms", "INTEGER"), ("client", "TEXT"), ("sid", "TEXT"), ("parent", "TEXT"),
                     ("cache_write_1h", "INTEGER"), ("err", "TEXT"))
            if any(col not in pcols for col, _typ in added):
                # 응답 시간(사용률 헤더를 받은 시각 = 끝 - dur_ms), 클라이언트 종류, 부른 세션과 그 부모 세션, 캐시 쓰기
                # 가운데 1시간 몫. 옛 행은 로그를 처음부터 다시 읽어 채운다(proxy_add 의 upsert). 로그에 값이 없는 줄과
                # 회전으로 사라진 줄의 행은 NULL 로 남는다.
                for col, typ in added:
                    if col not in pcols:
                        self.conn.execute("ALTER TABLE proxy_requests ADD COLUMN %s %s" % (col, typ))
                self.conn.execute("DELETE FROM meta WHERE key LIKE 'proxy_log_pos:%'")
                if self.conn.execute("SELECT 1 FROM proxy_requests LIMIT 1").fetchone():     # 새로 만든 DB 면 할 말이 없다
                    log.info("프록시 기록 표에 새 칸 - 로그를 처음부터 다시 읽는다")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_proxy_rid ON proxy_requests(rid)")
            # 실패한 줄만 담는다 - proxy_errors 의 조건과 글자까지 같아야 쓰인다
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_proxy_failed ON proxy_requests(at)"
                              " WHERE (status >= 400 OR err IS NOT NULL)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_proxy_label_at ON proxy_requests(label, at)")
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(tokens_entries)")}
            if "rid" not in cols:
                # requestId 는 uniq(message.id:requestId)의 뒤쪽 - 한 번 채우고 이후는 add_entries 가 채운다
                self.conn.execute("ALTER TABLE tokens_entries ADD COLUMN rid TEXT")
                self.conn.execute(
                    "UPDATE tokens_entries SET rid = substr(uniq, instr(uniq, ':') + 1)"
                    " WHERE uniq NOT LIKE 'f:%' AND instr(uniq, ':') > 0")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_tokens_rid ON tokens_entries(rid)")
            # 세션 1개의 표시 정보. title 은 Claude Code 가 붙인 세션 제목(ai-title) -
            # 대화 본문은 아니지만 내용을 요약하므로 화면에는 설정(show_titles)이 켜졌을 때만 낸다.
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS session_meta ("
                " session TEXT PRIMARY KEY, title TEXT, branch TEXT)")
            # 프로젝트 이름(projects.py). 봇·작업공간이 지워져도 이름을 알 수 있게 본 것을 남긴다.
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS project_bots ("
                " id TEXT PRIMARY KEY, folder TEXT NOT NULL, name TEXT NOT NULL, seen INTEGER)")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS project_places ("
                " path TEXT PRIMARY KEY, repo TEXT, name TEXT)")
            # 세션 -> 띄운 세션. src: orca(파견 기록) | proxy(프록시가 본 부모 표시)
            # | prompt(지시문의 코디네이터 id, 부모는 "orca:<id>")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS session_links ("
                " session TEXT PRIMARY KEY, parent TEXT NOT NULL, src TEXT NOT NULL)")
            # 대화 기록에 없는 프록시 요청의 출처표(projects.py 가 바깥 파일에서 읽는다). uniq 는 proxy_requests 와 같다.
            # grade 는 출처의 근거 등급, bot_grade 는 부른 봇의 근거 등급이다 - 둘은 다를 수 있다.
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS request_sources ("
                " uniq TEXT PRIMARY KEY, file TEXT NOT NULL, source TEXT NOT NULL, name TEXT NOT NULL,"
                " grade TEXT NOT NULL, bot TEXT, bot_grade TEXT)")
            # 시각 구간으로 읽는 길(cells.py)과 계정별 기록을 시각순으로 읽는 길
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_tokens_at ON tokens_entries(at)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_proxy_at ON proxy_requests(at)")
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_history_label ON history(label, at, src)")
        self._track_changes()
        self._data_version = self.conn.execute("PRAGMA data_version").fetchone()[0]   # 이 뒤의 남의 쓰기부터 알아챈다
        self._reader = self.conn
        self._read_lock = self._lock
        if self.is_file:
            # 읽기 전용 연결을 따로 둔다 - 수집이 큰 묶음을 쓰는 동안 화면의 읽기가 기다리지 않게(WAL)
            self._reader = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            self._reader.execute("PRAGMA query_only=1")
            self._read_lock = threading.RLock()
        if self.is_file:
            for suffix in ("", "-wal", "-shm"):
                try:
                    os.chmod(self.path + suffix, 0o600)
                except OSError:
                    pass

    # 행이 바뀌면 그 행이 속한 자리를 같은 트랜잭션에서 dirty 에 적는다(이 연결에만 있는 TEMP 표와 트리거).
    # 대화 기록과 프록시 기록은 rid 로 짝지어 귀속하므로 한쪽이 바뀌면 짝의 칸도 적는다.
    TRACKED = {
        "tokens_entries": (("at", "session", "project", "model", "input", "output", "cache_5m", "cache_1h",
                            "cache_read", "cost", "rid", "date", "cwd"),
                           ("cell", "date", "pair:proxy_requests", "gone")),
        "proxy_requests": (("at", "label", "rid", "device", "client", "mode", "model", "input", "output",
                            "cache_read", "cache_write", "cache_write_1h", "u5", "u7", "r5", "r7", "dur_ms", "sid",
                            "parent"),
                           ("cell", "pair:tokens_entries")),
        "request_sources": (("uniq", "source", "name", "grade", "bot", "bot_grade"), ("source",)),
        "history": (("at", "label", "u5", "u7", "uf", "r5", "r7", "src"), ("history",)),
        "limit_events": (("at", "session", "kind", "resets_at"), ("other",)),
        "session_meta": (("session", "title", "branch"), ("other",)),
    }

    def _track_changes(self) -> None:
        # 트리거 안의 OR IGNORE 는 바깥 문장(UPSERT, OR REPLACE)의 규칙에 덮인다 - 이미 적었는지 직접 본다
        mark = ("INSERT INTO dirty SELECT DISTINCT '%s', %s, %s FROM %s x WHERE %s"
                " AND NOT EXISTS (SELECT 1 FROM dirty d WHERE d.kind = '%s' AND d.key = %s AND d.at = %s);")

        def note(kind: str, key: str, at: str, source: str = "(SELECT 1)", where: str = "1") -> str:
            return mark % (kind, key, at, source, where, kind, key, at)

        def line(kind: str, ref: str) -> str:
            if kind.startswith("pair:"):
                return note("cell", "''", "x.at / %d" % cl.CELL, kind[5:],
                            "x.rid = %s.rid AND x.at IS NOT NULL" % ref)
            if kind == "cell":
                return note("cell", "''", "%s.at / %d" % (ref, cl.CELL), where="%s.at IS NOT NULL" % ref)
            if kind == "source":
                return note("cell", "''", "x.at / %d" % cl.CELL, "proxy_requests", "x.uniq = %s.uniq" % ref)
            if kind == "date":
                return note("date", ref + ".date", "0")
            if kind == "history":
                return note("history", ref + ".label", ref + ".at")
            return note(kind, "''", "0")

        with self._lock, self.conn:
            self.conn.execute("CREATE TEMP TABLE dirty (kind TEXT, key TEXT, at INTEGER,"
                              " PRIMARY KEY (kind, key, at)) WITHOUT ROWID")
            for table, (cols, kinds) in self.TRACKED.items():
                differs = " OR ".join("OLD.%s IS NOT NEW.%s" % (c, c) for c in cols)
                # 보관 기간이 지나 지우는 줄은 화면에 쓰지 않으므로 바뀐 것으로 치지 않는다
                old = " WHEN OLD.at >= CAST(strftime('%%s', 'now') AS INTEGER) - %d" % (HIST_RETAIN_DAYS * 86400)
                for event, cond, refs in (("INSERT", "", ("NEW",)), ("UPDATE", " WHEN " + differs, ("OLD", "NEW")),
                                          ("DELETE", old if table == "history" else "", ("OLD",))):
                    self.conn.execute("CREATE TEMP TRIGGER track_%s_%s AFTER %s ON main.%s%s BEGIN %s END" % (
                        table, event.lower(), event, table, cond, " ".join(
                            line(k, r) for r in refs for k in kinds if k != "gone" or event == "DELETE")))

    def take_dirty(self, seen: int) -> tuple[int, list[tuple]] | None:
        """지난번(seen) 뒤 바뀐 자리 (판 번호, [(종류, 이름, 시각)]). 쓰기가 없었으면 락도 잡지 않고 None."""
        if self.conn.total_changes == seen:
            return None
        with self._lock:
            rows = self.conn.execute("SELECT kind, key, at FROM dirty").fetchall()
            if rows:
                with self.conn:
                    self.conn.execute("DELETE FROM dirty")
            return self.conn.total_changes, rows

    def touched_elsewhere(self) -> bool:
        """지난번 물은 뒤 다른 연결(재시작이 겹친 옛 서버 등)이 이 DB 를 고쳤는지. 그 쓰기는 dirty 에 안 남는다."""
        with self._lock:
            now = self.conn.execute("PRAGMA data_version").fetchone()[0]
        was, self._data_version = self._data_version, now
        return was != now

    def read(self, sql: str, args: tuple = ()) -> list[tuple]:
        with self._read_lock:
            return self._reader.execute(sql, args).fetchall()

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """쓰기 한 묶음(트랜잭션 하나). calls.py 가 자기 표를 만들고 고칠 때 쓴다."""
        with self._lock, self.conn:
            yield self.conn

    def usage_rows(self, a: int, b: int) -> tuple[list[tuple], list[tuple]]:
        """a <= at < b 의 대화 기록과 프록시 기록. 서로의 짝(rid)을 붙이고 한 시점의 DB 로 읽는다.
        rid 가 같은 프록시 줄은 하나뿐이다(uniq = "r:" + rid) - 짝을 붙여도 메시지가 늘지 않는다."""
        with self._read_lock:
            if self.is_file:
                self._reader.execute("BEGIN")
            try:
                tokens = self._reader.execute(
                    "SELECT t.at, t.session, t.project, t.model, t.input, t.output, t.cache_5m, t.cache_1h,"
                    " t.cache_read, t.cost, t.cwd, p.label, p.device, p.client, p.mode"
                    " FROM tokens_entries t LEFT JOIN proxy_requests p ON p.rid = t.rid"
                    " WHERE t.at >= ? AND t.at < ? AND t.session IS NOT NULL ORDER BY t.at", (a, b)).fetchall()
                proxied = self._reader.execute(
                    "SELECT p.at, p.dur_ms, p.label, p.device, p.client, p.mode, p.model, p.input, p.output,"
                    " p.cache_read, p.cache_write, p.u5, p.u7, p.r5, p.r7,"
                    " (SELECT COALESCE(t.session, '') FROM tokens_entries t WHERE t.rid = p.rid"
                    "  ORDER BY t.rowid DESC LIMIT 1), p.cache_write_1h, p.sid, p.parent, a.source, a.name, a.grade, a.bot, a.bot_grade"
                    " FROM proxy_requests p LEFT JOIN request_sources a ON a.uniq = p.uniq"
                    " WHERE p.at >= ? AND p.at < ? ORDER BY p.at", (a, b)).fetchall()
            finally:
                if self.is_file:
                    self._reader.execute("COMMIT")
        return tokens, proxied

    def close(self) -> None:
        for lock, conn in ((self._read_lock, self._reader), (self._lock, self.conn)):
            with lock:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

    # -- meta
    def meta_get(self, key: str) -> str | None:
        rows = self.read("SELECT value FROM meta WHERE key=?", (key,))
        return rows[0][0] if rows else None

    def meta_set(self, key: str, value: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    # -- 사용률 히스토리
    def record_usage(self, label: str, usage: dict, at: int | None = None, src: str = "probe") -> None:
        """창 사용률 한 줄(src = probe | proxy | statusline). 실패 프로브는 NULL 로 남아 공백이 된다."""
        at = at or now_i()
        windows = usage.get("windows") or {}

        def pick(key: str) -> tuple[float | None, int | None]:
            w = windows.get(key)
            if not isinstance(w, dict):
                return None, None
            util = w.get("utilization")
            reset = w.get("reset")
            return (
                float(util) if isinstance(util, (int, float)) else None,
                int(reset) if isinstance(reset, int) else None,
            )

        u5, r5 = pick("5h")
        u7, r7 = pick("7d")
        uf, rf = pick("7d_oi")
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO history"
                " (at, label, state, u5, u7, uf, r5, r7, rf, src)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (at, label, usage.get("state"), u5, u7, uf, r5, r7, rf, src))
            self.conn.execute(
                "DELETE FROM history WHERE at < ?",
                (now_i() - HIST_RETAIN_DAYS * 86400,))

    def history_series(self, hours: int, max_points: int = HIST_MAX_POINTS) -> dict:
        """라벨별 [at, u5, u7, uf] 목록. 점이 많으면 버킷 평균으로 줄인다."""
        since = now_i() - hours * 3600
        bucket = max(1, (hours * 3600) // max_points)
        rows = self.read(
            "SELECT label, (at/?)*? AS b, AVG(u5), AVG(u7), AVG(uf)"
            " FROM history WHERE at >= ? GROUP BY label, b ORDER BY b",
            (bucket, bucket, since))
        series: dict[str, list] = {}
        for label, at, u5, u7, uf in rows:
            series.setdefault(label, []).append([int(at), u5, u7, uf])
        return series

    def label_history(self, label: str, since: int) -> list[tuple]:
        """계정 1개의 원본 프로브 행 (at, u5, u7, uf, r5, r7) 시각순."""
        return self.read(
            "SELECT at, u5, u7, uf, r5, r7 FROM history WHERE label=? AND at >= ?"
            " ORDER BY at", (label, since))

    def history_count(self) -> int:
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM history").fetchone()[0])

    # -- 토큰 집계
    def file_meta(self, path: str) -> tuple[int, int] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT mtime, size FROM tokens_files WHERE path=?", (path,)).fetchone()
        return (int(row[0]), int(row[1])) if row else None

    def set_file_meta(self, path: str, mtime: int, size: int) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO tokens_files (path, mtime, size) VALUES (?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size",
                (path, mtime, size))

    def add_entries(self, rows: list[tuple]) -> None:
        """(uniq, date, model, input, output, cache_5m, cache_1h, cache_read, cost
        [, at, session, project, cwd]) 벌크 삽입. 뒤 4칸이 없는 행은 NULL 로 채운다.

        uniq PRIMARY KEY 라 재파싱·중복 라인은 새 행을 만들지 않는다. 이미 있는 행은 비어 있던
        at·session·project·cwd 칸만 채운다(옛 스키마 DB 를 지우지 않고 이행하는 길). cwd 는 같은 세션의
        기록일 때만 채운다 - 이어 연 세션의 파일에 복사된 줄은 폴더가 다를 수 있다.
        """
        if not rows:
            return
        rows = [tuple(r) + (None,) * (13 - len(r)) for r in rows]
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT INTO tokens_entries"
                " (uniq, date, model, input, output, cache_5m, cache_1h,"
                "  cache_read, cost, at, session, project, cwd, rid)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                "  CASE WHEN ?1 NOT LIKE 'f:%' AND instr(?1, ':') > 0"
                "       THEN substr(?1, instr(?1, ':') + 1) END)"
                " ON CONFLICT(uniq) DO UPDATE SET"
                # 포크된 서브에이전트 로그는 부모의 마지막 응답을 출력 도중 상태(출력 토큰이 적은 값)로
                # 같은 키에 담는다 - 출력 토큰이 더 큰 쪽이 완성본이라 그쪽 값으로 바꾼다(2026-11-29 실측).
                "  input=CASE WHEN excluded.output > tokens_entries.output THEN excluded.input ELSE tokens_entries.input END,"
                "  cache_5m=CASE WHEN excluded.output > tokens_entries.output THEN excluded.cache_5m ELSE tokens_entries.cache_5m END,"
                "  cache_1h=CASE WHEN excluded.output > tokens_entries.output THEN excluded.cache_1h ELSE tokens_entries.cache_1h END,"
                "  cache_read=CASE WHEN excluded.output > tokens_entries.output THEN excluded.cache_read ELSE tokens_entries.cache_read END,"
                "  cost=CASE WHEN excluded.output > tokens_entries.output THEN excluded.cost ELSE tokens_entries.cost END,"
                "  output=MAX(excluded.output, tokens_entries.output),"
                "  cwd=CASE WHEN tokens_entries.cwd IS NULL AND COALESCE(tokens_entries.session, excluded.session)"
                "    = excluded.session THEN excluded.cwd ELSE tokens_entries.cwd END,"
                "  at=COALESCE(tokens_entries.at, excluded.at),"
                "  session=COALESCE(tokens_entries.session, excluded.session),"
                "  project=COALESCE(tokens_entries.project, excluded.project)", rows)

    def tokens_reset(self) -> None:
        """단가표가 바뀌었을 때 집계를 처음부터 다시 만들기 위해 비운다."""
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM tokens_entries")
            self.conn.execute("DELETE FROM limit_events")
            self.conn.execute("DELETE FROM tokens_files")
            self.conn.execute("DELETE FROM session_meta")

    def recost_entries(self) -> int:
        """저장된 토큰 수와 지금 단가표로 cost 를 다시 계산하고, 파일 지문을 지워 남은 로그를 다시 읽게 한다.

        setup-token 로그에는 costUSD 가 없어(실측 0건) 토큰 x 단가가 유일한 비용 경로라 결과가 같다.
        """
        with self._lock:
            rows = self.conn.execute(
                "SELECT uniq, model, input, output, cache_5m, cache_1h, cache_read"
                " FROM tokens_entries").fetchall()
        updates = []
        for uniq, model, i, o, c5, c1, cr in rows:
            tokens = {"input": i or 0, "output": o or 0, "cache_5m": c5 or 0,
                      "cache_1h": c1 or 0, "cache_read": cr or 0}
            updates.append((entry_cost(model, tokens, None), uniq))
        with self._lock, self.conn:
            self.conn.executemany("UPDATE tokens_entries SET cost=? WHERE uniq=?", updates)
            self.conn.execute("DELETE FROM tokens_files")
        return len(updates)

    def add_session_meta(self, meta: dict[str, dict]) -> None:
        """{세션: {title, branch}} - 빈 값은 기존 값을 지우지 않는다."""
        rows = [(sid, m.get("title"), m.get("branch")) for sid, m in meta.items() if sid]
        self.session_links_put([(sid, "orca:" + m["coordinator"], "prompt")
                                for sid, m in meta.items() if sid and m.get("coordinator")])
        if not rows:
            return
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT INTO session_meta (session, title, branch) VALUES (?, ?, ?)"
                " ON CONFLICT(session) DO UPDATE SET"
                " title=COALESCE(excluded.title, title), branch=COALESCE(excluded.branch, branch)",
                rows)

    def session_meta(self, sessions: list[str]) -> dict[str, dict]:
        if not sessions:
            return {}
        marks = ",".join("?" * len(sessions))
        rows = self.read(
            "SELECT session, title, branch FROM session_meta WHERE session IN (%s)" % marks,
            tuple(sessions))
        return {sid: {"title": t, "branch": b} for sid, t, b in rows}

    def tokens_count(self) -> int:
        with self._lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM tokens_entries").fetchone()[0])

    def add_limit_events(self, rows: list[tuple]) -> None:
        """(uniq, at, session, kind, resets_at) - 한도 거절(rate_limit) 에러 줄."""
        if not rows:
            return
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO limit_events (uniq, at, session, kind, resets_at)"
                " VALUES (?, ?, ?, ?, ?)", rows)

    def limit_events_since(self, since: int) -> list[tuple]:
        """한도 거절 기록 (at, session, kind, resets_at) 시각순. 표가 작아(수백 줄) 통째로 읽는다."""
        return self.read("SELECT at, session, kind, resets_at FROM limit_events WHERE at >= ? ORDER BY at", (since,))

    def session_entries(self, sessions: list[str], since: int) -> list[tuple]:
        """세션들의 메시지 행 (at, session, project, model, input, output, cache_5m,
        cache_1h, cache_read, cost) 을 시각순으로."""
        if not sessions:
            return []
        marks = ",".join("?" * len(sessions))
        with self._lock:
            return self.conn.execute(
                "SELECT at, session, project, model, input, output, cache_5m, cache_1h,"
                " cache_read, cost FROM tokens_entries"
                " WHERE session IN (%s) AND at >= ? ORDER BY at" % marks,
                (*sessions, since)).fetchall()

    def session_entries_rid(self, sessions: list[str], since: int) -> list[tuple]:
        """session_entries 와 같되 끝에 rid(requestId)와 cwd(폴더 전체 경로) 칸을 붙인다."""
        if not sessions:
            return []
        marks = ",".join("?" * len(sessions))
        return self.read(
            "SELECT at, session, project, model, input, output, cache_5m, cache_1h,"
            " cache_read, cost, rid, cwd FROM tokens_entries"
            " WHERE session IN (%s) AND at >= ? ORDER BY at" % marks,
            (*sessions, since))

    # -- 프로젝트 이름(projects.py)
    def project_bots(self) -> list[tuple]:
        with self._lock:
            return self.conn.execute("SELECT id, folder, name, seen FROM project_bots").fetchall()

    def project_bots_put(self, rows: list[tuple]) -> None:
        """(id, 폴더, 이름, 본 시각). 이름이 바뀌면 덮는다."""
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT INTO project_bots (id, folder, name, seen) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET folder=excluded.folder, name=excluded.name, seen=excluded.seen", rows)

    def project_places(self) -> list[tuple]:
        with self._lock:
            return self.conn.execute("SELECT path, repo, name FROM project_places").fetchall()

    def project_places_put(self, rows: list[tuple]) -> None:
        """(경로, 리포 이름, 작업 이름). 빈 값은 기존 값을 지우지 않는다."""
        with self._lock, self.conn:
            self.conn.executemany(
                "INSERT INTO project_places (path, repo, name) VALUES (?, ?, ?)"
                " ON CONFLICT(path) DO UPDATE SET"
                " repo=COALESCE(excluded.repo, repo), name=COALESCE(excluded.name, name)", rows)

    def session_parents(self) -> dict[str, str]:
        with self._lock:
            return dict(self.conn.execute("SELECT session, parent FROM session_links"))

    def session_links_put(self, rows: list[tuple]) -> None:
        """(세션, 띄운 세션, 근거). 지시문에서 찾은 값(prompt)은 이미 있는 값을, 프록시가 본 값은 파견 기록을 덮지 않는다."""
        rows = [r for r in rows if r[0] and r[1] and r[0] != r[1]]
        with self._lock, self.conn:
            before = self.conn.total_changes
            self.conn.executemany(
                "INSERT INTO session_links (session, parent, src) VALUES (?, ?, ?)"
                " ON CONFLICT(session) DO UPDATE SET parent=excluded.parent, src=excluded.src"
                " WHERE (excluded.parent != session_links.parent OR excluded.src != session_links.src)"
                " AND (excluded.src = 'orca' OR (excluded.src = 'proxy' AND session_links.src != 'orca'))", rows)
            if self.conn.total_changes != before:
                self.links_changed = True

    def session_first_cwds(self, sessions: list[str]) -> dict[str, tuple[str, int]]:
        """세션 -> (가장 이른 메시지의 폴더, 그 시각). 훅 기록이 없는 세션의 시작 폴더다."""
        out: dict[str, tuple[str, int]] = {}
        for i in range(0, len(sessions), 500):
            part = sessions[i:i + 500]
            for sid, cwd, at in self.read(
                    "SELECT session, cwd, MIN(at) FROM tokens_entries WHERE cwd IS NOT NULL AND session IN (%s)"
                    " GROUP BY session" % ",".join("?" * len(part)), tuple(part)):
                out[sid] = (cwd, at)
        return out

    def request_sources_put(self, file: str, rows: list[tuple], mark: tuple[str, str]) -> None:
        """출처표 파일 하나를 통째로 바꾼다. rows: (uniq, source, name, grade, bot, bot_grade), mark: 읽은 표시(meta)."""
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM request_sources WHERE file = ?", (file,))
            self.conn.executemany(
                "INSERT OR REPLACE INTO request_sources (file, uniq, source, name, grade, bot, bot_grade)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)", ((file, *r) for r in rows))
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", mark)

    # -- 로컬 프록시 요청 로그
    PROXY_COLS = ("uniq, rid, at, label, device, model, mode, status, input, output, cache_read, cache_write,"
                  " u5, u7, r5, r7, s5, s7, dur_ms, client, sid, parent, cache_write_1h, err")
    # 나중에 생긴 칸 - 다시 읽을 때 빈 칸만 채운다
    PROXY_FILL = ("dur_ms", "client", "sid", "parent", "cache_write_1h", "err")

    def proxy_add(self, rows: list[tuple]) -> int:
        """(uniq, rid, at, label, device, model, mode, status, input, output, cache_read, cache_write,
        u5, u7, r5, r7, s5, s7, dur_ms, client, sid, parent, cache_write_1h, err) 벌크 삽입.
        같은 uniq 는 비어 있던 PROXY_FILL 칸만 채운다(옛 DB 의 행을 다시 읽을 때). 그 밖에는 무시한다(다시 읽어도 무해)."""
        if not rows:
            return 0
        with self._lock, self.conn:
            cur = self.conn.executemany(
                "INSERT INTO proxy_requests (%s) VALUES"
                " (%s) ON CONFLICT(uniq) DO UPDATE SET %s WHERE %s" % (
                    self.PROXY_COLS, ", ".join("?" * len(self.PROXY_COLS.split(","))),
                    ", ".join("%s = COALESCE(proxy_requests.%s, excluded.%s)" % (c, c, c) for c in self.PROXY_FILL),
                    " OR ".join("(proxy_requests.%s IS NULL AND excluded.%s IS NOT NULL)" % (c, c)
                                for c in self.PROXY_FILL)), [r + (None,) * (24 - len(r)) for r in rows])
            return max(0, cur.rowcount)      # total_changes 는 트리거가 적은 줄까지 센다

    def proxy_prune(self, before: int) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM proxy_requests WHERE at < ?", (before,))

    def proxy_rid_labels(self, rids: list[str]) -> dict[str, tuple[str, str, str | None, str]]:
        """rid -> (라벨, 기기, 클라이언트, 모드). 대화 기록 메시지의 계정·실행 기기를 프록시 기록으로 맞출 때 쓴다."""
        out: dict[str, tuple[str, str, str | None, str]] = {}
        rids = [r for r in rids if r]
        for i in range(0, len(rids), 500):
            part = rids[i:i + 500]
            for rid, label, device, client, mode in self.read(
                    "SELECT rid, label, device, client, mode FROM proxy_requests WHERE rid IN (%s)"
                    % ",".join("?" * len(part)), tuple(part)):
                out[rid] = (label, device or "", client, mode or "swap")
        return out

    def proxy_unmatched(self, label: str, since: int, session: str) -> list[tuple]:
        """세션 session 이 부른 프록시 요청 중 이 맥의 대화 기록에 없는 것(제목 짓기, 압축 등). pass 모드는 서비스 기록이 센다."""
        return self.read(
            "SELECT p.at, p.model, p.input, p.output, p.cache_read, p.cache_write, p.cache_write_1h"
            " FROM proxy_requests p LEFT JOIN tokens_entries t ON p.rid IS NOT NULL AND t.rid = p.rid"
            " WHERE p.label = ? AND p.at >= ? AND t.uniq IS NULL AND COALESCE(p.mode, 'swap') != 'pass'"
            " AND (COALESCE(p.input, 0) + COALESCE(p.output, 0) + COALESCE(p.cache_read, 0)"
            "      + COALESCE(p.cache_write, 0)) > 0 AND p.sid = ? ORDER BY p.at", (label, since, session))

    def proxy_latest(self, since: int, asked: dict[str, int] | None = None) -> dict[str, tuple]:
        """라벨별 지금 사용률: label -> (at, u5, u7, r5, r7, s5, s7, at5, at7, last5, last7). at 은 마지막 헤더의 시각,
        at5 와 at7 은 고른 값을 잰 때, last5 와 last7 은 그 창이 실린 마지막 헤더의 시각이다(한쪽 창만 실린 응답도 있다).

        사용률은 응답 머리에 실려 오는데 줄은 응답이 끝날 때 적힌다. 끝난 순서로 보면 오래 걸린 응답의 옛 값이
        새 값을 덮어 임계 근처에서 알림이 켜졌다 꺼지기를 되풀이한다. 그래서 헤더를 받은 시각(at - dur_ms) 순으로
        보고, 동시에 떠 있던 요청끼리 값이 조금씩 어긋나는 것은 같은 창의 UTIL_SETTLE_SEC 안 최고값으로 고른다
        (한 창 안에서 사용률은 줄지 않는다).
        asked: 라벨별로 직접 물어 답을 받은 때. 그보다 먼저 잰 줄은 고르기 전에 뺀다 - 옛 최고값이 그 뒤의 값을 가리지 않게.
        """
        with self._lock:
            rows = self.conn.execute(
                "SELECT label, at - COALESCE(dur_ms, 0) / 1000.0, u5, r5, s5, u7, r7, s7 FROM proxy_requests"
                " WHERE at >= ? AND (u5 IS NOT NULL OR u7 IS NOT NULL) ORDER BY 2, at", (since,)).fetchall()
        by_label: dict[str, list[tuple]] = {}
        for row in rows:
            if int(row[1]) >= (asked or {}).get(row[0], 0):
                by_label.setdefault(row[0], []).append(row[1:])

        def settle(seen: list[tuple]) -> tuple:
            seen = [x for x in seen if x[1] is not None]
            if not seen:
                return None, None, None, None, None
            at, _u, reset, _s = seen[-1]
            same = [x for x in seen if x[0] >= at - UTIL_SETTLE_SEC and (
                x[2] == reset or None not in (x[2], reset) and abs(x[2] - reset) < RESET_JITTER_SEC)]
            top = max(same, key=lambda x: (x[1], x[0]))
            return top[1], reset, top[3], int(top[0]), int(at)     # 고른 값을 잰 때(뒤이은 낮은 값의 시각이 아니다)와 마지막으로 잰 때

        out: dict[str, tuple] = {}
        for label, seen in by_label.items():
            u5, r5, s5, at5, last5 = settle([(x[0], x[1], x[2], x[3]) for x in seen])
            u7, r7, s7, at7, last7 = settle([(x[0], x[4], x[5], x[6]) for x in seen])
            out[label] = (int(seen[-1][0]), u5, u7, r5, r7, s5, s7, at5, at7, last5, last7)
        return out

    def proxy_errors(self, since: int) -> list[dict]:
        """실패한 요청을 종류별로. 부른 쪽이 스스로 끊은 것(client_closed)은 실패가 아니라 뺀다."""
        return [{"err": err or "http_%d" % status, "n": n, "last": last} for status, err, n, last in
                self.read(
                    "SELECT status, err, COUNT(*), MAX(at) FROM proxy_requests WHERE at >= ?"
                    " AND (status >= 400 OR err IS NOT NULL) AND COALESCE(err, '') <> 'client_closed'"
                    " GROUP BY COALESCE(err, status) ORDER BY 3 DESC, 4 DESC", (since,))]

    def daily_rows(self, since: str, until: str = "9999") -> list[tuple]:
        """날짜 x 모델 집계 행(since <= 날짜 <= until). cost 합계와 '비용 미상' 엔트리 수를 함께 돌려준다."""
        return self.read(
            "SELECT date, model, COUNT(*), SUM(input), SUM(output),"
            " SUM(cache_5m), SUM(cache_1h), SUM(cache_read), SUM(cost),"
            " SUM(CASE WHEN cost IS NULL THEN 1 ELSE 0 END)"
            " FROM tokens_entries WHERE date >= ? AND date <= ?"
            " GROUP BY date, model ORDER BY date DESC, model", (since, until))

    def recent_window(self, label: str, since: int) -> str | None:
        """since 뒤 조회로 본 기준 창(window_kind 와 같은 규칙). 사용률이 하나도 없으면 None.

        새 줄부터 보고 정해지면 멈춘다 - 대개 첫 줄에서 끝난다.
        """
        seen_7d = False
        with self._read_lock:
            cur = self._reader.execute("SELECT u5, u7 FROM history WHERE label=? AND at >= ?"
                                       " ORDER BY at DESC, src DESC", (label, since))
            for u5, u7 in cur:
                if u5 is not None:
                    cur.close()
                    return "5h"
                if u7 is not None:
                    seen_7d = True
                    if u7 < 1.0:
                        break
            cur.close()
        return "7d" if seen_7d else None



def iso_epoch(ts: Any) -> int | None:
    """ISO 타임스탬프를 epoch 초로. 해석 불가면 None."""
    if not isinstance(ts, str) or len(ts) < 10:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def local_date(ts: Any) -> str | None:
    """ISO 타임스탬프를 로컬 타임존 날짜(YYYY-MM-DD)로. 해석 불가면 None."""
    if not isinstance(ts, str) or len(ts) < 10:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return time.strftime("%Y-%m-%d", time.localtime(dt.timestamp()))


def limit_event(obj: dict, path: Path, lineno: int) -> tuple | None:
    """rate_limit 에러 줄을 (uniq, at, session, kind, resets_at) 로. 아니면 None."""
    if obj.get("error") != "rate_limit":
        return None
    at = iso_epoch(obj.get("timestamp"))
    sid = obj.get("sessionId")
    if at is None or not isinstance(sid, str) or not sid:
        return None
    quota = obj.get("quotaLimits") if isinstance(obj.get("quotaLimits"), dict) else {}
    kind = quota.get("rateLimitType")
    resets = quota.get("resetsAt")
    uuid = obj.get("uuid")
    uniq = uuid if isinstance(uuid, str) and uuid else "f:%s:%d" % (path.name, lineno)
    return (uniq, at, sid, kind if isinstance(kind, str) else None,
            resets if isinstance(resets, int) else None)


TITLE_MAX = 120
COORD_LINES = 40               # 코디네이터 id 를 찾는 앞줄 수(첫 지시문은 파일 맨 앞에 있다)
SESSION_FIELD_RE = re.compile(r'"sessionId"\s*:\s*"([A-Za-z0-9-]{1,80})"')


def parse_claude_jsonl(path: Path, events: list | None = None,
                       meta: dict | None = None, bad: list | None = None) -> list[tuple]:
    """Claude Code 세션 로그 한 파일에서 토큰 사용 엔트리만 뽑는다.

    메시지 본문은 읽는 즉시 버린다 - 반환 값에는 날짜·모델·토큰 수·비용만 담는다.
    중복 키는 message.id + requestId (ccusage 와 같은 규칙), 둘 다 없으면
    파일명+행번호+타임스탬프 해시로 대체한다(append-only 라 행번호가 안정적).
    """
    rows: list[tuple] = []
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return rows
    with fh:
        for lineno, line in enumerate(fh):
            if meta is not None and lineno < COORD_LINES and "orca_session_id:" in line:
                # Orca 워커의 첫 지시문에서 띄운 세션의 id 만 꺼낸다(본문은 읽는 즉시 버린다)
                found = pj.COORDINATOR_RE.search(line)
                sid_m = SESSION_FIELD_RE.search(line)
                if found and sid_m:
                    meta.setdefault(sid_m.group(1), {}).setdefault("coordinator", found.group(1))
            # json.loads 전에 싼 문자열 검사로 사용량 없는 줄(user 등)을 걸러낸다.
            if ('"usage"' not in line and '"costUSD"' not in line
                    and (events is None or '"rate_limit"' not in line)
                    and (meta is None or '"ai-title"' not in line)):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                if bad is not None and line.endswith("\n"):       # 줄바꿈이 없으면 아직 쓰는 중이다
                    bad.append(lineno)
                continue
            if not isinstance(obj, dict):
                continue
            if obj.get("type") == "ai-title":
                sid, title = obj.get("sessionId"), obj.get("aiTitle")
                if meta is not None and isinstance(sid, str) and sid and isinstance(title, str):
                    title = mask(" ".join(title.split()))[:TITLE_MAX]   # 제목에 토큰이 섞여도 저장 전에 가린다
                    if title:
                        meta.setdefault(sid, {})["title"] = title   # 뒤 줄(갱신된 제목)이 이긴다
                continue
            if obj.get("isApiErrorMessage"):
                ev = limit_event(obj, path, lineno) if events is not None else None
                if ev:
                    events.append(ev)
                continue
            msg = obj.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            if not isinstance(usage, dict) or not usage:
                continue
            model = msg.get("model") or obj.get("model")
            if not isinstance(model, str) or not model or model == "<synthetic>":
                continue
            date = local_date(obj.get("timestamp"))
            if date is None:
                continue

            def tok(src: dict, key: str) -> int:
                value = src.get(key)
                return int(value) if isinstance(value, int) and value > 0 else 0

            # 캐시 쓰기는 5m/1h 단가가 달라 분해값을 쓴다. 분해가 없는(구버전) 로그는
            # ccusage 와 같은 방식으로 총량을 5m 으로 간주한다.
            breakdown = usage.get("cache_creation")
            if isinstance(breakdown, dict):
                cache_5m = tok(breakdown, "ephemeral_5m_input_tokens")
                cache_1h = tok(breakdown, "ephemeral_1h_input_tokens")
            else:
                cache_5m = tok(usage, "cache_creation_input_tokens")
                cache_1h = 0
            tokens = {
                "input": tok(usage, "input_tokens"),
                "output": tok(usage, "output_tokens"),
                "cache_5m": cache_5m,
                "cache_1h": cache_1h,
                "cache_read": tok(usage, "cache_read_input_tokens"),
            }
            if not any(tokens.values()):
                continue
            mid, rid = msg.get("id"), obj.get("requestId")
            if isinstance(mid, str) and mid and isinstance(rid, str) and rid:
                uniq = mid + ":" + rid
            else:
                seed = "%s:%d:%s" % (path.name, lineno, obj.get("timestamp"))
                uniq = "f:" + hashlib.sha1(seed.encode("utf-8")).hexdigest()
            cost = entry_cost(model, tokens, obj.get("costUSD"))
            sid = obj.get("sessionId")
            cwd = obj.get("cwd")
            branch = obj.get("gitBranch")
            if (meta is not None and isinstance(sid, str) and sid and isinstance(branch, str)
                    and branch and branch != "HEAD"):
                meta.setdefault(sid, {})["branch"] = branch[:TITLE_MAX]
            rows.append((uniq, date, model, tokens["input"], tokens["output"],
                         tokens["cache_5m"], tokens["cache_1h"],
                         tokens["cache_read"], cost, iso_epoch(obj.get("timestamp")),
                         sid if isinstance(sid, str) and sid else None,
                         Path(cwd).name if isinstance(cwd, str) and cwd else None,
                         cwd if isinstance(cwd, str) and cwd else None))
    return rows


def load_sessions(path: str | Path) -> dict[str, list[tuple[int, str]]]:
    """cct-session-hook.sh 기록을 세션ID -> [(시각, 라벨)] (시각순) 으로 읽는다.

    같은 세션을 다른 계정으로 이어 열면 줄이 더 붙는다 - 메시지는 자기 시각 이전의
    가장 최근 줄의 라벨로 귀속한다(label_at). 깨진 줄은 건너뛴다.
    """
    out: dict[str, list[tuple[int, str]]] = {}
    try:
        fh = open(Path(path).expanduser(), encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            ts, sid, label = obj.get("ts"), obj.get("session_id"), obj.get("label")
            if (isinstance(ts, int) and isinstance(sid, str) and sid
                    and isinstance(label, str) and LABEL_RE.match(label)):
                out.setdefault(sid, []).append((ts, label))
    for marks in out.values():
        marks.sort()
    return out


ORIGIN_RE = re.compile(r"^(local|ssh|ssh:[0-9A-Fa-f:.]{2,45})$")


def load_session_origins(path: str | Path) -> dict[str, list[tuple[int, str | None]]]:
    """cct-session-hook.sh 기록에서 세션ID -> [(시각, 접속 출처 또는 None)] (시각순).

    라벨(label_at)처럼 메시지마다 그 시각 직전 기록의 출처를 쓴다(origin_at). 다른 기기에서 resume 하면
    그 뒤 메시지만 그 기기 몫이 된다. 출처를 적기 전 기록(옛 훅)은 None 이라 그 구간은 미상으로 남는다.
    """
    out: dict[str, list[tuple[int, str | None]]] = {}
    try:
        fh = open(Path(path).expanduser(), encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            ts, sid, origin = obj.get("ts"), obj.get("session_id"), obj.get("origin")
            if not (isinstance(ts, int) and isinstance(sid, str) and sid):
                continue
            ok = isinstance(origin, str) and bool(ORIGIN_RE.match(origin))
            out.setdefault(sid, []).append((ts, origin if ok else None))
    for marks in out.values():
        marks.sort(key=lambda m: m[0])
    return out


def origin_at(marks: list[tuple[int, str | None]] | None, at: int) -> str | None:
    """세션 출처 기록 marks 기준으로 시각 at 의 메시지가 어디서 왔는지. 모르면 None."""
    origin = None
    for ts, o in marks or []:
        if ts > at:
            break
        origin = o
    return origin


# 외부 서비스 기록 폴더(<services-dir>/<이름>/{projects/, sessions.jsonl}). README "대시보드 (선택)".
# 서비스가 cct 계정 토큰으로 띄운 claude CLI 기록을 그 계정에 실제 토큰으로 귀속한다.
SERVICE_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
SVC_ORIGIN_RE = re.compile(r"^svc:[a-z0-9_-]{1,32}$")
SERVICE_SUFFIX = " · 서비스"


def service_dirs(root: str | Path | None) -> list[tuple[str, Path]]:
    """서비스 폴더 (이름, 경로) 이름순. 루트·서비스 폴더가 심링크면 건너뛴다."""
    if not root:
        return []
    base = Path(root).expanduser()
    try:
        if base.is_symlink() or not base.is_dir():
            return []
        entries = sorted(base.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    out = []
    for p in entries:
        try:
            if SERVICE_NAME_RE.match(p.name) and not p.is_symlink() and p.is_dir():
                out.append((p.name, p))
        except OSError:
            continue
    return out


def service_jsonl_files(root: str | Path | None) -> list[Path]:
    """서비스 폴더들의 projects/ 아래 jsonl. 어느 단계든 심링크는 따라가지 않는다."""
    files: list[Path] = []
    for _name, d in service_dirs(root):
        proj = d / "projects"
        try:
            if proj.is_symlink() or not proj.is_dir():
                continue
        except OSError:
            continue
        for dirpath, dirnames, filenames in os.walk(proj, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = sorted(n for n in dirnames if not (dp / n).is_symlink())
            for n in sorted(filenames):
                f = dp / n
                if n.endswith(".jsonl") and not f.is_symlink():
                    files.append(f)
    return files


def load_service_sessions(root: str | Path | None) -> tuple[dict[str, list[tuple[int, str]]],
                                                           dict[str, list[tuple[int, str]]]]:
    """서비스 sessions.jsonl 들 -> (세션ID -> [(시각, 라벨)], 세션ID -> [(시각, "svc:<이름>")]).

    origin 이 정확히 svc:<자기 폴더 이름> 이 아닌 줄은 통째로 버린다. 같은 세션ID가 여러 서비스에
    있으면 이름순 첫 서비스만 쓴다.
    """
    marks: dict[str, list[tuple[int, str]]] = {}
    origins: dict[str, list[tuple[int, str]]] = {}
    owner: dict[str, str] = {}
    for name, d in service_dirs(root):
        path = d / "sessions.jsonl"
        want = "svc:" + name
        try:
            if path.is_symlink() or not path.is_file():
                continue
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                ts, sid, label, origin = (obj.get("ts"), obj.get("session_id"),
                                          obj.get("label"), obj.get("origin"))
                if not (isinstance(ts, int) and not isinstance(ts, bool)
                        and isinstance(sid, str) and sid
                        and isinstance(label, str) and LABEL_RE.match(label)
                        and isinstance(origin, str) and SVC_ORIGIN_RE.match(origin)
                        and origin == want):
                    continue
                if owner.setdefault(sid, name) != name:
                    continue
                marks.setdefault(sid, []).append((ts, label))
                origins.setdefault(sid, []).append((ts, origin))
    for m in marks.values():
        m.sort()
    for o in origins.values():
        o.sort(key=lambda x: x[0])
    return marks, origins


def load_token_ledger(path: str | Path) -> list[dict]:
    """cct-token.sh 장부(cct-token-log.jsonl, 돌린 .1 포함)를 읽는다. 깨진 줄·형식 밖 값은 건너뛴다."""
    out: list[dict] = []
    base = Path(path).expanduser()
    for p in (base.with_name(base.name + ".1"), base):
        try:
            fh = open(p, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                ts, label = obj.get("ts"), obj.get("label")
                frm, caller = obj.get("from"), obj.get("caller")
                if (isinstance(ts, int) and isinstance(label, str) and LABEL_RE.match(label)
                        and isinstance(frm, str) and ORIGIN_RE.match(frm)):
                    out.append({"ts": ts, "label": label, "from": frm,
                                "caller": caller if isinstance(caller, str) else ""})
    return out


ORIGIN_LOCAL = "Mac 직접"
ORIGIN_UNKNOWN = "Mac (출처 기록 전)"
TAILSCALE_BINS = ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")


def _proxy_int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _proxy_float(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 10 else None


PROXY_ERR_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,60}$")       # 오류 종류 이름(메시지 본문은 프록시가 남기지 않는다)


def proxy_row(obj: Any) -> tuple | None:
    """프록시 로그 한 줄 -> proxy_requests 행. 형식이 어긋나면 None(그 줄만 버림)."""
    if not isinstance(obj, dict):
        return None
    at, label = obj.get("ts"), obj.get("label")
    if not isinstance(at, int) or isinstance(at, bool) or not isinstance(label, str) or not LABEL_RE.match(label):
        return None
    rid = obj.get("rid") if isinstance(obj.get("rid"), str) and re.match(r"^[A-Za-z0-9_-]{1,80}$", obj["rid"]) else None
    device = obj.get("device") if isinstance(obj.get("device"), str) and PROXY_DEVICE_RE.match(obj["device"]) else ""
    model = obj.get("model") if isinstance(obj.get("model"), str) and re.match(r"^[A-Za-z0-9._:-]{1,80}$", obj["model"]) else None
    mode = obj.get("mode") if obj.get("mode") in ("swap", "pass") else "swap"
    s5 = obj.get("s5h") if isinstance(obj.get("s5h"), str) and re.match(r"^[a-z_]{1,20}$", obj["s5h"]) else None
    s7 = obj.get("s7d") if isinstance(obj.get("s7d"), str) and re.match(r"^[a-z_]{1,20}$", obj["s7d"]) else None
    client = obj.get("client") if isinstance(obj.get("client"), str) and PROXY_CLIENT_RE.match(obj["client"]) else None
    uniq = "r:" + rid if rid else "n:" + hashlib.sha1(
        json.dumps(obj, sort_keys=True).encode("utf-8")).hexdigest()
    return (uniq, rid, at, label, device, model, mode, _proxy_int(obj.get("status")),
            _proxy_int(obj.get("in")), _proxy_int(obj.get("out")), _proxy_int(obj.get("cr")),
            _proxy_int(obj.get("cw")), _proxy_float(obj.get("u5h")), _proxy_float(obj.get("u7d")),
            _proxy_int(obj.get("r5h")), _proxy_int(obj.get("r7d")), s5, s7, _proxy_int(obj.get("dur_ms")), client,
            *(obj[k] if isinstance(obj.get(k), str) and pj.UUID_RE.match(obj[k]) else None for k in ("sid", "parent")),
            _proxy_int(obj.get("cw1h")),
            obj["err"] if isinstance(obj.get("err"), str) and PROXY_ERR_RE.match(obj["err"]) else None)


def proxy_ingest(db: "DashDB", path: str | Path) -> int:
    """프록시 로그를 증분 적재한다. meta 에 (inode, offset)을 남기고, 회전(inode 바뀜)이면
    .1 의 inode 가 저장한 것과 같을 때만 그 offset 부터, 아니면 .1 전체를 먼저 읽는다. 다시 읽어도 uniq 로 무해."""
    p = Path(path).expanduser()
    key = "proxy_log_pos:" + str(p)
    try:
        ino, off = (int(x) for x in (db.meta_get(key) or "0:0").split(":"))
    except ValueError:
        ino, off = 0, 0
    try:
        st = p.stat()
    except OSError:
        return 0
    if p.is_symlink():
        return 0
    added = bad = 0

    def read_from(fp: Path, start: int) -> tuple[int, int]:
        nonlocal bad
        rows, pos = [], start
        try:
            with open(fp, "rb") as fh:
                fh.seek(start)
                for raw in fh:
                    if not raw.endswith(b"\n"):
                        break               # 쓰는 중인 마지막 줄은 다음에
                    pos += len(raw)
                    try:
                        row = proxy_row(json.loads(raw))
                    except ValueError:
                        row = None
                    if row:
                        rows.append(row)
                    else:
                        bad += 1
        except OSError as exc:
            log.warning("프록시 기록을 읽지 못함: %s", type(exc).__name__)
            return 0, start
        db.session_links_put([(r[20], r[21], "proxy") for r in rows if r[20] and r[21]])
        return db.proxy_add(rows), pos

    if ino != st.st_ino:                    # 첫 적재(ino 0)도 .1 을 먼저 읽는다(대시보드보다 먼저 회전한 경우)
        old = Path(str(p) + ".1")
        try:
            ost = old.stat()
            start = off if ost.st_ino == ino and off <= ost.st_size else 0
            n, _ = read_from(old, start)
            added += n
        except OSError:
            pass
        off = 0
    if off > st.st_size:
        off = 0                              # 그 자리에서 잘렸다
    n, off = read_from(p, off)
    added += n
    db.meta_set(key, "%d:%d" % (st.st_ino, off))
    if bad:
        log.warning("프록시 기록 %d줄은 형식이 달라 건너뜀", bad)
    return added


def proxy_config(path: str | Path | None) -> dict:
    """cct-proxy.json 에서 대시보드가 쓰는 값만(log, wallet). 없거나 깨졌으면 빈 dict."""
    if not path:
        return {}
    try:
        cfg = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cfg if isinstance(cfg, dict) else {}


def tailnet_names(data: dict) -> dict[str, str]:
    """`tailscale status --json` -> {테일넷 IP: 기기 이름}.

    이름은 테일넷 기기 이름(MagicDNS 첫 조각, 관리 콘솔에서 바꾼 이름)을 먼저 쓴다. 테일넷 안에서 겹치지 않고,
    윈도우의 HostName(DESKTOP-XXXX)처럼 사람이 붙이지 않은 이름을 피한다. DNS 이름이 없을 때만 HostName.
    """
    out: dict[str, str] = {}
    nodes = [n for n in list((data.get("Peer") or {}).values()) + [data.get("Self") or {}]
             if isinstance(n, dict)]
    for node in nodes:
        dns = (node.get("DNSName") or "").split(".")[0] if isinstance(node.get("DNSName"), str) else ""
        name = dns or node.get("HostName")
        if not isinstance(name, str):
            name = ""
        if not name:
            continue
        for ip in node.get("TailscaleIPs") or []:
            if isinstance(ip, str):
                out[ip] = name[:40]
    return out


class PeerNames:
    """테일넷 IP -> 기기 이름. `tailscale status --json` 을 10분마다 한 번만 읽는다(로컬 데몬 조회, 네트워크 0).

    처음 한 번만 기다린다. 이후에는 아는 이름을 주고 뒤에서 다시 읽는다 - 데몬이 멈춰도 화면은 멈추지 않는다.
    """

    TTL = 600

    def __init__(self, fixed: dict[str, str] | None = None):
        self.fixed = fixed          # 픽스처·시험용 고정 표
        self._map: dict[str, str] = {}
        self._gen = 0
        self._at = 0
        self._lock = threading.Lock()

    def _load(self) -> dict[str, str]:
        exe = next((b for b in TAILSCALE_BINS if shutil.which(b) or Path(b).is_file()), None)
        if exe is None:
            return {}
        try:
            # 앱 번들 CLI 는 launchd 의 깨끗한 env 에서 GUI 를 띄우려다 실패한다 - CLI 로만 동작하게 한다(실측)
            r = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=5,
                               env=dict(os.environ, TAILSCALE_BE_CLI="1"))
            data = json.loads(r.stdout) if r.returncode == 0 else {}
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
        return tailnet_names(data)

    def _reload(self) -> None:
        got = self._load()
        if got:                     # 못 읽었으면 알던 이름을 지우지 않는다
            with self._lock:
                if got != self._map:
                    self._map, self._gen = got, self._gen + 1

    def stamp(self) -> int:
        """이름표가 바뀌면 달라지는 값."""
        return self._gen

    def name(self, origin: str | None) -> str:
        if not origin:
            return ORIGIN_UNKNOWN
        if origin == "local":
            return ORIGIN_LOCAL
        ip = origin[4:] if origin.startswith("ssh:") else ""
        if self.fixed is not None:
            table = self.fixed
        else:
            with self._lock:
                due, first = now_i() - self._at > self.TTL, self._at == 0
                if due:
                    self._at = now_i()
                    if first:
                        self._map = self._load()
                table = self._map
            if due and not first:
                threading.Thread(target=self._reload, name="peer-names", daemon=True).start()
        if ip and ip in table:
            return table[ip]
        return "SSH " + ip if ip else "SSH"


def file_stamp(path: str | Path | None) -> tuple | None:
    """파일이 바뀌었는지 보는 지문. 없으면 None."""
    if path is None:
        return None
    try:
        st = os.stat(path)
        return st.st_ino, st.st_mtime_ns, st.st_size
    except OSError:
        return None


class DeviceNames:
    """기기 이름 -> 짧은 별칭. 지갑 옆 로컬 JSON(기본 ~/.claude/cct-device-names.json, {"원래 이름": "별칭"}).

    실제 호스트명이 들어가므로 리포에는 예시(dashboard/device-names.example.json)만 둔다. 파일이 바뀌면
    다시 읽고, 없거나 깨졌거나 표에 없는 이름은 그대로 돌려준다(대소문자 무시)."""

    MAX = 32

    def __init__(self, path: str | Path | None = None, fixed: dict[str, str] | None = None):
        self.path = Path(path).expanduser() if path else None
        self._table: dict[str, str] = self._clean(fixed) if fixed is not None else {}
        self._sig: tuple | None = None if fixed is None else ("fixed",)
        self._lock = threading.Lock()

    @classmethod
    def _clean(cls, raw: Any) -> dict[str, str]:
        out: dict[str, str] = {}
        if not isinstance(raw, dict):
            return out
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, str):
                k, v = k.strip().lower(), " ".join(v.split())
                if k and v and len(k) <= 128 and len(v) <= cls.MAX:
                    out[k] = v
        return out

    def _refresh(self) -> None:
        if self.path is None or self._sig == ("fixed",):
            return
        try:
            st = self.path.stat()
            sig: tuple | None = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if sig == self._sig:
            return
        table: dict[str, str] = {}
        if sig is not None:
            try:
                table = self._clean(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                table = {}
        self._table, self._sig = table, sig

    def stamp(self) -> tuple | None:
        """표가 바뀌면 달라지는 값."""
        with self._lock:
            self._refresh()
            return self._sig

    def get(self, name: str) -> str:
        if not name:
            return name
        with self._lock:
            self._refresh()
            return self._table.get(name.strip().lower(), name)


def label_at(marks: list[tuple[int, str]], at: int | None) -> str | None:
    """세션 기록 marks 기준으로 시각 at 의 메시지가 어느 라벨인지."""
    label = None
    for ts, lbl in marks:
        if at is not None and ts > at:
            break
        label = lbl
    return label if at is not None else None


WINDOW_7D_SEC = 7 * 86400
WINDOW_KINDS = {                 # 창 종류 -> (history 의 사용률 칸, 초기화 칸, 길이, 한도 에러 종류)
    "5h": (1, 4, WINDOW_5H_SEC, "five_hour"),
    "7d": (2, 5, WINDOW_7D_SEC, "seven_day"),
}


def window_kind(history: list[tuple]) -> str:
    """계정의 기준 창. 가장 최근 조회에 5h 값이 있으면 5h, 없고 7d 만 있으면 7d.

    Ultra 요금제는 5h 한도가 없다(조회에 5h 창이 아예 안 온다). 요금제가 바뀐 날부터 따라가도록
    기간 전체가 아니라 마지막 조회로 정한다. 조회가 없으면 5h.
    """
    seen_7d = False
    for row in reversed(history):
        if row[1] is not None:
            return "5h"
        if row[2] is not None:
            seen_7d = True
            if row[2] < 1.0:
                return "7d"
            # 7d 가 100% 인 조회는 건너뛴다 - 주간 한도에 막힌 Max 도 5h 창이 빠져 Ultra 처럼 보인다
    return "7d" if seen_7d else "5h"


def account_windows(history: list[tuple], usage: Any, limits: list[dict],
                    now: int, kind: str = "5h", tracking_since: int | None = None,
                    proxy_attr: dict[int, dict] | None = None, name_of: Any = str,
                    split: Any = None) -> list[dict]:
    """프로브 기록의 초기화 시각으로 창(5h 또는 7d)을 나누고, 창마다 로컬 사용·한도 도달을 붙인다.

    usage: cells.Usage - 구간 합계를 칸에서 더해 준다. name_of: 묶음 키의 출처 -> 화면 이름.
    split: _caller_namer 의 것. 없으면 세션 수를 세지 않는다.
    도달 시각은 사용률이 처음 100% 로 찍힌 프로브와 첫 한도 에러 중 이른 쪽.
    untracked: 세션 기록(훅) 시작 시점에 이미 쓴 몫(0-1). 창 전체가 기록 전이면 None,
    기록 시작 전에 열린 창인데 그 직전 조회가 없어도 None(얼마나 썼는지 모른다).
    proxy_attr: proxy_window_attr 결과. 초기화 시각이 RESET_JITTER_SEC 안으로 맞는 창은 측정 구간 (from, until] 에
    끝난 메시지를 출처 추정(by_origin)에서 뺀다 - 그 구간은 측정 몫(account_insights 의 origin_pct)이 맡는다.
    측정 전(<= from)과 마지막 오름 뒤(> until, 프록시가 그 라벨을 더 못 본 구간 포함)는 추정으로 남긴다.
    """
    ui, ri, dur, limit_kind = WINDOW_KINDS[kind]
    wins: dict[int, dict] = {}
    for row in history:
        at, u, r = row[0], row[ui], row[ri]
        if not isinstance(r, int):
            continue
        w = wins.setdefault(r, {"reset": r, "start": r - dur, "kind": kind,
                                "active": r > now, "peak": 0.0, "hit_at": None,
                                "requests": 0, "input": 0, "output": 0,
                                "cache_create": 0, "cache_read": 0, "cost": 0.0,
                                "sessions": 0, "_samples": []})
        if isinstance(u, (int, float)):
            w["_samples"].append((at, float(u)))
            w["peak"] = max(w["peak"], float(u))
            if u >= 1.0 and w["hit_at"] is None:
                w["hit_at"] = at
    for w in wins.values():
        inside = usage.span(w["start"], w["reset"])
        for a in inside.values():
            for n, key in enumerate(USAGE_KEYS):
                w[key] += a[n]
        w["sessions"] = len({shown[0] for shown, _a in split(usage, inside, w["start"], w["reset"])}) if split else 0
        w["by_origin"] = {}
        w["_attr"] = next((a for r, a in (proxy_attr or {}).items()
                           if abs(r - w["reset"]) < RESET_JITTER_SEC), None)
        measured = (w["_attr"]["from"], w["_attr"]["until"]) if w["_attr"] else None
        if w["_attr"]:
            # 프록시 헤더가 히스토리에 안 들어간 경우(늦게 적재된 줄)에도 막대 합이 '최고'를 넘지 않게
            w["peak"] = max(w["peak"], w["_attr"]["last"])
        w["_pre_tokens"] = 0                     # 기록 전 몫에 이미 든 서비스 토큰 - 표에는 보이되 출처 몫·1%당 토큰에는 안 넣는다
        # untracked 는 기록 시작 직전 조회값이다 - 그 조회 시각까지의 서비스 사용만 그 안에 들어 있다
        cut = None
        if tracking_since is not None and w["start"] < tracking_since < w["reset"]:
            cut = max((at for at, _u in w["_samples"] if at <= tracking_since), default=None)
        # 추정으로 남는 구간: 창에서 측정 구간 (from, until] 을 뺀 앞뒤
        parts = [(w["start"], w["reset"])]
        if measured is not None:
            parts = [(w["start"], min(w["reset"], math.floor(measured[0]) + 1)),
                     (max(w["start"], math.floor(measured[1]) + 1), w["reset"])]
        if cut is not None:                      # 기록 전 몫이 끝나는 자리에서 한 번 더 나눈다
            parts = [p for a, b in parts for p in ((a, min(b, cut + 1)), (max(a, cut + 1), b))]
            w["_pre_tokens"] = sum(sum(a[1:5]) for k, a in usage.span(w["start"], cut + 1).items()
                                   if usage.keys[k].pre)
        for a, b in parts:
            if a >= b:
                continue
            for k, agg in (inside if (a, b) == (w["start"], w["reset"]) else usage.span(a, b)).items():
                key = usage.keys[k]
                if key.pre and cut is not None and b <= cut + 1:
                    continue
                o = name_of(key.origin)
                w["by_origin"][o] = w["by_origin"].get(o, 0) + sum(agg[1:5])

        def local(lo: int, hi: int, parts: list = parts, cut: int | None = cut) -> list[tuple[int, int]]:
            """lo < 시각 <= hi 의 로컬 (시각, 토큰) - 조회 두 점 사이 로컬 사용을 빼는 데 쓴다."""
            return [(at, t) for a, b in parts for at, k, t in usage.tokens(max(a, lo + 1), min(b, hi + 1))
                    if not (usage.keys[k].pre and cut is not None and at <= cut)]
        w["_local"] = local
        for ev in limits:
            if ev["kind"] == limit_kind and w["start"] <= ev["at"] < w["reset"]:
                if w["hit_at"] is None or ev["at"] < w["hit_at"]:
                    w["hit_at"] = ev["at"]
                break
        if tracking_since is None or w["reset"] <= tracking_since:
            w["untracked"] = None
        elif w["start"] >= tracking_since:
            w["untracked"] = 0.0
        else:
            before = [u for at, u in w["_samples"] if at <= tracking_since]
            w["untracked"] = before[-1] if before else None
    return sorted(wins.values(), key=lambda w: -w["reset"])


LEDGER_ACTIVE_SEC = 3600   # 장부의 토큰 발급 한 번을 이만큼의 활동으로 본다(Aside 는 세션 시작 때만 받는다, 실측)


USAGE_KEYS = ("requests", "input", "output", "cache_create", "cache_read", "cost")   # cells.Cell.agg 의 앞 6칸


def external_slots(samples: list[tuple[int, float]], local: list[tuple[int, int]],
                   per_pct: float) -> dict[int, float]:
    """창 안의 연속한 사용률 두 점 사이 증가분 중 로컬 토큰으로 설명 안 되는 몫(%p)을 15분 칸에 나눈다.

    로컬 토큰은 두 조회 사이(a_at < 시각 <= b_at)에 실제로 쓴 것만 뺀다 - 같은 15분 칸이라도 뒤 조회 뒤에
    쓴 토큰이 앞 증가분을 가리지 않게. 화면 타임라인(app.js extBuckets)은 15분 칸 단위로 같은 일을 한다.
    0.5%p 미만은 추정 잡음으로 버린다.
    """
    out: dict[int, float] = {}
    for (a_at, a_u), (b_at, b_u) in zip(samples, samples[1:]):
        if b_u <= a_u:
            continue
        first = a_at - a_at % ACCOUNT_BUCKET_SEC
        slots = list(range(first, b_at, ACCOUNT_BUCKET_SEC))
        if not slots:
            continue
        ext = (b_u - a_u) * 100 - sum(t for at, t in local if a_at < at <= b_at) / per_pct
        if ext < 0.5:
            continue
        for t in slots:
            out[t] = out.get(t, 0.0) + ext / len(slots)
    return out


UTIL_SETTLE_SEC = 120      # 동시에 떠 있던 요청의 사용률이 서로 어긋날 수 있는 시간(30일 기록에 다시 돌려 고른 값)
RESET_JITTER_SEC = 3600   # 같은 창으로 보는 초기화 시각 차이(헤더 값이 몇 초씩 흔들려도 한 창)


def proxy_weight(model: str, i: int, o: int, cr: int, cw: int) -> float:
    """프록시 요청 1건이 사용률을 얼마나 올렸을지의 상대 가중치 = API 환산 비용(USD).

    근거(2026-12-08 한 계정 실측, 사용률 오름 41회를 5회씩 묶은 8구간의 '1%당 가중치' 변동계수): 원토큰 합 0.26,
    비용(캐시 쓰기 5m 단가) 0.14, 비용(1h 단가) 0.11. 원토큰 합은 단가 0.1배인 캐시 읽기(전체 토큰의 97%)에 끌려간다.
    로그의 캐시 쓰기(cw)는 5m/1h 를 가르지 않는다 - Claude Code 기록에서 1h 가 85-100% 라 1h 단가로 센다.
    단가표에 없는 모델은 원토큰 x 0.1 USD/M 으로 둔다(몫이 0 이 되어 사라지는 것만 막는다).
    """
    tokens = {"input": i, "output": o, "cache_5m": 0, "cache_1h": cw, "cache_read": cr}
    cost = entry_cost(model or "", tokens, None)
    if cost is None:
        cost = (i + o + cr + cw) * 0.1 / 1e6
    return cost


def proxy_cost(model: str, i: int, o: int, cr: int, cw: int, cw1h: int | None) -> float:
    """대화 기록이 없는 프록시 요청의 비용. 단가표에 없는 모델은 0."""
    return entry_cost(model, proxy_tokens(i, o, cr, cw, cw1h), None) or 0.0


def proxy_window_attr(rows: list[dict], dur: int) -> dict[int, dict]:
    """프록시 요청 행으로 창(초기화 시각)마다 사용률 증가분을 요청의 기기·도구에 나눈다(측정, 추정 아님).

    rows: {"at": 응답 끝(초), "dur_ms", "u": 응답 헤더 사용률(0-1, 없으면 None), "r": 그 창 초기화 시각,
           "w": 가중치(proxy_weight), "name": 기기·도구 이름}. dur: 창 길이(초).
    - 헤더는 응답 시작에 온다: 관측 시각 h = at - dur_ms/1000. 관측점을 h 순으로 훑는다.
    - 오름(u > 지금까지의 최고값)이 보이면 그 증가분을 '직전 오름 시각 < 끝 <= h' 인 요청에 가중치 비율로 나눈다.
      같거나 낮은 값(동시 요청의 늦게 온 옛 헤더)은 무시하고 경계도 옮기지 않는다 - 요청은 다음 오름까지 쌓인다.
    - 오름 구간에 끝난 요청이 하나도 없으면 그 증가분은 outside(프록시를 거치지 않은 사용).
    - 사용률은 1% 단위라 한 번 오를 때 앞 구간의 소수점 몫이 섞인다. 구간을 쪼개 보정하지 않는다(경계당 1%p 이하,
      오름이 많을수록 상쇄).
    - 초기화 시각이 바뀌면 새 창. 새 창 첫 관측이 창 시작(초기화 - 창 길이)에서 RESET_JITTER_SEC 안이면 그 값 전체를
      창 시작 뒤 끝난 요청에 나눈다(창을 연 요청을 본 것이다). 그보다 늦으면 그 사이 프록시 밖 사용을 알 수 없으므로
      첫 관측은 기준점(base)일 뿐이다. 초기화 시각이 뒤로 가는 관측(옛 창의 늦은 헤더)은 버린다.
    - 마지막 오름 뒤 끝난 요청은 아직 사용률에 안 보인 몫이라 나누지 않는다.
    결과: {초기화 시각: {"from": 첫 관측 h, "until": 마지막 오름의 h(오름이 없으면 from), "base": 그때 값(0-1),
           "last": 최고값, "shares": {이름: %p}, "outside": %p}}. 측정 구간은 끝 시각 기준 (from, until] 이다.
    """
    obs = sorted(((r["at"] - (r.get("dur_ms") or 0) / 1000.0, r["u"], r["r"]) for r in rows
                  if isinstance(r.get("u"), (int, float)) and isinstance(r.get("r"), int)),
                 key=lambda x: x[0])
    ends = sorted(((r["at"], r["w"], r["name"]) for r in rows if r.get("w", 0) > 0), key=lambda x: x[0])
    end_at = [e[0] for e in ends]

    def picked(lo: float, hi: float) -> dict[str, float]:
        out: dict[str, float] = {}
        for _at, w, name in ends[bisect.bisect_right(end_at, lo):bisect.bisect_right(end_at, hi)]:
            out[name] = out.get(name, 0.0) + w
        return out

    return fold_windows(obs, picked, dur)


def fold_windows(obs: list[tuple], picked: Any, dur: int) -> dict[int, dict]:
    """proxy_window_attr 의 규칙 본체. obs: 관측 (시각, 사용률, 초기화 시각) 시각순,
    picked(lo, hi): lo < 끝 <= hi 인 요청의 이름별 가중치 합."""
    out: dict[int, dict] = {}
    cur: dict | None = None
    cur_r: int | None = None
    for h, u, r in obs:
        if cur_r is not None and abs(r - cur_r) < RESET_JITTER_SEC:
            r = cur_r
        elif cur_r is not None and r < cur_r:
            continue                        # 옛 창의 늦은 헤더
        if r != cur_r:
            cur_r = r
            if abs(h - (r - dur)) <= RESET_JITTER_SEC:
                cur = out.setdefault(r, {"from": r - dur, "base": 0.0, "last": 0.0, "shares": {},
                                         "outside": 0.0, "_cut": float(r - dur)})
            else:
                cur = out.setdefault(r, {"from": h, "base": float(u), "last": float(u), "shares": {},
                                         "outside": 0.0, "_cut": h})
                continue
        if u <= cur["last"] + 1e-9:
            continue
        delta = (u - cur["last"]) * 100
        weights = picked(cur["_cut"], h)
        total = sum(weights.values())
        if total > 0:
            for name, w in weights.items():
                cur["shares"][name] = cur["shares"].get(name, 0.0) + delta * w / total
        else:
            cur["outside"] += delta
        cur["last"], cur["_cut"] = float(u), h
    for a in out.values():
        a["until"] = a.pop("_cut")
    return out


def ledger_active(events: list[tuple[int, str]]) -> dict[int, set[str]]:
    """장부 이벤트 (시각, 출처) -> 15분 칸마다 활동 중인 출처들."""
    out: dict[int, set[str]] = {}
    for ts, src in events:
        start = ts - ts % ACCOUNT_BUCKET_SEC
        for t in range(start, ts + LEDGER_ACTIVE_SEC, ACCOUNT_BUCKET_SEC):
            out.setdefault(t, set()).add(src)
    return out


def account_insights(windows: list[dict], summary: dict, history: list[tuple],
                     now: int, tracking_since: int | None = None,
                     active_src: dict[int, set[str]] | None = None, local_known: bool = True) -> dict:
    """상세 화면 분석 카드용 추정치. 창의 external_pct·origin_pct·ext_split 도 여기서 채운다.

    tokens_per_pct: 창 1% 당 로컬 토큰. 외부 사용이 섞인 창은 비율이 낮아지므로
    로컬 사용이 있는 창 중 비율이 가장 높은(가장 순수한) 창을 기준으로 삼는다.
    기록 시작 전에 이미 쓴 몫(untracked)은 빼고 그 뒤 증가분만 나눈다.
    active_src: 15분 칸 -> 그때 장부에 활동이 있던 출처들(ledger_active).
    """
    def wtokens(w: dict) -> int:
        return (w["input"] + w["output"] + w["cache_create"] + w["cache_read"]
                - w.get("_pre_tokens", 0))

    def tracked(w: dict) -> float:                 # 기록 시작 뒤 증가분(0-1)
        return max(0.0, w["peak"] - (w["untracked"] or 0.0))

    def ratio_of(ws: list[dict]) -> list[float]:
        return [wtokens(w) / (tracked(w) * 100) for w in ws
                if w["requests"] and w["untracked"] is not None and tracked(w) > 0]

    # 끝난 창에서 1%당 토큰을 잡는다. 끝난 창이 없으면(7d 창의 첫 주) 지금 창 자신으로 잡게 되어
    # 그 외가 늘 0 으로 나오므로, 그때는 비율은 기기별 몫 나누기에만 쓰고 그 외는 미상(None)으로 둔다.
    closed_ratios = ratio_of([w for w in windows if not w["active"]])
    basis = "closed" if closed_ratios else ("active" if ratio_of(windows) else None)
    per_pct = max(closed_ratios) if closed_ratios else (max(ratio_of(windows)) if basis else None)
    for w in windows:
        attr = w.get("_attr")
        local = wtokens(w) / per_pct if per_pct else 0.0
        eff = tracked(w) * 100
        w["untracked_pct"] = None if w["untracked"] is None else w["untracked"] * 100
        w["origin_pct"], w["origin_est"], w["ext_split"] = {}, {}, {}
        w["proxy_from"] = int(attr["from"]) if attr else None
        if attr:
            # 측정 밖 구간만 추정한다: 측정 전 증가분(첫 관측값 - 기록 전 몫) + 마지막 오름 뒤 프로브가 더 본 몫.
            # 측정 몫(실선)은 프록시 기록 그대로.
            w["origin_pct"] = dict(attr["shares"])
            if w["untracked"] is not None:
                # 측정이 기록 시작보다 먼저 시작했으면 기록 전 몫은 첫 관측값까지만 - 그 뒤는 측정 몫이 이미 센다
                w["untracked_pct"] = min(w["untracked"], attr["base"]) * 100
                eff = (max(0.0, attr["base"] * 100 - w["untracked_pct"])
                       + max(0.0, w["peak"] * 100 - attr["last"] * 100))
            else:
                eff = None
            local = sum(w["by_origin"].values()) / per_pct if per_pct else 0.0
        if eff is None:
            ext_part = None                          # 기록 전 몫을 몰라 측정 전 구간을 가를 수 없다
        elif w["untracked"] is None:
            ext_part = None                          # 훅 기록 전 - 로컬 몫을 알 수 없다
        elif not local_known:
            ext_part = None                          # 토큰 스캔을 껐거나 첫 스캔 전 - requests=0 이 '안 씀'이 아니다
        elif not (w["by_origin"] if attr else w["requests"]):
            ext_part = eff                           # 로컬 사용이 없으면 전부 밖에서 쓴 것
        elif basis != "closed":
            ext_part = None                          # 기준 창 부족 - 그 외를 가를 수 없다
        else:
            ext_part = max(0.0, eff - local)
        if attr:
            # 측정 구간의 그 외 = 프록시 요청이 하나도 끝나지 않은 오름
            measured_ext = attr["outside"]
            if ext_part is None and (eff is None or eff >= 0.5):
                w["external_pct"] = None
            else:
                w["external_pct"] = (ext_part or 0.0) + measured_ext
        else:
            w["external_pct"] = ext_part
        # 출처별 추정 몫(%p, 빗금). 1%당 토큰 추정이 어긋나 로컬 합이 증가분을 넘으면 증가분에 맞춰 줄인다.
        if per_pct and w.get("by_origin") and eff is not None and w["untracked"] is not None:
            scale = min(1.0, eff / local) if local else 0.0
            w["origin_est"] = {o: t / per_pct * scale for o, t in w["by_origin"].items()}
        # 그 외 몫 중 장부 활동이 있던 칸에서 실제로 관측된 증가분만 그 출처에 붙인다(추정).
        # 기록 시작 전 증가(그 직전 조회를 기준점으로 남긴다)나 첫 조회 전 몫처럼 시점을 모르는 몫은
        # 귀속하지 않고 바깥으로 남긴다. 귀속 합이 그 외를 넘으면 그 외에 맞춰 줄인다.
        # per_pct 는 로컬 토큰을 빼는 데만 쓴다. 로컬 사용이 한 번도 없어 per_pct 가 없는 계정(장부 출처만 쓰는
        # 계정)도 귀속은 해야 한다 - 이때는 뺄 로컬 토큰이 없으니 아무 값이나 같다.
        # 측정 구간은 이미 기기별로 나뉘었으므로 측정 시작 전 샘플만 쓴다.
        ext_room = ext_part if attr else w["external_pct"]
        if ext_room and active_src:
            samples = w["_samples"]
            if tracking_since is not None:
                before = [s for s in samples if s[0] <= tracking_since]
                samples = before[-1:] + [s for s in samples if s[0] > tracking_since]
            if attr:
                samples = [s for s in samples if s[0] <= attr["from"]]
            used = w["_local"](samples[0][0], samples[-1][0]) if len(samples) > 1 else []
            slots = external_slots(samples, used, per_pct or 1e18)
            shares: dict[str, float] = {}
            for t, v in slots.items():
                srcs = active_src.get(t)
                if srcs:
                    for src in srcs:
                        shares[src] = shares.get(src, 0.0) + v / len(srcs)
            total = sum(shares.values())
            scale = min(1.0, ext_room / total) if total else 0.0
            w["ext_split"] = {src: v * scale for src, v in shares.items()}
    closed = [w for w in windows if not w["active"] and w["external_pct"] is not None]
    peak_sum = sum(tracked(w) * 100 for w in closed)
    eta = None
    active = next((w for w in windows if w["active"]), None)
    if active:
        pts = active["_samples"]
        if len(pts) >= 2 and pts[-1][1] > pts[-2][1] and pts[-1][1] < 1.0:
            (t1, u1), (t2, u2) = pts[-2], pts[-1]
            eta = int(t2 + (1.0 - u2) * (t2 - t1) / (u2 - u1))
            if eta >= active["reset"]:
                eta = None                  # 이 속도면 초기화 전에 안 닿는다
    fed = summary["input"] + summary["cache_create"] + summary["cache_read"]
    for w in windows:                       # 계산용 칸은 응답에 싣지 않는다
        w.pop("_samples", None)
        w.pop("_local", None)
        w.pop("_pre_tokens", None)
        w.pop("_attr", None)
    return {
        "tokens_per_pct": per_pct,
        "per_pct_basis": basis,
        "external_share": (sum(w["external_pct"] for w in closed) / peak_sum
                           if peak_sum else None),
        "eta_5h": eta,
        "cache_read_share": summary["cache_read"] / fed if fed else None,
        "limit_hits": sum(1 for w in windows if w["hit_at"] is not None),
    }


class TokenScanner:
    """~/.claude/projects JSONL 증분 스캐너. 백그라운드 스레드 1개로만 돈다.

    mtime+size 가 같은 파일은 건너뛰고, 바뀐 파일만 다시 파싱한다(uniq 로 dedup).
    실프로브·네트워크와 무관한 로컬 디스크 읽기라 프로브 예산을 쓰지 않는다.
    """

    def __init__(self, db: DashDB, root: str | Path, enabled: bool = True,
                 services_dir: str | Path | None = None, projects: Any = None):
        self.db = db
        self.projects = projects           # Projects | None - 스캔이 끝날 때 봇·작업공간 이름을 다시 읽는다
        self.root = Path(root).expanduser()
        self.services_dir = services_dir   # 외부 서비스 기록 폴더(<이름>/projects 도 함께 읽는다)
        self.enabled = enabled
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.scanning = False
        self.progress = {"done": 0, "total": 0}
        self.error: str | None = None
        self._bad: dict[str, int] = {}     # 파일별 깨진 줄 수 - 파일을 다시 읽어도 늘었을 때만 알린다
        self._summed = False               # 켜진 뒤 첫 스캔 요약을 적었는가
        raw = db.meta_get("tokens_scanned_at")
        self.scanned_at: int | None = int(raw) if raw and raw.isdigit() else None
        if db.meta_get("pricing_version") != pricing_version():
            # 단가표·스키마가 바뀌면 저장된 토큰 수로 비용만 다시 계산하고, 남아 있는 로그는 다시 읽는다.
            # 지우고 다시 만들면 Claude Code 가 이미 지운 로그의 이력이 영구히 사라진다(이 DB 가 그 이력의 유일한 저장소).
            # 다시 읽을 때 기존 행의 빈 칸(at·session·project)은 채운다(add_entries). 로그가 이미 지워진 행은
            # 빈 칸으로 남지만 지우는 것보다 낫다.
            if db.meta_get("pricing_version"):
                log.info("단가표나 집계 형식이 바뀜 - 비용을 다시 계산하고 기록을 처음부터 다시 읽는다")
            db.recost_entries()
            db.meta_set("pricing_version", pricing_version())
            self.scanned_at = None

    def stale(self) -> bool:
        return self.scanned_at is None or (now_i() - self.scanned_at) > TOKENS_RESCAN_SEC

    def kick(self, force: bool = False) -> bool:
        """스캔 스레드를 시작한다. 이미 도는 중이거나 최신이면 False."""
        if not self.enabled:
            return False
        with self._lock:
            if self.scanning or (not force and not self.stale()):
                return False
            self.scanning = True
            self.error = None
            self._thread = threading.Thread(
                target=self._scan, name="tokens-scan", daemon=True)
            self._thread.start()
            return True

    def _scan(self) -> None:
        t0, read, seen, skipped, bad_new = time.monotonic(), 0, 0, 0, 0
        try:
            try:
                files = sorted(self.root.rglob("*.jsonl"))
            except OSError:
                files = []
            files += service_jsonl_files(self.services_dir)
            self.progress = {"done": 0, "total": len(files)}
            for path in files:
                try:
                    st = path.stat()
                except OSError:
                    skipped += 1
                    self.progress["done"] += 1
                    continue
                meta = (int(st.st_mtime), int(st.st_size))
                if self.db.file_meta(str(path)) != meta:
                    events: list[tuple] = []
                    smeta: dict[str, dict] = {}
                    bad: list[int] = []
                    entries = parse_claude_jsonl(path, events, smeta, bad)
                    self.db.add_entries(entries)
                    seen += len(entries)
                    read += 1
                    bad_new += max(0, len(bad) - self._bad.get(str(path), 0))
                    self._bad[str(path)] = len(bad)
                    self.db.add_limit_events(events)
                    self.db.add_session_meta(smeta)
                    self.db.set_file_meta(str(path), *meta)
                self.progress["done"] += 1
            if self.projects is not None:
                self.projects.refresh()
            self.scanned_at = now_i()
            self.db.meta_set("tokens_scanned_at", str(self.scanned_at))
            secs = time.monotonic() - t0
            # 스캔은 화면이 열려 있는 동안 되풀이된다. 첫 스캔, 오래 걸린 스캔, 못 읽은 것이 있는 스캔만 적는다.
            if not self._summed or secs >= SLOW_SCAN_SEC or skipped or bad_new:
                self._summed = True
                log.log(logging.WARNING if skipped or bad_new else logging.INFO,
                        "토큰 스캔: 파일 %d개 중 바뀐 %d개를 읽음(사용량 줄 %d개), 못 연 파일 %d개, 깨진 줄 %d개, %.1f초",
                        len(files), read, seen, skipped, bad_new, secs)
        except Exception as exc:                          # 스캐너는 죽지 않는다
            self.error = type(exc).__name__
            log.warning("토큰 스캔 실패: %s", type(exc).__name__)
        finally:
            self.scanning = False


def notify_macos(title: str, message: str) -> bool:
    """macOS 알림 센터로 보낸다. osascript 가 없거나 실패해도 동작에는 영향 없다."""
    exe = shutil.which("osascript")
    if not exe:
        return False
    script = "display notification %s with title %s" % (
        json.dumps(message, ensure_ascii=False), json.dumps(title, ensure_ascii=False))
    try:
        proc = subprocess.run([exe, "-e", script], capture_output=True, timeout=5)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ---------------------------------------------------------------- cct 어댑터

class CctResult:
    """cct 한 번 실행의 결과. out/err 에는 이미 마스킹된 값만 담는다."""

    __slots__ = ("rc", "out", "err", "ms", "cmd")

    def __init__(self, rc: int, out: str, err: str, ms: int, cmd: str):
        self.rc = rc
        self.out = out
        self.err = err
        self.ms = ms
        self.cmd = cmd

    @property
    def ran(self) -> bool:
        """명령이 끝까지 돌았다(rc 가 0 이 아니어도). 시간 초과, 실행 실패, 신호로 죽은 것은 거짓."""
        return self.rc >= 0 and self.rc not in (124, 125)

    @property
    def message(self) -> str:
        """토스트용 한 줄. 이미 마스킹된 문자열이다."""
        body = (self.out or self.err or "").strip()
        return body.splitlines()[0] if body else ""


class Cct:
    """실제 cct 호출. zsh -f 로 rc 파일을 건너뛰고 cct.sh 를 명시 source 한다.

    zsh -l -c / zsh -i 는 .zshrc 를 읽지 않아 cct 함수가 없다(PLAN 8 함정).
    """

    def __init__(self, cct_path: str | Path, home: str | Path | None = None,
                 services_dir: str | Path | None = None, proxy_config: str | Path | None = None):
        self.cct_path = str(cct_path)
        self.home = str(home or Path.home())
        self.fake = False
        # 로컬 프록시 설정. wallet 이 적혀 있으면 cct 호출도 그 지갑을 본다(마스터가 보는 상태에 쓰이게).
        self.proxy_config = str(Path(proxy_config).expanduser()) if proxy_config else None
        # cct svc-use/svc-ls 가 볼 서비스 폴더. 대시보드 --services-dir 과 같은 값을 펼쳐서 넘긴다.
        self.services_dir = str(Path(services_dir).expanduser()) if services_dir else None

    def base_env(self) -> dict:
        # 서버 자신의 env(특히 ANTHROPIC_*, CLAUDE_*)를 상속시키지 않는다.
        # ~/.local/bin 은 cct check 가 claude 바이너리를 찾는 데 필요하다.
        # 예외는 기본 라벨 하나다 - 없으면 cct 가 main 으로 보고 doctor 가 늘 실패한다. 형식은 cct 가 검사한다.
        default_label = os.environ.get("CCT_DEFAULT_LABEL")
        return {
            "HOME": self.home,
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin:" + self.home + "/.local/bin",
            "LC_ALL": "C",
            "TERM": "dumb",
            "CCT_STICKY": "0",
            "CCT_SWITCH_BY": "dashboard",     # 계정 전환 이력(cct proxy history)에 누가 바꿨는지
            **({"CCT_DEFAULT_LABEL": default_label} if default_label else {}),
            **({"CCT_SERVICES_DIR": self.services_dir} if self.services_dir else {}),
            **self._proxy_env(),
        }

    def _proxy_env(self) -> dict:
        if not self.proxy_config:
            return {}
        env = {"CCT_PROXY_CONFIG": self.proxy_config}
        wallet = proxy_config(self.proxy_config).get("wallet")
        if isinstance(wallet, str) and wallet.startswith("/"):
            env["CCT_ENV_FILE"] = wallet
        return env

    def build_env(self, env_extra: dict | None = None) -> dict:
        """clean env 에 호출별 덮어쓰기를 적용한다. 값이 None 이면 그 키를 뺀다."""
        env = self.base_env()
        for key, value in (env_extra or {}).items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    def run(self, args: list[str], stdin_text: str | None = None,
            timeout: int = TIMEOUT_DEFAULT, env_extra: dict | None = None) -> CctResult:
        cmd = [
            "/bin/zsh", "-f", "-c", 'source "$1"; shift; cct "$@"', "cct-dash",
            self.cct_path, *args,
        ]
        env = self.build_env(env_extra)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                cmd, env=env, input=stdin_text, capture_output=True,
                text=True, timeout=timeout,
            )
            rc, out, err = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired:
            rc, out, err = 124, "", "시간 초과 (%d초)" % timeout
        except OSError as exc:
            # 예외 문자열에 stdin(토큰)이 섞이지 않도록 종류만 남긴다.
            rc, out, err = 125, "", "실행 실패: %s" % type(exc).__name__
        ms = int((time.monotonic() - t0) * 1000)
        return CctResult(rc, mask(strip_ansi(out)), mask(strip_ansi(err)), ms,
                         mask("cct " + " ".join(args)))

    def wallet_path(self) -> Path:
        return Path(self.base_env().get("CCT_ENV_FILE") or self.home + "/.claude/tokens.env")

    def wallet_sig(self) -> list[int] | None:
        """지갑 파일의 지문. 토큰을 바꾸면 달라진다(내용은 읽지 않는다). 못 읽으면 None."""
        try:
            st = self.wallet_path().stat()
        except OSError:
            return None
        return [st.st_ino, st.st_mtime_ns, st.st_size]

    def signature(self) -> tuple:
        """읽기 명령의 답을 바꾸는 파일들의 지문. 터미널에서 친 cct use 도 여기서 드러난다."""
        wallet = self.wallet_path()
        side = Path(str(wallet) + ".fallback")
        paths = [wallet, wallet.with_name("cct-active"), Path(str(wallet) + ".bak"), Path(str(wallet) + ".lock"),
                 side / "order", side / "blocked", side / "proxy", side / "proxy-devices", side / "runs",
                 Path(self.cct_path)]
        if self.proxy_config:
            paths.append(Path(self.proxy_config))
        if self.services_dir:
            paths.append(Path(self.services_dir))
            for _name, d in service_dirs(self.services_dir):
                paths += [d / "auth" / "token", d / "assign.jsonl"]      # 내용은 읽지 않고 지문만 본다
        sig: list = []
        for p in paths:
            try:
                st = p.lstat()
                sig.append((st.st_ino, st.st_mtime_ns, st.st_size, st.st_mode))
            except OSError:
                sig.append(None)
        return tuple(sig)

    # -- 읽기(오프라인)
    def status(self) -> tuple[dict, CctResult]:
        # clean env 의 CCT_STICKY=0 을 그대로 두면 status 가 항상 sticky: disabled 로 보고된다.
        # 표시용 읽기에서는 키를 빼서 cct 기본값(enabled)을 그대로 읽는다.
        r = self.run(["status"], env_extra={"CCT_STICKY": None})
        return parse_status(r.out), r

    def doctor(self) -> tuple[dict, CctResult]:
        r = self.run(["doctor"], env_extra={"CCT_STICKY": None})
        return {"at": now_i(), "rc": r.rc, "items": parse_doctor(r.out)}, r

    def ls(self) -> tuple[list[dict], CctResult]:
        r = self.run(["ls"], env_extra={"CCT_STICKY": None})
        return parse_ls(r.out), r

    # -- 프로브(실호출, 사용량 소비)
    def usage(self, label: str) -> tuple[dict, CctResult]:
        r = self.run(["usage", "--json", label], timeout=TIMEOUT_USAGE)
        return parse_usage_line(r.out, label), r

    def check(self, label: str) -> tuple[str, CctResult]:
        r = self.run(["check", label], timeout=TIMEOUT_CHECK)
        result = {0: "valid", 1: "invalid", 2: "missing"}.get(r.rc, "unknown")
        return result, r

    # -- 전환·쓰기
    def use(self, label: str) -> CctResult:
        # base_env 의 CCT_STICKY=0 을 그대로 두면 WP1 계약상 use 가 rc 1 로 거부된다.
        # 활성 전환은 sticky 기록이 목적이므로 이 호출에서만 1 로 올린다.
        return self.run(["use", label], env_extra={"CCT_STICKY": "1"})

    def off(self) -> CctResult:
        return self.run(["off"])

    def add(self, label: str, token: str, overwrite: bool = False) -> CctResult:
        # 토큰은 stdin 으로만 넘긴다. argv 에는 라벨만 들어간다.
        # 덮어쓰기 확인 프롬프트는 두 번째 줄로 답해야 한다(첫 줄만 주면 EOF 로 취소).
        stdin_text = token + "\n" + ("y\n" if overwrite else "")
        return self.run(["add", label], stdin_text=stdin_text)

    def rm(self, label: str) -> CctResult:
        return self.run(["rm", label, "--force"])

    def rename(self, old: str, new: str) -> CctResult:
        return self.run(["rename", old, new])

    # -- 폴백(오프라인). 응답은 cct --json 그대로 - 경로는 폴더 이름만 담겨 온다.
    def fallback_show(self) -> tuple[dict | None, CctResult]:
        r = self.run(["fallback", "--json"])
        return parse_json_tail(r.out), r

    def fallback_order(self, labels: list[str] | None) -> tuple[dict | None, CctResult]:
        args = ["fallback", "order", *(labels if labels else ["--reset"]), "--json"]
        r = self.run(args)
        return parse_json_tail(r.out), r

    def fallback_switch(self, label: str, runs: list[str] | None) -> tuple[dict | None, CctResult]:
        r = self.run(["fallback", "switch", label, *(runs if runs else ["--all"]), "--json"])
        return parse_json_tail(r.out), r

    def fallback_unblock(self, label: str) -> tuple[dict | None, CctResult]:
        r = self.run(["fallback", "unblock", label, "--json"])
        return parse_json_tail(r.out), r

    # -- 외부 서비스 계정 지정(오프라인). 토큰은 cct 가 서비스 폴더에 쓰고 여기로는 오지 않는다.
    def svc_ls(self) -> tuple[list[dict] | None, CctResult]:
        r = self.run(["svc-ls", "--json"])
        if r.rc != 0:
            return None, r
        rows = []
        for line in r.out.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if (isinstance(obj, dict) and isinstance(obj.get("name"), str)
                    and SERVICE_NAME_RE.match(obj["name"])
                    and obj.get("state") in ("ok", "unmatched", "unset")
                    and (obj.get("label") is None or label_format_ok(obj.get("label")))):
                rows.append({"name": obj["name"], "label": obj.get("label"), "state": obj["state"],
                             "fallback": obj.get("fallback") is True})
        return rows, r

    def svc_use(self, name: str, label: str | None) -> CctResult:
        return self.run(["svc-use", name, label if label else "--clear"])

    def svc_fallback(self, name: str, on: bool) -> CctResult:
        return self.run(["svc-fallback", name, "on" if on else "off"])

    # -- 로컬 프록시 전역 계정(오프라인). 응답에 토큰은 없다.
    def proxy_state(self) -> tuple[dict | None, CctResult]:
        r = self.run(["proxy", "state", "--json"])
        return parse_json_tail(r.out), r



class FakeCct(Cct):
    """픽스처 기반 가짜 cct. run() 만 갈아끼워 파서·상위 로직은 실경로와 같은 길을 탄다.

    실제 프로세스를 띄우지 않으므로 개발·테스트 중 실프로브가 0회로 유지된다.
    """

    def __init__(self, fixtures: str | Path, home: str | Path | None = None,
                 delay: float = 0.3, rebase: bool = True):
        super().__init__(cct_path=str(Path(fixtures)) + " (fake)", home=home)
        self.fake = True
        self.fixtures = Path(fixtures)
        self.delay = delay
        self.rebase = rebase
        self.calls: list[dict] = []   # 테스트 검증용 기록. 로그·응답으로는 나가지 않는다.
        self.lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        wallet = json.loads((self.fixtures / "wallet.json").read_text(encoding="utf-8"))
        self.static = wallet["status"]
        self.active = wallet.get("active") or ""
        self.default = wallet.get("default") or ""
        self.fixture_now = int(wallet.get("fixture_now", 0))
        self.accounts: dict[str, dict] = {}
        self.order: list[str] = []
        for item in wallet["accounts"]:
            self.accounts[item["label"]] = {
                "has_token": bool(item.get("has_token", True)),
                "check_rc": int(item.get("check_rc", 0)),
            }
            self.order.append(item["label"])
        self.usage_lines: dict[str, dict] = {}
        raw = (self.fixtures / "usage.ndjson").read_text(encoding="utf-8")
        for line in raw.splitlines():
            line = line.strip()
            if line:
                obj = json.loads(line)
                self.usage_lines[obj["label"]] = obj
        self.doctor_lines = [
            l for l in (self.fixtures / "doctor.txt").read_text(encoding="utf-8").splitlines()
            if l.strip()
        ]
        # 폴백 상태: 시각은 지금 기준 오프셋으로 둔다(픽스처가 늘 "지금"처럼 보이게).
        fb_path = self.fixtures / "fallback.json"
        fb = json.loads(fb_path.read_text(encoding="utf-8")) if fb_path.exists() else {}
        now = now_i()
        self.fb_order: list[str] | None = list(fb["order"]) if "order" in fb else None
        self.fb_blocked: dict[str, dict] = {
            b["label"]: {"until": now + int(b["until_offset"]), "reason": b["reason"],
                         "since": now + int(b["since_offset"])}
            for b in fb.get("blocked", [])
        }
        self.fb_runs: list[dict] = []
        self.svc: dict[str, str | None] = {"memsvc": self.order[0] if self.order else None}
        # 로컬 프록시 픽스처: 전역 계정 + 기기 2개(하나는 적용됨, 하나는 끊김). 중립 기기 이름.
        self.proxy_installed = True
        self.proxy = {"epoch": "0f1e2d3c4b5a6978", "version": 7, "label": self.order[0] if self.order else "",
                      "label_since": 5, "updated": now - 600, "reason": "use"}
        self.proxy_peers = {"pc-one": {"last_seen": now - 3, "acked_epoch": "0f1e2d3c4b5a6978", "acked": 7},
                            "pc-two": {"last_seen": now - 7200, "acked_epoch": "0f1e2d3c4b5a6978", "acked": 4}}
        self.svc_fb: set[str] = set()
        for r in fb.get("runs", []):
            self.fb_runs.append({
                "run": r["run"], "session": r.get("session"), "label": r["label"],
                "start_label": r.get("start_label"), "force": None, "project": r.get("project"),
                "last_active": now + int(r.get("last_offset", 0)),
                "history": [{"label": h["label"], "at": now + int(h["at_offset"]),
                             "reason": h["reason"]} for h in r.get("history", [])],
            })

    # -- 출력 조립(실제 cct 출력 형식을 그대로 흉내낸다)
    def _status_text(self) -> str:
        lines = [
            "wallet: %s" % self.static["wallet"],
            "mode: %s" % self.static["mode"],
            "accounts: %d" % len(self.order),
            "active: %s" % (self.active if self.active else "none"),
            "default: %s" % self.default,
            "sticky: %s" % self.static["sticky"],
            "claude: %s" % self.static["claude"],
            "claude-version: %s" % self.static["claude_version"],
        ]
        return "\n".join(lines) + "\n"

    def _ls_text(self) -> str:
        out = []
        for label in self.order:
            line = "  cct " + label
            if not self.accounts[label]["has_token"]:
                line += "   (비어있음)"
            if label == self.active:
                line += "   ← 활성"
            out.append(line)
        if not out:
            return "  (등록된 계정 없음 - 등록: cct add <라벨>)\n"
        return "\n".join(out) + "\n"

    def _doctor_text(self) -> str:
        body = "\n".join(l.replace("{accounts}", str(len(self.order))) for l in self.doctor_lines)
        return body + "\n"

    def _usage_text(self, label: str) -> str:
        obj = self.usage_lines.get(label)
        if obj is None:
            obj = {"label": label, "state": "no_token", "org": None,
                   "now": self.fixture_now, "probe": None, "windows": None}
        obj = json.loads(json.dumps(obj))
        if not self.accounts.get(label, {}).get("has_token", False):
            obj.update({"state": "no_token", "org": None, "probe": None, "windows": None})
        delta = (now_i() - self.fixture_now) if (self.rebase and self.fixture_now) else 0
        obj["now"] = int(obj.get("now") or self.fixture_now) + delta
        windows = obj.get("windows")
        if isinstance(windows, dict) and delta:
            for w in windows.values():
                if isinstance(w, dict) and isinstance(w.get("reset"), int):
                    w["reset"] += delta
        return json.dumps(obj, ensure_ascii=False) + "\n"

    def wallet_sig(self) -> list[int] | None:
        with self.lock:
            return [sum(c["args"][0] in ("add", "rm", "rename") for c in self.calls)]

    # -- 실행
    def run(self, args: list[str], stdin_text: str | None = None,
            timeout: int = TIMEOUT_DEFAULT, env_extra: dict | None = None) -> CctResult:
        t0 = time.monotonic()
        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            self.calls.append({"args": list(args), "stdin": stdin_text})
            rc, out, err = self._dispatch(list(args), stdin_text)
        ms = int((time.monotonic() - t0) * 1000)
        return CctResult(rc, mask(strip_ansi(out)), mask(strip_ansi(err)), ms,
                         mask("cct " + " ".join(args)))

    def _dispatch(self, args: list[str], stdin_text: str | None) -> tuple[int, str, str]:
        if not args:
            return 2, "", "사용법: cct <라벨|서브커맨드>"
        cmd, rest = args[0], args[1:]
        if cmd == "status":
            return 0, self._status_text(), ""
        if cmd == "doctor":
            rc = 1 if any(l.startswith("FAIL") for l in self.doctor_lines) else 0
            return rc, self._doctor_text(), ""
        if cmd in ("ls", "list"):
            return 0, self._ls_text(), ""
        if cmd == "usage":
            labels = [a for a in rest if a != "--json"]
            if len(labels) > 1:
                return 2, "", "사용법: cct usage [--json] [라벨|--all]"
            if not labels or labels[0] == "--all":
                return 0, "".join(self._usage_text(l) for l in self.order), ""
            if not valid_label(labels[0]):
                return 2, "", "❌ 라벨 형식 오류"
            return 0, self._usage_text(labels[0]), ""
        if cmd == "check":
            if not rest:
                rc, body = 0, "전체 계정 토큰 점검 (실제 호출, 계정당 수 초)\n"
                for label in self.order:
                    one_rc, text, _ = self._check_one(label)
                    body += text
                    if one_rc != 0:
                        rc = 1
                return rc, body, ""
            return self._check_one(rest[0])
        if cmd == "use":
            return self._use(rest)
        if cmd == "off":
            self.active = ""
            return 0, "✓ 활성 계정 해제 완료. 다시 선택하려면 cct <라벨> 명령을 실행하세요.\n", ""
        if cmd == "add":
            return self._add(rest, stdin_text)
        if cmd == "rm":
            return self._rm(rest)
        if cmd == "rename":
            return self._rename(rest)
        if cmd == "fallback":
            return self._fallback(rest)
        if cmd == "svc-ls":
            return self._svc_ls(rest)
        if cmd == "svc-use":
            return self._svc_use(rest)
        if cmd == "svc-fallback":
            return self._svc_fallback(rest)
        if cmd == "proxy":
            return self._proxy(rest)
        return 2, "", "알 수 없는 명령"

    def _proxy(self, rest: list[str]) -> tuple[int, str, str]:
        if rest == ["state", "--json"]:
            if not self.proxy_installed:
                return 0, json.dumps({"installed": False, "proxy": "down", "epoch": "", "version": 0,
                                      "label": "", "label_since": 0, "updated": 0, "reason": "",
                                      "status": None}) + "\n", ""
            p = dict(self.proxy)
            status = {"ok": True, "label": p["label"], "master_label": p["label"], "epoch": p["epoch"],
                      "version": p["version"], "device": "mac", "master": "local",
                      "peers": json.loads(json.dumps(self.proxy_peers))}
            return 0, json.dumps(dict(p, installed=True, proxy="up", status=status)) + "\n", ""
        if len(rest) == 2 and rest[0] == "use":
            label = rest[1]
            if not valid_label(label):
                return 2, "", "❌ 라벨 형식 오류"
            if label not in self.accounts or not self.accounts[label]["has_token"]:
                return 1, "", "❌ '%s' 토큰 없음" % label
            rc, out, err = self._proxy_switch(label)
            if rc == 0:
                self.active = label              # cct proxy use 도 sticky 를 같이 옮긴다
            return rc, out, err
        return 2, "", "사용법: cct proxy ..."

    # 픽스처 서비스 하나(중립 이름). 지정 상태만 메모리에 둔다.
    def _svc_ls(self, rest: list[str]) -> tuple[int, str, str]:
        if rest not in ([], ["--json"]):
            return 2, "", "사용법: cct svc-ls [--json]"
        lines = []
        for name, label in sorted(self.svc.items()):
            fb = name in self.svc_fb
            if label is None:
                lines.append({"name": name, "label": None, "state": "unset", "fallback": fb})
            elif label in self.accounts and self.accounts[label]["has_token"]:
                lines.append({"name": name, "label": label, "state": "ok", "fallback": fb})
            else:
                lines.append({"name": name, "label": None, "state": "unmatched", "fallback": fb})
        return 0, "".join(json.dumps(x) + "\n" for x in lines), ""

    def _svc_use(self, rest: list[str]) -> tuple[int, str, str]:
        if len(rest) != 2 or not SERVICE_NAME_RE.match(rest[0]):
            return 2, "", "사용법: cct svc-use <서비스> <라벨|--clear>"
        name, label = rest
        if label != "--clear" and not valid_label(label):
            return 2, "", "❌ 라벨 형식 오류"
        if name not in self.svc:
            return 1, "", "❌ '%s' 서비스는 계정 지정을 받지 않습니다." % name
        if label == "--clear":
            self.svc[name] = None
            return 0, "✅ %s: 계정 지정을 해제했습니다. 서비스 기본값을 씁니다.\n" % name, ""
        acc = self.accounts.get(label)
        if acc is None or not acc["has_token"]:
            return 1, "", "❌ '%s' 계정 토큰 없음" % label
        self.svc[name] = label
        return 0, "✅ %s → %s\n" % (name, label), ""

    def _svc_fallback(self, rest: list[str]) -> tuple[int, str, str]:
        if len(rest) != 2 or not SERVICE_NAME_RE.match(rest[0]) or rest[1] not in ("on", "off"):
            return 2, "", "사용법: cct svc-fallback <서비스> on|off"
        name, mode = rest
        if name not in self.svc:
            return 1, "", "❌ '%s' 서비스는 계정 지정을 받지 않습니다." % name
        if mode == "on":
            self.svc_fb.add(name)
        else:
            self.svc_fb.discard(name)
        return 0, "✅ %s: 429 폴백 %s\n" % (name, "켜짐" if mode == "on" else "꺼짐"), ""

    def _check_one(self, label: str) -> tuple[int, str, str]:
        if not valid_label(label):
            return 2, "", "❌ 라벨 형식 오류"
        acc = self.accounts.get(label)
        if acc is None or not acc["has_token"]:
            return 2, "  %s : ❓ 토큰 없음\n" % label, ""
        if acc["check_rc"] == 0:
            return 0, "  %s : ✅ 유효\n" % label, ""
        return 1, "  %s : ❌ 무효 또는 실패 (재발급이 필요할 수 있습니다)\n" % label, ""

    def _use(self, rest: list[str]) -> tuple[int, str, str]:
        if len(rest) != 1:
            return 2, "", "사용법: cct use <라벨>"
        label = rest[0]
        if not valid_label(label):
            return 2, "", "❌ 라벨 형식 오류"
        acc = self.accounts.get(label)
        if acc is None or not acc["has_token"]:
            return 1, "", "❌ '%s' 토큰 없음" % label
        line = "✓ 활성 계정: %s (열린 다른 셸은 cct refresh 실행)\n" % label
        if self.proxy_installed:                 # 픽스처는 마스터 기기 - cct use 가 전역 계정도 옮긴다(sticky 먼저)
            b = self.fb_blocked.get(label)
            if b and (b["until"] == 0 or b["until"] > now_i()):
                return 1, "", "❌ '%s' 계정은 막혀 있습니다. cct fallback unblock %s 명령으로 해제한 뒤 다시 시도하세요." % (label, label)
            self.active = label
            rc, out, err = self._proxy_switch(label)
            return rc, line + out, err
        self.active = label
        return 0, line, ""

    def _proxy_switch(self, label: str) -> tuple[int, str, str]:
        b = self.fb_blocked.get(label)
        if b and (b["until"] == 0 or b["until"] > now_i()):
            return 1, "", "❌ '%s' 계정이 막혀 있습니다. cct fallback unblock %s 실행 뒤 다시 전환하세요." % (label, label)
        if self.proxy["label"] == label:
            return 0, "이미 전역 계정이 '%s'입니다.\n" % label, ""
        v = self.proxy["version"] + 1
        self.proxy.update({"version": v, "label": label, "label_since": v, "updated": now_i(), "reason": "use"})
        self.proxy_peers["pc-one"].update({"acked": v, "last_seen": now_i()})
        return 0, "✓ 전역 계정 → %s (v%d). 프록시를 거치는 런타임은 다음 요청부터 이 계정을 씁니다.\n" % (label, v), ""

    def _add(self, rest: list[str], stdin_text: str | None) -> tuple[int, str, str]:
        if len(rest) != 1:
            return 2, "", "사용법: cct add <라벨>"
        label = rest[0]
        if not valid_label(label):
            return 2, "", "❌ 라벨 형식 오류"
        lines = (stdin_text or "").split("\n")
        token = lines[0] if lines else ""
        if not token:
            return 1, "", "❌ 토큰이 비어 있음"
        if label in self.accounts and self.accounts[label]["has_token"]:
            answer = lines[1].strip().lower() if len(lines) > 1 else ""
            if answer != "y":
                return 1, "", "취소됨 (기존 토큰 유지)"
        self.accounts[label] = {"has_token": True, "check_rc": 0}
        if label not in self.order:
            self.order.append(label)
        self.usage_lines.pop(label, None)
        return 0, "✓ [%s] 등록 완료\n" % label, ""

    def _rm(self, rest: list[str]) -> tuple[int, str, str]:
        labels = [a for a in rest if a != "--force"]
        if len(labels) != 1:
            return 2, "", "사용법: cct rm <라벨> [--force]"
        label = labels[0]
        if label not in self.accounts:
            return 1, "", "❌ '%s' 계정 없음" % label
        self.accounts.pop(label)
        self.order.remove(label)
        self.usage_lines.pop(label, None)
        if self.active == label:
            self.active = ""
        return 0, "✓ [%s] 계정 삭제 완료\n" % label, ""

    def _rename(self, rest: list[str]) -> tuple[int, str, str]:
        if len(rest) != 2:
            return 2, "", "사용법: cct rename <기존> <새>"
        old, new = rest
        if not valid_label(old) or not valid_label(new):
            return 2, "", "❌ 라벨 형식 오류"
        if old not in self.accounts:
            return 1, "", "❌ '%s' 계정 없음" % old
        if new in self.accounts:
            return 1, "", "❌ '%s' 계정이 이미 있습니다." % new
        self.accounts[new] = self.accounts.pop(old)
        self.order[self.order.index(old)] = new
        if old in self.usage_lines:
            obj = self.usage_lines.pop(old)
            obj["label"] = new
            self.usage_lines[new] = obj
        if self.active == old:
            self.active = new
        if self.default == old:
            self.default = new
        return 0, "✓ [%s] -> [%s] 이름 변경 완료\n" % (old, new), ""

    # -- 폴백(cct fallback 흉내: order 파일 + 지갑에 있고 파일에 없는 라벨은 이름순으로 끝에 포함)
    def _fb_effective(self) -> list[tuple[str, bool]]:
        out: list[tuple[str, bool]] = []
        seen: set[str] = set()
        if self.fb_order is None:
            return [(l, True) for l in sorted(self.order)]
        for item in self.fb_order:
            inc = not item.startswith("-")
            name = item.lstrip("-")
            if name in self.accounts and name not in seen:
                seen.add(name)
                out.append((name, inc))
        out.extend((l, True) for l in sorted(self.order) if l not in seen)
        return out

    def _fb_blocked(self, label: str) -> dict | None:
        b = self.fb_blocked.get(label)
        if b and (b["until"] == 0 or b["until"] > now_i()):
            return dict(b)
        return None

    def _fb_show(self) -> str:
        data = {
            "now": now_i(),
            "order": [{"label": l, "included": inc, "blocked": self._fb_blocked(l)}
                      for l, inc in self._fb_effective()],
            "runs": json.loads(json.dumps(self.fb_runs)),
        }
        return json.dumps(data, ensure_ascii=False) + "\n"

    def _fallback(self, rest: list[str]) -> tuple[int, str, str]:
        rest = [a for a in rest if a != "--json"]
        sub = rest[0] if rest else "show"
        args = rest[1:]
        if sub == "show":
            return 0, self._fb_show(), ""
        if sub == "order":
            if args == ["--reset"]:
                self.fb_order = sorted(self.order)
                return 0, self._fb_show(), ""
            if not args or len(set(args)) != len(args):
                return 2, "", "사용법: cct fallback order <라벨>... | --reset"
            for l in args:
                if not label_format_ok(l) or l not in self.accounts:
                    return 2, "", "❌ '%s' 계정 없음" % l
            self.fb_order = list(args) + ["-" + l for l in sorted(self.order) if l not in args]
            return 0, self._fb_show(), ""
        if sub == "switch":
            if len(args) < 2 or not label_format_ok(args[0]):
                return 2, "", "사용법: cct fallback switch <라벨> <런 ID>... | --all"
            label, targets = args[0], args[1:]
            acc = self.accounts.get(label)
            if acc is None or not acc["has_token"]:
                return 1, "", "❌ '%s' 토큰 없음" % label
            if self._fb_blocked(label):
                return 1, "", "❌ '%s' 계정이 막혀 있습니다." % label
            if targets == ["--all"]:
                targets = [r["run"] for r in self.fb_runs]
            marked, skipped = [], []
            for rid in targets:
                run = next((r for r in self.fb_runs if r["run"] == rid), None)
                if run is None:
                    skipped.append(rid if RUN_RE.match(rid) else "invalid")
                    continue
                run["force"] = label
                marked.append(rid)
            out = json.dumps({"label": label, "marked": marked, "skipped": skipped}) + "\n"
            return (1 if skipped else 0), out, ""
        if sub == "unblock":
            if len(args) != 1 or not label_format_ok(args[0]):
                return 2, "", "사용법: cct fallback unblock <라벨>"
            self.fb_blocked.pop(args[0], None)
            return 0, self._fb_show(), ""
        return 2, "", "사용법: cct fallback [show|order|switch|unblock] [--json]"



# ---------------------------------------------------------------- 영속 상태

class State:
    """대시보드 상태 파일(캐시·설정·예산·로그). 락으로 보호하고 원자적으로 저장한다.

    공개 리포 안(~/cct)에는 두지 않는다. 기본 경로는 ~/.claude/cct-dash-state.json (mode 600).
    """

    def __init__(self, path: str | Path, auto_min: int = DEFAULT_AUTO_MIN):
        self.path = Path(path).expanduser()
        self._lock = threading.RLock()
        self._save_lock = threading.Lock()       # 계정마다 따로 끝나 저장이 겹친다 - 임시 파일 이름이 하나다
        self.data: dict[str, Any] = {
            "accounts": {},
            "settings": {"auto_min": auto_min, "alert_warn": ALERT_WARN_DEFAULT,
                         "alert_crit": ALERT_CRIT_DEFAULT, "notify": NOTIFY_DEFAULT,
                         "plan_usd": {}, "hidden": [], "card_order": [],
                         "show_titles": False},
            "alerts": {"active": {}, "events": []},
            "budget": {"day": today_str(), "usage_probes": 0, "fallback_probes": 0,
                       "check_probes": 0, "prefetches": 0, "spared": 0},
            "log": [],
        }
        self.load()

    # -- 입출력
    def load(self) -> None:
        with self._lock:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            if not isinstance(raw, dict):
                return
            if isinstance(raw.get("accounts"), dict):
                self.data["accounts"] = raw["accounts"]
            if isinstance(raw.get("settings"), dict):
                auto = raw["settings"].get("auto_min")
                if isinstance(auto, int) and (auto == 0 or auto >= FLOOR_MIN):
                    self.data["settings"]["auto_min"] = auto
                warn = raw["settings"].get("alert_warn")
                crit = raw["settings"].get("alert_crit")
                if (isinstance(warn, int) and isinstance(crit, int)
                        and 1 <= warn < crit <= 99):
                    self.data["settings"]["alert_warn"] = warn
                    self.data["settings"]["alert_crit"] = crit
                notify = raw["settings"].get("notify")
                if notify in NOTIFY_LEVELS:
                    self.data["settings"]["notify"] = notify
                plans = raw["settings"].get("plan_usd")
                if isinstance(plans, dict):
                    self.data["settings"]["plan_usd"] = {
                        k: v for k, v in plans.items()
                        if isinstance(k, str) and LABEL_RE.match(k) and valid_plan_usd(v)}
                hidden = raw["settings"].get("hidden")
                if isinstance(hidden, list):
                    self.data["settings"]["hidden"] = sorted(
                        {h for h in hidden if isinstance(h, str) and LABEL_RE.match(h)})
                if isinstance(raw["settings"].get("show_titles"), bool):
                    self.data["settings"]["show_titles"] = raw["settings"]["show_titles"]
                order = raw["settings"].get("card_order")
                if isinstance(order, list):
                    self.data["settings"]["card_order"] = clean_card_order(order)
            if isinstance(raw.get("alerts"), dict):
                active = raw["alerts"].get("active")
                events = raw["alerts"].get("events")
                self.data["alerts"] = {
                    "active": active if isinstance(active, dict) else {},
                    "events": (events if isinstance(events, list) else [])[:ALERT_EVENTS_MAX],
                }
            if isinstance(raw.get("budget"), dict):
                budget = dict(self.data["budget"])
                budget.update({k: v for k, v in raw["budget"].items() if k in budget})
                self.data["budget"] = budget
            if isinstance(raw.get("log"), list):
                self.data["log"] = raw["log"][:LOG_MAX]
            self._roll_budget()

    def save(self) -> None:
        with self._save_lock:
            self._save()

    def _save(self) -> None:
        with self._lock:
            payload = json.dumps(self.data, ensure_ascii=False, indent=1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp.%d" % os.getpid())
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(mask(payload))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(str(tmp), str(self.path))
            os.chmod(str(self.path), 0o600)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    # -- 계정
    def account(self, label: str) -> dict:
        with self._lock:
            return dict(self.data["accounts"].get(label) or {})

    def set_usage(self, label: str, usage: dict, at: int | None = None) -> None:
        with self._lock:
            acc = self.data["accounts"].setdefault(label, {})
            acc["usage"] = usage
            acc["usage_at"] = at or now_i()
            acc.pop("full_at", None)             # 앞 기록의 것이다

    @staticmethod
    def asked_at(acc: dict) -> int:
        """직접 물은 때. 이보다 먼저 잰 헤더는 쓰지 않는다. full_at 을 적기 전의 기록은 출처가 없으면 직접 조회다."""
        usage, at = acc.get("usage") if isinstance(acc.get("usage"), dict) else {}, acc.get("usage_at") or 0
        if usage and usage.get("state") != "ok":             # 먼저 잰 값이 그 뒤의 실패를 가리지 않는다
            return max(acc.get("full_at", 0), at)
        return acc.get("full_at", 0 if usage.get("source") else at)

    def observe(self, label: str, usage: dict, at: int, partial: bool = False) -> dict | None:
        """잰 값을 넣고 카드에 보일 usage 를 돌려준다. 더 새로 잰 값이 이미 있어 바뀐 것이 없으면 None.

        창마다 잰 시각(at)을 둔다. 직접 조회와 프록시 헤더가 늦게 도착하는 순서는 정해져 있지 않으므로, 창 하나하나를
        잰 시각으로 견줘 더 옛 값이 새 값을 덮지 않게 한다. 읽고 고치고 쓰는 동안 잠금을 놓지 않는다.
        partial: 준 창만 안다(프록시 헤더에는 7f 가 없다). 나머지 창은 자기 시각과 함께 그대로 둔다.
        """
        with self._lock:
            acc = self.data["accounts"].setdefault(label, {})
            old = acc.get("usage") if isinstance(acc.get("usage"), dict) else {}
            usage_at = acc.get("usage_at") if isinstance(acc.get("usage_at"), int) else 0
            seen: dict[str, dict] = {}
            for key, w in (old.get("windows") or {}).items():
                if not isinstance(w, dict):
                    continue
                if not isinstance(w.get("at"), int) and (key in ("5h", "7d") or not old.get("source")):
                    w = {**w, "at": usage_at}        # 시각을 따로 적기 전의 기록. 헤더에 없던 창은 언제 것인지 모른다
                seen[key] = w
            new = {k: {"at": at, **w} if isinstance(w, dict) else w for k, w in (usage.get("windows") or {}).items()}
            if partial:
                # 모든 창을 물은 답에 없던 창은 그때 닫혀 있던 것이다 - 그보다 옛 기록이 되살리지 않는다
                whole = self.asked_at(acc)
                if old.get("state") == "ok":
                    acc.setdefault("full_at", whole)     # 출처가 proxy 로 바뀐 뒤에도 옛 기록의 조회 때를 잃지 않게

                def wins(key: str, w: dict) -> bool:
                    was = seen.get(key)
                    if was is None:
                        return w["at"] >= whole
                    later, more = w["at"] - was.get("at", 0), (w.get("utilization") or 0) - (was.get("utilization") or 0)
                    ends, ended = w.get("reset"), was.get("reset")
                    same = ends == ended or None not in (ends, ended) and abs(ends - ended) < RESET_JITTER_SEC
                    # 같은 창에서 사용률은 줄지 않는다. 가까운 때에 잰 값이 어긋나면 어느 쪽을 먼저 쟀든, 늦게 적혔든
                    # 높은 쪽이 맞다(proxy_latest 와 같은 규칙). 직접 조회한 값은 더 옛 헤더가 덮지 못한다.
                    # 기록에서 이미 고른 값이면 그 시각이 아니라 이 창을 마지막으로 잰 때(last)와 견준다 - 한도가 겹치지 않게.
                    near = w.get("last", w["at"]) - was.get("at", 0) if later > 0 else -later
                    if same and more and near <= UTIL_SETTLE_SEC:
                        return more > 0 and (later >= 0 or w["at"] >= whole)
                    return later > 0 or later == 0 and not same and (ends or 0) > (ended or 0)
                new = {k: {x: v for x, v in w.items() if x != "last"} for k, w in new.items() if wins(k, w)}
                if not new:
                    return None
                merged = {**old, **usage, "windows": {**(old.get("windows") or {}), **seen, **new}}
            else:
                newer = {k: w for k, w in seen.items() if w.get("at", 0) > at}
                if newer and usage.get("state") != "ok":
                    return None                      # 재는 사이 프록시가 더 새 값을 받았다 - 실패가 그 값을 지우지 않는다
                merged = {**usage, "windows": {**new, **newer}} if new or newer else dict(usage)
                if usage.get("state") == "ok":
                    acc["full_at"] = at              # 7f 까지 물은 때. 7f 가 없는 계정인지는 물어야만 안다
            acc["usage"] = merged
            acc["usage_at"] = max([w["at"] for w in (merged.get("windows") or {}).values()
                                   if isinstance(w, dict) and isinstance(w.get("at"), int)] or [at])
            return merged

    def mark_invalid(self, label: str, sig: list[int] | None) -> None:
        """토큰이 거부됐을 때의 지갑 지문. 지갑이 그대로인 동안 전체 갱신은 이 계정을 묻지 않는다."""
        with self._lock:
            acc = self.data["accounts"].setdefault(label, {})
            if sig is None:
                acc.pop("invalid", None)
            else:
                acc["invalid"] = {"sig": sig, "at": now_i()}

    def set_check(self, label: str, result: str) -> None:
        with self._lock:
            acc = self.data["accounts"].setdefault(label, {})
            acc["check"] = {"result": result, "at": now_i()}

    def drop_account(self, label: str) -> None:
        with self._lock:
            self.data["accounts"].pop(label, None)
            (self.data["settings"].get("plan_usd") or {}).pop(label, None)
            self._set_hidden(label, False)
            order = self.data["settings"].get("card_order") or []
            if label in order:
                order.remove(label)

    def rename_account(self, old: str, new: str) -> None:
        with self._lock:
            plans = self.data["settings"].get("plan_usd") or {}
            if old in plans:
                plans[new] = plans.pop(old)
            if old in (self.data["settings"].get("hidden") or []):
                self._set_hidden(old, False)
                self._set_hidden(new, True)
            order = self.data["settings"].get("card_order") or []
            if old in order:
                order[order.index(old)] = new
                self.data["settings"]["card_order"] = clean_card_order(order)
            acc = self.data["accounts"].pop(old, None)
            if acc is None:
                return
            usage = acc.get("usage")
            if isinstance(usage, dict):
                usage["label"] = new
            self.data["accounts"][new] = acc

    # -- 설정
    def auto_min(self) -> int:
        with self._lock:
            value = self.data["settings"].get("auto_min", DEFAULT_AUTO_MIN)
        return value if isinstance(value, int) else DEFAULT_AUTO_MIN

    def set_auto_min(self, value: int) -> None:
        with self._lock:
            self.data["settings"]["auto_min"] = value

    def settings_view(self) -> dict:
        with self._lock:
            view = dict(self.data["settings"])
            view["plan_usd"] = dict(view.get("plan_usd") or {})
            view["hidden"] = list(view.get("hidden") or [])
            view["card_order"] = list(view.get("card_order") or [])
            return view

    def plan_usd(self, label: str) -> float | None:
        with self._lock:
            return (self.data["settings"].get("plan_usd") or {}).get(label)

    def set_plan_usd(self, label: str, usd: float | None) -> None:
        with self._lock:
            plans = self.data["settings"].setdefault("plan_usd", {})
            if usd is None:
                plans.pop(label, None)
            else:
                plans[label] = usd

    def _set_hidden(self, label: str, hidden: bool) -> None:
        cur = set(self.data["settings"].get("hidden") or [])
        if hidden:
            cur.add(label)
        else:
            cur.discard(label)
        self.data["settings"]["hidden"] = sorted(cur)

    def set_hidden(self, label: str, hidden: bool) -> None:
        """화면에서만 접는다. 지갑·폴백·프로브에는 영향이 없다."""
        with self._lock:
            self._set_hidden(label, hidden)

    def set_card_order(self, labels: list[str]) -> None:
        """화면 카드 순서만 바꾼다. 폴백 순서(cct fallback order)와는 별개다."""
        with self._lock:
            self.data["settings"]["card_order"] = clean_card_order(labels)

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self.data["settings"][key] = value

    def alert_conf(self) -> tuple[int, int, str]:
        with self._lock:
            s = self.data["settings"]
            return (s.get("alert_warn", ALERT_WARN_DEFAULT),
                    s.get("alert_crit", ALERT_CRIT_DEFAULT),
                    s.get("notify", NOTIFY_DEFAULT))

    # -- 알림
    def active_alert(self, key: str) -> dict | None:
        with self._lock:
            item = self.data["alerts"]["active"].get(key)
            return dict(item) if isinstance(item, dict) else None

    def update_alerts(self, label: str, new: dict[str, dict]) -> tuple[list, list]:
        """라벨 하나의 활성 알림을 교체하고 (새로 발화, 해소) 목록을 돌려준다.

        같은 키가 같은 수준으로 계속 걸려 있으면 재발화하지 않는다(도배 방지).
        수준이 올라가면(warn -> crit) 다시 발화하고 since 는 유지한다.
        """
        now = now_i()
        fired: list[dict] = []
        cleared: list[dict] = []
        with self._lock:
            active = self.data["alerts"]["active"]
            old = {k: v for k, v in active.items()
                   if isinstance(v, dict) and v.get("label") == label}
            for key, item in new.items():
                prev = old.get(key)
                item = dict(item)
                item["since"] = prev.get("since", now) if isinstance(prev, dict) else now
                rank_new = ALERT_RANK.get(item.get("level"), 0)
                rank_old = ALERT_RANK.get(prev.get("level"), 0) if isinstance(prev, dict) else 0
                if rank_new > rank_old:
                    fired.append(dict(item))
                active[key] = item
            for key, prev in old.items():
                if key not in new:
                    active.pop(key, None)
                    cleared.append(dict(prev))
        return fired, cleared

    def expire_alerts(self, now: int) -> list[dict]:
        with self._lock:
            active = self.data["alerts"]["active"]
            keys = [k for k, v in active.items()
                    if isinstance(v, dict) and isinstance(v.get("reset"), int) and v["reset"] <= now]
            return [active.pop(k) for k in keys]

    def add_alert_event(self, event: dict) -> None:
        with self._lock:
            self.data["alerts"]["events"].insert(0, event)
            del self.data["alerts"]["events"][ALERT_EVENTS_MAX:]

    def alerts_view(self, events_limit: int = 20, labels: list[str] | None = None) -> dict:
        """labels 를 주면 그 라벨의 활성 알림만 보인다. 지갑에서 빠진 라벨은 다시
        프로브되지 않아 알림이 해소될 길이 없으므로 화면에서만 거른다(상태는 보존)."""
        with self._lock:
            active = [dict(v) for v in self.data["alerts"]["active"].values()
                      if isinstance(v, dict)
                      and (labels is None or v.get("label") in labels)]
            events = [dict(e) for e in self.data["alerts"]["events"][:events_limit]]
        active.sort(key=lambda x: (-ALERT_RANK.get(x.get("level"), 0),
                                   x.get("label") or "", x.get("win") or ""))
        return {"active": active, "events": events}

    # -- 예산
    def _roll_budget(self) -> None:
        budget = self.data["budget"]
        if budget.get("day") != today_str():
            budget.update({"day": today_str(), "usage_probes": 0,
                           "fallback_probes": 0, "check_probes": 0, "prefetches": 0, "spared": 0})

    def bump_usage(self, probes: int = 1, fallbacks: int = 0) -> None:
        with self._lock:
            self._roll_budget()
            self.data["budget"]["usage_probes"] += probes
            self.data["budget"]["fallback_probes"] += fallbacks

    def bump_check(self, probes: int = 1) -> None:
        with self._lock:
            self._roll_budget()
            self.data["budget"]["check_probes"] += probes

    def take_prefetch(self) -> bool:
        """미리 하는 무료 조회 한 번을 하루 상한에서 뺀다. 다 썼으면 거짓."""
        with self._lock:
            self._roll_budget()
            if self.data["budget"]["prefetches"] >= min(PREFETCH_DAY_MAX, self.data["budget"]["spared"]):
                return False
            self.data["budget"]["prefetches"] += 1
            return True

    def bump_spared(self, n: int) -> None:
        """아는 값이 있거나 토큰이 무효라 묻지 않고 넘긴 프로브 수."""
        with self._lock:
            self._roll_budget()
            self.data["budget"]["spared"] += n

    def budget_view(self, auto_min: int, next_auto_at: int | None) -> dict:
        with self._lock:
            self._roll_budget()
            b = self.data["budget"]
            est = (b["usage_probes"] * TOK_PER_USAGE
                   + b["fallback_probes"] * TOK_PER_FALLBACK
                   + b["check_probes"] * TOK_PER_CHECK)
            return {
                "day": b["day"],
                "usage_probes": b["usage_probes"],
                "check_probes": b["check_probes"],
                "prefetches": b["prefetches"],
                "est_tokens": est,
                "auto_min": auto_min,
                "floor_min": FLOOR_MIN,
                "next_auto_at": next_auto_at,
            }

    # -- 로그
    def log_add(self, cmd: str, rc: int, ms: int, note: str | None = None) -> None:
        """실행 한 줄. 사용률 조회는 화면이 열려 있는 동안 되풀이돼 전환·등록 기록을 밀어낸다 - 같은 조회가 같은
        결과면 그날 한 줄로 합치고 횟수(n)와 처음 시각(first)을 적는다. 결과가 바뀌면(실패 등) 새 줄이다."""
        now = now_i()
        item = {"at": now, "cmd": mask(cmd), "rc": rc, "ms": ms, **({"note": note} if note else {})}
        with self._lock:
            rows = self.data["log"]
            if cmd.startswith(LOG_MERGE):
                # 그 조회의 바로 앞 줄하고만 견준다. 성공-실패-성공은 세 줄로 남는다.
                i = next((i for i, x in enumerate(rows) if x.get("cmd") == item["cmd"]), None)
                prev = rows[i] if i is not None else {}
                first = prev.get("first", prev.get("at"))
                if (prev and prev.get("rc") == rc and prev.get("note") == note and isinstance(first, int)
                        and time.localtime(first)[:3] == time.localtime(now)[:3]):
                    del rows[i]
                    item.update(n=prev.get("n", 1) + 1, first=first)
            rows.insert(0, item)
            del rows[LOG_MAX:]

    def log_view(self, limit: int = 40) -> list:
        with self._lock:
            return [dict(x) for x in self.data["log"][:limit]]


# ---------------------------------------------------------------- 애플리케이션

class App:
    """HTTP 핸들러가 호출하는 상태·동작 계층. 각 api_* 는 (상태코드, 페이로드)를 돌려준다."""

    def __init__(self, cct: Cct, state: State, web_dir: str | Path,
                 live_file: str | Path, bind: str = "127.0.0.1", port: int = 8790,
                 auto_tick: float = 5.0, db: DashDB | None = None,
                 scanner: TokenScanner | None = None, notifier=None,
                 providers=None, sessions_file: str | Path | None = None,
                 peers: PeerNames | None = None, token_log: str | Path | None = None,
                 tokens_enabled: bool = True, services_dir: str | Path | None = None,
                 proxy_log: str | Path | None = None, proxy_config_path: str | Path | None = None,
                 device_names: DeviceNames | None = None, agy=None, projects=None,
                 codex_log: str | Path | None = None, codex_dir: str | Path | None = None,
                 codex_db: "DashDB | None" = None, agy_dir: str | Path | None = None, callers: Any = None):
        self.cct = cct
        self.device_names = device_names or DeviceNames()   # 기기 이름 -> 짧은 별칭(없으면 그대로)
        # 로컬 프록시 요청 로그(있으면 메시지 단위 계정 귀속과 라이브 사용률의 기준)
        self.proxy_log = Path(proxy_log).expanduser() if proxy_log else None
        self.proxy_config_path = Path(proxy_config_path).expanduser() if proxy_config_path else None
        self.sessions_file = sessions_file     # cct-session-hook.sh 기록 (계정별 귀속)
        self.services_dir = services_dir       # 외부 서비스 기록 폴더 (sessions.jsonl 로 귀속)
        self.peers = peers or PeerNames()      # 접속 출처 IP -> 테일넷 기기 이름
        self.tokens_enabled = tokens_enabled   # False 면(--no-tokens) 로컬 사용을 모르는 것으로 본다
        self.token_log = token_log             # cct-token.sh 장부 (Aside 등 토큰 브릿지 사용 기록)
        self._ledger: tuple[tuple, dict] | None = None
        self.state = state
        self.providers = providers            # ProviderManager | None (GPT·Grok 사용량)
        self.agy = agy                        # AgyUsage | None (로컬 agy CLI 로 읽는 사용량)
        self._agy_logged: str | None = None   # 마지막으로 로그에 남긴 agy 오류 코드
        self.boot = "%016x" % time.time_ns()              # 띄운 때. 화면이 어느 서버가 더 새로 떴는지 견준다
        self.pulse = pb.Pulse()               # 보이는 값이 바뀔 때마다 오른다. 화면은 /api/watch 로 기다린다
        self._active_at = float("-inf")       # 누가 화면을 쓰고 있다고 마지막으로 알린 시각(단조)
        self._prefetch: dict[str, list] = {}  # 칸 -> [마지막 시도(단조), 이어진 실패 수]
        if agy is not None:
            agy.on_done = self._agy_done
        for source in (providers, agy):
            if source is not None:
                source.on_change = self.pulse.bump
        self.db = db or DashDB()          # 기본은 프로세스 내 메모리 DB(테스트 친화)
        self.projects = projects or pj.Projects(self.db, sessions_file=sessions_file)
        self._marks: tuple = (0, {}, {}, set())
        self._marks_sig: tuple | None = None
        self._callers: tuple[tuple | None, dict, dict] = (None, {}, {})      # _caller_namer 의 기억
        self.cells = cl.Cells(self.db, self._marks_view, label_at, origin_at, proxy_cost, proxy_weight,
                              SVC_ORIGIN_RE.match)
        # GPT 요청 기록(opencodex)과 codex 세션 기록, agy 대화 기록 - 카드 상세의 프로젝트별, 모델별 표
        self.calls = ca.CallLog(codex_db or self.db, cl, pj, codex_log, codex_dir,
                                cards=providers.gpt_accounts if providers is not None else list,
                                agy_dir=agy_dir, callers=callers)
        self.works = wk.Works(self.projects, self.cells, self.calls, pj, lambda model: price_match(model)[0] is not None)
        self.scanner = scanner
        self.notifier = notifier          # callable(title, message) - 실서버는 notify_macos
        self.web_dir = Path(web_dir).expanduser()
        self.live_file = Path(live_file).expanduser()
        self.bind = bind
        self.port = port
        self.fake = bool(getattr(cct, "fake", False))
        self.started_at = now_i()
        self.refreshing = False
        self._running: dict[str, object] = {}       # 지금 수집 중인 라벨 -> 맡은 표
        self._probe_failed: set[str] = set()        # 마지막 프로브가 실패한 라벨
        self.refresh_started_at: int | None = None
        self.refreshed_at: int | None = None        # 하나라도 성공한 마지막 수집의 완료 시각
        self._refresh_lock = threading.RLock()      # _running 을 고칠 때
        self._proxy_lock = threading.Lock()         # 프록시 기록 적재는 한 번에 하나(읽은 자리를 DB 에 적는다)
        self._pushed_at = 0.0                       # 프록시 값으로 화면을 마지막으로 깨운 시각(단조)
        self._hist_seen: dict[str, tuple] = {}      # 라벨 -> 히스토리에 마지막으로 적은 프록시 값 (시각, 값)
        sig = cct.signature
        self._snap = pb.Watched(self._read_snapshot, sig, SNAPSHOT_TTL, lambda v: not v[0].get("_missed"))
        self._shell = {path: pb.Watched(read, sig, SNAPSHOT_TTL, lambda v: v[1].ran)
                       for path, read in (("/api/proxy", cct.proxy_state), ("/api/fallback", cct.fallback_show),
                                          ("/api/services", cct.svc_ls))}
        self._switch_lock = threading.Lock()        # 전환은 한 번에 하나 - 응답의 상태가 자기 전환 뒤의 것이 되게
        self.published = pb.Published()
        self._last_body: dict[str, Any] = {}        # 경로 -> 마지막 응답(내용이 같으면 압축을 다시 하지 않는다)
        self._static: dict[str, tuple] = {}         # 정적 파일 -> (지문, 응답)
        self._last_probe: dict[str, float] = {}
        self._spared: dict[str, float] = {}         # 라벨 -> 묻지 않고 넘긴 것으로 마지막에 센 시각
        self._passive_seen: tuple[int, int] | None = None   # statusline 캐시 (mtime_ns, size)
        self._pool = ThreadPoolExecutor(max_workers=PROBE_WORKERS, thread_name_prefix="probe")
        self._stop = threading.Event()
        self._auto_tick = auto_tick
        self._sched: threading.Thread | None = None
        # 기동 직후 자동 프로브 금지: 첫 실행 시각은 최소 auto_min 뒤로 잡는다.
        self.next_auto_at = self._compute_next(self.started_at)

    # -- 수명주기
    def start_scheduler(self) -> None:
        if self._sched is not None:
            return
        self._sched = threading.Thread(target=self._sched_loop, name="auto-refresh", daemon=True)
        self._sched.start()
        if self.proxy_log is not None:
            threading.Thread(target=self._follow_loop, name="proxy-follow", daemon=True).start()

    def start_warm(self) -> None:
        """첫 방문이 기다리지 않게 뒤에서 채운다. 셸의 읽기 명령만 부르고 프로브는 하지 않는다."""
        threading.Thread(target=self._warm, name="warm", daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        self.pulse.close()
        self.calls.close()
        self._pool.shutdown(wait=False, cancel_futures=True)
        if self.providers is not None:
            self.providers.close()
        if self.agy is not None:
            self.agy.close()
        self.db.close()

    def _compute_next(self, base: int) -> int | None:
        auto = self.state.auto_min()
        if not auto:
            return None
        return int(base + max(auto, FLOOR_MIN) * 60)

    def _sched_loop(self) -> None:
        # wait 가 먼저 오므로 기동 직후에는 어떤 프로브도 실행되지 않는다.
        while not self._stop.wait(self._auto_tick):
            try:
                self._proxy_tick()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("프록시 로그 반영 실패: %s", type(exc).__name__)
            try:
                self.calls.tick()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("호출 기록 반영 실패: %s", type(exc).__name__)
            try:
                self._passive_tick()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("statusline 반영 실패: %s", type(exc).__name__)
            try:
                self._expire_alerts()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("지난 알림 정리 실패: %s", type(exc).__name__)
            try:
                if self.db.touched_elsewhere():
                    self.cells.forget()
                    self.calls.cells.forget()
                self.cells.sync()                         # 보는 사람이 없어도 쌓인 변경 표시는 비운다
                self.calls.cells.trim(now_i() - (TOKENS_DAYS_MAX + 1) * 86400)
                if self.cells.trim(now_i() - 40 * 86400):
                    self._warm()                          # 다음 방문이 다시 읽기를 기다리지 않게
                self._prebuild()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("미리 만들기 실패: %s", type(exc).__name__)
            try:
                self._prefetch_tick()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("미리 읽기 실패: %s", type(exc).__name__)
            nxt = self.next_auto_at
            if not nxt or time.time() < nxt:
                continue
            try:
                labels = [e["label"] for e in self.snapshot()[2] if e["has_token"]]
                for job in self._refresh(labels)[0].values():     # 방금 재었거나 토큰이 무효인 라벨은 쏘지 않는다
                    job.result()
            except Exception as exc:                      # 스케줄러는 죽지 않는다
                log.warning("자동갱신 실패: %s", type(exc).__name__)
            finally:
                self.next_auto_at = self._compute_next(now_i())

    def _passive_tick(self) -> None:
        """statusline 캐시(Claude Code 가 응답마다 쓰는 파일)의 사용률을 그 세션 계정에 반영한다.

        실호출이 없어 사용량을 소비하지 않는다. 세션ID -> 라벨은 세션 훅 기록으로 푼다.
        statusline 엔 5h·7d 만 있으므로 7d_oi 등 다른 창은 마지막 프로브 값을 유지한다.
        """
        if not self.sessions_file:
            return
        if self._proxy_installed():
            # 프록시를 쓰면 statusline 의 라벨 추정(세션 시작 라벨)이 전환 뒤 틀린다 - 프록시 로그만 쓴다.
            # "최근 10분 프록시 요청"으로만 끄면 요청이 뜸한 밤에 다시 켜져, 낡은 값이 세션 시작 라벨에
            # 기록됐다(2026-12-11 실측: 한 계정의 7d 0.48 이 프록시 0.83 과 번갈아 기록).
            return
        try:
            st = self.live_file.stat()
        except OSError:
            return
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp == self._passive_seen:
            return
        self._passive_seen = stamp
        try:
            raw = json.loads(self.live_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        sid, limits = raw.get("session_id"), raw.get("rate_limits")
        if not isinstance(sid, str) or not isinstance(limits, dict):
            return
        marks = load_sessions(self.sessions_file).get(sid)
        label = label_at(marks, int(st.st_mtime)) if marks else None
        if not label or label not in {e["label"] for e in self.snapshot()[2] if e["has_token"]}:
            return
        at = int(st.st_mtime)
        acc = self.state.account(label)
        prev = acc.get("usage")
        windows = (prev.get("windows") if isinstance(prev, dict) else None) or {}
        fresh: dict[str, dict] = {}
        for key, src in (("5h", "five_hour"), ("7d", "seven_day")):
            w = limits.get(src)
            pct, reset = (w.get("used_percentage"), w.get("resets_at")) if isinstance(w, dict) else (None, None)
            if (isinstance(pct, (int, float)) and not isinstance(pct, bool)
                    and isinstance(reset, int) and 0 <= pct <= 100):
                old = windows.get(key)
                if (isinstance(old, dict) and old.get("reset") == reset
                        and isinstance(old.get("utilization"), (int, float))
                        and old["utilization"] > pct / 100):
                    # 같은 창(같은 reset) 안에서 사용률은 줄지 않는다 - 더 낮으면 세션이 들고 있던 낡은 값이다
                    continue
                fresh[key] = {"utilization": pct / 100, "reset": reset,
                              "status": "rejected" if pct >= 100 else "allowed"}
        usage = fresh and self.state.observe(
            label, {"label": label, "state": "ok", "windows": fresh, "source": "statusline"}, at, partial=True)
        if not usage:
            return
        self.pulse.bump()
        self.db.record_usage(label, usage, at=at, src="statusline")
        self._update_alerts(label, usage)
        self.state.save()

    def _proxy_installed(self) -> bool:
        """이 기기에 프록시 설정 파일이 있다(요청이 뜸해도 런타임은 프록시를 탄다)."""
        return self.proxy_config_path is not None and self.proxy_config_path.exists()

    def _live_or_blank(self, label_guess: str | None) -> dict:
        """statusline 캐시. 프록시를 쓰면 어느 계정의 응답인지 알 수 없어 카드에 쓰지 않는다(빈 객체)."""
        if self._proxy_installed():
            live = read_live(Path("/nonexistent/cct-live"), fake=False)
            live["proxy"] = True
            return live
        live = read_live(self.live_file, fake=self.fake)
        live["label_guess"] = label_guess
        return live

    def _follow_loop(self) -> None:
        """보는 화면이 있는 동안 프록시 기록이 늘면 바로 반영한다. 아무도 안 보면 5초마다 도는 스케줄러로 충분하다."""
        seen, last = None, 0.0
        while not self._stop.wait(FOLLOW_SEC):
            if not self.pulse.waiting or time.monotonic() - last < FOLLOW_GAP_SEC:
                continue
            stamp = file_stamp(self.proxy_log)
            if stamp == seen:
                continue
            seen, last = stamp, time.monotonic()
            try:
                self._proxy_tick()
            except Exception as exc:                      # 다음 줄에서 다시 해 본다
                log.warning("프록시 로그 반영 실패: %s", type(exc).__name__)

    def _proxy_tick(self, entries: list | None = None, wait: float = -1) -> None:
        """프록시 요청 로그를 DB 에 적재하고, 라벨별 마지막 응답 사용률을 그 라벨에 반영한다(실호출 없음).

        갱신을 누른 요청도 이것을 먼저 부른다. 다른 스레드가 적재 중이면 wait 초까지만 기다린다.
        """
        if self.proxy_log is None or not self._proxy_lock.acquire(timeout=wait):
            return
        try:
            if not proxy_ingest(self.db, self.proxy_log):
                return
            if self.db.links_changed:
                self.db.links_changed = False
                self.projects.reload()
            self.db.proxy_prune(now_i() - TOKENS_DAYS_MAX * 86400)
            known = {e["label"] for e in (entries or self.snapshot(lazy=True)[2]) if e["has_token"]}
            moved = aged = False
            asked = {label: self.state.asked_at(self.state.account(label)) for label in known}
            latest = self.db.proxy_latest(now_i() - LIVE_STALE_SEC, asked)
            for label, (_at, u5, u7, r5, r7, s5, s7, at5, at7, last5, last7) in latest.items():
                if label not in known:
                    continue
                windows = {key: {"utilization": u, "reset": r, "at": at, "last": last,
                                 "status": st or ("rejected" if u >= 1 else "allowed")}
                           for key, u, r, st, at, last in (("5h", u5, r5, s5, at5, last5), ("7d", u7, r7, s7, at7, last7))
                           if u is not None and r is not None}
                with self.state._lock:                    # 읽고 넣는 사이에 실패가 끼어들지 않게
                    healed = (self.state.account(label).get("usage") or {}).get("state") != "ok"
                    usage = self.state.observe(label, {"label": label, "state": "ok", "windows": windows, "source": "proxy"},
                                               _at, partial=True)
                if usage is None:
                    continue
                at, aged = max(w["at"] for w in windows.values()), True
                value = [(w["utilization"], w["reset"], w["status"]) for w in windows.values()]
                was = self._hist_seen.get(label, (0, None))
                if not healed and was[1] == value and at - was[0] < AGE_PUSH_SEC:
                    continue                              # 값이 그대로면 히스토리는 예전 간격으로만 적는다
                moved = moved or healed or was[1] != value
                self._hist_seen[label] = (at, value)
                self.db.record_usage(label, usage, at=at, src="proxy")
                self._update_alerts(label, usage)
            if moved or aged and time.monotonic() - self._pushed_at >= AGE_PUSH_SEC:
                self._pushed_at = time.monotonic()
                self.pulse.bump()
                self.state.save()
        finally:
            self._proxy_lock.release()

    # -- 사용량을 쓰지 않는 조회를 미리 해 두기
    def _prefetch_tick(self) -> None:
        """화면을 쓰고 있는 동안 GPT, Grok, agy 를 PREFETCH_SEC 마다 읽어 둔다. 누르기 전에 이미 새 값이 보이게.

        보기만 하는 화면은 예전처럼 화면 쪽의 15분 규칙(provAutoRefresh)을 따른다. 계정 프로브는 여기서 하지 않는다.
        """
        if time.monotonic() - self._active_at > WATCH_SEC + 10:
            return
        views = (self.providers.view() if self.providers is not None else []) \
            + ([self.agy.view()] if self.agy is not None else [])
        for v in views:
            if not v["connected"] or v["refreshing"]:
                continue
            tried, fails = self._prefetch.setdefault(v["id"], [float("-inf"), 0])
            gap = min(PREFETCH_SEC * 2 ** min(fails, 10), PREFETCH_MAX_GAP)
            if time.monotonic() - tried < gap or time.time() - (v["usage_at"] or 0) < gap:
                continue
            if not self.state.take_prefetch():
                return
            self.state.save()                             # 묻기 전에 적는다 - 바로 꺼져도 쓴 횟수가 남는다
            self._prefetch[v["id"]][0] = time.monotonic()
            if v["id"] == pv.AGY_ID:
                self.agy.refresh(quiet=True)              # 실패 수는 _agy_done 이 센다
            else:
                self.providers.start_refresh_usage(v["id"], quiet=True, on_done=self._provider_done(v["id"]))

    def _provider_done(self, pid: str | None) -> Callable[[Any, int], None]:
        def done(error: Any, ms: int) -> None:
            self._count_fail(pid, error)
            self.state.log_add("provider usage %s" % (pid or "all"), 1 if error else 0, ms,
                               note=getattr(error, "code", None))
        return done

    def _count_fail(self, pid: str | None, error: Any) -> None:
        if pid is not None:
            rec = self._prefetch.setdefault(pid, [float("-inf"), 0])
            rec[1] = rec[1] + 1 if error else 0

    # -- 읽기 스냅샷(status/doctor/ls)
    def _read_snapshot(self) -> tuple[dict, dict, list]:
        """세 명령은 서로 기대지 않으므로 함께 돌린다. 지갑이 읽는 사이 바뀌면 지문이 달라져 다시 읽힌다."""
        with ThreadPoolExecutor(max_workers=3, thread_name_prefix="snapshot") as pool:
            jobs = [pool.submit(f) for f in (self.cct.status, self.cct.doctor, self.cct.ls)]
            (status, r1), (doctor, r2), (entries, r3) = (j.result() for j in jobs)
        for r in (r1, r2, r3):
            if r.rc != 0:     # 정상 읽기는 로그를 채우지 않는다(30초 폴링이라 소음)
                self.state.log_add(r.cmd, r.rc, r.ms)
        missed = [name for name, r in (("활성 계정", r1), ("진단", r2), ("계정 목록", r3)) if not r.ran]
        if missed:
            status = {**status, "_missed": missed}       # 끝까지 못 돈 읽기 - 있던 값을 덮지 않고 곧 다시 읽는다(Watched)
        return status, doctor, entries

    def snapshot(self, lazy: bool = False) -> tuple[dict, dict, list]:
        """lazy: 지갑과 설정 파일이 그대로면 수명이 지났어도 지난 읽기를 쓰고 셸을 띄우지 않는다."""
        return self._snap.get(ttl=float("inf") if lazy else None)[0]

    @property
    def refreshing_labels(self) -> list[str]:
        return list(self._running)

    def invalidate(self) -> None:
        """쓰기 명령 뒤에 부른다. 이 앞에 시작한 읽기는 결과를 남기지 못한다."""
        for w in (self._snap, *self._shell.values()):
            w.invalidate()
        self.pulse.bump()            # 목록을 버린 뒤에 올린다 - 옛 목록으로 만든 상태에는 이보다 작은 번호가 붙는다

    def labels(self) -> list[str]:
        return [e["label"] for e in self.snapshot()[2]]

    # -- 상태 조립(PLAN 4.3)
    def build_state(self, snap: tuple | None = None, seq: int | None = None) -> dict:
        """snap 을 넘길 때는 그것을 읽기 전의 번호(seq)도 넘긴다."""
        # 계정 값보다 먼저 읽는다 - 옛 값과 "끝남"이 함께 나가면 화면이 결과를 잘못 읽는다.
        # 번호도 먼저다 - 값을 읽는 사이 바뀐 것은 더 큰 번호로 다시 알려진다
        seq = self.pulse.seq if seq is None else seq
        refreshing, running = self.refreshing, self.refreshing_labels
        status, doctor, entries = snap or self.snapshot()
        active = status.get("active")
        if active in (None, "", "none", "invalid"):
            active = None
        degraded: list[str] = list(status.get("_missed", ()))
        status = {k: v for k, v in status.items() if k != "_missed"}

        def part(name: str, read: Callable[[], Any], blank: Any) -> Any:
            """한 부분이 죽어도 나머지는 보인다. 빠진 부분은 이름을 화면에 알린다."""
            try:
                return read()
            except Exception as exc:
                log.warning("상태의 일부를 읽지 못함(%s): %s", name, type(exc).__name__)
                if name not in degraded:
                    degraded.append(name)
                return blank

        accounts = []
        for e in entries:
            rec = self.state.account(e["label"])
            accounts.append({
                "label": e["label"],
                "has_token": e["has_token"],
                "active": bool(e["active"]) or e["label"] == active,
                "default": e["label"] == status.get("default"),
                "usage": rec.get("usage"),
                "usage_at": rec.get("usage_at"),
                "check": rec.get("check"),
                "plan": part("요금제", lambda label=e["label"]: self.plan_of(label),
                             {"name": None, "auto": True, "window": None}),
            })
        live = self._live_or_blank(active)
        auto = self.state.auto_min()
        return {
            "seq": seq,
            "server": {
                "boot": self.boot,
                "version": VERSION,
                "started_at": self.started_at,
                "bind": "%s:%d" % (self.bind, self.port),
                "fake": self.fake,
                "cct_path": self.cct.cct_path,
            },
            "status": status,
            "doctor": doctor,
            "accounts": accounts,
            "live": live,
            "budget": self.state.budget_view(auto, self.next_auto_at),
            "refreshing": refreshing,
            "refreshing_labels": running,
            "refresh_failed": sorted(e["label"] for e in entries if e["label"] in self._probe_failed),
            "refresh_started_at": self.refresh_started_at,
            "refreshed_at": self.refreshed_at,
            "settings": self.state.settings_view(),
            "alerts": self.state.alerts_view(labels=[e["label"] for e in entries]),
            "providers": (part("GPT와 Grok", self.providers.view, []) if self.providers is not None else [])
                         + (part("agy", lambda: [self.agy.view()], []) if self.agy is not None else []),
            "log": self.state.log_view(),
            "degraded": degraded,
        }

    # -- 공통 헬퍼
    def _ok(self, extra: dict | None = None, lazy: bool = False) -> tuple[int, dict]:
        seq = self.pulse.seq
        payload = {"ok": True, "state": self.build_state(self.snapshot(lazy), seq)}
        if extra:
            payload.update(extra)
        return 200, payload

    @staticmethod
    def _err(code: int, name: str, message: str) -> tuple[int, dict]:
        return code, {"error": {"code": name, "message": message}}

    def _cct_err(self, result: CctResult) -> tuple[int, dict]:
        if result.rc == 124:
            return self._err(504, "timeout", "cct 호출이 시간 내에 끝나지 않았습니다")
        if result.rc == 2:
            return self._err(400, "usage_error", result.message or "cct 사용법 오류")
        return self._err(409, "cct_failed", result.message or "cct 실행 실패 (rc=%d)" % result.rc)

    def _require_label(self, body: dict, key: str = "label",
                       existing: bool = False) -> tuple[str | None, tuple | None]:
        """existing=True 는 지갑에 있는 라벨을 가리키는 호출 - 형식만 보고 예약어는 막지 않는다."""
        label = body.get(key)
        if not isinstance(label, str) or not label.strip():
            return None, self._err(400, "bad_request", "라벨이 필요합니다")
        label = label.strip()
        if existing and not label_format_ok(label):
            return None, self._err(400, "bad_label", "라벨은 [a-z0-9_] 형식이어야 합니다")
        if not existing and not valid_label(label):
            return None, self._err(400, "bad_label",
                                   "라벨은 [a-z0-9_] 형식이어야 하고 예약어일 수 없습니다")
        return label, None

    # -- 프로브
    def _probe_one(self, label: str) -> dict:
        # 묻기 전에 적는다. 프록시 기록의 시각도 요청을 보낸 때이고, 묻는 사이 바뀐 지갑의 새 토큰에 이 결과를 씌우지 않는다
        at, sig = now_i(), self.cct.wallet_sig()
        usage, result = self.cct.usage(label)
        merged = self.state.observe(label, usage, at)
        self.state.mark_invalid(label, sig if usage.get("state") == "token_invalid" else None)
        self.db.record_usage(label, usage)
        self._update_alerts(label, usage if usage.get("state") != "ok" else merged or usage)
        probe = usage.get("probe") or {}
        fallback = 1 if isinstance(probe, dict) and probe.get("fallback") else 0
        self.state.bump_usage(1, fallback)
        failed = usage.get("state") if usage.get("state") not in ("ok", "no_token") else None
        self.state.log_add(result.cmd, result.rc, result.ms, note=failed)
        self._last_probe[label] = time.time()
        return usage

    # -- 임계치 알림
    @staticmethod
    def _notify_wanted(level: str | None, notify_lv: str) -> bool:
        if notify_lv == "off":
            return False
        if notify_lv == "crit":
            return level == "crit"
        return level in ("warn", "crit")   # notify_lv == "warn"

    def _expire_alerts(self) -> None:
        """초기화 시각이 지난 창의 알림을 푼다. 쉬는 계정은 새 응답이 없어 끝난 창의 알림이 계속 켜져 있었다."""
        now = now_i()
        gone = self.state.expire_alerts(now)
        for item in gone:
            self.state.add_alert_event({"at": now, "label": item.get("label"), "win": item.get("win"),
                                        "level": "ok", "util": None, "why": "reset"})
        if gone:
            self.state.save()

    def _update_alerts(self, label: str, usage: dict) -> None:
        """프로브 결과 하나로 그 라벨의 활성 알림을 다시 계산하고 교차 이벤트를 발화한다."""
        warn_at, crit_at, notify_lv = self.state.alert_conf()
        new: dict[str, dict] = {}
        if usage.get("state") in PROBE_FAIL_TEXT:
            new[label + "|probe"] = {"label": label, "win": "probe", "level": "crit",
                                     "util": None, "status": usage.get("state")}
            # 403(모델별 권한일 수 있음)이나 529(과부하)는 답이 온 것이다 - 응답이 없던 것과 섞이지 않게 코드를 붙인다
            code = (usage.get("probe") or {}).get("denied")
            if usage.get("state") == "no_response" and isinstance(code, str) and code.isdigit():
                new[label + "|probe"]["code"] = code
        windows = usage.get("windows") or {}
        for win, key in (("5h", "5h"), ("7d", "7d"), ("7f", "7d_oi")):
            w = windows.get(key)
            if not isinstance(w, dict):
                # 응답에 없는 창은 재지 못한 것이다. 안 보인다고 켜져 있던 알림을 해소로 바꾸지 않는다.
                # 그 창이 초기화됐으면(시각을 모르면 창 길이만큼 지났으면) 놓아 준다.
                old = self.state.active_alert("%s|%s" % (label, win))
                if old and now_i() < (old.get("reset") or int(old.get("since") or 0)
                                      + (5 * 3600 if win == "5h" else 7 * 86400)):
                    new["%s|%s" % (label, win)] = old
                continue
            util = w.get("utilization")
            status = w.get("status")
            level = None
            if status == "rejected":
                level = "crit"
            elif isinstance(util, (int, float)):
                if util * 100 >= crit_at:
                    level = "crit"
                elif util * 100 >= warn_at:
                    level = "warn"
            if level:
                new["%s|%s" % (label, win)] = {
                    "label": label, "win": win, "level": level,
                    "util": util if isinstance(util, (int, float)) else None,
                    "status": status,
                    "reset": w["reset"] if isinstance(w.get("reset"), int) else None,
                }
        fired, cleared = self.state.update_alerts(label, new)
        now = now_i()
        for item in cleared:
            # 풀린 이유를 함께 적는다: 창이 새로 시작했으면 reset, 아니면 지금 값(걸렸던 때의 옛 값이 아니라)
            w = windows.get({"7f": "7d_oi"}.get(item.get("win"), item.get("win")))
            w = w if isinstance(w, dict) else {}
            old, cur = item.get("reset"), w.get("reset")
            fresh = isinstance(old, int) and (old <= now or isinstance(cur, int) and cur - old >= RESET_JITTER_SEC)
            self.state.add_alert_event({"at": now, "label": label, "win": item.get("win"), "level": "ok",
                                        "util": w.get("utilization"), **({"why": "reset"} if fresh else {})})
        for item in fired:
            self.state.add_alert_event({"at": now, "label": label,
                                        "win": item.get("win"),
                                        "level": item.get("level"),
                                        "util": item.get("util"), "status": item.get("status")})
            if self.notifier and self._notify_wanted(item.get("level"), notify_lv):
                try:
                    self.notifier("cct 대시보드", alert_text(item))
                except Exception:                     # 알림 실패는 기능에 영향 없다
                    log.warning("알림 발송 실패")

    def _run_refresh(self, labels: list[str]) -> list[str]:
        """끝날 때까지 기다린다 - 자동 갱신 스케줄러처럼 이미 뒤에서 도는 호출자용."""
        jobs = self._start_refresh(labels)
        return [label for label, job in jobs.items() if job.result()]

    def _refresh(self, labels: list[str], direct: bool = False) -> tuple[dict[str, Future], tuple]:
        """물을 계정을 고르고 바로 시작한다. 한 잠금 안이라, 고른 뒤 다른 요청이 먼저 다 물은 계정을 또 묻지 않는다."""
        with self._refresh_lock:
            picked = self._triage(labels, direct)
            return self._start_refresh(picked[0]), picked

    def _start_refresh(self, labels: list[str]) -> dict[str, Future]:
        """수집을 뒤에서 시작만 하고 바로 돌아온다. 이미 도는 라벨은 빼고, 시작한 라벨을 돌려준다.

        라벨마다 따로 돌고 따로 끝난다. 끝난 라벨은 바로 화면에 나가고(pulse), 답이 없는 계정 하나가 다른 계정의
        결과나 다음 갱신을 막지 않는다. 화면은 state 의 refreshing_labels 로 어느 카드가 도는 중인지 본다.
        """
        with self._refresh_lock:
            mine = {label: object() for label in labels if label not in self._running}
            if mine and not self._running:
                self.refresh_started_at = now_i()
            self._running.update(mine)
            self.refreshing = bool(self._running)
        jobs: dict[str, Future] = {}
        try:
            for label, claim in mine.items():
                jobs[label] = self._pool.submit(self._refresh_one, label, claim)
        except BaseException:
            for label, claim in mine.items():
                if label not in jobs:                     # 스레드를 못 띄웠으면 줄에 남은 일도 표가 없어 돌지 않는다
                    self._release_refresh(label, claim)
            raise
        if mine:
            self.pulse.bump()
        return jobs

    def _release_refresh(self, label: str, claim: object) -> None:
        with self._refresh_lock:
            if self._running.get(label) is claim:
                del self._running[label]
            self.refreshing = bool(self._running)
        self.pulse.bump()

    def _refresh_one(self, label: str, claim: object) -> bool:
        if self._running.get(label) is not claim:
            return False
        ok = False
        try:
            ok = self._probe_one(label).get("state") == "ok"
        except Exception as exc:
            log.warning("프로브 실패 %s: %s", label, type(exc).__name__)
            self.state.log_add("cct usage --json %s" % label, 125, 0)
        finally:
            (self._probe_failed.discard if ok else self._probe_failed.add)(label)
            if ok:                          # 실패한 조회로는 올리지 않는다 - 낡은 값이 새것처럼 보이지 않게
                self.refreshed_at = now_i()
            self._release_refresh(label, claim)
        self.state.save()                   # 화면에 먼저 알리고 디스크에 적는다
        return ok

    def _triage(self, labels: list[str], direct: bool = False) -> tuple[list[str], list[str], list[str], list[str]]:
        """(물을 것, 방금 물은 것, 프록시가 방금 잰 것, 토큰이 무효인 채인 것)으로 나눈다. direct: 카드 하나를 직접 눌렀다."""
        ask, cool, live, held = [], [], [], []
        now, sig = time.time(), self.cct.wallet_sig()
        for label in labels:
            rec = self.state.account(label)
            bad = rec.get("invalid") or {}
            if now - self._last_probe.get(label, 0.0) < COOLDOWN_SEC:
                cool.append(label)
            elif self._just_measured(rec, now, direct):
                live.append(label)
            elif (not direct and sig is not None and bad.get("sig") == sig
                  and (rec.get("usage") or {}).get("state") == "token_invalid"
                  and now - bad.get("at", 0) < INVALID_RETRY_SEC):
                held.append(label)
            else:
                ask.append(label)
        # 잇달아 눌러도 한 번으로 세고, 이미 묻는 중인 계정은 아낀 것이 아니다
        spared = [x for x in live + held if x not in self._running and now - self._spared.get(x, 0.0) >= COOLDOWN_SEC]
        self._spared.update(dict.fromkeys(spared, now))
        self.state.bump_spared(len(spared))
        return ask, cool, live, held

    @staticmethod
    def _just_measured(rec: dict, now: float, direct: bool) -> bool:
        """프록시를 지나간 요청의 헤더가 5h 와 7d 를 방금 쟀고, 헤더에 없는 7f 도 충분히 새로운지. 아니면 묻는다."""
        usage = rec.get("usage") or {}
        if usage.get("source") != "proxy" or usage.get("state") != "ok":
            return False
        windows = usage.get("windows") or {}
        seen = [w for w in (windows.get("5h"), windows.get("7d")) if isinstance(w, dict)]
        if not seen or any(now - w.get("at", 0) > HEADER_FRESH_SEC for w in seen):
            return False
        premium = windows.get("7d_oi")
        if isinstance(premium, dict):
            return now - premium.get("at", 0) <= (HEADER_FRESH_SEC if direct else SIDE_FRESH_SEC)
        return now - rec.get("full_at", 0) <= SIDE_FRESH_SEC      # 7f 가 없던 계정도 생겼는지 가끔 묻는다

    # -- API
    def api_state(self) -> Any:
        seq = self.pulse.seq
        snap, at, stale = self._snap.get()
        return pb.Body(self.build_state(snap, seq), at, stale)

    def api_watch(self, query: dict) -> Any:
        """상태가 화면이 본 것(boot, since)과 달라질 때까지 기다렸다가 준다. 시간이 다 되면 번호만 준다."""
        def arg(key: str) -> str:
            return (query.get(key) or [""])[0]

        if arg("active") == "1":
            self._active_at = time.monotonic()
        since = int(arg("since")) if re.fullmatch(r"[0-9]{1,15}", arg("since")) else -1
        if arg("boot") == self.boot:
            changed = self.pulse.wait(since, WATCH_SEC)
            if changed is None:
                return self._err(503, "too_many", "기다리는 화면이 너무 많습니다")
            if not changed:
                return 200, {"same": True, "seq": since}
        seq = self.pulse.seq
        snap, at, stale = self._snap.get(ttl=float("inf"))
        return pb.Body(self.build_state(snap, seq), at, stale)

    def api_live(self) -> tuple[int, dict]:
        status = self.snapshot()[0]
        active = status.get("active")
        return 200, self._live_or_blank(None if active in (None, "", "none", "invalid") else active)

    def api_refresh(self, body: dict) -> tuple[int, dict]:
        """이미 아는 새 값(프록시 헤더)은 바로 돌려주고, 물어야 하는 계정만 뒤에서 묻는다."""
        entries = self.snapshot(lazy=True)[2]
        known = {e["label"]: e for e in entries}
        if body.get("all"):
            targets = [l for l, e in known.items() if e["has_token"]]
        else:
            label, err = self._require_label(body)
            if err:
                return err
            if label not in known:
                return self._err(404, "unknown_label", "'%s' 계정이 지갑에 없습니다" % label)
            if not known[label]["has_token"]:
                return self._err(409, "no_token", "'%s' 는 토큰이 비어 있습니다" % label)
            targets = [label]
        if not targets:
            return self._err(409, "no_token", "프로브할 계정이 없습니다")
        self._proxy_tick(entries, wait=0.3)           # 방금 끝난 요청의 헤더까지 읽고 판단한다
        jobs, (ask, cool, live, held) = self._refresh(targets, direct=not body.get("all"))
        if not (ask or live or held):
            return self._err(429, "too_soon",
                             "최근 %d초 안에 프로브했습니다 (%s)" % (COOLDOWN_SEC, ", ".join(cool)))
        # done: 물을 것이 없어 이 응답의 값이 곧 결과다. started 가 거짓이고 done 도 아니면 이미 도는 갱신과 겹친 것이다
        return self._ok({"started": bool(jobs), "done": not ask, "refreshing": self.refreshing,
                         "targets": ask, "skipped": cool, "live": live, "held": held}, lazy=True)

    def api_check(self, body: dict) -> tuple[int, dict]:
        label, err = self._require_label(body)
        if err:
            return err
        if label not in self.labels():
            return self._err(404, "unknown_label", "'%s' 계정이 지갑에 없습니다" % label)
        result, r = self.cct.check(label)
        self.state.set_check(label, result)
        self.state.bump_check(1)
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        return self._ok({"label": label, "result": result})

    def api_fp(self, body: dict) -> tuple[int, dict]:
        """지문은 usage 결과에서 파생한다(org + 7d reset 동일 = 같은 계정)."""
        label, err = self._require_label(body)
        if err:
            return err
        rec = self.state.account(label)
        usage = rec.get("usage") or {}
        if usage.get("state") != "ok":
            return self._err(409, "no_usage", "'%s' 의 usage 결과가 없습니다. 먼저 갱신하세요" % label)
        windows = usage.get("windows") or {}
        w7 = windows.get("7d") or {}
        org, reset = usage.get("org"), w7.get("reset")
        dups = []
        for other in self.labels():
            if other == label:
                continue
            u = (self.state.account(other).get("usage") or {})
            w = ((u.get("windows") or {}).get("7d") or {})
            if u.get("state") == "ok" and org and u.get("org") == org and w.get("reset") == reset:
                dups.append(other)
        return self._ok({"label": label,
                         "fp": {"org": org, "reset_7d": reset, "dups": dups}})

    def api_use(self, body: dict) -> tuple[int, dict]:
        label, err = self._require_label(body)
        if err:
            return err
        return self._switch(label)

    def _switch(self, label: str) -> tuple[int, dict]:
        """"이 계정으로 전환" 하나: cct use 가 sticky 와 (프록시 마스터면) 전 기기 전역 계정·헬퍼 런을 함께 옮긴다.

        lines 는 cct use 출력 그대로. notes = lines 의 둘째 줄부터(헬퍼 런 수·프록시 응답 없음 안내 - 다시
        해석하지 않는다) + 이 전환이 닿지 않는 런타임 안내(svc-use 로 지정된 서비스, 토큰을 이미 받아 든 도구).
        """
        with self._switch_lock:
            r = self.cct.use(label)
            self.state.log_add(r.cmd, r.rc, r.ms)
            self.state.save()
            self.invalidate()
            if r.rc != 0:
                errs = [ln.strip() for ln in strip_ansi(r.err or "").splitlines() if ln.strip()]
                if r.rc not in (2, 124) and errs:
                    # sticky 는 바뀌고 전역 전환만 실패하면 stdout 첫 줄이 성공 줄이다 - 실패 사유(stderr)를 보인다
                    return self._err(409, "cct_failed", " · ".join(errs))
                return self._cct_err(r)
            # 전환 뒤의 상태를 함께 읽는다. 이어지는 화면의 읽기도 이 값을 받는다
            with ThreadPoolExecutor(max_workers=3, thread_name_prefix="switch") as pool:
                jobs = [pool.submit(w.get) for w in (self._shell["/api/proxy"], self._shell["/api/services"], self._snap)]
                (px, _), (rows, _) = (j.result()[0] for j in jobs[:2])
                jobs[2].result()
            lines = [ln.strip() for ln in strip_ansi(r.out or "").splitlines() if ln.strip()]
            if isinstance(px, dict):
                px = self._with_device_names(dict(px))
            notes = lines[1:]
            for row in rows or []:
                if row.get("label") and row["label"] != label:
                    notes.append("서비스 %s 는 지정 계정 %s 유지 (cct svc-use)" % (row["name"], row["label"]))
            if isinstance(px, dict) and px.get("installed"):
                notes.append("프록시를 거치지 않고 토큰을 이미 받아 든 도구(프록시 전에 연 셸의 gjc·claude -p 등)는"
                             " cct refresh 또는 재시작 뒤 바뀝니다")
            return self._ok({"label": label, "message": r.message, "lines": lines, "notes": notes,
                             "proxy": px, "hint": "열린 터미널은 cct refresh"})

    def api_off(self) -> tuple[int, dict]:
        r = self.cct.off()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        self.invalidate()
        if r.rc != 0:
            return self._cct_err(r)
        return self._ok({"message": r.message})

    def api_add(self, body: dict) -> tuple[int, dict]:
        """토큰은 stdin 으로만 넘긴다. 바디·토큰은 로그·응답·예외 어디에도 남기지 않는다."""
        label, err = self._require_label(body)
        if err:
            return err
        token = body.get("token")
        if not isinstance(token, str) or not token.strip():
            return self._err(400, "bad_request", "토큰이 비어 있습니다")
        if label in self.refreshing_labels:
            return self._err(409, "busy", PROBING_MSG % label)
        overwrite = bool(body.get("overwrite"))
        r = self.cct.add(label, token, overwrite=overwrite)
        token = None
        body.pop("token", None)
        self.state.log_add("cct add %s (stdin 전달, 값 미기록)" % label, r.rc, r.ms)
        self.invalidate()
        if r.rc != 0:
            self.state.save()
            return self._cct_err(r)
        self.state.save()
        return self._ok({"label": label, "message": r.message})

    def api_rm(self, body: dict) -> tuple[int, dict]:
        label, err = self._require_label(body)
        if err:
            return err
        if label in self.refreshing_labels:
            return self._err(409, "busy", PROBING_MSG % label)
        r = self.cct.rm(label)
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.invalidate()
        if r.rc != 0:
            self.state.save()
            return self._cct_err(r)
        self.state.drop_account(label)
        self._last_probe.pop(label, None)
        self._probe_failed.discard(label)
        self.state.save()
        return self._ok({"label": label, "message": r.message})

    def api_rename(self, body: dict) -> tuple[int, dict]:
        old, err = self._require_label(body, "old")
        if err:
            return err
        new, err = self._require_label(body, "new")
        if err:
            return err
        if old in self.refreshing_labels:
            return self._err(409, "busy", PROBING_MSG % old)
        r = self.cct.rename(old, new)
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.invalidate()
        if r.rc != 0:
            self.state.save()
            return self._cct_err(r)
        self.state.rename_account(old, new)
        if old in self._last_probe:
            self._last_probe[new] = self._last_probe.pop(old)
        if old in self._probe_failed:
            self._probe_failed.discard(old)
            self._probe_failed.add(new)
        self.state.save()
        return self._ok({"old": old, "new": new, "message": r.message})

    def api_hide(self, body: dict) -> tuple[int, dict]:
        """계정 카드를 화면에서 숨기거나 되살린다. 지갑은 건드리지 않는다(cct 호출 0회)."""
        label, err = self._require_label(body, existing=True)
        if err:
            return err
        hidden = body.get("hidden")
        if not isinstance(hidden, bool):
            return self._err(400, "bad_request", "hidden 은 true/false 여야 합니다")
        self.state.set_hidden(label, hidden)
        self.state.save()
        return self._ok({"label": label, "hidden": hidden})

    def api_card_order(self, body: dict) -> tuple[int, dict]:
        """카드 표시 순서를 저장한다. {labels: [...]} 또는 {reset: true}(지갑 순서로). cct 호출 0회."""
        if body.get("reset") is True:
            self.state.set_card_order([])
        else:
            labels = body.get("labels")
            if (not isinstance(labels, list) or len(labels) > CARD_ORDER_MAX
                    or not all(label_format_ok(x) for x in labels)
                    or len(set(labels)) != len(labels)):
                return self._err(400, "bad_request",
                                 "labels 는 중복 없는 라벨 배열이어야 합니다 (최대 %d개)" % CARD_ORDER_MAX)
            self.state.set_card_order(labels)
        self.state.save()
        return self._ok({"card_order": self.state.settings_view()["card_order"]})

    # -- 폴백 순서·강제 전환 (cct fallback 을 그대로 부른다, 프로브 0회)
    def api_fallback(self) -> Any:
        (data, r), at, stale = self._shell["/api/fallback"].get()
        if r.rc != 0 or data is None:
            return self._cct_err(r)
        return pb.Body(data, at, stale)

    def api_fallback_order(self, body: dict) -> tuple[int, dict]:
        if body.get("reset") is True:
            labels = None
        else:
            labels = body.get("labels")
            if not isinstance(labels, list) or not labels:
                return self._err(400, "bad_request", "포함할 계정이 하나 이상 필요합니다")
            if not all(label_format_ok(l) for l in labels):
                return self._err(400, "bad_label", "라벨은 [a-z0-9_] 형식이어야 하고 예약어일 수 없습니다")
            if len(set(labels)) != len(labels):
                return self._err(400, "bad_request", "같은 계정이 두 번 들어 있습니다")
        data, r = self.cct.fallback_order(labels)
        self.invalidate()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        if r.rc != 0 or data is None:
            return self._cct_err(r)
        return 200, {"ok": True, "fallback": data}

    def api_fallback_switch(self, body: dict) -> tuple[int, dict]:
        label, err = self._require_label(body, existing=True)
        if err:
            return err
        runs = body.get("runs")
        all_runs = body.get("all") is True
        if all_runs == (runs is not None):
            return self._err(400, "bad_request", "runs 또는 all 중 하나만 주세요")
        if not all_runs and (not isinstance(runs, list) or not runs
                             or not all(isinstance(x, str) and RUN_RE.match(x) for x in runs)):
            return self._err(400, "bad_request", "runs 는 16자리 런 ID 목록이어야 합니다")
        data, r = self.cct.fallback_switch(label, None if all_runs else runs)
        self.invalidate()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        if r.rc not in (0, 1) or data is None:
            return self._cct_err(r)
        show, _ = self.cct.fallback_show()
        return 200, {"ok": r.rc == 0, "result": data, "fallback": show}

    def api_fallback_unblock(self, body: dict) -> tuple[int, dict]:
        label, err = self._require_label(body, existing=True)
        if err:
            return err
        data, r = self.cct.fallback_unblock(label)
        self.invalidate()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        if r.rc != 0 or data is None:
            return self._cct_err(r)
        return 200, {"ok": True, "fallback": data}

    def api_proxy(self) -> Any:
        (data, r), at, stale = self._shell["/api/proxy"].get()
        if r.rc != 0 or data is None:
            return self._cct_err(r)
        data = dict(data, errors=self.db.proxy_errors(now_i() - 86400))
        return pb.Body(self._with_device_names(data), at, stale)

    def _with_device_names(self, data: dict) -> dict:
        """프록시 상태에 기기 별칭(names: {원래 이름: 별칭})을 붙인다. 표에 있는 기기만."""
        st = data.get("status") if isinstance(data.get("status"), dict) else {}
        devs = set((st.get("peers") or {}).keys())
        if isinstance(st.get("device"), str):
            devs.add(st["device"])
        data["names"] = {d: self.device_names.get(d) for d in devs if self.device_names.get(d) != d}
        return data

    def api_proxy_use(self, body: dict) -> tuple[int, dict]:
        # 프록시 띠 메뉴도 카드의 "이 계정으로 전환"과 같은 전환이다(전역 + sticky, 2026-12-11).
        label, err = self._require_label(body, existing=True)
        if err:
            return err
        return self._switch(label)

    def api_services(self) -> Any:
        (rows, r), at, stale = self._shell["/api/services"].get()
        if rows is None:
            return self._cct_err(r)
        return pb.Body({"services": rows}, at, stale)

    def api_svc_use(self, body: dict) -> tuple[int, dict]:
        name = body.get("service")
        if not isinstance(name, str) or not SERVICE_NAME_RE.match(name):
            return self._err(400, "bad_request", "서비스 이름은 [a-z0-9_-] 1~32자여야 합니다")
        if body.get("clear") is True:
            label = None
        else:
            label, err = self._require_label(body, existing=True)
            if err:
                return err
        r = self.cct.svc_use(name, label)
        self.invalidate()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        if r.rc != 0:
            return self._cct_err(r)
        rows, _ = self.cct.svc_ls()
        return 200, {"ok": True, "message": r.message, "services": rows or []}

    def api_svc_fallback(self, body: dict) -> tuple[int, dict]:
        name, on = body.get("service"), body.get("on")
        if not isinstance(name, str) or not SERVICE_NAME_RE.match(name):
            return self._err(400, "bad_request", "서비스 이름은 [a-z0-9_-] 1~32자여야 합니다")
        if not isinstance(on, bool):
            return self._err(400, "bad_request", "on 은 true 또는 false 여야 합니다")
        r = self.cct.svc_fallback(name, on)
        self.invalidate()
        self.state.log_add(r.cmd, r.rc, r.ms)
        self.state.save()
        if r.rc != 0:
            return self._cct_err(r)
        rows, _ = self.cct.svc_ls()
        return 200, {"ok": True, "message": r.message, "services": rows or []}

    def api_settings(self, body: dict) -> tuple[int, dict]:
        """부분 갱신: auto_min / alert_warn / alert_crit / notify 중 온 것만 검증해 반영한다."""
        touched = False
        if "auto_min" in body:
            value = body.get("auto_min")
            if isinstance(value, bool) or not isinstance(value, int):
                return self._err(400, "bad_request", "auto_min 은 정수여야 합니다")
            if value < 0:
                return self._err(400, "bad_request", "auto_min 은 0 이상이어야 합니다")
            if 0 < value < FLOOR_MIN:
                # 하한은 서버가 강제한다(클라이언트 값 불신).
                return self._err(400, "below_floor",
                                 "자동갱신 하한은 %d분입니다 (프로브가 사용량을 소비)" % FLOOR_MIN)
            self.state.set_auto_min(value)
            self.next_auto_at = self._compute_next(now_i())
            touched = True
        if "alert_warn" in body or "alert_crit" in body:
            cur_warn, cur_crit, _ = self.state.alert_conf()
            warn = body.get("alert_warn", cur_warn)
            crit = body.get("alert_crit", cur_crit)
            for name, v in (("alert_warn", warn), ("alert_crit", crit)):
                if isinstance(v, bool) or not isinstance(v, int):
                    return self._err(400, "bad_request", "%s 은 정수여야 합니다" % name)
            if not 1 <= warn < crit <= 99:
                return self._err(400, "bad_threshold",
                                 "임계는 1 <= 주의 < 위험 <= 99 여야 합니다")
            self.state.set_setting("alert_warn", warn)
            self.state.set_setting("alert_crit", crit)
            touched = True
        if "plan_usd" in body:
            plan = body.get("plan_usd")
            if not isinstance(plan, dict):
                return self._err(400, "bad_request", "plan_usd 는 {label, usd} 객체여야 합니다")
            label, usd = plan.get("label"), plan.get("usd")
            if not isinstance(label, str) or not LABEL_RE.match(label):
                return self._err(400, "bad_label", "label 형식이 올바르지 않습니다")
            if usd is not None and not valid_plan_usd(usd):
                return self._err(400, "bad_request", "usd 는 0 초과 %d 이하 숫자여야 합니다"
                                 % PLAN_USD_MAX)
            self.state.set_plan_usd(label, usd)
            touched = True
        if "show_titles" in body:
            v = body.get("show_titles")
            if not isinstance(v, bool):
                return self._err(400, "bad_request", "show_titles 는 true/false 여야 합니다")
            self.state.set_setting("show_titles", v)
            touched = True
        if "notify" in body:
            notify = body.get("notify")
            if notify not in NOTIFY_LEVELS:
                return self._err(400, "bad_request", "notify 는 off/crit/warn 중 하나입니다")
            self.state.set_setting("notify", notify)
            touched = True
        if not touched:
            return self._err(400, "bad_request", "변경할 설정이 없습니다")
        self.state.save()
        settings = self.state.settings_view()
        return self._ok({"settings": settings, "auto_min": settings.get("auto_min"),
                         "next_auto_at": self.next_auto_at})

    # -- 히스토리·토큰 분석 (프로브 0회 - 로컬 저장소만 읽는다)
    def api_history(self, query: dict) -> tuple[int, dict]:
        try:
            hours = int((query.get("hours") or ["24"])[0])
        except (TypeError, ValueError):
            return self._err(400, "bad_request", "hours 는 정수여야 합니다")
        hours = max(1, min(hours, HIST_RETAIN_DAYS * 24))
        return self._publish(("history", hours))

    def api_tokens(self, query: dict) -> tuple[int, dict]:
        try:
            days = int((query.get("days") or [str(TOKENS_DAYS_DEFAULT)])[0])
        except (TypeError, ValueError):
            return self._err(400, "bad_request", "days 는 정수여야 합니다")
        days = max(1, min(days, TOKENS_DAYS_MAX))
        if self.scanner is not None:
            self.scanner.kick()      # 낡았으면 백그라운드 재스캔(디스크 읽기만)
        return self._publish(("tokens", days))

    def api_account(self, query: dict) -> tuple[int, dict]:
        """계정 1개의 상세 - 세션 훅 기록으로 이 맥의 메시지를 그 계정에 귀속한다."""
        label = (query.get("label") or [""])[0]
        if not LABEL_RE.match(label):
            return self._err(400, "bad_label", "label 형식이 올바르지 않습니다")
        try:
            days = int((query.get("days") or ["7"])[0])
        except (TypeError, ValueError):
            return self._err(400, "bad_request", "days 는 정수여야 합니다")
        days = max(1, min(days, TOKENS_DAYS_MAX))
        session = (query.get("session") or [None])[0]
        if session is not None:
            if not SESSION_RE.match(session):
                return self._err(400, "bad_session", "session 형식이 올바르지 않습니다")
            return 200, self._session_requests(label, session, days)
        if self.scanner is not None:
            self.scanner.kick()
        # top: 세션 표의 앞줄 수. 화면은 접힌 표의 앞줄만 받고, 펼칠 때 전체를 다시 받는다
        top = self._top(query)
        if top is None:
            return self._err(400, "bad_request", "top 은 1~1000 정수여야 합니다")
        return self._publish(("account", label, days, top))

    @staticmethod
    def _top(query: dict) -> int | None:
        """받을 앞줄 수. 0 = 전부, None = 잘못된 값."""
        raw = (query.get("top") or [""])[0]
        if not raw:
            return 0
        n = raw.lstrip("0")                    # 아주 긴 숫자는 int() 가 예외를 낸다
        return int(n) if re.fullmatch("[0-9]{1,4}", n) and int(n) <= 1000 else None

    def api_calls(self, query: dict) -> tuple[int, dict]:
        """구독 프로바이더 호출 기록. provider 가 없으면 카드마다의 합계, 있으면 그 카드의 프로젝트별, 모델별 표."""
        pid = (query.get("provider") or [None])[0]
        if pid is not None and pid not in (*pv.GPT_SLOTS, ca.UNKNOWN, ca.AGY):
            return self._err(400, "bad_provider", "호출 기록이 없는 프로바이더입니다")
        try:
            days = int((query.get("days") or ["7"])[0])
        except (TypeError, ValueError):
            return self._err(400, "bad_request", "days 는 정수여야 합니다")
        return self._publish(("calls", pid, max(1, min(days, TOKENS_DAYS_MAX))))

    def api_work(self, query: dict) -> tuple[int, dict]:
        """작업(작업공간)마다의 클로드, GPT, Antigravity 금액."""
        try:
            days = int((query.get("days") or ["7"])[0])
        except (TypeError, ValueError):
            return self._err(400, "bad_request", "days 는 정수여야 합니다")
        if self.scanner is not None:
            self.scanner.kick()
        top = self._top(query)
        if top is None:
            return self._err(400, "bad_request", "top 은 1~1000 정수여야 합니다")
        return self._publish(("work", max(1, min(days, TOKENS_DAYS_MAX)), top))

    # -- 만들어 둔 응답(published.py)
    def _version(self, name: tuple) -> tuple:
        """이 응답이 기대는 것 전부의 지금 판 번호. 하나라도 다르면 다시 만든다."""
        if name[0] == "calls":
            return self.calls.version(), today_str(), self.projects.rev
        if name[0] == "work":
            return self.cells.sync(), self.cells.names_rev, self.calls.version(), today_str(), self.projects.rev, self._local_known()
        rev, kind, today = self.cells.sync(), name[0], today_str()
        if kind == "history":
            return rev, today
        if kind == "tokens":
            sc = self.scanner
            return (self.cells.dates_rev, today, sc and (sc.enabled, sc.scanning, sc.scanned_at, sc.error,
                                                         tuple(sc.progress.values())))
        base = (rev, today, self.device_names.stamp(), self.peers.stamp(), file_stamp(self.proxy_config_path),
                self._ledger_stamp(), self.tokens_enabled,
                self.scanner is None or self.scanner.scanned_at is not None, str(self.sessions_file))
        if kind == "split":
            return *base, tuple(self.labels())
        return *base, self.projects.rev, self.state.plan_usd(name[1]), self.state.settings_view().get("show_titles")

    def _build(self, name: tuple) -> tuple[dict, float]:
        now, kind = now_i(), name[0]
        until: float = now + VIEW_TTL
        if kind == "calls":
            return self.calls.view(self.projects, name[1], name[2], lambda c: client_name(c) or "도구 모름", now), until
        if kind == "work":
            return dict(self.works.view(name[1], now, name[2]), claude_ready=self._local_known()), until
        if kind == "history":
            return {"ok": True, "hours": name[1], "series": self.db.history_series(name[1])}, until
        if kind == "tokens":
            return self._tokens_payload(name[1]), until
        if kind == "split":
            payload = self._split_payload()
            resets = [w["reset"] for w in payload["split"].values()]
        else:
            payload = self._account_payload(*name[1:])
            resets = [w["reset"] for w in payload["windows"]]
        return payload, min([until] + [r for r in resets if r > now])     # 창이 닫히는 순간 '지금 창'이 바뀐다

    def _publish(self, name: tuple, touch: bool = True) -> Any:
        return self.published.get(name, lambda: self._version(name), lambda: self._build(name), touch)

    # 첫 화면이 읽는 응답. 준비돼 있으면 index.html 에 함께 실어 왕복을 없앤다.
    BOOT = {"/api/split": ("split",), "/api/history?hours=24": ("history", 24),
            "/api/tokens?days=%d" % TOKENS_DAYS_DEFAULT: ("tokens", TOKENS_DAYS_DEFAULT)}

    def _prebuild(self) -> None:
        """누가 보고 있는 화면을 자료가 바뀔 때마다 미리 만든다. 보는 사람이 없으면 아무것도 하지 않는다."""
        for name in self.published.recent(VIEWED_SEC):
            if self._stop.is_set():
                return
            self._publish(name, touch=False)

    def _warm(self) -> None:
        """기동 직후 한 번: 날짜별 합계, 칸(이번 달과 최근 14일), 첫 화면 응답을 채운다."""
        try:
            self._publish(self.BOOT["/api/tokens?days=%d" % TOKENS_DAYS_DEFAULT], touch=False)
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="warm") as pool:
                list(pool.map(lambda url: self._shell[url].get(), ("/api/proxy", "/api/services")))
            now = now_i()
            self.cells.warm(min(now - 15 * 86400, month_start(now)), self._stop.is_set)
            for name in self.BOOT.values():
                if not self._stop.is_set():
                    self._publish(name, touch=False)
        except Exception as exc:              # 못 데워도 첫 요청이 스스로 만든다
            if not self._stop.is_set():
                log.warning("미리 만들기 실패: %s", type(exc).__name__)

    def static_body(self, target: Path) -> Any:
        """정적 파일의 내용·ETag·압축본. 파일이 바뀔 때만 다시 읽는다."""
        key, stamp = str(target), file_stamp(target)
        got = self._static.get(key)
        if got is None or got[0] != stamp or stamp is None:
            got = self._static[key] = (stamp, pb.Body(target.read_bytes()))
        return got[1]

    def index_html(self, target: Path) -> bytes:
        """index.html 에 자산 주소의 내용 해시와, 준비된 첫 화면 응답을 넣는다."""
        html = self.static_body(target).raw.decode("utf-8")
        for name in ASSETS:
            asset = target.parent / name
            if asset.is_file():
                html = html.replace('"%s"' % name, '"%s?v=%s"' % (name, asset_tag(self.static_body(asset))), 1)
        parts = ['%s:{"etag":%s,"as_of":%.3f,"stale":%s,"data":%s}' % (
            json.dumps(url), json.dumps(b.etag), b.as_of, "true" if b.stale else "false", b.raw.decode("utf-8"))
            for url, b in self.boot_data().items()]
        # JSON 안의 < 를 바꿔 스크립트 태그가 중간에 닫히지 않게 한다
        boot = "{" + ",".join(parts).replace("<", "\\u003c") + "}"
        return html.replace("<!--boot-->", '<script type="application/json" id="boot">' + boot + "</script>",
                            1).encode("utf-8")

    def boot_data(self) -> dict[str, Any]:
        """첫 화면에 실을 {주소: 응답}. 지금 판이 준비된 것만 싣고, 없는 것은 화면이 따로 요청한다."""
        out: dict[str, Any] = {}

        def put(url: str, ready: bool, read: Any) -> None:
            try:
                body = read() if ready else None
            except Exception as exc:          # 하나가 죽어도 페이지는 열린다. 화면이 따로 물어 이유를 받는다
                log.warning("첫 화면 자료를 못 실음(%s): %s", url.split("?")[0], type(exc).__name__)
                return
            if isinstance(body, pb.Body):
                out[url] = body

        put("/api/state", self._snap.ready(), self.api_state)
        put("/api/proxy", self._shell["/api/proxy"].ready(), self.api_proxy)
        put("/api/services", self._shell["/api/services"].ready(), self.api_services)
        if self.cells.lock.acquire(timeout=0.02):       # 큰 계산이 도는 중이면 기다리지 않고 비워 둔다
            try:
                for url, name in self.BOOT.items():
                    put(url, name[0] != "split" or self._snap.ready(),
                        lambda name=name: self.published.peek(name, self._version(name)))
            finally:
                self.cells.lock.release()
        return out

    def _session_requests(self, label: str, session: str, days: int) -> dict:
        """세션 1개에서 이 계정에 귀속된 요청 목록(대화 내용 없이 토큰·비용만)."""
        marks, _origins, _host = self.session_marks()
        rows = self.db.session_entries_rid([session], now_i() - days * 86400)
        prox = self.db.proxy_rid_labels([r[10] for r in rows])
        reqs = []
        for (at, _sid, _project, model, i, o, c5m, c1h, cr,
             cost, rid, _cwd) in rows:
            # 프록시가 실제로 보낸 계정이 있으면 그것, 없으면 세션 훅 기록(시작 라벨)
            got = prox[rid][0] if rid in prox else (label_at(marks[session], at) if session in marks else None)
            if got != label:
                continue
            reqs.append(mark_estimate({
                "at": at, "model": model, "input": int(i or 0),
                "output": int(o or 0), "cache_create": int(c5m or 0) + int(c1h or 0),
                "cache_read": int(cr or 0), "cost": float(cost or 0.0)}))
        # 대화 기록에 없는 이 세션의 보조 호출(제목 짓기, 압축 등) - 세션 표의 합과 맞게 함께 보인다
        for (at, model, i, o, cr, cw, cw1h) in self.db.proxy_unmatched(
                label, now_i() - days * 86400, session):
            tokens = proxy_tokens(i, o, cr, cw, cw1h)
            reqs.append(mark_estimate({
                "at": at, "model": model or "?", "input": tokens["input"], "output": tokens["output"],
                "cache_create": tokens["cache_5m"] + tokens["cache_1h"], "cache_read": tokens["cache_read"],
                "cost": entry_cost(model or "", tokens, None) or 0.0}))
        reqs.sort(key=lambda r: r["at"])
        return {"ok": True, "label": label, "session": session, "requests": reqs}

    def _origin_namer(self) -> Any:
        """묶음 키의 출처 -> 화면 이름. '어디서' = 실행 기기(README 결정과 절충). 프록시 기록이 있으면 그 기기·도구,
        없으면 이 맥, 서비스 기록 세션이면 '<이름> · 서비스'. 응답 하나를 만드는 동안만 기억한다(별칭은 바뀔 수 있다)."""
        known: dict[tuple, str] = {}

        def name_of(origin: tuple) -> str:
            got = known.get(origin)
            if got is None:
                kind = origin[0]
                got = known[origin] = (self.origin_name(origin[1]) if kind == "svc" else
                                       self.proxy_origin(*origin[1:]) if kind == "px" else self.mac_name())
            return got
        return name_of

    def _caller_namer(self) -> Any:
        """묶음을 화면에서의 뜻으로 가르는 함수(split)를 만든다. 뜻 = (세션 표의 행, 프로젝트, 출처 등급, 부른 봇과 등급, 어디서, SSH 출처, 모델).
        뜻이 같으면 같은 객체를 돌려준다. self.cells.lock 을 잡고 부르고 쓴다.

        기록을 남기지 않는 짧은 호출은 호출마다 세션 번호가 달라 키가 수만 개가 된다. 그래서 응답 사이에도 기억하고,
        이름이 기대는 것(이름표, 세션 기록, 첫 폴더, 별칭) 중 하나라도 바뀌면 전부 버린다.

        부른 세션을 알면 그 세션의 프로젝트로, 모르면 출처표의 출처로, 그것도 없으면 "대화 기록 없음"으로 센다.
        """
        cells, projects, name_of = self.cells, self.projects, self._origin_namer()
        stamp = (projects.rev, cells.names_rev, self.device_names.stamp(), self.peers.stamp(),
                 file_stamp(self.proxy_config_path))
        if self._callers[0] != stamp:
            self._callers = (stamp, {}, {})
        _stamp, known, same = self._callers

        def made(key: Any, at: int | None) -> tuple:
            if key.call is None:
                place = projects.resolve(key.session, key.cwd, at, folder=key.project,
                                         start=cells.first_cwd(key.session))
                if place["kind"] in ("temp", "none") and key.origin[0] == "svc":
                    svc = name_of(key.origin)          # 서비스가 임시 폴더에서 부른 것은 서비스 이름으로 적는다
                    place = {"kind": "service", "key": "svc:" + svc, "label": svc}
                return key.session, place, None, None
            sid, parent, source, source_name, grade, bot, bot_grade = key.call
            _px, dev, client, _mode = key.origin
            first = cells.first_cwd(sid)
            place = projects.resolve(sid, None, at, start=first, parent=parent) if sid or parent else None
            if place is None or place["kind"] == "none":
                if source:
                    place = {"kind": "source", "key": "source:" + source, "label": source_name}
                else:
                    grade, bot = pj.GRADE_UNKNOWN, None
                    place = {"kind": "nolog", "key": "nolog:" + (client or ""),
                             "label": pj.NO_LOG + " · " + (client_name(client) or "도구 모름")}
            else:
                grade = bot = None
            # 세션 표 행: 기록이 있는 세션은 그 세션, 나머지는 기기·도구·프로젝트마다 하나(짧은 호출이 수천 줄이 되지
            # 않게). 키는 SESSION_RE 안 문자만 쓴다 - 행을 눌러 요청 목록을 열 때 400 이 나지 않게(목록은 비어 있다).
            if sid and (first or sid in cells.marks) and not grade:
                row = sid
            else:
                row = "proxy-" + dev + ("-" + client if client else "")
                if place["kind"] != "nolog":
                    row += "-" + hashlib.sha1(place["key"].encode("utf-8")).hexdigest()[:8]
                row = re.sub(r"[^A-Za-z0-9-]", "-", row)
            return row, place, grade, (bot, bot_grade) if bot else None

        def shown_at(k: int, at: int) -> tuple:
            n = (k, projects.era(at))      # 시각이 뜻을 바꾸는 것은 봇 폴더의 주인이 바뀐 때뿐이다
            got = known.get(n)
            if got is None:
                key = cells.keys[k]
                row, place, grade, bot = made(key, at)
                shown = (row, tuple(place.items()), grade, bot, name_of(key.origin), key.via, key.model)
                got = known[n] = same.setdefault(shown, (row, place, *shown[2:]))
            return got

        def split(usage: Any, total: dict[int, list], a: int, b: int) -> Any:
            """a <= at < b 의 합계(키 번호 -> 합)를 (화면에서의 뜻, 합)으로. 도중에 뜻이 바뀐 키만 메시지마다 가른다."""
            for k, agg in total.items():
                shown = shown_at(k, agg[6])
                turns = projects.turns(agg[6], agg[7])      # 앞뒤 뜻이 같아도 가운데가 다를 수 있다(A, B, A)
                if not turns or all(shown_at(k, t) is shown for t in (*turns, agg[7])):
                    yield shown, agg
                else:
                    for r in usage.messages(k, a, b):
                        yield shown_at(k, r[6]), r
        return split

    def _account_usage(self, label: str, days: int, now: int, detail: bool = True) -> dict:
        """계정 1개의 창·합계(상세와 카드 막대가 함께 쓴다). self.cells.lock 을 잡고 부른다.
        detail=False(카드 막대)면 세션과 프로젝트를 풀지 않는다."""
        since, month0 = now - days * 86400, month_start(now)
        until = now + 86400                    # 시계가 조금 앞선 기록까지. 빈 칸은 공짜다
        cells, name_of = self.cells, self._origin_namer()
        marks, tracking_since = cells.marks, cells.tracking_since
        # 7d 창은 since 보다 최대 7일 먼저 열린다 - 창 최고치와 기록 시작 시점 사용률을 알려면 그만큼 더 읽는다
        history_all = cells.history(label, since - WINDOW_7D_SEC)
        wkind = window_kind(history_all)
        _ui, ri, dur, _lk = WINDOW_KINDS[wkind]
        history = [h for h in history_all if h[0] >= since - dur]
        # 가장 오래된 창은 since 보다 먼저 시작할 수 있다 - 창 집계는 그 시작부터 센다
        win_floor = min([since] + [h[ri] - dur for h in history if isinstance(h[ri], int)])
        usage = cells.view(label, min(win_floor, month0))
        split = self._caller_namer() if detail else None
        if detail:
            cells.learn_first_cwds(usage.span(min(win_floor, month0), until))
        total = usage.span(since, until)
        summary = dict.fromkeys(USAGE_KEYS, 0)
        summary["cost"] = 0.0
        for a in total.values():
            for n, key in enumerate(USAGE_KEYS):
                summary[key] += a[n]
        limits = [{"at": at, "session": sid, "kind": kind, "resets_at": resets}
                  for at, sid, kind, resets in self.db.limit_events_since(win_floor)
                  if sid in marks and label_at(marks[sid], at) == label]
        # 프록시 기록 구간은 사용률 헤더의 증가분을 그 사이 끝난 요청의 실행 기기·도구에 나눈다(측정).
        # 소비 = 이 라벨의 프록시 행 전부(swap·pass) + 프록시를 거치지 않은 이 맥 대화 기록(직결·서비스 기록).
        attr = fold_windows(usage.peaks(win_floor, until, wkind), usage.picker(win_floor), dur)
        for a in attr.values():
            named: dict[str, float] = {}
            for n, v in a["shares"].items():
                o = name_of(cells.origins[n])
                named[o] = named.get(o, 0.0) + v
            a["shares"] = named
        windows = account_windows(history, usage, limits, now, wkind, tracking_since, attr, name_of,
                                  split)
        ledger = self.ledger_for(label)        # 15분 칸 -> 출처들
        local_known = self._local_known()
        # 1%당 토큰 보정은 기간 밖 창까지 써서 잡고, 화면·한도 집계에는 기간과 겹치는 창만 낸다
        insights = account_insights(windows, summary, history, now, tracking_since, ledger, local_known)
        windows = [w for w in windows if w["reset"] > since]
        insights["limit_hits"] = sum(1 for w in windows if w["hit_at"] is not None)
        return {"since": since, "until": until, "month0": month0, "usage": usage, "total": total, "summary": summary,
                "limits": [ev for ev in limits if ev["at"] >= since], "windows": windows, "insights": insights,
                "ledger": ledger, "kind": wkind, "dur": dur, "name_of": name_of, "split": split}

    def _local_known(self) -> bool:
        """이 맥의 대화 기록을 한 번이라도 다 읽었는가."""
        return self.tokens_enabled and (self.scanner is None or self.scanner.scanned_at is not None)

    def _account_payload(self, label: str, days: int, top: int = 0) -> dict:
        with self.cells.lock:
            self.cells.sync()
            return self._account_view(label, days, now_i(), top)

    def _account_view(self, label: str, days: int, now: int, top: int) -> dict:
        u = self._account_usage(label, days, now)
        since, until, usage, name_of = u["since"], u["until"], u["usage"], u["name_of"]
        summary, windows = u["summary"], u["windows"]
        keys = usage.keys

        def blank(**names) -> dict:
            return dict(names, requests=0, input=0, output=0, cache_create=0, cache_read=0, cost=0.0)

        def bump(dst: dict, a: list) -> None:
            for n, key in enumerate(USAGE_KEYS):
                dst[key] += a[n]

        sessions: dict[str, dict] = {}
        models: dict[str, dict] = {}
        projects: dict[str, dict] = {}
        by_origin: dict[str, dict] = {}
        groups: dict[int, tuple[tuple, dict[int, list]]] = {}      # 표에서 한 줄이 될 키끼리 먼저 합친다
        for shown, a in u["split"](usage, u["total"], since, until):
            cl.merge(groups.setdefault(id(shown), (shown, {}))[1], {0: a})
        # 세션 행의 프로젝트와 출처는 그 세션의 첫 메시지 것이다 - 처음 나온 시각순으로 센다
        for (sid, place, grade, bot, origin, via, model), got in sorted(groups.values(), key=lambda g: g[1][0][6]):
            a = got[0]
            bump(by_origin.setdefault(origin, blank(origin=origin)), a)
            s = sessions.get(sid)
            if s is None:
                # SSH 출처는 보조 정보다 - SSH 셸에서 띄운 데몬(Orca 등)이 물려받은 값일 수 있다
                s = sessions[sid] = blank(session=sid, project=place["label"], key=place["key"],
                                          task=place.get("task"), bot=place.get("via"), origin=origin,
                                          via=self.via_name(via), start=a[6], end=a[7], models={}, limit_errors=0)
            s["end"] = max(s["end"], a[7])
            s["models"][model] = s["models"].get(model, 0) + a[0]
            bump(s, a)
            bump(models.setdefault(model, blank(model=model)), a)
            p = projects.setdefault(place["key"], blank(
                project=place["label"], key=place["key"], kind=place["kind"], hint=place.get("hint"),
                task=place.get("task"), bots={}, grades={}, callers={}))
            bump(p, a)
            for field, value in (("grades", grade), ("callers", bot), ("bots", place.get("via"))):
                if value:
                    p[field][value] = p[field].get(value, 0.0) + a[5]
        for p in projects.values():
            p["bots"] = sorted(p["bots"], key=lambda b: -p["bots"][b])
            p["callers"] = [{"bot": b, "grade": g, "cost": c}
                            for (b, g), c in sorted(p["callers"].items(), key=lambda kv: -kv[1])]
        pj.distinct_labels(list(projects.values()))
        for s in sessions.values():        # 세션 표도 같은 이름을 쓴다
            s["project"] = projects[s.pop("key")]["project"]
        for p in projects.values():        # 묶음 키와 덧붙임은 전체 경로라 응답에 싣지 않는다
            del p["key"], p["hint"]
        summary["sessions"] = len(sessions)
        for ev in u["limits"]:
            if ev["session"] in sessions:
                sessions[ev["session"]]["limit_errors"] += 1
        show_titles = bool(self.state.settings_view().get("show_titles"))
        rows = sorted(sessions.values(), key=lambda x: -x["start"])
        big = max(rows, key=lambda x: x["cache_read"], default=None)      # 분석 카드의 '최대 세션'
        if top:
            rows = rows[:top]
        smeta = self.db.session_meta([s["session"] for s in rows])
        for s in rows:
            meta = smeta.get(s["session"]) or {}
            s["branch"] = meta.get("branch")
            s["title"] = meta.get("title") if show_titles else None
        plan = self.state.plan_usd(label)
        month = usage.span(u["month0"], until)
        month_cost = sum(a[5] for a in month.values())
        # 화면의 금액(이번 달, 조회 기간, 표에 남은 창)에 든 모델만 추정 여부를 알린다
        shown_from = min([since] + [w["reset"] - u["dur"] for w in windows])
        shown_models = {keys[k].model or "" for part in (month, usage.span(shown_from, until)) for k in part}
        buckets = []
        for t, agg in usage.slots(since, until):
            b = {"at": t, "tokens": 0, "cost": 0.0, "models": {}, "origins": {}}
            for k, a in agg.items():
                key, origin = keys[k], name_of(keys[k].origin)
                tokens = a[1] + a[2] + a[3] + a[4]
                b["tokens"] += tokens
                b["cost"] += a[5]
                b["models"][key.model] = b["models"].get(key.model, 0) + tokens
                b["origins"][origin] = b["origins"].get(origin, 0) + tokens
            buckets.append(b)
        by_cost = lambda rows: sorted(rows, key=lambda x: -x["cost"])
        return {"ok": True, "label": label, "days": days, "summary": summary,
                "sessions": rows, "sessions_total": len(sessions),
                "top_cache": big and {"session": big["session"], "cache_read": big["cache_read"]},
                "models": by_cost(mark_estimate(m) for m in models.values()),
                "estimated": {m: src for m in sorted(shown_models) if (src := estimated_from(m))},
                "projects": by_cost(projects.values()), "limits": u["limits"],
                "origins": by_cost(by_origin.values()), "show_titles": show_titles,
                "history": self.cells.history(label, since), "windows": windows,
                "insights": u["insights"],
                "window_kind": u["kind"], "window_sec": u["dur"],
                "ext_attr": {str(t): sorted(v) for t, v in u["ledger"].items()
                             if t >= since - ACCOUNT_BUCKET_SEC},
                "tracking_since": self.cells.tracking_since,
                "plan": {"usd": plan, "month_cost": month_cost,
                         "multiple": month_cost / plan if plan else None},
                "bucket_sec": ACCOUNT_BUCKET_SEC,
                "buckets": buckets}

    PLAN_NAMES = {100: "Max", 200: "Ultra"}

    def plan_of(self, label: str) -> dict:
        """요금제 표시. 월 구독료 설정이 있으면 그것, 없으면 최근 24시간 조회의 창 모양으로 판정한다.

        Ultra 는 5h 한도가 없어 조회에 7d 창만 온다. 주간 한도에 막힌 Max 도 5h 창이 잠시 빠질 수 있어
        자동 판정은 auto=True 로 표시하고, 확실히 하려면 상세 화면에서 월 구독료를 넣는다.
        """
        window = self.db.recent_window(label, now_i() - 86400)   # 상세 화면(window_kind)과 같은 판정
        usd = self.state.plan_usd(label)
        if usd:
            name = self.PLAN_NAMES.get(int(usd)) if float(usd).is_integer() else None
            return {"name": name or "$%g" % usd, "auto": False, "window": window}
        auto = {"5h": "Max", "7d": "Ultra"}.get(window or "")
        return {"name": auto, "auto": True, "window": window}

    def _marks_view(self) -> tuple[int, dict, dict, set]:
        """session_marks 와 판 번호. 기록 파일들의 지문이 그대로면 다시 읽지 않는다."""
        files = [Path(self.sessions_file).expanduser()] if self.sessions_file else []
        files += [d / "sessions.jsonl" for _name, d in service_dirs(self.services_dir)]
        sig: list = []
        for f in files:
            try:
                st = f.stat()
                sig.append((str(f), st.st_ino, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((str(f), None))
        if tuple(sig) != self._marks_sig:
            self._marks = (self._marks[0] + 1, *self.session_marks())
            self._marks_sig = tuple(sig)       # 읽기 전에 잰 지문 - 읽는 사이 늘었으면 다음에 다시 읽는다
        return self._marks

    def session_marks(self) -> tuple[dict, dict, set]:
        """세션 귀속 기록: 호스트 훅 기록 + 외부 서비스 기록. (marks, origins, 호스트 세션ID 집합).

        같은 세션ID가 호스트 기록에 있으면 서비스 쪽 기록은 버린다(사람 기록이 이긴다).
        """
        marks = load_sessions(self.sessions_file) if self.sessions_file else {}
        origins: dict = load_session_origins(self.sessions_file) if self.sessions_file else {}
        host_ids = set(marks) | set(origins)   # 라벨 줄이 형식 밖이어도 훅 기록에 있는 세션이면 사람 기록이다
        if self.services_dir:
            smarks, sorigins = load_service_sessions(self.services_dir)
            for sid, m in smarks.items():
                if sid in host_ids:
                    continue
                marks[sid] = m
                origins[sid] = sorigins.get(sid, [])
        return marks, origins, host_ids

    def origin_name(self, origin: str | None) -> str:
        """출처 값 -> 화면 이름. 서비스(svc:<이름>)는 기기 이름과 섞이지 않게 접미어를 붙인다."""
        if origin and SVC_ORIGIN_RE.match(origin):
            return origin[4:] + SERVICE_SUFFIX
        return self.device_names.get(self.peers.name(origin))

    def mac_name(self) -> str:
        """대시보드가 도는 이 맥의 이름 = 프록시 설정의 device(없으면 프록시와 같은 규칙의 호스트명)의 별칭.
        프록시 설정 파일이 없으면 'Mac 직접'. 이 맥 대화 기록 메시지의 실행 기기 이름이다."""
        path = self.proxy_config_path
        if path is None or not path.exists():
            return ORIGIN_LOCAL
        return self.device_names.get(device_id(proxy_config(path).get("device")))

    def proxy_origin(self, device: str, client: str | None, mode: str | None) -> str:
        """프록시 행의 '어디서' = '<기기 별칭>[ · <도구>]'. pass(서비스 경로)는 '<기기> · 서비스'."""
        dev = self.device_names.get(device or "?")
        if mode == "pass":
            return dev + SERVICE_SUFFIX
        tool = client_name(client)
        return dev + " · " + tool if tool else dev

    def via_name(self, origin: str | None) -> str | None:
        """세션 훅의 SSH 출처 -> 'SSH 표시' 보조 이름. SSH 가 아니면 None."""
        if not origin or not origin.startswith("ssh"):
            return None
        return self.origin_name(origin)

    def ledger_source(self, ev: dict) -> str:
        """장부 한 줄 -> 화면에 보일 출처 이름. 맥의 Aside, 원격 기기, 그 밖의 맥 프로그램을 가른다."""
        if "aside" in ev["caller"].lower():
            return "Aside (맥)"
        if ev["from"].startswith("ssh"):
            return self.device_names.get(self.peers.name(ev["from"])) + " · 원격"
        return "맥 · " + (ev["caller"] or "기타")

    def _ledger_stamp(self) -> tuple:
        if not self.token_log:
            return ()
        base = Path(self.token_log).expanduser()
        return file_stamp(base.with_name(base.name + ".1")), file_stamp(base)

    def ledger_for(self, label: str) -> dict[int, set[str]]:
        """라벨 하나의 장부 활동: 15분 칸 -> 그 안에 활동 중인 출처들. 파일이나 이름표가 바뀔 때만 다시 센다."""
        if not self.token_log:
            return {}
        sig = self._ledger_stamp(), self.device_names.stamp(), self.peers.stamp()
        if self._ledger is None or self._ledger[0] != sig:
            by: dict[str, list[tuple[int, str]]] = {}
            for e in load_token_ledger(Path(self.token_log).expanduser()):
                by.setdefault(e["label"], []).append((e["ts"], self.ledger_source(e)))
            self._ledger = (sig, {l: ledger_active(evs) for l, evs in by.items()})
        return self._ledger[1].get(label, {})

    def _split_payload(self) -> dict:
        """계정마다 지금 열린 창을 출처별(어디서 / 그 외)로 나눈 몫. 카드 막대용, 프로브 0회.

        계정 상세와 같은 계산(최근 7일 창으로 1%당 토큰을 추정)을 라벨마다 돌린다.
        """
        out: dict[str, dict] = {}
        labels = self.labels() if self.sessions_file else []
        with self.cells.lock:
            self.cells.sync()
            now = now_i()
            for label in labels:
                if not isinstance(label, str) or not LABEL_RE.match(label):
                    continue
                u = self._account_usage(label, 7, now, detail=False)
                w = next((x for x in u["windows"] if x["active"]), None)
                if w is None:
                    continue
                out[label] = {"peak": w["peak"], "reset": w["reset"], "kind": u["kind"],
                              "origins": w.get("origin_pct") or {},
                              "origins_est": w.get("origin_est") or {},
                              "proxy_from": w.get("proxy_from"),
                              "untracked": w.get("untracked_pct"),
                              "ext_split": w.get("ext_split") or {},
                              "other": w.get("external_pct")}
        return {"ok": True, "split": out}

    def api_split(self) -> Any:
        return self._publish(("split",))

    def api_tokens_scan(self) -> tuple[int, dict]:
        if self.scanner is None or not self.scanner.enabled:
            return self._err(409, "scan_disabled", "이 모드에서는 JSONL 스캔을 하지 않습니다")
        if self.scanner.scanning:
            return self._err(409, "busy", "이미 스캔이 진행 중입니다")
        started = self.scanner.kick(force=True)
        return 200, {"ok": True, "started": started,
                     "scanning": self.scanner.scanning}

    # -- 프로바이더(GPT·Grok·agy) - 토큰 값은 어떤 응답·로그에도 싣지 않는다
    def _provider_err(self, exc) -> tuple[int, dict]:
        http = {"unknown_provider": 400, "not_connected": 400,
                "no_refresh": 401, "port_busy": 409,
                "duplicate_account": 409}.get(exc.code, 502)
        return self._err(http, "provider_%s" % exc.code, exc.message)

    def _require_provider(self, body: dict) -> tuple[str | None, tuple | None]:
        pid = body.get("provider")
        if not isinstance(pid, str) or pid not in pv.PROVIDER_IDS:
            return None, self._err(400, "bad_provider", "provider 는 %s 중 하나여야 합니다" % "|".join(pv.PROVIDER_IDS))
        return pid, None

    def api_providers_login(self, body: dict) -> tuple[int, dict]:
        if self.providers is None:
            return self._err(503, "providers_off", "프로바이더 추적이 꺼져 있습니다")
        pid, err = self._require_provider(body)
        if err:
            return err
        t0 = time.monotonic()
        try:
            out = self.providers.start_login(pid)
        except pv.ProviderError as exc:
            self.state.log_add("provider login %s" % pid, 1,
                               int((time.monotonic() - t0) * 1000))
            return self._provider_err(exc)
        self.state.log_add("provider login %s" % pid, 0,
                           int((time.monotonic() - t0) * 1000))
        return self._ok({"login": out})

    def api_providers_code(self, body: dict) -> tuple[int, dict]:
        """수동 코드 폴백 - 리다이렉트가 안 될 때 화면의 코드를 붙여넣는다. 코드 값은 로그에 남기지 않는다."""
        if self.providers is None:
            return self._err(503, "providers_off", "프로바이더 추적이 꺼져 있습니다")
        pid, err = self._require_provider(body)
        if err:
            return err
        code = body.get("code")
        if not isinstance(code, str) or not code.strip():
            return self._err(400, "bad_code", "code 가 비어 있습니다")
        try:
            self.providers.submit_code(pid, code)
        except pv.ProviderError as exc:
            self.state.log_add("provider code %s" % pid, 1, 0)
            return self._provider_err(exc)
        self.state.log_add("provider code %s" % pid, 0, 0)
        return self._ok()

    def api_providers_logout(self, body: dict) -> tuple[int, dict]:
        if self.providers is None:
            return self._err(503, "providers_off", "프로바이더 추적이 꺼져 있습니다")
        pid, err = self._require_provider(body)
        if err:
            return err
        try:
            self.providers.logout(pid)
        except pv.ProviderError as exc:
            return self._provider_err(exc)
        self.state.log_add("provider logout %s" % pid, 0, 0)
        return self._ok()

    def _agy_done(self, error, ms: int) -> None:
        code = error.code if error else None
        self._count_fail(pv.AGY_ID, error)
        # 미설치·로그인 안 됨은 자동 조회마다 되풀이된다. 처음 한 번만 남겨 다른 기록이 밀리지 않게 한다.
        if code in ("agy_missing", "agy_login") and code == self._agy_logged:
            return
        self._agy_logged = code
        self.state.log_add("provider usage %s" % pv.AGY_ID, 1 if error else 0, ms, note=code)

    def api_providers_refresh(self, body: dict) -> tuple[int, dict]:
        """연결된 프로바이더의 사용량 재조회. 메타데이터 조회만이라 사용량을 소비하지 않는다.

        agy 와 마찬가지로 시작만 시키고 기다리지 않는다. 화면은 state 의 refreshing 을 보고
        다시 읽고, 결과와 오류는 그 칸의 usage·usage_error 로 받는다.
        """
        pid = body.get("provider")
        if self.agy is not None and pid in (None, pv.AGY_ID):
            self.agy.refresh(force=body.get("force") is True)   # 빈 요청으로 60초 간격을 건너뛰지 못한다
            if pid is not None:
                return self._ok({"started": True, "refreshing": True})
        if self.providers is None:
            return self._err(503, "providers_off", "프로바이더 추적이 꺼져 있습니다")
        if pid is not None and (not isinstance(pid, str) or pid not in pv.PROVIDER_IDS):
            return self._err(400, "bad_provider", "provider 는 %s 중 하나여야 합니다" % "|".join(pv.PROVIDER_IDS))

        try:
            started = self.providers.start_refresh_usage(
                pid, force=bool(body.get("force", True)), on_done=self._provider_done(pid))
        except pv.ProviderError as exc:
            return self._provider_err(exc)
        return self._ok({"started": started,
                         "refreshing": any(p["refreshing"] for p in self.providers.view())})

    def _tokens_payload(self, days: int) -> dict:
        since = time.strftime("%Y-%m-%d", time.localtime(now_i() - (days - 1) * 86400))
        with self.cells.lock:
            self.cells.sync()
            rows = self.cells.daily(since)
        days_map: dict[str, dict] = {}
        models: dict[str, dict] = {}
        total = {"entries": 0, "input": 0, "output": 0, "cache_create": 0,
                 "cache_read": 0, "cost": 0.0, "unknown": 0}

        def bump(dst: dict, row: dict) -> None:
            for key in ("entries", "input", "output", "cache_create", "cache_read",
                        "cost", "unknown"):
                dst[key] = dst.get(key, 0) + row[key]

        for date, model, entries, i, o, c5m, c1h, cr, cost, unknown in rows:
            # 표시 계약은 cache_create(쓰기 총량) 하나 - 5m/1h 는 과금에서만 갈린다.
            row = mark_estimate({
                "model": model, "entries": int(entries or 0), "input": int(i or 0),
                "output": int(o or 0), "cache_create": int(c5m or 0) + int(c1h or 0),
                "cache_read": int(cr or 0), "cost": float(cost or 0.0),
                "unknown": int(unknown or 0)})
            day = days_map.setdefault(date, {"date": date, "entries": 0, "input": 0,
                                             "output": 0, "cache_create": 0,
                                             "cache_read": 0, "cost": 0.0, "unknown": 0,
                                             "models": []})
            bump(day, row)
            day["models"].append(row)
            m = models.setdefault(model, {"model": model, "entries": 0, "input": 0,
                                          "output": 0, "cache_create": 0,
                                          "cache_read": 0, "cost": 0.0, "unknown": 0})
            bump(m, row)
            bump(total, row)
        scanner = self.scanner
        # 픽스처 모드는 스캐너가 없다 - 재스캔 불가(enabled=False)로 알리되,
        # 시드가 meta 에 남긴 스캔 시각은 그대로 보여준다.
        scanned_at = scanner.scanned_at if scanner else None
        if scanned_at is None:
            raw = self.db.meta_get("tokens_scanned_at")
            scanned_at = int(raw) if raw and raw.isdigit() else None
        return {
            "ok": True,
            "days_window": days,
            "enabled": bool(scanner and scanner.enabled),
            "scanning": bool(scanner.scanning) if scanner else False,
            "scanned_at": scanned_at,
            "progress": dict(scanner.progress) if scanner else {"done": 0, "total": 0},
            "error": scanner.error if scanner else None,
            "days": sorted(days_map.values(), key=lambda d: d["date"], reverse=True),
            "models": sorted(map(mark_estimate, models.values()), key=lambda m: -m["cost"]),
            "total": total,
        }



# ---------------------------------------------------------------- HTTP

# 편집 모드 밖에서도 부르지만(카드의 "이 계정으로 전환") 전 기기에 닿는 쓰기 - JSON 본문만 받는다.
JSON_ONLY_PATHS = {"/api/use"}
WRITE_PATHS = {"/api/add", "/api/rm", "/api/rename", "/api/hide", "/api/card-order",  # X-CCT-Write: 1 필요
               "/api/fallback/order", "/api/fallback/switch", "/api/fallback/unblock",
               "/api/svc-use", "/api/svc-fallback", "/api/proxy/use"}

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def asset_tag(body: Any) -> str:
    return body.etag.strip('"')[:12]


SMALL_READS = {"/api/state", "/api/proxy", "/api/fallback", "/api/services"}
ASSETS = ("app.css", "app.js")       # index.html 이 내용 해시를 붙여 부르는 파일 - 바뀌면 주소가 바뀐다


def resolve_static(base: Path, path: str) -> tuple[Path | None, str | None]:
    """요청 경로를 web 디렉터리 안의 실제 파일로 해석한다.

    상위 디렉터리 탈출은 차단하고 (None, "forbidden") 을 돌려준다.
    """
    rel = path.lstrip("/") or "index.html"
    if rel.endswith("/"):
        rel += "index.html"
    base_resolved = base.resolve()
    target = (base_resolved / rel).resolve()
    if target != base_resolved and base_resolved not in target.parents:
        return None, "forbidden"
    if not target.is_file():
        return None, "not_found"
    return target, None


class Handler(BaseHTTPRequestHandler):
    server_version = "cct-dash/" + VERSION
    sys_version = ""
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> App:
        return self.server.app          # type: ignore[attr-defined]

    def parse_request(self) -> bool:
        self._t0 = time.monotonic()
        return super().parse_request()

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        """열린 화면은 몇 초마다 읽기를 되풀이한다. 성공한 읽기는 debug 로 두고, 쓰기·실패·느린 응답만 남긴다."""
        ms = int((time.monotonic() - getattr(self, "_t0", time.monotonic())) * 1000)
        routine = self.command in ("GET", "HEAD") and isinstance(code, int) and code < 400 \
            and (ms < SLOW_REQUEST_MS or self.path.startswith("/api/watch"))      # 기다리는 것이 일인 읽기
        log.log(logging.DEBUG if routine else logging.INFO, "%s %s", self.address_string(),
                mask('"%s" %s %dms' % (self.requestline, int(code) if isinstance(code, int) else code, ms)))

    # 요청 바디는 어떤 경우에도 로깅하지 않는다. 메서드·경로·상태·걸린 시간만 남긴다.
    def log_message(self, fmt: str, *args) -> None:
        log.info("%s %s", self.address_string(), mask(fmt % args))

    def log_error(self, fmt: str, *args) -> None:
        log.warning("%s %s", self.address_string(), mask(fmt % args))

    def _send(self, code: int, payload: Any = None, body: bytes | None = None,
              ctype: str = "application/json; charset=utf-8") -> None:
        if body is None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _reply(self, path: str, result: Any) -> None:
        """api_* 의 결과를 보낸다. (코드, 내용)은 그대로, Body 는 ETag·gzip 을 붙여서.

        계정 사용량이라 브라우저 디스크에 남기지 않는다(no-store). 304 는 화면이 메모리에 든 ETag 로 직접 묻는다.
        """
        if isinstance(result, tuple):
            self._send(result[0], result[1])
            return
        last = self.app._last_body.get(path)
        body, gz = (last if last is not None and last.etag == result.etag else result), None
        if path in SMALL_READS:                          # 매번 새로 만드는 응답 - 내용이 같으면 압축은 다시 하지 않는다
            self.app._last_body[path] = body
        if len(body.raw) >= pb.GZIP_MIN and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            gz = body.gz
        same = self.headers.get("If-None-Match") == result.etag
        self.send_response(304 if same else 200)
        self.send_header("ETag", result.etag)
        self.send_header("X-CCT-As-Of", "%.3f" % result.as_of)
        if result.stale:
            self.send_header("X-CCT-Stale", "1")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("X-Content-Type-Options", "nosniff")
        if same:
            self.end_headers()
            return
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self._finish(body.raw, gz)

    def _finish(self, raw: bytes, gz: bytes | None) -> None:
        data = raw if gz is None else gz
        if gz is not None:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _error(self, code: int, name: str, message: str) -> None:
        self._send(code, {"error": {"code": name, "message": message}})

    def _read_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error(400, "bad_request", "Content-Length 가 올바르지 않습니다")
            return None
        if length > MAX_BODY:
            self.close_connection = True                 # 본문을 읽지 않고 거부 - 남은 바이트가 다음 요청이 되지 않게
            self._error(413, "too_large", "요청 바디가 너무 큽니다")
            return None
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            # 파싱 실패해도 바디 내용은 메시지에 싣지 않는다(토큰 유출 차단).
            self._error(400, "bad_json", "JSON 본문을 해석할 수 없습니다")
            return None
        finally:
            del raw
        if not isinstance(data, dict):
            self._error(400, "bad_request", "JSON 객체가 필요합니다")
            return None
        return data

    # -- 정적 파일(web/ 아래만)
    def _serve_static(self, path: str) -> None:
        base = self.app.web_dir
        if not base.is_dir():
            self._error(404, "web_missing",
                        "web 디렉터리가 아직 없습니다 (WP3 프론트 미배치): %s" % base)
            return
        target, why = resolve_static(base, path)
        if why == "forbidden":
            self._error(403, "forbidden", "허용되지 않은 경로입니다")
            return
        if target is None:
            self._error(404, "not_found", "파일이 없습니다")
            return
        ctype = STATIC_TYPES.get(target.suffix.lower())
        if ctype is None:
            ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        text = ctype.startswith("text/") or target.suffix.lower() in (".json", ".svg")
        try:
            if target.name == "index.html" and target.parent == base.resolve():
                raw = self.app.index_html(target)
                body = None
            else:
                body = self.app.static_body(target)
                raw = body.raw
        except OSError:
            self._error(500, "read_failed", "파일을 읽지 못했습니다")
            return
        same = body is not None and self.headers.get("If-None-Match") == body.etag
        self.send_response(304 if same else 200)
        if body is None:
            self.send_header("Cache-Control", "no-store")            # 계정 상태가 실려 있다
        else:
            self.send_header("ETag", body.etag)
            pinned = parse_qs(urlsplit(self.path).query).get("v") == [asset_tag(body)]
            self.send_header("Cache-Control", "public, max-age=31536000, immutable" if pinned else "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        if text:
            self.send_header("Vary", "Accept-Encoding")
        if same:
            self.end_headers()
            return
        self.send_header("Content-Type", ctype)
        gz = None
        if text and len(raw) >= pb.GZIP_MIN and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            gz = body.gz if body is not None else gzip.compress(raw, 4)
        self._finish(raw, gz)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        path = url.path
        app, query = self.app, parse_qs(url.query)
        reads = {"/api/state": app.api_state, "/api/watch": lambda: app.api_watch(query), "/api/live": app.api_live, "/api/split": app.api_split,
                 "/api/fallback": app.api_fallback, "/api/proxy": app.api_proxy, "/api/services": app.api_services,
                 "/api/history": lambda: app.api_history(query), "/api/account": lambda: app.api_account(query),
                 "/api/tokens": lambda: app.api_tokens(query), "/api/calls": lambda: app.api_calls(query),
                 "/api/work": lambda: app.api_work(query)}
        if path in reads:
            try:
                result = reads[path]()
            except Exception as exc:                     # 한 읽기가 죽어도 화면은 이유를 받고 나머지를 그린다
                log.exception("읽기 예외: %s", type(exc).__name__)
                result = App._err(500, "internal", "서버 내부 오류: %s" % type(exc).__name__)
            self._reply(path, result)
            return
        if path.startswith("/api/"):
            self._error(404, "not_found", "없는 엔드포인트입니다")
            return
        self._serve_static(path)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if not path.startswith("/api/"):
            self.close_connection = True                 # 본문을 읽지 않고 거부 - 아래 403 과 같은 이유
            self._error(404, "not_found", "없는 엔드포인트입니다")
            return
        if path in WRITE_PATHS and self.headers.get("X-CCT-Write") != "1":
            # 본문을 읽지 않고 거부하므로 연결을 닫는다 - keep-alive 로 남으면 남은 본문이 다음 요청으로 읽혀
            # 그 안에 넣은 요청(헤더 포함)이 게이트를 지난다.
            self.close_connection = True
            self._error(403, "write_disabled",
                        "편집 모드가 꺼져 있습니다 (X-CCT-Write: 1 필요)")
            return
        if path in JSON_ONLY_PATHS and not (self.headers.get("Content-Type") or "").lower().startswith(
                "application/json"):
            # 다른 사이트의 단순 POST(text/plain·form)는 사전 요청 없이 127.0.0.1 로 올 수 있다. 전환은 전 기기
            # 전역 계정까지 옮기므로 JSON 만 받아 교차 출처 요청이 브라우저 사전 요청에서 막히게 한다.
            self.close_connection = True
            self._error(415, "json_required", "Content-Type: application/json 이 필요합니다")
            return
        body = self._read_body()
        if body is None:
            return
        app = self.app
        try:
            if path == "/api/refresh":
                code, payload = app.api_refresh(body)
            elif path == "/api/check":
                code, payload = app.api_check(body)
            elif path == "/api/fp":
                code, payload = app.api_fp(body)
            elif path == "/api/use":
                code, payload = app.api_use(body)
            elif path == "/api/off":
                code, payload = app.api_off()
            elif path == "/api/add":
                code, payload = app.api_add(body)
            elif path == "/api/rm":
                code, payload = app.api_rm(body)
            elif path == "/api/rename":
                code, payload = app.api_rename(body)
            elif path == "/api/hide":
                code, payload = app.api_hide(body)
            elif path == "/api/card-order":
                code, payload = app.api_card_order(body)
            elif path == "/api/fallback/order":
                code, payload = app.api_fallback_order(body)
            elif path == "/api/fallback/switch":
                code, payload = app.api_fallback_switch(body)
            elif path == "/api/fallback/unblock":
                code, payload = app.api_fallback_unblock(body)
            elif path == "/api/svc-use":
                code, payload = app.api_svc_use(body)
            elif path == "/api/svc-fallback":
                code, payload = app.api_svc_fallback(body)
            elif path == "/api/proxy/use":
                code, payload = app.api_proxy_use(body)
            elif path == "/api/settings":
                code, payload = app.api_settings(body)
            elif path == "/api/tokens/scan":
                code, payload = app.api_tokens_scan()
            elif path == "/api/providers/login":
                code, payload = app.api_providers_login(body)
            elif path == "/api/providers/code":
                code, payload = app.api_providers_code(body)
            elif path == "/api/providers/logout":
                code, payload = app.api_providers_logout(body)
            elif path == "/api/providers/refresh":
                code, payload = app.api_providers_refresh(body)
            else:
                self._error(404, "not_found", "없는 엔드포인트입니다")
                return
        except Exception as exc:
            # 예외 문자열에 요청 바디가 섞이지 않도록 종류만 남긴다.
            log.exception("핸들러 예외: %s", type(exc).__name__)
            self._error(500, "internal", "서버 내부 오류: %s" % type(exc).__name__)
            return
        finally:
            body = None
        self._send(code, payload)


class DashServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    app: App

    def handle_error(self, request, client_address) -> None:
        """응답을 쓰는 중에 화면이 닫힌 것은 결함이 아니다. 그 밖의 예외만 시각과 함께 남긴다."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            log.debug("응답 중 연결 끊김: %s", type(exc).__name__)
        else:
            log.error("요청 처리 실패", exc_info=True)


def make_server(bind: str, port: int, app: App) -> DashServer:
    httpd = DashServer((bind, port), Handler)
    httpd.app = app
    app.bind = bind
    app.port = httpd.server_address[1]
    return httpd


# ---------------------------------------------------------------- 진입점

FAKE_PEERS = {"100.64.0.2": "laptop", "100.64.0.3": "desktop"}   # 픽스처 기기 이름(중립)
FAKE_DEVICE_NAMES = {"desktop": "desk-pc", "pc-one": "pc-1"}    # 픽스처 별칭(중립)
FAKE_HOME = "/work"
FAKE_BOTS = [("00000000-0000-4000-8000-000000000001", "bot-1", "helper bot"),
             ("00000000-0000-4000-8000-000000000002", "bot-2", "writer bot")]
FAKE_PLACES = [("/work/orca/workspaces/api-server/otter", None, "Fix login timeout"),
               ("/work/cct", "cct", None)]
FAKE_TASKS = [("/work/.orca/bots/bot-1", "main", "Add card reorder to dashboard"),
              ("/work/blog", "draft/nov", "Polish November retrospective"),
              ("/work/orca/workspaces/api-server/otter", "fix/login", "Fix session timeout on login"),
              ("/work/.orca/bots/bot-2", "main", "Summarize meeting notes"),
              ("/work/cct/dashboard", "feat/usage", "Split usage by origin")]


# (도구, 부모 세션을 아는가, 출처표 줄: 출처, 이름, 등급, 봇, 봇 등급)
FAKE_REQUESTS = [("cc:sdk-cli", True, None), ("cc:sdk-cli", False, ("eval", "answer check", "실측", "helper bot", "실측")),
                 ("cc:sdk-cli", False, ("eval", "answer check", "추정", "helper bot", "추정")),
                 ("cc:orca", False, ("compact", "context summary", "실측", "writer bot", "추정")),
                 ("cc-compat", False, None)]


def fake_projects(db: DashDB, sessions_file: Path | None) -> Any:
    """픽스처 모드의 봇·작업공간 이름(중립). 실제 Orca 폴더는 읽지 않는다."""
    db.project_bots_put([(*b, now_i()) for b in FAKE_BOTS])
    db.project_places_put(FAKE_PLACES)
    # 작업공간 세션은 첫 봇의 세션이 띄운 것으로 잇는다
    sids = {r[0]: r[1] for r in db.conn.execute(
        "SELECT session, cwd FROM tokens_entries WHERE cwd IS NOT NULL ORDER BY at, session")}
    parent = next((s for s, c in sids.items() if c == FAKE_TASKS[0][0]), None)
    db.session_links_put([(s, parent, "orca") for s, c in sids.items() if parent and c == FAKE_PLACES[0][0]])
    # 대화 기록에 없는 요청: 부모를 아는 것, 출처표에 있는 것(실측·추정), 아무것도 모르는 것
    reqs, now = [], now_i()
    for n, (client, par, src) in enumerate(FAKE_REQUESTS * 3):
        reqs.append(("r:fake-%d" % n, "fake-%d" % n, now - 3600 * (n + 1), "main", "mac", "claude-sonnet-5-5", "swap", 200,
                     4_000, 9_000, 200_000, 60_000, *(None,) * 6, 9000, client, None, parent if par else None))
    db.proxy_add(reqs)
    db.request_sources_put("fake", [(r[0], *src) for r, (_c, _p, src) in zip(reqs, FAKE_REQUESTS * 3) if src],
                           ("request_sources:fake", "0"))
    return pj.Projects(db, home=FAKE_HOME, sessions_file=sessions_file)


def seed_fake_sessions(db: DashDB, cct: "FakeCct", path: Path, ledger_path: Path) -> None:
    """픽스처 모드의 계정 상세용 합성 세션·장부(결정적 수식만, 실측 아님).

    앞의 두 계정에 최근 50시간 동안 세션을 출처(로컬·SSH 두 기기)를 돌려 가며 만든다.
    첫 계정은 5h 창(Max 류), 둘째 계정은 5h 없이 7d 창만(Ultra 류)으로 사용률 히스토리를 다시 쓴다.
    창마다 '그 외' 몫을 섞고, 그 일부에는 토큰 장부(Aside·원격 기기) 이벤트를 붙인다.
    """
    now = now_i()
    labels = [l for l in cct.order if (cct.usage_lines.get(l) or {}).get("windows")][:2]
    origins = ["local", "ssh:100.64.0.2", "local", "ssh:100.64.0.3"]
    hook_lines, rows, meta, ledger = [], [], {}, []
    win0 = now - now % WINDOW_5H_SEC
    with db._lock, db.conn:
        for label in labels:
            db.conn.execute("DELETE FROM history WHERE label=?", (label,))
    first_ts = None
    for li, label in enumerate(labels):
        ultra = li == 1
        spent: list[tuple[int, int]] = []          # (시각, 토큰)
        ext_events: list[tuple[int, float]] = []   # (시각, 그 외 %p) - 사용률에 더할 외부 사용
        for k in range(10):                        # 지금 창 포함 최근 10개 5h 구간(50시간)
            start = win0 - k * WINDOW_5H_SEC
            n_ses = 1 + (k + li) % 3
            for j in range(n_ses):
                sid = "f%07d-%04d-4000-8000-%012d" % (li, k, j)
                origin = origins[(k + j + li) % len(origins)]
                cwd, branch, title = FAKE_TASKS[(k * 2 + j + li) % len(FAKE_TASKS)]
                t0 = start + 600 + j * 3000
                if t0 > now:
                    continue
                first_ts = t0 if first_ts is None else min(first_ts, t0)
                hook_lines.append({"ts": t0, "session_id": sid, "label": label,
                                   "source": "startup", "cwd": cwd, "origin": origin})
                meta[sid] = {"title": title, "branch": branch}
                for q in range(6):
                    at = t0 + q * 400
                    if at > now:
                        break
                    base = 90_000 + ((k * 7 + j * 3 + q) % 5) * 40_000
                    tok = {"input": base // 50, "output": base // 40, "cache_5m": 0,
                           "cache_1h": base // 8, "cache_read": base}
                    spent.append((at, sum(tok.values())))
                    model = "claude-opus-5-5" if (j + q) % 3 else "claude-sonnet-5-5"
                    rows.append(("fake-ses:%s:%d" % (sid, q),
                                 time.strftime("%Y-%m-%d", time.localtime(at)), model,
                                 tok["input"], tok["output"], tok["cache_5m"], tok["cache_1h"],
                                 tok["cache_read"], entry_cost(model, tok, None), at, sid, Path(cwd).name, cwd))
            ext = [0, 6, 14, 3, 22][(k + li) % 5] * (0.2 if ultra else 1.0)
            if ext:
                at = start + 5400
                if at <= now:
                    ext_events.append((at, ext))
                    # 그 외 사용의 절반 정도에 장부 이벤트(맥 Aside 또는 원격 기기)를 남긴다
                    if (k + li) % 2 == 0:
                        src = ({"from": "local", "caller": "Aside Daemon"} if k % 4 == 0
                               else {"from": "ssh:100.64.0.3", "caller": "zsh"})
                        ledger.append(dict(ts=at - 300, label=label, **src))
        if not ultra:
            per_pct = 120_000                      # 5h 1% 당 토큰(합성)
            for k in range(10):
                start = win0 - k * WINDOW_5H_SEC
                reset = start + WINDOW_5H_SEC
                last = min(now, reset - 60)
                for at in list(range(start + 900, last, 1800)) + [last]:
                    used = sum(t for ts, t in spent if start <= ts <= at) / per_pct
                    used += sum(e for ts, e in ext_events if start <= ts <= at)
                    db.record_usage(label, {"state": "ok", "windows": {
                        "5h": {"utilization": round(min(100.0, used) / 100, 3), "reset": reset}}},
                        at=at)
        else:
            # 조회 응답도 Ultra 모양(5h 없음)으로 바꿔 카드와 상세가 같은 계정으로 보이게 한다
            obj = cct.usage_lines.get(label)
            if isinstance(obj, dict) and isinstance(obj.get("windows"), dict):
                obj["windows"]["5h"] = None
            per_pct = 900_000                      # 7d 1% 당 토큰(합성) - 주간 창은 훨씬 크다
            start = now - 3 * 86400 - now % 3600   # 3일 전에 열린 7d 창(기록 시작 전부터 30% 사용)
            reset = start + WINDOW_7D_SEC
            pre = 30.0
            for at in range(start + 1800, now, 1800):
                ramp = pre * min(1.0, (at - start) / max(1, (first_ts or now) - start))
                used = ramp + sum(t for ts, t in spent if ts <= at) / per_pct
                used += sum(e for ts, e in ext_events if ts <= at)
                db.record_usage(label, {"state": "ok", "windows": {
                    "5h": None, "7d": {"utilization": round(min(100.0, used) / 100, 4),
                                       "reset": reset}}}, at=at)
    db.add_entries(rows)
    db.add_session_meta(meta)
    for target, items in ((path, sorted(hook_lines, key=lambda x: x["ts"])),
                          (ledger_path, sorted(ledger, key=lambda x: x["ts"]))):
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for line in items:
                fh.write(json.dumps(line) + "\n")


# (폴더, 카드, 계정 표시, 도구, 모델, 요청 수). 폴더가 없으면 세션 기록을 남기지 않은 호출이다
FAKE_CALLS = [("/work/.orca/bots/bot-1", "openai", "", "orca_desktop", "gpt-6.3-astra", 40),
              ("/work/orca/workspaces/api-server/otter", "openai", "", "orca_desktop", "gpt-6.3-astra", 26),
              ("/work/.orca/bots/bot-2", "openai", "", "codex_exec", "gpt-6.2-sol", 12),
              ("/work/cct/dashboard", "openai", "", "codex_exec", "gpt-6.1-terra", 9),
              ("/tmp/review", "openai", "", "codex_exec", "gpt-6.3-astra", 8),
              ("/work/.orca/bots/bot-2", "openai-2", "pa1b2c3", "orca_desktop", "gpt-6.3-astra", 22),
              ("/work/cct/dashboard", "openai-2", "", "codex_exec", "gpt-6.2-astra", 6),
              ("/work/blog", "openai-2", "pa1b2c3", "codex_exec", "gpt-example-preview", 5),
              (None, "openai-2", "pa1b2c3", "codex_exec", "gpt-6-luna", 7),
              (None, "openai", "", "codex_exec", "gpt-6.3-astra", 14)]


# 픽스처 모드의 agy 대화: 폴더, 모델, 응답 수
FAKE_AGY = [("/work/orca/workspaces/api-server/otter", "gemini-4-neon-high", 34),
            ("/work/.orca/bots/bot-1", "gemini-4-neon-high", 18),
            ("/tmp/review", "gemini-4-carbon-high", 9),
            ("/tmp/review", "gemini-4-neon-medium", 12),
            ("/work/blog", "gemini-example-preview", 5)]


def seed_fake_calls(root: Path, bot_sid: str = "", work_sid: str = "") -> tuple[Path, ...]:
    """픽스처 모드의 GPT 요청 기록, codex 세션 기록, agy 기록, 부른 기록(결정적 수식만, 실측 아님). 실제 형식으로 써서 같은 길로 읽는다.

    bot_sid, work_sid: 부른 것으로 적을 세션(봇의 세션과 작업공간의 세션). 하나는 껍데기 기록으로(실측), 하나는 명령으로(추정) 적는다.
    """
    now, requests = now_i(), []
    runs: list[dict] = []
    commands: list[dict] = []

    def called(tool: str, at: int, n: int) -> None:
        """n 번째 대화를 누가 불렀나. 셋에 하나는 껍데기, 하나는 명령, 나머지는 모른다."""
        if n % 3 == 0 and bot_sid:
            runs.append({"at": at - 1, "session": bot_sid, "pid": 40_000 + n, "tool": tool})
        elif n % 3 == 1 and work_sid:
            commands.append({"timestamp": iso(at - 2), "sessionId": work_sid, "message": {"content": [
                {"type": "tool_use", "name": "Bash", "id": "fake-%s-%d" % (tool, n), "input": {"command": tool + " exec -p"}}]}})
    sessions = root / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    for n, (cwd, slot, mark, client, model, count) in enumerate(FAKE_CALLS):
        if client == "codex_exec":
            called("codex", now - 9 * 86400 + n * 1800, n)
        sid = "00000000-0000-4000-9000-%012d" % n
        start, gap = now - 9 * 86400 + n * 1800, 9 * 86400 // count
        meta = {"id": sid, "session_id": sid, "cwd": cwd, "timestamp": iso(start), "creator_account_id": "fake-" + slot}
        lines = [{"timestamp": iso(start), "type": "session_meta", "payload": meta}]
        for q in range(count):
            at, total = start + 5 + q * gap, 60_000 + (q * 7 + n * 3) % 9 * 14_000
            if at > now - 60:
                break
            cached, out = total * 85 // 100, 700 + (q * 5 + n) % 6 * 260
            req = {"requestId": "fake-%d-%d" % (n, q), "timestamp": at * 1000, "provider": "openai" + (mark and "-" + mark),
                   "model": model, "servedModel": model, "clientName": client, "responseServiceTier": "default",
                   "conversationId": hashlib.sha256(sid.encode()).hexdigest()[:32], "status": 200}
            if q % 9 == 4:
                req["cacheProvenance"] = "unknown"     # 캐시 읽기 수를 재지 못한 요청
            if q % 11 == 10:
                req["status"] = 429                # 거절된 요청에는 토큰 기록이 없다
            else:
                req["usage"] = {"inputTokens": total, "cachedInputTokens": cached, "cacheReadInputTokens": cached,
                                "cacheCreationInputTokens": 0, "outputTokens": out, "reasoningOutputTokens": out // 3,
                                "totalTokens": total + out}
                lines.append({"timestamp": iso(at + 20), "type": "event_msg", "payload": {
                    "type": "token_count", "info": {"last_token_usage": {
                        "input_tokens": total, "cached_input_tokens": cached, "output_tokens": out}},
                    "rate_limits": {"secondary": None, "primary": {
                        "window_minutes": 10080, "used_percent": 20.0, "resets_at": pv.fake_week(slot)}}}})
            requests.append(req)
        if cwd:
            (sessions / ("rollout-%d.jsonl" % n)).write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    usage = root / "usage.jsonl"
    usage.write_text("".join(json.dumps(x) + "\n" for x in sorted(requests, key=lambda x: x["timestamp"])), encoding="utf-8")
    agy = root / "agy"
    (agy / "log").mkdir(parents=True, exist_ok=True)
    folders = []
    for n, (cwd, model, count) in enumerate(FAKE_AGY):
        cid, start = "00000000-0000-4000-a000-%012d" % n, now - 6 * 86400 + n * 5400
        called("agy", start, n + 3)
        if n % 3 == 0:
            (agy / "log" / time.strftime("cli-%Y%m%d_%H%M%S.log", time.localtime(start - 1))).write_text(
                "Starting language server process with pid %d\nCreated conversation %s\n" % (40_003 + n, cid), encoding="utf-8")
        lines = [{"step_index": 0, "type": "USER_INPUT", "status": "DONE", "created_at": iso(start)}]
        lines += [{"step_index": q + 1, "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": iso(at), "model": model,
                   "input_tokens": 1_800 + (q * 7 + n) % 9 * 900, "cache_read_tokens": 30_000 + q % 12 * 6_000,
                   "output_tokens": 400 + (q * 5 + n) % 6 * 210}
                  for q in range(count) if (at := start + 20 + q * (5 * 86400 // count)) < now - 60]
        logs = agy / "brain" / cid / ".system_generated" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "transcript_full.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        folders.append((cid, json.dumps(["file://" + cwd])))
    (agy / "conversation_summaries.db").unlink(missing_ok=True)
    conn = sqlite3.connect(agy / "conversation_summaries.db")
    with conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT)")
        conn.executemany("INSERT INTO conversation_summaries VALUES (?, ?)", folders)
    conn.close()
    claude = root / "claude"
    claude.mkdir(exist_ok=True)
    (claude / "fake.jsonl").write_text("".join(json.dumps(x) + "\n" for x in commands), encoding="utf-8")
    (root / "calls.jsonl").write_text("".join(json.dumps(x) + "\n" for x in runs), encoding="utf-8")
    return usage, sessions, agy, root / "calls.jsonl", agy / "log", claude


def seed_fake_db(db: DashDB, cct: "FakeCct") -> None:
    """픽스처 모드 렌더 검증용 합성 데이터(결정적 수식만, 실측 아님).

    히스토리는 비어 있을 때만 48시간치를 만들고, 토큰 집계는 매 기동마다
    다시 만들어 단가표 변경이 픽스처 화면에도 반영되게 한다.
    """
    now = now_i()
    if db.history_count() == 0:
        step, points = 1800, 96                      # 30분 간격 x 48시간
        for label in cct.order:
            obj = cct.usage_lines.get(label) or {}
            windows = obj.get("windows") or {}
            w5 = (windows.get("5h") or {}).get("utilization")
            w7 = (windows.get("7d") or {}).get("utilization")
            wf = (windows.get("7d_oi") or {}).get("utilization")
            if w5 is None and w7 is None:
                continue
            salt = (sum(ord(c) for c in label) % 7) / 10.0
            for i in range(points):
                at = now - (points - 1 - i) * step
                frac = i / (points - 1)
                u7 = None if w7 is None else max(0.0, min(1.0, (
                    w7 - (1 - frac) * 0.3 + 0.02 * math.sin(i / 4 + salt))))
                uf = None if wf is None else max(0.0, min(1.0, (
                    wf - (1 - frac) * 0.2 + 0.015 * math.sin(i / 5 + salt))))
                u5 = None if w5 is None else max(0.0, min(1.0, (
                    abs(math.sin(i / 9 + salt * 6)) * max(w5, 0.35))))
                db.record_usage(label, {"state": "ok", "windows": {
                    "5h": {"utilization": u5}, "7d": {"utilization": u7},
                    "7d_oi": {"utilization": uf}}}, at=at)
    db.tokens_reset()
    fake_models = [("claude-fable-5-20260301", 1.0), ("claude-haiku-4-5-20251001", 0.35)]
    rows = []
    for d in range(30):
        date = time.strftime("%Y-%m-%d", time.localtime(now - d * 86400))
        wave = 0.5 + 0.5 * abs(math.sin(d / 3.7))
        for model, scale in fake_models:
            base = int(2.2e6 * wave * scale)
            tokens = {"input": int(base * 0.04), "output": int(base * 0.02),
                      "cache_5m": int(base * 0.03), "cache_1h": int(base * 0.27),
                      "cache_read": base}
            rows.append(("fake:%s:%s" % (date, model), date, model,
                         tokens["input"], tokens["output"], tokens["cache_5m"],
                         tokens["cache_1h"], tokens["cache_read"],
                         entry_cost(model, tokens, None)))
    db.add_entries(rows)
    db.meta_set("tokens_scanned_at", str(now))


def build_parser() -> argparse.ArgumentParser:
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description="cct 대시보드 서버")
    p.add_argument("--bind", default="127.0.0.1", help="바인드 주소 (기본 127.0.0.1)")
    p.add_argument("--port", type=int, default=8790, help="포트 (기본 8790)")
    p.add_argument("--web-dir", default=str(here / "web"), help="정적 파일 폴더")
    p.add_argument("--state-file", default=None,
                   help="상태 파일 (기본 ~/.claude/cct-dash-state.json, --fake 시 .fake.json)")
    p.add_argument("--db-file", default=None,
                   help="기록과 토큰 DB (기본 ~/.claude/cct-dash-data.sqlite3,"
                        " --fake 시 .fake.sqlite3)")
    p.add_argument("--projects-dir", default=str(Path("~/.claude/projects").expanduser()),
                   help="Claude Code 대화 기록(JSONL) 루트")
    p.add_argument("--token-log", default="~/.claude/cct-token-log.jsonl",
                   help="cct-token.sh 장부 (기본 ~/.claude/cct-token-log.jsonl)")
    p.add_argument("--sessions-file",
                   default=str(Path("~/.claude/cct-sessions.jsonl").expanduser()),
                   help="cct-session-hook.sh 세션->라벨 기록 (계정별 상세)")
    p.add_argument("--services-dir", default="~/.claude/cct-services",
                   help="외부 서비스 기록 폴더 (기본 ~/.claude/cct-services, README '대시보드')")
    p.add_argument("--proxy-config", default="~/.claude/cct-proxy.json",
                   help="로컬 프록시 설정 (기본 ~/.claude/cct-proxy.json, 프록시 기록 경로와 지갑 경로 참조)")
    p.add_argument("--device-names", default="~/.claude/cct-device-names.json",
                   help="기기 이름 별칭 표 (기본 ~/.claude/cct-device-names.json, 예시 dashboard/device-names.example.json)")
    p.add_argument("--orca-dir", default="~/.orca",
                   help="Orca 데이터 폴더 - 봇과 작업 이름 읽기 전용 (기본 ~/.orca, 없으면 생략)")
    p.add_argument("--sources-dir", default="~/.local/share/cct-attribution",
                   help="대화 기록에 없는 요청의 출처표 폴더(<이름>/attribution.jsonl) - 읽기 전용 (없으면 생략)")
    p.add_argument("--codex-log", default="~/.opencodex/usage.jsonl",
                   help="opencodex 요청 기록 - GPT 카드 상세에서 읽기 전용으로 참조 (기본 ~/.opencodex/usage.jsonl, 없으면 생략)")
    p.add_argument("--codex-dir", default="~/.codex/sessions",
                   help="codex 세션 기록 폴더 - 폴더와 토큰 수만 읽기 (기본 ~/.codex/sessions, 없으면 생략)")
    p.add_argument("--agy-dir", default="~/.gemini/antigravity-cli",
                   help="agy 데이터 폴더 - 대화 기록의 토큰, 폴더, 실행 로그의 번호만 읽기 (기본 ~/.gemini/antigravity-cli, 없으면 생략)")
    p.add_argument("--call-log", default="~/.local/state/cct/calls.jsonl",
                   help="cct-call.sh 기록 - codex와 agy를 부른 세션 (기본 ~/.local/state/cct/calls.jsonl, 없으면 생략)")
    p.add_argument("--call-words", default="~/.claude/cct-call-words.json",
                   help='codex나 agy를 대신 부르는 명령 이름 표 - {"codex": ["my-review"]} (기본 ~/.claude/cct-call-words.json, 없으면 생략)')
    p.add_argument("--no-tokens", action="store_true",
                   help="JSONL 토큰 스캔과 GPT, agy 요청 기록 읽기 끄기")
    p.add_argument("--cct", default=str(Path("~/.claude/cct.sh").expanduser()),
                   help="cct.sh 경로 (기본 ~/.claude/cct.sh)")
    p.add_argument("--live-file", default=None,
                   help="statusline 캐시 (기본 ~/.claude/orca-usage-cache.json)")
    p.add_argument("--providers-file", default=pv.DEFAULT_STORE,
                   help="GPT, Grok 자격 증명과 사용량 캐시 (기본 %s)" % pv.DEFAULT_STORE)
    p.add_argument("--no-providers", action="store_true",
                   help="프로바이더 추적 끄기 (GPT, Grok, agy)")
    p.add_argument("--agy", default=None,
                   help="agy 실행 파일 경로 (기본 PATH, 이후 ~/.local/bin/agy 등 탐색)")
    p.add_argument("--fake", action="store_true",
                   help="cct 호출을 픽스처로 대체 (프로브 0회)")
    p.add_argument("--fixtures", default=str(here / "tests" / "fixtures"),
                   help="--fake 픽스처 폴더")
    p.add_argument("--fake-delay", type=float, default=0.3, help="--fake 응답 지연(초)")
    p.add_argument("--log-level", default="info",
                   choices=["debug", "info", "warning", "error"])
    return p


def source_commit() -> str:
    """지금 도는 코드의 git 커밋. 리포가 아니거나 git 이 없으면 '-'."""
    try:
        out = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return "-"
    return out.stdout.strip() if out.returncode == 0 else "-"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)s %(message)s",
    )

    # 바인드 가드: 0.0.0.0 금지. 테일넷 노출은 tailscale serve 가 맡는다.
    if args.bind in ("0.0.0.0", "::", ""):
        print("거부: 0.0.0.0, ::, 빈 주소에는 바인드할 수 없습니다. 테일넷에 노출하려면 tailscale serve를 사용합니다.",
              file=sys.stderr)
        return 2
    if args.bind not in ("127.0.0.1", "localhost", "::1"):
        print("경고: 127.0.0.1이 아닌 주소에 바인드합니다 - %s" % args.bind, file=sys.stderr)

    fixtures = Path(args.fixtures)
    if args.fake:
        cct: Cct = FakeCct(fixtures, delay=args.fake_delay)
        default_state = Path("~/.claude/cct-dash-state.fake.json").expanduser()
        default_live = fixtures / "orca-usage-cache.json"
        default_db = Path("~/.claude/cct-dash-data.fake.sqlite3").expanduser()
    else:
        cct = Cct(args.cct, services_dir=args.services_dir, proxy_config=args.proxy_config)
        default_state = Path("~/.claude/cct-dash-state.json").expanduser()
        default_live = Path("~/.claude/orca-usage-cache.json").expanduser()
        default_db = Path("~/.claude/cct-dash-data.sqlite3").expanduser()
        if not Path(args.cct).is_file():
            print("경고: cct.sh 파일이 없습니다 - %s" % args.cct, file=sys.stderr)

    state = State(args.state_file or default_state)
    db = DashDB(args.db_file or default_db)
    fake_sessions = fake_ledger = fake_calls = None
    if args.fake:
        seed_fake_db(db, cct)            # type: ignore[arg-type]
        fake_sessions = Path(args.state_file or default_state).with_name("cct-sessions.fake.jsonl")
        fake_ledger = fake_sessions.with_name("cct-token-log.fake.jsonl")
        seed_fake_sessions(db, cct, fake_sessions, fake_ledger)   # type: ignore[arg-type]
        scanner = None                   # 픽스처 모드는 실로그를 읽지 않는다
        notifier = None                  # 알림도 이력에만 남긴다
        projects = fake_projects(db, fake_sessions)
        # 부른 세션은 첫 봇의 세션과 작업공간의 세션으로 적는다
        starts = {c: s for s, c in projects.starts().items()}
        fake_calls = seed_fake_calls(fake_sessions.with_name("cct-codex.fake"), starts.get(FAKE_TASKS[0][0], ""),
                                     starts.get(FAKE_PLACES[0][0], ""))
        providers = agy = None
        if not args.no_providers:
            providers, agy = pv.FakeProviderManager(fixtures), pv.FakeAgyUsage(fixtures)
    else:
        projects = pj.Projects(db, orca_dir=args.orca_dir, sessions_file=args.sessions_file,
                               sources_dir=args.sources_dir)
        scanner = None if args.no_tokens else TokenScanner(db, args.projects_dir,
                                                           services_dir=args.services_dir, projects=projects)
        notifier = notify_macos
        providers = agy = None
        if not args.no_providers:
            # 같은 파일을 쓰므로 저장소 객체도 하나를 나눠 쓴다(따로 열면 서로의 쓰기를 덮는다).
            store = pv.ProviderStore(args.providers_file)
            providers = pv.ProviderManager(store)
            agy = pv.AgyUsage(store, exe=os.path.abspath(os.path.expanduser(args.agy)) if args.agy else None)
    calls_db = DashDB() if args.fake else db           # 픽스처의 요청은 메모리에만 둔다. --db-file 에 실제 기록이 있어도 섞이지 않는다
    app = App(
        cct=cct,
        state=state,
        web_dir=args.web_dir,
        live_file=args.live_file or default_live,
        bind=args.bind,
        port=args.port,
        db=db,
        scanner=scanner,
        notifier=notifier,
        providers=providers,
        agy=agy,
        sessions_file=fake_sessions if args.fake else args.sessions_file,
        token_log=fake_ledger if args.fake else args.token_log,
        tokens_enabled=args.fake or not args.no_tokens,
        peers=PeerNames(FAKE_PEERS) if args.fake else None,
        services_dir=None if args.fake else args.services_dir,
        proxy_log=None if args.fake else (proxy_config(args.proxy_config).get("log")
                                          or "~/.claude/cct-proxy-log.jsonl"),
        proxy_config_path=None if args.fake else args.proxy_config,
        device_names=DeviceNames(fixed=FAKE_DEVICE_NAMES) if args.fake else DeviceNames(args.device_names),
        projects=projects,
        codex_log=None if args.no_tokens else fake_calls[0] if args.fake else args.codex_log,
        codex_dir=None if args.no_tokens else fake_calls[1] if args.fake else args.codex_dir,
        codex_db=calls_db if args.fake else None,
        agy_dir=None if args.no_tokens else fake_calls[2] if args.fake else args.agy_dir,
        callers=None if args.no_tokens else wh.Callers(calls_db, *fake_calls[3:]) if args.fake else wh.Callers(
            db, args.call_log, Path(args.agy_dir) / "log", args.projects_dir, args.call_words),
    )
    httpd = make_server(args.bind, args.port, app)
    state.log_add("server start %s:%d%s" % (args.bind, app.port,
                                            " (fake)" if args.fake else ""), 0, 0)
    state.save()
    log.info("시작 pid=%d 커밋=%s %s:%d fake=%s", os.getpid(), source_commit(), args.bind, app.port, args.fake)
    app.start_scheduler()
    app.start_warm()
    print("cct 대시보드 http://%s:%d/  fake=%s  state=%s  자동 갱신=%s분"
          % (args.bind, app.port, args.fake, state.path, state.auto_min()), file=sys.stderr)
    # launchd 가 내릴 때(SIGTERM)도 아래 정리를 거친다 - 조회 중인 agy 를 남기지 않는다.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        log.info("종료 pid=%d", os.getpid())
        app.close()
        httpd.server_close()
        state.save()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
