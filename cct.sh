# shellcheck shell=bash
# shellcheck disable=SC2016
# cct — 휴대용 Claude 계정 지갑 / Portable Claude Account Wallet
# 한 번 발급한 장기 setup-token들을 로컬 지갑에 두고 사용자가 계정을 명시 전환한다.
# bash/zsh · macOS/Linux/WSL2 공용. 프록시·오케스트레이터·자동 라우터가 아니다.
#   cct [claude 인자...]        → 활성(sticky) 또는 기본 라벨로 실행
#   cct <라벨> [claude 인자...] → 해당 계정을 명시 선택해 실행
#   cct run <라벨> [...]        → 예약어 라벨을 포함해 명시 실행
#   cct ls|list                 → 등록 계정 목록 (값 미표시)
#   cct add <라벨>              → setup-token 등록/교체 (화면 미표시 입력)
#   cct rm <라벨> [--force]     → 계정 삭제 (기본 확인)
#   cct rename <기존> <새>      → 토큰 값을 유지하고 라벨 변경
#   cct status                  → 지갑/활성 계정/Claude 로컬 상태 (오프라인)
#   cct doctor                  → 지갑 구조/권한/잠금 진단 (오프라인)
#   cct check [라벨]            → 토큰 유효성 점검 (실제 호출)
#   cct fp|who [라벨]           → 계정 지문 (실제 호출)
#   cct usage [라벨|--all]      → 구독 사용량 5h/7d/7f(프리미엄) 사용률·리셋 (실제 호출, 기본 활성 라벨, --json 은 라벨당 JSON 한 줄)
#   cct label-of < 토큰         → stdin 토큰이 지갑의 어느 라벨인지 출력 (오프라인, 일치 0/불일치 1/사용법 2/지갑 3)
#   cct svc-use <서비스> <라벨|--clear> → 외부 서비스가 쓸 계정 지정·해제 (서비스 폴더 auth/token, 오프라인)
#   cct svc-ls [--json]         → 계정 지정을 받는 서비스와 지정된 라벨 (오프라인)
#   cct svc-fallback <서비스> on|off → 서비스가 429 를 받으면 cct 폴백 순서로 넘어갈지 (오프라인)
#   cct svc-429 <서비스> <라벨> <epoch> → 서비스 감시가 429 를 알린다 (폴백 전환, 프로브 1회)
#   cct use <라벨>              → claude 실행 없이 활성(sticky) 라벨만 전환 (대시보드·스크립트용)
#   cct active                  → 현재 활성(sticky) 라벨 표시
#   cct refresh                 → 디스크의 활성 라벨을 현재 셸 env 에 재적용 (다른 터미널 전환 동기화)
#   cct off                     → 활성 라벨과 현재 셸 인증 환경 해제
#   cct fallback [...]          → 폴백 순서·막힘·실행 중 세션 보기/바꾸기 (429 때 다음 계정)
#   cct proxy [...]             → 로컬 프록시 전역 계정 (선택, docs/proxy-plan.md)
#   cct help                    → 도움말
# (cc / ㅊㅊ 는 별도 alias = 그냥 claude. 단 sticky 활성 시 같은 활성 토큰을 물려받음.)
#
# 환경변수 노브:
#   CCT_SKIP_PERMS=0     → --dangerously-skip-permissions 끄기 (기본 1=켜짐)
#   CCT_CLAUDE_FLAGS     → claude 에 추가로 넘길 플래그(공백 구분)
#   CCT_DISABLE_WEB_FEATURES=0 → 라벨 실행에서도 Advisor/에러 리포팅 등 비필수 웹 호출 허용 (기본 1=차단, 자동업데이트는 유지)
#   CCT_DEFAULT_LABEL=main → 라벨 없는 'cct' 가 쓸 기본 setup-token 라벨 (기본 main)
#   CCT_STICKY=0         → sticky 끄기 (기존 inline 주입, 셸/디스크 미변경)
#   CCT_ACTIVE_FILE      → 활성 프로필 저장 경로 (기본 tokens.env 옆 cct-active)
#   CCT_FIX_ONBOARDING=0 → 실행 전 hasCompletedOnboarding 자동 보정 끄기
#   CCT_GJC_WARN=0       → gjc(가재코드) 저장 자격증명 잔존 경고 끄기
#
# 종료코드 (cct check):  0 유효 / 1 무효(또는 점검불가) / 2 토큰없음.  전체 점검은 하나라도 문제면 1.
#
# 호환성 메모(BREAKING) — 자세한 내용은 CHANGELOG.md:
#   - cct check 가 실패 시 비제로 종료코드를 반환(이전엔 항상 0).
#   - 라벨 없는 cct 는 키체인 폴백 없이 기본 라벨(CCT_DEFAULT_LABEL, 기본 main)의 setup-token 으로 실행.
#   - 기본이 sticky: cct <라벨> 가 활성 프로필을 저장+현재 셸 export 하고, 새 셸도 source 시 자동 로드.
#     그냥 claude / cc / 새 터미널도 마지막 선택 계정을 유지(cct <다른라벨>/cct off 전까지). 끄려면 CCT_STICKY=0.
#   - cct add 는 라벨 문자셋([a-z0-9_][a-z0-9_]*)·예약어를 검사한다.

if [ -n "${ZSH_VERSION:-}" ]; then
  _CCT_SCRIPT_FILE="$0"
else
  _CCT_SCRIPT_FILE="${BASH_SOURCE[0]:-$0}"
fi
case "$_CCT_SCRIPT_FILE" in
  /*) ;;
  */*)
    _cct_source_dir="${_CCT_SCRIPT_FILE%/*}"
    _cct_source_name="${_CCT_SCRIPT_FILE##*/}"
    _cct_source_pwd="$PWD"
    if cd "$_cct_source_dir" 2>/dev/null; then
      _CCT_SCRIPT_FILE="$PWD/$_cct_source_name"
      cd "$_cct_source_pwd" 2>/dev/null || true
    fi
    unset _cct_source_dir _cct_source_name _cct_source_pwd
    ;;
  *) _CCT_SCRIPT_FILE="$PWD/$_CCT_SCRIPT_FILE" ;;
esac

CCT_ENV_FILE="${CCT_ENV_FILE:-$HOME/.claude/tokens.env}"
CCT_PROBE_MODEL="${CCT_PROBE_MODEL:-claude-haiku-4-5-20251001}"

_cct_system() {
  local name="$1" path
  shift
  for path in "/usr/bin/$name" "/bin/$name"; do
    if [ -x "$path" ]; then
      "$path" "$@"
      return
    fi
  done
  return 127
}

_cct_key() { _cct_system printf 'CCT_TOKEN_%s' "$(_cct_system printf '%s' "$1" | _cct_system tr '[:lower:]' '[:upper:]')"; }

