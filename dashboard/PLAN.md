# cct 대시보드 구현 계획 (위임용)

- **작성일**: 2026-09-15
- **작성 주체**: 목업을 만든 Codex 세션
- **대상**: 구현을 이어받는 모델

이 문서 하나로 구현 작업을 진행할 수 있어야 한다.<br>
여기에 적은 사실은 전부 2026-09-15 실측이다.<br>
추측은 "추정"으로 표기했다.

## 0. 한 줄 요약

목업 `~/cct/dashboard/mockup/index.html`을 그대로 실동작으로 옮긴다.

- **명령 추가**: `cct`에 `usage --json`과 `use` 서브커맨드를 추가한다.
- **로컬 서버**: 맥에서 `uv` 단일 파일 서버가 `cct`를 호출해 JSON을 내려준다.
- **프론트**: 목업 화면을 그대로 쓰되 샘플 데이터 대신 API를 쓴다.
- **원격 접속**: my-pc(Windows)는 이미 열려 있는 `tailscale serve` 주소(`:8444`)로 본다.

## 1. 범위와 비범위

### 범위 (v1)

목업에 있는 모든 화면과 단추를 실동작으로 구현한다.

- **계정 카드**: 5h, 7d, 7f 게이지, 초기화 시각, `status` 플래그, `check`, `org`, 중복 배지
- **추천 배너**: 여유 계정 추천과 전환
- **활성 세션 라이브**: 실시간 사용 상태 표시
- **초기화 타임라인**: 한도 초기화 일정 표시
- **`doctor` 패널**: 오프라인 진단 결과 표시
- **실행 로그**: 명령 실행 기록 표시
- **자동 갱신과 프로브 예산**: 주기 설정과 일일 예산 표시
- **쓰기 모드**: `add`, `rm`, `rename` 동작
- **활성 제어**: 활성 전환(`use`)과 해제(`off`)

### 비범위 (v1 제외, 이후 단계)

- **사용률 기록 DB와 스파크라인**: 시계열 저장과 추이 그래프
- **임계값 알림**: 사용률 초과 알림
- **토큰과 비용 분석**: `ccusage` 방식 JSONL 분석
- **타 OS 지갑 집계**: Windows, WSL2 지갑 집계
- **사용자 인증**: 테일넷 신뢰로 대체
- **CodexBar 연동**: BK 미사용 확정

## 2. 확인된 사실

### 2.1 cct 자체

- **설치본과 저장소**
  - 설치본 `~/.claude/cct.sh`와 저장소 `~/cct/cct.sh`는 바이트가 동일하다(`diff -q` 확인).
  - 공개 저장소는 `github.com/Bkankim/cct`다.
  - 스크립트는 1911줄이며 bash와 zsh를 겸용하고 macOS, Linux, WSL2를 지원한다.
- **지갑 구조**
  - 지갑 파일은 `~/.claude/tokens.env`(mode 600)다.
  - 형식은 `CCT_TOKEN_<대문자라벨>=<setup-token>` 한 줄씩이며, `#cctlabel:CCT_TOKEN_X=x` 주석으로 원본 라벨을 보존한다.
  - 부속 파일로 활성 라벨 파일 `~/.claude/cct-active`, 잠금 폴더 `tokens.env.lock/`(owner 파일에 pid epoch), 백업 `tokens.env.bak`을 둔다.
- **현재 환경**
  - 계정 6개가 등록되어 있고 활성 계정은 `main`, 기본 계정은 `main`, 활성 유지가 켜져 있다.
  - Claude Code 버전은 2.1.270이며 `claude` 바이너리는 `/Users/you/.local/bin/claude`에 있다.
- **라벨과 예약어**
  - 라벨 규칙은 `[a-z0-9_]+`다.
  - 예약어(`_cct_reserved_label`)는 `help`, `ls`, `list`, `add`, `run`, `rm`, `rename`, `status`, `doctor`, `check`, `fp`, `who`, `usage`, `off`, `active`, `refresh`다.
  - 새 서브커맨드를 넣으면 예약어 목록, `cct()` 디스패치, `_cct_help`, README(ko/en) 표, CHANGELOG를 같이 고친다.
- **테스트 (`bash tests/cct_test.sh [usage|all|...]`)**
  - bash 기반이며 `chk`, `chk_has`, `chk_not_has` 헬퍼를 쓴다.
  - 샌드박스 폴더에 `tokens.env` 픽스처와 `PATH`의 `curl` shim을 두고 헤더 픽스처를 주입한다.
  - `_cct_system(){ command "$@"; }`로 절대경로 강제를 우회한다.
- **CI (`.github/workflows/test.yml`)**
  - 실행 환경은 `macos-latest`와 `ubuntu-latest`다.
  - 실행 항목은 `shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh`, `bash -n`, `bash tests/cct_test.sh all`, `CCT_TEST_CASE=install-failures ... install`, `CCT_TEST_CASE=live-lock ... wallet`이다.
- **최근 커밋**: `958454e chore: 전수검토 백로그 일괄`이며 작업 트리에는 `dashboard/`만 untracked 상태다.

#### 출력 형식 (파싱 대상)

- **`cct status`**: `key: value` 형식으로 출력한다. 키는 `wallet`, `mode`, `accounts`, `active`, `default`, `sticky`, `claude`, `claude-version`이다. rc는 정상 0, 인자가 있으면 2다.
- **`cct doctor`**: `PASS|WARN|FAIL <area>: <message>` 형식으로 출력한다. rc는 0(FAIL 없음), 1, 2(오용)다.
- **`cct ls`**: 비 TTY에서는 `  cct <label>`을 출력한다. 빈 토큰은 `  cct <label>   (비어있음)`, 활성은 `   ← 활성` 접미를 붙이며 TTY에서는 ANSI 빨강을 쓴다.
- **`cct check [라벨]`**: 실제 `claude -p ok --model $CCT_PROBE_MODEL`을 호출한다(30초 제한, 실제 호출이며 비용 발생). rc는 0(유효), 1(무효 또는 점검 불가), 2(토큰 없음)이며 전체 점검은 하나라도 문제가 있으면 1이다.
- **`cct fp [라벨]`**: 표준 모델 프로브(max_tokens 1)로 `org:<앞8자> 7d_reset 5h_reset util5h`를 출력한다. `7d_reset`이 같으면 중복 계정이며, 대시보드는 `usage --json`의 `org`와 `7d.reset`으로 같은 판정을 하므로 `fp` 엔드포인트는 선택 사항이다.
- **`cct usage [라벨|--all]`**: 상세 동작은 2.2절을 따른다. rc는 사용법과 라벨 오류만 2이며, 토큰 없음과 응답 실패는 텍스트로 알리고 0을 반환한다.
- **`cct add <라벨>`**
  - `env -i` bash에서 `_cct_add_internal`을 실행하며, 토큰은 `read -rs tok`로 stdin에서 읽는다(파이프 가능: `printf '%s\n' "$tok" | cct add x`).
  - 라벨이 이미 있으면 `기존 토큰을 덮어쓸까요? [y/N]`을 `read -r ans`로 stdin 두 번째 줄(`y`)에서 읽는다.
  - 같은 토큰이 다른 라벨에 있으면 중복을 안내하고, 잠금, 백업, 원자적 교체 트랜잭션으로 저장한다.
