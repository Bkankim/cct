#!/bin/sh
# cct 활성 프로필의 setup-token 을 stdout 으로 출력한다.
# 용도: 명령값 시크릿을 지원하는 외부 도구가 cct 활성 계정을 실시간으로 따라가는 브릿지.
#       예) aside models.json:  "apiKey": "!<홈경로>/.claude/cct-token.sh"
# 활성 프로필이 없거나 토큰이 없으면 아무것도 출력하지 않고 비제로 종료.
# 장부: 토큰을 내줄 때마다 지갑 옆 cct-token-log.jsonl(CCT_TOKEN_LOG 로 바꿈, mode 600)에
#       {"ts":<epoch>,"label":"...","from":"local|ssh:<IP>","caller":"<부모 프로세스 이름>"} 한 줄을 남긴다.
#       토큰 값은 적지 않는다. 대시보드가 이 장부로 "어느 기기의 무엇이 이 계정을 썼나"를 추정한다.
#       CCT_TOKEN_LOG=off 면 남기지 않는다. 기록 실패는 토큰 출력에 영향을 주지 않는다.
set -u

# LC_ALL=C 고정: 라벨 검증(case)·대소문자 변환(tr)·필드 추출(awk)이 로케일
# 콜레이션에 흔들리지 않도록 본체(cct.sh)와 동일한 기준을 강제한다.
# (예: en_US.UTF-8 에서는 a-z 범위에 대문자가 섞여 잘못된 라벨이 통과한다.)
LC_ALL=C
export LC_ALL

ENV_FILE="${CCT_ENV_FILE:-$HOME/.claude/tokens.env}"
# 활성 파일 경로는 본체 _cct_active_file 와 동일하게 계산한다:
# CCT_ACTIVE_FILE 가 지정되면 그대로, 아니면 지갑(ENV_FILE) 부모 디렉터리의 형제 cct-active.
if [ -n "${CCT_ACTIVE_FILE:-}" ]; then
  ACTIVE_FILE="$CCT_ACTIVE_FILE"
else
  case "$ENV_FILE" in
    */*) _parent="${ENV_FILE%/*}"; [ -n "$_parent" ] || _parent="/" ;;
    *)   _parent="." ;;
  esac
  if [ "$_parent" = "/" ]; then ACTIVE_FILE="/cct-active"
  else ACTIVE_FILE="$_parent/cct-active"; fi
fi

[ -f "$ACTIVE_FILE" ] || exit 1
[ -f "$ENV_FILE" ] || exit 1

label="$(head -n1 "$ACTIVE_FILE" 2>/dev/null)"
label="${label%%[[:space:]]*}"
[ -n "$label" ] || exit 1
case "$label" in
  *[!a-z0-9_]*) exit 1 ;;
esac

key="CCT_TOKEN_$(printf '%s' "$label" | tr '[:lower:]' '[:upper:]')"
tok="$(awk -v k="$key" '
  BEGIN { p = k "=" }
  index($0, p) == 1 {
    v = substr($0, length(p) + 1)
    gsub(/\r/, "", v); gsub(/"/, "", v); gsub(/\047/, "", v)
    print v
    exit
  }
' "$ENV_FILE" 2>/dev/null)"

[ -n "$tok" ] || exit 1

# 장부 한 줄. stdout 은 토큰 전용이라 이 블록의 출력은 전부 버린다.
_cct_ledger() {
  log="${CCT_TOKEN_LOG:-}"
  [ "$log" = off ] && return 0
  if [ -z "$log" ]; then
    case "$ENV_FILE" in */*) log="${ENV_FILE%/*}/cct-token-log.jsonl" ;; *) log="cct-token-log.jsonl" ;; esac
  fi
  from=local
  if [ -n "${SSH_CONNECTION:-}" ]; then
    ip="${SSH_CONNECTION%% *}"
    case "$ip" in ""|*[!0-9A-Fa-f:.]*) from=ssh ;; *) from="ssh:$ip" ;; esac
  fi
  caller="$(ps -o comm= -p "$PPID" 2>/dev/null)"
  caller="${caller##*/}"
  caller="$(printf '%s' "$caller" | tr -cd 'A-Za-z0-9 ._-' | cut -c1-40)"
  # 5MB 를 넘으면 한 세대만 남기고 돌린다(요청마다 불리면 하루 수천 줄이 될 수 있다).
  # 데몬과 Orca 세션은 켤 때의 SSH_CONNECTION 을 계속 물려받는다 - 지금 SSH 로 부른 것이 아니다
  case "$caller" in *Daemon*|*daemon*|launchd) from=local ;; esac
  [ -z "${ORCA_AGENT_SESSION_ID:-}" ] || from=local
  if [ -f "$log" ] && [ "$(wc -c < "$log")" -gt 5242880 ]; then mv -f "$log" "$log.1"; fi
  # 이미 있는 장부는 umask 가 권한을 바꾸지 않는다 - 600 으로 맞추지 못하면 기록하지 않는다(토큰 출력은 그대로)
  if [ -e "$log" ]; then chmod 600 "$log" || return 0; fi
  ( umask 077
    printf '{"ts":%s,"label":"%s","from":"%s","caller":"%s"}\n' \
      "$(date +%s)" "$label" "$from" "$caller" >> "$log" )
}
_cct_ledger >/dev/null 2>&1 || :

printf '%s' "$tok"
