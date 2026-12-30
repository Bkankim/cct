# cct 로컬 프록시와 맥 마스터 즉시 계정 전환 계획

- **작성일**: 2026-12-07
- **기준 커밋**: `c65225c`(main)
- **확인 버전**: Claude Code 2.1.337 (최신 확인)
- **판본**: 1차, 2차 계획 리뷰(FAIL) 반영판

## 0. 목표와 범위 변경

대시보드에서 계정을 전환하면 cct에 연결된 모든 런타임(맥과 다른 기기)이 세션 재시작 없이 다음 요청부터 그 계정의 한도를 쓴다.

- **전환 기준 ("다음 요청부터")**:
  - 대시보드 전환 API가 성공을 돌려준 뒤, 마스터는 1초 안에 상태를 바꾸고 연결된 기기는 그 뒤 1초 안에 적용한다(테스트 7-8이 합계 2초 상한을 확인하고, 8(a)에서 실측값을 기록한다).
  - 그 뒤 시작한 요청은 새 계정으로 간다. 이미 upstream으로 나간 요청은 그대로 끝난다.
  - 연결이 끊긴 기기는 다시 붙을 때 적용한다.
  - 대시보드는 기기별 적용 버전으로 "적용 완료 / 대기 / 연결 끊김"을 보여 준다.
- **범위 변경**:
  - 이 변경은 `AGENTS.md`와 README "의도적으로 하지 않는 것"의 "프록시, 데몬으로 키우지 않는다"를 뒤집는다.
  - 저장소 주인(BK)이 2026-12-07에 정한 구조다(1절).
  - 같은 PR에서 `AGENTS.md` 목표 절과 README, README.en의 "의도적으로 하지 않는 것"을 고친다.
- **유지 원칙**:
  - 사용률을 보고 계정을 고르지 않는다.
  - 자동 전환은 429 때만, 사용자가 정한 폴백 순서로만 한다.
  - 프록시는 선택 설치다. 설치하지 않으면(설정 파일이 없으면) 새 분기가 모두 꺼진다.
  - 예외는 하나다. `proxy`가 예약어가 된다. 이미 `proxy` 라벨이 있으면 `cct run proxy`로 실행하며, 이 내용을 CHANGELOG에 적는다.

## 1. 고정 구조 (BK 결정, 변경 불가)

- **기기별 로컬 프록시**: 기기마다 로컬 프록시를 둔다. 런타임은 `ANTHROPIC_BASE_URL`로 자기 기기의 로컬 프록시를 바라본다. 다른 기기가 꺼져도 혼자 동작한다.
- **맥 마스터**: 맥이 마스터 역할을 맡는다. 현재 전역 계정은 마스터 한 곳에서만 정한다.
- **B안 토큰 배포**:
  - 마스터가 라벨과 토큰을 함께 내려준다.
  - 지갑 정본은 맥 `~/.claude/tokens.env` 하나다.
  - 원격 프록시는 토큰을 메모리에만 둔다.
  - 전송은 테일넷 안에서만 이뤄진다.
- **상태 신호**: 로컬 프록시가 마스터로 long-poll 구독 연결을 연다. 재접속 시 현재 상태부터 받으며 버전은 단조 증가한다.
- **마스터 부재 시 동작**: 마스터가 없으면 마지막 계정으로 계속 동작한다. 이때 못 하는 일은 전환뿐이다.
- **429 처리**:
  - 스트림 바이트를 보내기 전이면 폴백 순서의 다음 계정으로 즉시 재시도한다.
  - 마스터에 막힘을 보고해 전 기기를 같은 계정으로 맞춘다.
  - 기존 막힘 기록과 프로브 규칙을 재사용한다.
- **비상구**: 프록시 healthz가 응답하지 않으면 직결(apiKeyHelper 런별 폴백 포함)로 돌아간다. 프록시로 시작한 세션에는 apiKeyHelper를 붙이지 않는다.
- **감시자 재시작**: macOS는 launchd KeepAlive로, Windows는 작업 스케줄러와 자체 supervise 루프로 재시작한다.

## 1.5 확인된 전제

- **OAuth 헤더 전달**: Claude Code 2.1.337은 `ANTHROPIC_BASE_URL=http://127.0.0.1:<포트>`에도 `Authorization: Bearer sk-ant-oat…`와 `anthropic-beta: oauth-2025-04-20,…`를 보낸다. 요청 경로는 `/v1/messages?beta=true`다(2026-12-07 스파이크와 같은 날 헤더 기록 리스너로 재확인).
- **압축 헤더**: 같은 캡처에서 클라이언트는 `Accept-Encoding: gzip, deflate, br, zstd`를 보낸다. 따라서 프록시는 upstream에 `Accept-Encoding: gzip`만 요청한다(2.7절).
- **토큰 교체 응답**: Authorization만 바꿔 넘겨도 200이 돌아오며, 응답 사용률 헤더가 바뀐 계정 값으로 온다(스파이크).
- **요청 ID 일치와 토큰 사용량 읽기**:
  - Claude Code 대화 기록(jsonl)의 `requestId`는 upstream 응답 헤더 `request-id`와 같다.
  - 이 계획의 프록시 초안으로 실제 계정 `claude -p --model haiku` 1회를 보내 확인했다(2026-12-07, 대화 기록의 assistant 메시지 `requestId` = 프록시 기록 `rid`).
  - 같은 실행에서 실제 응답 usage(입력과 출력 토큰)도 읽혔다.
  - 제목 생성 같은 부가 요청은 대화 기록에 없고 프록시 기록에만 있다.

## 2. 구성 요소

### 2.1 `cct-proxy.py` (새 파일)

- **배치와 설치**:
  - 저장소 루트에 두고 `install.sh`가 `~/.claude/cct-proxy.py`(mode `700`)로 함께 설치한다.
  - 현재 `cct-fallback.sh`, `cct-token.sh`와 같은 임시 파일과 `mv` 방식을 쓰며, `curl | bash` 설치도 원격에서 받는다.
  - `tests/cct_test.sh`의 원격 받기 횟수 기대값(현재 4)을 5로 고친다.
- **실행 환경**: 표준 라이브러리만 쓴다. PEP 723 머리(`requires-python = ">=3.12"`, 의존성 없음)를 두고 `uv run --script cct-proxy.py <명령>`으로 실행한다.
- **플랫폼 호환**: macOS, Linux, Windows에서 같은 파일이 동작한다. `fcntl`, `os.fork`, POSIX 시그널을 쓰지 않는다.
- **명령**:
  - `serve [--config PATH]`: 로컬 프록시를 실행한다. 설정 `master`가 `"local"`이면 같은 프로세스가 마스터 역할을 겸한다(맥).
  - `supervise [--config PATH]`: `serve`를 자식으로 띄우고 종료되면 1→2→4…최대 30초 백오프로 다시 띄운다. 60초 넘게 살았으면 백오프를 1초로 초기화한다. Windows 작업 스케줄러가 부른다.
  - `install-task [--uv PATH]` / `uninstall-task`:
    - Windows 작업 스케줄러(`schtasks`, 로그온 시, 현재 사용자)에 `uvw.exe` 절대 경로로 `run --script <절대 경로> supervise`를 등록한다.
    - `uninstall-task`는 작업을 끝내고(`/End`) 지운 뒤, 남은 `serve` 자식이 있으면 `/_cct/healthz`의 `pid`로 찾아 끝낸다.
  - `status [--json]`: 로컬 프록시 healthz를 읽기 좋게 출력한다. 토큰은 출력하지 않는다.
  - `restart [--config PATH]` (macOS, Linux, `cct proxy restart`):
    - 임시 `serve --standby`를 같은 포트에 함께 띄우고(`SO_REUSEPORT`), 옛 PID에 SIGTERM을 보낸다.
    - 옛 프로세스는 새 연결을 받지 않고 하던 요청을 끝낸 뒤 내려가며, OS 서비스 관리자가 새 프로세스를 띄운다.
    - `<설정>.run`(pid, build, started)으로 새 프로세스를 확인하면 임시 프로세스를 내린다(2026-12-29).