_cct_parent_dir() {
  local parent
  case "$1" in
    */*) parent="${1%/*}"; [ -n "$parent" ] || parent="/" ;;
    *) parent="." ;;
  esac
  builtin printf '%s' "$parent"
}

_cct_wallet_path_state() {
  if [ -L "$CCT_ENV_FILE" ]; then return 2; fi
  if [ -f "$CCT_ENV_FILE" ] && [ -r "$CCT_ENV_FILE" ]; then return 0; fi
  if [ -e "$CCT_ENV_FILE" ]; then return 2; fi
  return 1
}

_cct_wallet_require_safe() {
  local state
  _cct_wallet_path_state
  state=$?
  [ "$state" -ne 2 ] || {
    echo "❌ 지갑 경로가 읽을 수 있는 일반 파일이 아닙니다: $CCT_ENV_FILE" >&2
    return 1
  }
  return 0
}

# tokens.env 에서 KEY 값만 안전 추출 (source 안 함, CRLF·따옴표 제거)
_cct_envtok() {
  local state
  _cct_wallet_path_state
  state=$?
  [ "$state" -eq 0 ] || {
    [ "$state" -eq 1 ] && return 0
    return 1
  }
  _cct_system awk -v k="$1" '
    BEGIN { p = k "=" }
    index($0, p) == 1 {
      v = substr($0, length(p) + 1)
      gsub(/\r/, "", v); gsub(/"/, "", v); gsub(/\047/, "", v)
      print v
      exit
    }
  ' "$CCT_ENV_FILE" 2>/dev/null
}

# 등록된 라벨(소문자) 한 줄씩.  #cctlabel: 주석은 ^CCT_TOKEN_ 앵커에 안 걸리므로 자동 제외.
_cct_labels() {
  local state
  _cct_wallet_path_state
  state=$?
  [ "$state" -eq 0 ] || {
    [ "$state" -eq 1 ] && return 0
    return 1
  }
  _cct_system awk -F= '/^CCT_TOKEN_[A-Za-z0-9_]+=/ {
    label = $1
    sub(/^CCT_TOKEN_/, "", label)
    print tolower(label)
  }' "$CCT_ENV_FILE" 2>/dev/null
}

# 키의 원본 라벨 조회: #cctlabel: 주석이 있으면 그 값을, 없으면(레거시) 소문자 키 꼬리를 반환.
_cct_label_for() {  # $1 = CCT_TOKEN_XXX
  local v
  _cct_wallet_path_state || return 1
  v="$(_cct_system awk -v k="#cctlabel:$1" '
    BEGIN { p = k "=" }
    index($0, p) == 1 {
      v = substr($0, length(p) + 1)
      gsub(/\r/, "", v)
      print v
      exit
    }
  ' "$CCT_ENV_FILE" 2>/dev/null)"
  if [ -n "$v" ]; then
    _cct_label_is_valid "$v" && [ "$(_cct_key "$v")" = "$1" ] || return 2
    builtin printf '%s' "$v"
  else
    builtin printf '%s' "$1" | _cct_system sed 's/^CCT_TOKEN_//' | _cct_system tr '[:upper:]' '[:lower:]'
  fi
}

# 라벨 문자셋 검증: 소문자 영숫자/언더스코어만 허용.  rc 0 통과 / 2 거부.
_cct_validate_label() {  # $1 = label
  local LC_ALL=C
  case "${1-}" in
    "") echo "❌ 라벨이 비어 있습니다." >&2; return 2 ;;
    *[!a-z0-9_]*|[!a-z0-9_]*)
      echo "❌ 라벨은 영문 소문자, 숫자, _만 허용합니다 (받은 값: '$1')." >&2; return 2 ;;
  esac
  return 0
}

# 예약어(서브커맨드)와 충돌하는 라벨 거부.  rc 0 = 예약됨.
_cct_reserved_label() {  # $1 = label
  case "${1-}" in help|ls|list|add|run|rm|rename|status|doctor|check|fp|who|usage|use|off|active|refresh|fallback|proxy) return 0 ;; *) return 1 ;; esac
}

_cct_list() {
  local labels lc v active
  _cct_wallet_require_safe || return 1
  active="$(_cct_active_label)"
  labels="$(_cct_labels)" || return 1
  [ -n "$labels" ] || { echo "  (등록된 계정 없음 - 등록: cct add <라벨>)"; return; }
  printf '%s\n' "$labels" | while IFS= read -r lc; do
    [ -n "$lc" ] || continue
    v="$(_cct_envtok "$(_cct_key "$lc")")"
    if [ "$lc" = "$active" ]; then
      # 활성 라벨: 터미널이면 붉은 글씨로 강조, 파이프/리다이렉트면 텍스트 마커 폴백
      if [ -t 1 ]; then
        [ -n "$v" ] && printf '  \033[31mcct %s\033[0m\n' "$lc" || printf '  \033[31mcct %s   (비어있음)\033[0m\n' "$lc"
      else
        [ -n "$v" ] && echo "  cct $lc   ← 활성" || echo "  cct $lc   (비어있음)   ← 활성"
      fi
    else
      [ -n "$v" ] && echo "  cct $lc" || echo "  cct $lc   (비어있음)"
    fi
  done
}

# 시간제한 실행 (timeout > gtimeout > perl > 무제한)
_cct_run_limited() {
  local secs="$1" limiter=""; shift
  limiter="$(_cct_timeout_path)"
  if [ -n "$limiter" ]; then "$limiter" -k 1 "$secs" "$@"
  elif [ -x /usr/bin/perl ]; then
    /usr/bin/perl -e '
      use strict;
      use warnings;
      use Errno qw(EINTR);
      use POSIX ();
      use Time::HiRes qw(time sleep);

      my $seconds = shift @ARGV;
      exit 125 unless defined $seconds && @ARGV;
      pipe(my $start_read, my $start_write) or exit 125;
      my $pid = fork();
      exit 125 unless defined $pid;

      if ($pid == 0) {
        close $start_write;
        my $start = "";
        my $count = sysread($start_read, $start, 1);
        close $start_read;
        exit 125 unless defined $count && $count == 1;
        exec { $ARGV[0] } @ARGV;
        exit 126;
      }

      close $start_read;
      unless (POSIX::setpgid($pid, $pid)) {
        close $start_write;
        waitpid($pid, 0);
        exit 125;
      }
      unless (syswrite($start_write, "1", 1) == 1) {
        close $start_write;
        kill "KILL", -$pid;
        waitpid($pid, 0);
        exit 125;
      }
      close $start_write;

      my $deadline = time() + $seconds;
      my ($waited, $status);
      while (1) {
        do {
          $waited = waitpid($pid, POSIX::WNOHANG());
        } while ($waited == -1 && $! == EINTR);
        if ($waited == $pid) {
          $status = $?;
          last;
        }
        exit 125 if $waited == -1;
        my $remaining = $deadline - time();
        last if $remaining <= 0;
        sleep($remaining < 0.01 ? $remaining : 0.01);
      }

      if ($waited == 0) {
        kill "TERM", -$pid;
        my $grace_deadline = time() + 0.2;
        while (time() < $grace_deadline) {
          do {
            $waited = waitpid($pid, POSIX::WNOHANG());
          } while ($waited == -1 && $! == EINTR);
          last if $waited == -1;
          sleep 0.01;
        }
        kill "KILL", -$pid;
        if ($waited == 0) {
          do {
            $waited = waitpid($pid, 0);
          } while ($waited == -1 && $! == EINTR);
        }
        exit 124;
      }

      exit 125 unless $waited == $pid;
      exit POSIX::WEXITSTATUS($status) if POSIX::WIFEXITED($status);
      exit 128 + POSIX::WTERMSIG($status) if POSIX::WIFSIGNALED($status);
      exit 125;
    ' "$secs" "$@"
  else "$@"; fi
}

_cct_timeout_path() {
  local limiter=""
  if [ -x /usr/bin/timeout ]; then limiter=/usr/bin/timeout
  elif [ -x /bin/timeout ]; then limiter=/bin/timeout
  elif [ -x /opt/homebrew/bin/gtimeout ]; then limiter=/opt/homebrew/bin/gtimeout
  elif [ -x /usr/local/bin/gtimeout ]; then limiter=/usr/local/bin/gtimeout
  fi
  builtin printf '%s' "$limiter"
}

# 토큰 점검.  rc 0 유효 / 1 무효 또는 점검불가 / 2 토큰없음.
_cct_check_one() {  # $1 = 라벨
  local tok cb
  _cct_validate_label "${1-}" || return 2
  tok="$(_cct_envtok "$(_cct_key "$1")")"
  if [ -z "$tok" ]; then echo "  $1 : ❓ 토큰 없음"; return 2; fi
  # N6: claude 실제 바이너리를 절대경로로 해석(사용자 claude 함수/alias 우회). timeout/gtimeout 는 이미 함수를
  #     우회하지만 perl·무제한 fallback 은 아니므로 절대경로를 모든 분기에 동일하게 넘긴다.
  if [ -n "${ZSH_VERSION:-}" ]; then cb="$(whence -p claude 2>/dev/null || true)"; else cb="$(type -P claude 2>/dev/null || true)"; fi
  if [ -z "$cb" ]; then echo "  $1 : ⚠️ 점검 불가 (PATH에 claude가 없습니다)"; return 1; fi
  # </dev/null 필수: 전체 점검 루프에서 claude 가 while 루프의 stdin(다음 라벨)을 삼키는 것 방지
  # ANTHROPIC_OAUTH_TOKEN 도 검사 라벨로 덮는다 - sticky 셸의 활성 계정 미러 상속 차단.
  # 현재 claude 는 이 변수를 인증에 쓰지 않지만(실측), 프로브 env 자기일관성을 위한 방어.
  # CCT_LABEL 도 검사 라벨로 - 세션 훅이 프로브 세션을 sticky 셸의 다른 계정에 귀속하지 않게.
  # 서브셸에서 프록시 URL 을 뺀다 - 프록시는 지갑 토큰을 전역 계정으로 바꿔 보내므로 이 라벨 토큰을 점검하지 못한다.
  if ( _cct_px_unset_env; CCT_LABEL="$1" CLAUDE_CODE_OAUTH_TOKEN="$tok" ANTHROPIC_OAUTH_TOKEN="$tok" _cct_run_limited 30 "$cb" -p "ok" --model "$CCT_PROBE_MODEL" </dev/null >/dev/null 2>&1 ); then
    echo "  $1 : ✅ 유효"; return 0
  else
    echo "  $1 : ❌ 무효 또는 실패 (재발급이 필요할 수 있습니다)"; return 1
  fi
}

# 전체/단일 점검.  단일은 _cct_check_one 의 rc 그대로, 전체는 하나라도 비제로면 1.
_cct_check() {
  [ "$#" -le 1 ] || {
    echo "사용법: cct check [라벨]" >&2
    return 2
  }
  if [ -n "${1-}" ]; then _cct_check_one "$1"; return; fi
  local labels lc rc=0
  labels="$(_cct_labels)"
  [ -n "$labels" ] || { echo "  (등록된 계정 없음)"; return 2; }   # 점검한 계정이 0개면 통과가 아니다
  echo "전체 계정 토큰 점검 (실제 호출, 계정당 수 초)"
  # here-string 으로 루프를 현재 셸에서 실행(파이프 서브셸 금지) → rc 보존
  while IFS= read -r lc; do
    [ -n "$lc" ] || continue
    _cct_check_one "$lc" || rc=1
  done <<EOF
$labels
EOF
  return "$rc"
}

_cct_wallet_mode() {
  _cct_system stat -c '%a' "$1" 2>/dev/null || _cct_system stat -f '%Lp' "$1" 2>/dev/null
}

_cct_wallet_busy() {
  echo "❌ 지갑이 사용 중입니다. 다른 cct 프로세스가 지갑을 변경 중이거나 잠금 상태를 확인할 수 없습니다." >&2
  return 1
}

_cct_wallet_read_lock_owner() {
  _cct_system awk '
    NR == 1 && NF == 2 &&
      $1 ~ /^[1-9][0-9]*$/ && $2 ~ /^[1-9][0-9]*$/ &&
      length($1) <= 18 && length($2) <= 18 &&
      ($1 + 0) > 0 && ($2 + 0) > 0 {
        pid = $1
        epoch = $2
        next
      }
    { bad = 1 }
    END {
      if (NR == 1 && !bad) print pid " " epoch
      else exit 1
    }
  ' "$1" 2>/dev/null
}

_cct_wallet_kill0_state() {
  local pid="$1" rc
  if [ -x /usr/bin/perl ]; then
    /usr/bin/perl -MErrno=ESRCH -e '
      my $pid = shift;
      exit 0 if kill 0, $pid;
      exit 1 if $! == ESRCH;
      exit 2;
    ' "$pid"
    rc=$?
    case "$rc" in
      0) return 0 ;;
      1) return 1 ;;
    esac
  fi
  return 2
}

_cct_wallet_pid_state() {
  local pid="$1" rc out
  if kill -0 "$pid" 2>/dev/null; then
    return 0
  fi
  _cct_wallet_kill0_state "$pid"
  rc=$?
  case "$rc" in
    0) return 0 ;;
    1) return 1 ;;
  esac
  [ -x /bin/ps ] || return 2
  out="$(LC_ALL=C /bin/ps -p "$pid" -o pid= 2>/dev/null)" || return 2
  [ "$(builtin printf '%s\n' "$out" | _cct_system awk -v p="$pid" '$1 == p { found++ } END { print found + 0 }')" -eq 1 ] &&
    return 0
  return 2
}

_cct_wallet_release_lock() {
  local lock="$1" expected="$2" current
  [ -x /bin/rm ] && [ -x /bin/rmdir ] ||
    return 1
  [ ! -L "$lock" ] && [ -d "$lock" ] ||
    return 1
  [ ! -L "$lock/owner" ] && [ -f "$lock/owner" ] ||
    return 1
  current="$(_cct_wallet_read_lock_owner "$lock/owner")" ||
    return 1
  [ "$current" = "$expected" ] ||
    return 1
  /bin/rm -f -- "$lock/owner" 2>/dev/null &&
    /bin/rmdir -- "$lock" 2>/dev/null
}

_cct_wallet_create_lock() {
  local lock="$1" now="$2" owner
  _cct_wallet_lock_owner=""
  _cct_wallet_lock_candidate="$lock"
  _cct_system mkdir "$lock" 2>/dev/null || {
    _cct_wallet_lock_candidate=""
    return 1
  }
  [ -x /bin/sh ] && [ -x /bin/rmdir ] || return 1
  if /bin/sh -c "umask 077; printf '%s %s\\n' \"\$PPID\" \"\$1\" > \"\$2\"" \
    cct-lock-owner "$now" "$lock/owner"; then
    owner="$(_cct_wallet_read_lock_owner "$lock/owner")" || owner=""
    if [ -n "$owner" ]; then
      _cct_wallet_lock_owner="$owner"
      return 0
    fi
  fi
  /bin/rmdir -- "$lock" 2>/dev/null
  _cct_wallet_lock_candidate=""
  return 1
}

_cct_wallet_acquire_lock() {
  local lock="$1" now owner pid epoch state
  now="$(_cct_system date +%s)" || {
    echo "❌ 지갑 잠금: 현재 시간 확인 실패" >&2
    return 1
  }

  if _cct_wallet_create_lock "$lock" "$now"; then
    return 0
  fi

  # A symlink, non-directory, malformed owner, or live PID is never reclaimed.
  # Ownership is compared again during release to preserve a substituted owner.
  [ ! -L "$lock" ] || { _cct_wallet_busy; return 1; }
  [ -d "$lock" ] || { _cct_wallet_busy; return 1; }
  owner="$(_cct_wallet_read_lock_owner "$lock/owner")" ||
    { _cct_wallet_busy; return 1; }
  pid="${owner%% *}"
  epoch="${owner#* }"
  case "$pid:$epoch" in
    *[!0-9:]*|:*|*:) _cct_wallet_busy; return 1 ;;
  esac

  if _cct_wallet_pid_state "$pid"; then
    _cct_wallet_busy
    return 1
  else
    state=$?
    if [ "$state" -ne 1 ]; then
      _cct_wallet_busy
      return 1
    fi
  fi

  # Reclaim only the exact dead owner we observed. A substituted owner wins.
  if ! _cct_wallet_release_lock "$lock" "$owner"; then
    _cct_wallet_busy
    return 1
  fi
  _cct_wallet_create_lock "$lock" "$now" ||
    { _cct_wallet_busy; return 1; }
}

_cct_wallet_mutate() (
  operation="$1"
  old_key="$2"
  old_label="$3"
  new_key="$4"
  new_label="$5"
  active_action="$6"
  active_label="$7"
  tok="${_cct_wallet_token-}"
  lock="${CCT_ENV_FILE}.lock"
  backup="${CCT_ENV_FILE}.bak"
  tmp=""
  backup_tmp=""
  rollback_tmp=""
  locked=0
  lock_owner=""
  _cct_wallet_lock_candidate=""
  transaction_pending=0
  rc=0
  success_rc=0
  active=""

  umask 077
  _cct_wallet_cleanup() {
    local original_status=$? cleanup_status=0 candidate_owner
    if [ "${fb_locked:-0}" -eq 1 ]; then _cct_fb_unlock; fb_locked=0; fi
    [ -z "$tmp" ] || /bin/rm -f -- "$tmp" 2>/dev/null
    [ -z "$backup_tmp" ] || /bin/rm -f -- "$backup_tmp" 2>/dev/null
    [ -z "$rollback_tmp" ] || /bin/rm -f -- "$rollback_tmp" 2>/dev/null
    if [ "$locked" -eq 1 ]; then
      if _cct_wallet_release_lock "$lock" "$lock_owner"; then
        locked=0
      else
        cleanup_status=1
      fi
    elif [ "$_cct_wallet_lock_candidate" = "$lock" ]; then
      candidate_owner="$(_cct_wallet_read_lock_owner "$lock/owner")" || candidate_owner=""
      if [ -n "$candidate_owner" ]; then
        _cct_wallet_release_lock "$lock" "$candidate_owner" || cleanup_status=1
      else
        /bin/rmdir -- "$lock" 2>/dev/null || cleanup_status=1
      fi
      _cct_wallet_lock_candidate=""
    fi
    if [ "$original_status" -eq 0 ] && [ "$cleanup_status" -ne 0 ]; then
      return 1
    fi
    return "$original_status"
  }
  _cct_wallet_restore_locked() {
    rollback_tmp=""
    [ -f "$backup" ] && [ ! -L "$backup" ] &&
      [ "$(_cct_wallet_mode "$backup")" = "600" ] || return 1
    rollback_tmp="$(_cct_system mktemp "${CCT_ENV_FILE}.tmp.XXXXXX" 2>/dev/null)" || {
      rollback_tmp=""
      return 1
    }
    _cct_system chmod 600 "$rollback_tmp" 2>/dev/null &&
      _cct_system cp "$backup" "$rollback_tmp" 2>/dev/null &&
      _cct_system chmod 600 "$rollback_tmp" 2>/dev/null &&
      [ "$(_cct_wallet_mode "$rollback_tmp")" = "600" ] &&
      _cct_system mv "$rollback_tmp" "$CCT_ENV_FILE" 2>/dev/null || return 1
    rollback_tmp=""
  }
  # shellcheck disable=SC2317,SC2329
  _cct_wallet_on_signal() {
    trap '' HUP INT TERM
    if [ "$transaction_pending" -eq 1 ]; then
      if _cct_wallet_restore_locked; then
        transaction_pending=0
        echo "❌ 시그널 수신 - 지갑 되돌리기 완료" >&2
      else
        echo "❌ 시그널 수신 - 지갑 되돌리기 실패" >&2
      fi
    fi
    exit 1
  }
  trap '_cct_wallet_cleanup' EXIT
  trap '_cct_wallet_on_signal' HUP INT TERM

  _cct_wallet_acquire_lock "$lock" || exit 1
  lock_owner="$_cct_wallet_lock_owner"
  locked=1
  _cct_wallet_lock_candidate=""
  _cct_wallet_path_state
  wallet_state=$?
  if [ "$wallet_state" -eq 2 ] ||
    { [ "$operation" != "store" ] && [ "$wallet_state" -ne 0 ]; }; then
    echo "❌ 지갑 경로가 읽을 수 있는 일반 파일이 아닙니다: $CCT_ENV_FILE" >&2
    exit 1
  fi
  # 폴백 상태가 있으면 지갑을 바꾸기 전에 폴백 잠금도 잡는다(순서: 지갑 → 폴백). 못 잡으면 지갑도 바꾸지
  # 않는다 - 지갑만 바뀌면 rename 뒤 제외(-라벨)가 사라지는 식으로 상태가 조용히 어긋난다.
  fb_locked=0
  if [ -d "$(_cct_fb_dir)" ] && [ ! -L "$(_cct_fb_dir)" ]; then
    _cct_fb_lock || {
      echo "❌ 지갑을 변경하지 않았습니다. 폴백 상태가 잠겨 있습니다 ($(_cct_fb_dir)/.lock). 잠시 뒤 다시 시도하세요." >&2
      exit 1
    }
    fb_locked=1
  fi
  case "$operation" in
    remove)
      active="$(_cct_active_label)"
      if [ "$active" = "$old_label" ]; then active_action=delete
      else active_action=""; fi
      ;;
    rename)
      active="$(_cct_active_label)"
      if [ "$active" = "$old_label" ]; then active_action="write"
      else active_action=""; fi
      ;;
  esac

  tmp="$(_cct_system mktemp "${CCT_ENV_FILE}.tmp.XXXXXX" 2>/dev/null)" || {
    echo "❌ 지갑 임시 파일 생성 실패: $CCT_ENV_FILE" >&2
    exit 1
  }
  _cct_system chmod 600 "$tmp" 2>/dev/null || {
    echo "❌ 지갑 임시 파일 권한 설정 실패: $CCT_ENV_FILE" >&2
    exit 1
  }

  case "$operation" in
    store)
      if [ -f "$CCT_ENV_FILE" ]; then
        tok="$tok" lbl="$old_label" _cct_system awk -v k="$old_key" '
          BEGIN { t = ENVIRON["tok"]; l = ENVIRON["lbl"]; key_seen = 0; label_seen = 0 }
          $0 ~ ("^" k "=") {
            print k "=" t
            key_seen = 1
            next
          }
          $0 ~ ("^#cctlabel:" k "=") {
            print "#cctlabel:" k "=" l
            label_seen = 1
            next
          }
          { print }
          END {
            if (!key_seen) print k "=" t
            if (!label_seen) print "#cctlabel:" k "=" l
          }
        ' "$CCT_ENV_FILE" > "$tmp" || {
          echo "❌ 지갑 내용 생성 실패: $CCT_ENV_FILE" >&2
          exit 1
        }
      else
        builtin printf '%s=%s\n#cctlabel:%s=%s\n' "$old_key" "$tok" "$old_key" "$old_label" > "$tmp" || {
          echo "❌ 지갑 내용 생성 실패: $CCT_ENV_FILE" >&2
          exit 1
        }
      fi
      ;;
    remove)
      _cct_system awk -v k="$old_key" '
        BEGIN { key_seen = 0 }
        index($0, k "=") == 1 { key_seen = 1; next }
        index($0, "#cctlabel:" k "=") == 1 { next }
        { print }
        END { if (!key_seen) exit 42 }
      ' "$CCT_ENV_FILE" > "$tmp" || {
        echo "❌ 지갑 계정 삭제 내용 생성 실패: $CCT_ENV_FILE" >&2
        exit 1
      }
      ;;
    rename)
      _cct_system awk -v oldk="$old_key" -v newk="$new_key" -v newlabel="$new_label" '
        BEGIN { key_seen = 0; label_seen = 0; target_seen = 0 }
        index($0, oldk "=") == 1 {
          print newk substr($0, length(oldk) + 1)
          key_seen = 1
          next
        }
        index($0, newk "=") == 1 {
          target_seen = 1
          print
          next
        }
        index($0, "#cctlabel:" oldk "=") == 1 {
          print "#cctlabel:" newk "=" newlabel
          label_seen = 1
          next
        }
        { print }
        END {
          if (!key_seen) exit 42
          if (target_seen) exit 43
          if (!label_seen) print "#cctlabel:" newk "=" newlabel
        }
      ' "$CCT_ENV_FILE" > "$tmp" || {
        echo "❌ 지갑 계정 이름 변경 내용 생성 실패: $CCT_ENV_FILE" >&2
        exit 1
      }
      ;;
    *)
      echo "❌ 지갑 변경 종류가 올바르지 않습니다." >&2
      exit 1
      ;;
  esac

  _cct_system chmod 600 "$tmp" 2>/dev/null || {
    echo "❌ 지갑 임시 파일 권한 설정 실패: $CCT_ENV_FILE" >&2
    exit 1
  }

  if [ -e "$CCT_ENV_FILE" ] || [ -L "$CCT_ENV_FILE" ]; then
    [ ! -L "$backup" ] || {
      echo "❌ 지갑 백업 경로가 심볼릭 링크입니다: $backup" >&2
      exit 1
    }
    if [ -e "$backup" ] && [ ! -f "$backup" ]; then
      echo "❌ 지갑 백업 경로가 일반 파일이 아닙니다: $backup" >&2
      exit 1
    fi
    backup_tmp="$(_cct_system mktemp "${backup}.tmp.XXXXXX" 2>/dev/null)" || {
      echo "❌ 지갑 백업 임시 파일 생성 실패: $backup" >&2
      exit 1
    }
    _cct_system chmod 600 "$backup_tmp" 2>/dev/null || {
      echo "❌ 지갑 백업 임시 파일 권한 설정 실패: $backup" >&2
      exit 1
    }
    _cct_system cp "$CCT_ENV_FILE" "$backup_tmp" 2>/dev/null || {
      echo "❌ 지갑 백업 생성 실패: $backup" >&2
      exit 1
    }
    _cct_system chmod 600 "$backup_tmp" 2>/dev/null || {
      echo "❌ 지갑 백업 권한 설정 실패: $backup" >&2
      exit 1
    }
    [ "$(_cct_wallet_mode "$backup_tmp")" = "600" ] || {
      echo "❌ 지갑 백업 권한 확인 실패: $backup" >&2
      exit 1
    }
    _cct_system mv "$backup_tmp" "$backup" 2>/dev/null || {
      echo "❌ 지갑 백업 원자적 교체 실패: $backup" >&2
      exit 1
    }
    backup_tmp=""
  fi

  [ -z "$active_action" ] || transaction_pending=1
  _cct_system mv "$tmp" "$CCT_ENV_FILE" 2>/dev/null || {
    echo "❌ 지갑 원자적 교체 실패: $CCT_ENV_FILE" >&2
    exit 1
  }
  tmp=""
  [ "$transaction_pending" -eq 0 ] || trap '' HUP INT TERM
  active_failed=0
  case "$active_action" in
    "") ;;
    delete) _cct_active_delete_checked || active_failed=1 ;;
    write) _cct_active_write_atomic "$active_label" || active_failed=1 ;;
    *) active_failed=1 ;;
  esac
  if [ "$active_failed" -ne 0 ]; then
    if _cct_wallet_restore_locked; then
      transaction_pending=0
      echo "❌ 활성 계정 변경 실패 - 지갑 되돌리기 완료" >&2
    else
      echo "❌ 활성 계정 변경 실패 - 지갑 되돌리기도 실패" >&2
    fi
    trap '_cct_wallet_on_signal' HUP INT TERM
    exit 1
  fi
  if [ "$transaction_pending" -eq 1 ]; then
    transaction_pending=0
    trap '_cct_wallet_on_signal' HUP INT TERM
  fi
  # 폴백 상태 정합(지갑 잠금 안에서 폴백 잠금, 한 방향). 실패해도 지갑 변경은 유지한다.
  [ "$fb_locked" -eq 0 ] || _cct_fb_on_wallet_change "$operation" "$old_label" "$new_label" || true
  [ -z "$active_action" ] || success_rc=10
  trap '' HUP INT TERM
  trap - EXIT
  _cct_wallet_cleanup
  rc=$?
  [ "$rc" -eq 0 ] || exit "$rc"
  exit "$success_rc"
)

_cct_wallet_store_account() {
  _cct_wallet_mutate store "$1" "$2" "" "" "" ""
}

_cct_wallet_remove_account() {
  local rc
  _cct_wallet_active_changed=0
  if _cct_wallet_mutate remove "$1" "$2" "" "" "${3-}" ""; then
    rc=0
  else
    rc=$?
  fi
  case "$rc" in
    0) return 0 ;;
    10) _cct_wallet_active_changed=1; return 0 ;;
    *) return "$rc" ;;
  esac
}

_cct_wallet_rename_account() {
  local rc
  _cct_wallet_active_changed=0
  if _cct_wallet_mutate rename "$1" "$2" "$3" "$4" "${5-}" "$4"; then
    rc=0
  else
    rc=$?
  fi
  case "$rc" in
    0) return 0 ;;
    10) _cct_wallet_active_changed=1; return 0 ;;
    *) return "$rc" ;;
  esac
}

_cct_add_internal() {
  local label key tok dupkey existing_label ans action _cct_wallet_token
  [ "$#" -eq 1 ] || { echo "사용법: cct add <라벨>    예: cct add alt1"; return 2; }
  label="$1"
  # 입력 검증을 토큰 붙여넣기 전에 먼저 (실패 시 헛수고 방지)
  _cct_reserved_label "$label" && { echo "❌ 예약어(서브커맨드)는 라벨로 쓸 수 없습니다 ('$label'). 다른 이름을 쓰세요." >&2; return 2; }
  _cct_validate_label "$label" || return 2
  key="$(_cct_key "$label")"
  _cct_wallet_require_safe || return 1
  echo "[$label] 등록 - ⚠️ 'claude auth login' 때 브라우저가 '$label' 계정이었는지 먼저 확인하세요."
  echo "  (auth status는 어느 계정인지 알려주지 않습니다. 중복 발급은 여기서만 막을 수 있습니다.)"
  echo "  'claude setup-token' 토큰을 붙여넣고 엔터를 누르세요 (화면 미표시):"
  if ! read -rs tok; then echo; tok=""; else echo; fi
  tok="${tok//$'\r'/}"   # N3: CRLF 제거 → 중복감지/저장 일관성
  [ -n "$tok" ] || { echo "❌ 입력이 없어 취소했습니다."; return 1; }
  # N5: 디렉터리만 먼저 보장. 지갑 파일 자체는 잠금 안에서 원자적으로 생성/교체한다.
  _cct_system mkdir -p "$(_cct_parent_dir "$CCT_ENV_FILE")" 2>/dev/null || {
    echo "❌ 폴더 생성 실패: $(_cct_parent_dir "$CCT_ENV_FILE")" >&2
    return 1
  }
  # C#1: 키가 이미 있으면 원본 라벨 비교 — 같은 라벨이면 조용히 갱신, 다른 라벨이면 충돌 경고+확인(기본 거부)
  if _cct_account_exists "$key"; then
    action="갱신"
    existing_label="$(_cct_label_for "$key")" || {
      echo "❌ 기존 라벨 주석이 올바르지 않습니다 (키: $key)." >&2
      return 1
    }
    if [ "$existing_label" != "$label" ]; then
      echo "⚠️  '$label' 라벨은 기존 '$existing_label' 라벨과 같은 키($key)로 정규화됩니다 (대소문자, 기호 차이)." >&2
      printf '   기존 토큰을 덮어쓸까요? [y/N] ' >&2
      read -r ans || ans=
      case "$ans" in y|Y|yes|YES) ;; *) echo "취소했습니다. 기존 '$existing_label' 라벨을 유지합니다." >&2; return 1 ;; esac
    fi
  else action="추가"; fi
  # 동일 토큰 중복 감지: 다른 라벨과 값이 같으면 같은 계정 재사용(브라우저 세션) 의심 — 경고만
  dupkey="$(_cct_system grep -oE '^CCT_TOKEN_[A-Za-z0-9_]+' "$CCT_ENV_FILE" 2>/dev/null | while IFS= read -r ek; do
    [ "$ek" = "$key" ] && continue
    [ "$(_cct_envtok "$ek")" = "$tok" ] && { printf '%s' "$ek"; break; }
  done || true)"
  [ -n "$dupkey" ] && echo "⚠️  이 토큰은 기존 '$dupkey'에 저장된 토큰과 같습니다. 같은 계정 재사용이 의심됩니다. 다시 로그인했는지 확인하세요. 저장은 진행합니다."
  _cct_wallet_token="$tok"
  unset tok
  _cct_wallet_store_account "$key" "$label" || {
    unset _cct_wallet_token
    echo "❌ [$label] 저장 실패 ($action). 경로와 권한을 확인하세요: $CCT_ENV_FILE" >&2
    return 1
  }
  unset _cct_wallet_token
  echo "✓ [$label] $action 완료"
  echo "→ 사용은 'cct $label', 점검은 'cct check $label' 명령을 실행하세요."
}

_cct_add() {
  local label="${1-}" rc
  [ "$#" -eq 1 ] || {
    echo "사용법: cct add <라벨>    예: cct add alt1"
    return 2
  }
  # Both tools are required; the fallback is not an if-then-else branch.
  # shellcheck disable=SC2015
  [ -x /usr/bin/env ] && [ -x /bin/bash ] || {
    echo "❌ 안전한 토큰 입력 환경을 시작할 수 없습니다." >&2
    return 1
  }
  /usr/bin/env -i \
    HOME="${HOME:-}" PATH="/usr/bin:/bin" \
    CCT_ENV_FILE="$CCT_ENV_FILE" \
    CCT_ACTIVE_FILE="${CCT_ACTIVE_FILE:-}" \
    CCT_STICKY="${CCT_STICKY:-1}" \
    CCT_DEFAULT_LABEL="${CCT_DEFAULT_LABEL:-main}" \
    CCT_DISABLE_WEB_FEATURES="${CCT_DISABLE_WEB_FEATURES:-1}" \
    /bin/bash --noprofile --norc -c \
      '. "$1"; _cct_add_internal "$2"' cct-add "$_CCT_SCRIPT_FILE" "$label"
  rc=$?
  [ "$rc" -eq 0 ] || return "$rc"
  if [ "${CCT_STICKY:-1}" != "0" ] && [ "$(_cct_active_label)" = "$label" ]; then
    export CLAUDE_CODE_OAUTH_TOKEN
    # 미러는 이름만 export — 값은 아래 일반 대입으로만 흐른다
    # (하이재킹된 export 함수가 회전 토큰 값을 관찰하지 못하게, 회전 봉쇄 계약 유지)
    export ANTHROPIC_OAUTH_TOKEN
    if [ "${CCT_DISABLE_WEB_FEATURES:-1}" = "0" ]; then
      unset CLAUDE_CODE_DISABLE_ADVISOR_TOOL CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
      case "${CLAUDE_CODE_DISABLE_ADVISOR_TOOL+x}${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC+x}${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH+x}${DISABLE_TELEMETRY+x}${DISABLE_ERROR_REPORTING+x}${DISABLE_BUG_COMMAND+x}${DISABLE_FEEDBACK_COMMAND+x}" in
        "") ;;
        *) return 1 ;;
      esac
      /usr/bin/env | /usr/bin/grep -q '^CLAUDE_CODE_OAUTH_TOKEN=' || return 1
    else
      # 상속된 NONESSENTIAL 을 지워 자식 claude 자동업데이트 차단 누수를 막고(존재하면 안 됨),
      # 구버전이 export 한 DISABLE_TELEMETRY 도 지운다(Claude Code 기능 플래그 평가를 끄므로, 존재하면 안 됨).
      # 부재는 opt-out 분기와 같은 ${VAR+x} 가드로 검증한다.
      unset CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC DISABLE_TELEMETRY
      export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 DISABLE_ERROR_REPORTING=1 DISABLE_BUG_COMMAND=1 DISABLE_FEEDBACK_COMMAND=1 CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1
      case "${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC+x}${DISABLE_TELEMETRY+x}" in
        "") ;;
        *) return 1 ;;
      esac
      /usr/bin/env | /usr/bin/grep -q '^CLAUDE_CODE_OAUTH_TOKEN=' &&
        /usr/bin/env | /usr/bin/grep -q '^CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1$' &&
        /usr/bin/env | /usr/bin/grep -q '^DISABLE_ERROR_REPORTING=1$' &&
        /usr/bin/env | /usr/bin/grep -q '^DISABLE_BUG_COMMAND=1$' &&
        /usr/bin/env | /usr/bin/grep -q '^DISABLE_FEEDBACK_COMMAND=1$' &&
        /usr/bin/env | /usr/bin/grep -q '^CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1$' ||
        return 1
    fi
    CLAUDE_CODE_OAUTH_TOKEN="$(
      /usr/bin/env -i \
        HOME="${HOME:-}" PATH="/usr/bin:/bin" \
        CCT_ENV_FILE="$CCT_ENV_FILE" CCT_STICKY=0 \
        /bin/bash --noprofile --norc -c '
          . "$1"
          value="$(_cct_envtok "$(_cct_key "$2")")"
          [ -n "$value" ] || exit 1
          builtin printf "%s" "$value"
        ' cct-refresh "$_CCT_SCRIPT_FILE" "$label" || {
          /usr/bin/printf '%s' "$CLAUDE_CODE_OAUTH_TOKEN"
          exit 1
        }
    )"
    rc=$?
    # gjc/aside 등 env 상속 도구도 갱신 토큰 즉시 추종 (일반 대입 — builtin 미경유)
    ANTHROPIC_OAUTH_TOKEN="$CLAUDE_CODE_OAUTH_TOKEN"
    return "$rc"
  fi
}

# 계정 지문: org-id + rate-limit 윈도. 7d_reset 가 동일하면 같은 계정(중복)
_cct_fp_one() (
  local tok H org r5 r7 u5
  unset -f read printf tr awk curl timeout gtimeout perl mktemp chmod cp mv command builtin 2>/dev/null || true
  _cct_validate_label "${1-}" || return
  tok="$(_cct_envtok "$(_cct_key "$1")")"
  [ -n "$tok" ] || { printf '  %-8s 토큰 없음\n' "$1"; return; }
  H="$(
    builtin printf 'Authorization: Bearer %s\n' "$tok" |
      _cct_system curl -s -m 25 -D - -o /dev/null https://api.anthropic.com/v1/messages \
        -H @- -H "anthropic-version: 2023-06-01" \
        -H "anthropic-beta: oauth-2025-04-20" -H "content-type: application/json" \
        -d "{\"model\":\"$CCT_PROBE_MODEL\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}" \
        2>/dev/null || true
  )"
  org="$(printf '%s' "$H" | awk -F': ' 'tolower($1)=="anthropic-organization-id"{print $2}' | tr -d '\r' | cut -c1-8 || true)"
  r5="$(printf '%s' "$H" | awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-5h-reset"{print $2}' | tr -d '\r' || true)"
  r7="$(printf '%s' "$H" | awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d-reset"{print $2}' | tr -d '\r' || true)"
  u5="$(printf '%s' "$H" | awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-5h-utilization"{print $2}' | tr -d '\r' || true)"
  [ -n "$org" ] || { printf '  %-8s 응답 실패\n' "$1"; return; }
  printf '  %-8s org:%s  7d_reset:%-11s  5h_reset:%-11s  util5h:%s\n' "$1" "$org" "$r7" "$r5" "$u5"
)

# stdin 첫 줄의 토큰이 지갑의 어느 라벨인지 라벨만 출력한다(오프라인). 외부 서비스가 쓰는
# 토큰을 계정에 귀속할 때 지갑 형식을 직접 파싱하지 않게 하려는 것이다.
# 받은 토큰은 builtin(read·매개변수 확장·[ = ])으로만 다룬다 - 외부 명령 인자·출력·파일에 넣지 않는다.
# 종료: 0 일치 / 1 불일치(지갑 없음·빈 지갑 포함) / 2 사용법 / 3 지갑을 읽을 수 없음
_cct_label_of() {
  local tok="" state found
  [ "$#" -eq 0 ] || { echo "사용법: cct label-of < 토큰" >&2; return 2; }
  IFS= read -r tok || [ -n "$tok" ] || tok=""
  tok="${tok%$'\r'}"
  tok="${tok#"${tok%%[![:space:]]*}"}"
  tok="${tok%"${tok##*[![:space:]]}"}"
  [ -n "$tok" ] || { echo "사용법: cct label-of < 토큰" >&2; return 2; }
  state=0
  _cct_wallet_path_state || state=$?   # 조건 안에서 불러 set -e 셸에서도 3 으로 갈라 돌려준다
  [ "$state" -ne 1 ] || return 1
  [ "$state" -eq 0 ] || { echo "❌ 지갑 경로가 읽을 수 있는 일반 파일이 아닙니다: $CCT_ENV_FILE" >&2; return 3; }
  found="$(_cct_labels | _cct_system sort -u | while IFS= read -r lc; do
    [ -n "$lc" ] || continue
    [ "$(_cct_envtok "$(_cct_key "$lc")")" = "$tok" ] || continue
    builtin printf '%s\n' "$lc"
    break
  done)"
  tok=""
  [ -n "$found" ] || return 1
  builtin printf '%s\n' "$found"
}

# ── 외부 서비스 계정 지정 (svc-use / svc-ls) ─────────────────────────────
# 서비스 폴더(<CCT_SERVICES_DIR>/<이름>/)에 서비스 쪽이 auth/ 를 만들어 두면, cct 가 고른 계정의
# setup-token 을 auth/token(600)에 쓰고 assign.jsonl 에 {"ts","label"} 한 줄을 남긴다(토큰 없음).
# 서비스는 호출마다 auth/token 을 읽어 그 계정을 쓴다. 어느 단계도 심링크는 따라가지 않는다.
_cct_services_dir() { builtin printf '%s' "${CCT_SERVICES_DIR:-$HOME/.claude/cct-services}"; }

_cct_svc_valid_name() {  # [a-z0-9_-]{1,32}
  case "${1-}" in ""|*[!a-z0-9_-]*) return 1 ;; esac
  [ "${#1}" -le 32 ]
}

# 계정 지정을 받는 서비스면 auth 폴더 경로를 출력한다. rc 1 = 지정을 받지 않음(없음·심링크·폴더 아님).
_cct_svc_auth_dir() {
  local root svc
  root="$(_cct_services_dir)"; svc="$root/$1"
  [ -d "$root" ] && [ ! -L "$root" ] || return 1
  [ -d "$svc" ] && [ ! -L "$svc" ] || return 1
  [ -d "$svc/auth" ] && [ ! -L "$svc/auth" ] || return 1
  builtin printf '%s' "$svc/auth"
}

# auth/token 원자 교체. 임시 파일은 같은 폴더의 .token.XXXXXX(서비스 쪽이 이 이름을 안다).
# 토큰은 builtin printf 로만 쓴다 - 외부 명령 인자에 넣지 않는다.
_cct_svc_write_token() (
  auth="$1"; tok="$2"; f="$auth/token"; tmp=""
  umask 077
  [ -x /bin/rm ] || exit 1
  trap '[ -z "$tmp" ] || /bin/rm -f -- "$tmp" 2>/dev/null' EXIT
  trap 'exit 1' HUP INT TERM
  [ ! -L "$f" ] || exit 1
  if [ -e "$f" ] && [ ! -f "$f" ]; then exit 1; fi
  tmp="$(_cct_system mktemp "$auth/.token.XXXXXX" 2>/dev/null)" || exit 1
  _cct_system chmod 600 "$tmp" 2>/dev/null || exit 1
  builtin printf '%s\n' "$tok" > "$tmp" 2>/dev/null || exit 1
  tok=""
  _cct_system mv -f "$tmp" "$f" 2>/dev/null || exit 1
  tmp=""
)

# assign.jsonl 에 덧붙일 수 있는 상태인지(심링크·일반 파일 아님·쓰기 불가면 rc 1). 토큰을 바꾸기 전에 본다.
_cct_svc_log_ok() {
  local f
  f="$(_cct_services_dir)/$1/assign.jsonl"
  [ ! -L "$f" ] || return 1
  if [ -e "$f" ]; then [ -f "$f" ] && [ -w "$f" ]; else [ -w "$(_cct_services_dir)/$1" ]; fi
}

_cct_svc_log() {  # $1 서비스  $2 JSON 라벨 값("\"beta\"" 또는 null)  [$3 덧붙일 JSON 필드(",\"reason\":...")]
  local f
  f="$(_cct_services_dir)/$1/assign.jsonl"
  _cct_svc_log_ok "$1" || return 1
  ( umask 077; builtin printf '{"ts":%s,"label":%s%s}\n' "$(_cct_fb_now)" "$2" "${3-}" >> "$f" ) 2>/dev/null || return 1
  # 줄은 이미 붙었다. 권한 조정 실패(다른 소유자 등)를 실패로 돌려주면 호출자가 토큰만 되돌려 기록과 어긋난다
  _cct_system chmod 600 "$f" 2>/dev/null || true
}

# 종료: 0 성공 / 1 실패(토큰 없음, 지정을 받지 않는 서비스, 쓰기 실패) / 2 사용법·형식 오류
_cct_svc_use() {
  local name="${1-}" label="${2-}" auth tok
  [ "$#" -eq 2 ] || { echo "사용법: cct svc-use <서비스> <라벨|--clear>" >&2; return 2; }
  _cct_svc_valid_name "$name" || { echo "❌ 서비스 이름은 1~32자의 영문 소문자, 숫자, _, -만 허용합니다 (받은 값: '$name')." >&2; return 2; }
  [ "$label" = "--clear" ] || _cct_validate_label "$label" || return 2
  auth="$(_cct_svc_auth_dir "$name")" || {
    echo "❌ '$name' 서비스는 계정 지정을 받지 않습니다. $(_cct_services_dir)/$name/auth 폴더가 없거나 심볼릭 링크입니다." >&2
    return 1
  }
  [ "$label" = "--clear" ] || _cct_wallet_require_safe || return 1
  _cct_svc_locked _cct_svc_use_body "$name" "$label" "$auth"
}

_cct_svc_use_body() {  # 잠금 안. $1 서비스 $2 라벨|--clear $3 auth 폴더
  local name="$1" label="$2" auth="$3" tok
  _cct_svc_log_ok "$name" || { echo "❌ 지정 기록을 쓸 수 없습니다. 경로가 심볼릭 링크이거나 일반 파일이 아니거나 쓰기 불가 상태입니다: $(_cct_services_dir)/$name/assign.jsonl" >&2; return 1; }
  if [ "$label" = "--clear" ]; then
    [ ! -L "$auth/token" ] || { echo "❌ 토큰 파일이 심볼릭 링크입니다: $auth/token" >&2; return 1; }
    if [ -e "$auth/token" ]; then /bin/rm -f -- "$auth/token" 2>/dev/null || { echo "❌ 토큰 파일 삭제 실패: $auth/token" >&2; return 1; }; fi
    _cct_svc_log "$name" null || { echo "❌ 지정 기록 실패: $(_cct_services_dir)/$name/assign.jsonl" >&2; return 1; }
    echo "✅ $name: 계정 지정을 해제했습니다. 서비스 기본값을 씁니다."
    return 0
  fi
  tok="$(_cct_envtok "$(_cct_key "$label")")"
  [ -n "$tok" ] || { echo "❌ '$label' 계정 토큰 없음" >&2; return 1; }
  _cct_svc_write_token "$auth" "$tok" || { tok=""; echo "❌ 토큰 파일 쓰기 실패: $auth/token" >&2; return 1; }
  tok=""
  _cct_svc_log "$name" "\"$label\"" || {
    echo "❌ 토큰은 바꿨지만 지정 기록을 쓰지 못했습니다. 사용량 귀속이 틀릴 수 있습니다: $(_cct_services_dir)/$name/assign.jsonl" >&2
    return 1
  }
  echo "✅ $name → $label (서비스의 다음 호출부터 적용)"

}

# svc-use·svc-fallback·svc-429 의 상태 변경은 cct 폴백 잠금 하나로 직렬화한다. 서브셸이라 Ctrl-C 로 끊겨도
# 잠금 주인(서브셸 PID)이 죽어 다음 호출이 회수한다. 한 서비스 폴더는 지갑 하나만 다룬다고 가정한다.
_cct_svc_locked() (
  _cct_fb_ensure_dir || { echo "❌ 폴백 상태 폴더를 만들 수 없습니다: $(_cct_fb_dir)" >&2; exit 1; }
  _cct_fb_lock || { echo "❌ 폴백 상태가 잠겨 있습니다: $(_cct_fb_dir)" >&2; exit 1; }
  rc=0
  "$@" || rc=$?
  _cct_fb_unlock
  exit "$rc"
)

_cct_svc_epoch_ok() {  # 선행 0 없는 10자리 이하 숫자
  case "${1-}" in ''|0*|*[!0-9]*) return 1 ;; esac
  [ "${#1}" -le 10 ]
}

# 429 폴백 켜짐이면 rc 0 과 켠 epoch. <서비스>/fallback 이 심링크 아닌 일반 파일일 때만 켜짐이고,
# 내용이 "on <epoch>" 가 아니면 지금 켠 것으로 본다(그 이전 429 는 모두 무시된다).
_cct_svc_fb_on() {
  local f line="" e=""
  f="$(_cct_services_dir)/$1/fallback"
  [ -f "$f" ] && [ ! -L "$f" ] || return 1
  { IFS= read -r line < "$f"; } 2>/dev/null || true
  case "$line" in "on "*) e="${line#on }" ;; esac
  _cct_svc_epoch_ok "$e" || e="$(_cct_fb_now)"
  builtin printf '%s' "$e"
}

# 지금 지정 구간: assign.jsonl 마지막 줄의 라벨과 ts. 그 라벨의 지갑 토큰이 auth/token 과 같을 때만 유효하다
# (같은 토큰을 가진 다른 라벨과 헷갈리지 않게). 출력 "라벨 ts". 토큰은 builtin 으로만 비교한다.
_cct_svc_segment() {  # $1 서비스 $2 auth 폴더
  local f last lab ts cur="" tok
  f="$(_cct_services_dir)/$1/assign.jsonl"
  [ -f "$f" ] && [ ! -L "$f" ] || return 1
  last="$(_cct_system awk 'NF { l = $0 } END { print l }' "$f" 2>/dev/null)"
  lab="$(builtin printf '%s\n' "$last" | _cct_system sed -n 's/.*"label":"\([a-z0-9_]*\)".*/\1/p')"
  ts="$(builtin printf '%s\n' "$last" | _cct_system sed -n 's/^{"ts":\([0-9]*\),.*/\1/p')"
  [ -n "$lab" ] && _cct_svc_epoch_ok "$ts" || return 1
  [ -f "$2/token" ] && [ ! -L "$2/token" ] || return 1
  { IFS= read -r cur < "$2/token"; } 2>/dev/null || [ -n "$cur" ] || return 1
  tok="$(_cct_envtok "$(_cct_key "$lab")")"
  if [ -z "$tok" ] || [ "$tok" != "$cur" ]; then cur=""; tok=""; return 1; fi
  cur=""; tok=""
  builtin printf '%s %s' "$lab" "$ts"
}

# 종료: 0 성공 / 1 지정을 받지 않는 서비스·일반 파일 아님·쓰기 실패 / 2 사용법
_cct_svc_fallback() {
  local name="${1-}" mode="${2-}"
  [ "$#" -eq 2 ] || { echo "사용법: cct svc-fallback <서비스> on|off" >&2; return 2; }
  _cct_svc_valid_name "$name" || { echo "❌ 서비스 이름은 1~32자의 영문 소문자, 숫자, _, -만 허용합니다 (받은 값: '$name')." >&2; return 2; }
  case "$mode" in on|off) ;; *) echo "사용법: cct svc-fallback <서비스> on|off" >&2; return 2 ;; esac
  _cct_svc_auth_dir "$name" >/dev/null || {
    echo "❌ '$name' 서비스는 계정 지정을 받지 않습니다. $(_cct_services_dir)/$name/auth 폴더가 없거나 심볼릭 링크입니다." >&2
    return 1
  }
  _cct_svc_locked _cct_svc_fallback_body "$name" "$mode"
}

_cct_svc_fallback_body() {  # 잠금 안. $1 서비스 $2 on|off
  local f
  f="$(_cct_services_dir)/$1/fallback"
  if [ -e "$f" ] || [ -L "$f" ]; then
    [ -f "$f" ] && [ ! -L "$f" ] || { echo "❌ 일반 파일이 아닙니다: $f" >&2; return 1; }
  fi
  if [ "$2" = off ]; then
    [ ! -e "$f" ] || /bin/rm -f -- "$f" 2>/dev/null || { echo "❌ 삭제 실패: $f" >&2; return 1; }
    echo "✅ $1: 429 폴백 꺼짐"
    return 0
  fi
  builtin printf 'on %s\n' "$(_cct_fb_now)" | _cct_fb_write "$f" || { echo "❌ 쓰기 실패: $f" >&2; return 1; }
  echo "✅ $1: 429 때 cct 폴백 순서를 따릅니다."
}