- **`cct rm <라벨> [--force]`, `cct rename <기존> <새>`**: 비대화식으로 실행할 수 있다(`rm`은 `--force` 사용).
- **`cct off`**: 비대화식으로 활성 파일을 삭제하고 현재 셸 env를 해제한다.
- **`cct refresh`**: 셸 로컬 동작이므로 서버가 대신 실행해도 의미가 없다(안내만 표시한다).
- **실행 없는 활성 전환 부재**: 활성 전환에는 실행 없는 서브커맨드가 없다. `cct <라벨>`은 항상 `claude`를 실행한다. 내부 함수 `_cct_active_change_locked write <라벨> <현재토큰>`이 잠금 상태에서 `cct-active`를 기록한다(토큰 인자는 "선택 중 변경" 가드용).

### 2.2 usage 프로브 상세 (`_cct_usage_one`, 서브셸)

1. **프리미엄 프로브**
   - `POST https://api.anthropic.com/v1/messages`로 요청한다.
   - 헤더 `Authorization: Bearer <tok>`은 `curl` `-H @-`로 stdin 전달한다(argv 노출 금지 계약).
   - 추가 헤더는 `anthropic-version: 2023-06-01`, `anthropic-beta: claude-code-20250219,oauth-2025-04-20`, `user-agent: claude-cli/2.1.75 (external, cli)`, `x-app: cli`다.
   - 본문은 `{"model":"$CCT_USAGE_PROBE_MODEL"(기본 claude-fable-5),"max_tokens":32,"system":"You are Claude Code, Anthropic's official CLI for Claude.","messages":[{"role":"user","content":"hi"}]}`다.
   - 응답 헤더만 받는다(`-D - -o /dev/null`, `-m 25`).
2. **표준 폴백 프로브**
   - 1행 상태 코드가 200이 아니면 `denied=<코드 또는 무응답>`으로 두고 표준 폴백 프로브를 실행한다.
   - `anthropic-beta: oauth-2025-04-20`, 모델 `$CCT_PROBE_MODEL`(기본 claude-haiku-4-5-20251001), max_tokens 1을 쓴다.
3. **파싱 헤더**
   - `anthropic-organization-id`: 없으면 응답 실패로 처리한다.
   - `anthropic-ratelimit-unified-5h-{utilization,reset,status}`와 `...-7d-{...}`: 5h, 7d 창 값을 읽는다.
   - `...-7d_oi-{...}`: 7f(7일 프리미엄) 창 값이며 프리미엄 프로브가 성공할 때만 실린다.
   - 값 형식: `utilization`은 0~1 소수, `reset`은 epoch 초, `status`는 allowed, allowed_warning, rejected다.
4. **숫자 가드와 시각 고정**
   - `utilization`은 `''|.|*[!0-9.]*|*.*.*` 케이스로 거르고 `awk`에 `LC_ALL=C`를 강제해 쉼표 로케일을 막는다.
   - `reset`은 `*[!0-9]*`로 거르고 `10#`으로 10진수를 강제한다.
   - `CCT_USAGE_NOW`가 숫자면 `now`를 고정한다(결정적 테스트용).
5. **비용과 사용량 소비**
   - 프리미엄 프로브는 최대 32 출력 토큰, 폴백은 1 출력 토큰을 쓴다.
   - 실제 호출이므로 해당 계정의 5h, 7d 창을 소비한다.
   - 6개 계정을 30분마다 자동 갱신하면 하루 약 288회, 약 9천 토큰을 쓰며 이것이 갱신 정책이 기능의 일부인 이유다.
6. **공식 API 사용 불가**
   - setup-token은 `user:inference` 스코프뿐이라 공식 `/api/oauth/usage`는 403을 반환한다(메모리뱅크 실측).
   - 헤더가 유일한 경로이므로 공식 API는 시도하지 않는다.

### 2.3 프로브 0회 소스: statusline 캐시

- **생성 방식**: `~/.claude/statusline-command.sh`가 Claude Code statusline 입력에 `rate_limits`가 있을 때마다 `~/.claude/orca-usage-cache.json`에 입력 JSON 전체를 원자적으로 쓴다. Orca 사용량바 브리지의 부산물이므로 건드리지 않는다.
- **사용 필드**: `rate_limits.five_hour.{used_percentage,resets_at}`, `rate_limits.seven_day.{used_percentage,resets_at}`, `model.display_name`, `context_window.used_percentage`, `cost.total_cost_usd`, `version`을 읽는다. 파일 mtime을 관측 시각으로 쓴다.
- **노출 금지 필드**: `cwd`, `workspace`, `transcript_path`, `session_id`, `scratchpad_dir`(경로와 세션 식별자)은 노출하지 않는다.
- **한계**
  - 계정 라벨이 없어 읽는 시점의 `cct-active`로 추정 표기한다.
  - 세션이 없으면 갱신이 멈추므로 stale 표기가 필요하다.
  - `7d_oi`(7f, 7일 프리미엄) 창은 없다.

### 2.4 네트워크와 배치 환경

- **Tailscale 환경**: Tailscale 1.98.9 macOS GUI 배포판을 쓴다. CLI 경로는 `/Applications/Tailscale.app/Contents/MacOS/Tailscale`이며 `tailscale`은 PATH에 없고 MagicDNS 이름은 `my-mac.example.ts.net`이다.
- **서빙 제약**: `tailscale serve`는 파일과 폴더 직접 서빙이 불가하다("Path serving is not supported on macOS due to sandbox restrictions"). 로컬 포트 프록시만 쓸 수 있다.
- **기존 `tailscale serve` 매핑**
  - `:443 → 127.0.0.1:9999`
  - `:8443 → 127.0.0.1:8888` (Hindsight 게이트웨이)
  - `:8444 → 127.0.0.1:8790` (이번에 만든 목업 정적 서버)
  - 8444 매핑은 그대로 두고 8790 프로세스만 실서버로 교체한다.
