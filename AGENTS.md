# cct 에이전트 지침

구조, 절차, 결정은 여기에 옮겨 적지 않고 `README.md`에 둔다.

## 목표

cct는 여러 Claude 계정의 setup-token을 로컬 지갑에 두고 사용자가 `cct <라벨>`로 직접 고르게 하는 셸 도구다. 로컬 프록시(`cct-proxy.py`, 선택)는 고른 전역 계정을 기기에 나눌 뿐, 로드밸런서나 사용률 기반 선택을 하지 않는다(2026-12-07 BK 결정).

사용자가 정한 폴백 순서는 429 때만 따른다(README "설계상 제외 범위", "계정 폴백", "로컬 프록시"). 새 기능이 사용자의 명시적 선택을 대신하지 않는지부터 본다.

## 확인 명령
- `shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh`
- `zsh -n cct.sh`
- `bash tests/cct_test.sh all`
- `uv run --with pytest pytest dashboard/tests -q`
- `uv run --with pytest pytest tests/proxy_test.py -q`
- `uv run --with pytest pytest tests/repo_test.py -q` (문서와 목록이 서로 맞는지, 공개하면 안 되는 것이 없는지)

## README 길잡이

`README.md`는 자동으로 실리지 않는다. 작업 전 아래 절을 읽는다.

- 명령, 종료 코드, 환경 변수: "명령", "기본 동작과 환경 변수"
- 지갑 쓰기, 백업, 잠금: "저장, 백업, 잠금", "위협 모델과 운영 보안"
- 실행 경로(`_cct_launch_label`), `cct-fallback.sh`, 폴백 상태: "계정 폴백", "로컬 프록시 (선택)", "결정과 절충"
- `cct-proxy.py`, `cct proxy`, `<지갑>.fallback/proxy`: "로컬 프록시 (선택)", `docs/proxy-plan.md`
- 대시보드: "대시보드 (선택)", "결정과 절충"
- 테스트: "시험"
- 범위 확장: "설계상 제외 범위"

## 실제 지갑과 실제 호출

- `CCT_ENV_FILE`이 없으면 실제 지갑(`~/.claude/tokens.env`)을 읽는다.
- 로컬 프록시(맥 `com.cct.proxy`, 포트 8781, 8782) 실행 중이면 그 프록시를 거친 요청은 실제 계정을 쓴다. 테스트는 가짜 upstream만 쓴다.
- `cct usage`, `cct check`, `cct fp`, `cct who`는 실제 API 호출로 사용량을 쓴다. 인자 파싱도 임시 `CCT_ENV_FILE`과 가짜 `claude`, `curl`(PATH)로 감싼다(`tests/cct_test.sh`).
- 대시보드 확인은 `--fake`(픽스처)를 쓴다. 실제 지갑 서버(기본 8790)는 갱신 한 번에 실제 호출이 나간다.
- 토큰은 출력, 로그, 테스트 기대값, 커밋에 넣지 않는다.

## 코드가 오해를 부르는 곳

- `cct.sh`는 Bash와 Zsh 둘 다에서 source된다. 한쪽 전용 문법을 쓰지 않는다(CI가 `bash -n`, `zsh -n` 실행).
- 대시보드 서버는 rc 없이 `/bin/zsh -f`와 고정 PATH로 cct를 부른다(`dashboard/server.py` `Cct.base_env`). `cct.sh`의 새 외부 도구는 그 PATH에 있는지 본다.
- 대시보드에 지갑 해석과 사용률 조회는 파이썬으로 다시 짜지 않고 cct에 출력을 더해(`cct usage --json`) 서버가 부른다.

## 공개 저장소 규칙

- 예시, 픽스처, 스크린샷은 중립 계정 라벨만 쓰고(실제 라벨 금지) 스크린샷은 `--fake`로 찍는다.
- `README.md` 변경 시 `README.en.md` 같은 절도 맞춘다.
- 사용자에게 보이는 변화는 `CHANGELOG.md` 맨 위 절에 적는다.