# 서비스가 지금 지정 계정으로 429 를 받았다고 알린다(서비스 쪽 감시가 부른다). 오프라인 - 프로브만 1회.
# 종료: 0 처리함(전환·머묾·꺼짐·무시) / 1 실패(지갑·잠금·막힘·토큰·기록) / 2 사용법
_cct_svc_429() {
  local name="${1-}" label="${2-}" ev="${3-}" auth out rc line probe="" plabel rest pfp prec
  [ "$#" -eq 3 ] || { echo "사용법: cct svc-429 <서비스> <라벨> <epoch>" >&2; return 2; }
  _cct_svc_valid_name "$name" || { echo "❌ 서비스 이름은 1~32자의 영문 소문자, 숫자, _, -만 허용합니다 (받은 값: '$name')." >&2; return 2; }
  _cct_validate_label "$label" || return 2
  _cct_svc_epoch_ok "$ev" || { echo "❌ epoch는 선행 0이 없는 10자리 이하 숫자여야 합니다 (받은 값: '$ev')." >&2; return 2; }
  # 경로(루트·서비스·auth 심링크)를 먼저 확인한 뒤 켜짐을 읽는다. 꺼져 있으면 폴백 폴더·잠금을 만들지 않고 끝낸다
  auth="$(_cct_svc_auth_dir "$name")" || {
    echo "❌ '$name' 서비스는 계정 지정을 받지 않습니다. $(_cct_services_dir)/$name/auth 폴더가 없거나 심볼릭 링크입니다." >&2
    return 1
  }
  _cct_svc_fb_on "$name" >/dev/null || { echo "꺼짐"; return 0; }
  _cct_wallet_require_safe || return 1
  rc=0
  out="$(_cct_svc_locked _cct_svc_429_body "$name" "$label" "$ev" "$auth")" || rc=$?
  while IFS= read -r line; do
    case "$line" in "@probe "*) probe="${line#@probe }" ;; "") ;; *) builtin printf '%s\n' "$line" ;; esac
  done <<CCT_SVC_OUT
$out
CCT_SVC_OUT
  if [ -n "$probe" ]; then
    plabel="${probe%% *}"; rest="${probe#* }"; pfp="${rest%% *}"; prec="${rest#* }"
    if [ -n "$pfp" ]; then
      if [ "${CCT_FALLBACK_PROBE_SYNC:-0}" = "1" ]; then
        _cct_fb_probe "$plabel" "$pfp" "$prec"
      else
        ( trap '' HUP; _cct_fb_probe "$plabel" "$pfp" "$prec" ) </dev/null >/dev/null 2>&1 &
      fi
    fi
  fi
  return "$rc"
}

# 이 토큰을 쓰는 다른 라벨이 지금 막혀 있으면 rc 0 (같은 토큰의 별칭 라벨을 후보에서 빼려고).
_cct_svc_tok_blocked() {  # $1 토큰 $2 지금
  local f bl tok
  f="$(_cct_fb_dir)/blocked"
  [ -f "$f" ] && [ ! -L "$f" ] || return 1
  while IFS= read -r bl; do
    [ -n "$bl" ] || continue
    _cct_fb_is_blocked "$bl" "$2" || continue
    tok="$(_cct_envtok "$(_cct_key "$bl")")"
    if [ -n "$tok" ] && [ "$tok" = "$1" ]; then tok=""; return 0; fi
  done <<CCT_SVC_BLOCKED
$(_cct_system awk -F '\t' '{ print $1 }' "$f" 2>/dev/null)
CCT_SVC_BLOCKED
  tok=""
  return 1
}

# 서비스 폴백의 다음 계정: _cct_fb_pick_next 와 같되, 막힌 라벨과 토큰이 같은 후보도 건너뛴다.
# cct 런의 헬퍼(_cct_fb_pick_next)는 바꾸지 않는다.
_cct_svc_pick_next() {  # $1 실패 라벨
  local failed="$1" ftok lc inc tok now tab lines
  tab="$(builtin printf '\t')"
  ftok="$(_cct_envtok "$(_cct_key "$failed")")"
  now="$(_cct_fb_now)"
  lines="$(_cct_fb_order_lines)"
  [ -n "$lines" ] || return 1
  while IFS="$tab" read -r lc inc; do
    [ -n "$lc" ] && [ "$inc" = "1" ] && [ "$lc" != "$failed" ] || continue
    ! _cct_fb_is_blocked "$lc" "$now" || continue
    tok="$(_cct_envtok "$(_cct_key "$lc")")"
    [ -n "$tok" ] && [ "$tok" != "$ftok" ] || continue
    ! _cct_svc_tok_blocked "$tok" "$now" || continue
    tok=""; ftok=""
    builtin printf '%s' "$lc"
    return 0
  done <<CCT_SVC_ORDER
$lines
CCT_SVC_ORDER
  tok=""; ftok=""
  return 1
}

_cct_svc_429_body() {  # 잠금 안. $1 서비스 $2 라벨 $3 429 시각 $4 auth 폴더
  local on seg slab sts now base bf fp recid next ntok ftok
  on="$(_cct_svc_fb_on "$1")" || { echo "꺼짐"; return 0; }
  seg="$(_cct_svc_segment "$1" "$4")" || { echo "무시 (지정 없음)"; return 0; }
  slab="${seg% *}"; sts="${seg#* }"
  [ "$slab" = "$2" ] || { echo "무시 (지정 라벨 아님)"; return 0; }
  now="$(_cct_fb_now)"
  base="$sts"
  [ "$on" -le "$base" ] || base="$on"
  # CLI 는 시작할 때 토큰을 읽고 첫 메시지는 그 뒤라, 구간 시작 30초 안의 429 는 이전 구간 것일 수 있다
  if [ "$3" -lt $((base + 30)) ] || [ "$3" -gt $((now + 60)) ]; then echo "무시 (구간 밖)"; return 0; fi
  _cct_svc_log_ok "$1" || { echo "❌ 지정 기록을 쓸 수 없습니다: $(_cct_services_dir)/$1/assign.jsonl" >&2; return 1; }
  bf="$(_cct_fb_dir)/blocked"
  if [ -e "$bf" ] || [ -L "$bf" ]; then
    [ -f "$bf" ] && [ ! -L "$bf" ] || { echo "❌ 막힘 기록이 일반 파일이 아닙니다: $bf" >&2; return 1; }
  fi
  fp="$(_cct_fb_fp "$2")"
  recid="$now.svc-$1.$$.${RANDOM:-0}"
  _cct_fb_blocked_put "$2" "$((now + 1800))" rate_limit "$3" "$fp" "$recid" || { echo "❌ 막힘 기록 실패: $bf" >&2; return 1; }
  _cct_fb_debug "svc-429 $1 $2 blocked"
  builtin printf '@probe %s %s %s\n' "$2" "$fp" "$recid"
  next="$(_cct_svc_pick_next "$2")" || next=""
  [ -n "$next" ] || { echo "머묾 $2 (후보 없음)"; return 0; }
  ntok="$(_cct_envtok "$(_cct_key "$next")")"
  _cct_svc_write_token "$4" "$ntok" || { ntok=""; echo "❌ 토큰 파일 쓰기 실패: $4/token" >&2; return 1; }
  ntok=""
  _cct_svc_log "$1" "\"$next\"" ",\"reason\":\"rate_limit\",\"from\":\"$2\"" || {
    ftok="$(_cct_envtok "$(_cct_key "$2")")"
    _cct_svc_write_token "$4" "$ftok" || echo "❌ 토큰 되돌리기도 실패: $4/token" >&2
    ftok=""
    echo "❌ 지정 기록 실패 - 토큰을 $2 로 되돌림: $(_cct_services_dir)/$1/assign.jsonl" >&2
    return 1
  }
  _cct_fb_debug "svc-429 $1 $2 -> $next"
  echo "전환 $2 -> $next"
}

# cct rename 뒤: 마지막 지정 줄이 옛 라벨인 서비스에 새 라벨 지정 줄을 더한다(같은 토큰, 구간은 지금부터).
# 그러지 않으면 지정 구간이 무효가 되어 429 폴백이 조용히 멈춘다. 폴백 잠금은 호출자가 잡고 있다.
_cct_svc_on_rename() {  # $1 옛 라벨 $2 새 라벨
  local root name f last lab rc=0
  root="$(_cct_services_dir)"
  [ -d "$root" ] && [ ! -L "$root" ] || return 0
  while IFS= read -r name; do
    _cct_svc_valid_name "$name" || continue
    _cct_svc_auth_dir "$name" >/dev/null || continue
    f="$root/$name/assign.jsonl"
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    last="$(_cct_system awk 'NF { l = $0 } END { print l }' "$f" 2>/dev/null)"
    lab="$(builtin printf '%s\n' "$last" | _cct_system sed -n 's/.*"label":"\([a-z0-9_]*\)".*/\1/p')"
    [ "$lab" = "$1" ] || continue
    _cct_svc_log "$name" "\"$2\"" ',"reason":"rename"' || rc=1
  done <<CCT_SVC_NAMES
$(_cct_system ls -1 "$root" 2>/dev/null)
CCT_SVC_NAMES
  return "$rc"
}

# 계정 지정을 받는 서비스와 지금 지정된 라벨(오프라인). 상태: ok / unmatched(지갑과 다름) / unset(지정 없음)
_cct_svc_ls() {
  local json=0 root name auth label state lrc seg fb
  case "$#:${1-}" in 0:) ;; 1:--json) json=1 ;; *) echo "사용법: cct svc-ls [--json]" >&2; return 2 ;; esac
  root="$(_cct_services_dir)"
  _cct_wallet_require_safe || return 1   # 지갑을 못 읽으면 모든 서비스가 '지갑과 다름'으로 잘못 보인다
  [ -d "$root" ] && [ ! -L "$root" ] || { [ "$json" -eq 1 ] || echo "  (계정 지정을 받는 서비스 없음)"; return 0; }
  _cct_system ls -1 "$root" 2>/dev/null | while IFS= read -r name; do
    _cct_svc_valid_name "$name" || continue
    auth="$(_cct_svc_auth_dir "$name")" || continue
    label=""; state="unset"; fb=false
    ! _cct_svc_fb_on "$name" >/dev/null || fb=true
    if seg="$(_cct_svc_segment "$name" "$auth")"; then label="${seg% *}"; state="ok"   # 지정한 라벨 우선(같은 토큰의 다른 라벨과 구분)
    elif [ -L "$auth/token" ]; then state="unmatched"
    elif [ -f "$auth/token" ]; then
      lrc=0; label="$(_cct_label_of < "$auth/token" 2>/dev/null)" || lrc=$?
      case "$lrc" in 0) state="ok" ;; 2) label=""; state="unset" ;; *) label=""; state="unmatched" ;; esac   # 2 = 빈 토큰 파일
    fi
    if [ "$json" -eq 1 ]; then
      if [ -n "$label" ]; then builtin printf '{"name":"%s","label":"%s","state":"%s","fallback":%s}\n' "$name" "$label" "$state" "$fb"
      else builtin printf '{"name":"%s","label":null,"state":"%s","fallback":%s}\n' "$name" "$state" "$fb"; fi
    else
      builtin printf '  %-12s %-10s %-10s 폴백:%s\n' "$name" "${label:--}" "$state" "$fb"
    fi
  done
}

_cct_fp() {
  [ "$#" -le 1 ] || {
    echo "사용법: cct fp [라벨]" >&2
    return 2
  }
  echo "계정 지문 (실제 호출) - 7d_reset 값이 같으면 같은 계정(중복)입니다."
  if [ -n "${1-}" ]; then _cct_fp_one "$1"; return; fi
  local labels lc
  labels="$(_cct_labels)"
  [ -n "$labels" ] || { echo "  (등록된 계정 없음)"; return; }
  printf '%s\n' "$labels" | while IFS= read -r lc; do [ -n "$lc" ] && _cct_fp_one "$lc"; done
}

# ── 구독 사용량 (usage) ───────────────────────────────────────────────
# /v1/messages 1토큰 프로브 응답의 unified rate-limit 헤더로 5h/7d 사용률·리셋을 보여준다.
# setup-token 은 user:profile scope 가 없어 공식 /api/oauth/usage 가 403 → 헤더가 유일한 창구.
# 종료코드는 fp 규약: 사용법·라벨 형식 오류만 2, 토큰없음·응답실패는 출력으로 알리고 0.

_cct_usage_pct() {  # $1=0.505 → "51%" (빈 값·비숫자 → "-")
  # 숫자(단일 소수점)만 허용 — 손상 헤더(비숫자·다중 점·점 단독)가 awk 강제변환으로
  # 그럴듯한 % 로 위장하는 것을 막고 "-" 로.
  case "${1-}" in ''|.|*[!0-9.]*|*.*.*) printf '%s' "-"; return 0 ;; esac
  # LC_ALL=C 강제: 쉼표-소수 로케일(de_DE 등)에서 awk 가 "0.505" 를 "." 에서 끊어
  # 0 으로 읽어 모든 사용률이 0% 로 나오는 것을 막는다.
  printf '%s' "$1" | LC_ALL=C _cct_system awk '{ printf "%d%%", ($1 * 100) + 0.5 }' 2>/dev/null || printf '%s' "-"
}

_cct_usage_epoch_fmt() {  # $1=epoch [$2=포맷] → 로컬시각 (GNU date -d@ → BSD date -r 폴백, 실패 시 원문)
  local fmt="${2:-%m-%d %H:%M}"
  case "${1-}" in ''|*[!0-9]*) printf '%s' "${1:--}"; return 0 ;; esac
  _cct_system date -d "@$1" "+$fmt" 2>/dev/null && return 0
  _cct_system date -r "$1" "+$fmt" 2>/dev/null && return 0
  printf '%s' "$1"
}

_cct_usage_bar() {  # $1="51%" → 20칸 게이지 (비숫자 → 전부 빈 칸, 100% 초과 클램프)
  local p filled i out=""
  p="${1%\%}"
  case "$p" in
    ''|*[!0-9]*) filled=0 ;;
    *) filled=$(( (10#$p * 20 + 50) / 100 )); [ "$filled" -le 20 ] || filled=20 ;;
  esac
  i=0
  while [ "$i" -lt 20 ]; do
    if [ "$i" -lt "$filled" ]; then out="${out}█"; else out="${out}░"; fi
    i=$(( i + 1 ))
  done
  printf '%s' "$out"
}

_cct_usage_when() {  # $1=남은시간 $2=로컬시각 → "리셋 3h51m 후 (05:40)" / "리셋 지남 (…)" / "리셋 (-)"
  case "${1-}" in
    지남) printf '초기화 지남 (%s)' "$2" ;;
    -|'') printf '초기화 (%s)' "${2:--}" ;;
    *)    printf '초기화 %s 후 (%s)' "$1" "$2" ;;
  esac
}

_cct_usage_remaining() {  # $1=reset epoch, $2=now epoch → "1d13h"/"1h23m"/"45m"/"지남"/"-"
  case "${1-}" in ''|*[!0-9]*) printf '%s' "-"; return 0 ;; esac
  case "${2-}" in ''|*[!0-9]*) printf '%s' "-"; return 0 ;; esac
  local diff d h m
  # 10# 강제 10진: 가드가 순수숫자를 보장하나 선행 0(예: 0900005000)이 8진수로
  # 오해석돼 "value too great for base" 에러/오값이 나는 것을 막는다.
  diff=$(( 10#$1 - 10#$2 ))
  [ "$diff" -gt 0 ] || { printf '%s' "지남"; return 0; }
  d=$(( diff / 86400 )); h=$(( (diff % 86400) / 3600 )); m=$(( (diff % 3600) / 60 ))
  if [ "$d" -gt 0 ]; then printf '%dd%dh' "$d" "$h"
  elif [ "$h" -gt 0 ]; then printf '%dh%dm' "$h" "$m"
  else printf '%dm' "$m"; fi
}

# ── usage --json 값 헬퍼 ──────────────────────────────────────────────
# 대시보드·스크립트가 파싱할 NDJSON(라벨당 한 줄) 조립용. 화이트리스트를 통과한
# 값만 그대로 쓰고 검증 실패는 전부 null 로 떨어뜨린다. 따옴표·역슬래시가 JSON 에
# 섞이는 경로 자체를 없애 이스케이프를 불필요하게 만든다.

_cct_usage_now() {  # CCT_USAGE_NOW 가 숫자면 그 값, 아니면 현재 epoch (실패 시 0)
  case "${CCT_USAGE_NOW-}" in
    ''|*[!0-9]*) _cct_system date +%s 2>/dev/null || echo 0 ;;
    *) printf '%s' "$CCT_USAGE_NOW" ;;
  esac
}

_cct_usage_json_num() {  # 사용률(0~1 소수) → 원문 숫자 / 검증 실패 → null
  # JSON 숫자 문법을 만족하는 형태만 통과시킨다. 선행 점(.25)·후행 점(1.)·선행 0
  # 중복(0900.5)은 손상 헤더일 뿐 아니라 파서가 거부하는 값이라 전부 null 로 떨군다.
  case "${1-}" in
    ''|.|*[!0-9.]*|*.*.*) printf '%s' 'null'; return 0 ;;
    .*|*.) printf '%s' 'null'; return 0 ;;
    0|0.*) printf '%s' "$1"; return 0 ;;
    0*) printf '%s' 'null'; return 0 ;;
  esac
  printf '%s' "$1"
}

_cct_usage_json_int() {  # epoch·정수 → 원문 정수 / 검증 실패 → null
  # 선행 0(0900005000)은 JSON 정수가 아니다. 0 자체만 통과시키고 나머지는 null.
  case "${1-}" in
    ''|*[!0-9]*) printf '%s' 'null'; return 0 ;;
    0) printf '%s' '0'; return 0 ;;
    0*) printf '%s' 'null'; return 0 ;;
  esac
  printf '%s' "$1"
}

_cct_usage_json_word() {  # status([a-z_]+) → "값" / 검증 실패 → null
  local LC_ALL=C   # 로케일 콜레이션이 a-z 범위에 대문자를 끌어들이는 것 방지
  case "${1-}" in ''|*[!a-z_]*) printf '%s' 'null'; return 0 ;; esac
  builtin printf '"%s"' "$1"
}

_cct_usage_json_id() {  # org·모델명([A-Za-z0-9._-]+) → "값" / 검증 실패 → null
  local LC_ALL=C
  case "${1-}" in ''|*[!A-Za-z0-9._-]*) printf '%s' 'null'; return 0 ;; esac
  builtin printf '"%s"' "$1"
}

_cct_usage_json_window() {  # $1=사용률 $2=reset $3=status → 창 객체 / 헤더 부재 → null
  [ -n "${1-}${2-}${3-}" ] || { printf '%s' 'null'; return 0; }
  builtin printf '{"utilization":%s,"reset":%s,"status":%s}' \
    "$(_cct_usage_json_num "${1-}")" "$(_cct_usage_json_int "${2-}")" "$(_cct_usage_json_word "${3-}")"
}

_cct_usage_json_probe() {  # $1=프리미엄 모델 $2=프리미엄 응답코드 → probe 객체
  # denied 는 프리미엄 비 200 일 때만 채운다. 코드가 3자리 숫자가 아니면(무응답·손상된
  # 상태줄) "no_response" 로 고정해 임의 문자열이 JSON 에 실리는 경로를 막는다.
  local http denied fallback
  case "${2-}" in
    [1-9][0-9][0-9]) http="$2" ;;
    *) http='null' ;;
  esac
  if [ "${2-}" = "200" ]; then
    denied='null'
    fallback='false'
  elif [ "${2-}" = "401" ]; then
    denied='"401"'
    fallback='false'
  else
    fallback='true'
    case "${2-}" in
      [1-9][0-9][0-9]) denied="\"$2\"" ;;
      *) denied='"no_response"' ;;
    esac
  fi
  builtin printf '{"premium_model":%s,"premium_http":%s,"denied":%s,"fallback":%s}' \
    "$(_cct_usage_json_id "${1-}")" "$http" "$denied" "$fallback"
}

_cct_usage_one() (
  local tok H org u5 r5 s5 u7 r7 s7 uo ro so now denied pm mode phttp jprobe why
  unset -f read printf tr awk curl date timeout gtimeout perl mktemp chmod cp mv command builtin 2>/dev/null || true
  _cct_validate_label "${1-}" || return 2
  # $2 = json 이면 기계 판독(NDJSON) 출력. 서브셸이라 전역 변수로는 못 받고 인자로 받는다.
  mode="${2-}"
  # 활성 라벨은 TTY 에서 붉은색 강조 — %-6s 패딩을 먼저 하고 ANSI 로 감싸야
  # 이스케이프 바이트가 폭 계산에 끼어 게이지 정렬이 틀어지지 않는다.
  local lbl=""
  if [ "$mode" != json ]; then
    lbl="$(printf '%-6s' "$1")"
    if [ -t 1 ] && [ "$1" = "$(_cct_active_label)" ]; then
      lbl="$(printf '\033[31m%s\033[0m' "$lbl")"
    fi
  fi
  tok="$(_cct_envtok "$(_cct_key "$1")")"
  if [ -z "$tok" ]; then
    if [ "$mode" = json ]; then
      builtin printf '{"label":"%s","state":"no_token","org":null,"now":%s,"probe":null,"windows":null}\n' \
        "$1" "$(_cct_usage_json_int "$(_cct_usage_now)")"
      return 0
    fi
    printf '  %s 토큰 없음\n' "$lbl"
    return 0
  fi
  # 1차: 프리미엄 모델 프로브 (Claude Code 에뮬레이션 — 시스템 프롬프트+beta+UA 필수).
  # 성공 응답에만 프리미엄 7d_oi(=7f) 창 헤더가 실려 오고, 에뮬레이션 없이는
  # 프리미엄 모델이 헤더 없는 429 로 게이트된다. 프로브 비용: 입력 수십 토큰 + 출력 1토큰
  # (max_tokens 1 이어도 5h/7d/7d_oi 헤더가 같다. 2026-12-29 실호출 1회).
  # fp 와 동일: Authorization 은 argv 노출 없이 curl stdin(@-)으로만 전달
  pm="${CCT_USAGE_PROBE_MODEL:-claude-fable-5}"
  H="$(
    builtin printf 'Authorization: Bearer %s\n' "$tok" |
      _cct_system curl -s -m 25 -D - -o /dev/null https://api.anthropic.com/v1/messages \
        -H @- -H "anthropic-version: 2023-06-01" \
        -H "anthropic-beta: claude-code-20250219,oauth-2025-04-20" \
        -H "user-agent: claude-cli/2.1.75 (external, cli)" -H "x-app: cli" \
        -H "content-type: application/json" \
        -d "{\"model\":\"$pm\",\"max_tokens\":1,\"system\":\"You are Claude Code, Anthropic's official CLI for Claude.\",\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}" \
        2>/dev/null || true
  )"
  denied=""
  phttp="$(printf '%s\n' "$H" | _cct_system awk 'NR==1{print $2}')"
  case "$phttp" in
    200) ;;
    401)
      # 토큰이 거부됐다 - 같은 토큰으로 다른 모델을 불러도 결과가 같다(403 은 모델별 권한일 수 있어 폴백한다).
      denied=401
      ;;
    *)
      denied="$phttp"
      [ -n "$denied" ] || denied="응답 없음"
      # 폴백: 표준 모델 프로브로 일반(5h/7d) 창만이라도 확보
      H="$(
        builtin printf 'Authorization: Bearer %s\n' "$tok" |
          _cct_system curl -s -m 25 -D - -o /dev/null https://api.anthropic.com/v1/messages \
            -H @- -H "anthropic-version: 2023-06-01" \
            -H "anthropic-beta: oauth-2025-04-20" -H "content-type: application/json" \
            -d "{\"model\":\"$CCT_PROBE_MODEL\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}" \
            2>/dev/null || true
      )"
      ;;
  esac
  # JSON probe 객체는 폴백 여부와 무관하게 프리미엄 프로브 결과 기준으로 고정한다.
  jprobe=""
  [ "$mode" != json ] || jprobe="$(_cct_usage_json_probe "$pm" "$phttp")"
  org="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-organization-id"{print $2}' | _cct_system tr -d '\r' || true)"
  # 못 잰 이유. 401 은 upstream 이 토큰을 거부한 것이라 응답이 없던 것(네트워크·과부하)과 할 일이 다르다.
  why=no_response
  [ "$(printf '%s\n' "$H" | _cct_system awk 'NR==1{sub(/\r$/, ""); print $2}')" != 401 ] || why=token_invalid
  if [ -z "$org" ]; then
    if [ "$mode" = json ]; then
      builtin printf '{"label":"%s","state":"'"$why"'","org":null,"now":%s,"probe":%s,"windows":null}\n' \
        "$1" "$(_cct_usage_json_int "$(_cct_usage_now)")" "$jprobe"
      return 0
    fi
    if [ "$why" = token_invalid ]; then printf '  %s 토큰 거부 (401)\n' "$lbl"; else printf '  %s 응답 실패\n' "$lbl"; fi
    return 0
  fi
  u5="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-5h-utilization"{print $2}' | _cct_system tr -d '\r' || true)"
  r5="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-5h-reset"{print $2}' | _cct_system tr -d '\r' || true)"
  s5="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-5h-status"{print $2}' | _cct_system tr -d '\r' || true)"
  u7="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d-utilization"{print $2}' | _cct_system tr -d '\r' || true)"
  r7="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d-reset"{print $2}' | _cct_system tr -d '\r' || true)"
  s7="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d-status"{print $2}' | _cct_system tr -d '\r' || true)"
  uo="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d_oi-utilization"{print $2}' | _cct_system tr -d '\r' || true)"
  ro="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d_oi-reset"{print $2}' | _cct_system tr -d '\r' || true)"
  so="$(printf '%s' "$H" | _cct_system awk -F': ' 'tolower($1)=="anthropic-ratelimit-unified-7d_oi-status"{print $2}' | _cct_system tr -d '\r' || true)"
  # CCT_USAGE_NOW: 결정적 테스트용 now 고정 (숫자가 아니면 무시)
  now="$(_cct_usage_now)"
  # 사용률 창을 하나도 못 받았으면(과부하·서버 오류 응답에도 org 헤더는 온다) 잰 것이 없다. ok 로 내면 부르는 쪽이
  # "거부된 창이 없다"로 읽어 막힘과 알림을 지운다.
  if [ -z "$u5$r5$s5$u7$r7$s7$uo$ro$so" ]; then
    if [ "$mode" = json ]; then
      builtin printf '{"label":"%s","state":"'"$why"'","org":%s,"now":%s,"probe":%s,"windows":null}\n' \
        "$1" "$(_cct_usage_json_id "$(builtin printf '%.8s' "$org")")" "$(_cct_usage_json_int "$now")" "$jprobe"
      return 0
    fi
    if [ "$why" = token_invalid ]; then printf '  %s 토큰 거부 (401)\n' "$lbl"; else printf '  %s 응답 실패 (사용률 헤더 없음)\n' "$lbl"; fi
    return 0
  fi
  # JSON 모드는 여기서 라벨당 한 줄을 조립하고 끝낸다(게이지·ANSI 렌더 생략).
  if [ "$mode" = json ]; then
    builtin printf '{"label":"%s","state":"ok","org":%s,"now":%s,"probe":%s,"windows":{"5h":%s,"7d":%s,"7d_oi":%s}}\n' \
      "$1" \
      "$(_cct_usage_json_id "$(builtin printf '%.8s' "$org")")" \
      "$(_cct_usage_json_int "$now")" \
      "$jprobe" \
      "$(_cct_usage_json_window "$u5" "$r5" "$s5")" \
      "$(_cct_usage_json_window "$u7" "$r7" "$s7")" \
      "$(_cct_usage_json_window "$uo" "$ro" "$so")"
    return 0
  fi
  local flag5="" flag7="" pct5 pct7
  [ -n "$s5" ] && [ "$s5" != "allowed" ] && flag5="  [5h-status:$s5]"
  [ -n "$s7" ] && [ "$s7" != "allowed" ] && flag7="  [7d-status:$s7]"
  pct5="$(_cct_usage_pct "$u5")"; pct7="$(_cct_usage_pct "$u7")"
  # 라벨당 2줄 게이지: 5h 는 5시간 이내 리셋이라 시각만(HH:MM), 7d 는 날짜 포함
  printf '  %s 5h [%s] %4s  %s%s\n' "$lbl" \
    "$(_cct_usage_bar "$pct5")" "$pct5" \
    "$(_cct_usage_when "$(_cct_usage_remaining "$r5" "$now")" "$(_cct_usage_epoch_fmt "$r5" '%H:%M')")" "$flag5"
  printf '  %-6s 7d [%s] %4s  %s%s\n' "" \
    "$(_cct_usage_bar "$pct7")" "$pct7" \
    "$(_cct_usage_when "$(_cct_usage_remaining "$r7" "$now")" "$(_cct_usage_epoch_fmt "$r7")")" "$flag7"
  # 7f = 프리미엄(fable/opus) 7일 창. 프리미엄 프로브 실패 시 거부 표시, 헤더 없으면 생략.
  if [ -n "$denied" ]; then
    printf '  %-6s 7f 프리미엄 프로브 거부(%s) - 창 소진 가능성\n' "" "$denied"
  elif [ -n "$uo$ro$so" ]; then
    local flago="" pcto
    [ -n "$so" ] && [ "$so" != "allowed" ] && flago="  [7f-status:$so]"
    pcto="$(_cct_usage_pct "$uo")"
    printf '  %-6s 7f [%s] %4s  %s%s\n' "" \
      "$(_cct_usage_bar "$pcto")" "$pcto" \
      "$(_cct_usage_when "$(_cct_usage_remaining "$ro" "$now")" "$(_cct_usage_epoch_fmt "$ro")")" "$flago"
  fi
)

