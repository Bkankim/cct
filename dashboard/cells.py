"""계정별 사용량을 15분 칸으로 접어 두는 메모리 저장소.

계정 상세와 카드 막대는 같은 합계를 창(5h, 7d), 기간, 이번 달마다 다시 센다. 요청마다 수만 행을 다시 읽는 대신
칸마다 한 번 접어 두고 칸끼리 더한다.

지키는 것:
- 진실은 DB 하나다. 칸은 언제든 버리고 다시 만들 수 있는 사본이고 디스크에 남기지 않는다.
- 쓰기가 어느 칸을 바꿨는지는 DB 트리거(server.py DashDB)가 같은 트랜잭션에서 적는다. 읽는 쪽은 그 칸만 버리고
  DB 에서 다시 읽는다. 늦게 온 기록, 출력이 커진 기록, 단가 재계산을 따로 다루지 않는다.
- 칸의 끝에 걸친 구간은 칸 안의 원본 행으로 센다. 경계를 15분으로 반올림하지 않으므로 합계는 행을 다 센 것과 같다.
"""

from __future__ import annotations

import math
import threading
import time
from array import array
from bisect import bisect_left
from contextlib import contextmanager
from typing import Any, Callable, Iterable, Iterator

CELL = 900                 # 한 칸(초). 상세 화면 막대 한 칸과 같다
BLOCK = 24 * CELL          # 칸 24개(6시간)를 더해 둔 묶음 - 긴 구간을 칸마다 더하지 않게
DAY = 86400
ROW = 7                    # 메시지 한 행: at, 키 번호, 입력, 출력, 캐시 쓰기, 캐시 읽기, 비용
OBS = 5                    # 사용률 관측 한 행: 관측 시각, u5, r5, u7, r7 (없으면 NaN)
END = 3                    # 끝난 요청 한 행: at, 출처 번호, 가중치
NAN = float("nan")


class Key(tuple):
    """메시지를 묶는 원본 값: (세션, 폴더 끝 이름, 출처, SSH 출처, 모델, 기록 시작 전, 프록시 경유, 폴더 경로, 호출).

    호출: 대화 기록이 없는 요청이면 (부른 세션, 부모 세션, 출처표의 출처, 이름, 등급, 봇, 봇 등급), 있으면 None.
    화면 이름(기기 별칭, 서비스, 프로젝트, 봇)은 넣지 않는다 - 별칭이 바뀌어도 칸은 그대로 쓰고 이름만 새로 푼다.
    """
    __slots__ = ()
    session = property(lambda s: s[0])
    project = property(lambda s: s[1])
    origin = property(lambda s: s[2])
    via = property(lambda s: s[3])
    model = property(lambda s: s[4])
    pre = property(lambda s: s[5])
    proxied = property(lambda s: s[6])
    cwd = property(lambda s: s[7])
    call = property(lambda s: s[8])


class Cell:
    """라벨 하나의 15분."""
    __slots__ = ("rows", "agg", "obs", "ends", "ends_by", "_peaks")

    def __init__(self) -> None:
        self.rows = array("d")
        self.agg: dict[int, list] = {}         # 키 번호 -> [건수, 입력, 출력, 캐시 쓰기, 캐시 읽기, 비용, 처음, 끝]
        self.obs = array("d")
        self.ends = array("d")
        self.ends_by: dict[int, float] = {}    # 출처 번호 -> 가중치 합
        self._peaks: dict[int, list] = {}

    def add(self, at: int, key: int, i: int, o: int, cc: int, cr: int, cost: float) -> None:
        self.rows.extend((at, key, i, o, cc, cr, cost))
        a = self.agg.get(key)
        if a is None:
            self.agg[key] = [1, i, o, cc, cr, cost, at, at]
            return
        a[0] += 1
        a[1] += i
        a[2] += o
        a[3] += cc
        a[4] += cr
        a[5] += cost
        a[7] = at

    def end(self, at: int, origin: int, weight: float) -> None:
        self.ends.extend((at, origin, weight))
        self.ends_by[origin] = self.ends_by.get(origin, 0.0) + weight

    def peaks(self, col: int) -> list[tuple[float, float, int]]:
        """사용률 관측 중 배분에 쓰이는 것만: 초기화 시각마다 그때까지의 최고값을 넘은 점(관측 시각순).

        같거나 낮은 관측은 배분(fold_windows)이 원래 버린다. 칸마다 한 번 걸러 두면 결과가 같다.
        """
        hit = self._peaks.get(col)
        if hit is None:
            seen: dict[int, float] = {}
            hit = []
            obs = self.obs
            for h, u, r in sorted(zip(obs[0::OBS], obs[col::OBS], obs[col + 1::OBS])):
                if u == u and r == r and u > seen.get(int(r), -1.0):
                    seen[int(r)] = u
                    hit.append((h, u, int(r)))
            self._peaks[col] = hit
        return hit


