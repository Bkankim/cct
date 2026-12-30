#!/usr/bin/env bash
# cct 휴대용 Claude 계정 지갑 설치 — macOS / Linux / WSL2 공용. 멱등(여러 번 실행해도 안전).
#   로컬(clone):  bash install.sh
#   원격 한 줄:    curl -fsSL https://raw.githubusercontent.com/Bkankim/cct/main/install.sh | bash
set -eu

REPO_RAW="https://raw.githubusercontent.com/Bkankim/cct/main"
DEST="${HOME}/.claude"
mkdir -p "$DEST"

append_missing() {
  local file="$1" line="$2"
  if grep -qxF "$line" "$file" 2>/dev/null; then
    return
  fi
  if [ -s "$file" ] && [ "$(tail -c 1 "$file" | wc -l | tr -d ' ')" -eq 0 ]; then
    printf '\n' >> "$file" || return 1
  fi
  printf '%s\n' "$line" >> "$file"
}

append_wallet_ignores() {
  local file="$1" pattern
  for pattern in \
    "tokens.env" \
    ".claude/tokens.env" \
    "tokens.env.bak" \
    ".claude/tokens.env.bak" \
    "tokens.env.tmp.*" \
    ".claude/tokens.env.tmp.*" \
    "tokens.env.lock/" \
    ".claude/tokens.env.lock/" \
    "tokens.env.fallback/" \
    ".claude/tokens.env.fallback/"
  do
    append_missing "$file" "$pattern" || return 1
  done
}

# 런처 확보: 실제 실행 중인 스크립트 파일 옆에 cct.sh가 있으면 복사(clone 모드).
# curl|bash처럼 stdin으로 실행되면 BASH_SOURCE가 비므로 → 원격 다운로드 (cwd의 엉뚱한 cct.sh 회피)
INSTALL_SOURCE="${BASH_SOURCE[0]-}"
SRC_DIR=""
[ -n "$INSTALL_SOURCE" ] && [ -f "$INSTALL_SOURCE" ] &&
  SRC_DIR="$(cd "$(dirname "$INSTALL_SOURCE")" 2>/dev/null && pwd || echo "")"
# 폴백 헬퍼 확보: cct 가 띄운 claude 에 --settings 로만 붙는 apiKeyHelper·StopFailure 훅.
# 새 런처가 이 파일을 부르므로 런처를 바꾸기 **전에** 설치한다. 실패하면 런처를 건드리지 않고 중단한다.
# ~/.claude/settings.json 에는 아무것도 더하지 않는다(cct 밖 claude 에 영향 없게).
FALLBACK="$DEST/cct-fallback.sh"
FALLBACK_TMP=""
FALLBACK_TMP_OWNED=0
if [ -e "$FALLBACK" ] || [ -L "$FALLBACK" ]; then
  if [ ! -f "$FALLBACK" ] || [ -L "$FALLBACK" ]; then
    echo "❌ 폴백 헬퍼 경로가 일반 파일이 아닙니다: $FALLBACK" >&2
    exit 1
  fi
fi
cleanup_fallback_tmp() {
  if [ "$FALLBACK_TMP_OWNED" -eq 1 ] && [ -n "$FALLBACK_TMP" ] &&
    [ -f "$FALLBACK_TMP" ] && [ ! -L "$FALLBACK_TMP" ]; then
    rm -f "$FALLBACK_TMP"
  fi
}
abort_fallback_install() {
  cleanup_fallback_tmp
  trap - EXIT HUP INT TERM
  exit 1
}
trap cleanup_fallback_tmp EXIT
trap abort_fallback_install HUP INT TERM
FALLBACK_TMP="$(umask 077; mktemp "$DEST/.cct-fallback.sh.install.XXXXXX")"
case "$FALLBACK_TMP" in
  "$DEST"/.cct-fallback.sh.install.??????) ;;
  *)
    echo "❌ 안전한 폴백 헬퍼 임시 파일을 만들지 못했습니다." >&2
    exit 1
    ;;
esac
if [ ! -f "$FALLBACK_TMP" ] || [ -L "$FALLBACK_TMP" ]; then
  echo "❌ 폴백 헬퍼 임시 경로가 일반 파일이 아닙니다." >&2
  exit 1