_cct_usage() {
  local label="" json=0 pos=0 arg mode=""
  # --json 은 위치 무관·중복 금지, 라벨(또는 --all)은 최대 1개.
  for arg in "$@"; do
    case "$arg" in
      --json)
        [ "$json" -eq 0 ] || { echo "사용법: cct usage [--json] [라벨|--all]" >&2; return 2; }
        json=1
        ;;
      *)
        pos=$(( pos + 1 ))
        [ "$pos" -le 1 ] || { echo "사용법: cct usage [--json] [라벨|--all]" >&2; return 2; }
        label="$arg"
        ;;
    esac
  done
  [ "$json" -eq 0 ] || mode=json
  if [ "$label" != "--all" ]; then
    if [ -n "$label" ]; then
      _cct_validate_label "$label" || return 2
    else
      label="$(_cct_active_label)"
      [ -n "$label" ] || { echo "활성 계정이 없습니다. 사용법: cct usage [--json] <라벨> | --all" >&2; return 2; }
    fi
  fi
  # JSON 모드 stdout 은 라벨당 JSON 한 줄뿐이다. 헤더 문구·구분 빈 줄·ANSI 를 내지 않는다.
  [ "$json" -eq 1 ] || echo "구독 사용량 (실제 호출, 1토큰 프로브)"
  if [ "$label" = "--all" ]; then
    local labels lc first=1
    labels="$(_cct_labels)"
    if [ -z "$labels" ]; then
      [ "$json" -eq 1 ] || echo "  (등록된 계정 없음)"
      return 0
    fi
    # 라벨마다 2~3줄 게이지가 붙어 보이지 않게 라벨 사이 빈 줄로 구분
    printf '%s\n' "$labels" | while IFS= read -r lc; do
      [ -n "$lc" ] || continue
      if [ "$json" -eq 1 ]; then
        _cct_usage_one "$lc" json
        continue
      fi
      if [ "$first" = 1 ]; then first=0; else echo ""; fi
      _cct_usage_one "$lc"
    done
    return 0
  fi
  _cct_usage_one "$label" "$mode"
}

_cct_help() {
  printf '%s\n' \
    "cct - 휴대용 Claude 계정 지갑 (Portable Claude Account Wallet)" \
    "한 번 등록한 장기 setup-token으로 사용자가 계정을 직접 전환합니다." \
    "부하를 나누는 자동 라우터가 아닙니다. 로컬 프록시와 폴백은 선택 기능입니다. macOS, Linux, WSL2에서 동작합니다." \
    "" \
    "  cct [claude 인자...]        활성 라벨로 실행 (없으면 CCT_DEFAULT_LABEL, 기본 main)" \
    "  cct <라벨> [claude 인자...] 해당 계정을 직접 선택해 Claude 인자 전달" \
    "  cct run <라벨> [...]        예약어 라벨도 직접 실행       예: cct run rm --version" \
    "  cct ls | cct list           등록 계정 목록 (토큰 값 미표시)" \
    "  cct add <라벨>              setup-token 등록, 교체 (숨김 입력)" \
    "  cct rm <라벨> [--force]     계정 삭제 (기본 확인 [y/N])" \
    "  cct rename <기존> <새>      토큰 값은 유지하고 라벨과 활성 상태 변경" \
    "  cct status                  지갑, 활성 계정, Claude 상태 표시 (오프라인)" \
    "  cct doctor                  지갑 구조, 권한, 백업, 잠금 진단 (오프라인)" \
    "  cct check [라벨]            토큰 유효성 점검 (실제 호출)" \
    "  cct fp [라벨] | cct who [라벨]  계정 지문, 중복 점검 (실제 호출)" \
    "  cct usage [--json] [라벨|--all]  구독 사용량 5h, 7d, 7f(프리미엄) 사용률과 초기화 (실제 호출, 기본: 활성 라벨)" \
    "                                 --json 옵션은 라벨당 JSON 한 줄(NDJSON) 출력 (대시보드, 스크립트용)" \
    "  cct label-of < 토큰         stdin 토큰이 지갑의 어느 라벨인지 출력 (오프라인, 외부 서비스 귀속용)" \
    "                                 종료: 일치 0, 불일치 1, 사용법 2, 지갑 읽기 실패 3" \
    "  cct svc-use <서비스> <라벨|--clear>  외부 서비스가 쓸 계정 지정, 해제 (오프라인)" \
    "  cct svc-ls [--json]         계정 지정을 받는 서비스와 지정된 라벨 (오프라인)" \
    "  cct svc-fallback <서비스> on|off  429 때 cct 폴백 순서 적용 설정 (오프라인)" \
    "  cct svc-429 <서비스> <라벨> <epoch>  서비스 감시의 429 보고 (전환, 프로브 1회)" \
    "  cct use <라벨>              claude 실행 없이 계정 전환: 활성 계정 변경, 프록시 마스터면 전 기기 전역 계정도 변경 (열린 다른 셸은 cct refresh)" \
    "  cct active                  현재 활성 라벨 표시" \
    "  cct refresh                 디스크의 활성 라벨을 현재 셸 환경에 다시 적용 (다른 터미널 전환 동기화)" \
    "  cct off                     활성 라벨과 현재 셸 cct 인증 환경 해제" \
    "  cct fallback [--json]       폴백 순서, 막힘, 실행 중 세션 (오프라인)" \
    "  cct fallback order <라벨>... | --reset   폴백 순서 저장 (지정한 라벨만 포함, --reset은 이름순 전체로 초기화)" \
    "  cct fallback switch <라벨> <런 ID>... | --all  실행 중 세션을 해당 계정으로 강제 전환 (캐시가 깨집니다)" \
    "  cct fallback unblock <라벨> 막힘 해제" \
    "  cct proxy [state [--json]]  로컬 프록시, 전역 계정 상태 (선택 기능, 오프라인)" \
    "  cct proxy use <라벨>        cct use와 동일 (전역 계정, 활성 계정 변경, 프록시 설정 없어도 전역 상태 기록)" \
    "  cct proxy pair <기기> --master <URL> --out <파일> | unpair <기기> | devices   원격 기기 키 관리" \
    "  cct proxy install | uninstall   이 기기 프록시 서비스 등록, 해제 (launchd, systemd user)" \
    "  cct proxy restart               진행 중인 요청을 끊지 않고 프록시를 새 코드로 교대" \
    "  cct proxy history [줄 수]       전역 계정 전환 기록 출력 (변경 시각, 전후 계정, 사유, JSONL)" \
    "  cct help                    이 도움말" \
    "" \
    "종료코드: 일반적으로 성공 0, 실행 또는 상태 실패 1, 사용법 또는 라벨 오류 2." \
    "          check는 유효 0, 무효 또는 점검 불가 1, 토큰 없음 2 (전체는 하나라도 문제면 1)." \
    "          doctor는 FAIL 없음 0, 상태 FAIL 1, 사용법 오류 2." \
    "라벨:     [a-z0-9_][a-z0-9_]* (예약어 라벨 실행은 cct run 사용)." \
    "지갑:     \${CCT_ENV_FILE:-~/.claude/tokens.env}, 백업은 .bak, 변경 중 잠금은 .lock/." \
    "보안:     setup-token은 비밀번호 수준. 지갑과 백업은 mode 600, Git과 평문 클라우드 동기화 금지." \
    "수명:     setup-token은 장기 토큰이지만 고정 수명과 영구성을 보장하지 않으며 정책에 따라 재발급 필요." \
    "활성:     cct <라벨> 선택을 현재 셸과 cct-active에 저장. cct off로 해제." \
    "" \
    "환경변수: CCT_SKIP_PERMS=0  CCT_CLAUDE_FLAGS='...'  CCT_DEFAULT_LABEL=main  CCT_STICKY=0" \
    "          CCT_DISABLE_WEB_FEATURES=0  CCT_ENV_FILE=...  CCT_ACTIVE_FILE=...  CCT_FIX_ONBOARDING=0" \
    "          CCT_GJC_WARN=0 (gjc 잔존 자격 증명 경고 끄기)" \
    "호환성과 BREAKING 변경은 CHANGELOG.md 참고."
}

# 혹시 cct alias 가 있으면 제거 — 함수 정의 충돌 방지 (cc 는 건드리지 않음)
unalias cct 2>/dev/null || true

# ── sticky 활성 프로필 ────────────────────────────────────────────────
# 마지막으로 고른 cct <라벨> 을 "활성 프로필"로 기억해, 그냥 `claude`/`cc`/새
# 터미널도 같은 계정으로 인증되게 한다. CCT_STICKY=0 이면 비활성(기존 inline 주입).
# 활성 라벨은 tokens.env 옆 cct-active 파일에 저장(CCT_ACTIVE_FILE 로 변경 가능).
_cct_active_file() {
  local parent
  if [ -n "${CCT_ACTIVE_FILE:-}" ]; then
    printf '%s' "$CCT_ACTIVE_FILE"
    return
  fi
  parent="$(_cct_parent_dir "$CCT_ENV_FILE")"
  if [ "$parent" = "/" ]; then printf '/cct-active'
  else printf '%s/cct-active' "$parent"; fi
}

_cct_active_raw_label() {
  local f v
  f="$(_cct_active_file)"
  [ ! -L "$f" ] && [ -f "$f" ] && [ -r "$f" ] || return 1
  _cct_system awk '
    NR == 1 { sub(/\r$/, ""); value = $0; next }
    { extra = 1 }
    END {
      if (NR == 1 && !extra) print value
      else exit 1
    }
  ' "$f" 2>/dev/null
}

_cct_active_label() {
  local v
  v="$(_cct_active_raw_label)" || return 0
  _cct_label_is_valid "$v" || return 0
  _cct_account_exists "$(_cct_key "$v")" || return 0
  printf '%s' "$v"
}

_cct_apply_env() {  # $1=token $2=label — 현재 셸에 토큰(+웹기능 차단 플래그) export
  export CLAUDE_CODE_OAUTH_TOKEN="$1"
  export CCT_LABEL="$2"   # 세션 훅이 계정별 사용량 귀속에 쓴다(라벨만, 토큰 아님)
  export ANTHROPIC_OAUTH_TOKEN="$1"   # gjc/aside 등 env 상속 도구도 같은 계정으로
  if [ "${CCT_DISABLE_WEB_FEATURES:-1}" = "0" ]; then
    unset CLAUDE_CODE_DISABLE_ADVISOR_TOOL CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
  else
    # 구버전 cct 가 sticky 로 상속시킨 NONESSENTIAL 을 unset. 안 지우면 자식 claude 로
    # 새어 자동업데이트가 계속 꺼진다. (DISABLE_AUTOUPDATER 는 사용자 탈출구라 건드리지 않음)
    # DISABLE_TELEMETRY 도 같은 이유로 지운다: Claude Code 가 이 값으로 기능 플래그 평가·원격 세션 인수를 끈다.
    unset CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC DISABLE_TELEMETRY
    export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 DISABLE_ERROR_REPORTING=1 DISABLE_BUG_COMMAND=1 DISABLE_FEEDBACK_COMMAND=1 CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1
  fi
  # 로컬 프록시가 살아 있으면 env 를 상속하는 도구(Orca 에이전트, 그냥 claude, gjc, claude -p)도 프록시를 타게 한다.
  _cct_px_shell_env
}

# gjc(가재코드) 연동 가드 — 선택적: gjc 는 저장 자격증명(agent.db)이 env 토큰보다
# 우선이라, 저장분이 남아있으면 cct 스위칭이 gjc 에 안 먹는다. 스위칭 때마다 점검·경고만
# 한다 (자동 삭제 금지 — 실행 중인 gjc 가 다시 써넣을 수 있음). CCT_GJC_WARN=0 으로 끔.
# gjc 미사용 머신에서는 조용히 통과한다. DB 경로는 CCT_GJC_DB 로 재지정 가능(테스트용).
_cct_gjc_guard() {
  [ "${CCT_GJC_WARN:-1}" = "0" ] && return 0
  local db n
  db="${CCT_GJC_DB:-$HOME/.gjc/agent/agent.db}"
  case "$db" in -*) return 0 ;; esac   # '-' 시작 경로는 sqlite3 옵션으로 오인될 수 있어 거부
  [ -f "$db" ] || return 0
  # disabled_cause 가 있는 행은 gjc 가 무시(/logout 은 소프트 삭제)하므로 활성 행만 센다.
  # _cct_system: PATH 심 우회(/usr/bin·/bin 고정), -readonly: 실행 중인 gjc 잠금·WAL 에 간섭 금지
  n="$(_cct_system sqlite3 -readonly "$db" "SELECT count(*) FROM auth_credentials WHERE provider='anthropic' AND disabled_cause IS NULL;" 2>/dev/null)" || return 0
  case "$n" in ''|*[!0-9]*) return 0 ;; esac
  [ "$n" -gt 0 ] && echo "⚠️  gjc에 저장된 anthropic 자격 증명이 ${n}건 있습니다. cct 전환이 gjc에 적용되지 않습니다. gjc에서 /logout을 실행하세요." >&2
  return 0
}

_cct_active_write_atomic() (
  label="$1"
  f="$(_cct_active_file)"
  tmp=""
  umask 077
  [ -x /bin/rm ] || exit 1
  trap '[ -z "$tmp" ] || /bin/rm -f -- "$tmp" 2>/dev/null' EXIT
  trap 'exit 1' HUP INT TERM
  [ ! -L "$f" ] || exit 1
  if [ -e "$f" ] && [ ! -f "$f" ]; then
    exit 1
  fi
  _cct_system mkdir -p "$(_cct_parent_dir "$f")" 2>/dev/null || exit 1
  tmp="$(_cct_system mktemp "${f}.tmp.XXXXXX" 2>/dev/null)" || exit 1
  _cct_system chmod 600 "$tmp" 2>/dev/null || exit 1
  builtin printf '%s\n' "$label" > "$tmp" 2>/dev/null || exit 1
  _cct_system chmod 600 "$tmp" 2>/dev/null || exit 1
  _cct_system mv "$tmp" "$f" 2>/dev/null || exit 1
  tmp=""
)

_cct_active_delete_checked() {
  local f
  f="$(_cct_active_file)"
  [ ! -L "$f" ] || return 1
  [ -e "$f" ] || return 0
  [ -f "$f" ] && [ -x /bin/rm ] || return 1
  /bin/rm -f -- "$f" 2>/dev/null || return 1
  [ ! -e "$f" ] && [ ! -L "$f" ]
}

_cct_active_change_locked() (
  action="$1"
  label="${2-}"
  expected_token="${3-}"
  lock="${CCT_ENV_FILE}.lock"
  locked=0
  lock_owner=""
  _cct_wallet_lock_candidate=""
  rc=0

  umask 077
  _cct_active_lock_cleanup() {
    local original_status=$? cleanup_status=0 candidate_owner
    if [ "$locked" -eq 1 ]; then
      if _cct_wallet_release_lock "$lock" "$lock_owner"; then
        locked=0
      else
        cleanup_status=1
      fi
    elif [ "$_cct_wallet_lock_candidate" = "$lock" ]; then
      candidate_owner="$(_cct_wallet_read_lock_owner "$lock/owner")" || candidate_owner=""
      if [ -n "$candidate_owner" ]; then
        _cct_wallet_release_lock "$lock" "$candidate_owner" || cleanup_status=1
      else
        /bin/rmdir -- "$lock" 2>/dev/null || cleanup_status=1
      fi
      _cct_wallet_lock_candidate=""
    fi
    if [ "$original_status" -eq 0 ] && [ "$cleanup_status" -ne 0 ]; then
      return 1
    fi
    return "$original_status"
  }
  # shellcheck disable=SC2317,SC2329
  _cct_active_lock_signal() {
    trap '' HUP INT TERM
    exit 1
  }
  trap '_cct_active_lock_cleanup' EXIT
  trap '_cct_active_lock_signal' HUP INT TERM

  _cct_wallet_acquire_lock "$lock" || exit 1
  lock_owner="$_cct_wallet_lock_owner"
  locked=1
  _cct_wallet_lock_candidate=""
  _cct_wallet_require_safe || exit 1

  case "$action" in
    write)
      key="$(_cct_key "$label")"
      current_token="$(_cct_envtok "$key")"
      if [ -z "$current_token" ] || [ "$current_token" != "$expected_token" ]; then
        echo "❌ '$label' 계정이 선택 중 변경되었습니다. 다시 시도하세요." >&2
        exit 1
      fi
      _cct_active_write_atomic "$label" || exit 1
      ;;
    delete)
      _cct_active_delete_checked || exit 1
      ;;
    *)
      exit 1
      ;;
  esac

  trap '' HUP INT TERM
  trap - EXIT
  _cct_active_lock_cleanup
  rc=$?
  exit "$rc"
)

# ── 활성(sticky) 라벨만 전환 (claude 실행 없음) ───────────────────────
# cct <라벨> 는 항상 claude 를 띄운다. 대시보드·스크립트처럼 계정만 바꾸고 싶은
# 호출자를 위해 launch 없이 활성 프로필만 기록하는 경로를 둔다. 잠금·선택 중 변경
# 가드·원자적 교체는 라벨 실행과 동일한 _cct_active_change_locked 를 그대로 쓴다.
# 이 기기가 프록시 마스터면(설정의 "master": "local") 전역 계정과 헬퍼 모드 런도 같은 계정으로 옮긴다
# (_cct_px_switch). 원격 기기·프록시 미설치면 예전처럼 sticky 만. "이 계정으로 전환" 하나로 이 기기의
# 새 셸·cct-token.sh·프록시를 거치는 전 기기 런타임이 같은 계정을 쓰게 하려는 것이다(2026-12-11).
_cct_use() {
  local label="${1-}" key tok
  if [ "$#" -ne 1 ] || [ -z "$label" ]; then
    echo "사용법: cct use <라벨>" >&2
    return 2
  fi
  _cct_reserved_label "$label" && { echo "❌ 예약어(서브커맨드)는 라벨로 쓸 수 없습니다 ('$label')." >&2; return 2; }
  _cct_validate_label "$label" || return 2
  if [ "${CCT_STICKY:-1}" = "0" ]; then
    # sticky 가 꺼져 있으면 활성 파일 자체를 쓰지 않는 계약이라 use 는 무의미하다.
    echo "❌ 활성 계정 유지가 꺼져 있습니다 (CCT_STICKY=0). cct use는 효과가 없습니다." >&2
    return 1
  fi
  _cct_wallet_require_safe || return 1
  key="$(_cct_key "$label")"
  tok="$(_cct_envtok "$key")"
  [ -n "$tok" ] || { echo "❌ '$label' 토큰 없음 (등록: cct add $label)" >&2; return 1; }
  tok=""
  if _cct_px_is_master; then
    _cct_switch_all "$label"
    return
  fi
  _cct_use_sticky "$label"
}

# sticky 와 전역 계정을 함께. 실패가 잦은 쪽(지갑 잠금 1회 시도)인 sticky 를 먼저 쓰고 전역을 옮긴다 -
# 전역을 먼저 옮기고 sticky 가 실패하면 전 기기가 바뀐 채 rc 1 이 된다. 막힘은 sticky 전에 미리 본다
# (_cct_px_switch 가 잠금 안에서 다시 본다).
_cct_switch_all() {  # $1 라벨(형식 검증 끝)
  local label="$1"
  if _cct_fb_is_blocked "$label"; then
    echo "❌ '$label' 계정은 막혀 있습니다. cct fallback unblock $label 명령으로 해제한 뒤 다시 시도하세요." >&2
    return 1
  fi
  _cct_use_sticky "$label" || return
  _cct_px_switch "$label" || {
    echo "❌ 활성 계정은 '$label' 계정으로 바뀌었지만 전역 계정은 바뀌지 않았습니다. cct use $label 명령을 다시 실행하세요." >&2
    return 1
  }
}

_cct_use_sticky() {  # $1 라벨(검증 끝). 활성 파일 기록 + 현재 셸 적용
  local label="$1" key tok
  key="$(_cct_key "$label")"
  tok="$(_cct_envtok "$key")"
  [ -n "$tok" ] || { echo "❌ '$label' 토큰 없음 (등록: cct add $label)" >&2; return 1; }
  _cct_active_change_locked write "$label" "$tok" || {
    echo "❌ 활성 계정 저장 실패: $(_cct_active_file)" >&2
    return 1
  }
  _cct_apply_env "$tok" "$label"
  _cct_gjc_guard
  echo "✓ 활성 계정: $label (열린 다른 셸은 cct refresh 실행)"
}

_cct_off() {  # sticky 해제: 저장 파일 삭제 + 현재 셸 env 해제
  _cct_active_change_locked delete || {
    echo "❌ 활성 계정 해제 실패: $(_cct_active_file)" >&2
    return 1
  }
  unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_OAUTH_TOKEN CCT_LABEL CLAUDE_CODE_DISABLE_ADVISOR_TOOL CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
  _cct_px_unset_env
  echo "✓ 활성 계정 해제 완료. 다시 선택하려면 cct <라벨> 명령을 실행하세요."
}

_cct_refresh() {  # 디스크의 활성 라벨을 현재 셸 env 에 재적용 — 이미 열려있던 셸을
                  # 다른 터미널의 cct <라벨> 전환·cct off 해제와 동기화한다.
  local a tok
  a="$(_cct_active_label)"
  if [ -z "$a" ]; then
    unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_OAUTH_TOKEN CCT_LABEL CLAUDE_CODE_DISABLE_ADVISOR_TOOL CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
    _cct_px_unset_env
    echo "활성 계정이 없어 현재 셸의 cct 인증 환경을 해제했습니다 (선택: cct <라벨>)."
    return 0
  fi
  tok="$(_cct_envtok "$(_cct_key "$a")")"
  [ -n "$tok" ] || { echo "❌ 활성 라벨 '$a' 토큰 없음 (등록: cct add $a)" >&2; return 1; }
  _cct_apply_env "$tok" "$a"
  _cct_gjc_guard
  echo "✓ 현재 셸에 '$a' 활성 라벨을 반영했습니다. 이후 이 셸에서 새로 실행하는 claude부터 적용됩니다."
}

_cct_active_show() {  # 현재 활성 프로필 표시
  local a; a="$(_cct_active_label)"
  if [ -n "$a" ]; then echo "활성 계정: $a   (해제: cct off)"
  else echo "활성 계정이 없습니다. cct <라벨> 명령으로 선택하세요 (기본: ${CCT_DEFAULT_LABEL:-main})."; fi
}

_cct_account_exists() {
  _cct_wallet_path_state || return 1
  _cct_system grep -q "^$1=" "$CCT_ENV_FILE" 2>/dev/null
}

_cct_label_is_valid() {
  local LC_ALL=C
  case "${1-}" in
    ""|*[!a-z0-9_]*|[!a-z0-9_]*) return 1 ;;
    *) return 0 ;;
  esac
}

_cct_claude_binary() {
  if [ -n "${ZSH_VERSION:-}" ]; then
    whence -p claude 2>/dev/null || true
  else
    type -P claude 2>/dev/null || true
  fi
}

_cct_account_count() {
  if [ ! -f "$CCT_ENV_FILE" ] || [ -L "$CCT_ENV_FILE" ]; then
    printf '0'
    return
  fi
  _cct_system awk -F= '
    /^CCT_TOKEN_[A-Z0-9_]+=/ {
      if (!seen[$1]++) count++
    }
    END { print count + 0 }
  ' "$CCT_ENV_FILE" 2>/dev/null
}

_cct_status() {
  [ "$#" -eq 0 ] || {
    echo "사용법: cct status" >&2
    return 2
  }
  local mode accounts active active_file default_label sticky cb version probe_status

  if [ -L "$CCT_ENV_FILE" ]; then
    mode="symbolic-link"
    accounts="unavailable"
  elif [ -f "$CCT_ENV_FILE" ]; then
    mode="$(_cct_wallet_mode "$CCT_ENV_FILE")"
    [ -n "$mode" ] || mode="unknown"
    accounts="$(_cct_account_count)"
  elif [ -e "$CCT_ENV_FILE" ]; then
    mode="non-regular"
    accounts="unavailable"
  else
    mode="missing"
    accounts="0"
  fi

  active_file="$(_cct_active_file)"
  if [ ! -e "$active_file" ] && [ ! -L "$active_file" ]; then
    active="none"
  else
    active="$(_cct_active_raw_label)" || active=""
    if ! _cct_label_is_valid "$active" ||
      ! _cct_account_exists "$(_cct_key "$active")"; then
      active="invalid"
    fi
  fi
  if [ -z "$active" ]; then
    active="invalid"
  fi
  default_label="${CCT_DEFAULT_LABEL:-main}"
  _cct_label_is_valid "$default_label" || default_label="invalid"
  if [ "${CCT_STICKY:-1}" = "0" ]; then sticky="disabled"; else sticky="enabled"; fi
  cb="$(_cct_claude_binary)"

  printf 'wallet: %s\n' "$CCT_ENV_FILE"
  printf 'mode: %s\n' "$mode"
  printf 'accounts: %s\n' "$accounts"
  printf 'active: %s\n' "$active"
  printf 'default: %s\n' "$default_label"
  printf 'sticky: %s\n' "$sticky"
  if [ -z "$cb" ]; then
    printf 'claude: missing\n'
    printf 'claude-version: unavailable\n'
  else
    printf 'claude: %s\n' "$cb"
    if version="$(
      (
        unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_OAUTH_TOKEN CLAUDE_CODE_DISABLE_ADVISOR_TOOL \
          CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH \
          DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
        _cct_run_limited 5 "$cb" --version </dev/null 2>/dev/null
      )
    )"; then
      probe_status=0
    else
      probe_status=$?
    fi
    if [ "$probe_status" -eq 0 ]; then
      version="$(printf '%s\n' "$version" | awk '
        NR == 1 {
          gsub(/\r/, "")
          numeric = "[0-9]+\\.[0-9]+(\\.[0-9]+)?(\\.[0-9]+)?"
          if ($0 ~ ("^" numeric "$") ||
              $0 ~ ("^" numeric " \\(Claude Code\\)$") ||
              $0 ~ ("^Claude Code (fixture )?" numeric "$"))
            print substr($0, 1, 200)
          else
            print "unavailable"
          exit
        }
      ')"
    else
      version="unavailable"
    fi
    [ -n "$version" ] || version="unavailable"
    printf 'claude-version: %s\n' "$version"
  fi
}