- **설정 파일** (`~/.claude/cct-proxy.json`, mode `600`, Windows는 `%USERPROFILE%\.claude\cct-proxy.json`):
  - **맥(마스터)**: `{"port": 8781, "master": "local", "master_port": 8782, "device": "<이름>"}`
  - **원격**: `{"port": 8781, "master": "http://<맥 테일넷 이름>:8782", "device": "<이름>", "device_key": "<64 hex>", "client_key": "sk-ant-oat01-cctproxy-<40 hex>"}` - `cct proxy pair`가 통째로 만든다(2.2절).
  - **선택 키**:
    - `bind`: 기본 `["127.0.0.1"]`
    - `upstream`: 기본 `https://api.anthropic.com` (테스트가 가짜 upstream을 넣는 자리)
    - `log`: 기본 `~/.claude/cct-proxy-log.jsonl`
    - `wallet`: 기본 `CCT_ENV_FILE` 또는 `~/.claude/tokens.env`
    - `cct_fallback`: 기본 `~/.claude/cct-fallback.sh`
  - **경로 우선순위**:
    - 셸 cct와 대시보드는 `CCT_PROXY_CONFIG`(없으면 `~/.claude/cct-proxy.json`)에서 `port`와 `log`를 읽는다.
    - 마스터 프로세스의 지갑 우선순위는 설정 `wallet`, `CCT_ENV_FILE`, 기본값 순서다.
    - `cct proxy install`은 설치 시점 셸의 `CCT_ENV_FILE`을 절대 경로로 설정 `wallet`에 적어 프록시 서비스, 대시보드, CLI가 같은 지갑을 보게 한다.
- **포트**: 8781은 로컬 프록시, 8782는 마스터가 쓴다. 8790은 대시보드, 8791과 8792는 이 맥에서 이미 다른 프로세스가 쓴다.

### 2.2 마스터 상태와 셸 명령 (cct.sh)

- **상태 파일**: `<지갑>.fallback/proxy`(mode `600`, 폴백 잠금 안에서만 기록)에 한 줄로 `epoch<TAB>version<TAB>label<TAB>label_since<TAB>updated<TAB>reason`을 저장한다.
  - `epoch`: 파일을 처음 만들 때의 무작위 16진 16자다. 파일이 지워지고 다시 생기면 바뀐다.
  - `version`: 폴백 잠금 안에서 아래 쓰기가 일어나면 1씩 올라간다.
    - 전역 라벨 변경(`use`, `rate_limit`, `wallet`)
    - `_cct_fb_blocked_put` (막힘 추가, 연장, 해제와 프로브 반영 포함)
    - `order` 저장과 지갑 변경(`_cct_fb_on_wallet_change`)
    - 상태 파일이 없으면 이 경로들은 아무것도 하지 않아 프록시 미설치 사용자에게 영향이 없다.
  - `label_since`: 전역 라벨이 현재 값이 된 version이다. 늦은 429 보고를 거르는 데 쓴다(4절).
- **첫 생성**: 상태 파일이 없으면 `proxy-snapshot`(아래)이 만든다. 초기 라벨은 유효하고 토큰이 있는 활성 라벨로 정하고, 없으면 `_cct_svc_pick_next ""` 규칙의 첫 계정을 쓴다. 지갑이 비었으면 빈 라벨로 두며 프록시는 `ok:false`, 요청은 503을 반환한다.
- **지갑 변경**: rename이 전역 라벨을 바꾸면 새 이름으로 옮긴다. rm이 전역 라벨을 지우면 `_cct_svc_pick_next` 규칙의 다음 계정으로 바꾸고, 후보가 없으면 빈 라벨로 둔다. 사유는 `wallet`이다.
- **새 서브커맨드 `cct proxy`** (오프라인, 대시보드도 이 명령을 부른다):
  - `cct proxy use <라벨>`:
    - 전역 계정을 전환하며 상태 파일만 쓴다(없으면 생성). 막힌 계정이면 거부(rc 1, `fallback switch`와 같은 규칙), 토큰 없음은 rc 1, 형식 오류는 rc 2다.
    - 2026-12-11 변경: `cct use`와 같은 전환으로 합쳤다(전역 계정, 헬퍼 런, 활성 계정). 마스터 기기의 `cct use`도 전역을 옮긴다(README "로컬 프록시"의 "전환은 하나").
  - `cct proxy state [--json]`: 상태 파일과 로컬 프록시 `/_cct/status`(기기별 마지막 접속 시각, 적용 버전)를 보여 준다. 토큰은 없으며 프록시가 응답하지 않으면 `"proxy":"down"`을 낸다.
  - `cct proxy pair <기기> --master <URL> --out <파일>`: 기기 키와 client_key를 만들어 원격 설정 JSON 전체를 `--out`(mode `600`, 이미 있으면 거부)에 쓴다. 화면에는 키를 찍지 않는다. 마스터 `<지갑>.fallback/proxy-devices`에 `기기<TAB>sha256(키)<TAB>만든 시각`을 적는다(같은 기기는 교체한다).
  - `cct proxy unpair <기기>` / `cct proxy devices [--json]`: 등록 기기 해제와 목록 조회.
  - `cct proxy install` / `cct proxy uninstall`:
    - macOS는 launchd `~/Library/LaunchAgents/com.cct.proxy.plist`(RunAtLoad, KeepAlive, 프록시 서비스 로그 `~/Library/Logs/cct-proxy.log`), Linux는 systemd user unit `~/.config/systemd/user/cct-proxy.service`(Restart=always)를 쓴다.
    - `uv`는 설치 시점 `command -v uv`의 절대 경로를 적는다(못 찾으면 rc 1). 실행 파일은 `~/.claude/cct-proxy.py` 절대 경로다.
    - 프록시 서비스 명령에는 `serve --config <CCT_PROXY_CONFIG 절대 경로>`를 적는다. 대시보드는 `--proxy-config`(기본 `~/.claude/cct-proxy.json`)를 cct 호출에 `CCT_PROXY_CONFIG`로 넘긴다.
    - 설정 파일이 없으면 마스터 설정을 만든다. `uninstall`은 프록시 서비스를 내리고 plist와 unit을 지우며 설정 파일은 `.bak`으로 남긴다.
    - 테일넷 노출은 직접 하지 않고 안내만 출력한다. 노출 명령은 `tailscale serve --bg --tcp=8782 tcp://127.0.0.1:8782`, 되돌리기 명령은 `tailscale serve --tcp=8782 off`(이 포트 매핑만)다.
    - 테스트는 `launchctl`과 `systemctl`을 `CCT_PROXY_LAUNCHCTL`, `CCT_PROXY_SYSTEMCTL`로 가짜로 바꾼다.
  - **`proxy` 예약어**: `cct.sh`의 `_cct_reserved_label`(183~185행)과 `dashboard/server.py`, `dashboard/web/app.js`의 `RESERVED`를 함께 고친다. 저장소 테스트에 `proxy` 라벨이 없는 것도 확인했다.
