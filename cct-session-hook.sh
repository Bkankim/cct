#!/usr/bin/env bash
# cct SessionStart 훅 - claude 세션이 열릴 때 어느 cct 라벨로 열렸는지 한 줄 남긴다.
#   stdin : Claude Code SessionStart 훅 입력 JSON (session_id, source, ...)
#   env   : CCT_LABEL (cct 가 claude 를 띄울 때 넘긴 라벨)
#           CCT_RUN_ID (폴백 런) 가 있으면 cct-fallback.sh session 으로 런의 지금 계정을 받아 기록하고
#           런 파일의 session_id·pid 를 채운다(이 훅의 부모 = claude). 자식 claude -p 처럼 pid 가 다르면
#           런 파일을 건드리지 않고 CCT_LABEL 로 기록한다.
#   출력  : ${CCT_SESSIONS_FILE:-~/.claude/cct-sessions.jsonl} 에
#           {"ts":<epoch>,"session_id":"...","label":"...","source":"...","cwd":"...","origin":"..."} 추가 (mode 600)
#           origin: SSH 로 붙은 세션이면 ssh:<접속한 쪽 IP>(SSH_CONNECTION 첫 칸), 아니면 local.
#           Orca 가 띄운 세션(ORCA_AGENT_SESSION_ID)은 local - SSH 셸에서 켠 Orca 데몬의 SSH_CONNECTION 을 물려받을 뿐이다
# 대시보드가 이 기록으로 대화 기록(jsonl)의 메시지를 계정별로 나눈다.
# 로컬 프록시를 쓰는 세션이면 그 세션의 Bash 가 띄우는 claude 가 부모 세션을 알리게 한다(아래 "부모 표시").
# stdout 은 claude 컨텍스트로 들어가므로 아무것도 출력하지 않고, 실패해도 세션을 막지 않게 항상 0.

input="$(cat)"
file="${CCT_SESSIONS_FILE:-$HOME/.claude/cct-sessions.jsonl}"

field() {  # 평탄한 "key":"value" 문자열 필드만 추출 (jq 의존 없음)
  printf '%s' "$input" | sed -n 's/.*"'"$1"'"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1
}

sid="$(field session_id)"
src="$(field source)"
cwd="$(field cwd)"
# cwd 는 경로라 문자 집합을 좁힐 수 없다. JSON 이스케이프(\)가 섞였으면 되살릴 수 없으니 비운다.
case "$cwd" in *\\*) cwd="" ;; esac

label="${CCT_LABEL:-}"
# 폴백 런: 런의 지금 계정(폴백 뒤 compact·resume 이 시작 계정을 다시 적지 않게).
if [ -n "${CCT_RUN_ID:-}" ]; then
  case "$0" in */*) hook_dir="${0%/*}" ;; *) hook_dir="." ;; esac
  fbs="${CCT_FALLBACK_SCRIPT:-$hook_dir/cct-fallback.sh}"
  if [ -f "$fbs" ] && [ -x "$fbs" ]; then
    run_label="$("$fbs" session "$PPID" "$sid" "$src" "$cwd" 2>/dev/null </dev/null)"
    case "$run_label" in ""|*[!a-z0-9_]*) ;; *) label="$run_label" ;; esac
  fi
fi

# 부모 표시: 이 세션의 Bash 에서 띄운 claude -p 는 대화 기록을 안 남기기도 한다(--no-session-persistence).
# 프록시 기록만으로 부른 세션까지 잇도록 Bash 환경의 base URL 에 세션 ID 를 붙인다. 프록시가 떼고 넘기므로
# Anthropic 으로는 나가지 않는다. 헤더(ANTHROPIC_CUSTOM_HEADERS)를 쓰지 않는 이유: base URL 을 직결로 바꾸면
# 표시도 함께 사라져 새지 않고, 사용자가 넣은 헤더를 건드리지 않는다.
# cct 가 넣은 로컬 프록시 URL(CCT_PROXY_URL 표식과 같은 값)이고, 도는 프록시가 이 경로를 알 때만 한다.
case "$sid" in
  *-*-*-*-*)
    base="${CCT_PROXY_URL:-}"; base="${base%%/_cct/from/*}"
    case "$base" in http://127.0.0.1:*[!0-9]*) base="" ;; http://127.0.0.1:?*) ;; *) base="" ;; esac
    if [ -n "$base" ] && [ -n "${CLAUDE_ENV_FILE:-}" ] && [ "${ANTHROPIC_BASE_URL:-}" = "$CCT_PROXY_URL" ] \
        && [ "${#sid}" -eq 36 ]; then
      case "$sid" in
        *[!0123456789abcdef-]*) ;;         # a-f 는 로캘에 따라 대문자도 받는다
        *)
          case "$(curl -s -m 1 "$base/_cct/healthz" 2>/dev/null)" in
            *'"caps"'*'"from"'*)
              printf 'export ANTHROPIC_BASE_URL="%s" CCT_PROXY_URL="%s"\n' \
                "$base/_cct/from/$sid" "$base/_cct/from/$sid" >> "$CLAUDE_ENV_FILE" 2>/dev/null ;;
          esac ;;
      esac
    fi ;;
esac

# 접속 출처 - 대시보드가 테일넷 IP 를 기기 이름으로 바꿔 "어디서 썼나"를 나눈다.
origin="local"
if [ -n "${SSH_CONNECTION:-}" ] && [ -z "${ORCA_AGENT_SESSION_ID:-}" ]; then
  ip="${SSH_CONNECTION%% *}"
  case "$ip" in ""|*[!0-9A-Fa-f:.]*) origin="ssh" ;; *) origin="ssh:$ip" ;; esac
fi

# 값은 JSON 에 그대로 박으므로 형식을 좁혀서만 받는다. 하나라도 어긋나면 기록하지 않는다.
case "$label" in ""|*[!a-z0-9_]*) exit 0 ;; esac
case "$sid" in ""|*[!A-Za-z0-9-]*) exit 0 ;; esac
case "$src" in *[!a-z_]*) exit 0 ;; esac

{
  umask 077
  printf '{"ts":%s,"session_id":"%s","label":"%s","source":"%s","cwd":"%s","origin":"%s"}\n' \
    "$(date +%s)" "$sid" "$label" "$src" "$cwd" "$origin" >> "$file"
} 2>/dev/null
exit 0
