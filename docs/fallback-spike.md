# 폴백 0단계 실측 (2026-11-27, Claude Code 2.1.332, macOS)

라벨은 중립 이름: alt-limited = 7일 한도 소진(429) 계정, alt-ok = 정상 계정.

1. 401(무효 토큰): StopFailure가 돌지 않았다(60초 관찰). Claude Code가 헬퍼를 간격을 늘려 다시 부른다: 0, +2, +1, +3, +5, +8, +18초. -p 출력 없음.
   → 401 자동 전환은 하지 않는다. 헬퍼가 재호출되므로 대시보드 강제 전환이나 `cct fallback switch`로 구할 수 있다.
2. `--settings`를 두 번 주면 마지막 것만 쓰인다(첫 설정의 SessionStart 훅 미실행, 둘째 설정의 Stop 훅 실행).
   → 사용자 `--settings`가 있으면 cct가 하나로 합쳐 넘긴다.
3. `~/.claude/settings.json`의 훅(cct SessionStart 훅)은 `--settings` 훅과 함께 돈다.
4. TTL 1000ms + 헬퍼 2초 지연: 도구를 연달아 쓰는 턴 중간에 계정이 429가 되자 그 턴은 429로 끝났고, StopFailure 훅이 다음 계정을 적은 뒤 첫 재시도가 새 계정으로 성공했다. 헬퍼는 턴 안에서 약 4~5초 간격(2초 지연 포함)으로 다시 불렸다.
5. 헬퍼와 훅의 `$PPID`는 claude 본체 프로세스(`~/.local/bin/claude`)다.

## 구현 메모 (2026-11-27)

- 헬퍼는 `zsh -f`(없으면 `bash --norc`)로 설치된 `cct.sh`를 source해 지갑을 읽는다. 셸 시작과 source 비용은 macOS에서 1회 10ms 미만으로 재어 졌다(`/usr/bin/time`, 0.00초 표시). 계획의 200ms 기준 아래라 POSIX 지갑 읽기 함수를 따로 빼지 않았다.
- 위 1~5는 메인 세션 실측이고, 리포 시험은 가짜 `claude`·`curl`과 가짜 토큰으로만 돈다. 실계정 실측(429 폴백, 순서 변경 무영향, 강제 전환, resume 복원, 모두 막힘, 401 구조)은 설치 뒤 따로 한다.