fi
FALLBACK_TMP_OWNED=1
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/cct-fallback.sh" ]; then
  if ! cp "$SRC_DIR/cct-fallback.sh" "$FALLBACK_TMP"; then
    echo "❌ 폴백 헬퍼 복사에 실패했습니다." >&2
    exit 1
  fi
  fallback_message="✓ 폴백 헬퍼(로컬 복사): $FALLBACK"
else
  command -v curl >/dev/null 2>&1 || { echo "❌ curl이 필요합니다."; exit 1; }
  if ! curl -fsSL "$REPO_RAW/cct-fallback.sh" -o "$FALLBACK_TMP"; then
    echo "❌ 폴백 헬퍼 다운로드에 실패했습니다." >&2
    exit 1
  fi
  fallback_message="✓ 폴백 헬퍼(원격 다운로드): $FALLBACK"
fi
if [ ! -f "$FALLBACK_TMP" ] || [ -L "$FALLBACK_TMP" ]; then
  echo "❌ 폴백 헬퍼 임시 경로가 안전하지 않습니다." >&2
  exit 1
fi
chmod 700 "$FALLBACK_TMP"
mv "$FALLBACK_TMP" "$FALLBACK"
FALLBACK_TMP_OWNED=0
FALLBACK_TMP=""
trap - EXIT HUP INT TERM
echo "$fallback_message"

LAUNCHER="$DEST/cct.sh"
LAUNCHER_TMP=""
LAUNCHER_TMP_OWNED=0
if [ -e "$LAUNCHER" ] || [ -L "$LAUNCHER" ]; then
  if [ ! -f "$LAUNCHER" ] || [ -L "$LAUNCHER" ]; then
    echo "❌ 런처 경로가 일반 파일이 아닙니다: $LAUNCHER" >&2
    exit 1
  fi
fi
cleanup_launcher_tmp() {
  if [ "$LAUNCHER_TMP_OWNED" -eq 1 ] &&
    [ -n "$LAUNCHER_TMP" ] &&
    [ -f "$LAUNCHER_TMP" ] &&
    [ ! -L "$LAUNCHER_TMP" ]; then
    rm -f "$LAUNCHER_TMP"
  fi
}
abort_launcher_install() {
  cleanup_launcher_tmp
  trap - EXIT HUP INT TERM
  exit 1
}
trap cleanup_launcher_tmp EXIT
trap abort_launcher_install HUP INT TERM
LAUNCHER_TMP="$(umask 077; mktemp "$DEST/.cct.sh.install.XXXXXX")"
case "$LAUNCHER_TMP" in
  "$DEST"/.cct.sh.install.??????) ;;
  *)
    echo "❌ 안전한 런처 임시 파일을 만들지 못했습니다." >&2
    exit 1
    ;;
esac
if [ ! -f "$LAUNCHER_TMP" ] || [ -L "$LAUNCHER_TMP" ]; then
  echo "❌ 런처 임시 경로가 일반 파일이 아닙니다." >&2
  exit 1
fi
LAUNCHER_TMP_OWNED=1
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/cct.sh" ]; then
  if ! cp "$SRC_DIR/cct.sh" "$LAUNCHER_TMP"; then
    echo "❌ 런처 복사에 실패했습니다." >&2
    exit 1
  fi
  launcher_message="✓ 런처(로컬 복사): $LAUNCHER"
else
  command -v curl >/dev/null 2>&1 || { echo "❌ curl이 필요합니다."; exit 1; }
  if ! curl -fsSL "$REPO_RAW/cct.sh" -o "$LAUNCHER_TMP"; then
    echo "❌ 런처 다운로드에 실패했습니다." >&2
    exit 1
  fi
  launcher_message="✓ 런처(원격 다운로드): $LAUNCHER"
fi
if [ ! -f "$LAUNCHER_TMP" ] || [ -L "$LAUNCHER_TMP" ]; then
  echo "❌ 런처 임시 경로가 안전하지 않습니다." >&2
  exit 1