- **내부 입구 수정**: `cct-fallback.sh`의 `case "$sub"` 화이트리스트(19~25행)와 머리 주석(토큰 출력 규칙에 `proxy-snapshot` 추가), `cct.sh`의 `_cct_fb_main`(2966행)을 모두 고친다.
  - `proxy-snapshot`:
    - 폴백 잠금 안에서 상태 파일(없으면 생성), 폴백 순서, 지갑, 막힘을 한 번에 읽어 JSON 한 줄을 stdout에 출력한다.
    - 출력 형식: `{"epoch","version","label","label_since","updated","reason","order":[포함 라벨, 순서대로],"tokens":{지갑 전체 라벨: 토큰},"fp":{라벨: 지문},"blocked":{라벨: 해제 epoch, 0=무기한}}`.
    - `tokens`는 수동 전환과 통과 모드를 위해 폴백에서 제외한 라벨도 포함한다. 토큰이 `[A-Za-z0-9_.-]`가 아니면 그 라벨을 뺀다.
    - 마스터 프로세스만 부르고 파이프로만 받는다.
  - `proxy-429 <라벨> <epoch초> <지문> <보고 version>`:
    - 4절 규칙을 따른다. 프로브는 `_cct_fb_blocked_put`에 쓴 기록 ID를 그대로 `_cct_fb_probe`에 넘긴다(논리 프로브 1회 = `cct usage --json` 1회, HTTP 최대 2회).
    - 프로브는 `stopfail`처럼 stdin, stdout, stderr를 모두 돌린 분리 백그라운드로 띄워 마스터의 파이프를 붙잡지 않게 한다.
- **후보 선택 규칙**: cct 런 헬퍼용 `_cct_fb_pick_next`는 바꾸지 않는다. 프록시 쪽은 별칭 토큰까지 건너뛰는 `_cct_svc_pick_next` 규칙을 쓰며, 파이썬 재시도도 같은 규칙(막힌 라벨과 토큰이 같은 후보 제외)을 따른다.

### 2.3 마스터 프로세스 (`serve`, `master: "local"`)

- **파일 감시**: 0.2초마다 상태 파일, 지갑, `order`, `blocked`, `proxy-devices`의 (mtime, 크기, inode)를 본다. 바뀌면 `cct-fallback.sh proxy-snapshot`을 부른다(`/bin/zsh -f`로 cct.sh를 source하는 기존 입구, 고정 PATH, `CCT_ENV_FILE` 명시).
- **테스트 주입**: 마스터 프로세스는 자기 env의 `CCT_FALLBACK_TEST_PATH_TOOLS`, `CCT_FALLBACK_PROBE_SYNC`, `CCT_FALLBACK_NOW`, `CCT_FALLBACK_CCT_SH`, `CCT_ACTIVE_FILE`을 스냅샷과 429 호출에 그대로 넘긴다. `CCT_FALLBACK_TEST_PATH_TOOLS=1`일 때만 PATH도 넘겨 테스트가 가짜 `curl`로 프로브를 막을 수 있게 한다.
- **외부 편집 감지**: 스냅샷은 폴백 잠금 안에서 읽힌다. cct 밖에서 `tokens.env`를 직접 고쳐 version이 안 바뀐 채(같은 epoch, version) 토큰, 폴백 순서, 막힘이 다르면 내부 입구 `proxy-bump`(잠금 안 version+1)를 부르고 다시 읽는다. 스냅샷 호출이 실패하면 마지막 정상 상태를 유지하고 다음 주기에 다시 시도한다.
- **상태 반영**: 스냅샷의 (epoch, version)이 바뀌면 메모리 상태를 바꾸고 대기 중인 long-poll을 깨운다.
- **마스터 리스너**: `127.0.0.1:8782`에서 연다. 테일넷 노출은 사용자가 `tailscale serve --tcp`로 한다(2.2절). Funnel에는 넣지 않는다.
- **맥 로컬 프록시 공유**: 맥의 로컬 프록시 부분은 같은 프로세스의 메모리 상태를 직접 쓴다.

### 2.4 cct 런처와 셸 (cct.sh)

- **프록시 사용 조건 (`_cct_px_ready`)**: `CCT_PROXY`가 `0`이 아니고 설정 파일이 있으며 `_cct_px_healthz`가 성공할 때만 쓴다.
  - `_cct_px_port`: 설정 파일에서 `awk`로 `"port": <숫자>`를 뽑는다. 없거나 숫자가 아니면 8781을 쓴다.
  - `_cct_px_healthz`: `_cct_system curl -s -m 1 -o <임시> -w '%{http_code}' http://127.0.0.1:<port>/_cct/healthz`를 실행한다. HTTP 200이고 본문이 `{"ok": true`(공백 0~1개)로 시작할 때만 성공한다(프록시는 `ok`를 첫 키로 낸다).
  - 실패 조건과 테스트: 200 외 응답, 본문 이상, 연결 실패는 실패로 본다. 테스트는 cct.sh를 source한 뒤 이 함수를 다시 정의해 바꾼다.
- **URL 소유권**: cct가 export하는 값은 `ANTHROPIC_BASE_URL`과 표식 `CCT_PROXY_URL`(같은 값) 둘이다. 지울 때는 `ANTHROPIC_BASE_URL`이 `CCT_PROXY_URL`과 같을 때만 지워 사용자가 직접 넣은 다른 URL은 건드리지 않는다. 설정이 지워져 포트를 알 수 없어도 표식으로 식별한다.
- **셸 적용 경로**:
  - 셸 시작과 `_cct_apply_env`를 부르는 `cct <라벨>`, `use`, `refresh`, `add`에서 `_cct_px_ready`면 export하고 아니면 표식 규칙으로 unset한다.
  - `cct off`와 활성 라벨 `rm`도 표식 규칙으로 unset한다.
  - 이 경로로 Orca 에이전트, 그냥 `claude`, gjc, `claude -p` 자식이 프록시를 탄다. 셸마다 healthz 1회(루프백, 최대 1초)를 감수한다.