- **포트 점유 주의**: 포트 `8787`은 Hindsight-Crew rerank-server(uvicorn)가 점유 중이다. 종료하거나 쓰지 않는다.
- **기존 launchd 잡**: `com.bkan.cct-dash-mockup`(`~/Library/LaunchAgents/com.bkan.cct-dash-mockup.plist`, KeepAlive)이 `/opt/homebrew/bin/python3 -m http.server 8790 --bind 127.0.0.1 --directory ~/cct/dashboard/mockup`을 실행 중이며 WP4에서 교체한다.
- **설치 도구**: `/opt/homebrew/bin/python3` 3.14.7, `/opt/homebrew/bin/uv` 0.11.26, pnpm 11.15.1, node 26.4가 있다. 프론트는 빌드가 없어 node와 pnpm이 필요 없다.
- **테일넷 기기**: my-pc(Windows)와 my-wsl이 테일넷에 있다(`~/.ssh/config` Host 항목).

### 2.5 목업

#### 파일과 구성

- **소스 파일**: `dashboard/mockup/index.html`은 바닐라 JS를 쓰는 408줄짜리 HTML 파일이다. 외부 리소스는 0개다.
- **스키마와 미리보기**: 샘플 상태 객체 `S`가 `/api/state`의 의도 스키마다. `?write=1`로 쓰기 모드를 미리 본다.
- **스크린샷**: `dashboard/mockup/screenshots/`에 desktop-1400, mobile-400, write-mode-1400을 보관한다.

#### 화면 요소와 시뮬레이션 동작

- **헤더**: 서버 칩, 마지막 프로브, 오늘 프로브 예산, 자동 갱신 선택 칸(0, 15, 30, 60), 전체 갱신, 활성 해제, 쓰기 모드 토글
- **지갑 상태 칩**: `status`와 `doctor` 요약
- **추천 배너**: 5h 여유 다음 7d 여유 순 정렬, 활성과 같은 계정과 `rejected` 제외, `cct <라벨>` 복사와 활성화
- **활성 세션 라이브**: statusline 캐시 상태 표시
- **계정 카드**: 갱신, 점검, 지문, 복사, 활성화, 쓰기 모드에서 이름 변경과 삭제, 등록 카드
- **24시간 초기화 타임라인**: 한도 초기화 시각 분포
- **기타 화면 요소**: `doctor` 패널, 실행 로그, 명령 매핑 표

## 3. 아키텍처 (확정)

```
my-pc 브라우저 ──https(tailnet only)──▶ tailscale serve :8444 ──▶ 127.0.0.1:8790 server.py (uv, stdlib)
                                                                     │  zsh -f -c 'source ~/.claude/cct.sh; cct ...'
                                                                     ├─▶ cct usage --json <라벨>  (라벨 병렬, 프로브)
                                                                     ├─▶ cct status / doctor / ls / check / use / off / add / rm / rename
                                                                     ├─▶ ~/.claude/orca-usage-cache.json (읽기만)
                                                                     └─▶ ~/.claude/cct-dash-state.json (캐시, 설정, 로그, 600)
```

### 결정과 근거

- **`cct` 직접 호출**: 서버는 `cct`를 호출하며 Python으로 프로브를 재구현하지 않는다. 헤더 계약, 폴백, 잠금 트랜잭션이 `cct` 한 곳에만 남아야 한다.
- **신규 서브커맨드 추가**: 기계 판독 출력(`usage --json`)과 실행 없는 활성 전환(`use`)을 `cct`에 먼저 넣는다. 나머지 명령의 텍스트 형식은 단순하고 안정적이라 그대로 파싱한다.
- **네트워크와 권한 경계**: 서버는 127.0.0.1에만 바인드하고 테일넷 노출은 `tailscale serve`가 맡는다. 테일넷 내 기기는 BK 소유라 v1은 별도 인증을 두지 않고 쓰기 작업만 헤더 게이트로 막는다.
- **클라이언트 표시 로직**: 프론트는 빌드 없는 단일 HTML로 둔다. 추천 계정 계산과 중복 판정 같은 표시 로직은 목업 코드를 재사용해 클라이언트에 두고 서버는 사실만 내려준다.
- **단일 파일 영속**: 상태는 JSON 파일 하나로 저장하며 기록 DB는 v1에서 제외한다.

## 4. API 계약

### 4.1 `cct usage --json [라벨|--all]` 출력

- **출력 형식**: 라벨당 JSON 객체 한 줄(NDJSON)이며 단일 라벨이면 한 줄을 출력한다. JSON 모드에서는 헤더 문구("구독 사용량 ..."), 빈 줄, ANSI를 출력하지 않고 stdout은 JSON만 내며 stderr도 비운다.
- **종료 코드**: 기존과 같아 사용법과 라벨 오류만 2, 그 외는 0이다. 토큰 없음과 응답 실패는 `state`로 표현하고 rc 0을 반환한다.

```json
{"label":"main","state":"ok","org":"org_9f2a","now":1789400000,
 "probe":{"premium_model":"claude-fable-5","premium_http":200,"denied":null,"fallback":false},
 "windows":{
   "5h":{"utilization":0.06,"reset":1789415400,"status":"allowed"},
   "7d":{"utilization":0.36,"reset":1789657200,"status":"allowed"},
   "7d_oi":{"utilization":0.71,"reset":1789657200,"status":"allowed"}}}
{"label":"alt4","state":"ok","org":"org_4c1e","now":1789400000,
 "probe":{"premium_model":"claude-fable-5","premium_http":429,"denied":"429","fallback":true},
 "windows":{"5h":{...},"7d":{...},"7d_oi":null}}
{"label":"team","state":"no_response","org":null,"now":1789400000,"probe":{...,"premium_http":401,"denied":"401","fallback":true},"windows":null}
{"label":"spare","state":"no_token","org":null,"now":1789400000,"probe":null,"windows":null}
```

#### 값 규칙