fi
chmod 600 "$LAUNCHER_TMP"
mv "$LAUNCHER_TMP" "$LAUNCHER"
LAUNCHER_TMP_OWNED=0
LAUNCHER_TMP=""
trap - EXIT HUP INT TERM
echo "$launcher_message"

# 토큰 브릿지 확보: 활성 프로필의 setup-token 을 stdout 으로 내는 실행 스크립트.
# aside 등 명령값 시크릿을 지원하는 외부 도구가 cct 활성 계정을 따라가게 한다.
# 런처와 동일한 안전 절차(사전 검사 → 소유 임시 파일 → 검증 → 원자 교체).
BRIDGE="$DEST/cct-token.sh"
BRIDGE_TMP=""
BRIDGE_TMP_OWNED=0
if [ -e "$BRIDGE" ] || [ -L "$BRIDGE" ]; then
  if [ ! -f "$BRIDGE" ] || [ -L "$BRIDGE" ]; then
    echo "❌ 토큰 브리지 경로가 일반 파일이 아닙니다: $BRIDGE" >&2
    exit 1
  fi
fi
cleanup_bridge_tmp() {
  if [ "$BRIDGE_TMP_OWNED" -eq 1 ] &&
    [ -n "$BRIDGE_TMP" ] &&
    [ -f "$BRIDGE_TMP" ] &&
    [ ! -L "$BRIDGE_TMP" ]; then
    rm -f "$BRIDGE_TMP"
  fi
}
abort_bridge_install() {
  cleanup_bridge_tmp
  trap - EXIT HUP INT TERM
  exit 1
}
trap cleanup_bridge_tmp EXIT
trap abort_bridge_install HUP INT TERM
BRIDGE_TMP="$(umask 077; mktemp "$DEST/.cct-token.sh.install.XXXXXX")"
case "$BRIDGE_TMP" in
  "$DEST"/.cct-token.sh.install.??????) ;;
  *)
    echo "❌ 안전한 토큰 브리지 임시 파일을 만들지 못했습니다." >&2
    exit 1
    ;;
esac
if [ ! -f "$BRIDGE_TMP" ] || [ -L "$BRIDGE_TMP" ]; then
  echo "❌ 토큰 브리지 임시 경로가 일반 파일이 아닙니다." >&2
  exit 1
fi
BRIDGE_TMP_OWNED=1
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/cct-token.sh" ]; then
  if ! cp "$SRC_DIR/cct-token.sh" "$BRIDGE_TMP"; then
    echo "❌ 토큰 브리지 복사에 실패했습니다." >&2
    exit 1
  fi
  bridge_message="✓ 토큰 브리지(로컬 복사): $BRIDGE"
else
  command -v curl >/dev/null 2>&1 || { echo "❌ curl이 필요합니다."; exit 1; }
  if ! curl -fsSL "$REPO_RAW/cct-token.sh" -o "$BRIDGE_TMP"; then
    echo "❌ 토큰 브리지 다운로드에 실패했습니다." >&2
    exit 1
  fi
  bridge_message="✓ 토큰 브리지(원격 다운로드): $BRIDGE"
fi
if [ ! -f "$BRIDGE_TMP" ] || [ -L "$BRIDGE_TMP" ]; then
  echo "❌ 토큰 브리지 임시 경로가 안전하지 않습니다." >&2
  exit 1
fi
chmod 700 "$BRIDGE_TMP"
mv "$BRIDGE_TMP" "$BRIDGE"
BRIDGE_TMP_OWNED=0
BRIDGE_TMP=""
trap - EXIT HUP INT TERM
echo "$bridge_message"

# 로컬 프록시 확보(선택 기능): 설치만 하고 켜지 않는다. 켜기는 `cct proxy install`(docs/proxy-plan.md).
# 브릿지와 같은 안전 절차.
PROXY="$DEST/cct-proxy.py"
PROXY_TMP=""
PROXY_TMP_OWNED=0
if [ -e "$PROXY" ] || [ -L "$PROXY" ]; then
  if [ ! -f "$PROXY" ] || [ -L "$PROXY" ]; then
    echo "❌ 프록시 경로가 일반 파일이 아닙니다: $PROXY" >&2
    exit 1
  fi