- **`cct <라벨>`, `cct`, `cct run` 실행**:
  - **프록시 모드 (`_cct_px_ready`)**:
    - 활성 계정 기록과 `_cct_apply_env`는 지금처럼 한다(직결로 돌아갈 때의 계정 유지).
    - claude 프로세스에 `ANTHROPIC_BASE_URL`과 `CCT_PROXY_URL`을 넘긴다. `CLAUDE_CODE_OAUTH_TOKEN`은 시작 라벨 토큰을 넘긴다(지갑 토큰이라 프록시가 받는다).
    - 헬퍼 `--settings`와 런 파일을 만들지 않는다. 계정은 마스터가 정하므로 `--resume` 계정 복원은 하지 않는다.
    - 사용자 `--settings`는 그대로 넘긴다. 사용자 설정에 `apiKeyHelper`가 있으면 경고 뒤 그 설정을 그대로 넘기며, 헬퍼가 낸 키가 지갑 토큰이 아니면 프록시가 401을 낸다고 경고에 적는다.
  - **실행 출력**: `▶ 프록시 경유 실행 (전역 계정: <라벨>)`을 출력한다. 라벨을 직접 줬는데 전역 계정과 다르면 `⚠️ 계정은 전역 계정을 따릅니다 - 바꾸려면 cct proxy use <라벨>` 한 줄을 출력하며, 직접 준 라벨로 전역을 바꾸지 않는다.
  - **비상구 (`_cct_px_ready` 실패)**: 기존 코드 경로를 그대로 쓴다. 단, 죽은 프록시로 가지 않게 claude 프로세스 env에서 표식 규칙으로 `ANTHROPIC_BASE_URL`과 `CCT_PROXY_URL`을 뺀다.
- **`~/.claude/settings.json`**: 이 파일에는 아무것도 넣지 않는다.

### 2.5 들어온 요청 인증과 모드

자격 증명은 `Authorization: Bearer <값>` 또는 `x-api-key: <값>`이다. 둘 다 있고 값이 다르면 400을 반환한다. 모드는 전달 전에 한 번 정하고 바꾸지 않는다.

| 모드 | 조건 | upstream 자격 증명 | 429 재시도와 보고 | 기록 라벨 (거부 시 응답) |
|---|---|---|---|---|
| swap | 현재 토큰 집합, 본 적 있는 옛 토큰(사라진 뒤 24시간까지), 이 기기 `client_key` | 현재 전역(또는 override) 계정 토큰 | 적용 | 실제 보낸 계정 |
| pass | 경로 `/_cct/pass/…`, 자격 증명이 현재 토큰 집합 또는 24시간 이내의 옛 토큰 | 들어온 값 그대로 | 미적용 | 해당 토큰의 라벨 |
| passthrough | `sk-ant-api`로 시작하는 값 | 들어온 값 그대로 | 미적용 | 기록 제외 |
| 거부 | 그 밖의 요청 | - | - | 401 `authentication_error` |

- **swap 헤더 처리**: `x-api-key`를 지우고 `Authorization`을 바꾸며, `anthropic-beta`에 `oauth-2025-04-20`이 없으면 덧붙인다.
- **비교 방식**: sha256과 `hmac.compare_digest`를 쓴다.
- **바인드 범위**: 루프백에만 바인드한다. colima VM은 lima 사용자 모드 네트워크의 `host.lima.internal`이 호스트 루프백으로 들어오는지 실측하고, 안 들어오면 그 주소만 `bind`에 더한다(인증 방식은 같다).
- **`client_key` 형식**: `sk-ant-oat01-cctproxy-<40 hex>`다. 런타임이 oat 접두사로 OAuth 방식을 고르게 하려는 형식이며 upstream에는 나가지 않는다. 원격 기기에는 지갑이 없으므로 원격 런타임(aside 등)은 이 값을 apiKey로 쓴다.
- **기기 키 폐기 (`unpair`)**: 다음 long-poll부터 401을 받는다. 원격 프록시는 마지막 상태로 계속 동작하며 이미 받은 토큰은 메모리에 남는다. 키가 유출됐으면 그 기기가 받았던 계정 토큰도 재발급해야 한다(위협 모델 절에 적는다).

### 2.6 원격 기기와 마스터 프로토콜

모든 요청에 `X-CCT-Device: <기기>`와 `X-CCT-Key: <device_key>`를 넣는다. 기기 이름이 `[a-z0-9-]{1,32}` 형식이 아니면 400, 키가 `proxy-devices`의 sha256과 다르면 401을 반환한다.

- **`GET /_cct/master/state?epoch=<e>&after=<v>&wait=<초, 0~25>`**:
  - 마스터의 (epoch, version)에서 epoch가 다르거나 version > after이면 바로 200을 반환한다. 그렇지 않으면 바뀔 때까지 최대 `wait`초 기다린 뒤 200을 반환한다.
  - 바뀐 경우 스냅샷 전체(`tokens` 포함, `label_since` 제외 가능), 안 바뀐 경우 `{"epoch","version","unchanged":true}`를 돌려준다.
  - 마스터는 이 요청으로 기기별 마지막 접속 시각과 적용 (epoch, version)을 기록한다(`after=-1`은 적용값을 덮지 않는다).
  - 대시보드 상태 표시는 적용 (epoch, version)이 마스터와 같으면 "적용 완료", 다르면 "대기", 마지막 접속이 40초보다 오래되면 "연결 끊김"이다.
- **`POST /_cct/master/report`**: `{"label","status":429,"at":<epoch>,"fp":"<12 hex>","v":<보고한 쪽이 쓰던 마스터 version>}`를 받아 `proxy-429`를 실행하고 200 `{"ok":true}`를 반환한다. 이 응답은 상태를 바꾸지 않으며 상태는 long-poll 응답으로만 바뀐다.
- **`POST /_cct/master/log`**: `{"batch":"<무작위 id>","lines":[…]}`를 받아 줄마다 키와 형식을 검증한다(2.7절 프록시 기록 형식, `path`는 `^/[A-Za-z0-9/_.-]{0,120}$`). `device`를 접속 기기 이름으로 덮어써 맥의 프록시 기록에 최대 200줄까지 덧붙인다. 최근 batch id 1,000개를 기억해 재전송을 한 번만 쓴다.
- **마스터 리스너(8782) 범위**: `/_cct/master/*`만 응답하고 나머지는 404다. `/_cct/status`, healthz, 요청 전달은 로컬 프록시 포트에만 있다.
- **클라이언트 규칙**:
  - `/state` long-poll은 한 스레드가 하나씩 순서대로 보낸다(동시에 두 개를 열지 않는다). 따라서 늦게 온 옛 응답이 새 응답 뒤에 적용되지 않는다.
  - 보고와 프록시 기록은 다른 스레드가 별도 연결로 보내며, 보고는 5초 안에 나간다.
  - 프록시 기록 batch는 마스터가 200을 준 뒤에만 버퍼에서 지운다. 마스터가 쓴 뒤 응답을 잃고 재시작하면 한 번 중복될 수 있으며, 이 한계를 문서에 적는다.
  - 적용 조건은 완전한 스냅샷(`tokens` 있음)이면서 epoch가 다르거나 version이 더 클 때다.
  - 연결 실패나 5xx가 나면 1→2→4…최대 30초 백오프 뒤 재접속한다. 재접속 첫 요청은 `after=-1&wait=0`(현재 상태부터)이다.
  - 401이 나면 60초마다 재시도하며 마지막 상태로 계속 동작한다.

