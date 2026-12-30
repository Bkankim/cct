"""리포 규칙 시험 - AGENTS.md 와 README 에 말로만 있던 규칙 가운데 기계가 볼 수 있는 것.

규칙마다 check_* 함수가 어긴 곳의 목록을 돌려준다. 시험은 둘이다.
- test_repo_follows: 지금 리포에서 목록이 비어 있다.
- test_breaking_it_is_caught: 리포 사본을 일부러 어기면 목록이 비지 않는다(늘 통과하는 검사를 막는다).

실행: uv run --with pytest pytest tests/repo_test.py -q
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
CI = ".github/workflows/test.yml"


REAL_TOKEN = re.compile(r"sk-ant-[a-z0-9]+-[A-Za-z0-9_-]{60,}")
PERSONAL = [re.compile(r) for r in (
    r"(?:/Users|/home|[A-Z]:\\+Users)[/\\]+(?!(?:you|x|runner|user|me|demo|fixture)\b)[A-Za-z][\w.-]*",
    r"[\w.%+-]+@(?!example\.com|Example\.com|x\.ai)[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|kr|io|ai|dev)\b",
    r"\b[\w-]+\.(?!(?:tail|t|example)\.ts\.net)[\w-]+\.ts\.net")]


def read(root: Path, name: str) -> str:
    return (root / name).read_text(encoding="utf-8")


def tracked(root: Path) -> list[str]:
    """git 이 추적하는 파일. 사본(.git 없음)은 있는 파일 전부. -z 가 없으면 한글 이름이 따옴표로 묶여 빠진다."""
    if (root / ".git").exists():
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
        return [n for n in os.fsdecode(out).split("\0") if n and (root / n).is_file()]
    return [str(p.relative_to(root)) for p in sorted(root.rglob("*")) if p.is_file()]


def texts(root: Path) -> list[tuple[str, str]]:
    """모든 파일을 글로 읽는다. 확장자나 이진 여부로 거르면 토큰이 든 파일이 빠질 수 있다."""
    return [(n, (root / n).read_bytes().decode("utf-8", "replace")) for n in tracked(root)]


def code_blocks(text: str) -> list[list[str]]:
    """코드 블록마다 명령 줄(주석과 빈 줄 제외)."""
    out = []
    for block in re.findall(r"^```[^\n]*\n(.*?)^```", text, re.M | re.S):
        lines = [re.sub(r"(^|\s+)#.*$", "", ln).rstrip() for ln in block.splitlines()]
        out.append([ln for ln in lines if ln])
    return out


# ---------------------------------------------------------------- 규칙

def check_claude_md(root: Path) -> list[str]:
    """지침의 실물은 AGENTS.md 하나이고 CLAUDE.md 는 그것을 임포트하는 한 줄이다."""
    body = read(root, "CLAUDE.md").strip()
    return [] if body == "@AGENTS.md" else ["CLAUDE.md 가 임포트 한 줄이 아니다"]


def check_reserved_labels(root: Path) -> list[str]:
    """서브커맨드 이름은 라벨이 될 수 없다. cct.sh 의 명령 분기와 예약어, 서버, 화면의 목록이 모두 같다."""
    sh = read(root, "cct.sh")
    dispatch = sh.split("\ncct() {", 1)[1]
    commands = {name for names in re.findall(r"^    ([a-z|-]+)\)", dispatch, re.M)
                for name in names.split("|") if "-" not in name}      # 하이픈은 라벨 문자가 아니라 겹칠 수 없다
    body = sh.split("_cct_reserved_label() {", 1)[1].split("return 0", 1)[0]
    lists = {"cct.sh _cct_reserved_label": set(re.search(r"in ([a-z|]+)\)", body)[1].split("|"))}
    server = read(root, "dashboard/server.py").split("\nRESERVED = {", 1)[1].split("}", 1)[0]
    lists["dashboard/server.py RESERVED"] = set(re.findall(r'"([a-z]+)"', server))
    app = read(root, "dashboard/web/app.js").split("var RESERVED = [", 1)[1].split("]", 1)[0]
    lists["dashboard/web/app.js RESERVED"] = set(re.findall(r"'([a-z]+)'", app))
    return ["%s: %s" % (name, sorted(got ^ commands)) for name, got in lists.items() if got != commands]


def check_stdlib_only(root: Path) -> list[str]:
    """프록시와 대시보드 서버는 표준 라이브러리만 쓴다."""
    out = []
    for name in ["cct-proxy.py", *(n for n in tracked(root) if re.fullmatch(r"dashboard/[^/]+\.py", n))]:
        text = read(root, name)
        for node in ast.walk(ast.parse(text)):
            mods = ([a.name for a in node.names] if isinstance(node, ast.Import)
                    else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [])
            out += ["%s:%d: %s" % (name, node.lineno, m) for m in mods
                    if m.split(".")[0] not in sys.stdlib_module_names]
        if re.search(r"^# dependencies = \[\s*[^\]\s]", text, re.M):
            out.append(name + ": dependencies")
    return out


def check_no_external_resources(root: Path) -> list[str]:
    """화면은 바깥 주소에서 아무것도 불러오지 않는다(글꼴, 스크립트, 그림, 요청)."""
    load = re.compile(r"""(?:<(?:script|link|img|iframe|source)\b[^>]*?(?:src|href)\s*=\s*["']?|url\(\s*["']?|@import\s+["']?"""
                      r"""|(?:fetch|import|EventSource|WebSocket)\(\s*["'`])\s*((?:https?:|wss?:)?//[^"'`)\s>]+)""", re.I)
    return ["%s: %s" % (n, m) for n, t in texts(root) if n.startswith("dashboard/web/") for m in load.findall(t)]


def check_client_pattern(root: Path) -> list[str]:
    """프록시가 적는 클라이언트 이름의 형식과 대시보드가 받는 형식이 같다."""
    a = re.search(r"^CLIENT_RE = (re\.compile\(.*?\))", read(root, "cct-proxy.py"), re.M)[1]
    b = re.search(r"^PROXY_CLIENT_RE = (re\.compile\(.*?\))", read(root, "dashboard/server.py"), re.M)[1]
    return [] if a == b else ["%s != %s" % (a, b)]


def check_readme_pair(root: Path) -> list[str]:
    """README.md 와 README.en.md 는 절 구성, 코드 블록의 명령, 표의 줄 수가 같다."""
    def shape(name: str) -> list:
        text = read(root, name)
        prose = re.sub(r"^```.*?^```", "", text, flags=re.M | re.S)
        out: list = []
        for sec in re.split(r"^(?=#{1,6} )", prose, flags=re.M)[1:]:
            out.append((sec.split(" ", 1)[0], len(re.findall(r"^\|", sec, re.M)), len(re.findall(r"^- ", sec, re.M))))
        return out + code_blocks(text)
    ko, en = shape("README.md"), shape("README.en.md")
    if len(ko) != len(en):
        return ["절이나 코드 블록 수: %d != %d" % (len(ko), len(en))]
    return ["README.md %s != README.en.md %s" % (a, b) for a, b in zip(ko, en) if a != b]


def check_changelog(root: Path) -> list[str]:
    """CHANGELOG 의 첫 절은 Unreleased 이고 그 절은 영어다. 따옴표나 백틱으로 옮긴 화면 글자는 한글이어도 된다."""
    text = read(root, "CHANGELOG.md")
    first = re.search(r"^## (.*)$", text, re.M)
    out = [] if first and first[1].startswith("Unreleased") else ["CHANGELOG.md: 첫 절이 Unreleased 가 아니다"]
    text = re.split(r"^## ", text, flags=re.M)[1] if first else ""
    bare = re.sub(r"`[^`]*`|\"[^\"]*\"", lambda m: "\n" * m[0].count("\n"), text)
    return out + ["CHANGELOG.md 첫 절: " + ln.strip() for ln in bare.splitlines()
                  if re.search(r"[가-힣]", ln)]


def check_guide_targets(root: Path) -> list[str]:
    """AGENTS.md 가 가리키는 절과 파일은 있어야 하고, 금방 낡는 줄 번호로 코드를 가리키지 않는다."""
    text = read(root, "AGENTS.md")
    heads = {h.strip() for h in re.findall(r"^#{2,3} (.+)$", read(root, "README.md"), re.M)}
    guide = text.split("## README 길잡이", 1)[1].split("\n## ", 1)[0]
    out = ["없는 절: " + s for s in re.findall(r'"([^"]+)"', guide) if s not in heads]
    out += ["없는 파일: " + p for p in re.findall(r"`([\w./-]+\.(?:sh|py|md|js|yml))`", text) if not (root / p).is_file()]
    return out + ["줄 번호: " + m for m in re.findall(r"`[\w./-]+` \d+행", text)]


def check_commands_match_ci(root: Path) -> list[str]:
    """AGENTS.md 의 확인 명령을 CI 가 모두 돌리고, README 의 시험 절에도 있다. shellcheck 는 .sh 를 빠짐없이 본다."""
    guide = read(root, "AGENTS.md").split("## 확인 명령", 1)[1].split("\n## ", 1)[0]
    commands = re.findall(r"^- `(.+)`", guide, re.M)
    # 줄 전체가 그 명령일 때만 돌리는 것으로 본다(주석이나 다른 명령의 인자에 남은 글자는 아니다)
    ci = [re.sub(r"^(- )?run: ", "", ln.strip()) for ln in read(root, CI).splitlines()]
    readme = read(root, "README.md").split("\n## 시험", 1)[1].split("\n## ", 1)[0]
    out = ["CI 에 없음: " + c for c in commands if c not in ci]
    out += ["CI 단계를 건너뛸 수 있음: " + ln for ln in ci if re.match(r"(- )?(if|continue-on-error):", ln)
            and ln != "if: ${{ !cancelled() }}"]
    out += ["README 에 없음: " + c for c in commands if c not in readme]
    checked = set(" ".join(ln[11:] for ln in ci if ln.startswith("shellcheck ")).split())
    out += ["shellcheck 가 보지 않음: " + n for n in tracked(root) if n.endswith(".sh") and n not in checked]
    return out if commands else ["AGENTS.md 에서 확인 명령을 못 읽음"]


def check_no_real_token(root: Path) -> list[str]:
    """실제 토큰 모양(접두어 뒤 60자 이상)이 없다. 값은 적지 않고 자리만 알린다."""
    return ["%s:%d" % (n, t[:m.start()].count("\n") + 1) for n, t in texts(root) for m in REAL_TOKEN.finditer(t)]


def check_no_personal_trace(root: Path) -> list[str]:
    """개인 홈 경로, 예시가 아닌 메일 주소, 실제 테일넷 이름이 없다. 값은 적지 않고 자리만 알린다."""
    return ["%s:%d" % (n, t[:m.start()].count("\n") + 1)
            for n, t in texts(root) for r in PERSONAL for m in r.finditer(t)]


CHECKS = {f.__name__[6:]: f for f in (
    check_claude_md, check_reserved_labels, check_stdlib_only, check_no_external_resources,
    check_client_pattern, check_readme_pair, check_changelog, check_guide_targets, check_commands_match_ci,
    check_no_real_token, check_no_personal_trace)}


def broken(name: str, root: Path) -> list[str]:
    """어긴 곳의 목록. 실패 메시지는 CI 로그에 남으므로 토큰과 개인정보는 가린다."""
    out = CHECKS[name](root)
    for rx in (REAL_TOKEN, *PERSONAL):
        out = [rx.sub("<가림>", v) for v in out]
    return out


@pytest.mark.parametrize("name", CHECKS)
def test_repo_follows(name):
    assert broken(name, REPO) == []


# ---------------------------------------------------------------- 일부러 어긴 사본

HOME_PATH = "/Us" + "ers/somebody/work"            # 이 파일 자신이 걸리지 않게 나눠 적는다
MAIL = "somebody" + "@" + "corp.co.kr"
TOKEN = "sk-ant-" + "oat01-" + "A" * 90

BREAKS = [
    ("claude_md", "CLAUDE.md", "@AGENTS.md", "@AGENTS.md\n\n- 규칙 하나 더"),
    ("reserved_labels", "cct.sh", "refresh|fallback|proxy) return 0", "refresh|fallback) return 0"),
    ("reserved_labels", "cct.sh", "    active)   shift;", "    newcmd)   shift; return ;;\n    active)   shift;"),
    ("reserved_labels", "cct.sh", "    active)   shift;", "    newcmd) return 0 ;;\n    active)   shift;"),
    ("reserved_labels", "dashboard/server.py", '"use", "fallback", "proxy",', '"use", "fallback",'),
    ("reserved_labels", "dashboard/web/app.js", "'use','fallback','proxy'];", "'use','proxy'];"),
    ("stdlib_only", "cct-proxy.py", "import argparse", "import argparse\nimport requests"),
    ("stdlib_only", "dashboard/cells.py", "import math", "import math\nfrom numpy import array as np_array"),
    ("stdlib_only", "dashboard/server.py", "# dependencies = []", '# dependencies = ["httpx"]'),
    ("no_external_resources", "dashboard/web/index.html", 'src="app.js"', 'src="https://cdn.example.com/app.js"'),
    ("no_external_resources", "dashboard/web/app.css", "*{box-sizing", '@import "//fonts.example.com/a.css";\n*{box-sizing'),
    ("client_pattern", "dashboard/server.py", '[a-z0-9:._-]{1,32}$")   # cct-proxy.py', '[a-z0-9:._-]{1,64}$")   # cct-proxy.py'),
    ("readme_pair", "README.md", "\n## 시험", "\n## 새 절\n\n글\n\n## 시험"),
    ("readme_pair", "README.md", "bash install.sh\n", "bash install.sh --all\n"),
    ("readme_pair", "README.md", "| `cct active` |", "| `cct newcmd` | 새 명령 |\n| `cct active` |"),
    ("changelog", "CHANGELOG.md", "## Unreleased - local proxy", "## 1.0.0\n\n- x\n\n## Unreleased - local proxy"),
    ("changelog", "CHANGELOG.md", "- **Dashboard: faster refresh", "- 대시보드가 빨라졌다.\n- **Dashboard: faster refresh"),
    ("guide_targets", "README.md", "\n## 계정 폴백", "\n## 폴백"),
    ("guide_targets", "AGENTS.md", "`docs/proxy-plan.md`", "`docs/gone.md`"),
    ("guide_targets", "AGENTS.md", "\n## README 길잡이", "\n- `cct.sh` 65행\n\n## README 길잡이"),
    ("commands_match_ci", CI, "zsh -n cct.sh", "true"),
    ("commands_match_ci", CI, "zsh -n cct.sh", "# zsh -n cct.sh"),
    ("commands_match_ci", CI, "zsh -n cct.sh", "true # zsh -n cct.sh"),
    ("commands_match_ci", CI, " cct-fallback.sh", ""),
    ("commands_match_ci", CI, "      - name: Run static checks\n", "      - name: Run static checks\n        if: ${{ false }}\n"),
    ("commands_match_ci", "README.md", "uv run --with pytest pytest dashboard/tests -q", "pytest dashboard"),
    ("no_real_token", "docs/fallback-spike.md", "\n", "\n" + TOKEN + "\n"),
    ("no_personal_trace", "docs/fallback-spike.md", "\n", "\n" + HOME_PATH + "\n"),
    ("no_personal_trace", "docs/fallback-spike.md", "\n", "\n" + MAIL + "\n"),
    ("no_personal_trace", "docs/fallback-spike.md", "\n", "\nbox.realname" + ".ts.net\n"),
]


@pytest.fixture(scope="module")
def copy(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("repo") / "r"
    for name in tracked(REPO):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / name, root / name)
    return root


@pytest.mark.parametrize("name,path,old,new", BREAKS, ids=["%s-%d" % (b[0], i) for i, b in enumerate(BREAKS)])
def test_breaking_it_is_caught(copy, name, path, old, new):
    before = read(copy, path)
    assert old in before, "고칠 자리가 없다 - 시험을 지금 코드에 맞춘다"
    assert broken(name, copy) == []
    try:
        (copy / path).write_text(before.replace(old, new), encoding="utf-8")
        assert broken(name, copy) != []
    finally:
        (copy / path).write_text(before, encoding="utf-8")


def test_failure_message_hides_private_text(tmp_path):
    for name in ("README.md", "README.en.md", "CHANGELOG.md"):
        shutil.copyfile(REPO / name, tmp_path / name)
    text = read(tmp_path, "CHANGELOG.md").replace("\n- ", "\n- 한글 %s %s %s\n- " % (TOKEN, HOME_PATH, MAIL), 1)
    (tmp_path / "CHANGELOG.md").write_text(text, encoding="utf-8")
    text = read(tmp_path, "README.md").replace("bash install.sh\n", "bash install.sh %s\n" % TOKEN)
    (tmp_path / "README.md").write_text(text, encoding="utf-8")
    shown = "\n".join(broken("changelog", tmp_path) + broken("readme_pair", tmp_path))
    assert shown.count("<가림>") >= 3 and not [x for x in (TOKEN, HOME_PATH, MAIL) if x in shown]


@pytest.mark.parametrize("name", ["docs/메모.md", "sample.env", "이름만", "a\rb.md"])
def test_private_text_is_found_in_any_tracked_file(tmp_path, name):
    """실제 리포처럼 git 목록으로 읽을 때도 이름과 확장자 때문에 빠지는 파일이 없다."""
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(TOKEN + "\n" + HOME_PATH + "\n\0", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert check_no_real_token(tmp_path) == []            # 추적하지 않는 로컬 파일은 보지 않는다
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert check_no_real_token(tmp_path) == [name + ":1"]
    assert check_no_personal_trace(tmp_path) == [name + ":2"]


@pytest.mark.parametrize("folder", ["tests", "dashboard/tests"])
def test_home_is_temporary(folder, tmp_path):
    """시험 명령을 어느 폴더로 부르든 실제 HOME 이 보이지 않는다."""
    probe = tmp_path / "probe.py"
    probe.write_text("import os, pathlib\ndef pytest_collection_finish(session):\n"
                     "    print('HOME=' + str(pathlib.Path.home()), 'ENV=' + str(os.environ.get('CCT_ENV_FILE')))\n", "utf-8")
    env = {**os.environ, "HOME": "/nonexistent/real-home", "CCT_ENV_FILE": "/nonexistent/wallet", "PYTHONPATH": str(tmp_path)}
    env.pop("CI", None)
    out = subprocess.run([sys.executable, "-m", "pytest", "-p", "probe", "--collect-only", "-q", str(REPO / folder)],
                         capture_output=True, text=True, env=env, cwd=REPO, timeout=60).stdout
    assert "cct-test-home-" in out and "/nonexistent" not in out, out[-500:]


def test_every_check_has_a_break():
    assert {b[0] for b in BREAKS} == set(CHECKS)