fi
cleanup_proxy_tmp() {
  if [ "$PROXY_TMP_OWNED" -eq 1 ] && [ -n "$PROXY_TMP" ] &&
    [ -f "$PROXY_TMP" ] && [ ! -L "$PROXY_TMP" ]; then
    rm -f "$PROXY_TMP"
  fi
}
abort_proxy_install() {
  cleanup_proxy_tmp
  trap - EXIT HUP INT TERM
  exit 1
}
trap cleanup_proxy_tmp EXIT
trap abort_proxy_install HUP INT TERM
PROXY_TMP="$(umask 077; mktemp "$DEST/.cct-proxy.py.install.XXXXXX")"
case "$PROXY_TMP" in
  "$DEST"/.cct-proxy.py.install.??????) ;;
  *)
    echo "❌ 안전한 프록시 임시 파일을 만들지 못했습니다." >&2
    exit 1
    ;;
esac
if [ ! -f "$PROXY_TMP" ] || [ -L "$PROXY_TMP" ]; then
  echo "❌ 프록시 임시 경로가 일반 파일이 아닙니다." >&2
  exit 1
fi
PROXY_TMP_OWNED=1
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/cct-proxy.py" ]; then
  if ! cp "$SRC_DIR/cct-proxy.py" "$PROXY_TMP"; then
    echo "❌ 프록시 복사에 실패했습니다." >&2
    exit 1
  fi
  proxy_message="✓ 로컬 프록시(로컬 복사, 꺼진 상태 - 켜기: cct proxy install): $PROXY"
else
  command -v curl >/dev/null 2>&1 || { echo "❌ curl이 필요합니다."; exit 1; }
  if ! curl -fsSL "$REPO_RAW/cct-proxy.py" -o "$PROXY_TMP"; then
    echo "❌ 프록시 다운로드에 실패했습니다." >&2
    exit 1
  fi
  proxy_message="✓ 로컬 프록시(원격 다운로드, 꺼진 상태 - 켜기: cct proxy install): $PROXY"
fi
if [ ! -f "$PROXY_TMP" ] || [ -L "$PROXY_TMP" ]; then
  echo "❌ 프록시 임시 경로가 안전하지 않습니다." >&2
  exit 1
fi
chmod 700 "$PROXY_TMP"
mv "$PROXY_TMP" "$PROXY"
PROXY_TMP_OWNED=0
PROXY_TMP=""
trap - EXIT HUP INT TERM
echo "$proxy_message"

# 세션 훅 확보: claude 세션이 열릴 때 어느 cct 라벨로 열렸는지 cct-sessions.jsonl 에 남긴다.
# 대시보드 계정별 상세가 이 기록으로 사용량을 계정에 귀속한다. 브릿지와 같은 안전 절차.
HOOK="$DEST/cct-session-hook.sh"
HOOK_TMP=""
HOOK_TMP_OWNED=0
if [ -e "$HOOK" ] || [ -L "$HOOK" ]; then
  if [ ! -f "$HOOK" ] || [ -L "$HOOK" ]; then
    echo "❌ 세션 훅 경로가 일반 파일이 아닙니다: $HOOK" >&2
    exit 1
  fi
fi
cleanup_hook_tmp() {
  if [ "$HOOK_TMP_OWNED" -eq 1 ] && [ -n "$HOOK_TMP" ] &&
    [ -f "$HOOK_TMP" ] && [ ! -L "$HOOK_TMP" ]; then
    rm -f "$HOOK_TMP"
  fi
}
abort_hook_install() {
  cleanup_hook_tmp
  trap - EXIT HUP INT TERM
  exit 1
}
trap cleanup_hook_tmp EXIT
trap abort_hook_install HUP INT TERM
HOOK_TMP="$(umask 077; mktemp "$DEST/.cct-session-hook.sh.install.XXXXXX")"
case "$HOOK_TMP" in
  "$DEST"/.cct-session-hook.sh.install.??????) ;;
  *)
    echo "❌ 안전한 세션 훅 임시 파일을 만들지 못했습니다." >&2
    exit 1
    ;;