### 2.7 로컬 프록시 동작

- **엔드포인트**:
  - `GET /_cct/healthz`:
    - 200과 `{"ok","label","master_label","epoch","version","device","pending","master":"local|connected|offline|unauthorized","since","pid","v","caps"}`를 반환한다(토큰 없음).
    - `build`(코드 지문), `started`, `inflight`(진행 중 요청 수)도 함께 낸다. `ok`는 쓸 토큰이 있을 때만 true다.
    - `caps`는 이 프록시가 아는 기능(`from` = 부모 세션 경로, `drain` = 하던 요청을 끝내고 종료)이다. 세션 훅은 `from`을 보고 표시를 붙이고 `restart`는 `drain`을 보고 교대한다.
    - `pending`은 45초 안에 연결된 기기 중 이 version을 아직 적용하지 않은 수이며, 전환 명령이 이 값과 version을 보고 답한다.
  - `GET /_cct/status` (루프백 요청만): healthz에 로컬 막힘을 더하고, 마스터면 `order`, `blocked`, 기기별 `{last_seen, acked}`를 함께 낸다.
  - `/_cct/pass/<원래 경로>`: pass 모드로 동작하며 접두사 `/_cct/pass`를 떼고 넘긴다.
  - 그 밖의 모든 경로: upstream으로 전달한다.
- **요청 재구성**:
  - 본문(Content-Length 또는 chunked)을 다 읽는다.
  - 홉별 헤더(`connection`과 그 값이 지목한 헤더, `keep-alive`, `transfer-encoding`, `te`, `trailer`, `upgrade`, `proxy-*`, `host`)를 뺀다.
  - `host`를 upstream으로 바꾸고 본문이 있으면 `Content-Length`를 새로 단다(chunked 요청은 길이로 바꿔 보낸다).
  - `Accept-Encoding`은 클라이언트가 gzip을 허용했으면 usage를 읽기 위해 `gzip`으로 바꾸고, 아니면 `identity`로 보낸다.
  - 응답에서도 홉별 헤더와 응답 `Connection`이 지목한 헤더를 빼고 `Content-Length`와 `Transfer-Encoding`은 프록시가 새로 단다.
- **응답 전달**:
  - upstream 상태를 받은 뒤 429 판단을 먼저 하고, 아니면 상태와 헤더를 보낸다.
  - upstream에 `Content-Length`가 있으면 그 길이 그대로 바이트를 넘기고, 없으면 chunked로 다시 싼다. HEAD, 204, 304는 본문이 없다.
  - 본문은 `read1(65536)`으로 받은 만큼 바로 쓰고 flush한다(무버퍼). 클라이언트가 연결을 끊으면 upstream 연결도 닫는다.
- **계정 결정**: 로컬 429 재시도로 바꾼 override 라벨(그때의 (epoch, version)에 묶임)이 있고 마스터 (epoch, version)이 그대로면 override를, 아니면 마스터 라벨을 쓴다.
- **upstream 401**: upstream이 우리 토큰을 거부해도 자동 전환하지 않는다. 프록시 기록에 남기고 그대로 돌려준다.
- **프록시 기록 (`~/.claude/cct-proxy-log.jsonl`)**:
  - mode `600`으로 저장하며, 20MB가 넘으면 `.1` 한 세대로 회전한다(5MB는 하루 만에 돌아 원인을 찾을 기록이 없었다).
  - 필드: `{"ts","label","fp","device","path","rid","model","status","dur_ms","in","out","cr","cw","cw1h","u5h","u7d","s5h","s7d","r5h","r7d","retry_from","mode","client","sid","parent","err"}`.
  - `sid`는 `x-claude-code-session-id`, `parent`는 base URL에 붙은 부모 세션(`/_cct/from/<세션 ID>/…`)이며 둘 다 UUID 모양일 때만 적는다. 프록시는 이 앞부분을 떼고 나머지 경로로 처리하므로 upstream에는 나가지 않는다(2026-12-29).
  - `path`는 쿼리를 뺀 경로만 적는다. `rid`는 upstream `request-id` 헤더(형식 `[A-Za-z0-9_-]{1,80}`)로, Claude Code 대화 기록의 `requestId`와 같아 대시보드가 메시지 단위로 계정을 맞춘다(3절). `fp`는 보낸 토큰 지문(sha256 앞 12자, 막힘 기록과 같은 규칙)이다.
  - usage 추출: gzip을 `zlib.decompressobj`로 흘려 풀며 읽고 본문은 그대로 클라이언트로 보낸다. SSE는 줄 버퍼로 이벤트를 모아 `message_start`의 `message.usage`(입력과 캐시)와 `message_delta`의 `usage`(출력, 누적값이라 마지막 값으로 덮어쓴다)를 쓴다. 비스트림 JSON은 끝에서 `usage`를 읽는다.
  - 사용률은 응답 헤더 `anthropic-ratelimit-unified-{5h,7d}-{utilization,status,reset}`에서 읽는다. 토큰 값, 본문, 프롬프트, 쿼리는 남기지 않는다.
- **원격 기록 전송**: 원격 기기는 프록시 기록을 로컬에 쓰고, 마스터 연결이 살아 있으면 batch로 보낸다. 메모리 버퍼는 2,000줄이며 넘치면 오래된 것부터 버리고, 그만큼 대시보드 귀속이 빈다.

## 3. 대시보드

- **상태 조회**: `GET /api/proxy`는 `cct proxy state --json`을 호출한다. 화면은 처음 열 때, 10초마다, 전환 성공 직후 다시 조회한다.
- **지갑 경로 전달**: 대시보드가 cct를 부를 때 프록시 설정에 `wallet`이 있으면 그 값을 `CCT_ENV_FILE`로 넘겨 전환이 마스터가 보는 지갑 상태에 쓰이게 한다.
- **전환 API**: `POST /api/proxy/use` (`{"label"}`)는 `cct proxy use <라벨>`을 부르며 `WRITE_PATHS`(X-CCT-Write 게이트)에 넣는다.
- **`--fake` 모드**: `FakeCct`가 프록시 상태(전역 계정, 기기 2개 - 적용 완료, 연결 끊김)를 주고 `proxy use`로 바뀐다. 프록시 미설치 픽스처도 둔다.
- **화면 표시**:
  - 상단에 "전역 계정: <라벨>" 띠와 기기 점(적용 완료, 대기, 연결 끊김)을 표시한다.
  - `"proxy":"down"`이거나 상태 파일이 없으면 띠를 숨긴다.
  - 계정 카드 메뉴(편집 모드)에 "전 기기 이 계정으로"를 둔다.
  - 웹 코드를 수정하기 전에 `modern-web-guidance` 스킬을 연다.