def merge(dst: dict[int, list], src: dict[int, list]) -> None:
    for k, a in src.items():
        d = dst.get(k)
        if d is None:
            dst[k] = a[:]
            continue
        d[0] += a[0]
        d[1] += a[1]
        d[2] += a[2]
        d[3] += a[3]
        d[4] += a[4]
        d[5] += a[5]
        if a[6] < d[6]:
            d[6] = a[6]
        if a[7] > d[7]:
            d[7] = a[7]


def add_rows(dst: dict[int, list], rows: array, a: int, b: int) -> None:
    """원본 행 중 a <= at < b 를 dst 에 더한다."""
    ats = rows[0::ROW]
    for n in range(bisect_left(ats, a) * ROW, bisect_left(ats, b) * ROW, ROW):
        at, key, i, o, cc, cr, cost = rows[n:n + ROW]
        merge(dst, {int(key): [1, int(i), int(o), int(cc), int(cr), cost, int(at), int(at)]})


class Usage:
    """라벨 하나를 읽는 창구. Cells.view() 안에서만 쓴다(그 사이 칸이 바뀌지 않는다)."""

    def __init__(self, store: "Cells", label: str):
        self.store, self.label = store, label
        self.keys = store.keys

    def _cell(self, t: int) -> Cell | None:
        got = self.store.cells.get(t)
        return got.get(self.label) if got else None

    def _block(self, t: int) -> dict[int, list]:
        got = self.store.blocks.setdefault(t, {})
        agg = got.get(self.label)
        if agg is None:
            agg = {}
            for c in range(t, t + BLOCK, CELL):
                cell = self._cell(c)
                if cell:
                    merge(agg, cell.agg)
            got[self.label] = agg
        return agg

    def span(self, a: int, b: int) -> dict[int, list]:
        """a <= at < b 의 합계(키 번호 -> Cell.agg 와 같은 칸)."""
        out: dict[int, list] = {}
        t = a - a % CELL
        while t < b:
            if t >= a and t % BLOCK == 0 and t + BLOCK <= b:
                merge(out, self._block(t))
                t += BLOCK
                continue
            cell = self._cell(t)
            if cell:
                if t >= a and t + CELL <= b:
                    merge(out, cell.agg)
                else:
                    add_rows(out, cell.rows, a, b)
            t += CELL
        return out

    def slots(self, a: int, b: int) -> Iterable[tuple[int, dict[int, list]]]:
        """칸마다 (칸 시작, 합계). 빈 칸은 건너뛴다."""
        for t in range(a - a % CELL, b, CELL):
            cell = self._cell(t)
            if not cell or not cell.agg:
                continue
            if t >= a and t + CELL <= b:
                yield t, cell.agg
            else:
                part: dict[int, list] = {}
                add_rows(part, cell.rows, a, b)
                if part:
                    yield t, part

    def messages(self, k: int, a: int, b: int) -> Iterable[list]:
        """키 k 의 a <= at < b 인 메시지 하나씩(Cell.agg 와 같은 칸)."""
        for t in range(a - a % CELL, b, CELL):
            cell = self._cell(t)
            if cell and k in cell.agg:
                for n in range(0, len(cell.rows), ROW):
                    at, key, i, o, cc, cr, cost = cell.rows[n:n + ROW]
                    if key == k and a <= at < b:
                        yield [1, int(i), int(o), int(cc), int(cr), cost, int(at), int(at)]

    def tokens(self, a: int, b: int) -> list[tuple[int, int, int]]:
        """a <= at < b 의 메시지마다 (시각, 키 번호, 토큰 합). 짧은 구간에만 쓴다."""
        out = []
        for t in range(a - a % CELL, b, CELL):
            cell = self._cell(t)
            if cell:
                r = cell.rows
                for n in range(0, len(r), ROW):
                    if a <= r[n] < b:
                        out.append((int(r[n]), int(r[n + 1]), int(sum(r[n + 2:n + 6]))))
        return out

    def peaks(self, a: int, b: int, kind: str) -> list[tuple[float, float, int]]:
        """at 이 a 이상 b 미만인 요청의 사용률 관측(관측 시각순). a 가 칸 중간이면 그 칸은 앞쪽을 빼고 다시 고른다.
        b 는 칸 끝으로 올린다 - 부르는 쪽은 늘 지금보다 뒤를 준다."""
        col = 1 if kind == "5h" else 3
        out: list[tuple[float, float, int]] = []
        for t in range(a - a % CELL, b, CELL):
            cell = self._cell(t)
            if not cell or not cell.obs:
                continue
            out += self.store.peaks_from(self.label, t, a, col) if t < a else cell.peaks(col)
        out.sort(key=lambda x: x[0])
        return out

    def picker(self, floor: int) -> Callable[[float, float], dict[int, float]]:
        """(lo, hi] 에 끝난 요청의 출처별 가중치 합을 돌려주는 함수. floor 전에 끝난 요청은 세지 않는다."""
        def pick(lo: float, hi: float) -> dict[int, float]:
            a, b = max(math.floor(lo) + 1, floor), math.floor(hi) + 1       # at 은 정수라 (lo, hi] = [a, b)
            out: dict[int, float] = {}
            for t in range(a - a % CELL, b, CELL):
                cell = self._cell(t)
                if not cell or not cell.ends:
                    continue
                if t >= a and t + CELL <= b:
                    for name, w in cell.ends_by.items():
                        out[name] = out.get(name, 0.0) + w
                    continue
                e = cell.ends
                ats = e[0::END]
                for n in range(bisect_left(ats, a) * END, bisect_left(ats, b) * END, END):
                    name = int(e[n + 1])
                    out[name] = out.get(name, 0.0) + e[n + 2]
            return out
        return pick


