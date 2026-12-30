# cct 로컬 프록시와 맥 마스터 즉시 계정 전환 계획

작성일: 2026-12-07, 기준 커밋: `c65225c`(main), 확인 버전: Claude Code 2.1.337 (최신 확인), 판본: 1차, 2차 계획 리뷰(FAIL) 반영판

## 0. 목표와 범위 변경

대시보드 전환 시 모든 연결 런타임(맥과 다른 기기)이 세션 재시작 없이 다음 요청부터 그 계정의 한도를 쓴다([구조와 계정 전환](../README.md#구조와-계정-전환)).

- **전환 기준("다음 요청부터")**: 대시보드 전환 API 성공 뒤 마스터 1초 내 상태 변경, 연결 기기 그 뒤 1초 내 적용(테스트 7-8 합계 2초 상한, 실측은 8(a)), 이후 요청만 새 계정 사용, 이미 upstream으로 나간 요청 유지, 끊긴 기기는 재접속 시 적용(기기 상태는 [로컬 프록시](../dashboard/README.md#로컬-프록시-선택))
- **범위 변경**: 2026-12-07 BK 결정(1절)으로 "프록시, 데몬으로 키우지 않는다" 번복, 같은 PR에서 `AGENTS.md` 목표 절과 README, README.en "의도적으로 하지 않는 것" 수정
- **유지 원칙**: 사용률 기반 선택 금지, 429 때만 사용자 폴백 순서 자동 전환, 선택 설치(설정 파일 없으면 새 분기 전부 비활성), 유일한 예외는 `proxy` 예약어(기존 라벨은 `cct run proxy`, CHANGELOG 기록)

## 1. 고정 구조 (BK 결정, 변경 불가)

- **기기별 로컬 프록시**: 기기마다 배치, 런타임은 `ANTHROPIC_BASE_URL`로 자기 로컬 프록시 연결(다른 기기가 꺼져도 단독 동작)
- **맥 마스터**: 전역 계정은 맥 마스터 한 곳에서만 결정
- **B안 토큰 배포**: 마스터가 라벨과 토큰 동시 배포, 정본 지갑은 맥 `~/.claude/tokens.env` 하나, 원격은 메모리 보관, 테일넷 내 전송
- **상태 신호**: 로컬 프록시가 마스터에 long-poll 구독(재접속 시 현재 상태부터 수신, 버전 단조 증가)
- **마스터 부재**: 마지막 계정으로 계속 동작(전환만 불가)
- **429 처리**: 스트림 바이트 전송 전이면 폴백 다음 계정 즉시 재시도, 마스터 보고로 전 기기 동기화, 기존 막힘 기록과 프로브 규칙 재사용
- **비상구**: healthz 무응답 시 직결(apiKeyHelper 런별 폴백 포함) 복귀, 프록시 시작 세션에는 apiKeyHelper 미부착
- **감시자 재시작**: macOS launchd KeepAlive, Windows 작업 스케줄러와 자체 supervise 루프

## 1.5 확인된 전제

- **OAuth 헤더**: Claude Code 2.1.337이 `ANTHROPIC_BASE_URL=http://127.0.0.1:<포트>`에도 `Authorization: Bearer sk-ant-oat…`, `anthropic-beta: oauth-2025-04-20,…`, 경로 `/v1/messages?beta=true` 전송(2026-12-07 스파이크, 같은 날 헤더 기록 리스너 재확인)
- **압축 헤더**: 클라이언트 `Accept-Encoding: gzip, deflate, br, zstd` 확인, 프록시는 upstream에 `Accept-Encoding: gzip`만 요청(2.7절)
- **토큰 교체 응답**: Authorization 교체만으로 200 응답, 사용률 헤더도 바뀐 계정 값(스파이크)
- **요청 ID와 usage**: 프록시 초안 실제 계정 `claude -p --model haiku` 1회 실측(2026-12-07)에서 대화 기록(jsonl) assistant `requestId` = upstream `request-id`(프록시 `rid`), 실제 usage(입력, 출력 토큰) 읽기 확인, 제목 생성 같은 부가 요청은 프록시 기록에만 존재

## 2. 구성 요소

### 2.1 `cct-proxy.py` (새 파일)

- **배치와 설치**: 저장소 루트 배치, `install.sh`가 `~/.claude/cct-proxy.py`(mode `700`)로 임시 파일과 `mv` 설치(`cct-fallback.sh`, `cct-token.sh` 동일, `curl | bash` 원격 받기 포함), `tests/cct_test.sh` 원격 받기 기대값 4에서 5로 변경
- **실행 환경과 호환**: 표준 라이브러리 전용, PEP 723(`requires-python = ">=3.12"`, 의존성 없음), `uv run --script cct-proxy.py <명령>` 실행, macOS, Linux, Windows 공용(`fcntl`, `os.fork`, POSIX 시그널 미사용)
- **명령**:
  - `serve [--config PATH]`: 로컬 프록시 실행(`master`가 `"local"`이면 맥 마스터 겸임)
  - `supervise [--config PATH]`: `serve` 자식 실행, 종료 시 1→2→4…최대 30초 백오프 재시작(60초 초과 생존 시 1초 초기화, Windows 작업 스케줄러 호출)
  - `install-task [--uv PATH]`, `uninstall-task`: Windows `schtasks`(로그온 시, 현재 사용자)에 `uvw.exe` 절대 경로로 `run --script <절대 경로> supervise` 등록, `uninstall-task`는 작업 종료(`/End`)와 삭제 뒤 남은 `serve` 자식을 `/_cct/healthz`의 `pid`로 종료
  - `status [--json]`: 로컬 프록시 healthz 출력(토큰 미출력)
  - `restart [--config PATH]` (macOS, Linux, `cct proxy restart`): `SO_REUSEPORT`로 임시 `serve --standby`를 같은 포트에 띄우고 옛 PID에 SIGTERM 전송, 옛 프로세스는 신규 연결 거부 후 진행 요청 완료 시 종료, OS 관리자가 새 프로세스 기동, `<설정>.run`(pid, build, started) 확인 뒤 임시 프로세스 종료(2026-12-29)
- **설정 파일** (`~/.claude/cct-proxy.json`, mode `600`, Windows `%USERPROFILE%\.claude\cct-proxy.json`):
  - 맥(마스터): `{"port": 8781, "master": "local", "master_port": 8782, "device": "<이름>"}`
  - 원격: `{"port": 8781, "master": "http://<맥 테일넷 이름>:8782", "device": "<이름>", "device_key": "<64 hex>", "client_key": "sk-ant-oat01-cctproxy-<40 hex>"}` (`cct proxy pair` 생성, 2.2절)
  - 선택 키: `bind`(기본 `["127.0.0.1"]`), `upstream`(기본 `https://api.anthropic.com`, 테스트 가짜 upstream용), `log`(기본 `~/.claude/cct-proxy-log.jsonl`), `wallet`(기본 `CCT_ENV_FILE` 또는 `~/.claude/tokens.env`), `cct_fallback`(기본 `~/.claude/cct-fallback.sh`)
  - 경로 우선순위: 셸 cct와 대시보드는 `CCT_PROXY_CONFIG`(기본 `~/.claude/cct-proxy.json`)에서 `port`, `log` 읽기, 마스터 지갑은 설정 `wallet`, `CCT_ENV_FILE`, 기본값 순서, `cct proxy install`은 설치 시점 `CCT_ENV_FILE` 절대 경로를 `wallet`에 기록해 서비스, 대시보드, CLI 지갑 통일
- **포트**: 8781 로컬 프록시, 8782 마스터(8790 대시보드, 8791과 8792는 이 맥의 기존 점유 포트)

### 2.2 마스터 상태와 셸 명령 (cct.sh)

- **상태 파일**: `<지갑>.fallback/proxy`(mode `600`, 폴백 잠금 내 기록), 한 줄 `epoch<TAB>version<TAB>label<TAB>label_since<TAB>updated<TAB>reason`
  - `epoch`: 최초 생성 시 무작위 16진 16자(삭제 후 재생성 시 변경)
  - `version`: 폴백 잠금 내 전역 라벨 변경(`use`, `rate_limit`, `wallet`), `_cct_fb_blocked_put`(막힘 추가, 연장, 해제, 프로브 반영), `order` 저장, 지갑 변경(`_cct_fb_on_wallet_change`)마다 +1(상태 파일 없으면 미동작)
  - `label_since`: 현재 전역 라벨이 된 version(늦은 429 필터용, 4절)
- **초기화와 지갑 변경**: 상태 파일 없으면 `proxy-snapshot`이 생성(유효 토큰 활성 라벨, 없으면 `_cct_svc_pick_next ""` 첫 계정, 지갑 비면 빈 라벨로 `ok:false`, 503), rename이 전역 라벨을 바꾸면 새 이름으로, rm이 전역 라벨을 지우면 `_cct_svc_pick_next` 다음 계정(후보 없으면 빈 라벨, 사유 `wallet`)
- **`cct proxy` 서브커맨드** (오프라인, 대시보드 공용):
  - `cct proxy use <라벨>`: 전역 전환, 상태 파일만 기록(미존재 시 생성), 막힌 계정 거부(rc 1, `fallback switch` 동일), 토큰 없음 rc 1, 형식 오류 rc 2, 2026-12-11 변경으로 `cct use`와 통합(마스터 기기 `cct use`도 전역 전환, 헬퍼 런과 활성 계정 포함, [구조와 계정 전환](../README.md#구조와-계정-전환))
  - `cct proxy state [--json]`: 상태 파일과 `/_cct/status`(기기별 마지막 접속, 적용 버전) 출력(토큰 없음, 무응답 시 `"proxy":"down"`)
  - `cct proxy pair <기기> --master <URL> --out <파일>`: 기기 키와 client_key 생성 뒤 원격 설정 JSON 전체를 `--out`(mode `600`, 기존 파일 거부)에 기록(화면 미출력), 마스터 `<지갑>.fallback/proxy-devices`에 `기기<TAB>sha256(키)<TAB>만든 시각` 기록(동명 기기 교체)
  - `cct proxy unpair <기기>`, `cct proxy devices [--json]`: 등록 기기 해제와 목록 조회
  - `cct proxy install`, `cct proxy uninstall`:
    - macOS `~/Library/LaunchAgents/com.cct.proxy.plist`(RunAtLoad, KeepAlive, 로그 `~/Library/Logs/cct-proxy.log`)
    - Linux `~/.config/systemd/user/cct-proxy.service`(Restart=always) 관리
    - 설치 시점 `command -v uv` 절대 경로(미발견 시 rc 1), `~/.claude/cct-proxy.py` 절대 경로, `serve --config <CCT_PROXY_CONFIG 절대 경로>` 사용(대시보드 `--proxy-config`, 기본 `~/.claude/cct-proxy.json`을 `CCT_PROXY_CONFIG`로 전달)
    - 설정 없으면 마스터 설정 생성
    - `uninstall`은 서비스 중지, plist와 unit 삭제, 설정 `.bak` 보관
    - 테일넷 노출(`tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`, 해제 `tailscale serve --tcp=8782 off`만)은 안내만 출력
    - 테스트는 `CCT_PROXY_LAUNCHCTL`, `CCT_PROXY_SYSTEMCTL` 대체
  - `proxy` 예약어: `cct.sh` `_cct_reserved_label`(183~185행), `dashboard/server.py`, `dashboard/web/app.js` `RESERVED` 동시 수정(저장소 테스트에 `proxy` 라벨 없음 확인)
- **내부 입구**: `cct-fallback.sh` `case "$sub"`(19~25행), 머리 주석(토큰 출력 규칙 `proxy-snapshot` 추가), `cct.sh` `_cct_fb_main`(2966행) 수정
  - `proxy-snapshot`: 폴백 잠금 내 상태 파일(없으면 생성), 순서, 지갑, 막힘을 JSON 한 줄 출력(`{"epoch","version","label","label_since","updated","reason","order":[포함 라벨, 순서대로],"tokens":{지갑 전체 라벨: 토큰},"fp":{라벨: 지문},"blocked":{라벨: 해제 epoch, 0=무기한}}`), 수동 전환과 통과 모드용으로 폴백 제외 라벨 포함, `[A-Za-z0-9_.-]` 외 토큰 라벨 제외, 마스터 프로세스 파이프 전용
  - `proxy-429 <라벨> <epoch초> <지문> <보고 version>`: 4절 규칙, `_cct_fb_blocked_put` 기록 ID를 `_cct_fb_probe`에 전달(논리 프로브 1회 = `cct usage --json` 1회, HTTP 최대 2회), `stopfail`처럼 stdin, stdout, stderr를 돌린 분리 백그라운드 실행으로 마스터 파이프 미점유
- **후보 선택**: 런 헬퍼용 `_cct_fb_pick_next` 유지, 프록시와 파이썬 재시도는 별칭 토큰(막힌 라벨과 같은 토큰) 제외하는 `_cct_svc_pick_next` 규칙 적용

### 2.3 마스터 프로세스 (`serve`, `master: "local"`)

- **파일 감시**: 0.2초마다 상태 파일, 지갑, `order`, `blocked`, `proxy-devices`의 (mtime, 크기, inode) 감시, 변경 시 `cct-fallback.sh proxy-snapshot` 호출(`/bin/zsh -f`로 cct.sh source 기존 입구, 고정 PATH, `CCT_ENV_FILE` 명시)
- **테스트 주입**: env `CCT_FALLBACK_TEST_PATH_TOOLS`, `CCT_FALLBACK_PROBE_SYNC`, `CCT_FALLBACK_NOW`, `CCT_FALLBACK_CCT_SH`, `CCT_ACTIVE_FILE`을 스냅샷과 429 호출에 전달(`CCT_FALLBACK_TEST_PATH_TOOLS=1`일 때만 PATH 전달로 가짜 `curl` 프로브 차단)
- **외부 편집과 상태 반영**: cct 밖 `tokens.env` 직접 편집 시 version 미변경, 잠금 내 스냅샷에서 같은 (epoch, version)인데 토큰, 순서, 막힘이 다르면 `proxy-bump`(잠금 내 version+1) 후 재읽기(실패 시 마지막 정상 상태 유지 후 다음 주기 재시도), (epoch, version) 변경 시 메모리 갱신과 대기 long-poll 깨우기
- **리스너와 공유**: `127.0.0.1:8782` 바인드(테일넷 노출은 2.2절과 [위협 모델](../README.md#위협-모델과-운영-보안), Funnel 금지), 맥 로컬 프록시는 같은 프로세스 메모리 직접 공유

### 2.4 cct 런처와 셸 (cct.sh)

- **사용 조건(`_cct_px_ready`)**: `CCT_PROXY`가 `0`이 아니고 설정 파일 존재, `_cct_px_healthz` 성공 시 사용, `_cct_px_port`는 설정에서 `awk`로 `"port": <숫자>` 추출(없거나 비숫자면 8781), `_cct_px_healthz`는 `_cct_system curl -s -m 1 -o <임시> -w '%{http_code}' http://127.0.0.1:<port>/_cct/healthz`로 HTTP 200과 `{"ok": true`(공백 0~1개, `ok` 첫 키) 시작만 성공(그 외 실패, 테스트는 source 후 재정의)
- **URL 소유권과 셸 경로**: `ANTHROPIC_BASE_URL`과 표식 `CCT_PROXY_URL`(같은 값) export, 제거는 둘이 같을 때만 수행(설정 삭제 뒤에도 표식으로 식별, [인증, 실행, 원격 기기](../README.md#인증-실행-원격-기기)), 셸 시작과 `_cct_apply_env`(`cct <라벨>`, `use`, `refresh`, `add`)에서 `_cct_px_ready`면 export, 아니면 unset(`cct off`, 활성 라벨 `rm`도 unset), 이 경로로 Orca 에이전트, `claude`, gjc, `claude -p` 자식이 프록시 경유(셸마다 루프백 healthz 1회, 최대 1초)
- **`cct <라벨>`, `cct`, `cct run`**: 모든 경로에서 `~/.claude/settings.json` 미수정
  - 프록시 모드(`_cct_px_ready`): 활성 계정 기록과 `_cct_apply_env` 유지(직결 복귀 대비), claude에 `ANTHROPIC_BASE_URL`, `CCT_PROXY_URL`, `CLAUDE_CODE_OAUTH_TOKEN`(시작 라벨 지갑 토큰) 전달, 헬퍼 `--settings`, 런 파일, `--resume` 계정 복원 미사용, 사용자 `--settings` 그대로 전달(내부 `apiKeyHelper` 있으면 경고 후 전달, 지갑 토큰이 아니면 프록시 401 경고)
  - 출력: `▶ 프록시 경유 실행 (전역 계정: <라벨>)`, 지정 라벨이 전역과 다르면 `⚠️ 계정은 전역 설정을 따름 - 바꾸려면 cct proxy use <라벨>`(전역 미변경)
  - 비상구(`_cct_px_ready` 실패): 기존 경로 실행, claude env에서 표식 규칙으로 `ANTHROPIC_BASE_URL`, `CCT_PROXY_URL` 제거

### 2.5 들어온 요청 인증과 모드

자격 증명은 `Authorization: Bearer <값>` 또는 `x-api-key: <값>`이며 둘 다 있고 다르면 400을 반환한다. 모드는 전달 전 한 번 정하고 바꾸지 않는다.

| 모드 | 조건 | upstream 자격 증명 | 429 재시도와 보고 | 기록 라벨 (거부 응답) |
|---|---|---|---|---|
| swap | 현재 토큰, 이전에 본 옛 토큰(사라진 뒤 24시간), 기기 `client_key` | 전역(또는 override) 토큰 | 적용 | 보낸 계정 |
| pass | 경로 `/_cct/pass/…`, 현재 또는 24시간 이내 옛 토큰 | 들어온 값 | 미적용 | 토큰 라벨 |
| passthrough | `sk-ant-api` 접두사 | 들어온 값 | 미적용 | 제외 |
| 거부 | 그 밖 | - | - | 401 `authentication_error` |

- **헤더와 비교**: swap 시 `x-api-key` 삭제, `Authorization` 교체, `anthropic-beta`에 `oauth-2025-04-20` 없으면 추가, 비교는 sha256과 `hmac.compare_digest`
- **바인드**: 루프백 전용(colima VM은 lima 사용자 모드 네트워크 `host.lima.internal` 호스트 루프백 도달 실측 후 불가 시 그 주소만 `bind` 추가, 인증 동일)
- **`client_key`**: `sk-ant-oat01-cctproxy-<40 hex>`(oat 접두사로 OAuth 선택 유도, upstream 미전송, 지갑 없는 원격 런타임 apiKey)
- **`unpair` 폐기**: 다음 long-poll부터 401, 원격은 마지막 상태와 메모리 토큰으로 계속 동작, 키 유출 시 수신 계정 토큰 재발급 필요([위협 모델](../README.md#위협-모델과-운영-보안))

### 2.6 원격 기기와 마스터 프로토콜

모든 요청에 `X-CCT-Device: <기기>`와 `X-CCT-Key: <device_key>`를 넣는다(`[a-z0-9-]{1,32}` 위반 400, `proxy-devices` sha256 불일치 401).

- **`GET /_cct/master/state?epoch=<e>&after=<v>&wait=<초, 0~25>`**: epoch 다르거나 version > after면 즉시 200, 아니면 변경까지 최대 `wait`초 대기 후 200, 변경 시 전체 스냅샷(`tokens` 포함, `label_since` 제외 가능), 미변경 시 `{"epoch","version","unchanged":true}`, 마스터는 기기별 마지막 접속과 적용 (epoch, version) 기록(`after=-1`은 미덮어쓰기, (epoch, version)이 마스터와 같으면 "적용 완료", 다르면 "대기", 마지막 접속 40초 초과면 "연결 끊김", [로컬 프록시](../dashboard/README.md#로컬-프록시-선택))
- **`POST /_cct/master/report`**: `{"label","status":429,"at":<epoch>,"fp":"<12 hex>","v":<보고한 쪽이 쓰던 마스터 version>}` 수신, `proxy-429` 실행 후 200 `{"ok":true}`(상태는 long-poll로만 변경)
- **`POST /_cct/master/log`**: `{"batch":"<무작위 id>","lines":[…]}` 줄별 키와 형식 검증(2.7절, `path` `^/[A-Za-z0-9/_.-]{0,120}$`), `device`를 접속 기기로 덮어 맥 기록에 최대 200줄 추가(최근 batch id 1,000개 중복 방지)
- **마스터 리스너(8782)**: `/_cct/master/*`만 응답(그 외 404, `/_cct/status`, healthz, 전달은 로컬 포트 전용)
- **클라이언트**: `/state` long-poll은 단일 스레드 순차 요청(구 응답 역전 방지), 보고(5초 내 전송)와 기록은 별도 스레드, 연결 사용, 기록 batch는 200 뒤 삭제(마스터 기록 후 응답 유실, 재시작 시 1회 중복 한계 문서화), 적용은 완전 스냅샷(`tokens` 존재)이고 epoch 변경 또는 version 증가 시, 연결 실패, 5xx는 1→2→4…최대 30초 백오프 후 `after=-1&wait=0` 재접속, 401은 60초마다 재시도하며 마지막 상태 유지

### 2.7 로컬 프록시 동작

- **엔드포인트**:
  - `GET /_cct/healthz`: 200과 `{"ok","label","master_label","epoch","version","device","pending","master":"local|connected|offline|unauthorized","since","pid","v","caps"}`(토큰 없음), `build`(코드 지문), `started`, `inflight`(진행 중 요청 수) 포함, `ok`는 가용 토큰 존재 시 true, `caps`는 `from`(부모 세션 경로, 훅 표시용)과 `drain`(진행 요청 완료 후 종료, `restart` 교대용), `pending`은 45초 내 연결 기기 중 현 version 미적용 수(전환 명령이 이 값과 version 확인 뒤 응답)
  - `GET /_cct/status` (루프백 전용): healthz와 로컬 막힘(마스터는 `order`, `blocked`, 기기별 `{last_seen, acked}` 포함)
  - `/_cct/pass/<원래 경로>`: 접두사 `/_cct/pass` 제거 후 pass 모드 전달, 그 외 경로는 upstream 전달
- **요청과 응답 재구성**: 본문(Content-Length, chunked) 전량 읽기, 홉별 헤더(`connection`과 지목 헤더, `keep-alive`, `transfer-encoding`, `te`, `trailer`, `upgrade`, `proxy-*`, `host`) 제거 후 `host`를 upstream으로 교체, 본문 있으면 `Content-Length` 재부착(chunked 요청 길이 변환), `Accept-Encoding`은 클라이언트 gzip 허용 시 usage 읽기용 `gzip`, 아니면 `identity`, 응답도 홉별과 `Connection` 지목 헤더 제거 후 `Content-Length`, `Transfer-Encoding` 재부착
- **응답 전달**: 상태 수신 뒤 429 우선 판정, 아니면 상태와 헤더 전송, upstream `Content-Length`는 그대로, 없으면 chunked 재포장(HEAD, 204, 304 무본문), 본문은 `read1(65536)` 무버퍼 flush, 클라이언트 단절 시 upstream 닫기
- **계정 결정과 upstream 401**: 로컬 429 override((epoch, version) 결속)는 마스터 (epoch, version) 일치 시만 사용, 아니면 마스터 라벨, upstream 401은 자동 전환 없이 기록 후 그대로 반환
- **프록시 기록(`~/.claude/cct-proxy-log.jsonl`)**:
  - mode `600`, 20MB 초과 시 `.1` 1세대 회전(5MB는 하루 만에 돌아 원인 추적 불가)
  - 필드 `{"ts","label","fp","device","path","rid","model","status","dur_ms","in","out","cr","cw","cw1h","u5h","u7d","s5h","s7d","r5h","r7d","retry_from","mode","client","sid","parent","err"}`
  - `sid`(`x-claude-code-session-id`), `parent`(base URL `/_cct/from/<세션 ID>/…`, 앞부분 제거 후 upstream 미전송, 2026-12-29)는 UUID 형식만 기록
  - `path`는 쿼리 제외
  - `rid`는 upstream `request-id`(`[A-Za-z0-9_-]{1,80}`)
  - `fp`는 토큰 sha256 앞 12자
  - usage는 `zlib.decompressobj` 스트림 해제로 추출(원본 바이트 전달)
  - SSE는 줄 버퍼로 이벤트 모아 `message_start`의 `message.usage`(입력, 캐시)와 `message_delta`의 `usage`(출력, 누적 덮어쓰기)
  - 비스트림 JSON은 끝 `usage`
  - 사용률은 `anthropic-ratelimit-unified-{5h,7d}-{utilization,status,reset}` 헤더(토큰, 본문, 프롬프트, 쿼리 미기록)
- **원격 전송**: 로컬 기록, 마스터 연결 시 batch 전송(메모리 버퍼 2,000줄, 초과 시 오래된 줄 폐기해 대시보드 귀속 누락)

## 3. 대시보드

- **API와 `--fake`**: `GET /api/proxy`(`cct proxy state --json`, 처음 열 때, 10초마다, 전환 성공 직후 재조회, [로컬 프록시](../dashboard/README.md#로컬-프록시-선택)), `POST /api/proxy/use`(`{"label"}`, `cct proxy use <라벨>`, `WRITE_PATHS` X-CCT-Write 게이트), cct 호출 시 설정 `wallet`을 `CCT_ENV_FILE`로 전달, `FakeCct`는 전역 계정과 기기 2개(적용 완료, 연결 끊김), `proxy use`, 미설치 픽스처 제공
- **화면**: 상단 전역 계정 띠와 기기 점(`"proxy":"down"` 또는 상태 파일 없으면 숨김), 카드 편집 메뉴 "전 기기 이 계정으로"([로컬 프록시](../dashboard/README.md#로컬-프록시-선택)), 웹 수정 전 `modern-web-guidance` 스킬 열기
- **메시지 단위 귀속**:
  - 적재와 회전: `cct-proxy-log.jsonl`(설정 `log`)을 sqlite(`DashDB`) `proxy_requests`(rid 기본키, ts, label, device, model, mode, usage)에 증분 적재(보존 `TOKENS_DAYS_MAX` 120일), (inode, offset) 추적해 inode 변경 시 `.1` 잔여분(`.1` inode 일치 시 저장 offset부터, 아니면 전체) 후 새 파일 읽기, 크기 < offset이면 0부터, rid 기본키 `INSERT OR IGNORE`로 중복과 회전 뒤 변동 방지
  - 조인과 합산: `tokens_entries.uniq`(`message.id:requestId`) 뒤쪽을 `rid` 열로 저장(기존 행 1회 백필, 재스캔 불필요), `session_entries`, `_session_requests`, 계정 상세 모두 "rid가 프록시 표에 있으면 그 라벨, 없으면 훅 기록" 단일 규칙(세션 시작 라벨보다 우선, A 세션의 B 요청이 B 화면 표시, 중복 없음), 세션, 프로젝트, 모델 상세 유지, rid 없는 줄(로컬 503 등)은 합성 키(기기, 시각, 줄 해시)로, 맥 대화 기록 없는 줄은 "프록시 (<기기>)" 몫으로 합산(`mode:"pass"`는 외부 서비스 기록 중복이라 제외, [로컬 프록시](../dashboard/README.md#로컬-프록시-선택))
- **라이브 사용률**: 라벨별 10분 내 마지막 프록시 로그 줄의 `u5h`, `u7d` 사용(기록, 알림 포함), statusline 캐시는 2026-12-11 변경으로 프록시 설정 파일만 있으면 미사용(10분 조건이 뜸한 요청 시 낡은 값 수용, 원래 설계는 `LIVE_STALE_SEC` 내 프록시 줄 존재 시 전면 차단: 동시 기록 비교 무의미, 전환 뒤 라벨 추정 오류)

## 4. 429 흐름

1. 로컬 프록시가 계정 A(지문 fA) 요청에서 클라이언트 전송 전 429를 받는다.
2. 로컬 막힘에 `(A, fA) → 해제 시각`을 기록한다(우선순위: `status=rejected` 창의 늦은 reset, 통합 reset, `retry-after`, 지금+30분). 지문이 다르면 무시하고 시각 경과나 마스터 스냅샷 수신 시 해제하며, 이후 마스터 `blocked`를 따른다.
3. `{label:A, fp:fA, v:지금 마스터 version}`을 보고한다(원격은 재접속까지 최대 200 큐 보관, 맥은 즉시 `proxy-429` 호출).
4. 다음 계정을 고른다. 현재 계정이 A가 아니고 가용하면 그대로 쓰고(override 없음), 아니면 스냅샷 `order`에서 미시도, 마스터와 로컬 미막힘, 토큰 존재, A와 막힌 라벨과 토큰이 다른 첫 계정을 한 잠금 안에서 골라 override한다(후보 없으면 429 반환).
5. 같은 본문으로 새 계정에 재시도한다(최대 포함 계정 수, 성공 시 override 유지).
6. 폴백 잠금 안에서 `proxy-429 A <at> fA <v>`를 실행한다.
   - 지문 불일치(토큰 교체 뒤 늦은 보고), 전역 A의 `v < label_since`(보고 뒤 사용자 A 재선택)이면 무시한다. 기존 미래 막힘(중복 보고)이면 막힘 갱신과 프로브만 생략한다.
   - 아니면 `_cct_fb_blocked_put` 30분 막힘(기록 ID 발급)과 전역 A의 `_cct_svc_pick_next A` 전환(사유 `rate_limit`, `label_since` = 새 version, 후보 없으면 유지) 뒤 분리 백그라운드에서 같은 기록 ID로 `_cct_fb_probe`를 실행한다.
7. 마스터 version 변경 시 전 프록시가 새 전역 라벨을 받고 로컬 override를 버린다.
8. 응답 헤더 전송 뒤 오류는 재시도하지 않는다.

## 5. 실패 모드

| 상황 | 동작 | 사용자 영향 |
|---|---|---|
| 로컬 프록시 비정상 종료 | launchd KeepAlive, supervise 재시작, 맥은 지갑에서 즉시 복구, 원격은 수신 전 `ok:false`(503) | 장애 턴 실패 가능(복구와 준비 시간은 8(c) 실측) |
| 프록시 처음부터 없음 | healthz 실패로 비상구, 셸 export 미실행 | 기존과 동일 |
| 셸 시작 뒤 프록시 중단 | 셸 `ANTHROPIC_BASE_URL`이 남아 `claude` 연결 실패, `cct`는 표식 규칙으로 URL 제거 후 직결 | `cct refresh` 또는 새 셸([한계](../README.md#프록시의-알려진-한계)) |
| 마스터 부재 (맥 잠자기, 오프라인) | 원격은 마지막 상태와 순서로 429 재시도, 보고와 기록 버퍼 보관 후 재접속 전송 | 전환만 불가 |
| 원격 재시작과 마스터 부재 | 메모리 토큰 없음, `ok:false`(503) | 마스터 복구 전 사용 불가(기존 ssh `cct-token.sh`와 동일 가용성, [한계](../README.md#프록시의-알려진-한계)) |
| 토큰 교체 (`cct add`) | version+1 배포, 옛 토큰 24시간 들어오는 자격 증명으로만 허용, 늦은 429 지문 무시 | 세션 유지, 프록시 재시작 뒤 옛 토큰 세션 401 시 재시작([한계](../README.md#프록시의-알려진-한계)) |
| upstream 401 | 자동 전환 없음, 프록시 기록 | 대시보드 전환 또는 `cct add` |
| 모든 계정 막힘 | 마지막 429 반환, 마스터 유지 | 기존과 동일 |
| 전역 라벨 `rm`, 후보 없음 | 전역 빈 값, `ok:false`(503), cct 비상구 | 계정 추가 또는 `cct proxy use` |
| 마스터 상태 파일 삭제 | 다음 스냅샷이 새 epoch 생성, 클라이언트 수용 | 영향 없음 |
| 기기 키 유출 | `cct proxy unpair <기기>`, 수신 계정 토큰 재발급 | [위협 모델](../README.md#위협-모델과-운영-보안) |

## 6. 런타임별 배선

배선 뒤 프록시 기록의 `mode:"swap"`(자격 증명 포함)으로 판정한다. 미기록이나 401이면 되돌리고 "미지원"으로 보고한다.

| 런타임 | 방법 | 백업과 되돌리기 |
|---|---|---|
| 맥 `cct` claude | 런처 분기(2.4절) | `CCT_PROXY=0`, `cct proxy uninstall` |
| Orca claude | Orca 터미널 셸이 `.zshrc`를 읽으면 셸 export 상속(`ps eww`로 `ANTHROPIC_BASE_URL` 확인) | `CCT_PROXY=0`, `cct proxy uninstall` |
| `claude -p` 자식 | 부모 env 상속 | `CCT_PROXY=0`, `cct proxy uninstall` |
| gjc | env 상속 기록 확인, 안 되면 설정 anthropic base URL 수정 | `.bak-cct-proxy-<날짜>` |
| aside(맥) `~/.aside/u/*/models.json` | anthropic `"baseUrl": "http://127.0.0.1:8781"`, apiKey `!~/.claude/cct-token.sh` 유지 | 파일별 `.bak-cct-proxy-<날짜>` |
| win-a, win-b (Windows) | 아래 Windows 절차 | 파일별 `.bak-cct-proxy-<날짜>`, `uninstall-task` |
| win-c | 오프라인, 설치 명령만 준비 | - |
| Hindsight (colima) | 마지막 별도 배선(아래 조건) | 외부 서비스 설정 백업 |

- **Windows(win-a, win-b)**: `cct-proxy.py` 복사, `cct proxy pair` 설정을 ssh로 `%USERPROFILE%\.claude\cct-proxy.json`에 기록, `install-task` 실행, aside models.json baseUrl과 apiKey(`client_key`) 설정
- **Hindsight(colima)**: pass 모드(`/_cct/pass`)로 svc-use 계정 고정(2026-12-07 BK 확정: svc-use 지정 외부 서비스는 프록시 경유 시에도 전역 전환 미추종), retain 추출 실패 처리(claude-code → openai-codex failover)와 재시도 먼저 확인, 유실 위험 시 미변경 보고

## 7. 테스트 계획

외부 네트워크 금지(루프백 전용), 통합 테스트는 임시 HOME, 가짜 지갑, 가짜 `curl`(PATH, `CCT_FALLBACK_TEST_PATH_TOOLS=1`)로 프로브 차단

### 프록시 단위와 통합 (`tests/proxy_test.py`)

pytest, 가짜 upstream(ThreadingHTTPServer), 가짜 토큰 사용

1. **헤더 교체**: 토큰 A → 전역 B, `x-api-key` 제거, oauth 베타 추가, 헤더, 본문, 쿼리 유지, `Accept-Encoding: gzip`(비허용, `gzip;q=0`은 `identity`)
2. **스트리밍 무버퍼**: 가짜 upstream이 클라이언트 첫 SSE 수신 Event까지 다음 이벤트, EOF 대기(버퍼링 시 시간 초과)
3. **응답 재구성**: Content-Length, chunked 본문, chunked 요청, HEAD, 204
4. **gzip usage 추출**: gzip(JSON, SSE) usage 추출, 원본 gzip 바이트 전달
5. **버전 순서**: 작거나 같은 version 폐기, 다른 epoch 수용, `unchanged` 무변경, override (epoch, version) 결속
6. **재접속**: 마스터 재시작 후 현재 상태부터 수신
7. **429 재시도**: A 429 시 같은 본문 B 재시도(클라이언트 200, 마스터 1회 보고), 전부 429 시 마지막 429 반환, 별칭 토큰(막힌 라벨과 같은 토큰) 건너뛰기
8. **전 기기 맞춤**: 실제 `cct-fallback.sh`와 가짜 지갑으로 마스터, 원격 2개 실행, 한쪽 429 시 타 기기 동기화, `cct proxy use` 뒤 2초 내 전 기기 healthz 라벨 변경, 기존 keep-alive 다음 요청 새 토큰 도착
9. **마스터 부재**: 원격 마지막 상태 유지
10. **인증**: 모르는 Bearer 401, 이중 헤더 불일치 400, `sk-ant-api` 통과(429 미재시도), 옛 토큰과 client_key 수락(pass는 client_key 거부), 잘못된 기기 키 마스터 401
11. **pass 모드**: 자격 증명 유지, 접두사 제거, `mode:"pass"` 기록
12. **프록시 기록**: 토큰, 쿼리 미기록, usage, 사용률, rid, fp 기록, 분할 SSE usage, 원격 batch 재전송 1회 기록, 잘못된 줄 폐기

### 셸 (`tests/cct_test.sh`의 `proxy` 묶음)

- **명령과 상태**: `cct proxy use`, `state`, `pair`, `unpair`, `devices`, epoch, version, `label_since`, 막힌 계정 거부, 지갑 변경, 막힘 쓰기, order 저장 시 version+1(상태 파일 없으면 미기록)
- **내부 입구**: 설치 입구 `cct-fallback.sh proxy-snapshot`, `proxy-429` 4갈래(지문 불일치, `v<label_since`, 중복, 전환)
- **비상구와 healthz**: `_cct_px_healthz` 실패 시 `--settings` 헬퍼 부착과 URL 제거, 성공 시 `ANTHROPIC_BASE_URL` 전달과 `--settings`, resume 복원 생략, 200 외, `"ok": false`, 연결 실패
- **셸 env, 설치, 예약어**: 사용자 URL 보존 export, unset 표식과 `cct off`, 가짜 launchctl과 systemctl `cct proxy install/uninstall`, 예약어 `proxy`, `install.sh`의 `cct-proxy.py` 설치

### 대시보드 (`dashboard/tests`)

- **API와 `--fake`**: `/api/proxy`, `/api/proxy/use`(쓰기 거부, 성공 후 재조회), `--fake` 띠 표시와 숨김
- **귀속과 차단**: `requestId` 라벨 덮어쓰기, 무중복, A 세션 B 요청의 B 화면 표시, 회전 뒤 유지, 대화 기록 없는 줄 합산, pass 제외, 같은 초 프록시 기록 시 statusline 차단

### CI (`test.yml`)

- `astral-sh/setup-uv`(커밋 고정) 뒤 `uv run --with pytest pytest tests/proxy_test.py -q` 실행
- macOS, Ubuntu 대상(Windows `install-task`, `supervise`와 Linux systemd는 8절 실측 한정임을 README 기록)

## 8. 실제 계정 실측 (한도 절약: `--model haiku`, 짧은 프롬프트)

- **(a) 세션 중 전환**: 같은 세션 ID 요청 → 대시보드 전환 → 다음 요청, POST 응답부터 맥, win-a healthz 변경 시간과 기록 `label`, `fp`, 응답 사용률 헤더가 바뀐 계정 값인지 확인
- **(b) 추가 런타임**: gjc, aside 동일 확인
- **(c) 프록시 재시작**: 로컬 프록시 kill 뒤 launchd 재시작, healthz 준비 시간, 진행 스트림, 같은 세션 다음 요청 따로 기록
- **(d) 마스터 정지**: 정지 중 원격(win-a) 동작 확인
- **(e) 429 폴백**: 실제 429 계정 실측(없으면 7-7, 7-8 대체 사실 기록)
- **(f) Windows, Linux 서비스**: win-a `install-task`, `serve` kill, supervise 재시작, `uninstall-task` 잔여 없음 확인(Linux systemd는 기기 없어 README "미실측" 기록)
- **env 출력 제한**: 토큰 노출 방지, `ps eww <pid> | tr ' ' '\n' | grep '^ANTHROPIC_BASE_URL='`처럼 변수만 추출

## 9. 문서 접점

- **`CHANGELOG.md` "Unreleased" (영어)**: 프록시, `cct proxy`, 예약어 `proxy`, install.sh의 `cct-proxy.py` 설치
- **README, README.en**: 명령 표 `cct proxy …`, 종료 코드, 환경 변수(`CCT_PROXY`, `CCT_PROXY_CONFIG`), "로컬 프록시(선택)", "의도적으로 하지 않는 것", 위협 모델(기기 키, 메모리 토큰), "시험", 결정과 절충
- **기타**: `cct help`, `AGENTS.md`(목표, 확인 명령 pytest `tests/proxy_test.py`, README 길잡이), `dashboard/README.md`

## 10. 되돌리기

- **제거**: macOS, Linux `cct proxy uninstall`, Windows `uv run --script cct-proxy.py uninstall-task`(다음 셸부터 export 제거, 비상구 동작)
- **즉시 끄기와 테일넷**: `export CCT_PROXY=0` 뒤 `cct refresh`, `tailscale serve --tcp=8782 off`
- **복원과 정리**: `.bak-cct-proxy-*` 복원(명령 목록 보고 기록), `<지갑>.fallback/proxy`와 `proxy-devices` 삭제(폴백 상태 독립), PR 되돌리기