- **메시지 단위 귀속**:
  - **증분 적재**: 대시보드는 `cct-proxy-log.jsonl`(설정 `log` 경로)을 sqlite(`DashDB`) 표 `proxy_requests`(rid 기본키, ts, label, device, model, mode, usage)에 증분 적재한다. 보존 기간은 `TOKENS_DAYS_MAX`(120일)를 따른다.
  - **회전 추적**: 파일 (inode, offset)을 기억하고 inode가 바뀌면 `.1`의 남은 부분을 먼저 읽은 뒤 새 파일을 처음부터 읽는다. `.1`의 inode가 저장값과 같을 때만 저장한 offset부터 읽고, 아니면 `.1` 전체를 읽는다.
  - **중복 방지**: 파일 크기가 offset보다 작으면 0부터 읽는다. rid 기본키와 `INSERT OR IGNORE`를 쓰므로 다시 읽어도 무해하며, 회전 뒤에도 귀속이 바뀌지 않는다.
  - **조인 키**: `tokens_entries.uniq`(`message.id:requestId`)의 뒤쪽을 새 열 `rid`로 저장하고 기존 행은 uniq에서 한 번 채운다(재스캔 불필요). `session_entries`, `_session_requests`, 계정 상세 모두 "rid가 프록시 표에 있으면 그 라벨, 없으면 훅 기록" 규칙 하나를 쓴다.
  - **rid 없는 줄**: 로컬 503이나 upstream이 헤더를 안 준 응답처럼 rid가 없는 줄은 합성 키(기기, 시각, 줄 해시)로 넣고 "프록시 (<기기>)" 몫에만 센다.
  - **대화 기록 우선순위**: Claude Code 대화 기록 메시지의 `requestId`가 표에 있으면 그 메시지의 계정은 세션 시작 라벨보다 우선해 프록시 기록의 라벨을 쓴다. 계정 상세의 세션 선택도 훅 기록에 더해 이 표로 고르므로 A로 시작한 세션의 B 요청이 B 화면에 나온다. 세션, 프로젝트, 모델 상세는 그대로 유지되며 메시지는 한 번만 세므로 중복이 없다.
  - **이 맥의 대화 기록에 없는 요청 합산**: 표에는 있는데 이 맥의 대화 기록에 없는 줄(원격 기기, aside, gjc 등)은 그 라벨의 "프록시 (<기기>)" 몫으로 따로 더한다. `mode:"pass"` 줄은 외부 서비스 기록이 이미 세므로 더하지 않는다.
- **라이브 사용률**:
  - 2026-12-11 변경: statusline 캐시는 프록시 설정 파일만 있으면 쓰지 않는다. 아래 10분 조건은 요청이 뜸할 때 낡은 값을 다시 받아들였다.
  - 라벨별 마지막 프록시 기록 줄(10분 이내)의 `u5h`와 `u7d`를 그 라벨 값으로 쓴다(기록과 알림 포함).
  - 프록시 설정이 있고 `LIVE_STALE_SEC` 안의 프록시 기록 줄이 하나라도 있으면 statusline 캐시는 라이브 카드, 기록, 알림 어디에도 적용하지 않는다(같은 응답에서 둘이 거의 동시에 쓰여 "더 새 것" 비교가 의미 없고, statusline의 라벨 추정이 전환 뒤 틀린다).

## 4. 429 흐름

1. 로컬 프록시가 계정 A(토큰 지문 fA)로 보낸 요청이 429를 받는다. 아직 클라이언트에 아무것도 보내지 않았다.
2. A를 로컬 막힘에 `(A, fA) → 해제 시각`으로 넣는다.
   - 해제 시각 우선순위는 `status=rejected`인 창의 reset 중 늦은 값, 통합 reset, `retry-after`, 지금+30분 순서다.
   - 로컬 막힘은 그 시각이 지나거나 그 뒤에 마스터 스냅샷을 받을 때 사라진다(그 뒤로는 마스터 `blocked`가 기준이다). 토큰 지문이 바뀌면 적용하지 않는다.
3. `{label:A, fp:fA, v:지금 마스터 version}`을 보고한다. 원격은 큐로 보내 재접속 때까지 보관하며(최대 200), 맥은 같은 프로세스가 바로 `proxy-429`를 부른다.
4. 다음 계정을 고른다.
   - 현재 계정이 이미 A가 아니고 쓸 수 있으면 순서를 보지 않고 그 계정으로 간다(override 없음).
   - 아니면 마지막 스냅샷 `order` 맨 앞부터 시도한 계정이 아니고, 마스터나 로컬 막힘이 아니고, 토큰이 있고, A와 막힌 라벨과 토큰이 다른 첫 계정을 고른다.
   - 후보가 없으면 429를 그대로 돌려준다. 고르기와 override 기록은 한 잠금 안에서 한다.
5. 같은 요청(본문 그대로)을 새 계정으로 다시 보낸다. 최대 시도 횟수는 포함 계정 수며, 성공하면 override를 그 계정으로 둔다.
6. 폴백 잠금 안에서 `proxy-429 A <at> fA <v>`를 실행한다.
   - 지갑의 A 지문이 fA가 아니면(토큰 교체 뒤 늦은 보고) 막힘, 전환, 프로브를 모두 하지 않는다.
   - A가 현재 전역 라벨이고 `v < label_since`이면(보고 뒤 사용자가 A를 다시 고른 경우) 아무것도 하지 않는다.
   - A가 이미 막혀 있고 해제가 미래면 막힘을 그대로 두고 프로브도 돌리지 않는다(중복 보고).
   - 그 밖이면 `_cct_fb_blocked_put`으로 A를 30분 막는다(고유 기록 ID 발급).
   - A가 현재 전역 라벨이면 `_cct_svc_pick_next A`로 다음 계정을 전역 라벨로 옮긴다(사유 `rate_limit`, `label_since` = 새 version). 후보가 없으면 머문다.
   - 이어서 분리된 백그라운드에서 같은 기록 ID로 `_cct_fb_probe`를 실행한다.
7. 마스터 version이 바뀌면 모든 프록시가 새 전역 라벨을 받는다. 로컬 override는 새 스냅샷을 받는 순간 버린다.
8. 응답 헤더를 보낸 뒤 생긴 오류는 재시도하지 않는다.

## 5. 실패 모드

