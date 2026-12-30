# cct - 휴대용 Claude 계정 지갑

**한국어** - [English](README.en.md)

[![cct 대시보드](dashboard/screenshots/desktop-1400.png)](#대시보드-선택)

<sub>선택 기능인 [로컬 대시보드](#대시보드-선택) 픽스처(`--fake`) 데모 화면이다. 라벨은 중립 이름이며, cct 자체는 셸 도구다.</sub>

cct는 여러 Claude 계정의 장기 토큰을 로컬 지갑에 두고 `cct <라벨>`로 직접 고르는 셸 도구다.<br>
계정마다 `claude setup-token`으로 한 번 인증해 넣는다. 지갑을 안전하게 옮기면 새 환경에서 브라우저 OAuth 로그인을 반복하지 않고 Claude Code를 쓴다.

**macOS, Linux, WSL2 지원.** 프록시, 오케스트레이터, 로드밸런서가 아니다. 시작 계정과 429(사용량 초과) 전환 순서를 모두 사용자가 정한다([계정 폴백](#계정-폴백)).

## 설치

스크립트 내용을 확인한 뒤 설치한다.

```sh
git clone https://github.com/Bkankim/cct.git
cd cct
bash install.sh
exec "$SHELL"
```

한 줄 설치도 지원한다. `curl | bash`는 원격 코드를 바로 실행하므로 먼저 내용을 확인한다.

```sh
curl -fsSL https://raw.githubusercontent.com/Bkankim/cct/main/install.sh | bash
```

- **스크립트 설치**: `~/.claude/cct.sh`와 그 옆 폴백 헬퍼 `cct-fallback.sh`(mode `700`, 런처보다 먼저) 설치
- **셸 연동**: `~/.zshrc`, `~/.bashrc` 중 기존 파일에 `source` 줄 추가(현재 셸 시작 파일 없으면 생성 후 추가)
- **지갑 템플릿**: 지갑 없을 때만 mode `600` 템플릿 생성
- **기존 파일 보존**: 재설치 시 기존 `tokens.env`, 백업, 활성 라벨, 진행 중 잠금과 임시 파일 유지
- **Git ignore 유지**: 기존 사용자 설정 유지, 필요 항목만 추가

## 빠른 시작

신뢰할 수 있는 환경에서 계정마다 한 번 인증하고 setup-token을 등록한다.

```sh
claude auth login --claudeai  # 브라우저에 표시된 계정 확인
claude setup-token            # 발급된 값을 복사
cct add work                  # 숨김 입력에 붙여넣기

cct work                      # work 계정을 명시적으로 선택해 실행
cct personal                  # personal 계정으로 전환
```

`setup-token`은 장기 사용 수단이지만 고정 수명이나 영구성을 보장하지 않으며 수명과 정책은 바뀔 수 있다. 만료, 폐기, 정책 변경 시 그 계정에서 토큰을 재발급해 `cct add <라벨>`로 교체한다.

## 명령

| 명령 | 동작 |
|---|---|
| `cct [claude 인자...]` | 활성 라벨로 실행, 없으면 `CCT_DEFAULT_LABEL`(기본 `main`) 사용 |
| `cct <라벨> [claude 인자...]` | 지정 계정으로 실행, Claude 인자 그대로 전달 |
| `cct run <라벨> [claude 인자...]` | `rm` 같은 예약어 라벨 충돌 없는 실행 |
| `cct use <라벨>` | claude 실행 없이 활성 라벨 전환(프록시 마스터면 전 기기 전역 계정과 헬퍼 모드 실행 중 세션까지 전환, 막힌 계정 거부) |
| `cct active` | 현재 활성 라벨 표시 |
| `cct refresh` | 다른 터미널의 활성 라벨 변경을 현재 셸에 반영 |
| `cct off` | 활성 상태와 현재 셸의 cct 인증 환경 해제 |
| `cct ls`, `cct list` | 등록 계정 목록 출력(토큰 값 미표시) |
| `cct add <라벨>` | setup-token 등록 또는 교체(숨김 입력) |
| `cct rm <라벨> [--force]` | `[y/N]` 확인 뒤 계정 삭제 |
| `cct rename <기존> <새>` | 토큰 유지, 라벨 이름만 변경 |
| `cct status` | 지갑 경로, mode, 계정 수, 활성과 기본 라벨, Claude 버전 표시(오프라인) |
| `cct doctor` | 지갑, 권한, 백업, 잠금, 셸 상태 `PASS/WARN/FAIL` 진단(오프라인) |
| `cct check [라벨]` | 실제 호출로 토큰 유효성 점검 |
| `cct fp [라벨]`, `cct who [라벨]` | 실제 호출의 계정 지문으로 중복 계정 점검 |
| `cct usage [--json] [라벨\|--all]` | 구독 5h, 7d, 7f 사용률과 초기화 시각 조회(프로브 약 33토큰, `--json`은 라벨당 한 줄 NDJSON) |
| `cct label-of < 토큰` | stdin 토큰과 일치하는 지갑 라벨만 출력(오프라인, 외부 서비스 귀속용) |
| `cct svc-use <서비스> <라벨\|--clear>` | 외부 서비스 계정 지정 또는 해제(오프라인, [외부 서비스 기록](#외부-서비스-기록)의 `auth/` 규약) |
| `cct svc-ls [--json]` | 계정 지정 대상 서비스와 지정 라벨, 상태(`ok`, `unmatched`, `unset`), 429 폴백 상태 출력(오프라인) |
| `cct svc-fallback <서비스> on\|off` | 외부 서비스 429 폴백 전환 켜기 또는 끄기(오프라인, 기본 꺼짐) |
| `cct svc-429 <서비스> <라벨> <epoch>` | 외부 서비스 429 보고 처리, 폴백 적용과 현재 지정 구간이면 다음 계정 전환(프로브 1회) |
| `cct fallback [--json]` | 폴백 순서(포함, 제외, 막힘과 해제 시각)와 실행 중 cct 세션 출력(오프라인) |
| `cct fallback order <라벨>... \| --reset` | 지정 라벨만 순서대로 포함, 나머지 제외(`--reset`은 이름순 전체 포함) |
| `cct fallback switch <라벨> <런ID>... \| --all` | 실행 중 세션 계정 강제 전환(기존 프롬프트 캐시 재사용 불가) |
| `cct fallback unblock <라벨>` | 계정 막힘 해제 |
| `cct proxy [state [--json]]` | 로컬 프록시와 전역 계정 상태 출력(선택, 오프라인) |
| `cct proxy use <라벨>` | `cct use`와 동일(프록시 미설정 시에도 전역 상태 기록, `CCT_STICKY=0`이면 활성 라벨 미저장) |
| `cct proxy pair <기기> --master <URL> --out <파일>`, `unpair <기기>`, `devices [--json]` | 원격 기기 키 발급, 폐기, 목록 조회 |
| `cct proxy install`, `uninstall` | 프록시 서비스 등록 또는 해제(macOS launchd, Linux systemd user) |
| `cct proxy restart` | 진행 중 요청 중단 없이 새 코드로 프록시 교대(macOS, Linux) |
| `cct proxy history [줄 수]` | 전역 계정 전환 기록 출력(JSONL, 기본 20줄, 최근 항목 아래) |
| `cct help` | 내장 도움말 출력 |

라벨 규칙은 `[a-z0-9_][a-z0-9_]*`(소문자 영문, 숫자, 밑줄)이며 서브커맨드(`fallback`, `proxy` 포함)는 새로 등록할 수 없다. 기존 `fallback`, `proxy` 라벨은 `cct run <라벨>`로 실행한다.

### 종료 코드

기본 종료 코드(아래 예외 외 공통):

- `0`: 성공
- `1`: 실행 실패(계정이나 토큰 없음, 취소, 저장 실패, 무효 토큰, 막힌 계정 `fallback switch`, 실행 중 아닌 런)
- `2`: 사용법 또는 라벨 형식 오류(`fallback order`의 미등록, 중복 라벨 포함)

명령별 예외:

| 명령 | 종료 코드와 조건 |
|---|---|
| `cct`, `cct <라벨>`, `cct run` | claude 종료 코드 그대로 반환 |
| `cct doctor` | FAIL 존재 시 `1` |
| `cct check` | 토큰 없음, 등록 계정 0개 시 `2`, 전체 점검 중 하나라도 문제 시 `1` |
| `cct fp`, `cct who`, `cct usage` | 토큰 없음, 응답 실패를 출력으로만 알리고 `0` |
| `cct label-of` | 불일치(지갑 없음, 빈 지갑 포함) `1`, 지갑 읽기 실패(심볼릭 링크, 일반 파일 아님) `3` |
| `cct svc-use` | 실패(토큰 없음, `auth/` 없음, 심볼릭 링크, 쓰기나 폴백 잠금 실패) `1` |
| `cct svc-fallback` | 대상이 일반 파일 아님 등 `cct svc-use`와 동일 `1` |
| `cct svc-429` | 처리 완료(전환, 유지, 꺼짐, 무시) `0`, 실패(지갑 읽기, 잠금, 막힘 기록, 토큰이나 지정 기록 쓰기 실패) `1` |
| `cct use`, `cct proxy use` | 이미 같은 계정 `0`, 실패(토큰 없음, 프록시 마스터의 막힌 계정, 잠금이나 쓰기 실패, `cct use`의 `CCT_STICKY=0`) `1` |
| `cct proxy pair`, `unpair`, `install` | `pair` 기존 `--out` 존재, `unpair` 미등록 기기, `install`의 uv 미발견이나 서비스 등록 실패 `1` |

### 기본 동작과 환경 변수

`cct <라벨>`의 기본 동작을 아래 환경 변수로 바꾼다.

| 변수 | 기본 | 효과 |
|---|---|---|
| `CCT_STICKY` | `1` | 선택 계정을 현재 셸과 활성 파일(mode `600`)에 저장해 이후 `claude`와 새 터미널에 유지(`0`이면 미저장) |
| `CCT_ACTIVE_FILE` | `tokens.env` 옆 `cct-active` | 활성 라벨 파일 경로 |
| `CCT_DEFAULT_LABEL` | `main` | 활성 라벨이 없을 때 사용하는 라벨 |
| `CCT_SKIP_PERMS` | `1` | claude를 `--dangerously-skip-permissions`로 실행 |
| `CCT_CLAUDE_FLAGS` | 없음 | claude에 추가로 넘길 플래그 (공백 구분) |
| `CCT_DISABLE_WEB_FEATURES` | `1` | Advisor, 오류 리포팅 등 비필수 웹 호출 차단(자동업데이트, 기능 플래그 평가 유지) |
| `CCT_FIX_ONBOARDING` | `1` | env 토큰 실행 시 로그인 마법사 방지용 `hasCompletedOnboarding` 보정(파일 없음, 심볼릭 링크, 깨진 JSON이면 미수정, mode 유지) |
| `CCT_GJC_WARN` | `1` | gjc(가재코드) anthropic 자격 증명이 env 토큰보다 우선 시 경고만 출력(미삭제) |
| `CCT_FALLBACK_SCRIPT` | `~/.claude/cct-fallback.sh` | 폴백 헬퍼 경로(없거나 실행 불가 시 경고 한 줄 뒤 직결 실행) |
| `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` | `0` (cct가 실행한 claude만) | 헬퍼 재호출 간격(`0`이면 요청마다 백그라운드 재호출, `0` 초과 시 경고) |
| `CCT_FALLBACK_DEBUG` | `0` | `1`이면 `<지갑>.fallback/debug.log`에 라벨, 시각, 사유만 기록(토큰 미기록) |
| `CCT_TOKEN_LOG` | 지갑 옆 `cct-token-log.jsonl` | `cct-token.sh` 장부 경로(`off`면 미기록, 5MB 초과 시 `.1`로 1세대 순환) |
| `CCT_PROXY` | `1` | `0`이면 로컬 프록시 미사용(직결, 헬퍼) |
| `CCT_PROXY_CONFIG` | `~/.claude/cct-proxy.json` | 로컬 프록시 설정 경로(파일 없으면 프록시 전체 끔) |

- **열린 터미널**: 다른 터미널의 전환은 자동 반영되지 않으므로 그 셸에서 `cct refresh` 실행
- **헬퍼 TTL 경고**: `CLAUDE_CODE_API_KEY_HELPER_TTL_MS`가 0 초과면 429 뒤 재시도가 옛 계정으로 갈 수 있어 실행 시 경고
- **연동 환경 변수**: `CLAUDE_CODE_OAUTH_TOKEN`과 `ANTHROPIC_OAUTH_TOKEN`을 같은 값으로 export하고 함께 해제한다. env를 상속하는 도구(gjc, aside 등)도 활성 계정을 따른다.
- **웹 호출 차단 변수**: `DISABLE_ERROR_REPORTING` 등은 범용 이름이다. 직접 쓰고 있었다면 `cct off`, 활성 계정 `cct rm`, 활성 라벨 없는 `cct refresh`, opt-out 시 해제되고 `cct <라벨>`은 `1`로 덮어쓴다.
- **`DISABLE_TELEMETRY`와 자동업데이트**: `DISABLE_TELEMETRY`는 export하지 않는다. 계정 적용 경로(셸 시작, `cct <라벨>`, `cct use`, `cct refresh`, 활성 라벨 `cct add`)는 이 값을 지우고, `CCT_STICKY=0`은 자식 claude에서만 뺀다.
  - Claude Code 2.1.330은 이 값을 "기능 플래그 평가 끔"으로 읽어 기본값만 쓰고 원격 세션 인수를 막는다. 한 번만 끄려면 `DISABLE_TELEMETRY=1 claude ...`처럼 붙인다(2026-11-23). `DISABLE_AUTOUPDATER=1`은 직접 지정하며 cct는 읽거나 쓰지 않는다.
- **명령값 시크릿 (`~/.claude/cct-token.sh`, mode `700`)**: env 대신 명령값 시크릿을 받는 도구용으로 설치 시 함께 둔다(예: aside `models.json`의 `"apiKey": "!<홈경로>/.claude/cct-token.sh"`). 호출 시점 활성 계정을 따라 setup-token을 stdout으로만 출력하고, 없으면 출력 없이 비제로 종료한다.
  - 토큰 반환마다 지갑 옆 `cct-token-log.jsonl`(mode `600`)에 시각, 라벨, 출처(`local`, `ssh:<접속한 쪽 IP>`), 호출 프로그램 이름을 남긴다(토큰 미기록). 대시보드가 cct 밖 사용량 출처 추정에 쓰며, aside는 세션 시작과 종료 뒤 메모리 정리 때만 호출하므로(2026-11-29 실측) 요청 수가 아니라 활동 시점을 뜻한다.

## 계정 폴백

cct로 시작한 Claude Code 세션이 429(사용량 초과)를 받으면 끄지 않고 폴백 순서의 다음 계정으로 넘어간다(켜기, 끄기 옵션 없음).

- **전환 계기**: 429뿐이다. 전환은 프롬프트 캐시를 깨므로 초기화, 앞 순서 비움, 높은 사용률, 401(토큰 폐기)로는 실행 중 세션을 옮기지 않는다.
- **다음 계정 선정**: 폴백 순서 맨 앞부터 포함, 비막힘, 토큰 보유, 실패 계정과 다른 토큰인 첫 계정을 고른다. 모두 막히면 현재 계정에 머문다.
- **폴백 순서**: 단일 순서로, 기본은 라벨 이름순 전체이며 첫 실행 때 고정한다. 새 `cct add` 계정은 끝에 추가되고 `cct fallback order`나 대시보드 "폴백 설정"으로 변경한다(실행 중 세션은 다음 429 때 바뀐 순서를 적용).
- **막힘 처리(30분)**: 429 계정을 막고 백그라운드 `cct usage --json` 프로브 1회로 거부된 창의 초기화 시각까지 늘린다(프리미엄 모델만 막혔으면 7d 초기화).
  - 프리미엄 프로브 200에 7d 창 상태가 보이고 거부된 창이 없으면 막힘을 지우고, 실패하거나 7d 창이 빠졌으면 유지해 30분 만료로 푼다. `cct add` 토큰 교체나 `cct fallback unblock`으로 해제하며, 시작 라벨이 막혔으면 경고 뒤 첫 사용 가능 계정으로 시작한다.
- **강제 전환**: `cct fallback switch <라벨> <런ID>...|--all`이나 대시보드 활성 카드 `⋯` 메뉴의 "강제 전환"(편집 모드)으로 실행 중 세션을 옮긴다.
- **세션 재개**: 라벨 없이 `cct --resume <세션ID>`(`--resume=<ID>`, `-r <ID>`)로 열면 `cct-sessions.jsonl`의 그 세션 마지막 계정으로 시작한다. 이 복원은 그 실행에만 적용되고 활성 계정과 셸 환경은 바꾸지 않는다. 직접 준 라벨이 우선이며 `-c`, ID 없는 `--resume`은 복원하지 않는다.
- **적용 범위**: 상태는 런마다 독립이다. cct 밖 claude와 세션 안 자식 도구(`claude -p`, gjc, aside)는 시작 계정을 그대로 쓴다.

### 동작 방식과 상태 파일

cct는 claude 실행 시 `--settings`로 `apiKeyHelper`(`cct-fallback.sh helper`)와 `StopFailure` 훅(`cct-fallback.sh stopfail`)을 붙이며 `~/.claude/settings.json`은 건드리지 않는다.

- **사용자 설정 병합**: 사용자 `--settings`(인자, `CCT_CLAUDE_FLAGS`, JSON 문자열, 파일 경로)와 하나로 합쳐 넘긴다. 안에 `apiKeyHelper`가 이미 있으면 경고 뒤 폴백 없이 그 설정을 따른다.
- **프로세스 한정 전달**: 런 ID(`CCT_RUN_ID`), 지갑 경로, 헬퍼 TTL은 claude 프로세스에만 넘기고 셸에는 export하지 않는다.

상태는 `<지갑>.fallback/`(폴더 `700`, 파일 `600`)에 두며 토큰 값은 적지 않는다. 죽은 런 파일은 하루 뒤 `cct <라벨>`, `cct fallback` 실행 시 정리한다.

| 파일 | 저장 내용 |
|---|---|
| `order` | 줄당 라벨 하나, 제외는 `-라벨` |
| `blocked` | 라벨, 해제 시각, 사유, 기록 시각, 토큰 지문(sha256 앞 12자), 기록 ID |
| `renames` | `--resume` 복원 시 옛 이름에서 새 이름으로 잇는 rename 기록 |
| `runs/<런ID>` | 현재 계정, 전환 기록, claude PID, 폴더 |
| `runs/<런ID>.settings.json` | `--settings` 전달 파일(사용자 `env` 등이 argv와 프로세스 목록에 노출되지 않게 격리) |

### 폴백의 알려진 한계

- cct를 업데이트하기 전에 시작한 세션은 폴백이 안 된다. `cct --resume <ID>`로 한 번 다시 연다.
- 429를 받은 턴은 실패로 종료, 재전송 시 새 계정 사용
- 강제 전환은 표시 뒤 첫 요청이 옛 계정, 둘째 요청부터 새 계정으로 전달
- 401(토큰 폐기)은 자동 전환하지 않는다. Claude Code가 헬퍼를 간격을 늘려 계속 다시 부르므로 강제 전환으로 옮긴다.
- 429와 강제 전환이 몇 초 안에 겹치면 실패 계정을 잘못 짚어 한 번 더 전환 가능(막힘은 프로브가 교정)
- 헬퍼 모드 시작 화면은 "API Usage Billing"으로 표시(실제는 구독 한도 429 적용)
- 헬퍼 재호출은 Claude Code 문서에 없는 동작(2.1.332 실측, [docs/fallback-spike.md](docs/fallback-spike.md)), 버전 변경 시 3초 지연 효과 변동 가능

## 로컬 프록시 (선택)

여러 기기 런타임이 전역 계정 하나를 공유하는 선택 기능이다. 대시보드 "이 계정으로 전환"이나 `cct use <라벨>`로 바꾸면 프록시를 거치는 모든 런타임(맥, 다른 기기)이 재시작 없이 다음 요청부터 그 계정을 쓴다. 미설치 시 위 [계정 폴백](#계정-폴백)(직결, 헬퍼)으로 동작한다.

```sh
cct proxy install                  # 이 맥에 마스터 겸 로컬 프록시 등록 (launchd, KeepAlive)
cct use work                       # 활성 계정 + 전 기기 전역 계정 전환 (cct proxy use 도 같다)
cct proxy state                    # 전역 계정, 버전, 기기별 적용 상태
```

### 구조와 계정 전환

- **구조**: 기기마다 `cct-proxy.py`(표준 라이브러리, `uv run --script`)가 `127.0.0.1:8781`에서 돈다. 런타임은 `ANTHROPIC_BASE_URL`로 로컬 프록시를 보고, 프록시는 `Authorization`만 전역 계정 토큰으로 바꿔 `api.anthropic.com`에 중계하고 응답을 스트리밍한다.
- **마스터**: 맥 프록시가 마스터(`127.0.0.1:8782`)를 겸하며 전역 계정은 `<지갑>.fallback/proxy`(epoch, version, 라벨) 한 곳에 둔다. 원격 프록시는 long-poll로 라벨과 토큰 집합을 받아 메모리에만 둔다.
  - 마스터가 없어도(맥 잠듦) 계속 돈다. 마지막 계정을 그대로 쓰고, 전환만 불가능하다.
- **전환 경로 통합**: `cct use`, `cct proxy use`, 대시보드 카드 "이 계정으로 전환", 프록시 띠 메뉴는 모두 같은 전환이다. 폴백 잠금 안에서 전역 계정(version+1, 사유 `use`)을 바꾸고 헬퍼 모드 실행 중 세션(프록시 중단 중 시작)에 강제 전환을 표시한 뒤 활성 라벨을 쓴다(막힌 계정은 미변경).
  - 마스터 판정은 설정 파일 존재와 `"master"`가 `"local"`이거나 생략일 때이며, 원격과 미설치 기기는 활성 라벨만 바꾼다. 프록시가 꺼져 있어도 상태 파일은 쓰고(다시 뜨면 그 계정으로 돈다) 알린다.
  - 명령은 프록시 적용 뒤 응답한다(최대 약 5초 대기, 미적용 기기 있으면 알림, 종료 코드 `0`).
  - `cct <라벨>`은 전역 계정을 옮기지 않는다. 스크립트나 서비스의 잦은 호출로 계정이 흔들리는 일을 막는다.
- **429 자동 전환과 수동 전환 우선**: 429 응답 시 클라이언트에 보내기 전에 폴백 다음 계정으로 재전송해 그 턴이 실패하지 않으며, 마스터에 막힘(프로브 포함)을 기록하고 전 기기 전역 계정을 맞춘다. 요청 중 전역 계정이 이미 바뀌었으면 폴백 순서 대신 그 계정으로 재전송한다.
  - `anthropic-ratelimit-unified-*-status`가 `rejected`인 429만 한도 소진으로 본다. 헤더 없는 429(예: Claude Code 신원 없는 OAuth 요청의 `rate_limit_error`)는 막거나 넘기지 않고 그대로 반환한다.
  - 수동 전환 뒤 늦게 온 옛 계정 429는 그 계정만 막고 전역 계정은 유지한다. 새 계정의 전환 전 version 보고는 버리고 다음 429부터 폴백을 따른다.

### 인증, 실행, 원격 기기

- **들어오는 인증**: 지갑 토큰(교체 뒤 24시간까지 옛 토큰 포함)이나 기기 `client_key`만 허용한다. `sk-ant-api…` API 키는 그대로 중계(키 주인 과금)하고 그 밖은 401을 반환한다.
- **고정 계정 통과**: base URL을 `http://127.0.0.1:8781/_cct/pass`로 쓰면 지갑 토큰을 바꾸지 않고 중계한다(`cct svc-use` 지정 서비스용, 전역 전환 미적용).
- **cct 실행 연동**: 프록시 healthz 응답 시 `cct`와 `cct <라벨>`은 `ANTHROPIC_BASE_URL`을 넘기고 헬퍼를 뺀다(미응답 시 직결, 헬퍼). 셸 시작, `cct use`, `cct refresh`도 프록시 가동 시 `ANTHROPIC_BASE_URL`을 export해 그 셸의 claude, gjc, `claude -p`가 프록시를 타며, 해제 시 `CCT_PROXY_URL` 표식과 같은 값만 지운다.
- **원격 기기 연결**: 맥에서 `cct proxy pair <기기> --master http://<맥 테일넷 이름>:8782 --out <파일>`로 기기 키와 `client_key` 설정을 만들어 원격 `~/.claude/cct-proxy.json`으로 옮긴다. 맥은 `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`로 노출하고, Windows는 `uv run --script cct-proxy.py install-task`(로그온 시작, 자동 재시작)로 등록하며 원격 런타임은 apiKey로 `client_key`, base URL로 `http://127.0.0.1:8781`을 쓴다.
- **끊긴 요청 처리**: 본문 전송 중 끊김, 본문 30초 미수신, 전체 10분 초과는 upstream에 보내지 않고 400을 반환한다. 응답 첫머리에서 클라이언트가 끊으면 입력 usage 첫 이벤트(비스트림은 남은 본문, 최대 30초)까지 읽어 기록하고 upstream을 닫는다.
- **재시작과 끄기**: `cct proxy restart`는 새 코드 임시 프로세스를 먼저 띄워 새 요청을 받고, 옛 프로세스가 진행 중 요청을 끝내면(최대 30분) 서비스 관리자가 새로 띄운 뒤 임시를 끈다(healthz `caps`에 `drain` 없으면 미실행, `1` 종료, Windows 미지원).
  - `launchctl kickstart -k`, `systemctl restart`는 신호 시 진행 중 요청을 기다리지만 서비스 관리자 제한 시간(launchd 기본 20초) 후 끊기며 그동안 새 요청을 못 받는다.
  - 프록시 끄기는 `cct proxy uninstall`(설정은 `.bak`), 셸 하나만 끄려면 `export CCT_PROXY=0` 뒤 `cct refresh`다.

### 기록과 부모 세션

- **프록시 기록 (`~/.claude/cct-proxy-log.jsonl`, mode `600`)**: 시각, 라벨, 토큰 지문, 기기, 경로(쿼리 제외), request-id, 모델, usage(캐시 쓰기 합과 1시간 몫), 응답 사용률, 응답 시간, 클라이언트 종류, 세션 ID(`sid`), 부모 세션 ID(`parent`)를 기록한다(원격 줄은 마스터로 수집). 토큰 값과 본문은 적지 않는다.
  - 클라이언트 종류는 UA 원문과 버전 없이 짧은 값만 기록한다: Claude Code(`User-Agent: claude-cli/<버전> (external, <진입점>)`, `x-claude-code-session-id`)는 `cc:<진입점>`(`cli`, `sdk-cli` = `claude -p`, `orca` 등), Claude CLI UA를 흉내 내고 세션 헤더 없는 도구(gjc 실측, Aside 미실측)는 `cc-compat`, 그 밖은 UA 첫 제품 이름. 대시보드 귀속과 라이브 사용률 갱신은 [dashboard/README.md](dashboard/README.md#로컬-프록시-선택) 참고.
- **요청 실패 사유**: 오류 종류(`err`)만 기록한다(본문 미기록). upstream 연결 실패 `connect:<예외 이름>`, 응답 중 끊김 `upstream_closed:<예외 이름>`, 호출 쪽 끊김 `client_closed`, API 오류(`overloaded_error` 등). 대시보드 `전역` 메뉴에 최근 24시간 실패가 종류별로 보인다(`client_closed` 제외).
- **프록시 서비스 로그**: macOS `~/Library/Logs/cct-proxy.log`, Linux journal(교대 임시 프로세스는 `<설정>.standby.log`)에 시작, 종료(PID, 코드 지문 `build`), 전역 변경 시각과 사유, 예상 못 한 예외를 남긴다(`client_closed`는 프록시 기록에만 기록).
- **전환 기록**: 전역 계정 변경마다 `<지갑>.fallback/switches.jsonl`(mode `600`, 마지막 1000줄)에 시각, 전후 라벨, 사유(`use`, `rate_limit`, `wallet`, `init`), 요청 주체(`cli`, 세션 안이면 `session`과 세션 ID, `dashboard`, 429는 `proxy`)를 남긴다(`cct proxy history`로 조회).
- **부모 세션 추적**: 세션 훅이 Bash 환경(`CLAUDE_ENV_FILE`)의 base URL을 `http://127.0.0.1:8781/_cct/from/<세션 ID>`로 바꿔 `--no-session-persistence`로 실행한 `claude -p`의 부모를 추적한다. 프록시는 이 접두사를 떼어 `parent`에만 적고 upstream에는 원래 경로만 보낸다.
  - cct 로컬 프록시 URL 세션에서 healthz `caps`에 `from`이 있을 때만 붙이며, 직결 호출과 `ANTHROPIC_CUSTOM_HEADERS`는 건드리지 않는다. 한계: Bash를 안 거치는 호출(MCP 서버, 훅)과 base URL을 직접 정하는 도구는 추적 불가.

### 프록시의 알려진 한계

- 원격 프록시 재시작 시 마스터 부재: 메모리 토큰이 없어 503 반환, 맥 복귀 시 즉시 회복
- 프록시 재시작 뒤 토큰 교체 전 옛 토큰 세션: 401 반환, 세션 재시작 필요
- 셸 실행 뒤 프록시 영구 삭제: 기존 셸의 `claude` 연결 실패, `cct refresh` 또는 새 셸 필요
- Linux systemd 프록시 서비스: 실기기 미실측
- 전환 미도달 런타임: `cct svc-use` 지정 서비스(지정 계정 유지)와 프록시 밖에서 이미 토큰을 받은 도구(프록시 전 셸, `CCT_PROXY=0` 셸의 gjc, `claude -p` 등, `cct refresh`나 재시작 뒤 반영). 대시보드가 전환 뒤 토스트와 프록시 띠 메뉴에 안내.

## 대시보드 (선택)

`dashboard/`에 바닐라 HTML, CSS, JS와 표준 라이브러리 파이썬 서버만으로 도는 로컬 웹 대시보드가 있다(빌드 도구, 외부 리소스 없음).

- 계정별 5h, 7d, 7f 사용률과 초기화 시각
- GPT, Grok, Antigravity 구독 사용량
- GPT, Antigravity 요청의 프로젝트별, 모델별 API 환산 비용과 부른 봇
- 작업공간별 세 프로바이더 합산 비용
- 로컬 토큰, 비용 집계와 이상 시 `cct doctor` 진단

```sh
uv run --script dashboard/server.py --port 8790          # 실지갑
uv run --script dashboard/server.py --fake --port 8799   # 픽스처 모드(프로브 0회)
```

### 계정 상세와 출처 집계

- **상세 화면**: 카드 클릭 시 창별 사용률, 한도 도달 시각, 세션과 요청별 토큰과 API 환산 비용, 모델과 프로젝트별 비중, 출처 표시. 월 구독료 입력 시 이번 달 API 환산 비용의 구독료 배수 표시.
- **"출처" 막대**: 창 사용률을 기록 전, 실행 기기별(별칭 `~/.claude/cct-device-names.json`), `cct-token.sh` 장부 추정("(장부 추정)"), "그 외"(웹, 앱, cct 밖)로 나눈다. 대화 기록 없는 요청(원격 기기, aside 등)은 `<기기>[ · <도구>]` 몫으로 보인다(상세 집계 기준은 [dashboard/README.md](dashboard/README.md#로컬-프록시-선택) 참고).
  - 프록시 구간은 응답 헤더 증가분을 직전 오름 뒤 끝난 요청의 기기와 도구에 API 환산 비용 비율로 나눈 측정(실선), 그 전 구간은 이 맥 대화 기록 토큰을 1%당 토큰으로 나눈 추정(빗금, "(추정)")이다. 이 맥 세션은 SSH로 조작해도 이 맥 몫이며 세션 표에 "SSH 표시 <기기>"로만 보인다. 최근 조회에 5h 창 없는 계정은 7d 창으로 나누고 요금제 배지를 붙인다.
- **세션 훅**: 설치 시 `~/.claude/settings.json` SessionStart에 `~/.claude/cct-session-hook.sh`를 등록해 `cct` 실행 세션마다 `{시각, 세션ID, 라벨, 접속 출처}`를 `~/.claude/cct-sessions.jsonl`(mode `600`, 토큰과 대화 미기록)에 남긴다. 제외하려면 `CCT_NO_SESSION_HOOK=1 bash install.sh`로 설치한다.
- **사용률 캐시와 수집 경로**: 실행 중 세션 계정은 statusline 캐시(`~/.claude/orca-usage-cache.json`, Claude Code가 응답마다 갱신)에서 읽어 프로브 없이 반영한다(같은 초기화 시각의 더 낮은 값은 폐기). 로컬 프록시 설정이 있으면 시작 라벨과 실제 계정이 다를 수 있어 캐시는 안 쓰고 응답 헤더로 갱신한다(요청이 뜸해도 동일, 수집 경로 `probe`, `proxy`, `statusline` 기록은 [dashboard/README.md](dashboard/README.md#로컬-프록시-선택) 참고).
- **집계 범위와 측정 한계**: 이 맥의 `cct` 세션과 프록시 경유 요청(원격 포함)만 계정별로 나뉘며, 웹, 앱 등 프록시 밖 사용은 사용률로만 보인다. 헤더가 1% 단위라 경계당 1%p 이하 소수점 오차가 섞이고, 오름 구간에 프록시 요청이 있으면 그 구간의 프록시 밖 사용도 포함된다(끝난 요청이 0건일 때만 "그 외").

### 프로젝트 이름과 출처표

- **경로 묶기**: 계정 상세 "프로젝트별"과 세션 표는 폴더 전체 경로로 묶어 읽기 쉬운 이름으로 보인다. 하위 폴더는 저장소, 작업공간 한 줄로 모이고 끝 이름이 같은 다른 저장소는 분리되며, 봇이나 작업공간에서 시작한 세션은 폴더를 옮겨도 원래 몫이다.
- **Orca 연동**: `~/.orca`(`--orca-dir`로 변경)를 읽기만 해 봇 이름, 작업 이름, 워커 호출 봇을 표시하며, 본 이름은 DB에 남겨 지워진 뒤에도 "(지워짐)"으로 보인다. Orca가 없으면 경로로만 이름을 만들고, 전체 경로는 로컬 DB(`600`)에만 두고 응답에 싣지 않는다.
- **대화 기록 없는 요청**: 프록시 요청은 호출 세션(또는 부모 세션) 프로젝트로 세고, 대화 기록 없는 `claude -p`는 호출 봇, 작업공간 이름에 "헤드리스"를 붙인다.
- **출처표**: 세션을 모르는 옛 요청은 `~/.local/share/cct-attribution/<이름>/attribution.jsonl`(`--sources-dir`로 변경)이 있으면 출처와 호출 봇 각각의 근거 등급(실측, 추정, 모름)과 함께, 없으면 "대화 기록 없음"과 도구 이름을 보인다. 줄당 요청 하나(`key` = `r:<request-id>`, `source`, `source_name`, `grade`, `bot`, `bot_grade`) 형식이다.

### 외부 서비스 기록

cct 계정 토큰을 쓰는 외부 서비스(예: 메모리 서버의 claude CLI) 사용도 `~/.claude/cct-services/<이름>/`(`<이름>` `[a-z0-9_-]{1,32}`, 폴더 `700`, 파일 `600`, 대시보드 `--services-dir`로 변경)에 아래 둘을 남기면 계정에 귀속되고 "출처" 막대에 `<이름> · 서비스`로 보인다.

- **`projects/**/*.jsonl`**: Claude Code 대화 기록 형식으로, 최상위 `type`, `timestamp`, `sessionId`, `requestId`, `uuid`, `isApiErrorMessage`, `error`, `model`, `costUSD`, `cwd`, `gitBranch`, `quotaLimits`(내부 `rateLimitType`, `resetsAt`)와 `message`의 `id`, `model`, `usage`만 허용한다. 본문(`content`, `toolUseResult`, `aiTitle` 등)은 제외하고 줄 순서와 결정적 사본을 유지한다.
- **`sessions.jsonl`**: `{"ts":<epoch>,"session_id":"<ID>","label":"<라벨>","origin":"svc:<이름>"}` 형식이며 `origin`이 폴더 이름과 다른 줄은 버린다. 라벨은 `assign.jsonl` 지정 기록(세션 시작 시각 기준) 우선, 없으면 `cct label-of` 대조로 정한다.

### 서비스 계정 지정

서비스가 `<이름>/auth/`(폴더 `700`)를 만들어 두면(cct는 미생성) `cct svc-use <이름> <라벨>`이나 대시보드 상단 `<이름>: <라벨>` 단추(편집 모드)로 계정을 지정한다.

- **`auth/token`(`600`)**: 지정 계정의 setup-token 한 줄을 같은 폴더 임시 파일 `.token.XXXXXX`에 쓴 뒤 `mv`로 원자적 교체한다. 서비스는 호출마다 읽으며 `--clear`는 파일을 지워 서비스 기본값으로 되돌린다.
- **`assign.jsonl`(`600`)**: 지정 시 `{"ts":<epoch>,"label":"<라벨>"}`, 해제 시 `{"ts":<epoch>,"label":null}`을 덧붙인다(토큰 미기록, 세션 귀속용).
- **상태 확인과 원칙**: `cct svc-ls`가 `auth/token`을 지갑과 대조해 `ok`(일치), `unmatched`(불일치), `unset`(미지정)을 표시한다. `cct add` 교체 시 자동 추종하지 않으므로 `unmatched`면 다시 지정하며, 사용률 기준 자동 전환은 없다.
- **429 폴백(선택, 기본 꺼짐)**: `cct svc-fallback <이름> on`(또는 단추 메뉴 "429 때 폴백 순서 적용")으로 켜면 `<이름>/fallback`(`600`, `on <켠 epoch>`)이 생긴다. 429 감지는 서비스 책임이며, 감시가 `cct svc-429 <이름> <라벨> <429 시각>`을 부른다.
  - 현재 지정 구간 보고일 때만(마지막 지정 라벨과 같고 그 토큰이 `auth/token`과 같으며 429 시각이 지정, 폴백 켠 시각 모두보다 30초 이상 뒤) 실패 라벨을 cct 폴백 막힘에 기록(cct 런과 공유, 백그라운드 프로브 1회로 초기화 시각 연장)하고 다음 계정으로 `auth/token`을 바꾸며 `assign.jsonl`에 `{"ts","label","reason":"rate_limit","from":"<실패 라벨>"}`을 남긴다. 모두 막히면 유지하며 초기화 뒤 자동 복귀하지 않는다.
- **직렬화와 기록 규칙**: 지정, 켜기, 폴백 전환은 cct 폴백 잠금 하나로 직렬화한다(서비스 폴더당 지갑 하나 전제). 같은 세션 ID는 `cct-sessions.jsonl` 사람 기록이 우선이며, 서비스 기록은 "기록 시작 시점"을 앞당기지 않고 어느 단계든 심볼릭 링크는 따라가지 않는다.
- **알려진 한계**: 지정 시작 30초 안 429는 옛 토큰 호출일 수 있어 무시하며, 반대로 옛 토큰 호출이 30초 뒤 429를 남기면 한 번 더 넘어갈 수 있다. 전환 직후 서비스 자체 폴백(다른 LLM 등)이 잠깐 받을 수 있고 시계가 크게 어긋나면 판정이 틀릴 수 있다.
  - 계정 상세는 조회 기간 하루 전 이후 시작한 서비스 세션만 본다(단일 호출 전제). `cct rename` 뒤 옛 라벨 줄은 따라가지 않는다(`cct-sessions.jsonl` 동일).

### 보안, 프로브 비용, 화면 미리보기

기본 `127.0.0.1` 바인드와 읽기 우선이며, 토큰 값은 화면, 응답, 로그 어디에도 나오지 않는다. 사용률 조회는 실제 API 호출이라 사용량을 조금 쓰며, 프록시를 방금 지난 계정은 응답 헤더 값을 바로 쓰고 다시 묻지 않는다. 모든 스크린샷은 픽스처(`--fake`) 데모이며 계정 라벨은 픽스처 중립 이름이다. 화면, 프로브 비용, 상시 실행, GPT, Grok, Antigravity 연동과 고지는 [dashboard/README.md](dashboard/README.md) 참고.

<details>
<summary>400px 모바일과 편집 모드 화면</summary>

![400px 모바일](dashboard/screenshots/mobile-400.png)

![편집 모드](dashboard/screenshots/write-mode-1400.png)

</details>

## 휴대성과 OSS 경계

실제 자격 증명은 저장소 밖 `~/.claude/tokens.env`(또는 `CCT_ENV_FILE`)에만 있다. 공개 저장소에는 실제 지갑이 없고 clone만으로 계정에 접근할 수 없다. `.gitignore`와 전역 ignore는 실수 방지용일 뿐 보안 경계가 아니므로 Git 추가 방지 책임은 사용자에게 있다.

다른 환경으로 옮길 때는 비밀번호 매니저의 보안 파일 전송 같은 암호화 경로를 쓴다.

```sh
mkdir -p ~/.claude
# 비밀번호 매니저에서 tokens.env를 ~/.claude/tokens.env로 복원
chmod 600 ~/.claude/tokens.env
cct doctor
```

평문 클라우드 동기화, 메신저, 이메일, Git 커밋으로 옮기지 않는다. 형식은 줄 단위 `CCT_TOKEN_<라벨>=<SETUP_TOKEN>`이며 `<SETUP_TOKEN>`은 자리표시자다.

## 저장, 백업, 잠금

- **원자적 교체와 백업**: `add`, `rm`, `rename`은 같은 폴더의 mode `600` 임시 파일과 `mv`로 교체하며, 변경 전 `tokens.env.bak`(mode `600`)을 만든다. 한 번의 백업만 유지되므로 장기 보관본은 별도의 암호화 저장소에서 관리한다.
- **잠금 직렬화 (`tokens.env.lock/`)**: 동시 변경을 직렬화한다. owner PID가 살아 있으면 epoch 나이와 무관하게 항상 busy이며, owner 형식이 유효하고 그 PID가 죽었을 때만 동일 owner 재확인 뒤 회수한다. epoch는 진단용 시각일 뿐 timeout이나 회수 조건이 아니며 `cct doctor`는 보고만 하고 수정하지 않는다.
- **트랜잭션과 되돌리기**: 활성 계정 삭제와 이름 변경은 지갑과 활성 파일을 한 트랜잭션으로 처리하고, 활성 기록 실패 시 검증된 백업으로 지갑을 되돌린다.

지갑 손상 시 모든 cct 변경 작업 종료를 확인한 뒤 백업을 복원한다.

```sh
cp ~/.claude/tokens.env.bak ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

## 위협 모델과 운영 보안

- **토큰 민감도**: setup-token은 비밀번호와 같은 민감도다. 노출 시 계정에서 폐기하거나 재발급한 뒤 `cct add <라벨>`로 교체한다.
- **평문 저장과 디스크 암호화**: 휴대성을 위해 평문 저장한다. mode `600`은 다른 로컬 사용자 일반 접근만 제한하며 관리자, 악성 코드, 손상 계정, 디스크 탈취는 못 막으므로 macOS FileVault, Linux 전체 디스크 암호화, Windows BitLocker 같은 at-rest 암호화를 함께 쓴다.
- **백업 보호**: `tokens.env.bak`도 같은 비밀이므로 백업, 스냅샷, 진단 자료에서 동일하게 보호한다.
- **외부 서비스 토큰 사본**: `~/.claude/cct-services/<이름>/auth/token`은 서비스(컨테이너 등)가 읽는 두 번째 평문 사본이다. 지갑과 같이 보호하고 미사용 시 `cct svc-use <이름> --clear`로 지운다.
- **원격 프록시와 `device_key`**: 원격 프록시는 토큰을 메모리에만 둔다(디스크 미기록). 설정의 `device_key`는 마스터에서 토큰을 받는 열쇠이므로 지갑처럼 보호하고, 유출 시 `cct proxy unpair <기기>` 뒤 받은 계정 토큰도 재발급한다. 마스터는 `127.0.0.1`에만 바인드하고 `tailscale serve --tcp`로만 노출한다(Funnel 금지).
- **WSL2 저장 위치**: Linux 홈 `~/.claude`에 둔다(`/mnt/c`는 `chmod 600` 약화 우려로 미사용).
- **토큰 노출 차단**: 공유 PC, 공개 CI, 셸 trace(`set -x`), 프로세스 인자, 로그에 노출하지 않는다. `status`, `doctor`는 토큰 출력이나 네트워크 검증을 하지 않는다.
- **만료와 서버 폐기**: 정상 운영 사건이며, cct는 OAuth refresh 보관이나 자동 재인증을 하지 않으므로 setup-token을 재발급한다.

## 설계상 제외 범위

- **제외 대상**: OAuth refresh 서비스, 오케스트레이터, 로드밸런서, GUI 아님
- **로컬 프록시**: 선택 기능, 사용자가 고른 전역 계정 공유 전용
- **자동 계정 선택 없음**: 사용률 기반 선택 없음, 429 때만 사용자 폴백 순서 적용
- **필수 의존 없음**: macOS Keychain, 별도 런타임 불필요

## 시험

테스트는 네트워크를 쓰지 않는다. 셸 테스트는 `mktemp` 임시 HOME과 가짜 `claude`로, 대시보드 테스트는 픽스처 모드로 돌아 실제 호출 0회다.

```sh
shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh
zsh -n cct.sh
bash tests/cct_test.sh all                     # 셸 동작 전체
uv run --with pytest pytest dashboard/tests -q # 대시보드 서버와 화면
uv run --with pytest pytest tests/proxy_test.py -q   # 로컬 프록시(가짜 upstream, 루프백만)
uv run --with pytest pytest tests/repo_test.py -q    # 리포 규칙(문서와 목록 일치, 공개 금지 항목)
```

- **통과 현황 (2026-12-07, macOS)**: 셸 1,392건 중 1,391건, 대시보드 171건, 프록시 19건 통과(실패 1건은 로그인 셸 PATH 변경 환경의 기존 `runtime` 묶음)
- **Windows 확인**: 작업 스케줄러 등록은 CI가 아닌 실기기 확인
- **CI 실행**: `.github/workflows/test.yml`이 push, PR마다 macOS, Ubuntu에서 정적 검사와 전체 테스트 실행
- **부분 실행**: `bash tests/cct_test.sh install`처럼 묶음 지정 가능

## 결정과 절충

- **대시보드의 cct 직접 호출**: `dashboard/server.py`는 지갑 해석과 사용률 조회를 파이썬으로 재구현하지 않고 `cct.sh`를 source한 셸로 실행한다. 조회 로직 단일화를 위해 호출당 셸 프로세스 비용을 감수한다.
- **대시보드 메모리 사본 (2026-12-29)**: DB 변경 칸만 다시 읽어 메모리에서 집계하고 어긋날 여지가 있으면 전부 버리고 다시 읽는다. DB에 요약 표를 두지 않아 불일치가 없는 대신 재시작 직후 첫 읽기에 2~4초 걸린다.
- **statusline 캐시 활용 (2026-09-25)**: setup-token은 사용률 조회 API를 못 쓰므로 Claude Code 캐시를 세션 훅 기록으로 계정에 연결한다.
- **폴백 헬퍼 `--settings` 전용 주입 (2026-11-27)**: `~/.claude/settings.json`에 걸면 cct 밖 claude까지 덮고, `--settings` 중복 시 Claude Code가 마지막 것만 쓰므로 사용자 설정과 하나로 합친다.
- **429 전용 자동 전환 (2026-11-27)**: 프롬프트 캐시 보존 원칙([계정 폴백](#계정-폴백))에 따르며, 401은 StopFailure 훅이 돌지 않아(0단계 실측) 강제 전환으로 다룬다.
- **헬퍼 첫 호출 뒤 3초 대기와 TTL 0 (2026-11-27)**: 429 때 Claude Code는 헬퍼를 다시 안 부르고 백그라운드 재호출 값을 다음 요청에 쓴다. TTL 0이면 요청마다 백그라운드 호출이 떠 3초 뒤 훅이 적은 새 계정을 읽어 첫 재시도부터 새 계정으로 간다(초기 TTL 1000은 429를 낸 요청이 직전 호출 1초 안이면 재호출이 빠져 옛 계정 재시도, 실측).
  - 절충: 강제 전환은 둘째 요청부터 적용되고, 요청마다 백그라운드 헬퍼가 3초 대기한다(응답 미차단).
- **기기별 로컬 프록시와 맥 마스터 단일 관리 (2026-12-07)**: 한도는 기기 간 공유되므로 기기별 계정 선택은 UI와 실제 한도를 갈라놓는다(기기별 독립 프록시에서 겪음). 마스터 한 곳만 전역 계정을 정하고 원격은 받기만 한다.
  - 원격 토큰 메모리 보관 대가로 마스터 없이 재시작한 원격 기기는 못 쓴다(기존 ssh `cct-token.sh`도 동일). 대화 기록 `requestId`와 upstream `request-id`가 같아(실측) 메시지 단위로 계정을 맞춘다.
- **"출처"의 실행 기기 기준과 프록시 구간 측정 (2026-12-08)**: `SSH_CONNECTION`은 SSH 셸에서 띄운 데몬(Orca 서버)이 물려받아 맥 실행 세션이 SSH 몫으로 찍혔고, tmux SSH 세션과 둘 다 새 pty에 같은 값을 가져 훅에서 구분 불가다. 이에 SSH 접속 기기는 세션 표 보조 표시로만 쓴다.
  - 프록시 구간은 "1%당 토큰" 추정 대신 응답 사용률 헤더 증가분을 API 환산 비용(캐시 쓰기 1h 단가) 가중치로 나눈다(관측 시각은 기록 시각에서 응답 시간을 뺀 값, 같거나 낮은 동시 요청 늦은 헤더 무시, 초기화 시각 변경 시 새 창). 한 계정 실측(오름 41회, 5회씩 8구간)에서 "1%당 가중치" 변동계수는 원토큰 합 0.26(단가 0.1배 캐시 읽기가 97% 차지), 비용 0.11-0.14였다.
- **Claude Code 플러그인 미채택 (2026-09-25)**: claude 실행 전 셸 시작 파일과 환경 변수를 바꿔야 해 플러그인 구조에 안 맞는다.

## 관련 프로젝트

- [smartthink](https://github.com/Bkankim/smartthink): 작업에 필요한 멘탈 모델 레퍼런스만 골라 Claude Code 세션을 무장시키는 플러그인([bkankim-plugins](https://github.com/Bkankim/bkankim-plugins) 마켓플레이스 설치)

## 라이선스

MIT - [LICENSE](LICENSE)
