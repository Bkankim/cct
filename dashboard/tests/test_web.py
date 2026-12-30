"""app.js 계정 카드 렌더 테스트 - node vm 하네스로 브라우저 없이 돈다.

실행: cd ~/cct && uv run --with pytest pytest dashboard/tests -q
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
APP_JS = HERE.parent / "web" / "app.js"
HARNESS = HERE / "web_harness.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node 없음")


def render_cards(tmp_path: Path, accounts: list[dict], proxy: dict | None = None) -> dict[str, str]:
    state = {"server": {}, "status": {}, "accounts": accounts, "settings": {}, "proxy": proxy}
    p = tmp_path / "state.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def account(label: str, windows: dict) -> dict:
    now = int(time.time())
    return {"label": label, "has_token": True, "active": False, "default": False,
            "usage_at": now,
            "usage": {"label": label, "state": "ok", "org": "f0f0f0f0", "now": now,
                      "probe": {"denied": None}, "windows": windows}}


def test_card_shows_7d_rejected_when_5h_window_missing(tmp_path):
    # 주간 한도로 막힌 뒤 5h 창이 끝나면 API 가 5h 창을 아예 안 준다(2026-11-01 실측).
    # 이때도 7d 100% 와 차단 배지가 보여야 한다 - "미확인"으로 덮이면 안 된다.
    reset = int(time.time()) + 4 * 86400
    html = render_cards(tmp_path, [account("blocked", {
        "5h": None,
        "7d": {"utilization": 1.0, "reset": reset, "status": "rejected"},
        "7d_oi": None,
    })])["blocked"]
    assert "7d 차단" in html
    assert "100%" in html
    assert '<span class="badge">미확인</span>' not in html
    assert "아직 프로브 전" not in html
    assert "창 없음" in html            # 5h 칸만 사유 표시


def test_card_unprobed_when_no_windows(tmp_path):
    html = render_cards(tmp_path, [account("fresh", {"5h": None, "7d": None})])["fresh"]
    assert '<span class="badge">미확인</span>' in html
    assert "아직 프로브 전" in html


def render_fallback(tmp_path: Path, data: dict) -> dict:
    p = tmp_path / "fallback.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "fallback"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


FB = {
    "now": 1789400000,
    "order": [
        {"label": "main", "included": True, "blocked": None},
        {"label": "alt5", "included": True,
         "blocked": {"until": 1789405400, "reason": "rate_limit", "since": 1789399400}},
        {"label": "alt2", "included": False, "blocked": None},
    ],
    "runs": [
        {"run": "a1b2c3d4e5f60718", "session": "5e55a0a1", "label": "main", "start_label": "main",
         "force": None, "project": "web-<app>", "last_active": 1789399880, "history": []},
    ],
}


def test_force_switch_lives_in_active_card_menu(tmp_path):
    a, b = account("main", {"5h": None, "7d": None}), account("alt", {"5h": None, "7d": None})
    a["active"] = True

    def parts(proxy=None):
        out = {}
        for label, html in render_cards(tmp_path, [a, b], proxy).items():
            menu, rest = html.split('<details class="menu">')[1].split("</details>")
            out[label] = (menu, rest.split('<div class="ac-act">')[1])
        return out
    got = parts()
    menu, row = got["main"]
    item = re.search(r'<button class="([^"]*)"[^>]*data-act="fb-force" data-l="main"[^>]*>강제 전환</button>', menu)
    assert item and "write-only" in item.group(1).split()            # 편집 모드가 꺼지면 이름 변경, 삭제처럼 숨는다
    assert re.findall(r'data-act="([^"]*)"', row) == ["usage"] and "강제 전환" not in row and "편집 모드" not in row
    assert "명령 복사" in menu and '토큰 점검 <span class="mono">cct usage</span>' in menu
    menu, row = got["alt"]
    assert "강제 전환" not in menu and re.findall(r'data-act="([^"]*)"', row) == ["use", "usage"]
    # 전역 계정이 다르면 활성 카드도 "이 계정으로 전환"이고 강제 전환은 없다
    px = {"installed": True, "epoch": "e", "label": "alt"}
    menu, row = parts(px)["main"]
    assert "강제 전환" not in menu and re.findall(r'data-act="([^"]*)"', row) == ["use", "usage"]
    menu, row = parts({**px, "label": "main"})["main"]
    assert "강제 전환" in menu and re.findall(r'data-act="([^"]*)"', row) == ["usage"]


def test_force_switch_dialog_returns_focus_to_the_menu_button():
    got = net("force_focus")
    assert "옮길 세션 없음" in got.pop("none")
    assert got == {"shut": True, "opened": True, "asked": ["/api/fallback"], "during": 0, "closed": ["a"],
                   "redrawn": 2, "kept": True, "extra": 0}


def test_fallback_panel_rows(tmp_path):
    out = render_fallback(tmp_path, FB)
    rows = out["list"]
    assert rows.index('data-l="main"') < rows.index('data-l="alt5"') < rows.index('data-l="alt2"')
    assert rows.count("checked") == 2              # main·alt5 포함, alt2 제외
    assert "막힘" in rows and 'data-fb="unblock"' in rows
    assert 'aria-label="main 위로"' in rows and 'aria-label="alt2 아래로"' in rows
    read = out["listRead"]
    unblock = read[read.index('data-fb="unblock"'):].split(">", 1)[0]
    assert "disabled" in unblock                   # 읽기 모드: 막힘 해제 비활성
    assert out["canSave"] == [False, False, True]  # 포함 0개·읽기 모드면 저장 꺼짐


def test_switch_dialog_sessions(tmp_path):
    html = render_fallback(tmp_path, FB)["sessions"]
    assert 'value="a1b2c3d4e5f60718"' in html
    assert "web-&lt;app&gt;" in html and "web-<app>" not in html
    assert "main" in html


def test_unblock_keeps_unsaved_local_order(tmp_path):
    # 막힘 해제 응답(서버 순서)으로 다시 그려도 저장 전 로컬 순서·포함은 유지하고 막힘만 서버 값을 쓴다.
    merged = render_fallback(tmp_path, FB)["merged"]
    assert [(o["label"], o["included"]) for o in merged["order"]] == [
        ("alt2", True), ("main", False), ("alt5", True)]   # 로컬에 없던 alt5 는 서버 값으로 끝에, gone 은 버림
    assert merged["order"][2]["blocked"]["reason"] == "rate_limit"
    assert merged["order"][0]["blocked"] is None


def test_sync_write_keeps_inflight_buttons_disabled(tmp_path):
    # 30초 자동 갱신 등 render() 가 syncWrite 를 부를 때 진행 중인 폴백 호출 버튼을 다시 켜면 이중 제출이 된다.
    p = tmp_path / "s.json"
    p.write_text("{}", encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "syncwrite"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out == {"idle": False, "inflight": True}


def test_hidden_accounts_fold_into_strip(tmp_path):
    accts = [account("dead", {}), account("live", {}), account("cur", {})]
    accts[2]["active"] = True
    state = {"server": {}, "status": {}, "accounts": accts,
             "settings": {"hidden": ["dead", "cur"]}}
    p = tmp_path / "state.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "hidden"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["hidden"] == ["dead"]             # 활성 계정은 숨김 목록에 있어도 보인다
    assert "숨긴 계정 1개" in out["strip"]
    assert 'data-act="unhide" data-l="dead"' in out["strip"]
    assert "data-needs-write" in out["strip"]     # 되살리기는 편집 모드에서만
    assert 'data-act="hide"' in out["menus"]["live"]
    assert 'data-act="hide"' not in out["menus"]["cur"]


def run_mode(tmp_path: Path, data, mode: str):
    p = tmp_path / (mode + ".json")
    p.write_text(json.dumps(data), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), mode],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_card_hides_org_and_check_but_flags_problems(tmp_path):
    reset = int(time.time()) + 4 * 86400
    win = {"5h": None, "7d": {"utilization": 0.1, "reset": reset, "status": "allowed"}}
    good, dup, bad, recovered = (account(n, win) for n in ("good", "dup", "bad", "recovered"))
    good["check"] = {"result": "valid", "at": good["usage_at"]}
    bad["usage"]["org"], recovered["usage"]["org"] = "a1a1a1a1", "b2b2b2b2"
    bad["check"] = {"result": "invalid", "at": bad["usage_at"] + 5}
    recovered["check"] = {"result": "invalid", "at": recovered["usage_at"] - 60}
    cards = render_cards(tmp_path, [good, dup, bad, recovered])
    assert "f0f0f0f0" not in cards["good"] and "check" not in cards["good"].split("ac-meta")[1]
    assert "중복 dup" in cards["good"]
    assert "토큰 무효" in cards["bad"]
    assert "토큰 무효" not in cards["recovered"]      # 점검 뒤 조회가 성공했으면 지난 일이다
    assert "추천" not in "".join(cards.values())


def test_check_result_words(tmp_path):
    """답을 못 받은 점검(unknown)은 "확인 못 함"이고, 토큰이 없는 계정(missing)만 "토큰 없음"이다."""
    words = {"valid": "유효", "invalid": "무효", "missing": "토큰 없음", "unknown": "확인 못 함", None: "미확인"}
    accs = [account(str(res).lower(), {}) for res in words]
    for a, res in zip(accs, words):
        a["check"] = res and {"result": res, "at": a["usage_at"] + 5}
    heads = run_mode(tmp_path, {"server": {}, "status": {}, "accounts": accs, "settings": {}}, "dethead")
    got = {k: re.search(r'토큰 점검 <b class="(\w*)">([^<]*)</b>', h).groups() for k, h in heads.items()}
    assert {k: v[1] for k, v in got.items()} == {str(res).lower(): w for res, w in words.items()}
    assert got["unknown"][0] == "warn" and "토큰 무효" not in heads["unknown"] and "토큰 무효" in heads["invalid"]


def test_hidden_strip_shows_probe_failure(tmp_path):
    ok, bad, busy = account("fine", {"5h": None, "7d": None}), account("broken", {}), account("busy", {})
    bad["usage"].update(state="token_invalid", windows=None, probe={"denied": "401"})
    busy["usage"].update(state="no_response", windows=None, probe={"denied": "529"})
    state = {"server": {}, "status": {}, "accounts": [ok, bad, busy],
             "settings": {"hidden": ["fine", "broken", "busy"]}}
    strip = run_mode(tmp_path, state, "hidden")["strip"]
    head, items = strip.split("</summary>")                  # 접힌 줄에서도 종류별로 보인다
    assert "토큰 무효 1" in head and "조회 실패 1" in head
    assert "무효" in items.split("broken</a>")[1].split("busy</a>")[0] and items.count("무효") == 1
    assert "조회 실패" in strip.split("busy</a>")[1]           # 과부하는 토큰 탓이 아니다
    cards = render_cards(tmp_path, [bad, busy])
    perm = account("perm", {})                               # 403 은 모델별 권한일 수 있다
    perm["usage"].update(state="no_response", windows=None, probe={"denied": "403"})
    html = render_cards(tmp_path, [perm])["perm"]
    assert "조회 실패" in html and "무효" not in html and "재발급" not in html
    assert "재발급" in cards["broken"] and "재발급" not in cards["busy"] and "529" in cards["busy"]


def test_proxy_menu_lists_recent_failures_by_kind(tmp_path):
    px = {"installed": True, "epoch": "e", "version": 1, "label": "main", "proxy": "up", "status": {"peers": {}},
          "errors": [{"err": "overloaded_error", "n": 3, "last": 1}, {"err": "connect:<b>", "n": 1, "last": 1}]}
    html = run_mode(tmp_path, {"px": px, "accs": [], "now": 1}, "proxy")["read"]
    assert "최근 24시간 실패: overloaded_error 3건, connect:&lt;b&gt; 1건" in html
    assert "최근 24시간 실패" not in run_mode(tmp_path, {"px": {**px, "errors": []}, "accs": [], "now": 1}, "proxy")["read"]


def test_card_tells_rejected_token_from_no_answer(tmp_path):
    rejected, silent = account("rejected", {}), account("silent", {})
    rejected["usage"].update(state="token_invalid", windows=None)
    silent["usage"].update(state="no_response", windows=None)
    cards = render_cards(tmp_path, [rejected, silent])
    assert cards["rejected"].count('<span class="badge bad">토큰 무효</span>') == 1 and "cct add" in cards["rejected"]
    assert '<span class="badge bad">조회 실패</span>' in cards["silent"]
    assert "cct add" not in cards["silent"]    # 재발급을 권하지 않는다


def test_active_card_first_without_touching_saved_order(tmp_path):
    accs = [account(n, {}) for n in ("a", "b", "c")]
    accs[2]["active"] = True
    state = {"server": {}, "status": {}, "accounts": accs, "settings": {"card_order": ["b", "a", "c"]}}
    assert run_mode(tmp_path, state, "order") == {"shown": ["c", "b", "a"], "saved": ["b", "a", "c"]}


def test_default_card_says_it_runs_when_no_active(tmp_path):
    a, b = account("a", {}), account("b", {})
    a["default"] = True
    assert "활성 없음" in render_cards(tmp_path, [a, b])["a"]
    b["active"] = True
    assert "활성 없음" not in render_cards(tmp_path, [a, b])["a"]


def test_diag_line_only_when_there_is_a_problem(tmp_path):
    ok = {"lv": "PASS", "msg": "wallet: ok"}
    warn, fail = {"lv": "WARN", "msg": "lock: busy"}, {"lv": "FAIL", "msg": "mode: <644>"}
    clean, w, both, empty = run_mode(tmp_path, [[ok], [ok, warn], [warn, fail], []], "diag")
    assert clean == ""
    assert "진단 경고 1" in w and "lock: busy" in w
    assert "진단 실패 1" in both and "진단 경고 1" in both and "mode: &lt;644&gt; 외 1건" in both
    assert "cct doctor 결과 수신 실패" in empty              # 결과 없음은 정상이 아니다


def test_blocked_badge_survives_invalid_check(tmp_path):
    a = account("x", {"7d": {"utilization": 1.0, "reset": int(time.time()) + 9999, "status": "rejected"}})
    a["check"] = {"result": "invalid", "at": a["usage_at"] + 5}
    html = render_cards(tmp_path, [a])["x"]
    assert "7d 차단" in html and "토큰 무효" in html


def test_cost_numbers_do_not_follow_chart_period(tmp_path):
    now = int(time.time())
    def day(back, cost):
        return {"date": time.strftime("%Y-%m-%d", time.localtime(now - back * 86400)), "cost": cost, "entries": 1}
    d30 = {"days": [day(0, 1), day(1, 2), day(8, 4), day(29, 8)]}
    d60 = {"days": d30["days"] + [day(45, 100)]}
    old = {"days": [day(20, 5)]}
    cases = [[d30, None], [{"days": [day(0, 1), day(1, 2)]}, d30], [d60, None], [{"days": []}, old], [{"days": []}, None]]
    got = run_mode(tmp_path, {"cases": cases, "now": now * 1000}, "cost")
    nums = [g and [g[k]["cost"] for k in ("today", "yest", "w7", "prev7", "w30")] for g in got]
    assert nums[0] == nums[1] == nums[2] == [1, 2, 3, 4, 15]
    assert nums[3] == [0, 0, 0, 0, 5]                     # 7일 응답이 비어도 30일 숫자는 남는다
    assert nums[4] is None


def test_cards_cannot_drop_before_active(tmp_path):
    assert run_mode(tmp_path, {"active": True}, "drop") == "b"
    assert run_mode(tmp_path, {"active": False}, "drop") == "a"


def test_provider_disconnect_lives_in_menu(tmp_path):
    p = {"id": "openai", "kind": "openai", "name": "GPT", "vendor": "x", "connected": True, "usage": None}
    html = render_providers(tmp_path, [p])["openai"]
    menu = html[html.index("<details"):html.index("</details>")]
    assert html.count('data-act="prov-logout"') == 1 and 'data-act="prov-logout"' in menu


def test_card_order_puts_saved_labels_first(tmp_path):
    accts = [account(x, {}) for x in ("a1", "b2", "c3", "d4")]
    state = {"server": {}, "status": {}, "accounts": accts,
             "settings": {"card_order": ["c3", "gone", "a1"]}}
    p = tmp_path / "state.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    # 저장 순서(c3, a1)가 앞, 나머지는 서버 순서(b2, d4), 지갑에 없는 라벨(gone)은 무시
    assert list(json.loads(r.stdout)) == ["c3", "a1", "b2", "d4"]


def test_drag_order_keeps_hidden_slots(tmp_path):
    L = ["a", "h", "b", "c"]
    cases = [
        [L, ["h"], "c", "a"],     # 맨 앞으로
        [L, ["h"], "a", None],    # 맨 뒤로(보이는 카드 뒤) - 숨긴 h 는 제자리
        [L, ["c"], "a", None],    # 마지막이 숨긴 계정이면 그 앞, 보이는 마지막 카드 뒤
        [L, [], "b", "a"],
    ]
    p = tmp_path / "cases.json"
    p.write_text(json.dumps(cases), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "ordermove"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [
        ["c", "a", "h", "b"],
        ["h", "b", "c", "a"],
        ["h", "b", "a", "c"],
        ["b", "a", "h", "c"],
    ]


def test_split_bar_parts(tmp_path):
    cases = [
        [{"Mac 직접": 40.2, "laptop": 18, "tiny": 0.01}, 14, 0.72],
        [{"Mac 직접": 10}, None, 0.3],        # 그 외를 모르면(기록 전) 미상 표시
        [{}, 0, 0],                           # 사용률 0 이면 막대 없음
        [{}, None, 0.4],                      # 출처를 하나도 모르면 미상(그 외로 칠하지 않음)
        # 측정(프록시 기록) 몫은 실선 이름 그대로, 토큰 추정은 " (추정)", 장부 추정은 " (장부 추정)"
        [{"mac · Orca": 30}, 5, 0.6, {"est": {"mac": 20}, "extSplit": {"pc · 원격": 3}}],
    ]
    p = tmp_path / "cases.json"
    p.write_text(json.dumps(cases), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "split"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    full, unknown, empty, allunknown, mixed = json.loads(r.stdout)
    assert "mac · Orca <b>30%</b>" in mixed and "mac (추정) <b>20%</b>" in mixed
    assert "pc · 원격 (장부 추정) <b>3%</b>" in mixed and "그 외 <b>2%</b>" in mixed
    assert mixed.index("mac · Orca") < mixed.index("mac (추정)") < mixed.index("장부 추정")
    assert mixed.count("repeating-linear-gradient") >= 4      # 추정 두 종류는 빗금(막대+범례)
    assert "출처 미상 <b>40%</b>" in allunknown and "그 외" not in allunknown
    assert "Mac 직접 <b>40%</b>" in full and "laptop <b>18%</b>" in full and "그 외 <b>14%</b>" in full
    assert "tiny" not in full                 # 0.05%p 미만은 빼고 그린다
    assert full.index("Mac 직접") < full.index("laptop") < full.index("그 외")
    assert "그 외 모름" in unknown
    assert empty == ""


def test_split_legend_leaves_out_zero_percent(tmp_path):
    some, none = run_mode(tmp_path, [[{"mac": 12, "laptop": 0.3}, 0.2, 0.12],
                                     [{"mac": 0.2, "laptop": 0.4}, 0, 0.01]], "split")
    bar, legend = some.split('class="split-lg"')
    assert "laptop 1% 미만" in bar and "그 외 1% 미만" in bar     # 막대에는 남는다
    assert "mac <b>12%</b>" in legend and "laptop" not in legend and "그 외" not in legend
    assert "laptop 1% 미만" in none and "split-lg" not in none     # 전부 작으면 범례가 없다
    assert "<b>0%</b>" not in some + none


def detail(kind: str, sec: int) -> dict:
    now = int(time.time())
    win = {"reset": now + 3600, "active": True, "peak": 0.4, "requests": 3, "sessions": 1, "hit_at": None, "cost": 1.0,
           "input": 1, "output": 1, "cache_create": 0, "cache_read": 0, "external_pct": 0, "origin_pct": {"mac": 40}}
    ses = {"session": "abcdef0123456789", "start": now - 600, "end": now, "origin": "mac", "project": "api", "models": {"claude-opus-5-5": 1},
           "requests": 3, "input": 1, "output": 1, "cache_create": 0, "cache_read": 0, "cost": 1.0, "limit_errors": 0}
    return {"window_kind": kind, "window_sec": sec, "windows": [win], "sessions": [ses], "sessions_total": 1, "top_cache": None,
            "summary": {"requests": 3, "sessions": 1, "cost": 1.0}, "plan": {"usd": 1200, "month_cost": 12345.6, "multiple": 10.3},
            "insights": {"tokens_per_pct": 1000, "external_share": 0.1, "cache_read_share": 0.5, "limit_hits": 0}}


def test_detail_names_the_window_it_measures(tmp_path):
    out = run_mode(tmp_path, {"dets": [detail("7d", 7 * 86400), detail("5h", 5 * 3600)], "usd": []}, "detail")["dets"]
    week, five = out
    assert "7d 창 1%당 토큰" in week["insights"] and "끝난 7d 창" in week["insights"]
    assert "5h" not in week["insights"] and "5시간" not in week["insights"]
    assert "5h 창 1%당 토큰" in five["insights"] and "끝난 5h 창" in five["insights"]
    span = lambda h: re.search(r'<td class="tm">([^<]*)', h["windows"]).group(1)
    assert len(re.findall(r"\d+/\d+", span(week))) == 2         # 7일 창은 끝 날짜도 있어야 읽힌다
    assert len(re.findall(r"\d+/\d+", span(five))) == 1
    assert "7일 프리미엄 (7f)" in week["tiles"] and "Opus" not in week["tiles"]


def test_detail_tables_carry_labels_for_the_stacked_layout(tmp_path):
    """폰 폭에서는 머리글이 숨고 칸의 data-k 가 이름이 된다. 이름 없는 칸이 생기면 값의 뜻을 알 수 없다."""
    out = run_mode(tmp_path, {"dets": [detail("5h", 5 * 3600)], "usd": []}, "detail")["dets"][0]
    for table in (out["windows"], out["sessions"]):
        heads = re.findall(r"<th>([^<]*)</th>", table)
        cells = re.findall(r"<td([^>]*)>", table)
        assert len(heads) == len(cells)
        for th, td in zip(heads, cells):
            key = re.search(r'data-k="([^"]*)"', td)
            assert (th.startswith(key.group(1)) if key else re.search(r'class="(tm|dt-task)"', td)), (th, td)
    assert "abcdef01" in out["sessions"]
    phone = (APP_JS.parent / "app.css").read_text(encoding="utf-8").split("@media (max-width:680px)")[1].split("@media")[0]
    assert "content:attr(data-k)" in phone and ".dt-table>thead{display:none}" in phone
    assert ".dt-table>tbody>tr>td.tm{max-width:none}" in phone      # 구간 끝 시각과 세션 ID 를 자르지 않는다


def test_money_has_thousands_separators(tmp_path):
    out = run_mode(tmp_path, {"dets": [detail("5h", 5 * 3600)], "usd": [0, 99.994, 100, 1234.5, 1234567]}, "detail")
    assert out["usd"] == ["$0.00", "$99.99", "$100", "$1,235", "$1,234,567"]
    assert "$12,346" in out["dets"][0]["tiles"] and "구독료 $1,200" in out["dets"][0]["tiles"]


def test_card_names_7f_like_the_detail(tmp_path):
    a = account("main", {"7d": {"utilization": 0.1, "reset": int(time.time()) + 86400, "status": "allowed"}})
    html = render_cards(tmp_path, [a])["main"]
    assert 'title="7일 프리미엄 (7f)"' in html                   # 카드의 7f 도 상세와 같은 이름


def test_gpt_card_with_other_windows(tmp_path):
    reset = int(time.time()) + 6 * 86400
    def body(windows):
        p = {"id": "openai", "kind": "openai", "name": "GPT", "connected": True, "usage_at": 1, "usage": {"windows": windows}}
        return render_providers(tmp_path, [p])["openai"]
    week = body({"7d": {"used_pct": 37, "reset_at": reset}})
    five, seven = week.split('<span class="mk">7d</span>')
    assert "해당 없음 (주간 한도만)" in five and "%</span>" not in five and "37%" in seven
    month = body({"30d": {"used_pct": 12, "reset_at": reset}})
    assert "30d" in month and "12%" in month and "5h" not in month and "7d" not in month
    both = body({"1d": {"used_pct": 5, "reset_at": reset}, "7d": {"used_pct": 37, "reset_at": reset}})
    assert "1d" in both and "7d" in both and "주간 한도만" not in both     # 다른 한도가 함께 있다


def test_external_estimate_spreads_over_buckets(tmp_path):
    # 15분 칸, 1%당 1000토큰. 0분 10% -> 30분 25%: 15%p 증가 중 이 맥 토큰 5000(=5%p),
    # 나머지 10%p = 10000토큰을 두 칸에 5000씩. 다른 창(r 다름)으로 넘어가는 점은 계산하지 않는다.
    b = 900_000
    state = {"bsec": b, "perPct": 1000,
             "hist": [{"at": 0, "u": 0.10, "r": 1}, {"at": 2 * b, "u": 0.25, "r": 1},
                      {"at": 3 * b, "u": 0.02, "r": 2}],
             "buckets": [{"at": 0, "tokens": 5000}]}
    p = tmp_path / "ext.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "ext"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"0": 5000, str(b): 5000}


def render_services(tmp_path: Path, svc: list[dict]) -> dict[str, str]:
    p = tmp_path / "svc.json"
    p.write_text(json.dumps({"svc": svc, "accs": [{"label": "alpha"}, {"label": "beta"}]}), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "services"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_service_menu_fallback_toggle(tmp_path):
    on = render_services(tmp_path, [{"name": "memsvc", "label": "alpha", "state": "ok", "fallback": True}])
    off = render_services(tmp_path, [{"name": "memsvc", "label": "alpha", "state": "ok", "fallback": False}])
    assert "memsvc: alpha ↻</summary>" in on["write"]
    assert "memsvc: alpha</summary>" in off["write"]
    import re
    tog = re.search(r'<button[^>]*data-act="svc-fb"[^>]*>', on["write"]).group(0)
    assert 'data-svc="memsvc"' in tog and 'data-on="0"' in tog and 'aria-checked="true"' in tog
    assert "data-needs-write" in tog and "disabled" not in tog
    tog_off = re.search(r'<button[^>]*data-act="svc-fb"[^>]*>', off["write"]).group(0)
    assert 'data-on="1"' in tog_off and 'aria-checked="false"' in tog_off
    tog_read = re.search(r'<button[^>]*data-act="svc-fb"[^>]*>', on["read"]).group(0)
    assert "disabled" in tog_read
    assert "429 때 폴백 순서 적용" in on["write"]


def render_proxy(tmp_path: Path, px) -> dict:
    p = tmp_path / "px.json"
    p.write_text(json.dumps({"px": px, "accs": [{"label": "alpha"}, {"label": "beta"}], "now": 1000}),
                 encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "proxy"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_proxy_button(tmp_path):
    px = {"installed": True, "proxy": "up", "epoch": "e1", "version": 5, "label": "alpha", "reason": "use",
          "status": {"peers": {"pc-a": {"last_seen": 995, "acked_epoch": "e1", "acked": 5},
                               "pc-b": {"last_seen": 999, "acked_epoch": "e1", "acked": 3},
                               "pc-c": {"last_seen": 100, "acked_epoch": "e1", "acked": 5}}}}
    out = render_proxy(tmp_path, px)
    w = out["write"]
    assert "전역: alpha" in w
    assert "pc-a: 적용 완료" in w and "pc-b: 대기" in w and "pc-c: 연결 끊김" in w   # 색만이 아니라 글자로
    assert 'data-act="proxy-use" data-l="beta" data-needs-write>' in w
    assert 'data-l="alpha" disabled aria-current="true"' in w                    # 지금 계정은 못 누름
    assert 'data-l="beta" data-needs-write disabled' in out["read"]             # 편집 모드 밖
    named = render_proxy(tmp_path, dict(px, names={"pc-a": "desk"}))["write"]
    assert "desk: 적용 완료" in named and "pc-a: " not in named and "pc-b: 대기" in named   # 별칭 표에 있는 기기만 바꿈
    assert render_proxy(tmp_path, {"installed": False})["write"] == ""          # 미설치면 숨김
    assert render_proxy(tmp_path, dict(px, proxy="down"))["write"] == ""     # 응답 없음이면 숨김(스펙 3절)


def render_providers(tmp_path: Path, provs: list[dict]) -> dict[str, str]:
    p = tmp_path / "provs.json"
    p.write_text(json.dumps(provs), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS), str(APP_JS), str(p), "providers"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_second_gpt_slot_renders_by_kind(tmp_path):
    usage = {"windows": {"5h": {"used_pct": 8, "reset_at": int(time.time()) + 600},
                         "7d": {"used_pct": 61, "reset_at": int(time.time()) + 86400}}}
    out = render_providers(tmp_path, [
        {"id": "openai-2", "kind": "openai", "name": "GPT 2", "vendor": "OpenAI",
         "connected": True, "email": "b@example.com", "usage": usage,
         "usage_at": int(time.time())},
        {"id": "openai-2b", "kind": "openai", "name": "GPT 2", "vendor": "OpenAI",
         "connected": False, "login_pending": False},
    ])
    card = out["openai-2"]
    assert "p:openai-2:5h" in card and "p:openai-2:7d" in card   # 종류(openai)로 5h·7d 창
    assert "p-openai" in card                                   # 로고도 종류 기준
    assert re.search(r'<a class="lbl" href="#/provider/openai-2"[^>]*>GPT 2</a>', card)
    assert 'data-p="openai-2" data-n="GPT 2"' in card            # 해제 확인창에 칸 이름
    pending = render_providers(tmp_path, [
        {"id": "openai-2", "kind": "openai", "name": "GPT 2", "vendor": "OpenAI",
         "connected": False, "login_pending": True}])["openai-2"]
    assert 'data-act="prov-cancel" data-p="openai-2"' in pending   # 진행 중 로그인 취소
    join = out["openai-2b"]
    assert "GPT 2 계정 연결" in join and "p-openai" in join


def agy_view(**kw) -> dict:
    now = int(time.time())
    return {"id": "agy", "kind": "agy", "name": "Antigravity", "vendor": "Google", "connected": True,
            "usage_at": now - 7200, "usage_error": None, "refreshing": False,
            "usage": {"groups": [
                {"id": "gemini", "name": "Gemini Models",
                 "windows": {"5h": {"used_pct": 18, "reset_at": now + 600}, "7d": {"used_pct": 37, "reset_at": now + 86400}}},
                {"id": "3p", "name": "Claude and GPT <models>",
                 "windows": {"5h": {"used_pct": 0}, "7d": {"used_pct": None}}}]}, **kw}


def test_agy_card_two_groups(tmp_path):
    card = render_providers(tmp_path, [agy_view()])["agy"]
    for key in ("p:agy:gemini:5h", "p:agy:gemini:7d", "p:agy:3p:5h"):
        assert key in card
    assert "18%" in card and "37%" in card
    assert "초기화 -" in card and "확인 불가" in card                 # 초기화 시각 없음 · 비율 없음
    assert "&lt;models&gt;" in card and "<models>" not in card
    assert "prov-login" not in card and "prov-logout" not in card
    assert "마지막 정상" not in card
    assert "조회 중" in render_providers(tmp_path, [agy_view(refreshing=True)])["agy"]


def test_agy_card_failures(tmp_path):
    for code, label in (("agy_missing", "미설치"), ("agy_login", "로그인 필요"),
                        ("agy_timeout", "시간 초과"), ("agy_format", "형식 오류"), ("agy_failed", "조회 실패")):
        err = {"code": code, "message": "m-" + code, "at": int(time.time())}
        old = render_providers(tmp_path, [agy_view(usage_error=err)])["agy"]
        assert label in old and "m-" + code in old
        assert "18%" in old and "마지막 정상 값" in old and "2시간 전" in old
        assert ("<code>agy login</code>" in old) is (code == "agy_login")
        new = render_providers(tmp_path, [agy_view(usage_error=err, usage=None, usage_at=None)])["agy"]
        assert label in new and "마지막 정상 값" not in new


# ---------------------------------------------------------------- 갱신 버튼 - 뒤에서 도는 수집의 결과 알림

HARNESS_REFRESH = HERE / "web_refresh.js"


def run_steps(tmp_path: Path, steps: list[dict]) -> dict:
    p = tmp_path / "steps.json"
    p.write_text(json.dumps(steps), encoding="utf-8")
    r = subprocess.run(["node", str(HARNESS_REFRESH), str(APP_JS), str(p)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def st(running=(), failed=(), gpt=None, grok=None) -> dict:
    """서버 상태. running = 수집 중인 라벨, failed = 마지막 조회가 실패한 라벨."""
    def prov(pid, name, over):
        return {"id": pid, "kind": pid, "name": name, "vendor": "v", "connected": True, "usage": None,
                "usage_at": int(time.time()), "usage_error": None, "refreshing": False, **(over or {})}
    return {"server": {"fake": True}, "status": {}, "settings": {},
            "accounts": [account("a", {}), account("b", {})],
            "refreshing": bool(running), "refreshing_labels": list(running),
            "refresh_failed": list(failed),
            "providers": [prov("openai", "GPT", gpt), prov("xai", "Grok", grok)]}


def texts(out: dict) -> list[str]:
    return [t["text"] for t in out["toasts"]]


START = {"ok": True, "started": True, "refreshing": True}
MERGED = {"ok": True, "started": False, "refreshing": True}
ERR = {"usage_error": {"code": "http_401", "message": "HTTP 401", "at": 1}}


@pytest.mark.parametrize("click", [{"act": "usage", "l": "b"}, {"id": "btn-refresh"}])
def test_refresh_not_started_is_not_reported_done(tmp_path, click):
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(running=["a"]), "reply": {**START, "targets": ["a"]}, "click": {"act": "usage", "l": "a"}},
        {"reply": MERGED, "click": click},
        {"tick": 1}, {"state": st(), "tick": 2}])
    assert "다른 갱신 진행 중" in texts(out)[0]
    assert texts(out)[1:] == ["a 갱신 완료"]          # 앞선 a 는 끝까지 추적하고, 두 번째는 완료라 하지 않는다


def test_refresh_not_started_reenables_button(tmp_path):
    # 상세의 "지금 조회"는 카드와 달리 다시 그려지지 않을 수 있다
    out = run_steps(tmp_path, [{"state": st(running=["a"])},
                               {"reply": MERGED, "click": {"act": "usage", "l": "b"}}])
    assert out["disabled"] is False


def test_refresh_reports_failed_accounts(tmp_path):
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(running=["a", "b"]), "reply": {**START, "targets": ["a", "b"]}, "click": {"id": "btn-refresh"}},
        {"tick": 1}, {"state": st(failed=["b"]), "tick": 2},
        {"state": st(running=["b"]), "reply": {**START, "targets": ["b"]}, "click": {"act": "usage", "l": "b"}},
        {"tick": 1}, {"state": st(failed=["b"]), "tick": 2}])
    assert out["toasts"] == [{"text": "전체 갱신 일부 실패: b", "bad": True}, {"text": "b 갱신 실패: 사용률 응답 없음", "bad": True}]


@pytest.mark.parametrize("pid,name,key", [("openai", "GPT", "gpt"), ("xai", "Grok", "grok")])
def test_provider_refresh_failure_is_reported(tmp_path, pid, name, key):
    click = {"act": "prov-refresh", "p": pid}
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(**{key: {"refreshing": True}}), "reply": START, "click": click},
        {"tick": 1}, {"state": st(**{key: ERR}), "tick": 2},
        # 앞선 실패가 남아 있어도 이번 조회가 성공하면 완료다
        {"state": st(**{key: {**ERR, "refreshing": True}}), "reply": START, "click": click},
        {"tick": 1}, {"state": st(), "tick": 2}])
    assert out["toasts"] == [{"text": name + " 사용률 갱신 실패: HTTP 401", "bad": True},
                             {"text": name + " 사용률 갱신 완료", "bad": False}]


def test_provider_disconnected_while_refreshing(tmp_path):
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(gpt={"refreshing": True}), "reply": START, "click": {"act": "prov-refresh", "p": "openai"}},
        {"state": st(gpt={"connected": False}), "tick": 2}])
    assert not any("완료" in t for t in texts(out))


def test_overlapping_refreshes_are_all_tracked(tmp_path):
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(running=["a"]), "reply": {**START, "targets": ["a"]}, "click": {"act": "usage", "l": "a"}},
        {"state": st(running=["a"], gpt={"refreshing": True}), "reply": START,
         "click": {"act": "prov-refresh", "p": "openai"}},
        {"tick": 1}, {"state": st(running=["a"]), "tick": 2}, {"state": st(), "tick": 2}])
    assert texts(out) == ["GPT 사용률 갱신 완료", "a 갱신 완료"]


def test_refreshes_finishing_together_share_one_toast(tmp_path):
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(running=["a"]), "reply": {**START, "targets": ["a"]}, "click": {"act": "usage", "l": "a"}},
        {"state": st(running=["a"], gpt={"refreshing": True}), "reply": START,
         "click": {"act": "prov-refresh", "p": "openai"}},
        {"tick": 1}, {"state": st(gpt=ERR), "tick": 2}])
    assert len(out["toasts"]) == 1 and out["toasts"][0]["bad"] is True
    assert "a 갱신 완료" in texts(out)[0] and "GPT 사용률 갱신 실패: HTTP 401" in texts(out)[0]


def test_auto_provider_refresh_keeps_account_tracking(tmp_path):
    def live(**kw):
        return {**st(**kw), "server": {}}
    old = {"usage_at": 1}
    out = run_steps(tmp_path, [
        {"state": live()},
        {"state": live(running=["a"], gpt=old), "reply": {**START, "targets": ["a"]},
         "click": {"act": "usage", "l": "a"}},
        {"state": live(running=["a"], gpt={**old, "refreshing": True}), "auto": True},
        {"tick": 1}, {"state": live(running=["a"]), "tick": 2}, {"state": live(), "tick": 2}])
    assert "/api/providers/refresh" in out["posts"]
    assert texts(out) == ["a 갱신 완료"]


def test_late_state_from_before_start_does_not_finish_new_refresh(tmp_path):
    # GPT 를 추적하며 보낸 GET 의 응답이, 그 뒤에 시작한 계정 갱신의 POST 응답보다 늦게 온다
    gpt = {"act": "prov-refresh", "p": "openai"}
    out = run_steps(tmp_path, [
        {"state": st()},
        {"state": st(gpt={"refreshing": True}), "reply": START, "click": gpt},
        {"hold": True, "tick": 1},
        {"state": st(running=["a"], gpt={"refreshing": True}), "reply": {**START, "targets": ["a"]},
         "click": {"act": "usage", "l": "a"}},
        {"hold": False}, {"tick": 1},
        {"state": st(failed=["a"]), "tick": 1}])
    assert not any("a 갱신 완료" in t for t in texts(out))
    assert "a 갱신 실패" in texts(out)[0]


def test_header_time_ignores_failed_probe(tmp_path):
    state = st(failed=["b"])
    state["refreshed_at"] = None
    for acc, state_name, age in zip(state["accounts"], ("ok", "no_response"), (7200, 0)):
        acc["usage"]["state"] = state_name
        acc["usage_at"] = int(time.time()) - age
    out = run_steps(tmp_path, [{"state": state}])
    assert out["last"].startswith("2시간 전")


def test_auto_refresh_skips_only_open_menus(tmp_path):
    def named(label, gpt):
        s = st(gpt={"name": gpt})
        s["accounts"] = [account(label, {})]
        return s
    snaps = run_steps(tmp_path, [
        {"state": named("one", "P1"), "open": ""},
        {"state": named("two", "P2"), "open": "strip", "poll": True, "snap": "strip"},
        {"state": named("three", "P3"), "open": "menu", "poll": True, "snap": "menu"},
        {"state": named("four", "P4"), "open": "prov", "poll": True, "snap": "prov"},
        {"open": "", "toggle": True, "snap": "closed"}])["snaps"]
    assert "two" in snaps["strip"]["cards"]               # 숨긴 계정 줄을 펼쳐 둬도 카드는 갱신된다
    assert "two" in snaps["menu"]["cards"] and "three" not in snaps["menu"]["cards"]
    assert "P3" in snaps["prov"]["providers"] and "P4" not in snaps["prov"]["providers"]
    assert "P4" in snaps["closed"]["providers"]           # 미룬 갱신은 메뉴를 닫을 때 그린다


def test_scan_progress_shows_when_period_is_empty(tmp_path):
    day = {"date": time.strftime("%Y-%m-%d", time.localtime(time.time() - 20 * 86400)), "cost": 5, "entries": 1}
    def tok(days, scanning):
        return {"enabled": True, "scanning": scanning, "progress": {"done": 1, "total": 4}, "days": days,
                "total": {"entries": len(days)}, "models": []}
    def shown(days30, scanning):
        t = {"7": tok([], scanning), "30": tok(days30, scanning)}
        return run_steps(tmp_path, [{"state": st(), "open": "", "tok": t}, {"days": 7, "snap": "s"}])["snaps"]["s"]
    busy, first, idle = shown([day], True), shown([], True), shown([day], False)
    assert "스캔 중 (1/4)" in busy["tok-body"] and "첫 스캔" not in busy["tok-body"]
    assert "$5" in busy["kpi-30d"]                        # 30일 숫자는 남는다
    assert "첫 스캔 중 (1/4)" in first["tok-body"] and "$" not in first["kpi-30d"]
    assert "집계 기록 없음" in idle["tok-body"]


# ---------------------------------------------------------------- 추정 단가 표시

EST = {"estimated_from": "claude-opus-5"}


def tok_reply(back: int, model: str, **extra) -> dict:
    row = {"model": model, "entries": 1, "input": 10, "output": 5, "cache_create": 0, "cache_read": 0,
           "cost": 5, "unknown": 0, **extra}
    day = {**{k: v for k, v in row.items() if k not in ("model", "estimated_from")}, "models": [row],
           "date": time.strftime("%Y-%m-%d", time.localtime(time.time() - back * 86400))}
    return {"enabled": True, "scanning": False, "days": [day], "models": [row], "total": day}


EMPTY_TOK = {"enabled": True, "scanning": False, "days": [], "models": [], "total": {"entries": 0}}


def test_cost_area_names_estimated_models(tmp_path):
    est = tok_reply(0, "claude-opus-5-7", **EST)
    got = run_steps(tmp_path, [{"state": st(), "open": "", "tok": {"30": est}}, {"snap": "s"}])["snaps"]["s"]
    assert got["cost-est-hidden"] is False
    assert "추정 단가 포함" in got["cost-est"] and "Opus 5.7(Opus 5 단가로 계산)" in got["cost-est"]
    assert "추정 (Opus 5 단가)" in got["tok-models"]       # 툴팁이 아니라 글자로 - 터치에서도 보인다
    assert "추정 단가 포함" in got["tok-body"]              # 그날 막대의 설명


def test_estimate_names_are_escaped(tmp_path):
    bad = tok_reply(0, "claude-x<img>", estimated_from="claude-y<img>")
    got = run_steps(tmp_path, [{"state": st(), "open": "", "tok": {"30": bad}}, {"snap": "s"}])["snaps"]["s"]
    assert "추정" in got["cost-est"] and "추정" in got["tok-models"]
    assert "<img" not in got["cost-est"] + got["tok-models"]


def test_estimate_outside_chart_period_still_marks_30d_number(tmp_path):
    # 그래프를 7일로 좁혀도 30일 숫자에는 추정 금액이 들어 있다
    old = tok_reply(20, "claude-opus-5-7", **EST)
    for week in (EMPTY_TOK, tok_reply(0, "claude-opus-5-6")):
        got = run_steps(tmp_path, [{"state": st(), "open": "", "tok": {"30": old, "7": week}},
                                   {"days": 7, "snap": "s"}])["snaps"]["s"]
        assert got["cost-est-hidden"] is False and "Opus 5.7" in got["cost-est"]
        assert "추정" not in got["tok-models"]


def test_no_estimate_leaves_cost_area_unchanged(tmp_path):
    got = run_steps(tmp_path, [{"state": st(), "open": "", "tok": {"30": tok_reply(0, "claude-opus-5-6")}},
                               {"snap": "s"}])["snaps"]["s"]
    assert got["cost-est-hidden"] is True and got["cost-est"] == ""
    assert "추정" not in got["tok-models"] + got["tok-body"]


@pytest.mark.parametrize("estimated", [True, False])
def test_account_detail_marks_estimates(tmp_path, estimated):
    model = "claude-opus-5-7" if estimated else "claude-opus-5-6"
    extra = EST if estimated else {}
    use = {"requests": 1, "input": 10, "output": 5, "cache_create": 0, "cache_read": 0, "cost": 5.0}
    now = int(time.time())
    acct = {"ok": True, "label": "a", "days": 7, "summary": {**use, "sessions": 1},
            "sessions": [{**use, "session": "s1", "project": "p", "origin": "o", "via": None, "start": now - 60,
                          "end": now, "models": {model: 1}, "limit_errors": 0, "branch": None, "title": None}],
            "models": [{**use, "model": model, **extra}], "projects": [], "origins": [], "limits": [],
            "show_titles": False, "history": [], "windows": [], "window_kind": "5h", "window_sec": 18000,
            "insights": {"external_share": None, "cache_read_share": None, "limit_hits": 0},
            "ext_attr": {}, "tracking_since": now - 60, "bucket_sec": 900, "buckets": [],
            "plan": {"usd": None, "month_cost": 5.0, "multiple": None},
            "estimated": {model: EST["estimated_from"]} if estimated else {},
            "requests": [{**use, "at": now, "model": model, **extra}]}
    got = run_steps(tmp_path, [{"state": st(), "open": "", "acct": acct}, {"row": "s1", "snap": "s"}])["snaps"]["s"]["detail"]
    assert "이번 달 API 환산" in got and "캐시 쓰기" in got      # 상세와 요청 목록이 실제로 그려졌다
    if estimated:
        assert "추정 단가 포함: Opus 5.7(Opus 5 단가로 계산)" in got
        assert got.count("추정 (Opus 5 단가)") == 2             # 모델별 막대와 요청 줄
    else:
        assert "추정 단가" not in got and "추정 (Opus" not in got


# ---------------------------------------------------------------- 읽기와 전환의 순서

def net(case: str) -> dict:
    r = subprocess.run(["node", str(HERE / "web_net.js"), str(APP_JS), case], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


A, B, C = ({"a": "active", "b": "", "c": ""}, {"a": "", "b": "active", "c": ""}, {"a": "", "b": "", "c": "active"})
B_PENDING = {"a": "active", "b": "pending", "c": ""}


@pytest.mark.parametrize("case, want", [
    ("unchanged", {"first": None, "asked": [True, True], "rewrites": 0, "after": C}),
    ("late_read", {"asked": True, "switched": B, "after": B, "reread": 1}),
    ("pending", {"during": B_PENDING, "said": 0, "text": True, "slow": True, "after": B, "toast": 1}),
    ("failed", {"partly": [B, True, False], "unsure": True, "after": A, "note": True, "toast": True, "next": C}),
    ("answer_lost", {"after": B, "said": True, "wrong": False}),
    ("list_unread", {"said": True, "wrong": False, "after": B}),
    ("queued", {"during": B_PENDING, "sent": 0, "text": True, "sentAfter": 1, "after": B}),
    ("queue_expired", {"sent": 0, "after": A, "note": True}),
    ("other_period", {"bad": True, "healed": "", "reread": 1, "late": ""}),
    ("detail_wakes", {"asked": 1, "marked": True, "then": True}),
    ("rest_failed", {"asked": 1, "again": 2, "waiting": False, "marked": True, "toast": True}),
    ("booted", {"drawn": A, "before": 0, "after": 1, "inm": True}),
    ("stale", {"timers": 1, "before": 1, "after": 2, "now": B}),
])
def test_screen_order(case, want):
    assert net(case) == want


@pytest.mark.parametrize("case, want", [
    ("pushed", {"asking": True, "shown": True, "done": "a 갱신 완료", "reads": 0, "since": [1, 2, 3]}),
    ("pushed_late", {"after": B, "again": 3, "next": C}),
    ("poll_behind", {"after": B, "restarted": C, "gone": C}),
    ("push_lost", {"early": 0, "gaps": [2000, 4000, 8000], "before": 3, "healed": 2, "polls": True}),
    ("push_hidden", {"used": True, "cut": True, "back": 1, "idle": False, "woke": True}),
    ("known", {"shown": True, "button": False,
               "said": "전체 갱신: 새로 조회할 계정 없음, 방금 지나간 요청의 값 1개, 60초 내 조회 1개, 토큰 무효 1개"}),
    ("age_only", {"quiet": 0, "text": "2초 전", "moved": True, "swaps": 1}),
])
def test_pushed_state(case, want):
    assert net(case) == want


def test_card_names_windows_older_than_the_card(tmp_path):
    now = int(time.time())
    w = {"utilization": 0.5, "reset": now + 900, "status": "allowed"}

    def card(**premium):
        a = account("a", {"5h": {**w, "at": now}, "7d": {**w, "at": now}, "7d_oi": {**w, **premium}})
        a["usage"]["source"], a["usage_at"] = "proxy", now
        return render_cards(tmp_path, [a])["a"]
    assert "7f 값 <b data-ago" in card(at=now - 3 * 3600) and "3시간 전" in card(at=now - 3 * 3600)
    assert "7f 값 <b>시각 모름</b>" in card()
    assert "7f 값" in card(at=now - 30) and "7f 값" not in card(at=now)


def test_screen_survives_one_dead_source():
    out = net("one_dead")
    assert out["quiet"] == "" and out["healed"] == "" and out["drawn"] == C
    assert "출처 2분 전 값" in out["note"]


def test_old_answer_is_named_when_the_server_cannot_refresh():
    out = net("stuck")
    assert "서비스 10분 전 값" in out["note"] and out["healed"] == ""


def test_known_period_is_shown_with_its_age_when_it_cannot_be_read():
    out = net("known_period")
    assert out["differ"] and out["same"] and "비용 5분 전 값" in out["note"] and "30일" not in out["note"]


def test_hidden_tab_is_quiet():
    out = net("hidden")
    assert out["asleep"] == 0 and out["awake"] >= 4


def test_detail_shows_known_value_with_its_time():
    assert net("detail_cached") == {"pre": 1, "low": True, "at_once": True, "marked": True, "then": True, "cleared": True}
