# cct 대시보드 구현 계획 (위임용)

- 작성일: 2026-09-15(작성: 목업 제작 Codex 세션, 대상: 후속 구현 모델)
- 기준: 이 문서만으로 구현 진행 가능, 모든 사실은 2026-09-15 실측(추측은 "추정" 표기)

## 0. 한 줄 요약

목업(`~/cct/dashboard/mockup/index.html`)을 실동작으로 이식한다.

- 명령: `cct`에 `usage --json`, `use` 서브커맨드 추가
- 로컬 서버: 맥 `uv` 단일 파일 서버가 `cct` 호출 결과를 JSON으로 제공
- 프론트: 목업 화면 유지, 샘플 대신 API 사용
- 원격 접속: my-pc(Windows)에서 기존 `tailscale serve` `:8444` 주소 접속

## 1. 범위와 비범위

### 범위 (v1)

목업의 모든 화면과 단추를 실동작으로 구현한다.

- 카드, 배너: 계정 카드(5h, 7d, 7f 게이지, 초기화 시각, `status` 플래그, `check`, `org`, 중복 배지), 추천 배너(여유 계정 추천과 전환)
- 상태, 진단: 활성 세션 라이브, 초기화 타임라인, `doctor` 패널(오프라인 진단), 실행 로그
- 제어, 예산: 자동 갱신 주기와 일일 프로브 예산, 쓰기 모드(`add`, `rm`, `rename`), 활성 전환(`use`)과 해제(`off`)

### 비범위 (v1 제외, 이후 단계)

- 시계열, 분석: 사용률 기록 DB와 스파크라인, 임계값 알림, `ccusage` 방식 JSONL 토큰과 비용 분석
- 타 OS, 인증, 연동: Windows와 WSL2 지갑 집계, 사용자 인증(테일넷 신뢰로 대체), CodexBar 연동(BK 미사용 확정)

## 2. 확인된 사실

### 2.1 cct 자체

- 저장소, 설치본: 공개 `github.com/Bkankim/cct`, `~/cct/cct.sh`와 `~/.claude/cct.sh` 바이트 동일(`diff -q` 확인), 1911줄(bash, zsh 겸용, macOS, Linux, WSL2 지원), 최근 커밋 `958454e chore: 전수검토 백로그 일괄`(untracked는 `dashboard/`만)
- 지갑: `~/.claude/tokens.env`(mode 600, `CCT_TOKEN_<대문자라벨>=<setup-token>`, `#cctlabel:CCT_TOKEN_X=x`로 원본 라벨 보존), 부속 `~/.claude/cct-active`, `tokens.env.lock/`(owner 파일에 pid epoch), `tokens.env.bak`
- 현재 환경: 계정 6개(활성 `main`, 기본 `main`, 활성 유지 설정), Claude Code 2.1.270(`/Users/you/.local/bin/claude`)
- 라벨, 예약어: `[a-z0-9_]+`, 예약어(`_cct_reserved_label`) `help`, `ls`, `list`, `add`, `run`, `rm`, `rename`, `status`, `doctor`, `check`, `fp`, `who`, `usage`, `off`, `active`, `refresh`(새 서브커맨드 추가 시 예약어, `cct()` 디스패치, `_cct_help`, README(ko/en) 표, CHANGELOG 함께 갱신)
- 테스트, CI: `bash tests/cct_test.sh [usage|all|...]`(`chk`, `chk_has`, `chk_not_has`, 샌드박스 `tokens.env`와 `PATH` `curl` shim, `_cct_system(){ command "$@"; }` 우회), CI(`~/cct/.github/workflows/test.yml`, `macos-latest`, `ubuntu-latest`)에서 `shellcheck cct.sh install.sh tests/cct_test.sh cct-token.sh`, `bash -n`, `bash tests/cct_test.sh all`, `CCT_TEST_CASE=install-failures ... install`, `CCT_TEST_CASE=live-lock ... wallet` 실행

#### 출력 형식 (파싱 대상)

