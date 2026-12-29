"""요청을 기다리게 하지 않는 도구: 만들어 둔 응답(Published), 외부 명령으로 읽는 값(Watched), 바뀜 알림(Pulse).

앞의 둘은 같은 약속을 지킨다. 요청이 온 뒤의 상태보다 앞선 값을 지금 값처럼 내지 않는다.
- Published: 판 번호가 지금과 같을 때만 그대로 준다. 다르면 그 요청이 직접 만든다.
- Watched: 파일 지문과 세대가 지금과 같을 때만 그대로 준다. 오래됐을 뿐이면 옛 값에 읽은 시각과 "다시 읽는 중"을
  붙여 바로 주고 뒤에서 다시 읽는다.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
from typing import Any, Callable

GZIP_MIN = 1024


class Body:
    """직렬화와 압축을 끝낸 응답 하나. 만든 뒤 바꾸지 않는다."""
    __slots__ = ("raw", "etag", "as_of", "stale", "_gz")

    def __init__(self, payload: Any, as_of: float | None = None, stale: bool = False):
        self.raw = payload if isinstance(payload, bytes) else json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.etag = '"%s"' % hashlib.blake2b(self.raw, digest_size=12).hexdigest()
        self.as_of = time.time() if as_of is None else as_of    # 이 값이 맞다고 확인한 시각
        self.stale = stale                     # 옛 값을 먼저 주고 뒤에서 다시 읽는 중
        self._gz: bytes | None = None

    @property
    def gz(self) -> bytes:
        if self._gz is None:
            self._gz = gzip.compress(self.raw, 6, mtime=0)
        return self._gz


class Published:
    """이름 -> (판 번호, 유효 시각, 응답). 같은 이름은 한 번에 하나만 만든다."""

    KEEP = 64              # 계정 x 기간 조합의 상한. 넘으면 가장 오래 안 쓴 것부터 버린다

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[Any, dict] = {}
        self.builds = 0    # 만든 횟수(시험과 진단용)

    def _item(self, name: Any) -> dict:
        with self._lock:
            it = self._items.get(name)
            if it is None:
                if len(self._items) >= self.KEEP:
                    del self._items[min(self._items, key=lambda k: self._items[k]["used"])]
                it = self._items[name] = {"lock": threading.Lock(), "used": 0.0, "made": None}
            return it

    @staticmethod
    def _valid(made: tuple | None, version: Any) -> bool:
        return made is not None and made[0] == version and time.time() < made[1]

    def get(self, name: Any, version: Callable[[], Any], build: Callable[[], tuple[Any, float]],
            touch: bool = True) -> Body:
        """version(): 지금 판 번호. build(): (내용, 유효 시각).

        판 번호는 만들기 전에 잰다. 만드는 사이 자료가 바뀌면 다음 요청이 다른 번호를 보고 다시 만든다.
        한 요청은 많아야 한 번 만든다 - 자료가 계속 바뀌어도 응답은 끝난다.
        """
        it = self._item(name)
        if touch:
            it["used"] = time.monotonic()
        now = version()
        made = it["made"]
        if self._valid(made, now):
            return made[2]
        with it["lock"]:
            now = version()            # 줄을 서는 사이 앞사람이 만든 것이 지금 판이면 그것을 쓴다
            made = it["made"]
            if self._valid(made, now):
                return made[2]
            payload, until = build()
            body = Body(payload)
            it["made"] = (now, until, body)
            self.builds += 1
            return body

    def peek(self, name: Any, version: Any) -> Body | None:
        """지금 판이 이미 있으면 그것, 없으면 None(만들지 않는다)."""
        with self._lock:
            it = self._items.get(name)
        made = it["made"] if it else None
        return made[2] if self._valid(made, version) else None

    def recent(self, seconds: float) -> list[Any]:
        """최근 seconds 안에 누가 본 이름들."""
        floor = time.monotonic() - seconds
        with self._lock:
            return [k for k, it in self._items.items() if it["used"] >= floor]


class Pulse:
    """보이는 값이 바뀔 때마다 오르는 번호. 화면은 본 번호를 들고 기다리다가 바뀌는 순간 답을 받는다.

    번호는 값을 다 쓴 뒤에 올리고, 상태를 만드는 쪽은 값보다 번호를 먼저 읽는다. 그래서 어떤 상태에 적힌 번호보다
    새로운 값이 있으면 번호도 반드시 그보다 크다 - 놓치는 바뀜이 없다.
    """

    MAX_WAITING = 32       # 기다리는 화면 하나가 스레드 하나다

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self.seq = 0
        self.waiting = 0
        self._closed = False

    def bump(self) -> None:
        with self._cond:
            self.seq += 1
            self._cond.notify_all()

    def wait(self, since: int, timeout: float) -> bool | None:
        """번호가 since 가 아니게 되면 True, 시간이 다 되면 False, 자리가 없으면 None."""
        with self._cond:
            if self.seq == since and not self._closed:
                if self.waiting >= self.MAX_WAITING:
                    return None
                self.waiting += 1
                try:
                    self._cond.wait_for(lambda: self.seq != since or self._closed, timeout)
                finally:
                    self.waiting -= 1
            return self.seq != since

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()


class Watched:
    """느린 읽기(셸 명령) 하나를 지켜본다.

    get() 은 (값, 읽은 시각, 다시 읽는 중인지)를 준다.
    - 지문이 바뀌었거나 invalidate() 뒤면 옛 값을 주지 않고 새로 읽을 때까지 기다린다(한 번만 읽고 함께 받는다).
    - 지문은 같고 ttl 만 지났으면 옛 값을 바로 주고 뒤에서 한 번 다시 읽는다.
    - 뒤에서 다시 읽은 것이 실패(good 이 거짓이거나 예외)면 옛 값을 그 시각 그대로 두고 다음 get() 이 다시 시도한다.
    - 옛 값이 없을 때 실패한 읽기는 그 값이라도 주되 옛 값이라고 알리고, ttl 을 기다리지 않고 다시 읽는다.
    - 읽는 도중 invalidate() 가 오면 그 결과는 버린다. 전환 전에 시작한 읽기가 전환 뒤 화면을 덮지 않는다.
    """

    def __init__(self, read: Callable[[], Any], signature: Callable[[], Any], ttl: float,
                 good: Callable[[Any], bool] = lambda value: True):
        self._read, self._signature, self.ttl, self._good = read, signature, ttl, good
        self._cond = threading.Condition()
        self._made: tuple | None = None        # (값, 지문, 세대, 읽기 시작(단조), 읽기 시작(시계), 성공)
        self._running: int | None = None       # 읽는 중인 세대
        self.gen = 0

    def ready(self) -> bool:
        """지금 get() 이 기다리지 않고 답하는지."""
        with self._cond:
            made = self._made
            return made is not None and made[2] == self.gen and made[1] == self._signature()

    def invalidate(self) -> None:
        with self._cond:
            self.gen += 1
            self._made = None
            self._cond.notify_all()

    def _run(self, gen: int, keep_old: bool = False) -> tuple:
        """한 번 읽는다. self._running 은 부른 쪽이 잡아 두었다. keep_old 면 실패한 읽기로 성공한 옛 값을 덮지 않는다."""
        made = None
        try:
            t0, wall, sig = time.monotonic(), time.time(), self._signature()
            value = self._read()
            try:
                ok = bool(self._good(value))
            except Exception:                  # 판정하지 못한 값은 성공이 아니다
                ok = False
            made = (value, sig, gen, t0, wall, ok)
            return made
        finally:
            with self._cond:
                spare = keep_old and self._made is not None and self._made[5]      # 지킬 만한 옛 값이 있다
                if made is not None and gen == self.gen and (made[5] or not spare):
                    self._made = made
                if self._running == gen:
                    self._running = None
                self._cond.notify_all()

    def _background(self, gen: int) -> None:
        time.sleep(0.03)                       # 이 읽기를 부른 응답이 먼저 나가게 한다(프로세스 띄우기가 몇 ms 를 막는다)
        try:
            self._run(gen, keep_old=True)
        except Exception:                      # 다음 요청이 다시 시도한다. 옛 값은 읽은 시각과 함께 남는다
            pass

    def get(self, fresh: bool = False, ttl: float | None = None) -> tuple[Any, float, bool]:
        """fresh=True 면 부른 뒤에 시작한 읽기의 값만 받는다. ttl 은 이번 한 번만 쓰는 수명."""
        ttl = self.ttl if ttl is None else ttl
        entered, sig, again = time.monotonic(), self._signature(), True
        while True:
            with self._cond:
                made, gen = self._made, self.gen
                if made is not None and made[2] == gen:
                    if made[3] >= entered:
                        return made[0], made[4], not made[5]
                    if made[1] == sig and not fresh:
                        if made[5] and time.monotonic() - made[3] < ttl:
                            return made[0], made[4], False
                        if self._running is None:
                            self._running = gen
                            try:
                                threading.Thread(target=self._background, args=(gen,), daemon=True).start()
                            except BaseException:
                                self._running = None
                                raise
                        return made[0], made[4], True
                if self._running == gen:
                    self._cond.wait(1.0)       # 읽는 쪽이 죽어도 깨어나 스스로 읽는다
                    continue
                self._running = gen
            made = self._run(gen)
            late = gen != self.gen             # 읽는 사이 전환이 끝났다
            if late and again:                 # 한 번만 다시 읽는다 - 전환이 이어져도 답은 나간다
                again = False
                continue
            return made[0], made[4], late or not made[5]     # 또 겹쳤거나 실패했으면 알린다. 화면이 곧 다시 묻는다