_cct_doctor_structure() {
  _cct_system awk '
    function fail(message) {
      printf "FAIL structure: line %d: %s\n", NR, message
      failed = 1
    }
    function valid_label(label) {
      return label ~ /^[a-z0-9_]+$/
    }
    {
      line = $0
      sub(/\r$/, "", line)
      if (line ~ /^[[:space:]]*$/) next
      if (line ~ /^#cctlabel:/) {
        if (line !~ /^#cctlabel:CCT_TOKEN_[A-Z0-9_]+=/) {
          fail("malformed annotation")
          next
        }
        split_at = index(line, "=")
        key = substr(line, 11, split_at - 11)
        label = substr(line, split_at + 1)
        annotation_total++
        annotation_key[annotation_total] = key
        annotation_line[annotation_total] = NR
        annotation_count[key]++
        if (annotation_count[key] > 1)
          fail("duplicate annotation")
        if (!valid_label(label) || key != "CCT_TOKEN_" toupper(label))
          fail("invalid annotation ownership")
        next
      }
      if (line ~ /^[[:space:]]*#/) next
      if (line ~ /^CCT_TOKEN_/) {
        split_at = index(line, "=")
        if (!split_at) {
          fail("malformed key")
          next
        }
        key = substr(line, 1, split_at - 1)
        if (key !~ /^CCT_TOKEN_[A-Z0-9_]+$/) {
          fail("malformed key")
          next
        }
        value = substr(line, split_at + 1)
        if (length(value) == 0)
          fail("empty value for " key)
        key_count[key]++
        if (key_count[key] == 1) account_count++
        else fail("duplicate key " key)
        next
      }
      # cct 외 API 키 등 일반 env 항목은 같은 지갑에 둘 수 있다.
      if (line ~ /^[[:space:]]*(export[[:space:]]+)?[A-Za-z_][A-Za-z0-9_]*=/) {
        name = line
        sub(/^[[:space:]]*(export[[:space:]]+)?/, "", name)
        # cct 키 오타(cct_token_x=, CCT_TOKN_X=)는 로더가 못 읽으니 일반 키로 봐주지 않는다
        if (toupper(name) ~ /^CCT_/) {
          fail("malformed key")
          next
        }
        other_count++
        next
      }
      fail("malformed entry")
    }
    END {
      for (i = 1; i <= annotation_total; i++) {
        key = annotation_key[i]
        if (!(key in key_count)) {
          printf "FAIL structure: line %d: orphan annotation\n",
            annotation_line[i]
          failed = 1
        }
      }
      if (!failed)
        printf "PASS structure: %d account(s), %d other key(s), annotations valid\n", account_count, other_count
      exit failed ? 1 : 0
    }
  ' "$CCT_ENV_FILE"
}

_cct_doctor() {
  [ "$#" -eq 0 ] || {
    echo "사용법: cct doctor" >&2
    return 2
  }
  local failed=0 mode active_file active default_label backup lock owner
  local pid epoch now age cb state

  if [ -L "$CCT_ENV_FILE" ]; then
    echo "FAIL wallet: symbolic link"
    failed=1
  elif [ ! -e "$CCT_ENV_FILE" ]; then
    echo "FAIL wallet: missing"
    failed=1
  elif [ ! -f "$CCT_ENV_FILE" ]; then
    echo "FAIL wallet: not a regular file"
    failed=1
  elif [ ! -r "$CCT_ENV_FILE" ]; then
    echo "FAIL wallet: unreadable"
    failed=1
  else
    mode="$(_cct_wallet_mode "$CCT_ENV_FILE")"
    if [ "$mode" = "600" ]; then
      echo "PASS wallet: readable regular file, mode 600"
    else
      printf 'FAIL wallet: mode %s (expected 600)\n' "${mode:-unknown}"
      failed=1
    fi
    _cct_doctor_structure || failed=1
  fi

  active_file="$(_cct_active_file)"
  if [ -L "$active_file" ]; then
    echo "FAIL active: symbolic link"
    failed=1
  elif [ ! -e "$active_file" ]; then
    echo "PASS active: none"
  elif [ ! -f "$active_file" ] || [ ! -r "$active_file" ]; then
    echo "FAIL active: unreadable or not a regular file"
    failed=1
  else
    mode="$(_cct_wallet_mode "$active_file")"
    if [ "$mode" != "600" ]; then
      printf 'FAIL active: mode %s (expected 600)\n' "${mode:-unknown}"
      failed=1
    elif active="$(_cct_active_raw_label)" &&
      _cct_label_is_valid "$active"; then
      if _cct_account_exists "$(_cct_key "$active")"; then
        echo "PASS active: label resolves"
      else
        echo "FAIL active: unresolved label"
        failed=1
      fi
    else
      echo "FAIL active: malformed label"
      failed=1
    fi
  fi

  default_label="${CCT_DEFAULT_LABEL:-main}"
  if ! _cct_label_is_valid "$default_label"; then
    echo "FAIL default: malformed label"
    failed=1
  elif _cct_account_exists "$(_cct_key "$default_label")"; then
    echo "PASS default: label resolves"
  else
    echo "FAIL default: unresolved label"
    failed=1
  fi

  backup="${CCT_ENV_FILE}.bak"
  if [ -L "$backup" ]; then
    echo "FAIL backup: symbolic link"
    failed=1
  elif [ ! -e "$backup" ]; then
    echo "PASS backup: absent"
  elif [ ! -f "$backup" ] || [ ! -r "$backup" ]; then
    echo "FAIL backup: unreadable or not a regular file"
    failed=1
  else
    mode="$(_cct_wallet_mode "$backup")"
    if [ "$mode" = "600" ]; then
      echo "PASS backup: mode 600"
    else
      printf 'FAIL backup: mode %s (expected 600)\n' "${mode:-unknown}"
      failed=1
    fi
  fi

  lock="${CCT_ENV_FILE}.lock"
  if [ -L "$lock" ]; then
    echo "FAIL lock: symbolic link"
    failed=1
  elif [ ! -e "$lock" ]; then
    echo "PASS lock: absent"
  elif [ ! -d "$lock" ]; then
    echo "FAIL lock: not a directory"
    failed=1
  elif [ -L "$lock/owner" ] || [ ! -f "$lock/owner" ] || [ ! -r "$lock/owner" ]; then
    echo "FAIL lock: malformed owner metadata"
    failed=1
  else
    owner="$(_cct_wallet_read_lock_owner "$lock/owner")" || owner=""
    if [ -z "$owner" ]; then
      echo "FAIL lock: malformed owner metadata"
      failed=1
    else
      pid="${owner%% *}"
      epoch="${owner#* }"
      now="$(_cct_system date +%s 2>/dev/null)" || now=""
      if [ -z "$now" ]; then
        echo "FAIL lock: current time unavailable"
        failed=1
      else
        age=$((now - epoch))
        if _cct_wallet_pid_state "$pid"; then
          echo "WARN lock: live mutation in progress"
        else
          state=$?
          if [ "$state" -eq 2 ]; then
            echo "WARN lock: owner liveness unknown"
          elif [ "$age" -lt 0 ]; then
            echo "FAIL lock: malformed owner timestamp"
            failed=1
          else
            echo "FAIL lock: dead or stale owner"
            failed=1
          fi
        fi
      fi
    fi
  fi

  cb="$(_cct_claude_binary)"
  if [ -n "$cb" ]; then
    echo "PASS claude: executable found"
  else
    echo "FAIL claude: missing"
    failed=1
  fi

  if [ -n "${BASH_VERSION:-}" ] || [ -n "${ZSH_VERSION:-}" ]; then
    echo "PASS shell: Bash or Zsh sourced state detected"
  else
    echo "FAIL shell: Bash/Zsh sourced state missing"
    failed=1
  fi

  [ "$failed" -eq 0 ]
}

_cct_rm() {
  local label key force=0 ans removed_token
  [ "$#" -ge 1 ] || { echo "사용법: cct rm <라벨> [--force]" >&2; return 2; }
  [ "$#" -le 2 ] || { echo "사용법: cct rm <라벨> [--force]" >&2; return 2; }
  label="$1"
  _cct_wallet_require_safe || return 1
  _cct_validate_label "$label" || return 2
  if [ "$#" -eq 2 ]; then
    [ "$2" = "--force" ] || {
      echo "❌ 알 수 없는 옵션: $2" >&2
      return 2
    }
    force=1
  fi
  key="$(_cct_key "$label")"
  _cct_account_exists "$key" || {
    echo "❌ '$label' 계정 없음" >&2
    return 1
  }
  removed_token="$(_cct_envtok "$key")"
  if [ "$force" -eq 0 ]; then
    printf "'%s' 계정을 삭제할까요? [y/N] " "$label" >&2
    read -r ans || ans=
    case "$ans" in y|Y|yes|YES) ;; *) echo "취소했습니다." >&2; return 1 ;; esac
  fi
  _cct_wallet_remove_account "$key" "$label" || {
    echo "❌ [$label] 계정 삭제 실패" >&2
    return 1
  }
  if [ "$_cct_wallet_active_changed" -eq 1 ] ||
    { [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] &&
      [ "${CLAUDE_CODE_OAUTH_TOKEN:-}" = "$removed_token" ]; }; then
    unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_OAUTH_TOKEN CCT_LABEL CLAUDE_CODE_DISABLE_ADVISOR_TOOL \
      CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH \
      DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
    _cct_px_unset_env
  fi
  echo "✓ [$label] 계정 삭제 완료"
}

_cct_rename() {
  local old_label new_label old_key new_key
  [ "$#" -eq 2 ] || {
    echo "사용법: cct rename <기존> <새>" >&2
    return 2
  }
  old_label="$1"
  new_label="$2"
  _cct_wallet_require_safe || return 1
  _cct_validate_label "$old_label" || return 2
  _cct_validate_label "$new_label" || return 2
  _cct_reserved_label "$new_label" && {
    echo "❌ 예약어(서브커맨드)는 새 라벨로 쓸 수 없습니다 ('$new_label')." >&2
    return 2
  }
  old_key="$(_cct_key "$old_label")"
  new_key="$(_cct_key "$new_label")"
  _cct_account_exists "$old_key" || {
    echo "❌ '$old_label' 계정 없음" >&2
    return 1
  }
  _cct_account_exists "$new_key" && {
    echo "❌ '$new_label' 계정이 이미 있습니다." >&2
    return 1
  }
  _cct_wallet_rename_account "$old_key" "$old_label" "$new_key" "$new_label" || {
    echo "❌ [$old_label] 이름 변경 실패" >&2
    return 1
  }
  echo "✓ [$old_label] → [$new_label] 이름 변경 완료"
}

# 온보딩 플래그 보정: hasCompletedOnboarding=false 면 claude 가 env 토큰이 있어도
# 인터랙티브 시작 시 로그인/구독(웹 인증) 마법사를 강제로 띄운다 (/logout·업데이트로 리셋됨).
# cct 의 존재 이유가 그 세리머니 스킵이므로 실행 전 자동 보정한다. CCT_FIX_ONBOARDING=0 으로 끔.
# 설정이 없거나 symlink 거나 JSON 이 깨졌으면 건드리지 않고, 보정 시 원본 파일 mode 를 유지한다.
_cct_ensure_onboarded() {
  [ "${CCT_FIX_ONBOARDING:-1}" = "0" ] && return 0
  local cfg="${CLAUDE_CONFIG_DIR:-$HOME}/.claude.json"
  [ -f "$cfg" ] || return 0
  [ ! -L "$cfg" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - "$cfg" <<'PYEOF' 2>/dev/null || true
import json, os, sys
p = sys.argv[1]
try:
    with open(p) as f:
        d = json.load(f)
except Exception:
    sys.exit(0)
if d.get("hasCompletedOnboarding") is True:
    sys.exit(0)
d["hasCompletedOnboarding"] = True
tmp = p + ".cct-tmp"
try:
    mode = os.stat(p).st_mode & 0o777
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=2)
    os.chmod(tmp, mode)
    os.replace(tmp, p)
except Exception:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    sys.exit(0)
print("cct: 온보딩 플래그 보정됨 (로그인 마법사 스킵)")
PYEOF
}

# ── 계정 폴백 상태 ────────────────────────────────────────────────────
# cct 로 띄운 claude 가 429 를 받으면 폴백 순서상 다음 계정으로 넘어가게 하는 상태.
# 지갑 파일 옆 <지갑>.fallback/ (700) 에 order·blocked·runs/<런ID> (600) 를 둔다.
# cct-fallback.sh(apiKeyHelper·StopFailure 훅)와 cct 명령·대시보드가 모두 이 함수만 쓴다.
# 잠금 순서는 지갑 → 폴백 한 방향뿐이다. 토큰 값은 어떤 상태 파일에도 쓰지 않는다.
# 주의: _cct_fb_lock 을 $( ) 안에서 부르지 않는다(잠금 주인 PID 가 곧 죽는 서브셸이 된다).

_cct_fb_dir() { builtin printf '%s.fallback' "$CCT_ENV_FILE"; }

_cct_fb_now() {
  case "${CCT_FALLBACK_NOW-}" in
    ''|*[!0-9]*) _cct_system date +%s 2>/dev/null || builtin printf '0' ;;
    *) builtin printf '%s' "$CCT_FALLBACK_NOW" ;;
  esac
}

_cct_fb_ensure_dir() {
  local d
  d="$(_cct_fb_dir)"
  [ ! -L "$d" ] && [ ! -L "$d/runs" ] || return 1
  if [ ! -d "$d/runs" ]; then
    ( umask 077; _cct_system mkdir -p "$d/runs" ) 2>/dev/null || return 1
  fi
  [ -d "$d" ] && [ -d "$d/runs" ] || return 1
  _cct_system chmod 700 "$d" "$d/runs" 2>/dev/null
}

_cct_fb_debug() {  # CCT_FALLBACK_DEBUG=1 이면 라벨·시각·사유만 debug.log 에 남긴다(토큰 금지)
  [ "${CCT_FALLBACK_DEBUG:-0}" = "1" ] || return 0
  local d
  d="$(_cct_fb_dir)"
  [ -d "$d" ] && [ ! -L "$d" ] && [ ! -L "$d/debug.log" ] || return 0
  ( umask 077; builtin printf '%s run=%s %s\n' "$(_cct_fb_now)" "${CCT_RUN_ID:--}" "$*" >> "$d/debug.log" ) 2>/dev/null
  return 0
}

# 폴백 상태 잠금: <지갑>.fallback/.lock (mkdir). 최대 3초(CCT_FALLBACK_LOCK_WAIT 십분의 일 초 단위) 재시도.
# 주인 PID 가 죽었으면 지갑 잠금과 같은 규칙으로 회수한다.
_cct_fb_lock() {
  local lock tries=0 max
  lock="$(_cct_fb_dir)/.lock"
  max="${CCT_FALLBACK_LOCK_WAIT:-30}"
  case "$max" in ''|*[!0-9]*) max=30 ;; esac
  _cct_fb_lock_owner=""
  while :; do
    if _cct_wallet_acquire_lock "$lock" 2>/dev/null; then
      _cct_fb_lock_owner="$_cct_wallet_lock_owner"
      _cct_wallet_lock_candidate=""
      return 0
    fi
    _cct_wallet_lock_candidate=""
    tries=$((tries + 1))
    [ "$tries" -lt "$max" ] || return 1
    _cct_system sleep 0.1 2>/dev/null || _cct_system sleep 1
  done
}

_cct_fb_unlock() {
  [ -n "${_cct_fb_lock_owner-}" ] || return 0
  _cct_wallet_release_lock "$(_cct_fb_dir)/.lock" "$_cct_fb_lock_owner"
  _cct_fb_lock_owner=""
}

# stdin 을 같은 디렉터리의 임시 파일(600)에 쓴 뒤 mv 로 원자적 교체.
_cct_fb_write() {  # $1 = 대상 경로
  local f="$1" tmp
  [ ! -L "$f" ] || return 1
  tmp="$(_cct_system mktemp "${f}.tmp.XXXXXX" 2>/dev/null)" || return 1
  if _cct_system cat > "$tmp" 2>/dev/null &&
    _cct_system chmod 600 "$tmp" 2>/dev/null &&
    _cct_system mv "$tmp" "$f" 2>/dev/null; then
    return 0
  fi
  _cct_system rm -f -- "$tmp" 2>/dev/null
  return 1
}

_cct_fb_wallet_labels() { _cct_labels | LC_ALL=C _cct_system sort -u; }

# 폴백 목록: "라벨<TAB>1(포함)|0(제외)" 한 줄씩, 순서대로.
# order 파일이 없으면 지갑 전체 이름순. 지갑에 있는데 파일에 없는 라벨은 끝에 포함으로, 지갑에 없는 라벨은 버린다.
_cct_fb_order_lines() {
  local f labels
  f="$(_cct_fb_dir)/order"
  labels="$(_cct_fb_wallet_labels)"
  [ -n "$labels" ] || return 0
  if [ -f "$f" ] && [ ! -L "$f" ]; then
    CCT_FB_LABELS="$labels" _cct_system awk '
      BEGIN {
        n = split(ENVIRON["CCT_FB_LABELS"], w, "\n")
        for (i = 1; i <= n; i++) if (w[i] != "") known[w[i]] = 1
      }
      {
        sub(/\r$/, "")
        name = $0; inc = 1
        if (substr(name, 1, 1) == "-") { name = substr(name, 2); inc = 0 }
        if (!(name in known) || (name in seen)) next
        seen[name] = 1
        printf "%s\t%d\n", name, inc
      }
      END {
        for (i = 1; i <= n; i++) if (w[i] != "" && !(w[i] in seen)) printf "%s\t1\n", w[i]
      }
    ' "$f" 2>/dev/null
  else
    builtin printf '%s\n' "$labels" | _cct_system awk 'NF { printf "%s\t1\n", $0 }'
  fi
}

# order 파일이 없으면 지금의 이름순 목록으로 고정한다(뒤에 이름이 앞서는 계정을 더해도 첫 후보가 안 바뀌게). 잠금 안에서.
_cct_fb_order_init() {
  local f labels
  f="$(_cct_fb_dir)/order"
  [ ! -e "$f" ] && [ ! -L "$f" ] || return 0
  labels="$(_cct_fb_wallet_labels)"
  [ -n "$labels" ] || return 0
  builtin printf '%s\n' "$labels" | _cct_fb_write "$f"
}

# order 파일을 "라벨<TAB>포함" 줄(stdin)로 다시 쓴다. 제외는 -라벨. 잠금 안에서.
_cct_fb_order_store() {
  _cct_system awk -F '\t' 'NF >= 2 { if ($2 == "0") print "-" $1; else print $1 }' | _cct_fb_write "$(_cct_fb_dir)/order" || return 1
  _cct_px_bump order
  return 0
}

# 라벨은 awk 에서 늘 문자열로 비교한다($1 "" == l ""). 그냥 == 는 "1" 과 "01" 을 같게 본다.
# blocked 줄: 라벨<TAB>해제epoch(0=무기한)<TAB>사유<TAB>기록epoch<TAB>토큰지문(sha256 앞 12자)<TAB>기록ID(429 마다 고유, 프로브 반영 짝 맞춤)
_cct_fb_blocked_line() {  # $1 라벨 → 그 라벨의 줄(없으면 빈 출력)
  local f
  f="$(_cct_fb_dir)/blocked"
  [ -f "$f" ] && [ ! -L "$f" ] || return 0
  _cct_system awk -F '\t' -v l="$1" '$1 "" == l "" { line = $0 } END { if (line != "") print line }' "$f" 2>/dev/null
}

_cct_fb_is_blocked() {  # $1 라벨 [$2 now] → rc 0 막힘(무기한 또는 해제 전)
  local line until now
  line="$(_cct_fb_blocked_line "$1")"
  [ -n "$line" ] || return 1
  until="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $2 }')"
  case "$until" in ''|*[!0-9]*) return 1 ;; esac
  [ "$until" != "0" ] || return 0
  now="${2:-$(_cct_fb_now)}"
  [ "$until" -gt "$now" ]
}

# 그 라벨 줄을 지우고(만료 줄도 정리) 새 줄을 더한다. 새 줄 인자가 없으면 지우기만. 잠금 안에서.
_cct_fb_blocked_put() {  # $1 라벨 [$2 해제 $3 사유 $4 기록 $5 지문 $6 기록 ID]
  local f now
  f="$(_cct_fb_dir)/blocked"
  [ ! -L "$f" ] || return 1
  now="$(_cct_fb_now)"
  {
    [ ! -f "$f" ] || _cct_system awk -F '\t' -v l="$1" -v now="$now" '
      $1 "" == l "" { next }
      NF < 4 || $2 !~ /^[0-9]+$/ { next }
      $2 != "0" && ($2 + 0) <= (now + 0) { next }
      { print }
    ' "$f" 2>/dev/null
    if [ "$#" -ge 6 ]; then
      builtin printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "${5-}" "$6"
    elif [ "$#" -ge 2 ]; then
      builtin printf '%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "${5-}"
    fi
  } | _cct_fb_write "$f" || return 1
  # 프록시 마스터 상태가 있으면 version+1(원격 프록시가 막힘 변경을 받게). 없으면 아무것도 안 한다.
  _cct_px_bump blocked
  return 0
}

_cct_fb_fp() {  # $1 라벨 → 토큰 지문(sha256 앞 12자). 토큰이 없으면 빈 출력.
  local tok sum
  tok="$(_cct_envtok "$(_cct_key "$1")")"
  [ -n "$tok" ] || return 0
  if [ -x /usr/bin/shasum ]; then
    sum="$(builtin printf '%s' "$tok" | /usr/bin/shasum -a 256 2>/dev/null)"
  else
    sum="$(builtin printf '%s' "$tok" | _cct_system sha256sum 2>/dev/null)"
  fi
  builtin printf '%.12s' "$sum"
}

# 다음 계정: 폴백 목록 맨 앞부터, 포함이고 막히지 않았고 토큰이 있으며 실패 계정과 토큰이 다른 첫 계정.
# 모두 막혔으면 빈 출력·rc 1 (호출자는 지금 계정에 머문다).
_cct_fb_pick_next() {  # $1 실패 라벨(없으면 빈 값 - 시작 라벨 고르기)
  local failed="${1-}" ftok="" lc inc tok now tab lines
  tab="$(builtin printf '\t')"
  [ -z "$failed" ] || ftok="$(_cct_envtok "$(_cct_key "$failed")")"
  now="$(_cct_fb_now)"
  lines="$(_cct_fb_order_lines)"
  [ -n "$lines" ] || return 1
  while IFS="$tab" read -r lc inc; do
    [ -n "$lc" ] && [ "$inc" = "1" ] || continue
    [ "$lc" != "$failed" ] || continue
    ! _cct_fb_is_blocked "$lc" "$now" || continue
    tok="$(_cct_envtok "$(_cct_key "$lc")")"
    [ -n "$tok" ] || continue
    [ -z "$ftok" ] || [ "$tok" != "$ftok" ] || continue
    builtin printf '%s' "$lc"
    return 0
  done <<EOF
$lines
EOF
  return 1
}

# 지갑 변경(add·rm·rename) 뒤 폴백 상태를 맞춘다. 상태 디렉터리가 없으면 아무것도 안 한다.
#   store  : 그 라벨의 막힘을 지운다(새 토큰).
#   remove : order·blocked 에서 지운다. 그 라벨을 쓰는 런은 다음 헬퍼 호출의 사다리로 대체된다.
#   rename : order(위치·제외 유지)·blocked·런 파일의 label/force/issued/force_from/prev_issued/start_label 을 바꾼다(history 는 기록이라 그대로).
_cct_fb_on_wallet_change() {  # $1 store|remove|rename $2 라벨 $3 새 라벨 (폴백 잠금은 호출자가 잡고 있다)
  local op="$1" old="$2" new="${3-}" d f name k rc=0
  d="$(_cct_fb_dir)"
  [ -d "$d" ] && [ ! -L "$d" ] || return 0
  case "$op" in
    store)
      [ -z "$(_cct_fb_blocked_line "$old")" ] || _cct_fb_blocked_put "$old" || rc=1
      ;;
    remove)
      if [ -f "$d/order" ] && [ ! -L "$d/order" ]; then
        _cct_system awk -v o="$old" '{ sub(/\r$/, "") } $0 "" != o "" && $0 != "-" o { print }' "$d/order" | _cct_fb_write "$d/order" || rc=1
      fi
      [ -z "$(_cct_fb_blocked_line "$old")" ] || _cct_fb_blocked_put "$old" || rc=1
      ;;
    rename)
      # 서비스 지정 기록도 새 이름을 따라가게 한다(429 폴백 지정 구간 유지).
      _cct_svc_on_rename "$old" "$new" || rc=1
      # --resume 복원이 cct-sessions.jsonl 의 옛 이름을 새 이름으로 따라가게 이름 바꾼 기록을 남긴다.
      ( umask 077; builtin printf '%s\t%s\t%s\n' "$old" "$new" "$(_cct_fb_now)" >> "$d/renames" ) 2>/dev/null || rc=1
      if [ -f "$d/order" ] && [ ! -L "$d/order" ]; then
        _cct_system awk -v o="$old" -v n="$new" '{ sub(/\r$/, "") } $0 "" == o "" { print n; next } $0 == "-" o { print "-" n; next } { print }' "$d/order" | _cct_fb_write "$d/order" || rc=1
      fi
      if [ -f "$d/blocked" ] && [ ! -L "$d/blocked" ]; then
        _cct_system awk -F '\t' -v o="$old" -v n="$new" 'BEGIN { OFS = "\t" } $1 "" == o "" { $1 = n } { print }' "$d/blocked" | _cct_fb_write "$d/blocked" || rc=1
      fi
      _cct_system ls -1 "$d/runs" 2>/dev/null | while IFS= read -r name; do
        _cct_fb_valid_run "$name" || continue
        f="$d/runs/$name"
        [ -f "$f" ] && [ ! -L "$f" ] || continue
        for k in label force issued force_from prev_issued start_label; do
          [ "$(_cct_fb_run_get "$f" "$k")" != "$old" ] || _cct_fb_run_set "$f" "$k=$new"
        done
      done
      ;;
  esac
  # 프록시 전역 계정(상태 파일이 있을 때만): 지워졌거나 이름이 바뀐 라벨을 맞추고 새 토큰을 배포하게 version+1.
  _cct_px_on_wallet_change "$op" "$old" "$new" || rc=1
  return "$rc"
}

# ── 런 파일 (runs/<런ID>) ─────────────────────────────────────────────
# key=value 줄: label start_label session_id pid pid_start cwd issued issued_at prev_issued
#               force force_from force_at history(공백 구분 라벨@epoch:사유) created updated
_cct_fb_valid_run() {
  case "${1-}" in ''|*[!0-9a-f]*) return 1 ;; esac
  [ "${#1}" -eq 16 ]
}

_cct_fb_run_file() { builtin printf '%s/runs/%s' "$(_cct_fb_dir)" "$1"; }

_cct_fb_new_run_id() {
  local id
  id="$(_cct_system od -An -N8 -tx1 /dev/urandom 2>/dev/null | _cct_system tr -d ' \n')"
  _cct_fb_valid_run "$id" || return 1
  builtin printf '%s' "$id"
}

_cct_fb_run_get() {  # $1 런 파일 $2 키
  [ -f "$1" ] && [ ! -L "$1" ] || return 0
  _cct_system awk -v k="$2" 'BEGIN { p = k "=" } index($0, p) == 1 { print substr($0, length(p) + 1); exit }' "$1" 2>/dev/null
}

# 키를 바꾸거나 더한다(값에 줄바꿈 금지). 인자는 키=값 쌍(또는 줄바꿈으로 이은 묶음). 런 파일이 없으면 새로 만든다. 잠금 안에서.
_cct_fb_run_set() {  # $1 런 파일, $2... 키=값
  local f="$1" kv
  shift
  kv="$(builtin printf '%s\n' "$@" | _cct_system awk 'index($0, "=") > 1')"
  [ -n "$kv" ] || return 0
  {
    [ ! -f "$f" ] || CCT_FB_KV="$kv" _cct_system awk '
      BEGIN {
        n = split(ENVIRON["CCT_FB_KV"], kv, "\n")
        for (i = 1; i <= n; i++) {
          e = index(kv[i], "="); if (!e) continue
          k = substr(kv[i], 1, e - 1); set[k] = substr(kv[i], e + 1)
        }
      }
      {
        e = index($0, "="); if (!e) next
        k = substr($0, 1, e - 1)
        if (k in done) next
        if (k in set) { print k "=" set[k]; done[k] = 1; next }
        done[k] = 1
        print
      }
      END {
        for (i = 1; i <= n; i++) {
          e = index(kv[i], "="); if (!e) continue
          k = substr(kv[i], 1, e - 1)
          if (!(k in done)) { print k "=" set[k]; done[k] = 1 }
        }
      }
    ' "$f" 2>/dev/null
    [ -f "$f" ] || builtin printf '%s\n' "$kv"
  } | _cct_fb_write "$f"
}

_cct_fb_hist_add() {  # $1 기존 history $2 라벨 $3 epoch $4 사유 → 최근 20개만
  builtin printf '%s %s@%s:%s' "${1-}" "$2" "$3" "$4" | _cct_system awk '{ s = ""; for (i = (NF > 20 ? NF - 19 : 1); i <= NF; i++) s = s (s == "" ? "" : " ") $i; print s }'
}

_cct_fb_pid_start() {  # $1 PID → 시작 시각 문자열(ps lstart). 없으면 빈 출력
  case "${1-}" in ''|*[!0-9]*) return 0 ;; esac
  [ -x /bin/ps ] || return 0
  # TZ 고정: 헬퍼(claude env)와 대시보드·셸의 시간대가 달라도 같은 문자열이 나오게
  LC_ALL=C TZ=UTC /bin/ps -o lstart= -p "$1" 2>/dev/null | _cct_system awk 'NF { $1 = $1; print; exit }'
}

_cct_fb_run_alive() {  # $1 런 파일 → rc 0 실행 중(pid 가 살아 있고 시작 시각이 같다)
  local pid start
  pid="$(_cct_fb_run_get "$1" pid)"
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  start="$(_cct_fb_pid_start "$pid")"
  [ -n "$start" ] && [ "$start" = "$(_cct_fb_run_get "$1" pid_start)" ]
}

# cct-sessions.jsonl 에 전환 줄을 더한다. 세션 훅과 같은 형식 검증을 통과한 값만.
_cct_fb_session_line() {  # $1 session_id $2 라벨
  local file="${CCT_SESSIONS_FILE:-$HOME/.claude/cct-sessions.jsonl}"
  case "${1-}" in ""|*[!A-Za-z0-9-]*) return 0 ;; esac
  _cct_label_is_valid "${2-}" || return 0
  ( umask 077
    builtin printf '{"ts":%s,"session_id":"%s","label":"%s","source":"fallback"}\n' \
      "$(_cct_fb_now)" "$1" "$2" >> "$file" ) 2>/dev/null
  return 0
}

_cct_fb_tok() { _cct_envtok "$(_cct_key "$1")"; }

# apiKeyHelper: 런의 지금 계정 토큰을 stdout 으로. 빈 값 금지 사다리:
# 런 label → issued → CCT_LABEL → 지갑 첫 계정. 지갑 자체를 못 읽을 때만 비제로.
_cct_fb_helper() {
  local rid="${CCT_RUN_ID-}" f="" issued="" label="" force hist now delay tok="" out="" lc
  local sets="" pid sid
  _cct_wallet_require_safe 2>/dev/null || return 1
  if _cct_fb_valid_run "$rid"; then
    f="$(_cct_fb_run_file "$rid")"
    [ -f "$f" ] && [ ! -L "$f" ] || f=""
  fi
  if [ -n "$f" ]; then
    issued="$(_cct_fb_run_get "$f" issued)"
    if [ -n "$issued" ]; then
      # 첫 호출이 아니면 StopFailure 훅이 새 계정을 적을 틈을 준다(429 를 낸 요청 때 불린 호출이
      # 훅 기록 뒤의 상태를 읽어 첫 재시도부터 새 계정으로 가게 하는 3초).
      delay="${CCT_FALLBACK_HELPER_DELAY:-3}"
      case "$delay" in ''|*[!0-9.]*) delay=3 ;; esac
      [ "$delay" = "0" ] || _cct_system sleep "$delay" 2>/dev/null
    fi
    if _cct_fb_lock; then
      now="$(_cct_fb_now)"
      label="$(_cct_fb_run_get "$f" label)"
      issued="$(_cct_fb_run_get "$f" issued)"
      pid="$(_cct_fb_run_get "$f" pid)"
      if [ -z "$pid" ] && [ -n "${CCT_FB_CALLER_PID-}" ]; then
        sets="pid=$CCT_FB_CALLER_PID
pid_start=$(_cct_fb_pid_start "$CCT_FB_CALLER_PID")"
      fi
      # cwd 는 pid 와 따로 본다(SessionStart 훅이 pid 를 먼저 채워도 cwd 는 비어 있을 수 있다).
      if [ -z "$(_cct_fb_run_get "$f" cwd)" ]; then
        case "$PWD" in *"
"*) ;; *) sets="$sets
cwd=$PWD" ;; esac
      fi
      force="$(_cct_fb_run_get "$f" force)"
      if [ -n "$force" ]; then
        # 표시 뒤 대상이 막혔으면 적용하지 않고 지운다(switch 명령이 막힌 계정을 거부하는 것과 같은 규칙).
        if [ "$force" != "$label" ] && _cct_label_is_valid "$force" && [ -n "$(_cct_fb_tok "$force")" ] &&
          ! _cct_fb_is_blocked "$force" "$now"; then
          hist="$(_cct_fb_hist_add "$(_cct_fb_run_get "$f" history)" "$force" "$now" force)"
          sets="$sets