- `cct status`: `key: value` 출력(키 `wallet`, `mode`, `accounts`, `active`, `default`, `sticky`, `claude`, `claude-version`), rc 0(정상), 2(인자 입력 시)
- `cct doctor`: `PASS|WARN|FAIL <area>: <message>`, rc 0(FAIL 없음), 1, 2(오용)
- `cct ls`: 비 TTY `  cct <label>`, 빈 토큰 `  cct <label>   (비어있음)`, 활성 `   ← 활성`(TTY ANSI 빨강)
- `cct check [라벨]`: `claude -p ok --model $CCT_PROBE_MODEL` 실제 호출(30초 제한, 비용 발생), rc 0(유효), 1(무효 또는 점검 불가, 전체 점검 하나라도 문제), 2(토큰 없음)([종료 코드](../README.md#종료-코드))
- `cct fp [라벨]`: 표준 모델 프로브(max_tokens 1)로 `org:<앞8자> 7d_reset 5h_reset util5h` 출력(`7d_reset` 동일 시 중복, 대시보드는 `usage --json`의 `org`와 `7d.reset`으로 대체 가능해 선택)
- `cct usage [라벨|--all]`: 2.2절과 4.1절 참고
- `cct add <라벨>`: `env -i` bash `_cct_add_internal`에서 `read -rs tok`로 stdin 수신(`printf '%s\n' "$tok" | cct add x`), 덮어쓰기(`기존 토큰을 덮어쓸까요? [y/N]`)는 `read -r ans`로 stdin 2번째 줄(`y`) 수신, 타 라벨 중복 안내 후 잠금, 백업, 원자 교체 저장
- `cct rm <라벨> [--force]`, `cct rename <기존> <새>`, `cct off`: 비대화식(`rm`은 `--force`), `off`는 활성 파일 삭제와 현재 셸 env 해제
- `cct refresh`, 활성 전환: `refresh`는 셸 로컬 전용이라 서버 대행 불가(안내만 표시), 실행 없는 활성 전환 서브커맨드 부재(`cct <라벨>`은 항상 `claude` 실행, 내부 `_cct_active_change_locked write <라벨> <현재토큰>`이 잠금 중 `cct-active` 기록, 토큰 인자는 "선택 중 변경" 가드)

### 2.2 usage 프로브 상세 (`_cct_usage_one`, 서브셸)

1. 프리미엄 프로브: `POST https://api.anthropic.com/v1/messages`, `Authorization: Bearer <tok>`은 `curl` `-H @-` stdin 전달(argv 노출 금지), 추가 헤더 `anthropic-version: 2023-06-01`, `anthropic-beta: claude-code-20250219,oauth-2025-04-20`, `user-agent: claude-cli/2.1.75 (external, cli)`, `x-app: cli`, 본문 `{"model":"$CCT_USAGE_PROBE_MODEL"(기본 claude-fable-5),"max_tokens":32,"system":"You are Claude Code, Anthropic's official CLI for Claude.","messages":[{"role":"user","content":"hi"}]}`, 응답 헤더만 수신(`-D - -o /dev/null`, `-m 25`)
2. 표준 폴백: 1행 상태 코드 비 200 시 `denied=<코드 또는 무응답>` 설정 후 `anthropic-beta: oauth-2025-04-20`, `$CCT_PROBE_MODEL`(기본 claude-haiku-4-5-20251001), max_tokens 1로 재요청
3. 파싱 헤더: `anthropic-organization-id`(없으면 응답 실패), `anthropic-ratelimit-unified-5h-{utilization,reset,status}`, `...-7d-{...}`, `...-7d_oi-{...}`(7f, 7일 프리미엄, 프리미엄 성공 시만), 값 `utilization`(0~1 소수), `reset`(epoch 초), `status`(allowed, allowed_warning, rejected)
4. 숫자 가드, 시각 고정: `utilization`은 `''|.|*[!0-9.]*|*.*.*` 필터와 `awk` `LC_ALL=C`(쉼표 로케일 방지), `reset`은 `*[!0-9]*` 필터와 `10#`(10진수 강제), `CCT_USAGE_NOW` 숫자 시 `now` 고정(결정적 테스트)
5. 비용, 공식 API 불가: 프리미엄 최대 32 출력 토큰과 폴백 1 출력 토큰(실제 호출로 해당 계정 5h, 7d 창 소비, 6계정 30분 주기 시 하루 약 288회, 약 9천 토큰), setup-token은 `user:inference` 스코프뿐이라 공식 `/api/oauth/usage` 403(메모리뱅크 실측, 헤더가 유일 경로라 공식 API 시도 금지)

### 2.3 프로브 0회 소스: statusline 캐시

- 생성: `~/.claude/statusline-command.sh`(읽기 전용 참고)가 Claude Code statusline 입력에 `rate_limits`가 있을 때 `~/.claude/orca-usage-cache.json`에 입력 JSON 전체를 원자 기록(Orca 사용량바 브리지 부산물, 수정 금지)
- 허용 필드: `rate_limits.five_hour.{used_percentage,resets_at}`, `rate_limits.seven_day.{used_percentage,resets_at}`, `model.display_name`, `context_window.used_percentage`, `cost.total_cost_usd`, `version`, 관측 시각은 파일 mtime
- 노출 금지: `cwd`, `workspace`, `transcript_path`, `session_id`, `scratchpad_dir`(경로와 세션 식별자, [보안](README.md#보안))
- 한계: 계정 라벨 부재(읽는 시점 `cct-active`로 추정 표기), 세션 부재 시 갱신 정지(stale 표기 필요), `7d_oi`(7f, 7일 프리미엄) 없음

### 2.4 네트워크와 배치 환경

- Tailscale: 1.98.9 macOS GUI 배포판, CLI `/Applications/Tailscale.app/Contents/MacOS/Tailscale`(`tailscale` PATH 미등록), MagicDNS `my-mac.example.ts.net`, 파일과 폴더 직접 서빙 불가("Path serving is not supported on macOS due to sandbox restrictions"), 포트 프록시만 지원([상시 실행과 테일넷 공개](README.md#상시-실행과-테일넷-공개))
- 기존 `tailscale serve` 매핑: `:443 → 127.0.0.1:9999`, `:8443 → 127.0.0.1:8888`(Hindsight 게이트웨이), `:8444 → 127.0.0.1:8790`(목업 정적 서버, 매핑 유지 후 8790 프로세스만 교체)
- 포트, launchd: `8787`은 Hindsight-Crew rerank-server(uvicorn) 점유(종료와 사용 금지), 기존 `com.bkan.cct-dash-mockup`(`~/Library/LaunchAgents/com.bkan.cct-dash-mockup.plist`, KeepAlive)이 `/opt/homebrew/bin/python3 -m http.server 8790 --bind 127.0.0.1 --directory ~/cct/dashboard/mockup` 실행(WP4 교체)
- 도구, 기기: `/opt/homebrew/bin/python3` 3.14.7, `/opt/homebrew/bin/uv` 0.11.26, pnpm 11.15.1, node 26.4(프론트 빌드 없어 node, pnpm 불필요), 테일넷 기기 my-pc(Windows), my-wsl(`~/.ssh/config` Host)

### 2.5 목업

- 파일, 구성: `dashboard/mockup/index.html`(408줄, 바닐라 JS, 외부 리소스 0개), 샘플 객체 `S`가 `/api/state` 의도 스키마(`?write=1`로 쓰기 모드 미리보기), 스크린샷 `~/cct/dashboard/mockup/screenshots/`(desktop-1400, mobile-400, write-mode-1400)
- 화면 요소([화면](README.md#화면)): 헤더(서버 칩, 마지막 프로브, 오늘 프로브 예산, 자동 갱신 0, 15, 30, 60, 전체 갱신, 활성 해제, 쓰기 모드 토글), 지갑 칩(`status`, `doctor`), 추천 배너(5h 다음 7d 여유순 정렬, 활성과 동일 계정과 `rejected` 제외, `cct <라벨>` 복사와 활성화), 활성 세션 라이브, 계정 카드(갱신, 점검, 지문, 복사, 활성화, 쓰기 모드 이름 변경과 삭제, 등록 카드), 24시간 초기화 타임라인, `doctor` 패널, 실행 로그, 명령 매핑 표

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

- `cct` 호출 유지: Python 프로브 재구현 금지, 헤더 계약과 폴백과 잠금 트랜잭션을 `cct` 한 곳에 집중([구성](README.md#구성))
- 최소 서브커맨드: 기계 판독(`usage --json`)과 실행 없는 활성 전환(`use`)만 추가, 나머지 단순 텍스트는 직접 파싱
- 네트워크, 권한: 127.0.0.1 바인드 고정, `tailscale serve` 노출, 테일넷 기기는 BK 소유라 v1 인증 생략하고 쓰기만 헤더 게이트 적용([보안](README.md#보안))
- 프론트, 영속: 빌드 없는 단일 HTML에서 추천과 중복 판정 처리(서버는 사실만 반환), 단일 JSON 파일 영속(기록 DB v1 제외)

## 4. API 계약

### 4.1 `cct usage --json [라벨|--all]` 출력

- 형식: 라벨당 JSON 한 줄(NDJSON, 단일 라벨은 1줄), 헤더 문구("구독 사용량 ..."), 빈 줄, ANSI 생략, stdout은 JSON 전용, stderr 출력 없음
- 종료 코드: 사용법과 라벨 오류만 2, 그 외 0(토큰 없음과 응답 실패는 `state`로 표현)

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
| `state` | `ok`, `no_token`(빈 값), `no_response`(`org` 없음) |
| `org` | `anthropic-organization-id` 앞 8자(`[A-Za-z0-9_-]` 외 `null`, `fp` 동일 절단) |
| `utilization`, `reset`, `status` | 숫자 가드 통과 원문 숫자, 정수 가드 통과 정수, `[a-z_]+` 통과(실패 시 `null`) |
| `5h`, `7d`, `7d_oi` | 창 헤더 없으면 `null` |
| `premium_http`, `denied`, `fallback` | 3자리 숫자 또는 `null`, 비 200 코드 문자열 또는 `"no_response"`(200은 `null`), 폴백 여부 |
| `now` | `CCT_USAGE_NOW` 우선, 없으면 `date +%s` |

화이트리스트 통과 문자열만 써 이스케이프를 생략한다. `builtin printf`로 한 번에 조립하고 검증 실패 값은 반드시 `null`로 내려 따옴표 삽입을 차단한다.

### 4.2 서버 HTTP API (`server.py`)

- 공통: JSON 요청과 응답(`Content-Type: application/json`), 오류 `{"error":{"code":"<snake_case>","message":"<한국어>"}}`(4xx, 5xx), 응답과 로그에 토큰 노출 금지, 쓰기(★)는 `X-CCT-Write: 1` 없으면 403 `write_disabled`

| 메서드, 경로 | 동작 | cct 호출 | 비고 |
|---|---|---|---|
| GET / | `web/index.html` | - | 캐시 금지 헤더 |
| GET /api/state | 캐시 상태 조회 | `status`, `doctor`, `ls`(5초 캐시 오프라인) | 프로브 금지 |
| POST /api/refresh `{"label":"main"}` 또는 `{"all":true}` | usage 프로브 | `usage --json <라벨>` 병렬(최대 6) | 비동기 시작(진행 중 200 `started: false`), 같은 라벨 60초 내 재요청은 429 `too_soon`([갱신 정책](README.md#갱신-정책)) |
| POST /api/check `{"label"}` | 토큰 점검 | `check <라벨>`(rc → valid, invalid, missing) | 실제 호출, 결과와 시각 저장 |
| POST /api/fp `{"label"}` | 지문(선택) | `fp <라벨>` 또는 usage 파생 | 파생 대체 가능 |
| POST /api/use `{"label"}` | 활성 전환 | `use <라벨>` | `hint: "열린 터미널은 cct refresh"` |
| POST /api/off | 활성 해제 | `off` | - |
| POST /api/add ★ `{"label","token","overwrite":false}` | 계정 등록 | `add <라벨>`(stdin `token\n`, overwrite 시 `y\n`) | stdin 전용, 본문 로깅과 argv와 응답과 예외 노출 금지([보안](README.md#보안)) |
| POST /api/rm ★ `{"label"}` | 계정 삭제 | `rm <라벨> --force` | - |
| POST /api/rename ★ `{"old","new"}` | 이름 변경 | `rename <기존> <새>` | - |
| POST /api/settings `{"auto_min":0\|15\|30\|60}` | 자동 갱신 설정 | - | 15 미만 양수 400 `below_floor`, 영속 |
| GET /api/live | statusline 캐시 | - | `/api/state` 포함 |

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

목업 `S.accounts[i]` 대응(변환 함수 1개로 목업 렌더 코드 재사용): `token` → `has_token`, `ok` → `usage.state=="ok"`, `probeAt` → `usage_at`, `org` → `usage.org`, `w5`, `w7`, `wf` → `usage.windows["5h"/"7d"/"7d_oi"]`(`u` → `utilization`, `r` → `reset`, `s` → `status`), `denied` → `usage.probe.denied`, `check.res` → `check.result`

## 5. 작업 패키지

순서는 WP1 → WP2와 WP3(4.2절과 4.3절 계약 기준 병렬, WP2 `--fake` 선행 시 WP3 검증 유리) → WP4 → WP5다.

### WP1. cct: `usage --json`과 `use` 서브커맨드

- 대상, 동기화: `~/cct/cct.sh`, `~/cct/tests/cct_test.sh`, `~/cct/README.md`, `~/cct/README.en.md`, `~/cct/CHANGELOG.md` 수정, 테스트 통과 후 `cp ~/cct/cct.sh ~/.claude/cct.sh` 동기화와 `diff -q` 확인(`install.sh`는 rc 파일 수정으로 미사용)
- `_cct_usage` 파싱: `--json` 위치 무관 파싱(중복 금지, `[ "$#" -le 2 ]`, `--json` 제외 1개 이하), 사용법 `[--json]` 추가, JSON 모드 헤더와 라벨 간 빈 줄 생략
- `_cct_usage_one` JSON 분기: `$2`가 `json`일 때 분기(서브셸이라 전역 변수 금지, 인자 전달), 프로브와 파싱 공유, 4.1절 헬퍼(`_cct_usage_json_num`, `_cct_usage_json_int`, `_cct_usage_json_word`, 실패 시 `null`) 추가, 토큰 없음과 응답 실패도 4.1절 형식 출력
- `_cct_use`(`cct use <라벨>`): `_cct_validate_label`, 예약어 거부, `_cct_wallet_require_safe` 검증, 토큰 없으면 `❌ '<라벨>' 토큰 없음`(rc 1), `CCT_STICKY=0`이면 `❌ sticky 가 꺼져 있어 use 는 의미 없음`(rc 1), 인자 오류 rc 2, `_cct_active_change_locked write "$label" "$tok"` 성공 후 `CCT_STICKY` 활성 시 `_cct_apply_env "$tok"`, `_cct_gjc_guard` 순으로 호출하고 `✓ 활성 = <라벨> (열린 다른 셸은 cct refresh)` 출력
- 선언, 문서: 예약어 목록, `cct()` case, `_cct_help`, 상단 주석 표, README(ko/en) 명령 표, CHANGELOG(BREAKING: 예약어 `use` 추가) 갱신
- 테스트 `test_usage`(기존 `curl` shim과 픽스처): (a) `--json alpha` 기대 JSON(`CCT_USAGE_NOW` 고정), (b) 프리미엄 429 → `denied:"429"`, `fallback:true`, `7d_oi:null`, (c) 토큰 없음 → `state:"no_token"`, rc 0, (d) `org` 없음 → `state:"no_response"`, (e) 비숫자 `utilization`, 다중 점, 선행 0 `reset` → `null`, (f) `--json --all` 줄 수와 라벨 수 일치, 헤더 부재, (g) `--json a b`와 `--json --json a` rc 2, (h) stdout `python3 -c 'import json,sys;[json.loads(l) for l in sys.stdin if l.strip()]'` 통과
- 테스트 `test_sticky`: 전환 후 `cct-active` 내용과 rc, 토큰 없음 rc 1, 예약어 rc 2, `CCT_STICKY=0` rc 1, 잠금 점유 중 실패 확인
- 검증, 수용: `shellcheck cct.sh tests/cct_test.sh`, `bash -n`, `bash tests/cct_test.sh all`, `zsh -fc 'source cct.sh; cct usage --json --all'`(픽스처 1회), 기존 텍스트 출력과 rc 바이트 불변, JSON 라벨당 1줄 파싱 통과, 설치본 동기화 완료

### WP2. 서버 `dashboard/server.py`

- 형태, 실행: PEP 723(`# /// script`, `requires-python = ">=3.12"`, `dependencies = []`) 단일 파일, 표준 라이브러리 전용(`http.server.ThreadingHTTPServer`, `subprocess`, `json`, `threading`, `concurrent.futures`, `argparse`, `pathlib`, `time`, `re`), 실행 `uv run --script dashboard/server.py --bind 127.0.0.1 --port 8790`
- 옵션(기본값): `--bind`(`127.0.0.1`, 다른 값 경고), `--port`(`8790`), `--web-dir`(`<script dir>/web`), `--state-file`(`~/.claude/cct-dash-state.json`), `--cct`(`~/.claude/cct.sh`), `--fake`(픽스처 대체), `--log-level`
- `cct` 호출(고정): `subprocess.run(["/bin/zsh","-f","-c",'source "$1"; shift; cct "$@"',"cct-dash",CCT_SH,*args], env=CLEAN_ENV, input=stdin_text, capture_output=True, text=True, timeout=T)`, `-f`로 rc 미로드 후 명시 source(`zsh -l -c`, `zsh -i`는 `.zshrc` 미로드와 부모 env 오염으로 금지)
- 격리, 타임아웃, 마스킹: `CLEAN_ENV = {"HOME": home, "PATH": "/opt/homebrew/bin:/usr/bin:/bin:" + home + "/.local/bin", "LC_ALL": "C", "TERM": "dumb", "CCT_STICKY": "0"}`(서버 `ANTHROPIC_*`, `CLAUDE_*` 미상속, `~/.local/bin`은 `cct check`용 `claude` 경로), 타임아웃 usage 60초(curl 25초 × 2 + 여유), check 45초, 그 외 15초(초과 시 rc 124 로깅), 저장과 로깅 전 `re.sub(r"sk-ant-[A-Za-z0-9_-]{8,}", "sk-ant-***", s)` 마스킹, `/api/add`는 stdin 기록과 예외 포함 금지
- `State`: 잠금, 임시 파일 후 `os.replace` 원자 저장(mode 600), 키 `accounts{label:{usage,usage_at,check}}`, `settings{auto_min}`, `budget{day,usage_probes,check_probes}`, `log[≤200]`
- `Cct`, `FakeCct`: `usage(label) -> dict`(NDJSON 첫 줄 파싱, 실패 시 `state:"parse_error"`, rc와 stderr 로깅), `status()`, `doctor()`, `ls()`(정규식 `^\s*cct (\S+)(\s+\(비어있음\))?(\s+← 활성)?\s*$`), `check(label) -> rc`, `use`, `off`, `add`, `rm`, `rename`, `FakeCct`는 `dashboard/tests/fixtures/*.ndjson`과 텍스트 픽스처(목업 7계정 시나리오)를 0.3초 지연 반환
- 실행기, 스케줄러, 리더, 예산, 정적: `ThreadPoolExecutor(max_workers=6)`, 라벨별 `Lock`, 전역 `refreshing`, 라벨별 마지막 프로브 시각으로 60초 `too_soon`, 스케줄러 `settings.auto_min`(0 비활성, 하한 15) 주기 `refresh_all`과 `next_auto_at` 노출(시작 직후 미실행, [갱신 정책](README.md#갱신-정책)), statusline 리더는 mtime과 화이트리스트 추출(10분 이상 `stale:true`), 예산은 로컬 자정 초기화(`est_tokens = usage_probes*32 + fallback 횟수 + check_probes*1`), 정적 서빙 `web/` 정규화(상위 탈출 차단, `Cache-Control: no-store`)
- 테스트(`dashboard/tests/test_server.py`), 수용: `uv run --with pytest pytest dashboard/tests -q`, 전부 `--fake`(실제 `cct` 호출 테스트 금지), 항목은 NDJSON과 `status`, `doctor`, `ls` 파서, 토큰 마스킹, 쓰기 게이트 403, `too_soon` 429, `settings` 하한 400, mode 600 저장과 재시작 복원, `/api/add` stdin(`token\n`, `token\ny\n`)과 argv 미포함(`FakeCct` 인자 검사), 시작 직후 자동 프로브 미실행, statusline 화이트리스트(경로 제외), 수용 기준은 `--fake` 4.3절 스키마와 전 엔드포인트 동작, WP5 승인 전 실프로브 0회

### WP3. 프론트 `dashboard/web/index.html`

- 상태, 단추: `mockup/` 유지 후 복사해 시작, 샘플 `S`, `sampleProbe`, `simulate` 지연 제거, `fetch('/api/state')` 결과를 `toView(state)`로 변환해 기존 렌더 재사용, 단추는 POST 후 응답 `state`로 재렌더(실패 시 `error.message` 토스트, 진행 중 disabled와 기존 스피너 CSS)
- 쓰기, 폴링, 예산, 보안: 쓰기 토글 활성 시 `X-CCT-Write: 1` 첨부(`sessionStorage` 저장, `?write=1` 유지), `/api/state` 30초 폴링(프로브 없음, 카운트다운 재렌더, `refreshing:true`면 전체 갱신 스피너), 자동 갱신 변경 시 `POST /api/settings`, 예산 칩 서버 값 사용, 라이브 카드 `stale`과 `label_guess` 추정 문구 표시, 등록 폼 제출 즉시 입력 비우고 본문 생성 직후 토큰 변수 `null`, 외부 리소스 0개, 빌드 0단계, em dash 금지
- 렌더 검증(필수), 수용: `uv run --script dashboard/server.py --fake --port 8799` 실행 후 Chrome headless(`--headless=new --disable-gpu --hide-scrollbars --virtual-time-budget=3000 --user-data-dir=/tmp/<고유>`)로 데스크톱(`--window-size=1400,1800`)과 모바일 400px(`<iframe src="http://127.0.0.1:8799/" style="width:400px;height:2600px">` 임시 HTML, `--window-size=400,2600`, iframe 래퍼 필수) 촬영, 이미지 육안 확인(`view_image` 등)으로 잘림과 겹침 수정(정적 검사로 대체 불가), 수용 기준은 fake 서버 전 단추 API 연동과 스크린샷 3종(데스크톱, 400px, 쓰기 모드) `dashboard/screenshots/` 저장

### WP4. 배치

- plist 템플릿(`dashboard/launchd/com.bkan.cct-dash.plist`): `ProgramArguments` `/opt/homebrew/bin/uv run --script /Users/you/cct/dashboard/server.py --bind 127.0.0.1 --port 8790`, `WorkingDirectory` `/Users/you/cct/dashboard`, `RunAtLoad`와 `KeepAlive` true, `StandardOutPath`와 `StandardErrorPath` `/Users/you/Library/Logs/cct-dash.log`, `EnvironmentVariables` `PATH=/opt/homebrew/bin:/usr/bin:/bin`만 설정
- 교체, 확인: (1) `launchctl bootout gui/$(id -u)/com.bkan.cct-dash-mockup`, (2) 목업 plist `dashboard/launchd/com.bkan.cct-dash-mockup.plist` 이동(되돌리기용), (3) 새 plist `~/Library/LaunchAgents/` 복사 후 `plutil -lint`, (4) `launchctl bootstrap gui/$(id -u) <plist>`, (5) `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8790/` 200과 `/api/state` JSON 확인, `:8444 → 8790` 매핑은 유지하고 `Tailscale serve status`만 확인
- 되돌리기, 해제: 되돌리기는 새 잡 `bootout` 후 목업 plist `bootstrap`, 완전 해제는 `Tailscale serve --https=8444 off` 후 잡 `bootout`

### WP5. 마무리

- 문서: `dashboard/README.md`(실행, 배치, API, 보안, 비용 정책, 되돌리기), 루트 README(ko/en) 명령 표(`usage --json`, `use`), CHANGELOG 갱신
- 로컬 커밋(push는 BK): WP1 `feat(cct): usage --json 출력과 use 서브커맨드`, WP2와 WP3 `feat(dashboard): cct 대시보드 서버·웹 UI`, WP4 `chore(dashboard): launchd 배치 템플릿`, 한국어 메시지, 비자명 결정은 `~/.claude/docs/commit-lore.md` trailer 사용(예: `Constraint: setup-token 은 user:inference 스코프만 있어 /api/oauth/usage 가 403, rate-limit 헤더가 유일한 사용량 소스`, `Rejected: 서버에서 프로브 재구현 | 헤더 계약·폴백이 두 곳으로 갈라짐`, `Not-tested: 실계정 프로브는 픽스처만, 실호출 1회는 BK 승인 뒤`)
- 실계정 검증: 기본 미실행(BK 지침: "테스트는 하지 말고 내가 확인함"), 꼭 필요 시 사전 확인 후 승인되면 `POST /api/refresh {"all":true}` 정확히 1회(6계정 × 프리미엄 32토큰)
- 메모리뱅크: Hindsight `personal-bk`(MCP `mcp__memory_vault__retain`) 지원 런타임이면 WP 완료마다 `[완료] ...` 한 줄 retain, 태그 `project:cct`와 `kind:completion`(결정 `kind:decision`, 함정 `kind:gotcha`) 필수(태그 누락 시 거부)

## 6. 양보 불가 규칙

### 보안

- 토큰, 바인드, 게이트: 응답, 로그, 예외, argv, 프로세스 목록, 커밋, 스크린샷 토큰 금지(stdin 전용), `127.0.0.1` 고정(`0.0.0.0` 금지, `tailscale serve` 전용), 쓰기 게이트 `X-CCT-Write: 1` 누락 시 403(프론트 토글 기본 비활성), statusline은 2.3절 화이트리스트만 노출([보안](README.md#보안))
- 직접 접근 금지: `~/.claude/tokens.env`, `cct-active`, `statusline-command.sh`, `orca-usage-keeper.sh`, 키체인 직접 읽기, 쓰기 금지(지갑 변경은 `cct` 명령 전용)

### 비용

- 프로브 0회, 갱신 하한: 개발과 테스트 중 `--fake`와 픽스처만 사용(`cct check` 포함), 자동 갱신 하한 15분 서버 강제(클라이언트 값 미신뢰), 서버 시작 직후 자동 프로브 금지([갱신 정책](README.md#갱신-정책))

### 스택과 문서

- 스택, 문체: Python 3.12 이상, `uv run --script`, 의존성 0개, JS 빌드 금지, 코드 주석과 커밋과 문서는 한국어(em dash 금지, 하이픈(`-`) 사용)
- 범위, 관행, 보존: 요청 범위 최소 수정(죽은 코드 미정리), `cct` 기존 출력과 rc와 보안 관행(`builtin printf`, `_cct_system` 절대경로, `curl` stdin 헤더, `unset -f` 하드닝, 서브셸 격리) 준수, 8787 프로세스와 기존 `tailscale serve`(443, 8443)와 Orca 브리지 보존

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

- Chrome headless 400px 왜곡: `--window-size=400`은 최소 창 폭(약 500px)으로 레이아웃 후 400px로 잘려 가짜 오버플로가 생기므로 iframe 래퍼 필수
- zsh, env 오염: `zsh -l -c`는 `.zshrc` 미로드라 `cct` 부재(`zsh -f -c 'source ~/.claude/cct.sh; ...'` 사용), 부모 `ANTHROPIC_BASE_URL` 등 오염 방지에 격리 env 필수
- `_cct_usage_one` 서브셸: `unset -f` 하드닝과 서브셸을 쓰므로 새 헬퍼 호출은 가능하나 전역 변수 전달 불가(인자 전달 필수)
- `utilization` 반올림: 소수(0.505)를 `_cct_usage_pct`가 51%로 반올림하므로 JSON은 원문 소수를 내고 프론트(`pct()`)에서 반올림 처리
- 초기화 시각 겹침: 7d와 7d_oi `reset` 동일 계정이 많아 목업 CSS 상하 오프셋으로 처리
- `cct add` 덮어쓰기: 첫 줄만 주면 `read -r ans`가 EOF로 취소되므로 stdin 두 번째 줄 응답 필수
- 공개 저장소 유출 방지: `dashboard/` 안 상태 파일, plist 실물, 스크린샷에 라벨 외 정보 금지, 상태 파일은 `~/.claude/` 아래만 저장
- 기타 실측: Tailscale 파일 서빙 불가와 포트(8787, 8790)는 2.4절, `cct check` PATH(`/Users/you/.local/bin`)는 WP2, 설치본 동기화는 WP1 참고

## 9. BK 확인이 필요한 미결 항목

1. 서브커맨드 이름: `use`(권장)와 `select` 중 선택(`select`는 셸 예약어 혼동 소지)
2. 쓰기 작업 범위, 기본값: add, rm, rename v1 포함 여부와 서버 `--allow-write` 기본값 결정
3. 자동 갱신 기본값: 30분(하한 15분, 6계정 하루 약 288회 프로브) 유지 여부
4. `/api/fp` 구현: 별도 구현과 `usage` 파생(org와 7d.reset 동일 판정, 권장) 중 선택
5. push 시점: 로컬 커밋까지만 진행, push는 BK 수행 가정

## 10. 참고 경로

본문에 나온 주요 경로 요약이다(상세는 2절, WP1, WP4, WP5 참고).