| 필드 | 규칙 |
|---|---|
| `state` | `ok`, `no_token`(빈 값), `no_response`(`org` 헤더 없음) |
| `org` | `anthropic-organization-id` 앞 8자(`[A-Za-z0-9_-]`만 통과, 아니면 `null`, `fp`와 동일 절단) |
| `utilization` | 기존 숫자 가드 통과 시 원문 숫자 그대로(문자열 아님), 실패 시 `null` |
| `reset` | 정수 가드 통과 시 정수, 실패 시 `null` |
| `status` | `[a-z_]+`만 통과, 실패 시 `null` |
| 창 키 (`5h`, `7d`, `7d_oi`) | 창 헤더가 없으면 해당 키 `null` |
| `premium_http` | 3자리 숫자 또는 `null`(응답 없음) |
| `denied` | 프리미엄 비 200 시 코드 문자열 또는 `"no_response"`, 200이면 `null` |
| `fallback` | 폴백 프로브 사용 여부 |
| `now` | `CCT_USAGE_NOW` 우선, 없으면 `date +%s` |

문자열 값은 위 화이트리스트를 통과한 것만 쓰므로 이스케이프가 필요 없다.<br>
조립은 `builtin printf`로 한 번에 처리하고, 검증 실패 값은 반드시 `null`로 내려 따옴표 삽입 경로를 차단한다.

### 4.2 서버 HTTP API (`server.py`)

#### 공통 규약

- **형식**: JSON 요청과 응답을 쓰며 `Content-Type: application/json`을 반환한다.
- **오류 응답**: `{"error":{"code":"<snake_case>","message":"<한국어>"}}` 본문과 4xx 또는 5xx 상태 코드를 반환한다.
- **토큰 보호**: 어떤 응답과 로그에도 토큰 값을 싣지 않는다.
- **쓰기 게이트(★)**: 요청 헤더 `X-CCT-Write: 1`이 없으면 403 `write_disabled`를 반환한다.

#### 엔드포인트 목록

| 메서드와 경로 | 동작 | cct 호출 | 비고 |
|---|---|---|---|
| GET / | `web/index.html` 정적 제공 | - | 캐시 금지 헤더 |
| GET /api/state | 전체 상태(캐시) 조회 | 없음(`status`, `doctor`, `ls`는 5초 캐시 오프라인 호출) | 프로브 유발 금지 |
| POST /api/refresh `{"label":"main"}` 또는 `{"all":true}` | usage 프로브 실행 | `usage --json <라벨>` 라벨별 병렬(최대 6 워커) | 비동기 시작, 60초 재요청 제한(아래 참고) |
| POST /api/check `{"label"}` | 토큰 점검 | `check <라벨>` rc → valid, invalid, missing | 실제 호출, 결과와 시각 저장 |
| POST /api/fp `{"label"}` | 지문 조회(선택) | `fp <라벨>` 파싱 또는 usage 결과 파생 | 파생으로 대체 가능 |
| POST /api/use `{"label"}` | 활성 전환 | `use <라벨>` | 응답에 `hint: "열린 터미널은 cct refresh"` 포함 |
| POST /api/off | 활성 해제 | `off` | - |
| POST /api/add ★ `{"label","token","overwrite":false}` | 계정 등록 | `add <라벨>`, stdin에 `token\n`(overwrite면 `y\n` 추가) | 토큰 stdin 전용, 본문 로깅 금지(아래 참고) |
| POST /api/rm ★ `{"label"}` | 계정 삭제 | `rm <라벨> --force` | - |
| POST /api/rename ★ `{"old","new"}` | 이름 변경 | `rename <기존> <새>` | - |
| POST /api/settings `{"auto_min":0\|15\|30\|60}` | 자동 갱신 설정 | - | 15 미만 양수는 400 `below_floor`, 영속 저장 |
| GET /api/live | statusline 캐시 조회 | - | `/api/state`에도 포함 |

#### 엔드포인트별 세부 규칙

- **`POST /api/refresh`**: 같은 라벨을 60초 안에 다시 요청하면 429 `too_soon`을 반환한다. 수집은 뒤에서 시작만 하고 바로 응답하며, 이미 진행 중이면 새로 시작하지 않고 200과 `started: false`를 반환한다.
- **`POST /api/add`**: 토큰은 stdin으로만 넘긴다. argv, 로그, 응답, 예외 메시지에 토큰을 남기지 않고 요청 본문을 로깅하지 않는다.

### 4.3 `/api/state` 스키마 (목업 `S` 대응)

```json
{
 "server":{"version":"0.1.0","started_at":1789.., "bind":"127.0.0.1:8790","fake":false,"cct_path":"~/.claude/cct.sh"},
 "status":{"wallet":"~/.claude/tokens.env","mode":"600","accounts":6,"active":"main","default":"main","sticky":"enabled","claude":"/Users/you/.local/bin/claude","claude_version":"2.1.270"},
 "doctor":{"at":1789..,"rc":0,"items":[{"lv":"PASS","msg":"wallet: readable regular file, mode 600"}]},
 "accounts":[{"label":"main","has_token":true,"active":true,"default":true,
   "usage":{ ...4.1 의 객체 그대로... },"usage_at":1789..,
   "check":{"result":"valid","at":1789..} }],
 "live":{"at":1789..,"stale":false,"label_guess":"main","model":"Opus 5","context_pct":19,"cost_usd":10.76,
   "five_hour":{"used_percentage":6,"resets_at":1789415400},"seven_day":{"used_percentage":36,"resets_at":1789657200}},
 "budget":{"day":"2026-09-15","usage_probes":14,"check_probes":1,"est_tokens":449,"auto_min":30,"floor_min":15,"next_auto_at":1789..},
 "refreshing":false,
 "log":[{"at":1789..,"cmd":"cct usage --json main","rc":0,"ms":4180}]
}
```

#### 목업 `S.accounts[i]` 필드 대응

| 목업 `S.accounts[i]` | `/api/state` 필드 |
|---|---|
| `token` | `has_token` |
| `ok` | `usage.state=="ok"` |
| `probeAt` | `usage_at` |
| `org` | `usage.org` |
| `w5`, `w7`, `wf` | `usage.windows["5h"/"7d"/"7d_oi"]` (`u` → `utilization`, `r` → `reset`, `s` → `status`) |
| `denied` | `usage.probe.denied` |
| `check.res` | `check.result` |

프론트는 이 변환 함수 하나만 추가하면 목업 렌더 코드를 그대로 쓸 수 있다.

## 5. 작업 패키지

순서는 WP1 → WP2와 WP3(병렬) → WP4 → WP5다.<br>
WP2와 WP3는 4.2절과 4.3절 계약을 기준으로 병렬 진행할 수 있다.<br>
WP2의 `--fake` 모드가 먼저 나오면 WP3 검증이 편하다.