| 상황 | 동작 | 사용자 영향 |
|---|---|---|
| 로컬 프록시 비정상 종료 | launchd KeepAlive나 supervise가 다시 띄운다. 맥은 시작하자마자 지갑에서 상태를 읽어 요청을 처리하고, 원격은 마스터에서 다시 받을 때까지 `ok:false`(503)다. | 장애 순간의 스트림과 그 턴은 실패할 수 있다. 다음 요청 복구 여부와 healthz 준비 시간은 8(c)에서 따로 잰다. |
| 프록시 처음부터 없음 | cct 런처가 healthz 실패로 비상구 경로를 쓴다. 셸 export를 하지 않는다. | 지금과 같다. |
| 셸 시작 뒤 프록시 중단 | 그 셸의 `ANTHROPIC_BASE_URL`이 남아 그냥 `claude`는 연결에 실패한다. `cct`로 띄우면 비상구가 표식 규칙으로 URL을 빼고 직결한다. | `cct refresh`를 실행하거나 새 셸을 연다. |
| 마스터 부재 (맥 잠자기, 오프라인) | 원격 프록시는 마지막 상태로 계속 동작한다. 429 재시도도 마지막 폴백 순서로 하며, 보고와 프록시 기록은 버퍼에 두었다가 재접속 때 보낸다. | 전환만 되지 않는다. |
| 원격 프록시 재시작과 마스터 부재 | 토큰이 메모리에만 있어 `ok:false`가 되고 요청은 503을 반환한다. | 마스터가 돌아올 때까지 그 기기는 쓸 수 없다. ssh로 맥의 `cct-token.sh`를 받는 지금 방식도 맥이 없으면 쓸 수 없어 가용성은 같다. |
| 토큰 교체 (`cct add`) | version+1로 새 토큰을 배포한다. 옛 토큰은 24시간 동안 들어오는 자격 증명으로만 받으며, 늦은 429 보고는 지문이 달라 무시한다. | 실행 중인 세션은 유지된다. 프록시 재시작 뒤에는 옛 토큰으로 시작한 세션이 401을 받으므로 세션을 재시작한다. |
| upstream 401 | 자동 전환하지 않고 프록시 기록에 남긴다. | 대시보드에서 전환하거나 `cct add`를 실행한다. |
| 모든 계정 막힘 | 마지막 429를 그대로 돌려주고 마스터는 머문다. | 지금과 같다. |
| 전역 라벨 `rm`, 후보 없음 | 전역 라벨이 빈 값이 되어 `ok:false`, 503이 된다. cct 런처는 비상구로 간다. | 계정을 추가하거나 `cct proxy use`를 실행한다. |
| 마스터 상태 파일 삭제 | 다음 스냅샷이 새 epoch로 파일을 만든다. 클라이언트는 epoch가 달라 이를 받아들인다. | 영향이 없다. |
| 기기 키 유출 | `cct proxy unpair <기기>`를 실행하고 그 기기가 받은 계정 토큰을 재발급한다. | 자세한 대응은 위협 모델 절에 적는다. |

## 6. 런타임별 배선

각 런타임은 배선 뒤 프록시 기록에 그 런타임 요청이 `mode:"swap"`으로 찍히는지(어떤 자격 증명으로 왔는지 포함)로 판정한다. 찍히지 않거나 401이 나면 되돌리고 "미지원"으로 보고한다.

| 런타임 | 방법 | 백업과 되돌리기 |
|---|---|---|
| 맥 `cct`로 띄우는 claude | 런처 분기(2.4절)를 쓴다. | `CCT_PROXY=0` 또는 `cct proxy uninstall` |
| Orca가 띄우는 claude | Orca 터미널 셸이 `.zshrc`를 읽으면 셸 export로 따라온다. 실행 중인 Orca 에이전트 프로세스 env에 `ANTHROPIC_BASE_URL`이 있는지 `ps eww`로 확인한다. | `CCT_PROXY=0` 또는 `cct proxy uninstall` |
| `claude -p` 자식 | 부모 env를 상속한다. | `CCT_PROXY=0` 또는 `cct proxy uninstall` |
| gjc | env 상속으로 동작하는지 프록시 기록으로 확인한다. 안 되면 gjc 설정의 anthropic base URL을 바꾼다. | 바꾼 파일 `.bak-cct-proxy-<날짜>` |
| aside (맥) `~/.aside/u/*/models.json` | anthropic 제공자에 `"baseUrl": "http://127.0.0.1:8781"`을 넣는다. apiKey는 현재 `!~/.claude/cct-token.sh`를 유지한다. | 파일별 `.bak-cct-proxy-<날짜>` |
| win-a, win-b (Windows) | 아래 Windows 배선 절차를 따른다. | 파일별 `.bak-cct-proxy-<날짜>`와 `uninstall-task` |
| win-c | 현재 오프라인이라 설치 명령만 준비한다. | - |
| Hindsight (colima) | 마지막에 따로 배선한다(아래 Hindsight 조건 참고). | 외부 서비스 설정 백업 |

- **Windows 배선 (win-a, win-b)**: `cct-proxy.py`를 복사하고, 맥에서 `cct proxy pair`로 만든 설정을 ssh로 그 기기 `%USERPROFILE%\.claude\cct-proxy.json`에 직접 쓴다. `install-task`를 실행하고 aside models.json의 baseUrl과 apiKey(`client_key`)를 설정한다.
- **Hindsight (colima) 조건**:
  - pass 모드(`/_cct/pass`)로 svc-use 지정 계정에 고정한다(BK 확정 2026-12-07: svc-use로 지정한 외부 서비스는 프록시를 거쳐도 전역 전환을 따르지 않는다).
  - retain 추출 실패 처리(현재 claude-code → openai-codex failover 설정 확인)와 재시도를 먼저 확인하고, 유실 위험이 보이면 바꾸지 않고 보고한다.

## 7. 테스트 계획

외부 네트워크는 금지하고 루프백만 허용한다. 모든 통합 테스트는 임시 HOME과 가짜 지갑을 쓰며, 마스터의 프로브는 가짜 `curl`(PATH, `CCT_FALLBACK_TEST_PATH_TOOLS=1`)로 막는다.

### 프록시 단위와 통합 (`tests/proxy_test.py`)

pytest, 가짜 upstream(ThreadingHTTPServer), 가짜 토큰을 쓴다.

1. **헤더 교체**: 지갑 토큰 A로 들어온 요청이 upstream에 전역 토큰 B로 도착한다. `x-api-key` 제거, oauth 베타 추가, 다른 헤더, 본문, 쿼리 유지, `Accept-Encoding: gzip` 전송을 확인한다. gzip을 허용하지 않는 클라이언트(`gzip;q=0` 포함)는 upstream에 `identity`로 나간다.
2. **스트리밍 무버퍼**: 가짜 upstream이 첫 SSE 이벤트를 보낸 뒤 "클라이언트가 첫 이벤트를 받았다"는 신호(Event)를 받을 때까지 다음 이벤트나 EOF를 보내지 않는다. 버퍼링하면 시간 초과로 실패한다.
3. **응답 재구성**: Content-Length 본문, chunked 본문, chunked 요청 본문, HEAD, 204를 확인한다.
4. **gzip usage 추출**: gzip 응답(JSON, SSE)에서 usage를 읽고 클라이언트는 원래 gzip 바이트를 받는다.
5. **버전 순서**: 작거나 같은 version은 버리고 다른 epoch는 받아들인다. `unchanged` 응답은 상태를 바꾸지 않으며 override는 (epoch, version)에 묶인다.
6. **재접속**: 마스터를 내렸다 올리면 현재 상태부터 받는다.
7. **429 재시도**: A가 429를 받으면 같은 본문으로 B에 재시도하고 클라이언트는 200만 보며 마스터에 1회 보고한다. 모두 429면 마지막 429를 반환하고, 별칭 토큰(막힌 라벨과 같은 토큰) 후보는 건너뛴다.
8. **전 기기 맞춤**:
   - 실제 `cct-fallback.sh`와 가짜 지갑으로 마스터와 원격 프록시 2개를 띄운다.
   - 한쪽이 429를 받으면 다른 쪽도 새 version 라벨로 바뀐다.
   - 수동 전환(`cct proxy use`)이 끝난 뒤 2초 안에 마스터와 원격 모두의 healthz 라벨이 바뀌고, 이미 열린 keep-alive 연결의 다음 요청이 새 토큰으로 upstream에 도착한다.