esac
if [ ! -f "$HOOK_TMP" ] || [ -L "$HOOK_TMP" ]; then
  echo "❌ 세션 훅 임시 경로가 일반 파일이 아닙니다." >&2
  exit 1
fi
HOOK_TMP_OWNED=1
if [ -n "$SRC_DIR" ] && [ -f "$SRC_DIR/cct-session-hook.sh" ]; then
  if ! cp "$SRC_DIR/cct-session-hook.sh" "$HOOK_TMP"; then
    echo "❌ 세션 훅 복사에 실패했습니다." >&2
    exit 1
  fi
  hook_message="✓ 세션 훅(로컬 복사): $HOOK"
else
  command -v curl >/dev/null 2>&1 || { echo "❌ curl이 필요합니다."; exit 1; }
  if ! curl -fsSL "$REPO_RAW/cct-session-hook.sh" -o "$HOOK_TMP"; then
    echo "❌ 세션 훅 다운로드에 실패했습니다." >&2
    exit 1
  fi
  hook_message="✓ 세션 훅(원격 다운로드): $HOOK"
fi
if [ ! -f "$HOOK_TMP" ] || [ -L "$HOOK_TMP" ]; then
  echo "❌ 세션 훅 임시 경로가 안전하지 않습니다." >&2
  exit 1
fi
chmod 700 "$HOOK_TMP"
mv "$HOOK_TMP" "$HOOK"
HOOK_TMP_OWNED=0
HOOK_TMP=""
trap - EXIT HUP INT TERM
echo "$hook_message"

# ~/.claude/settings.json 의 SessionStart 에 훅 등록 (멱등, 기존 설정 보존).
# 심링크면 링크를 살리고 실물을 고친다. CCT_NO_SESSION_HOOK=1 이면 건너뛴다.
if [ "${CCT_NO_SESSION_HOOK:-0}" = "1" ]; then
  echo "• 세션 훅 등록 생략 (CCT_NO_SESSION_HOOK=1)"
elif ! command -v python3 >/dev/null 2>&1; then
  echo "⚠ python3가 없어 세션 훅을 자동 등록하지 못했습니다. ~/.claude/settings.json 파일의"
  echo "  hooks.SessionStart에 command: bash \"\$HOME/.claude/cct-session-hook.sh\" 항목을 추가하세요."
else
  if hook_reg="$(CCT_SETTINGS="$DEST/settings.json" python3 - <<'PY'
import json, os, sys, tempfile
path = os.path.realpath(os.environ["CCT_SETTINGS"])
cmd = 'bash "$HOME/.claude/cct-session-hook.sh"'
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as fh:
        raw = fh.read()
    data = json.loads(raw) if raw.strip() else {}
if not isinstance(data, dict):
    sys.exit(3)
starts = data.setdefault("hooks", {}).setdefault("SessionStart", [])
if any("cct-session-hook.sh" in str(h.get("command", ""))
       for group in starts if isinstance(group, dict)
       for h in group.get("hooks", []) if isinstance(h, dict)):
    print("exists")
    sys.exit(0)
starts.append({"hooks": [{"type": "command", "command": cmd, "timeout": 5}]})
mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o600
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".settings.json.cct.")
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    json.dump(data, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
os.chmod(tmp, mode)
os.replace(tmp, path)
print("added")
PY
)"; then
    if [ "$hook_reg" = "exists" ]; then echo "• 세션 훅 기존 등록 유지 (settings.json)"
    else echo "✓ 세션 훅 등록: $DEST/settings.json (SessionStart)"; fi
  else
    echo "⚠ settings.json 파일을 해석하지 못해 세션 훅을 등록하지 않았습니다. 기존 파일은 그대로 둡니다."
  fi
fi

# tokens.env 템플릿 (없을 때만 — 기존 토큰 보존)
WALLET="$DEST/tokens.env"
if [ ! -e "$WALLET" ] && [ ! -L "$WALLET" ]; then
  (
    umask 077
    printf '# Claude Code 계정 토큰  (평문 주의: chmod 600, git 금지)\n# 등록: cct add <라벨>   예: cct add main / cct add alt1\n' > "$WALLET"
  )
  chmod 600 "$WALLET"
  echo "✓ tokens.env 템플릿 생성"