### WP1. cct: `usage --json`과 `use` 서브커맨드

- **산출물**: `~/cct/cct.sh`, `~/cct/tests/cct_test.sh`, `~/cct/README.md`, `~/cct/README.en.md`, `~/cct/CHANGELOG.md`를 수정한다.
- **설치본 동기화**: 테스트 통과 후 `cp ~/cct/cct.sh ~/.claude/cct.sh`로 동기화하고 `diff -q`로 확인한다(`install.sh`는 rc 파일도 만지므로 쓰지 않는다).

#### 태스크

1. **`_cct_usage` 플래그 파싱**
   - `--json` 플래그를 위치와 무관하게 파싱하고 중복을 금지한다.
   - 인자 수 검사를 `[ "$#" -le 2 ]`로 완화하되 `--json`을 제외한 나머지가 1개 이하인지 검사한다.
   - 사용법 문구에 `[--json]`을 추가하고, JSON 모드에서는 헤더 문구와 라벨 간 빈 줄 출력을 생략한다.
2. **`_cct_usage_one` JSON 출력 분기**
   - 두 번째 인자 `$2`가 `json`이면 JSON 출력으로 분기한다(서브셸이므로 전역 변수 의존을 금지하고 인자로 전달한다).
   - 프로브와 헤더 파싱 코드는 공통으로 두고 출력만 분기한다.
   - 4.1절 값 규칙을 적용하는 헬퍼(`_cct_usage_json_num`, `_cct_usage_json_int`, `_cct_usage_json_word` 등: 통과 시 값, 실패 시 `null` 문자열 반환)를 추가한다.
   - 토큰 없음과 응답 실패 분기도 JSON 모드에서는 4.1절 형식으로 출력한다.
3. **`_cct_use` 신규 구현 (`cct use <라벨>`)**
   - `_cct_validate_label`, 예약어 거부, `_cct_wallet_require_safe`로 검증하고, 토큰이 없으면 `❌ '<라벨>' 토큰 없음` 출력 후 rc 1을 반환한다.
   - `CCT_STICKY=0`이면 `❌ sticky 가 꺼져 있어 use 는 의미 없음` 출력 후 rc 1, 인자 오류는 rc 2를 반환한다.
   - `_cct_active_change_locked write "$label" "$tok"`를 호출하고, 성공 시 활성 유지(`CCT_STICKY`)가 켜져 있으면 `_cct_apply_env "$tok"`와 `_cct_gjc_guard`를 실행 분기와 같은 순서로 호출한다.
   - 완료 시 `✓ 활성 = <라벨> (열린 다른 셸은 cct refresh)`를 출력한다.
4. **관련 선언과 문서 갱신**
   - 예약어 목록, `cct()` case, `_cct_help`, 파일 상단 주석 표, README(ko/en) 명령 표, CHANGELOG(BREAKING: 예약어에 `use` 추가)를 갱신한다.
5. **테스트 추가**
   - `test_usage` (기존 `curl` shim과 픽스처 재사용):
     - (a) `--json alpha` 출력이 기대 JSON과 일치(`CCT_USAGE_NOW` 고정)
     - (b) 프리미엄 429 → `denied:"429"`, `fallback:true`, `7d_oi:null`
     - (c) 토큰 없음 → `state:"no_token"`, rc 0
     - (d) `org` 헤더 없음 → `state:"no_response"`
     - (e) 비숫자 `utilization`, 다중 점, 선행 0 `reset` → `null`
     - (f) `--json --all` 줄 수와 라벨 수 일치, 헤더 문구 부재
     - (g) `--json a b` rc 2, `--json --json a` rc 2
     - (h) JSON 모드 stdout의 `python3 -c 'import json,sys;[json.loads(l) for l in sys.stdin if l.strip()]'` 통과
   - `test_sticky` (`use` 테스트):
     - 전환 후 `cct-active` 내용과 rc 확인
     - 토큰 없음 rc 1, 예약어 rc 2, `CCT_STICKY=0` rc 1, 잠금 점유 중 실패 확인
6. **정적 검사와 셸 검증**
   - `shellcheck cct.sh tests/cct_test.sh`, `bash -n`, `bash tests/cct_test.sh all`을 모두 통과시킨다.
   - 테스트는 bash 기준이지만 실사용은 zsh이므로 `zsh -fc 'source cct.sh; cct usage --json --all'`가 픽스처로 동작하는지 1회 확인한다.

#### 수용 기준

- 기존 텍스트 출력과 rc는 바이트 단위로 불변이다(테스트 `all` 통과가 증거).
- JSON 모드 출력은 라벨당 1줄이며 파서가 전부 파싱한다.
- 설치본 동기화를 완료한다.

### WP2. 서버 `dashboard/server.py`

#### 형태와 실행

- **파일 형식**: PEP 723 인라인 메타데이터(`# /// script` ... `requires-python = ">=3.12"`, `dependencies = []`)를 포함한 단일 파일이다.
- **실행 명령**: `uv run --script dashboard/server.py --bind 127.0.0.1 --port 8790`을 쓴다.
- **의존성**: 표준 라이브러리만 쓴다(`http.server.ThreadingHTTPServer`, `subprocess`, `json`, `threading`, `concurrent.futures`, `argparse`, `pathlib`, `time`, `re`).

#### 실행 옵션

| 옵션 | 기본값 | 설명 |
|---|---|---|
| `--bind` | `127.0.0.1` | 바인드 주소(다른 값 지정 시 경고 출력) |
| `--port` | `8790` | 리슨 포트 |
| `--web-dir` | `<script dir>/web` | 정적 웹 폴더 |
| `--state-file` | `~/.claude/cct-dash-state.json` | 상태 파일 경로 |
| `--cct` | `~/.claude/cct.sh` | `cct` 스크립트 경로 |
| `--fake` | - | `cct` 호출을 픽스처로 대체 |
| `--log-level` | - | 로그 수준 |

#### cct 호출 방식 (고정)

