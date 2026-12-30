# cct 에이전트 지침

구조, 절차, 결정은 여기에 옮겨 적지 않고 `README.md`에 둔다.

## 목표

cct는 여러 Claude 계정의 setup-token을 로컬 지갑에 두고 사용자가 `cct <라벨>`로 직접 고르게 하는 셸 도구다.

선택 기능인 로컬 프록시(`cct-proxy.py`)는 사용자가 고른 전역 계정을 기기들에 나눠 줄 뿐이다(2026-12-07 BK 결정). 로드밸런서로 키우지 않는다. 사용률을 보고 계정을 고르지 않는다.

사용자가 정한 폴백 순서는 429 때만 따른다(README "설계상 제외 범위", "계정 폴백", "로컬 프록시"). 기능을 더할 때는 사용자의 명시적 선택을 대신하지 않는지부터 본다.

## 확인 명령
- `shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh`
- `zsh -n cct.sh`
- `bash tests/cct_test.sh all`
- `uv run --with pytest pytest dashboard/tests -q`
- `uv run --with pytest pytest tests/proxy_test.py -q`
- `uv run --with pytest pytest tests/repo_test.py -q` (문서와 목록이 서로 맞는지, 공개하면 안 되는 것이 없는지)

## README 길잡이

`README.md`는 자동으로 실리지 않는다. 아래 작업을 시작하기 전에 해당 절을 직접 읽는다.

- **명령, 종료 코드, 환경 변수 변경**: "명령", "기본 동작과 환경 변수"
- **지갑 쓰기, 백업, 잠금 수정**: "저장, 백업, 잠금", "위협 모델과 운영 보안"
- **실행 경로(`_cct_launch_label`), `cct-fallback.sh`, 폴백 상태 수정**: "계정 폴백", "로컬 프록시 (선택)", "결정과 절충"
- **`cct-proxy.py`, `cct proxy`, `<지갑>.fallback/proxy` 수정**: "로컬 프록시 (선택)", `docs/proxy-plan.md`
- **대시보드 수정**: "대시보드 (선택)", "결정과 절충"
- **테스트 추가와 실행**: "시험"
- **기능 범위 확장**: "설계상 제외 범위"

## 실제 지갑과 실제 호출

- **기본 지갑 경로**: `CCT_ENV_FILE`을 주지 않으면 cct는 실제 지갑(`~/.claude/tokens.env`)을 읽는다.
- **로컬 프록시 주의**: 로컬 프록시 서비스(맥 `com.cct.proxy`, 포트 8781, 8782)가 돌고 있으면 그 프록시를 거친 요청은 실제 계정을 쓴다. 테스트는 가짜 upstream으로만 돌린다.
- **사용량 소비 명령**: `cct usage`, `cct check`, `cct fp`, `cct who`는 실제 API 호출이라 계정 사용량을 쓴다. 인자 파싱만 볼 때도 임시 지갑(`CCT_ENV_FILE`)과 PATH의 가짜 `claude`, `curl`로 감싼다(`tests/cct_test.sh`의 방식).
- **대시보드 확인**: 대시보드를 띄워 확인할 때는 `--fake`(픽스처 모드)를 쓴다. 실제 지갑 서버(기본 포트 8790)에서는 갱신 단추를 한 번만 눌러도 실제 호출이 나간다.
- **토큰 노출 금지**: 토큰 값은 출력, 로그, 테스트 기대값, 커밋 어디에도 넣지 않는다.

## 코드가 오해를 부르는 곳

- **Bash와 Zsh 호환**: `cct.sh`는 Bash와 Zsh 양쪽에서 source된다. 한쪽 전용 문법을 쓰지 않는다(CI가 `bash -n`과 `zsh -n`을 둘 다 돈다).
- **대시보드 고정 PATH**: 대시보드 서버는 cct를 `/bin/zsh -f`와 고정된 PATH로 부른다(`dashboard/server.py`의 `Cct.base_env`). rc 파일을 읽지 않으므로 `cct.sh`에서 새 외부 도구를 부르면 그 PATH에 있는지 본다.
- **cct 위임 원칙**: 대시보드에 지갑 해석이나 사용률 조회를 파이썬으로 다시 짜지 않는다. 필요한 출력은 cct 쪽에 더하고(`cct usage --json`처럼) 서버는 그것을 부른다.

## 공개 저장소 규칙

- **중립 계정 라벨**: 예시, 픽스처, 스크린샷의 계정 라벨은 중립 이름만 쓴다. 실제로 쓰는 계정 라벨을 넣지 않는다.
- **스크린샷 촬영**: 스크린샷은 `--fake`로 찍는다.
- **영문 문서 동기화**: `README.md`를 고치면 `README.en.md`의 같은 절도 맞춘다.
- **변경 기록**: 사용자에게 보이는 변화는 `CHANGELOG.md` 맨 위 절에 적는다.