force=
force_from=$label
force_at=$now
label=$force
history=$hist"
          _cct_fb_debug "force $label -> $force"
          label="$force"
          sid="$(_cct_fb_run_get "$f" session_id)"
          _cct_fb_session_line "$sid" "$force"
        else
          sets="$sets
force="
        fi
      fi
      out="$label"
      _cct_label_is_valid "$out" && tok="$(_cct_fb_tok "$out")"
      if [ -z "$tok" ]; then
        for lc in "$issued" "${CCT_LABEL-}"; do
          _cct_label_is_valid "$lc" || continue
          tok="$(_cct_fb_tok "$lc")"
          [ -z "$tok" ] || { out="$lc"; break; }
        done
      fi
      if [ -z "$tok" ]; then
        out="$(_cct_labels | _cct_system awk 'NF { print; exit }')"
        [ -z "$out" ] || tok="$(_cct_fb_tok "$out")"
      fi
      if [ -n "$tok" ]; then
        [ "$out" = "$label" ] || sets="$sets
label=$out"
        sets="$sets
prev_issued=$issued
issued=$out
issued_fp=$(_cct_fb_fp "$out")
issued_at=$now
updated=$now"
      fi
      [ -z "$sets" ] || _cct_fb_run_set "$f" "$sets"
      _cct_fb_unlock
    else
      _cct_fb_debug "helper lock-busy"
      out="$issued"
      [ -n "$out" ] || out="$(_cct_fb_run_get "$f" label)"
    fi
  fi
  if [ -z "$tok" ]; then
    for lc in "$out" "${CCT_LABEL-}"; do
      _cct_label_is_valid "$lc" || continue
      tok="$(_cct_fb_tok "$lc")"
      [ -z "$tok" ] || break
    done
  fi
  if [ -z "$tok" ]; then
    lc="$(_cct_labels | _cct_system awk 'NF { print; exit }')"
    [ -z "$lc" ] || tok="$(_cct_fb_tok "$lc")"
  fi
  [ -n "$tok" ] || return 1
  builtin printf '%s' "$tok"
}

_cct_fb_json_str() {  # $1 JSON 텍스트 $2 키 → 평탄한 "키":"값" 의 값 (jq 없이)
  builtin printf '%s\n' "$1" | _cct_system sed -n 's/.*"'"$2"'"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | _cct_system awk 'NR == 1'
}

# 프로브 결과(cct usage --json 한 줄)로 막힘 만료를 고친다.
# 거부: 5h·7d·7d_oi 중 status rejected 인 창, 또는 probe.denied 가 "429"(프리미엄 모델만 막힘).
# 만료: 거부 창 reset 중 가장 늦은 값, 프리미엄만이면 7d reset, 지금보다 과거·없음이면 기본(지금+30분).
# 거부가 없다고 실제로 잰 때만 막힘을 지운다: 프리미엄 프로브가 200 이고 7d 창 상태가 보일 때다(5h 는 없는 요금제가
# 있어 요구하지 않는다). 응답을 못 받았거나 창 일부만 왔으면 손대지 않는다 - 못 잰 것은 거부가 없다는 뜻이 아니다.
# 그때도 막힘은 기본 만료(30분)로 풀린다.
# 같은 지문이고 막힘 줄의 기록 ID 가 이 프로브를 띄운 기록과 같을 때만 반영한다. 같은 초에 다른 429 가
# 막힘을 다시 적었으면(기록 ID 가 다름) 그 429 의 프로브가 반영하고, 이 프로브의 결과는 버린다.
_cct_fb_probe_apply() {  # $1 라벨 $2 지문 $3 기록 ID $4 JSON
  local label="$1" fp="$2" rec="$3" json="$4" now w r s until="" rejected=0 premium=0 seen=0 denied line lfp lrec lid r7=""
  [ "$(_cct_fb_json_str "$json" state)" = "ok" ] || return 0
  now="$(_cct_fb_now)"
  for w in 5h 7d 7d_oi; do
    r="$(builtin printf '%s\n' "$json" | _cct_system sed -n 's/.*"'"$w"'":{"utilization":[^,]*,"reset":\([0-9a-z]*\),"status":"\{0,1\}\([a-z_]*\)"\{0,1\}}.*/\1 \2/p')"
    s="${r#* }"
    r="${r%% *}"
    case "$r" in ''|*[!0-9]*) r="" ;; esac
    if [ "$w" = 7d ]; then
      r7="$r"
      case "$s" in ''|null) ;; *) seen=1 ;; esac
    fi
    if [ "$s" = rejected ]; then
      rejected=1
      if [ -n "$r" ] && { [ -z "$until" ] || [ "$r" -gt "$until" ]; }; then until="$r"; fi
    fi
  done
  denied="$(_cct_fb_json_str "$json" denied)"
  [ "$denied" != "429" ] || premium=1
  if [ "$rejected" -eq 0 ] && [ "$premium" -eq 0 ] && { [ -n "$denied" ] || [ "$seen" -eq 0 ]; }; then
    _cct_fb_debug "probe $label unknown denied=${denied:-no} keep"
    return 0
  fi
  _cct_fb_lock || return 0
  line="$(_cct_fb_blocked_line "$label")"
  lrec="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $4 }')"
  lfp="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $5 }')"
  lid="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $6 }')"
  if [ -n "$line" ] && [ "$lfp" = "$fp" ] && [ -n "$lid" ] && [ "$lid" = "$rec" ]; then
    if [ "$rejected" -eq 0 ] && [ "$premium" -eq 0 ]; then
      _cct_fb_blocked_put "$label"
      _cct_fb_debug "probe $label clear"
    else
      [ "$rejected" -eq 1 ] || until="$r7"
      if [ -z "$until" ] || [ "$until" -le "$now" ]; then until=$((now + 1800)); fi
      _cct_fb_blocked_put "$label" "$until" rate_limit "$lrec" "$fp" "$lid"
      _cct_fb_debug "probe $label until=$until"
    fi
  fi
  _cct_fb_unlock
}

_cct_fb_probe() {  # $1 라벨 $2 지문 $3 기록 ID (네트워크 1회)
  _cct_fb_probe_apply "$1" "$2" "$3" "$(_cct_usage_one "$1" json 2>/dev/null)"
}

# StopFailure 훅: error 가 rate_limit 일 때만. 항상 0, 출력 없음.
# 1) 실패 계정 = 런 issued(헬퍼가 마지막으로 낸 계정). 강제 전환 10초 안이면 force_from 이고 런은 안 옮긴다.
# 2) 잠금 안에서 바로(네트워크 없이) 실패 계정을 30분 막고, 다음 계정을 런 label·history·jsonl 에 적는다.
# 3) 그 뒤 분리된 백그라운드에서 실패 계정 프로브 1회로 만료를 고친다.
_cct_fb_stopfail() {
  local input rid="${CCT_RUN_ID-}" f sid now label issued ff fa failed switch=1 next fp sets rsid rpid ifp recid=""
  input="$(_cct_system cat 2>/dev/null)"
  [ "$(_cct_fb_json_str "$input" error)" = "rate_limit" ] || return 0
  _cct_fb_valid_run "$rid" || return 0
  f="$(_cct_fb_run_file "$rid")"
  [ -f "$f" ] && [ ! -L "$f" ] || return 0
  _cct_wallet_require_safe 2>/dev/null || return 0
  sid="$(_cct_fb_json_str "$input" session_id)"
  case "$sid" in *[!A-Za-z0-9-]*) sid="" ;; esac
  _cct_fb_lock || { _cct_fb_debug "stopfail lock-busy"; return 0; }
  now="$(_cct_fb_now)"
  label="$(_cct_fb_run_get "$f" label)"
  issued="$(_cct_fb_run_get "$f" issued)"
  ff="$(_cct_fb_run_get "$f" force_from)"
  fa="$(_cct_fb_run_get "$f" force_at)"
  rsid="$(_cct_fb_run_get "$f" session_id)"
  failed="$issued"
  [ -n "$failed" ] || failed="$label"
  case "$fa" in ''|*[!0-9]*) ;; *)
    if [ -n "$ff" ] && [ $((now - fa)) -le 10 ]; then failed="$ff"; switch=0; fi ;;
  esac
  sets="updated=$now"
  # session_id: 비었으면 채우고, /clear 뒤처럼 입력과 다르면 런의 claude(pid 일치)가 부른 경우에만 바꾼다
  # (SessionStart 훅이 없을 때도 전환 줄이 지금 세션에 붙게).
  rpid="$(_cct_fb_run_get "$f" pid)"
  if [ -n "$sid" ] && [ "$sid" != "$rsid" ] &&
    { [ -z "$rsid" ] || { [ -n "$rpid" ] && [ "$rpid" = "${CCT_FB_CALLER_PID-}" ]; }; }; then
    sets="$sets
session_id=$sid"
    rsid="$sid"
  fi
  fp=""
  # 헬퍼가 낸 뒤 cct add 로 토큰이 바뀌었으면 이 429 는 옛 토큰 몫이다. 새 토큰을 막거나 런을 옮기지 않는다
  # (다음 헬퍼 호출이 새 토큰을 낸다).
  ifp="$(_cct_fb_run_get "$f" issued_fp)"
  if [ "$failed" = "$issued" ] && [ -n "$ifp" ] && [ "$ifp" != "$(_cct_fb_fp "$failed")" ]; then
    _cct_fb_debug "stopfail rate_limit failed=$failed token-replaced skip"
    failed=""
  fi
  if _cct_label_is_valid "$failed"; then
    fp="$(_cct_fb_fp "$failed")"
    recid="$now.$rid.$$"
    _cct_fb_blocked_put "$failed" "$((now + 1800))" rate_limit "$now" "$fp" "$recid"
    _cct_fb_debug "stopfail rate_limit failed=$failed"
    if [ "$switch" -eq 1 ] && next="$(_cct_fb_pick_next "$failed")" && [ -n "$next" ] && [ "$next" != "$label" ]; then
      sets="$sets
label=$next
history=$(_cct_fb_hist_add "$(_cct_fb_run_get "$f" history)" "$next" "$now" rate_limit)"
      _cct_fb_session_line "$rsid" "$next"
      _cct_fb_debug "switch $label -> $next (rate_limit)"
    fi
  fi
  _cct_fb_run_set "$f" "$sets"
  _cct_fb_unlock
  [ -n "$fp" ] || return 0
  if [ "${CCT_FALLBACK_PROBE_SYNC:-0}" = "1" ]; then
    _cct_fb_probe "$failed" "$fp" "$recid"
  else
    ( trap '' HUP; _cct_fb_probe "$failed" "$fp" "$recid" ) </dev/null >/dev/null 2>&1 &
  fi
  return 0
}

# 세션 훅(SessionStart)에서: 기록할 라벨을 stdout 으로. 런 pid 가 비었거나 claude PID 와 같을 때만
# 런의 지금 label 을 내고 session_id(비었거나 clear·resume 일 때)·pid 를 채운다. 그 밖은 CCT_LABEL.
_cct_fb_session() {  # $1 claude PID $2 session_id $3 source [$4 cwd]
  local cpid="${1-}" sid="${2-}" src="${3-}" hcwd="${4-}" rid="${CCT_RUN_ID-}" f pid label rsid sets now
  case "$sid" in *[!A-Za-z0-9-]*) sid="" ;; esac
  case "$cpid" in ''|*[!0-9]*) cpid="" ;; esac
  label="${CCT_LABEL-}"
  if _cct_fb_valid_run "$rid"; then
    f="$(_cct_fb_run_file "$rid")"
    if [ -f "$f" ] && [ ! -L "$f" ] && _cct_fb_lock; then
      pid="$(_cct_fb_run_get "$f" pid)"
      if [ -z "$pid" ] || { [ -n "$cpid" ] && [ "$pid" = "$cpid" ]; }; then
        now="$(_cct_fb_now)"
        rsid="$(_cct_fb_run_get "$f" session_id)"
        sets="updated=$now"
        if [ -n "$sid" ]; then
          case "$src" in
            clear|resume) sets="$sets
session_id=$sid" ;;
            *) [ -n "$rsid" ] || sets="$sets
session_id=$sid" ;;
          esac
        fi
        if [ -z "$pid" ] && [ -n "$cpid" ]; then
          sets="$sets
pid=$cpid
pid_start=$(_cct_fb_pid_start "$cpid")"
        fi
        case "$hcwd" in
          /*"
"*|"") ;;
          /*) [ -n "$(_cct_fb_run_get "$f" cwd)" ] || sets="$sets
cwd=$hcwd" ;;
        esac
        _cct_fb_run_set "$f" "$sets"
        pid="$(_cct_fb_run_get "$f" label)"
        ! _cct_label_is_valid "$pid" || label="$pid"
      fi
      _cct_fb_unlock
    fi
  fi
  _cct_label_is_valid "$label" || return 0
  builtin printf '%s' "$label"
}

_cct_fb_main() {
  # 시험 전용: 절대 경로 도구 대신 PATH 의 가짜 curl 등을 쓴다.
  # shellcheck disable=SC2329
  [ "${CCT_FALLBACK_TEST_PATH_TOOLS:-0}" != "1" ] || _cct_system() { command "$@"; }
  case "${1-}" in
    helper) _cct_fb_helper ;;
    stopfail) _cct_fb_stopfail >/dev/null 2>&1; return 0 ;;
    session) shift; _cct_fb_session "$@" 2>/dev/null; return 0 ;;
    proxy-snapshot) _cct_px_snapshot 2>/dev/null ;;
    proxy-429) shift; _cct_px_429 "$@" >/dev/null 2>&1; return 0 ;;
    proxy-bump) _cct_px_bump_cmd >/dev/null 2>&1 ;;
    *) return 2 ;;
  esac
}

# ── cct fallback 명령 (대시보드는 이 명령을 부른다) ─────────────────────
_cct_fb_json_esc() {  # stdin 한 줄 → JSON 문자열 안쪽(역슬래시·따옴표 이스케이프, 제어 문자 제거)
  _cct_system tr -d '\000-\037' | _cct_system sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

_cct_fb_gc_locked() (  # 서브셸: 잠금 주인이 곧 끝나는 이 서브셸
  [ -d "$(_cct_fb_dir)/runs" ] || exit 0
  _cct_fb_lock || exit 0
  _cct_fb_gc
  _cct_fb_unlock
)

# 실행 중인 런 ID 를 한 줄씩.
_cct_fb_live_runs() {
  local d name
  d="$(_cct_fb_dir)/runs"
  [ -d "$d" ] && [ ! -L "$d" ] || return 0
  _cct_system ls -1 "$d" 2>/dev/null | while IFS= read -r name; do
    _cct_fb_valid_run "$name" || continue
    [ -f "$d/$name" ] && [ ! -L "$d/$name" ] || continue
    ! _cct_fb_run_alive "$d/$name" || builtin printf '%s\n' "$name"
  done
}

_cct_fb_show() {  # $1 = json 이면 JSON 한 줄
  local mode="${1-}" now tab lines line lc inc bl until reason since n=0 first=1 rid f sid lab proj last hist h cwd ia runs
  tab="$(builtin printf '\t')"
  _cct_fb_gc_locked
  now="$(_cct_fb_now)"
  lines="$(_cct_fb_order_lines)"
  if [ "$mode" = json ]; then
    builtin printf '{"now":%s,"order":[' "$now"
  else
    echo "폴백 순서 (429 때 위에서부터, 제외는 -):"
    [ -n "$lines" ] || echo "  (등록된 계정 없음)"
  fi
  while IFS="$tab" read -r lc inc; do
    [ -n "$lc" ] || continue
    bl="null"; until=""
    # 막힘 줄을 한 번만 읽고 그 한 장으로 판정·해제 시각·사유를 낸다(사이에 unblock 이 끼어도 JSON 이 안 깨지게).
    line="$(_cct_fb_blocked_line "$lc")"
    until="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $2 }')"
    case "$until" in ''|*[!0-9]*) until="" ;; esac
    if [ -n "$until" ] && { [ "$until" = 0 ] || [ "$until" -gt "$now" ]; }; then
      reason="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $3 }')"
      since="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $4 }')"
      case "$reason" in ''|*[!a-z_]*) reason="unknown" ;; esac
      case "$since" in ''|*[!0-9]*) since=0 ;; esac
      bl="{\"until\":$until,\"reason\":\"$reason\",\"since\":$since}"
    else
      until=""
    fi
    if [ "$mode" = json ]; then
      [ "$first" = 1 ] || builtin printf ','
      first=0
      if [ "$inc" = 1 ]; then ia=true; else ia=false; fi
      builtin printf '{"label":"%s","included":%s,"blocked":%s}' "$lc" "$ia" "$bl"
    else
      if [ "$inc" = 1 ]; then n=$((n + 1)); builtin printf '  %s. %-12s' "$n" "$lc"
      else builtin printf '  -  %-12s' "$lc"; fi
      if [ -n "$until" ]; then
        if [ "$until" = 0 ]; then builtin printf ' 막힘 (무기한, %s)' "$reason"
        else builtin printf ' 막힘 (해제 %s, %s)' "$(_cct_usage_epoch_fmt "$until")" "$reason"; fi
      fi
      [ "$inc" = 1 ] || builtin printf ' 제외'
      echo
    fi
  done <<EOF
$lines
EOF
  if [ "$mode" = json ]; then builtin printf '],"runs":['; else echo "실행 중 세션:"; fi
  first=1
  runs="$(_cct_fb_live_runs)"
  while IFS= read -r rid; do
    [ -n "$rid" ] || continue
    f="$(_cct_fb_run_file "$rid")"
    sid="$(_cct_fb_run_get "$f" session_id)"
    case "$sid" in ''|*[!A-Za-z0-9-]*) sid="" ;; *) sid="$(builtin printf '%.8s' "$sid")" ;; esac
    lab="$(_cct_fb_run_get "$f" label)"
    _cct_label_is_valid "$lab" || lab=""
    cwd="$(_cct_fb_run_get "$f" cwd)"
    proj="${cwd%/}"; proj="${proj##*/}"
    last="$(_cct_fb_run_get "$f" updated)"
    case "$last" in ''|*[!0-9]*) last="$(_cct_fb_run_get "$f" created)" ;; esac
    case "$last" in ''|*[!0-9]*) last=0 ;; esac
    hist="$(_cct_fb_run_get "$f" history)"
    if [ "$mode" = json ]; then
      [ "$first" = 1 ] || builtin printf ','
      first=0
      builtin printf '{"run":"%s","session":%s,"label":%s,"start_label":%s,"force":%s,"project":%s,"last_active":%s,"history":[' \
        "$rid" \
        "$([ -n "$sid" ] && builtin printf '"%s"' "$sid" || builtin printf 'null')" \
        "$([ -n "$lab" ] && builtin printf '"%s"' "$lab" || builtin printf 'null')" \
        "$(h="$(_cct_fb_run_get "$f" start_label)"; _cct_label_is_valid "$h" && builtin printf '"%s"' "$h" || builtin printf 'null')" \
        "$(h="$(_cct_fb_run_get "$f" force)"; _cct_label_is_valid "$h" && builtin printf '"%s"' "$h" || builtin printf 'null')" \
        "$([ -n "$proj" ] && builtin printf '"%s"' "$(builtin printf '%s' "$proj" | _cct_fb_json_esc)" || builtin printf 'null')" \
        "$last"
      builtin printf '%s\n' "$hist" | _cct_system awk '
        {
          n = 0
          for (i = 1; i <= NF; i++) {
            if ($i !~ /^[a-z0-9_]+@[0-9]+:[a-z_]+$/) continue
            split($i, a, /[@:]/)
            printf "%s{\"label\":\"%s\",\"at\":%s,\"reason\":\"%s\"}", (n++ ? "," : ""), a[1], a[2], a[3]
          }
        }'
      builtin printf ']}'
    else
      builtin printf '  %s  세션 %s  계정 %s  폴더 %s  마지막 %s\n' "$rid" "${sid:--}" "${lab:--}" "${proj:--}" "$(_cct_usage_epoch_fmt "$last")"
      h="$(_cct_fb_run_get "$f" force)"
      ! _cct_label_is_valid "$h" || builtin printf '      전환 대기: %s (다음 요청 한 번 뒤부터)\n' "$h"
      [ -z "$hist" ] || builtin printf '      기록: %s\n' "$hist"
    fi
  done <<EOF
$runs
EOF
  if [ "$mode" = json ]; then
    builtin printf ']}\n'
  elif [ -z "$runs" ]; then
    echo "  (없음)"
  fi
}

_cct_fb_order_cmd() (  # 서브셸(잠금 주인). $@ = 라벨... 또는 --reset
  wallet="$(_cct_fb_wallet_labels)"
  if [ "${1-}" = "--reset" ]; then
    [ "$#" -eq 1 ] || { echo "사용법: cct fallback order <라벨>... | --reset" >&2; exit 2; }
    lines="$(builtin printf '%s\n' "$wallet" | _cct_system awk 'NF { printf "%s\t1\n", $0 }')"
  else
    seen=" "
    lines=""
    for lc in "$@"; do
      _cct_validate_label "$lc" || exit 2
      _cct_account_exists "$(_cct_key "$lc")" || { echo "❌ '$lc' 계정 없음" >&2; exit 2; }
      case "$seen" in *" $lc "*) echo "❌ '$lc' 라벨이 두 번 있습니다." >&2; exit 2 ;; esac
      seen="$seen$lc "
      lines="$lines$lc	1
"
    done
    while IFS= read -r lc; do
      [ -n "$lc" ] || continue
      case "$seen" in *" $lc "*) ;; *) lines="$lines$lc	0
" ;; esac
    done <<EOF
$wallet
EOF
  fi
  _cct_fb_ensure_dir || { echo "❌ 폴백 상태 폴더 생성 실패: $(_cct_fb_dir)" >&2; exit 1; }
  _cct_fb_lock || { echo "❌ 폴백 상태가 잠겨 있습니다." >&2; exit 1; }
  builtin printf '%s' "$lines" | _cct_fb_order_store
  rc=$?
  _cct_fb_unlock
  [ "$rc" -eq 0 ] || { echo "❌ 폴백 순서 저장 실패" >&2; exit 1; }
)

_cct_fb_switch_cmd() (  # 서브셸. $1 json|"" $2 라벨 $3... 런 ID 또는 --all
  mode="$1"; label="$2"; shift 2
  _cct_label_is_valid "$label" && [ -n "$(_cct_fb_tok "$label")" ] || { echo "❌ '$label' 토큰 없음" >&2; exit 1; }
  ! _cct_fb_is_blocked "$label" || { echo "❌ '$label' 계정이 막혀 있습니다. 먼저 해제하세요: cct fallback unblock $label" >&2; exit 1; }
  if [ "${1-}" = "--all" ]; then
    targets="$(_cct_fb_live_runs)"
  else
    targets="$(builtin printf '%s\n' "$@")"
  fi
  marked=""; skipped=""
  _cct_fb_lock || { echo "❌ 폴백 상태가 잠겨 있습니다." >&2; exit 1; }
  while IFS= read -r rid; do
    [ -n "$rid" ] || continue
    f=""
    _cct_fb_valid_run "$rid" && f="$(_cct_fb_run_file "$rid")"
    if [ -n "$f" ] && [ -f "$f" ] && [ ! -L "$f" ] && _cct_fb_run_alive "$f" && _cct_fb_run_set "$f" "force=$label"; then
      marked="$marked $rid"
      _cct_fb_debug "switch mark $rid -> $label"
    else
      case "$rid" in *[!0-9a-f]*) rid="invalid" ;; esac
      skipped="$skipped $rid"
    fi
  done <<EOF
$targets
EOF
  _cct_fb_unlock
  if [ "$mode" = json ]; then
    builtin printf '{"label":"%s","marked":[%s],"skipped":[%s]}\n' "$label" \
      "$(builtin printf '%s\n' "$marked" | _cct_system awk '{ for (i = 1; i <= NF; i++) printf "%s\"%s\"", (i > 1 ? "," : ""), $i }')" \
      "$(builtin printf '%s\n' "$skipped" | _cct_system awk '{ for (i = 1; i <= NF; i++) printf "%s\"%s\"", (i > 1 ? "," : ""), $i }')"
  else
    builtin printf '%s\n' "$marked" | _cct_system awk -v l="$label" '{ for (i = 1; i <= NF; i++) print "✓ " $i " → " l " (다음 요청 한 번 뒤부터)" }'
    builtin printf '%s\n' "$skipped" | _cct_system awk '{ for (i = 1; i <= NF; i++) print "건너뜁니다: " $i " (실행 중인 세션이 아닙니다)" }'
    [ -n "$marked$skipped" ] || echo "실행 중 세션 없음"
  fi
  [ -z "$skipped" ]
)

_cct_fb_unblock_cmd() (
  _cct_validate_label "${1-}" || exit 2
  [ -d "$(_cct_fb_dir)" ] || exit 0
  _cct_fb_lock || { echo "❌ 폴백 상태가 잠겨 있습니다." >&2; exit 1; }
  [ -z "$(_cct_fb_blocked_line "$1")" ] || _cct_fb_blocked_put "$1"
  rc=$?
  _cct_fb_unlock
  exit "$rc"
)

_cct_fallback() {
  local json="" a sub rc
  local rest=()
  for a in ${1+"$@"}; do
    if [ "$a" = "--json" ]; then json=json; else rest+=("$a"); fi
  done
  set -- ${rest[@]+"${rest[@]}"}
  sub="${1:-show}"
  [ "$#" -eq 0 ] || shift
  _cct_wallet_require_safe || return 1
  case "$sub" in
    show)
      [ "$#" -eq 0 ] || { echo "사용법: cct fallback [show] [--json]" >&2; return 2; }
      _cct_fb_show "$json"
      ;;
    order)
      [ "$#" -ge 1 ] || { echo "사용법: cct fallback order <라벨>... | --reset" >&2; return 2; }
      _cct_fb_order_cmd "$@" || return
      if [ -n "$json" ]; then _cct_fb_show json; else echo "✓ 폴백 순서 저장"; _cct_fb_show; fi
      ;;
    switch)
      [ "$#" -ge 2 ] || { echo "사용법: cct fallback switch <라벨> <런 ID>... | --all" >&2; return 2; }
      _cct_validate_label "$1" || return 2
      _cct_fb_switch_cmd "$json" "$@"
      ;;
    unblock)
      [ "$#" -eq 1 ] || { echo "사용법: cct fallback unblock <라벨>" >&2; return 2; }
      _cct_fb_unblock_cmd "$1" || return
      if [ -n "$json" ]; then _cct_fb_show json; else echo "✓ [$1] 막힘 해제"; fi
      ;;
    *)
      echo "사용법: cct fallback [show|order|switch|unblock] [--json]" >&2
      return 2
      ;;
  esac
}

# ── 실행 준비 (폴백) ──────────────────────────────────────────────────
_cct_fb_abs() {  # 절대 경로로
  case "$1" in /*) builtin printf '%s' "$1" ;; *) builtin printf '%s/%s' "$PWD" "$1" ;; esac
}

# settings 의 명령 문자열에 넣을 경로 한 단어. JSON·셸에 안전하지 않은 경로면 rc 1(폴백 끔).
_cct_fb_cmd_word() {  # $1 절대 경로
  local LC_ALL=C
  case "${1-}" in /*) ;; *) return 1 ;; esac
  case "$1" in *[\'\"\\]*|*[[:cntrl:]]*) return 1 ;; esac
  case "$1" in
    *[!A-Za-z0-9/._+@%,:=~-]*) builtin printf "'%s'" "$1" ;;
    *) builtin printf '%s' "$1" ;;
  esac
}

# claude 에 넘길 --settings JSON. $2(사용자 --settings 값: JSON 문자열 또는 파일 경로)가 있으면 하나로 합친다.
# rc 1 사용자 설정을 읽지 못함 / rc 3 사용자 설정에 apiKeyHelper 가 이미 있음.
_cct_fb_settings_json() {  # $1 명령 단어 $2 사용자 설정(없으면 빈 값) $3 사용자 설정 있음 1/0
  local base
  base="{\"apiKeyHelper\":\"$1 helper\",\"hooks\":{\"StopFailure\":[{\"hooks\":[{\"type\":\"command\",\"command\":\"$1 stopfail\",\"timeout\":10}]}]}}"
  if [ "${3:-0}" != "1" ]; then
    builtin printf '%s' "$base"
    return 0
  fi
  command -v python3 >/dev/null 2>&1 || return 1
  CCT_FB_BASE="$base" CCT_FB_USER="$2" python3 -c '
import json, os, sys
base = json.loads(os.environ["CCT_FB_BASE"])
raw = os.environ["CCT_FB_USER"].strip()
try:
    if raw.startswith("{"):
        d = json.loads(raw)
    else:
        with open(os.path.expanduser(raw), encoding="utf-8") as fh:
            d = json.load(fh)
except Exception:
    sys.exit(1)
if not isinstance(d, dict):
    sys.exit(1)
if "apiKeyHelper" in d:
    sys.exit(3)
hooks = d.setdefault("hooks", {})
if not isinstance(hooks, dict):
    sys.exit(1)
sf = hooks.setdefault("StopFailure", [])
if not isinstance(sf, list):
    sys.exit(1)
sf.extend(base["hooks"]["StopFailure"])
d["apiKeyHelper"] = base["apiKeyHelper"]
sys.stdout.write(json.dumps(d, separators=(",", ":"), ensure_ascii=False))
' 2>/dev/null
}

# --resume <id> 복원: cct-sessions.jsonl 에서 그 세션의 마지막 줄 라벨. 지갑에 있고 막히지 않았을 때만.
_cct_fb_resume_label() {  # $1 세션 ID
  local file="${CCT_SESSIONS_FILE:-$HOME/.claude/cct-sessions.jsonl}" lbl
  case "${1-}" in ""|-*|*[!A-Za-z0-9-]*) return 0 ;; esac
  [ -f "$file" ] && [ ! -L "$file" ] || return 0
  local line ts rn
  line="$(_cct_system awk -v s="\"session_id\":\"$1\"" 'index($0, s) { line = $0 } END { print line }' "$file" 2>/dev/null)"
  lbl="$(builtin printf '%s\n' "$line" | _cct_system sed -n 's/.*"label":"\([a-z0-9_]*\)".*/\1/p')"
  ts="$(builtin printf '%s\n' "$line" | _cct_system sed -n 's/.*"ts":\([0-9]*\).*/\1/p')"
  _cct_label_is_valid "$lbl" || return 0
  # 그 기록 뒤에 rename 된 이름이면 새 이름을 따라간다(같은 이름을 다시 쓴 다른 계정은 고르지 않는다).
  rn="$(_cct_fb_dir)/renames"
  if [ -f "$rn" ] && [ ! -L "$rn" ]; then
    lbl="$(_cct_system awk -F '\t' -v cur="$lbl" -v ts="${ts:-0}" '
      $1 "" == cur "" && ($3 + 0) >= (ts + 0) { cur = $2; ts = $3 }
      END { print cur }' "$rn" 2>/dev/null)"
    _cct_label_is_valid "$lbl" || return 0
  fi
  [ -n "$(_cct_fb_tok "$lbl")" ] || return 0
  ! _cct_fb_is_blocked "$lbl" || return 0
  builtin printf '%s' "$lbl"
}