- **실행 명령**: `subprocess.run(["/bin/zsh","-f","-c",'source "$1"; shift; cct "$@"',"cct-dash",CCT_SH,*args], env=CLEAN_ENV, input=stdin_text, capture_output=True, text=True, timeout=T)`를 쓴다. `-f`로 rc 파일을 읽지 않고 명시적으로 source하며, `zsh -l -c`나 `zsh -i`는 `.zshrc` 미로드와 부모 env 오염 위험이 있어 쓰지 않는다.
- **격리 환경**: `CLEAN_ENV = {"HOME": home, "PATH": "/opt/homebrew/bin:/usr/bin:/bin:" + home + "/.local/bin", "LC_ALL": "C", "TERM": "dumb", "CCT_STICKY": "0"}`를 쓴다. 서버 자신의 env(특히 `ANTHROPIC_*`, `CLAUDE_*`)를 상속시키지 않으며, `~/.local/bin`은 `cct check`가 `claude`를 찾기 위해 포함한다.
- **타임아웃**: usage 60초(curl 25초 × 2 + 여유), check 45초, 그 외 15초로 둔다. 초과하면 rc 124로 로그에 남긴다.
- **출력 마스킹**: stdout과 stderr는 저장하거나 로그에 남기기 전에 항상 `re.sub(r"sk-ant-[A-Za-z0-9_-]{8,}", "sk-ant-***", s)`로 마스킹한다. `/api/add`는 stdin 내용을 어디에도 기록하지 않고 예외 문자열에도 입력이 섞이지 않게 한다.

#### 내부 구조

- **`State` 클래스**: 잠금으로 보호하며 임시 파일 작성 후 `os.replace`로 원자적 저장(mode 600)을 한다. 키는 `accounts{label:{usage,usage_at,check}}`, `settings{auto_min}`, `budget{day,usage_probes,check_probes}`, `log[≤200]`이다.
- **`Cct` 어댑터**:
  - `usage(label) -> dict`: NDJSON 첫 줄을 파싱하며 실패하면 `state:"parse_error"`로 저장하고 rc와 stderr를 로그에 남긴다.
  - `status()`, `doctor()`, `ls()`: `ls()`는 정규식 `^\s*cct (\S+)(\s+\(비어있음\))?(\s+← 활성)?\s*$`로 파싱한다.
  - `check(label) -> rc`, `use`, `off`, `add`, `rm`, `rename`을 구현한다.
- **`FakeCct`**: `Cct`와 같은 인터페이스로 `dashboard/tests/fixtures/*.ndjson`과 텍스트 픽스처를 0.3초 지연 후 반환한다. 목업 7계정 시나리오를 픽스처로 옮긴다.
- **프로브 실행기**: `ThreadPoolExecutor(max_workers=6)`, 라벨별 `Lock`, 전역 `refreshing` 플래그를 둔다. 라벨별 마지막 프로브 시각을 기준으로 60초 내 재요청을 `too_soon`으로 막는다.
- **스케줄러 스레드**: `settings.auto_min`(0은 끔, 하한 15) 주기로 `refresh_all`을 실행하고 `next_auto_at`을 상태에 노출한다. 재시작 루프가 비용을 태우지 않도록 서버 시작 직후에는 자동 프로브를 실행하지 않는다.
- **statusline 캐시 리더**: 파일 mtime과 화이트리스트 필드만 추출하며 10분 이상 오래되면 `stale:true`로 표시한다.
- **예산 카운터**: 로컬 날짜가 바뀌면 0으로 초기화한다. `est_tokens = usage_probes*32 + fallback 횟수 + check_probes*1`로 근사한다.
- **정적 서빙**: 경로를 정규화해 `web/` 아래 파일만 제공하고 상위 폴더 탈출을 차단하며 `Cache-Control: no-store` 헤더를 붙인다.

#### 테스트 (`dashboard/tests/test_server.py`)

실행 명령은 `uv run --with pytest pytest dashboard/tests -q`다.<br>
테스트는 전부 `--fake` 모드로 실행하며 실제 `cct`를 호출하는 테스트는 만들지 않는다.

- NDJSON, `status`, `doctor`, `ls` 파서
- 토큰 마스킹
- 쓰기 게이트 403, `too_soon` 429, `settings` 하한 400
- 상태 저장 mode 600과 재시작 복원
- `/api/add` stdin(`token\n`, `token\ny\n`) 전달과 argv 토큰 미포함(`FakeCct` 인자 검사)
- 시작 직후 자동 프로브 미실행
- statusline 리더 화이트리스트(경로 필드 제외)

#### 수용 기준

- `--fake`로 시작해 `/api/state`가 4.3절 스키마를 만족하고 모든 엔드포인트가 픽스처로 동작한다.
- 실제 계정 프로브는 WP5 승인 절차 전까지 0회를 유지한다.

### WP3. 프론트 `dashboard/web/index.html`

#### 구현 내용

- **기반 파일**: 목업 파일을 복사해 시작한다(`mockup/`은 참고용으로 그대로 둔다).
- **상태 연동**: 샘플 `S`, `sampleProbe`, `simulate`의 가짜 지연을 제거한다. `fetch('/api/state')` 결과를 변환 함수 `toView(state)`로 목업 뷰모델로 바꾼 뒤 기존 렌더 함수를 그대로 쓴다.
- **단추 동작**: 각 단추는 해당 POST API를 호출하고 성공 응답의 `state`로 다시 렌더링한다. 실패하면 `error.message` 토스트를 띄우고, 진행 중인 단추는 disabled와 스피너(기존 CSS 재사용)로 표시한다.
- **쓰기 모드 헤더**: 쓰기 토글이 켜져 있으면 `X-CCT-Write: 1` 헤더를 붙인다. 토글 상태는 `sessionStorage`에 저장하고 `?write=1`을 유지한다.
- **주기 폴링**: `/api/state`를 30초마다 폴링(프로브 유발 없음)하고 카운트다운을 다시 렌더링한다. `refreshing:true`면 헤더의 전체 갱신 단추를 스피너로 표시한다.
- **자동 갱신과 예산**: 자동 갱신 선택 칸이 바뀌면 `POST /api/settings`를 호출한다. 예산 칩은 서버 값을 쓴다.
- **라이브 카드**: `stale` 표기와 `label_guess`를 표시하고 추정값임을 문구로 밝힌다.
- **등록 폼 토큰 보호**: 제출 즉시 입력 필드를 비운다. 응답과 무관하게 요청 본문 생성 직후 토큰 변수를 `null`로 비워 남기지 않는다.
- **제약**: 외부 리소스 0개와 빌드 0단계를 유지하며 em dash를 쓰지 않는다.

#### 렌더 검증 (필수, 목업과 동일 절차)

