#!/bin/sh
# cct 계정 폴백 입구 - cct 가 claude 를 띄울 때 --settings 로만 붙인다(전역 settings.json 에는 걸지 않는다).
#   helper   : apiKeyHelper. 이 실행(런)의 지금 계정 setup-token 을 stdout 으로 낸다.
#   stopfail : StopFailure 훅. 429(rate_limit) 때 폴백 순서상 다음 계정을 런 상태에 적는다. 항상 0.
#   session  : 세션 훅(cct-session-hook.sh)이 부르는 내부 명령. 기록할 라벨을 stdout 으로 낸다.
#   proxy-snapshot : 로컬 프록시 마스터 프로세스(cct-proxy.py)만 부른다. 전역 계정 상태와 지갑 토큰을 JSON 한 줄로
#                    stdout 에 낸다(파이프로만 받고 디스크에 쓰지 않는다).
#   proxy-429 <라벨> <epoch> <지문> <version> : 프록시가 받은 429 보고. 막힘을 적고 전역 계정을 다음으로. 항상 0.
#   proxy-bump : cct 밖에서 지갑을 고쳐 내용만 바뀐 경우 마스터가 부른다(version+1).
# 지갑 해석·잠금·상태 로직은 cct.sh 의 _cct_fb_* 함수에 있다. 이 파일은 그 함수를 부르는 얇은 입구다.
# 토큰 값은 helper·proxy-snapshot 의 stdout 말고 어디에도 쓰지 않는다.
set -u
LC_ALL=C
export LC_ALL

case "$0" in
  */*) here="${0%/*}" ;;
  *) here="." ;;
esac
cct_sh="${CCT_FALLBACK_CCT_SH:-$here/cct.sh}"
sub="${1-}"

case "$sub" in
  helper|stopfail|session|proxy-snapshot|proxy-429|proxy-bump) ;;
  *)
    echo "사용법: cct-fallback.sh helper|stopfail|session|proxy-snapshot|proxy-429|proxy-bump ..." >&2
    exit 2
    ;;
esac

if [ ! -f "$cct_sh" ]; then
  # 훅은 세션을 막지 않는다. 헬퍼는 낼 토큰이 없으므로 비제로.
  case "$sub" in helper|proxy-snapshot) exit 1 ;; esac
  exit 0
fi

# 호출한 claude 의 PID. exec 사슬이라 아래 셸에서도 $PPID 와 같지만 명시해서 넘긴다.
CCT_FB_CALLER_PID="$PPID"
export CCT_FB_CALLER_PID
CCT_STICKY=0
export CCT_STICKY

if [ -x /bin/zsh ]; then
  exec /bin/zsh -f -c '. "$1" || exit 1; shift; _cct_fb_main "$@"' cct-fallback "$cct_sh" "$@"
elif [ -x /bin/bash ]; then
  exec /bin/bash --noprofile --norc -c '. "$1" || exit 1; shift; _cct_fb_main "$@"' cct-fallback "$cct_sh" "$@"
fi
case "$sub" in helper|proxy-snapshot) exit 1 ;; esac
exit 0