9. **마스터 부재**: 원격 프록시가 마지막 상태로 계속 동작한다.
10. **인증**: 모르는 Bearer는 401, 이중 헤더 불일치는 400, `sk-ant-api`는 그대로(429 재시도 없음) 통과한다. 옛 토큰과 client_key를 수락하며(pass 모드는 client_key 거부), 기기 키가 틀리면 마스터가 401을 반환한다.
11. **pass 모드**: 자격 증명을 그대로 넘기고 접두사를 제거하며 프록시 기록에 `mode:"pass"`로 남긴다.
12. **프록시 기록**: 토큰 값과 쿼리를 남기지 않으며 usage, 사용률, rid, fp를 채운다. 분할된 SSE 이벤트에서도 usage가 정확하고, 원격 batch 재전송은 한 번만 기록하며 잘못된 원격 줄은 버린다.

### 셸 (`tests/cct_test.sh`의 `proxy` 묶음)

- **명령과 상태 파일**: `cct proxy use`, `state`, `pair`, `unpair`, `devices`와 epoch, version, `label_since`, 막힌 계정 거부를 확인한다. 지갑 변경, 막힘 쓰기, order 저장 때 version+1이 되며, 상태 파일이 없으면 그 경로들이 아무것도 쓰지 않는지 본다.
- **내부 입구**: 설치된 입구로 `cct-fallback.sh proxy-snapshot`을 직접 확인한다. `proxy-429`의 네 갈래(지문 불일치 무시, `v<label_since` 무시, 중복 보고, 전환)를 검증한다.
- **비상구 분기**: `_cct_px_healthz` 실패 시 `--settings` 헬퍼가 붙고 env에서 우리 URL이 빠진다. 성공 시 `ANTHROPIC_BASE_URL`이 넘어가고 `--settings`와 resume 복원이 없다.
- **healthz 계약**: 200 외 응답, 본문 `"ok": false`, 연결 실패를 확인한다.
- **셸 환경 변수 규칙**: 사용자가 직접 넣은 다른 URL을 보존하는 export, unset 표식 규칙과 `cct off`를 확인한다.
- **설치와 예약어**: 가짜 launchctl과 systemctl로 `cct proxy install/uninstall`을 확인한다. 예약어 `proxy`와 `install.sh`의 `cct-proxy.py` 설치를 검증한다.

### 대시보드 (`dashboard/tests`)

- **프록시 API**: `/api/proxy`와 `/api/proxy/use`(쓰기 거부, 성공 후 다시 조회)를 확인한다.
- **`requestId` 귀속**: 메시지 라벨 덮어쓰기, 중복이 없는지, A 세션의 B 요청이 B 화면에 나오는지, 프록시 기록 회전 뒤에도 귀속이 같은지 확인한다.
- **프록시 전용 합산과 제외**: 대화 기록 없는 프록시 줄 더하기와 pass 줄 제외를 확인한다.
- **statusline 차단과 `--fake`**: 같은 초에 프록시 기록이 있으면 statusline을 적용하지 않는지와 `--fake`의 띠 표시와 숨김을 확인한다.

### CI (`test.yml`)

- `astral-sh/setup-uv`(커밋 고정) 단계 뒤 `uv run --with pytest pytest tests/proxy_test.py -q`를 실행한다.
- CI 대상은 macOS와 Ubuntu뿐이다. Windows(`install-task`, `supervise`)와 Linux systemd 실제 프록시 서비스는 8절 실측으로만 확인한다고 README에 적는다.

## 8. 실제 계정 실측 (한도 절약: `--model haiku`, 짧은 프롬프트)

- **(a) 세션 중 전환**: 한 claude 세션(같은 세션 ID)에서 요청을 보낸 뒤 대시보드에서 전환하고 같은 세션으로 다음 요청을 보낸다. 대시보드 POST 응답부터 맥과 win-a의 healthz 라벨이 바뀔 때까지 걸린 시간을 기록한다. 프록시 기록의 `label`과 `fp`가 바뀌고 응답 사용률 헤더가 바뀐 계정 값인지로 증명한다.
- **(b) 추가 런타임**: gjc와 aside에서도 같은 항목을 확인한다.
- **(c) 프록시 재시작**: 로컬 프록시를 kill한 뒤 launchd 재시작을 확인한다. healthz 준비까지의 시간, 진행 중 스트림 상태, 같은 세션의 다음 요청 결과를 따로 기록한다.
- **(d) 마스터 정지**: 마스터가 정지한 동안 원격 기기(win-a)가 계속 동작하는지 확인한다.
- **(e) 429 폴백**: 실제 429 계정이 있으면 실측한다. 없으면 가짜 upstream 테스트(7-7, 7-8)로 대신하고 그 사실을 적는다.
- **(f) Windows와 Linux 서비스**: Windows(win-a)에서 `install-task` 실행, `serve` 프로세스 kill, supervise 재시작 확인, `uninstall-task` 뒤 프로세스가 남지 않는지를 차례로 본다. Linux systemd는 이번에 실측할 기기가 없어 README에 "미실측"으로 적는다.
- **env 출력 제한**: 런타임 env를 확인할 때 토큰이 도구 출력에 남지 않게 값 전체를 출력하지 않는다. `ps eww <pid> | tr ' ' '\n' | grep '^ANTHROPIC_BASE_URL='`처럼 해당 변수만 뽑는다.

## 9. 문서 접점

- **`CHANGELOG.md` "Unreleased" (영어)**: 프록시, `cct proxy` 명령, 예약어 `proxy`, install.sh의 `cct-proxy.py` 설치를 적는다.
- **README와 README.en**: 명령 표의 `cct proxy …` 행, 종료 코드 문단, 환경 변수 표(`CCT_PROXY`, `CCT_PROXY_CONFIG`), 새 절 "로컬 프록시(선택)", "의도적으로 하지 않는 것", 위협 모델(원격 기기 키와 메모리 토큰), "시험" 절, 결정과 절충을 고친다.
- **그 밖의 문서**: `cct help` 텍스트, `AGENTS.md`(목표, 확인 명령의 pytest `tests/proxy_test.py`, README 길잡이), `dashboard/README.md`를 함께 맞춘다.

## 10. 되돌리기

- **기기별 제거**: macOS와 Linux는 `cct proxy uninstall`, Windows는 `uv run --script cct-proxy.py uninstall-task`를 실행한다. 다음 셸부터 export가 사라지고 cct는 비상구 경로로 동작한다.
- **즉시 끄기**: `export CCT_PROXY=0` 뒤 `cct refresh`를 실행한다.
- **테일넷 해제**: `tailscale serve --tcp=8782 off`를 실행한다.
- **런타임 설정 복원**: 각 `.bak-cct-proxy-*` 파일을 복원한다(명령 목록은 보고에 남긴다).
- **마스터 상태 삭제**: `<지갑>.fallback/proxy`와 `proxy-devices`를 삭제한다. 폴백 상태와는 독립적이다.
- **코드 되돌리기**: 해당 PR을 되돌린다.
