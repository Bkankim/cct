#!/usr/bin/env bash
# cct behavioral test suite — no network, no bats dependency.
# Usage:  bash tests/cct_test.sh           # run all
#         bash tests/cct_test.sh install   # only install.sh e2e
#         bash tests/cct_test.sh cct        # only cct.sh behavior
# Each test runs in an isolated mktemp HOME with a fake `claude` shim on PATH.
set -u

export CCT_GJC_WARN=0   # 호스트의 gjc 상태가 테스트 출력에 새지 않게 기본 차단 (전용 블록에서만 켬)

REPO="$(cd "$(dirname "$0")/.." && pwd)"
unset ORCA_AGENT_SESSION_ID CLAUDE_CODE_SESSION_ID CCT_SWITCH_BY   # 시험을 돌리는 세션의 출처가 기록 시험에 새지 않게
# 실행 시험이 실제 HOME 의 설치본 유무에 흔들리지 않게 폴백 헬퍼는 리포 사본으로 고정한다.
export CCT_FALLBACK_SCRIPT="$REPO/cct-fallback.sh"
# 실제 HOME 의 프록시 설정(맥 마스터)과 떠 있는 실프록시가 실행·전환 시험에 끼지 않게, 따로 정하지 않은
# 시험은 없는 경로를 본다(프록시 시험은 px_env 로 자기 설정을 준다).
export CCT_PROXY_CONFIG="/nonexistent/cct-test-proxy.json"
# cct 가 claude 앞에 붙이는 인자(--settings 와 헬퍼 JSON). 정확한 인자 목록 기대값에 쓴다.
# 설정 JSON 은 argv 가 아니라 런 상태 디렉터리의 0600 파일 경로로 넘긴다(경로의 런 ID 는 매번 달라 <SETTINGS> 로 바꿔 비교).
FB_SETTINGS_ARG="--settings <SETTINGS>"
fb_norm(){ sed -E 's#--settings [^ ]*/runs/[0-9a-f]{16}\.settings\.json#--settings <SETTINGS>#g'; }
PASS=0; FAIL=0
chk(){ # name expected actual
  if [ "$2" = "$3" ]; then printf '  PASS %s\n' "$1"; PASS=$((PASS+1))
  else printf '  FAIL %s : expected[%s] got[%s]\n' "$1" "$2" "$3"; FAIL=$((FAIL+1)); fi
}
chk_has(){ # name needle haystack
  case "$3" in *"$2"*) printf '  PASS %s\n' "$1"; PASS=$((PASS+1));; *) printf '  FAIL %s : [%s] not in output\n' "$1" "$2"; FAIL=$((FAIL+1));; esac
}
chk_not_has(){
  case "$3" in *"$2"*) printf '  FAIL %s : forbidden text was present\n' "$1"; FAIL=$((FAIL+1));; *) printf '  PASS %s\n' "$1"; PASS=$((PASS+1));; esac
}

# Fake claude shim: prints received args+token to stderr; exits 1 if the token
# contains BAD, else 0.
mk_shim(){ # $1 = bin dir
  mkdir -p "$1"
  cat > "$1/claude" <<'SHIM'
#!/usr/bin/env bash
[ -z "${CCT_SHIM_LOG:-}" ] || printf '%s\n' "$*" >> "$CCT_SHIM_LOG"
if [ "$#" -eq 1 ] && [ "$1" = "--version" ]; then
  if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] ||
    [ -n "${CLAUDE_CODE_DISABLE_ADVISOR_TOOL:-}" ] ||
    [ -n "${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-}" ] ||
    [ -n "${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH:-}" ] ||
    [ -n "${DISABLE_TELEMETRY:-}" ] ||
    [ -n "${DISABLE_ERROR_REPORTING:-}" ] ||
    [ -n "${DISABLE_BUG_COMMAND:-}" ] ||
    [ -n "${DISABLE_FEEDBACK_COMMAND:-}" ]; then
    printf '%s\n' "VERSION_ENV_LEAK"
  else
    printf '%s\n' "Claude Code fixture 1.2.3"
  fi
  exit 0
fi
echo "CLAUDE args=[$*] argc=[$#] tok=[${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}]" >&2
echo "CLAUDE label=[${CCT_LABEL:-<unset>}]" >&2
echo "CLAUDE web=[${CLAUDE_CODE_DISABLE_ADVISOR_TOOL:-<unset>},${DISABLE_TELEMETRY:-<unset>},${DISABLE_ERROR_REPORTING:-<unset>},${DISABLE_BUG_COMMAND:-<unset>},${DISABLE_FEEDBACK_COMMAND:-<unset>},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH:-<unset>},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-<unset>}]" >&2
case "${CLAUDE_CODE_OAUTH_TOKEN:-}" in *BAD*) exit 1 ;; esac
exit 0
SHIM
  chmod +x "$1/claude"
}

# feed a token (and optional confirm answer) to `cct add`
add_tok(){ # label token [confirm]
  if [ "$#" -ge 3 ]; then printf '%s\n%s\n' "$2" "$3" | cct add "$1"
  else printf '%s\n' "$2" | cct add "$1"; fi
}

add_tok_internal(){
  if [ "$#" -ge 3 ]; then printf '%s\n%s\n' "$2" "$3" | _cct_add_internal "$1"
  else printf '%s\n' "$2" | _cct_add_internal "$1"; fi
}

wallet_mode(){
  stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"
}

wallet_sha(){
  if command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | awk '{print $1}'
  else sha256sum "$1" | awk '{print $1}'; fi
}

count_exact(){
  [ -f "$1" ] || {
    printf '0\n'
    return
  }
  awk -v pattern="$2" '$0 == pattern { count++ } END { print count + 0 }' "$1" 2>/dev/null
}

chk_ignore_patterns(){
  local prefix="$1" file="$2" pattern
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
    chk "$prefix: $pattern once" "1" "$(count_exact "$file" "$pattern")"
  done
}

wallet_inode(){
  stat -c '%i' "$1" 2>/dev/null || stat -f '%i' "$1"
}

write_account_fixture(){
  local file="$1"
  shift
  printf '%s\n' "$@" > "$file"
  chmod 600 "$file"
}

# -------------------------------------------------------------------------
# 계정별 사용량 귀속: cct 가 띄운 claude(와 그 훅)는 CCT_LABEL 로 자기 계정을 안다.
test_label_env(){
  echo "== CCT_LABEL 전달 =="
  set +u
  local sb
  sb="$(mktemp -d)"; mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active"
  unset CCT_STICKY CLAUDE_CODE_OAUTH_TOKEN CCT_LABEL
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  add_tok good "sk-good" >/dev/null 2>&1
  add_tok other "sk-other" >/dev/null 2>&1

  echo "-- 비-sticky 실행: 자식 claude 만 라벨을 받고 셸에는 남지 않는다"
  chk_has "CCT_STICKY=0 run 자식이 라벨 수신" "label=[good]" "$(CCT_STICKY=0 cct run good 2>&1)"
  chk "CCT_STICKY=0 run 후 셸에 라벨 없음" "" "${CCT_LABEL:-}"

  echo "-- sticky: cct <라벨>·cct use 는 셸에 라벨을 남겨 그냥 claude 도 귀속된다"
  cct good >/dev/null 2>&1
  chk "sticky 실행 후 셸 라벨 == good" "good" "${CCT_LABEL:-}"
  chk_has "sticky 이후 그냥 claude 가 라벨 상속" "label=[good]" "$(claude 2>&1)"
  cct use other >/dev/null 2>&1
  chk "use 전환 후 셸 라벨 == other" "other" "${CCT_LABEL:-}"
  cct off >/dev/null 2>&1
  chk "off 후 셸 라벨 해제" "" "${CCT_LABEL:-}"

  echo "-- 새 셸 자동 로드·refresh·rm 도 라벨을 토큰과 함께 맞춘다"
  cct use good >/dev/null 2>&1
  chk_has "새 셸 자동 로드가 라벨 export" "label=[good]" \
    "$(env -u CCT_LABEL PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" bash -c ". '$REPO/cct.sh'; claude" 2>&1)"
  rm -f "$sb/active"
  cct refresh >/dev/null 2>&1
  chk "활성 없음 refresh 가 라벨 해제" "" "${CCT_LABEL:-}"
  cct use other >/dev/null 2>&1
  cct rm other --force >/dev/null 2>&1   # 파이프는 서브셸이라 셸 env 검증이 안 됨
  chk "활성 계정 rm 이 라벨 해제" "" "${CCT_LABEL:-}"
  rm -rf "$sb"
}

# cct label-of: stdin 토큰 -> 지갑 라벨(오프라인). 토큰은 출력에 나오면 안 된다.
test_label_of(){
  echo "== cct label-of =="
  local sb sh out rc
  sb="$(mktemp -d)"; mkdir -p "$sb/home"
  # 따옴표·CRLF 값, 같은 토큰을 두 라벨이 쓰는 경우(이름순 첫 라벨 alpha 가 이긴다)
  printf 'CCT_TOKEN_ZED="tok-lo-dup-1"\r\nCCT_TOKEN_BETA='"'"'tok-lo-beta-2'"'"'\nCCT_TOKEN_ALPHA=tok-lo-dup-1\n' > "$sb/tokens.env"
  chmod 600 "$sb/tokens.env"
  ln -s "$sb/tokens.env" "$sb/link.env"
  : > "$sb/empty.env"; chmod 600 "$sb/empty.env"
  lo(){ # $1 셸 $2 지갑 $3 stdin [$4 인자]  -> "rc|stdout+stderr"
    local o r
    # shellcheck disable=SC2016  # $1 은 안쪽 셸이 푼다
    o="$(printf '%s' "$3" | env -i HOME="$sb/home" PATH="/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$2" \
      "$1" -f -c '. "$1"; shift; cct label-of "$@"' lo "$REPO/cct.sh" ${4:+"$4"} 2>&1)"; r=$?
    printf '%s|%s' "$r" "$o"
  }
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || { echo "  ($sh 없음 - 건너뜀)"; continue; }
    out="$(lo "$sh" "$sb/tokens.env" $'tok-lo-dup-1\n')"
    chk "[$sh] 같은 토큰 두 라벨이면 이름순 첫 라벨" "0|alpha" "$out"
    out="$(lo "$sh" "$sb/tokens.env" $'  tok-lo-beta-2 \r\n')"
    chk "[$sh] 따옴표 값·앞뒤 공백·CR 정리 뒤 일치" "0|beta" "$out"
    out="$(lo "$sh" "$sb/tokens.env" $'tok-lo-nope-3\n')"
    chk "[$sh] 불일치 rc=1 출력 없음" "1|" "$out"
    out="$(lo "$sh" "$sb/missing.env" $'tok-lo-dup-1\n')"
    chk "[$sh] 지갑 없음 rc=1" "1|" "$out"
    out="$(lo "$sh" "$sb/empty.env" $'tok-lo-dup-1\n')"
    chk "[$sh] 빈 지갑 rc=1" "1|" "$out"
    out="$(lo "$sh" "$sb/link.env" $'tok-lo-dup-1\n')"
    chk_has "[$sh] 심링크 지갑 rc=3" "3|" "${out:0:2}"
    chk_not_has "[$sh] 심링크 지갑 출력에 토큰 없음" "tok-lo-" "$out"
    out="$(lo "$sh" "$sb/tokens.env" '')"
    chk "[$sh] 빈 stdin rc=2 사용법" "2|사용법: cct label-of < 토큰" "$out"
    out="$(lo "$sh" "$sb/tokens.env" $'tok-lo-dup-1\n' extra)"
    chk "[$sh] 인자 있음 rc=2 사용법" "2|사용법: cct label-of < 토큰" "$out"
  done
  unset -f lo
  rm -rf "$sb"
}

# 서비스 계정 지정: cct svc-use / svc-ls 가 <서비스>/auth/token 과 assign.jsonl 을 다룬다.
test_svc(){
  echo "== cct svc-use / svc-ls =="
  local sb sh out svc
  sb="$(mktemp -d)"; mkdir -p "$sb/home"
  printf 'CCT_TOKEN_ALPHA=tok-svc-alpha-1\nCCT_TOKEN_BETA="tok-svc-beta-2"\n' > "$sb/tokens.env"
  chmod 600 "$sb/tokens.env"
  sv(){ # $1 셸, 나머지 = cct 인자  -> "rc|stdout+stderr"
    local s="$1" o r; shift
    # shellcheck disable=SC2016  # $1 은 안쪽 셸이 푼다
    o="$(env -i HOME="$sb/home" PATH="/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$sb/tokens.env" \
      CCT_SERVICES_DIR="$sb/svc" "$s" -f -c '. "$1"; shift; cct "$@"' sv "$REPO/cct.sh" "$@" 2>&1)"; r=$?
    printf '%s|%s' "$r" "$o"
  }
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || { echo "  ($sh 없음 - 건너뜀)"; continue; }
    rm -rf "$sb/svc"; mkdir -p "$sb/svc/memsvc/auth"; chmod 700 "$sb/svc/memsvc" "$sb/svc/memsvc/auth"
    svc="$sb/svc/memsvc"
    out="$(sv "$sh" svc-use memsvc beta)"
    chk "[$sh] svc-use 성공 rc=0" "0" "${out%%|*}"
    chk_not_has "[$sh] svc-use 출력에 토큰 없음" "tok-svc-" "$out"
    chk "[$sh] auth/token = 지갑의 beta 값" "tok-svc-beta-2" "$(cat "$svc/auth/token" 2>/dev/null)"
    chk "[$sh] auth/token mode 600" "600" "$(wallet_mode "$svc/auth/token" 2>/dev/null)"
    chk_has "[$sh] assign.jsonl 마지막 줄 라벨 beta" '"label":"beta"' "$(tail -1 "$svc/assign.jsonl" 2>/dev/null)"
    chk "[$sh] assign.jsonl mode 600" "600" "$(wallet_mode "$svc/assign.jsonl" 2>/dev/null)"
    chk "[$sh] 임시 파일(.token.*)이 남지 않음" "" "$(find "$svc/auth" -mindepth 1 ! -name token)"
    out="$(sv "$sh" svc-ls --json)"
    chk "[$sh] svc-ls --json ok" '0|{"name":"memsvc","label":"beta","state":"ok","fallback":false}' "$out"
    printf 'tok-svc-reissued-9\n' > "$svc/auth/token"
    out="$(sv "$sh" svc-ls --json)"
    chk "[$sh] svc-ls --json 지갑과 다르면 unmatched" '0|{"name":"memsvc","label":null,"state":"unmatched","fallback":false}' "$out"
    chk_not_has "[$sh] svc-ls 출력에 토큰 없음" "tok-svc-" "$(sv "$sh" svc-ls)"
    out="$(sv "$sh" svc-use memsvc --clear)"
    chk "[$sh] --clear rc=0" "0" "${out%%|*}"
    chk "[$sh] --clear 뒤 토큰 파일 없음" "no" "$([ -e "$svc/auth/token" ] && echo yes || echo no)"
    chk_has "[$sh] --clear 는 label:null 줄" '"label":null' "$(tail -1 "$svc/assign.jsonl")"
    out="$(sv "$sh" svc-ls --json)"
    chk "[$sh] svc-ls --json 지정 없음 unset" '0|{"name":"memsvc","label":null,"state":"unset","fallback":false}' "$out"
    mkdir -p "$sb/svc/plain"   # auth/ 없는 서비스 폴더는 목록에 없다
    chk "[$sh] auth/ 없는 서비스는 svc-ls 에 없음" "1" "$(sv "$sh" svc-ls --json | grep -c '"name"')"
    out="$(sv "$sh" svc-use plain alpha)"
    chk "[$sh] auth/ 없는 서비스 rc=1" "1" "${out%%|*}"
    out="$(sv "$sh" svc-use memsvc nolabel)"
    chk "[$sh] 지갑에 없는 라벨 rc=1" "1" "${out%%|*}"
    out="$(sv "$sh" svc-use Bad! alpha)"
    chk "[$sh] 서비스 이름 형식 오류 rc=2" "2" "${out%%|*}"
    out="$(sv "$sh" svc-use memsvc Alpha)"
    chk "[$sh] 라벨 형식 오류 rc=2" "2" "${out%%|*}"
    out="$(sv "$sh" svc-use memsvc)"
    chk "[$sh] 인자 부족 rc=2" "2" "${out%%|*}"
    mkdir -p "$sb/real-auth"; mkdir -p "$sb/svc/linked"; ln -s "$sb/real-auth" "$sb/svc/linked/auth"
    out="$(sv "$sh" svc-use linked alpha)"
    chk "[$sh] 심링크 auth rc=1" "1" "${out%%|*}"
    chk "[$sh] 심링크 auth 대상에 아무것도 안 씀" "" "$(ls -A "$sb/real-auth")"
    : > "$sb/elsewhere"; ln -s "$sb/elsewhere" "$svc/auth/token"
    out="$(sv "$sh" svc-use memsvc alpha)"
    chk "[$sh] 심링크 token rc=1" "1" "${out%%|*}"
    chk "[$sh] 심링크 token 대상은 그대로" "" "$(cat "$sb/elsewhere")"
    rm -f "$svc/auth/token"
    # argv 누출: 외부 명령은 _cct_system 으로 불린다 - 그것을 기록용으로 덮어 인자에 토큰이 없는지 본다
    : > "$sb/argv.log"
    # shellcheck disable=SC2016  # 안쪽 셸이 푼다
    env -i HOME="$sb/home" PATH="/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$sb/tokens.env" CCT_SERVICES_DIR="$sb/svc" \
      ARGV_LOG="$sb/argv.log" "$sh" -f -c '. "$1"; _cct_system(){ builtin printf "%s\n" "$*" >> "$ARGV_LOG"; command "$@"; }; cct svc-use memsvc alpha' sv "$REPO/cct.sh" >/dev/null 2>&1
    chk "[$sh] argv 검사: 외부 명령이 실제로 불림" "yes" "$([ -s "$sb/argv.log" ] && echo yes || echo no)"
    chk_not_has "[$sh] argv 검사: 외부 명령 인자에 토큰 없음" "tok-svc-" "$(cat "$sb/argv.log")"
    chk "[$sh] argv 검사 실행도 토큰을 씀" "tok-svc-alpha-1" "$(cat "$svc/auth/token" 2>/dev/null)"
  done
  unset -f sv
  rm -rf "$sb"
}

# 서비스 429 폴백: cct svc-fallback on|off, cct svc-429 <서비스> <라벨> <epoch>
test_svcfb(){
  echo "== cct svc-fallback / svc-429 =="
  local sb sh out svc T=1000000000
  sf(){ # $1 셸 $2 지금(epoch), 나머지 = cct 인자 -> "rc|출력". 가짜 curl(FB_CURL_MODE)만 쓴다.
    local s="$1" n="$2" o r; shift 2
    # shellcheck disable=SC2016  # $1 은 안쪽 셸이 푼다
    o="$(env -i HOME="$sb/home" PATH="$sb/bin:/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$sb/tokens.env" \
      CCT_SERVICES_DIR="$sb/svc" CCT_FALLBACK_NOW="$n" CCT_FALLBACK_PROBE_SYNC=1 FB_CURL_MODE="${FB_CURL_MODE:-fail}" \
      FB_CURL_LOG="$sb/curl.log" "$s" -f -c '. "$1"; shift; _cct_system(){ command "$@"; }; cct "$@"' sf "$REPO/cct.sh" "$@" 2>&1)"; r=$?
    printf '%s|%s' "$r" "$o"
  }
  setup(){ # 새 지갑(폴백 폴더 없음)과 서비스 memsvc. alpha 지정, 폴백 켜짐(T-1000).
    rm -rf "$sb"; sb="$(mktemp -d)"; mkdir -p "$sb/home" "$sb/svc/memsvc/auth"; chmod 700 "$sb/svc/memsvc" "$sb/svc/memsvc/auth"
    printf 'CCT_TOKEN_ALPHA=tok-fb-alpha-1\nCCT_TOKEN_BETA=tok-fb-beta-2\nCCT_TOKEN_GAMMA=tok-fb-gamma-3\n' > "$sb/tokens.env"; chmod 600 "$sb/tokens.env"
    fb_mk_curl "$sb/bin"; svc="$sb/svc/memsvc"
    sf "$1" $((T - 2000)) svc-use memsvc alpha >/dev/null
    sf "$1" $((T - 1000)) svc-fallback memsvc on >/dev/null
  }
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || { echo "  ($sh 없음 - 건너뜀)"; continue; }
    setup "$sh"
    chk "[$sh] on: 파일 내용 on <켠 시각>" "on $((T - 1000))" "$(cat "$svc/fallback" 2>/dev/null)"
    chk "[$sh] on: mode 600" "600" "$(wallet_mode "$svc/fallback" 2>/dev/null)"
    chk_has "[$sh] svc-ls --json fallback true" '"fallback":true' "$(sf "$sh" "$T" svc-ls --json)"
    rm -rf "$sb/tokens.env.fallback"
    out="$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)))"
    chk "[$sh] 유효 보고 rc=0 전환" "0|전환 alpha -> beta" "$out"
    chk "[$sh] 전환 뒤 토큰 = beta 값" "tok-fb-beta-2" "$(cat "$svc/auth/token")"
    chk_has "[$sh] 폴백 줄 reason·from" '"reason":"rate_limit","from":"alpha"' "$(tail -1 "$svc/assign.jsonl")"
    chk_has "[$sh] 폴백 줄 ts = 지금" "{\"ts\":$T," "$(tail -1 "$svc/assign.jsonl")"
    chk_has "[$sh] blocked 에 alpha(만료 지금+1800)" "alpha	$((T + 1800))	rate_limit	$((T - 100))" "$(cat "$sb/tokens.env.fallback/blocked" 2>/dev/null)"
    chk_has "[$sh] svc-ls 가 새 라벨" '"label":"beta","state":"ok","fallback":true' "$(sf "$sh" "$T" svc-ls --json)"
    # 다음 후보 막힘이면 그다음, 모두 막히면 머묾
    out="$(sf "$sh" $((T + 100)) svc-429 memsvc beta $((T + 50)))"
    chk "[$sh] alpha 막힘이라 beta -> gamma" "0|전환 beta -> gamma" "$out"
    out="$(sf "$sh" $((T + 200)) svc-429 memsvc gamma $((T + 150)))"
    chk "[$sh] 후보 없음 머묾" "0|머묾 gamma (후보 없음)" "$out"
    chk "[$sh] 머묾이면 토큰 그대로" "tok-fb-gamma-3" "$(cat "$svc/auth/token")"
    # 구간 밖·라벨 불일치·꺼짐
    setup "$sh"
    for e in $((T - 2000 + 10)) $((T - 1000 + 10)) $((T + 61)); do
      out="$(sf "$sh" "$T" svc-429 memsvc alpha "$e")"
      chk "[$sh] 구간 밖 E=$((e - T)) 무시" "0|무시 (구간 밖)" "$out"
    done
    chk "[$sh] 라벨 불일치 무시" "0|무시 (지정 라벨 아님)" "$(sf "$sh" "$T" svc-429 memsvc beta $((T - 100)))"
    chk "[$sh] 무시 뒤 토큰 그대로" "tok-fb-alpha-1" "$(cat "$svc/auth/token")"
    chk "[$sh] 무시 뒤 blocked 없음" "no" "$([ -s "$sb/tokens.env.fallback/blocked" ] && echo yes || echo no)"
    # A -> B -> A 재지정 뒤 첫 A 구간의 E 는 무시
    sf "$sh" $((T - 500)) svc-use memsvc beta >/dev/null; sf "$sh" $((T - 300)) svc-use memsvc alpha >/dev/null
    chk "[$sh] 재지정 이전 구간 E 무시" "0|무시 (구간 밖)" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 600)))"
    chk "[$sh] 재지정 뒤 구간 E 처리" "0|전환 alpha -> beta" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 200)))"
    # 꺼짐: 아무것도 만들지 않는다
    setup "$sh"; sf "$sh" "$T" svc-fallback memsvc off >/dev/null; rm -rf "$sb/tokens.env.fallback"
    chk "[$sh] off 면 파일 없음" "no" "$([ -e "$svc/fallback" ] && echo yes || echo no)"
    chk "[$sh] 꺼짐 보고" "0|꺼짐" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)))"
    chk "[$sh] 꺼짐 보고는 폴백 폴더를 만들지 않음" "no" "$([ -e "$sb/tokens.env.fallback" ] && echo yes || echo no)"
    chk_has "[$sh] svc-ls --json fallback false" '"fallback":false' "$(sf "$sh" "$T" svc-ls --json)"
    # 형식 오류·일반 파일 아님
    chk "[$sh] epoch 빠짐 rc=2" "2" "$(sf "$sh" "$T" svc-429 memsvc alpha | cut -d'|' -f1)"
    chk "[$sh] epoch 선행 0 rc=2" "2" "$(sf "$sh" "$T" svc-429 memsvc alpha 0999 | cut -d'|' -f1)"
    chk "[$sh] on|off 아님 rc=2" "2" "$(sf "$sh" "$T" svc-fallback memsvc yes | cut -d'|' -f1)"
    mkdir "$svc/fallback"
    chk "[$sh] fallback 이 폴더면 on rc=1" "1" "$(sf "$sh" "$T" svc-fallback memsvc on | cut -d'|' -f1)"
    chk_has "[$sh] 폴더 fallback 은 꺼짐" '"fallback":false' "$(sf "$sh" "$T" svc-ls --json)"
    chk "[$sh] fallback 이 폴더면 off rc=1" "1" "$(sf "$sh" "$T" svc-fallback memsvc off | cut -d'|' -f1)"
    rmdir "$svc/fallback"
    : > "$sb/flag-target"; ln -s "$sb/flag-target" "$svc/fallback"
    chk "[$sh] fallback 이 심링크면 on rc=1" "1" "$(sf "$sh" "$T" svc-fallback memsvc on | cut -d'|' -f1)"
    chk "[$sh] fallback 이 심링크면 off rc=1" "1" "$(sf "$sh" "$T" svc-fallback memsvc off | cut -d'|' -f1)"
    chk "[$sh] 심링크 대상은 그대로" "" "$(cat "$sb/flag-target")"
    rm -f "$svc/fallback"
    # 형식이 다른 내용은 켜짐 + 켠 시각 = 지금 (이전 429 무시)
    setup "$sh"; printf 'garbage\n' > "$svc/fallback"
    chk "[$sh] 깨진 fallback 내용은 지금 켠 것으로" "0|무시 (구간 밖)" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)))"
    # 같은 토큰의 두 라벨: 뒤 라벨을 지정해도 그 라벨로 처리·표시
    setup "$sh"; printf 'CCT_TOKEN_DUPE=tok-fb-alpha-1\n' >> "$sb/tokens.env"
    sf "$sh" $((T - 900)) svc-use memsvc dupe >/dev/null
    chk_has "[$sh] 같은 토큰이어도 지정 라벨 표시" '"label":"dupe","state":"ok"' "$(sf "$sh" "$T" svc-ls --json)"
    chk "[$sh] 같은 토큰 뒤 라벨 보고 처리" "0|전환 dupe -> beta" "$(sf "$sh" "$T" svc-429 memsvc dupe $((T - 100)))"
    # cct rename 뒤에도 폴백이 새 이름으로 동작한다
    setup "$sh"; sf "$sh" "$T" rename alpha delta >/dev/null
    chk_has "[$sh] rename 뒤 지정 줄이 새 이름" '"label":"delta","reason":"rename"' "$(tail -1 "$svc/assign.jsonl")"
    chk "[$sh] rename 뒤 새 이름 보고 처리" "0|전환 delta -> beta" "$(sf "$sh" $((T + 100)) svc-429 memsvc delta $((T + 50)))"
    # 막힌 라벨과 같은 토큰을 쓰는 별칭은 후보에서 빠진다
    setup "$sh"; printf 'CCT_TOKEN_BETA_DUP=tok-fb-beta-2\n' >> "$sb/tokens.env"
    mkdir -p "$sb/tokens.env.fallback/runs"; printf 'beta\t%s\trate_limit\t%s\t\tx1\n' $((T + 1800)) "$T" > "$sb/tokens.env.fallback/blocked"
    chk "[$sh] 막힌 토큰의 별칭은 건너뜀" "0|전환 alpha -> gamma" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)))"
    # 막힘 파일이 일반 파일이 아니면 아무것도 바꾸지 않음
    setup "$sh"; mkdir -p "$sb/tokens.env.fallback/runs" "$sb/tokens.env.fallback/blocked"
    chk "[$sh] blocked 폴더면 rc=1" "1" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)) | cut -d'|' -f1)"
    chk "[$sh] blocked 폴더면 토큰 그대로" "tok-fb-alpha-1" "$(cat "$svc/auth/token")"
    # assign.jsonl 쓰기 불가면 아무것도 바꾸지 않는다
    setup "$sh"; chmod 400 "$svc/assign.jsonl"
    chk "[$sh] assign 쓰기 불가 rc=1" "1" "$(sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)) | cut -d'|' -f1)"
    chk "[$sh] assign 쓰기 불가면 토큰 그대로" "tok-fb-alpha-1" "$(cat "$svc/auth/token")"
    chk "[$sh] assign 쓰기 불가면 막힘 없음" "no" "$([ -s "$sb/tokens.env.fallback/blocked" ] && echo yes || echo no)"
    chmod 600 "$svc/assign.jsonl"
    # 사전 검사 뒤 append 만 실패하면 토큰을 되돌린다
    setup "$sh"
    # shellcheck disable=SC2016
    out="$(env -i HOME="$sb/home" PATH="$sb/bin:/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$sb/tokens.env" CCT_SERVICES_DIR="$sb/svc" \
      CCT_FALLBACK_NOW="$T" CCT_FALLBACK_PROBE_SYNC=1 FB_CURL_MODE=fail FB_CURL_LOG="$sb/curl.log" "$sh" -f -c \
      '. "$1"; _cct_system(){ command "$@"; }; _cct_svc_log(){ return 1; }; cct svc-429 memsvc alpha '"$((T - 100))" sf "$REPO/cct.sh" 2>&1; echo "rc=$?")"
    chk_has "[$sh] append 실패 rc=1" "rc=1" "$out"
    chk "[$sh] append 실패면 토큰을 되돌림" "tok-fb-alpha-1" "$(cat "$svc/auth/token")"
    # svc-use 도 같은 잠금을 거친다
    setup "$sh"; mkdir -p "$sb/tokens.env.fallback/.lock"; printf '%s %s\n' "$$" "$T" > "$sb/tokens.env.fallback/.lock/owner"
    chk "[$sh] 잠금 중 svc-use rc=1" "1" "$(CCT_FALLBACK_LOCK_WAIT=2 sf "$sh" "$T" svc-use memsvc beta | cut -d'|' -f1)"
    rm -rf "$sb/tokens.env.fallback/.lock"
    # 프로브: 가짜 curl 응답으로 막힘이 리셋 시각까지 늘어난다
    setup "$sh"; : > "$sb/curl.log"
    out="$(FB_CURL_MODE=rejected sf "$sh" "$T" svc-429 memsvc alpha $((T - 100)))"
    chk "[$sh] 프로브 가짜 curl 불림" "yes" "$([ -s "$sb/curl.log" ] && echo yes || echo no)"
    chk_has "[$sh] 프로브가 막힘을 7d 리셋까지" "alpha	1000135000	rate_limit" "$(cat "$sb/tokens.env.fallback/blocked")"
    # argv 누출: 외부 명령 인자에 합성 토큰이 없다
    setup "$sh"; : > "$sb/argv.log"
    # shellcheck disable=SC2016
    env -i HOME="$sb/home" PATH="$sb/bin:/usr/bin:/bin" CCT_STICKY=0 CCT_ENV_FILE="$sb/tokens.env" CCT_SERVICES_DIR="$sb/svc" \
      CCT_FALLBACK_NOW="$T" CCT_FALLBACK_PROBE_SYNC=1 FB_CURL_MODE=fail FB_CURL_LOG="$sb/curl.log" ARGV_LOG="$sb/argv.log" "$sh" -f -c \
      '. "$1"; _cct_system(){ builtin printf "%s\n" "$*" >> "$ARGV_LOG"; command "$@"; }; cct svc-429 memsvc alpha '"$((T - 100))" sf "$REPO/cct.sh" >/dev/null 2>&1
    chk "[$sh] argv 검사: 외부 명령이 불림" "yes" "$([ -s "$sb/argv.log" ] && echo yes || echo no)"
    chk_has "[$sh] argv 검사: 프로브 curl 도 기록됨" "curl " "$(cat "$sb/argv.log")"
    chk_not_has "[$sh] argv 검사: 토큰 없음" "tok-fb-" "$(cat "$sb/argv.log")"
  done
  unset -f sf setup
  rm -rf "$sb"
}

# SessionStart 훅: claude 가 세션을 열 때 {시각, 세션ID, 라벨, source} 한 줄을 남긴다.
test_session_hook(){
  echo "== SessionStart 훅 =="
  local sb hook out rc
  sb="$(mktemp -d)"; hook="$REPO/cct-session-hook.sh"
  export CCT_SESSIONS_FILE="$sb/cct-sessions.jsonl"

  echo "-- 라벨이 있으면 세션 한 줄 기록"
  out="$(printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","transcript_path":"/x/y.jsonl","cwd":"/work/proj","hook_event_name":"SessionStart","source":"startup"}' \
    | CCT_LABEL=good CLAUDE_CODE_OAUTH_TOKEN=sk-hook-secret bash "$hook")"; rc=$?
  chk "훅 rc=0" "0" "$rc"
  chk "훅 stdout 비어 있음(컨텍스트 오염 금지)" "" "$out"
  chk_has "세션ID 기록" '"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk_has "라벨 기록" '"label":"good"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk_has "source 기록" '"source":"startup"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk "한 줄" "1" "$(wc -l < "$CCT_SESSIONS_FILE" 2>/dev/null | tr -d ' ')"
  chk "파일 mode 600" "600" "$(wallet_mode "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk_not_has "토큰 미기록" "sk-hook-secret" "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk_has "cwd 기록" '"cwd":"/work/proj"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"

  echo "-- 접속 출처: SSH 면 접속한 쪽 IP, 아니면 local, 형식이 이상한 값은 ssh 로만"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | env -u SSH_CONNECTION CCT_LABEL=good bash "$hook"
  chk_has "로컬 출처" '"origin":"local"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | SSH_CONNECTION='100.64.0.2 51234 100.64.0.1 22' CCT_LABEL=good bash "$hook"
  chk_has "SSH 출처 IP" '"origin":"ssh:100.64.0.2"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | ORCA_AGENT_SESSION_ID=o1 SSH_CONNECTION='100.64.0.2 51234 100.64.0.1 22' CCT_LABEL=good bash "$hook"
  chk_has "Orca 세션이 물려받은 SSH 값은 출처가 아님" '"origin":"local"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | SSH_CONNECTION='x","label":"evil 1 2 3' CCT_LABEL=good bash "$hook"
  chk_has "이상한 SSH 값은 ssh 로만" '"origin":"ssh"' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk "주입 없이 유효한 JSON" "good" "$(python3 -c 'import json,sys; print(json.loads(open(sys.argv[1]).readline())["label"])' "$CCT_SESSIONS_FILE" 2>&1)"

  echo "-- JSON 에 안전하게 못 싣는 cwd(이스케이프 포함)는 비우고 기록은 남긴다"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","cwd":"/w/a\"b","source":"resume"}' \
    | CCT_LABEL=good bash "$hook"
  chk_has "이스케이프 cwd 는 빈 값" '"cwd":""' "$(cat "$CCT_SESSIONS_FILE" 2>/dev/null)"
  chk "기록은 유효한 JSON" "ok" "$(python3 -c 'import json,sys; [json.loads(l) for l in open(sys.argv[1])]; print("ok")' "$CCT_SESSIONS_FILE" 2>&1)"

  echo "-- 라벨 없음·형식 오류·쓰기 실패는 기록 없이 rc=0"
  rm -f "$CCT_SESSIONS_FILE"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | env -u CCT_LABEL bash "$hook"; rc=$?
  chk "라벨 없음 rc=0" "0" "$rc"
  chk "라벨 없음은 파일 안 만듦" "no" "$([ -e "$CCT_SESSIONS_FILE" ] && echo yes || echo no)"
  printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' | CCT_LABEL='Bad"lbl' bash "$hook"
  chk "라벨 형식 오류는 기록 안 함" "no" "$([ -e "$CCT_SESSIONS_FILE" ] && echo yes || echo no)"
  printf '%s' '{"session_id":"x\",\"label\":\"evil","source":"startup"}' | CCT_LABEL=good bash "$hook"
  chk "세션ID 형식 오류는 기록 안 함" "no" "$([ -e "$CCT_SESSIONS_FILE" ] && echo yes || echo no)"
  printf 'not json' | CCT_LABEL=good bash "$hook"; rc=$?
  chk "깨진 입력 rc=0" "0" "$rc"
  chk "깨진 입력은 기록 안 함" "no" "$([ -e "$CCT_SESSIONS_FILE" ] && echo yes || echo no)"
  out="$(printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","source":"startup"}' \
    | CCT_LABEL=good CCT_SESSIONS_FILE="$sb/no/such/dir/f.jsonl" bash "$hook" 2>&1)"; rc=$?
  chk "쓰기 실패 rc=0" "0" "$rc"
  chk "쓰기 실패도 출력 없음" "" "$out"

  echo "-- 부모 표시: cct 의 로컬 프록시를 쓰는 세션만 Bash 환경에 붙이고, 그 밖에는 아무것도 안 쓴다"
  local sid=0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab px=http://127.0.0.1:8781 ef="$sb/env.sh" c
  mkdir -p "$sb/bin"
  # shellcheck disable=SC2016
  printf '%s\n' '#!/bin/sh' 'echo "$*" >> "$FAKE_CURL_LOG"' 'printf "%s" "$FAKE_HEALTH"' > "$sb/bin/curl"; chmod +x "$sb/bin/curl"
  hook_from() {  # $1 = base URL, $2 = 표식, $3 = healthz 본문, $4 = 세션 ID
    rm -f "$ef"; : > "$sb/curl.log"
    printf '{"session_id":"%s","source":"startup"}' "$4" | env PATH="$sb/bin:$PATH" FAKE_CURL_LOG="$sb/curl.log" FAKE_HEALTH="$3" \
      CLAUDE_ENV_FILE="$ef" ANTHROPIC_BASE_URL="$1" CCT_PROXY_URL="$2" ANTHROPIC_CUSTOM_HEADERS="X-Mine: 1" CCT_LABEL=good bash "$hook" 2>&1
    cat "$ef" 2>/dev/null
  }
  local new='{"ok": true, "caps": ["from"]}' want="export ANTHROPIC_BASE_URL=\"$px/_cct/from/$sid\" CCT_PROXY_URL=\"$px/_cct/from/$sid\""
  chk "프록시 세션은 부모 표시를 붙인다" "$want" "$(hook_from "$px" "$px" "$new" "$sid")"
  chk "띄운 세션의 표시는 자기 것으로 바꾼다" "$want" "$(hook_from "$px/_cct/from/1$sid" "$px/_cct/from/1$sid" "$new" "$sid")"
  chk "이 기능을 모르는 프록시면 안 붙인다" "" "$(hook_from "$px" "$px" '{"ok": true, "v": "1"}' "$sid")"
  chk "프록시가 죽었으면 안 붙인다" "" "$(hook_from "$px" "$px" '' "$sid")"
  chk "healthz 를 실제로 물었다" "yes" "$(grep -q "$px/_cct/healthz" "$sb/curl.log" && echo yes || echo no)"
  chk "직결 세션에는 안 붙인다" "" "$(hook_from "" "" "$new" "$sid")"
  chk "사용자가 넣은 다른 base URL 은 안 건드린다" "" "$(hook_from "https://gw.example" "$px" "$new" "$sid")"
  for c in "https://evil.example" "http://127.0.0.1:87x" "http://127.0.0.1:" "http://127.0.0.1:1/a"; do
    chk "로컬 프록시 모양이 아니면 안 붙인다: $c" "" "$(hook_from "$c" "$c" "$new" "$sid")"
  done
  # shellcheck disable=SC2016
  for c in 'x$(id)' "0B1C2D3E-aaaa-4bbb-8ccc-1234567890ab" "0b1c2d3e-aaaa-4bbb-8ccc-1234567890a"; do
    chk "세션 ID 모양이 아니면 안 붙인다: $c" "" "$(hook_from "$px" "$px" "$new" "$c")"
  done
  out="$(printf '{"session_id":"%s","source":"startup"}' "$sid" | env -u CLAUDE_ENV_FILE PATH="$sb/bin:$PATH" FAKE_CURL_LOG="$sb/curl.log" \
    FAKE_HEALTH="$new" ANTHROPIC_BASE_URL="$px" CCT_PROXY_URL="$px" CCT_LABEL=good bash "$hook" 2>&1)"; rc=$?
  chk "CLAUDE_ENV_FILE 이 없으면 출력 없이 rc=0" "0:" "$rc:$out"
  unset -f hook_from
  unset CCT_SESSIONS_FILE
  rm -rf "$sb"
}

# install.sh: 세션 훅 스크립트 설치 + ~/.claude/settings.json SessionStart 등록(멱등·기존 설정 보존)
test_install_hook(){
  echo "== install.sh 세션 훅 =="
  local H G cap rc n
  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude"
  printf '%s\n' '{"model":"opus","hooks":{"SessionStart":[{"hooks":[{"type":"command","command":"echo other"}]}]}}' > "$H/.claude/settings.json"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash "$REPO/install.sh" 2>&1)"; rc=$?
  chk "hook install rc=0" "0" "$rc"
  chk "훅 스크립트 설치" "yes" "$([ -f "$H/.claude/cct-session-hook.sh" ] && [ ! -L "$H/.claude/cct-session-hook.sh" ] && echo yes || echo no)"
  chk "훅 스크립트 mode 700" "700" "$(wallet_mode "$H/.claude/cct-session-hook.sh")"
  n="$(grep -o 'cct-session-hook.sh' "$H/.claude/settings.json" | wc -l | tr -d ' ')"
  chk "settings.json 에 훅 1회 등록" "1" "$n"
  chk_has "기존 설정 보존(model)" '"model": "opus"' "$(cat "$H/.claude/settings.json")"
  chk_has "기존 SessionStart 훅 보존" "echo other" "$(cat "$H/.claude/settings.json")"
  chk_has "등록 안내" "세션 훅" "$cap"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash "$REPO/install.sh" 2>&1)"
  n="$(grep -o 'cct-session-hook.sh' "$H/.claude/settings.json" | wc -l | tr -d ' ')"
  chk "재설치해도 1회" "1" "$n"
  rm -rf "$H"

  H="$(mktemp -d)"; G="$H/.gitconfig"
  (cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash CCT_NO_SESSION_HOOK=1 bash "$REPO/install.sh" >/dev/null 2>&1)
  chk "CCT_NO_SESSION_HOOK=1 이면 등록 안 함" "no" \
    "$(grep -q cct-session-hook "$H/.claude/settings.json" 2>/dev/null && echo yes || echo no)"
  rm -rf "$H"
}

test_install(){
  echo "== install.sh (portable wallet preservation + ignore coverage) =="
  local H G rc MINE cap wallet_before backup_before active_before temp_before owner_before
  local wallet_mode_before backup_mode_before active_mode_before temp_mode_before owner_mode_before target
  local attack_before launcher_before launcher_mode config_value other_repo

  if [ "${CCT_TEST_CASE:-}" = "install-failures" ]; then
    echo "-- security: stdin execution ignores ambiguous cwd source paths"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/attack/bin"
    printf '%s\n' '# regular cwd file that collides with the stdin command name' > "$H/attack/bash"
    cat > "$H/attack/cct.sh" <<'ATTACK'
printf '%s\n' attacker-launcher
printf '%s\n' sourced > "$CCT_ATTACK_MARKER"
ATTACK
    cat > "$H/attack/bin/curl" <<'SHIM'
#!/bin/sh
output=
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-o" ]; then
    shift
    output="$1"
  fi
  shift
done
printf '%s\n' '# safe downloaded launcher' 'CCT_SAFE_LAUNCHER=1' > "$output"
printf '%s\n' called >> "$CCT_CURL_LOG"
SHIM
    chmod 700 "$H/attack/bin/curl"
    cap="$(
      cd "$H/attack" &&
        HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash \
          CCT_ATTACK_MARKER="$H/attacker-sourced" CCT_CURL_LOG="$H/curl.log" \
          PATH="$H/attack/bin:$PATH" bash < "$REPO/install.sh" 2>&1
    )"; rc=$?
    chk "stdin ambiguous source install rc=0" "0" "$rc"
    chk "stdin install uses downloaded safe launcher" "CCT_SAFE_LAUNCHER=1" \
      "$(tail -n 1 "$H/.claude/cct.sh" 2>/dev/null)"
    chk "stdin install launcher is regular" "yes" \
      "$([ -f "$H/.claude/cct.sh" ] && [ ! -L "$H/.claude/cct.sh" ] && echo yes || echo no)"
    chk "stdin install launcher mode 600" "600" "$(wallet_mode "$H/.claude/cct.sh")"
    chk "stdin install invokes remote fetch path" "5" "$(count_exact "$H/curl.log" called)"   # 폴백 헬퍼·런처·브릿지·프록시·세션 훅
    chk "stdin install proxy is regular" "yes" \
      "$([ -f "$H/.claude/cct-proxy.py" ] && [ ! -L "$H/.claude/cct-proxy.py" ] && echo yes || echo no)"
    chk "stdin install proxy mode 700" "700" "$(wallet_mode "$H/.claude/cct-proxy.py")"
    chk_has "stdin install reports remote proxy" "로컬 프록시(원격 다운로드" "$cap"
    chk "stdin install fallback helper is regular" "yes" \
      "$([ -f "$H/.claude/cct-fallback.sh" ] && [ ! -L "$H/.claude/cct-fallback.sh" ] && echo yes || echo no)"
    chk "stdin install fallback helper mode 700" "700" "$(wallet_mode "$H/.claude/cct-fallback.sh")"
    chk_has "stdin install reports remote fallback helper" "폴백 헬퍼(원격 다운로드)" "$cap"
    chk "stdin install bridge is regular" "yes" \
      "$([ -f "$H/.claude/cct-token.sh" ] && [ ! -L "$H/.claude/cct-token.sh" ] && echo yes || echo no)"
    chk "stdin install bridge mode 700" "700" "$(wallet_mode "$H/.claude/cct-token.sh")"
    chk_has "stdin install reports remote bridge" "토큰 브리지(원격 다운로드)" "$cap"
    chk "stdin install never sources attacker launcher" "no" \
      "$([ -e "$H/attacker-sourced" ] && echo yes || echo no)"
    chk_not_has "stdin install never copies attacker bytes" "attacker-launcher" \
      "$(cat "$H/.claude/cct.sh" 2>/dev/null)"
    chk_has "stdin install reports remote mode" "런처(원격 다운로드)" "$cap"
    rm -rf "$H"

    echo "-- security: a predictable launcher temp symlink cannot redirect the copy"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude"
    target="$H/preplanted-target"
    printf '%s\n' 'do-not-overwrite-predictable-target' > "$target"
    attack_before="$(wallet_sha "$target")"
    cap="$(
      cd "$REPO" &&
        HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash REPO="$REPO" TARGET="$target" \
          bash -c '
            ln -s "$TARGET" "$HOME/.claude/.cct.sh.install.$$"
            exec bash "$REPO/install.sh"
          ' 2>&1
    )"; rc=$?
    chk "predictable temp attack install rc=0" "0" "$rc"
    chk "predictable temp attack target preserved" "$attack_before" "$(wallet_sha "$target")"
    chk "predictable temp attack installs regular launcher" "yes" \
      "$([ -f "$H/.claude/cct.sh" ] && [ ! -L "$H/.claude/cct.sh" ] && echo yes || echo no)"
    chk_not_has "predictable temp attack has no false failure" "런처 설치 실패" "$cap"
    rm -rf "$H"

    echo "-- security: a malicious mktemp symlink is rejected without following it"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude" "$H/bin"
    target="$H/mktemp-target"
    printf '%s\n' 'do-not-overwrite-mktemp-target' > "$target"
    attack_before="$(wallet_sha "$target")"
    printf '%s\n' 'old-launcher-must-survive' > "$H/.claude/cct.sh"
    launcher_before="$(wallet_sha "$H/.claude/cct.sh")"
    cat > "$H/bin/mktemp" <<'SHIM'
#!/bin/sh
path="${1%XXXXXX}ABC123"
ln -s "$CCT_MKTEMP_TARGET" "$path"
printf '%s\n' "$path"
SHIM
    chmod 700 "$H/bin/mktemp"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash \
      CCT_MKTEMP_TARGET="$target" PATH="$H/bin:$PATH" bash install.sh 2>&1)"; rc=$?
    chk "malicious mktemp symlink rc=1" "1" "$rc"
    chk "malicious mktemp target preserved" "$attack_before" "$(wallet_sha "$target")"
    chk "malicious mktemp preserves old launcher" "$launcher_before" "$(wallet_sha "$H/.claude/cct.sh")"
    chk_not_has "malicious mktemp has no launcher success" "런처(로컬 복사)" "$cap"
    chk_not_has "malicious mktemp has no completion claim" "설치 완료" "$cap"
    rm -rf "$H"

    echo "-- failure: copy failure cleans only its owned random launcher temp"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude" "$H/bin"
    printf '%s\n' 'old-launcher-must-survive-copy-failure' > "$H/.claude/cct.sh"
    launcher_before="$(wallet_sha "$H/.claude/cct.sh")"
    cat > "$H/bin/cp" <<'SHIM'
#!/bin/sh
exit 19
SHIM
    chmod 700 "$H/bin/cp"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash \
      PATH="$H/bin:$PATH" bash install.sh 2>&1)"; rc=$?
    chk "injected launcher copy failure rc=1" "1" "$rc"
    chk "copy failure preserves old launcher" "$launcher_before" "$(wallet_sha "$H/.claude/cct.sh")"
    chk "copy failure cleans owned random temp" "0" \
      "$(find "$H/.claude" -maxdepth 1 -name '.cct.sh.install.*' -print | wc -l | tr -d ' ')"
    chk_not_has "copy failure has no launcher success" "런처(로컬 복사)" "$cap"
    chk_not_has "copy failure has no completion claim" "설치 완료" "$cap"
    rm -rf "$H"

    echo "-- failure: an existing wallet symlink is preserved without following it"
    H="$(mktemp -d)/home with spaces"; mkdir -p "$H/.claude"; G="$H/git config"
    target="$H/wallet target"
    printf '%s\n' 'CCT_TOKEN_KEEP=symlink-secret' > "$target"; chmod 640 "$target"
    ln -s "$target" "$H/.claude/tokens.env"
    wallet_before="$(wallet_sha "$target")"; wallet_mode_before="$(wallet_mode "$target")"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh 2>&1)"; rc=$?
    chk "symlink wallet install rc=0" "0" "$rc"
    chk "wallet remains a symlink" "yes" "$([ -L "$H/.claude/tokens.env" ] && echo yes || echo no)"
    chk "symlink target bytes preserved" "$wallet_before" "$(wallet_sha "$target")"
    chk "symlink target mode preserved" "$wallet_mode_before" "$(wallet_mode "$target")"
    chk_not_has "installer does not claim wallet template creation" "tokens.env 템플릿 생성" "$cap"
    rm -rf "${H%/home with spaces}"

    echo "-- failure: launcher copy failure cannot mutate or claim wallet success"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude/cct.sh/cct.sh"
    printf '%s\n' 'CCT_TOKEN_KEEP=copy-failure-secret' > "$H/.claude/tokens.env"; chmod 600 "$H/.claude/tokens.env"
    wallet_before="$(wallet_sha "$H/.claude/tokens.env")"; wallet_mode_before="$(wallet_mode "$H/.claude/tokens.env")"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh 2>&1)"; rc=$?
    chk "launcher copy failure rc=1" "1" "$rc"
    chk "copy failure preserves wallet bytes" "$wallet_before" "$(wallet_sha "$H/.claude/tokens.env")"
    chk "copy failure preserves wallet mode" "$wallet_mode_before" "$(wallet_mode "$H/.claude/tokens.env")"
    chk_not_has "copy failure has no completion claim" "설치 완료" "$cap"
    chk_not_has "copy failure has no wallet creation claim" "tokens.env 템플릿 생성" "$cap"
    rm -rf "$H"

    echo "-- failure: unusable global ignore path warns without replacing config"
    H="$(mktemp -d)"; G="$H/.gitconfig"; MINE="$H/ignore-directory"; mkdir "$MINE"
    HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global core.excludesfile "$MINE"
    printf '%s\n' 'CCT_TOKEN_KEEP=global-ignore-secret' > "$H/wallet"; chmod 600 "$H/wallet"
    wallet_before="$(wallet_sha "$H/wallet")"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh 2>&1)"; rc=$?
    chk "global ignore warning remains nonfatal" "0" "$rc"
    chk_has "global ignore warning is explicit" "전역 gitignore 경로 접근 불가(생략)" "$cap"
    chk_not_has "global ignore does not claim success" "전역 gitignore: $MINE" "$cap"
    chk "core.excludesfile remains unchanged" "$MINE" \
      "$(HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global --get core.excludesfile)"
    chk "unrelated secret fixture preserved" "$wallet_before" "$(wallet_sha "$H/wallet")"
    rm -rf "$H"

    echo "-- failure: unusable local ignore path fails without touching seeded wallet state"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude/.gitignore"
    printf '%s\n' 'CCT_TOKEN_KEEP=local-ignore-secret' > "$H/.claude/tokens.env"; chmod 640 "$H/.claude/tokens.env"
    printf '%s\n' 'CCT_TOKEN_OLD=local-ignore-backup' > "$H/.claude/tokens.env.bak"; chmod 644 "$H/.claude/tokens.env.bak"
    wallet_before="$(wallet_sha "$H/.claude/tokens.env")"; wallet_mode_before="$(wallet_mode "$H/.claude/tokens.env")"
    backup_before="$(wallet_sha "$H/.claude/tokens.env.bak")"; backup_mode_before="$(wallet_mode "$H/.claude/tokens.env.bak")"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh 2>&1)"; rc=$?
    chk "local ignore failure rc=1" "1" "$rc"
    chk_has "local ignore failure is explicit" "로컬 gitignore 경로 일반 파일 아님" "$cap"
    chk_not_has "local ignore failure has no completion claim" "설치 완료" "$cap"
    chk "local ignore failure preserves wallet bytes" "$wallet_before" "$(wallet_sha "$H/.claude/tokens.env")"
    chk "local ignore failure preserves wallet mode" "$wallet_mode_before" "$(wallet_mode "$H/.claude/tokens.env")"
    chk "local ignore failure preserves backup bytes" "$backup_before" "$(wallet_sha "$H/.claude/tokens.env.bak")"
    chk "local ignore failure preserves backup mode" "$backup_mode_before" "$(wallet_mode "$H/.claude/tokens.env.bak")"
    rm -rf "$H"

    echo "-- failure: an interrupted launcher replace aborts and cleans its temporary file"
    H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude" "$H/bin"
    printf '%s\n' 'CCT_TOKEN_KEEP=signal-secret' > "$H/.claude/tokens.env"; chmod 600 "$H/.claude/tokens.env"
    wallet_before="$(wallet_sha "$H/.claude/tokens.env")"; wallet_mode_before="$(wallet_mode "$H/.claude/tokens.env")"
    cat > "$H/bin/mv" <<'SHIM'
#!/bin/sh
kill -TERM "$PPID"
exit 0
SHIM
    chmod 700 "$H/bin/mv"
    cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash PATH="$H/bin:$PATH" bash install.sh 2>&1)"; rc=$?
    chk "interrupted launcher replace rc=1" "1" "$rc"
    chk "interrupted replace preserves wallet bytes" "$wallet_before" "$(wallet_sha "$H/.claude/tokens.env")"
    chk "interrupted replace preserves wallet mode" "$wallet_mode_before" "$(wallet_mode "$H/.claude/tokens.env")"
    chk_not_has "interrupted replace has no launcher success" "런처(로컬 복사)" "$cap"
    chk_not_has "interrupted replace has no completion claim" "설치 완료" "$cap"
    chk "interrupted replace cleans launcher temp" "0" \
      "$(find "$H/.claude" -maxdepth 1 -name '.cct.sh.install.*' -print | wc -l | tr -d ' ')"
    rm -rf "$H"
    return
  fi

  echo "-- happy: fresh HOME with spaces creates a private wallet and exact ignores"
  H="$(mktemp -d)/home with spaces"; mkdir -p "$H"; G="$H/git config"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh 2>&1)"; rc=$?
  chk "fresh installer rc=0" "0" "$rc"
  chk_not_has "fresh installer does not report a missing startup file" "No such file" "$cap"
  chk "fresh wallet exists" "yes" "$([ -f "$H/.claude/tokens.env" ] && echo yes || echo no)"
  chk "fresh wallet mode 600" "600" "$(wallet_mode "$H/.claude/tokens.env")"
  launcher_mode="$(wallet_mode "$H/.claude/cct.sh")"
  chk "fresh launcher mode 600" "600" "$launcher_mode"
  chk "fresh bridge exists" "yes" "$([ -f "$H/.claude/cct-token.sh" ] && echo yes || echo no)"
  chk "fresh bridge mode 700" "700" "$(wallet_mode "$H/.claude/cct-token.sh")"
  chk ".zshrc source line once" "1" "$(count_exact "$H/.zshrc" 'source ~/.claude/cct.sh')"
  chk ".bashrc not created" "no" "$([ -e "$H/.bashrc" ] && echo yes || echo no)"
  chk "default global ignore configured" "$H/.gitignore_global" \
    "$(HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global --get core.excludesfile)"
  chk_ignore_patterns "tracked repository ignore" "$REPO/.gitignore"
  chk_ignore_patterns "local wallet ignore" "$H/.claude/.gitignore"
  chk_ignore_patterns "default global ignore" "$H/.gitignore_global"
  rm -rf "${H%/home with spaces}"

  echo "-- happy: current shell startup file is mandatory when only the other shell rc exists"
  H="$(mktemp -d)"; G="$H/.gitconfig"
  printf '%s\n' '# preserve bash-only config' > "$H/.bashrc"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh ) >/dev/null 2>&1; rc=$?
  chk "zsh with only bashrc install rc=0" "0" "$rc"
  chk "zsh startup is created" "1" "$(count_exact "$H/.zshrc" 'source ~/.claude/cct.sh')"
  chk "foreign bash config is preserved" "1" "$(count_exact "$H/.bashrc" '# preserve bash-only config')"
  chk "existing bashrc may also be configured once" "1" "$(count_exact "$H/.bashrc" 'source ~/.claude/cct.sh')"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh ) >/dev/null 2>&1
  chk "zsh startup remains idempotent" "1" "$(count_exact "$H/.zshrc" 'source ~/.claude/cct.sh')"
  chk "bash startup remains idempotent" "1" "$(count_exact "$H/.bashrc" 'source ~/.claude/cct.sh')"
  rm -rf "$H"

  H="$(mktemp -d)"; G="$H/.gitconfig"
  printf '%s\n' '# preserve zsh-only config' > "$H/.zshrc"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh ) >/dev/null 2>&1; rc=$?
  chk "bash with only zshrc install rc=0" "0" "$rc"
  chk "bash startup is created" "1" "$(count_exact "$H/.bashrc" 'source ~/.claude/cct.sh')"
  chk "foreign zsh config is preserved" "1" "$(count_exact "$H/.zshrc" '# preserve zsh-only config')"
  rm -rf "$H"

  echo "-- happy: two reinstalls preserve every wallet/state artifact and user configuration"
  H="$(mktemp -d)/home with spaces"; mkdir -p "$H/.claude"; G="$H/git config"; MINE="$H/custom ignore"
  HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global core.excludesfile "$MINE"
  printf '%s' 'build/' > "$MINE"
  printf '%s' 'keep-local/' > "$H/.claude/.gitignore"
  printf '%s\n' '# user zsh config' > "$H/.zshrc"
  printf '%s\n' 'CCT_TOKEN_KEEP=wallet-secret' > "$H/.claude/tokens.env"; chmod 600 "$H/.claude/tokens.env"
  printf '%s\n' 'CCT_TOKEN_OLD=backup-secret' > "$H/.claude/tokens.env.bak"; chmod 640 "$H/.claude/tokens.env.bak"
  printf '%s\n' 'keep' > "$H/.claude/cct-active"; chmod 644 "$H/.claude/cct-active"
  printf '%s\n' 'temporary-secret' > "$H/.claude/tokens.env.tmp.live"; chmod 640 "$H/.claude/tokens.env.tmp.live"
  mkdir "$H/.claude/tokens.env.lock"
  printf '%s\n' "$$ 1" > "$H/.claude/tokens.env.lock/owner"; chmod 644 "$H/.claude/tokens.env.lock/owner"
  wallet_before="$(wallet_sha "$H/.claude/tokens.env")"; wallet_mode_before="$(wallet_mode "$H/.claude/tokens.env")"
  backup_before="$(wallet_sha "$H/.claude/tokens.env.bak")"; backup_mode_before="$(wallet_mode "$H/.claude/tokens.env.bak")"
  active_before="$(wallet_sha "$H/.claude/cct-active")"; active_mode_before="$(wallet_mode "$H/.claude/cct-active")"
  temp_before="$(wallet_sha "$H/.claude/tokens.env.tmp.live")"; temp_mode_before="$(wallet_mode "$H/.claude/tokens.env.tmp.live")"
  owner_before="$(wallet_sha "$H/.claude/tokens.env.lock/owner")"; owner_mode_before="$(wallet_mode "$H/.claude/tokens.env.lock/owner")"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh ) >/dev/null 2>&1
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh ) >/dev/null 2>&1; rc=$?
  chk "second reinstall rc=0" "0" "$rc"
  chk "wallet bytes preserved" "$wallet_before" "$(wallet_sha "$H/.claude/tokens.env")"
  chk "wallet mode preserved" "$wallet_mode_before" "$(wallet_mode "$H/.claude/tokens.env")"
  chk "backup bytes preserved" "$backup_before" "$(wallet_sha "$H/.claude/tokens.env.bak")"
  chk "backup mode preserved" "$backup_mode_before" "$(wallet_mode "$H/.claude/tokens.env.bak")"
  chk "active bytes preserved" "$active_before" "$(wallet_sha "$H/.claude/cct-active")"
  chk "active mode preserved" "$active_mode_before" "$(wallet_mode "$H/.claude/cct-active")"
  chk "live temp bytes preserved" "$temp_before" "$(wallet_sha "$H/.claude/tokens.env.tmp.live")"
  chk "live temp mode preserved" "$temp_mode_before" "$(wallet_mode "$H/.claude/tokens.env.tmp.live")"
  chk "live lock owner bytes preserved" "$owner_before" "$(wallet_sha "$H/.claude/tokens.env.lock/owner")"
  chk "live lock owner mode preserved" "$owner_mode_before" "$(wallet_mode "$H/.claude/tokens.env.lock/owner")"
  chk "core.excludesfile path with spaces unchanged" "$MINE" \
    "$(HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global --get core.excludesfile)"
  chk "global custom rule preserved" "1" "$(count_exact "$MINE" "build/")"
  chk "local custom rule preserved" "1" "$(count_exact "$H/.claude/.gitignore" "keep-local/")"
  chk "existing shell rc preserved" "1" "$(count_exact "$H/.zshrc" "# user zsh config")"
  chk ".zshrc source is idempotent" "1" "$(count_exact "$H/.zshrc" 'source ~/.claude/cct.sh')"
  chk_ignore_patterns "custom global ignore" "$MINE"
  chk_ignore_patterns "reinstalled local ignore" "$H/.claude/.gitignore"
  rm -rf "${H%/home with spaces}"

  echo "-- happy: literal tilde global ignore stays configured and Bash startup is selected"
  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/config with spaces"
  MINE="$(printf '\176/%s' 'config with spaces/global ignore')"
  HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global core.excludesfile "$MINE"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh ) >/dev/null 2>&1; rc=$?
  chk "tilde-path install rc=0" "0" "$rc"
  chk "literal tilde config preserved" "$MINE" \
    "$(HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global --get core.excludesfile)"
  chk_ignore_patterns "tilde-expanded global ignore" "$H/config with spaces/global ignore"
  chk ".bashrc source line once" "1" "$(count_exact "$H/.bashrc" 'source ~/.claude/cct.sh')"
  chk ".zshrc not created for Bash" "no" "$([ -e "$H/.zshrc" ] && echo yes || echo no)"
  rm -rf "$H"

  echo "-- happy: relative global ignore is resolved from the installer working directory"
  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/work"
  MINE="relative ignore"
  HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global core.excludesfile "$MINE"
  ( cd "$H/work" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash "$REPO/install.sh" ) >/dev/null 2>&1; rc=$?
  chk "relative-path install rc=0" "0" "$rc"
  config_value="$(HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global --get core.excludesfile)"
  chk "relative config normalized to the same absolute target" "$(cd "$H/work" && pwd -P)/$MINE" "$config_value"
  chk_ignore_patterns "relative global ignore" "$H/work/relative ignore"
  other_repo="$H/other-repo"
  mkdir -p "$other_repo/.claude"
  ( cd "$other_repo" && git init -q )
  : > "$other_repo/.claude/tokens.env"
  ( cd "$other_repo" && HOME="$H" GIT_CONFIG_GLOBAL="$G" git check-ignore -q .claude/tokens.env ); rc=$?
  chk "normalized relative global ignore works from another repository" "0" "$rc"
  rm -rf "$H"

  echo "-- happy: installer presents the portable wallet workflow"
  H="$(mktemp -d)"; G="$H/.gitconfig"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/zsh bash install.sh 2>&1)"; rc=$?
  chk "portable wallet onboarding install rc=0" "0" "$rc"
  chk_has "installer names the portable wallet" "휴대용 Claude 계정 지갑" "$cap"
  chk_has "installer onboarding includes status" "cct status" "$cap"
  chk_has "installer onboarding includes doctor" "cct doctor" "$cap"
  chk_has "installer explains manual account selection" "cct <라벨>" "$cap"
  chk_has "installer explains no repeated OAuth login" "OAuth 재로그인 없이" "$cap"
  chk_not_has "installer output drops old switcher branding" "계정 스위처" "$cap"
  chk_not_has "shell rc comment drops old switcher branding" "계정 스위처" "$(cat "$H/.zshrc")"
  chk_has "shell rc comment names the portable wallet" "휴대용 Claude 계정 지갑(cct)" "$(cat "$H/.zshrc")"
  rm -rf "$H"
}

# -------------------------------------------------------------------------
test_cct(){
  echo "== cct.sh behavior =="
  # cct.sh targets interactive bash/zsh (no `set -u`); run this section without -u
  # so unbound-positional reads (e.g. bare `cct` with no label) behave as in real use.
  set +u
  local sb cap rc
  sb="$(mktemp -d)"; mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_STICKY=0   # 이 섹션은 비고정(inline) 동작 검증
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  _cct_system(){ command "$@"; }

  add_tok good "sk-good" >/dev/null 2>&1
  add_tok bad "sk-BAD" >/dev/null 2>&1

  echo "-- C#1/M4: strict lowercase label validation"
  cct add 'a@b' >/dev/null 2>&1; chk "a@b rejected -> 2" "2" "$?"
  cct add '가나' >/dev/null 2>&1; chk "Hangul rejected -> 2" "2" "$?"
  cct add '' >/dev/null 2>&1; chk "empty label -> 2" "2" "$?"
  cct add '---' >/dev/null 2>&1; chk "all-dash (empty key) rejected -> 2" "2" "$?"
  cct add 'a-b' >/dev/null 2>&1; chk "dash label rejected -> 2" "2" "$?"
  cct add '-foo' >/dev/null 2>&1; chk "leading-dash label rejected -> 2" "2" "$?"
  cct add 'Work' >/dev/null 2>&1; chk "uppercase label rejected -> 2" "2" "$?"
  cct add 'Help' >/dev/null 2>&1; chk "case-variant reserved label rejected -> 2" "2" "$?"

  echo "-- C#1/M4: same-label refresh"
  add_tok work "sk-work1" >/dev/null 2>&1; chk "work accepted -> 0" "0" "$?"
  add_tok work "sk-work3" >/dev/null 2>&1; chk "same-label refresh silent -> rc 0" "0" "$?"
  chk "refreshed: token now sk-work3" "sk-work3" "$(_cct_envtok CCT_TOKEN_WORK)"

  echo "-- C#1/M4: invalid run/usage labels are rejected instead of aliasing existing keys"
  printf 'CCT_TOKEN_AB=sk-ab1\n' >> "$CCT_ENV_FILE"
  cap="$(cct 'a@b' 2>&1 >/dev/null)"; rc=$?
  chk "invalid run label -> 2" "2" "$rc"
  case "$cap" in *"tok=[sk-ab1]"*) chk "invalid run did not inject normalized token" "y" "n" ;; *) chk "invalid run did not inject normalized token" "y" "y" ;; esac
  cct usage 'a@b' >/dev/null 2>&1; chk "invalid usage label -> 2" "2" "$?"

  echo "-- C#1 (d): cct ls shows no phantom label from annotation"
  cap="$(cct ls 2>&1)"
  chk "ls has no cctlabel phantom" "0" "$(printf '%s' "$cap" | grep -c 'cctlabel')"
  chk_has "ls lists work" "cct work" "$cap"

  echo "-- M3: reserved-subcommand labels rejected; 비예약어 라벨은 허용"
  cct add check >/dev/null 2>&1; chk "add check -> 2" "2" "$?"
  cct add who >/dev/null 2>&1; chk "add who -> 2" "2" "$?"
  cct add help >/dev/null 2>&1; chk "add help -> 2" "2" "$?"
  cct add use >/dev/null 2>&1; chk "add use -> 2 (use 는 서브커맨드 예약어)" "2" "$?"
  add_tok pick "sk-pick" >/dev/null 2>&1; chk "add pick -> 0" "0" "$?"
  cap="$(cct pick 2>&1 >/dev/null)"; chk_has "cct pick injects sk-pick" "tok=[sk-pick]" "$cap"

  echo "-- N3: CRLF token still triggers duplicate warning"
  cap="$(printf '%s\r\n' "sk-good" | cct add dupacct 2>&1)"
  chk_has "CRLF dup warning fires" "토큰과 동일" "$cap"

  echo "-- C#3: bare cct injects the default-label setup-token; never the ambient token or keychain"
  export CCT_DEFAULT_LABEL=pick
  export CLAUDE_CODE_OAUTH_TOKEN="SENTINEL-AMBIENT"
  cap="$(cct 2>&1 >/dev/null)"
  case "$cap" in *SENTINEL-AMBIENT*) chk "ambient token did NOT reach claude" "y" "n" ;; *) chk "ambient token did NOT reach claude" "y" "y" ;; esac
  chk_has "bare cct injected default-label token" "tok=[sk-pick]" "$cap"
  chk "parent shell still has sentinel" "SENTINEL-AMBIENT" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  unset CLAUDE_CODE_OAUTH_TOKEN
  cap="$(CCT_DEFAULT_LABEL=nosuchdefault cct 2>&1 >/dev/null)"; rc=$?
  chk "missing default-label token -> rc 1 (no keychain fallback)" "1" "$rc"

  echo "-- C#4: --dangerously-skip-permissions opt-out + extra flags"
  cap="$(cct 2>&1 >/dev/null)"; chk_has "default has skip-permissions" "--dangerously-skip-permissions" "$cap"
  cap="$(CCT_SKIP_PERMS=0 cct 2>&1 >/dev/null)"
  case "$cap" in *--dangerously-skip-permissions*) chk "SKIP_PERMS=0 removes flag" "y" "n";; *) chk "SKIP_PERMS=0 removes flag" "y" "y";; esac
  cap="$(CCT_CLAUDE_FLAGS='--foo --bar' cct 2>&1 >/dev/null)"
  chk_has "CCT_CLAUDE_FLAGS adds --foo" "--foo" "$cap"
  chk_has "CCT_CLAUDE_FLAGS adds --bar" "--bar" "$cap"
  unset CCT_DEFAULT_LABEL

  echo "-- C#5: labeled setup-token sessions suppress web-only feature calls by default"
  # shellcheck disable=SC2031
  export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1
  export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
  # shellcheck disable=SC2031
  export CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1
  # shellcheck disable=SC2031
  export DISABLE_TELEMETRY=1   # 구버전 cct 가 export 하던 잔재 시뮬레이션
  cap="$(cct pick 2>&1 >/dev/null)"
  # 7번째 필드(NONESSENTIAL)=<unset> 는 마이그레이션 회귀 검증: 부모 셸이 구버전 잔재로
  # NONESSENTIAL=1 을 export(L512)했어도 기본 라벨 실행은 자식으로 상속시키지 않고 unset 한다.
  # 2번째 필드(DISABLE_TELEMETRY)=<unset>: Claude Code 기능 플래그 평가를 끄므로 export 하지 않고,
  # 부모 셸의 구버전 잔재도 상속시키지 않는다.
  chk_has "labeled run disables web-only feature calls" "web=[1,<unset>,1,1,1,1,<unset>]" "$cap"
  cap="$(CCT_DISABLE_WEB_FEATURES=0 cct pick 2>&1 >/dev/null)"
  chk_has "CCT_DISABLE_WEB_FEATURES=0 opt-out" "web=[<unset>,<unset>,<unset>,<unset>,<unset>,<unset>,<unset>]" "$cap"
  chk "opt-out preserves parent web disables" "1,1,1" \
    "${CLAUDE_CODE_DISABLE_ADVISOR_TOOL:-<unset>},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-<unset>},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH:-<unset>}"

  echo "-- H2: update path leaves tokens.env at mode 600"
  chk "tokens.env mode 600" "600" "$(stat -c '%a' "$CCT_ENV_FILE" 2>/dev/null || stat -f '%Lp' "$CCT_ENV_FILE")"

  echo "-- N5: write failure -> rc 1 and NO success line"
  local bad="$sb/locked"; mkdir -p "$bad"; chmod 000 "$bad"
  cap="$(CCT_ENV_FILE="$bad/tokens.env" sh -c 'true'; printf '%s\n' "sk-x" | CCT_ENV_FILE="$bad/tokens.env" cct add failacct 2>&1)"; rc=$?
  chmod 755 "$bad"
  chk "write failure rc=1" "1" "$rc"
  case "$cap" in *완료*) chk "no success line on failure" "y" "n";; *) chk "no success line on failure" "y" "y";; esac

  echo "-- backward-compat: legacy tokens.env (no annotation, empty key) still works"
  local sb2; sb2="$(mktemp -d)"
  printf 'CCT_TOKEN_LEGACY=legacytok\nCCT_TOKEN_=orphantok\n' > "$sb2/tokens.env"
  cap="$(CCT_ENV_FILE="$sb2/tokens.env" cct legacy 2>&1 >/dev/null)"
  chk_has "legacy label still selectable" "tok=[legacytok]" "$cap"
  cap="$(CCT_ENV_FILE="$sb2/tokens.env" cct ls 2>&1)"
  chk_has "legacy label listed" "cct legacy" "$cap"
}

# -------------------------------------------------------------------------
# Edge cases + cross-shell smoke (install tilde expansion, zsh sourcing).
test_extra(){
  echo "== edge + cross-shell =="
  local H G rc out sbz fp_token fp_stdin
  export CCT_STICKY=0   # 크로스셸 스모크도 비고정(inline) 기준
  echo "-- install.sh H1: stored ~-path core.excludesfile is tilde-expanded (not literal)"
  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/sub"
  local tilde_path
  tilde_path="$(printf '\176/%s' 'sub/ig')"
  HOME="$H" GIT_CONFIG_GLOBAL="$G" git config --global core.excludesfile "$tilde_path"
  ( cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash bash install.sh ) >/dev/null 2>&1; rc=$?
  chk "installer rc=0" "0" "$rc"
  chk "tilde path expanded to HOME/sub/ig" "yes" "$([ -f "$H/sub/ig" ] && echo yes || echo no)"
  chk "no literal ~ dir leaked into repo" "no" "$([ -e "$REPO/~" ] && echo yes || echo no)"

  echo "-- bash set -u smoke: bare cct and cct usage --all do not read unbound positional args"
  sbz="$(mktemp -d)"; mk_shim "$sbz/bin"
  printf 'CCT_TOKEN_MAIN=sk-uenv\n' > "$sbz/u.env"
  out="$(PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/u.env" bash -uc ". '$REPO/cct.sh'; cct" 2>&1)"; rc=$?
  chk "bash set -u: bare cct -> 0" "0" "$rc"
  chk_has "bash set -u: bare cct injects default-label token" "tok=[sk-uenv]" "$out"
  out="$(PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/empty.env" bash -uc ". '$REPO/cct.sh'; cct usage --all" 2>&1)"; rc=$?
  chk "bash set -u: cct usage --all, 등록 계정 0개 -> 0" "0" "$rc"
  chk_has "bash set -u: cct usage --all reports empty" "등록된 계정 없음" "$out"

  echo "-- bash set -e + pipefail smoke: expected misses still print diagnostics"
  sbz="$(mktemp -d)"; mk_shim "$sbz/bin"
  out="$(PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/e.env" bash -e -o pipefail -c ". '$REPO/cct.sh'; cct nosuch" 2>&1)"; rc=$?
  chk "bash set -e pipefail: missing run -> 1" "1" "$rc"
  chk_has "bash set -e pipefail: missing run prints token error" "토큰 없음" "$out"
  printf 'CCT_TOKEN_GOOD=sk-good\n' > "$sbz/e.env"
  printf '#!/bin/sh\ncat > /dev/null\nexit 7\n' > "$sbz/bin/curl"; chmod 700 "$sbz/bin/curl"
  out="$(PATH="$sbz/bin:/usr/bin:/bin" CCT_ENV_FILE="$sbz/e.env" bash -e -o pipefail -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage --all; echo reached" 2>&1)"; rc=$?
  chk "bash set -e pipefail: failed probe -> 0" "0" "$rc"
  chk_has "bash set -e pipefail: failed probe prints diagnostic" "응답 실패" "$out"
  chk_has "bash set -e pipefail: caller goes on after usage --all" "reached" "$out"
  out="$(printf 'sk-first\n' | PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/new.env" bash -e -o pipefail -c ". '$REPO/cct.sh'; cct add first >/dev/null; cct first" 2>&1)"; rc=$?
  chk "bash set -e pipefail: first add and run -> 0" "0" "$rc"
  chk_has "bash set -e pipefail: first add injects token" "tok=[sk-first]" "$out"

  echo "-- usage --all sends Authorization only through curl stdin"
  sbz="$(mktemp -d)"; mkdir "$sbz/bin"
  fp_token="fixture-fp-secret"
  write_account_fixture "$sbz/tokens.env" \
    "CCT_TOKEN_ALPHA=$fp_token" \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  cat > "$sbz/bin/curl" <<'SHIM'
#!/bin/sh
printf '%s\n' "$@" > "$CCT_CURL_ARGV"
cat > "$CCT_CURL_STDIN"
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-7d-reset: 7d-window' \
  'anthropic-ratelimit-unified-5h-reset: 5h-window' \
  'anthropic-ratelimit-unified-5h-utilization: 0.25'
SHIM
  chmod 700 "$sbz/bin/curl"
  out="$(PATH="$sbz/bin:/usr/bin:/bin" CCT_ENV_FILE="$sbz/tokens.env" \
    CCT_CURL_ARGV="$sbz/curl.argv" CCT_CURL_STDIN="$sbz/curl.stdin" \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage --all" 2>&1)"; rc=$?
  fp_stdin="$(cat "$sbz/curl.stdin" 2>/dev/null)"
  chk "usage fake request -> 0" "0" "$rc"
  chk_not_has "usage token absent from curl argv" "$fp_token" "$(cat "$sbz/curl.argv" 2>/dev/null)"
  chk_not_has "usage token absent from output" "$fp_token" "$out"
  chk "usage Authorization arrives only on stdin" "Authorization: Bearer $fp_token" "$fp_stdin"
  chk_has "usage uses curl stdin header file" "@-" "$(cat "$sbz/curl.argv" 2>/dev/null)"
  chk_has "usage output shows the window" " 25%" "$out"
  chk_not_has "usage output hides the org id" "org12345" "$out"
  rm -rf "$sbz"

  if command -v zsh >/dev/null 2>&1; then
    echo "-- zsh smoke: cct.sh sources and runs under zsh (exercises zsh-only branches)"
    sbz="$(mktemp -d)"; mk_shim "$sbz/bin"
    printf 'CCT_TOKEN_MAIN=sk-z0\n' > "$sbz/t.env"
    printf '#!/bin/sh\ncat > /dev/null\nprintf "%%s\\n" "HTTP/1.1 200 OK" "anthropic-organization-id: org1" "anthropic-ratelimit-unified-5h-utilization: 0.25"\n' > "$sbz/bin/curl"; chmod 700 "$sbz/bin/curl"
    chk "zsh -n parses cct.sh" "0" "$(zsh -n "$REPO/cct.sh" >/dev/null 2>&1; echo $?)"
    out="$(PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/t.env" CCT_CLAUDE_FLAGS='--za --zb' zsh -c "set +u; . '$REPO/cct.sh'; cct" 2>&1)"
    chk_has "zsh: skip-perms flag present" "--dangerously-skip-permissions" "$out"
    chk_has "zsh: CCT_CLAUDE_FLAGS split (--za)" "--za" "$out"
    chk_has "zsh: CCT_CLAUDE_FLAGS split (--zb)" "--zb" "$out"
    out="$(PATH="$sbz/bin:$PATH" CCT_ENV_FILE="$sbz/t.env" zsh -c "set +u; . '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; printf 'sk-z\n' | cct add zlabel >/dev/null 2>&1; cct usage zlabel" 2>&1)"
    chk_has "zsh: add+usage works" "zlabel 5h [█████" "$out"
  else
    echo "-- zsh smoke skipped (no zsh)"
  fi
}

# -------------------------------------------------------------------------
# sticky 활성 프로필 (cct <라벨> 기억 → 그냥 claude/새 셸도 같은 계정).
test_sticky(){
  echo "== sticky 활성 프로필 =="
  set +u
  local sb cap
  sb="$(mktemp -d)"; mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active"
  unset CCT_STICKY CLAUDE_CODE_OAUTH_TOKEN   # 기본 sticky ON
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  add_tok good "sk-good" >/dev/null 2>&1
  add_tok other "sk-other" >/dev/null 2>&1

  echo "-- cct <라벨> 가 활성 프로필을 저장하고 현재 셸에 export 한다"
  cct good >/dev/null 2>&1
  chk "active file == good" "good" "$(cat "$sb/active" 2>/dev/null)"
  chk "현재 셸에 토큰 export" "sk-good" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk_has "cct active 표시" "활성 계정: good" "$(cct active 2>&1)"
  chk_has "이후 그냥 claude 가 활성 토큰 사용" "tok=[sk-good]" "$(claude 2>&1)"

  echo "-- Site A: 구버전 잔재 NONESSENTIAL 은 in-shell sticky 라벨 실행에서 unset + NEW export"
  export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1   # 구버전 cct 가 sticky 로 상속시킨 잔재 시뮬레이션
  export DISABLE_TELEMETRY=1   # 구버전 cct 가 export 하던 잔재 시뮬레이션
  cct good >/dev/null 2>&1   # 명령치환 아닌 현재 셸 실행 → _cct_apply_env 가 harness 셸을 변경
  chk "Site A: 라벨 실행이 NONESSENTIAL 잔재를 harness 셸에서 해제" "" "${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-}"
  # shellcheck disable=SC2031
  chk "Site A: 라벨 실행이 DISABLE_TELEMETRY 잔재를 지우고 NEW 3종을 harness 셸에 남김" "<unset>,1,1,1" \
    "${DISABLE_TELEMETRY:-<unset>},${DISABLE_ERROR_REPORTING:-<unset>},${DISABLE_BUG_COMMAND:-<unset>},${DISABLE_FEEDBACK_COMMAND:-<unset>}"
  chk_has "Site A: 자식 claude 는 NONESSENTIAL 상속 없이(7번째 <unset>) NEW 관측" \
    "web=[1,<unset>,1,1,1,1,<unset>]" "$(claude 2>&1)"

  echo "-- 새 셸(source)도 활성 프로필 자동 로드"
  cap="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" bash -c ". '$REPO/cct.sh'; claude" 2>&1)"
  chk_has "새 셸: 자동 로드된 토큰으로 claude" "tok=[sk-good]" "$cap"

  echo "-- cct <다른라벨> 로 전환 + 라벨없는 cct 는 활성을 따른다"
  cct other >/dev/null 2>&1
  chk "active file == other" "other" "$(cat "$sb/active" 2>/dev/null)"
  chk_has "전환 후 claude 가 새 토큰" "tok=[sk-other]" "$(claude 2>&1)"
  chk_has "bare cct 가 활성(other) 사용" "tok=[sk-other]" "$(cct 2>&1)"

  echo "-- cct refresh 가 디스크 활성 라벨을 현재 셸에 재적용 (다른 터미널 전환 동기화)"
  printf 'good\n' > "$sb/active"   # 다른 터미널이 good 으로 전환했다고 가정
  cct refresh >/dev/null 2>&1
  chk "refresh 후 현재 셸 토큰 == good" "sk-good" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "refresh 후 ANTHROPIC 미러 == good" "sk-good" "${ANTHROPIC_OAUTH_TOKEN:-}"
  chk_has "이후 그냥 claude 가 갱신된 토큰 사용" "tok=[sk-good]" "$(claude 2>&1)"
  chk "refresh 사용법 오류 rc=2" "2" "$(cct refresh extra >/dev/null 2>&1; echo $?)"

  echo "-- cct off 로 해제 (파일 삭제 + 현재 셸 env 해제)"
  # 라벨 실행은 DISABLE_TELEMETRY 를 export 하지 않으므로, off 가 지우는지 보려면 직접 심는다.
  export DISABLE_TELEMETRY=stale
  cct off >/dev/null 2>&1
  chk "active 파일 제거" "no" "$([ -e "$sb/active" ] && echo yes || echo no)"
  chk "현재 셸 토큰 해제" "" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "현재 셸 ANTHROPIC 미러 해제" "" "${ANTHROPIC_OAUTH_TOKEN:-}"
  # off 는 비필수 웹 차단 플래그(앞선 cct 실행이 export 한 3종)와 위에서 심은 DISABLE_TELEMETRY 를 해제한다.
  # shellcheck disable=SC2031
  chk "off: DISABLE_TELEMETRY 해제" "" "${DISABLE_TELEMETRY+set}"
  # shellcheck disable=SC2031
  chk "off: DISABLE_ERROR_REPORTING 해제" "" "${DISABLE_ERROR_REPORTING:-}"
  # shellcheck disable=SC2031
  chk "off: DISABLE_BUG_COMMAND 해제" "" "${DISABLE_BUG_COMMAND:-}"
  # shellcheck disable=SC2031
  chk "off: DISABLE_FEEDBACK_COMMAND 해제" "" "${DISABLE_FEEDBACK_COMMAND:-}"

  echo "-- 활성 없음에서 cct refresh 는 현재 셸 env 를 해제"
  export CLAUDE_CODE_OAUTH_TOKEN="sk-stale"
  export ANTHROPIC_OAUTH_TOKEN="sk-stale"
  # shellcheck disable=SC2031
  export DISABLE_TELEMETRY=stale DISABLE_ERROR_REPORTING=stale DISABLE_BUG_COMMAND=stale DISABLE_FEEDBACK_COMMAND=stale
  cct refresh >/dev/null 2>&1
  chk "refresh: 활성 없음 → 잔존 토큰 해제" "" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "refresh: 활성 없음 → ANTHROPIC 미러 해제" "" "${ANTHROPIC_OAUTH_TOKEN:-}"
  # refresh 도 활성 없음이면 NEW 4종 비필수 웹 차단 플래그를 해제한다.
  chk "refresh 해제: DISABLE_TELEMETRY 클리어" "" "${DISABLE_TELEMETRY:-}"
  chk "refresh 해제: DISABLE_ERROR_REPORTING 클리어" "" "${DISABLE_ERROR_REPORTING:-}"
  chk "refresh 해제: DISABLE_BUG_COMMAND 클리어" "" "${DISABLE_BUG_COMMAND:-}"
  chk "refresh 해제: DISABLE_FEEDBACK_COMMAND 클리어" "" "${DISABLE_FEEDBACK_COMMAND:-}"

  echo "-- gjc 연동 가드 (CCT_GJC_DB 픽스처)"
  if [ -x /usr/bin/sqlite3 ] || [ -x /bin/sqlite3 ]; then   # 가드와 동일한 _cct_system 해석 기준
    gdb="$sb/gjc-agent.db"
    _cct_system sqlite3 "$gdb" "CREATE TABLE auth_credentials (provider TEXT, disabled_cause TEXT);
INSERT INTO auth_credentials VALUES ('anthropic', NULL);
INSERT INTO auth_credentials VALUES ('anthropic', 'logout');
INSERT INTO auth_credentials VALUES ('openai', NULL);"
    chk_has "gjc guard: 활성 anthropic 1건 경고" "1건" "$(CCT_GJC_WARN=1 CCT_GJC_DB="$gdb" _cct_gjc_guard 2>&1)"
    chk "gjc guard: CCT_GJC_WARN=0 이면 침묵" "" "$(CCT_GJC_DB="$gdb" _cct_gjc_guard 2>&1)"
    chk "gjc guard: DB 없으면 침묵" "" "$(CCT_GJC_WARN=1 CCT_GJC_DB="$sb/no-such.db" _cct_gjc_guard 2>&1)"
    chk "gjc guard: 경고여도 rc=0" "0" "$(CCT_GJC_WARN=1 CCT_GJC_DB="$gdb" _cct_gjc_guard >/dev/null 2>&1; echo $?)"
    : > "$sb/-cmd"   # 옵션 오인 유도용 파일 — 실제 파일이 있어도 '-' 경로는 거부돼야 한다
    chk "gjc guard: '-' 시작 경로는 파일이 있어도 침묵" "" \
      "$(cd "$sb" && CCT_GJC_WARN=1 CCT_GJC_DB=-cmd _cct_gjc_guard 2>&1)"
    chk "gjc guard: 잠긴/깨진 DB 도 침묵" "" \
      "$(printf 'not-a-sqlite-db' > "$sb/broken.db"; CCT_GJC_WARN=1 CCT_GJC_DB="$sb/broken.db" _cct_gjc_guard 2>&1)"
  else
    echo "  (시스템 sqlite3 없음 → gjc guard 픽스처 생략)"
  fi

  echo "-- cct-token.sh 브릿지 (aside 등 외부 도구의 활성 계정 추종)"
  printf 'CCT_TOKEN_BR1=sk-bridge-material\n#cctlabel:CCT_TOKEN_BR1=br1\n' > "$sb/bridge-tokens.env"
  chmod 600 "$sb/bridge-tokens.env"
  printf 'br1\n' > "$sb/bridge-active"
  chk "bridge: 활성 라벨 토큰 출력" "sk-bridge-material" \
    "$(CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh")"
  chk "bridge: 활성 없음 → 무출력 rc=1" "rc=1 out=[]" \
    "$(out="$(CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/no-active" sh "$REPO/cct-token.sh" 2>/dev/null)"; printf 'rc=%s out=[%s]' "$?" "$out")"
  printf 'BAD LABEL!\n' > "$sb/bridge-active-bad"
  chk "bridge: 비정상 라벨 → 무출력 rc=1" "rc=1 out=[]" \
    "$(out="$(CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active-bad" sh "$REPO/cct-token.sh" 2>/dev/null)"; printf 'rc=%s out=[%s]' "$?" "$out")"
  printf 'br2\n' > "$sb/bridge-active2"
  chk "bridge: 토큰 없는 라벨 → 무출력 rc=1" "rc=1 out=[]" \
    "$(out="$(CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active2" sh "$REPO/cct-token.sh" 2>/dev/null)"; printf 'rc=%s out=[%s]' "$?" "$out")"
  # 결함 회귀: CCT_ACTIVE_FILE 미지정 시 본체(_cct_active_file)와 동일하게
  # 지갑(CCT_ENV_FILE)의 부모 디렉터리에 있는 형제 cct-active 를 봐야 한다.
  # (하드코딩 $HOME/.claude/cct-active 는 CCT_ENV_FILE 만 커스텀한 환경에서 엉뚱한 파일을 본다.)
  printf 'br1\n' > "$sb/cct-active"
  chk "bridge: CCT_ACTIVE_FILE 미지정 → 지갑 옆 cct-active 추종" "sk-bridge-material" \
    "$(unset CCT_ACTIVE_FILE; CCT_ENV_FILE="$sb/bridge-tokens.env" sh "$REPO/cct-token.sh")"
  # 결함 회귀: 라벨 검증은 로케일 무관(LC_ALL=C 고정)이어야 한다. en_US.UTF-8 에서
  # 콜레이션이 a-z 에 대문자를 포함시켜도, 대문자 섞인 'AbC_1' 은 거부돼
  # 토큰(CCT_TOKEN_ABC_1)을 절대 내보내면 안 된다.
  printf 'CCT_TOKEN_ABC_1=sk-locale-should-be-rejected\n' > "$sb/bridge-locale.env"
  chmod 600 "$sb/bridge-locale.env"
  printf 'AbC_1\n' > "$sb/bridge-active-locale"
  chk "bridge: 대문자 라벨은 로케일 무관 거부 (en_US.UTF-8) rc=1" "rc=1 out=[]" \
    "$(out="$(LC_ALL=en_US.UTF-8 CCT_ENV_FILE="$sb/bridge-locale.env" CCT_ACTIVE_FILE="$sb/bridge-active-locale" sh "$REPO/cct-token.sh" 2>/dev/null)"; printf 'rc=%s out=[%s]' "$?" "$out")"

  echo "-- cct-token.sh 장부: 토큰 없이 시각·라벨·출처만, stdout 은 토큰 그대로"
  rm -f "$sb/cct-token-log.jsonl"
  chk "ledger: stdout 은 토큰만" "sk-bridge-material" \
    "$(env -u SSH_CONNECTION CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh")"
  chk_has "ledger: 지갑 옆 장부에 라벨·local" '"label":"br1","from":"local"' "$(cat "$sb/cct-token-log.jsonl" 2>/dev/null)"
  chk_not_has "ledger: 토큰 미기록" "sk-bridge-material" "$(cat "$sb/cct-token-log.jsonl" 2>/dev/null)"
  chk "ledger: mode 600" "600" "$(wallet_mode "$sb/cct-token-log.jsonl" 2>/dev/null)"
  SSH_CONNECTION='100.64.0.2 5000 100.64.0.1 22' CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" >/dev/null
  chk_has "ledger: SSH 출처 IP" '"from":"ssh:100.64.0.2"' "$(tail -n1 "$sb/cct-token-log.jsonl" 2>/dev/null)"
  ORCA_AGENT_SESSION_ID=o1 SSH_CONNECTION='100.64.0.2 5000 100.64.0.1 22' CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" >/dev/null
  chk_has "ledger: Orca 세션이 물려받은 SSH 값은 출처가 아님" '"from":"local"' "$(tail -n1 "$sb/cct-token-log.jsonl" 2>/dev/null)"
  SSH_CONNECTION='x","label":"evil 1 2 3' CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" >/dev/null
  chk "ledger: 이상한 SSH 값도 유효한 JSON" "br1/ssh" \
    "$(python3 -c 'import json,sys; d=json.loads(open(sys.argv[1]).readlines()[-1]); print(d["label"]+"/"+d["from"])' "$sb/cct-token-log.jsonl" 2>&1)"
  chk "ledger: 활성 없음은 기록 안 함" "4" \
    "$(CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/no-active" sh "$REPO/cct-token.sh" >/dev/null 2>&1; wc -l < "$sb/cct-token-log.jsonl" | tr -d ' ')"
  chk "ledger: off 면 기록 안 함" "4" \
    "$(CCT_TOKEN_LOG=off CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" >/dev/null; wc -l < "$sb/cct-token-log.jsonl" | tr -d ' ')"
  chmod 644 "$sb/cct-token-log.jsonl"
  CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" >/dev/null
  chk "ledger: 이미 있던 장부도 600 으로 맞춘다" "600" "$(wallet_mode "$sb/cct-token-log.jsonl" 2>/dev/null)"
  chk "ledger: 기록 실패해도 토큰은 나간다" "sk-bridge-material" \
    "$(CCT_TOKEN_LOG="$sb/no/such/dir/log" CCT_ENV_FILE="$sb/bridge-tokens.env" CCT_ACTIVE_FILE="$sb/bridge-active" sh "$REPO/cct-token.sh" 2>/dev/null)"

  echo "-- CCT_STICKY=0 이면 inline 만 (셸/디스크 미변경)"
  cap="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" CCT_STICKY=0 bash -c ". '$REPO/cct.sh'; cct good >/dev/null 2>&1; echo tok=[\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}]; echo anth=[\${ANTHROPIC_OAUTH_TOKEN:-<unset>}]; [ -e '$sb/active' ] && echo FILE-YES || echo FILE-NO" 2>&1)"
  chk_has "CCT_STICKY=0: 셸에 토큰 안 남음" "tok=[<unset>]" "$cap"
  chk_has "CCT_STICKY=0: 셸에 ANTHROPIC 미러 안 남음" "anth=[<unset>]" "$cap"
  chk_has "CCT_STICKY=0: active 파일 안 생김" "FILE-NO" "$cap"

  echo "-- cct use: claude 실행 없이 활성(sticky) 라벨만 전환"
  rm -f "$sb/active"
  cap="$(CCT_SHIM_LOG="$sb/use-shim.log" cct use good 2>&1)"; rc=$?
  chk "use rc=0" "0" "$rc"
  chk "use 가 활성 파일을 기록" "good" "$(cat "$sb/active" 2>/dev/null)"
  chk "use 활성 파일 mode 600" "600" "$(wallet_mode "$sb/active")"
  chk "use 는 claude 를 실행하지 않는다" "" "$(cat "$sb/use-shim.log" 2>/dev/null)"
  chk_has "use 성공 메시지" "✓ 활성: good" "$cap"
  chk_has "use 가 열린 셸 동기화를 안내" "cct refresh" "$cap"
  chk_not_has "use 출력에 토큰 없음" "sk-good" "$cap"
  # 위는 명령치환(서브셸)이라 export 가 harness 셸에 못 온다. env 검증은 현재 셸 실행으로.
  cct use good >/dev/null 2>&1
  chk "use 가 현재 셸에 토큰 export" "sk-good" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "use 가 ANTHROPIC 미러도 export" "sk-good" "${ANTHROPIC_OAUTH_TOKEN:-}"
  chk_has "use 전환 후 그냥 claude 가 새 토큰 사용" "tok=[sk-good]" "$(claude 2>&1)"
  cct use other >/dev/null 2>&1
  chk "use 재전환이 활성 파일을 교체" "other" "$(cat "$sb/active" 2>/dev/null)"
  chk "use 재전환이 셸 토큰도 교체" "sk-other" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "use 토큰없음 rc=1" "1" "$(cct use nosuchlabel >/dev/null 2>&1; echo $?)"
  chk_has "use 토큰없음 안내" "토큰 없음" "$(cct use nosuchlabel 2>&1 >/dev/null)"
  chk "use 예약어 rc=2" "2" "$(cct use off >/dev/null 2>&1; echo $?)"
  chk "use 인자 없음 rc=2" "2" "$(cct use >/dev/null 2>&1; echo $?)"
  chk "use 인자 2개 rc=2" "2" "$(cct use good extra >/dev/null 2>&1; echo $?)"
  chk "use 라벨 형식 오류 rc=2" "2" "$(cct use 'BAD!' >/dev/null 2>&1; echo $?)"
  chk "use 실패는 활성 상태를 보존" "other" "$(cat "$sb/active" 2>/dev/null)"
  chk "CCT_STICKY=0 이면 use rc=1" "1" "$(CCT_STICKY=0 cct use good >/dev/null 2>&1; echo $?)"
  chk_has "CCT_STICKY=0 use 안내" "CCT_STICKY=0" "$(CCT_STICKY=0 cct use good 2>&1 >/dev/null)"
  chk "CCT_STICKY=0 use 는 활성 파일을 건드리지 않음" "other" "$(cat "$sb/active" 2>/dev/null)"

  echo "-- 잠금 점유 중 use 는 실패하고 활성 상태를 보존한다"
  mkdir "$sb/tokens.env.lock"
  printf '%s %s\n' "$$" "$(date +%s)" > "$sb/tokens.env.lock/owner"
  cap="$(cct use good 2>&1)"; rc=$?
  chk "잠금 점유 use rc=1" "1" "$rc"
  chk "잠금 점유 use 는 활성 보존" "other" "$(cat "$sb/active" 2>/dev/null)"
  chk_not_has "잠금 점유 use 는 성공 메시지 없음" "✓ 활성" "$cap"
  rm -rf "$sb/tokens.env.lock"
  cct off >/dev/null 2>&1   # 이후 테스트를 위해 활성·셸 env 원복
}

# -------------------------------------------------------------------------
test_onboarding(){
  echo "== 온보딩 플래그 자동 보정 =="
  set +u
  local sb cfgdir cfg before
  sb="$(mktemp -d)"; mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active"
  cfgdir="$sb/cfg"; mkdir -p "$cfgdir"; cfg="$cfgdir/.claude.json"
  export CLAUDE_CONFIG_DIR="$cfgdir"
  unset CCT_FIX_ONBOARDING CCT_STICKY CLAUDE_CODE_OAUTH_TOKEN
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  add_tok good "sk-good" >/dev/null 2>&1

  echo "-- hasCompletedOnboarding=false 가 실행 시 true 로 보정된다"
  printf '{"hasCompletedOnboarding": false, "keep": 1}\n' > "$cfg"; chmod 600 "$cfg"
  cct good >/dev/null 2>&1
  chk_has "false → true 보정" '"hasCompletedOnboarding": true' "$(cat "$cfg")"
  chk_has "다른 키 보존" '"keep": 1' "$(cat "$cfg")"
  chk "파일 mode 600 유지" "600" "$(wallet_mode "$cfg")"

  echo "-- 이미 true 면 파일을 건드리지 않는다 (바이트 불변)"
  printf '{"hasCompletedOnboarding": true}\n' > "$cfg"
  before="$(wallet_sha "$cfg")"
  cct good >/dev/null 2>&1
  chk "이미 true: 바이트 불변" "$before" "$(wallet_sha "$cfg")"

  echo "-- CCT_FIX_ONBOARDING=0 이면 보정하지 않는다"
  printf '{"hasCompletedOnboarding": false}\n' > "$cfg"
  before="$(wallet_sha "$cfg")"
  export CCT_FIX_ONBOARDING=0
  cct good >/dev/null 2>&1
  unset CCT_FIX_ONBOARDING
  chk "knob off: 불변" "$before" "$(wallet_sha "$cfg")"

  echo "-- 설정 파일이 없으면 조용히 통과하고 만들지 않는다"
  rm -f "$cfg"
  cct good >/dev/null 2>&1
  chk "부재: 파일 안 생김" "no" "$([ -e "$cfg" ] && echo yes || echo no)"

  echo "-- 깨진 JSON 은 그대로 보존된다"
  printf '{broken\n' > "$cfg"
  before="$(wallet_sha "$cfg")"
  cct good >/dev/null 2>&1
  chk "깨진 JSON: 불변" "$before" "$(wallet_sha "$cfg")"

  echo "-- symlink 설정 파일은 건드리지 않는다 (링크 유지·원본 불변)"
  printf '{"hasCompletedOnboarding": false}\n' > "$sb/real.json"
  before="$(wallet_sha "$sb/real.json")"
  ln -sf "$sb/real.json" "$cfg"
  cct good >/dev/null 2>&1
  chk "symlink: 원본 바이트 불변" "$before" "$(wallet_sha "$sb/real.json")"
  chk "symlink 유지" "yes" "$([ -L "$cfg" ] && echo yes || echo no)"

  unset CLAUDE_CONFIG_DIR
}

# -------------------------------------------------------------------------
test_usage(){
  echo "== cct usage (구독 사용량 표시) =="
  set +u
  local sb out rc tok_secret
  sb="$(mktemp -d)"; mkdir "$sb/bin"
  tok_secret="fixture-usage-secret"
  write_account_fixture "$sb/tokens.env" \
    "CCT_TOKEN_ALPHA=$tok_secret" \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=fixture-usage-beta' \
    '#cctlabel:CCT_TOKEN_BETA=beta'
  # 고정 응답 curl 심: now=1000000000 기준 5h reset +5000s(1h23m), 7d reset +135000s(1d13h)
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
printf '%s\n' "$@" > "$CCT_CURL_ARGV"
cat > "$CCT_CURL_STDIN"
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: 0.25' \
  'anthropic-ratelimit-unified-5h-reset: 1000005000' \
  'anthropic-ratelimit-unified-5h-status: allowed' \
  'anthropic-ratelimit-unified-7d-utilization: 0.505' \
  'anthropic-ratelimit-unified-7d-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d-status: allowed' \
  'anthropic-ratelimit-unified-7d_oi-utilization: 0.69' \
  'anthropic-ratelimit-unified-7d_oi-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d_oi-status: allowed'
SHIM
  chmod 700 "$sb/bin/curl"

  echo "-- 라벨 지정: 5h/7d/7f 사용률·리셋·남은시간 렌더 (고정 now, TZ=UTC)"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_CURL_ARGV="$sb/curl.argv" CCT_CURL_STDIN="$sb/curl.stdin" \
    TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"; rc=$?
  chk "usage alpha rc=0" "0" "$rc"
  chk_has "5h 게이지 5칸+25%" "5h [█████░░░░░░░░░░░░░░░]  25%" "$out"
  chk_has "7d 게이지 10칸+51% (반올림)" "7d [██████████░░░░░░░░░░]  51%" "$out"
  chk_has "5h 남은시간" "초기화 1h23m 후" "$out"
  chk_has "7d 남은시간" "초기화 1d13h 후" "$out"
  chk_has "5h 리셋 시각만(HH:MM, UTC)" "(03:10)" "$out"
  chk_has "7d 리셋 날짜+시각(UTC)" "(09-10 15:16)" "$out"
  chk_has "7f(프리미엄) 게이지 14칸+69%" "7f [██████████████░░░░░░]  69%" "$out"
  chk_has "7f 남은시간" "초기화 1d13h 후" "$out"
  chk_not_has "토큰이 출력에 없다" "$tok_secret" "$out"
  chk_not_has "토큰이 curl argv에 없다" "$tok_secret" "$(cat "$sb/curl.argv" 2>/dev/null)"
  chk "토큰은 curl stdin으로만" "Authorization: Bearer $tok_secret" "$(cat "$sb/curl.stdin" 2>/dev/null)"
  chk_has "프로브는 출력 1토큰만 요청한다" '"max_tokens":1,' "$(cat "$sb/curl.argv" 2>/dev/null)"

  echo "-- 쉼표-소수 로케일에서도 사용률이 0%로 뭉개지지 않는다 (레드팀 로케일 회귀)"
  if locale -a 2>/dev/null | grep -qi '^de_DE.UTF-8$'; then
    out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
      LC_ALL=de_DE.UTF-8 \
      bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"
    chk_has "de_DE 로케일: 5h 25% 유지" "]  25%" "$out"
    chk_has "de_DE 로케일: 7d 51% 유지" "]  51%" "$out"
  else
    echo "  (de_DE.UTF-8 로케일 없음 — 함수 단위로 대체 검증)"
    chk "de_DE 없음: pct 함수 LC_ALL 강제" "51%" "$(LC_ALL=C bash -c ". '$REPO/cct.sh'; _cct_usage_pct 0.505")"
  fi
  chk "비숫자 사용률 → - (0% 위장 방지)" "-" "$(bash -c ". '$REPO/cct.sh'; _cct_usage_pct abc")"
  chk "다중 점 사용률 → - (120% 위장 방지)" "-" "$(bash -c ". '$REPO/cct.sh'; _cct_usage_pct 1.2.3")"
  chk "점 단독 사용률 → -" "-" "$(bash -c ". '$REPO/cct.sh'; _cct_usage_pct .")"

  echo "-- 선행 0 reset 헤더가 8진수로 오해석되지 않는다 (레드팀 항목3 회귀)"
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: 0.25' \
  'anthropic-ratelimit-unified-5h-reset: 0900005000' \
  'anthropic-ratelimit-unified-7d-utilization: 0.5' \
  'anthropic-ratelimit-unified-7d-reset: 0000005000'
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"; rc=$?
  chk "선행0 reset: rc=0 (에러 없음)" "0" "$rc"
  chk_not_has "선행0 reset: octal 에러 없음" "value too great for base" "$out"
  chk_not_has "선행0 reset: base 에러 문구 없음" "error token" "$out"

  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: 0.25' \
  'anthropic-ratelimit-unified-5h-reset: 1000005000' \
  'anthropic-ratelimit-unified-5h-status: allowed' \
  'anthropic-ratelimit-unified-7d-utilization: 0.505' \
  'anthropic-ratelimit-unified-7d-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d-status: allowed'
SHIM
  chmod 700 "$sb/bin/curl"

  echo "-- 상태 비정상이면 표기, 정상(allowed)이면 생략"
  chk_not_has "allowed 상태 마커 없음" "상태" "$out"
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: 1.0' \
  'anthropic-ratelimit-unified-5h-reset: 1000005000' \
  'anthropic-ratelimit-unified-5h-status: rejected' \
  'anthropic-ratelimit-unified-7d-utilization: 0.9' \
  'anthropic-ratelimit-unified-7d-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d-status: allowed'
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"
  chk_has "rejected 상태 표기" "5h-status:rejected" "$out"
  chk_not_has "7d_oi 헤더 없으면 7f 줄 생략" "7f" "$out"

  echo "-- 프리미엄 프로브 429 → haiku 폴백 + 7f 거부 표시"
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
# 요청 JSON 은 -d 로 argv 에 실린다 — 모델 매칭은 $* 기준
case "$*" in
  *claude-fable-5*|*"You are Claude Code"*)
    printf '%s\n' 'HTTP/1.1 429 ' 'x-should-retry: true'
    ;;
  *)
    printf '%s\n' \
      'HTTP/1.1 200 OK' \
      'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 0.25' \
      'anthropic-ratelimit-unified-5h-reset: 1000005000' \
      'anthropic-ratelimit-unified-7d-utilization: 0.505' \
      'anthropic-ratelimit-unified-7d-reset: 1000135000'
    ;;
esac
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"; rc=$?
  chk "프리미엄 429 폴백 rc=0" "0" "$rc"
  chk_has "폴백: 5h 게이지 유지" "5h [█████░░░░░░░░░░░░░░░]  25%" "$out"
  chk_has "폴백: 7f 거부 표시" "7f 프리미엄 프로브 거부(429)" "$out"

  echo "-- 인자 없음: 활성 라벨 프로브 / 활성 없으면 rc=2"
  printf 'alpha\n' > "$sb/active"; chmod 600 "$sb/active"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage" 2>&1)"; rc=$?
  chk "무인자(활성 alpha) rc=0" "0" "$rc"
  chk_has "무인자: 활성 라벨 표시" "alpha" "$out"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/none" \
    bash -c ". '$REPO/cct.sh'; cct usage" 2>&1)"; rc=$?
  chk "무인자+활성없음 rc=2" "2" "$rc"

  echo "-- --all: 전체 라벨 순회"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage --all" 2>&1)"; rc=$?
  chk "--all rc=0" "0" "$rc"
  chk_has "--all: alpha 포함" "alpha" "$out"
  chk_has "--all: beta 포함" "beta" "$out"
  chk "--all: 빈 줄은 라벨 사이 1개(2라벨)와 중복 알림 앞 1개" "2" "$(printf '%s' "$out" | grep -c '^$')"
  chk "--all: 중복 알림은 맨 끝 한 줄" "  중복 계정: alpha, beta (조직과 7d 초기화 시각 같음)" "$(printf '%s\n' "$out" | tail -n 1)"

  echo "-- --all: 같은 계정에 속한 라벨 알림 (org 와 7d 초기화 시각이 모두 같을 때만)"
  # 토큰마다 "HTTP 코드|org|7d 초기화". 같은 org 라도 7d 가 다르면 팀 요금제의 다른 사람이다.
  write_account_fixture "$sb/dup.env" 'CCT_TOKEN_A1=t-a1' 'CCT_TOKEN_TEAM1=t-team1' 'CCT_TOKEN_A2=t-a2' 'CCT_TOKEN_TEAM2=t-team2' \
    'CCT_TOKEN_B1=t-b1' 'CCT_TOKEN_B2=t-b2' 'CCT_TOKEN_A3=t-a3' 'CCT_TOKEN_NOORG1=t-noorg1' 'CCT_TOKEN_NOORG2=t-noorg2' \
    'CCT_TOKEN_NO7D1=t-no7d1' 'CCT_TOKEN_NO7D2=t-no7d2' 'CCT_TOKEN_DEAD1=t-dead1' 'CCT_TOKEN_DEAD2=t-dead2' \
    'CCT_TOKEN_BUSY1=t-busy1' 'CCT_TOKEN_BUSY2=t-busy2' 'CCT_TOKEN_NONE1=' 'CCT_TOKEN_NONE2=' \
    'CCT_TOKEN_REJ1=t-rej1' 'CCT_TOKEN_REJ2=t-rej2' 'CCT_TOKEN_OVER1=t-over1' 'CCT_TOKEN_OVER2=t-over2' 'CCT_TOKEN_LIM1=t-lim1' 'CCT_TOKEN_LIM2=t-lim2'
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
echo x >> "$DUP_CALLS"
code=200 org= r7=1000135000
case "$(cat)" in
  *t-a[123]) org=orgsecret-aaaa ;;
  *t-b1) org=orgsecret-bbbb r7=1000200000 ;;
  *t-b2) org=orgsecret-bbbb r7=1000200000 ;;
  *t-team1) org=orgsecret-team r7=1000100000 ;;
  *t-team2) org=orgsecret-team r7=1000100060 ;;
  *t-no7d?) org=orgsecret-no7d r7= ;;
  *t-dead?) code=401 org=orgsecret-dead r7= ;;
  *t-busy?) code=529 org=orgsecret-busy r7= ;;
  *t-rej?) code=401 org=orgsecret-rej ;;
  *t-over?) code=529 org=orgsecret-over ;;
  *t-lim?) code=429 org=orgsecret-lim ;;
esac
printf '%s\n' "HTTP/1.1 $code X"
[ -z "$org" ] || printf '%s\n' "anthropic-organization-id: $org"
[ "$code" != 200 ] || printf '%s\n' 'anthropic-ratelimit-unified-5h-utilization: 0.25' 'anthropic-ratelimit-unified-5h-reset: 1000005000'
[ -z "$r7" ] || printf '%s\n' "anthropic-ratelimit-unified-7d-reset: $r7"
SHIM
  chmod 700 "$sb/bin/curl"
  local sh want
  for sh in /bin/bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || continue
    # shellcheck disable=SC2016  # 안쪽 셸이 푼다
    dup_run(){ : > "$sb/dup.calls"; env -i HOME="$sb" DUP_CALLS="$sb/dup.calls" PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="${DUP_ENV:-$sb/dup.env}" CCT_PROXY_CONFIG="$sb/none.json" TZ=UTC \
      CCT_USAGE_NOW=1000000000 "$sh" -f -c '. "$1"; _cct_system(){ command "$@"; }; shift; cct usage "$@"' dup "$REPO/cct.sh" "$@" 2>&1; }
    out="$(dup_run --all)"; rc=$?
    chk "[$sh] 중복 알림 rc=0" "0" "$rc"
    want="  중복 계정: a1, a2, a3 (조직과 7d 초기화 시각 같음)
  중복 계정: b1, b2 (조직과 7d 초기화 시각 같음)
  중복 계정: lim1, lim2 (조직과 7d 초기화 시각 같음)"
    chk "[$sh] 같은 계정만 한 줄씩(팀의 다른 사람, org 없음, 7d 없음, 토큰 없음, 7d 가 실려 온 401 과 529 는 빠짐)" "$want" "$(printf '%s\n' "$out" | grep '중복')"
    chk_not_has "[$sh] org 원문은 안 찍음" "orgsecret" "$out"
    # 호출은 라벨당 1회, 200 과 401 이 아니면(429, 529) 폴백 1회 더. 중복 판정이 더한 호출은 없다.
    chk "[$sh] 호출 수 그대로" "27" "$(grep -c x "$sb/dup.calls")"
    chk "[$sh] --json 에는 중복 줄 없음" "23" "$(dup_run --all --json | grep -c '^{"label":')"
    chk_not_has "[$sh] --json 출력 그대로" "중복" "$(dup_run --all --json)"
    chk_not_has "[$sh] 라벨 하나면 견주지 않음" "중복" "$(dup_run a1)"
    printf 'CCT_TOKEN_A1=t-a1\nCCT_TOKEN_B1=t-b1\n' > "$sb/nodup.env"
    chk_not_has "[$sh] 중복이 없으면 아무 말 없음" "중복" "$(DUP_ENV="$sb/nodup.env" dup_run --all)"
    # 사람용 출력이 못 잰 까닭을 가른다
    chk_has "[$sh] 401 은 토큰 거부" "토큰 거부 (401)" "$(dup_run dead1)"
    chk_has "[$sh] 529 는 응답 실패" "응답 실패" "$(dup_run busy1)"
    chk_has "[$sh] 빈 토큰은 토큰 없음" "토큰 없음" "$(dup_run none1)"
  done
  unset -f dup_run

  echo "-- 401 이 아닌 실패는 토큰 탓으로 말하지 않음"
  local code
  for code in 429 403 500 503 529 none; do
    if [ "$code" = none ]; then printf '#!/bin/sh\ncat > /dev/null\nexit 7\n' > "$sb/bin/curl"
    else printf '#!/bin/sh\ncat > /dev/null\nprintf "%%s\\n" "HTTP/1.1 %s X" "anthropic-organization-id: org1"\n' "$code" > "$sb/bin/curl"; fi
    out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha; echo \"human=\$?\"; cct usage --json alpha" 2>&1)"; rc=$?
    chk_has "$code: 사람용 rc=0" "human=0" "$out"
    chk "$code: --json rc=0" "0" "$rc"
    chk_has "$code: 사람용은 응답 실패" "응답 실패" "$out"
    chk_has "$code: --json 은 no_response" '"state":"no_response"' "$out"
    chk_not_has "$code: 토큰 거부라 하지 않음" "거부" "$out"
    chk_not_has "$code: 토큰 무효라 하지 않음" "invalid" "$out"
    chk_not_has "$code: 토큰 없음이라 하지 않음" "토큰 없음" "$out"
  done

  echo "-- 실패 경로: 토큰없음·응답실패·라벨 오류·잉여 인자"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    bash -c ". '$REPO/cct.sh'; printf 'CCT_TOKEN_EMPTY=\n' >> '$sb/tokens.env'; cct usage empty" 2>&1)"; rc=$?
  chk "토큰없음 rc=0 (출력으로만)" "0" "$rc"
  chk_has "토큰없음 표기" "토큰 없음" "$out"
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
exit 7
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"; rc=$?
  chk "응답실패 rc=0" "0" "$rc"
  chk_has "응답실패 표기" "응답 실패" "$out"
  chk "라벨 형식 오류 rc=2" "2" "$(bash -c ". '$REPO/cct.sh'; cct usage 'BAD!'" >/dev/null 2>&1; echo $?)"
  chk "잉여 인자 rc=2" "2" "$(bash -c ". '$REPO/cct.sh'; cct usage a b" >/dev/null 2>&1; echo $?)"
  chk "usage 는 예약어 (add 거부)" "2" "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; printf 'x\n' | cct add usage" >/dev/null 2>&1; echo $?)"

  echo "-- --json: 기계 판독 출력 (대시보드·서버 계약)"
  # 픽스처 curl·고정 now·절대경로 우회 심을 동일 조건으로 묶는다. 실호출은 0회.
  usage_json(){
    PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" TZ=UTC CCT_USAGE_NOW=1000000000 \
      bash -c '. "$1"; _cct_system(){ command "$@"; }; shift; cct usage --json "$@"' \
        cct-json "$REPO/cct.sh" "$@" 2>/dev/null
  }
  printf 'CCT_TOKEN_EMPTYJSON=\n' >> "$sb/tokens.env"
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: 0.25' \
  'anthropic-ratelimit-unified-5h-reset: 1000005000' \
  'anthropic-ratelimit-unified-5h-status: allowed' \
  'anthropic-ratelimit-unified-7d-utilization: 0.505' \
  'anthropic-ratelimit-unified-7d-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d-status: allowed' \
  'anthropic-ratelimit-unified-7d_oi-utilization: 0.69' \
  'anthropic-ratelimit-unified-7d_oi-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d_oi-status: allowed'
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(usage_json alpha)"; rc=$?
  chk "--json alpha rc=0" "0" "$rc"
  chk "--json alpha: 스키마 정확 일치" \
    '{"label":"alpha","state":"ok","org":"org12345","now":1000000000,"probe":{"premium_model":"claude-fable-5","premium_http":200,"denied":null,"fallback":false},"windows":{"5h":{"utilization":0.25,"reset":1000005000,"status":"allowed"},"7d":{"utilization":0.505,"reset":1000135000,"status":"allowed"},"7d_oi":{"utilization":0.69,"reset":1000135000,"status":"allowed"}}}' \
    "$out"
  chk "--json: 라벨당 한 줄" "1" "$(printf '%s\n' "$out" | grep -c .)"
  chk_not_has "--json: 헤더 문구 없음" "구독 사용량" "$out"
  chk_not_has "--json: 게이지 렌더 없음" "█" "$out"
  chk_not_has "--json: 토큰이 출력에 없다" "$tok_secret" "$out"
  chk "--json empty: 토큰없음도 JSON 으로 rc=0" \
    '{"label":"emptyjson","state":"no_token","org":null,"now":1000000000,"probe":null,"windows":null}' \
    "$(usage_json emptyjson)"
  out="$(usage_json --all)"; rc=$?
  chk "--json --all rc=0" "0" "$rc"
  chk "--json --all: 줄 수 = 라벨 수" "$(grep -c '^CCT_TOKEN_' "$sb/tokens.env")" "$(printf '%s\n' "$out" | grep -c .)"
  chk_not_has "--json --all: 헤더 문구 없음" "구독 사용량" "$out"
  chk "--json --all: 라벨 사이 빈 줄 없음" "0" "$(printf '%s' "$out" | grep -c '^$')"
  if command -v python3 >/dev/null 2>&1; then
    chk "--json --all: 줄마다 JSON 파서 통과" "OK" \
      "$(printf '%s\n' "$out" | python3 -c 'import json,sys;[json.loads(l) for l in sys.stdin if l.strip()];print("OK")' 2>/dev/null)"
  else
    echo "  (python3 없음 → JSON 파서 검증 생략)"
  fi

  # 프리미엄 429 → 폴백 프로브. denied 는 코드 문자열, 프리미엄 전용 창은 null.
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
case "$*" in
  *claude-fable-5*|*"You are Claude Code"*)
    printf '%s\n' 'HTTP/1.1 429 ' 'x-should-retry: true'
    ;;
  *)
    printf '%s\n' \
      'HTTP/1.1 200 OK' \
      'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 0.25' \
      'anthropic-ratelimit-unified-5h-reset: 1000005000' \
      'anthropic-ratelimit-unified-7d-utilization: 0.505' \
      'anthropic-ratelimit-unified-7d-reset: 1000135000'
    ;;
esac
SHIM
  chmod 700 "$sb/bin/curl"
  chk "--json: 프리미엄 429 → denied/fallback/7d_oi null" \
    '{"label":"alpha","state":"ok","org":"org12345","now":1000000000,"probe":{"premium_model":"claude-fable-5","premium_http":429,"denied":"429","fallback":true},"windows":{"5h":{"utilization":0.25,"reset":1000005000,"status":null},"7d":{"utilization":0.505,"reset":1000135000,"status":null},"7d_oi":null}}' \
    "$(usage_json alpha)"

  # 손상 값은 전부 null 로 떨어져야 한다 (따옴표 삽입·JSON 문법 위반 차단).
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf '%s\n' \
  'HTTP/1.1 200 OK' \
  'anthropic-organization-id: org123456789' \
  'anthropic-ratelimit-unified-5h-utilization: abc' \
  'anthropic-ratelimit-unified-5h-reset: 0900005000' \
  'anthropic-ratelimit-unified-5h-status: ALLOWED' \
  'anthropic-ratelimit-unified-7d-utilization: 1.2.3' \
  'anthropic-ratelimit-unified-7d-reset: 1000135000' \
  'anthropic-ratelimit-unified-7d-status: allowed_warning'
SHIM
  chmod 700 "$sb/bin/curl"
  out="$(usage_json alpha)"
  chk "--json: 비숫자·다중점·선행0·대문자 status 는 null" \
    '{"label":"alpha","state":"ok","org":"org12345","now":1000000000,"probe":{"premium_model":"claude-fable-5","premium_http":200,"denied":null,"fallback":false},"windows":{"5h":{"utilization":null,"reset":null,"status":null},"7d":{"utilization":null,"reset":1000135000,"status":"allowed_warning"},"7d_oi":null}}' \
    "$out"
  if command -v python3 >/dev/null 2>&1; then
    chk "--json: 손상 헤더에도 파서 통과" "OK" \
      "$(printf '%s\n' "$out" | python3 -c 'import json,sys;[json.loads(l) for l in sys.stdin if l.strip()];print("OK")' 2>/dev/null)"
  fi

  # 무응답(curl 실패) → state no_response, probe 는 프리미엄 기준으로 남는다.
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
exit 7
SHIM
  chmod 700 "$sb/bin/curl"
  chk "--json: 응답실패는 state no_response rc=0" \
    '{"label":"alpha","state":"no_response","org":null,"now":1000000000,"probe":{"premium_model":"claude-fable-5","premium_http":null,"denied":"no_response","fallback":true},"windows":null}' \
    "$(usage_json alpha)"
  chk "--json 응답실패 rc=0" "0" "$(usage_json alpha >/dev/null 2>&1; echo $?)"

  # 401 은 토큰 거부다 - 응답이 없던 것과 다른 상태로 낸다
  cat > "$sb/bin/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf 'HTTP/2 401\r\n\r\n'
SHIM
  chmod 700 "$sb/bin/curl"
  chk_has "--json: 401 은 state token_invalid" '"label":"alpha","state":"token_invalid","org":null' "$(usage_json alpha)"
  chk_has "org 헤더 없는 401 도 사람용은 토큰 거부로" "토큰 거부 (401)" "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"
  # 사용률 창이 하나도 없는 응답은 org 헤더가 있어도 ok 가 아니다. 401 은 다른 모델로 다시 부르지 않는다.
  usage_http(){ # $1 상태 코드
    rm -f "$sb/calls"
    printf '#!/bin/sh\ncat > /dev/null\necho x >> "%s"\nprintf "%%s\\n" "HTTP/1.1 %s X" "anthropic-organization-id: org123456789"\n' "$sb/calls" "$1" > "$sb/bin/curl"
    chmod 700 "$sb/bin/curl"
  }
  usage_http 529
  chk "--json: 창 없는 529 는 no_response" \
    '{"label":"alpha","state":"no_response","org":"org12345","now":1000000000,"probe":{"premium_model":"claude-fable-5","premium_http":529,"denied":"529","fallback":true},"windows":null}' \
    "$(usage_json alpha)"
  chk "529 는 폴백 모델까지 2회" "2" "$(grep -c x "$sb/calls")"
  chk_has "사람용 출력도 실패로" "응답 실패" \
    "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"
  usage_http 403; usage_json alpha >/dev/null
  chk "403 은 모델별 권한일 수 있어 2회" "2" "$(grep -c x "$sb/calls")"
  usage_http 401
  chk_has "401 은 폴백 안 함으로 표시" '"denied":"401","fallback":false' "$(usage_json alpha)"
  chk_has "org 헤더가 있어도 401 은 token_invalid" '"state":"token_invalid","org":"org12345"' "$(usage_json alpha)"
  rm -f "$sb/calls"; usage_json alpha >/dev/null
  chk "401 은 1회만" "1" "$(grep -c x "$sb/calls")"
  chk_has "401 은 사람용 출력에도 토큰 거부로" "토큰 거부 (401)" \
    "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage alpha" 2>&1)"

  chk "--json 라벨 2개 rc=2" "2" "$(usage_json a b >/dev/null 2>&1; echo $?)"
  chk "--json 중복 rc=2" "2" "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" bash -c ". '$REPO/cct.sh'; cct usage --json --json alpha" >/dev/null 2>&1; echo $?)"
  chk "--json 라벨 형식 오류 rc=2" "2" "$(usage_json 'BAD!' >/dev/null 2>&1; echo $?)"
  chk "--all --json 순서 무관 rc=0" "0" "$(PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_USAGE_NOW=1000000000 bash -c ". '$REPO/cct.sh'; _cct_system(){ command \"\$@\"; }; cct usage --all --json" >/dev/null 2>&1; echo $?)"
  rm -rf "$sb"
}

# -------------------------------------------------------------------------
test_wallet(){
  echo "== wallet storage =="
  local sb cap rc before after inode_before inode_after dead_pid now cmd
  sb="$(mktemp -d)"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_STICKY=0
  printf '# user comment\nOTHER=keep\nCCT_TOKEN_ALPHA=sk-alpha-old\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n' > "$CCT_ENV_FILE"
  chmod 640 "$CCT_ENV_FILE"
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  _cct_system(){ command "$@"; }

  echo "-- characterization: existing add/update behavior"
  cap="$(add_tok beta "sk-beta" 2>&1)"; rc=$?
  chk "characterization add rc=0" "0" "$rc"
  chk_has "characterization add stores token" "CCT_TOKEN_BETA=sk-beta" "$(cat "$CCT_ENV_FILE")"
  chk_has "characterization add stores annotation" "#cctlabel:CCT_TOKEN_BETA=beta" "$(cat "$CCT_ENV_FILE")"
  cap="$(add_tok alpha "sk-alpha-new" 2>&1)"; rc=$?
  chk "characterization rotate rc=0" "0" "$rc"
  chk_has "characterization rotate replaces token" "CCT_TOKEN_ALPHA=sk-alpha-new" "$(cat "$CCT_ENV_FILE")"
  chk_has "characterization preserves comments" "# user comment" "$(cat "$CCT_ENV_FILE")"
  chk_has "characterization preserves unrelated lines" "OTHER=keep" "$(cat "$CCT_ENV_FILE")"
  chk "characterization wallet mode 600" "600" "$(stat -c '%a' "$CCT_ENV_FILE" 2>/dev/null || stat -f '%Lp' "$CCT_ENV_FILE")"
  case "$cap" in *sk-alpha-new*) chk "characterization output hides token" "hidden" "exposed" ;; *) chk "characterization output hides token" "hidden" "hidden" ;; esac

  rm -rf "$sb"

  if [ "${CCT_TEST_CASE:-}" = "live-lock" ]; then
    sb="$(mktemp -d)"
    export CCT_ENV_FILE="$sb/tokens.env"
    printf '# locked wallet\nCCT_TOKEN_ALPHA=sk-alpha\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n' > "$CCT_ENV_FILE"
    chmod 600 "$CCT_ENV_FILE"
    mkdir "$CCT_ENV_FILE.lock"
    printf '%s %s\n' "$$" "$(($(date +%s)-120))" > "$CCT_ENV_FILE.lock/owner"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    cap="$(add_tok beta "sk-beta" 2>&1)"; rc=$?
    after="$(wallet_sha "$CCT_ENV_FILE")"
    chk "aged live lock mutation returns nonzero" "1" "$rc"
    chk "aged live lock preserves wallet SHA-256" "$before" "$after"
    chk_has "aged live lock reports wallet busy" "지갑 사용 중" "$cap"
    chk "aged live lock owner remains intact" "yes" "$([ -f "$CCT_ENV_FILE.lock/owner" ] && echo yes || echo no)"
    case "$cap" in *완료*) chk "aged live lock prints no success line" "no" "yes" ;; *) chk "aged live lock prints no success line" "no" "no" ;; esac
    rm -rf "$CCT_ENV_FILE.lock"

    echo "-- concurrent writer is refused while owner is live, without lost update"
    mkdir "$sb/block-cp"
    cat > "$sb/block-cp/cp" <<'SHIM'
#!/bin/sh
: > "$CCT_LOCK_HELD_MARKER"
i=0
while [ ! -e "$CCT_LOCK_RELEASE_MARKER" ] && [ "$i" -lt 500 ]; do
  sleep 0.01
  i=$((i + 1))
done
exec "$CCT_REAL_CP" "$@"
SHIM
    chmod 700 "$sb/block-cp/cp"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    (
      CCT_LOCK_HELD_MARKER="$sb/held" CCT_LOCK_RELEASE_MARKER="$sb/release" \
        CCT_REAL_CP="$(command -v cp)" PATH="$sb/block-cp:$PATH" \
        add_tok_internal first "sk-first-concurrent" >"$sb/first.out" 2>&1
      printf '%s\n' "$?" > "$sb/first.rc"
    ) &
    local first_pid=$! wait_i=0
    while [ ! -e "$sb/held" ] && [ "$wait_i" -lt 500 ]; do
      sleep 0.01
      wait_i=$((wait_i + 1))
    done
    cap="$(add_tok second "sk-second-concurrent" 2>&1)"; rc=$?
    chk "concurrent second writer returns nonzero" "1" "$rc"
    chk "concurrent refusal preserves pre-commit wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk_has "concurrent refusal reports wallet busy" "지갑 사용 중" "$cap"
    : > "$sb/release"
    wait "$first_pid"
    chk "first writer completes after release" "0" "$(cat "$sb/first.rc" 2>/dev/null)"
    chk_has "first writer update is retained" "CCT_TOKEN_FIRST=sk-first-concurrent" "$(cat "$CCT_ENV_FILE")"
    chk "refused second writer creates no lost update" "0" \
      "$(grep -c '^CCT_TOKEN_SECOND=' "$CCT_ENV_FILE" || true)"
    rm -rf "$sb"
    return
  fi

  sb="$(mktemp -d)"
  export CCT_ENV_FILE="$sb/tokens.env"
  printf '# atomic wallet\nOTHER=keep\nCCT_TOKEN_ALPHA=sk-alpha-old\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n' > "$CCT_ENV_FILE"
  chmod 640 "$CCT_ENV_FILE"

  echo "-- atomic add and rotate with rolling backup"
  before="$(wallet_sha "$CCT_ENV_FILE")"; inode_before="$(wallet_inode "$CCT_ENV_FILE")"
  cap="$(add_tok beta "sk-beta" 2>&1)"; rc=$?
  after="$(wallet_sha "$CCT_ENV_FILE")"; inode_after="$(wallet_inode "$CCT_ENV_FILE")"
  chk "atomic first add rc=0" "0" "$rc"
  chk "atomic first add replaces wallet inode" "changed" "$([ "$inode_before" != "$inode_after" ] && echo changed || echo unchanged)"
  chk "atomic first add changes wallet SHA-256" "changed" "$([ "$before" != "$after" ] && echo changed || echo unchanged)"
  chk "atomic first add backup matches original" "$before" "$(wallet_sha "$CCT_ENV_FILE.bak" 2>/dev/null || echo missing)"
  chk "atomic first add wallet mode 600" "600" "$(wallet_mode "$CCT_ENV_FILE")"
  chk "atomic first add backup mode 600" "600" "$(wallet_mode "$CCT_ENV_FILE.bak" 2>/dev/null || echo missing)"
  chk "atomic first add leaves no temp" "0" "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
  chk "atomic first add releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  before="$(wallet_sha "$CCT_ENV_FILE")"; inode_before="$(wallet_inode "$CCT_ENV_FILE")"
  cap="$(add_tok alpha "sk-alpha-new" 2>&1)"; rc=$?
  inode_after="$(wallet_inode "$CCT_ENV_FILE")"
  chk "atomic rotate rc=0" "0" "$rc"
  chk "atomic rotate replaces wallet inode" "changed" "$([ "$inode_before" != "$inode_after" ] && echo changed || echo unchanged)"
  chk "atomic rotate backup matches pre-rotate wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE.bak" 2>/dev/null || echo missing)"
  chk "atomic rotate backup mode 600" "600" "$(wallet_mode "$CCT_ENV_FILE.bak" 2>/dev/null || echo missing)"
  chk "atomic rotate annotation remains singular" "1" "$(grep -c '^#cctlabel:CCT_TOKEN_ALPHA=alpha$' "$CCT_ENV_FILE")"
  chk "atomic rotate removes old token" "0" "$(grep -c '^CCT_TOKEN_ALPHA=sk-alpha-old$' "$CCT_ENV_FILE" || true)"
  chk_has "atomic rotate preserves unrelated line" "OTHER=keep" "$(cat "$CCT_ENV_FILE")"
  cap="$(add_tok gamma "sk-beta" 2>&1)"
  chk_has "duplicate-token warning preserved" "토큰과 동일" "$cap"

  echo "-- stale, malformed, and symlink lock handling"
  dead_pid=999999
  while kill -0 "$dead_pid" 2>/dev/null; do dead_pid=$((dead_pid+1)); done
  now="$(date +%s)"
  mkdir "$CCT_ENV_FILE.lock"
  printf '%s %s\n' "$dead_pid" "$((now-120))" > "$CCT_ENV_FILE.lock/owner"
  cap="$(add_tok stale "sk-stale" 2>&1)"; rc=$?
  chk "dead stale lock is reclaimed" "0" "$rc"
  chk_has "stale-lock mutation stored account" "CCT_TOKEN_STALE=sk-stale" "$(cat "$CCT_ENV_FILE")"
  chk "stale-lock mutation releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  rm -rf "$CCT_ENV_FILE.lock"

  echo "-- cleanup preserves a successor lock owner and reports failure"
  mkdir "$sb/successor-mv"
  cat > "$sb/successor-mv/mv" <<'SHIM'
#!/bin/sh
last=""
for arg do last="$arg"; done
"$CCT_REAL_MV" "$@" || exit $?
if [ "$last" = "$CCT_ENV_FILE" ]; then
  printf '%s\n' "$CCT_SUCCESSOR_OWNER" > "$CCT_ENV_FILE.lock/owner"
fi
SHIM
  chmod 700 "$sb/successor-mv/mv"
  local successor_owner
  successor_owner="999998 $(date +%s)"
  cap="$(CCT_REAL_MV="$(command -v mv)" CCT_SUCCESSOR_OWNER="$successor_owner" \
    PATH="$sb/successor-mv:$PATH" add_tok_internal successor "sk-successor" 2>&1)"; rc=$?
  chk "successor substitution mutation reports failure" "1" "$rc"
  chk "successor substitution preserves lock directory" "yes" \
    "$([ -d "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  chk "successor substitution preserves exact owner" "$successor_owner" \
    "$(cat "$CCT_ENV_FILE.lock/owner" 2>/dev/null)"
  case "$cap" in *완료*) chk "successor substitution prints no success" "no" "yes" ;; *) chk "successor substitution prints no success" "no" "no" ;; esac
  rm -rf "$CCT_ENV_FILE.lock"

  mkdir "$CCT_ENV_FILE.lock"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(add_tok malformed "sk-malformed" 2>&1)"; rc=$?
  after="$(wallet_sha "$CCT_ENV_FILE")"
  chk "missing lock owner is refused" "1" "$rc"
  chk "missing lock owner preserves wallet" "$before" "$after"
  chk_has "missing lock owner reports busy" "지갑 사용 중" "$cap"
  rm -rf "$CCT_ENV_FILE.lock"

  mkdir "$sb/lock-target"
  ln -s "$sb/lock-target" "$CCT_ENV_FILE.lock"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(add_tok symlinked "sk-symlinked" 2>&1)"; rc=$?
  after="$(wallet_sha "$CCT_ENV_FILE")"
  chk "symlink lock is refused" "1" "$rc"
  chk "symlink lock preserves wallet" "$before" "$after"
  chk "symlink lock target remains" "yes" "$([ -d "$sb/lock-target" ] && echo yes || echo no)"
  rm "$CCT_ENV_FILE.lock"

  echo "-- unsafe backup paths are refused without side effects"
  rm -f "$CCT_ENV_FILE.bak"
  mkdir "$CCT_ENV_FILE.bak"
  chmod 755 "$CCT_ENV_FILE.bak"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(add_tok backupdir "sk-backupdir" 2>&1)"; rc=$?
  after="$(wallet_sha "$CCT_ENV_FILE")"
  chk "backup directory returns nonzero" "1" "$rc"
  chk "backup directory preserves wallet" "$before" "$after"
  chk "backup directory mode is unchanged" "755" "$(wallet_mode "$CCT_ENV_FILE.bak")"
  case "$cap" in *완료*) chk "backup directory prints no success" "no" "yes" ;; *) chk "backup directory prints no success" "no" "no" ;; esac
  chmod 755 "$CCT_ENV_FILE.bak"
  rm -rf "$CCT_ENV_FILE.bak"

  echo "-- injected mutation failures preserve original and clean up"
  printf '# failure wallet\nCCT_TOKEN_ALPHA=sk-alpha\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n' > "$CCT_ENV_FILE"
  chmod 600 "$CCT_ENV_FILE"
  for cmd in mktemp cp chmod mv; do
    mkdir "$sb/fail-$cmd"
    printf '#!/bin/sh\nexit 1\n' > "$sb/fail-$cmd/$cmd"
    chmod 700 "$sb/fail-$cmd/$cmd"
  done
  mkdir "$sb/fail-backup-chmod"
  printf '%s\n' \
    '#!/bin/sh' \
    "case \"\$2\" in" \
    "  \"\$CCT_FAIL_BACKUP_PATH\") exit 1 ;;" \
    "  \"\$CCT_FAIL_BACKUP_PATH\".tmp.*)" \
    "    count=\"\$(cat \"\$CCT_CHMOD_COUNT_FILE\" 2>/dev/null || printf 0)\"" \
    "    count=\$((count + 1))" \
    "    printf \"%s\\n\" \"\$count\" > \"\$CCT_CHMOD_COUNT_FILE\"" \
    "    [ \"\$count\" -ne 2 ] || exit 1" \
    '    ;;' \
    'esac' \
    "exec \"\$CCT_REAL_CHMOD\" \"\$@\"" > "$sb/fail-backup-chmod/chmod"
  chmod 700 "$sb/fail-backup-chmod/chmod"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(PATH="$sb/fail-mktemp:$PATH" add_tok_internal tempfail "sk-tempfail" 2>&1)"; rc=$?
  chk "temp creation failure returns nonzero" "1" "$rc"
  chk "temp creation failure preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  case "$cap" in *완료*) chk "temp creation failure prints no success" "no" "yes" ;; *) chk "temp creation failure prints no success" "no" "no" ;; esac
  chk "temp creation failure releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(PATH="$sb/fail-cp:$PATH" add_tok_internal backupfail "sk-backupfail" 2>&1)"; rc=$?
  chk "backup failure returns nonzero" "1" "$rc"
  chk "backup failure preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  case "$cap" in *완료*) chk "backup failure prints no success" "no" "yes" ;; *) chk "backup failure prints no success" "no" "no" ;; esac
  chk "backup failure leaves no temp" "0" "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
  chk "backup failure releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  printf '# prior backup\nCCT_TOKEN_PRIOR=sk-prior\n' > "$CCT_ENV_FILE.bak"
  chmod 644 "$CCT_ENV_FILE.bak"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  local backup_before real_chmod
  backup_before="$(wallet_sha "$CCT_ENV_FILE.bak")"
  real_chmod="$(command -v chmod)"
  rm -f "$sb/backup-chmod-count"
  cap="$(CCT_FAIL_BACKUP_PATH="$CCT_ENV_FILE.bak" \
    CCT_CHMOD_COUNT_FILE="$sb/backup-chmod-count" \
    CCT_REAL_CHMOD="$real_chmod" \
    PATH="$sb/fail-backup-chmod:$PATH" \
    add_tok_internal backupchmodfail "sk-backupchmodfail" 2>&1)"; rc=$?
  chk "backup chmod failure returns nonzero" "1" "$rc"
  chk "backup chmod failure preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  chk "backup chmod failure preserves prior backup" "$backup_before" "$(wallet_sha "$CCT_ENV_FILE.bak")"
  chk "backup chmod failure copies no current secret to wide backup" "0" \
    "$(grep -c '^CCT_TOKEN_ALPHA=sk-alpha$' "$CCT_ENV_FILE.bak" || true)"
  case "$cap" in *완료*) chk "backup chmod failure prints no success" "no" "yes" ;; *) chk "backup chmod failure prints no success" "no" "no" ;; esac
  chk "backup chmod failure leaves no temp" "0" "$(find "$sb" -maxdepth 1 -name 'tokens.env*.tmp.*' -print | wc -l | tr -d ' ')"
  chk "backup chmod failure releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  rm -f "$CCT_ENV_FILE.bak"

  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(PATH="$sb/fail-chmod:$PATH" add_tok_internal chmodfail "sk-chmodfail" 2>&1)"; rc=$?
  chk "chmod failure returns nonzero" "1" "$rc"
  chk "chmod failure preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  case "$cap" in *완료*) chk "chmod failure prints no success" "no" "yes" ;; *) chk "chmod failure prints no success" "no" "no" ;; esac
  chk "chmod failure leaves no temp" "0" "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
  chk "chmod failure releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(PATH="$sb/fail-mv:$PATH" add_tok_internal mvfail "sk-mvfail" 2>&1)"; rc=$?
  chk "mv failure returns nonzero" "1" "$rc"
  chk "mv failure preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  case "$cap" in *완료*) chk "mv failure prints no success" "no" "yes" ;; *) chk "mv failure prints no success" "no" "no" ;; esac
  chk "mv failure leaves no temp" "0" "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
  chk "mv failure releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  rm -rf "$sb"
}

test_accounts(){
  echo "== account lifecycle =="
  set +u
  local sb cap direct explicit rc before after active_before env_before fixture_target fixture_home
  sb="$(mktemp -d)"
  mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_ACTIVE_FILE="$sb/cct-active"
  export CCT_STICKY=0
  unset CLAUDE_CODE_OAUTH_TOKEN
  write_account_fixture "$CCT_ENV_FILE" \
    '# account fixture' \
    'OTHER=keep' \
    'CCT_TOKEN_ALPHA=fixture-alpha' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=fixture-beta' \
    '#cctlabel:CCT_TOKEN_BETA=beta' \
    'CCT_TOKEN_USE=fixture-use' \
    '#cctlabel:CCT_TOKEN_USE=use' \
    'CCT_TOKEN_RUN=fixture-legacy-run' \
    '#cctlabel:CCT_TOKEN_RUN=run' \
    'CCT_TOKEN_RM=fixture-legacy-rm' \
    '#cctlabel:CCT_TOKEN_RM=rm' \
    'CCT_TOKEN_RENAME=fixture-legacy-rename' \
    '#cctlabel:CCT_TOKEN_RENAME=rename'
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  _cct_system(){ command "$@"; }

  echo "-- characterization: normal labels and sticky selection"
  cap="$(cct alpha --version 2>&1 >/dev/null)"; rc=$?
  chk "characterization direct label launch rc=0" "0" "$rc"
  chk_has "characterization direct label forwards args" "args=[--dangerously-skip-permissions $FB_SETTINGS_ARG --version] argc=[4]" "$(printf '%s' "$cap" | fb_norm)"
  chk_has "characterization direct label injects token" "tok=[fixture-alpha]" "$cap"
  export CCT_STICKY=1
  cct alpha --version >/dev/null 2>&1; rc=$?
  chk "characterization sticky direct launch rc=0" "0" "$rc"
  chk "characterization sticky direct writes active" "alpha" "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  chk "characterization sticky direct exports token" "fixture-alpha" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "characterization sticky direct mirrors anthropic token" "fixture-alpha" "${ANTHROPIC_OAUTH_TOKEN:-}"
  export CCT_STICKY=0
  rm -f "$CCT_ACTIVE_FILE"
  unset CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_OAUTH_TOKEN CLAUDE_CODE_DISABLE_ADVISOR_TOOL \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH \
    DISABLE_TELEMETRY DISABLE_ERROR_REPORTING DISABLE_BUG_COMMAND DISABLE_FEEDBACK_COMMAND

  if [ "${CCT_TEST_CASE:-}" = "lifecycle-signals" ]; then
    echo "-- TERM after wallet commit restores rename and active rm transactions"
    printf '%s\n' alpha > "$CCT_ACTIVE_FILE"
    chmod 600 "$CCT_ACTIVE_FILE"
    export CLAUDE_CODE_OAUTH_TOKEN=parent-sentinel
    # shellcheck disable=SC2031
    export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=parent-advisor
    export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=parent-traffic
    # shellcheck disable=SC2031
    export CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=parent-refresh
    env_before="${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    mkdir "$sb/signal-mv"
    cat > "$sb/signal-mv/mv" <<'SHIM'
#!/bin/sh
last=""
for arg do last="$arg"; done
if [ "$last" = "$CCT_SIGNAL_WALLET" ] && [ ! -e "$CCT_SIGNAL_MARKER" ]; then
  "$CCT_REAL_MV" "$@" || exit $?
  : > "$CCT_SIGNAL_MARKER"
  kill -TERM "$PPID"
  exit 0
fi
exec "$CCT_REAL_MV" "$@"
SHIM
    chmod 700 "$sb/signal-mv/mv"

    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    CCT_SIGNAL_WALLET="$CCT_ENV_FILE" CCT_SIGNAL_MARKER="$sb/rename-term" \
      CCT_REAL_MV="$(command -v mv)" PATH="$sb/signal-mv:$PATH" \
      cct rename alpha fresh > "$sb/rename-term.out" 2>&1
    rc=$?
    chk "rename TERM after wallet commit -> 1" "1" "$rc"
    chk "rename TERM was injected" "yes" "$([ -f "$sb/rename-term" ] && echo yes || echo no)"
    chk "rename TERM restores wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "rename TERM preserves active" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    chk "rename TERM preserves parent env" "$env_before" \
      "${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    chk "rename TERM releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
    chk "rename TERM removes wallet temp" "0" \
      "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
    chk "rename TERM removes active temp" "0" \
      "$(find "$sb" -maxdepth 1 -name 'cct-active.tmp.*' -print | wc -l | tr -d ' ')"

    cp "$CCT_ENV_FILE.bak" "$CCT_ENV_FILE"
    chmod 600 "$CCT_ENV_FILE"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    CCT_SIGNAL_WALLET="$CCT_ENV_FILE" CCT_SIGNAL_MARKER="$sb/rm-term" \
      CCT_REAL_MV="$(command -v mv)" PATH="$sb/signal-mv:$PATH" \
      cct rm alpha --force > "$sb/rm-term.out" 2>&1
    rc=$?
    chk "active rm TERM after wallet commit -> 1" "1" "$rc"
    chk "active rm TERM was injected" "yes" "$([ -f "$sb/rm-term" ] && echo yes || echo no)"
    chk "active rm TERM restores wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "active rm TERM preserves active" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    chk "active rm TERM preserves parent env" "$env_before" \
      "${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    chk "active rm TERM releases lock" "no" "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
    chk "active rm TERM removes wallet temp" "0" \
      "$(find "$sb" -maxdepth 1 -name 'tokens.env.tmp.*' -print | wc -l | tr -d ' ')"
    chk "active rm TERM removes active temp" "0" \
      "$(find "$sb" -maxdepth 1 -name 'cct-active.tmp.*' -print | wc -l | tr -d ' ')"
    rm -rf "$sb"
    return
  fi

  if [ "${CCT_TEST_CASE:-}" = "lifecycle-refusals" ]; then
    echo "-- lifecycle refusals preserve wallet and active state"
    printf '%s\n' alpha > "$CCT_ACTIVE_FILE"
    chmod 600 "$CCT_ACTIVE_FILE"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"

    cct run >/dev/null 2>&1; chk "run missing label -> 2" "2" "$?"
    cct run 'bad-label' >/dev/null 2>&1; chk "run invalid label -> 2" "2" "$?"
    cct rm >/dev/null 2>&1; chk "rm missing label -> 2" "2" "$?"
    cct rm alpha --bad >/dev/null 2>&1; chk "rm bad option -> 2" "2" "$?"
    cct rm alpha --force extra >/dev/null 2>&1; chk "rm extra args -> 2" "2" "$?"
    cct rm absent --force >/dev/null 2>&1; chk "rm absent account -> 1" "1" "$?"
    printf 'n\n' | cct rm alpha >/dev/null 2>&1
    chk "rm cancellation -> 1" "1" "$?"
    cct rename >/dev/null 2>&1; chk "rename missing args -> 2" "2" "$?"
    cct rename alpha >/dev/null 2>&1; chk "rename missing target -> 2" "2" "$?"
    cct rename alpha fresh extra >/dev/null 2>&1; chk "rename extra args -> 2" "2" "$?"
    cct rename alpha 'bad-label' >/dev/null 2>&1
    chk "rename invalid target -> 2" "2" "$?"
    cct rename alpha rm >/dev/null 2>&1
    chk "rename reserved target -> 2" "2" "$?"
    cct rename absent fresh >/dev/null 2>&1
    chk "rename absent source -> 1" "1" "$?"
    cct rename alpha beta >/dev/null 2>&1
    chk "rename existing target -> 1" "1" "$?"
    chk "refusals preserve wallet hash" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "refusals preserve active hash" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    _cct_wallet_rename_account CCT_TOKEN_ALPHA alpha CCT_TOKEN_BETA beta >/dev/null 2>&1
    chk "locked rename detects concurrent target -> 1" "1" "$?"
    chk "locked rename target conflict preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"

    echo "-- active remove rollback when active deletion fails"
    local regular_active="$CCT_ACTIVE_FILE"
    mkdir "$sb/protected-active"
    CCT_ACTIVE_FILE="$sb/protected-active/cct-active"
    printf '%s\n' alpha > "$CCT_ACTIVE_FILE"
    chmod 600 "$CCT_ACTIVE_FILE"
    chmod 500 "$sb/protected-active"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    export CLAUDE_CODE_OAUTH_TOKEN=parent-sentinel
    export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=parent-advisor
    export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=parent-traffic
    export CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=parent-refresh
    env_before="${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    cap="$(cct rm alpha --force 2>&1)"; rc=$?
    chmod 700 "$sb/protected-active"
    chk "active rm failure -> 1" "1" "$rc"
    chk "active rm rollback restores wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "active rm failure preserves active" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    chk "active rm failure preserves parent env" "$env_before" \
      "${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    chk "active rm failure releases lock" "no" \
      "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
    chk_has "active rm failure reports rollback" "되돌리기" "$cap"
    CCT_ACTIVE_FILE="$regular_active"

    echo "-- active rename rollback when active write fails"
    mkdir "$sb/fail-active-mv"
    cat > "$sb/fail-active-mv/mv" <<'SHIM'
#!/bin/sh
last=""
for arg do last="$arg"; done
if [ "$last" = "$CCT_FAIL_ACTIVE_PATH" ]; then
  [ -f "$CCT_ENV_FILE.lock/owner" ] || exit 2
  printf 'held\n' > "$CCT_LOCK_HELD_MARKER"
  exit 1
fi
exec "$CCT_REAL_MV" "$@"
SHIM
    chmod 700 "$sb/fail-active-mv/mv"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    env_before="${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    cap="$(CCT_FAIL_ACTIVE_PATH="$CCT_ACTIVE_FILE" CCT_LOCK_HELD_MARKER="$sb/mv-lock-held" \
      CCT_REAL_MV="$(command -v mv)" \
      PATH="$sb/fail-active-mv:$PATH" cct rename alpha fresh 2>&1)"; rc=$?
    chk "active rename failure -> 1" "1" "$rc"
    chk "active rename rollback restores wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "active rename failure preserves active" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    chk "active rename failure preserves parent env" "$env_before" \
      "${CLAUDE_CODE_OAUTH_TOKEN},${CLAUDE_CODE_DISABLE_ADVISOR_TOOL},${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC},${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH}"
    chk "active rename rollback stays under wallet lock" "held" "$(cat "$sb/mv-lock-held" 2>/dev/null)"
    chk_has "active rename failure reports rollback" "되돌리기" "$cap"

    echo "-- held wallet lock refuses lifecycle mutation"
    mkdir "$CCT_ENV_FILE.lock"
    printf '%s %s\n' "$$" "$(date +%s)" > "$CCT_ENV_FILE.lock/owner"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    cct rm beta --force >/dev/null 2>&1; rc=$?
    chk "rm held-lock failure -> 1" "1" "$rc"
    chk "rm held-lock preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    rm -rf "$CCT_ENV_FILE.lock"
    rm -rf "$sb"
    return
  fi

  echo "-- explicit run shares the exact launch path"
  direct="$(cct alpha --version 2>&1)"
  explicit="$(cct run alpha --version 2>&1)"
  chk "run normal rc=0" "0" "$?"
  chk "run and direct output are identical" "$(printf '%s' "$direct" | fb_norm)" "$(printf '%s' "$explicit" | fb_norm)"
  cap="$(cct run rm --version 2>&1)"
  chk_has "run escapes reserved legacy label" "tok=[fixture-legacy-rm]" "$cap"
  # use 는 이제 서브커맨드 예약어다. 레거시 지갑에 남은 use 라벨은 run 으로만 실행된다.
  cap="$(cct run use --version 2>&1)"
  chk_has "run escapes newly reserved label use" "tok=[fixture-use]" "$cap"
  cct use --version >/dev/null 2>&1
  chk "cct use 는 라벨 실행이 아니라 전환 서브커맨드 -> 2" "2" "$?"
  cct add use >/dev/null 2>&1; chk "add use is reserved -> 2" "2" "$?"
  cct add run >/dev/null 2>&1; chk "add run is reserved -> 2" "2" "$?"
  cct add rm >/dev/null 2>&1; chk "add rm is reserved -> 2" "2" "$?"
  cct add rename >/dev/null 2>&1; chk "add rename is reserved -> 2" "2" "$?"

  export CCT_STICKY=1
  rm -f "$CCT_ACTIVE_FILE"
  unset CLAUDE_CODE_OAUTH_TOKEN
  direct="$(cct beta --version 2>&1)"
  active_before="$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  env_before="${CLAUDE_CODE_OAUTH_TOKEN:-}"
  rm -f "$CCT_ACTIVE_FILE"
  unset CLAUDE_CODE_OAUTH_TOKEN
  explicit="$(cct run beta --version 2>&1)"
  chk "sticky run and direct output are identical" "$(printf '%s' "$direct" | fb_norm)" "$(printf '%s' "$explicit" | fb_norm)"
  chk "sticky run and direct active state match" "$active_before" "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  chk "sticky run and direct env match" "$env_before" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "sticky active file mode 600" "600" "$(wallet_mode "$CCT_ACTIVE_FILE")"

  echo "-- remove confirms, backs up, and clears active only after commit"
  # 비활성 계정 rm 은 현재 셸 인증 env 를 건드리지 않아야 한다(use != active=beta, 토큰도 불일치).
  # 센티넬을 harness 셸(명령치환/파이프 서브셸이 아닌 현재 셸)에 두고 rm 후 보존을 검증한다.
  export CLAUDE_CODE_OAUTH_TOKEN=nonactive-sentinel
  env_before="${CLAUDE_CODE_OAUTH_TOKEN:-}"
  cct rm use --force >/dev/null 2>&1; rc=$?
  chk "forced non-active rm rc=0" "0" "$rc"
  chk "forced non-active rm preserves active" "beta" "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  chk "forced non-active rm preserves env" "$env_before" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "forced rm removes account" "0" "$(grep -c '^CCT_TOKEN_USE=' "$CCT_ENV_FILE" || true)"

  # 활성(beta) sticky 세션이 남겼을 인증/웹 env 를 harness 셸에 재현한다. 명령치환·파이프
  # 서브셸이 아니라 현재 셸에 두어야 활성 계정 rm 의 unset 이 harness 셸에 도달했는지 검증된다.
  export CLAUDE_CODE_OAUTH_TOKEN=fixture-beta ANTHROPIC_OAUTH_TOKEN=fixture-beta
  export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1 CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1
  export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1   # 구버전 잔재 시뮬레이션
  # shellcheck disable=SC2031
  export DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 DISABLE_BUG_COMMAND=1 DISABLE_FEEDBACK_COMMAND=1
  before="$(wallet_sha "$CCT_ENV_FILE")"
  # 파이프 오른쪽은 서브셸이라 unset 이 harness 셸에 못 미친다 → 현재 셸 herestring 으로 확인 입력.
  cct rm beta >/dev/null 2>&1 <<<'y'; rc=$?
  chk "confirmed active rm rc=0" "0" "$rc"
  chk "confirmed rm removes exact key" "0" "$(grep -c '^CCT_TOKEN_BETA=' "$CCT_ENV_FILE" || true)"
  chk "confirmed rm removes exact annotation" "0" "$(grep -c '^#cctlabel:CCT_TOKEN_BETA=' "$CCT_ENV_FILE" || true)"
  chk_has "confirmed rm preserves unrelated account" "CCT_TOKEN_ALPHA=fixture-alpha" "$(cat "$CCT_ENV_FILE")"
  chk "confirmed rm backup matches prior wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE.bak")"
  chk "confirmed rm backup mode 600" "600" "$(wallet_mode "$CCT_ENV_FILE.bak")"
  chk "confirmed active rm clears active file" "no" "$([ -e "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"
  chk "confirmed active rm clears token env" "" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "confirmed active rm clears ANTHROPIC mirror" "" "${ANTHROPIC_OAUTH_TOKEN:-}"
  chk "confirmed active rm clears inherited NONESSENTIAL" "" "${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-}"
  # 활성 계정 rm 은 NEW 4종 비필수 웹 차단 플래그도 함께 해제한다.
  chk "confirmed active rm clears DISABLE_TELEMETRY" "" "${DISABLE_TELEMETRY:-}"
  chk "confirmed active rm clears DISABLE_ERROR_REPORTING" "" "${DISABLE_ERROR_REPORTING:-}"
  chk "confirmed active rm clears DISABLE_BUG_COMMAND" "" "${DISABLE_BUG_COMMAND:-}"
  chk "confirmed active rm clears DISABLE_FEEDBACK_COMMAND" "" "${DISABLE_FEEDBACK_COMMAND:-}"

  echo "-- rename preserves bytes and moves active state"
  printf '%s\n' \
    "CCT_TOKEN_ODD=fixture=value with 'quoted' bytes" \
    '#cctlabel:CCT_TOKEN_ODD=odd' >> "$CCT_ENV_FILE"
  chmod 600 "$CCT_ENV_FILE"
  cct rename odd exact >/dev/null 2>&1; rc=$?
  chk "rename byte-preserving account rc=0" "0" "$rc"
  chk_has "rename preserves exact token bytes" "CCT_TOKEN_EXACT=fixture=value with 'quoted' bytes" "$(cat "$CCT_ENV_FILE")"
  chk "rename removes old key" "0" "$(grep -c '^CCT_TOKEN_ODD=' "$CCT_ENV_FILE" || true)"
  chk_has "rename rewrites annotation" "#cctlabel:CCT_TOKEN_EXACT=exact" "$(cat "$CCT_ENV_FILE")"

  cct alpha --version >/dev/null 2>&1
  env_before="${CLAUDE_CODE_OAUTH_TOKEN:-}"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cct rename alpha primary >/dev/null 2>&1; rc=$?
  chk "active rename rc=0" "0" "$rc"
  chk "active rename updates active file" "primary" "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  chk "active rename keeps exported token" "$env_before" "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "active rename backup matches prior wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE.bak")"

  echo "-- help and fixture contract"
  cap="$(cct help)"
  chk_has "help documents run" "cct run <라벨>" "$cap"
  chk_has "help documents rm" "cct rm <라벨>" "$cap"
  chk_has "help documents rename" "cct rename <기존> <새>" "$cap"
  fixture_target="$sb/generated-fixture"
  fixture_home="$sb/untouched-home"
  mkdir "$fixture_home"
  printf 'untouched\n' > "$fixture_home/marker"
  before="$(wallet_sha "$fixture_home/marker")"
  cap="$(HOME="$fixture_home" bash "$REPO/tests/cct_test.sh" fixture "$fixture_target" 2>&1)"; rc=$?
  chk "fixture creates fresh isolated target" "0" "$rc"
  case "$cap" in *fixture-token*) after=exposed ;; *) after=hidden ;; esac
  chk "fixture output contains no token" "hidden" "$after"
  chk "fixture wallet mode 600" "600" "$(wallet_mode "$fixture_target/home/.claude/tokens.env")"
  chk "fixture contains only main account" "main" \
    "$(awk -F= '/^CCT_TOKEN_/ {sub(/^CCT_TOKEN_/, "", $1); print tolower($1)}' "$fixture_target/home/.claude/tokens.env")"
  chk "fixture fake Claude executable" "yes" "$([ -x "$fixture_target/bin/claude" ] && echo yes || echo no)"
  chk "fixture creates only allowed files" $'bin/claude\nhome/.claude/tokens.env' \
    "$(find "$fixture_target" -type f | sed "s|^$fixture_target/||" | sort)"
  chk "fixture leaves supplied HOME byte-identical" "$before" "$(wallet_sha "$fixture_home/marker")"
  chk "fixture creates nothing under supplied HOME" "no" "$([ -e "$fixture_home/.claude" ] && echo yes || echo no)"
  cap="$(
    HOME="$fixture_target/home" PATH="$fixture_target/bin:/usr/bin:/bin" \
      CCT_ENV_FILE="$fixture_target/home/.claude/tokens.env" CCT_STICKY=0 \
      bash -c ". '$REPO/cct.sh'; cct --version" 2>&1
  )"; rc=$?
  chk "fixture F3 version flow -> 0" "0" "$rc"
  chk_has "fixture detects --version after default launcher flag" \
    "Claude Code fixture 1.2.3" "$cap"
  chk_not_has "fixture version flow never prints credential" "fixture-token-main" "$cap"
  cap="$(
    HOME="$fixture_target/home" PATH="$fixture_target/bin:/usr/bin:/bin" \
      CCT_ENV_FILE="$fixture_target/home/.claude/tokens.env" CCT_STICKY=0 \
      bash -c ". '$REPO/cct.sh'; cct --model sonnet" 2>&1
  )"; rc=$?
  chk "fixture F3 non-version flow -> 0" "0" "$rc"
  chk_has "fixture non-version flow keeps argv" \
    "CLAUDE args=[--dangerously-skip-permissions $FB_SETTINGS_ARG --model sonnet]" "$(printf '%s' "$cap" | fb_norm)"
  chk_has "fixture non-version flow reports auth presence only" "auth=[set]" "$cap"
  chk_not_has "fixture non-version flow never prints credential" "fixture-token-main" "$cap"
  bash "$REPO/tests/cct_test.sh" fixture "$fixture_target" >/dev/null 2>&1
  chk "fixture refuses existing target -> 2" "2" "$?"
  chk "fixture creates no active file" "no" "$([ -e "$fixture_target/home/.claude/cct-active" ] && echo yes || echo no)"
  fixture_target="$sb/existing-empty"
  mkdir "$fixture_target"
  bash "$REPO/tests/cct_test.sh" fixture "$fixture_target" >/dev/null 2>&1
  chk "fixture refuses existing empty target -> 2" "2" "$?"

  rm -rf "$sb"
}

test_diagnostics(){
  echo "== offline diagnostics =="
  set +u
  local sb cap rc before after active_before dead_pid now target started elapsed hang_pid
  sb="$(mktemp -d)"
  mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_ACTIVE_FILE="$sb/cct-active"
  export CCT_DEFAULT_LABEL=alpha
  export CCT_STICKY=1
  export CCT_SHIM_LOG="$sb/claude.log"
  export CLAUDE_CODE_OAUTH_TOKEN="ambient-credential-must-not-print"
  write_account_fixture "$CCT_ENV_FILE" \
    '# healthy portable wallet' \
    '  #comment with indentation is valid' \
    '' \
    'CCT_TOKEN_ALPHA=fixture-alpha-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=sk-ant-oat01-fixture-beta-secret' \
    '#cctlabel:CCT_TOKEN_BETA=beta'
  printf '%s\n' alpha > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"

  if [ "${CCT_TEST_CASE:-}" != "diagnostic-failures" ]; then
    echo "-- status reports bounded offline metadata without credential details"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    cap="$(cct status 2>&1)"; rc=$?
    chk "status healthy -> 0" "0" "$rc"
    chk_has "status wallet path" "wallet: $CCT_ENV_FILE" "$cap"
    chk_has "status wallet mode" "mode: 600" "$cap"
    chk_has "status account count" "accounts: 2" "$cap"
    chk_has "status active label" "active: alpha" "$cap"
    chk_has "status default label" "default: alpha" "$cap"
    chk_has "status sticky enabled" "sticky: enabled" "$cap"
    chk_has "status real Claude path" "claude: $sb/bin/claude" "$cap"
    chk_has "status bounded Claude version" "claude-version: Claude Code fixture 1.2.3" "$cap"
    chk_not_has "status hides first fixture token" "fixture-alpha-secret" "$cap"
    chk_not_has "status hides credential prefix" "sk-ant-oat01-" "$cap"
    chk_not_has "status hides ambient credential" "ambient-credential-must-not-print" "$cap"
    chk "status preserves wallet bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "status preserves active bytes" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"

    mkdir "$sb/noisy-bin"
    cat > "$sb/noisy-bin/claude" <<'SHIM'
#!/bin/sh
printf '%s%s\n' 'sk-ant-' 'oat01-noisy-version-secret user@example.com org_id=org-secret'
SHIM
    chmod 700 "$sb/noisy-bin/claude"
    cap="$(PATH="$sb/noisy-bin:$PATH" cct status 2>&1)"; rc=$?
    chk "status with credential-like version -> 0" "0" "$rc"
    chk_has "status redacts credential-like version" "claude-version: unavailable" "$cap"
    chk_not_has "status noisy version hides credential prefix" "sk-ant-oat01-" "$cap"
    chk_not_has "status noisy version hides email" "user@example.com" "$cap"
    chk_not_has "status noisy version hides org metadata" "org_id=" "$cap"

    echo "-- doctor deterministically validates healthy local state"
    before="$(wallet_sha "$CCT_ENV_FILE")"
    active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
    cap="$(cct doctor 2>&1)"; rc=$?
    chk "doctor healthy -> 0" "0" "$rc"
    chk_has "doctor wallet PASS" "PASS wallet:" "$cap"
    chk_has "doctor structure PASS" "PASS structure:" "$cap"
    chk_has "doctor active PASS" "PASS active:" "$cap"
    chk_has "doctor default PASS" "PASS default:" "$cap"
    chk_has "doctor backup PASS" "PASS backup:" "$cap"
    chk_has "doctor lock PASS" "PASS lock:" "$cap"
    chk_has "doctor Claude PASS" "PASS claude:" "$cap"
    chk_has "doctor shell PASS" "PASS shell:" "$cap"
    chk_not_has "doctor hides first fixture token" "fixture-alpha-secret" "$cap"
    chk_not_has "doctor hides credential prefix" "sk-ant-oat01-" "$cap"
    chk_not_has "doctor hides ambient credential" "ambient-credential-must-not-print" "$cap"
    chk "doctor preserves wallet bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
    chk "doctor preserves active bytes" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
    chk "diagnostics invoke fake Claude only once" "1" "$(wc -l < "$CCT_SHIM_LOG" | tr -d ' ')"
    chk "diagnostics invoke only --version" "--version" "$(cat "$CCT_SHIM_LOG")"

    cct status extra >/dev/null 2>&1
    chk "status unexpected arg -> 2" "2" "$?"
    cct doctor extra >/dev/null 2>&1
    chk "doctor unexpected arg -> 2" "2" "$?"
    cct add status >/dev/null 2>&1
    chk "status is a reserved label" "2" "$?"
    cct add doctor >/dev/null 2>&1
    chk "doctor is a reserved label" "2" "$?"
    cap="$(cct help)"
    chk_has "help documents status" "cct status" "$cap"
    chk_has "help documents doctor" "cct doctor" "$cap"
    rm -rf "$sb"
    return
  fi

  echo "-- corrupt fixtures fail without mutation or secret disclosure"
  rm -f "$CCT_ENV_FILE" "$CCT_ACTIVE_FILE" "$CCT_ENV_FILE.bak"
  before="$([ -e "$CCT_ENV_FILE" ] && echo present || echo missing)"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "missing wallet -> 1" "1" "$rc"
  chk_has "missing wallet classified" "FAIL wallet: missing" "$cap"
  chk "missing wallet is not created" "$before" "$([ -e "$CCT_ENV_FILE" ] && echo present || echo missing)"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=mode-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  chmod 644 "$CCT_ENV_FILE"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "mode-644 wallet -> 1" "1" "$rc"
  chk_has "mode-644 wallet classified" "FAIL wallet: mode 644" "$cap"
  chk_not_has "mode failure hides token" "mode-secret" "$cap"
  chk "mode failure preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  chk "mode failure preserves mode" "644" "$(wallet_mode "$CCT_ENV_FILE")"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=duplicate-secret-one' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_ALPHA=duplicate-secret-two'
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "duplicate key -> 1" "1" "$rc"
  chk_has "duplicate reports key only" "duplicate key CCT_TOKEN_ALPHA" "$cap"
  chk_not_has "duplicate hides first token" "duplicate-secret-one" "$cap"
  chk_not_has "duplicate hides second token" "duplicate-secret-two" "$cap"
  chk "duplicate preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_bad=invalid-key-secret'
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "empty token and malformed key -> 1" "1" "$rc"
  chk_has "empty token reports key only" "empty value for CCT_TOKEN_ALPHA" "$cap"
  chk_has "malformed key reports line only" "line 3: malformed key" "$cap"
  chk_not_has "malformed key hides token" "invalid-key-secret" "$cap"
  chk "empty/malformed fixture preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=orphan-base-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    '#cctlabel:CCT_TOKEN_GHOST=ghost'
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "orphan annotation -> 1" "1" "$rc"
  chk_has "orphan reports line/category only" "line 3: orphan annotation" "$cap"
  chk_not_has "orphan annotation key is redacted" "CCT_TOKEN_GHOST" "$cap"
  chk_not_has "orphan hides token" "orphan-base-secret" "$cap"
  chk "orphan preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=stale-active-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  printf '%s\n' ghost > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "stale active -> 1" "1" "$rc"
  chk_has "stale active classified" "FAIL active: unresolved label" "$cap"
  chk_not_has "stale active hides token" "stale-active-secret" "$cap"
  chk "stale active preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  chk "stale active preserves active file" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
  rm -f "$CCT_ACTIVE_FILE"

  echo "-- syntax-valid active labels are trusted only when they resolve in the wallet"
  local long_active long_key source_cap
  long_active="$(printf '%096d' 0 | tr '0' 'a')"
  long_key="$(printf '%s' "$long_active" | tr '[:lower:]' '[:upper:]')"
  printf '%s\n' "$long_active" > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  cap="$(cct status 2>&1)"; rc=$?
  chk "unresolved long active status remains available -> 0" "0" "$rc"
  chk_has "unresolved long active status uses fixed classification" "active: invalid" "$cap"
  chk_not_has "unresolved long active status never prints raw label" "$long_active" "$cap"
  cap="$(cct active 2>&1)"; rc=$?
  chk "unresolved long active display -> 0" "0" "$rc"
  chk_has "unresolved long active display is none" "활성 계정 없음" "$cap"
  chk_not_has "unresolved long active display never prints raw label" "$long_active" "$cap"
  source_cap="$(
    CLAUDE_CODE_OAUTH_TOKEN='' PATH="$sb/bin:$PATH" CCT_ENV_FILE="$CCT_ENV_FILE" \
      CCT_ACTIVE_FILE="$CCT_ACTIVE_FILE" CCT_STICKY=1 \
      bash -c ". '$REPO/cct.sh'; printf 'auth=[%s]\\n' \"\${CLAUDE_CODE_OAUTH_TOKEN:+set}\"" 2>&1
  )"
  chk_has "unresolved long active source loads no auth" "auth=[]" "$source_cap"
  chk_not_has "unresolved long active source never prints raw label" "$long_active" "$source_cap"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "unresolved long active doctor -> 1" "1" "$rc"
  chk_has "unresolved long active doctor is fixed output" "FAIL active: unresolved label" "$cap"
  chk_not_has "unresolved long active doctor never prints raw label" "$long_active" "$cap"

  write_account_fixture "$CCT_ENV_FILE" \
    "CCT_TOKEN_${long_key}=long-label-secret" \
    "#cctlabel:CCT_TOKEN_${long_key}=${long_active}"
  cap="$(cct status 2>&1)"; rc=$?
  chk "resolved long active status -> 0" "0" "$rc"
  chk_has "resolved long active status may display label" "active: $long_active" "$cap"
  cap="$(cct active 2>&1)"; rc=$?
  chk "resolved long active display -> 0" "0" "$rc"
  chk_has "resolved long active display may display label" "활성 계정: $long_active" "$cap"
  source_cap="$(
    CLAUDE_CODE_OAUTH_TOKEN='' PATH="$sb/bin:$PATH" CCT_ENV_FILE="$CCT_ENV_FILE" \
      CCT_ACTIVE_FILE="$CCT_ACTIVE_FILE" CCT_STICKY=1 \
      bash -c ". '$REPO/cct.sh'; printf 'auth=[%s]\\n' \"\${CLAUDE_CODE_OAUTH_TOKEN:+set}\"" 2>&1
  )"
  chk_has "resolved long active source loads auth" "auth=[set]" "$source_cap"
  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=stale-active-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  rm -f "$CCT_ACTIVE_FILE"

  echo "-- malformed active content is never printed, trusted, or sourced"
  local active_prefix active_tail active_payload
  active_prefix='sk-ant-'
  active_tail='oat01-active-private-material'
  active_payload="alpha ${active_prefix}${active_tail} user@example.com org_id=org-private"
  printf '%s\n' "$active_payload" > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
  cap="$(cct status 2>&1)"; rc=$?
  chk "malformed active status remains available -> 0" "0" "$rc"
  chk_has "malformed active status uses fixed classification" "active: invalid" "$cap"
  chk_not_has "malformed active status hides credential prefix" "${active_prefix}${active_tail}" "$cap"
  chk_not_has "malformed active status hides email" "user@example.com" "$cap"
  chk_not_has "malformed active status hides org metadata" "org_id=" "$cap"
  cap="$(cct active 2>&1)"; rc=$?
  chk "malformed active display -> 0" "0" "$rc"
  chk_has "malformed active display treats value as absent" "활성 계정 없음" "$cap"
  chk_not_has "malformed active display hides credential material" "${active_prefix}${active_tail}" "$cap"
  source_cap="$(CLAUDE_CODE_OAUTH_TOKEN='' PATH="$sb/bin:$PATH" CCT_ENV_FILE="$CCT_ENV_FILE" CCT_ACTIVE_FILE="$CCT_ACTIVE_FILE" \
    bash -c ". '$REPO/cct.sh'; printf 'token=[%s]\\n' \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\"" 2>&1)"
  chk_has "malformed active source does not select account" "token=[<unset>]" "$source_cap"
  chk_not_has "malformed active source hides credential material" "${active_prefix}${active_tail}" "$source_cap"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "malformed active doctor -> 1" "1" "$rc"
  chk_has "malformed active doctor uses fixed classification" "FAIL active: malformed label" "$cap"
  chk_not_has "malformed active doctor hides credential material" "${active_prefix}${active_tail}" "$cap"
  chk "malformed active diagnostics preserve file" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"

  printf '%s\n%s\n' alpha "${active_prefix}${active_tail}" > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  cap="$(cct status 2>&1)"; rc=$?
  chk "multiline active status remains available -> 0" "0" "$rc"
  chk_has "multiline active status uses fixed classification" "active: invalid" "$cap"
  chk_not_has "multiline active status hides credential material" "${active_prefix}${active_tail}" "$cap"

  printf '%s\n' alpha > "$CCT_ACTIVE_FILE"
  chmod 644 "$CCT_ACTIVE_FILE"
  active_before="$(wallet_sha "$CCT_ACTIVE_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "mode-644 active -> 1" "1" "$rc"
  chk_has "mode-644 active classified" "FAIL active: mode 644" "$cap"
  chk "active mode failure preserves bytes" "$active_before" "$(wallet_sha "$CCT_ACTIVE_FILE")"
  chk "active mode failure preserves mode" "644" "$(wallet_mode "$CCT_ACTIVE_FILE")"
  rm -f "$CCT_ACTIVE_FILE"

  target="$sb/active-target"
  printf '%s\n' alpha > "$target"
  chmod 600 "$target"
  ln -s "$target" "$CCT_ACTIVE_FILE"
  cap="$(cct status 2>&1)"; rc=$?
  chk "symlink active status remains available -> 0" "0" "$rc"
  chk_has "symlink active status is invalid" "active: invalid" "$cap"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "symlink active doctor -> 1" "1" "$rc"
  chk_has "symlink active doctor classified" "FAIL active: symbolic link" "$cap"
  rm -f "$CCT_ACTIVE_FILE"

  cap="$(CCT_DEFAULT_LABEL=ghost cct doctor 2>&1)"; rc=$?
  chk "stale default -> 1" "1" "$rc"
  chk_has "stale default classified" "FAIL default: unresolved label" "$cap"
  chk_not_has "stale default hides token" "stale-active-secret" "$cap"

  cap="$(PATH="/usr/bin:/bin" cct doctor 2>&1)"; rc=$?
  chk "missing Claude -> 1" "1" "$rc"
  chk_has "missing Claude classified" "FAIL claude: missing" "$cap"

  mkdir "$sb/hang-bin"
  cat > "$sb/hang-bin/claude" <<'SHIM'
#!/bin/sh
printf '%s\n' "$$" > "$CCT_HANG_PID_FILE"
while :; do :; done
SHIM
  chmod 700 "$sb/hang-bin/claude"
  started="$(date +%s)"
  cap="$(CCT_HANG_PID_FILE="$sb/hang.pid" PATH="$sb/hang-bin:/usr/bin:/bin" cct status 2>&1)"; rc=$?
  elapsed=$(($(date +%s) - started))
  hang_pid="$(cat "$sb/hang.pid" 2>/dev/null)"
  chk "hung Claude version keeps status responsive -> 0" "0" "$rc"
  chk "hung Claude version is bounded" "yes" "$([ "$elapsed" -le 8 ] && echo yes || echo no)"
  chk_has "hung Claude version reports unavailable" "claude-version: unavailable" "$cap"
  chk "hung Claude version process is gone" "gone" \
    "$([ -n "$hang_pid" ] && kill -0 "$hang_pid" 2>/dev/null && echo live || echo gone)"

  now="$(date +%s)"
  mkdir "$CCT_ENV_FILE.lock"
  printf '%s %s\n' "$$" "$now" > "$CCT_ENV_FILE.lock/owner"
  before="$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "recent live lock is warning-only -> 0" "0" "$rc"
  chk_has "recent live lock classified WARN" "WARN lock: live mutation in progress" "$cap"
  chk "live lock owner preserved" "$before" "$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  rm -rf "$CCT_ENV_FILE.lock"

  dead_pid=999999
  while kill -0 "$dead_pid" 2>/dev/null; do dead_pid=$((dead_pid+1)); done
  mkdir "$CCT_ENV_FILE.lock"
  printf '%s %s\n' "$dead_pid" "$((now-120))" > "$CCT_ENV_FILE.lock/owner"
  before="$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "dead/stale lock -> 1" "1" "$rc"
  chk_has "dead/stale lock classified FAIL" "FAIL lock: dead or stale owner" "$cap"
  chk "dead/stale lock is not recovered" "$before" "$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  rm -rf "$CCT_ENV_FILE.lock"

  mkdir "$CCT_ENV_FILE.lock"
  printf '%s\n' 'malformed-owner-secret' > "$CCT_ENV_FILE.lock/owner"
  before="$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "malformed lock -> 1" "1" "$rc"
  chk_has "malformed lock classified FAIL" "FAIL lock: malformed owner metadata" "$cap"
  chk_not_has "malformed lock hides owner contents" "malformed-owner-secret" "$cap"
  chk "malformed lock is not deleted" "$before" "$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  rm -rf "$CCT_ENV_FILE.lock"

  cp "$CCT_ENV_FILE" "$CCT_ENV_FILE.bak"
  chmod 644 "$CCT_ENV_FILE.bak"
  before="$(wallet_sha "$CCT_ENV_FILE.bak")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "mode-644 backup -> 1" "1" "$rc"
  chk_has "mode-644 backup classified" "FAIL backup: mode 644" "$cap"
  chk "backup mode failure preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE.bak")"
  chk "backup mode failure preserves mode" "644" "$(wallet_mode "$CCT_ENV_FILE.bak")"
  rm -f "$CCT_ENV_FILE.bak"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=redaction-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'BROKEN sk-ant-oat01-never-print-this'
  before="$(wallet_sha "$CCT_ENV_FILE")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "malformed wallet line -> 1" "1" "$rc"
  chk_has "malformed wallet reports line number only" "line 3: malformed entry" "$cap"
  chk_not_has "malformed wallet hides token" "redaction-secret" "$cap"
  chk_not_has "malformed wallet hides raw line secret" "sk-ant-oat01-never-print-this" "$cap"
  chk "malformed wallet preserves bytes" "$before" "$(wallet_sha "$CCT_ENV_FILE")"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=other-key-alpha' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'DEEPSEEK_API_KEY=other-key-secret'
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "other env key in wallet -> 0" "0" "$rc"
  chk_has "other env key counted" "PASS structure: 1 account(s), 1 other key(s)" "$cap"
  chk_not_has "other env key hides value" "other-key-secret" "$cap"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=symlink-target-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  target="$sb/real-wallet"
  mv "$CCT_ENV_FILE" "$target"
  ln -s "$target" "$CCT_ENV_FILE"
  before="$(wallet_sha "$target")"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "symlink wallet -> 1" "1" "$rc"
  chk_has "symlink wallet classified" "FAIL wallet: symbolic link" "$cap"
  chk_not_has "symlink wallet hides token" "symlink-target-secret" "$cap"
  chk "symlink target preserves bytes" "$before" "$(wallet_sha "$target")"

  rm -f "$CCT_ENV_FILE"
  cp "$target" "$CCT_ENV_FILE"
  chmod 600 "$CCT_ENV_FILE"
  ln -s "$target" "$CCT_ENV_FILE.bak"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "symlink backup -> 1" "1" "$rc"
  chk_has "symlink backup classified" "FAIL backup: symbolic link" "$cap"
  rm -f "$CCT_ENV_FILE.bak"

  mkdir "$sb/lock-target"
  ln -s "$sb/lock-target" "$CCT_ENV_FILE.lock"
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "symlink lock -> 1" "1" "$rc"
  chk_has "symlink lock classified" "FAIL lock: symbolic link" "$cap"
  chk "symlink lock is not deleted" "yes" "$([ -L "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  rm -f "$CCT_ENV_FILE.lock"
  rm -rf "$sb"
}

test_runtime_regressions(){
  echo "== runtime regressions =="
  local sb out rc before after started elapsed wrapper_pid child_pid wrapper_state child_state
  unset CCT_ACTIVE_FILE CCT_DEFAULT_LABEL CCT_CLAUDE_FLAGS CCT_DISABLE_WEB_FEATURES \
    CCT_SHIM_LOG CLAUDE_CODE_OAUTH_TOKEN
  sb="$(mktemp -d)"
  mk_shim "$sb/bin"

  echo "-- Bash 3 nounset: empty launcher flags remain a valid argv"
  printf '%s\n' 'CCT_TOKEN_MAIN=runtime-main-secret' > "$sb/tokens.env"
  chmod 600 "$sb/tokens.env"
  out="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_SKIP_PERMS=0 CCT_STICKY=0 \
    bash -uc ". '$REPO/cct.sh'; cct --model sonnet" 2>&1)"; rc=$?
  chk "Bash 3 set -u opt-out launch -> 0" "0" "$rc"
  chk_has "Bash 3 launch preserves user argv" "--model sonnet" "$out"
  chk_not_has "Bash 3 launch omits skip-permissions" "--dangerously-skip-permissions" "$out"
  out="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_SKIP_PERMS=0 CCT_STICKY=0 CCT_CLAUDE_FLAGS='--extra-flag' \
    bash -uc ". '$REPO/cct.sh'; cct --model sonnet" 2>&1)"; rc=$?
  chk "Bash 3 set -u extra flags launch -> 0" "0" "$rc"
  chk_has "Bash 3 launch preserves extra flag" "--extra-flag" "$out"
  chk_has "Bash 3 extra flags preserve user argv" "--model sonnet" "$out"
  out="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_SKIP_PERMS=0 CCT_STICKY=0 CCT_CLAUDE_FLAGS=' 	  ' \
    bash -uc ". '$REPO/cct.sh'; cct --model sonnet" 2>&1)"; rc=$?
  chk "Bash 3 set -u whitespace-only flags launch -> 0" "0" "$rc"
  chk_has "Bash 3 whitespace-only flags append no argv" \
    "args=[$FB_SETTINGS_ARG --model sonnet] argc=[4]" "$(printf '%s' "$out" | fb_norm)"
  if command -v zsh >/dev/null 2>&1; then
    out="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" \
      CCT_SKIP_PERMS=0 CCT_STICKY=0 CCT_CLAUDE_FLAGS='--extra-flag' \
      zsh -uc ". '$REPO/cct.sh'; cct --model sonnet" 2>&1)"; rc=$?
    chk "Zsh nounset opt-out launch -> 0" "0" "$rc"
    chk_has "Zsh launch preserves exact extra flag and user argv" \
      "args=[--extra-flag $FB_SETTINGS_ARG --model sonnet] argc=[5]" "$(printf '%s' "$out" | fb_norm)"
    out="$(PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/tokens.env" \
      CCT_SKIP_PERMS=0 CCT_STICKY=0 CCT_CLAUDE_FLAGS=' 	  ' \
      zsh -uc ". '$REPO/cct.sh'; cct --model sonnet" 2>&1)"; rc=$?
    chk "Zsh nounset whitespace-only flags launch -> 0" "0" "$rc"
    chk_has "Zsh whitespace-only flags append no argv" \
      "args=[$FB_SETTINGS_ARG --model sonnet] argc=[4]" "$(printf '%s' "$out" | fb_norm)"
  fi

  echo "-- errexit+pipefail: failed version probe is status data, not shell control flow"
  mkdir "$sb/version-bin"
  cat > "$sb/version-bin/claude" <<'SHIM'
#!/bin/sh
if [ "${1-}" = "--version" ]; then
  printf '%s\n' 'Claude Code fixture 9.8.7'
  printf '%s\n' 'version-stderr-private-material' >&2
  exit 7
fi
exit 0
SHIM
  chmod 700 "$sb/version-bin/claude"
  out="$(PATH="$sb/version-bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_STICKY=0 bash -c ". '$REPO/cct.sh'; cct status" 2>&1)"; rc=$?
  chk "default Bash status with safe version and rc=7 -> 0" "0" "$rc"
  chk_has "default Bash status rejects stdout from failed probe" \
    "claude-version: unavailable" "$out"
  chk_not_has "default Bash status hides failed safe-looking version" \
    "Claude Code fixture 9.8.7" "$out"
  if command -v zsh >/dev/null 2>&1; then
    out="$(PATH="$sb/version-bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
      CCT_STICKY=0 zsh -c ". '$REPO/cct.sh'; cct status" 2>&1)"; rc=$?
    chk "default Zsh status with safe version and rc=7 -> 0" "0" "$rc"
    chk_has "default Zsh status rejects stdout from failed probe" \
      "claude-version: unavailable" "$out"
    chk_not_has "default Zsh status hides failed safe-looking version" \
      "Claude Code fixture 9.8.7" "$out"
  fi
  out="$(PATH="$sb/version-bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_STICKY=0 bash -e -o pipefail -c \
    ". '$REPO/cct.sh'; cct status; printf '%s\\n' FOLLOWING-COMMAND-REACHED" 2>&1)"; rc=$?
  chk "strict status with version rc=7 -> 0" "0" "$rc"
  chk_has "strict status reports fixed unavailable version" "claude-version: unavailable" "$out"
  chk_has "strict status reaches following command" "FOLLOWING-COMMAND-REACHED" "$out"
  chk_not_has "strict status suppresses version stderr" "version-stderr-private-material" "$out"
  PATH="$sb/version-bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" \
    CCT_STICKY=0 bash -e -o pipefail -c \
    ". '$REPO/cct.sh'; cct status extra" >/dev/null 2>&1
  rc=$?
  chk "strict status unexpected args -> 2" "2" "$rc"

  echo "-- timeout and gtimeout receive a kill-after grace period"
  mkdir "$sb/timeout-bin" "$sb/gtimeout-bin"
  cat > "$sb/timeout-bin/timeout" <<'SHIM'
#!/bin/sh
printf '%s\n' "${1-}" "${2-}" "${3-}" > "$CCT_TIMEOUT_ARGS"
[ "${1-}" = "-k" ] && [ "${2-}" = "1" ] || exit 125
shift 3
exec "$@"
SHIM
  cp "$sb/timeout-bin/timeout" "$sb/gtimeout-bin/gtimeout"
  chmod 700 "$sb/timeout-bin/timeout" "$sb/gtimeout-bin/gtimeout"
  PATH="$sb/timeout-bin" CCT_STICKY=0 CCT_TIMEOUT_ARGS="$sb/timeout.args" \
    /bin/bash -c ". '$REPO/cct.sh'; _cct_timeout_path(){ builtin printf '%s' '$sb/timeout-bin/timeout'; }; _cct_run_limited 2 /bin/sh -c 'exit 7'" \
      >/dev/null 2>&1
  rc=$?
  chk "timeout branch preserves normal exit status" "7" "$rc"
  chk "timeout branch passes kill-after and duration" $'-k\n1\n2' \
    "$(cat "$sb/timeout.args" 2>/dev/null)"
  PATH="$sb/timeout-bin" CCT_STICKY=0 CCT_TIMEOUT_ARGS="$sb/timeout.args" \
    /bin/bash -c ". '$REPO/cct.sh'; _cct_timeout_path(){ builtin printf '%s' '$sb/timeout-bin/timeout'; }; _cct_run_limited 2 /bin/sh -c 'kill -TERM \$\$'" \
      >/dev/null 2>&1
  chk "timeout branch preserves signal exit status" "143" "$?"
  PATH="$sb/gtimeout-bin" CCT_STICKY=0 CCT_TIMEOUT_ARGS="$sb/gtimeout.args" \
    /bin/bash -c ". '$REPO/cct.sh'; _cct_timeout_path(){ builtin printf '%s' '$sb/gtimeout-bin/gtimeout'; }; _cct_run_limited 2 /bin/sh -c 'exit 7'" \
      >/dev/null 2>&1
  rc=$?
  chk "gtimeout branch preserves normal exit status" "7" "$rc"
  chk "gtimeout branch passes kill-after and duration" $'-k\n1\n2' \
    "$(cat "$sb/gtimeout.args" 2>/dev/null)"

  echo "-- Perl timeout fallback terminates the complete Claude process group"
  mkdir "$sb/perl-bin"
  ln -s "$(command -v perl)" "$sb/perl-bin/perl"
  ln -s "$(command -v awk)" "$sb/perl-bin/awk"
  cat > "$sb/perl-ignore.sh" <<'SHIM'
#!/bin/sh
trap '' TERM
printf '%s\n' "$$" > "$CCT_REPEAT_WRAPPER"
/bin/sh -c '
  trap "" TERM
  printf "%s\n" "$$" > "$CCT_REPEAT_CHILD"
  /bin/sleep 15
' &
wait "$!"
SHIM
  chmod 700 "$sb/perl-ignore.sh"
  mkdir "$sb/perl-repeat"
  local repeat_jobs=() repeat_id repeat_rc repeat_pid repeat_ok=1
  started="$(date +%s)"
  for repeat_id in 1 2 3 4 5 6 7 8 9 10; do
    (
      PATH="$sb/perl-bin" CCT_STICKY=0 \
        CCT_REPEAT_WRAPPER="$sb/perl-repeat/$repeat_id.wrapper" \
        CCT_REPEAT_CHILD="$sb/perl-repeat/$repeat_id.child" \
        /bin/bash -c \
          ". '$REPO/cct.sh'; _cct_timeout_path(){ builtin printf '%s' ''; }; _cct_run_limited 0.2 '$sb/perl-ignore.sh'" \
          >/dev/null 2>&1
      printf '%s\n' "$?" > "$sb/perl-repeat/$repeat_id.rc"
    ) &
    repeat_jobs+=("$!")
  done
  for repeat_pid in "${repeat_jobs[@]}"; do
    wait "$repeat_pid" || true
  done
  elapsed=$(($(date +%s) - started))
  for repeat_id in 1 2 3 4 5 6 7 8 9 10; do
    repeat_rc="$(cat "$sb/perl-repeat/$repeat_id.rc" 2>/dev/null)"
    [ "$repeat_rc" = "124" ] || repeat_ok=0
    wrapper_pid="$(cat "$sb/perl-repeat/$repeat_id.wrapper" 2>/dev/null)"
    child_pid="$(cat "$sb/perl-repeat/$repeat_id.child" 2>/dev/null)"
    [ -z "$wrapper_pid" ] || ! kill -0 "$wrapper_pid" 2>/dev/null || repeat_ok=0
    [ -z "$child_pid" ] || ! kill -0 "$child_pid" 2>/dev/null || repeat_ok=0
  done
  chk "Perl fallback repeat returns 124 and reaps all process groups" "1" "$repeat_ok"
  chk "Perl fallback repeat is deterministically bounded" "yes" \
    "$([ "$elapsed" -le 8 ] && echo yes || echo no)"
  cat > "$sb/perl-bin/claude" <<'SHIM'
#!/bin/sh
printf '%s\n' "$$" > "$CCT_TIMEOUT_WRAPPER_PID"
/bin/sleep 60 </dev/null >/dev/null 2>&1 &
child=$!
printf '%s\n' "$child" > "$CCT_TIMEOUT_CHILD_PID"
wait "$child"
SHIM
  chmod 700 "$sb/perl-bin/claude"
  started="$(date +%s)"
  out="$(
    PATH="$sb/perl-bin" CCT_ENV_FILE="$sb/perl-wallet" CCT_ACTIVE_FILE="$sb/perl-active" \
      CCT_STICKY=0 CCT_TIMEOUT_WRAPPER_PID="$sb/wrapper.pid" \
      CCT_TIMEOUT_CHILD_PID="$sb/child.pid" \
      /bin/bash -e -o pipefail -c \
      ". '$REPO/cct.sh'; _cct_timeout_path(){ builtin printf '%s' ''; }; cct status; printf '%s\\n' PERL-TIMEOUT-FOLLOWING" 2>&1
  )"; rc=$?
  elapsed=$(($(date +%s) - started))
  wrapper_pid="$(cat "$sb/wrapper.pid" 2>/dev/null)"
  child_pid="$(cat "$sb/child.pid" 2>/dev/null)"
  wrapper_state="$([ -n "$wrapper_pid" ] && kill -0 "$wrapper_pid" 2>/dev/null && echo live || echo gone)"
  child_state="$([ -n "$child_pid" ] && kill -0 "$child_pid" 2>/dev/null && echo live || echo gone)"
  [ "$wrapper_state" = "gone" ] || kill -KILL "$wrapper_pid" 2>/dev/null || true
  [ "$child_state" = "gone" ] || kill -KILL "$child_pid" 2>/dev/null || true
  chk "Perl descendant timeout status -> 0" "0" "$rc"
  chk "Perl descendant timeout is bounded" "yes" "$([ "$elapsed" -le 8 ] && echo yes || echo no)"
  chk_has "Perl descendant timeout reports unavailable" "claude-version: unavailable" "$out"
  chk_has "Perl descendant timeout reaches following command" "PERL-TIMEOUT-FOLLOWING" "$out"
  chk "Perl timeout wrapper is gone" "gone" "$wrapper_state"
  chk "Perl timeout child is gone" "gone" "$child_state"
  PATH="$sb/perl-bin" CCT_STICKY=0 /bin/bash -c \
    ". '$REPO/cct.sh'; _cct_run_limited 2 /bin/sh -c 'exit 7'" >/dev/null 2>&1
  chk "Perl fallback preserves normal exit status" "7" "$?"
  PATH="$sb/perl-bin" CCT_STICKY=0 /bin/bash -c \
    ". '$REPO/cct.sh'; _cct_run_limited 2 /bin/sh -c 'kill -TERM \$\$'" >/dev/null 2>&1
  chk "Perl fallback preserves signal exit status" "143" "$?"

  echo "-- sticky rotation refreshes only the active account after durable commit"
  mkdir "$sb/sticky"
  write_account_fixture "$sb/sticky/tokens.env" \
    'CCT_TOKEN_ALPHA=runtime-alpha-old' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=runtime-beta-old' \
    '#cctlabel:CCT_TOKEN_BETA=beta'
  printf '%s\n' alpha > "$sb/sticky/active"
  chmod 600 "$sb/sticky/active"
  out="$(
    PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/sticky/tokens.env" \
      CCT_ACTIVE_FILE="$sb/sticky/active" CCT_STICKY=1 \
      bash -c "
        . '$REPO/cct.sh'
        CCT_DISABLE_WEB_FEATURES=0
        cct add alpha <<< runtime-alpha-new >/dev/null
        printf 'token=[%s] web=[%s,%s,%s,%s,%s,%s,%s]\\n' \
          \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\" \
          \"\${CLAUDE_CODE_DISABLE_ADVISOR_TOOL:-<unset>}\" \
          \"\${DISABLE_TELEMETRY:-<unset>}\" \
          \"\${DISABLE_ERROR_REPORTING:-<unset>}\" \
          \"\${DISABLE_BUG_COMMAND:-<unset>}\" \
          \"\${DISABLE_FEEDBACK_COMMAND:-<unset>}\" \
          \"\${CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH:-<unset>}\" \
          \"\${CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC:-<unset>}\"
        printf 'anth=[%s]\\n' \"\${ANTHROPIC_OAUTH_TOKEN:-<unset>}\"
        cct add beta <<< runtime-beta-new >/dev/null
        printf 'after-nonactive=[%s]\\n' \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\"
        printf 'after-nonactive-anth=[%s]\\n' \"\${ANTHROPIC_OAUTH_TOKEN:-<unset>}\"
      " 2>&1
  )"; rc=$?
  chk "active and non-active rotations -> 0" "0" "$rc"
  chk_has "active rotation refreshes current token and web env" \
    "token=[runtime-alpha-new] web=[<unset>,<unset>,<unset>,<unset>,<unset>,<unset>,<unset>]" "$out"
  chk_has "active rotation refreshes ANTHROPIC mirror (gjc/aside 추종)" \
    "anth=[runtime-alpha-new]" "$out"
  chk_has "non-active rotation preserves current token" \
    "after-nonactive=[runtime-alpha-new]" "$out"
  chk_has "non-active rotation preserves ANTHROPIC mirror" \
    "after-nonactive-anth=[runtime-alpha-new]" "$out"
  out="$(
    PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/sticky/tokens.env" \
      CCT_ACTIVE_FILE="$sb/sticky/active" CCT_STICKY=1 CCT_DISABLE_WEB_FEATURES=0 \
      bash -c ". '$REPO/cct.sh'; printf 'new-shell=[%s]\\n' \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\"" 2>&1
  )"
  chk_has "new shell loads rotated active token" "new-shell=[runtime-alpha-new]" "$out"
  before="$(wallet_sha "$sb/sticky/tokens.env")"
  rm -f "$sb/sticky/tokens.env.bak"
  mkdir "$sb/sticky/tokens.env.bak"
  out="$(
    PATH="$sb/bin:$PATH" CCT_ENV_FILE="$sb/sticky/tokens.env" \
      CCT_ACTIVE_FILE="$sb/sticky/active" CCT_STICKY=1 \
      bash -c "
        . '$REPO/cct.sh'
        cct add alpha <<< runtime-alpha-failed >/dev/null 2>&1
        rc=\$?
        printf 'rc=[%s] token=[%s]\\n' \"\$rc\" \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\"
      " 2>&1
  )"
  after="$(wallet_sha "$sb/sticky/tokens.env")"
  chk_has "failed active rotation keeps old current token" \
    "rc=[1] token=[runtime-alpha-new]" "$out"
  chk "failed active rotation preserves wallet" "$before" "$after"
  rm -rf "$sb/sticky/tokens.env.bak"

  echo "-- relative wallet and active overrides stay files in the current directory"
  mkdir "$sb/relative" "$sb/path with spaces"
  out="$(
    cd "$sb/relative" || exit
    PATH="$sb/bin:$PATH" CCT_ENV_FILE=tokens.env CCT_ACTIVE_FILE=active \
      CCT_STICKY=1 bash -c "
        . '$REPO/cct.sh'
        printf '%s\\n' runtime-relative | cct add alpha >/dev/null
        cct alpha >/dev/null 2>&1
        printf 'active-path=[%s] token=[%s]\\n' \"\$(_cct_active_file)\" \
          \"\${CLAUDE_CODE_OAUTH_TOKEN:-<unset>}\"
        cct off >/dev/null
      " 2>&1
  )"; rc=$?
  chk "relative explicit state lifecycle -> 0" "0" "$rc"
  chk_has "relative explicit active path remains literal file" \
    "active-path=[active] token=[runtime-relative]" "$out"
  chk "relative wallet is a regular file" "yes" \
    "$([ -f "$sb/relative/tokens.env" ] && echo yes || echo no)"
  chk "relative active is removed by off" "no" \
    "$([ -e "$sb/relative/active" ] && echo yes || echo no)"
  chk "relative names did not become directories" "no,no" \
    "$([ -d "$sb/relative/tokens.env" ] && echo yes || echo no),$([ -d "$sb/relative/active" ] && echo yes || echo no)"

  write_account_fixture "$sb/path with spaces/tokens.env" \
    'CCT_TOKEN_ALPHA=runtime-spaced-secret' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  out="$(
    cd "$sb/path with spaces" || exit
    PATH="$sb/bin:$PATH" CCT_ENV_FILE=tokens.env CCT_STICKY=1 bash -c "
      . '$REPO/cct.sh'
      cct alpha >/dev/null 2>&1
      printf 'default-active=[%s] value=[%s]\\n' \"\$(_cct_active_file)\" \
        \"\$(cat ./cct-active 2>/dev/null)\"
    " 2>&1
  )"; rc=$?
  chk "relative default active path with spaced cwd -> 0" "0" "$rc"
  chk_has "relative wallet default active is sibling file" \
    "default-active=[./cct-active] value=[alpha]" "$out"
  chk "relative wallet path did not become a directory" "no" \
    "$([ -d "$sb/path with spaces/tokens.env" ] && echo yes || echo no)"

  rm -rf "$sb"
}

test_final4_runtime_security(){
  echo "== final4 runtime and security regressions =="
  local sb cap rc before target marker marker_name shell hostile_out
  sb="$(mktemp -d)"
  mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_ACTIVE_FILE="$sb/active"
  export CCT_DEFAULT_LABEL=alpha
  export CCT_STICKY=0
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"

  echo "-- unsafe primary wallet paths fail closed"
  target="$sb/wallet-target"
  write_account_fixture "$target" \
    'CCT_TOKEN_ALPHA=fixture-existing-material' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  ln -s "$target" "$CCT_ENV_FILE"
  before="$(wallet_sha "$target")"
  cap="$(builtin printf '%s\n' fixture-new-material | cct add beta 2>&1)"; rc=$?
  chk "symlink wallet add is refused" "1" "$rc"
  chk "symlink wallet remains a link" "yes" \
    "$([ -L "$CCT_ENV_FILE" ] && echo yes || echo no)"
  chk "symlink wallet target stays unchanged" "$before" "$(wallet_sha "$target")"
  chk "symlink wallet creates no backup" "no" \
    "$([ -e "$CCT_ENV_FILE.bak" ] && echo yes || echo no)"
  chk_not_has "symlink wallet add prints no success" "완료" "$cap"
  cap="$(cct ls 2>&1)"; rc=$?
  chk "symlink wallet ls is refused" "1" "$rc"
  cap="$(cct alpha --version 2>&1)"; rc=$?
  chk "symlink wallet launch is refused" "1" "$rc"

  rm -f "$CCT_ENV_FILE"
  ln -s "$target" "$CCT_ENV_FILE"
  cap="$(cct rm alpha --force 2>&1)"; rc=$?
  chk "symlink wallet remove is refused" "1" "$rc"
  chk "refused remove preserves symlink" "yes" \
    "$([ -L "$CCT_ENV_FILE" ] && echo yes || echo no)"
  rm -f "$CCT_ENV_FILE"
  ln -s "$target" "$CCT_ENV_FILE"
  cap="$(cct rename alpha primary 2>&1)"; rc=$?
  chk "symlink wallet rename is refused" "1" "$rc"
  chk "refused rename preserves symlink" "yes" \
    "$([ -L "$CCT_ENV_FILE" ] && echo yes || echo no)"
  chk "all symlink refusals preserve target" "$before" "$(wallet_sha "$target")"

  rm -f "$CCT_ENV_FILE"
  mkfifo "$CCT_ENV_FILE"
  CCT_ENV_FILE="$CCT_ENV_FILE" CCT_ACTIVE_FILE="$CCT_ACTIVE_FILE" CCT_STICKY=0 \
    /bin/bash -c "
      . '$REPO/cct.sh'
      _cct_run_limited 0.4 /bin/bash -c \
        'CCT_ENV_FILE=\"\$CCT_ENV_FILE\" CCT_ACTIVE_FILE=\"\$CCT_ACTIVE_FILE\" CCT_STICKY=0; export CCT_ENV_FILE CCT_ACTIVE_FILE CCT_STICKY; . \"$REPO/cct.sh\"; builtin printf \"%s\\n\" fixture-new-material | cct add beta'
    " >/dev/null 2>&1
  rc=$?
  chk "FIFO wallet add fails without timeout" "1" "$rc"
  chk "FIFO wallet is preserved" "yes" "$([ -p "$CCT_ENV_FILE" ] && echo yes || echo no)"
  chk "FIFO wallet creates no backup" "no" \
    "$([ -e "$CCT_ENV_FILE.bak" ] && echo yes || echo no)"

  rm -f "$CCT_ENV_FILE"
  mkdir "$CCT_ENV_FILE"
  cap="$(builtin printf '%s\n' fixture-new-material | cct add beta 2>&1)"; rc=$?
  chk "directory wallet add is refused" "1" "$rc"
  chk "directory wallet is preserved" "yes" \
    "$([ -d "$CCT_ENV_FILE" ] && echo yes || echo no)"
  chk_not_has "directory wallet add prints no success" "완료" "$cap"

  echo "-- hostile command names cannot observe token material"
  rm -rf "$CCT_ENV_FILE"
  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=fixture-existing-material' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  marker="$sb/intercept"
  # shellcheck disable=SC2317,SC2329,SC2059
  printf(){
    case "$*" in *fixture-new-material*) : > "$marker.printf" ;; esac
    builtin printf "$@"
  }
  # shellcheck disable=SC2317,SC2329
  tr(){
    local data
    data="$(cat)"
    case "$data" in *fixture-new-material*) : > "$marker.tr" ;; esac
    builtin printf '%s' "$data" | /usr/bin/tr "$@"
  }
  # shellcheck disable=SC2317,SC2329
  awk(){
    [ "${tok-}" != "fixture-new-material" ] || : > "$marker.awk"
    /usr/bin/awk "$@"
  }
  # shellcheck disable=SC2317,SC2329
  mktemp(){ [ "${tok-}" != "fixture-new-material" ] || : > "$marker.mktemp"; command mktemp "$@"; }
  # shellcheck disable=SC2317,SC2329
  chmod(){ [ "${tok-}" != "fixture-new-material" ] || : > "$marker.chmod"; command chmod "$@"; }
  # shellcheck disable=SC2317,SC2329
  cp(){ [ "${tok-}" != "fixture-new-material" ] || : > "$marker.cp"; command cp "$@"; }
  # shellcheck disable=SC2317,SC2329
  mv(){ [ "${tok-}" != "fixture-new-material" ] || : > "$marker.mv"; command mv "$@"; }
  builtin printf '%s\n' fixture-new-material | cct add beta >/dev/null 2>&1
  rc=$?
  unset -f printf tr awk mktemp chmod cp mv
  chk "hostile-function add remains successful" "0" "$rc"
  for marker_name in printf tr awk mktemp chmod cp mv; do
    chk "hostile $marker_name cannot observe new token" "safe" \
      "$([ -e "$marker.$marker_name" ] && echo captured || echo safe)"
  done
  # shellcheck disable=SC2317,SC2329
  curl(){
    local data
    data="$(cat)"
    case "$data" in *fixture-existing-material*) : > "$marker.curl" ;; esac
    builtin printf '%s\n' 'anthropic-organization-id: 12345678'
  }
  cct usage alpha >/dev/null 2>&1
  rc=$?
  unset -f curl
  chk "usage probe remains callable" "0" "$rc"
  chk "hostile curl cannot observe bearer material" "safe" \
    "$([ -e "$marker.curl" ] && echo captured || echo safe)"
  (
    # shellcheck disable=SC2317,SC2329
    read(){
      builtin read -r "$@"
      read_rc=$?
      case "${tok-}:${REPLY-}" in *fixture-clean-worker-material*) : > "$marker.read" ;; esac
      return "$read_rc"
    }
    # shellcheck disable=SC2317,SC2329
    unset(){ : > "$marker.unset"; return 0; }
    /usr/bin/printf '%s\n' fixture-clean-worker-material | cct add cleanworker >/dev/null 2>&1
  )
  rc=$?
  chk "clean worker survives hostile read and unset" "0" "$rc"
  (
    # shellcheck disable=SC2317,SC2329
    builtin(){
      case "$*:${CLAUDE_CODE_OAUTH_TOKEN:-}" in *fixture-existing-material*) : > "$marker.builtin" ;; esac
      return 1
    }
    # shellcheck disable=SC2317,SC2329
    command(){
      case "${CLAUDE_CODE_OAUTH_TOKEN:-}" in *fixture-existing-material*) : > "$marker.command" ;; esac
      return 1
    }
    cct alpha --version >/dev/null 2>&1
  )
  rc=$?
  chk "direct launcher survives hostile command builtins" "0" "$rc"
  for marker_name in read builtin command; do
    chk "hostile $marker_name cannot observe token lifecycle" "safe" \
      "$([ -e "$marker.$marker_name" ] && echo captured || echo safe)"
  done

  echo "-- sticky active rotation keeps refreshed token out of hostile parent functions"
  for shell in /bin/bash /bin/zsh; do
    [ -x "$shell" ] || continue
    mkdir -p "$sb/${shell##*/}"
    for marker_name in unset export read builtin command _cct_apply_env; do
      # shellcheck disable=SC2016
      hostile_out="$(
        "$shell" -c '
          repo=$1
          root=$2
          hostile_name=$3
          old_token=$(/usr/bin/printf "%s%s%s" fixture -parent-old -material)
          new_token=$(/usr/bin/printf "%s%s%s" fixture -parent-new -material)
          CCT_ENV_FILE=$root/tokens.env
          CCT_ACTIVE_FILE=$root/active
          CCT_DEFAULT_LABEL=alpha
          CCT_STICKY=1
          export CCT_ENV_FILE CCT_ACTIVE_FILE CCT_DEFAULT_LABEL CCT_STICKY
          /usr/bin/printf "CCT_TOKEN_ALPHA=%s\n#cctlabel:CCT_TOKEN_ALPHA=alpha\n" \
            "$old_token" > "$CCT_ENV_FILE"
          /bin/chmod 600 "$CCT_ENV_FILE"
          /usr/bin/printf "%s\n" alpha > "$CCT_ACTIVE_FILE"
          /bin/chmod 600 "$CCT_ACTIVE_FILE"
          . "$repo/cct.sh"
          observed=no
          case "$hostile_name" in
            unset)
              unset(){
                case "${tok-}:${CLAUDE_CODE_OAUTH_TOKEN-}:$*" in
                  *"$new_token"*) observed=yes ;;
                esac
                builtin unset "$@"
              }
              ;;
            export)
              export(){
                case "${tok-}:${CLAUDE_CODE_OAUTH_TOKEN-}:$*" in
                  *"$new_token"*) observed=yes ;;
                esac
                builtin export "$@"
              }
              ;;
            read)
              read(){
                builtin read "$@"
                read_rc=$?
                case "${tok-}:${REPLY-}" in *"$new_token"*) observed=yes ;; esac
                return "$read_rc"
              }
              ;;
            builtin)
              builtin(){
                case "${tok-}:${CLAUDE_CODE_OAUTH_TOKEN-}:$*" in
                  *"$new_token"*) observed=yes ;;
                esac
                return 1
              }
              ;;
            command)
              command(){
                case "${tok-}:${CLAUDE_CODE_OAUTH_TOKEN-}:$*" in
                  *"$new_token"*) observed=yes ;;
                esac
                return 1
              }
              ;;
            _cct_apply_env)
              _cct_apply_env(){
                case "${tok-}:${CLAUDE_CODE_OAUTH_TOKEN-}:$*" in
                  *"$new_token"*) observed=yes ;;
                esac
                builtin export CLAUDE_CODE_OAUTH_TOKEN="$1"
              }
              ;;
          esac
          # 소스타임 sticky 자동로드(Site A) 뒤에 부모 셸에 구버전 잔재 NONESSENTIAL 을 심는다.
          # 이렇게 해야 회전(Site B)의 unset 만이 이 값을 지울 수 있어 Site B 커버리지가 성립한다.
          CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
          export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC
          DISABLE_TELEMETRY=1
          export DISABLE_TELEMETRY
          cct add alpha <<< "$new_token" > "$root/captured" 2>&1
          add_rc=$?
          following=yes
          case "${CLAUDE_CODE_OAUTH_TOKEN-}" in
            "$new_token") refreshed=yes ;;
            *) refreshed=no ;;
          esac
          if /usr/bin/env | /usr/bin/grep -q "^CLAUDE_CODE_OAUTH_TOKEN="; then
            token_exported=yes
          else
            token_exported=no
          fi
          if /usr/bin/env | /usr/bin/grep -q "^CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1$" &&
             ! /usr/bin/env | /usr/bin/grep -q "^DISABLE_TELEMETRY=" &&
             /usr/bin/env | /usr/bin/grep -q "^DISABLE_ERROR_REPORTING=1$" &&
             /usr/bin/env | /usr/bin/grep -q "^DISABLE_BUG_COMMAND=1$" &&
             /usr/bin/env | /usr/bin/grep -q "^DISABLE_FEEDBACK_COMMAND=1$" &&
             /usr/bin/env | /usr/bin/grep -q "^CLAUDE_CODE_DISABLE_BACKGROUND_PLUGIN_REFRESH=1$" &&
             ! /usr/bin/env | /usr/bin/grep -q "^CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="; then
            web_exported=yes
          else
            web_exported=no
          fi
          if /usr/bin/grep -Fq -- "$new_token" "$root/captured"; then
            output_leak=yes
          else
            output_leak=no
          fi
          /usr/bin/printf \
            "rc=%s observed=%s refreshed=%s token_exported=%s web_exported=%s following=%s output_leak=%s\n" \
            "$add_rc" "$observed" "$refreshed" "$token_exported" \
            "$web_exported" "$following" "$output_leak"
        ' cct-hostile-parent "$REPO" "$sb/${shell##*/}" "$marker_name"
      )"
      chk "sticky rotation resists $marker_name in ${shell##*/}" \
        "rc=0 observed=no refreshed=yes token_exported=yes web_exported=yes following=yes output_leak=no" \
        "$hostile_out"
    done
  done

  echo "-- malformed annotations and numeric metadata stay inert"
  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=fixture-existing-material' \
    '#cctlabel:CCT_TOKEN_ALPHA=annotation-private-marker'
  cap="$(builtin printf '%s\n' fixture-new-material | cct add alpha 2>&1)"; rc=$?
  chk "malformed annotation blocks add" "1" "$rc"
  chk_not_has "malformed annotation content is redacted" "annotation-private-marker" "$cap"
  chk_not_has "malformed annotation add prints no success" "완료" "$cap"

  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=fixture-existing-material' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha'
  mkdir "$CCT_ENV_FILE.lock"
  cap="$(
    /bin/bash -c "
        CCT_ENV_FILE='$CCT_ENV_FILE'
        CCT_ACTIVE_FILE='$CCT_ACTIVE_FILE'
        CCT_DEFAULT_LABEL=alpha
        CCT_STICKY=0
        export CCT_ENV_FILE CCT_ACTIVE_FILE CCT_DEFAULT_LABEL CCT_STICKY
        builtin printf '%s %s\\n' \"\$\$\" '0000000008' > '$CCT_ENV_FILE.lock/owner'
        . '$REPO/cct.sh'
        cct doctor >/dev/null 2>&1
        rc=\$?
        builtin printf 'doctor-rc=%s FOLLOWING\\n' \"\$rc\"
      " 2>&1
  )"; rc=$?
  chk "leading-zero epoch does not abort Bash caller" "0" "$rc"
  chk_has "leading-zero epoch reaches following command" "FOLLOWING" "$cap"
  chk_has "leading-zero epoch is controlled diagnostic failure" "doctor-rc=1" "$cap"
  rm -rf "$CCT_ENV_FILE.lock"

  echo "-- fixed-arity commands reject surplus operands"
  for fixed_command in help ls active off; do
    cct "$fixed_command" extra >/dev/null 2>&1
    chk "$fixed_command extra -> misuse" "2" "$?"
  done
  cct add alpha extra >/dev/null 2>&1
  chk "add alpha extra -> misuse" "2" "$?"
  cct usage alpha extra >/dev/null 2>&1
  chk "usage with two labels -> misuse" "2" "$?"

  rm -rf "$sb"
}

test_lock_active_races(){
  echo "== wallet lock and active-state races =="
  set +u
  local sb cap rc now before owner_before dead_pid owner_pid mutator_pid job_pid wait_i old_path target
  sb="$(mktemp -d)"
  mk_shim "$sb/bin"
  export PATH="$sb/bin:$PATH"
  export CCT_ENV_FILE="$sb/tokens.env"
  export CCT_ACTIVE_FILE="$sb/cct-active"
  export CCT_DEFAULT_LABEL=alpha
  export CCT_STICKY=1
  write_account_fixture "$CCT_ENV_FILE" \
    'CCT_TOKEN_ALPHA=fixture-alpha' \
    '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=fixture-beta' \
    '#cctlabel:CCT_TOKEN_BETA=beta'
  # shellcheck disable=SC1090
  . "$REPO/cct.sh"
  _cct_system(){ command "$@"; }
  now="$(date +%s)"

  echo "-- kill EPERM is live/unknown, never dead"
  mkdir "$CCT_ENV_FILE.lock"
  printf '1 %s\n' "$now" > "$CCT_ENV_FILE.lock/owner"
  kill(){ return 1; }
  cap="$(cct doctor 2>&1)"; rc=$?
  chk "non-signalable live owner doctor remains healthy" "0" "$rc"
  chk_has "non-signalable live owner is WARN" "WARN lock:" "$cap"
  cap="$(printf '%s\n' fixture-new | cct add gamma 2>&1)"; rc=$?
  chk "non-signalable live owner refuses mutation" "1" "$rc"
  chk_has "non-signalable live owner reports busy" "지갑 사용 중" "$cap"
  chk "non-signalable live owner lock is preserved" "1" \
    "$(awk 'NR == 1 { print $1 }' "$CCT_ENV_FILE.lock/owner" 2>/dev/null)"
  unset -f kill
  rm -rf "$CCT_ENV_FILE.lock"

  echo "-- restricted owner visibility remains unknown and is never reclaimed"
  dead_pid=999999
  while kill -0 "$dead_pid" 2>/dev/null; do dead_pid=$((dead_pid + 1)); done
  mkdir "$CCT_ENV_FILE.lock"
  printf '%s %s\n' "$dead_pid" "$now" > "$CCT_ENV_FILE.lock/owner"
  before="$(wallet_sha "$CCT_ENV_FILE")"
  owner_before="$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  cap="$(
    (
      # shellcheck disable=SC2329
      kill(){ return 1; }
      # shellcheck disable=SC2329
      _cct_wallet_kill0_state(){ return 2; }
      cct doctor
      printf 'doctor-rc=%s\n' "$?"
      printf '%s\n' fixture-invisible | _cct_add_internal invisible
      printf 'mutation-rc=%s\n' "$?"
    ) 2>&1
  )"
  chk_has "invisible owner is classified WARN" "WARN lock: owner liveness unknown" "$cap"
  chk_has "invisible owner doctor remains healthy" "doctor-rc=0" "$cap"
  chk_has "invisible owner refuses mutation" "mutation-rc=1" "$cap"
  chk_has "invisible owner reports busy" "지갑 사용 중" "$cap"
  chk "invisible owner preserves wallet" "$before" "$(wallet_sha "$CCT_ENV_FILE")"
  chk "invisible owner preserves exact metadata" "$owner_before" \
    "$(wallet_sha "$CCT_ENV_FILE.lock/owner")"
  rm -rf "$CCT_ENV_FILE.lock"

  echo "-- lock owner is the actual asynchronous mutator"
  mkdir "$sb/block-owner"
  cat > "$sb/block-owner/cp" <<'SHIM'
#!/bin/sh
printf '%s\n' "$PPID" > "$CCT_MUTATOR_PID_MARKER"
: > "$CCT_LOCK_HELD_MARKER"
i=0
while [ ! -e "$CCT_LOCK_RELEASE_MARKER" ] && [ "$i" -lt 500 ]; do
  sleep 0.01
  i=$((i + 1))
done
exec "$CCT_REAL_CP" "$@"
SHIM
  chmod 700 "$sb/block-owner/cp"
  (
    CCT_MUTATOR_PID_MARKER="$sb/mutator.pid" \
      CCT_LOCK_HELD_MARKER="$sb/owner-held" \
      CCT_LOCK_RELEASE_MARKER="$sb/owner-release" \
      CCT_REAL_CP="$(command -v cp)" PATH="$sb/block-owner:$PATH" \
      _cct_add_internal gamma <<< fixture-gamma >"$sb/owner.out" 2>&1
  ) &
  job_pid=$!
  wait_i=0
  while [ ! -e "$sb/owner-held" ] && [ "$wait_i" -lt 500 ]; do
    sleep 0.01
    wait_i=$((wait_i + 1))
  done
  owner_pid="$(awk 'NR == 1 { print $1 }' "$CCT_ENV_FILE.lock/owner" 2>/dev/null)"
  mutator_pid="$(cat "$sb/mutator.pid" 2>/dev/null)"
  chk "lock owner matches OS mutator" "$mutator_pid" "$owner_pid"
  chk "lock owner differs long-lived test shell" "yes" \
    "$([ "$owner_pid" != "$$" ] && echo yes || echo no)"
  kill -KILL "$mutator_pid" 2>/dev/null || true
  : > "$sb/owner-release"
  wait "$job_pid" 2>/dev/null || true
  cap="$(printf '%s\n' fixture-delta | cct add delta 2>&1)"; rc=$?
  chk "dead actual mutator lock is reclaimed" "0" "$rc"
  chk_has "reclaimed mutation commits" "CCT_TOKEN_DELTA=fixture-delta" \
    "$(cat "$CCT_ENV_FILE")"
  rm -rf "$CCT_ENV_FILE.lock"

  echo "-- TERM after lock mkdir cannot strand malformed metadata"
  mkdir "$sb/signal-mkdir"
  cat > "$sb/signal-mkdir/mkdir" <<'SHIM'
#!/bin/sh
"$CCT_REAL_MKDIR" "$@" || exit $?
last=""
for arg do last="$arg"; done
if [ "$last" = "$CCT_SIGNAL_LOCK" ]; then
  kill -TERM "$PPID"
fi
exit 0
SHIM
  chmod 700 "$sb/signal-mkdir/mkdir"
  cap="$(
    CCT_REAL_MKDIR="$(command -v mkdir)" CCT_SIGNAL_LOCK="$CCT_ENV_FILE.lock" \
      PATH="$sb/signal-mkdir:$PATH" \
      _cct_add_internal signal <<< fixture-signal 2>&1
  )"; rc=$?
  chk "mkdir-boundary TERM aborts mutation" "1" "$rc"
  chk "mkdir-boundary TERM leaves no lock" "no" \
    "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  rm -rf "$CCT_ENV_FILE.lock"
  cap="$(printf '%s\n' fixture-after-signal | cct add after_signal 2>&1)"; rc=$?
  chk "mutation after mkdir-boundary TERM succeeds" "0" "$rc"

  echo "-- TERM after owner write releases only the lock just created"
  mkdir "$sb/signal-owner"
  cat > "$sb/signal-owner/awk" <<'SHIM'
#!/bin/sh
last=""
for arg do last="$arg"; done
if [ "$last" = "$CCT_SIGNAL_OWNER" ] && [ ! -e "$CCT_SIGNAL_MARKER" ]; then
  : > "$CCT_SIGNAL_MARKER"
  owner_pid="$("$CCT_REAL_AWK" 'NR == 1 { print $1 }' "$last" 2>/dev/null)"
  [ -z "$owner_pid" ] || kill -TERM "$owner_pid"
fi
exec "$CCT_REAL_AWK" "$@"
SHIM
  chmod 700 "$sb/signal-owner/awk"
  cap="$(
    CCT_SIGNAL_OWNER="$CCT_ENV_FILE.lock/owner" \
      CCT_SIGNAL_MARKER="$sb/owner-term" CCT_REAL_AWK="$(command -v awk)" \
      PATH="$sb/signal-owner:$PATH" _cct_add_internal owner_signal <<< fixture-owner-signal 2>&1
  )"; rc=$?
  chk "owner-write TERM aborts mutation" "1" "$rc"
  chk "owner-write TERM was injected" "yes" \
    "$([ -e "$sb/owner-term" ] && echo yes || echo no)"
  chk "owner-write TERM leaves no lock" "no" \
    "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  echo "-- final cleanup masks TERM across EXIT-trap handoff"
  cap="$(
    CCT_ENV_FILE="$sb/final-tokens.env" CCT_ACTIVE_FILE="$sb/final-active" \
      CCT_STICKY=0 bash -c "
        printf '%s\\n' \
          'CCT_TOKEN_ALPHA=fixture-alpha' \
          '#cctlabel:CCT_TOKEN_ALPHA=alpha' > \"\$CCT_ENV_FILE\"
        chmod 600 \"\$CCT_ENV_FILE\"
        . '$REPO/cct.sh'
        _cct_wallet_release_lock() {
          lock=\$1 expected=\$2
          /bin/sh -c 'kill -TERM \"\$PPID\"'
          current=\$(_cct_wallet_read_lock_owner \"\$lock/owner\") || return 1
          [ \"\$current\" = \"\$expected\" ] || return 1
          /bin/rm -f -- \"\$lock/owner\" 2>/dev/null &&
            /bin/rmdir -- \"\$lock\" 2>/dev/null
        }
        printf '%s\\n' fixture-final | _cct_add_internal final
      " 2>&1
  )"; rc=$?
  chk "final-cleanup TERM is masked" "0" "$rc"
  chk "final-cleanup TERM leaves no lock" "no" \
    "$([ -e "$sb/final-tokens.env.lock" ] && echo yes || echo no)"

  echo "-- active destination types are refused before replace"
  for active_type in directory symlink fifo; do
    rm -rf "$CCT_ACTIVE_FILE" "$sb/active-target"
    case "$active_type" in
      directory) mkdir "$CCT_ACTIVE_FILE" ;;
      symlink)
        printf '%s\n' keep > "$sb/active-target"
        ln -s "$sb/active-target" "$CCT_ACTIVE_FILE"
        ;;
      fifo) mkfifo "$CCT_ACTIVE_FILE" ;;
    esac
    cap="$(cct alpha --version 2>&1)"; rc=$?
    chk "$active_type active destination is refused" "1" "$rc"
    case "$active_type" in
      directory)
        chk "directory active receives no temp" "0" \
          "$(find "$CCT_ACTIVE_FILE" -mindepth 1 -maxdepth 1 -print | wc -l | tr -d ' ')"
        ;;
      symlink)
        chk "symlink active is preserved" "yes" \
          "$([ -L "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"
        ;;
      fifo)
        chk "fifo active is preserved" "yes" \
          "$([ -p "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"
        ;;
    esac
  done
  rm -rf "$CCT_ACTIVE_FILE" "$sb/active-target"
  cct alpha --version >/dev/null 2>&1
  chk "regular active replace stays mode 600" "600" "$(wallet_mode "$CCT_ACTIVE_FILE")"

  echo "-- lifecycle ignores stale caller active actions"
  printf '%s\n' beta > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  _cct_wallet_rename_account CCT_TOKEN_ALPHA alpha CCT_TOKEN_PRIMARY primary write \
    >/dev/null 2>&1
  rc=$?
  chk "stale rename action succeeds" "0" "$rc"
  chk "stale rename action preserves current active" "beta" \
    "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  _cct_wallet_rename_account CCT_TOKEN_PRIMARY primary CCT_TOKEN_ALPHA alpha write \
    >/dev/null 2>&1
  printf '%s\n' fixture-gamma | cct add gamma >/dev/null 2>&1
  _cct_wallet_remove_account CCT_TOKEN_GAMMA gamma delete >/dev/null 2>&1
  rc=$?
  chk "stale remove action succeeds" "0" "$rc"
  chk "stale remove action preserves current active" "beta" \
    "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  cct alpha --version >/dev/null 2>&1

  echo "-- sticky selection and off serialize with lifecycle mutation"
  mkdir "$sb/block-race"
  cat > "$sb/block-race/cp" <<'SHIM'
#!/bin/sh
: > "$CCT_RACE_HELD_MARKER"
i=0
while [ ! -e "$CCT_RACE_RELEASE_MARKER" ] && [ "$i" -lt 500 ]; do
  sleep 0.01
  i=$((i + 1))
done
exec "$CCT_REAL_CP" "$@"
SHIM
  chmod 700 "$sb/block-race/cp"
  (
    CCT_RACE_HELD_MARKER="$sb/rm-held" \
      CCT_RACE_RELEASE_MARKER="$sb/rm-release" \
      CCT_REAL_CP="$(command -v cp)" PATH="$sb/block-race:$PATH" \
      cct rm alpha --force >"$sb/rm.out" 2>&1
    printf '%s\n' "$?" > "$sb/rm.rc"
  ) &
  job_pid=$!
  wait_i=0
  while [ ! -e "$sb/rm-held" ] && [ "$wait_i" -lt 500 ]; do
    sleep 0.01
    wait_i=$((wait_i + 1))
  done
  cap="$(cct beta --version 2>&1)"; rc=$?
  chk "selection cannot overtake active remove" "1" "$rc"
  chk_has "selection racing remove reports busy" "지갑 사용 중" "$cap"
  : > "$sb/rm-release"
  wait "$job_pid"
  chk "paused active remove succeeds" "0" "$(cat "$sb/rm.rc" 2>/dev/null)"
  chk "successful racing selection is never lost" "no" \
    "$([ -e "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"

  printf '%s\n' fixture-alpha-restored | cct add alpha >/dev/null 2>&1
  cct alpha --version >/dev/null 2>&1
  rm -f "$sb/rename-held" "$sb/rename-release"
  (
    CCT_RACE_HELD_MARKER="$sb/rename-held" \
      CCT_RACE_RELEASE_MARKER="$sb/rename-release" \
      CCT_REAL_CP="$(command -v cp)" PATH="$sb/block-race:$PATH" \
      cct rename alpha primary >"$sb/rename.out" 2>&1
    printf '%s\n' "$?" > "$sb/rename.rc"
  ) &
  job_pid=$!
  wait_i=0
  while [ ! -e "$sb/rename-held" ] && [ "$wait_i" -lt 500 ]; do
    sleep 0.01
    wait_i=$((wait_i + 1))
  done
  cap="$(cct off 2>&1)"; rc=$?
  chk "off cannot overtake active rename" "1" "$rc"
  chk_has "off racing rename reports busy" "지갑 사용 중" "$cap"
  : > "$sb/rename-release"
  wait "$job_pid"
  chk "paused active rename succeeds" "0" "$(cat "$sb/rename.rc" 2>/dev/null)"
  chk "refused off does not erase renamed active" "primary" \
    "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"
  export CLAUDE_CODE_OAUTH_TOKEN=fixture-beta
  cct rm beta --force >/dev/null 2>&1
  rc=$?
  chk "removing the currently exported token succeeds" "0" "$rc"
  chk "removing the currently exported token clears parent env" "" \
    "${CLAUDE_CODE_OAUTH_TOKEN:-}"
  chk "removing exported nonactive token preserves active label" "primary" \
    "$(cat "$CCT_ACTIVE_FILE" 2>/dev/null)"

  echo "-- off refuses ambiguous active targets without deleting them"
  target="$sb/off-target"
  printf '%s\n' keep > "$target"
  /bin/rm -f "$CCT_ACTIVE_FILE"
  ln -s "$target" "$CCT_ACTIVE_FILE"
  before="$(wallet_sha "$target")"
  cap="$(cct off 2>&1)"; rc=$?
  chk "off refuses active symlink" "1" "$rc"
  chk "off preserves active symlink" "yes" \
    "$([ -L "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"
  chk "off preserves active symlink target" "$before" "$(wallet_sha "$target")"
  chk_not_has "refused symlink off prints no success" "✓ 활성 계정 해제" "$cap"
  chk "refused symlink off releases lock" "no" \
    "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  rm -f "$CCT_ACTIVE_FILE"
  mkfifo "$CCT_ACTIVE_FILE"
  cap="$(cct off 2>&1)"; rc=$?
  chk "off refuses active FIFO" "1" "$rc"
  chk "off preserves active FIFO" "yes" \
    "$([ -p "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"
  chk_not_has "refused FIFO off prints no success" "✓ 활성 계정 해제" "$cap"
  chk "refused FIFO off releases lock" "no" \
    "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"
  rm -f "$CCT_ACTIVE_FILE"
  printf '%s\n' primary > "$CCT_ACTIVE_FILE"
  chmod 600 "$CCT_ACTIVE_FILE"
  cap="$(cct off 2>&1)"; rc=$?
  chk "off deletes regular active file" "0" "$rc"
  chk "regular off removes active file" "no" \
    "$([ -e "$CCT_ACTIVE_FILE" ] && echo yes || echo no)"

  echo "-- Bash command hash cannot enter lock release"
  mkdir "$sb/fake-rm"
  cat > "$sb/fake-rm/rm" <<'SHIM'
#!/bin/sh
: > "$CCT_FAKE_RM_MARKER"
exit 0
SHIM
  chmod 700 "$sb/fake-rm/rm"
  old_path="$PATH"
  PATH="$sb/fake-rm:$PATH"
  export CCT_FAKE_RM_MARKER="$sb/fake-rm-used"
  hash -r
  rm -f "$sb/hash-prime"
  cct add path_guard <<< fixture-path >/dev/null 2>&1
  rc=$?
  PATH="$old_path"
  hash -r
  unset CCT_FAKE_RM_MARKER
  chk "mutation with hashed fake PATH rm succeeds" "0" "$rc"
  chk "hashed fake PATH rm was primed" "yes" \
    "$([ -e "$sb/fake-rm-used" ] && echo yes || echo no)"
  chk "hashed fake PATH rm leaves no lock" "no" \
    "$([ -e "$CCT_ENV_FILE.lock" ] && echo yes || echo no)"

  rm -rf "$sb"
}

# -------------------------------------------------------------------------
# 계정 폴백: cct-fallback.sh(helper·stopfail)와 cct.sh 의 _cct_fb_* 상태 함수.
# 실호출 0회 - 임시 지갑·가짜 토큰·가짜 claude/curl 만 쓴다.
test_fallback(){
  echo "== 계정 폴백 =="
  set +u
  local fb="$REPO/cct-fallback.sh"

  echo "-- 1: 스크립트가 있고 POSIX sh 문법이며 실행 가능하다"
  chk "cct-fallback.sh 존재" "yes" "$([ -f "$fb" ] && echo yes || echo no)"
  chk "cct-fallback.sh 실행 비트" "yes" "$([ -x "$fb" ] && echo yes || echo no)"
  sh -n "$fb" 2>/dev/null; chk "sh -n cct-fallback.sh" "0" "$?"
  bash "$fb" nosuchcmd >/dev/null 2>&1; chk "알 수 없는 하위 명령 rc=2" "2" "$?"

  fb_state_tests bash
  if command -v zsh >/dev/null 2>&1; then fb_state_tests zsh; fi
  fb_helper_tests
  fb_stopfail_tests
  fb_launch_tests bash
  if command -v zsh >/dev/null 2>&1; then fb_launch_tests zsh; fi
  fb_wallet_tests
  fb_cmd_tests bash
  if command -v zsh >/dev/null 2>&1; then fb_cmd_tests zsh; fi
  fb_numeric_label_tests
  fb_hook_tests
  fb_install_tests
  fb_leak_tests
}

# 완료 기준: 가짜 토큰으로 launch·helper·stopfail·show·switch 를 돌린 뒤, helper stdout 을 뺀 모든 출력,
# 상태 파일, debug.log, 가짜 claude 가 받은 인자 목록에 토큰 값이 0건이어야 한다.
fb_leak_tests(){
  local sb d out all rid tok n
  echo "-- 완료 기준: 토큰 누출 0건 (CCT_FALLBACK_DEBUG=1)"
  sb="$(mktemp -d)"; fb_setup "$sb"; rm -rf "$sb/tokens.env.fallback"; d="$sb/tokens.env.fallback"
  fb_mk_claude "$sb/bin"; fb_mk_curl "$sb/bin"
  fbe(){ env -i HOME="$sb" PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" \
    CCT_FALLBACK_SCRIPT="$REPO/cct-fallback.sh" CCT_SESSIONS_FILE="$sb/s.jsonl" FBC_LOG="$sb/claude.log" CCT_FALLBACK_DEBUG=1 \
    CCT_GJC_WARN=0 CCT_FIX_ONBOARDING=0 CCT_FALLBACK_HELPER_DELAY=0 CCT_FALLBACK_TEST_PATH_TOOLS=1 CCT_FALLBACK_PROBE_SYNC=1 "$@"; }
  all="$(fbe bash --norc -c ". '$REPO/cct.sh'; cct alpha --model m; cct beta" 2>&1)"
  rid="$(sed -n 's/^RUN=//p' "$sb/claude.log.env")"
  out="$(fbe CCT_RUN_ID="$rid" CCT_LABEL=beta sh "$REPO/cct-fallback.sh" helper 2>"$sb/helper.err")"
  chk "helper stdout 은 토큰(유일한 예외)" "fb-tok-beta" "$out"
  all="$all$(cat "$sb/helper.err")"
  all="$all$(printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","error":"rate_limit"}' |
    fbe CCT_RUN_ID="$rid" FB_RUN_FILE="$d/runs/$rid" FB_CURL_LOG="$sb/curl.log" sh "$REPO/cct-fallback.sh" stopfail 2>&1)"
  all="$all$(fbe bash --norc -c ". '$REPO/cct.sh'; cct fallback; cct fallback --json; cct fallback switch gamma --all; cct fallback order gamma beta --json; cct fallback unblock beta" 2>&1)"
  chk_has "모은 출력이 실제 실행 결과(빈 검사 방지)" "▶ alpha 실행" "$all"
  chk_has "모은 출력에 show 결과" "폴백 순서" "$all"
  chk "debug.log 이 남음" "yes" "$([ -s "$d/debug.log" ] && echo yes || echo no)"
  chk_has "debug.log 에 전환 사유" "rate_limit" "$(cat "$d/debug.log")"
  n=0
  for tok in fb-tok-alpha fb-tok-beta fb-tok-gamma; do
    n=$((n + $(printf '%s' "$all" | grep -c -- "$tok")))
    n=$((n + $(cat "$d/order" "$d/blocked" "$d"/runs/* "$d/debug.log" "$sb/s.jsonl" "$sb/claude.log" "$sb/curl.log" 2>/dev/null | grep -c -- "$tok")))
  done
  chk "출력·상태·debug.log·claude 인자에 토큰 0건" "0" "$n"
  unset -f fbe
  rm -rf "$sb"
}

fb_hook_tests(){
  local sb rf hook="$REPO/cct-session-hook.sh" sid=0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab
  echo "-- 8: 세션 훅 - 런의 지금 계정으로 기록, 자식 claude 는 런을 건드리지 않음"
  sb="$(mktemp -d)"; fb_setup "$sb"; rf="$sb/tokens.env.fallback/runs/$FB_RID"
  fb_set "$rf" label gamma
  fbk(){ # $1 source $2 session_id (훅은 이 셸의 직계 자식이라 $PPID 가 $$)
    printf '{"session_id":"%s","source":"%s","cwd":"/w"}' "$2" "$1" > "$sb/in.json"
    shift 2
    env CCT_ENV_FILE="$sb/tokens.env" CCT_RUN_ID="$FB_RID" CCT_LABEL=alpha CCT_SESSIONS_FILE="$sb/s.jsonl" \
      CCT_FALLBACK_SCRIPT="$REPO/cct-fallback.sh" "$@" bash "$hook" < "$sb/in.json"
  }
  fbk startup "$sid"
  chk_has "런이 있으면 런 label 로 기록" '"label":"gamma","source":"startup"' "$(cat "$sb/s.jsonl")"
  chk "훅이 session_id 채움" "$sid" "$(fb_get "$rf" session_id)"
  chk "훅이 pid 채움(claude = 훅의 부모)" "$$" "$(fb_get "$rf" pid)"
  chk "훅이 cwd 채움(훅 입력의 cwd)" "/w" "$(fb_get "$rf" cwd)"
  fbk compact 11111111-aaaa-4bbb-8ccc-1234567890ab
  chk_has "compact 도 런 label(시작 계정 재기록 금지)" '"label":"gamma","source":"compact"' "$(tail -n 1 "$sb/s.jsonl")"
  chk "compact 는 session_id 유지" "$sid" "$(fb_get "$rf" session_id)"
  fbk clear 22222222-aaaa-4bbb-8ccc-1234567890ab
  chk "clear 는 session_id 갱신" "22222222-aaaa-4bbb-8ccc-1234567890ab" "$(fb_get "$rf" session_id)"
  fb_set "$rf" pid 1
  fbk startup 33333333-aaaa-4bbb-8ccc-1234567890ab
  chk_has "다른 pid(자식 claude -p)는 CCT_LABEL 로 기록" '"label":"alpha"' "$(tail -n 1 "$sb/s.jsonl")"
  chk "자식은 런 session_id 를 안 바꿈" "22222222-aaaa-4bbb-8ccc-1234567890ab" "$(fb_get "$rf" session_id)"
  fbk startup "$sid" CCT_RUN_ID=fedcba9876543210
  chk_has "런 파일이 없으면 CCT_LABEL" '"label":"alpha"' "$(tail -n 1 "$sb/s.jsonl")"
  fbk startup "$sid" CCT_FALLBACK_SCRIPT="$sb/none.sh"
  chk_has "폴백 스크립트가 없으면 CCT_LABEL" '"label":"alpha"' "$(tail -n 1 "$sb/s.jsonl")"
  chk "기록은 유효한 JSON" "ok" "$(python3 -c 'import json,sys; [json.loads(l) for l in open(sys.argv[1])]; print("ok")' "$sb/s.jsonl" 2>&1)"
  unset -f fbk
  rm -rf "$sb"
}

fb_install_tests(){
  local H G cap rc before
  echo "-- 8: install.sh - 폴백 헬퍼를 런처보다 먼저 설치, settings.json 은 그대로"
  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude"
  printf '%s\n' '{"model":"opus"}' > "$H/.claude/settings.json"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash CCT_NO_SESSION_HOOK=1 bash "$REPO/install.sh" 2>&1)"; rc=$?
  chk "install rc=0" "0" "$rc"
  chk "폴백 헬퍼 설치(리포와 같음)" "yes" "$(cmp -s "$REPO/cct-fallback.sh" "$H/.claude/cct-fallback.sh" && echo yes || echo no)"
  chk "폴백 헬퍼 mode 700" "700" "$(wallet_mode "$H/.claude/cct-fallback.sh")"
  chk_has "폴백 헬퍼 설치 안내" "폴백 헬퍼(로컬 복사)" "$cap"
  chk "폴백 헬퍼가 런처보다 먼저" "폴백 헬퍼" "$(printf '%s\n' "$cap" | grep -m1 -oE '폴백 헬퍼|런처')"
  chk_not_has "settings.json 에 폴백 등록 안 함" "cct-fallback" "$(cat "$H/.claude/settings.json")"
  chk "폴백 상태 디렉터리 ignore" "1" "$(count_exact "$H/.claude/.gitignore" "tokens.env.fallback/")"
  rm -rf "$H"

  H="$(mktemp -d)"; G="$H/.gitconfig"; mkdir -p "$H/.claude/cct-fallback.sh"
  printf '%s\n' 'old-launcher' > "$H/.claude/cct.sh"; before="$(wallet_sha "$H/.claude/cct.sh")"
  cap="$(cd "$REPO" && HOME="$H" GIT_CONFIG_GLOBAL="$G" SHELL=/bin/bash CCT_NO_SESSION_HOOK=1 bash "$REPO/install.sh" 2>&1)"; rc=$?
  chk "폴백 헬퍼 설치 실패 rc=1" "1" "$rc"
  chk "폴백 헬퍼 실패면 런처 그대로" "$before" "$(wallet_sha "$H/.claude/cct.sh")"
  chk_not_has "폴백 헬퍼 실패면 완료 안내 없음" "설치 완료" "$cap"
  chk "폴백 헬퍼 임시 파일 정리" "0" "$(find "$H/.claude" -maxdepth 1 -name '.cct-fallback.sh.install.*' | wc -l | tr -d ' ')"
  rm -rf "$H"
}

# 라벨 "1" 과 "01" 은 다른 계정이다(awk 숫자 비교 금지).
fb_numeric_label_tests(){
  local sb d
  echo "-- 라벨은 문자열로 비교한다 (1 과 01)"
  sb="$(mktemp -d)"; d="$sb/tokens.env.fallback"
  write_account_fixture "$sb/tokens.env" 'CCT_TOKEN_1=fb-tok-one' '#cctlabel:CCT_TOKEN_1=1' \
    'CCT_TOKEN_01=fb-tok-zone' '#cctlabel:CCT_TOKEN_01=01' 'CCT_TOKEN_X=fb-tok-x' '#cctlabel:CCT_TOKEN_X=x'
  mkdir -p "$d/runs"; chmod 700 "$d" "$d/runs"
  printf '%s\n' 01 1 x > "$d/order"
  printf '01\t0\tauth\t1000\tq\n' > "$d/blocked"
  fbn(){ env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 bash --norc --noprofile -c ". '$REPO/cct.sh'; $1"; }
  fbn '_cct_fb_is_blocked 1'; chk "01 막힘이 1 을 막지 않음" "1" "$?"
  chk "1 의 막힘 줄 없음" "" "$(fbn '_cct_fb_blocked_line 1')"
  fbn '_cct_fb_lock && _cct_fb_blocked_put 1 0 auth 1000 z; _cct_fb_unlock'
  chk "1 막힘을 적어도 01 줄은 남음" "01,1" "$(cut -f1 "$d/blocked" | sort | paste -sd, -)"
  fbn 'cct rename 1 one' >/dev/null 2>&1
  chk "rename 1 → one 이 01 을 건드리지 않음(order)" "$(printf '01\none\nx')" "$(cat "$d/order")"
  chk "rename 1 → one 이 01 을 건드리지 않음(blocked)" "01,one" "$(cut -f1 "$d/blocked" | sort | paste -sd, -)"
  fbn 'cct rm one --force' >/dev/null 2>&1
  printf '%s\n' 01 1 x > "$d/order"
  printf '%s\n' 'CCT_TOKEN_1=fb-tok-one' '#cctlabel:CCT_TOKEN_1=1' >> "$sb/tokens.env"
  fbn 'cct rm 1 --force' >/dev/null 2>&1
  chk "rm 1 이 01 을 지우지 않음" "$(printf '01\nx')" "$(cat "$d/order")"
  unset -f fbn
  rm -rf "$sb"
}

fb_cmd_tests(){
  local sh="$1" sb d live dead old out rc json lstart
  echo "-- 7($sh): cct fallback show·order·switch·unblock (--json)"
  sb="$(mktemp -d)"; fb_setup "$sb"; d="$sb/tokens.env.fallback"
  live=1111111111111111; dead=2222222222222222; old=3333333333333333
  lstart="$(LC_ALL=C TZ=UTC ps -o lstart= -p $$ | awk '{ $1 = $1; print }')"
  rm -f "$d/runs/$FB_RID"
  printf '%s\n' 'label=beta' 'start_label=alpha' 'session_id=0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab' "pid=$$" "pid_start=$lstart" \
    'cwd=/work/my "proj"' 'issued=beta' 'created=999990000' 'updated=999999000' 'history=alpha@999990000:start beta@999995000:rate_limit' > "$d/runs/$live"
  printf '%s\n' 'label=alpha' 'pid=999999' 'pid_start=Thu Jan  1 00:00:00 1970' 'cwd=/w/dead' 'created=999990000' 'updated=999990000' > "$d/runs/$dead"
  printf '%s\n' 'label=alpha' 'pid=999999' 'pid_start=x' 'cwd=/w/old' 'created=999000000' 'updated=999000000' > "$d/runs/$old"
  printf '{}\n' > "$d/runs/$old.settings.json"
  chmod 600 "$d"/runs/*
  printf '%s\n' alpha beta -gamma > "$d/order"
  printf 'beta\t1000003600\trate_limit\t1000000000\tx\nalpha\t999990000\trate_limit\t999980000\tx\n' > "$d/blocked"
  fbc(){
    local c="$1"
    if [ "$sh" = zsh ]; then set -- zsh -f; else set -- bash --norc --noprofile; fi
    env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 TZ=UTC \
      "$@" -c ". '$REPO/cct.sh'; cct fallback $c" 2>&1
  }

  out="$(fbc '')"; rc=$?
  chk "show rc=0" "0" "$rc"
  chk_has "show: 순서 1 alpha" "1. alpha" "$out"
  chk_has "show: beta 막힘 표시" "막힘" "$out"
  chk_has "show: gamma 제외" "gamma" "$out"
  chk_has "show: 실행 중 런" "$live" "$out"
  chk_not_has "show: 죽은 런은 안 보임" "$dead" "$out"
  chk_has "show: 세션 앞 8자" "0b1c2d3e" "$out"
  chk_has "show: 폴더 이름" 'my "proj"' "$out"
  chk "show: 하루 넘은 죽은 런 정리" "no" "$([ -e "$d/runs/$old" ] && echo yes || echo no)"
  chk "show: 정리한 런의 설정 파일도 지움" "no" "$([ -e "$d/runs/$old.settings.json" ] && echo yes || echo no)"
  chk "show: 최근 죽은 런은 남김" "yes" "$([ -e "$d/runs/$dead" ] && echo yes || echo no)"
  chk "show: 산 런은 남김" "yes" "$([ -e "$d/runs/$live" ] && echo yes || echo no)"
  json="$(fbc '--json')"
  chk "show --json: 파서 통과·순서·포함·막힘·런" \
    "alpha:True:None|beta:True:1000003600|gamma:False:None||$live:0b1c2d3e:beta:my \"proj\":999999000:alpha>beta" \
    "$(printf '%s' "$json" | python3 -c '
import json, sys
d = json.load(sys.stdin)
o = "|".join("%s:%s:%s" % (e["label"], e["included"], e["blocked"]["until"] if e["blocked"] else None) for e in d["order"])
r = "|".join("%s:%s:%s:%s:%s:%s" % (x["run"], x["session"], x["label"], x["project"], x["last_active"], ">".join(h["label"] for h in x["history"])) for x in d["runs"])
print(o + "||" + r)' 2>&1)"
  chk_not_has "show --json: 전체 경로 없음" "/work/" "$json"

  echo "-- 7($sh): 막힘 판정과 해제 시각 읽기 사이에 unblock 이 끼어도 JSON 이 깨지지 않는다"
  # 판정 직후 다른 프로세스가 막힘을 지운 순서를 그대로 만든다(_cct_fb_is_blocked 가 막힘이라고 답한 뒤 줄이 사라짐).
  if [ "$sh" = zsh ]; then set -- zsh -f; else set -- bash --norc --noprofile; fi
  json="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 TZ=UTC \
    "$@" -c ". '$REPO/cct.sh'; _cct_fb_is_blocked(){ [ \"\$1\" = beta ] || return 1; printf '' > '$d/blocked'; return 0; }; _cct_fb_show json" 2>&1)"
  chk "$sh: 끼어든 unblock 에도 JSON 파서 통과" "ok" "$(printf '%s' "$json" | python3 -c 'import json,sys; json.load(sys.stdin); print("ok")' 2>&1 | tail -1)"
  printf 'beta\t1000003600\trate_limit\t1000000000\tx\nalpha\t999990000\trate_limit\t999980000\tx\n' > "$d/blocked"

  echo "-- 7($sh): order"
  fbc 'order' >/dev/null; chk "order 인자 없음 rc=2" "2" "$?"
  fbc 'order alpha nosuch' >/dev/null; chk "order 미등록 rc=2" "2" "$?"
  fbc 'order alpha alpha' >/dev/null; chk "order 중복 rc=2" "2" "$?"
  fbc "order 'Bad!'" >/dev/null; chk "order 라벨 형식 rc=2" "2" "$?"
  chk "order 오류는 파일 그대로" "$(printf 'alpha\nbeta\n-gamma')" "$(cat "$d/order")"
  fbc 'order gamma alpha' >/dev/null; chk "order rc=0" "0" "$?"
  chk "order: 준 순서 포함, 나머지 제외" "$(printf 'gamma\nalpha\n-beta')" "$(cat "$d/order")"
  json="$(fbc 'order --reset --json')"; rc=$?
  chk "order --reset rc=0" "0" "$rc"
  chk "order --reset: 이름순 전체 포함" "$(printf 'alpha\nbeta\ngamma')" "$(cat "$d/order")"
  chk "order --json 은 show JSON" "alpha,beta,gamma" "$(printf '%s' "$json" | python3 -c 'import json,sys; print(",".join(e["label"] for e in json.load(sys.stdin)["order"]))' 2>&1)"

  echo "-- 7($sh): switch·unblock"
  fbc "switch gamma $live" >/dev/null; chk "switch rc=0" "0" "$?"
  chk "switch: force 표시" "gamma" "$(fb_get "$d/runs/$live" force)"
  chk "show --json 에 전환 대기" "gamma" "$(fbc '--json' | python3 -c 'import json,sys; print(json.load(sys.stdin)["runs"][0]["force"])' 2>&1)"
  out="$(fbc "switch gamma $dead --json")"; rc=$?
  chk "죽은 런 switch rc=1" "1" "$rc"
  chk "죽은 런은 건너뛰고 결과에 적음" "gamma||$dead" \
    "$(printf '%s' "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["label"]+"|"+",".join(d["marked"])+"|"+",".join(d["skipped"]))' 2>&1)"
  chk "죽은 런에는 표시 안 함" "" "$(fb_get "$d/runs/$dead" force)"
  fbc "switch beta $live" >/dev/null; chk "막힌 계정 switch rc=1" "1" "$?"
  fbc "switch nosuch $live" >/dev/null; chk "없는 계정 switch rc=1" "1" "$?"
  fbc "switch alpha" >/dev/null; chk "런 없음 switch rc=2" "2" "$?"
  fb_set "$d/runs/$live" force ""
  fbc 'switch alpha --all' >/dev/null; chk "switch --all rc=0" "0" "$?"
  chk "switch --all: 산 런 표시" "alpha" "$(fb_get "$d/runs/$live" force)"
  chk "switch --all: 죽은 런 제외" "" "$(fb_get "$d/runs/$dead" force)"
  fbc 'unblock beta' >/dev/null; chk "unblock rc=0" "0" "$?"
  chk "unblock: 줄 지움" "" "$(grep '^beta' "$d/blocked")"
  fbc 'nosuchsub' >/dev/null; chk "알 수 없는 하위 명령 rc=2" "2" "$?"

  echo "-- 7($sh): fallback 은 예약어"
  out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 bash --norc -c ". '$REPO/cct.sh'; printf 'x\n' | cct add fallback" 2>&1)"; rc=$?
  chk "add fallback rc=2" "2" "$rc"
  chk_has "help 에 fallback" "cct fallback" "$(env -i PATH=/usr/bin:/bin bash --norc -c ". '$REPO/cct.sh'; cct help")"
  chk "상태 파일에 토큰 없음" "0" "$(cat "$d"/order "$d"/blocked "$d"/runs/* | grep -c 'fb-tok-')"
  unset -f fbc
  rm -rf "$sb"
}

fb_wallet_tests(){
  local sb d rf out rc
  echo "-- 6: add·rm·rename 이 폴백 상태를 맞춘다"
  sb="$(mktemp -d)"; fb_setup "$sb"; d="$sb/tokens.env.fallback"; rf="$d/runs/$FB_RID"
  printf '%s\n' beta -alpha gamma > "$d/order"
  printf 'alpha\t0\tauth\t1000\tx\nbeta\t0\tauth\t1000\ty\n' > "$d/blocked"
  fb_set "$rf" force alpha; fb_set "$rf" issued alpha
  fb_set "$rf" force_from alpha; fb_set "$rf" prev_issued alpha
  fbw(){ env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_LOCK_WAIT="${CCT_FALLBACK_LOCK_WAIT:-30}" bash --norc --noprofile -c ". '$REPO/cct.sh'; $1"; }
  fbw 'cct rename alpha omega' >/dev/null 2>&1
  chk "rename: order 위치·제외 유지" "$(printf 'beta\n-omega\ngamma')" "$(cat "$d/order")"
  chk "rename: blocked 라벨 변경" "beta,omega" "$(cut -f1 "$d/blocked" | sort | paste -sd, -)"
  chk "rename: 런 label" "omega" "$(fb_get "$rf" label)"
  chk "rename: 런 force" "omega" "$(fb_get "$rf" force)"
  chk "rename: 런 issued" "omega" "$(fb_get "$rf" issued)"
  chk "rename: 런 force_from" "omega" "$(fb_get "$rf" force_from)"
  chk "rename: 런 prev_issued" "omega" "$(fb_get "$rf" prev_issued)"
  chk "rename: 런 start_label" "omega" "$(fb_get "$rf" start_label)"
  fbw 'cct rm beta --force' >/dev/null 2>&1
  chk "rm: order 에서 지움" "$(printf -- '-omega\ngamma')" "$(cat "$d/order")"
  chk "rm: blocked 에서 지움" "omega" "$(cut -f1 "$d/blocked")"
  echo "-- 6: 폴백 잠금을 못 잡으면 지갑도 바꾸지 않고 알린다(제외가 조용히 사라지지 않게)"
  printf '%s\n' -omega gamma > "$d/order"
  mkdir "$d/.lock"; printf '%s %s\n' "$$" 1000 > "$d/.lock/owner"
  out="$(CCT_FALLBACK_LOCK_WAIT=2 fbw 'cct rename omega zeta' 2>&1)"; rc=$?
  chk "잠금 실패 rename rc=1" "1" "$rc"
  chk_has "잠금 실패를 알림" "폴백" "$out"
  chk "잠금 실패면 지갑 그대로(omega 유지)" "1" "$(grep -c '^CCT_TOKEN_OMEGA=' "$sb/tokens.env")"
  chk "잠금 실패면 order 그대로" "$(printf -- '-omega\ngamma')" "$(cat "$d/order")"
  rm -rf "$d/.lock"
  fbw "printf '%s\\n' fb-tok-new | cct add omega" >/dev/null 2>&1
  chk "add 성공: 그 라벨 막힘 지움" "" "$(cat "$d/blocked")"
  chk "상태 파일 mode 600 유지" "600" "$(wallet_mode "$d/order")"
  rm -rf "$d"
  fbw "printf '%s\\n' fb-tok-x | cct add newone" >/dev/null 2>&1
  chk "상태 디렉터리가 없으면 만들지 않음" "no" "$([ -e "$d" ] && echo yes || echo no)"
  unset -f fbw
  rm -rf "$sb"
}

# 가짜 claude: 인자는 한 줄씩 $FBC_LOG 에, 런 관련 env 는 $FBC_LOG.env 에, 토큰은 $FBC_LOG.tok 에(누출 검사와 분리).
fb_mk_claude(){ # $1 bin dir
  mkdir -p "$1"
  cat > "$1/claude" <<'SHIM'
#!/bin/sh
: > "$FBC_LOG"
for a in "$@"; do printf 'ARG=%s\n' "$a" >> "$FBC_LOG"; done
{
  printf 'RUN=%s\n' "${CCT_RUN_ID-<unset>}"
  printf 'TTL=%s\n' "${CLAUDE_CODE_API_KEY_HELPER_TTL_MS-<unset>}"
  printf 'ENVF=%s\n' "${CCT_ENV_FILE-<unset>}"
  printf 'ACTF=%s\n' "${CCT_ACTIVE_FILE-<unset>}"
  printf 'LABEL=%s\n' "${CCT_LABEL-<unset>}"
  printf 'CCTSH=%s\n' "${CCT_FALLBACK_CCT_SH-<unset>}"
} > "$FBC_LOG.env"
printf '%s\n' "${CLAUDE_CODE_OAUTH_TOKEN-}" > "$FBC_LOG.tok"
exit 0
SHIM
  chmod 700 "$1/claude"
}

# 실행 경로: $1 = bash|zsh. 셸 하나에서 cct.sh 를 source 하고 여러 번 실행한 뒤 셸 상태를 찍는다.
fb_launch_tests(){
  local sh="$1" sb out rc rid json sf fbsp="$REPO/cct-fallback.sh" log
  echo "-- 5($sh): 실행 - 런 ID·TTL·지갑 경로는 claude 에만, --settings 로만 헬퍼, 시작 라벨"
  sb="$(mktemp -d)"; fb_setup "$sb"; rm -rf "$sb/tokens.env.fallback"; fb_mk_claude "$sb/bin"
  log="$sb/claude.log"
  fbl(){ # $1 셸 스크립트 → stdout+stderr
    env -i HOME="$sb" PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" \
      CCT_FALLBACK_SCRIPT="$fbsp" CCT_SESSIONS_FILE="$sb/sessions.jsonl" FBC_LOG="$log" CCT_GJC_WARN=0 CCT_FIX_ONBOARDING=0 \
      "$sh" -c ". '$REPO/cct.sh'; $1" 2>&1
  }
  # shellcheck disable=SC2016
  out="$(fbl 'cct alpha --model m; echo "SHELL_RUN=${CCT_RUN_ID-unset} SHELL_TTL=${CLAUDE_CODE_API_KEY_HELPER_TTL_MS-unset} SHELL_LABEL=${CCT_LABEL-unset}"')"; rc=$?
  chk "$sh: sticky 실행 rc=0" "0" "$rc"
  chk_has "$sh: sticky 셸에 런 ID 없음" "SHELL_RUN=unset" "$out"
  chk_has "$sh: sticky 셸에 TTL 없음" "SHELL_TTL=unset" "$out"
  chk_has "$sh: sticky 셸 라벨은 그대로 export" "SHELL_LABEL=alpha" "$out"
  rid="$(sed -n 's/^RUN=//p' "$log.env")"
  chk "$sh: claude 가 16자리 런 ID 받음" "yes" "$(printf '%s' "$rid" | grep -qE '^[0-9a-f]{16}$' && echo yes || echo no)"
  chk "$sh: claude TTL 기본 0(요청마다 헬퍼 갱신)" "TTL=0" "$(grep '^TTL=' "$log.env")"
  chk "$sh: claude 지갑 경로 절대" "ENVF=$sb/tokens.env" "$(grep '^ENVF=' "$log.env")"
  chk "$sh: claude 활성 파일 경로" "ACTF=$sb/active" "$(grep '^ACTF=' "$log.env")"
  chk "$sh: 시작 토큰 alpha" "fb-tok-alpha" "$(cat "$log.tok")"
  chk "$sh: 인자 = 권한 플래그, --settings JSON, 사용자 인자" "ARG=--dangerously-skip-permissions|ARG=--settings|ARG=--model|ARG=m" \
    "$(grep -v '^ARG=/' "$log" | paste -sd'|' -)"
  sf="$(fb_settings_file "$log")"
  chk "$sh: --settings 는 런 상태 디렉터리의 파일" "$sb/tokens.env.fallback/runs/$rid.settings.json" "$sf"
  chk "$sh: 설정 파일 mode 600" "600" "$(wallet_mode "$sf")"
  chk "$sh: argv 에 JSON 없음" "0" "$(grep -c '^ARG={' "$log")"
  json="$(cat "$sf")"
  chk "$sh: --settings JSON 의 apiKeyHelper" "$fbsp helper" \
    "$(printf '%s' "$json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["apiKeyHelper"])' 2>&1)"
  chk "$sh: --settings JSON 의 StopFailure 훅" "$fbsp stopfail" \
    "$(printf '%s' "$json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["hooks"]["StopFailure"][0]["hooks"][0]["command"])' 2>&1)"
  chk "$sh: 런 파일 label" "alpha" "$(fb_get "$sb/tokens.env.fallback/runs/$rid" label)"
  chk "$sh: 런 파일 start_label" "alpha" "$(fb_get "$sb/tokens.env.fallback/runs/$rid" start_label)"
  chk_has "$sh: 런 파일 history 시작" "alpha@" "$(fb_get "$sb/tokens.env.fallback/runs/$rid" history)"
  chk "$sh: 첫 실행이 order 고정" "$(printf 'alpha\nbeta\ngamma')" "$(cat "$sb/tokens.env.fallback/order")"

  # shellcheck disable=SC2016
  out="$(fbl 'CCT_STICKY=0 cct beta; echo "SHELL_RUN=${CCT_RUN_ID-unset} SHELL_TTL=${CLAUDE_CODE_API_KEY_HELPER_TTL_MS-unset}"')"
  chk_has "$sh: 비sticky 셸에 런 ID 없음" "SHELL_RUN=unset" "$out"
  chk_has "$sh: 비sticky 셸에 TTL 없음" "SHELL_TTL=unset" "$out"
  chk "$sh: 비sticky claude 도 런 ID 받음" "yes" "$(sed -n 's/^RUN=//p' "$log.env" | grep -qE '^[0-9a-f]{16}$' && echo yes || echo no)"
  chk "$sh: 비sticky 시작 토큰 beta" "fb-tok-beta" "$(cat "$log.tok")"

  echo "-- 5($sh): 막힌 시작 라벨은 폴백 목록 첫 사용 가능 계정으로 바꾸고 모든 곳에 쓴다"
  printf 'alpha\t0\tauth\t1000\tx\n' > "$sb/tokens.env.fallback/blocked"
  # shellcheck disable=SC2016
  out="$(fbl 'cct alpha; echo "SHELL_LABEL=${CCT_LABEL-unset}"')"
  chk_has "$sh: 막힘 경고" "막혀" "$out"
  chk "$sh: 바뀐 라벨 토큰" "fb-tok-beta" "$(cat "$log.tok")"
  chk "$sh: 바뀐 라벨이 claude CCT_LABEL" "LABEL=beta" "$(grep '^LABEL=' "$log.env")"
  chk "$sh: 바뀐 라벨이 sticky 기록" "beta" "$(cat "$sb/active")"
  chk_has "$sh: 바뀐 라벨이 셸 CCT_LABEL" "SHELL_LABEL=beta" "$out"
  chk "$sh: 바뀐 라벨이 런 label" "beta" "$(fb_get "$sb/tokens.env.fallback/runs/$(sed -n 's/^RUN=//p' "$log.env")" label)"
  printf '%s\n' alpha -beta -gamma > "$sb/tokens.env.fallback/order"
  out="$(fbl 'cct alpha')"
  chk "$sh: 후보가 없으면 고른 라벨 그대로" "fb-tok-alpha" "$(cat "$log.tok")"
  printf '%s\n' alpha beta gamma > "$sb/tokens.env.fallback/order"
  rm -f "$sb/tokens.env.fallback/blocked"

  echo "-- 5($sh): --resume <id> 복원 - 라벨을 직접 주지 않았을 때만, 명시 ID 만"
  printf '%s\n' \
    '{"ts":1,"session_id":"aaaa-1111","label":"alpha","source":"startup","cwd":"/w"}' \
    '{"ts":2,"session_id":"aaaa-1111","label":"gamma","source":"fallback"}' \
    '{"ts":3,"session_id":"bbbb-2222","label":"beta","source":"startup","cwd":"/w"}' > "$sb/sessions.jsonl"
  printf 'alpha\n' > "$sb/active"
  # shellcheck disable=SC2016
  out="$(fbl 'cct --resume aaaa-1111; echo "SHELL_LABEL=${CCT_LABEL-unset} SHELL_TOK=${CLAUDE_CODE_OAUTH_TOKEN-unset}"')"
  chk "$sh: --resume <id> → 마지막 줄 라벨 gamma" "fb-tok-gamma" "$(cat "$log.tok")"
  chk "$sh: 복원 라벨이 claude CCT_LABEL" "LABEL=gamma" "$(grep '^LABEL=' "$log.env")"
  chk "$sh: 복원은 sticky 활성 파일을 바꾸지 않음" "alpha" "$(cat "$sb/active")"
  chk_has "$sh: 복원은 셸 라벨을 바꾸지 않음" "SHELL_LABEL=alpha" "$out"
  chk_not_has "$sh: 복원은 셸 토큰을 바꾸지 않음" "SHELL_TOK=fb-tok-gamma" "$out"
  printf 'alpha\n' > "$sb/active"
  fbl 'cct --resume=aaaa-1111' >/dev/null
  chk "$sh: --resume=<id> 도 복원" "fb-tok-gamma" "$(cat "$log.tok")"
  printf 'alpha\n' > "$sb/active"
  fbl 'cct -r bbbb-2222' >/dev/null
  chk "$sh: -r <id> 도 복원" "fb-tok-beta" "$(cat "$log.tok")"
  printf 'alpha\n' > "$sb/active"
  fbl 'CCT_CLAUDE_FLAGS="--resume aaaa-1111" cct' >/dev/null
  chk "$sh: CCT_CLAUDE_FLAGS 의 --resume 도 본다" "fb-tok-gamma" "$(cat "$log.tok")"
  printf 'alpha\n' > "$sb/active"
  fbl 'cct alpha --resume aaaa-1111' >/dev/null
  chk "$sh: 라벨을 직접 주면 그 라벨이 이김" "fb-tok-alpha" "$(cat "$log.tok")"
  fbl 'cct -c' >/dev/null
  chk "$sh: -c 는 복원 안 함" "fb-tok-alpha" "$(cat "$log.tok")"
  fbl 'cct --resume' >/dev/null
  chk "$sh: ID 없는 --resume 은 복원 안 함" "fb-tok-alpha" "$(cat "$log.tok")"
  printf 'gamma\t0\tauth\t1000\tx\n' > "$sb/tokens.env.fallback/blocked"
  fbl 'cct --resume aaaa-1111' >/dev/null
  chk "$sh: 복원 라벨이 막혔으면 복원 안 함" "fb-tok-alpha" "$(cat "$log.tok")"
  rm -f "$sb/tokens.env.fallback/blocked"

  echo "-- 5($sh): 사용자 --settings 는 하나로 합치고, apiKeyHelper 가 있으면 폴백 없이 따른다"
  fbl "cct alpha --settings '{\"model\":\"x\",\"hooks\":{\"StopFailure\":[{\"hooks\":[{\"type\":\"command\",\"command\":\"echo u\"}]}]}}'" >/dev/null
  chk "$sh: --settings 는 하나만" "1" "$(grep -c '^ARG=--settings$' "$log")"
  json="$(cat "$(fb_settings_file "$log")")"
  chk "$sh: 합친 JSON: 사용자 키 보존·훅 둘·헬퍼" "x|echo u,$fbsp stopfail|$fbsp helper" \
    "$(printf '%s' "$json" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["model"]+"|"+",".join(h["command"] for g in d["hooks"]["StopFailure"] for h in g["hooks"])+"|"+d["apiKeyHelper"])' 2>&1)"
  printf '%s\n' '{"model":"fromfile","env":{"SECRET_X":"user-secret-value"}}' > "$sb/user-settings.json"
  fbl "CCT_CLAUDE_FLAGS='--settings $sb/user-settings.json' cct alpha" >/dev/null
  json="$(cat "$(fb_settings_file "$log")")"
  chk "$sh: 파일 경로 --settings 도 합침" "fromfile|$fbsp helper" \
    "$(printf '%s' "$json" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["model"]+"|"+d["apiKeyHelper"])' 2>&1)"
  chk "$sh: 사용자 설정의 비밀 값이 argv 에 없음" "0" "$(grep -c 'user-secret-value' "$log")"
  out="$(fbl "cct alpha --settings='{\"apiKeyHelper\":\"/usr/bin/true\"}'")"
  chk_has "$sh: 사용자 apiKeyHelper 경고" "apiKeyHelper" "$out"
  chk "$sh: 사용자 apiKeyHelper 그대로 전달" "ARG=--settings={\"apiKeyHelper\":\"/usr/bin/true\"}" "$(grep '^ARG=--settings' "$log")"
  chk "$sh: 사용자 apiKeyHelper 면 런 ID 없음" "RUN=<unset>" "$(grep '^RUN=' "$log.env")"

  echo "-- 5($sh): -- 뒤 인자는 해석하지 않고 그대로 넘긴다"
  printf 'alpha\n' > "$sb/active"
  fbl "cct --model m -- --settings '{\"x\":1}' --resume aaaa-1111" >/dev/null
  chk "$sh: -- 뒤 --resume 은 복원 안 함" "fb-tok-alpha" "$(cat "$log.tok")"
  chk "$sh: -- 뒤 인자 그대로, 헬퍼 --settings 는 -- 앞" "ARG=--dangerously-skip-permissions|ARG=--settings|ARG=--model|ARG=m|ARG=--|ARG=--settings|ARG={\"x\":1}|ARG=--resume|ARG=aaaa-1111" \
    "$(grep -v '^ARG=/' "$log" | paste -sd'|' -)"
  fbl "CCT_CLAUDE_FLAGS='--verbose -- --resume' cct alpha aaaa-1111" >/dev/null
  chk "$sh: CCT_CLAUDE_FLAGS 의 -- 앞에 헬퍼 --settings" "ARG=--dangerously-skip-permissions|ARG=--verbose|ARG=--settings|ARG=--|ARG=--resume|ARG=aaaa-1111" \
    "$(grep -v '^ARG=/' "$log" | paste -sd'|' -)"

  echo "-- 5($sh): cct.sh 가 옆에 없는 곳의 헬퍼 사본도 실행에 쓴 cct.sh 를 source 한다"
  mkdir -p "$sb/alt"; cp "$fbsp" "$sb/alt/cct-fallback.sh"; chmod 755 "$sb/alt/cct-fallback.sh"
  fbl "CCT_FALLBACK_SCRIPT='$sb/alt/cct-fallback.sh' cct alpha" >/dev/null 2>&1
  out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_FALLBACK_HELPER_DELAY=0 \
    CCT_RUN_ID="$(sed -n 's/^RUN=//p' "$log.env")" CCT_ENV_FILE="$(sed -n 's/^ENVF=//p' "$log.env")" \
    CCT_FALLBACK_CCT_SH="$(sed -n 's/^CCTSH=//p' "$log.env" | sed 's/^<unset>$//')" sh "$sb/alt/cct-fallback.sh" helper 2>/dev/null)"
  chk "$sh: 사본 헬퍼가 토큰을 냄" "fb-tok-alpha" "$out"

  echo "-- 5($sh): TTL·헬퍼 미설치"
  out="$(fbl 'CLAUDE_CODE_API_KEY_HELPER_TTL_MS=5000 cct alpha')"
  chk_has "$sh: TTL > 기본(0) 경고" "CLAUDE_CODE_API_KEY_HELPER_TTL_MS" "$out"
  chk "$sh: 사용자 TTL 존중" "TTL=5000" "$(grep '^TTL=' "$log.env")"
  out="$(fbl 'CLAUDE_CODE_API_KEY_HELPER_TTL_MS=500 cct alpha')"
  chk_has "$sh: TTL 500 도 경고" "CLAUDE_CODE_API_KEY_HELPER_TTL_MS=500" "$out"
  out="$(fbl 'CLAUDE_CODE_API_KEY_HELPER_TTL_MS=0 cct alpha')"
  chk_not_has "$sh: TTL 0 은 경고 없음" "CLAUDE_CODE_API_KEY_HELPER_TTL_MS" "$out"
  out="$(fbl 'CCT_FALLBACK_SCRIPT=/nonexistent/cct-fallback.sh cct alpha --model m')"
  chk_has "$sh: 헬퍼 없음 경고" "폴백" "$out"
  chk "$sh: 헬퍼 없으면 예전 인자" "ARG=--dangerously-skip-permissions|ARG=--model|ARG=m" "$(paste -sd'|' - < "$log")"
  chk "$sh: 헬퍼 없으면 런 ID 없음" "RUN=<unset>" "$(grep '^RUN=' "$log.env")"
  chk "$sh: 헬퍼 없어도 예전처럼 토큰 주입" "fb-tok-alpha" "$(cat "$log.tok")"
  echo "-- 5($sh): rename 뒤에도 --resume 이 옮긴 이름을 따라가고, 같은 이름을 다시 쓴 새 계정은 고르지 않는다"
  printf 'alpha\n' > "$sb/active"
  fbl 'cct rename beta omega' >/dev/null 2>&1
  fbl 'cct -r bbbb-2222' >/dev/null
  chk "$sh: rename 뒤 복원 = 새 이름(omega)" "fb-tok-beta" "$(cat "$log.tok")"
  chk "$sh: rename 뒤 복원 라벨" "LABEL=omega" "$(grep '^LABEL=' "$log.env")"
  fbl "printf '%s\\n' fb-tok-newbeta | cct add beta" >/dev/null 2>&1
  fbl 'cct -r bbbb-2222' >/dev/null
  chk "$sh: 이름을 다시 쓴 새 beta 는 고르지 않음" "LABEL=omega" "$(grep '^LABEL=' "$log.env")"
  fbl 'cct rename omega beta2' >/dev/null 2>&1
  fbl 'cct -r bbbb-2222' >/dev/null
  chk "$sh: 두 번 rename 도 따라감" "LABEL=beta2" "$(grep '^LABEL=' "$log.env")"

  chk "$sh: claude 인자·상태 파일에 토큰 없음" "0" \
    "$(cat "$log" "$sb/tokens.env.fallback/order" "$sb/tokens.env.fallback/runs"/* "$sb/sessions.jsonl" 2>/dev/null | grep -c 'fb-tok-')"
  unset -f fbl
  rm -rf "$sb"
}

# 가짜 curl: 불린 순간의 런 label 을 기록하고 FB_CURL_MODE 에 맞는 응답 헤더를 낸다.
fb_mk_curl(){ # $1 bin dir
  mkdir -p "$1"
  cat > "$1/curl" <<'SHIM'
#!/bin/sh
cat > /dev/null
printf 'label-at-call=%s\n' "$(awk 'index($0, "label=") == 1 { print substr($0, 7); exit }' "$FB_RUN_FILE" 2>/dev/null)" >> "$FB_CURL_LOG"
[ -z "${FB_CURL_SLEEP:-}" ] || sleep "$FB_CURL_SLEEP"
premium=0
case "$*" in *"You are Claude Code"*) premium=1 ;; esac
case "${FB_CURL_MODE:-rejected}" in
  fail) exit 7 ;;
  allowed)
    printf '%s\n' 'HTTP/1.1 200 OK' 'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 0.2' 'anthropic-ratelimit-unified-5h-reset: 1000005000' 'anthropic-ratelimit-unified-5h-status: allowed' \
      'anthropic-ratelimit-unified-7d-utilization: 0.5' 'anthropic-ratelimit-unified-7d-reset: 1000135000' 'anthropic-ratelimit-unified-7d-status: allowed' ;;
  rejected)
    printf '%s\n' 'HTTP/1.1 200 OK' 'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 1.0' 'anthropic-ratelimit-unified-5h-reset: 1000005000' 'anthropic-ratelimit-unified-5h-status: rejected' \
      'anthropic-ratelimit-unified-7d-utilization: 1.0' 'anthropic-ratelimit-unified-7d-reset: 1000135000' 'anthropic-ratelimit-unified-7d-status: rejected' ;;
  pastreset)
    printf '%s\n' 'HTTP/1.1 200 OK' 'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 1.0' 'anthropic-ratelimit-unified-5h-reset: 999990000' 'anthropic-ratelimit-unified-5h-status: rejected' ;;
  overloaded)   # 과부하 응답에도 org 헤더는 온다 - 사용률 창은 없다
    printf '%s\n' 'HTTP/1.1 529 ' 'anthropic-organization-id: org123456789' ;;
  only5h)
    printf '%s\n' 'HTTP/1.1 200 OK' 'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 0.2' 'anthropic-ratelimit-unified-5h-reset: 1000005000' 'anthropic-ratelimit-unified-5h-status: allowed' ;;
  premium|premium529)
    if [ "$premium" = 1 ] && [ "$FB_CURL_MODE" = premium529 ]; then printf '%s\n' 'HTTP/1.1 529 '; exit 0; fi
    if [ "$premium" = 1 ]; then printf '%s\n' 'HTTP/1.1 429 ' 'x-should-retry: true'; exit 0; fi
    printf '%s\n' 'HTTP/1.1 200 OK' 'anthropic-organization-id: org123456789' \
      'anthropic-ratelimit-unified-5h-utilization: 0.2' 'anthropic-ratelimit-unified-5h-reset: 1000005000' 'anthropic-ratelimit-unified-5h-status: allowed' \
      'anthropic-ratelimit-unified-7d-utilization: 0.9' 'anthropic-ratelimit-unified-7d-reset: 1000200000' 'anthropic-ratelimit-unified-7d-status: allowed' ;;
esac
SHIM
  chmod 700 "$1/curl"
}

fb_stopfail_tests(){
  local sb rf out rc t0 t1 i fb="$REPO/cct-fallback.sh" bl first_id second_id allowed
  local rl='{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","hook_event_name":"StopFailure","error":"rate_limit","cwd":"/w"}'
  echo "-- 4: stopfail - 429 때만, 네트워크 전에 다음 계정 기록, 프로브로 만료 갱신"
  sb="$(mktemp -d)"; fb_setup "$sb"; rf="$sb/tokens.env.fallback/runs/$FB_RID"; fb_mk_curl "$sb/bin"
  fb_set "$rf" issued alpha
  fbs(){ env -i HOME="$sb" PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_RUN_ID="$FB_RID" CCT_LABEL=alpha \
    CCT_SESSIONS_FILE="$sb/sessions.jsonl" CCT_FALLBACK_NOW=1000000000 CCT_FALLBACK_TEST_PATH_TOOLS=1 CCT_FALLBACK_PROBE_SYNC=1 \
    FB_RUN_FILE="$rf" FB_CURL_LOG="$sb/curl.log" "$@" sh "$fb" stopfail; }
  out="$(printf '%s' '{"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","error":"server_error"}' | fbs 2>&1)"; rc=$?
  chk "다른 오류 rc=0" "0" "$rc"
  chk "다른 오류 출력 없음" "" "$out"
  chk "다른 오류는 런 그대로" "alpha" "$(fb_get "$rf" label)"
  chk "다른 오류는 막힘 없음" "no" "$([ -e "$sb/tokens.env.fallback/blocked" ] && echo yes || echo no)"
  printf 'not json' | fbs >/dev/null 2>&1; chk "깨진 입력 rc=0" "0" "$?"
  printf '%s' "$rl" | fbs CCT_RUN_ID= >/dev/null 2>&1; chk "런 ID 없음 rc=0" "0" "$?"
  chk "런 ID 없음은 아무것도 안 바꿈" "alpha" "$(fb_get "$rf" label)"

  out="$(printf '%s' "$rl" | fbs 2>&1)"; rc=$?
  chk "rate_limit rc=0" "0" "$rc"
  chk "rate_limit 출력 없음" "" "$out"
  chk "런 label = 다음 계정 beta" "beta" "$(fb_get "$rf" label)"
  chk "curl 이 불리기 전에 런 파일이 바뀜" "label-at-call=beta" "$(head -n 1 "$sb/curl.log")"
  chk_has "history 에 rate_limit 전환" "beta@1000000000:rate_limit" "$(fb_get "$rf" history)"
  chk "session_id 채움" "0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab" "$(fb_get "$rf" session_id)"
  chk_has "jsonl fallback 줄" '"label":"beta","source":"fallback"' "$(cat "$sb/sessions.jsonl" 2>/dev/null)"
  bl="$(cat "$sb/tokens.env.fallback/blocked")"
  chk "프로브가 만료를 거부 창의 가장 늦은 reset 으로" "alpha	1000135000	rate_limit	1000000000" "$(printf '%s\n' "$bl" | cut -f1-4)"
  chk "막힘 줄에 토큰 지문" "$(printf '%s' fb-tok-alpha | shasum -a 256 | cut -c1-12)" "$(printf '%s\n' "$bl" | cut -f5)"

  echo "-- 4: /clear 뒤(훅 없음) 입력 session_id 가 다르고 런 pid 가 호출자면 session_id 를 고친다"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked" "$sb/sessions.jsonl"
  fb_set "$rf" pid "$$"
  printf '%s' '{"session_id":"99999999-aaaa-4bbb-8ccc-1234567890ab","error":"rate_limit"}' > "$sb/in.json"
  fbs < "$sb/in.json" >/dev/null 2>&1
  chk "pid 일치: session_id 갱신" "99999999-aaaa-4bbb-8ccc-1234567890ab" "$(fb_get "$rf" session_id)"
  chk_has "전환 줄은 새 session_id" '"session_id":"99999999-aaaa-4bbb-8ccc-1234567890ab","label":"beta"' "$(cat "$sb/sessions.jsonl" 2>/dev/null)"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" pid 1
  printf '%s' '{"session_id":"88888888-aaaa-4bbb-8ccc-1234567890ab","error":"rate_limit"}' > "$sb/in.json"
  fbs < "$sb/in.json" >/dev/null 2>&1
  chk "pid 다름: session_id 그대로" "99999999-aaaa-4bbb-8ccc-1234567890ab" "$(fb_get "$rf" session_id)"
  fb_set "$rf" pid ""

  echo "-- 4: 헬퍼가 낸 뒤 cct add 로 토큰이 바뀌었으면 늦게 온 429 는 새 토큰을 막지 않는다"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" issued_fp "$(printf '%s' fb-tok-alpha-old | shasum -a 256 | cut -c1-12)"
  printf '%s' "$rl" | fbs >/dev/null 2>&1
  chk "토큰 교체 뒤 늦은 429: 새 토큰 안 막음" "" "$(cat "$sb/tokens.env.fallback/blocked" 2>/dev/null)"
  chk "토큰 교체 뒤 늦은 429: 런 그대로" "alpha" "$(fb_get "$rf" label)"
  fb_set "$rf" issued_fp ""

  echo "-- 4: 프로브 판정 - 거부 없음은 해제, 프리미엄만 429 는 7d reset, 과거 reset·실패는 기본 30분"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked"
  printf '%s' "$rl" | fbs FB_CURL_MODE=allowed >/dev/null 2>&1
  chk "거부 없음 → 막힘 지움" "" "$(cat "$sb/tokens.env.fallback/blocked" 2>/dev/null)"
  chk "그래도 런은 넘어감(전환 1회는 감수)" "beta" "$(fb_get "$rf" label)"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha
  printf '%s' "$rl" | fbs FB_CURL_MODE=premium >/dev/null 2>&1
  chk "프리미엄만 막힘 → 7d reset" "1000200000" "$(cut -f2 "$sb/tokens.env.fallback/blocked")"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked"
  printf '%s' "$rl" | fbs FB_CURL_MODE=pastreset >/dev/null 2>&1
  chk "reset 이 과거면 기본 만료" "1000001800" "$(cut -f2 "$sb/tokens.env.fallback/blocked")"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked"
  printf '%s' "$rl" | fbs FB_CURL_MODE=fail >/dev/null 2>&1
  chk "프로브 실패면 기본 만료 유지" "1000001800" "$(cut -f2 "$sb/tokens.env.fallback/blocked")"
  for i in overloaded only5h premium529; do
    fb_set "$rf" label alpha; fb_set "$rf" issued alpha; rm -f "$sb/tokens.env.fallback/blocked" "$sb/curl.log"
    printf '%s' "$rl" | fbs FB_CURL_MODE="$i" >/dev/null 2>&1
    chk "못 잰 창이 있으면($i) 막힘 유지" "1000001800" "$(cut -f2 "$sb/tokens.env.fallback/blocked" 2>/dev/null)"
    chk "($i) 프로브가 실제로 돌았음" "yes" "$([ -s "$sb/curl.log" ] && echo yes || echo no)"
  done

  echo "-- 4: 늦게 온 프로브는 다른 지문·더 새 기록을 건드리지 않는다"
  printf 'alpha\t1000001800\trate_limit\t1000000000\tnot-this-fp\n' > "$sb/tokens.env.fallback/blocked"
  env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 bash --norc -c \
    ". '$REPO/cct.sh'; _cct_fb_probe_apply alpha \"\$(_cct_fb_fp alpha)\" 1000000000 '{\"label\":\"alpha\",\"state\":\"ok\",\"org\":null,\"now\":1,\"probe\":{\"premium_model\":\"m\",\"premium_http\":200,\"denied\":null,\"fallback\":false},\"windows\":{\"5h\":null,\"7d\":{\"utilization\":0.5,\"reset\":1000135000,\"status\":\"allowed\"},\"7d_oi\":null}}'"
  chk "지문이 다르면 해제 안 함" "not-this-fp" "$(cut -f5 "$sb/tokens.env.fallback/blocked")"
  printf 'alpha\t1000001800\trate_limit\t1000000500\t%s\n' "$(printf '%s' fb-tok-alpha | shasum -a 256 | cut -c1-12)" > "$sb/tokens.env.fallback/blocked"
  env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 bash --norc -c \
    ". '$REPO/cct.sh'; _cct_fb_probe_apply alpha \"\$(_cct_fb_fp alpha)\" 1000000000 '{\"label\":\"alpha\",\"state\":\"ok\",\"org\":null,\"now\":1,\"probe\":{\"premium_model\":\"m\",\"premium_http\":200,\"denied\":null,\"fallback\":false},\"windows\":{\"5h\":null,\"7d\":{\"utilization\":0.5,\"reset\":1000135000,\"status\":\"allowed\"},\"7d_oi\":null}}'"
  chk "더 새 기록이면 해제 안 함" "1000000500" "$(cut -f4 "$sb/tokens.env.fallback/blocked")"

  echo "-- 4: 같은 초에 두 런이 같은 계정으로 429 - 먼저 시작한 프로브의 늦은 '거부 없음'이 뒤 막힘을 지우지 않는다"
  rm -f "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha
  printf '%s' "$rl" | fbs FB_CURL_MODE=fail >/dev/null 2>&1          # 런 1 의 429 (프로브는 응답 없음)
  first_id="$(cut -f6 "$sb/tokens.env.fallback/blocked")"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha
  printf '%s' "$rl" | fbs FB_CURL_MODE=fail >/dev/null 2>&1          # 같은 초 런 2 의 429 가 막힘을 다시 적음
  second_id="$(cut -f6 "$sb/tokens.env.fallback/blocked")"
  chk "같은 초 두 막힘의 기록 ID 가 다름" "yes" "$([ -n "$second_id" ] && [ "$first_id" != "$second_id" ] && echo yes || echo no)"
  allowed='{"label":"alpha","state":"ok","org":null,"now":1,"probe":{"premium_model":"m","premium_http":200,"denied":null,"fallback":false},"windows":{"5h":null,"7d":{"utilization":0.5,"reset":1000135000,"status":"allowed"},"7d_oi":null}}'
  env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 bash --norc -c \
    ". '$REPO/cct.sh'; _cct_fb_probe_apply alpha \"\$(_cct_fb_fp alpha)\" '${first_id:-1000000000}' '$allowed'"
  chk "런 1 프로브의 늦은 거부 없음은 런 2 막힘을 안 지움" "alpha" "$(cut -f1 "$sb/tokens.env.fallback/blocked")"
  env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000000000 bash --norc -c \
    ". '$REPO/cct.sh'; _cct_fb_probe_apply alpha \"\$(_cct_fb_fp alpha)\" '$second_id' '$allowed'"
  chk "런 2 자신의 프로브는 막힘을 지움" "" "$(cat "$sb/tokens.env.fallback/blocked")"

  echo "-- 4: 강제 전환 직후(10초 안) 429 는 옛 계정 탓으로 보고 런을 안 옮긴다"
  rm -f "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" label beta; fb_set "$rf" issued beta; fb_set "$rf" force_from alpha; fb_set "$rf" force_at 999999995
  printf '%s' "$rl" | fbs >/dev/null 2>&1
  chk "강제 전환 직후: 런 그대로 beta" "beta" "$(fb_get "$rf" label)"
  chk "강제 전환 직후: 옛 계정 alpha 를 막음" "alpha" "$(cut -f1 "$sb/tokens.env.fallback/blocked")"
  fb_set "$rf" force_at 999999000
  rm -f "$sb/tokens.env.fallback/blocked"
  printf '%s' "$rl" | fbs >/dev/null 2>&1
  chk "10초가 지났으면 issued(beta) 가 실패 계정" "beta" "$(cut -f1 "$sb/tokens.env.fallback/blocked")"
  chk "그리고 다음 계정 alpha 로" "alpha" "$(fb_get "$rf" label)"

  echo "-- 4: 모든 후보가 막히면 지금 계정에 머문다"
  rm -f "$sb/tokens.env.fallback/blocked"
  printf '%s\n' alpha -beta -gamma > "$sb/tokens.env.fallback/order"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha
  printf '%s' "$rl" | fbs >/dev/null 2>&1
  chk "모두 막힘: 런 label 유지" "alpha" "$(fb_get "$rf" label)"
  printf '%s\n' alpha beta gamma > "$sb/tokens.env.fallback/order"

  echo "-- 4: 프로브는 백그라운드라 훅은 바로 끝난다"
  rm -f "$sb/tokens.env.fallback/blocked" "$sb/curl.log"
  fb_set "$rf" label alpha; fb_set "$rf" issued alpha
  t0="$(date +%s)"
  printf '%s' "$rl" | fbs CCT_FALLBACK_PROBE_SYNC= FB_CURL_SLEEP=3 >/dev/null 2>&1; rc=$?
  t1="$(date +%s)"
  chk "비동기 stopfail rc=0" "0" "$rc"
  chk "비동기 stopfail < 2초" "yes" "$([ $((t1 - t0)) -lt 2 ] && echo yes || echo no)"
  chk "비동기라도 런은 바로 beta" "beta" "$(fb_get "$rf" label)"
  i=0; while [ "$i" -lt 80 ] && [ "$(cut -f2 "$sb/tokens.env.fallback/blocked" 2>/dev/null)" != "1000135000" ]; do sleep 0.1; i=$((i + 1)); done
  chk "백그라운드 프로브가 만료 갱신" "1000135000" "$(cut -f2 "$sb/tokens.env.fallback/blocked")"
  chk "상태·로그에 토큰 없음" "0" "$(cat "$rf" "$sb/tokens.env.fallback/blocked" "$sb/sessions.jsonl" "$sb/curl.log" | grep -c 'fb-tok-')"
  unset -f fbs
  rm -rf "$sb"
}

FB_RID=0123456789abcdef
# 폴백 시험용 지갑·상태: $1 = 디렉터리. alpha·beta·gamma(파일 순서 gamma 먼저), 런 파일 하나.
fb_setup(){
  local sb="$1"
  write_account_fixture "$sb/tokens.env" \
    'CCT_TOKEN_GAMMA=fb-tok-gamma' '#cctlabel:CCT_TOKEN_GAMMA=gamma' \
    'CCT_TOKEN_ALPHA=fb-tok-alpha' '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=fb-tok-beta' '#cctlabel:CCT_TOKEN_BETA=beta'
  mkdir -p "$sb/tokens.env.fallback/runs"; chmod 700 "$sb/tokens.env.fallback" "$sb/tokens.env.fallback/runs"
  printf '%s\n' alpha beta gamma > "$sb/tokens.env.fallback/order"
  printf '%s\n' 'label=alpha' 'start_label=alpha' 'created=1000' 'history=alpha@1000:start' > "$sb/tokens.env.fallback/runs/$FB_RID"
  chmod 600 "$sb/tokens.env.fallback/order" "$sb/tokens.env.fallback/runs/$FB_RID"
}
fb_settings_file(){ sed -n '/^ARG=--settings$/{n;s/^ARG=//p;}' "$1"; }
fb_get(){ awk -v k="$2" 'index($0, k "=") == 1 { print substr($0, length(k) + 2); exit }' "$1"; }
fb_set(){ # $1 run file, $2 key, $3 value (시험 전용 직접 수정)
  awk -v k="$2" -v v="$3" 'index($0, k "=") == 1 { next } { print } END { print k "=" v }' "$1" > "$1.t" && mv "$1.t" "$1"
}

fb_helper_tests(){
  local sb rf out rc t0 t1 fb="$REPO/cct-fallback.sh"
  echo "-- 3: helper - 첫 호출·지연·pid 기록·강제 전환·빈 값 금지 사다리"
  sb="$(mktemp -d)"; fb_setup "$sb"; rf="$sb/tokens.env.fallback/runs/$FB_RID"
  fbh(){ env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_RUN_ID="$FB_RID" CCT_LABEL=alpha \
    CCT_SESSIONS_FILE="$sb/sessions.jsonl" CCT_FALLBACK_HELPER_DELAY=0 "$@" sh "$fb" helper; }
  out="$(fbh 2>"$sb/err")"; rc=$?
  chk "helper 첫 호출 rc=0" "0" "$rc"
  chk "helper 첫 호출 = 런 계정 토큰" "fb-tok-alpha" "$out"
  chk "helper stderr 비어 있음" "" "$(cat "$sb/err")"
  chk "첫 호출이 issued 기록" "alpha" "$(fb_get "$rf" issued)"
  chk "첫 호출이 낸 토큰의 지문 기록" "$(printf '%s' fb-tok-alpha | shasum -a 256 | cut -c1-12)" "$(fb_get "$rf" issued_fp)"
  chk "첫 호출이 pid 기록(숫자)" "yes" "$(fb_get "$rf" pid | grep -qE '^[0-9]+$' && echo yes || echo no)"
  chk "첫 호출이 pid 시작 시각 기록" "yes" "$([ -n "$(fb_get "$rf" pid_start)" ] && echo yes || echo no)"
  chk "첫 호출이 cwd 기록" "$PWD" "$(fb_get "$rf" cwd)"
  chk "런 파일 mode 600" "600" "$(wallet_mode "$rf")"
  out="$(fbh)"
  chk "둘째 호출도 같은 계정" "fb-tok-alpha" "$out"
  chk "prev_issued 기록" "alpha" "$(fb_get "$rf" prev_issued)"

  echo "-- 3: pid 가 이미 있어도(SessionStart 가 먼저) cwd 가 없으면 helper 가 채운다"
  awk '!/^(cwd|issued)=/' "$rf" > "$rf.t" && mv "$rf.t" "$rf"
  fbh >/dev/null
  chk "pid 있고 cwd 없음 → helper 가 cwd 기록" "$PWD" "$(fb_get "$rf" cwd)"

  echo "-- 3: 첫 호출이 아니면 3초 기다린 뒤 읽는다(기본값)"
  t0="$(date +%s)"
  out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_RUN_ID="$FB_RID" sh "$fb" helper)"
  t1="$(date +%s)"
  chk "기본 지연 ≥ 3초" "yes" "$([ $((t1 - t0)) -ge 3 ] && echo yes || echo no)"
  fb_set "$rf" issued ""
  t0="$(date +%s)"
  out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_RUN_ID="$FB_RID" sh "$fb" helper)"
  t1="$(date +%s)"
  chk "첫 호출은 지연 없음(< 2초)" "yes" "$([ $((t1 - t0)) -lt 2 ] && echo yes || echo no)"

  echo "-- 3: force 표시 → 그 계정으로 바꾸고 기록·표시 지움·jsonl fallback 줄"
  fb_set "$rf" session_id "0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab"
  fb_set "$rf" force beta
  out="$(fbh)"
  chk "force 뒤 토큰 = beta" "fb-tok-beta" "$out"
  chk "런 label = beta" "beta" "$(fb_get "$rf" label)"
  chk "force 표시 지움" "" "$(fb_get "$rf" force)"
  chk "force_from = 옛 계정" "alpha" "$(fb_get "$rf" force_from)"
  chk "force_at 기록" "yes" "$([ -n "$(fb_get "$rf" force_at)" ] && echo yes || echo no)"
  chk_has "history 에 force 기록" "beta@" "$(fb_get "$rf" history)"
  chk_has "history 사유 force" ":force" "$(fb_get "$rf" history)"
  chk_has "jsonl fallback 줄" '"session_id":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab","label":"beta","source":"fallback"' "$(cat "$sb/sessions.jsonl" 2>/dev/null)"
  chk "jsonl 은 유효한 JSON" "ok" "$(python3 -c 'import json,sys; [json.loads(l) for l in open(sys.argv[1])]; print("ok")' "$sb/sessions.jsonl" 2>&1)"
  chk "issued = beta" "beta" "$(fb_get "$rf" issued)"
  local hist_before; hist_before="$(fb_get "$rf" history)"
  fb_set "$rf" force beta
  fbh >/dev/null
  chk "지금 계정과 같은 force 는 기록 없이 지움" "$hist_before|" "$(fb_get "$rf" history)|$(fb_get "$rf" force)"
  echo "-- 3: 표시 뒤 막힌 force 대상은 적용하지 않고 지운다"
  printf 'gamma\t0\tauth\t1000\tx\n' > "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" force gamma
  out="$(fbh)"
  chk "막힌 force 대상으로 안 바꿈" "fb-tok-beta|beta" "$out|$(fb_get "$rf" label)"
  chk "막힌 force 표시는 지움" "" "$(fb_get "$rf" force)"
  rm -f "$sb/tokens.env.fallback/blocked"
  fb_set "$rf" force nosuch
  out="$(fbh)"
  chk "지갑에 없는 force 는 무시하고 지움" "fb-tok-beta" "$out"
  chk "무효 force 지움" "" "$(fb_get "$rf" force)"

  echo "-- 3: 빈 값 금지 사다리"
  fb_set "$rf" label nosuch
  chk "런 계정이 지갑에 없으면 issued 계정" "fb-tok-beta" "$(fbh)"
  chk "사다리 결과를 런 label 로" "beta" "$(fb_get "$rf" label)"
  chk "런 파일 없으면 CCT_LABEL" "fb-tok-alpha" "$(fbh CCT_RUN_ID=fedcba9876543210)"
  chk "CCT_LABEL 도 없으면 지갑 첫 계정" "fb-tok-gamma" "$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" sh "$fb" helper)"
  out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/none.env" sh "$fb" helper 2>&1)"; rc=$?
  chk "지갑을 못 읽으면 rc≠0" "1" "$rc"
  chk "지갑을 못 읽으면 출력 없음" "" "$out"
  mkdir "$sb/tokens.env.fallback/.lock"; printf '%s %s\n' "$$" 1000 > "$sb/tokens.env.fallback/.lock/owner"
  out="$(fbh CCT_FALLBACK_LOCK_WAIT=2)"; rc=$?
  chk "잠금 실패에도 rc=0" "0" "$rc"
  chk "잠금 실패면 issued 계정 토큰" "fb-tok-beta" "$out"
  rm -rf "$sb/tokens.env.fallback/.lock"
  chk "상태 파일·jsonl 에 토큰 없음" "0" "$(cat "$rf" "$sb/sessions.jsonl" "$sb/tokens.env.fallback/order" | grep -c 'fb-tok-')"
  unset -f fbh
  rm -rf "$sb"
}

# 상태 함수(_cct_fb_*)를 셸 하나에서 돌린다: $1 = bash|zsh
fb_state_tests(){
  local sh="$1" sb out rc d
  echo "-- 2($sh): order·blocked·다음 계정·잠금"
  sb="$(mktemp -d)"
  write_account_fixture "$sb/tokens.env" \
    'CCT_TOKEN_GAMMA=fb-tok-gamma' '#cctlabel:CCT_TOKEN_GAMMA=gamma' \
    'CCT_TOKEN_ALPHA=fb-tok-alpha' '#cctlabel:CCT_TOKEN_ALPHA=alpha' \
    'CCT_TOKEN_BETA=fb-tok-beta' '#cctlabel:CCT_TOKEN_BETA=beta'
  d="$sb/tokens.env.fallback"
  fbsh(){ # 상태 함수 한 줄 실행 (CCT_FALLBACK_NOW=1000 고정)
    if [ "$sh" = zsh ]; then
      env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000 \
        CCT_FALLBACK_LOCK_WAIT="${CCT_FALLBACK_LOCK_WAIT:-30}" zsh -f -c ". '$REPO/cct.sh'; $1"
    else
      env -i HOME="$sb" PATH=/usr/bin:/bin CCT_ENV_FILE="$sb/tokens.env" CCT_STICKY=0 CCT_FALLBACK_NOW=1000 \
        CCT_FALLBACK_LOCK_WAIT="${CCT_FALLBACK_LOCK_WAIT:-30}" bash --norc --noprofile -c ". '$REPO/cct.sh'; $1"
    fi
  }
  chk "$sh: order 파일 없음 → 이름순 전체 포함" "$(printf 'alpha\t1\nbeta\t1\ngamma\t1')" "$(fbsh '_cct_fb_order_lines')"
  fbsh '_cct_fb_ensure_dir && _cct_fb_lock && _cct_fb_order_init; _cct_fb_unlock'
  chk "$sh: 상태 디렉터리 mode 700" "700" "$(wallet_mode "$d")"
  chk "$sh: order 파일 mode 600" "600" "$(wallet_mode "$d/order")"
  chk "$sh: order 고정 내용" "$(printf 'alpha\nbeta\ngamma')" "$(cat "$d/order")"
  chk "$sh: 잠금 해제됨" "no" "$([ -e "$d/.lock" ] && echo yes || echo no)"
  printf '%s\n' 'CCT_TOKEN_AAA=fb-tok-aaa' '#cctlabel:CCT_TOKEN_AAA=aaa' >> "$sb/tokens.env"
  chk "$sh: 새 계정은 끝에 포함(첫 후보 유지)" "$(printf 'alpha\t1\nbeta\t1\ngamma\t1\naaa\t1')" "$(fbsh '_cct_fb_order_lines')"
  printf '%s\n' 'gamma' '-beta' 'zzz' 'alpha' 'gamma' > "$d/order"
  chk "$sh: 제외(-)·미등록 무시·중복 무시" "$(printf 'gamma\t1\nbeta\t0\nalpha\t1\naaa\t1')" "$(fbsh '_cct_fb_order_lines')"
  chk "$sh: 다음 계정 = 목록 첫 사용 가능" "gamma" "$(fbsh '_cct_fb_pick_next alpha')"
  chk "$sh: 실패 계정 자신은 건너뜀" "alpha" "$(fbsh '_cct_fb_pick_next gamma')"
  fbsh '_cct_fb_lock && _cct_fb_blocked_put gamma 1100 rate_limit 1000 abc; _cct_fb_unlock'
  chk "$sh: blocked mode 600" "600" "$(wallet_mode "$d/blocked")"
  fbsh '_cct_fb_is_blocked gamma'; chk "$sh: 해제 전 막힘" "0" "$?"
  fbsh '_cct_fb_is_blocked gamma 1100'; chk "$sh: 해제 시각이 지나면 풀림" "1" "$?"
  chk "$sh: 막힌 계정 건너뜀" "alpha" "$(fbsh '_cct_fb_pick_next beta')"
  fbsh '_cct_fb_lock && _cct_fb_blocked_put alpha 0 auth 1000 abc; _cct_fb_unlock'
  fbsh '_cct_fb_is_blocked alpha 99999999'; chk "$sh: 0 = 무기한 막힘" "0" "$?"
  chk "$sh: 제외(beta)는 고르지 않음" "aaa" "$(fbsh '_cct_fb_pick_next gamma')"
  printf '%s\n' 'CCT_TOKEN_DUP=fb-tok-aaa' '#cctlabel:CCT_TOKEN_DUP=dup' >> "$sb/tokens.env"
  printf '%s\n' 'aaa' 'dup' 'alpha' 'gamma' '-beta' > "$d/order"
  chk "$sh: 실패 계정과 같은 토큰은 건너뜀" "" "$(fbsh '_cct_fb_pick_next aaa')"
  fbsh '_cct_fb_pick_next aaa' >/dev/null; chk "$sh: 모두 막힘 rc=1" "1" "$?"
  fbsh '_cct_fb_lock && _cct_fb_blocked_put alpha; _cct_fb_unlock'
  chk "$sh: 막힘 지우기" "" "$(fbsh '_cct_fb_blocked_line alpha')"
  chk "$sh: 다른 줄은 남음" "gamma" "$(cut -f1 "$d/blocked")"
  chk "$sh: 지문은 sha256 앞 12자" "$(printf '%s' fb-tok-alpha | shasum -a 256 2>/dev/null | cut -c1-12)" "$(fbsh '_cct_fb_fp alpha')"

  echo "-- 2($sh): 잠금 - 산 주인은 기다리다 실패, 죽은 주인은 회수"
  mkdir "$d/.lock"; printf '%s %s\n' "$$" 1000 > "$d/.lock/owner"
  CCT_FALLBACK_LOCK_WAIT=3 fbsh '_cct_fb_lock'; chk "$sh: 산 주인 잠금 → 실패" "1" "$?"
  sleep 0 & wait $!; dead=$!
  printf '%s %s\n' "$dead" 1000 > "$d/.lock/owner"
  fbsh '_cct_fb_lock && _cct_fb_unlock'; chk "$sh: 죽은 주인 잠금 회수" "0" "$?"
  chk "$sh: 회수 뒤 해제" "no" "$([ -e "$d/.lock" ] && echo yes || echo no)"
  chk "$sh: 상태 파일에 토큰 없음" "0" "$(cat "$d"/order "$d"/blocked | grep -c 'fb-tok-')"
  unset -f fbsh
  rm -rf "$sb"
}

make_fixture(){
  local target="${1-}"
  [ -n "$target" ] || { echo "usage: $0 fixture <new-dir>" >&2; return 2; }
  [ "$#" -eq 1 ] || { echo "usage: $0 fixture <new-dir>" >&2; return 2; }
  if [ -e "$target" ] || [ -L "$target" ]; then
    echo "fixture target already exists: $target" >&2
    return 2
  fi
  ( umask 077
    mkdir -p "$target/home/.claude" "$target/bin" || exit 1
    printf '%s\n' \
      'CCT_TOKEN_MAIN=fixture-token-main' \
      '#cctlabel:CCT_TOKEN_MAIN=main' > "$target/home/.claude/tokens.env" || exit 1
    chmod 600 "$target/home/.claude/tokens.env" || exit 1
    cat > "$target/bin/claude" <<'SHIM'
#!/usr/bin/env bash
fixture_version=0
for fixture_arg in "$@"; do
  [ "$fixture_arg" != "--version" ] || fixture_version=1
done
if [ "$fixture_version" -eq 1 ]; then
  printf '%s\n' "Claude Code fixture 1.2.3"
  exit 0
fi
if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
  fixture_auth=set
else
  fixture_auth=unset
fi
echo "CLAUDE args=[$*] auth=[$fixture_auth]" >&2
exit 0
SHIM
    chmod 700 "$target/bin/claude" || exit 1
  ) || {
    rm -rf "$target"
    return 1
  }
}

# 뺀 이름: 안내 한 줄과 종료 코드 2 뿐이다. 네트워크, claude 실행, 파일 변경이 없다.
test_removed(){
  echo "== 뺀 명령 =="
  set +u
  local sb sh sticky row name to out before
  sb="$(mktemp -d)"; mkdir "$sb/bin"
  # 예약어가 되기 전에 등록한 같은 이름의 라벨이 있어도 라벨로 읽지 않는다
  write_account_fixture "$sb/tokens.env" 'CCT_TOKEN_MAIN=rm-tok-main' 'CCT_TOKEN_LIST=rm-tok-list' 'CCT_TOKEN_WHO=rm-tok-who' \
    'CCT_TOKEN_FP=rm-tok-fp' 'CCT_TOKEN_CHECK=rm-tok-check'
  printf 'main\n' > "$sb/active"; chmod 600 "$sb/active"
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
  mkdir -m 700 "$sb/tokens.env.fallback"
  printf '0123456789abcdef\t3\tmain\t3\t1\tuse\n' > "$sb/tokens.env.fallback/proxy"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  printf '#!/bin/sh\necho "${0##*/} $*" >> "%s"\n' "$sb.called" > "$sb/bin/curl"; cp "$sb/bin/curl" "$sb/bin/claude"; chmod 700 "$sb/bin/"*
  : > "$sb.called"
  tree(){ ( cd "$sb" && find . -exec ls -ld {} + && find . -type f -exec shasum {} + ) | sort; }
  before="$(tree)"
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || continue
    for sticky in 0 1; do
      for row in 'list|cct ls' 'who|cct usage --all' 'who main|cct usage --all' 'fp|cct usage --all' 'fp main|cct usage --all' \
        'check|cct usage <라벨>' 'check main|cct usage <라벨>' 'proxy use|cct use <라벨>' 'proxy use main|cct use <라벨>'; do
        name="${row%%|*}"; to="${row#*|}"
        # source 뒤의 호출만 센다. _cct_system 이 절대 경로로 부르는 curl 도 가짜로 돌린다.
        # shellcheck disable=SC2016  # 안쪽 셸이 푼다
        out="$(px_env "$sb" env CCT_STICKY="$sticky" CALLED="$sb.called" "$sh" -f -c '. "$1"; shift; : > "$CALLED"
          _cct_system(){ command "$@"; }; { cct "$@" 2>&1 >&3 | sed "s/^/err:/"; } 3>&1; cct "$@" >/dev/null 2>&1; echo "rc=$?"' \
          r "$REPO/cct.sh" ${name:+$(printf '%s' "$name")} 2>&1)"
        chk "[$sh, CCT_STICKY=$sticky] cct $name: stderr 안내 한 줄, rc=2" "err:cct ${name% main} 제거됨 (대신: $to)
rc=2" "$out"
        chk "[$sh, CCT_STICKY=$sticky] cct $name: curl 과 claude 0회" "" "$(cat "$sb.called")"
      done
    done
  done
  chk "뺀 명령: 지갑, 활성, 전역 상태 파일 그대로" "$before" "$(tree)"
  # 이름은 예약어로 남는다
  for name in list who fp check; do
    # shellcheck disable=SC2016  # 안쪽 셸이 푼다
    out="$(printf 'x\n' | px_env "$sb" bash --norc -c '. "$1"; cct add "$2"' r "$REPO/cct.sh" "$name" 2>&1)"
    chk "cct add $name 거부 rc=2" "2" "$?"
  done
  out="$(px_env "$sb" bash --norc -c ". '$REPO/cct.sh'; cct help")"
  for name in 'cct list' 'cct who' 'cct fp' 'cct check' 'proxy use' label-of svc-429; do
    chk_not_has "help 에 $name 없음" "$name" "$out"
  done
  unset -f tree
  rm -rf "$sb" "$sb.called"
}

# ── 로컬 프록시 (cct proxy, docs/proxy-plan.md) ────────────────────────
px_mk_claude(){ # $1 bin dir - 받은 인자와 프록시 관련 env 만 남긴다(토큰은 따로)
  mkdir -p "$1"
  cat > "$1/claude" <<'SHIM'
#!/bin/sh
: > "$FBC_LOG"
for a in "$@"; do printf 'ARG=%s\n' "$a" >> "$FBC_LOG"; done
{
  printf 'BASE=%s\n' "${ANTHROPIC_BASE_URL-<unset>}"
  printf 'MARK=%s\n' "${CCT_PROXY_URL-<unset>}"
  printf 'RUN=%s\n' "${CCT_RUN_ID-<unset>}"
} > "$FBC_LOG.env"
printf '%s\n' "${CLAUDE_CODE_OAUTH_TOKEN-}" > "$FBC_LOG.tok"
exit 0
SHIM
  chmod 700 "$1/claude"
}

px_env(){ # $1 sandbox, 나머지 명령
  local sb="$1"; shift
  env -i HOME="$sb" PATH="$sb/bin:/usr/bin:/bin" CCT_ENV_FILE="$sb/tokens.env" CCT_ACTIVE_FILE="$sb/active" \
    CCT_FALLBACK_SCRIPT="$REPO/cct-fallback.sh" CCT_PROXY_CONFIG="$sb/px.json" FBC_LOG="$sb/claude.log" \
    CCT_GJC_WARN=0 CCT_FIX_ONBOARDING=0 CCT_FALLBACK_HELPER_DELAY=0 CCT_FALLBACK_TEST_PATH_TOOLS=1 \
    CCT_FALLBACK_PROBE_SYNC=1 CCT_SESSIONS_FILE="$sb/s.jsonl" "$@"
}

px_state(){ cat "$1/tokens.env.fallback/proxy" 2>/dev/null; }
px_field(){ px_state "$1" | awk -F '\t' -v n="$2" '{ print $n }'; }

test_proxy(){
  echo "== 로컬 프록시 =="
  set +u
  local sb out rc v v2 ep tok n sh d t0
  sb="$(mktemp -d)"; fb_setup "$sb"; rm -rf "$sb/tokens.env.fallback"; d="$sb/tokens.env.fallback"
  px_mk_claude "$sb/bin"; fb_mk_curl "$sb/bin"
  pxc(){ px_env "$sb" bash --norc -c ". '$REPO/cct.sh'; $1" 2>&1; }

  echo "-- 1: 예약어, 상태 없음"
  out="$(pxc 'cct proxy')"; rc=$?
  chk "cct proxy (상태) rc=0" "0" "$rc"
  chk_has "설정 없음 표시" "없음" "$out"
  out="$(pxc 'printf "x\n" | cct add proxy')"; rc=$?
  chk "proxy 는 예약어(add 거부)" "2" "$rc"
  chk "상태 파일 안 만듦(조회만)" "no" "$([ -e "$d/proxy" ] && echo yes || echo no)"

  echo "-- 2: 마스터의 cct use - epoch, version, label_since"
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"   # 설정은 있고 프록시는 꺼져 있다
  out="$(pxc 'cct use beta')"; rc=$?
  chk "use beta rc=0" "0" "$rc"
  chk "전역 라벨 beta" "beta" "$(px_field "$sb" 3)"
  ep="$(px_field "$sb" 1)"; v="$(px_field "$sb" 2)"
  chk "epoch 16자 hex" "yes" "$(printf '%s' "$ep" | grep -Eq '^[0-9a-f]{16}$' && echo yes || echo no)"
  chk "label_since = version" "$v" "$(px_field "$sb" 4)"
  chk "사유 use" "use" "$(px_field "$sb" 6)"
  # 전환 이력: 바뀔 때만 한 줄. 누가(cli·session·dashboard·proxy) 왜 바꿨는지가 남고 토큰은 없다
  chk "이력 한 줄" "1" "$(wc -l < "$d/switches.jsonl" 2>/dev/null | tr -d ' ')"
  chk "이력 mode 600" "600" "$(wallet_mode "$d/switches.jsonl" 2>/dev/null)"
  chk_has "이력 내용" '"to":"beta","reason":"use","by":"cli","session":"","version":' "$(cat "$d/switches.jsonl" 2>/dev/null)"
  chk_not_has "이력에 토큰 없음" "sk-ant" "$(cat "$d/switches.jsonl" 2>/dev/null)"
  out="$(pxc 'cct use beta')"
  chk_has "같은 라벨이면 그대로" "이미" "$out"
  chk "같은 라벨이면 version 안 바뀜" "$v" "$(px_field "$sb" 2)"
  out="$(pxc 'set -u; cct use beta')"; rc=$?
  chk "set -u 셸 rc=0" "0" "$rc"
  chk_not_has "set -u 셸에서 unbound 없음" "unbound" "$out"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  out="$(pxc 'set -u; export CCT_PROXY_CONFIG="$HOME/none.json"; cct use alpha; cct use beta')"; rc=$?
  chk "set -u 셸, 프록시 설정 없음 rc=0" "0" "$rc"
  chk_not_has "설정 없는 set -u 셸에서 unbound 없음" "unbound" "$out"
  chk "프록시 설정 없음 → 전역 상태 그대로" "$v" "$(px_field "$sb" 2)"
  chk "같은 라벨이면 이력도 그대로" "1" "$(wc -l < "$d/switches.jsonl" 2>/dev/null | tr -d ' ')"
  pxc 'CLAUDE_CODE_SESSION_ID=0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab cct use alpha' >/dev/null
  chk_has "세션 안에서 바꾸면 그 세션" '"from":"beta","to":"alpha","reason":"use","by":"session","session":"0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab"' "$(tail -n1 "$d/switches.jsonl")"
  pxc 'CCT_SWITCH_BY=dashboard CLAUDE_CODE_SESSION_ID="x\",\"to\":\"evil" cct use beta' >/dev/null
  chk_has "대시보드가 바꾸면 dashboard" '"from":"alpha","to":"beta","reason":"use","by":"dashboard","session":""' "$(tail -n1 "$d/switches.jsonl")"
  pxc 'CLAUDE_CODE_SESSION_ID="x\",\"to\":\"evil" cct use alpha; cct use beta' >/dev/null
  chk_not_has "이상한 세션 값은 안 적음" "evil" "$(cat "$d/switches.jsonl")"
  chk "history 는 끝에서 N줄" "2" "$(pxc 'cct proxy history 2' | grep -c '"version"')"
  out="$(pxc 'cct proxy history 0')"; rc=$?
  chk "history 0 rc=2" "2" "$rc"
  awk 'BEGIN{for(i=0;i<1005;i++) print "{\"old\":" i "}"}' > "$d/switches.jsonl"
  pxc 'cct use alpha; cct use beta' >/dev/null
  chk "이력은 1000줄까지" "1000" "$(wc -l < "$d/switches.jsonl" | tr -d ' ')"
  if [ "$(id -u)" != 0 ]; then
    chmod 200 "$d/switches.jsonl"
    pxc 'cct use alpha; cct use beta' >/dev/null
    chmod 600 "$d/switches.jsonl"
    chk "이력을 못 읽으면 덮어쓰지 않음" "1000" "$(wc -l < "$d/switches.jsonl" | tr -d ' ')"
  fi
  rm -f "$d/switches.jsonl"; ln -s "$sb/elsewhere" "$d/switches.jsonl"
  pxc 'cct use alpha' >/dev/null
  chk "링크면 따라가 쓰지 않음" "no" "$([ -e "$sb/elsewhere" ] && echo yes || echo no)"
  chk "이력을 못 써도 전환은 됨" "alpha" "$(px_field "$sb" 3)"
  rm -f "$d/switches.jsonl"
  pxc 'cct use beta' >/dev/null
  chk "restart: 설치본이 없으면 rc=1" "1" "$(pxc 'cct proxy restart >/dev/null; echo $?' | tail -n1)"
  out="$(pxc 'cct use nosuch')"; rc=$?
  chk "토큰 없는 라벨 rc=1" "1" "$rc"
  out="$(pxc 'cct use BAD')"; rc=$?
  chk "형식 오류 rc=2" "2" "$rc"
  printf 'gamma\t%s\trate_limit\t1\tfp\tr1\n' "$(( $(date +%s) + 999 ))" > "$d/blocked"
  out="$(pxc 'cct use gamma')"; rc=$?
  chk "막힌 계정 rc=1" "1" "$rc"
  chk_has "막힘 안내" "막힘" "$out"
  rm -f "$d/blocked"

  echo "-- 3: version 을 올리는 길목 - 막힘·order·지갑"
  v="$(px_field "$sb" 2)"
  pxc 'cct fallback unblock alpha' >/dev/null  # 막힘 줄 없음 → 쓰기 없음
  chk "막힘 없을 때 unblock 은 version 그대로" "$v" "$(px_field "$sb" 2)"
  pxc 'cct fallback order beta alpha' >/dev/null
  v2="$(px_field "$sb" 2)"
  chk "order 저장 → version+1" "$((v + 1))" "$v2"
  chk "order 저장은 라벨 그대로" "beta" "$(px_field "$sb" 3)"
  pxc 'cct rename beta bravo' >/dev/null
  chk "전역 라벨 rename 을 따라감" "bravo" "$(px_field "$sb" 3)"
  chk "rename 사유 wallet" "wallet" "$(px_field "$sb" 6)"
  pxc 'cct rm bravo --force' >/dev/null
  chk "전역 라벨 rm → 다음 계정" "alpha" "$(px_field "$sb" 3)"
  v="$(px_field "$sb" 2)"
  pxc 'printf "fb-tok-delta\n" | cct add delta' >/dev/null
  chk "add → version+1(새 토큰 배포)" "$((v + 1))" "$(px_field "$sb" 2)"
  chk "epoch 는 그대로" "$ep" "$(px_field "$sb" 1)"

  echo "-- 4: proxy-snapshot (설치된 입구로)"
  out="$(px_env "$sb" "$REPO/cct-fallback.sh" proxy-snapshot)"; rc=$?
  chk "snapshot rc=0" "0" "$rc"
  chk_has "snapshot 라벨" '"label":"alpha"' "$out"
  chk_has "snapshot 토큰(파이프 전용)" '"delta":"fb-tok-delta"' "$out"
  chk_has "snapshot order 는 포함만(gamma 는 order 저장 때 빠짐)" '"order":["alpha","delta"]' "$out"
  chk_has "snapshot 토큰은 제외 라벨도(수동 전환용)" '"gamma":"fb-tok-gamma"' "$out"
  rm -f "$d/proxy"
  out="$(px_env "$sb" "$REPO/cct-fallback.sh" proxy-snapshot)"
  chk_has "상태 파일이 없으면 init 으로 만듦" '"reason":"init"' "$out"
  chk "새 epoch" "yes" "$([ "$(px_field "$sb" 1)" != "$ep" ] && echo yes || echo no)"

  echo "-- 5: proxy-429 네 갈래"
  pxc 'cct use alpha' >/dev/null
  fpa="$(pxc '_cct_fb_fp alpha')"
  v="$(px_field "$sb" 2)"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 alpha "$(date +%s)" 000000000000 "$v"
  chk "지문 불일치 → 무시(막힘 없음)" "" "$(cat "$d/blocked" 2>/dev/null)"
  chk "지문 불일치 → 전역 그대로" "alpha" "$(px_field "$sb" 3)"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 alpha "$(date +%s)" "$fpa" "$((v - 1))"
  chk "보고 version < label_since → 무시" "alpha" "$(px_field "$sb" 3)"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 alpha "$(date +%s)" "$fpa" "$v"; rc=$?
  chk "proxy-429 rc=0" "0" "$rc"
  chk "전환: alpha → 다음 계정" "delta" "$(px_field "$sb" 3)"
  chk "사유 rate_limit" "rate_limit" "$(px_field "$sb" 6)"
  chk "alpha 막힘 기록" "alpha" "$(awk -F '\t' 'NR==1{print $1}' "$d/blocked")"
  n="$(wc -l < "$d/blocked" | tr -d ' ')"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 alpha "$(date +%s)" "$fpa" "$(px_field "$sb" 2)"
  chk "중복 보고: 전역 아님 → 그대로" "delta" "$(px_field "$sb" 3)"
  chk "중복 보고: 막힘 줄 수 그대로" "$n" "$(wc -l < "$d/blocked" | tr -d ' ')"
  rm -f "$d/blocked"
  # 429 전환으로 온 라벨(delta)은 옛 version 보고도 받는다(한 요청 안 A→B 재시도의 B 429)
  fpd="$(pxc '_cct_fb_fp delta')"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 delta "$(date +%s)" "$fpd" "$(( $(px_field "$sb" 4) - 1 ))"
  chk "429 전환 라벨의 옛 version 보고 → 막힘" "delta" "$(awk -F '\t' 'NR==1{print $1}' "$d/blocked" 2>/dev/null)"
  rm -f "$d/blocked"
  pxc 'cct use delta' >/dev/null

  echo "-- 6: 런처 - 비상구와 프록시 분기"
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
  out="$(pxc '_cct_px_healthz(){ return 1; }; cct alpha --model m')"
  chk_has "healthz 실패 → 예전 방식 실행" "▶ alpha 실행" "$out"
  chk_has "비상구는 헬퍼 --settings" "ARG=--settings" "$(cat "$sb/claude.log")"
  chk "비상구는 BASE_URL 없음" "BASE=<unset>" "$(sed -n 1p "$sb/claude.log.env")"
  out="$(pxc '_cct_px_healthz(){ _cct_px_hlabel=gamma; return 0; }; cct alpha --model m')"
  chk_has "healthz 성공 → 프록시 경유" "▶ 프록시 경유 실행 (전역 계정: gamma)" "$out"
  chk_has "직접 준 라벨이 다르면 안내" "cct use alpha" "$out"
  chk "프록시 분기는 BASE_URL" "BASE=http://127.0.0.1:18781" "$(sed -n 1p "$sb/claude.log.env")"
  chk "프록시 분기는 표식" "MARK=http://127.0.0.1:18781" "$(sed -n 2p "$sb/claude.log.env")"
  chk "프록시 분기는 런 없음" "RUN=<unset>" "$(sed -n 3p "$sb/claude.log.env")"
  chk_not_has "프록시 분기는 헬퍼 --settings 없음" "ARG=--settings" "$(cat "$sb/claude.log")"
  chk "프록시 분기도 지갑 토큰을 넘김" "fb-tok-alpha" "$(cat "$sb/claude.log.tok")"
  out="$(pxc '_cct_px_healthz(){ _cct_px_hlabel=gamma; return 0; }; cct --resume abc')"
  chk_not_has "프록시 분기는 resume 복원 없음" "마지막 계정" "$out"
  # 셸에 남은 우리 URL(죽은 프록시)은 비상구에서 claude env 에서 뺀다
  out="$(pxc 'export ANTHROPIC_BASE_URL=http://127.0.0.1:18781 CCT_PROXY_URL=http://127.0.0.1:18781; _cct_px_healthz(){ return 1; }; CCT_STICKY=0 cct alpha')"
  chk "비상구는 남은 우리 URL 을 뺌" "BASE=<unset>" "$(sed -n 1p "$sb/claude.log.env")"
  out="$(pxc 'export ANTHROPIC_BASE_URL=http://user.example CCT_PROXY_URL=http://127.0.0.1:18781; _cct_px_healthz(){ return 1; }; CCT_STICKY=0 cct alpha')"
  chk "사용자가 넣은 다른 URL 은 그대로" "BASE=http://user.example" "$(sed -n 1p "$sb/claude.log.env")"
  # claude 세션의 Bash 안: 세션 훅이 붙인 부모 표시를 지키고, 직결로 갈 때는 함께 뺀다
  local from=http://127.0.0.1:18781/_cct/from/0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab
  out="$(pxc "export ANTHROPIC_BASE_URL=$from CCT_PROXY_URL=$from; _cct_px_healthz(){ return 0; }; CCT_STICKY=0 cct alpha")"
  chk "프록시 분기는 부모 표시를 지킴" "BASE=$from MARK=$from" "$(sed -n 1,2p "$sb/claude.log.env" | paste -sd' ' -)"
  out="$(pxc "export ANTHROPIC_BASE_URL=$from CCT_PROXY_URL=$from; _cct_px_healthz(){ return 1; }; CCT_STICKY=0 cct alpha")"
  chk "직결이면 부모 표시도 빠짐" "BASE=<unset> MARK=<unset>" "$(sed -n 1,2p "$sb/claude.log.env" | paste -sd' ' -)"
  out="$(pxc "export ANTHROPIC_BASE_URL=http://127.0.0.1:19999/_cct/from/x CCT_PROXY_URL=http://127.0.0.1:19999/_cct/from/x; _cct_px_healthz(){ return 0; }; CCT_STICKY=0 cct alpha")"
  chk "다른 포트의 옛 표시는 지금 프록시로" "BASE=http://127.0.0.1:18781" "$(sed -n 1p "$sb/claude.log.env")"

  echo "-- 7: 셸 export/unset 표식 규칙"
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || continue
    out="$(px_env "$sb" "$sh" -c ". '$REPO/cct.sh'; _cct_px_healthz(){ _cct_px_read; _cct_px_hepoch=\$_cct_px_epoch _cct_px_hver=\$_cct_px_ver; }; cct use alpha >/dev/null; echo \"A=\$ANTHROPIC_BASE_URL\"; _cct_px_healthz(){ return 1; }; cct refresh >/dev/null; echo \"B=\${ANTHROPIC_BASE_URL-unset}\"; export ANTHROPIC_BASE_URL=http://mine; cct off >/dev/null; echo \"C=\$ANTHROPIC_BASE_URL\"" 2>&1)"
    chk_has "[$sh] 살아 있으면 export" "A=http://127.0.0.1:18781" "$out"
    chk_has "[$sh] 죽으면 unset" "B=unset" "$out"
    chk_has "[$sh] cct off 는 사용자 URL 보존" "C=http://mine" "$out"
    out="$(px_env "$sb" "$sh" -c ". '$REPO/cct.sh'; export ANTHROPIC_BASE_URL=http://mine; _cct_px_healthz(){ _cct_px_read; _cct_px_hepoch=\$_cct_px_epoch _cct_px_hver=\$_cct_px_ver; }; cct use alpha >/dev/null; echo \"D=\$ANTHROPIC_BASE_URL M=\${CCT_PROXY_URL-unset}\"" 2>&1)"
    chk_has "[$sh] 사용자 URL 이 있으면 덮지 않음" "D=http://mine M=unset" "$out"
    out="$(px_env "$sb" "$sh" -c ". '$REPO/cct.sh'; export ANTHROPIC_BASE_URL=$from CCT_PROXY_URL=$from; _cct_px_healthz(){ return 0; }; cct use alpha >/dev/null; echo \"E=\$ANTHROPIC_BASE_URL\"" 2>&1)"
    chk_has "[$sh] 셸 env 도 부모 표시를 지킴" "E=$from" "$out"
  done
  CCT_PROXY_CONFIG="$sb/none.json"
  out="$(px_env "$sb" env CCT_PROXY_CONFIG="$sb/none.json" bash --norc -c ". '$REPO/cct.sh'; _cct_px_ready && echo READY || echo NOTREADY")"
  chk "설정 파일 없으면 꺼짐" "NOTREADY" "$out"
  out="$(px_env "$sb" env CCT_PROXY=0 bash --norc -c ". '$REPO/cct.sh'; _cct_px_healthz(){ return 0; }; _cct_px_ready && echo READY || echo NOTREADY")"
  chk "CCT_PROXY=0 이면 꺼짐" "NOTREADY" "$out"

  echo "-- 7b: 전환 하나 - cct use 가 전역 계정·sticky·헬퍼 런을 함께 (2026-12-11)"
  local lrid=4444444444444444 lst
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
  rm -f "$d/blocked"
  pxc 'cct use alpha' >/dev/null
  lst="$(LC_ALL=C TZ=UTC ps -o lstart= -p $$ | awk '{ $1 = $1; print }')"
  printf '%s\n' 'label=alpha' 'start_label=alpha' "pid=$$" "pid_start=$lst" 'created=1000' 'history=alpha@1000:start' > "$d/runs/$lrid"
  chmod 600 "$d/runs/$lrid"
  out="$(pxc '_cct_px_healthz(){ return 1; }; cct use delta')"; rc=$?
  chk "마스터 기기 use rc=0" "0" "$rc"
  chk "use → 전역 계정도 delta" "delta" "$(px_field "$sb" 3)"
  chk "use 사유 use" "use" "$(px_field "$sb" 6)"
  chk "use → sticky delta" "delta" "$(cat "$sb/active")"
  chk "use → 헬퍼 런도 delta 로 강제 전환 표시" "delta" "$(fb_get "$d/runs/$lrid" force)"
  chk_has "use 출력에 전역 계정" "전역 계정 → delta" "$out"
  chk_has "프록시가 꺼져 있으면 알림" "프록시 응답 없음" "$out"
  out="$(pxc 'set -e; export CCT_STICKY=0; _cct_px_healthz(){ return 1; }; cct use alpha; cct use delta; echo reached')"; rc=$?
  chk "set -e, CCT_STICKY=0 셸에서도 알리고 rc=0" "0" "$rc"
  chk_has "set -e: 프록시 꺼짐 알림" "프록시 응답 없음" "$out"
  chk_has "set -e: 다음 명령까지 감" "reached" "$out"
  # 전환 답은 프록시가 새 version 을 적용한 뒤에 나온다. 끝까지 안 되면 끝이 있는 기다림 뒤에 그 사실을 알린다.
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  local hz='_cct_px_healthz(){ echo x >> "$HOME/hz"; _cct_px_read; _cct_px_hepoch=$_cct_px_epoch; _cct_px_hlabel=$_cct_px_label; _cct_px_hver=$_cct_px_ver; _cct_px_hpend=0;'
  rm -f "$sb/hz"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  out="$(pxc "$hz"' [ "$(grep -c x "$HOME/hz")" -ge 4 ] || _cct_px_hver=$((_cct_px_ver - 1)); }; cct use alpha')"; rc=$?
  chk "적용 기다림 rc=0" "0" "$rc"
  chk "적용될 때까지 4번 봄" "4" "$(grep -c x "$sb/hz")"
  chk_not_has "적용되면 경고 없음" "⚠️" "$out"
  t0="$(date +%s)"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  out="$(pxc "$hz"' _cct_px_hver=$((_cct_px_ver - 1)); }; cct use delta')"; rc=$?
  chk "끝까지 적용 안 됨 rc=0(상태는 썼음)" "0" "$rc"
  chk_has "적용 안 됨을 알림" "프록시 적용 전" "$out"
  chk "기다림에 끝이 있음(10초 안)" "yes" "$([ $(( $(date +%s) - t0 )) -le 10 ] && echo yes || echo no)"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  out="$(pxc "$hz"' _cct_px_hpend=2; }; cct use alpha')"
  chk_has "연결된 다른 기기가 남으면 알림" "다른 기기 2대" "$out"
  # shellcheck disable=SC2016  # 안쪽 셸이 푼다
  out="$(pxc "$hz"' _cct_px_hver=$((_cct_px_ver + 1)); _cct_px_hlabel=gamma; }; cct use delta')"
  chk_has "그 사이 다른 전환이 이기면 알림" "이후 다른 전환 반영, 전역 계정 'gamma'" "$out"
  v="$(px_field "$sb" 2)"
  printf 'gamma\t%s\trate_limit\t1\tfp\tr1\n' "$(( $(date +%s) + 999 ))" > "$d/blocked"
  out="$(pxc 'cct use gamma')"; rc=$?
  chk "막힌 계정 use rc=1" "1" "$rc"
  chk_has "막힌 계정 안내" "막힘" "$out"
  chk "막힌 계정 use → 전역 그대로" "delta" "$(px_field "$sb" 3)"
  chk "막힌 계정 use → sticky 그대로" "delta" "$(cat "$sb/active")"
  chk "막힌 계정 use → version 그대로" "$v" "$(px_field "$sb" 2)"
  rm -f "$d/blocked"
  out="$(pxc 'cct use alpha')"; rc=$?
  chk "use rc=0" "0" "$rc"
  chk "use → sticky 도 alpha" "alpha" "$(cat "$sb/active")"
  # CCT_STICKY=0: 마스터는 전역 계정만, 마스터가 아니면 까닭을 알리고 거부
  local cfg
  for sh in bash zsh; do
    command -v "$sh" >/dev/null 2>&1 || continue
    printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
    # shellcheck disable=SC2016  # 안쪽 셸이 푼다
    px_env "$sb" "$sh" -f -c '. "$1"; cct use alpha' u "$REPO/cct.sh" >/dev/null 2>&1
    # shellcheck disable=SC2016  # 안쪽 셸이 푼다
    out="$(px_env "$sb" env CCT_STICKY=0 "$sh" -f -c '. "$1"; cct use delta; echo "rc=$? tok=${CLAUDE_CODE_OAUTH_TOKEN-unset}"' u "$REPO/cct.sh" 2>&1)"
    chk_has "[$sh] CCT_STICKY=0 마스터 use rc=0, 셸 토큰 안 바꿈" "rc=0 tok=unset" "$out"
    chk "[$sh] CCT_STICKY=0 마스터 use → 전역 delta" "delta" "$(px_field "$sb" 3)"
    chk "[$sh] CCT_STICKY=0 마스터 use → sticky 그대로" "alpha" "$(cat "$sb/active")"
    chk_not_has "[$sh] CCT_STICKY=0 마스터 use 는 활성 전환이라 하지 않음" "✓ 활성" "$out"
    v="$(px_state "$sb")"
    for cfg in '{"port": 18781, "master": "http://m.example:8782", "device": "pc-one"}' ''; do
      if [ -n "$cfg" ]; then printf '%s\n' "$cfg" > "$sb/px.json"; n="원격"; else rm -f "$sb/px.json"; n="설정 없음"; fi
      # shellcheck disable=SC2016  # 안쪽 셸이 푼다
      out="$(px_env "$sb" env CCT_STICKY=0 "$sh" -f -c '. "$1"; cct use beta 2>&1 >/dev/null; echo "rc=$?"' u "$REPO/cct.sh")"
      chk "[$sh] CCT_STICKY=0 비마스터($n) use 는 까닭 한 줄과 rc=1" \
        "❌ cct use 효과 없음 (CCT_STICKY=0이라 활성 계정을 저장하지 않고, 프록시 마스터가 아니라 바꿀 전역 계정도 없음)
rc=1" "$out"
      chk "[$sh] CCT_STICKY=0 비마스터($n) use → 전역 그대로" "$v" "$(px_state "$sb")"
      chk "[$sh] CCT_STICKY=0 비마스터($n) use → sticky 그대로" "alpha" "$(cat "$sb/active")"
    done
  done
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
  # 수동 전환 뒤 늦게 온 옛 계정 429: 그 계정만 막고 전역은 그대로 (폴백이 수동 선택을 덮지 않음)
  pxc 'cct use alpha' >/dev/null
  fpd2="$(pxc '_cct_fb_fp delta')"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 delta "$(date +%s)" "$fpd2" "$(( $(px_field "$sb" 2) - 1 ))"
  chk "수동 전환 뒤 옛 계정 429 → 전역 그대로" "alpha" "$(px_field "$sb" 3)"
  chk "옛 계정은 막힘으로 기록" "delta" "$(awk -F '\t' 'NR==1{print $1}' "$d/blocked" 2>/dev/null)"
  fpa="$(pxc '_cct_fb_fp alpha')"
  px_env "$sb" "$REPO/cct-fallback.sh" proxy-429 alpha "$(date +%s)" "$fpa" "$(( $(px_field "$sb" 4) - 1 ))"
  chk "수동으로 고른 계정의 옛 version 429 → 무시" "alpha" "$(px_field "$sb" 3)"
  rm -f "$d/blocked"
  # 원격 기기 설정(마스터 아님)이면 전역 상태 파일은 건드리지 않는다
  v="$(px_field "$sb" 2)"
  printf '{"port": 18781, "master": "http://m.example:8782", "device": "pc-one"}\n' > "$sb/px.json"
  out="$(pxc 'cct use delta')"; rc=$?
  chk "원격 설정 use rc=0" "0" "$rc"
  chk "원격 설정 use → 전역 그대로" "alpha" "$(px_field "$sb" 3)"
  chk "원격 설정 use → version 그대로" "$v" "$(px_field "$sb" 2)"
  chk "원격 설정 use → sticky delta" "delta" "$(cat "$sb/active")"
  printf '{"port": 18781, "device": "master"}\n' > "$sb/px.json"
  pxc 'cct use delta' >/dev/null
  chk "master 키 없는 설정은 마스터(cct-proxy.py 기본값, 값의 master 글자는 무관)" "delta" "$(px_field "$sb" 3)"
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px-real.json"; rm -f "$sb/px.json"; ln -s "$sb/px-real.json" "$sb/px.json"
  pxc 'cct use alpha' >/dev/null
  chk "심링크 설정도 마스터로 읽음" "alpha" "$(px_field "$sb" 3)"
  pxc 'cct use delta' >/dev/null
  rm -f "$sb/px.json" "$sb/px-real.json"
  rm -f "$sb/px.json"
  out="$(pxc 'cct use gamma')"; rc=$?
  chk "설정 없음 use rc=0" "0" "$rc"
  chk "설정 없음 use → 전역 그대로" "delta" "$(px_field "$sb" 3)"
  chk_not_has "설정 없음 use 는 전역 안내 없음" "전역 계정" "$out"
  printf '{"port": 18781, "master": "local"}\n' > "$sb/px.json"
  rm -f "$d/runs/$lrid"

  echo "-- 8: healthz 계약 (루프백 가짜 서버)"
  if command -v python3 >/dev/null 2>&1; then
    local port pid
    for case in '200|{"ok": true, "label": "beta"}|0' '200|{"ok": false}|1' '500|{"ok": true}|1' '200|nonsense "ok": true|1'; do
      port="$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')"
      rm -f "$sb/hz.ready"
      python3 - "$port" "${case%%|*}" "$(printf '%s' "$case" | cut -d'|' -f2)" "$sb/hz.ready" <<'PY' &
import http.server, socketserver, sys
port, code, body, ready = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3].encode(), sys.argv[4]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
class S(http.server.HTTPServer):
    def server_bind(self):                      # 역방향 DNS(getfqdn) 없이 - 느린 DNS 러너에서 listen 이 늦어진다
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", port
srv = S(("127.0.0.1", port), H)
open(ready, "w").close()
srv.handle_request()
PY
      pid=$!
      n=0; while [ ! -e "$sb/hz.ready" ] && [ "$n" -lt 100 ]; do sleep 0.1; n=$((n + 1)); done
      printf '{"port": %s}\n' "$port" > "$sb/px.json"
      out="$(env -i HOME="$sb" PATH=/usr/bin:/bin CCT_PROXY_CONFIG="$sb/px.json" CCT_ENV_FILE="$sb/tokens.env" bash --norc -c ". '$REPO/cct.sh'; _cct_px_healthz; echo \"rc=\$? l=\$_cct_px_hlabel\"")"
      chk "healthz [$case]" "rc=${case##*|}" "${out%% *}"
      kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null
    done
  fi
  printf '{"port": 18781}\n' > "$sb/px.json"

  echo "-- 9: pair / unpair / devices"
  out="$(pxc "cct proxy pair pc-1 --master http://mac:8782 --out '$sb/pc1.json'")"; rc=$?
  chk "pair rc=0" "0" "$rc"
  chk "원격 설정 mode 600" "600" "$(wallet_mode "$sb/pc1.json")"
  key="$(sed -n 's/.*"device_key": "\([0-9a-f]*\)".*/\1/p' "$sb/pc1.json")"
  chk "기기 키 64 hex" "64" "${#key}"
  chk_not_has "pair 출력에 키 없음" "$key" "$out"
  chk_has "client_key 형식" '"client_key": "sk-ant-oat01-cctproxy-' "$(cat "$sb/pc1.json")"
  chk_not_has "기기 목록에 키 원문 없음" "$key" "$(cat "$d/proxy-devices")"
  out="$(pxc "cct proxy pair pc-1 --master http://mac:8782 --out '$sb/pc1.json'")"; rc=$?
  chk "이미 있는 --out 거부" "1" "$rc"
  chk_has "pair 중복 기기는 교체(한 줄)" "1" "$(grep -c '^pc-1	' "$d/proxy-devices")"
  out="$(pxc "cct proxy pair 'Bad Name' --master http://mac:8782 --out '$sb/x.json'")"; rc=$?
  chk "기기 이름 형식 오류 rc=2" "2" "$rc"
  chk "devices --json" '[{"device":"pc-1","created":' "$(pxc 'cct proxy devices --json' | cut -c1-28)"
  pxc 'cct proxy unpair pc-1' >/dev/null
  chk "unpair 뒤 목록 비움" "[]" "$(pxc 'cct proxy devices --json')"
  out="$(pxc 'cct proxy unpair pc-1')"; rc=$?
  chk "없는 기기 unpair rc=1" "1" "$rc"

  echo "-- 10: install / uninstall (가짜 launchctl·systemctl)"
  rm -f "$sb/px.json"
  mkdir -p "$sb/.claude"; printf '# proxy\n' > "$sb/.claude/cct-proxy.py"
  printf '#!/bin/sh\necho "$@" >> "%s/svc.log"\n' "$sb" > "$sb/bin/fakesvc"; chmod 700 "$sb/bin/fakesvc"
  out="$(px_env "$sb" env CCT_PROXY_UV=/usr/bin/true CCT_PROXY_LAUNCHCTL="$sb/bin/fakesvc" CCT_PROXY_SYSTEMCTL="$sb/bin/fakesvc" \
    CCT_PROXY_PLIST="$sb/la/com.cct.proxy.plist" CCT_PROXY_UNIT="$sb/su/cct-proxy.service" \
    bash --norc -c ". '$REPO/cct.sh'; cct proxy install" 2>&1)"; rc=$?
  chk "install rc=0" "0" "$rc"
  chk "마스터 설정 생성" "yes" "$(grep -q '"master": "local"' "$sb/px.json" && echo yes || echo no)"
  chk "설정 mode 600" "600" "$(wallet_mode "$sb/px.json")"
  chk_has "설정에 지갑 절대 경로" "\"wallet\": \"$sb/tokens.env\"" "$(cat "$sb/px.json")"
  case "$(uname -s)" in
    Darwin) chk_has "plist 에 uv 절대 경로·KeepAlive" "<string>/usr/bin/true</string>" "$(cat "$sb/la/com.cct.proxy.plist")"
            chk_has "launchctl bootstrap 호출" "bootstrap" "$(cat "$sb/svc.log")" ;;
    Linux)  chk_has "unit ExecStart" "ExecStart=/usr/bin/true run --script $sb/.claude/cct-proxy.py serve" "$(cat "$sb/su/cct-proxy.service")"
            chk_has "systemctl enable" "enable --now" "$(cat "$sb/svc.log")" ;;
  esac
  # 설정이 이미 있으면 wallet 만 이번 셸의 지갑으로 맞춘다(다른 키는 그대로)
  sed -i.orig 's#"wallet": "[^"]*"#"wallet": "/elsewhere/tokens.env"#' "$sb/px.json"; rm -f "$sb/px.json.orig"
  out="$(px_env "$sb" env CCT_PROXY_UV=/usr/bin/true CCT_PROXY_LAUNCHCTL="$sb/bin/fakesvc" CCT_PROXY_SYSTEMCTL="$sb/bin/fakesvc" \
    CCT_PROXY_PLIST="$sb/la/com.cct.proxy.plist" CCT_PROXY_UNIT="$sb/su/cct-proxy.service" \
    bash --norc -c ". '$REPO/cct.sh'; cct proxy install" 2>&1)"; rc=$?
  chk "재설치 rc=0" "0" "$rc"
  chk_has "기존 설정 wallet 을 이번 지갑으로" "\"wallet\": \"$sb/tokens.env\"" "$(cat "$sb/px.json")"
  chk_has "기존 설정의 다른 키 유지" '"master": "local"' "$(cat "$sb/px.json")"
  chk "갱신 뒤 설정 mode 600" "600" "$(wallet_mode "$sb/px.json")"
  out="$(px_env "$sb" env CCT_PROXY_UV=relative bash --norc -c ". '$REPO/cct.sh'; cct proxy install" 2>&1)"; rc=$?
  chk "uv 절대 경로가 아니면 rc=1" "1" "$rc"
  out="$(px_env "$sb" env CCT_PROXY_LAUNCHCTL="$sb/bin/fakesvc" CCT_PROXY_SYSTEMCTL="$sb/bin/fakesvc" \
    CCT_PROXY_PLIST="$sb/la/com.cct.proxy.plist" CCT_PROXY_UNIT="$sb/su/cct-proxy.service" \
    bash --norc -c ". '$REPO/cct.sh'; cct proxy uninstall" 2>&1)"; rc=$?
  chk "uninstall rc=0" "0" "$rc"
  chk "uninstall 은 설정을 .bak 으로" "yes" "$([ -f "$sb/px.json.bak" ] && [ ! -e "$sb/px.json" ] && echo yes || echo no)"
  chk "uninstall 은 plist·unit 삭제" "no" "$([ -e "$sb/la/com.cct.proxy.plist" ] || [ -e "$sb/su/cct-proxy.service" ] && echo yes || echo no)"

  echo "-- 11: 토큰 누출 0건(스냅샷 stdout 제외)"
  n=0
  for tok in fb-tok-alpha fb-tok-gamma fb-tok-delta; do
    n=$((n + $(cat "$d/proxy" "$d/proxy-devices" "$d/blocked" "$sb/claude.log" "$sb/claude.log.env" "$sb/px.json.bak" 2>/dev/null | grep -c -- "$tok")))
  done
  chk "상태·기기 목록·인자·설정에 토큰 0건" "0" "$n"
  unset -f pxc
  rm -rf "$sb"
}

# 부른 세션만 적고 도구를 그대로 부르는 껍데기(cct-call.sh). 바로 부른 것과 나란히 돌려 견준다.
test_call(){
  echo "== call =="
  local sb call log sid out pid rc how
  sb="$(mktemp -d)"; call="$REPO/cct-call.sh"; log="$sb/state/cct/calls.jsonl"
  sid="0b1c2d3e-aaaa-4bbb-8ccc-1234567890ab"
  mkdir -p "$sb/bin"
  cat > "$sb/bin/codex" <<'SH'
#!/bin/bash
# 받은 것을 그대로 내보이는 가짜 도구
case "$1" in
  wait) trap 'echo caught; exit 7' TERM; echo "pid $$"; while :; do sleep 0.1; done ;;
  die) kill -TERM $$ ;;
esac
printf 'arg:%s\n' "$@"
echo "umask:$(umask) cwd:$PWD log:${log-unset} sid:${sid-unset} at:${at-unset}"
echo "fd3:$(cat <&3 2>/dev/null)"
cat
echo "to stderr" >&2
exit 42
SH
  chmod +x "$sb/bin/codex"
  cx(){ # cx <바로|껍데기> <인자...>
    how="$1"; shift
    if [ "$how" = 껍데기 ]; then set -- "$call" codex "$@"; else set -- codex "$@"; fi
    PATH="$sb/bin:$PATH" CCT_CALL_LOG="${CALL_LOG:-$log}" CLAUDE_CODE_SESSION_ID="${CALL_SID-$sid}" "$@"
  }
  for how in 바로 껍데기; do
    # shellcheck disable=SC2016  # 풀리지 않은 글자 그대로 넘어가는지 본다
    printf 'one\ntwo no newline' | cx "$how" exec "a b" '' '*' '$HOME' "secret prompt" 3< <(printf three) > "$sb/$how.out" 2> "$sb/$how.err"
    echo "rc $?" >> "$sb/$how.out"
  done
  chk "껍데기: 인자, 표준 입력, 출력, umask, 변수, 종료 코드가 바로 부른 것과 같음" "" "$(diff "$sb/바로.out" "$sb/껍데기.out" 2>&1)"
  chk "껍데기: 종료 코드 42 와 표준 입력을 실제로 견줬음" "1" "$(grep -c '^two no newlinerc 42$' "$sb/껍데기.out")"
  chk "껍데기: 표준 오류가 같음" "to stderr" "$(cat "$sb/껍데기.err")"
  chk "껍데기: 한 줄에 네 칸만" "1 1" "$(grep -cxE '\{"at":[0-9]{10},"session":"'"$sid"'","pid":[0-9]+,"tool":"codex"\}' "$log") $(wc -l < "$log" | tr -d ' ')"
  chk "껍데기: 기록에 인자와 폴더 0건" "0" "$(grep -c -e secret -e "$sb" "$log" || true)"
  chk "껍데기: 기록 파일 mode 600" "600" "$(wallet_mode "$log")"
  chk "껍데기: 기록 폴더 mode 700" "700" "$(wallet_mode "$sb/state/cct")"
  chmod 644 "$log"; cx 껍데기 exec </dev/null >/dev/null 2>&1
  chk "껍데기: 느슨한 권한을 600 으로 되돌림" "600" "$(wallet_mode "$log")"

  printf '{"at":12' > "$log"; cx 껍데기 exec </dev/null >/dev/null 2>&1
  chk "껍데기: 끊긴 줄 뒤에는 새 줄에 적는다" "yes" "$(tail -1 "$log" | grep -q '^{"at":.*}$' && [ "$(wc -l < "$log" | tr -d ' ')" = 2 ] && echo yes || echo no)"

  printf '\000' > "$log"; cx 껍데기 exec </dev/null >/dev/null 2>&1
  chk "껍데기: NUL 로 끝난 줄 뒤에도 새 줄에 적는다" "2" "$(wc -l < "$log" | tr -d ' ')"

  # 신호: 적힌 번호가 도구 자신의 번호이고, 그 번호로 보낸 신호를 도구가 받는다
  cx 껍데기 wait > "$sb/wait.out" 2>&1 & pid=$!
  for _ in $(seq 100); do grep -q '^pid' "$sb/wait.out" 2>/dev/null && break; sleep 0.05; done
  chk "껍데기: 적힌 번호 = 도구의 번호" "$(sed -n 's/^pid //p' "$sb/wait.out")" "$(tail -1 "$log" | sed 's/.*"pid":\([0-9]*\).*/\1/')"
  kill -TERM "$(sed -n 's/^pid //p' "$sb/wait.out")"; rc=0; wait "$pid" || rc=$?
  chk "껍데기: 신호를 도구가 받고 그 종료 코드가 나옴" "caught 7" "$(tail -1 "$sb/wait.out") $rc"
  rc=0; ( cx 껍데기 die ) >/dev/null 2>&1 || rc=$?
  chk "껍데기: 신호로 죽은 도구의 종료 코드" "143" "$rc"

  # 기록할 수 없어도 명령은 그대로 돈다
  : > "$sb/plain"; mkdir "$sb/dir"; mkfifo "$sb/pipe"; ln -s "$sb/elsewhere" "$sb/link"
  mkdir "$sb/locked"; chmod 500 "$sb/locked"
  for how in plain/x/calls.jsonl dir pipe link locked/calls.jsonl; do
    out="$(CALL_LOG="$sb/$how" cx 껍데기 exec hi </dev/null 2>/dev/null)"; rc=$?
    chk "껍데기: 기록 자리가 $how 여도 돈다" "42 arg:hi" "$rc $(printf '%s\n' "$out" | sed -n 2p)"
  done
  chk "껍데기: 링크를 따라 쓰지 않음" "no" "$([ -e "$sb/elsewhere" ] && echo yes || echo no)"
  chmod 700 "$sb/locked"
  out="$(env -i PATH="$sb/bin:/usr/bin:/bin" /bin/sh "$call" codex exec hi </dev/null 2>&1)"; rc=$?
  chk "껍데기: HOME 이 없어도 돈다" "42" "$rc"
  CALL_SID='x","tool":"evil' cx 껍데기 exec </dev/null >/dev/null 2>&1
  chk "껍데기: 이상한 세션 번호는 비운다" "1" "$(tail -1 "$log" | grep -c '"session":"","pid"')"
  rc=0; CCT_CALL_LOG="$log" "$call" no-such-tool-here >/dev/null 2>&1 || rc=$?
  chk "껍데기: 없는 도구는 127" "127" "$rc"
  rc=0; "$call" >/dev/null 2>&1 || rc=$?
  chk "껍데기: 인자가 없으면 64" "64" "$rc"
  unset -f cx
  rm -rf "$sb"
}

case "${1:-all}" in
  call)    test_call ;;
  install) test_install ;;
  cct)     test_cct ;;
  extra)   test_extra ;;
  sticky)  test_sticky ;;
  onboarding) test_onboarding ;;
  usage)   test_usage ;;
  wallet)  test_wallet ;;
  accounts) test_accounts ;;
  races) test_lock_active_races ;;
  diagnostics)
    case "${CCT_TEST_CASE:-}" in
      ""|diagnostic-failures) test_diagnostics ;;
      *) echo "unknown diagnostics case: ${CCT_TEST_CASE}" >&2; exit 2 ;;
    esac
    ;;
  runtime) test_runtime_regressions ;;
  final4) test_final4_runtime_security ;;
  label)  test_label_env ;;
  label_of) test_label_of ;;
  svc)    test_svc ;;
  svcfb)  test_svcfb ;;
  hook)   test_session_hook ;;
  install-hook) test_install_hook ;;
  fallback) test_fallback ;;
  proxy)   test_proxy ;;
  removed) test_removed ;;
  fixture) shift; make_fixture "$@"; exit $? ;;
  all)     test_install; test_cct; test_extra; test_sticky; test_onboarding; test_usage; test_wallet; test_accounts; test_lock_active_races; test_diagnostics; test_runtime_regressions; test_final4_runtime_security; test_label_env; test_label_of; test_svc; test_svcfb; test_session_hook; test_install_hook; test_fallback; test_proxy; test_removed; test_call ;;
  *) echo "usage: $0 [call|install|cct|extra|sticky|onboarding|usage|wallet|accounts|races|diagnostics|runtime|final4|label|label_of|svc|svcfb|hook|install-hook|fallback|proxy|removed|fixture|all]"; exit 2 ;;
esac

echo
echo "TOTAL pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ]
