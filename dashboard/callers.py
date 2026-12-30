"""codex 와 agy 를 부른 세션 찾기: 대화 -> (부른 세션, 등급).

- 실측: 껍데기(cct-call.sh)가 남긴 기록으로 이은 것. agy 는 프로세스 번호가 그 실행의 로그에 있어 정확하다. codex 는
  번호를 남기지 않아, 기록 뒤 20초 안에 열린 대화이고, 그 사이에 다른 세션의 호출이 없고, 대화가 기록보다 많지 않을 때만이다.
- 추정: 대화가 시작되기 전 1분 안에 그 도구를 부른 세션이 하나뿐인 것.
- 그 밖(후보가 없거나 여럿)은 모름이라 답하지 않는다.

껍데기 기록, agy 로그, Claude 대화 기록을 뒤에서 이어 읽기만 한다. 남기는 것은 시각, 세션 번호, 도구 이름, 프로세스 번호뿐이고
명령의 글과 대화 내용은 남기지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
from bisect import bisect_left, bisect_right
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("cct-dash.callers")

CODEX, AGY = "codex", "agy"
TOOLS = {"openai": CODEX, "agy": AGY}          # 기록의 종류 -> 도구
CLI_RE = re.compile(r"^(?:codex_(?:exec|cli)|agy)")    # 명령으로 부른 것만 찾는다. 화면에서 연 대화는 사람이 연 것이다
# 명령에서 그 도구를 부르는 자리. 로그인, 목록 같은 관리 명령은 뺀다
WORDS = {CODEX: r"\bcodex\b[^\n|;&]{0,400}\b(?:exec|review|e)\b",
         AGY: r"(?:^|[\s;&|(/`\"'])agy\s+(?!(?:usage|models|login|logout|update|help|mcp|plugin|conversations|changelog|--version|--help)\b)"}
NAME_RE = re.compile(r"^[\w.-]{2,60}$")     # 표에 더할 수 있는 명령 이름
SID_RE = re.compile(r"^[0-9A-Za-z-]{8,64}$")
RUN_NEAR = 20                       # 껍데기가 codex 를 부르고 첫 요청이 나가기까지의 한도(초)
CMD_NEAR = 60                       # 명령을 시작하고 대화가 열리기까지의 한도(초)
AGY_LOG_NEAR = 30                   # 껍데기 기록과 agy 로그 파일 이름의 시각 차이 한도(초)
AGY_LOG_MAX = 8 << 20
SCAN_GAP = 30                       # 다시 훑는 최소 간격(초)
LATE = 120                          # 새 대화가 생긴 뒤 명령 기록이 늦게 적히기를 기다리는 시간(초)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


class Callers:
    """db: DashDB. run_log: 껍데기 기록, agy_logs: agy 로그 폴더, claude_dir: Claude 대화 기록, words: 도구를 부르는 다른 명령 이름 표."""

    def __init__(self, db: Any, run_log: str | Path | None = None, agy_logs: str | Path | None = None,
                 claude_dir: str | Path | None = None, words: str | Path | None = None):
        self.db = db
        self.run_log, self.agy_logs, self.claude_dir, self.words = (
            Path(p).expanduser() if p else None for p in (run_log, agy_logs, claude_dir, words))
        with db.write() as conn:
            for sql in (
                    # 도구를 부른 일 하나. pid 가 있으면 껍데기의 기록, 없으면 Claude 대화 기록에서 본 명령이다
                    "CREATE TABLE IF NOT EXISTS call_runs (uniq TEXT PRIMARY KEY, at INTEGER NOT NULL, sid TEXT NOT NULL,"
                    " tool TEXT NOT NULL, pid INTEGER, conv TEXT)",
                    "CREATE TABLE IF NOT EXISTS call_scans (path TEXT PRIMARY KEY, ino INTEGER, pos INTEGER)"):
                conn.execute(sql)
        self.rev = 0
        self.ok = True                             # 마지막으로 훑을 때 못 연 것이 없었다
        self._who: dict[str, tuple[str, str]] = {}
        self._behind, self._late_until, self._at = True, 0.0, 0.0
        self._thread: threading.Thread | None = None
        self._closed = False

    def close(self) -> None:
        self._closed = True

    def wake(self) -> None:
        """새 요청이 들어왔다."""
        self._behind, self._late_until = True, time.monotonic() + LATE

    def tick(self) -> None:
        now = time.monotonic()
        if not (self._behind or now < self._late_until) or self._at and now - self._at < SCAN_GAP \
                or self._thread and self._thread.is_alive():
            return
        self._behind, self._at = False, now
        self._thread = threading.Thread(target=self._quietly, name="callers", daemon=True)
        self._thread.start()

    def _quietly(self) -> None:
        try:
            self.scan()
        except Exception as exc:                   # 남의 파일이라 무엇이 들어 있을지 모른다
            if not self._closed:
                self.ok, self._behind = False, True
                log.warning("부른 세션 찾기 실패: %s", type(exc).__name__)
        self._at = time.monotonic()

    def of(self, conv: str) -> tuple[str, str] | None:
        """대화 -> (부른 세션, 실측 | 추정). 모르면 None."""
        return self._who.get(conv)

    # -- 읽기
    def scan(self) -> None:
        lost = 0
        for read in (self._read_runs, self._read_agy_logs, self._read_commands):
            try:
                lost += read()
            except OSError:
                lost += 1
        if lost and self.ok:
            log.warning("부른 세션을 찾을 기록 %d개를 열지 못했습니다", lost)
        self.ok = not lost
        self.link()

    @staticmethod
    def _tail(path: Path, key: str, st: os.stat_result, known: dict, parse: Any) -> tuple[list[tuple], tuple]:
        """지난번 자리부터 읽는다 -> (parse(줄) 이 준 행들, 읽은 자리)."""
        ino, pos = known.get(key, (0, 0))
        if ino != st.st_ino or pos > st.st_size:
            pos = 0
        rows: list[tuple] = []
        with open(path, "rb") as fh:
            fh.seek(pos)
            for raw in fh:
                if not raw.endswith(b"\n"):
                    break
                pos += len(raw)
                rows += parse(raw)
        return rows, (key, st.st_ino, pos)

    def _known(self) -> dict[str, tuple]:
        return {path: (ino, pos) for path, ino, pos in self.db.read("SELECT path, ino, pos FROM call_scans")}

    def _keep(self, rows: list[tuple], marks: list[tuple]) -> None:
        with self.db.write() as conn:
            conn.executemany("INSERT OR IGNORE INTO call_runs (uniq, at, sid, tool, pid) VALUES (?, ?, ?, ?, ?)", rows)
            conn.executemany("INSERT OR REPLACE INTO call_scans (path, ino, pos) VALUES (?, ?, ?)", marks)

    def _read_runs(self) -> int:
        """껍데기 기록. 형식이 어긋난 줄은 건너뛴다(그 호출은 추정이나 모름으로 남는다)."""
        if self.run_log is None:
            return 0
        try:
            st = self.run_log.lstat()
        except FileNotFoundError:
            return 0

        def parse(raw: bytes) -> list[tuple]:
            try:
                d = json.loads(raw)
                at, sid, pid, tool = d["at"], d["session"], d["pid"], d["tool"]
                if type(at) is int and type(pid) is int and 0 < at < 1 << 33 and 0 < pid < 1 << 31 and tool in (CODEX, AGY):
                    return [("run:%d:%d" % (at, pid), at, sid if SID_RE.match(sid) else "", tool, pid)]
            except (ValueError, KeyError, TypeError, RecursionError):
                pass
            return []

        if not stat.S_ISREG(st.st_mode):
            return 1
        known = self._known()
        if known.get("runs") != (st.st_ino, st.st_size):
            rows, mark = self._tail(self.run_log, "runs", st, known, parse)
            self._keep(rows, [mark])
        return 0

    def _read_agy_logs(self) -> int:
        """껍데기가 부른 agy 의 대화 번호. 로그 파일은 실행마다 하나이고 앞쪽에 프로세스 번호가 있다."""
        open_runs = self.db.read("SELECT uniq, at, pid FROM call_runs WHERE tool = ? AND pid IS NOT NULL AND conv IS NULL", (AGY,))
        if self.agy_logs is None or not open_runs:
            return 0
        files = []
        try:
            for n in os.listdir(self.agy_logs):    # glob 은 못 연 폴더를 빈 폴더로 여긴다
                try:
                    files.append((datetime.strptime(n, "cli-%Y%m%d_%H%M%S.log").timestamp(), self.agy_logs / n))
                except ValueError:
                    continue
        except FileNotFoundError:
            return 0
        except OSError:
            return 1
        found, lost = [], 0
        for uniq, at, pid in open_runs:
            near = [f for began, f in files if -2 <= began - at <= AGY_LOG_NEAR]
            missed = lost
            for f in near:
                try:
                    if not stat.S_ISREG(f.lstat().st_mode):
                        continue
                    with open(f, "rb") as fh:
                        text = fh.read(AGY_LOG_MAX)
                except OSError:
                    lost += 1
                    continue
                if re.search(rb"process with pid %d\b" % pid, text):
                    ids = set(re.findall(rb"(?:Created conversation |conversationID=\"?)([0-9a-f]{8}-[0-9a-f-]{27})", text))
                    if len(ids) == 1:
                        found.append((_sha(ids.pop().decode())[:32], uniq))
                        break
            else:
                if missed == lost and at < time.time() - 86400:
                    found.append(("", uniq))       # 대화를 열지 않은 실행이다(목록 보기 등) - 다시 찾지 않는다
        if found:
            with self.db.write() as conn:
                conn.executemany("UPDATE call_runs SET conv = ? WHERE uniq = ?", found)
        return lost

    def _patterns(self) -> tuple[dict[str, re.Pattern], re.Pattern]:
        """-> (도구 -> 부르는 명령, 그 줄에 반드시 있는 낱말). 명령 이름 표는 {"codex": ["그 도구를 부르는 다른 명령"]} 이다."""
        extra: Any = {}
        if self.words is not None and self.words.is_file() and not self.words.is_symlink():
            try:
                extra = json.loads(self.words.read_text(encoding="utf-8"))
            except (ValueError, RecursionError):   # 고치는 중일 수 있다. 빈 표로 여기면 지난 추정이 지워진다
                raise OSError("명령 이름 표의 형식이 올바르지 않습니다") from None
        rx, plain = {}, set(WORDS)
        for tool, base in WORDS.items():
            more = extra.get(tool) if isinstance(extra, dict) else None
            names = sorted({w for w in more if isinstance(w, str) and NAME_RE.match(w)}) if isinstance(more, list) else []
            rx[tool] = re.compile("|".join([base] + [r"(?<![\w-])%s(?![\w-])" % re.escape(w) for w in names]))
            plain.update(names)
        return rx, re.compile(b"|".join(re.escape(w.encode()) for w in sorted(plain)))

    def _read_commands(self) -> int:
        """Claude 대화 기록에서 그 도구를 부른 Bash 명령의 시각과 세션."""
        # 부른 명령은 첫 응답이 아니라 대화의 시작보다 앞에 있다
        since = self.db.read("SELECT MIN(MIN(l.at, COALESCE(s.started, l.at))) FROM call_log l"
                             " LEFT JOIN call_sessions s ON s.conv = l.conv WHERE l.kind IN (%s)" % ",".join("?" * len(TOOLS)), tuple(TOOLS))[0][0]
        if self.claude_dir is None or since is None:
            return 0
        rx, needle = self._patterns()
        sig = json.dumps(sorted([t, x] for t, p in rx.items() for x in p.pattern.split("|")))
        old = self.db.meta_get("callers_names") or "[]"
        if old != sig:                             # 찾을 이름이 바뀌었다 - 처음부터 다시 찾는다
            with self.db.write() as conn:
                # 이름이 늘기만 했으면 찾아 둔 것을 지우지 않는다. 그 사이 원본이 지워졌으면 다시 찾을 수 없다
                if any(x not in json.loads(sig) for x in json.loads(old)):
                    conn.execute("DELETE FROM call_runs WHERE pid IS NULL")
                conn.execute("DELETE FROM call_scans WHERE path != 'runs'")
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('callers_names', ?)", (sig,))

        def parse(raw: bytes) -> list[tuple]:
            if b'"tool_use"' not in raw or b'"Bash"' not in raw or not needle.search(raw):
                return []                          # 대부분의 줄은 여기서 끝난다
            rows = []
            try:
                d = json.loads(raw)
                at, sid = int(datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00")).timestamp()), d["sessionId"]
                if not SID_RE.match(sid):
                    return []
                for n, c in enumerate(d["message"]["content"]):
                    if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") == "Bash":
                        cmd = str(c["input"].get("command"))
                        rows += [("cmd:%s:%s" % (tool, _sha(str(c.get("id") or (sid, d["timestamp"], n)))), at, sid, tool, None)
                                 for tool, p in rx.items() if p.search(cmd)]
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                pass                               # 형식이 다른 줄 - 그 호출은 모름으로 남는다
            return rows

        lost, known = 0, self._known()
        rows: list[tuple] = []
        marks: list[tuple] = []

        def blocked(exc: OSError) -> None:
            nonlocal lost
            lost += not isinstance(exc, FileNotFoundError)

        for folder, _dirs, names in os.walk(self.claude_dir, onerror=blocked):
            for n in names:
                if self._closed:
                    return 0
                f = Path(folder, n)
                try:
                    if not n.endswith(".jsonl"):
                        continue
                    st, key = f.lstat(), hashlib.sha256(os.fsencode(f)).hexdigest()
                    if stat.S_ISREG(st.st_mode) and st.st_mtime >= since - CMD_NEAR and known.get(key) != (st.st_ino, st.st_size):
                        new, mark = self._tail(f, key, st, known, parse)
                        rows, marks = rows + new, [*marks, mark]
                except FileNotFoundError:
                    continue
                except OSError:
                    lost += 1
            if len(marks) >= 200:
                self._keep(rows, marks)
                rows, marks = [], []
        self._keep(rows, marks)
        return lost

    # -- 잇기
    def link(self) -> None:
        who: dict[str, tuple[str, str]] = {}
        convs = [(conv, TOOLS[kind], at) for conv, kind, client, at in self.db.read(
            "SELECT l.conv, l.kind, l.client, COALESCE(s.started, MIN(l.at)) FROM call_log l"
            " LEFT JOIN call_sessions s ON s.conv = l.conv WHERE l.conv != '' AND l.kind IN (%s) GROUP BY l.conv"
            % ",".join("?" * len(TOOLS)), tuple(TOOLS)) if CLI_RE.match(client)]
        runs = self.db.read("SELECT at, sid, tool, pid, conv FROM call_runs ORDER BY at")
        exact: dict[str, set[str]] = {}
        began = {conv: at for conv, _tool, at in convs}
        for at, sid, _tool, _pid, conv in runs:        # 시각 순서다
            if conv:
                # 껍데기 없이 연 대화를 이어 부른 것이면, 연 이를 모르므로 빈 세션도 넣어 모름으로 둔다
                exact.setdefault(conv, {sid} if at <= began.get(conv, at) else {sid, ""}).add(sid)
        for tool in (CODEX, AGY):
            shim = [(at, sid) for at, sid, t, pid, _c in runs if t == tool and pid is not None]
            asked = [(at, sid) for at, sid, t, pid, _c in runs if t == tool and pid is None]
            begun = sorted(at for _c, t, at in convs if t == tool)

            def between(rows: list, a: float, b: float) -> list:
                return rows[bisect_left(rows, (a,)):bisect_right(rows, (b, "\uffff"))]

            for conv, t, at in convs:
                if t != tool:
                    continue
                # 빈 세션은 Claude 밖(터미널 등)에서 부른 것이다. 누구인지는 몰라도 후보 하나로 친다
                sids, grade = exact.get(conv), "실측"
                if sids is None:
                    # 명령의 시각은 1초쯤 늦게 적히기도 한다. 껍데기는 도구보다 늘 먼저 적는다
                    sids = {sid for _at, sid in between(asked, at - CMD_NEAR, at + 1) + between(shim, at - CMD_NEAR, at)}
                    grade, near = "추정", between(shim, at - RUN_NEAR, at) if tool == CODEX else []
                    if near and len(sids) == 1:
                        a, b = near[0][0], near[-1][0] + RUN_NEAR
                        group = between(shim, a, b)
                        # 그 사이에 다른 세션의 호출이 없고 대화가 그때까지의 껍데기 기록보다 많은 적이 없을 때만 실측이다. 껍데기를 거치지
                        # 않은 호출이 섞여 대화가 더 많으면 어느 것이 그 기록의 것인지 모른다
                        opened = begun[bisect_left(begun, a):bisect_right(begun, b)]
                        # 못 연 기록이 있으면 다른 후보를 놓쳤을 수 있다
                        if self.ok and {sid for _at, sid in between(asked, a - 1, b) + group} == sids \
                                and all(n < bisect_right(group, (t0, "\uffff")) for n, t0 in enumerate(opened)):
                            grade = "실측"
                if len(sids) == 1 and "" not in sids:
                    who[conv] = (next(iter(sids)), grade)
        if who != self._who:
            self._who = who
            self.rev += 1