1. `uv run --script dashboard/server.py --fake --port 8799`를 실행하고 Chrome headless로 `http://127.0.0.1:8799/` 스크린샷을 촬영한다.
2. 데스크톱은 `--window-size=1400,1800`으로 촬영한다.
3. 모바일 400px은 `<iframe src="http://127.0.0.1:8799/" style="width:400px;height:2600px">`을 담은 임시 HTML을 `--window-size=400,2600`으로 촬영한다(iframe 래퍼 필수).
4. 공통 옵션으로 `--headless=new --disable-gpu --hide-scrollbars --virtual-time-budget=3000 --user-data-dir=/tmp/<고유>`를 붙인다.
5. 이미지를 실제로 열어(`view_image` 등) 잘림과 겹침을 고친다. 정적 검사는 관찰이 아니다.

#### 수용 기준

- fake 서버 기준으로 목업의 모든 단추가 실제 API를 호출하고 화면이 응답 상태로 갱신된다.
- 스크린샷 3종(데스크톱, 400px, 쓰기 모드)을 `dashboard/screenshots/`에 저장한다.

### WP4. 배치

1. **plist 템플릿 작성 (`dashboard/launchd/com.bkan.cct-dash.plist`)**
   - `ProgramArguments`: `/opt/homebrew/bin/uv run --script /Users/you/cct/dashboard/server.py --bind 127.0.0.1 --port 8790`
   - `WorkingDirectory`: `/Users/you/cct/dashboard`
   - `RunAtLoad`, `KeepAlive`: true
   - `StandardOutPath`, `StandardErrorPath`: `/Users/you/Library/Logs/cct-dash.log`
   - `EnvironmentVariables`: `PATH=/opt/homebrew/bin:/usr/bin:/bin`만 설정
2. **서비스 교체 절차**
   1. `launchctl bootout gui/$(id -u)/com.bkan.cct-dash-mockup`으로 기존 잡을 내린다.
   2. 목업 plist를 `dashboard/launchd/com.bkan.cct-dash-mockup.plist`로 옮겨 되돌리기용으로 보관한다.
   3. 새 plist를 `~/Library/LaunchAgents/`에 복사하고 `plutil -lint`로 검증한다.
   4. `launchctl bootstrap gui/$(id -u) <plist>`로 새 잡을 등록한다.
   5. `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/`가 200이고 `/api/state`가 JSON을 반환하는지 확인한다.
3. **`tailscale serve` 확인**
   - `:8444 → 8790` 매핑이 이미 있으므로 손대지 않고 `Tailscale serve status`로 매핑만 확인한다.
4. **되돌리기와 완전 해제**
   - 되돌리기: 새 잡을 `bootout`한 뒤 목업 plist를 다시 `bootstrap`한다.
   - 완전 해제: `Tailscale serve --https=8444 off`를 실행하고 잡을 `bootout`한다.

### WP5. 마무리

- **문서 갱신**
  - `dashboard/README.md`에 실행, 배치, API, 보안, 비용 정책, 되돌리기를 정리한다.
  - 루트 README(ko/en) 명령 표에 `usage --json`과 `use`를 추가하고 CHANGELOG를 갱신한다.
- **로컬 커밋 (push는 BK 수행)**
  - WP1: `feat(cct): usage --json 출력과 use 서브커맨드`
  - WP2, WP3: `feat(dashboard): cct 대시보드 서버·웹 UI`
  - WP4: `chore(dashboard): launchd 배치 템플릿`
  - 메시지는 한국어로 쓰고 자명하지 않은 결정은 `~/.claude/docs/commit-lore.md` 규칙의 trailer로 남긴다.
    - 예: `Constraint: setup-token 은 user:inference 스코프만 있어 /api/oauth/usage 가 403, rate-limit 헤더가 유일한 사용량 소스`
    - 예: `Rejected: 서버에서 프로브 재구현 | 헤더 계약·폴백이 두 곳으로 갈라짐`
    - 예: `Not-tested: 실계정 프로브는 픽스처만, 실호출 1회는 BK 승인 뒤`
- **실제 계정 검증 제한**
  - 실제 계정 검증은 기본적으로 하지 않는다(BK가 "테스트는 하지 말고 내가 확인함"이라고 안내했다).
  - 프로브가 꼭 필요하면 먼저 묻고, 승인 시 `POST /api/refresh {"all":true}`를 정확히 1회 실행한다(6계정 × 프리미엄 32토큰).
- **메모리뱅크 기록**
  - Hindsight `personal-bk`(MCP `mcp__memory_vault__retain`)가 있는 런타임이면 WP 완료 단위마다 retain한다.
  - 내용은 `[완료] ...` 한 줄로 쓰고 태그 `project:cct`와 `kind:completion`(결정은 `kind:decision`, 함정은 `kind:gotcha`)을 붙인다. 태그 없는 retain은 거부된다.

## 6. 양보 불가 규칙

### 보안

- **토큰 노출 금지**: 응답, 로그, 예외 메시지, argv, 프로세스 목록, 커밋, 스크린샷 어디에도 토큰 값이 나타나지 않게 한다. `cct`로 넘길 때는 stdin만 쓴다.
- **로컬 바인드 전용**: 서버 바인드는 127.0.0.1로 고정하고 테일넷 노출은 `tailscale serve`만 쓴다. `0.0.0.0`은 금지한다.
- **쓰기 게이트**: 쓰기 엔드포인트는 `X-CCT-Write: 1`이 없으면 403을 반환한다. 프론트 토글은 기본 꺼짐으로 둔다.
- **statusline 캐시 제한**: 2.3절 화이트리스트만 노출하며 경로와 세션 식별자는 노출하지 않는다.
- **직접 접근 금지**: `~/.claude/tokens.env`, `cct-active`, `statusline-command.sh`, `orca-usage-keeper.sh`, 키체인은 직접 읽거나 쓰지 않는다. 지갑 변경은 반드시 `cct` 명령을 거친다.

### 비용

- **개발과 테스트 중 프로브 0회**: `--fake`와 픽스처만 쓴다. `cct check`도 실제 호출이므로 같은 기준을 적용한다.
- **자동 갱신 제한**: 자동 갱신 하한 15분은 서버가 강제하며 클라이언트 값을 신뢰하지 않는다. 서버 시작 직후 자동 프로브를 금지한다.

### 스택과 문서