class Cells:
    """칸 저장소. 모든 읽기는 view() 안에서 한다.

    db: read(sql, args) 와 take_dirty(seen) 을 가진 저장소(DashDB)
    marks: () -> (판 번호, marks, origins, host_ids) - 세션 귀속 기록(파일이 바뀌면 판 번호가 오른다)
    """

    def __init__(self, db: Any, marks: Callable[[], tuple], label_at: Callable, origin_at: Callable,
                 cost: Callable, weight: Callable, is_service: Callable[[str], Any]):
        self.db, self._marks_of = db, marks
        self._label_at, self._origin_at = label_at, origin_at
        self._cost, self._weight, self._is_service = cost, weight, is_service
        self.lock = threading.RLock()
        self.rev = 0                       # 내용이 바뀔 때마다 오른다 - 만들어 둔 응답이 지금 값인지 이 번호로 본다
        self.dates_rev = 0                 # 날짜별 합계(daily)가 바뀔 때마다 오른다
        self._daily: dict[str, list[tuple]] = {}
        self._daily_floor: str | None = None
        self._stale_dates: set[str] = set()
        self.loads = 0                     # DB 에서 다시 읽은 칸 수(시험과 진단용)
        self._seen = -1
        self._marks: tuple = (None, {}, {}, set())
        self.tracking_since: int | None = None
        self._first_cwd: dict[str, tuple[str, int] | None] = {}      # 세션 -> (첫 폴더, 그 시각)
        self.names_rev = 0                 # 세션 기록, 첫 폴더, 키 번호가 바뀔 때마다 오른다 - 풀어 둔 이름이 지금 것인지 본다
        self._reset()

    def _reset(self) -> None:
        self.cells: dict[int, dict[str, Cell]] = {}
        self.blocks: dict[int, dict[str, dict]] = {}
        self.floor: int | None = None      # 이 시각부터 끝까지 칸이 있다(missing 만 빼고)
        self.missing: set[int] = set()
        self._runs: dict[str, tuple[int, list]] = {}
        self._stale_runs: dict[str, int] = {}
        self.keys: list[Key] = []
        self._key_no: dict[Key, int] = {}
        self.origins: list[tuple] = []
        self._origin_no: dict[tuple, int] = {}
        self.names_rev += 1

    def forget(self) -> None:
        """전부 버린다. 다음 읽기가 DB 에서 다시 채운다."""
        with self.lock:
            self._reset()
            self._daily, self._daily_floor = {}, None
            self._stale_dates.clear()
            self._first_cwd.clear()
            self.rev += 1
            self.dates_rev += 1

    @contextmanager
    def _whole(self) -> Iterator[None]:
        """고치는 도중 실패하면 전부 버린다. 반만 읽은 칸이 작은 합계로 남지 않게 한다."""
        try:
            yield
        except BaseException:
            self.forget()
            raise

    @property
    def marks(self) -> dict:
        """세션ID -> [(시각, 라벨)]"""
        return self._marks[1]

    # -- 바뀐 곳 반영
    def sync(self) -> int:
        """DB 와 세션 기록에서 바뀐 곳만 버리고 지금 번호를 돌려준다. 바뀐 게 없으면 DB 를 읽지 않는다."""
        with self.lock, self._whole():
            changed = self._sync_marks()
            got = self.db.take_dirty(self._seen)
            if got is not None:
                self._seen, rows = got
                for kind, key, at in rows:
                    if kind == "date":
                        self._stale_dates.add(key)
                        continue
                    changed = True
                    if kind == "gone" or (kind == "cell" and self.floor is not None and at * CELL < self.floor):
                        self._forget_first_cwds()      # 첫 메시지가 지워졌거나, 읽어 둔 구간보다 앞에 끼어들었을 수 있다
                    if kind == "cell":
                        self._drop(at * CELL)
                    elif kind == "history":
                        self._stale_runs[key] = min(at, self._stale_runs.get(key, at))
                if self._stale_dates:
                    self.dates_rev += 1
                    if self._daily_floor is None:
                        self._stale_dates.clear()
            if changed:
                self.rev += 1
            return self.rev

    def daily(self, since: str) -> list[tuple]:
        """날짜 x 모델 합계(DashDB.daily_rows) 를 새 날짜부터. 바뀐 날짜만 다시 읽는다. self.lock 을 잡고 부른다."""
        with self._whole():
            if self._daily_floor is None or since < self._daily_floor:
                self._daily, self._daily_floor = {}, since
                self._stale_dates.clear()
                rows = self.db.daily_rows(since)
            else:
                stale = sorted(d for d in self._stale_dates if d >= self._daily_floor)
                self._stale_dates.clear()
                rows = []
                for d in stale:
                    self._daily.pop(d, None)
                    rows += self.db.daily_rows(d, d)
            for row in rows:
                self._daily.setdefault(row[0], []).append(row)
        return [row for d in sorted(self._daily, reverse=True) if d >= since for row in self._daily[d]]

    def warm(self, floor: int, stop: Callable[[], bool]) -> None:
        """새것부터 하루씩 채운다. 사이마다 잠금을 놓아 기동 직후의 다른 요청이 길게 기다리지 않게 한다."""
        with self.lock:
            self.sync()
            t = self.floor if self.floor is not None else (int(time.time()) // DAY) * DAY
        while t > floor and not stop():
            t -= DAY
            with self.lock:
                self.view("", t)
            time.sleep(0.002)

    def trim(self, floor: int) -> bool:
        """floor 보다 오래된 칸이 하루치 넘게 쌓였으면 전부 버리고 True. 키 표도 함께 비워야 메모리가 끝없이 늘지 않는다
        (기록을 남기지 않는 호출은 호출마다 키가 다르다)."""
        with self.lock:
            if self.floor is None or self.floor > floor - 86400:
                return False
            self.forget()
            return True

    def _drop(self, t: int) -> None:
        if self.floor is not None and t >= self.floor:
            self.missing.add(t)                # 다음 view() 가 다시 읽어 칸과 묶음을 갈아 끼운다

    def _sync_marks(self) -> bool:
        gen, marks, origins, host = self._marks_of()
        old_gen, old_marks, old_origins, old_host = self._marks
        if gen == old_gen:
            return False
        self._marks = (gen, marks, origins, host)
        self.names_rev += 1
        # 기록 시작 시점은 호스트 훅 기록으로만 잡는다 - 서비스 기록을 소급해도 다른 계정의 '기록 전' 몫이 안 바뀐다
        since = min((m[0][0] for sid, m in marks.items() if m and sid in host), default=None)
        if since != self.tracking_since:
            self.tracking_since = since
            self._reset()
            return True
        changed = [sid for sid in marks.keys() | old_marks.keys() | origins.keys() | old_origins.keys()
                   if marks.get(sid) != old_marks.get(sid) or origins.get(sid) != old_origins.get(sid)
                   or (sid in host) != (sid in old_host)]
        if self.floor is not None:
            for n in range(0, len(changed), 500):
                part = changed[n:n + 500]
                q = ",".join("?" * len(part))
                for (t,) in self.db.read(
                        "SELECT at / %d FROM tokens_entries WHERE session IN (%s) AND at IS NOT NULL"
                        " UNION SELECT p.at / %d FROM tokens_entries t JOIN proxy_requests p ON p.rid = t.rid"
                        " WHERE t.session IN (%s)" % (CELL, q, CELL, q), (*part, *part)):
                    self._drop(t * CELL)
        return bool(changed)

    # -- 세션이 시작한 폴더
    def _forget_first_cwds(self) -> None:
        self._first_cwd.clear()
        self.names_rev += 1

    def first_cwd(self, session: str | None) -> str | None:
        """가장 이른 메시지의 폴더. learn_first_cwds() 로 먼저 읽어 둔다."""
        got = self._first_cwd.get(session or "")
        return got[0] if got else None

    def learn_first_cwds(self, keys: Iterable[int]) -> None:
        """이 키들의 세션 중 아직 모르는 것을 한 번에 읽는다."""
        ask = {k.call[0] if k.call else k.session for k in map(self.keys.__getitem__, keys)}
        ask = sorted(ask - self._first_cwd.keys() - {None})
        if ask:
            got = self.db.session_first_cwds(ask)
            self._first_cwd.update((sid, got.get(sid)) for sid in ask)

    # -- 읽기
    def view(self, label: str, floor: int) -> Usage:
        """floor 부터 지금까지의 칸을 채운 읽기 창구. self.lock 을 잡은 채로 부르고 쓴다."""
        floor -= floor % BLOCK
        with self._whole():
            if self.floor is None or floor < self.floor:
                top = self.floor
                self._load(floor, top)
                self.floor = floor
            while self.missing:                # 이어진 칸은 한 번에 읽는다
                t = min(self.missing)
                end = t
                while end in self.missing:
                    self.missing.discard(end)
                    end += CELL
                self._load(t, end)
        return Usage(self, label)

    def _no(self, table: list, index: dict, value: Any) -> int:
        n = index.get(value)
        if n is None:
            n = index[value] = len(table)
            table.append(value)
        return n

    def _load(self, a: int, b: int | None) -> None:
        """[a, b) 의 행을 계정에 귀속해 칸으로 접는다. b 가 None 이면 끝까지."""
        _gen, marks, origins, host = self._marks
        since = self.tracking_since
        top = 1 << 62 if b is None else b
        label_at, origin_at, weight = self._label_at, self._origin_at, self._weight
        tokens, proxied = self.db.usage_rows(a, top)
        fresh: dict[int, dict[str, Cell]] = {}
        if b is not None:
            for t in range(a, b, CELL):
                fresh[t] = {}

        def cell(at: int, label: str) -> Cell:
            row = fresh.setdefault(at - at % CELL, {})
            got = row.get(label)
            if got is None:
                got = row[label] = Cell()
            return got

        def service(sid: str | None, at: int) -> tuple | None:
            """서비스 기록 세션이면 그 출처. 사람이 연 세션이면 None."""
            if not sid or sid in host:
                return None
            o = origin_at(origins.get(sid), at)
            return ("svc", o) if o and self._is_service(o) else None

        for (at, sid, project, model, i, o, c5, c1, cr, cost, cwd, plabel, dev, client, mode) in tokens:
            if cwd and sid in self._first_cwd:
                first = self._first_cwd[sid]
                if first is None or at < first[1]:
                    del self._first_cwd[sid]
                    self.names_rev += 1
            # 계정: 프록시가 실제로 보낸 계정이 있으면 그것, 없으면 세션 훅 기록
            mine = marks.get(sid)
            label = plabel if plabel is not None else (label_at(mine, at) if mine else None)
            if label is None:
                continue
            svc = service(sid, at)
            origin = svc or (("px", dev or "", client, mode or "swap") if plabel is not None else ("mac",))
            via = origin_at(origins.get(sid), at)
            pre = sid not in host and since is not None and at < since
            key = self._no(self.keys, self._key_no, Key((
                sid, project, origin, via if via and via.startswith("ssh") else None, model, pre,
                plabel is not None, cwd, None)))
            i, o, cc, cr = int(i or 0), int(o or 0), int(c5 or 0) + int(c1 or 0), int(cr or 0)
            c = cell(at, label)
            c.add(at, key, i, o, cc, cr, float(cost or 0.0))
            if plabel is None:             # 프록시를 거치지 않은 사용도 사용률 배분의 분모에 든다
                w = weight(model or "", i, o, cr, cc)
                if w > 0:
                    c.end(at, self._no(self.origins, self._origin_no, origin), w)
        for (at, dur, label, dev, client, mode, model, i, o, cr, cw, u5, u7, r5, r7, sid, cw1h, *call) in proxied:
            c = cell(at, label)
            h = at - (dur or 0) / 1000.0
            five, seven = u5 is not None and r5 is not None, u7 is not None and r7 is not None
            if five or seven:
                c.obs.extend((h, u5 if five else NAN, r5 if five else NAN, u7 if seven else NAN, r7 if seven else NAN))
            i, o, cr, cw = int(i or 0), int(o or 0), int(cr or 0), int(cw or 0)
            origin = service(sid, at) or ("px", dev or "?", client, mode)
            w = weight(model or "", i, o, cr, cw)
            if w > 0:
                c.end(at, self._no(self.origins, self._origin_no, origin), w)
            if sid is None and (mode or "swap") != "pass" and i + o + cr + cw > 0:
                # 이 맥의 대화 기록에 없는 요청(원격 기기, 다른 도구, 부가 호출)
                key = self._no(self.keys, self._key_no, Key((
                    None, None, ("px", dev or "?", client, "swap"), None, model or "?", False, True, None,
                    tuple(call))))
                c.add(at, key, i, o, cw, cr, self._cost(model or "", i, o, cr, cw, cw1h))
        self._put(fresh)

    def _put(self, fresh: dict[int, dict[str, Cell]]) -> None:
        """새로 읽은 칸으로 갈아 끼운다."""
        self.loads += len(fresh)
        for t, row in fresh.items():
            for c in row.values():         # 두 갈래에서 온 행을 시각순으로(이분 탐색의 전제)
                _sort(c.rows, ROW)
                _sort(c.ends, END)
            if row:
                self.cells[t] = row
            else:
                self.cells.pop(t, None)
            self.blocks.pop(t - t % BLOCK, None)

    def peaks_from(self, label: str, t: int, a: int, col: int) -> list[tuple[float, float, int]]:
        """칸 t 에서 at >= a 인 관측만으로 고른 최고점. 관측 행에는 끝난 시각이 없어 DB 에서 그 조각만 다시 읽는다."""
        part = Cell()
        for at, dur, u5, r5, u7, r7 in self.db.read(
                "SELECT at, dur_ms, u5, r5, u7, r7 FROM proxy_requests WHERE label = ? AND at >= ? AND at < ?"
                " ORDER BY at", (label, a, t + CELL)):
            u, r = (u5, r5) if col == 1 else (u7, r7)
            if u is not None and r is not None:
                v = [at - (dur or 0) / 1000.0, NAN, NAN, NAN, NAN]
                v[col], v[col + 1] = u, r
                part.obs.extend(v)
        return part.peaks(col)

    # -- 사용률 기록(같은 값이 이어진 구간은 처음과 끝만)
    def _runs_from(self, label: str, since: int) -> list[tuple]:
        floor, runs = self._runs.get(label, (None, []))
        stale = self._stale_runs.pop(label, None)
        if floor is None or since < floor:
            floor, runs, start = since - since % DAY, [], since - since % DAY
        elif stale is not None:
            while runs and runs[-1][0] >= stale:
                runs.pop()
            start = runs.pop()[0] if runs else floor      # 한 줄 더 버려야 끊긴 구간의 끝을 다시 찾는다
            while runs and runs[-1][0] == start:          # 같은 시각의 다른 출처 줄도 함께 다시 읽는다
                runs.pop()
        else:
            start = None
        if start is not None:
            keep = self.tracking_since
            for row in self.db.read(
                    "SELECT at, u5, u7, uf, r5, r7 FROM history WHERE label = ? AND at >= ? ORDER BY at, src",
                    (label, start)):
                if (len(runs) > 1 and runs[-1][1:] == row[1:] and runs[-2][1:] == row[1:]
                        and not (keep is not None and runs[-1][0] <= keep < row[0])):
                    runs[-1] = row         # 기록 시작 직전 줄은 창 계산이 그 시각을 쓰므로 남긴다
                else:
                    runs.append(row)
            self._runs[label] = (floor, runs)
        return runs

    def history(self, label: str, since: int) -> list[tuple]:
        """(at, u5, u7, uf, r5, r7) 시각순. 값이 같은 줄이 이어지면 처음과 끝만 남긴다.

        선 그래프, 오름 구간, 처음 100% 에 닿은 시각은 모든 줄을 쓴 것과 같다. self.lock 을 잡고 부른다.
        """
        with self._whole():
            runs = self._runs_from(label, since)
        n = bisect_left(runs, since, key=lambda r: r[0])
        out = runs[n:]
        if 0 < n < len(runs) and runs[n - 1][1:] == runs[n][1:] and runs[n][0] > since:
            # 구간 중간에서 자른 자리는 실제 첫 줄로 시작한다
            head = self.db.read("SELECT at, u5, u7, uf, r5, r7 FROM history WHERE label = ? AND at >= ?"
                                " ORDER BY at, src LIMIT 1", (label, since))
            out = [r for r in head if r[0] < runs[n][0]] + out
        return out


class CallCells(Cells):
    """구독 프로바이더 호출 기록(calls.py 의 call_log)의 칸. 라벨 자리에 기록의 종류(kind)가 들어간다.

    키 = (계정 표시, 주간 창, 대화, 도구, 모델, 토큰 기록 상태, 단가를 아는가). 이 표는 calls.py 만 쓰므로
    트리거 대신 쓴 쪽이 note() 로 바뀐 시각을 알린다.
    """

    def __init__(self, db: Any, price: Callable[..., float | None]):
        super().__init__(db, tuple, *(None,) * 5)      # type: ignore[arg-type]
        self._price = price
        self._changed: set[int] = set()

    def note(self, ats: Iterable[int]) -> None:
        with self.lock:
            self._changed.update(at - at % CELL for at in ats)

    def sync(self) -> int:
        with self.lock:
            if self._changed:
                for t in self._changed:
                    self._drop(t)
                self._changed.clear()
                self.rev += 1
            return self.rev

    def _load(self, a: int, b: int | None) -> None:
        fresh: dict[int, dict[str, Cell]] = {t: {} for t in range(a, b, CELL)} if b is not None else {}
        for at, kind, mark, win, conv, client, model, tier, used, i, cr, cw, o in self.db.read(
                "SELECT at, kind, mark, win, conv, client, model, tier, used, input, cache_read, cache_write, output"
                " FROM call_log WHERE at >= ? AND at < ? ORDER BY at", (a, 1 << 62 if b is None else b)):
            cost = self._price(model, tier, i, cr, cw, o)
            key = self._no(self.keys, self._key_no, (mark, win, conv, client, model, used, cost is not None))
            fresh.setdefault(at - at % CELL, {}).setdefault(kind, Cell()).add(at, key, i, o, cw, cr, cost or 0.0)
        self._put(fresh)


def _sort(rows: array, width: int) -> None:
    """행을 시각순으로(같은 시각은 넣은 차례대로). 이미 순서대로면 그대로 둔다."""
    ats = rows[0::width]
    if all(ats[n] <= ats[n + 1] for n in range(len(ats) - 1)):
        return
    order = sorted(range(len(ats)), key=ats.__getitem__)
    rows[:] = array("d", (v for n in order for v in rows[n * width:(n + 1) * width]))
