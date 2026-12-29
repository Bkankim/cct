"""작업별 비용: 클로드, GPT, Antigravity 의 금액을 일을 맡은 작업공간마다 한 줄로 모은다.

새로 세지 않는다. 계정 상세와 카드 상세가 쓰는 같은 칸(cells.py, calls.py)을 읽어 묶는 방법만 바꾼다. 그래서 줄을 다 더하면
세 열이 각각 그 상세들의 합과 같다. 카드나 클로드 총액에는 더하지 않는다.

줄은 넷 중 하나다.
- work: 작업공간. 자기 폴더가 작업공간이거나, 부른 세션을 거슬러 올라가 처음 만난 곳이 작업공간이다
- bot: 봇이 작업공간 밖에서 쓴 것. 봇마다 하나다
- out: 폴더나 서비스는 알지만 작업공간도 봇도 아닌 것. 하나로 모은다
- unknown: 폴더도 부른 이도 모르는 것. 나눠 넣지 않고 따로 한 줄로 낸다
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

WORK, BOT, OUT, UNKNOWN = "work", "bot", "out", "unknown"
CLAUDE = "claude"
MEASURED, GUESSED = "실측", "추정"


def _spot(line: dict | None, bot: dict | None, grade: str = MEASURED, guessed: bool = False, known: bool = False) -> tuple:
    """(줄: 종류, 키, 작업 이름, 자리), (봇: 키, 이름, 덧붙임) | None, 봇의 등급, 이 줄에 넣은 근거가 추정인가."""
    who = (bot["key"], bot["label"], bot.get("hint")) if bot else None
    if line is None:
        return (OUT if known else UNKNOWN, "", None, None), None, None, False
    if line["kind"] == "bot":
        return (BOT, line["key"], None, None), who, grade, guessed
    return (WORK, line["key"], line.get("task"), line["label"]), who, grade, guessed


class Works:
    """cells: 클로드의 칸, calls: GPT 와 Antigravity 의 기록(CallLog), names: projects.py, priced: 클로드 모델의 단가를 아는가."""

    def __init__(self, projects: Any, cells: Any, calls: Any, names: Any, priced: Callable[[str], bool]):
        self.projects, self.cells, self.calls, self.names, self.priced = projects, cells, calls, names, priced
        self._known: tuple[tuple | None, dict] = (None, {})      # 클로드 키는 수만 개라 응답 사이에도 기억한다

    # -- 요청 하나의 줄
    def _claude(self, key: Any, at: int) -> tuple:
        projects, first = self.projects, self.cells.first_cwd
        if key.call is None:
            line, bot, own = projects.work(key.session, key.cwd, at, folder=key.project, start=first(key.session))
            return _spot(line, bot, known=own["kind"] in ("repo", "dir") or key.origin[0] == "svc")
        sid, parent, source, _name, _grade, name, grade = key.call
        line, bot, own = projects.work(sid, None, at, start=first(sid), parent=parent)
        if bot is None and source and name and grade in (MEASURED, GUESSED):
            bot = projects.bot_named(name, at)                     # 출처표는 봇까지만 안다. 어느 작업인지는 적혀 있지 않다
            return _spot(line or bot, bot, grade, line is None and grade == GUESSED)
        return _spot(line, bot, known=own["kind"] in ("repo", "dir"))

    def _call(self, conv: str, at: int) -> tuple:
        sid, cwd, who = self.calls.where(conv)
        line, bot, own = self.projects.work(sid, cwd, at, start=cwd)
        known = own["kind"] in ("repo", "dir")
        if who is None or own["kind"] == "bot" or sid and self.projects.parent_of(sid, cwd):
            return _spot(line, bot, known=known)               # 폴더나 Orca 의 기록이 말해 준다
        parent, grade = who
        up, bot, _own = self.projects.work(sid, cwd, at, start=cwd, parent=parent)
        # 폴더가 작업공간이면 금액의 자리는 실측이고, 띄운 봇만 부른 세션의 등급을 따른다
        return _spot(line or up, bot, grade, line is None and grade == GUESSED, known)

    # -- 모으기
    def _split(self, usage: Any, since: int, until: int, spot: Callable[[int, int], tuple]) -> Iterable[tuple]:
        """(키 번호, 줄, 합). 봇 폴더의 주인이 도중에 바뀐 키만 메시지마다 가른다."""
        for k, total in usage.span(since, until).items():
            for a in usage.messages(k, since, until) if self.projects.turns(total[6], total[7]) else (total,):
                yield k, spot(k, a[6]), a

    def view(self, days: int, now: int, top: int = 0) -> dict:
        """top 이 있으면 줄은 큰 것부터 그만큼만 낸다. 합계와 줄 수는 늘 전체의 것이다."""
        since, until = now - days * 86400, now + 86400         # 상세들과 같은 구간이다
        rows: dict[tuple, dict] = {}
        bots: dict[str, dict] = {}
        kinds = (CLAUDE, *self.calls.KINDS)

        def blank() -> dict:
            return {"cost": 0.0, "guessed": 0.0, "tokens": 0, "unpriced": 0, "unread": 0}

        def add(kind: str, spot: tuple, a: list, priced: bool, unread: bool = False) -> None:
            line, bot, grade, guessed = spot
            row = rows.get(line[:2])
            if row is None:
                row = rows[line[:2]] = {"kind": line[0], "task": line[2], "place": line[3], "who": {},
                                        **{k: blank() for k in kinds}}
            cell, tokens = row[kind], sum(a[1:5])
            cell["cost"] += a[5]
            cell["tokens"] += tokens
            if guessed:
                cell["guessed"] += a[5]
            if not priced:
                cell["unpriced"] += tokens
            if unread:
                cell["unread"] += a[0]
            if bot:
                bots.setdefault(bot[0], {"project": bot[1], "key": bot[0], "hint": bot[2]})
                row["who"][bot[0], grade] = row["who"].get((bot[0], grade), 0.0) + a[5]

        cells, projects = self.cells, self.projects
        with cells.lock:
            cells.sync()
            cells.view("", since)
            usages = [cells.view(label, since) for label in sorted({x for row in cells.cells.values() for x in row})]
            for u in usages:
                cells.learn_first_cwds(u.span(since, until))
            stamp = (projects.rev, cells.names_rev)
            if self._known[0] != stamp:
                self._known = stamp, {}
            known, keys = self._known[1], cells.keys

            def claude(k: int, at: int) -> tuple:
                n = (k, projects.era(at))
                got = known.get(n)
                if got is None:
                    got = known[n] = self._claude(keys[k], at)
                return got

            for u in usages:
                for k, spot, a in self._split(u, since, until, claude):
                    add(CLAUDE, spot, a, a[5] > 0 or self.priced(keys[k].model or ""))
        log = self.calls.cells
        with log.lock:
            log.sync()
            calls = {kind: log.view(kind, since) for kind in self.calls.KINDS}
            for kind, u in calls.items():
                for k, spot, a in self._split(u, since, until, lambda k, at: self._call(log.keys[k][2], at)):
                    add(kind, spot, a, log.keys[k][6], log.keys[k][5] == "bad")
            sources = {kind: self.calls.source(lambda kind: log.view(kind, since), kind, since, until) for kind in calls}
        return self._shape(days, top, kinds, rows, bots, sources, blank)

    def _shape(self, days: int, top: int, kinds: tuple, rows: dict, bots: dict, sources: dict, blank: Callable[[], dict]) -> dict:
        self.names.distinct_labels(list(bots.values()))
        total = {**{k: blank() for k in kinds}, **blank()}
        for row in rows.values():
            row.update(blank())
            for kind in kinds:
                for name, n in row[kind].items():
                    row[name] += n
                    total[kind][name] += n
                    total[name] += n
            row["bots"] = [{"bot": bots[b]["project"], "grade": g} for b, g in sorted(row["who"], key=lambda x: -row["who"][x])]
            del row["who"]
        out = sorted((r for r in rows.values() if r["tokens"] or r["cost"]), key=lambda r: (-r["cost"], -r["tokens"]))
        known = [r for r in out if r["kind"] != UNKNOWN]
        return {"ok": True, "days": days, "total": total, "sources": sources, "rows": known[:top or None], "rows_total": len(known),
                "unknown": next((r for r in out if r["kind"] == UNKNOWN), None)}