- **런타임과 의존성**: Python 3.12 이상을 쓰며 `uv run --script`로 실행한다. 의존성 0개를 유지하고 JS 빌드 도구는 도입하지 않는다.
- **언어와 문장 부호**: 코드 주석, 커밋, 문서는 한국어로 쓴다. em dash를 쓰지 않고 하이픈(-)을 쓴다.
- **변경 범위와 기존 관행**: 요청 범위만 최소한으로 수정하고 죽은 코드는 정리하지 않는다. `cct`의 기존 출력, rc, 보안 관행(`builtin printf`, `_cct_system` 절대경로, `curl` stdin 헤더, `unset -f` 하드닝, 서브셸 격리)을 그대로 따른다.
- **기존 환경 보존**: 8787 프로세스, 기존 `tailscale serve` 매핑(443, 8443), Orca 브리지 스크립트에 손대지 않는다.

## 7. 검증 요약

| WP | 명령 | 기대 결과 |
|---|---|---|
| 1 | `cd ~/cct && shellcheck cct.sh tests/cct_test.sh && bash -n cct.sh && bash tests/cct_test.sh all` | `TOTAL pass=N fail=0` |
| 1 | `diff -q ~/cct/cct.sh ~/.claude/cct.sh` | 출력 없음 |
| 2 | `uv run --with pytest pytest dashboard/tests -q` | 전부 통과 |
| 2 | `uv run --script dashboard/server.py --fake --port 8799 &` 후 `curl -s localhost:8799/api/state | python3 -m json.tool` | 4.3절 스키마 일치 |
| 3 | Chrome headless 스크린샷 3종(iframe 400px 포함) 육안 확인 | 잘림과 겹침 없음 |
| 4 | `launchctl print gui/$(id -u)/com.bkan.cct-dash | grep state`, `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/api/state` | running, 200 |
| 4 | `/Applications/Tailscale.app/Contents/MacOS/Tailscale serve status` | `:8444 → 127.0.0.1:8790` 유지 |

## 8. 함정 목록 (전부 실측)

- **Tailscale 파일 서빙 불가**: macOS GUI Tailscale은 파일 경로 서빙을 지원하지 않으며 포트 프록시만 쓸 수 있다.
- **Chrome headless 400px 왜곡**: `--window-size=400`은 최소 브라우저 창 폭(약 500px)으로 레이아웃한 뒤 400px로 잘려 가짜 오버플로가 보인다. 400px 검증에는 iframe 래퍼가 필수다.
- **zsh 로딩과 env 오염**: `zsh -l -c`는 `.zshrc`를 읽지 않아 `cct` 함수가 없으므로 항상 `zsh -f -c 'source ~/.claude/cct.sh; ...'`를 쓴다. 부모 env의 `ANTHROPIC_BASE_URL` 등이 상속되면 프로브가 엉뚱한 곳으로 가므로 격리된 env가 필수다.
- **포트 점유 구분**: 8787은 Hindsight rerank-server이고, 8790은 교체 대상인 현재 목업 정적 서버다.
- **`_cct_usage_one` 서브셸 격리**: `_cct_usage_one`은 서브셸과 `unset -f` 하드닝을 쓴다. 새 헬퍼는 함수가 정의돼 있어 서브셸 안에서 호출할 수 있지만, 전역 변수 전달은 안 되므로 인자로 넘겨야 한다.
- **`utilization` 반올림 위치**: `utilization`은 소수(0.505)이고 `_cct_usage_pct`는 반올림해 51%로 만든다. JSON은 원문 소수를 내보내고 반올림은 프론트가 처리한다(목업의 `pct()`가 이미 그렇게 처리한다).
- **초기화 시각 겹침**: 7d와 7d_oi의 `reset`이 같은 계정이 많다. 타임라인 점 겹침은 목업 CSS가 상하 오프셋으로 처리한다.
- **`cct add` 덮어쓰기 입력**: 덮어쓰기 프롬프트는 stdin 두 번째 줄로 응답해야 한다. 첫 줄만 주면 `read -r ans`가 EOF로 취소된다.
- **`cct check` 바이너리 경로**: `cct check`는 `claude` 바이너리를 PATH(`/Users/you/.local/bin`)에서 찾는다.
- **설치본과 저장소 동기화**: 설치본과 저장소가 갈라지면 셸에서 쓰는 `cct`와 서버가 쓰는 `cct`가 다른 코드가 된다. WP1 끝에 반드시 동기화한다.
- **공개 저장소 정보 유출 방지**: 공개 저장소이므로 `dashboard/` 안의 상태 파일, plist 실물, 스크린샷에 라벨 외 정보가 들어가지 않게 한다. 상태 파일은 `~/.claude/` 아래에만 둔다.

## 9. BK 확인이 필요한 미결 항목

1. **서브커맨드 이름**: `use`(권장)와 `select` 중 선택한다. `select`는 셸 예약어와 혼동 소지가 있어 `use`를 기본으로 잡았다.
2. **쓰기 작업 범위와 기본값**: 쓰기 작업(add, rm, rename)을 v1에 넣을지, 읽기와 전환만으로 시작할지 결정한다. 목업과 계약이 있으므로 구현하되 서버 플래그 `--allow-write`의 기본값을 정해야 한다.
3. **자동 갱신 기본값**: 30분(하한 15분)을 유지할지 결정한다. 6개 계정이면 하루 약 288회 프로브를 실행한다.
4. **`/api/fp` 구현 방식**: 별도로 구현할지, `usage` 결과 파생(org와 7d.reset 동일 판정)으로 끝낼지 결정한다. 파생을 권장한다.
5. **push 시점**: 로컬 커밋까지만 진행하고 push는 BK가 하는 것으로 가정한다.

## 10. 참고 경로

| 대상 | 경로 |
|---|---|
| 목업 파일 | `~/cct/dashboard/mockup/index.html` |
| 목업 스크린샷 | `~/cct/dashboard/mockup/screenshots/` |
| `cct` 저장소 | `~/cct` |
| `cct` 설치본 | `~/.claude/cct.sh` |
| `cct` 테스트 | `~/cct/tests/cct_test.sh` |
| CI 설정 | `~/cct/.github/workflows/test.yml` |
| statusline 캐시 | `~/.claude/orca-usage-cache.json` |
| statusline 래퍼(읽기 전용 참고) | `~/.claude/statusline-command.sh` |
| 커밋 규칙 | `~/.claude/docs/commit-lore.md` |
| Tailscale CLI | `/Applications/Tailscale.app/Contents/MacOS/Tailscale` |
| 현재 launchd 목업 잡 | `~/Library/LaunchAgents/com.bkan.cct-dash-mockup.plist` |
