#!/bin/sh
# codex 나 agy 를 그대로 부르고, 누가 불렀는지만 한 줄 남긴다. 대시보드가 이 기록으로 부른 봇을 잇는다.
#   cct-call.sh codex exec ...        cct-call.sh agy -p ...
#
# 남기는 것: 시각, 부른 Claude 세션 번호, 프로세스 번호, 도구 이름. 인자와 프롬프트와 폴더는 남기지 않는다.
# 자리:      ~/.local/state/cct/calls.jsonl (바꾸려면 CCT_CALL_LOG). 본인만 읽는다.
#
# 기록에 실패해도 명령은 그대로 돈다. exec 로 자리를 넘기므로 도구의 프로세스 번호, 표준 입출력, 신호, 종료 코드는
# 바로 부른 것과 같다. codex 와 agy 의 실행 파일은 건드리지 않는다.
if [ "$#" -eq 0 ]; then
  echo "사용법: cct-call.sh <codex|agy> [인자...]" >&2
  exit 64
fi

# 괄호 안(하위 셸)의 변수, umask, 실패는 도구에 닿지 않는다. $$ 는 하위 셸에서도 이 셸의 번호이고, exec 뒤에는 도구의 번호다.
(
  umask 077
  [ -n "${CCT_CALL_LOG:-${HOME:-}}" ] || exit 0
  log="${CCT_CALL_LOG:-$HOME/.local/state/cct/calls.jsonl}"
  if [ -L "$log" ] || { [ -e "$log" ] && [ ! -f "$log" ]; }; then
    exit 0                                  # 파이프나 장치면 쓰다가 멈출 수 있다
  fi
  sid="${CLAUDE_CODE_SESSION_ID:-}"
  case "$sid" in *[!0-9A-Za-z-]*) sid="" ;; esac
  [ "${#sid}" -le 64 ] || sid=""
  tool="${1##*/}"
  case "$tool" in *[!0-9A-Za-z._-]* | "") tool="?" ;; esac
  [ "${#tool}" -le 64 ] || tool="?"
  at="$(/bin/date +%s)" || exit 0
  mkdir -p "$(dirname "$log")" || exit 0
  [ ! -e "$log" ] || chmod 600 "$log" || exit 0     # 남의 파일이면 남도 읽는다
  # 앞의 기록이 쓰다 끊겼으면 줄을 바꾸고 적는다
  [ ! -s "$log" ] || [ "$(tail -c 1 "$log" | wc -l)" -ne 0 ] || printf '\n' >> "$log"
  printf '{"at":%s,"session":"%s","pid":%s,"tool":"%s"}\n' "$at" "$sid" "$$" "$tool" >> "$log"
) < /dev/null > /dev/null 2>&1

exec "$@"