# 죽었고 하루 넘게 손대지 않은 런 파일을 지운다. 산 런은 지우지 않는다. 잠금 안에서.
_cct_fb_gc() {
  local d name f now t
  d="$(_cct_fb_dir)/runs"
  [ -d "$d" ] && [ ! -L "$d" ] || return 0
  now="$(_cct_fb_now)"
  _cct_system ls -1 "$d" 2>/dev/null | while IFS= read -r name; do
    _cct_fb_valid_run "$name" || continue
    f="$d/$name"
    [ -f "$f" ] && [ ! -L "$f" ] || continue
    ! _cct_fb_run_alive "$f" || continue
    t="$(_cct_fb_run_get "$f" updated)"
    [ -n "$t" ] || t="$(_cct_fb_run_get "$f" created)"
    case "$t" in ''|*[!0-9]*) t=0 ;; esac
    [ $((now - t)) -gt 86400 ] || continue
    _cct_system rm -f -- "$f" "$f.settings.json" 2>/dev/null
  done
  return 0
}

# 런 파일 만들기(서브셸: 잠금 주인이 이 서브셸이라 Ctrl-C 로 끊겨도 회수된다).
_cct_fb_launch_prepare() (
  label="$1"
  rid="$2"
  _cct_fb_ensure_dir || exit 1
  _cct_fb_lock || exit 1
  _cct_fb_order_init
  _cct_fb_gc
  now="$(_cct_fb_now)"
  f="$(_cct_fb_run_file "$rid")"
  rc=0
  if [ -e "$f" ] || [ -L "$f" ]; then
    rc=1
  else
    _cct_fb_run_set "$f" "label=$label" "start_label=$label" "created=$now" "updated=$now" "history=$label@$now:start" || rc=1
  fi
  _cct_fb_unlock
  exit "$rc"
)

# ── 로컬 프록시 (선택, docs/proxy-plan.md) ────────────────────────────
# 설정 파일(~/.claude/cct-proxy.json)이 없으면 아래 분기는 모두 꺼진다. 전역 계정 상태는
# <지갑>.fallback/proxy 한 줄: epoch<TAB>version<TAB>label<TAB>label_since<TAB>updated<TAB>reason
# (폴백 잠금 안에서만 쓴다). 토큰 값은 proxy-snapshot 의 stdout(마스터 프로세스 파이프) 말고 어디에도 쓰지 않는다.
_cct_px_config() { builtin printf '%s' "${CCT_PROXY_CONFIG:-$HOME/.claude/cct-proxy.json}"; }
_cct_px_state_file() { builtin printf '%s/proxy' "$(_cct_fb_dir)"; }
_cct_px_devices_file() { builtin printf '%s/proxy-devices' "$(_cct_fb_dir)"; }

_cct_px_port() {  # 설정의 "port": <숫자> (없거나 이상하면 8781)
  local p=""
  [ -f "$(_cct_px_config)" ] && p="$(_cct_system sed -n 's/.*"port"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$(_cct_px_config)" 2>/dev/null | _cct_system awk 'NR == 1')"
  case "$p" in ''|*[!0-9]*) p=8781 ;; esac
  [ "${#p}" -le 5 ] || p=8781
  builtin printf '%s' "$p"
}

_cct_px_url() { builtin printf 'http://127.0.0.1:%s' "$(_cct_px_port)"; }

# healthz: HTTP 200 이고 본문에 "ok": true 가 있을 때만 0. 전역 라벨을 _cct_px_hlabel 에, 상태 epoch·version·
# 아직 적용하지 않은 연결된 기기 수를 _cct_px_hepoch·_cct_px_hver·_cct_px_hpend 에 남긴다.
# 시험은 cct.sh 를 source 한 뒤 이 함수를 다시 정의해 바꾼다.
_cct_px_healthz() {
  local tmp code body
  _cct_px_hlabel="" _cct_px_hepoch="" _cct_px_hver="" _cct_px_hpend=""
  tmp="$(_cct_system mktemp "${TMPDIR:-/tmp}/cct-px.XXXXXX" 2>/dev/null)" || return 1
  code="$(_cct_system curl -s -m 1 -o "$tmp" -w '%{http_code}' "$(_cct_px_url)/_cct/healthz" 2>/dev/null)"
  body="$(_cct_system head -c 4096 "$tmp" 2>/dev/null)"
  _cct_system rm -f -- "$tmp" 2>/dev/null
  [ "$code" = "200" ] || return 1
  case "$body" in '{"ok": true'*|'{"ok":true'*) ;; *) return 1 ;; esac
  _cct_px_hlabel="$(builtin printf '%s' "$body" | _cct_system sed -n 's/.*"label"[[:space:]]*:[[:space:]]*"\([a-z0-9_]*\)".*/\1/p')"
  _cct_px_hepoch="$(builtin printf '%s' "$body" | _cct_system sed -n 's/.*"epoch"[[:space:]]*:[[:space:]]*"\([0-9a-f]*\)".*/\1/p')"
  _cct_px_hver="$(builtin printf '%s' "$body" | _cct_system sed -n 's/.*"version"[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p')"
  _cct_px_hpend="$(builtin printf '%s' "$body" | _cct_system sed -n 's/.*"pending"[[:space:]]*:[[:space:]]*\([0-9]*\).*/\1/p')"
  return 0
}

# 전환을 상태 파일에 쓴 뒤 프록시가 그 version 을 적용할 때까지 기다린다. "전환했다"고 답한 뒤 시작한 요청이
# 옛 계정으로 가지 않게 하는 것이다(프록시는 상태 파일을 뒤늦게 읽는다). 잠금 밖에서 부르고, 기다림에는 끝이 있다.
# rc 0 이 기기와 연결된 기기 모두 적용 / 1 프록시 응답 없음 / 2 이 기기가 시간 안에 적용 못 함 / 3 다른 기기가 남음
_cct_px_wait_applied() {  # $1 epoch $2 version
  local end tries=0
  end=$(( $(_cct_system date +%s) + 5 ))
  while :; do
    _cct_px_healthz || return 1
    if [ "$_cct_px_hepoch" = "$1" ] && [ "${_cct_px_hver:-0}" -ge "$2" ]; then
      [ "${_cct_px_hpend:-0}" != 0 ] || return 0
    fi
    tries=$((tries + 1))
    if [ "$tries" -ge 60 ] || [ "$(_cct_system date +%s)" -ge "$end" ]; then break; fi
    _cct_system sleep 0.05 2>/dev/null || _cct_system sleep 1
  done
  if [ "$_cct_px_hepoch" = "$1" ] && [ "${_cct_px_hver:-0}" -ge "$2" ]; then return 3; fi
  return 2
}

_cct_px_ready() {
  [ "${CCT_PROXY:-1}" != "0" ] || return 1
  [ -f "$(_cct_px_config)" ] || return 1
  _cct_px_healthz
}

# 셸 env 의 프록시 URL: cct 가 넣은 값(CCT_PROXY_URL 표식과 같은 값)만 지운다.
_cct_px_unset_env() {
  if [ -n "${CCT_PROXY_URL:-}" ]; then
    [ "${ANTHROPIC_BASE_URL:-}" != "$CCT_PROXY_URL" ] || unset ANTHROPIC_BASE_URL
    unset CCT_PROXY_URL
  fi
}

# 이 셸에서 쓸 프록시 URL. claude 세션의 Bash 안이면 세션 훅이 붙인 부모 표시(/_cct/from/<세션ID>)를 지킨다.
_cct_px_env_url() {
  local url
  url="$(_cct_px_url)"
  case "${CCT_PROXY_URL:-}" in
    "$url"/_cct/from/*) [ "${ANTHROPIC_BASE_URL:-}" != "$CCT_PROXY_URL" ] || url="$CCT_PROXY_URL" ;;
  esac
  builtin printf '%s\n' "$url"
}

_cct_px_shell_env() {
  local url
  if _cct_px_ready; then
    url="$(_cct_px_env_url)"
    # 사용자가 직접 넣은 다른 BASE_URL(게이트웨이 등)은 덮지 않는다 - 비었거나 우리 표식과 같을 때만.
    if [ -z "${ANTHROPIC_BASE_URL:-}" ] || [ "${ANTHROPIC_BASE_URL:-}" = "${CCT_PROXY_URL:-}" ]; then
      export ANTHROPIC_BASE_URL="$url" CCT_PROXY_URL="$url"
    fi
  else
    _cct_px_unset_env
  fi
}

_cct_px_rand_hex() {  # $1 = 바이트 수
  _cct_system od -An -N"$1" -tx1 /dev/urandom 2>/dev/null | _cct_system tr -d ' \n'
}

_cct_px_read() {  # 상태 파일 → _cct_px_epoch _cct_px_ver _cct_px_label _cct_px_since _cct_px_updated _cct_px_reason (없으면 rc 1)
  local f line tab
  f="$(_cct_px_state_file)"
  _cct_px_epoch=""; _cct_px_ver=0; _cct_px_label=""; _cct_px_since=0; _cct_px_updated=0; _cct_px_reason=""
  [ -f "$f" ] && [ ! -L "$f" ] || return 1
  # 탭은 IFS 공백 문자라 빈 필드(빈 라벨)가 접힌다 - 공백이 아닌 구분자(\037)로 바꿔 읽는다.
  line="$(_cct_system awk 'NR == 1 { gsub(/\t/, "\037"); print }' "$f" 2>/dev/null)"
  tab="$(builtin printf '\037')"
  IFS="$tab" read -r _cct_px_epoch _cct_px_ver _cct_px_label _cct_px_since _cct_px_updated _cct_px_reason <<CCT_PX_LINE
$line
CCT_PX_LINE
  case "$_cct_px_epoch" in ''|*[!0-9a-f]*) return 1 ;; esac
  case "$_cct_px_ver" in ''|*[!0-9]*) _cct_px_ver=0 ;; esac
  case "$_cct_px_since" in ''|*[!0-9]*) _cct_px_since=0 ;; esac
  case "$_cct_px_updated" in ''|*[!0-9]*) _cct_px_updated=0 ;; esac
  _cct_label_is_valid "$_cct_px_label" || _cct_px_label=""
  case "$_cct_px_reason" in *[!a-z_]*) _cct_px_reason="" ;; esac
  return 0
}

_cct_px_write() {  # 잠금 안. $1 epoch $2 version $3 label $4 label_since $5 reason
  builtin printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "$4" "$(_cct_fb_now)" "$5" | _cct_fb_write "$(_cct_px_state_file)"
}

# 잠금 안. 상태 파일이 있으면 version+1(라벨·사유 그대로 - 사유는 "전역 계정이 왜 이 값인가"다).
# 프록시 미설치(파일 없음)면 아무것도 안 한다. $1 은 debug.log 용 계기.
_cct_px_bump() {
  _cct_px_read || return 0
  _cct_fb_debug "proxy bump ${1:-}"
  _cct_px_write "$_cct_px_epoch" "$((_cct_px_ver + 1))" "$_cct_px_label" "$_cct_px_since" "$_cct_px_reason"
}

# 잠금 안. 전역 라벨을 바꾼다(version+1, label_since=새 version). 파일이 없으면 새 epoch 로 만든다.
_cct_px_set_label() {  # $1 라벨(빈 값 허용) $2 사유
  local v was=""
  if _cct_px_read; then
    v=$((_cct_px_ver + 1)); was="$_cct_px_label"
  else
    _cct_px_epoch="$(_cct_px_rand_hex 8)"
    [ -n "$_cct_px_epoch" ] || return 1
    v=1
  fi
  _cct_px_write "$_cct_px_epoch" "$v" "$1" "$v" "$2" || return 1
  _cct_px_history_add "$was" "$1" "$2" "$v"
}

# 전역 계정 전환 이력: <지갑>.fallback/switches.jsonl (mode 600, 마지막 1000줄). 전환이 지나는 곳은 위 함수 하나뿐이다.
# by: 전환을 시킨 쪽 - dashboard(CCT_SWITCH_BY), claude 세션 안의 명령이면 session, 프록시의 429 보고면 proxy, 그 밖은 cli.
# 기록에 실패해도 전환은 그대로 간다.
_cct_px_history_add() {  # 잠금 안. $1 전 라벨 $2 새 라벨 $3 사유 $4 version
  local f by sid="" prev=""
  f="$(_cct_fb_dir)/switches.jsonl"
  [ ! -L "$f" ] || return 0
  # 앞의 이력을 다 읽은 뒤에만 다시 쓴다. 못 읽었는데 쓰면 이력을 지우게 된다.
  if [ -e "$f" ]; then prev="$(_cct_system tail -n 999 "$f" 2>/dev/null)" || return 0; fi
  case "${CLAUDE_CODE_SESSION_ID:-}" in *[!0-9A-Za-z-]*|"") ;; *) sid="$CLAUDE_CODE_SESSION_ID" ;; esac
  if [ "$3" = rate_limit ]; then by=proxy; sid=""
  else case "${CCT_SWITCH_BY:-}" in dashboard) by=dashboard; sid="" ;; *) if [ -n "$sid" ]; then by=session; else by=cli; fi ;; esac; fi
  { [ -z "$prev" ] || builtin printf '%s\n' "$prev"
    builtin printf '{"ts":%s,"from":"%s","to":"%s","reason":"%s","by":"%s","session":"%s","version":%s}\n' \
      "$(_cct_fb_now)" "$1" "$2" "$3" "$by" "$sid" "$4"
  } 2>/dev/null | _cct_fb_write "$f" || :
  return 0
}

_cct_px_history() {  # $1 = 보일 줄 수(기본 20). 최근 것이 아래
  local f n="${1:-20}"
  case "$n" in *[!0-9]*|0) echo "사용법: cct proxy history [줄 수]" >&2; return 2 ;; esac
  f="$(_cct_fb_dir)/switches.jsonl"
  [ -f "$f" ] && [ ! -L "$f" ] || { echo "전환 기록 없음"; return 0; }
  _cct_system tail -n "$n" "$f"
}

# 진행 중인 요청을 끊지 않고 프록시를 새 코드로 교대한다. 일은 cct-proxy.py restart 가 한다.
_cct_px_restart() {
  local uv py="$HOME/.claude/cct-proxy.py"
  [ -f "$py" ] || { echo "❌ $py 파일이 없습니다. 먼저 실행하세요: bash install.sh" >&2; return 1; }
  uv="${CCT_PROXY_UV:-$(command -v uv 2>/dev/null)}"
  case "$uv" in /*) ;; *) echo "❌ uv를 찾지 못했습니다. 절대 경로가 필요합니다." >&2; return 1 ;; esac
  "$uv" run --script "$py" restart --config "$(_cct_px_config)"
}

# 잠금 안. 상태 파일이 없으면 초기 라벨로 만든다: 토큰이 있는 sticky 활성 라벨 → 폴백 목록의 첫 사용 가능 계정 → 빈 값.
_cct_px_ensure() {
  local l
  [ ! -f "$(_cct_px_state_file)" ] || return 0
  l="$(_cct_active_label)"
  if [ -z "$l" ] || [ -z "$(_cct_fb_tok "$l")" ]; then
    l="$(_cct_svc_pick_next "")" || l=""
  fi
  _cct_px_set_label "$l" init
}

# 지갑 변경 뒤(폴백 잠금 안, _cct_fb_on_wallet_change 에서): 전역 라벨이 지워졌거나 이름이 바뀌었으면 맞춘다.
_cct_px_on_wallet_change() {  # $1 store|remove|rename $2 라벨 $3 새 라벨
  _cct_px_read || return 0
  case "$1" in
    rename) if [ "$_cct_px_label" = "$2" ]; then _cct_px_set_label "${3-}" wallet; return; fi ;;
    remove)
      if [ "$_cct_px_label" = "$2" ]; then
        _cct_px_set_label "$(_cct_svc_pick_next "$2" || true)" wallet
        return
      fi
      ;;
  esac
  _cct_px_bump wallet
}

# 마스터 프로세스용 스냅샷 JSON 한 줄(토큰 포함 - 파이프로만). 잠금 안에서 한 번에 읽어 같은 version 은 같은 내용이다.
_cct_px_snapshot() (
  _cct_wallet_require_safe 2>/dev/null || exit 1
  _cct_fb_ensure_dir || exit 1
  _cct_fb_lock || exit 1
  _cct_fb_order_init
  _cct_px_ensure || { _cct_fb_unlock; exit 1; }
  _cct_px_read || { _cct_fb_unlock; exit 1; }
  now="$(_cct_fb_now)"
  tab="$(builtin printf '\t')"
  order="" toks="" fps="" blk="" sep1="" sep2="" sep3=""
  while IFS="$tab" read -r lc inc; do
    [ -n "$lc" ] && [ "$inc" = "1" ] || continue
    order="$order$sep1\"$lc\""; sep1=","
  done <<CCT_PX_ORDER
$(_cct_fb_order_lines)
CCT_PX_ORDER
  for lc in $(_cct_fb_wallet_labels); do
    _cct_label_is_valid "$lc" || continue
    t="$(_cct_fb_tok "$lc")"
    case "$t" in ''|*[!A-Za-z0-9_.-]*) continue ;; esac
    toks="$toks$sep2\"$lc\":\"$t\""
    fps="$fps$sep2\"$lc\":\"$(_cct_fb_fp "$lc")\""
    sep2=","
    line="$(_cct_fb_blocked_line "$lc")"
    if [ -n "$line" ]; then
      u="$(builtin printf '%s\n' "$line" | _cct_system awk -F '\t' '{ print $2 }')"
      case "$u" in ''|*[!0-9]*) ;; *)
        if [ "$u" = 0 ] || [ "$u" -gt "$now" ]; then blk="$blk$sep3\"$lc\":$u"; sep3=","; fi ;;
      esac
    fi
  done
  t=""
  _cct_fb_unlock
  builtin printf '{"epoch":"%s","version":%s,"label":"%s","label_since":%s,"updated":%s,"reason":"%s","order":[%s],"tokens":{%s},"fp":{%s},"blocked":{%s}}\n' \
    "$_cct_px_epoch" "$_cct_px_ver" "$_cct_px_label" "$_cct_px_since" "$_cct_px_updated" "$_cct_px_reason" "$order" "$toks" "$fps" "$blk"
  toks=""
)

# 프록시가 받은 429 보고. 늘 0(마스터 프로세스가 결과를 상태 파일로 본다).
_cct_px_429() (  # $1 라벨 $2 429 시각 $3 지문 $4 보고한 쪽이 쓰던 version
  label="$1" at="$2" fp="$3" v="$4"
  _cct_label_is_valid "$label" || exit 0
  case "$at" in ''|*[!0-9]*) exit 0 ;; esac
  case "$v" in ''|*[!0-9]*) exit 0 ;; esac
  case "$fp" in ????????????) ;; *) exit 0 ;; esac
  case "$fp" in *[!0-9a-f]*) exit 0 ;; esac
  _cct_wallet_require_safe 2>/dev/null || exit 0
  _cct_fb_ensure_dir || exit 0
  _cct_fb_lock || exit 0
  probe=0 recid=""
  # 토큰 교체 뒤 늦게 온 옛 토큰의 보고: 막힘·전환·프로브 모두 하지 않는다.
  if [ "$(_cct_fb_fp "$label")" != "$fp" ]; then _cct_fb_debug "proxy-429 $label fp-mismatch skip"; _cct_fb_unlock; exit 0; fi
  _cct_px_read || { _cct_fb_unlock; exit 0; }
  # 보고 뒤 사용자가 그 라벨을 다시 골랐으면 무시한다. 429 전환(rate_limit)으로 온 라벨은 거르지 않는다 -
  # 한 요청 안에서 A→B 로 넘긴 기기는 아직 옛 version 이라 B 의 429 가 v < since 로 버려진다.
  if [ "$label" = "$_cct_px_label" ] && [ "$_cct_px_reason" != rate_limit ] && [ "$v" -lt "$_cct_px_since" ]; then
    _cct_fb_debug "proxy-429 $label stale v=$v since=$_cct_px_since skip"; _cct_fb_unlock; exit 0
  fi
  now="$(_cct_fb_now)"
  if _cct_fb_is_blocked "$label" "$now"; then
    _cct_fb_debug "proxy-429 $label already-blocked"
  else
    recid="$now.proxy.$$.${RANDOM:-0}"
    _cct_fb_blocked_put "$label" "$((now + 1800))" rate_limit "$now" "$fp" "$recid" && probe=1
    _cct_fb_debug "proxy-429 $label blocked"
  fi
  if [ "$label" = "$_cct_px_label" ]; then
    next="$(_cct_svc_pick_next "$label")" || next=""
    if [ -n "$next" ]; then
      _cct_px_set_label "$next" rate_limit
      _cct_fb_debug "proxy-429 switch $label -> $next"
    fi
  fi
  _cct_fb_unlock
  [ "$probe" = 1 ] || exit 0
  if [ "${CCT_FALLBACK_PROBE_SYNC:-0}" = "1" ]; then
    _cct_fb_probe "$label" "$fp" "$recid"
  else
    ( trap '' HUP; _cct_fb_probe "$label" "$fp" "$recid" ) </dev/null >/dev/null 2>&1 &
  fi
  exit 0
)

# 마스터가 부른다: cct 밖에서 지갑을 고쳐 version 은 그대로인데 내용이 바뀐 경우 version+1.
_cct_px_bump_cmd() (
  _cct_fb_ensure_dir || exit 1
  _cct_fb_lock || exit 1
  _cct_px_bump external
  _cct_fb_unlock
)

# 이 기기가 프록시 마스터인가: 설정 파일이 있고 "master" 가 "local" 이거나 없다(cct-proxy.py 의
# setdefault("master", "local") 과 같은 기본값). 원격 기기의 상태 파일은 아무도 읽지 않는다.
# CCT_PROXY=0 은 셸의 BASE_URL 만 끄는 변수라 이 판정에 영향이 없다.
# 설정 파일은 다른 판독 지점(_cct_px_ready·_cct_px_state·cct-proxy.py)처럼 심링크도 따라간다. 읽을 수 없으면 아니다.
_cct_px_is_master() {
  local f
  f="$(_cct_px_config)"
  [ -f "$f" ] && [ -r "$f" ] || return 1
  _cct_system grep -Eq '"master"[[:space:]]*:' "$f" 2>/dev/null || return 0
  _cct_system grep -Eq '"master"[[:space:]]*:[[:space:]]*"local"' "$f" 2>/dev/null
}

# 전역 계정 전환(폴백 잠금 안에서 한 번에): 막힌 계정이면 아무것도 바꾸지 않고 rc 1. 같은 잠금 안에서
# 헬퍼 모드로 도는 실행 중 런(프록시가 죽었을 때 켠 세션 - 프록시를 거치지 않는다)도 그 계정으로 강제 전환
# 표시한다. 수동 전환은 막힘을 지우지 않는다 - 막힌 계정은 cct fallback unblock 뒤 다시.
_cct_px_switch() (  # $1 라벨
  label="${1-}"
  _cct_validate_label "$label" || exit 2
  _cct_wallet_require_safe || exit 1
  [ -n "$(_cct_fb_tok "$label")" ] || { echo "❌ '$label' 토큰 없음" >&2; exit 1; }
  _cct_fb_ensure_dir || { echo "❌ 폴백 상태 폴더 생성 실패: $(_cct_fb_dir)" >&2; exit 1; }
  _cct_fb_lock || { echo "❌ 폴백 잠금 실패" >&2; exit 1; }
  if _cct_fb_is_blocked "$label"; then
    _cct_fb_unlock
    echo "❌ '$label' 계정이 막혀 있습니다. cct fallback unblock $label 실행 뒤 다시 전환하세요." >&2
    exit 1
  fi
  _cct_fb_order_init
  same=0
  if _cct_px_read && [ "$_cct_px_label" = "$label" ]; then
    same=1
  else
    _cct_px_set_label "$label" use || { _cct_fb_unlock; echo "❌ 상태 파일 쓰기 실패: $(_cct_px_state_file)" >&2; exit 1; }
    _cct_px_read
  fi
  marked=0
  while IFS= read -r rid; do
    [ -n "$rid" ] || continue
    f="$(_cct_fb_run_file "$rid")"
    [ "$(_cct_fb_run_get "$f" label)" != "$label" ] || [ -n "$(_cct_fb_run_get "$f" force)" ] || continue
    if _cct_fb_run_set "$f" "force=$label"; then
      marked=$((marked + 1))
      _cct_fb_debug "use mark $rid -> $label"
    fi
  done <<CCT_PX_RUNS
$(_cct_fb_live_runs)
CCT_PX_RUNS
  _cct_fb_unlock
  applied=""   # 빈 값 = 프록시 설정 없음(기다리지 않음)
  [ ! -f "$(_cct_px_config)" ] || { applied=0; _cct_px_wait_applied "$_cct_px_epoch" "$_cct_px_ver" || applied=$?; }
  if [ "$same" = 1 ]; then
    echo "이미 전역 계정이 '$label'입니다."
  else
    echo "✓ 전역 계정 → $label (v$_cct_px_ver). 프록시를 거치는 런타임은 다음 요청부터 이 계정을 씁니다."
  fi
  [ "$marked" = 0 ] || echo "✓ 프록시 밖 실행 중 세션 ${marked}개 → $label (다음 요청 한 번 뒤부터)"
  case "$applied" in
    ''|0) ;;
    1) echo "⚠️  프록시가 응답하지 않습니다. 프록시가 다시 시작하면 이 계정으로 동작합니다. 그사이 새 cct 실행은 직결로 이 계정을 씁니다." ;;
    3) echo "⚠️  다른 기기 ${_cct_px_hpend}대는 아직 적용 전입니다. 이 기기는 바뀌었습니다. cct proxy state 명령으로 확인하세요." ;;
    *) echo "⚠️  프록시가 아직 새 계정을 적용하지 않았습니다. 곧 바뀌지만 그전 요청은 이전 계정으로 갈 수 있습니다. cct proxy state 명령으로 확인하세요." ;;
  esac
  if [ -n "$applied" ] && [ "$applied" != 1 ] && [ -n "$_cct_px_hlabel" ] && [ "$_cct_px_hlabel" != "$label" ] && [ "${_cct_px_hver:-0}" -gt "$_cct_px_ver" ]; then
    echo "⚠️  그 뒤 다른 전환이 반영되어 현재 전역 계정은 '$_cct_px_hlabel'입니다."
  fi
  exit 0
)

# cct proxy use: cct use 와 같은 전환(전역 + 헬퍼 런 + sticky). 프록시 설정이 없어도 전역 상태는 쓴다.
# CCT_STICKY=0 이면 sticky 만 건너뛴다.
_cct_px_use() {  # $1 라벨
  local label="${1-}"
  if [ "${CCT_STICKY:-1}" = "0" ]; then
    _cct_px_switch "$label"
    return
  fi
  _cct_validate_label "$label" || return 2
  _cct_wallet_require_safe || return 1
  _cct_switch_all "$label"
}

_cct_px_status_json() {  # 로컬 프록시 /_cct/status 본문(없으면 빈 출력)
  local tmp code
  tmp="$(_cct_system mktemp "${TMPDIR:-/tmp}/cct-px.XXXXXX" 2>/dev/null)" || return 0
  code="$(_cct_system curl -s -m 2 -o "$tmp" -w '%{http_code}' "$(_cct_px_url)/_cct/status" 2>/dev/null)"
  [ "$code" != "200" ] || _cct_system head -c 65536 "$tmp" | _cct_system tr -d '\n'
  _cct_system rm -f -- "$tmp" 2>/dev/null
}

_cct_px_state() {
  local json=0 st installed=false up="down"
  case "${1-}" in --json) json=1 ;; "") ;; *) echo "사용법: cct proxy state [--json]" >&2; return 2 ;; esac
  [ ! -f "$(_cct_px_config)" ] || installed=true
  _cct_px_read || true
  st=""
  [ "$installed" = false ] || st="$(_cct_px_status_json)"
  [ -z "$st" ] || up="up"
  if [ "$json" = 1 ]; then
    builtin printf '{"installed":%s,"proxy":"%s","epoch":"%s","version":%s,"label":"%s","label_since":%s,"updated":%s,"reason":"%s","status":%s}\n' \
      "$installed" "$up" "$_cct_px_epoch" "$_cct_px_ver" "$_cct_px_label" "$_cct_px_since" "$_cct_px_updated" "$_cct_px_reason" "${st:-null}"
    return 0
  fi
  echo "설정: $(_cct_px_config) ($([ "$installed" = true ] && echo 있음 || echo 없음))"
  echo "프록시: $up ($(_cct_px_url))"
  if [ -n "$_cct_px_epoch" ]; then
    echo "전역 계정: ${_cct_px_label:-(없음)}  v$_cct_px_ver  사유 ${_cct_px_reason:--}"
  else
    echo "전역 계정: 상태 없음 (cct proxy use <라벨>)"
  fi
}

_cct_px_valid_device() {
  case "${1-}" in ''|*[!a-z0-9-]*) return 1 ;; esac
  [ "${#1}" -le 32 ]
}

_cct_px_pair() (
  dev="" master="" out=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --master) [ "$#" -ge 2 ] || exit 2; master="$2"; shift 2 ;;
      --out) [ "$#" -ge 2 ] || exit 2; out="$2"; shift 2 ;;
      -*) echo "사용법: cct proxy pair <기기> --master <URL> --out <파일>" >&2; exit 2 ;;
      *) [ -z "$dev" ] || exit 2; dev="$1"; shift ;;
    esac
  done
  if ! _cct_px_valid_device "$dev" || [ -z "$master" ] || [ -z "$out" ]; then
    echo "사용법: cct proxy pair <기기([a-z0-9-]{1,32})> --master <URL> --out <파일>" >&2; exit 2
  fi
  case "$master" in http://*|https://*) ;; *) echo "❌ --master 주소는 http:// 또는 https://로 시작해야 합니다." >&2; exit 2 ;; esac
  case "$master" in *[!A-Za-z0-9.:/_-]*) echo "❌ --master 형식 오류" >&2; exit 2 ;; esac
  if [ -e "$out" ] || [ -L "$out" ]; then echo "❌ 대상 경로가 이미 있습니다: $out" >&2; exit 1; fi
  key="$(_cct_px_rand_hex 32)"; ck="$(_cct_px_rand_hex 20)"
  [ "${#key}" -eq 64 ] && [ "${#ck}" -eq 40 ] || { echo "❌ 난수 생성 실패" >&2; exit 1; }
  if [ -x /usr/bin/shasum ]; then h="$(builtin printf '%s' "$key" | /usr/bin/shasum -a 256 | _cct_system awk '{print $1}')"
  else h="$(builtin printf '%s' "$key" | _cct_system sha256sum | _cct_system awk '{print $1}')"; fi
  _cct_fb_ensure_dir || exit 1
  _cct_fb_lock || { echo "❌ 폴백 잠금 실패" >&2; exit 1; }
  df="$(_cct_px_devices_file)"
  {
    [ ! -f "$df" ] || _cct_system awk -F '\t' -v d="$dev" '$1 "" != d ""' "$df" 2>/dev/null
    builtin printf '%s\t%s\t%s\n' "$dev" "$h" "$(_cct_fb_now)"
  } | _cct_fb_write "$df" || { _cct_fb_unlock; echo "❌ 기기 목록 쓰기 실패: $df" >&2; exit 1; }
  _cct_fb_unlock
  ( umask 077
    builtin printf '{\n  "port": 8781,\n  "master": "%s",\n  "device": "%s",\n  "device_key": "%s",\n  "client_key": "sk-ant-oat01-cctproxy-%s"\n}\n' \
      "$master" "$dev" "$key" "$ck" > "$out" ) || { echo "❌ 설정 파일 쓰기 실패: $out" >&2; exit 1; }
  key=""; ck=""
  echo "✓ 기기 '$dev' 등록 완료. 원격 설정 파일: $out (키는 이 파일에만 들어 있습니다. 대상 기기의 ~/.claude/cct-proxy.json 경로로 옮긴 뒤 이 파일은 삭제하세요.)"
)

_cct_px_unpair() (
  dev="${1-}"
  _cct_px_valid_device "$dev" || { echo "사용법: cct proxy unpair <기기>" >&2; exit 2; }
  df="$(_cct_px_devices_file)"
  if [ ! -f "$df" ] || ! _cct_system awk -F '\t' -v d="$dev" '$1 "" == d "" { f = 1 } END { exit !f }' "$df"; then
    echo "❌ 미등록 기기: $dev" >&2; exit 1
  fi
  _cct_fb_lock || exit 1
  _cct_system awk -F '\t' -v d="$dev" '$1 "" != d ""' "$df" | _cct_fb_write "$df" || { _cct_fb_unlock; exit 1; }
  _cct_fb_unlock
  echo "✓ 기기 '$dev' 키 폐기"
)

_cct_px_devices() {
  local df json=0
  [ "${1-}" != --json ] || json=1
  df="$(_cct_px_devices_file)"
  if [ "$json" = 1 ]; then
    builtin printf '['
    if [ -f "$df" ]; then
      _cct_system awk -F '\t' 'NF >= 3 && $1 ~ /^[a-z0-9-]+$/ && $3 ~ /^[0-9]+$/ { printf "%s{\"device\":\"%s\",\"created\":%s}", s, $1, $3; s = "," }' "$df"
    fi
    builtin printf ']\n'
    return 0
  fi
  [ -f "$df" ] || { echo "(등록된 기기 없음)"; return 0; }
  _cct_system awk -F '\t' 'NF >= 3 { print "  " $1 }' "$df"
}

_cct_px_cfg_set_wallet() {  # $1 설정 파일 $2 지갑 절대 경로 - 설정이 이미 있으면 wallet 만 이번 셸의 지갑으로 맞춘다
  local py
  py="$(command -v python3 2>/dev/null)"
  [ -n "$py" ] || { echo "❌ python3가 없습니다. $1 파일의 wallet 값을 $2 경로로 직접 수정하세요." >&2; return 1; }
  ( umask 077; "$py" -I -c '
import json, os, sys
p, w = sys.argv[1], sys.argv[2]
with open(p, encoding="utf-8") as f:
    c = json.load(f)
if not isinstance(c, dict):
    sys.exit("설정 파일이 JSON 객체 형식이 아닙니다.")
if c.get("wallet") == w:
    sys.exit(0)
c["wallet"] = w
t = p + ".tmp"
with open(t, "w", encoding="utf-8") as f:
    json.dump(c, f, indent=2, ensure_ascii=False)
    f.write("\n")
os.chmod(t, 0o600)
os.replace(t, p)
print("✓ 설정 wallet 갱신:", w)
' "$1" "$2" ) || { echo "❌ 설정 wallet 갱신 실패: $1" >&2; return 1; }
}

_cct_px_install() {
  local uv cfg py dev plist unit lc sc os
  py="$HOME/.claude/cct-proxy.py"
  [ -f "$py" ] || { echo "❌ $py 파일이 없습니다. 먼저 실행하세요: bash install.sh" >&2; return 1; }
  uv="${CCT_PROXY_UV:-$(command -v uv 2>/dev/null)}"
  case "$uv" in /*) ;; *) echo "❌ uv를 찾지 못했습니다. 절대 경로가 필요합니다." >&2; return 1 ;; esac
  cfg="$(_cct_px_config)"
  if [ ! -f "$cfg" ]; then
    dev="$(_cct_system hostname 2>/dev/null | _cct_system tr 'A-Z' 'a-z' | _cct_system sed 's/\..*//; s/[^a-z0-9-]/-/g' | _cct_system cut -c1-32)"
    ( umask 077
      builtin printf '{\n  "port": 8781,\n  "master": "local",\n  "master_port": 8782,\n  "device": "%s",\n  "wallet": "%s"\n}\n' \
        "${dev:-mac}" "$(_cct_fb_abs "$CCT_ENV_FILE")" > "$cfg" ) || { echo "❌ 설정 파일 쓰기 실패: $cfg" >&2; return 1; }
    echo "✓ 마스터 설정 생성: $cfg"
  else
    _cct_px_cfg_set_wallet "$cfg" "$(_cct_fb_abs "$CCT_ENV_FILE")" || return 1
  fi
  os="$(_cct_system uname -s 2>/dev/null)"
  case "$os" in
    Darwin)
      plist="${CCT_PROXY_PLIST:-$HOME/Library/LaunchAgents/com.cct.proxy.plist}"
      lc="${CCT_PROXY_LAUNCHCTL:-/bin/launchctl}"
      _cct_system mkdir -p "${plist%/*}" "$HOME/Library/Logs" 2>/dev/null
      builtin printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
        '<plist version="1.0"><dict>' \
        '  <key>Label</key><string>com.cct.proxy</string>' \
        '  <key>ProgramArguments</key><array>' \
        "    <string>$uv</string><string>run</string><string>--script</string><string>$py</string><string>serve</string>" \
        "    <string>--config</string><string>$cfg</string>" \
        '  </array>' \
        "  <key>EnvironmentVariables</key><dict><key>HOME</key><string>$HOME</string><key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin</string></dict>" \
        '  <key>RunAtLoad</key><true/>' \
        '  <key>KeepAlive</key><true/>' \
        '  <key>ThrottleInterval</key><integer>1</integer>' \
        "  <key>StandardOutPath</key><string>$HOME/Library/Logs/cct-proxy.log</string>" \
        "  <key>StandardErrorPath</key><string>$HOME/Library/Logs/cct-proxy.log</string>" \
        '</dict></plist>' > "$plist" || { echo "❌ plist 쓰기 실패: $plist" >&2; return 1; }
      "$lc" bootout "gui/$(_cct_system id -u)/com.cct.proxy" >/dev/null 2>&1 || true
      "$lc" bootstrap "gui/$(_cct_system id -u)" "$plist" || { echo "❌ launchctl bootstrap 실패" >&2; return 1; }
      echo "✓ launchd 등록: $plist"
      ;;
    Linux)
      unit="${CCT_PROXY_UNIT:-$HOME/.config/systemd/user/cct-proxy.service}"
      sc="${CCT_PROXY_SYSTEMCTL:-systemctl}"
      _cct_system mkdir -p "${unit%/*}" 2>/dev/null
      builtin printf '%s\n' '[Unit]' 'Description=cct local proxy' '' '[Service]' \
        "ExecStart=$uv run --script $py serve --config $cfg" 'Restart=always' 'RestartSec=1' '' \
        '[Install]' 'WantedBy=default.target' > "$unit" || { echo "❌ unit 쓰기 실패: $unit" >&2; return 1; }
      if ! "$sc" --user daemon-reload || ! "$sc" --user enable --now cct-proxy.service; then
        echo "❌ systemctl 실패" >&2; return 1
      fi
      echo "✓ systemd user 등록: $unit"
      ;;
    *) echo "❌ 지원하지 않는 OS입니다: $os. Windows에서는 cct-proxy.py install-task 명령을 사용하세요." >&2; return 1 ;;
  esac
  echo "다른 기기에서 쓰려면(맥 마스터): tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782  (되돌리기: tailscale serve --tcp=8782 off)"
}