else
  echo "• tokens.env 이미 존재 - 보존"
fi

# 로컬 .gitignore
LOCAL_IGNORE="$DEST/.gitignore"
if { [ -e "$LOCAL_IGNORE" ] || [ -L "$LOCAL_IGNORE" ]; } && [ ! -f "$LOCAL_IGNORE" ]; then
  echo "❌ 로컬 gitignore 경로가 일반 파일이 아닙니다: $LOCAL_IGNORE" >&2
  exit 1
fi
touch "$LOCAL_IGNORE"
append_wallet_ignores "$LOCAL_IGNORE"
append_missing "$LOCAL_IGNORE" ".credentials.json"
append_missing "$LOCAL_IGNORE" "*.key"
append_missing "$LOCAL_IGNORE" "*.pem"

# 전역 gitignore 안전망 (git 있을 때)
if command -v git >/dev/null 2>&1; then
  # 기존 core.excludesfile 보존: set -eu 에서 미설정 키의 비제로 rc 로 중단되지 않게 || true 가드
  CUR="$(git config --global --get core.excludesfile 2>/dev/null || true)"
  normalize_global_ignore=0
  if [ -n "$CUR" ]; then
    TILDE="~"
    case "$CUR" in
      "$TILDE") GIG="$HOME" ;;
      "$TILDE"/*) GIG="$HOME/${CUR#"$TILDE"/}" ;;
      /*) GIG="$CUR" ;;
      *)
        GIG="$(pwd -P)/$CUR"
        normalize_global_ignore=1
        ;;
    esac
  else
    GIG="${HOME}/.gitignore_global"
  fi

  global_ignore_ok=1
  if { [ -e "$GIG" ] || [ -L "$GIG" ]; } && [ ! -f "$GIG" ]; then
    global_ignore_ok=0
  elif ! touch "$GIG" 2>/dev/null || ! append_wallet_ignores "$GIG" 2>/dev/null; then
    global_ignore_ok=0
  fi

  if [ "$global_ignore_ok" -eq 1 ] &&
    { [ -z "$CUR" ] || [ "$normalize_global_ignore" -eq 1 ]; }; then
    if ! git config --global core.excludesfile "$GIG"; then
      global_ignore_ok=0
    fi
  fi

  if [ "$global_ignore_ok" -eq 1 ]; then
    echo "✓ 전역 gitignore: $GIG"
  else
    echo "⚠ 전역 gitignore 경로에 접근할 수 없어 건너뜁니다: $GIG"
  fi
fi

# 셸 rc 에 source 추가 (멱등). cc/ㅊㅊ alias 는 강제하지 않음(빌드 PC의 cc=컴파일러 충돌 회피)
LINE='source ~/.claude/cct.sh'
case "$(basename "${SHELL:-}")" in
  zsh) CURRENT_RC="${HOME}/.zshrc" ;;
  *)   CURRENT_RC="${HOME}/.bashrc" ;;
esac
for RC in "${HOME}/.zshrc" "${HOME}/.bashrc"; do
  [ -e "$RC" ] || [ "$RC" = "$CURRENT_RC" ] || continue
  if [ -f "$RC" ] && grep -qF "$LINE" "$RC"; then echo "• $RC 기존 설정 유지"; else
    printf '\n# 휴대용 Claude 계정 지갑(cct)\n%s\n' "$LINE" >> "$RC"; echo "✓ $RC 에 추가"
  fi
done

echo
echo "휴대용 Claude 계정 지갑 설치 완료. 새 터미널을 열거나 source ~/.claude/cct.sh 명령을 실행하세요."
echo "계정 등록:  cct add main   →   cct add alt1 ...   ('claude setup-token'으로 발급)"
echo "계정 선택:  cct <라벨>   - 등록한 계정을 OAuth 재로그인 없이 수동 전환"
echo "상태/진단:  cct status  /  cct doctor"
echo "목록/점검:  cct ls  /  cct check  /  cct fp  /  cct help"
echo "(선택) claude 단축 alias:  alias cc='claude --dangerously-skip-permissions'"
