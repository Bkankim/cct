"""작업 폴더(cwd) -> 사람이 알아보는 프로젝트 이름.

대화 기록에는 폴더 경로만 있다. 끝 이름만 쓰면 하위 폴더가 다른 줄로 갈라지고, 이름이 같은 다른 리포가
한 줄로 합쳐진다. 그래서 묶음 키는 경로(또는 봇 id)로 만들고, 표시 이름은 읽을 때마다 새로 붙인다 -
봇이나 작업 이름이 바뀌면 과거분도 새 이름으로 보인다.

Orca(여러 에이전트를 돌리는 IDE)가 있으면 그 파일을 읽기만 해서 봇 이름, 작업 이름, 워커를 띄운 세션을 잇는다.
없거나 형식이 다르면 조용히 건너뛰고 경로만으로 이름을 만든다. 읽은 이름은 대시보드 DB 에 남긴다 -
봇이나 작업공간이 지워지면 Orca 쪽 이름도 사라지기 때문이다. 대화 본문은 읽지도 남기지도 않는다.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from bisect import bisect_left
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger("cct-dash.projects")

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
UUID_RE = re.compile("^" + UUID + "$")
# Claude Code 의 세션별 임시 폴더: /tmp/claude-<uid>/<프로젝트>/<세션ID>/... - 띄운 세션이 경로에 있다
SCRATCH_RE = re.compile(r"/claude-\d+/[^/]+/(" + UUID + r")(?:/|$)")
TEMP_RE = re.compile(r"^(?:/private)?(?:/tmp|/var/folders|/var/tmp)(?:/|$)")
# Orca 워커의 첫 지시문에 있는 코디네이터 세션 id(파견 기록이 지워진 워커를 잇는 길)
COORDINATOR_RE = re.compile(r"coordinator's Orca session ID is: orca_session_id:(" + UUID + ")")
MAX_DEPTH = 8                    # 부모 세션을 거슬러 올라가는 한도(순환 방지 겸)
NAME_MAX = 80
HEADLESS = "헤드리스"
GONE = " (지워짐)"
TEMP_LABEL = "임시 폴더"
NO_FOLDER = "폴더 기록 없음"
NO_LOG = "대화 기록 없음"
GRADES = ("실측", "추정", "모름")        # 출처표의 근거 등급
GRADE_UNKNOWN = GRADES[2]
SOURCE_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
REQUEST_RE = re.compile(r"^[rn]:[A-Za-z0-9_-]{1,80}$")


def clean_name(raw: Any) -> str | None:
    """바깥 파일에서 읽은 이름. 줄바꿈과 제어 문자를 없애고 길이를 묶는다."""
    if not isinstance(raw, str):
        return None
    name = "".join(c if c.isprintable() else " " for c in raw)
    return " ".join(name.split())[:NAME_MAX] or None


def _source_row(line: str) -> tuple | None:
    """출처표 한 줄 -> (uniq, source, name, grade, bot, bot_grade). 형식이 어긋나면 None."""
    try:
        d = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(d, dict):
        return None
    uniq, source, name, grade = d.get("key"), d.get("source"), clean_name(d.get("source_name")), d.get("grade")
    if not (isinstance(uniq, str) and REQUEST_RE.match(uniq) and isinstance(source, str) and SOURCE_RE.match(source)
            and name and grade in GRADES):
        return None
    bot = clean_name(d.get("bot"))
    bot_grade = d.get("bot_grade") if d.get("bot_grade") in GRADES else GRADE_UNKNOWN
    return uniq, source, name, grade, bot, bot_grade if bot else None


class Place(dict):
    """한 폴더의 뜻: kind(bot|workspace|repo|dir|temp|none), key(묶음 키), label(표시), task, hint(겹칠 때 덧붙임)."""


class Projects:
    """DashDB 의 표(bots, places, session_links)를 읽고 채우며 이름을 푼다."""

    def __init__(self, db: Any, home: str | Path | None = None, orca_dir: str | Path | None = None,
                 sessions_file: str | Path | None = None, sources_dir: str | Path | None = None):
        self.db = db
        self.sources_dir = Path(sources_dir).expanduser() if sources_dir else None
        self.home = str(Path(home).expanduser() if home else Path.home()).rstrip("/")
        self.orca = Path(orca_dir).expanduser().absolute() if orca_dir else None
        if self.orca is not None and ".." in self.orca.parts:
            self.orca = self.orca.resolve()        # 세션 cwd 와 비교할 경로 - 글자로만 지우면 링크를 잘못 푼다
        self.bots_root = str(self.orca / "bots") if self.orca else self.home + "/.orca/bots"
        self.sessions_file = Path(sessions_file).expanduser() if sessions_file else None
        self._lock = threading.RLock()
        self._history_sig: tuple | None = None
        self._starts: tuple[tuple | None, dict[str, str]] = (None, {})
        self._git: dict[str, tuple[str, str] | None] = {}
        self.rev = 0                   # 이름을 다시 읽을 때마다 오른다 - 만들어 둔 응답이 옛 이름인지 이 번호로 본다
        self.reload()

    # -- 저장된 이름
    def reload(self) -> None:
        """DB 에 남긴 이름을 메모리로. 이름이 바뀔 수 있는 값이라 캐시도 함께 비운다."""
        bots: dict[str, list[tuple[str, str, int]]] = {}
        for bid, folder, name, seen in self.db.project_bots():
            bots.setdefault(folder, []).append((bid, name, int(seen or 0)))
        for rows in bots.values():
            rows.sort(key=lambda r: r[2])
        with self._lock:
            self._bots = bots
            self._places = {path: (repo, name) for path, repo, name in self.db.project_places()}
            self._links = self.db.session_parents()
            self._cache: dict[tuple, Any] = {}
            # 봇 폴더와 봇 이름의 주인이 바뀐 시각들. 두 시각 사이에 바뀐 적이 없으면 어느 폴더든 뜻이 같다(era)
            named: dict[str, list[tuple[int, str, str]]] = {}
            for folder, rows in bots.items():
                for bid, name, seen in rows:
                    named.setdefault(name, []).append((seen, bid, folder))
            self._named = {name: sorted(rows) for name, rows in named.items()}      # 지운 봇의 이름을 새 봇이 이어 쓰기도 한다
            self._turns = sorted({r[2] for rows in bots.values() for r in rows[:-1]}
                                 | {r[0] for rows in self._named.values() for r in rows[:-1]})
            self.rev += 1

    def refresh(self) -> None:
        """Orca 파일과 출처표를 다시 읽어 DB 에 남긴다. 스캔 스레드에서 부른다."""
        readers = [self._read_sources]
        if self.orca is not None and self.orca.is_dir():
            readers += [self._read_bots, self._read_worktrees, self._read_dispatches]
        for read in readers:
            try:
                read()
            except Exception as exc:           # 남의 파일이라 무엇이 들어 있을지 모른다 - 나머지는 계속 읽는다
                log.warning("바깥 자료 읽기 실패(%s): %s", read.__name__.removeprefix("_read_"), type(exc).__name__)
        with self._lock:
            self._git = {k: v for k, v in self._git.items() if v}     # 못 찾은 폴더는 다시 본다
        self.reload()

    def _read_sources(self) -> None:
        """대화 기록에 없는 요청의 출처표 <폴더>/<이름>/attribution.jsonl. 바뀐 파일만 다시 읽고, 폴더는 고치지 않는다.

        한 줄에 요청 하나: key(= proxy_requests.uniq), source, source_name, grade, bot, bot_grade. 다른 칸은 보지 않는다.
        파일이 없어져도 읽어 둔 것은 남는다.
        """
        if self.sources_dir is None:
            return
        for f in sorted(self.sources_dir.glob("*/attribution.jsonl")):
            st = f.stat()
            sig, name = "%d:%d" % (st.st_mtime_ns, st.st_size), f.parent.name
            if self.db.meta_get("request_sources:" + name) == sig:
                continue
            rows, bad = [], 0
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    row = _source_row(line)
                    if row:
                        rows.append(row)
                    else:
                        bad += 1
            self.db.request_sources_put(name, rows, ("request_sources:" + name, sig))
            log.info("출처표 %s: %d줄 적재, %d줄 버림", name, len(rows), bad)

    def _read_bots(self) -> None:
        rows, now = [], int(time.time())
        try:
            files = sorted(Path(self.bots_root).glob("*/bot.json"))
        except OSError:
            return
        for f in files:
            try:
                obj = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            bid = obj.get("id") if isinstance(obj, dict) else None
            name = clean_name(obj.get("name")) if isinstance(obj, dict) else None
            if isinstance(bid, str) and UUID_RE.match(bid) and name:
                rows.append((bid, f.parent.name, name, now))
        self.db.project_bots_put(rows)

    def _read_worktrees(self) -> None:
        """작업공간 경로 -> 작업 이름. 지워진 작업공간의 이름도 이 이력에는 남아 있다."""
        f = self.orca / "orca-usage-worktree-history.json"    # type: ignore[operator]
        try:
            st = f.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if sig == self._history_sig:
                return
            items = json.loads(f.read_text(encoding="utf-8")).get("worktrees")
        except (OSError, ValueError, AttributeError):
            return
        rows = []
        for it in items if isinstance(items, list) else []:
            if not (isinstance(it, list) and len(it) >= 2 and isinstance(it[0], str)):
                continue
            path, name = it[0].split("::")[-1].rstrip("/"), clean_name(it[1])
            if path.startswith("/") and name:
                rows.append((path, None, name))
        self.db.project_places_put(rows)
        self._history_sig = sig

    def _read_dispatches(self) -> None:
        """워커 세션 -> 띄운 세션. Orca 세션 id 를 Claude 세션 id 로 바꿔 잇는다."""
        chains: list[tuple[str, str | None]] = []
        pairs: list[tuple[str, str]] = []
        try:
            for name, sql, out in (
                    ("agent-session-domain.db",
                     "SELECT session_id, json_extract(record_json, '$.providerHandleChain')"
                     " FROM agent_session_records WHERE json_valid(record_json)", chains),
                    ("orchestration.db",
                     "SELECT assignee_orca_session_id, creator_orca_session_id FROM dispatch_contexts"
                     " WHERE assignee_orca_session_id IS NOT NULL AND creator_orca_session_id IS NOT NULL"
                     " AND assignee_orca_session_id != creator_orca_session_id ORDER BY created_at", pairs)):
                path = self.orca / name                       # type: ignore[operator]
                if not path.is_file():
                    return
                conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
                try:
                    out.extend(conn.execute(sql).fetchall())
                finally:
                    conn.close()
        except sqlite3.Error:
            return                                             # 다른 판의 Orca - 이름은 경로로만 만든다
        natives: dict[str, list[str]] = {}
        for oid, chain in chains:
            try:
                links = json.loads(chain) if chain else []
            except (TypeError, ValueError, RecursionError):
                continue
            for link in links if isinstance(links, list) else []:
                handle = link.get("handle") if isinstance(link, dict) else None
                # 도구마다 칸 이름이 다르다: Claude, codex, Antigravity
                sid = next((handle[k] for k in ("sessionId", "threadId", "nativeId") if handle.get(k)), None) \
                    if isinstance(handle, dict) else None
                if isinstance(sid, str) and UUID_RE.match(sid):
                    natives.setdefault(oid, []).append(sid)
        rows = []
        for child, parent in pairs:
            if natives.get(parent):
                rows += [(sid, natives[parent][-1], "orca") for sid in natives.get(child, [])]
        # 지시문에서만 찾은 코디네이터(orca:<id>)를 Claude 세션 id 로 바꾼다
        for sid, parent in self.db.session_parents().items():
            if parent.startswith("orca:") and natives.get(parent[5:]):
                rows.append((sid, natives[parent[5:]][-1], "orca"))
        self.db.session_links_put(rows)

    # -- 세션이 시작한 폴더
    def starts(self) -> dict[str, str]:
        """세션 훅 기록의 첫 폴더. 봇이 도중에 다른 폴더로 옮겨도(cd) 그 봇의 비용으로 센다."""
        if self.sessions_file is None:
            return {}
        try:
            st = self.sessions_file.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        with self._lock:
            if self._starts[0] == sig:
                return self._starts[1]
            out: dict[str, str] = {}
            try:
                with open(self.sessions_file, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        try:
                            obj = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(obj, dict):
                            continue
                        sid, cwd = obj.get("session_id"), obj.get("cwd")
                        if isinstance(sid, str) and isinstance(cwd, str) and cwd.startswith("/"):
                            out.setdefault(sid, cwd)
            except OSError:
                return {}
            self._starts = (sig, out)
            return out

    def start_of(self, session: str) -> str | None:
        """세션이 시작한 폴더. 훅 기록에 폴더가 없으면(옛 훅, cct 밖 실행) 첫 메시지의 폴더."""
        return self.starts().get(session) or self.db.session_first_cwds([session]).get(session, (None,))[0]

    def era(self, at: int | None) -> int:
        """시각이 속한 구간 번호. 번호가 같은 두 시각은 같은 이름으로 풀린다(_bot 의 고르기와 같은 경계)."""
        return len(self._turns) if at is None else bisect_left(self._turns, at)

    def turns(self, a: int, b: int) -> list[int]:
        """a 와 b 사이에서 끝난 구간들의 마지막 시각(b 가 든 구간은 빼고)."""
        return self._turns[self.era(a):self.era(b)]

    # -- 폴더 하나의 뜻
    def _bot(self, folder: str, at: int | None) -> Place:
        rows = self._bots.get(folder) or []
        # 봇 폴더 전체가 없으면(다른 기기, Orca 제거) 지워졌는지 알 수 없다
        alive = os.path.isdir(os.path.join(self.bots_root, folder)) or not os.path.isdir(self.bots_root)
        if not rows:
            return Place(kind="bot", key="bot:" + folder, label=folder + ("" if alive else GONE), hint=folder)
        # 같은 폴더를 다른 봇이 이어 썼으면 그 시각에 살아 있던 봇(마지막으로 본 시각이 처음으로 at 이후인 것)
        pick = next((r for r in rows if at is not None and r[2] >= at), rows[-1])
        gone = pick is not rows[-1] or not alive
        return Place(kind="bot", key="bot:" + pick[0], label=pick[1] + (GONE if gone else ""), hint=folder)

    def _git_root(self, cwd: str) -> tuple[str, str] | None:
        """(루트 폴더, 리포 이름). 지워진 폴더는 전에 찾아 DB 에 남긴 루트로 푼다."""
        if cwd in self._git:
            return self._git[cwd]
        found = None
        path = cwd
        while path.strip("/") and path != self.home and not self.home.startswith(path + "/"):
            known = self._places.get(path)
            if known and known[0]:
                found = (path, known[0])
                break
            dot = os.path.join(path, ".git")
            if os.path.isdir(dot):
                found = (path, os.path.basename(path))
            elif os.path.isfile(dot):
                found = (path, os.path.basename(path))
                try:
                    with open(dot, encoding="utf-8", errors="replace") as fh:
                        line = fh.readline(4096).strip()
                except OSError:
                    line = ""
                main, sep, _rest = line.removeprefix("gitdir:").strip().partition("/.git/worktrees/")
                if sep and main.startswith("/"):
                    found = (path, os.path.basename(main))     # 곁가지 작업 폴더(git worktree)의 본 리포
            if found:
                self.db.project_places_put([(found[0], found[1], None)])
                break
            path = os.path.dirname(path)
        self._git[cwd] = found
        return found

    def place(self, cwd: str | None, at: int | None = None) -> Place:
        if not cwd or not cwd.startswith("/"):
            return Place(kind="none", key="none:", label=NO_FOLDER)
        cwd = os.path.normpath(cwd)
        if cwd.startswith(self.bots_root + "/"):
            return self._bot(cwd[len(self.bots_root) + 1:].split("/")[0], at)
        spaces = self.home + "/orca/workspaces/"
        if cwd.startswith(spaces):
            parts = cwd[len(spaces):].split("/")
            if len(parts) >= 2:
                repo, name = parts[:2]
                root = spaces + repo + "/" + name
                task = (self._places.get(root) or (None, None))[1]
                return Place(kind="workspace", key="dir:" + root, label=repo + " / " + name,
                             task=task if task != name else None, hint=self._short(os.path.dirname(root)))
        inside = cwd == self.home or cwd.startswith(self.home + "/")
        if (TEMP_RE.match(cwd) and not inside) or cwd.startswith(self.home + "/.orca/chat-scratch/"):
            return Place(kind="temp", key="temp:", label=TEMP_LABEL)
        root = self._git_root(cwd)
        if root:
            path, repo = root
            base = os.path.basename(path)
            task = (self._places.get(path) or (None, None))[1]
            return Place(kind="repo", key="dir:" + path, label=repo if repo == base else repo + " / " + base,
                         task=task if task not in (base, repo) else None, hint=self._short(os.path.dirname(path)))
        return Place(kind="dir", key="dir:" + cwd, label="/".join(self._short(cwd).split("/")[-2:]),
                     hint=self._short(os.path.dirname(cwd)))

    def _short(self, path: str) -> str:
        if path == self.home:
            return "~"
        return "~" + path[len(self.home):] if path.startswith(self.home + "/") else path

    # -- 세션 하나의 뜻
    def parent_of(self, session: str | None, cwd: str | None = None) -> str | None:
        parent = self._links.get(session or "")
        if parent and not parent.startswith("orca:"):
            return parent
        m = SCRATCH_RE.search(cwd or "")
        return m.group(1) if m and m.group(1) != session else None

    def _ancestors(self, parent: str | None) -> Iterable[str]:
        seen: set[str] = set()
        while parent and parent not in seen and len(seen) < MAX_DEPTH:
            seen.add(parent)
            yield parent
            parent = self.parent_of(parent, self.start_of(parent))

    def resolve(self, session: str | None, cwd: str | None = None, at: int | None = None,
                folder: str | None = None, start: str | None = None, parent: str | None = None) -> Place:
        """메시지 1건의 프로젝트.

        봇과 작업공간에서 시작한 세션은 도중에 폴더를 옮겨도 그 봇과 작업공간 몫이다. 그 밖(홈에서 연 세션 등)은
        메시지마다의 폴더로 나눈다. 임시 폴더면 띄운 세션을 찾아 그 이름에 "헤드리스"를 붙인다.
        via 는 띄운 봇이다(자기가 봇이면 없음). folder 는 옛 기록의 폴더 끝 이름(경로를 모를 때만 쓴다).
        """
        start = self.starts().get(session or "") or start or cwd
        key = (session, cwd, folder, start, parent, self.era(at))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                return hit
            out = self._resolve(session, cwd, at, folder, start, parent)
            self._cache[key] = out
            return out

    def _own(self, cwd: str | None, at: int | None, folder: str | None, start: str | None) -> Place:
        """부른 세션을 따지기 전의 자기 자리."""
        own = self.place(start, at)
        if own["kind"] not in ("bot", "workspace"):
            own = self.place(cwd or start, at)
        # 경로를 모르는 옛 행은 시작 폴더가 아니라 그때 적힌 폴더 이름을 따른다
        if folder and not cwd and own["kind"] not in ("bot", "workspace") \
                and (start == self.home or os.path.basename(start or "") != folder):
            own = Place(kind="dir", key="name:" + folder, label=folder)
        return own

    def work(self, session: str | None, cwd: str | None = None, at: int | None = None, folder: str | None = None,
             start: str | None = None, parent: str | None = None) -> tuple[Place | None, Place | None, Place, bool]:
        """메시지 1건을 맡은 작업: (작업공간이나 봇, 띄운 봇, 자기 자리, 자기나 부른 세션의 폴더를 하나라도 아는가).

        자기 자리가 작업공간도 봇도 아니면 부른 세션을 거슬러 처음 만난 작업공간이나 봇이다. 끝까지 없으면 None.
        """
        start = self.starts().get(session or "") or start or cwd
        key = ("work", session, cwd, folder, start, parent, self.era(at))
        with self._lock:
            hit = self._cache.get(key)
            if hit is None:
                own = self._own(cwd, at, folder, start)
                line = own if own["kind"] in ("bot", "workspace") else None
                bot, known = own if own["kind"] == "bot" else None, own["kind"] not in ("temp", "none")
                for sid in () if bot else self._ancestors(parent or self.parent_of(session, start)):
                    up = self.place(self.start_of(sid), at)
                    known = known or up["kind"] not in ("temp", "none")
                    if up["kind"] in ("bot", "workspace"):
                        line = line or up
                        if up["kind"] == "bot":
                            bot = up
                            break
                hit = self._cache[key] = (line, bot, own, known)
            return hit

    def bot_named(self, name: str, at: int | None = None) -> Place:
        """출처표에는 봇의 이름만 있다. 그 이름의 봇(여럿이면 at 에 살아 있던 봇), 없으면 이름만으로 만든 자리."""
        with self._lock:
            rows = self._named.get(name)
            if not rows:
                return Place(kind="bot", key="named:" + name, label=name)
            seen, _bid, folder = next((r for r in rows if at is not None and r[0] >= at), rows[-1])
            return self._bot(folder, seen)

    def _resolve(self, session: str | None, cwd: str | None, at: int | None, folder: str | None,
                 start: str | None, parent: str | None) -> Place:
        own = self._own(cwd, at, folder, start)
        out = Place(own, via=None)
        if own["kind"] == "bot":
            return out
        lost = own["kind"] in ("temp", "none")
        for sid in self._ancestors(parent or self.parent_of(session, start)):
            up = self.place(self.start_of(sid), at)
            if lost and up["kind"] not in ("temp", "none"):
                out = Place(up, key=up["key"] + "|headless", label=up["label"] + ", " + HEADLESS, via=None)
                lost = False
                if up["kind"] == "bot":
                    return out
            if up["kind"] == "bot":
                out["via"] = up["label"]
                break
        return out


def distinct_labels(rows: list[dict]) -> None:
    """키는 다른데 표시 이름이 같은 줄에 갈리는 상위 폴더 이름 하나(봇은 폴더 이름)를 붙인다. rows 를 그 자리에서 고친다.

    표시 이름은 응답에 나가므로 경로는 붙이지 않는다. 폴더 이름 하나로 갈리지 않으면 번호를 더한다.
    """
    same: dict[str, dict[str, list[str]]] = {}
    for r in rows:
        same.setdefault(r["project"], {})[r["key"]] = [x for x in (r.get("hint") or "").split("/") if x][::-1]
    names: dict[tuple[str, str], str] = {}
    for label, hints in same.items():
        if len(hints) < 2:
            continue
        # 끝에서 가까운 자리부터, 가장 많이 갈리는 자리의 폴더 이름
        columns = [[h[n] if n < len(h) else "" for h in hints.values()] for n in range(max(map(len, hints.values())))]
        best = max(columns, key=lambda c: len(set(c)), default=[""] * len(hints))
        for n, (key, folder) in enumerate(zip(hints, best), 1):
            mark = " ".join(filter(None, (folder, "#%d" % n if not folder or best.count(folder) > 1 else "")))
            names[label, key] = "%s (%s)" % (label, mark)
    for r in rows:
        r["project"] = names.get((r["project"], r["key"]), r["project"])