_cct_px_uninstall() {
  local cfg plist unit lc sc
  case "$(_cct_system uname -s 2>/dev/null)" in
    Darwin)
      plist="${CCT_PROXY_PLIST:-$HOME/Library/LaunchAgents/com.cct.proxy.plist}"
      lc="${CCT_PROXY_LAUNCHCTL:-/bin/launchctl}"
      "$lc" bootout "gui/$(_cct_system id -u)/com.cct.proxy" >/dev/null 2>&1 || true
      _cct_system rm -f -- "$plist"
      ;;
    Linux)
      unit="${CCT_PROXY_UNIT:-$HOME/.config/systemd/user/cct-proxy.service}"
      sc="${CCT_PROXY_SYSTEMCTL:-systemctl}"
      "$sc" --user disable --now cct-proxy.service >/dev/null 2>&1 || true
      _cct_system rm -f -- "$unit"
      ;;
  esac
  cfg="$(_cct_px_config)"
  if [ -f "$cfg" ]; then _cct_system mv -f -- "$cfg" "$cfg.bak" && echo "기존 설정은 $cfg.bak 파일로 남겼습니다."; fi
  _cct_px_unset_env
  echo "✓ 프록시 해제 완료. 새 셸부터 cct는 직결(헬퍼 폴백)로 동작합니다. 테일넷에 노출했다면 다음 명령으로 끄세요: tailscale serve --tcp=8782 off"
}

_cct_proxy() {
  local sub="${1-}"
  [ "$#" -eq 0 ] || shift
  case "$sub" in
    use) [ "$#" -eq 1 ] || { echo "사용법: cct proxy use <라벨>" >&2; return 2; }; _cct_px_use "$1" ;;
    state|"") _cct_px_state "$@" ;;
    pair) _cct_px_pair "$@" ;;
    unpair) [ "$#" -eq 1 ] || { echo "사용법: cct proxy unpair <기기>" >&2; return 2; }; _cct_px_unpair "$1" ;;
    devices) _cct_px_devices "$@" ;;
    install) [ "$#" -eq 0 ] || { echo "사용법: cct proxy install" >&2; return 2; }; _cct_px_install ;;
    uninstall) [ "$#" -eq 0 ] || { echo "사용법: cct proxy uninstall" >&2; return 2; }; _cct_px_uninstall ;;
    restart) [ "$#" -eq 0 ] || { echo "사용법: cct proxy restart" >&2; return 2; }; _cct_px_restart ;;
    history) [ "$#" -le 1 ] || { echo "사용법: cct proxy history [줄 수]" >&2; return 2; }; _cct_px_history "$@" ;;
    *) echo "사용법: cct proxy [state [--json] | use <라벨> | pair <기기> --master <URL> --out <파일> | unpair <기기> | devices [--json] | history [줄 수] | install | restart | uninstall]" >&2; return 2 ;;
  esac
}

_cct_launch_label() {
  local label="$1" key tok cb
  shift
  _cct_wallet_require_safe || return 1
  cb="$(_cct_claude_binary)"
  [ -n "$cb" ] || {
    echo "❌ PATH에 claude가 없습니다." >&2
    return 1
  }
  local command_args=("$cb")
  [ "${CCT_SKIP_PERMS:-1}" = "0" ] || command_args+=(--dangerously-skip-permissions)
  local _extra=()
  case "${CCT_CLAUDE_FLAGS:-}" in
  *[![:space:]]*)
    if [ -n "${ZSH_VERSION:-}" ]; then
      read -rA _extra <<< "$CCT_CLAUDE_FLAGS"
    else
      read -ra _extra <<< "$CCT_CLAUDE_FLAGS"
    fi
    ;;
  esac

  # 폴백 준비: 헬퍼를 --settings 로만 붙이고(사용자 --settings 와 하나로 합침) 런 상태를 만든다.
  # 헬퍼가 없거나 준비가 실패하면 경고 한 줄 뒤 예전 방식(환경변수 토큰, 폴백 없음)으로 켠다.
  local fb=0 fbs fbw="" fbjson="" rc_set user_set="" has_set=0 skip=0 a prev="" resume_id="" rl alt rid="" ttl
  local extra_kept=() extra_post=() args_kept=() run_env=() dd=0 restored=0 px=0 pxurl="" pxlabel=""
  fbs="${CCT_FALLBACK_SCRIPT:-$HOME/.claude/cct-fallback.sh}"
  # 로컬 프록시가 살아 있으면 계정은 프록시(마스터의 전역 계정)가 정한다: 헬퍼·런 파일을 붙이지 않는다.
  # 응답이 없으면 아래 예전 경로(헬퍼 + 런별 폴백)가 비상구다.
  if [ -x /usr/bin/env ] && _cct_px_ready; then
    px=1
    pxurl="$(_cct_px_env_url)"
    pxlabel="$_cct_px_hlabel"
  # 헬퍼는 CCT_FALLBACK_CCT_SH(아래 run_env)로 지금 source 된 cct.sh 를 읽는다. 그 파일이 없으면 폴백을 켜지 않는다.
  elif [ -f "$fbs" ] && [ -x "$fbs" ] && [ -x /usr/bin/env ] && [ -f "${_CCT_SCRIPT_FILE:-}" ] &&
    fbw="$(_cct_fb_cmd_word "$(_cct_fb_abs "$fbs")")"; then
    fb=1
  else
    echo "⚠️  폴백 헬퍼를 쓸 수 없습니다($fbs). 폴백 없이 실행합니다." >&2
  fi
  # `--` 뒤 인자는 claude 의 위치 인자라 해석하지 않고(--settings·--resume 도) 그대로 넘긴다.
  for a in ${_extra[@]+"${_extra[@]}"} ${1+"$@"}; do
    [ "$a" != "--" ] || break
    case "$prev" in --resume|-r) case "$a" in -*) ;; *) resume_id="$a" ;; esac ;; esac
    case "$a" in --resume=*) resume_id="${a#--resume=}" ;; esac
    prev="$a"
  done
  for a in ${_extra[@]+"${_extra[@]}"}; do
    if [ "$dd" = 1 ]; then extra_post+=("$a"); continue; fi
    if [ "$a" = "--" ]; then [ "$skip" = 0 ] || fb=0; skip=0; dd=1; extra_post+=("$a"); continue; fi
    if [ "$skip" = 1 ]; then user_set="$a"; has_set=1; skip=0; continue; fi
    case "$a" in
      --settings) skip=1; continue ;;
      --settings=*) user_set="${a#--settings=}"; has_set=1; continue ;;
    esac
    extra_kept+=("$a")
  done
  if [ "$skip" = 1 ]; then fb=0; skip=0; fi
  for a in ${1+"$@"}; do
    if [ "$dd" = 1 ]; then args_kept+=("$a"); continue; fi
    if [ "$a" = "--" ]; then [ "$skip" = 0 ] || fb=0; skip=0; dd=1; args_kept+=("$a"); continue; fi
    if [ "$skip" = 1 ]; then user_set="$a"; has_set=1; skip=0; continue; fi
    case "$a" in
      --settings) skip=1; continue ;;
      --settings=*) user_set="${a#--settings=}"; has_set=1; continue ;;
    esac
    args_kept+=("$a")
  done
  [ "$skip" = 0 ] || fb=0
  if [ "$fb" = 1 ]; then
    if fbjson="$(_cct_fb_settings_json "$fbw" "$user_set" "$has_set")"; then
      :
    else
      rc_set=$?
      fb=0
      if [ "$rc_set" -eq 3 ]; then
        echo "⚠️  사용자 --settings 값에 apiKeyHelper가 있어 그대로 따릅니다. 폴백 없이 실행합니다." >&2
      else
        echo "⚠️  사용자 --settings 내용을 읽지 못해 합칠 수 없습니다. 폴백 없이 실행합니다." >&2
      fi
    fi
  fi
  if [ "$fb" = 1 ]; then
    if [ "${_CCT_LABEL_EXPLICIT:-0}" != "1" ] && [ -n "$resume_id" ]; then
      rl="$(_cct_fb_resume_label "$resume_id")"
      if [ -n "$rl" ] && [ "$rl" != "$label" ]; then
        echo "↺ 세션 ${resume_id}에서 마지막으로 쓴 '$rl' 계정으로 시작합니다. 활성 계정은 그대로 둡니다." >&2
        label="$rl"
        restored=1
      fi
    fi
    if _cct_fb_is_blocked "$label"; then
      if alt="$(_cct_fb_pick_next "$label")" && [ -n "$alt" ]; then
        echo "⚠️  '$label' 계정이 막혀 있습니다 → 폴백 '$alt' 계정으로 시작합니다." >&2
        label="$alt"
      else
        echo "⚠️  '$label' 계정이 막혀 있지만 쓸 다른 계정이 없습니다. 그대로 시작합니다." >&2
      fi
    fi
  fi

  key="$(_cct_key "$label")"; tok="$(_cct_envtok "$key")"
  if [ -z "$tok" ]; then
    { echo "❌ '$label' 토큰 없음 (키 $key). 등록된 계정:"; _cct_list; echo "→ 등록: cct add $label"; } >&2
    return 1
  fi
  if [ "$fb" = 1 ]; then
    # 설정 JSON 은 argv 에 싣지 않고(사용자 설정의 env 등 비밀이 ps 에 보이지 않게) 런 상태 디렉터리의
    # 0600 파일로 넘긴다. 런 파일이 정리될 때 함께 지운다.
    if ! rid="$(_cct_fb_new_run_id)" || ! _cct_fb_launch_prepare "$label" "$rid" ||
      ! builtin printf '%s\n' "$fbjson" | _cct_fb_write "$(_cct_fb_run_file "$rid").settings.json"; then
      echo "⚠️  폴백 상태를 만들지 못했습니다($(_cct_fb_dir)). 폴백 없이 실행합니다." >&2
      fb=0
    fi
  fi
  if [ "$fb" = 1 ]; then
    # TTL 0: 요청마다 헬퍼를 뒤에서 다시 부른다. 1000 이면 429 를 낸 요청이 직전 헬퍼 호출 1초 안일 때
    # 헬퍼가 안 불려 첫 재시도가 옛 토큰으로 갔다(2026-11-27 실측).
    ttl="${CLAUDE_CODE_API_KEY_HELPER_TTL_MS:-0}"
    case "$ttl" in
      ''|*[!0-9]*) ;;
      *) [ "$ttl" -le 0 ] || echo "⚠️  CLAUDE_CODE_API_KEY_HELPER_TTL_MS=$ttl(>0) 설정에서는 429 뒤 재시도가 이전 계정으로 갈 수 있습니다." >&2 ;;
    esac
    command_args+=(${extra_kept[@]+"${extra_kept[@]}"} --settings "$(_cct_fb_abs "$(_cct_fb_run_file "$rid").settings.json")"
      ${extra_post[@]+"${extra_post[@]}"})
    set -- ${args_kept[@]+"${args_kept[@]}"}
    # 런 ID·지갑 경로·TTL 은 claude 프로세스에만 준다(사용자 셸에 export 하지 않는다).
    run_env=(/usr/bin/env "CCT_RUN_ID=$rid" "CCT_ENV_FILE=$(_cct_fb_abs "$CCT_ENV_FILE")"
      "CCT_ACTIVE_FILE=$(_cct_fb_abs "$(_cct_active_file)")" "CLAUDE_CODE_API_KEY_HELPER_TTL_MS=$ttl"
      "CCT_FALLBACK_CCT_SH=$_CCT_SCRIPT_FILE")
  else
    command_args+=(${_extra[@]+"${_extra[@]}"})
  fi
  if [ "$px" = 1 ]; then
    case "$user_set" in *apiKeyHelper*) echo "⚠️  사용자 --settings 값의 apiKeyHelper를 그대로 넘깁니다. 그 키가 지갑 토큰이 아니면 프록시가 거부합니다(401)." >&2 ;; esac
    if [ -n "$user_set" ] && [ -f "$user_set" ] && _cct_system grep -q apiKeyHelper "$user_set" 2>/dev/null; then
      echo "⚠️  사용자 --settings 값의 apiKeyHelper를 그대로 넘깁니다. 그 키가 지갑 토큰이 아니면 프록시가 거부합니다(401)." >&2
    fi
    run_env=(/usr/bin/env "ANTHROPIC_BASE_URL=$pxurl" "CCT_PROXY_URL=$pxurl")
  elif [ -n "${CCT_PROXY_URL:-}" ] && [ "${ANTHROPIC_BASE_URL:-}" = "$CCT_PROXY_URL" ]; then
    # 비상구: 셸에 남은 cct 의 프록시 URL(죽은 프록시)로 가지 않게 claude 프로세스 env 에서 뺀다.
    if [ "${#run_env[@]}" -gt 0 ]; then
      run_env=(/usr/bin/env -u ANTHROPIC_BASE_URL -u CCT_PROXY_URL "${run_env[@]:1}")
    else
      run_env=(/usr/bin/env -u ANTHROPIC_BASE_URL -u CCT_PROXY_URL)
    fi
  fi
  _cct_ensure_onboarded
  if [ "$px" = 1 ]; then
    echo "▶ 프록시 경유 실행 (전역 계정: ${pxlabel:-?})"
    if [ "${_CCT_LABEL_EXPLICIT:-0}" = "1" ] && [ -n "$pxlabel" ] && [ "$pxlabel" != "$label" ]; then
      echo "⚠️  이 실행은 전역 계정을 씁니다. 바꾸려면 실행하세요: cct use $label" >&2
    fi
  else
    echo "▶ $label 계정으로 실행"
  fi
  # --resume 복원은 이 실행에만 적용한다: sticky 활성 파일과 셸 env 는 사용자가 정한 그대로 둔다.
  if [ "${CCT_STICKY:-1}" = "0" ] || [ "$restored" = 1 ]; then
    if [ "${CCT_DISABLE_WEB_FEATURES:-1}" = "0" ]; then
      (
        unset CLAUDE_CODE_DISABLE_ADVISOR_TOOL CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND
        CCT_LABEL="$label" CLAUDE_CODE_OAUTH_TOKEN="$tok" ANTHROPIC_OAUTH_TOKEN="$tok" ${run_env[@]+"${run_env[@]}"} "${command_args[@]}" ${1+"$@"}
      )
    else
      # env-prefix 로는 unset 이 안 되므로 opt-out 분기와 같은 서브셸 idiom 으로 재구성:
      # 상속된 NONESSENTIAL 을 unset(자식 자동업데이트 차단 누수 방지)하고 NEW+ADVISOR/REFRESH 를
      # export 한 뒤 기존과 동일하게 claude 를 호출한다. 셸/디스크는 그대로(서브셸 국한).
      (
        unset CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC DISABLE_TELEMETRY
        export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 DISABLE_ERROR_REPORTING=1 DISABLE_BUG_COMMAND=1 DISABLE_FEEDBACK_COMMAND=1 CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1
        CCT_LABEL="$label" CLAUDE_CODE_OAUTH_TOKEN="$tok" ANTHROPIC_OAUTH_TOKEN="$tok" ${run_env[@]+"${run_env[@]}"} "${command_args[@]}" ${1+"$@"}
      )
    fi
  else
    _cct_active_change_locked write "$label" "$tok" || {
      echo "❌ 활성 계정 저장 실패: $(_cct_active_file)" >&2
      return 1
    }
    _cct_apply_env "$tok" "$label"
    _cct_gjc_guard
    ${run_env[@]+"${run_env[@]}"} "${command_args[@]}" ${1+"$@"}
  fi
}

cct() {
  local label="" _CCT_LABEL_EXPLICIT=0   # 라벨을 사용자가 직접 줬는지(--resume 복원은 직접 주지 않았을 때만)
  case "${1-}" in
    help)     shift; [ "$#" -eq 0 ] || { echo "사용법: cct help" >&2; return 2; }; _cct_help; return ;;
    ls|list)  shift; [ "$#" -eq 0 ] || { echo "사용법: cct list" >&2; return 2; }; _cct_list; return ;;
    add)      shift; _cct_add "$@"; return ;;
    run)      shift
              [ -n "${1-}" ] || { echo "사용법: cct run <라벨> [claude 인자...]" >&2; return 2; }
              label="$1"; shift; _CCT_LABEL_EXPLICIT=1
              _cct_validate_label "$label" || return 2
              _cct_launch_label "$label" "$@"; return ;;
    rm)       shift; _cct_rm "$@"; return ;;
    rename)   shift; _cct_rename "$@"; return ;;
    status)   shift; _cct_status "$@"; return ;;
    doctor)   shift; _cct_doctor "$@"; return ;;
    check)    shift; _cct_check "$@"; return ;;
    fp|who)   shift; _cct_fp "$@"; return ;;
    usage)    shift; _cct_usage "$@"; return ;;
    label-of) shift; _cct_label_of "$@"; return ;;
    svc-use)  shift; _cct_svc_use "$@"; return ;;
    svc-ls)   shift; _cct_svc_ls "$@"; return ;;
    svc-fallback) shift; _cct_svc_fallback "$@"; return ;;
    svc-429)  shift; _cct_svc_429 "$@"; return ;;
    use)      shift; _cct_use "$@"; return ;;
    fallback) shift; _cct_fallback "$@"; return ;;
    proxy)    shift; _cct_proxy "$@"; return ;;
    off)      shift; [ "$#" -eq 0 ] || { echo "사용법: cct off" >&2; return 2; }; _cct_off; return ;;
    active)   shift; [ "$#" -eq 0 ] || { echo "사용법: cct active" >&2; return 2; }; _cct_active_show; return ;;
    refresh)  shift; [ "$#" -eq 0 ] || { echo "사용법: cct refresh" >&2; return 2; }; _cct_refresh; return ;;
    ""|-*)    # 라벨 없는 실행: sticky 활성 프로필 → 없으면 기본 라벨(CCT_DEFAULT_LABEL, 기본 main).
              # 키체인 폴백 금지. 남은 인자($@)는 그대로 claude 플래그로 전달(shift 안 함).
              [ "${CCT_STICKY:-1}" = "0" ] || label="$(_cct_active_label)"
              [ -n "$label" ] || label="${CCT_DEFAULT_LABEL:-main}"
              _cct_validate_label "$label" || { echo "❌ '$label' 라벨이 올바르지 않습니다. CCT_DEFAULT_LABEL과 활성 계정을 확인하세요." >&2; return 2; } ;;
    *)        label="$1"; shift; _CCT_LABEL_EXPLICIT=1
              _cct_reserved_label "$label" && { echo "❌ 예약어(서브커맨드)는 라벨로 쓸 수 없습니다 ('$label')." >&2; return 2; }
              _cct_validate_label "$label" || return 2 ;;
  esac
  _cct_launch_label "$label" "$@"
}

# ── 새 셸 시작 시 활성 프로필 자동 로드 (sticky) ──────────────────────
# 저장된 활성 라벨의 토큰을 현재 셸에 export → 그냥 `claude` 도 마지막 선택 계정 유지.
# CCT_STICKY=0 이면 건너뜀. 토큰을 못 찾으면 조용히 통과(키체인 폴백).
if [ "${CCT_STICKY:-1}" != "0" ]; then
  _cct_boot_label="$(_cct_active_label)"
  if [ -n "$_cct_boot_label" ]; then
    _cct_boot_tok="$(_cct_envtok "$(_cct_key "$_cct_boot_label")")"
    [ -n "$_cct_boot_tok" ] && _cct_apply_env "$_cct_boot_tok" "$_cct_boot_label"
    unset _cct_boot_tok
  fi
  unset _cct_boot_label
fi
