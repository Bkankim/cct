# cct - 휴대용 Claude 계정 지갑

**한국어** · [English](README.en.md)

[![cct 대시보드](dashboard/screenshots/desktop-1400.png)](#대시보드-선택)

<sub>선택 기능인 [로컬 대시보드](#대시보드-선택) - 픽스처 데모이며 계정 라벨은 픽스처의 중립 이름이다. cct 자체는 셸 도구다.</sub>

여러 Claude 계정을 한 번씩 `claude setup-token`으로 인증해 장기 토큰을 로컬 지갑에 등록하고, 필요할 때 `cct <라벨>`로 직접 선택하는 셸 도구다. 지갑을 안전하게 옮기면 새 환경에서 계정마다 브라우저 OAuth 로그인을 반복하지 않고 Claude Code를 사용할 수 있다.

**macOS / Linux / WSL2에서 동작한다.** 프록시, 오케스트레이터, 로드밸런서가 아니다. 어떤 계정으로 시작할지는 사용자가 고르고, 그 계정이 429(사용량 초과)를 받았을 때 넘어갈 순서도 사용자가 정한다([계정 폴백](#계정-폴백)).

## 설치

스크립트를 확인한 뒤 설치하는 방식을 권장한다.

```sh
git clone https://github.com/Bkankim/cct.git
cd cct
bash install.sh
exec "$SHELL"
```

한 줄 설치도 가능하다. `curl | bash`는 원격 코드를 바로 실행하므로 먼저 내용을 확인하길 권장한다.

```sh
curl -fsSL https://raw.githubusercontent.com/Bkankim/cct/main/install.sh | bash
```

설치 프로그램은 `cct.sh`를 `~/.claude/cct.sh`에, 폴백 헬퍼 `cct-fallback.sh`를 그 옆(mode `700`, 런처보다 먼저)에 설치하고 Bash/Zsh 시작 파일에 `source` 줄을 추가한다. 지갑이 없을 때만 mode `600` 템플릿을 만들며, 재설치할 때 기존 `tokens.env`, 백업, 활성 라벨, 진행 중인 잠금/임시 파일을 덮어쓰지 않는다. Git ignore 규칙도 기존 사용자 설정을 유지하며 필요한 항목만 추가한다.

## 빠른 시작

신뢰할 수 있는 환경에서 계정별로 한 번 인증하고 setup-token을 등록한다.

```sh
claude auth login --claudeai  # 브라우저에 표시된 계정 확인
claude setup-token            # 발급된 값을 복사
cct add work                  # 숨김 입력에 붙여넣기

cct work                      # work 계정을 명시적으로 선택해 실행
cct personal                  # personal 계정으로 전환
```

`setup-token`은 장기 사용을 위한 현재 수단이지만 고정된 수명이나 영구성을 보장하지 않는다. 실제 수명과 정책은 바뀔 수 있으며, 만료·폐기·정책 변경 시 해당 계정에서 토큰을 다시 발급해 `cct add <라벨>`로 교체해야 한다.

## 명령

| 명령 | 동작 |
|---|---|
| `cct [claude 인자...]` | 활성(sticky) 라벨로 실행. 활성 라벨이 없으면 `CCT_DEFAULT_LABEL`(기본 `main`) |
| `cct <라벨> [claude 인자...]` | 해당 계정으로 실행하고 Claude 인자를 그대로 전달 |
| `cct run <라벨> [claude 인자...]` | `rm` 같은 예약어 라벨도 충돌 없이 실행 |
| `cct use <라벨>` | claude를 띄우지 않고 계정 전환. 활성(sticky) 라벨을 바꾸고, 이 기기가 로컬 프록시 마스터면 전 기기 전역 계정과 헬퍼 모드로 도는 실행 중 세션도 같은 계정으로 옮긴다. 그때 막힌 계정은 거부 |
| `cct active` | 현재 활성 라벨 표시 |
| `cct refresh` | 다른 터미널에서 바꾼 활성 라벨을 현재 셸에 반영 |
| `cct off` | 활성 상태와 현재 셸의 cct 인증 환경 해제 |
| `cct ls` / `cct list` | 등록 계정 목록 (토큰 값 미표시) |
| `cct add <라벨>` | setup-token 등록 또는 교체 (숨김 입력) |
| `cct rm <라벨> [--force]` | `[y/N]` 확인 후 계정 삭제 |
| `cct rename <기존> <새>` | 토큰은 그대로 두고 라벨만 변경 |
| `cct status` | 지갑 경로·mode·계정 수·활성/기본 라벨·Claude 버전 (오프라인) |
| `cct doctor` | 지갑·권한·백업·잠금·셸 상태를 `PASS/WARN/FAIL`로 진단 (오프라인) |
| `cct check [라벨]` | 실제 호출로 토큰 유효성 점검 |
| `cct fp [라벨]` / `cct who [라벨]` | 실제 호출의 계정 지문으로 중복 계정 점검 |
| `cct usage [--json] [라벨\|--all]` | 구독 5h/7d/7f 사용률과 리셋 시각 (프로브 약 33토큰). `--json`은 라벨당 JSON 한 줄(NDJSON) |
| `cct label-of < 토큰` | stdin으로 받은 토큰이 지갑의 어느 라벨인지 라벨만 출력 (오프라인). 외부 서비스 기록을 계정에 귀속할 때 쓴다 |
| `cct svc-use <서비스> <라벨\|--clear>` | 외부 서비스가 쓸 계정을 지정·해제 (오프라인). 아래 "외부 서비스 기록"의 `auth/` 규약 |
| `cct svc-ls [--json]` | 계정 지정을 받는 서비스와 지금 지정된 라벨·상태(`ok`·`unmatched`·`unset`)·429 폴백 켜짐 여부 (오프라인) |
| `cct svc-fallback <서비스> on\|off` | 서비스가 429를 받으면 cct 폴백 순서의 다음 계정으로 넘어갈지 켜고 끈다 (오프라인, 기본 꺼짐) |
| `cct svc-429 <서비스> <라벨> <epoch>` | 서비스 쪽 감시가 그 라벨로 429를 받았다고 알린다. 켜져 있고 지금 지정 구간의 보고면 폴백 순서로 넘어간다 (프로브 1회) |
| `cct fallback [--json]` | 폴백 순서(포함·제외·막힘과 해제 시각)와 cct로 켠 실행 중 세션 (오프라인) |
| `cct fallback order <라벨>... \| --reset` | 준 라벨만 그 순서로 포함하고 나머지는 제외 / 이름순 전체 포함 |
| `cct fallback switch <라벨> <런ID>... \| --all` | 실행 중 세션을 그 계정으로 강제 전환 (캐시가 깨짐) |
| `cct fallback unblock <라벨>` | 막힘 해제 |
| `cct proxy [state [--json]]` | 로컬 프록시·전역 계정 상태 (선택 기능, 오프라인) |
| `cct proxy use <라벨>` | `cct use`와 같은 전환. 프록시 설정이 없어도 전역 상태를 쓰고, `CCT_STICKY=0`이면 활성 라벨만 건너뛴다 |
| `cct proxy pair <기기> --master <URL> --out <파일>` / `unpair <기기>` / `devices [--json]` | 원격 기기 키 발급·폐기·목록 |
| `cct proxy install` / `uninstall` | 이 기기 프록시 서비스 등록·해제 (macOS launchd, Linux systemd user) |
| `cct proxy restart` | 진행 중인 요청을 끊지 않고 새 코드로 교대 (macOS, Linux) |
| `cct proxy history [줄 수]` | 전역 계정 전환 이력 (JSONL, 기본 20줄, 최근 것이 아래) |
| `cct help` | 내장 도움말 |

라벨은 소문자 영문, 숫자, 밑줄만 허용한다: `[a-z0-9_][a-z0-9_]*`.<br>
서브커맨드 이름(`fallback`, `proxy` 포함)은 라벨로 새로 등록할 수 없다. 이전에 등록한 `fallback`·`proxy` 라벨은 `cct run <라벨>`로 실행한다.

**종료 코드**는 `0` 성공, `1` 실행 실패(계정·토큰 없음, 취소, 저장 실패, 무효 토큰, 막힌 계정으로 `fallback switch`, 실행 중이 아니라 건너뛴 런), `2` 사용법·라벨 형식 오류(`fallback order`의 미등록·중복 라벨 포함)다. 실행 명령(`cct`, `cct <라벨>`, `cct run`)은 claude의 종료 코드를 그대로 돌려준다. 예외는 넷이다. `cct doctor`는 FAIL이 있으면 `1`, `cct check`는 토큰이 없거나 등록된 계정이 0개면 `2`이고 전체 점검은 하나라도 문제면 `1`, `cct fp`·`cct who`·`cct usage`는 토큰 없음·응답 실패를 출력으로만 알리고 `0`이다. `cct label-of`는 일치 `0`, 불일치(지갑이 없거나 비어 있어도) `1`, 사용법 `2`, 지갑을 읽을 수 없음(심링크·일반 파일 아님) `3`이다. `cct svc-use`는 성공 `0`, 실패(라벨에 토큰 없음, 서비스에 `auth/`가 없거나 심링크, 쓰기 실패, 폴백 잠금 실패) `1`, 사용법·형식 오류 `2`다. `cct svc-fallback`도 같다(대상이 일반 파일이 아니면 `1`). `cct svc-429`는 처리함(전환·머묾·꺼짐·무시) `0`, 실패(지갑을 읽을 수 없음, 잠금·막힘 기록·토큰·지정 기록 쓰기 실패) `1`, 사용법·형식 오류 `2`다. `cct use`·`cct proxy use`는 성공·이미 그 계정 `0`, 실패(토큰 없음, 프록시 마스터에서 막힌 계정, 잠금·쓰기 실패, `cct use`의 `CCT_STICKY=0`) `1`, 형식 오류 `2`다. `cct proxy pair`는 이미 있는 `--out`이면 `1`, `unpair`는 등록 안 된 기기면 `1`, `install`은 uv를 못 찾거나 서비스 등록 실패면 `1`이다.

### 기본 동작과 환경 변수

`cct <라벨>`은 아래 동작을 기본으로 켜며, 각각 환경 변수로 바꿀 수 있다.

| 변수 | 기본 | 효과 |
|---|---|---|
| `CCT_STICKY` | `1` | 선택한 계정을 현재 셸과 활성 파일(mode `600`)에 기억해 이후 `claude`와 새 터미널도 같은 계정을 쓴다. `0`이면 저장하지 않는다 |
| `CCT_ACTIVE_FILE` | `tokens.env` 옆 `cct-active` | 활성 라벨 파일 경로 |
| `CCT_DEFAULT_LABEL` | `main` | 활성 라벨이 없을 때 쓰는 라벨 |
| `CCT_SKIP_PERMS` | `1` | claude를 `--dangerously-skip-permissions`로 실행 |
| `CCT_CLAUDE_FLAGS` | 없음 | claude에 추가로 넘길 플래그 (공백 구분) |
| `CCT_DISABLE_WEB_FEATURES` | `1` | Advisor·에러 리포팅 등 비필수 웹 호출 차단. 자동업데이트와 기능 플래그 평가는 유지 |
| `CCT_FIX_ONBOARDING` | `1` | env 토큰으로 실행할 때 로그인 마법사가 뜨지 않도록 Claude 설정의 `hasCompletedOnboarding`을 보정. 파일이 없거나 symlink·깨진 JSON이면 건드리지 않고 mode를 유지 |
| `CCT_GJC_WARN` | `1` | gjc(가재코드)에 저장된 anthropic 자격증명이 env 토큰보다 우선할 때 경고만 출력 (삭제하지 않음) |
| `CCT_FALLBACK_SCRIPT` | `~/.claude/cct-fallback.sh` | 폴백 헬퍼 경로. 없거나 실행할 수 없으면 경고 한 줄 뒤 폴백 없이 예전 방식으로 실행 |
| `CLAUDE_CODE_API_KEY_HELPER_TTL_MS` | `0` (cct가 띄운 claude에만) | Claude Code의 헬퍼 재호출 간격. `0`이면 요청마다 뒤에서 다시 부른다. 0보다 크게 두면 429 뒤 재시도가 옛 계정으로 갈 수 있어 실행 때 경고한다 |
| `CCT_FALLBACK_DEBUG` | `0` | `1`이면 `<지갑>.fallback/debug.log`에 라벨·시각·사유만 남긴다 (토큰 없음) |
| `CCT_TOKEN_LOG` | 지갑 옆 `cct-token-log.jsonl` | `cct-token.sh` 장부 경로. `off`면 남기지 않는다. 5MB를 넘으면 `.1`로 한 세대만 돌린다 |
| `CCT_PROXY` | `1` | `0`이면 로컬 프록시가 있어도 쓰지 않는다(직결 + 헬퍼) |
| `CCT_PROXY_CONFIG` | `~/.claude/cct-proxy.json` | 로컬 프록시 설정 경로. 파일이 없으면 프록시 관련 동작이 모두 꺼진다 |

- 이미 열린 터미널은 다른 터미널의 전환을 자동으로 따라가지 않는다. 그 셸에서 `cct refresh`를 실행한다.
- 계정을 적용·해제할 때 `CLAUDE_CODE_OAUTH_TOKEN`과 함께 `ANTHROPIC_OAUTH_TOKEN`도 같은 값으로 export·해제해, env를 상속하는 다른 도구(gjc, aside 등)도 활성 계정을 따라간다.
- 웹 호출 차단에 쓰는 `DISABLE_ERROR_REPORTING` 등은 범용 변수명이다. 같은 변수를 직접 쓰고 있었다면 `cct off`, 활성 계정의 `cct rm`, 활성 라벨이 없을 때의 `cct refresh`, opt-out이 그 셸에서 해제하고, `cct <라벨>`은 `1`로 덮어쓴다.<br>
  `DISABLE_TELEMETRY`는 export하지 않는다. 활성 계정을 현재 셸에 적용하는 경로(셸 시작, `cct <라벨>`, `cct use`, `cct refresh`, 활성 라벨의 `cct add`)는 이 값을 지우고, `CCT_STICKY=0`은 자식 claude에서만 뺀다.<br>
  Claude Code 2.1.330은 이 값을 "기능 플래그 평가 끔"으로 읽어 플래그를 기본값으로 쓰고, 원격에서 시작한 세션 인수를 막는다. 한 번만 끄려면 `DISABLE_TELEMETRY=1 claude ...`처럼 claude 앞에 붙인다(2026-11-23). 자동업데이트를 끄려면 `DISABLE_AUTOUPDATER=1`을 직접 지정한다. cct는 이 변수를 읽거나 쓰지 않는다.
- env 상속 대신 명령값 시크릿을 받는 도구에는 설치기가 함께 놓는 `~/.claude/cct-token.sh`(mode `700`)를 쓴다. 활성 계정의 setup-token을 stdout으로만 출력하고, 활성 계정·토큰이 없으면 출력 없이 비제로 종료한다. 예: aside `models.json`의 `"apiKey": "!<홈경로>/.claude/cct-token.sh"`는 호출 시점의 활성 계정을 따라간다.<br>
  토큰을 내줄 때마다 지갑 옆 `cct-token-log.jsonl`(mode `600`)에 시각·라벨·출처(`local` 또는 `ssh:<접속한 쪽 IP>`)·부른 프로그램 이름을 한 줄 남긴다. 토큰 값은 적지 않는다. 대시보드는 이 장부로 cct 밖에서 쓴 사용량을 출처별로 추정한다. aside는 세션을 시작할 때와 끝난 뒤 메모리 정리 때만 토큰을 받고 같은 세션의 다음 턴에서는 받지 않아(2026-11-29 실측), 장부는 요청 수가 아니라 활동 시점을 알려 준다.

## 계정 폴백

cct로 켠 Claude Code 세션이 지금 계정에서 429(사용량 초과)를 받으면, 세션을 끄지 않고 폴백 순서상 다음 계정으로 넘어간다. 켜고 끄는 옵션은 없다.

- **계기는 429뿐이다.** 계정 전환은 프롬프트 캐시를 깬다. 그래서 리셋 시각이 지나도, 앞 순서 계정이 비어도, 사용률이 높아도 켜진 세션을 옮기지 않는다. 401(토큰 폐기)도 자동으로 옮기지 않는다.
- **다음 계정**은 그 시점의 폴백 목록 맨 앞부터 보고, 포함이고 막히지 않았고 토큰이 있으며 실패한 계정과 토큰이 다른 첫 계정이다. 모든 후보가 막히면 지금 계정에 머문다.
- **폴백 목록**은 하나다. 기본은 지갑의 모든 계정을 라벨 이름순으로 둔 것이고, 첫 실행 때 그 목록을 파일로 고정한다. 새로 `cct add`한 계정은 목록 끝에 포함된다. `cct fallback order` 또는 대시보드의 "폴백 설정"으로 빼거나 순서를 바꾼다. 바꿔도 켜진 세션은 바로 옮기지 않고, 그 세션이 다음에 429를 받을 때 그 시점의 목록을 쓴다.
- **막힘**: 429를 받은 계정은 30분 막힘으로 적고, 뒤에서 `cct usage --json` 프로브 1회로 거부된 창의 리셋 시각까지 늘리거나(프리미엄 모델만 막혔으면 7d 리셋) 거부가 없다고 확인되면 지운다. 확인은 프리미엄 프로브가 200이고 7d 창 상태가 보일 때다. 프로브가 실패했거나 7d 창이 빠졌으면 막힘을 그대로 두고, 그 막힘은 30분 만료로 풀린다. `cct add`로 토큰을 바꾸거나 `cct fallback unblock`으로 지울 수 있다. 시작 라벨이 막혀 있으면 경고 뒤 목록의 첫 사용 가능 계정으로 시작한다.
- **강제 전환**: `cct fallback switch <라벨> <런ID>...|--all` 또는 대시보드 활성 카드의 "강제 전환"으로 실행 중 세션을 원하는 계정으로 옮긴다. 표시 뒤 첫 요청은 옛 계정으로 가고 둘째 요청부터 새 계정으로 간다.
- **재개**: 라벨 없이 `cct --resume <세션ID>`(또는 `--resume=<ID>`, `-r <ID>`)로 열면 `cct-sessions.jsonl`에서 그 세션의 마지막 계정으로 시작한다. 이 복원은 그 실행에만 적용되고 sticky 활성 계정과 셸 환경은 바꾸지 않는다. 라벨을 직접 주면 그 라벨이 이긴다. `-c`와 ID 없는 `--resume`은 복원하지 않는다.
- **범위**: 상태는 cct 실행(런)마다 따로다. 한 런이 넘어가도 다른 런은 따라가지 않는다. cct 밖에서 켠 claude와 세션 안에서 띄운 자식 도구(`claude -p`, gjc, aside)는 시작 계정을 그대로 쓴다.

동작 방식: cct는 claude를 띄울 때 `--settings`로 `apiKeyHelper`(`cct-fallback.sh helper`)와 `StopFailure` 훅(`cct-fallback.sh stopfail`)을 붙인다. `~/.claude/settings.json`에는 아무것도 더하지 않는다. 사용자가 `--settings`를 주면(인자·`CCT_CLAUDE_FLAGS`, JSON 문자열·파일 경로) 하나로 합쳐 넘기고, 그 안에 `apiKeyHelper`가 이미 있으면 경고 뒤 폴백 없이 그것을 따른다. 런 ID(`CCT_RUN_ID`), 지갑 경로, 헬퍼 TTL은 claude 프로세스에만 넘기고 사용자 셸에는 export하지 않는다.

상태는 지갑 파일 옆 `<지갑>.fallback/`(디렉터리 `700`, 파일 `600`)에 있다. `order`(한 줄에 라벨 하나, 제외는 `-라벨`), `blocked`(라벨·해제 시각·사유·기록 시각·토큰 지문 sha256 앞 12자·기록 ID), `renames`(`--resume` 복원이 옛 이름을 새 이름으로 따라가게 남기는 rename 기록), `runs/<런ID>`(지금 계정·이력·claude PID·폴더)와 claude에 `--settings`로 넘기는 `runs/<런ID>.settings.json`이다. 설정 JSON은 argv에 싣지 않는다(사용자 설정의 `env` 같은 값이 프로세스 목록에 보이지 않게). 토큰 값은 어떤 상태 파일에도 쓰지 않는다. 죽은 런 파일은 하루 뒤 `cct <라벨>`·`cct fallback` 때 정리된다.

알려진 한계:

- cct를 업데이트하기 전에 켠 세션은 폴백이 안 된다. `cct --resume <ID>`로 한 번 다시 연다.
- 429를 받은 그 턴은 실패로 끝난다. 다시 보내면 새 계정으로 간다.
- 강제 전환은 표시 뒤 첫 요청이 옛 계정으로 간다.
- 401(토큰 폐기)은 자동 전환하지 않는다. Claude Code가 헬퍼를 간격을 늘려 계속 다시 부르므로 강제 전환으로 옮긴다.
- 429와 강제 전환이 몇 초 안에 겹치면 실패 계정을 잘못 짚어 한 번 더 전환할 수 있다(막힘은 프로브가 바로잡는다).
- 헬퍼 모드에서 시작 화면은 "API Usage Billing"으로 나온다. 요청은 구독 한도(429)를 따른다.
- 헬퍼 재호출 방식은 Claude Code 문서에 없는 동작이다(2.1.332 실측, [docs/fallback-spike.md](docs/fallback-spike.md)). 버전이 바뀌면 3초 지연의 효과가 달라질 수 있다.

## 로컬 프록시 (선택)

여러 기기의 런타임이 한 전역 계정을 쓰게 하는 선택 기능이다. 대시보드의 "이 계정으로 전환"이나 `cct use <라벨>`로 전환하면 프록시를 거치는 모든 런타임(맥과 다른 기기)이 세션 재시작 없이 다음 요청부터 그 계정을 쓴다. 설치하지 않으면 아래 동작은 모두 꺼지고 cct는 위 "계정 폴백" 방식(직결 + 헬퍼)으로 돈다.

```sh
cct proxy install                  # 이 맥에 마스터 겸 로컬 프록시 등록 (launchd, KeepAlive)
cct use work                       # 활성 계정 + 전 기기 전역 계정 전환 (cct proxy use 도 같다)
cct proxy state                    # 전역 계정·버전·기기별 적용 상태
```

- **구조.** 기기마다 `cct-proxy.py`(표준 라이브러리만, `uv run --script`)가 `127.0.0.1:8781`에서 돈다. 런타임은 `ANTHROPIC_BASE_URL`로 자기 기기 프록시를 본다. 프록시는 들어온 요청의 `Authorization`만 전역 계정 토큰으로 바꿔 `api.anthropic.com`에 넘기고, 응답은 받는 대로 흘려보낸다.
- **마스터.** 맥 프록시가 마스터를 겸한다(`127.0.0.1:8782`). "지금 어느 계정"은 지갑 옆 `<지갑>.fallback/proxy`(epoch·version·라벨) 한 곳에만 있다. 원격 기기 프록시는 마스터로 나가는 long-poll로 라벨과 토큰 집합을 받아 메모리에만 든다. 마스터가 없으면(맥 잠듦) 마지막 계정으로 계속 돌고, 못 하는 것은 전환뿐이다.
- **429.** 프록시가 받은 응답이 429면 클라이언트에 아무것도 보내기 전에 폴백 순서상 다음 계정으로 같은 요청을 다시 보낸다(그 턴이 실패하지 않음). 그리고 마스터에 보고해 막힘(위 폴백과 같은 기록·프로브)을 적고 전 기기의 전역 계정을 다음 계정으로 맞춘다. 요청이 떠 있는 동안 전역 계정이 이미 다른 계정으로 바뀌었으면 폴백 순서가 아니라 그 계정으로 다시 보낸다(방금 고른 계정을 늦은 429가 밀어내지 않음). 계정 쿼타 소진으로 보는 429는 `anthropic-ratelimit-unified-*-status`가 `rejected`인 응답뿐이다. 쿼타 헤더 없는 429(예: Claude Code 신원 없이 OAuth 토큰으로 부른 요청을 upstream이 `rate_limit_error`로 거부)는 막지도 넘기지도 않고 그대로 돌려준다.
- **들어오는 인증.** 지갑 토큰(토큰 교체 뒤 24시간까지 옛 토큰 포함)이나 그 기기의 `client_key`일 때만 받는다. `sk-ant-api…` API 키는 바꾸지 않고 그대로 넘긴다(그 키 주인의 과금). 그 밖은 401.
- **고정 계정 통과.** `http://127.0.0.1:8781/_cct/pass`를 base URL로 쓰면 들어온 지갑 토큰을 바꾸지 않고 넘긴다. `cct svc-use`로 계정을 지정한 서비스는 이 경로로 지정 계정을 유지한다(전역 전환을 따르지 않음).
- **cct 실행.** 프록시 healthz가 응답하면 `cct`·`cct <라벨>`은 claude에 `ANTHROPIC_BASE_URL`을 넘기고 헬퍼를 붙이지 않는다(계정은 전역 설정). 응답이 없으면 예전 방식으로 시작한다. 활성 계정을 셸에 적용하는 경로(셸 시작, `cct use`, `cct refresh`)도 프록시가 살아 있으면 `ANTHROPIC_BASE_URL`을 export해 그 셸에서 띄우는 claude·gjc·`claude -p`도 프록시를 탄다. 지울 때는 cct가 넣은 값(`CCT_PROXY_URL` 표식과 같은 값)만 지운다.
- **원격 기기.** 맥에서 `cct proxy pair <기기> --master http://<맥 테일넷 이름>:8782 --out <파일>`로 기기 키와 `client_key`가 든 설정을 만들고, 그 기기 `~/.claude/cct-proxy.json`으로 옮긴다. 맥은 `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`로 마스터를 테일넷에 연다. Windows는 `uv run --script cct-proxy.py install-task`(로그온 시 시작, 죽으면 다시 띄움). 원격 런타임은 `client_key`를 apiKey로, `http://127.0.0.1:8781`을 base URL로 쓴다.
- **요청 로그.** `~/.claude/cct-proxy-log.jsonl`(mode `600`)에 시각·라벨·토큰 지문·기기·경로(쿼리 없음)·request-id·모델·usage(캐시 쓰기는 합과 1시간 몫)·응답 사용률·응답 시간·클라이언트 종류를 남긴다. 토큰 값과 본문은 없다. 클라이언트 종류는 요청 헤더에서 뽑은 짧은 값뿐이다: Claude Code(`User-Agent: claude-cli/<버전> (external, <진입점>)`와 `x-claude-code-session-id`)는 `cc:<진입점>`(`cli`, `sdk-cli` = `claude -p`, `orca` 등), Claude CLI UA를 흉내 내지만 세션 헤더가 없는 도구(실측은 gjc. Aside 헤더는 실측하지 않았다)는 `cc-compat` 하나, 그 밖은 UA 첫 제품 이름. UA 원문과 버전은 적지 않는다. Claude Code가 보낸 세션 ID(`sid`)와 부모 세션 ID(`parent`, 아래)는 적는다. 원격 줄은 마스터로 모인다. 대시보드는 이 로그를 request-id로 대화 기록과 맞춰 메시지를 실제로 보낸 계정과 실행 기기에 귀속하고, 대화 기록이 없는 요청(원격 기기, aside 등)은 `<기기>[ · <도구>]` 몫으로 보인다. 프록시 설정이 있으면 statusline 캐시는 쓰지 않고 응답 사용률 헤더로 사용률을 갱신한다(요청이 뜸해도 같다).
- **요청이 실패한 이유.** 실패한 요청의 줄에는 오류 종류(`err`)를 함께 적는다: upstream 연결 실패 `connect:<예외 이름>`, 응답 도중 upstream이 끊음 `upstream_closed:<예외 이름>`, 부른 쪽이 끊음 `client_closed`, 그 밖은 API가 준 오류 종류(`overloaded_error` 등). 오류 메시지 본문은 적지 않는다. 대시보드의 `전역` 메뉴에 최근 24시간 실패가 종류별로 보인다(`client_closed`는 실패가 아니라 뺀다).
- **서비스 로그.** macOS는 `~/Library/Logs/cct-proxy.log`, Linux는 journal(교대용 임시 프로세스는 `<설정>.standby.log`)에 시작·종료(pid, 코드 지문 `build`), 전역 계정이 바뀐 때와 사유, 예상 못 한 예외가 시각과 함께 남는다. 클라이언트가 연결을 끊은 것은 남기지 않는다(요청 로그의 `client_closed`로만).
- **전환 이력.** 전역 계정이 바뀔 때마다 `<지갑>.fallback/switches.jsonl`(mode `600`, 마지막 1000줄)에 시각, 전후 라벨, 사유(`use`, `rate_limit`, `wallet`, `init`), 시킨 쪽(`cli`, claude 세션 안에서 바꾸면 `session`과 그 세션 ID, `dashboard`, 429 보고면 `proxy`)을 남긴다. `cct proxy history`로 본다.
- **재시작.** `cct proxy restart`는 새 코드로 임시 프로세스를 먼저 띄워 새 요청을 받게 하고, 옛 프로세스가 하던 요청을 끝내면(최대 30분) 서비스 관리자가 새로 띄운 뒤 임시를 내린다. 지금 도는 판이 이 교대를 모르면(healthz `caps`에 `drain` 없음) 아무것도 하지 않고 `1`로 끝난다. Windows에는 없다. `launchctl kickstart -k`나 `systemctl restart`도 신호를 받으면 하던 요청을 기다리지만, 서비스 관리자가 정한 시간(launchd 기본 20초)이 지나면 끊기고 그동안 새 요청을 받지 못한다.
- **부모 세션.** claude 세션의 Bash에서 띄운 `claude -p`는 대화 기록을 안 남기기도 해서(`--no-session-persistence`) 어느 세션이 불렀는지 알 수 없었다. 그래서 세션 훅이 그 세션의 Bash 환경에서 base URL을 `http://127.0.0.1:8781/_cct/from/<세션 ID>`로 바꾼다(`CLAUDE_ENV_FILE`). 프록시는 이 부분을 떼어 로그의 `parent`에만 적고, upstream에는 원래 경로만 보낸다. 직결로 가는 호출은 이 URL을 쓰지 않으므로 표시도 나가지 않고, `ANTHROPIC_CUSTOM_HEADERS`는 건드리지 않는다. cct가 넣은 로컬 프록시 URL을 쓰는 세션에서, 도는 프록시가 이 경로를 안다고 healthz로 알릴 때만(`caps`의 `from`) 붙인다. 한계: Bash를 거치지 않는 호출(MCP 서버, 훅)과 base URL을 스스로 정하는 도구는 부모를 알 수 없다.
- **전환은 하나.** `cct use`, `cct proxy use`, 대시보드 카드의 "이 계정으로 전환", 프록시 띠 메뉴는 모두 같은 전환이다. 폴백 잠금 하나 안에서 전역 계정(version+1, 사유 `use`)을 바꾸고, 헬퍼 모드로 도는 실행 중 세션(프록시가 죽었을 때 켠 세션)에 강제 전환을 표시한 뒤, 활성(sticky) 라벨을 쓴다. 막힌 계정이면 아무것도 바꾸지 않는다. 마스터 판정은 설정 파일이 있고 `"master"`가 `"local"`이거나 없을 때다(`cct-proxy.py`와 같은 기본값). 원격 기기와 프록시 미설치 기기에서는 예전처럼 활성 라벨만 바꾼다. 프록시 프로세스가 죽어 있어도 상태 파일은 쓰고(다시 뜨면 그 계정으로 돈다) 그 사실을 알린다. 명령은 프록시가 새 계정을 적용한 뒤에 답한다. 그래서 답을 본 뒤 시작한 요청은 새 계정으로 간다. 기다림은 최대 5초쯤이고, 그때까지 프록시나 연결된 다른 기기가 적용하지 못했으면 그 사실을 알린다(종료 코드는 그대로 `0`). `cct <라벨>` 실행은 전역 계정을 옮기지 않는다(스크립트·서비스가 자주 불러 계정이 흔들리지 않게).
- **폴백과 수동 전환.** 수동 전환 뒤에 늦게 도착한 옛 계정의 429 보고는 그 계정만 막고 전역 계정을 옮기지 않는다. 새로 고른 계정의 429라도 전환 전 version으로 보고된 것은 버린다. 다음 429부터는 폴백 순서를 따른다.
- **끊긴 요청.** 본문을 보내다 끊긴 요청은 upstream에 보내지 않는다(400). 본문이 30초 동안 오지 않거나 전체 10분을 넘어도 같다. 응답 첫머리에서 클라이언트가 끊으면 입력 usage가 실린 첫 이벤트까지만(비스트림이면 남은 본문까지, 최대 30초) 읽어 요청 로그에 남기고 upstream 연결을 닫는다.
- **끄기.** `cct proxy uninstall`(서비스 해제, 설정은 `.bak`), 셸 하나만 끄려면 `export CCT_PROXY=0` 뒤 `cct refresh`.

알려진 한계:

- 원격 프록시가 재시작됐는데 마스터가 없으면 토큰이 없어 요청을 받지 못한다(503). 맥이 돌아오면 바로 회복한다.
- 프록시가 재시작된 뒤에는 토큰 교체 전 옛 토큰으로 시작한 세션이 401을 받는다. 세션을 다시 연다.
- 셸을 연 뒤 프록시를 영구히 지우면 그 셸의 그냥 `claude`는 연결에 실패한다. `cct refresh` 또는 새 셸.
- Linux systemd 서비스는 실기기에서 실측하지 않았다.
- 전환이 닿지 않는 런타임: `cct svc-use`로 지정한 서비스(지정 계정 유지), 프록시를 거치지 않고 토큰을 이미 받아 든 도구(프록시 전에 연 셸이나 `CCT_PROXY=0` 셸에서 띄운 gjc·`claude -p` 등, `cct refresh` 또는 재시작 뒤 바뀜). 대시보드는 전환 뒤 이 안내를 토스트와 프록시 띠 메뉴에 보여 준다.

## 대시보드 (선택)

`dashboard/`에 지갑 상태를 한 화면에서 보는 로컬 웹 대시보드가 있다. 계정별 5h/7d/7f 사용률과 리셋 시각, GPT·Grok·Antigravity 구독 사용량, GPT·Antigravity 요청의 프로젝트별·모델별 API 환산과 부른 봇, 작업공간마다 세 서비스를 합친 비용, 로컬 토큰·비용 집계를 보여주고, `cct doctor` 진단은 문제가 있을 때만 보인다. 빌드 도구·외부 리소스 없이 바닐라 HTML/CSS/JS와 표준 라이브러리 파이썬 서버로만 돈다.

```sh
uv run --script dashboard/server.py --port 8790          # 실지갑
uv run --script dashboard/server.py --fake --port 8799   # 픽스처 모드(실프로브 0회)
```

계정 카드를 누르면 그 계정의 상세(창 구간별 사용률, 한도 도달 시각, 세션·요청별 토큰과 API 환산 비용, 모델·프로젝트별 비중, 어디서 썼는지)가 열린다. 카드와 상세의 "어디서" 막대는 창 사용률을 기록 전 몫, 실행 기기별 몫, `cct-token.sh` 장부로 추정한 출처(장부 추정), 그 외(웹·앱·cct 밖)으로 나눈다. "어디서"는 요청을 실행한 기기다(로컬 별칭 표 `~/.claude/cct-device-names.json`이 있으면 그 별칭). 로컬 프록시 기록이 있는 구간은 응답 사용률 헤더가 오를 때마다 그 증가분을 직전 오름 뒤 끝난 요청의 기기·도구에 API 환산 비용 비율로 나눈 측정값(실선)이고, 그 전 구간은 이 맥 로그 토큰을 1%당 토큰으로 나눈 추정(빗금, "(추정)")이다. 이 맥 대화 기록의 세션은 SSH로 조작했어도 이 맥 몫이고, 세션 표에 "SSH 표시 <기기>"로만 보인다. 5h 한도가 없는 요금제(최근 조회에 5h 창이 없는 계정)는 7일 창으로 나누고 카드에 요금제 배지를 붙인다. 계정 구분은 설치기가 `~/.claude/settings.json`의 SessionStart에 등록하는 `~/.claude/cct-session-hook.sh`가 담당한다. `cct`로 띄운 세션마다 `{시각, 세션ID, 라벨, 접속 출처}` 한 줄을 `~/.claude/cct-sessions.jsonl`(mode `600`)에 남기고, 토큰과 대화 내용은 적지 않는다. 등록을 원하지 않으면 `CCT_NO_SESSION_HOOK=1 bash install.sh`. 상세 화면에 계정의 월 구독료를 넣으면 이번 달 API 환산 비용이 구독료의 몇 배인지 보여 준다. 세션이 돌고 있는 계정의 사용률은 Claude Code가 응답마다 갱신하는 statusline 캐시(`~/.claude/orca-usage-cache.json`)에서 읽어 자동 반영하므로 조회 호출이 없다. 로컬 프록시 설정이 있으면 이 캐시는 쓰지 않는다(세션 시작 라벨이 실제 계정과 다를 수 있다). 같은 창(같은 리셋 시각)에서 이미 아는 값보다 낮은 캐시 값은 낡은 값으로 보고 버린다. 사용률 기록에는 출처(`probe` 직접 조회, `proxy` 응답 헤더, `statusline` 캐시)를 함께 남긴다. 이 맥에서 `cct`로 실행한 세션과 로컬 프록시를 거친 요청(다른 기기 포함)이 계정별로 나뉘고, 웹·앱 등 프록시 밖 사용은 사용률로만 보인다. 측정 구간의 한계: 사용률 헤더는 1% 단위라 오름 하나에 앞 구간의 소수점 몫이 섞이고(경계당 1%p 이하), 오름 구간에 프록시 요청이 하나라도 있으면 그 구간의 프록시 밖 사용(웹·앱)도 그 요청들 몫이 된다. 오름 구간에 끝난 요청이 하나도 없을 때만 그 증가분이 바깥으로 간다.

**프로젝트 이름.** 계정 상세의 "프로젝트별"과 세션 표는 폴더 전체 경로로 묶고 사람이 알아보는 이름으로 보인다. 하위 폴더는 그 리포나 작업공간 한 줄로 모이고, 끝 이름이 같은 다른 리포는 따로 나온다. 봇이나 작업공간에서 시작한 세션은 도중에 폴더를 옮겨도 그 봇과 작업공간 몫이다. Orca(여러 에이전트를 돌리는 IDE)를 쓰면 `~/.orca`(`--orca-dir`로 변경)를 읽기만 해서 봇 이름, 작업 이름, 워커를 띄운 봇을 함께 보이고, 본 이름은 대시보드 DB에 남겨 지워진 뒤에도 "(지워짐)"으로 보인다. Orca가 없으면 경로만으로 이름을 만든다. 폴더 전체 경로는 로컬 DB(`600`)에만 두고 응답에는 싣지 않는다. 대화 기록이 없는 프록시 요청은 부른 세션(또는 부모 세션)의 프로젝트로 세고, 대화 기록을 안 남긴 `claude -p`는 부른 봇이나 작업공간 이름에 "헤드리스"를 붙인다. 세션을 모르는 옛 요청은 출처표가 있으면 출처별로 근거 등급(실측, 추정, 모름)과 함께 보이고, 없으면 "대화 기록 없음 · <도구>"로 적는다. 출처표는 `~/.local/share/cct-attribution/<이름>/attribution.jsonl`(`--sources-dir`로 변경)이고, 한 줄에 요청 하나(`key` = `r:<request-id>`, `source`, `source_name`, `grade`, `bot`, `bot_grade`)다. 출처의 등급과 부른 봇의 등급은 따로 보인다.

**외부 서비스 기록.** cct 계정 토큰을 쓰는 서비스(예: 메모리 서버가 띄우는 claude CLI)의 사용도 실제 토큰으로 그 계정에 귀속할 수 있다. 서비스 쪽이 `~/.claude/cct-services/<이름>/`(`<이름>`은 `[a-z0-9_-]{1,32}`, 폴더 `700`·파일 `600`)에 두 가지를 쓰면 대시보드(`--services-dir`로 경로 변경)가 함께 읽고, "어디서" 막대에 `<이름> · 서비스`로 따로 보인다.

- `projects/**/*.jsonl`: Claude Code 대화 기록 형식. 남겨도 되는 키는 최상위 `type`, `timestamp`, `sessionId`, `requestId`, `uuid`, `isApiErrorMessage`, `error`, `model`, `costUSD`, `cwd`, `gitBranch`, `quotaLimits`(안은 `rateLimitType`, `resetsAt`)와 `message`의 `id`, `model`, `usage`뿐이다. 본문(`content`, `toolUseResult`, `aiTitle` 등)은 넣지 않는다. 줄 순서는 원본을 지키고 같은 원본에서는 늘 같은 사본을 만든다.
- `sessions.jsonl`: `{"ts":<epoch>,"session_id":"<ID>","label":"<라벨>","origin":"svc:<이름>"}`. `origin`이 자기 폴더 이름과 다른 줄은 버린다. 라벨은 아래 `assign.jsonl`의 지정 기록(세션 시작 시각 기준)이 있으면 그것으로, 없으면 `cct label-of`로 토큰을 대조해 정한다.

**서비스 계정 지정.** 서비스가 cct 계정을 고정값이 아니라 cct에서 고른 계정으로 쓰게 할 수 있다. 서비스 쪽이 `<이름>/auth/`(폴더 `700`)를 만들어 두면 지정을 받는다는 뜻이고, cct는 이 폴더를 만들지 않는다. `cct svc-use <이름> <라벨>` 또는 대시보드 상단의 `<이름> · <라벨>` 버튼(편집 모드)으로 고른다.

- `auth/token`(`600`): 지정한 계정의 setup-token 한 줄. 같은 폴더의 임시 파일 `.token.XXXXXX`에 쓴 뒤 `mv`로 바꾼다. 서비스는 호출마다 이 파일을 읽는다. `--clear`는 이 파일을 지운다(서비스 자기 기본값으로 돌아감).
- `assign.jsonl`(`600`): 지정할 때마다 `{"ts":<epoch>,"label":"<라벨>"}`, 해제할 때 `{"ts":<epoch>,"label":null}`을 덧붙인다. 토큰은 적지 않는다. 서비스는 이 기록으로 세션을 그 시각의 계정에 귀속한다.
- `cct svc-ls`는 `auth/token`을 지갑과 대조해 `ok`(일치), `unmatched`(재발급 뒤처럼 지갑과 다름), `unset`(지정 없음)을 보여 준다. `cct add`로 토큰을 바꿔도 `auth/token`은 따라가지 않으므로 `unmatched`가 보이면 다시 지정한다.
- 사용률을 보고 서비스 계정을 바꾸지 않는다.
- **429 폴백(선택, 기본 꺼짐).** `cct svc-fallback <이름> on`(또는 버튼 메뉴의 "429 때 폴백 순서 따르기")으로 켜면 `<이름>/fallback`(`600`, 내용 `on <켠 epoch>`)이 생긴다. 429 감지는 서비스 쪽 책임이다. 서비스 쪽 감시가 자기 기록에서 429를 보면 `cct svc-429 <이름> <라벨> <429 시각>`을 부른다. cct는 그 보고가 지금 지정 구간의 것일 때만(마지막 지정 줄의 라벨과 같고 그 토큰이 `auth/token`과 같으며, 429 시각이 지정·켠 시각보다 30초 이상 뒤) 실패 라벨을 cct 폴백 막힘에 기록하고(cct 런과 공유, 뒤에서 프로브 1회로 리셋 시각까지 늘림) 폴백 순서의 다음 계정으로 `auth/token`을 바꾼다. `assign.jsonl`에는 `{"ts","label","reason":"rate_limit","from":"<실패 라벨>"}`이 남는다. 후보가 모두 막혔으면 머문다. 리셋 시각이 지나도 되돌리지 않는다.
- 지정·켜기·폴백 전환은 cct 폴백 잠금 하나로 직렬화한다. 한 서비스 폴더는 지갑 하나만 다룬다고 가정한다.
- 알려진 한계: 지정 구간 시작 30초 안의 429는 무시한다(옛 토큰으로 시작한 호출일 수 있어서). 반대로 옛 토큰으로 시작한 호출이 30초 뒤에 429를 남기면 한 번 더 넘어갈 수 있다. 전환 직후에는 서비스 자체 폴백(예: 다른 LLM)이 잠깐 요청을 받을 수 있다. 서비스와 호스트의 시계가 크게 어긋나면 판정이 틀릴 수 있다.

같은 세션ID가 `cct-sessions.jsonl`에도 있으면 그쪽(사람 기록)이 이긴다. 서비스 기록은 "기록 시작 시점"을 앞당기지 않는다. 어느 단계든 심링크는 따라가지 않는다. 한계: 계정 상세는 조회 범위 하루 전 이후에 시작한 서비스 세션만 본다(서비스 세션은 호출 하나라 짧다는 전제). `cct rename` 뒤 옛 라벨로 적힌 줄은 따라가지 않는다(`cct-sessions.jsonl`도 같다).

기본은 `127.0.0.1` 바인드와 읽기 우선이고, 토큰 값은 화면·응답·로그 어디에도 나오지 않는다. 사용률 조회는 실제 API 호출이라 사용량을 조금 소비한다. 로컬 프록시를 방금 지나간 계정은 그 응답 헤더의 값을 바로 보이고 묻지 않는다. 화면 구성, 프로브 비용, 상시 실행, GPT·Grok·Antigravity 연동과 고지는 [dashboard/README.md](dashboard/README.md)에 있다.

<details>
<summary>400px 모바일 · 편집 모드 화면</summary>

![400px 모바일](dashboard/screenshots/mobile-400.png)

![편집 모드](dashboard/screenshots/write-mode-1400.png)

</details>

스크린샷은 모두 픽스처 모드(`--fake`)로 찍은 데모이며 계정 라벨은 픽스처의 중립 이름이다.

## 휴대성과 OSS 경계

실제 자격 증명은 저장소 밖의 `~/.claude/tokens.env`(또는 `CCT_ENV_FILE`)에만 있다. 공개 저장소에는 실제 지갑이 없고, clone만으로는 어떤 계정에도 접근할 수 없다. `.gitignore`와 installer의 전역 ignore는 실수 방지 장치일 뿐 보안 경계가 아니므로, 자격 증명 파일을 Git에 추가하지 않는 책임은 사용자에게 있다.

다른 환경으로 옮길 때는 비밀번호 매니저의 보안 파일 전송 기능처럼 암호화된 경로를 사용한다.

```sh
mkdir -p ~/.claude
# 비밀번호 매니저에서 tokens.env를 ~/.claude/tokens.env로 복원
chmod 600 ~/.claude/tokens.env
cct doctor
```

평문 클라우드 동기화, 메신저, 이메일, Git 커밋으로 지갑을 옮기지 않는다. 파일 형식은 줄 단위 `CCT_TOKEN_<라벨>=<SETUP_TOKEN>`이며 예시의 `<SETUP_TOKEN>`은 실제 토큰이 아닌 자리표시자다.

## 저장·백업·잠금

`add`, `rm`, `rename`은 같은 디렉터리의 mode `600` 임시 파일과 atomic `mv`를 사용한다. 기존 지갑을 바꾸기 전에 rolling backup `tokens.env.bak`을 mode `600`으로 만든다. 한 번의 백업만 유지되므로 변경 전 장기 보관본이 필요하면 별도의 암호화 저장소에서 관리한다.

동시 변경은 `tokens.env.lock/` 디렉터리로 직렬화한다. owner 메타데이터의 PID가 살아 있으면 기록된 epoch의 나이와 관계없이 항상 busy로 처리한다. 다음 변경은 형식이 유효한 owner의 PID가 죽었을 때만 관찰한 owner가 그대로인지 다시 확인한 뒤 잠금을 회수할 수 있다. epoch는 진단용 시각 정보일 뿐 timeout이나 회수 조건이 아니다. `cct doctor`는 상태만 보고하며 복구하거나 파일을 수정하지 않는다.

지갑 손상 시 먼저 모든 cct 변경 작업이 끝났는지 확인한 뒤 백업을 복원한다.

```sh
cp ~/.claude/tokens.env.bak ~/.claude/tokens.env
chmod 600 ~/.claude/tokens.env
cct doctor
```

활성 계정의 삭제·이름 변경은 지갑과 활성 파일을 하나의 복구 가능한 트랜잭션으로 처리한다. 활성 상태 기록이 실패하면 검증된 백업에서 지갑을 되돌린다.

## 위협 모델과 운영 보안

- setup-token은 계정 비밀번호와 같은 민감도로 취급한다. 노출된 토큰은 해당 계정에서 폐기하거나 재발급하고 `cct add <라벨>`로 교체한다.
- 휴대성을 위해 지갑은 평문으로 저장된다. mode `600`은 다른 로컬 사용자의 일반 접근을 제한하지만 관리자, 악성 코드, 손상된 계정, 디스크 탈취를 막지 못한다. macOS FileVault, Linux 전체 디스크 암호화, Windows BitLocker 같은 at-rest 암호화를 함께 사용한다.
- `tokens.env.bak`도 원본과 같은 비밀이다. 백업·스냅샷·진단 자료에 포함할 때 동일하게 보호한다.
- `cct svc-use`로 지정한 서비스의 `~/.claude/cct-services/<이름>/auth/token`은 지갑 토큰의 두 번째 평문 사본이고, 그 서비스(컨테이너 등)가 읽는다. 지갑과 같은 수준으로 보호하고, 쓰지 않으면 `cct svc-use <이름> --clear`로 지운다.
- 로컬 프록시를 쓰면 원격 기기 프록시가 계정 토큰을 메모리에 든다(디스크에 쓰지 않음). 기기 설정 파일의 `device_key`는 마스터에서 토큰 집합을 받을 수 있는 열쇠라 지갑처럼 보호한다. 유출되면 `cct proxy unpair <기기>`로 폐기하고, 그 기기가 받았던 계정 토큰도 재발급한다. 마스터는 `127.0.0.1`에만 바인드하고 테일넷 노출은 `tailscale serve --tcp`로만 한다(Funnel에 넣지 않는다).
- WSL2에서는 지갑을 Linux 홈의 `~/.claude`에 둔다. `/mnt/c`는 Linux `chmod 600` 의미가 약해질 수 있으므로 사용하지 않는다.
- 공유 PC, 공개 CI, 셸 trace(`set -x`), 프로세스 인자, 로그에 토큰을 노출하지 않는다. `status`와 `doctor`는 토큰을 출력하거나 네트워크로 검증하지 않는다.
- 만료나 서버 측 폐기는 정상적인 운영 사건이다. cct는 OAuth refresh를 보관하거나 자동 재인증하지 않으므로 해당 계정의 setup-token을 다시 발급해야 한다.

## 의도적으로 하지 않는 것

cct는 OAuth refresh 서비스, 오케스트레이터, 로드밸런서, GUI가 아니다. 로컬 프록시는 선택 기능이고 전역 계정을 사용자가 고른 대로 나눠 줄 뿐이다. 사용률을 보고 계정을 고르지 않는다. 사용자가 정한 폴백 순서를 429 때만 따른다. macOS Keychain이나 별도 런타임도 필수로 요구하지 않는다.

## 시험

시험은 네트워크를 쓰지 않는다.<br>
셸 시험은 `mktemp`로 만든 임시 HOME과 가짜 `claude`로 돌고, 대시보드 시험은 픽스처 모드로만 돌아 실계정 호출이 0회다.

```sh
shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh cct-session-hook.sh cct-fallback.sh cct-call.sh
zsh -n cct.sh
bash tests/cct_test.sh all                     # 셸 동작 전체
uv run --with pytest pytest dashboard/tests -q # 대시보드 서버·화면
uv run --with pytest pytest tests/proxy_test.py -q   # 로컬 프록시(가짜 upstream, 루프백만)
uv run --with pytest pytest tests/repo_test.py -q    # 리포 규칙(문서·목록 일치, 공개 금지 항목)
```

2026-12-07 macOS에서 셸 시험 1,392건 중 1,391건, 대시보드 시험 171건, 프록시 시험 19건이 통과했다(실패 1건은 로그인 셸 설정이 PATH를 바꾸는 환경의 기존 `runtime` 묶음 시험이다). Windows 작업 스케줄러 등록은 CI가 아니라 실기기로만 확인한다.<br>
GitHub Actions(`.github/workflows/test.yml`)는 push와 PR마다 macOS와 Ubuntu에서 정적 검사와 셸, 프록시, 대시보드 시험을 돌린다.<br>
셸 시험은 `bash tests/cct_test.sh install`처럼 묶음 이름을 주면 그 묶음만 돈다.

## 결정과 절충

- **대시보드는 cct를 직접 부른다.** 서버(`dashboard/server.py`)는 지갑 해석과 사용률 조회를 파이썬으로 다시 짜지 않고 `cct.sh`를 source한 셸을 띄워 명령을 실행한다.<br>조회 로직이 한 곳에만 있게 하려는 선택이고, 호출마다 셸 프로세스를 하나 띄우는 비용을 감수한다.
- **대시보드의 메모리는 버려도 되는 사본이다(2026-12-29).** 집계는 DB에서 바뀐 칸만 다시 읽어 메모리에서 하고, 조금이라도 어긋날 수 있으면 전부 버리고 다시 읽는다.<br>DB에 요약 표를 따로 두지 않아 원본과 갈라질 것이 없는 대신, 재시작 직후 첫 읽기가 2~4초 걸린다.
- **세션 중 사용률은 statusline 캐시에서 읽는다(2026-09-25).** setup-token으로는 사용량 조회 API를 쓸 수 없어서, 조회 호출 대신 Claude Code가 남기는 캐시를 세션 훅 기록으로 계정에 이어 붙인다.
- **폴백 헬퍼는 `--settings`로만 붙인다(2026-11-27).** `~/.claude/settings.json`에 걸면 cct 밖 claude까지 헬퍼가 덮는다. `--settings`를 두 번 주면 Claude Code가 마지막 것만 쓰므로 cct가 사용자 설정과 하나로 합친다.
- **자동 전환은 429 때만(2026-11-27).** 전환은 프롬프트 캐시를 깨므로 리셋·순서 변경·사용률로는 켜진 세션을 옮기지 않는다. 401은 StopFailure 훅이 돌지 않아(0단계 실측) 강제 전환으로 다룬다.
- **헬퍼는 첫 호출 뒤 3초 기다리고, TTL은 0(2026-11-27).** 429 때 Claude Code는 헬퍼를 다시 부르지 않고, 뒤에서 다시 부른 헬퍼의 값은 다음 요청부터 쓰인다. TTL 0이면 요청마다 헬퍼가 뒤에서 불리고, 429를 낸 요청 때 불린 호출이 3초 뒤 훅이 적은 새 계정을 읽어 첫 재시도부터 새 계정으로 간다. 처음 쓴 TTL 1000은 429를 낸 요청이 직전 헬퍼 호출 1초 안이면 헬퍼가 안 불려 첫 재시도가 옛 계정으로 갔다(실측). 감수한 것: 강제 전환은 둘째 요청부터 적용되고, 요청마다 헬퍼 프로세스가 하나 뜨며 3초를 기다린다(백그라운드 호출이라 응답을 막지 않음).
- **기기마다 로컬 프록시, 계정은 맥 마스터 한 곳(2026-12-07).** 쿼타는 기기 사이에 공유되므로 기기별로 계정을 고르면 UI와 실제 쿼타가 갈라진다(기기마다 따로 도는 다른 프록시에서 겪음). 그래서 전역 계정은 마스터 한 곳에서만 정하고 원격은 받기만 한다. 원격 프록시가 토큰을 메모리에만 드는 대가로, 마스터 없이 재시작한 원격 기기는 쓰지 못한다(지금의 ssh `cct-token.sh` 방식도 맥이 없으면 못 쓴다).<br>대화 기록 `requestId`와 upstream `request-id`가 같아(실측) 대시보드는 메시지 단위로 계정을 맞춘다.
- **"어디서"는 실행 기기, 프록시 구간은 사용률 증가분으로 잰다(2026-12-08).** 세션 훅의 SSH 출처(`SSH_CONNECTION`)는 SSH 셸에서 띄운 데몬(Orca 서버)이 물려받아, 맥에서 실행된 에이전트 세션이 SSH 기기 몫으로 찍혔다. tmux를 SSH로 띄운 세션과 물려받은 데몬은 둘 다 새 pty에 같은 값을 가져 훅에서 가를 근거가 없다. 그래서 SSH 출처는 "어디서"를 정하지 않고 세션 표의 보조 표시로만 쓴다. 프록시 구간의 몫은 "1%당 토큰" 추정 대신 응답 사용률 헤더의 증가분을 나눈다: 관측 시각은 응답 시작(로그 시각 - 응답 시간), 같거나 낮은 헤더(동시 요청의 늦은 헤더)는 무시, 초기화 시각이 바뀌면 새 창. 가중치는 API 환산 비용(캐시 쓰기는 1h 단가)이다. 한 계정 실측(오름 41회를 5회씩 묶은 8구간)에서 "1%당 가중치" 변동계수가 원토큰 합 0.26, 비용 0.11-0.14였다. 원토큰 합은 단가 0.1배인 캐시 읽기(토큰의 97%)에 끌려간다.
- **Claude Code 플러그인으로 내지 않는다(2026-09-25).** cct는 claude를 띄우기 전에 셸 시작 파일과 환경 변수를 바꿔야 해서 플러그인 구조에 맞지 않는다.

## 관련 프로젝트

- [smartthink](https://github.com/Bkankim/smartthink) - 작업에 필요한 멘탈 모델 레퍼런스만 골라 Claude Code 세션을 먼저 무장시키는 플러그인. [bkankim-plugins](https://github.com/Bkankim/bkankim-plugins) 마켓플레이스로 설치한다.

## 라이선스

MIT - [LICENSE](LICENSE)
