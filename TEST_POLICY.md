# Test suite cost policy

## 패키지 리팩토링의 사례·소스 계상 — #962 / #963

[#938](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/938)의 독립 사례,
최소 유효 fixture, 실제 RED/GREEN과 개발·최종 검증 분리를 적용한다. 기존 사례의
입력·준비 상태·실제 생산 경계·assertion·부정 사례를 이동표로 보존한다. 독립 조합의
분해는 정확한 ID/subTest 이관을 기록한 범위에서만 허용하며 신규 시나리오는 추가하지
않는다. 알려진 실패를 삭제·완화·skip으로 숨기지 않는다.

소스 비용은 하위 패키지의 `test*.py`를 재귀적으로 세고,
`tests/fixtures/test_source_ledger_v1.json`에 등록한 추출 fixture·검증 support를
합집합으로 한 번만 더한다. 원본 commit·hash·범위로 이동 출처를 추적한다. 기존
미확인 보조 코드 **1,550행**은 중복·종료가 입증되기 전까지 유지한다. 기존 범용
러너·queue·reporting 도구 전체를 새로 청구하는 범위 확대는 하지 않으며, 테스트
내용을 도구로 옮겨 비용을 누락시키는 것은 금지한다. 이슈별 승인 배정을 포함한 현행 상한은 **154,305행**이다.

개발 반복에서는 최소 유효 focused 선택을 사용하고, 공유 계약·fixture·상태·권한
변경은 필요한 실제 소비자와 host 경계로 확대한다. 영향이 불명확하면 전체를 선택한다.
전달 전 affected와 최종 동일 HEAD의 fast·전체 5개 shard·조정을 완료한다. 선택 실행의
inventory 선언과 실제 전체 discovery를 구분한다. 전체 검증 예산·병렬도는 유지한다.

동일 CI 환경에서 전후 1회 비교하고 증가 항목은 각각 총 3회 중앙값으로 재판정한다.
메서드별 시간과 원본 사례별 합산·중복 준비 비용, setup·import/collection·실행·정리·결과
전달 시간을 기록하고 queue 대기는 구분한다. 작은 변경에 무관한 Runtime/전체 prefix가
필요하면 목표 미달이다. historical weight나 시간 추정, 임의의 120초 기준으로 완료하지 않는다.

## Scoped development feedback — Issue #938

An edit/test iteration should run the smallest independent regression selection
that covers the changed behavior. Keep complete integration verification as the
delivery gate; a selected run certifies only its recorded IDs and source.

Issue #938 records each coverage-preserving case split before changing the
canonical inventory or subtest caps. Retain the original assertions, real host
transitions, and full sequential workflows. Use fresh mutable fixtures for each
independent case, and share only proven immutable preparation. The exact current
migration below is the sole new allocation; no failing-test exception is granted.

The canonical suite is a bounded regression sample. Its checked-in inventory is
[`tests/fixtures/test_budget_v1.json`](tests/fixtures/test_budget_v1.json).
The accepted ceilings are **18,000 seconds** of sequential-equivalent wall time
for all five complete shards and **3,600 seconds** for each shard. Each full
worker receives one hour of test execution. Full-shard jobs and the workflow
guard have 75-minute native limits; other jobs retain 60-minute limits. The
complete workflow shares a 75-minute deadline, including setup and shutdown.

이번 리팩토링의 실패 기준은 변경 때문에 발생한 실제 성능 회귀다. 정상 전후 3회 중앙값 비교에서 개별 메서드는 `max(1ms, 수정 전 중앙값의 3%, 수정 전 MAD의 3배)`, 원본 사례 합산·전체는 `max(5ms, 수정 전 중앙값의 1%, 수정 전 MAD의 3배)`를 원인 조사 경계로 사용한다. MAD는 각 표본과 중앙값 차이의 절댓값들의 중앙값이다. 예를 들어 100ms→101ms는 미세한 측정 변동으로 허용한다.

경계를 넘으면 반복성·실제 입력과 준비·I/O·호출·할당·필요시 별도 GC 관측을 확인하고 원인 확인 전 통과 처리하지 않는다. 불필요한 중복 준비나 추가 작업으로 실제 비용이 증가하면 경계 이내라도 수정한다. 정상 clock·GC 설정·실행 순서를 바꾸거나 관측 시간을 빼서 회귀를 숨기지 않는다. 이 오차 처리로 기존 소스·시간·worker·ID·subTest 상한을 늘리지 않는다.

## 패키지 이동의 원본 사례 보존 — #962 / #964

승인된 파일·클래스 이동은 원본 ID와 실제 새 모듈 ID의 일대일 대응으로 검증한다. 이동 전후의 전체 사례 수, 메서드와 assertion·부정 입력, fixture 수명, 각 사례의 subTest cap과 수치 weight를 보존한다. 이동하지 않은 ID도 그대로 유지한다. 등록되지 않은 ID·중복 대상·누락 원본과 시나리오 추가는 계속 거절한다.

대응 기록은 승인 기반의 소스 hash·원본 범위와 새 소유자를 연결한다. 소스 비용은 이동 코드와 추출 support를 중복 없이 계상하며 기존 미확인 1,550행과 전체 상한 151,456행을 유지한다. 옛 테스트 경로용 shim, `Case.__module__` 또는 `id()` 위장으로 이동 사실을 숨기지 않는다. 이 규칙은 런타임 저장 형식의 이행·호환 기능을 추가하지 않는다.

## Scope rule

- Preserve the existing canonical test IDs or remove them. New IDs are not part
  of routine feature work. A new behavior should be checked in an existing
  representative test when possible, with focused local evidence in the PR.
- Do not raise any retained test's completed `subTest` count, including
  passed, failed, and skipped subtests. The
  budget file records a maximum for each canonical ID. Reducing a count or
  deleting an ID is allowed.
- Keep the total nonblank, noncomment lines in `tests/test*.py` at or below
  the frozen source ceiling. Changes to an existing representative test can trade
  lines with deletions elsewhere, without expanding the overall test source.
- Do not raise either time ceiling. The base-commit comparison rejects increases
  except the exact maintainer-approved #872 transition from the paired
  1,080/540-second ceilings to 18,000/3,600 seconds. This one-time policy amendment
  leaves test IDs, subtest caps and source limits unchanged; arbitrary, partial
  and subsequent time-ceiling increases remain rejected.
- Avoid live provider calls in the canonical suite. Use deterministic local
  fake responses and keep any credential-bearing provider exercise outside
  normal CI.
- A deliberate expansion of this suite requires a separate maintainer-approved
  policy change with measured cost and an explicit exception to the monotonic
  gate. Otherwise, extend an existing representative case or replace a more
  expensive check while respecting the current inventory.

## 행 추가 포괄 승인 — 2026-11-15

사용자는 2026-11-15 현재 대화에서 “앞으로 모든 이슈에서 행 추가를 승인함”이라고 지시했다.
앞으로 모든 이슈에서 필요한 소스 행 추가에는 이 승인을 적용하며 같은 승인을 반복 요청하지 않는다.
각 이슈와 PR에는 추가 사유·실제 소스 비용·새 상한과 정확한 monotonic 예외를 계속 기록한다.
이 승인은 기존 Case·subTest 범위, 시간·worker 상한 또는 실제 성능 회귀의 면제를 허용하지 않는다.
기존 개별 이슈의 소스 배정 이력은 보존하고, 새 행 추가는 해당 이슈에서 별도로 계상한다.

### #1226 네이티브 읽기 증거 소스 배정

[#1226](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1226)의 기존 두 읽기 권한 사례에 승인 범위, 성공 영수증, 누락·잘린·위조된 전달 기록 검사를 추가한다. `b70f1a55`의 실측 161,392행에서 161,498행으로 106행 늘었다. 기존 여유 1행을 사용해 소스 상한의 단조 증가 예외를 `161393 → 161498`로 한정한다. 기존 사례 및 subTest 한도와 시간·worker 한도는 유지한다.

같은 [#1226](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1226)의 Antigravity 검증에서 동일한 두 사례에 PTY 줄 끝, 별도 전달 증거, 잘린 결과와 식별자 불일치 검사를 추가했다. 테스트 소스는 직전 `8a6f14e6`의 161,498행에서 161,584행으로 86행 증가했다. 소스 상한 예외는 `161498 → 161584` 및 기준 브랜치와 최종 비교하는 `161393 → 161584`에 한정한다. 기존 테스트 ID와 subTest, 시간 및 worker 상한은 유지한다.

같은 [#1226](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1226)의 Codex 실행기 검증에서 기존 사례에 호스트의 가상 읽기 경계, 앱 서버의 도구 결과 상관 확인, 의존성 잠금 및 오프라인 설치를 확인하는 코드를 추가했다. 테스트 소스는 직전 `36f2c5f2`의 161,584행에서 161,748행으로 164행 증가했다. 상한 예외는 `161584 → 161748`과 기준 브랜치 비교 `161393 → 161748`에 한정한다. 기존 사례 및 subTest 한도와 시간·worker 한도는 유지한다.

### #1227 사용자 집필 명령 사전 검사 소스 배정

[#1227](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1227)의 기존 네 사례에 입력 검증, Ignore 일회성, 조언 실패, 보류 상태 변경과 실행 결과 복구 검사를 추가한다. `b70f1a55` 대비 테스트 소스는 161,392행에서 161,495행으로 103행 증가했다. 기존 여유 1행을 사용해 소스 상한의 단조 증가 예외를 `161393 → 161495`로 한정한다. 기존 사례 및 subTest 한도와 시간·worker 한도는 유지한다.

[#1226](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1226)에 부모 #1227을 통합하면서 두 검증의 실제 합산 소스는 161,851행이다. 용량 초과 읽기를 거절한 후 동일한 실행기에서 다음 읽기가 성공하는지 기존 사례에 8행을 추가해, 통합 비교 `161495 → 161859`과 직전 후보 비교 `161851 → 161859`을 허용한다. 기존 사례 및 subTest, 시간·worker 한도는 유지한다.

### #1229 사용자 저장과 원고 생명주기 검증

[#1229](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1229)의 기존 사례에 저장한 정확한 바이트, 첫 저장 경합, 링크 변경 뒤 보류 상태 무효화, 원고 이름 변경과 삭제, 원자적 이동 실패 후 복구를 확인하는 검증을 추가한다. 부모 기준 `3a11aa14` 대비 테스트 소스는 161,495행에서 161,644행으로 149행 증가했다. 초기 검증 이후 실제 세션 픽스처, 여러 경고의 동시 표시, 별개 경로 이탈 링크의 검증을 보완해 상한을 161,655행으로 조정했다. 실제 파일 교환 직전과 직후의 프로세스 종료를 검증하는 기존 사례에 46행을 추가했다. #1226을 포함한 `65e80f50`과 병합한 유효 소스 합계는 162,063행이다. 이 후보의 정확한 상한 예외는 `161859 → 162063`과 `161701 → 162063`이다. 정규 사례, subTest 한도, 시간 및 worker 상한은 유지한다.

### #1228 독립 에디터 연결 검증

[#1228](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1228)의 기존 사례에 에디터 전용 키, 정확한 저장본 범위, 한글·CRLF 편집, 터미널 복원, 독립 패키지와 오프라인 잠금 검증을 추가했다. 부모 `3a11aa14`에서 테스트 소스가 161,495행에서 161,791행으로 296행 늘었으며 `65e80f50`에 연결한 두 변경의 총 실측은 162,145행이다. 현재 원고 저장을 포함한 부모 `915eaac6` 기준 총 162,351행을 확인했다. 현재 상한 예외는 `162063 → 162351`와 직전 후보 비교 `162145 → 162351`이다. 기존 정규 사례·subTest·시간 및 worker 상한을 유지한다.

### #1242 v2 아카이브 읽기 검증

[#1242](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1242)의 기존 파일·SQLite 아카이브 사례에 전체 원본 바이트 및 경로 비교, 이력 투영, 파일 변경 거절과 SQLite 보조 파일 부재 검증을 추가했다. 부모 `915eaac6` 기준 유효 소스는 162,133행이었다. 에디터가 병합된 `7f77b605`와 통합 후 실측 162,421행이며 상한 예외는 `162351 → 162421` 및 직전 후보 `162133 → 162421`이다. 기존 ID, subTest와 시간·worker 상한은 유지한다. 전체 CI에서 새 코드의 기존 저장소 계층에 대한 정확한 import 계약 세 줄을 반영해 현재 실측은 162,424행이다. 추가 전이는 `162351 162424`와 `162421 162424`다.

### #1231 선택 Commit 검증

[#1231](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1231)의 기존 워크트리 사례에 Save와 연속 이름 변경, 정확한 선택 트리에서의 링크 경고, 명시적 Commit·Ignore 및 선택 밖 파일 보존을 추가했다. 기존 터미널 사례에 경고 읽기와 창 크기 변경의 승인 경계를 추가했다. 실제 CI의 Git 신원을 격리하는 한 줄까지 포함해 승인 부모 `915eaac6` 대비 유효 소스가 162,063에서 162,191행으로 늘었다. 소스 상한 예외는 `162063 → 162191`과 `162190 → 162191`이며 기존 테스트 ID와 subTest 및 시간·worker 상한을 유지한다.
부모의 독립 에디터 검증과 병합한 실측은 162,479행이며 정확한 전이는 `162351 162479`와 `162191 162479`다. 선택 Commit 화면의 정확한 터미널 모듈 목록과 의존성을 기존 검증에 반영한 뒤 162,481행이다. 추가 전이는 `162351 162481`과 `162479 162481`이다.
v2 보관 검증이 병합된 부모 `90140ab1`과 통합한 실측은 162,596행이다. 정확한 상한 전이는 `162424 162596`와 `162481 162596`다.

### #1239 Codex 자문 검증

[#1239](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1239)의 기존 명령 및 출처 사례에 비동기 호출 권한, 범위 제한, 파일 변경 전후의 저장본 구분, 실제 도구 출력 프레임과 인용 실패를 추가했다. 부모 `65e80f50` 기준 실측 161,857행에서 162,043행으로 186행 늘었다. 부모 `915eaac6`과 통합한 실제 유효 소스는 162,249행이다. 현재 상한 예외는 `162063 → 162249`와 직전 후보 비교 `162043 → 162249`에 한정하며 정규 ID와 subTest·시간·worker 한도를 유지한다. 독립 에디터를 통합한 실제 유효 소스는 162,549행이며 정확한 전이는 `162351 162549`과 `162249 162549`다.
v2 보관 검증이 병합된 부모 `90140ab1`과 통합한 실측은 162,622행이다. 정확한 상한 전이는 `162424 162622`와 `162549 162622`다.
선택 Commit까지 병합된 부모 `2406d743`과 통합한 실측은 162,752행이다. 정확한 상한 전이는 `162596 162752`와 `162622 162752`다.

### #1232 Codex 우선 v3 전환 검증

[#1232](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1232)의 기존 CLI·공개 API 및 워크스페이스 사례에서 v3 명령, 실제 모듈 진입 경계, 원본 v2 바이트 보존과 읽기 전용 아카이브를 검증한다. 예전 동작의 회귀 자료는 명시적 내부 소유자와 v2 파일·SQLite 아카이브에 연결한다. 공개 실행 및 역직렬화 경계, 에디터/Commit 및 의존성 검사에 필요한 실측은 부모 162,752행에서 163,021행이다. 최종 통합 기준은 161,393행이며 상한 예외는 `162752 163021`와 `161393 163021`에 한정한다. 정규 2,544개 ID, subTest 상한과 실행 시간·worker 상한을 유지한다.

### #1246 v3 터미널 슬래시 명령과 자동완성 검증

[#1246](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1246)은 기존 PTY 사례에 실제 v3 진입점의 Tab 입력, 세션 생성·오류 후 복귀, 설정·진행 표시, v2 아카이브 탐색 및 원본 바이트 보존을 추가한다. 유효 테스트 소스는 기준 163,021행에서 163,107행으로 86행 증가한다. 테스트 153,601행, 지원 7,956행, 레거시 1,550행을 합산했다. 정확한 `163021 → 163107` 전이만 허용하며 기존 2,544개 ID와 subTest·시간·worker 상한을 유지한다.

동일 이슈의 영어 입력 소스 복구 검증은 기존 터미널 입력 사례에 v3 자동완성의 실제 경로를 연결한다. 영어 전환 시점, Tab 도중 유지, 슬래시 제거 및 제출 후 원래 입력 소스 복원을 검사한다. 총 실측은 163,130행이며 테스트 153,624행, 지원 7,956행, 레거시 1,550행을 합산했다. 전체 기준과 직전 브랜치 비교의 정확한 `163021 → 163130`, `163107 → 163130`만 추가한다. 테스트 ID, subTest, 실행 시간과 worker 한도는 유지한다.

같은 [#1246](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1246)의 v3 슬래시 별칭은 기존 PTY 사례에 `/edit` Tab 완성, 에디터 복귀, `/commit` 미리보기 및 읽기 전용 `/list` 검증을 추가한다. 유효 소스는 테스트 153,636행, 지원 7,956행, 레거시 1,550행의 합계 163,142행이다. `163021 → 163142` 및 `163130 → 163142`만 추가하며 기존 사례 ID와 실행 상한은 유지한다.

### #1248 공용 한글 입력기 통합 검증

[#1248](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1248)의 기존 외부 뷰와 PTY 사례에 실제 커서, 행 단위 다시 그리기, 크기 변경, 한글 원문 및 저장본 범위 검증을 추가한다. 기존 패키징 사례는 공용 입력기의 불변 커밋과 오프라인 설치를 확인한다. 기준 대비 테스트 소스 138행을 계상한다. 테스트 153,774행, 지원 7,956행, 레거시 1,550행의 합계 163,280행이며 정확한 `163142 → 163280` 전이를 허용한다. 기존 2,544개 ID와 subTest·시간·worker 한도를 적용한다.

[#1251](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1251)의 기존 v3 PTY 사례에서 테마 셀렉터, SGR 클릭, `NO_COLOR` 키보드 경로, 로컬 설정 복원과 터미널 복원을 확인한다. 기존 패키지 경계 사례도 활성 모듈 및 import 그래프와 대조했다. 유효 테스트 소스는 163,280행에서 163,341행으로 61행 증가했다. 테스트 153,835행, 지원 7,956행, 레거시 1,550행을 합산했다. 정확한 `163280 → 163341` 전이를 허용하며 기존 정규 2,544개 ID, subTest·시간·worker 상한을 유지한다.

[#1252](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1252)의 기존 PTY와 외부 뷰 사례에서 편집기의 Preview·Focus·Save 클릭과 선택 Commit의 정확한 저장본, diff, 취소, 별도 Ignore 결정을 확인한다. 모듈 경계 사례는 신규 에디터 뷰와 두 터미널 소비자를 대조한다. 유효 테스트 소스는 163,341행에서 163,416행으로 75행 증가했다. 테스트 153,910행, 지원 7,956행, 레거시 1,550행을 합산했다. 정확한 `163341 → 163416` 전이를 허용하며 2,544개 정규 ID, subTest·시간·worker 상한을 유지한다.

같은 [#1252](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1252)의 독립 디자인 검수 보정은 기존 PTY의 문서 목록, F10, 참조 Space 및 완료된 Commit 경고의 Tab·Enter 검증을 추가했다. 현재 유효 소스는 163,431행으로 테스트 153,925행, 지원 7,956행, 레거시 1,550행이다. 정확한 `163341 → 163431`과 `163416 → 163431` 전이를 허용한다. 정규 ID와 subTest·시간·worker 상한은 동일하다.

[#1252](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1252)의 최종 디자인 재검수는 기본 Cancel에 Enter를 누를 때 취소하는 기존 외부 뷰 사례에 2행을 추가했다. 테스트 153,927행, 지원 7,956행, 레거시 1,550행의 합계는 163,433행이다. `163341 → 163433` 및 `163431 → 163433`만 추가로 허용하며 기존 정규 ID와 subTest·시간·worker 상한은 유지한다.

[#1253](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1253)의 기존 PTY 사례에서 워크스페이스 점검, 읽기 전용 보관 표시, Space 토글, 선택 대화와 Count·From, 원본·목적지의 별도 승인과 정확한 복사·내보내기 바이트를 확인한다. 편집과 승인 화면을 통합한 기준에서 유효 소스는 163,433행에서 163,544행으로 111행 증가했다. 합계는 테스트 154,038행, 지원 7,956행, 레거시 1,550행이며 정확한 `163433 → 163544`만 허용한다. 정규 2,544개 ID와 subTest·시간·worker 상한은 유지한다.

[#1253](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1253)의 좁은 화면 초기화 재검수는 기존 PTY에 정확한 폴더를 표시하고 Cancel에서 생성하지 않는 검증을 포함한다. 테스트 154,045행, 지원 7,956행, 레거시 1,550행의 유효 소스는 163,551행이다. 정확한 `163433 → 163551` 및 `163544 → 163551` 전이를 허용하며 동일한 정규 ID와 subTest·시간·worker 상한을 보존한다.

[#1252](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1252)의 그래픽 에디터와 Commit은 기존 CLI 사례에 혼합 줄바꿈 UTF-8 원고, 요청 한도 초과 복구, 저장 리비전 및 선택 Commit 결정을 추가한다. 기존 패키징 사례는 동봉되는 CSS·JS·글꼴과 라이선스를 확인한다. 테스트 154,121행, 지원 7,956행, 레거시 1,550행의 유효 소스 163,627행을 계상한다. 정확한 `163551 → 163627` 전이를 허용하며 정규 2,544개 ID와 subTest·시간·worker 한도는 유지한다.

### #1280 빈 Codex 읽기 검증

[#1280](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1280)의 기존 읽기 수명주기 사례에서 빈 저장 문서의 `NO CONTENT` 출력, 원본 해시, 범위 거부와 출력 한도를 확인한다. #1278이 반영된 기준 `93d3aaab` 대비 유효 소스는 163,627행에서 163,659행으로 32행 증가했다. 테스트 154,153행, 지원 7,956행, 레거시 1,550행을 계상하며 정확한 `163627 → 163659`만 허용한다. 정규 2,544개 ID와 subTest·시간·worker 상한은 유지한다.

### #1286 원고 포커스 단축키 검증

[#1286](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1286)의 기존 PTY와 외부 뷰에 Ctrl 키의 원고 포커스 처리, 모달 격리, 종료 확인, 키캡 클릭을 확인하는 사례를 반영했다. 테스트 154,170행, 지원 7,956행, 레거시 1,550행의 실제 합계는 163,676행이다. 기존 상한의 정확한 `163659 → 163676` 전이를 허용하며 정규 ID와 subTest·시간·worker 상한을 보존한다.

### #1304 터미널 시안 재검증

[#1304](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1304)의 기존 PTY와 외부 편집기 호스트 사례에서 메뉴 상·하단과 클릭 경계, 38×12 팝업과 패널, 넓은 문서명과 테두리 대비, 편집 커서 복구를 확인한다. `f49ef50e`의 164,147행에 56행을 배정한다. 테스트 154,697행, 지원 7,956행, 레거시 1,550행의 합계는 164,203행이다. 이 작업의 정확한 상한 전이 `164147 → 164203`을 허용한다. 기존 2,544개 정규 ID와 subTest, 시간 및 worker 상한을 유지한다.

### #1310 Advice 배치와 크기 조절 검증

[#1310](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1310)의 기존 PTY 사례에 활성 질문을 유지한 채 왼쪽과 하단 배치로 이동하고, 마우스와 키보드로 분할선을 조절하는 검증을 추가한다. 크기 상한, 38×12 전환, 패널 표시 복구와 원고 초안 및 선택한 참고 자료를 확인한다. 기존 기준 `71edf7c0`의 164,203행에 유효 테스트 소스 67행을 배정해 최초 후보 `f66fac0f`의 실측은 164,270행이었다. 왼쪽 패널의 제공자 이름과 상태, 하단 전문가 이름과 별도 키캡 행을 확인하는 6행을 추가했다. 테스트 154,770행, 지원 7,956행, 레거시 1,550행의 합계는 164,276행이다. 정확한 `164203 → 164270`, `164203 → 164276`, `164270 → 164276` 전이를 허용하며 기존 정규 ID, subTest, 시간과 worker 상한을 적용한다.

#1305 오버레이가 병합된 기준 `de50f795`의 164,236행에 #1310의 73행을 합쳤다. 테스트 154,803행, 지원 7,956행, 레거시 1,550행의 합계는 164,309행이다. 오버레이와 Advice 배치 검증을 같은 PTY 사례에서 실행한다. 정확한 상한 전이는 기준의 `164236 → 164309`, 최초 후보의 `164270 → 164309`, 직전 후보의 `164276 → 164309`다.

같은 #1310의 후속 변경은 기존 PTY 사례에서 헤더 위치 심볼의 포인터 입력, Ctrl+P, 현재 위치, Esc 취소와 초안·참조 보존을 확인한다. 기존 입력 디코더 사례의 검증 표에도 Ctrl+P를 포함한다. `1acc30e6`의 164,309행에 테스트 유효 소스 19행을 추가해 164,328행으로 계상한다. 정확한 전이 `164309 → 164328`을 허용하며 정규 ID, subTest, 시간과 worker 상한을 유지한다.


### #1326 에이전트별 실행 설정과 시작 시 Codex 목록 검증

[#1326](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1326)의 기존 사례에 Codex 목록의 최초 조회와 재사용, 호환 버전 확인, 실패·취소 처리, 에이전트별 설정과 App Server 첫 호출·이어가기 검증을 추가한다. 기준 `a5f891e`의 164,328행에 151행을 반영한다. 테스트 154,973행, 지원 7,956행, 레거시 1,550행으로 총 164,479행이다. 정확한 전이 `164328 → 164479`을 허용하며 정규 ID, subTest, 시간 및 worker 상한을 유지한다.

### #1325 에이전트별 Settings 선택 검증

[#1325](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1325)의 기존 PTY 사례에서 38×12 모델 목록 이동과 취소, AGY 미지원, 100×30의 에이전트·모델별 추론 수준 선택과 초기화를 검증한다. 앱 실행별 목록 조회 횟수와 기존 설정 동작을 확인한다. 기준 `27e97220`의 164,479행에 유효 테스트 소스 43행을 추가한다. 테스트 155,016행, 지원 7,956행, 레거시 1,550행으로 총 164,522행이다. 정확한 `164479 → 164522` 전이를 허용하며 정규 ID, subTest, 시간 및 worker 상한을 유지한다.

동일 #1325의 후속 PTY 검증은 모델 메뉴의 시작 조회 상태를 실제 화면에서 읽고, 캐시가 준비되면 같은 메뉴에서 모델 목록 이동과 취소를 확인한다. 상한에 21행을 추가해 테스트 155,037행, 지원 7,956행, 레거시 1,550행으로 총 164,543행이다. 기준과 이전 후보에 대해 각각 `164479 → 164543`, `164522 → 164543`만 허용한다.

### #1336 전체 개요 도움 코어 및 임시 편집 검증

기존 `CollaborationConfirmationAndRecoveryTests.test_confirmation_is_exact_tail_single_use_and_free_text_has_no_authority`에서 실제 v3 `WritingSession`을 열고 Plot 경계를 대체해 세 가지 기본 조합의 구조, 현재 문서에 근거한 평가, 원문 답변 배치, 수정안 적용, 변환의 원문 대응, 쓰기 잠금과 실패 복구를 확인한다. 기존 저장·Commit 경계도 같은 사례에서 확인한다.

개요 모듈 6개와 의존 관계 17개가 추가되어 기존 모듈 인벤토리 사례가 사용하는 기준을 실제 그래프에 맞췄다. 모듈 내부 상호 참조를 비롯해 기존의 순환 금지와 직접 의존성 검사를 계속 적용한다.

측정한 테스트 소스 155,381행, 지원 7,956행, 레거시 1,550행으로 총 164,887행이다. 기존 사례와 subTest 상한 및 시간 한도를 유지하면서, 이 변경에서 포괄 승인으로 증가한 344행에 대해 `164543 → 164887` 전환만 허용한다.

### #1337 전체 개요 도움 화면 검증

기존 WebKit CLI 브리지 사례와 터미널 PTY 사례에서 미저장 버퍼, 한 줄 입력, 기본 조합 선택, 전체 임시본·원문, 답변 추가와 수정안·변환, 자동 쓰기 제한, 편집기에 반영, Undo 및 기존 Save의 경계를 확인한다. 두 편집기 연결을 추가하면서 모듈 인벤토리와 순환 금지 검사를 519개 모듈 및 실제 import 관계에 맞췄다. 터미널 사례는 문서 목록 로딩 뒤 실제 편집기로 돌아온 화면을 기다리고, 기존 경고의 생성과 Ignore once를 검증할 때 설명 응답에 결정적인 테스트 데이터를 사용한다. 아카이브 내보내기 확인에서는 줄바꿈된 전체 경로를 복원해 원본과 대상 경로를 확인한다.

기준 `d6c94a74`에서 유효 테스트 소스 234행을 추가했다. 테스트 155,615행, 지원 7,956행, 레거시 1,550행으로 총 165,121행이다. `164887 → 165121` 전환에 포괄 승인을 적용한다. 정규 ID, subTest 상한, 실행 시간과 worker 한도는 기존 값을 사용한다.

### #1336 Codex 버전 제한 제거 후속 검증

기존 읽기 경계 사례에서 Codex 0.177.4의 macOS 초기 연결과 다른 플랫폼의 거절을 확인한다. 기존 WebKit 사례는 Story가 카탈로그에 고정 버전을 전달하는 회귀를 검출한다. 기준 `fc45e4e`의 165,121행에서 유효 테스트 소스 24행을 추가해 테스트 155,639행, 지원 7,956행, 레거시 1,550행의 합계가 165,145행이다. 포괄 승인은 정확한 `165121 → 165145` 전이에 적용하며 정규 ID, subTest, 시간 및 worker 상한을 기존 값으로 유지한다.

### #1342 세션 이력과 실제 에이전트 통신 검증

[#1342](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1342)의 기존 읽기 경계 사례에서 실제 제출·전송·수락, 도구 반환·전달 증거, 응답 원문과 검증 실패 및 인증 정보 제외를 확인한다. 기존 CollaborationConfirmationAndRecoveryTests 사례에서 일반 Advice, Conversation, Lead 경고 설명과 결정, 전체 개요 도움의 활동별 기록, 저장 장애의 작업별 경고, 재접속·페이지·필터, 취소·재시도·기존 대화, 부분 손상 및 세션 세대 분리를 검증한다. 모듈 그래프 사례는 추가 저장 owner와 관찰 모듈의 실제 의존 관계를 검증한다.

기준 `175dd578`의 165,145행에서 최종 요구사항 v3의 기존 사례 검증 범위를 확장하고 응답 중단·닫힌 전송 경로·제공자 오류의 관찰 회귀를 검사해 총 541행을 추가한다. 이전 후보의 실측은 165,332행과 165,362행이었다. 현재 사례 156,180행, 지원 7,956행, 레거시 1,550행으로 총 165,686행이다. 포괄 승인은 정확한 `165145 → 165686` 전이에 적용하며 정규 ID, subTest, 시간 및 worker 상한을 유지한다.

### #1343 양 편집기의 세션 이력 및 기록 경고 검증

[#1343](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1343)의 기존 desktop bridge 검증에서 실제 WritingSession의 History 조회, 복합 조건·페이징, 이전 Conversation 및 retry 관계, 실제 기록 원문과 자료 전달 근거, 개별 손상 및 공통 경계 실패, Advice·Lead·Outline 작업별 경고와 기존 결과를 검사한다. 기존 편집기 PTY 사례에서 More → History, 현재 Advice 보존, 필터·Transcript·Exchanges 및 compact Back, 원고 작성 상태 복귀를 확인한다. 구조·패키지 경계 검증은 신규 공통 표시 projection 및 Terminal History owner를 포함한 실측 module/dependency 관계를 검사한다.

통합 기준 `8b73397d`의 165,686행에서 CLI 159행, PTY 72행, 구조·패키지 경계 10행으로 총 241행을 추가한다. 최초 후보 165,905행에서 실제 결과/경고 동시 표시 및 무관한 대화의 경고 격리 검증을 보완했고, 이후 165,924행 후보의 PTY에 실제 필터 페이지 이동과 양방향 resize 출력 동기화를 반영했다. 사례 156,421행, 지원 7,956행, 레거시 1,550행, 합계 165,927행이다. 포괄 승인은 정확한 `165686 → 165927` 전이에 적용하며 정규 ID, subTest, 시간 및 worker 상한을 유지한다.

### #1348 v3 커밋 기반 계승과 전용 검토 상태 검증

[#1348](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1348)의 기존 Git resources lifecycle·restart 및 workspace session resources 사례에 실제 v3 main 병합과 세션의 독립 시작점, 이전 세션 재개·동시 ref 변경, 저장된 개요 검토 상태의 선택적 Commit·stale preview·custody 및 기존 원고 권한 검사를 추가한다. artifact grammar와 session contract 및 패키지 경계 사례는 전용 검토 경로와 새 모듈의 실제 책임 관계를 검증한다.

기준 `578efdd0`의 총 165,927행에서 488행을 배정한다. 후보는 테스트 156,909행, 지원 7,956행, 레거시 1,550행, 합계 166,415행이다. 기존 포괄 승인은 정확한 `165927 → 166415` 전이에 적용한다. 정규 ID 2,544개, 전체 subTest 상한 8,690과 각 ID 상한, 시간 및 worker 상한을 유지한다.

### #1349 공통 전체 개요 가이드 검증

[#1349](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1349)의 기존 CollaborationConfirmationAndRecovery, workspace session resources 및 CLI bridge 정규 사례에서 한 항목 작성 제안·비교와 명시 반영, 현재 평가 근거와 갱신 필요, 필수·개선 TODO 및 작가의 결정/작업 전환, 요약 맥락의 정정, 동일 세션 보관·복원 및 원본 충돌, 세대별 History의 분리, 명시 Save의 성공과 review 보관 실패·재시도, 전용 Commit과 main 승계를 검증한다. 기존 PTY provider fixture와 패키지 경계 사례는 새 공통 응답 계약 및 실제 529개 모듈/3,315개 내부 import 관계를 검사한다. 이전 선택 답변, 프리셋, 변환과 기존 승인·이력의 assertions를 보존한다.

기준 `0a631e58`의 166,415행에서 Collaboration 721행, workspace session resources 125행, CLI 108행, PTY 22행, 패키지 경계 16행으로 총 992행을 배정한다. 최초 167,295행 후보에서 기존 아이디어 ID별 갱신 및 응답 스키마 검증으로 50행을, 이후 167,345행 후보에서 실제 소설 결말 토론의 structural TODO 근거와 작가 결정 검증으로 62행을 추가했다. 테스트 157,901행, 지원 7,956행, 레거시 1,550행, 합계 167,407행이다. 기존 포괄 승인은 정확한 `166415 → 167407` 전이에 적용한다. 정규 ID 2,544개, 전체 subTest 상한 8,690 및 각 ID 상한과 시간·worker 상한을 유지한다.

### #1350 전체 개요 작성 가이드 화면 검증

[#1350](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1350)의 기존 CLI bridge, Collaboration 및 Terminal PTY 사례에서 평가·TODO와 작가 결정, 작성안의 선택적 비교·반영·거절, 작업 맥락 온전성, 임시본 보관·복원·폐기 및 원본 충돌을 확인한다. 100×30 및 38×12 화면에서 pane과 작업 초점, 크기 전환, 입력 및 기존 한 줄 시작·선택 답변·프리셋·Save 흐름을 검증한다. 실제 module graph 및 구조·패키지 경계 검증에 Terminal 화면 구성의 세 책임 모듈을 반영한다. 독립 디자인 검증과 등록된 WebKit visual 사례 5개의 별도 실행을 유지한다.

기준 `2cf33e61`의 167,407행에서 Collaboration 7행, CLI 10행, PTY 364행, 구조·패키지 경계 16행으로 총 397행을 배정한다. 최초 167,742행 후보에서 전각 문자의 실제 출력과 현재 셀 상태를 함께 검사하기 위한 PTY 6행을 보완했고, 이후 167,748행 후보의 중복 pane 선택, 실제 picker 항목 선택 및 작업 상태 전환 관측에 31행을 추가했다. 167,779행 후보에서 현재 pane의 실제 문서·제안·원본 및 변경 결과가 갱신될 때까지 확인하는 관측 25행을 보완했다. 테스트 158,298행, 지원 7,956행, 레거시 1,550행, 합계 167,804행이다. 실제 532개 모듈과 3,327개 내부 import 관계를 검증하고, 포괄 승인은 정확한 `167407 → 167804` 전이에 적용한다. 정규 ID 2,544개와 전체 subTest 상한 8,690, 각 ID 및 시간·worker 상한을 유지한다.

### #1354 전체 개요 판단 근거와 TODO 정정

[#1354](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1354)의 기존 Collaboration, CLI, workspace session resources, Terminal PTY 및 package boundary 사례에 여러 항목의 정확한 근거·원자적 오류 거절, 동일 ID의 정정과 철회 및 재발·작가 처리 결정 보호, 필수 작업 산정, 이전 검토 형식과 복원·화면 표시를 검증한다. 기준 `d4055fea` 167,804행에 Collaboration 187행, CLI 33행, workspace 13행, PTY 6행, package boundary 5행, 합계 244행을 추가한다. 테스트 158,542행, 지원 7,956행, 기존 레거시 1,550행, 합계 168,048행이다. 최초 168,039행 후보에서 근거 항목 자동 연계와 중복 구별에 9행을 보완했다. 기존 포괄 승인은 정확한 `167804 → 168048` 전이에 적용한다. 정규 ID 2,544개, subTest 상한 합계 8,690 및 시간·worker 상한을 유지한다.

### #1356 응답 제한 시간 설정 소스 배정

[#1356](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1356)의 기존 CLI, Collaboration 및 Terminal PTY 세 사례에서 직접 초 입력과 유효성 검증, 호출 중 설정 전환 및 기존/신규 세션의 Advice와 Plot 요청에 전달되는 제한 시간을 검증한다. 기준 `85cea1fc`의 168,048행에 CLI 47행, Collaboration 23행, PTY 38행, 합계 108행을 추가한다. 테스트 158,650행, 지원 7,956행, 레거시 1,550행, 합계 168,156행이다. 기존 포괄 승인은 정확한 `168048 → 168156`의 전이에 적용한다. 정규 ID 2,544개와 subTest 상한 합계 8,690 및 시간·worker 상한은 유지한다.

### #1365 에이전트 응답 시간 초과 표시

[#1365](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1365)의 기존 native Advice, CLI, Collaboration, Terminal PTY 및 package boundary 사례에서 실제 deadline, 독립 취소·오류, 제한 초, 기록, 임시 편집 및 재시도를 검증한다. 기준 `769821b2`의 168,156행에 Artifacts 105행, CLI 40행, Collaboration 48행, Terminal 20행, 합계 213행을 추가한다. 최초 후보 168,355행 이후 종료 정리 실패와 대화 이력 페이지 검증을 보완하고, PTY가 기존 173초 설정을 사용하도록 중복 화면 전환을 제거했다. 테스트 158,863행, 지원 7,956행, 기존 레거시 1,550행의 합계는 168,369행이다. 기존 포괄 승인은 정확한 `168156 → 168355`, `168156 → 168369`, `168355 → 168369` 전이에 적용한다. 기존 정규 ID 2,544개, subTest 상한 및 시간·worker 한도를 유지한다.

### #1363 에이전트 실행 정보 History 표시

[#1363](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1363)의 기존 native Advice, CLI, Collaboration 및 Terminal PTY 사례에서 요청·관찰된 설정, 모델 변경, 경과 시간, 제한 시간, 실패·취소 및 이전 기록의 누락값을 검증한다. 기준 `769821b2`의 168,156행에 Artifacts 40행, CLI 66행, Collaboration 39행, Terminal 29행, 합계 174행을 추가한다. 테스트 158,824행, 지원 7,956행, 기존 레거시 1,550행의 합계는 168,330행이다. 기존 포괄 승인은 정확한 `168156 → 168330` 전이에 적용한다. 기존 정규 ID 2,544개, subTest 상한 및 시간·worker 한도를 유지한다. #1365가 병합된 `ce117995` 기준 168,369행에서 Artifacts 40행, CLI 66행, Collaboration 42행, Terminal 29행, 합계 177행을 추가한 통합 후보는 168,546행(테스트 159,040행, 지원 7,956행, 레거시 1,550행)이다. 원래 요청 제한 및 경과 시간의 동시 보존을 검증하는 3행을 추가했다. 현재 전이는 `168369 → 168546`이며 이전 후보 비교 `168330 → 168546`을 보존한다.

### #1362 워크스페이스별 에이전트 설정 영속화

[#1362](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1362)의 기존 CLI, Terminal PTY, Collaboration 및 package boundary 사례에 설정 복원과 워크스페이스 간 격리, 실패 시 기존 설정 보존, 진행 중 호출의 설정 유지 및 실제 import 계약을 검증한다. 기준 `769821b2`의 168,156행에 CLI 107행, Terminal PTY 43행, Collaboration 86행, package boundary 9행, 합계 245행을 추가한다. 초기 후보 168,352행에서 요청 중 중복 제출과 카탈로그 검증을 보완했다. 테스트 158,895행, 지원 7,956행, 기존 레거시 1,550행의 합계는 168,401행이다. 기존 포괄 승인은 정확한 `168156 → 168352`, `168156 → 168401`, `168352 → 168401` 전이에 적용한다. 기존 정규 ID 2,544개, subTest 상한 및 시간·worker 한도를 유지한다. 통합 main `ce117995`의 168,369행에 설정 영속화의 기존 245행을 합하여 168,614행으로 조정한다. 정확한 `168369 → 168614`, `168401 → 168614` 전이를 추가하며 기존 ID와 상한은 유지한다. History가 병합된 `d4d1c309`의 168,546행에 기존 245행과 요청 중 변경 전후 History의 동일 설정 보존을 검증하는 4행을 추가하여 168,795행으로 조정한다. `168546 → 168795`, `168614 → 168795` 전이를 추가하고 기존 ID 및 상한을 유지한다.

### #1364 에이전트 추론 진행 상태

[#1364](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1364)의 기존 native Advice, CLI, Collaboration, Terminal PTY 및 package boundary 사례에서 상관된 활동, 경과 시간, 추론 내용 비저장, 중립 대기, 종료 및 재시도를 검증한다. 기준 `769821b2`의 168,156행에 Artifacts 32행, CLI 58행, Collaboration 22행, Terminal 28행, package boundary 5행, 합계 145행을 추가한다. 테스트 158,795행, 지원 7,956행, 기존 레거시 1,550행의 합계는 168,301행이다. 기존 포괄 승인은 정확한 `168156 → 168301` 전이에 적용한다. 기존 정규 ID 2,544개, subTest 상한 및 시간·worker 한도를 유지한다. 통합 main `ce117995`의 168,369행에 추론 진행 상태의 기존 145행을 합하여 168,514행으로 조정한다. 정확한 `168369 → 168514`, `168301 → 168514` 전이를 추가하며 기존 ID와 상한은 유지한다. History가 병합된 `d4d1c309`의 168,546행에 기존 145행과 상관된 추론 및 History 실행 정보 검증 5행을 합하여 168,696행으로 조정한다. `168546 → 168696`, `168514 → 168696` 전이를 추가하며 기존 ID와 상한은 유지한다. 설정 영속화가 병합된 `d1bf0676`의 168,795행에 위 통합에 사용한 150행을 추가하여 최종 168,945행으로 조정한다. `168795 → 168945`, `168696 → 168945` 전이를 추가하며 2,544개 ID, subTest 및 시간·worker 상한은 유지한다.

### #1372 독립적인 에이전트 요청과 평가 대상 보호 검증

[#1372](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1372)의 기존 Collaboration, CLI, Artifacts 및 모듈 경계 사례에서 요청별 전송 확인과 상태, 독립적인 요청·저장·경고 결정, 평가 대상 잠금과 완료·오류·중단을 검증한다. 기준 `fc58163c`의 168,945행에서 264행을 배정한다. 테스트 159,703행, 지원 7,956행, 레거시 1,550행의 합계는 169,209행이며 정확한 `168945 → 169209` 전이를 허용한다. 정규 ID 2,544개와 기존 subTest·시간·worker 한도를 유지한다.

### #1371 에이전트 응답 대기 화면과 평가 오버레이 검증

[#1371](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1371)의 기존 CLI, Terminal PTY 및 모듈 경계 사례에서 그래픽 브리지의 대기 상태와 요청별 결과, 대화 독립성, 전송 확인, 터미널 고정 상태와 애니메이션, 평가 중 버전 잠금 및 복구를 검증한다. 기준 `7483b8f4`의 169,209행에서 247행을 배정한다. 테스트 159,950행, 지원 7,956행, 레거시 1,550행의 합계는 169,456행이다. 정확한 `169209 → 169456` 전이를 허용하며 기존 정규 ID 2,544개와 subTest·시간·worker 한도를 유지한다.

독립 요청의 추가 History 기록 때문에 목록의 다음 페이지에서 첫 요청을 다시 선택하는 경로를 검증했다. 4행을 추가하여 테스트 159,954행, 지원 7,956행, 레거시 1,550행의 합계 169,460행으로 조정하며 정확한 `169209 → 169460`, `169456 → 169460` 전이를 허용한다. 기존 정규 ID와 subTest·시간·worker 한도를 유지한다.

평가 중 편집기로 돌아왔을 때 임시 로딩 화면 이후의 실제 편집 잠금과 입력 차단을 검사하도록 2행을 추가했다. 테스트 159,956행, 지원 7,956행, 레거시 1,550행의 합계 169,462행이며, 정확한 `169209 → 169462`, `169460 → 169462` 전이를 허용한다. 기존 정규 ID와 subTest·시간·worker 한도를 유지한다.

대체 화면의 전환 중 전체 PTY 캡처를 재생하지 않도록 보호하고 하나의 실제 편집 화면에서 문서와 평가 잠금을 함께 확인하도록 7행을 추가했다. 테스트 159,963행, 지원 7,956행, 레거시 1,550행의 합계 169,469행이며, 정확한 `169209 → 169469`, `169462 → 169469` 전이를 허용한다. 기존 정규 ID와 subTest·시간·worker 한도를 유지한다.

좁은 Plot 화면에서 이전 타임아웃, 성공한 응답과 편집 제안을 순서대로 스크롤하여 확인하도록 4행을 추가했다. 테스트 159,967행, 지원 7,956행, 레거시 1,550행의 합계 169,473행이며, 정확한 `169209 → 169473`, `169469 → 169473` 전이를 허용한다. 기존 정규 ID와 subTest·시간·worker 한도를 유지한다.

읽기 전용 문맥 화면에서 평가 작업과 요청 수락·실제 추론·입력 잠금을 확인하고 실제 평가 대상 개요로 이동하여 동일한 요청의 잠금을 검증하도록 15행을 추가했다. 테스트 159,982행, 지원 7,956행, 레거시 1,550행의 합계 169,488행이며, 정확한 `169209 → 169488`, `169473 → 169488` 전이를 허용한다. 기존 정규 ID와 subTest·시간·worker 한도를 유지한다.

### #1390 대기 화면의 공개 추론 요약 검증

[#1390](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1390)의 기존 Native, Collaboration, CLI 및 Terminal PTY 사례에서 상관관계가 확인된 공개 요약 조각과 권위 있는 완료 요약, 실제 진행 관찰, 요청별 격리·종료 및 WebKit/Terminal 투영을 검증한다. 기준 `67ea702d`의 170,881행에서 130행을 추가하여 테스트 161,505행, 지원 7,956행, 레거시 1,550행의 합계 171,011행을 배정한다. 포괄 행 추가 승인에 따른 정확한 단조 예외는 `170881 → 171011`이다. 기존 정규 ID, subTest, 시간과 worker 한도는 유지한다.

### #1374 글 유형별 구조화 전체 개요 검증

[#1374](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1374)의 기존 Collaboration, CLI, workspace session resources, Terminal PTY 및 package boundary 사례에 세 조합의 필드 규칙과 작성·승인 범위, 실제 미충족과 TODO 결정, 조건부 정보, 구분 제목과 정확한 인용, 이전 형식 전환·복원, 양 편집기의 대상 선택 및 패키지 경계를 검증한다. 기준 `fc58163c`의 168,945행에 Collaboration 461행, CLI 63행, workspace 57행, Terminal 76행, package boundary 22행을 추가한 679행을 배정한다. 테스트 160,118행, 지원 7,956행, 레거시 1,550행의 합계는 169,624행이다. 기존 포괄 승인은 정확한 `168945 → 169624` 전이에 적용한다. #1372가 통합된 `7483b8f4`의 169,209행에 기존 679행과 평가 잠금 상태 검증 1행, 실제 작성 중 발견한 요청 크기 보완 및 다른 조합의 선택적 항목 작성 경계 검증 21행을 합하여 최종 169,910행으로 조정한다. 테스트 160,404행, 지원 7,956행, 레거시 1,550행의 합계다. 정확한 `169209 → 169910`, `169624 → 169910` 전이를 추가한다. 실제 주요 인물 누락 검증에서 동일 인용을 공유하는 서로 다른 행위자 문제의 분리·부분 해결에 45행, 첫 영향 실행의 Terminal 크기 전환 동기화 및 이전/구조화 상속 fixture 복원의 회귀 보완에 4행을 추가했다. 최종 테스트 160,453행, 지원 7,956행, 레거시 1,550행의 합계는 169,959행이다. `169209 → 169959`, `169910 → 169959` 전이를 추가한다. 두 번째 영향 실행에서 정규화된 작업 key와 평가 lease 정산 뒤 실제 동작 가능 시점을 검증하는 8행을 보완했다. 테스트 160,461행, 지원 7,956행, 레거시 1,550행의 합계는 최종 169,967행이며 `169209 → 169967`, `169959 → 169967` 전이를 추가한다. 최종 전체 패키지 실행에서 동일 모듈 census를 검사하는 기존 Artifacts·Git inspection·Controller·workspace 경계 사례 8개의 기준도 실제 536개 모듈에 맞추고 각 그래프 산정 계약의 내부 관계 3,352개, 3,294개 또는 3,209개를 검증한다. 상수 교정에는 추가 유효행이 없다. 정규 ID 2,544개, 각 subTest 상한 및 시간·worker 한도를 유지한다. 별도의 실제 macOS WebKit 모델 실사용 검증은 로컬에 기록한다.

#1371이 통합된 `e24d49a6`의 169,488행에 기존 #1374 검증 배정 758행 및 두 기능의 평가 화면·실제 편집 잠금·F9 반영 시점을 함께 검증하는 통합 보완 11행을 더한다. 테스트 160,751행, 지원 7,956행, 레거시 1,550행의 합계는 170,257행이다. 정확한 `169488 → 170257`, `169967 → 170257` 전이를 허용한다. 통합 후보의 모듈 census는 536개이며 각 기존 그래프의 내부 관계 3,362개, 3,304개 또는 3,219개를 검증한다. #1371과 #1374의 기존 정규 ID 2,544개, 각 subTest 상한 및 시간·worker 한도를 보존한다.

### #1377 History JSON 및 응답 메시지 조회

[#1377](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1377)은 기존 CLI 및 Terminal History 사례에 JSON 들여쓰기·원문 접근, 완료·부분 메시지 그룹, 서로 다른 item, 모호한 식별과 손상된 조각의 조회, 기존 원문 보존 및 상세 복귀 검증을 추가한다. 기준 `c2a4d3b3`의 170,257행에서 CLI 101행, Terminal 19행을 추가했다. 정규 테스트 160,871행, 지원 7,956행, 레거시 1,550행의 합계는 170,377행이다. 기존 포괄 행 승인은 정확한 `170257 → 170377` 전이에 적용한다. 첫 호스팅 영향 검증에서 요청 관찰 순서와 좁은 Terminal 행의 표시를 실제 계약에 맞춰 복구하는 CLI 2행, PTY 1행을 추가했다. 정규 테스트 160,874행, 지원 7,956행, 레거시 1,550행의 합계는 170,380행이며 `170257 → 170380`, `170377 → 170380` 전이를 추가한다. 정규 ID 2,544개, subTest 상한 및 시간·worker 한도를 유지한다.


#1377 재오픈 후 기존 CLI와 Terminal PTY 사례에 실제 전송 형식의 중첩 JSON, JSON 형태의 일반 작성 문자열 보존, 부분 JSON prefix의 정확한 연결과 미완성 토큰 보존, 단일 응답 원문 조회 및 조각 UI 제거 검증을 보완했다. 병합 기준 `690c9354`의 170,380행에서 CLI 22행 및 PTY 3행을 추가해 170,405행으로 계상한다. 정규 테스트 160,899행, 지원 7,956행, 레거시 1,550행이며 기존 포괄 승인에 따라 정확한 `170380 → 170405` 전이를 허용한다. 정규 ID 2,544개, subTest, 시간·worker 상한은 유지한다.


사용자의 추가 JSON 표시·의미 있는 History 행 제목 요청 및 첫 Codex 검토의 손상된 부분 JSON 회귀를 기존 두 사례에 보완했다. 직전 후보 `b6a6e46a` 170,405행에 CLI 26행과 PTY 2행을 추가해 170,433행(정규 테스트 160,927행, 지원 7,956행, 레거시 1,550행)을 계상한다. 정확한 `170380 → 170433`, `170405 → 170433` 전이를 허용하며 기존 ID 2,544개, subTest 및 시간·worker 상한을 유지한다.


사용자의 모델 입출력 목록 추가 요구에 따라 이전 통합 `6778bf14` 170,433행에서 기존 CLI 29행 및 PTY 14행을 보완했다. provider 모델 입출력과 실행 상태/호스트 증거의 방향·분할, inherited 또는 불확실한 지시/부분 조각, 원문과 기존 API/ordinal, 별도 실행 상세와 참조 및 복귀를 검증한다. 실제 유효행 합계 170,476행(정규 테스트 160,970행, 지원 7,956행, 레거시 1,550행)이며 기존 포괄 승인 아래 정확한 `170433 → 170476` 전이만 추가한다. 정규 ID 2,544개, subTest 및 시간·worker 상한을 유지한다.


### #1383 전체 개요 상세 필드 명세 및 명시적 결정 검증

[#1383](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1383)의 기존 Collaboration, CLI, workspace session resources, Terminal PTY, packaging boundary 사례에서 89개 필드 및 문서 생성의 일치, 의미 평가 규칙 전달, 정상·상한 요청, 범위 초과 확인과 정확한 인용·개정·작가 권한의 보존, 선택 기록 자체 충족과 의도적 미작성, 이전 평가 및 승인 복원, 패키지 데이터 포함을 검증한다. 기준 `d3e00279`의 170,476행에서 기존 포괄 행 승인에 따라 첫 후보에 405행을 배정했다. 첫 영향 실행에서 title fixture의 변수 이름과 실제 Terminal 필수 확인 상태 검사를 고치며 유효행 1개를 줄였다. 두 번째 영향 실행에서 기존 구조 작업 이력 보존과 신규 범위·미작성 확인 ID 재생성 방지를 독립 단언하는 1행을 추가했다. 최종 405행 증가, 정규 테스트 161,375행, 등록 지원 7,956행, 기존 보조 1,550행의 합계 170,881행이며 정확한 `170476 → 170881`, `170880 → 170881` 전이를 허용한다. 정규 2,544개 ID, 각 subTest 상한, 시간·worker 한도를 유지한다.

### #1391 최근 워크스페이스 로비

[#1391](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1391)의 기존 CLI, Terminal PTY, packaging boundary 및 예산 검증 사례에서 성공 진입 기록, 최대 10개 정렬·중복, 사용자별 재실행, 경로 재검증·복구, 넓고 좁은 로비의 직접 접근과 모듈 경계를 검증한다. 기준 `67ea702d`의 170,881행에서 기존 포괄 승인에 따라 정규 테스트 248행을 배정한다. 정규 테스트 161,623행, 등록 지원 7,956행, 기존 보조 1,550행의 합계 171,129행이며 정확한 `170881 → 171129` 전이만 허용한다. 기존 2,544개 정규 ID, 각 subTest 상한, 시간·worker 한도를 유지한다.

#1390이 병합된 기준 `7c5e6bb2`의 상한 171,011행에 본 이슈의 249개 정규 테스트 유효행(당초 248행 및 통합 전이 검증 1행)을 합산했다. 정규 테스트 161,754행, 등록 지원 7,956행, 기존 보조 1,550행의 합계 171,260행이다. 통합 후보는 정확한 `171011 → 171260`, `171129 → 171260` 전이를 추가로 허용한다.

### #1406 Plot 창작 대화와 참조 접근 검증

[#1406](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1406)의 기존 창작 대화, 참조 권한, CLI 및 Terminal, 모듈 경계와 예산 사례에 독립 GUIDE/REVIEW, 창작 선행 결정, 제안 처리 및 후속 검토, 직접 관련된 영향, 원문 전달 및 재사용 증거 검증을 추가한다. 기준 `1071e93f`의 171,260행에서 기존 포괄 행 승인에 따라 429행을 추가해 정규 테스트 162,118행, 등록 지원 8,021행, 기존 보조 1,550행의 합계 171,689행을 계상한다. 정확한 `171260 → 171689` 전이만 추가하고 정규 ID 2,544개, 기존 subTest, 시간 및 worker 상한을 유지한다.

첫 후보 `ed55ec23`의 실제 제공자 응답에서 일부 필드가 누락된 완료 평가가 거절된 것을 확인했다. 필수 판정 맵과 자료 부족 분기의 전송 스키마 검증을 보완해 41행을 추가한다. 정규 테스트 162,154행, 등록 지원 8,026행, 기존 보조 1,550행의 합계 171,730행이며 정확한 `171260 → 171730`, `171689 → 171730` 전이를 추가로 허용한다. 기존 사례 및 subTest, 시간과 worker 한도를 유지한다.

두 번째 후보 `14955b94`의 호스팅 영향 실행 20개 중 16개 통과, 2개 실패, 2개 오류를 관찰했다. 국소 작업 중 직접 편집과 지연된 응답 거절, 기존 판정의 정확한 원문 및 대상 식별, 실행 환경의 임시 경로, 닫힌 응답의 제안/작업 식별을 검증하도록 fixture를 보완했다. 대기 평가 취소와 작업 전환 후 다중 미완료 피드백의 보존·복원·선택 검증을 포함해 57행을 추가한다. 정규 테스트 162,210행, 등록 지원 8,027행, 기존 보조 1,550행의 합계 171,787행이며 정확한 `171260 → 171787`, `171730 → 171787` 전이를 추가한다. 기존 ID 2,544개, subTest 및 시간·worker 상한은 유지한다.

세 번째 후보 `4aa1c858`의 정규 빠른 재검증 3개 중 참조 권한과 CLI는 통과하고 창작 대화의 기존 활동 분류 단언은 실패했다. GUIDE/REVIEW 분리의 이력·판정 범위와 명시적 재개 동작을 확인하도록 단언을 조정하고, 24개 최근 제안 범위를 넘는 이전 미완료 피드백의 정확한 참조 유지 검증을 추가해 10행을 더 계상한다. 정규 테스트 162,220행, 등록 지원 8,027행, 기존 보조 1,550행의 합계 171,797행이며 정확한 `171260 → 171797`, `171787 → 171797` 전이를 추가한다. 기존 ID 및 subTest, 시간과 worker 한도를 유지한다.

네 번째 후보 `e780e8d3`의 단일 창작 대화 검증에서 작업 키의 기존 정규화 결과와 fixture 조회 값의 불일치가 확인됐다. 이를 수정하고 제한된 참조 구간의 출처·버전 표기, 상세 규칙 JSON의 실제 값, 동일 원문 전체 평가의 작업 해결 거절 및 명시적으로 재논의한 구조 전환을 단언해 22행을 추가한다. 정규 테스트 162,242행, 등록 지원 8,027행, 기존 보조 1,550행의 합계 171,819행이며 정확한 `171260 → 171819`, `171797 → 171819` 전이를 추가한다. 기존 ID 및 subTest, 시간과 worker 한도를 유지한다.

다섯 번째 후보 `3fa773a8`의 창작 대화 검증에서는 기존 작가 제외 결정이 있는 작성 작업의 변경 없는 응답으로 인해 독립적으로 검증된 필드 작성안까지 차단되는 문제가 확인됐다. 인용 없는 유지 응답의 실제 이전 작업 및 결정 보존, 필드 작성안 확인을 단언하도록 6행을 추가한다. 정규 테스트 162,248행, 등록 지원 8,027행, 기존 보조 1,550행의 합계 171,825행이며 정확한 `171260 → 171825`, `171819 → 171825` 전이를 추가한다. 기존 사례와 subTest, 시간 및 worker 한도를 유지한다.

여섯 번째 후보 `90a38790`의 창작 대화 검증에서 이력 참조의 새로운 선택적 작업 식별자를 기록하는 codec 단언 및 이전 체크포인트의 읽기 호환성을 보완했다. 5행 추가로 정규 테스트 162,253행, 등록 지원 8,027행, 기존 보조 1,550행의 합계 171,830행이며 정확한 `171260 → 171830`, `171825 → 171830` 전이를 추가한다. 기존 ID, subTest, 시간 및 worker 상한을 유지한다.

### #1305 화면과 Advice 대기 상태 검증

[#1305](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1305)의 기존 PTY 사례에서 세션 생성과 전환, 전체 개요와 문서 열기, Advice의 최초 요청과 경고 뒤 재개를 실제 화면에서 검증한다. 작업 실행을 멈춘 동안 작업명과 대기 표시를 확인한 뒤 게이트를 열어 다음 화면과 터미널 복원을 검사한다. 화면 검사에서 최신 대체 화면을 재생하고, 세션 카드 두 개 중 예상한 카드로 진입한다. 기준 `a4332228`의 164,039행에서 108행을 배정한다. 테스트 154,641행, 지원 7,956행, 레거시 1,550행의 합계는 164,147행이다. 이전 후보의 164,144행과 164,148행을 검증한 기록을 보존한다. 이 배정에 필요한 `164039 → 164147` 전이와 이전 전이 `164039 → 164144`, `164039 → 164148`, `164144 → 164148`을 허용한다. 정규 사례, subTest, 시간과 worker 한도는 기존 값을 사용한다.

같은 [#1305](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1305)의 진행 오버레이를 검증한다. 기존 PTY에서 작업 전후 바탕 화면, 44×7셀 및 32×6셀 테두리, 움직이는 진행 구간과 종료 복원을 확인한다. 기준 `f49ef50e`의 164,147행에서 33행을 배정한다. 테스트 154,674행, 지원 7,956행, 레거시 1,550행의 합계는 164,180행이다. 최초 후보는 164,172행이었다. 진행 다이얼로그가 닫힌 현재 화면을 기다리는 검사로 8행을 추가했다. 정확한 `164147 → 164180`, `164147 → 164172`, `164172 → 164180` 전이를 보존한다. 메뉴 테두리 변경이 병합된 기준 `71edf7c0`의 164,203행에 같은 33행을 배정한다. 테스트 154,730행, 지원 7,956행, 레거시 1,550행의 합계는 164,236행이므로 `164203 → 164236` 전이를 허용한다. 정규 ID, subTest, 시간과 worker 한도는 유지한다.

### #1300 터미널 편집기 패널과 마우스 입력 검증

[#1300](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1300)의 기존 PTY와 호스트·디코더 사례에 그룹별 문서 전환, 패딩 클릭, 드래그 취소, 작은 화면의 Advice와 종료 복원을 추가했다. 한 줄 메뉴와 패널을 같이 연 상태에서 창 크기가 바뀌면 입력한 키를 새 메뉴에 한 번 전달하고 이전 좌표를 버리는지 확인한다. 기존 모듈 경계와 배포 파일 검사도 새 편집기 모듈을 포함한다. 두 테마에서 기본·활성 메뉴 제목, 선택·비선택 행, 양쪽 테두리와 팝업 하단의 색과 굵기를 확인한다. 넓은 Advice 메뉴를 처음 열 때 Light·Dark와 무색상에서 각각의 포커스 표식을 확인하고, Tab을 누르면 다음 항목으로 이동하는지도 검사한다. 테스트 154,533행, 지원 7,956행, 레거시 1,550행의 합계는 164,039행이다. 기준 `13677ab5`의 163,794행에서 245행을 배정한다. 이전 후보 `50522e78`, `a579c815`, `a0b568d2`와 `7ff13a4c`에서 늘어난 테스트 행은 각각 70행, 33행, 11행과 8행이다. 정규 사례 2,544개와 기존 subTest·시간·worker 한도를 유지한다.

### #1297 편집기 내 Advice와 세션 진입 검증

[#1297](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1297)은 기존 PTY·브리지·패키징 사례에서 세션 진입 시 전체 개요 포커스, 중첩된 참고 파일 선택, 저장본 범위, 단축키와 터미널 복원을 검사한다. 새 Advice 모듈을 포함한 실제 import 그래프도 기존 계약 사례에서 검증한다. 테스트 154,288행, 지원 7,956행, 레거시 1,550행의 합계는 163,794행이다. `d61be464`의 상한 163,719행에서 이 변경에 필요한 75행만 배정한다. 정규 테스트 수는 2,544개다.

### #1295 현재 화면 Selector와 Advice 조작 검증

[#1295](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1295)의 기존 PTY 사례에서 Documents·File·Tools 팝업을 열고 닫을 때 같은 화면과 입력 상태를 유지하는지 검사한다. 로비에서 한글 세션명 입력 후 취소하거나 F9로 생성하는 경로와 Advice 단축키도 확인한다. 테스트 154,213행, 지원 7,956행, 레거시 1,550행의 합계는 163,719행이다. 현재 main `9edd6883`의 실측 163,676행보다 43행 증가했다. 기존 상한의 `163676 → 163719` 전이만 허용하며 정규 2,544개 ID와 subTest·시간·worker 한도를 보존한다.

## 테스트 예산 정책 Case의 시간 판정 — 2026-11-16

사용자는 전체 테스트 시간에 큰 지장이 없다면 테스트 예산 정책 검증의 개별 증가를 허용하고,
Story runtime 기능 검증과 구분해 관대한 정책으로 다루도록 지시했다.
당시 확인된 최초 대상은 `tests.test_suite_budget.SuiteBudgetTests.test_new_id_increased_subtests_and_relaxed_time_are_rejected`이다.
이 Case의 개별 method·1:1 시간 증가만으로 Story runtime 회귀나 전달 실패로 판정하지 않는다.
증가 원인과 원자료는 계속 기록하고, 전체 실행 시간에 유의미한 실제 영향이 없는지 확인한다.
기존 기능·negative·Case/subTest·시간/worker 상한은 보존하고 기존 전체 시간 비교 기준을 늘리지 않는다.
Story runtime 기능 Case에는 이 예외를 적용하지 않는다. 전체 시간에 유의미한 실제 회귀가 있으면 실패로 판단한다.
이 결정에 따라 이 Case만을 위한 후속 digest memo 실험은 철회하고 원래 #1027 source 배정을 유지한다.
실험의 측정·실패·취소 이력은 [#1027](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1027#구현-계획)에 보존한다.

## 개발 정책 검증의 시간 판정 확대 — 2026-11-19

사용자는 공개 API·패키지 경계 같은 개발 정책 검증에도
“개발 정책 검증도 전체 영향이 미미하면 허용”하는 기준을 적용하도록 승인했다.
공개 API의 signature·type hint·export, 모듈 의존 방향·패키지 구조 등
개발 정책 자체를 검증하는 Case는 필요한 추가 검증의 실제 비용을 기록하고,
전체 실행 영향이 미미하면 개별 증가만으로 전달 실패로 판단하지 않는다.
이 기준은 이후 관련 이슈에도 적용하며 같은 범위의 승인을 반복 요청하지 않는다.

Case의 실제 검증 목적을 기준으로 적용하고 파일명·클래스명만으로 자동 면제하지 않는다.
Story runtime, CLI, I/O, 프로세스·자원 수명의 기능·오류·상태 전이를 검증하는
Case에는 이 기준을 확대하지 않는다. 그 기능의 실제 성능 회귀는 계속 실패로 판단한다.
기존 Case·시나리오·negative·subTest·시간·worker 상한을 유지하고,
원자료·증가 원인·실제 추가 작업·전체 영향과 적용 범위를 공개한다.
전체 실행에 유의미한 실제 회귀가 있으면 실패이며, 개별 증가를 다른 감소와 상쇄하지 않는다.

첫 확대 적용은 #1048의 기존 공개 API 검증
`tests.test_rag_module_and_packaging_boundary.RagModuleBoundaryTests.test_supported_module_surfaces_do_not_expand_the_root_facade`이다.
고정 80개 선택의 전후 정상 3회에서 중앙값은 1.262073→5.851829ms(+4.589756ms)이며,
추가 reflection 검증의 실제 비용을 인정한다. 전체 영향이 미미한 개발 정책 검증으로
허용하되, 이 관측을 다른 Story runtime 메서드 문의나 전체 성능 통과에 전용하지 않는다.

## #1022의 Lead 공통 fixture 분리 소스 배정

사용자의 행 추가 포괄 승인을 이 전달에 적용한다. 기준 main
`16c93d236373e44f841675dc2cc6c26f14a95dbe`의 raw148885/support1785/legacy1550,
총152220행에서, 기존 50개 선언의 본문1469행을 네 실제 fixture owner로 한 번씩 옮긴다.
실제 이동·import 이관은 raw-1210/support+1640으로 +430행이고,
기존 예산 정책 Case의 필수 전이 검증15행을 더해 raw147690/support3425/legacy1550,
총152665행(+445)과 정확한 source-only `152220→152665` 예외를 계상한다.
초기152661행 이후 기존 소비자의 accounting import와 옛 peer-export 참조를
실제 owner에 연결하는 필수 import4행을 복원했다. 기존 오류 Case를 삭제하거나
import를 비정상 압축하지 않으며 사용자 포괄 승인을 이 정확한 비용에 적용한다.
generic guard11행과 기존 정책 도구 소비자5행은 기존 counter scope 밖의 물리 비용으로
별도 공개하며, 그곳으로 assertion이나 시나리오를 옮겨 소스를 공제하지 않는다.

양쪽 schema1·2544개 ID·cap합8690·완전한 cap-map 동등성과 digest
`d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335`,
18000/3600초를 함께 요구하고 모든 기존 전이·negative·역사 receipt를 유지한다.
과거 미적용 `151431→151651` 제안이나 예약2행을 현재 배정에 더하지 않는다.
새 Case/scenario/subTest·ID 이동·실행 순서·profile·시간/worker 상한 변경은 없다.
timing weight registry는394 group이며, 유지되는 Matrix class pool13440µs와 구분한다.
정책 Case의 개별 시간 판정은 위 사용자 전체 영향 조건을 적용하고 Story runtime 기능
Case의 실제 회귀에 확대하지 않는다. 실제 실행·성능·전체 CI는 별도로 검증한다.

## #1028의 Lead 입력 자료·영속 근거 분리 소스 배정

#1027을 통합한 main `e61b70a0d6985fe62316bb02fb478864616a2d75`의 152,138행을 기준으로
사용자의 행 추가 포괄 승인을 적용한다. 실제 raw 148,806→148,885(+79), support 1,782→1,785(+3),
legacy 1,550행 유지로 총 152,220행(+82)과 정확한 152,138→152,220 monotonic 예외를 기록한다.
raw 비용은 기존 Matrix 클래스·전용 factory 이동의 header/공유 불변 상수 16행, 도메인 docstring 1행,
잔여 Runtime Case의 실제 owner import 1행, 기존 graph Case의 세 owner 검증 40행,
기존 패키징 registry 3행, 기존 예산 정책 Case의 정확 전이·neighbor·복구 검증 18행이다.
support 3행은 기존 ID receipt의 이전 digest·sentinel·stage 전이이며 generic runner 전체를 새로 청구하지 않는다.
기존 Matrix 2개 Case·24개 정적 assertion·cap 60/4, Runtime 10개 Case의 입력·부정·MRO·자원 수명을 보존한다.
전체 2,544개 Case/cap 8,690, 18,000/3,600초와 최대 4 worker는 유지한다.
실제 소스/receipt·동일 production 오류의 RED/GREEN·정상 시간·최종 전체 CI는 PR에서 확인한다.
예산 정책 Case의 개별 시간은 위 사용자 결정의 전체 영향 기준으로 판단하며 Story runtime에 확장하지 않는다.

## #1027의 추천 준비 권한·투영 분리 소스 배정

#1021을 통합한 main `b7061d17229aa7a61d2b85fd689a7792262a1073`의 152,064행을 기준으로
사용자가 승인한 #1027 한정 +74행을 적용해 상한을 152,138행으로 둔다.
raw 148,741/support 1,773/legacy 1,550에서 raw +65/support +9를 배정하며 legacy는 유지한다.
기존 두 Case의 whole-class 1:1 이동과 실제 공개 경계·descriptor·packaging·기존 정책 Case 및
strict ID 이동 검증 비용이다. 기존 본문·assertion·negative·MRO·자원 수명은 보존한다.
일반 도구 `tests/suite_budget.py`의 ordinary +16행은 위 산정 상한과 별도로 공개한 비용이다.
Case·subTest·18,000/3,600초 시간·최대 4 worker 한도는 늘리지 않는다.
기존 checkpoint dict/2·3·4tuple/None 계약과 raw hash·receipt·fresh strict remap 검증을 유지한다.
승인 범위와 구체 비용은 [#1027](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1027#구현-계획)에 기록한다.
#1022·#1034·#1035의 비용으로 재사용하지 않으며 아래 배정은 각 통합 시점의 이력이다.

## #1021의 영속 결과 확정 분리 소스 배정

#998이 통합된 main8e730b3e의151,686행을 기준으로 사용자 승인 +378행을 적용해 상한을152,064행으로 둔다. raw148,652/support1,484/legacy1,550에서 raw +89/support +289를 배정하며 legacy 파일 변경·삭제의 차감은 사용하지 않는다. #998과 앞선 배정은 해당 단계의 이력으로 유지한다.

raw 배정은 네Case·비수집 fixture의 header/import/class46행, 패키징1행, adapter 소비자 import4행, 기존 정책Case의 정확 전이·neighbor 검증14행, 기존 graphCase의 실제 owner20개와 incoming 등24행이다. support는 이동 receipt3행, 새 등록 fixture 전체277행(seed222+실제 import34+header2+공유 adapter19), 새 checkpoint9행이다. 원본Case·helper의 body/docstring·assertion·입력은 보존한다. 새 domain모듈에 필요한 json import1행은 이 PR에서 새로 작성한 module 설명 docstring1행에 배정된 비용으로 충당하며 총량을 늘리지 않는다.

기존 네Case를1:1로 옮겨 전체2,544Case·cap합8,690을 유지한다. hosted162개는 method ID 수이며 실제 클래스 분포는22→25로 바뀐다. 이를 metadata와 audit digest에 반영하고 동일162개 method의 ID 전이, class/mixed/LPT 알고리즘과 원래 weight 총량, 162-v7 정책명·최대4동시worker 및18,000/3,600초 한도를 유지한다. 추정 weight를 실측값으로 바꾸거나 Case.__module__을 위조하지 않는다.

`historical_feedback_caps`의 기존 옵션·default dict·2tuple·3tuple 동작과 None checkpoint 의미를 보존한다. 새 `with_finalization_base=False`를 명시적으로 요청할 때만 legacy/ce/52/현재2823 checkpoint의4tuple을 제공하며, 새 정책Case는 세 옵션을 모두 요청한다. 현재 map은 fresh reverse-stage 및 실제 hash 검증으로 복원한다. Legacy의 기존 expected-map과 current cap이 다른 경우만 hash 전에 False를 반환한다. 기존 digest·전체 return과 새4hash·freshreceipt는 그대로이며, 지원되는 불변 JSON budget의 거절 결과를 보존한다. 52를 현재2823으로 재라벨하거나 캐시·힌트로 권한 검증을 생략하지 않는다. 범용 `suite_budget.py`의 새 전이16행과 legacy cap-equality 조기 거절2행(합18행)은 기존 범용 계상 경계 밖의 실제 코드로 별도 기록하며 테스트 내용을 제외 도구로 옮기지 않는다.

빠른 개발 검증은 새 owner의 기존 네Case로 시작하고 budget·두 graph를 더한 같은7Case의 정상 전후3회로 넓힌다. 실제 production 진단 복원값을 비우는 동일한 오류를 before/after 기존 assertion의 RED/GREEN으로 확인한다. import/collection·Case·전체CLI·진단을 구분하고 양의 차이·실패·취소를 보존한다. 최종 head의 전체 CI와 source·실제 checkout·162child 종료·reconciliation을 검증하며 기존 baseline을 새 source에서 실행했다고 표시하지 않는다.

## #998의 공급자 계약 소유자 분리 소스 배정

사용자 대화의 `승인`과 [#998 승인 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/998#issuecomment-6872085271)에 따라 이 이슈 source **+170행**만 정확한 **151516→151686** 전이에 적용한다. #1021의 별도378행이나 미승인 #1022 배정과 합산하지 않는다. 이후 다른 main에서 적용하면 실제 source·cap·역사 checkpoint 비용을 다시 확인하며 자동 증액하지 않는다.

선행 #1020 통합 main `65ad7c27`의 raw148525 + 등록 support1441 + legacy1550에서, 기존 두 Case의 전체1:1 이동과 필수 경계·정책 검증을 위해 **raw+127/support+43**을 배정한다. 구성은 test layout·support50, 중복을 제외한 import5, 새 graph 계약85·기존 기대 set3, packaging5, 이동·정책22행이다. 새 support36행에는 기존 raw helper33행을 중복 없이 한 번 이동하며 legacy1550을 절감하지 않는다. 실제 최종 counter는 raw148652 + support1484 + legacy1550 =151686을 넘지 않아야 한다.

기존2544개 ID 중 원본 schema95행·response146행 두 Case만1:1 이동하며 cap0/4 및 전체 cap합8690, schema1,18000/3600초, worker profile/상한을 유지한다. 정확한 이전 cap52d0575e…→새 cap2823d24a… 전이와 닫힌 source receipt를 검증한다. stage/hash·default API·기존 opt-in2값과 원래 모든 부정 입력을 보존하고, 새 before998 checkpoint는 명시적 opt-in3값으로만 제공한다. 범용 `suite_budget.py`의 승인 전이 guard16행과 legacy 예외 호출부의 필요조건 guard6행은 기존 범용 도구 계상 범위 밖으로 실제 비용을 별도 공개하며 테스트 내용을 그 도구로 옮기지 않는다. 검증된 JSONBudget의 source-pair·schema·시간 필요조건을 기존 비교식 그대로 먼저 확인하고, 후보는 원문이 보존된 전체 권한 검사를 거친다. 실패한 cap 타입 순회13행은 제거하며 정상 cold 선택3회에서 재현한 지연은 기록으로 보존한다.

실제 factoring 함수와 설명 공유 함수를 해당 도메인 소유자로 이동하고 기존 공개 경로를 유지한다. 새 graph edge1행은 이번 PR의 신규 testmodule docstring1행만 제거해 상쇄한다. 기존 도메인 import의 header 이동은 원래 준비 단계의 보존이며, 인위적 warmup·clock 변경 없이 import/collection·Case·전체 CLI 비용을 함께 기록하고 동일 cold 선택과 최종 전체 검증을 다시 수행한다.

카탈로그의 빠른 첫 검증은 기존 selected-material Case의 literal `input_source_id` deep equality이며 전체 catalog·typed decode·비JSON 복구·giant의 확대를 대신하지 않는다. 같은 source 결함의 실제 RED/GREEN·최종 source의 정상 전체 CI·각 메서드/원본합산/전체 시간과 source/cap/graph/packaging을 검증한다. 이 배정은 기능·외부 format·저장 의미 변경이나 실제 성능 회귀를 허용하지 않는다. 실제 source/행 형식이 계획을 넘으면 검증 삭제·누락·임의 증액 없이 재계획한다.

## #1005의 세션 소스 Workspace 분리 소스 배정

사용자가 승인한 #1005 소스 +25행만 정확한 **151431→151456** 전이에 적용한다.
선행 #1004 통합 main `7c9d930d`의 raw148445 + 청구 support1436 +
미확인 legacy1550 =151431에서, 새 모듈·패키징 검증9행과 기존 예산 정책
Case 검증15행·기존 historical ceiling 복원1행을 더해 실측 raw148470을 청구한다.
같은 2544개 전체 cap mapping과 digest, schema1, 18000/3600초가 일치해야
소스 전이만 허용한다. 인접한 기준·상한이나 schema·시간·ID/subTest 변경은 거절한다.
기존 준비·assertion·부정·fixture 수명과 worker/profile/weight/receipt는 유지한다.
이미 소비한 #1004 예약2행은 다시 더하지 않는다. 별도 승인 #1020의 +60행과
미승인 #1022 배정은 이 전이에 전용하지 않는다. 실제 추가량이25행을 넘으면
추가 권한을 추정하지 않고 범위와 비용을 다시 확인한다.

## #1020의 협업 결과 게시 분리 소스 배정

사용자가 별도로 승인한 #1020 소스 +60행만 현재 main `a1fba1a3`의
**151456→151516** 전이에 적용한다. 원 승인 기준151431→151491의 증가량60을
#1005의 별도 승인25행이 이미 반영된 기준에 적용하며, 예약2행이나 다른 이슈의
배정을 더하지 않는다. raw148470 + 청구 support1436 + 미확인 legacy1550에서
기존4개 Case의 실제 이동·준비 코드와 불필요 import 제거21행, 패키징 검증1행,
모듈 경계 검증15행, 기존 예산 정책 Case 검증18행, ID 이동 검증·역투영 결과
공유 support5행으로 raw148525 + support1441 + legacy1550 =151516을 청구한다.

2544개 ID와 subTest 상한 합8690은 유지한다. 실제4개 Case만 1:1 이동하며
전체 cap-map digest는 `ce4382b4bac0778363a7ea7ca90c5c81be63c89077b23abcc4dedbbc170167d9`에서
`52d0575e721cf829d7ca7cc0409cd28861ac1db33b587b684d4611aff6df728c`로 바뀐다.
이 정확한 소스 전이와 폐쇄된4개 ID 이동, schema1 및 18000/3600초가 모두
일치해야 허용한다. 인접 기준·상한, 소스만 증가한 동일 최종 ID 구성,
누락·추가 ID, cap·기존 이동 이력·schema·시간 변경은 거절한다.
크기·cap 합·서로 다른 key의 필요조건으로 명백히 틀린 구성을 먼저 거절하고,
같은 호출에서 이미 계산한 전체 digest를 재사용한다. 실제 이동 결과의 독립 hash·전체 일치와 매번 읽는
영수증 파일의 무결성 검사는 유지하며, 사전 계산 값 자체에 승인 권한을 주지 않는다.
Fixture 준비는 기존 역방향 검증에서 확인한 legacy·게시 전 cap-map을 함께 받아
중복 파일 해석만 공유한다. Case 준비2행 감소와 support2행 증가를 모두 위 비용에 계상한다.
예산 Case의 실제 전체 collection은 기존 fresh census로 준비한다. Runner는 이
원래 객체를 실행 결과의 수명 안에서 공개 API로 전달하며, Case는 같은 partition
검증에 재사용한다. 전달이 없는 실행은 기존 discovery를 수행한다. 전역 cache나
테스트 내용의 도구 이관 없이 중복 구성만 제거하고, full/subset provenance와
원래 객체·fixture·정리 수명 및 모든 assertion을 유지한다.
기존 Case·assertion·부정 입력·fixture 수명, weight와 실행 정책 및 worker 한도는
유지한다. 클래스 분리에 따른 기존 hosted 대상162개의 재분할은 각 소스의
고정 manifest로 검증한다. 실제 추가량이60행을 넘으면 범위와 근거를 다시
확인하며, #1022의 미승인 배정이나 다른 이슈의 승인량을 전용하지 않는다.

## Maintainer-approved source allocation

Issue #881 permits the exact source-ceiling transition from **142474 to 142604** under
the maintainer's authorization to exceed the test budget when needed. Current-main
changes consumed 431 counted lines of headroom while the provider-schema development
harness still requires all its checks. The allocation covers the 107-line collision,
19 added policy-regression lines, and four net policy-helper lines: 142600 raw lines
plus four charged helper lines. No helper growth is excluded from this accounting.

This source-only transition requires unchanged sequential and per-shard time ceilings
and an identical complete subtest-cap mapping. It preserves the separate #872 time
transition. Other source-ceiling increases remain rejected; test IDs, subtest caps,
runtime behavior, and workflow limits are unchanged.

### Issue #894의 소스 배정

사용자의 필요시 테스트 예산 초과 허용을 이번의 정확한 **142604→142887** 전환에
적용한다. 기준 raw142556에 그룹·계약 및 graph 기대 검증317행과 정책 회귀8행을 더하면
raw142881이다. 기존 #881 helper4행과 이번 정책 helper2행도 청구하여 최종 비용은
142887이다. 기존 effective 여유44행을 사용한 뒤 ceiling 순증은283행이다.

새 전환은 기존 18000/3600초와 전체 subTest mapping이 동일할 때만 허용한다.
기존 #881 소스·#872 시간 전환을 보존하고 다른 증가는 계속 거절한다. 기존
2527개 ID와 Whole Front의 모든 기존 assert를 유지한다. 소스 비용은 정적으로
실측했으며 실행 시간·통과 여부는 정확한 소스의 영향 테스트와 전체 CI로 검증한다.

#895의 실행 엔진 회귀에는 기존 사용자의 필요시 예산 확대 허용을 정확한
**142887→143443** 전환에 적용한다. 부모 PR의 누적 비교 **142604→143443**도
명시적으로 허용하며, 다른 소스 증가는 계속 거절한다. 기존 raw142881에 실행·교정·
인증 회귀541행과 정책 회귀13행을 더해 raw143435가 된다. 기존 helper6행과 이번
정책 helper2행까지 청구한 최종 비용은143443이며 추가 여유는 없다. 기존 사례를
삭제·압축하지 않고 qualified READ 무효화와 실제 리비전 갱신도 검증한다. 두 전환은
전체 test ID·subTest mapping과 18000/3600초가 동일할 때만 인정한다.

### #897의 관측·사용량 회귀 소스 배정

사용자의 필요시 테스트 예산 초과 허용을 **145817→146667**과 부모 PR의
main 기준 **142604→146667**에 정확히 적용한다. 당시 정의와 실제 binding,
제출 불확실성, 누적 usage·footer·codec·전체 그룹 비교를 기존 사례에서 검증하기 위한
배정이다. 기존 raw144946에 최초 후보715행·정책 회귀11행, 리뷰 회귀와 fixture
보완79행·owner-only 경계2행·저장·계측 및 호출 전 거절 회귀35행·비공개 표시 검증2행을 더하면 raw145790이다. 기존 청구 helper871행에
native-history/export fixture4행과 정책 helper2행을 더한877행까지 청구하여
최종 비용은 **146667**, 추가 여유는 없다. 정식 런타임 AST 그래프는 `TYPE_CHECKING`을 제외한166모듈/756간선이며,
추가된 UI→공개 domain facade 의존성을 포함한다. 그래프 수치 기대의 교체는 소스 순증0이다.

Root가 원본/후보 SHA, Python3.11 정적컴파일, 기존 동기·비동기 ID와
subTest 호출 AST, 원래 Front 원문 보존을 확인한다. 기존 추천 결과·요청의 인접성과
실패 trace 게시, 전체 감사·공개 projection의 구분은 기존 ID의 assertion으로 검증한다.
정적 증거와 실패한 최초 CI는 새 소스의 실행 통과나 시간을 대신하지 않는다.
기존2527 ID·전체 subTest mapping·18000/3600초와 원래 Front 사례를 유지한다.
기존 #881/#894/#895/#896 소스와 #872 시간 전환은 보존하고 다른 증가는 거절한다.
이 배정은 신규 native 호출예산이나 quarantine 상태를 바꾸지 않는다.

### #898의 최종 실제 검증 소스 배정

사용자의 필요시 테스트 소스 예산 확대 허용을 정확한 **146667→146829**와
부모 PR의 main 기준 **142604→146829**에 적용한다. 두 원래 입력을 별도 대화에서
검증하는 단일 활성 도구 757행이 기존 608행을 대체하므로 helper 순증은149행이다.
기존 도구·닫힌 실행 허가·실제 증거는 보존하며 새 실행 도구로 재사용하지 않는다.
raw145790에 기존 ID의 좁은 전환/인접값 거절 검증11행을 더한 raw145801,
기존 비도구 helper269행·활성 도구757행·이번 정책 helper2행을 합쳐
정확히146829행을 청구한다. 별도 동시 유지 도구라면 source 전체를 추가 청구한다.

기존2527개 ID·전체 subTest mapping·18000/3600초·제품의 task당12회 한도는
유지한다. 기존 승인 전환과 #872 시간 전환을 보존하고 다른 소스 증가는 거절한다.
이 배정은 실제 Provider 호출 승인이나 큐 예외가 아니다. 기존40/40·격리4건과
종료된 #894/#896 실행 허가는 보존하고, #898의 검토된 소스/도구/설정에 묶인 새
유한 캠페인 승인 전에는 호출하지 않는다. 호출/시간/프로세스 경계만 강제할 때는
토큰·금액·미사용 출력 인자의 실효 상한을 관측됐다고 보고하지 않는다.

## Verification rule

### #896의 검증 후보 소스 배정

사용자의 필요시 소스 예산 확대 허용을 #896의 현재 검증 후보에 한정하여
정확한 **143443→145817**, 부모 누적 **142604→145817** 전환에 적용한다.
기준 raw143435에 기존 ID의 wire·native·Phase 회귀1498행과 정책 회귀13행을
더한 raw144946, 기존 helper8행·새 fixture helper253행·비공개 실제 검증 도구
helper608행·정책 helper2행을 모두 청구한 helper871행의 합계145817이다.
중첩 fixture의 cleanup은 실제 실행 중인 바깥 테스트에 등록하여 감사·자원 정리를 보존한다.
비공개 검증 도구도 비용에서 제외하지 않는다. 이 수치는 현재 검증 후보의 배정이며
CI나 최종 검토에서 추가 변경이 생기면 비용을 다시 정확히 실측한다.

18000/3600초·전체 ID·subTest mapping과 완료된 #881/#894/#895 전환은 유지한다.
인접한 임의 수치나 시간·ID 변경은 기존 gate와 추가 정책 회귀로 거절한다.
이 배정은 실제 Provider 실행이나 큐 예외의 허가가 아니다.


### #904의 최소 연속성·사후 관측 회귀 소스 배정

사용자의 필요시 테스트 소스 예산 확대 허용을 정확한 **146829→147338** 전환에
적용한다. 최신 main의 raw145796에서508행을 더한 **raw146304**, 기존 청구 helper1028행에
실제 owned native-history fixture5행과 이번 monotonic 정책 helper1행을 더한
**helper1034행**으로 총147338행을 계수했다. 정상2회·재선택3회·사후 관측 불가를
재요청하지 않는3회·명확한 모순의 복구4회·READ 입력 계보5회와 진단 표시를
기존 정규 ID에서 검증한다. 원본 자료와 앞선 검증 도구의 비용/닫힌 실행 허가는
그대로 보존하며 새 실제 Provider 호출을 승인하지 않는다. 기존2527개 ID와 전체
subTest cap,18000/3600초 한도,Whole Front 타임아웃 즉시 중단 원칙은 유지한다.
이 정확한 소스 전환만 허용하고 인접값·다른 임의 증가는 계속 거절한다.

### Provider schema changes

Changes to schema producers, native projection, or pattern syntax must check the final
provider-facing schema with the development harness documented in
[Native schema regex compatibility](docs/design/provider-regex-compatibility.md).
Existing canonical schema-export tests enforce the documented provider subset and the
supported regex grammar. This checker stays in development code; normal provider calls
do not run a syntax scan. Count its helper source in the effective test-source budget.

Before accepting such a change, also record an actual local call through the configured
provider with the final runtime-generated schema. Retain the exact source revision,
provider/CLI/model/settings, schema hash, native response or error, typed outcome, attempted
call count and process cleanup. A fake response, smaller substitute schema, Python regex
compilation, or an offline harness pass does not establish native acceptance. Preserve
failed calls and incomplete outcomes as verification gaps. Keep credential-bearing checks
outside the canonical deterministic suite and ordinary CI.

### #838의 직접 1차 검토·단계 배정 회귀 소스 배정

사용자의 필요시 테스트 소스 예산 확대 허용을 정확한 **147338→148667**
전환에 적용한다. 최신 main 통합을 포함한 실제 배정은 다음과 같다.

| 소스 구분 | 청구 행 수 |
| --- | ---: |
| `tests/test*.py`의 비어 있지 않은 비주석 행 | 147519 |
| 승인된 fixture·실제 검증 helper | 1148 |
| 전체 상한 | 148667 |

여유는 추가하지 않는다. helper1148행은 기존1034행, 이번 전환 정책1행,
실제 native 도구819행이 기존757행을 대체하는 순증62행과 공유 fixed-business fixture42행과 명시적 typed-root selector9행을 포함한다.
배정148455 이후131행은 기존 W의 현재 SELECT→GEN 검증 정렬134행과
기존 correction fixture의 두 SELECT 호출 정렬에서 줄어든3행이다.
그 뒤 SOURCE-only fixture57행을 추가했다. 이는 현재 compiler의 typed business
owner만 선언하는 test-owned BoundCallFactory 조합이며, 원래 decoder·검증·task·
한도와 기본6회 source/6+7회 예산 거절을 유지한다. SELECT 완료나 별도
권한을 꾸미지 않고, 기존 후속 작업 입력 fixture의 실제5회 기록을 보존한다.
SOURCE 조합을 공유 helper로 이동하며 raw34행을 줄이고 helper42행을
청구하여 순증8행을 더했다. 같은 owner 집합은 post-selection 회복 unit에도
사용한다. 이 unit은 SELECT 완료를 주장하지 않고 기존 cap2·두 provider·
실패/finalizer 검증을 보존한다.
현재 GEN의 실제 owner.logical_root를 선택하는 정렬에서 raw2행·helper9행을
추가했다. 기존 값·부정 입력·모든 같은-root partition과 미지정 default 경로는
유지하며 opaque identity 문자열의 호환 해석을 추가하지 않는다.
전체 family의 canonical census와 실제 각 선택 GEN의 strict·바인딩·바이트
경계·부정 사례를 유지한다. 2527개 ID, ID별 subTest 상한,18000/3600초,
worker·정리·권한 검증은 변경하지 않는다.

재생의 정확한 owner 순서·동일한 compilation·Two Phase 보존 검사와
업무 owner census 및 기존 단일 국면 fixture 정렬에 정확히 5행을 더했다.

이 소스 배정은 새 provider 실행이나 큐 예외를 부여하지 않는다. #838의 필요한
실제 호출·테스트에 대한 별도 사용자 허가와 source-bound admission을 따른다.
원래40/40·격리4건과 닫힌 #894/#896/#898 허가는 보존한다. 같은 운영 소스의
기존 실제 검증을 재사용할 때는 코드·설정·도구·환경의 동일성을 명시한다.
실제 품질·사용자 비교 평가 #806은 사후평가 Backlog로 유지한다.

#### 최신 main 합류 후 시간 복구 소스 정산

기존 사용자의 필요시 테스트 예산 확대 허용을 #914 합류 후 확인한 정확한
**147338→148715** 및 **148667→148715** 소스 전환에 적용한다.
위148667 배정은 시간 복구 전 기록이며 당시 상한은148715였다.
현재 상한은 아래 실패 위치 진단 배정의148783이다.
#914의 기존 테스트67행을 합치고, 이번에 불필요해진 구현 변조 기대32행을
제거하면 기존 청구분보다35행 많다. 시나리오를 삭제하거나 형식만 압축해
이 합류 비용을 숨기지 않는다.

| 소스 구분 | 청구 행 수 |
| --- | ---: |
| `tests/test*.py`의 비어 있지 않은 비주석 행 | 147565 |
| 기존 승인 helper1148행과 새 전환 정책2행 | 1150 |
| 앞선 합류 정산 상한 | 148715 |

새 경계 회귀11행도 기존 정규 ID에 청구했다. 기존148667보다 정확히48행
증가하며 추가 여유는 없다. 이전147338→148667 전환과 다른 승인 이력은
보존한다. 두 새 전환은 전체 ID/subTest mapping과18000/3600초가 동일할
때만 허용하며 각 base와 ceiling의 인접값은 거절한다. 런타임·스키마·
Whole Front 사례·worker·정리·권한 조건은 변경하지 않는다.

#### 인증 복구 진단과 긴 작업의 시작 순서

기존 사용자의 필요시 테스트 소스 예산 확대 허용을 정확한
**147338→148747** 및 **148715→148747** 전환에 적용한다.
인증 복구의 원래 실패·120초 대기·phase plan·호출 수·assertion을 유지하며,
실패할 때만 준비 상태와 script cursor·남은 control·단계의 안전한 진단을
note로 남긴다. 추출 오류는 타입명만 기록하고 원래 실패를 보존한다.
요청·응답 본문, 식별자, 설정은 진단에 포함하지 않는다.

| 소스 구분 | 청구 행 수 |
| --- | ---: |
| 앞선 테스트 소스147565 + 진단19 + 기존 ID의 경계 회귀11 | 147595 |
| 앞선 helper1150 + 정확한 소스 전환 정책2 | 1152 |
| 앞선 인증 진단 상한 | 148747 |

앞선148715보다 정확히32행 많고 여유는0이다. 기존 전환 이력을 유지하며
두 새 전환만 허용하고 기준·상한의 인접값±1은 거절한다. 정규 ID2527개,
기존 subTest 한도·검사 내용·18000/3600초·최대4worker는 유지한다.

609.725초로 관측된 기존 근거 조회 작업은 `_HOSTED_LAUNCH_IDS`에서 W와 D
바로 뒤로 옮긴다. 기존147개/17클래스의 멤버·가중치·shard 배정은 같고,
full3에서 먼저 시작하며 다른4개 shard의 순서는 같다. 순서 이동과 기존
독립 launch-digest 기대값 변경은 소스 증감0이다. 시작 시점을 바꾸는
조정이며 작업량 감소나 실행 중 동적 정렬로 보고하지 않는다.

#### 실패한 준비 작업의 위치 진단

기존 필요시 예산 확대 승인을 정확한 **147338→148783** 및
**148747→148783** 전환에 적용한다. 앞선 전환 이력은 보존한다.
실패 시 coroutine/generator 대기 연결을 최대16개, 익명 Python stack을
최대8개×16frame까지 살펴 함수 qualname·행 번호와 고정 label만 남긴다.
thread ID·이름, 파일명, 본문, locals·인자·객체 repr은 기록하지 않는다.
새 thread·timer·profiler·signal·전역 cache를 만들지 않고, 추출 오류가
원래 bounded-progress 실패를 가리지 않도록 기존 fallback을 유지한다.

| 소스 구분 | 청구 행 수 |
| --- | ---: |
| 앞선147595 + 위치 진단23 + 기존 ID의 경계 회귀11 | 147629 |
| 앞선 helper1152 + 정확한 소스 전환 정책2 | 1154 |
| 현재 전체 상한 | 148783 |

앞선148747보다 정확히36행 많고 여유는0이다. 기준/상한±1은 거절한다.
대기120초, phase plan·호출 수·assertion, 정규 ID2527개·기존 subTest 한도,
18000/3600초·최대4worker·실행 모드·기본GC는 유지한다. snapshot은
해당 시점의 위치 단서이며 모든 worker나 전체 지연의 시간 기여도를
보장하지 않는다. 진단 코드와 함께 측정한 결과를 일반 속도 개선으로
주장하지 않는다.

### #838 인증 복구 통합 fixture의 진행 대기

`ContextRecoveryTests._bound_replay`의 기존120초는 각 인증 진행 대기
구간에 적용되던 fixture 값이며 제품 SLA나 전체 테스트 시간 기준이 아니다.
같은120초 설정의 이전 성공 실행은 전체236.132초였다. 운영 코드를 유지한
[격리 진단41866198794](https://github.com/Kims-DeveloperGroup/story-writing-agents/actions/runs/41866198794)는
이 값만900으로 바꿔185.214초에 모든 기존 assertion과 정리를 통과했다.
이는 해당 경로의 정상 완료 증거이며 일반적인 속도 개선이나900초 기준을 뜻하지 않는다.

통합 helper 한 곳은 `progress_timeout=None`으로 임의의 내부 진행창을 제거한다.
인증 조정 단위 검사의 기본30초, 다른120초 호출, 모든 응답·phase plan·복구·예산
assertion은 유지한다. 승인된 hosted affected job은 기존 외부 timeout의 최대3150초와
공유 마감을, full은 기존3600초 공유 work cutoff와 supervisor·정리 제한을 강제한다.
별도로 실행한 serial runner 자체에는 deadline이 없다. 기존18000/3600초·CI75분·
최대4worker·GC·ID/subTest·소스 상한은 바꾸지 않는다.

### Canonical CI

Ready PR의 운영 코드·테스트·의존성 변경은 검증 트리에서 패키지 영향 계획을 만든다.
기존 실행 테스트 파일에서 소유권과 의존 입력이 보존되는 변경은 해당 말단만 실행한다.
공용 입력, 운영 코드, 불분명한 변경은 `test-shard-plan`에 직접 소유·확인된 공유 소비자·검토 사유를 남긴다.
test engineer가 후보 및 변경된 근거를 검토하고 root가 실행 패키지를 승인한다.
Draft는 기본적으로 정적 검증을 실행한다. 순수 문서 변경과 PR 메타데이터의 기존 처리 방식은 유지한다.

병합 전에는 현재 PR의 고정 검증 트리에 대해 `test:full` 전수 실행과 성공한
`package-reconciled` 증빙을 확인한다. 실행 패키지는 정규 목록 2,544개를 한 번씩
수집한다. 일반 패키지의 작업 상한은 1,800초이며 `lead.front`는 기존 단일 전체 Front
사례를 3,600초 한도로 독립 실행한다. 공통 샤드 실행 상한 3,600초, 전체 실행 시간 합산
상한 18,000초, 4코어 ARM64·Python 3.11.18과 기존 hosted worker 프로필을 적용한다.
설정, 정리, 결과 업로드 및 취소 처리에는 기존 75분 공통 기한을 적용한다.
명시적으로 승인한 기존 `test:wall-time-exception`은 기록된 숫자 샤드 경로에 적용한다.
일반 부분 실행, 미실행 검토 대기, 실패 또는 누락 리포트는 전수 통과 근거가 될 수 없다.

### Actions의 패키지 선택과 재시도

수동 `affected-packages`는 같은 저장소의 PR 브랜치에서 실행한다. `pr_number` 및
`test-shard-plan`의 `plan_digest`와 승인 패키지를 JSON으로 담은
`package_approval`을 제출한다. 예시는 다음과 같다.

```json
{"analysis_digest": "sha256:<plan_digest>", "packages": ["agent_context.contracts", "agent_context.invocation"]}
```

수동 `retry`는 같은 PR 브랜치에서 `pr_number`, 직전 캠페인의 `retry_run_id`와
`retry_run_attempt`를 받는다. 현재 base, PR head, merge checkout, tree와 원본 계획을
대조한다. 해당 캠페인의 공식 성공 리포트를 검증해서 보존하고 미완료 패키지만 실행한다.
한 패키지에 시도가 여러 번 있으면 가장 최근 시도의 증빙을 확인한다. 입력이 바뀌면
현재 PR에서 영향 계획부터 다시 생성한다.

### Actions의 지정 영향 검증

`pr-validation` 수동 실행의 `validation_scope: affected`와 줄바꿈으로 구분한
`test_ids`로 정확한 정규 ID를 선택한다. 잠긴 Python3.11·ARM64 4CPU 환경에서
기존 runner의 반복 `--id` 인자로 실행하며 선택 인자·JSON 결과·로그·하드웨어를
`runtime-affected` artifact에 보관한다. 입력을 shell 코드로 평가하지 않는다.
이 부분 검증은 전체5개 shard의 완주·결과 조정·예산·정리 증거를 대신하지 않는다.

## Dedicated whole-front shard

The current approved partition has five selections:595/715/582/649/1 tests.
Class-LPT retains whole-front alone in5/5. The explicit938 coverage-preserving
ID/class migration and estimated weights below account for the repartition;
no old scenario/assertion is removed. Further inventory changes require their
own accepted accounting rather than silently expanding an existing long method.

The combined 18,000-second ceiling is derived from five
3,600-second limits; the sole achievement target remains one hour per shard.

Normal PR and merge-group validation run all five partitions. Manual dispatch
with `validation_scope: whole-front` runs static checks, focused policy regressions
and only shard `5/5`; fast and regular shards do not start, and complete-suite
reconciliation is skipped. The dedicated worker receives its own full one-hour
execution window after setup and focused checks. It shares the existing 75-minute
workflow envelope and shutdown controls.

While investigating whole-front, retain completed reports and use this isolated
route rather than launching the other shards again. A retained report must match
the implementation and partition before it can support acceptance. An isolated
run, failed report or missing parent report cannot certify complete-suite success.
Further optimization follows the isolated measurement; no separate profiling or
benchmark campaign is required.

## Hosted full-shard method scheduling

The mixed SpecialistRoutingTests class has two hosted contract methods and eight
explicitly frozen serial methods. Eligibility requires exact coverage by these
disjoint lists; a new or missing method still fails before execution.

Only hosted full shards opt into the fixed `audited-162-v6` profile: 162
fixture-audited methods across 21 classes. The profile includes the eight
provider-timeout recovery, ten context-recovery and thirteen interactive Lead
adapter methods audited after v40's measured serial bottlenecks. The #938 case split retains class-LPT and isolates whole-front, with the exact
new inventory and estimated weights described below. Each shard retains
canonical selected-ID order. Noneligible tests run once
in their original serial suite; then eligible whole methods run in fresh
interpreters, with at most four active method processes. The frozen launch order
starts whole-front, then seven other v40 failed or unexecuted methods in canonical
order, then 139 passed methods by descending v40 observed duration with canonical
ID tie-breaks. The checked-in tuple sets this order; runtime history cannot change
it. Final report rows retain canonical order. Fast, affected, default and local
runs stay serial. Eligibility does not expand automatically when a class gains a
method.

All discovery, serial work, method startup, execution and merge share the
original 3,600-second work cutoff. Children cannot restart that hour. A separate
30-second cleanup cutoff bounds supervised shutdown; it adds no passing-test
time. Missing process-group absence/reaping proof fails the run. Reports retain
canonical row order and exact source/environment/subTest checks. Parent wall
time includes scheduling and cleanup; summed method durations may exceed wall
time. Reconciliation rejects unknown or mixed execution modes and still needs
five complete reports within the 3,600/18,000-second limits.

Hosted fanout rejects local queue/guest admission and any shared wire-capture
directory. Local workers continue using the existing four-slot host queue;
nested local method pools are not enabled by this profile.

## Parallel local validation

Independent task threads share one host-wide queue with four executing top-level
test processes. The limit covers every checkout and native or Lima executor;
each campaign schedules exactly five complementary full shards. Waiting jobs do not consume an
execution slot. Use the host coordinator in `tests.local_ci`; guest workers must
be admitted by that same host queue before they run.

Shared campaigns provide concurrent feedback. Budget-restoration measurements
use isolated campaigns: drain active jobs, reserve the host, then execute only
all five complementary shards. Their default concurrency is one for isolated
campaigns and four for shared campaigns; `--full-concurrency 1`, `2`, `3`, or `4` overrides
that scheduling choice, which remains explicit in campaign metadata. All five
complete reports remain required even if the first shard fails. Queue waiting
time is recorded separately from
canonical test durations. Shared execution does not waive a failed timing gate,
and contention is not grounds for automatic wall-time authorization. Preserve
the accepted 18,000/3,600-second ceilings and record setup separately.

## Explicit wall-time exception

A maintainer may authorize extra validation time for a specific PR and record the
reason and authorization in its owning Issue and PR. The root then applies
`test:wall-time-exception`. On that PR, CI passes `--allow-wall-time-overage` to
the budget checker. Full-shard and guardian jobs retain 75-minute native limits;
other jobs retain 60-minute limits, whether or not the exception applies. The
checker still reports
actual durations; only the measured sequential and per-shard time comparisons
are waived. Local validation may use the same option under the recorded
authorization. The checked-in ceilings and strict default remain unchanged.

Merge-group runs and PRs without the label retain both measured time checks.
The exception never permits failed or incomplete reports, inventory expansion,
increased subtest counts or test source, budget-file increases, skipped required
checks, or bypassed approvals and branch protection.

Full-shard jobs and the deadline guardian declare `timeout-minutes: 75`; all
other `pr-validation` jobs retain `timeout-minutes: 60`. Every event shares one
absolute 75-minute deadline derived from the workflow run's GitHub `created_at`,
including queue, setup, dependency waits, cancellation and uploads.
Classification records that deadline before selecting lanes. A rerun cannot
extend the original run's window. Each job clamps its own clock to the shared
deadline.

Full workers reserve 450 seconds and receive a fixed 3,600-second execution
window. If the remaining job/shared allowance cannot provide the full window
and reserve, admission fails before test launch instead of shortening execution.
Fast workers retain their 3,150-second caps, reduced by setup
and shared-clock consumption. Each reconciliation gate recomputes its allowance
and reserves 450 seconds. Missing or exhausted budgets fail verification.

The reserve comprises 30 seconds forced-kill grace, 60 seconds cleanup and
360 seconds cancellation allowance. Workers stop before the shared deadline's
reserved window, no later than minute 67.5, and artifact uploads have one-minute
step timeouts. Normal cancellation begins with six minutes remaining (minute 69);
force cancellation begins with five-and-a-half minutes remaining (minute 69.5).
These controls do not guarantee runner scheduling or external control API timing.

An independent deadline job starts alongside classification and monitors a
completion marker that depends on every validation job. Its normal-cancellation
threshold is 360 seconds remaining and its force-cancellation threshold is 330
seconds remaining. Bounded polling and fresh identity checks can delay the actual
request after a threshold. Five-second polling begins with 390 seconds remaining. The guard
stops starting iterations and sleeping with 30 seconds remaining; metadata that
arrives after that cutoff fails enforcement without granting a new control
window. Only this guard has `actions: write`; each cancellation verifies the
current run and attempt identity. API calls have five-second limits and zero
retries. The reserve accounts for GitHub's documented [five-minute cancellation
period](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-cancellation).
The marker does not replace any validation result, and a cancellation response
or HTTP 409 is not terminal proof. Native job timeouts remain a separate limit.
Runner scheduling or an unavailable or inconsistent GitHub control API can
delay enforcement. Acceptance therefore requires coherent terminal run and job
records, matching run/attempt/source identities, and observed complete workflow
within the 75-minute shared limit and each executed job
within its declared native limit, with every required report and
check complete. An unavailable enforcement path fails visibly.

## Hosted runtime baseline

Runtime fast and full jobs use the standard GitHub-hosted Linux ARM64 runner
`ubuntu-24.04-arm`. In this public repository its standard allocation is four
vCPUs and 16 GB RAM. [Runner specifications](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

Before application tests, record and verify Linux, the requested architecture
and four available CPUs, with CPU affinity and native run/attempt/workflow
identity in the uploaded hardware receipt. Use the locked Python 3.11 environment
natively. The runner change preserves the existing test selections, assertions,
subTest caps, GC settings, process cleanup and the job/shared deadlines above.

Compatibility, complete-method fit and performance evidence belongs to its
recorded source and execution environment. Refresh those results on ARM64 before
claiming acceptance. The runner rollout and remaining gates are tracked in
[the #872 runner plan](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/872#issuecomment-6284422415).

## Runtime optimization evidence

For [#874](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/874),
the maintainer accepted predefined logical records with required/optional fields,
direct alternative dispatch, and tolerant production consumption of extra
response-record properties. Optional presence must not create duplicate logical
schemas or tags, and runtime must not infer or merge optional schemas. Replace obsolete unknown-field
rejection assertions with acceptance and normalized/typed omission checks. Keep
required-field, declared-value, semantic-map identity, domain, binding, and
authorization rejection coverage, strict raw-wire cases, and both native provider
projections. Preserve exact ordered diagnostics for unchanged contracts; record
intentional discriminator and unknown-property behavior changes explicitly.
This authorization does not increase test IDs, subtest caps, source budgets,
execution ceilings, or permit unrelated scenario removal.

Before changing a validation shortcut, add independent compatibility oracles to
existing test IDs and run them against the unchanged implementation. Preserve
exact ordered diagnostics, fallback behavior, input/export mutation checks, test inventory,
and source budgets. Run the same checks against the candidate before expensive
runtime scenarios.

For separately authorized benchmark studies, measure at least three ordinary fresh-process samples per source on the same
existing runner, balancing source order and recording setup and workload CPU and
wall time separately. Run profiling in a separate process; profiled time is not
an ordinary benchmark sample, and overlapping cumulative costs cannot be added.
Compare the exact semantic workload and mutation inventory. Record per-sample
source pins, graph hashes and sizes, accepted results, and checked cleanup.
Generated task identities may differ only where the fixture explicitly binds
them; do not substitute byte tolerances or blanket identifier normalization for
behavioral equivalence.

Keep native workflow outcomes, missing reports and cleanup failures visible.
A successful representative benchmark gives no canonical test credit and does
not establish that a complete class or shard fits its one-hour execution window.
Refresh shard weights only from complete verified timings, retaining whole
classes and required fast-tier membership. The active optimization record is
[child #872](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/872).

Schema-template reuse must preserve cold/warm diagnostic equality, independent
payloads/results/exports, per-query cap resets, and schema-source/template
ownership consistency. Schema, decoder, and evaluator implementations are trusted
to remain stable during a chat; normal decoding does not repeatedly attest their
code, defaults, closures, or class layouts. Construction validates declarations,
while current-call binding, offered IDs, response validation, typed ownership, and
host/authorization checks remain required. Cache hints, including simultaneous replacement of
both hints, must not select an untrusted schema. Preparation belongs to one
`SchemaRules` owner; fresh owners and generic compiler search remain separate
costs. A successful cache-reuse check alone demonstrates no whole-suite speedup.

After implementation, run affected canonical IDs and all five complementary
shards on one immutable source and locked four-core ARM64 environment.
Record each shard's test wall time, native job duration, outcome and completion;
report the complete five-shard sum and workflow elapsed time. Reconcile exact
coverage, source bindings and the accepted 18,000/3,600-second ceilings. Partial
or timed-out reports remain nonpassing evidence.

The expanded #838 direct-advice method completed in 1613.82 and 1619.65 seconds.
Give it the first regular-shard-1 method slot, retaining the isolated Whole Front
as the global first entry. This priority-only adjustment preserves the audited
147-method membership, other shards' order, four-worker cap and all deadlines.

An affected-test preflight may
run separately; verify its exact implementation/tree equivalence before delivery,
then obtain all five canonical reports for the current delivery source. Record
each report's native run and attempt. Isolated attempts retain successful
same-source evidence; they do not automatically combine reports or certify full CI.

Download shard reports for reconciliation outside the source checkout, under `RUNNER_TEMP`,
and pass those paths to both reconciliation and the frozen-budget checker. Source snapshots
include untracked inputs, so downloading evidence into the checkout changes its identity even
when tracked source is untouched. Reconciliation uses the full workers' bytecode-suppression
setting; source admission remains enabled.

The deadline guardian exits when the completion marker and every peer job are terminal,
including after cancellation. Individual cancelled and failed outcomes remain nonpassing;
the guardian must keep watching while any peer job is still running.

For [child #872](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/872),
the sole achievement target is successful completion of every full shard within
one hour. No separate benchmark, profiling campaign or percentage speedup is
required. The [current implementation plan](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/872#issuecomment-6306330433)
tracks regression verification and the actual PR-head five-shard gate. The PR
validation workflow runs canonical checks without a diagnostic job or manual
profiling dispatch path.

### #839 문서 작업 계획 회귀 소스 배정

사용자의 필요시 테스트 소스 예산 확대 허용을 정확한 **148783→150604** 전환에 적용한다. #923·#928·#930을 포함한 main `3fea15d6`의 `tests/test*.py` raw147845에 기존 ID의 계획·출처·Confirm·저장·UI 회귀와 정책 회귀를 더한 실측 raw149302를 청구한다. 실패에 한해 전문가·synthesis의 정규화된 반환 상태와 준비 실패 예외·필수 문맥 크기를 기존 실패 진단에 덧붙이는103행, 같은 계획의 Global→Part 실제 순차 작성 회귀와 빠른 입력 안내 렌더링 검증을 포함한다. 현행 native 응답 작성 함수로 바꾼 네 양성 fixture와 같은 첫 QUESTION의 선택·생성 계약을 직접 검사하는 추가58행도 raw에 포함하며, helper를 따로 늘리지 않는다. 순수 계약 검사도 공개 BoundContextProviderCallRequest로 native 분기를 사용하도록 맞춘 추가4행을 raw에 포함한다. 실제 선택 v9 계약의 양성·음성 경계와 공유 Global script를 검사하는 추가100행도 raw에 포함한다. 실제 task 제출 ID와 준비 검사 청구 태그를 구분하고 전체 비용·한도를 유지하는 추가20행도 raw에 포함한다. 기존 provider 호출·응답은 보존하며, 순차 Global 작성 경로의 가짜 예정 호출4회를 추가한다. 현행 v9의 네 불필요한 SELECT를 제외한 같은 업무의 예정 총22회는 원래 계획20회와 별도 목표2회를 구분하며 실제22회 통과를 주장하지 않는다. 정책 회귀13행은 이 raw에 이미 포함된다. 대화 전환의 실제 확인 연결·복원과 누락된 캡처 검사40행은 기존 통합 사례에 추가되며 provider 호출 수를 늘리지 않는다. 구간 완료 투영은 순수 값 검사로, 다중 대상의 완전한 목표 보존은 기존 통합 사례의 별도 실제 사용자 과업과 가짜 Lead 호출2회로 확인한다.

읽기 전용 검토의 필수 입력 배정 수정1행과, 실제 NEW_TASK에서 출처 과업의 의도를 새 과업에 상속하지 않는 순수 경계 검사25행도 raw에 포함한다. 기존 ID 안에서 양방향 의도 전환과 RESUME·Revise·동일 ID·잘못된 참조·영수증 누락을 검사하며 provider 호출은 추가하지 않는다.

v9의 정상 후속 전송에 전체 입력이 반복되지 않는 경우를 검증하는50행도 raw에 포함한다. 테스트 provider의 invocation별 입력 초기화·동일 invocation 내 보존2행과 기존 K의 실제 fixture bookkeeping·현재 토큰·상관관계·READ bytes·새 invocation 거절 검사48행이다. 기존 세 SEARCH/READ/result 계약과 가짜 호출3회는 재사용하며 새 HostRuntime·workspace·schema context나 제품 호출을 추가하지 않는다. 현재 관찰은 그대로 사용하고 원래 작업 material만 정확한 현재 토큰으로 조회한다.

새 과업 작성 준비의 전이 증거를 검증하는72행도 raw에 포함한다. Global 추천 callback의 동일 본문을 공유해 L과 K가 함께 쓰는 추출3행과, K의 현행 v9 추천 findings·typed decode·원래 USER source/assessment 확인12행, 실제 typed USER/transition 기록의 source·target·step·owner·batch 정상/거절 경계57행이다. 기존에 관찰된 계약과 값 fixture를 재사용하며 추가 schema context·가짜 물리 호출·HostRuntime·workspace·ID·subTest를 만들지 않는다. 구성한 기록은 host admission·READ 자격·전체 이력 replay의 증거가 아니다.

기존 helper1154에서 최신 main의 두 fixture 순감소8행과 완료된 #838 활성 도구819행을 빼고, 새 #839 기술 검증 도구974행과 이번 정책 helper1행을 청구하여 helper1302, 합계150604이다. 이전 도구와 증거는 변경 없이 보존하며 #839 실행 도구나 허가로 재사용하지 않는다. 두 도구를 동시에 활성화하면 각각 전체 비용을 다시 편성해야 한다.

#839의 provider 기술 검증 도구에는 선택된 문서의 v9 계약을 직접 확인하는 두 사례120행을 추가했다. 기존 QUESTION 두 사례의 SELECT→GENERATE4회와 구성된 post-READ v9 두 사례의 단일 호출2회로 최대6회를 준비한다. 구성된 사례는 실제 READ·사용자 승인·HostApply 증거가 아니며, 이 소스 배정은 실행 허가나 큐 예외를 부여하지 않는다. 직렬1프로세스·호출당900초·배치3600초를 유지하고 실제 실행에는 새 소스별 admission과 필요한 큐 예외를 별도로 확인한다.

main #927(`aefbe76c`) 통합 후에는 같은 원래 회귀를 보존하면서 upstream의 raw 소스가226행 줄어 raw149076이 됐다. §17의 공통 새 작업 판정·실제 append/이력 projection 회귀37행을 더한 현재 raw는149113이며 helper1302와 합쳐 **150415**다. 기존 상한150604는 유지하고 남은189행은 기존 배정 안의 여유다. 이번 정산으로 상한·ID·subTest·시간 한도를 늘리지 않는다. §18에서는 새 append/replay block만 기존 순수 이력 projection ID로 옮겨 K37행을 줄이고 context69행을 더했다. 순증32행 후 현재 raw149145 + helper1302 = **150447**이며 같은 상한150604 안에157행이 남는다. 원래 계약/native-frame/predicate 검사는 유지하고 실제 append/replay 및 미래 control 거절만 독립 실행한다. 과거0.044651초는 selector 선정 근거이며 현행 실행 시간·통과를 대신하지 않는다. 후속 순수 fixture에는 현행 이력 계약에 필요한 PREPARED/SUBMITTED Lead accounting 기록 두 건을 추가했다. 하나의 구성된 호출 ID와 spent1·tail7/5를 검증하는3행 후 현재 raw149148 + helper1302 = **150450**이며 상한150604 안에154행이 남는다. 이 기록은 실제 backend/provider 호출·HostRuntime·새 schema 준비를 실행하지 않는다. 새 회귀는 기존 K의 typed 값과 준비된 계약을 재사용하고, 실제 공개 append 검증과 history projection 및 미래 control 거절을 확인한다. 추가 schema 준비·HostRuntime·workspace·가짜 provider 호출은 없으며, 구성한 이력의 통과를 실제 HostRuntime 실행이나 provider 성공으로 보고하지 않는다.

§19에서는 확인된 작성 범위로 산출물 목표를 생성하고 같은 출처 법칙으로 저장·재생하는 회귀를 기존 순수 이력 ID에 추가한다. 원래 단언을 유지하면서 두 실제 목표 생성 메서드, 구성된 Confirm/Started와 준비 결과의 공개 append/full projection, 원래 목표와 선택 노드 자체 목표의 구분 및 잘못된 출처·노드 거절을 검사한다. inline 무상태 소유자는 원래 production 메서드와 읽기 전용 기록만 사용하며 추가 HostRuntime·workspace·schema 준비·backend 호출은 없다. 원래 AST prefix와 다른 메서드를 보존한 순증130행/helper0 후 현재 raw149278 + helper1302 = **150580**이며 기존 상한150604 안에24행이 남는다. 구성된 기록 검증을 실제 provider·Confirm/Apply 권한 실행이나 전체 통합 통과로 주장하지 않는다.

§20의 동일 후보 입력 재사용 회귀에는 현재 순수 이력 ID의 실제 typed 참조·binding과 검증 순서 spy를 사용한38raw를 추가한다. 누락 추가·정확한 재사용·유효한 불일치5종·충돌 중복·검증 우선 전달을 유지한다. spy는 데이터 구성과 delegation만 검증하며 실제 host 권한 통과 증거는 아니다. 필요한 정책 예외 회귀10raw와 정책 helper2행도 함께 청구해 **raw149326 + helper1304 =150630**이다. 기존 여유24행을 사용한 뒤 남은26행을 사용자의 필요시 예산 확대 허용으로 배정하여 소스 상한만 **150604→150630**으로 늘린다. 기존 허용 전환을 보존하고 **148783→150630**, **150604→150630**의 정확한 두 쌍만 추가한다. 전체 ID·완전한 subTest mapping·18000/3600초가 동일해야 인정하며 임의 기준/상한의1차이 증가를 거절한다. 새 ID/subTest·schema/HostRuntime/backend 호출·제품12회/2라운드·조건부22회·native 실행 허가는 늘리지 않는다. 최종 동적 결과와 전체 CI는 별도로 검증한다.

이 전환은 기존 2527개 ID·전체 subTest mapping·18000/3600초와 기존 허용 전환을 보존한다. 제품의 task당12회/2라운드 한도도 유지한다. source 실측은 실행 통과나 시간 개선의 증거가 아니며, 현재 리비전의 영향 테스트·전체 CI·엄격한 provider schema 검사와 필요한 실제 기술 호출 결과를 별도로 기록한다.

## Initial calibration

Issue #732 first reduced the 2,872-ID snapshot to 2,530 IDs (342 fewer,
11.9%). Two complete local macOS/Python 3.11 shards passed in 502.4 and
513.5 seconds: 1,015.9 seconds (16.9 minutes) sequential equivalent and
8.6 minutes for the longer shard. Compared with the prior 3,744-second
timing estimate, the expected reduction was about 73%.

That 2,530-ID count was an intermediate calibration. PR #733's final
inventory contains 2,527 IDs (345 fewer than the original snapshot,
12.0%) after three additional CI-driven removals. On Ubuntu/Python 3.11,
the complete final shards passed in 292.2 and 152.5 seconds: 444.7 seconds
(7.4 minutes) sequential equivalent and 4.9 minutes for the longer shard.
The CI ceilings above remain the acceptance rule on the current runner.

### #839 같은 준비 요청의 후보 자료 재사용 진단 배정

Part 준비의 호출 수 단언은 예상1회를 유지한다. 반환 kind/message와 기존 원래 예외
관찰기를 해당 await에만 추가한다. 진단은3행이고 새 테스트 ID·subTest·provider 호출이나
HostRuntime/schema 준비를 추가하지 않는다. 실제 라우팅의 회귀는 기존 문서 작업 통합
테스트로 검증하며, 변경되지 않은 resolver 단위 검사를 그 증거로 대신하지 않는다.

사용자의 필요시 예산 확대 승인을 정확한 **150630→150645**에 적용한다.
진단3행과 정책 회귀10행으로 raw149339, 정책 helper2행으로 helper1306이며
현재 전체 상한은 **150645**다. 기존 모든 허용 이력은 유지한다. 원격 main의148783과
직전 배정150630에서150645로의 정확한 두 전환만 추가하며, 각 출발값·도착값 ±1은
거절한다. ID2527개·완전한 subTest mapping·18000/3600초·제품12회/2라운드는 바꾸지 않는다.

이번 예산은 후보 자료의 현재 요청 내 재사용과 실패 관찰을 위한 소스 배정이다.
통합 검증·최종 전체 CI·Whole Front·재조정·기술 provider·리뷰·완료 조건을 대체하지 않는다.

### #839 대화 간 원래 계획 보존과 최신 main 반영 배정

기존 순수 이력 ID에 두 대화의 typed 준비·저장·재생·세션 계획 조회를69행 추가한다.
제안서에 같은 원래 계획을 보존하고 자체 목표의 계획은None으로 남는 정상 사례와,
제안서 계획 누락 시 로컬 append 거절을 확인한다. 새 ID·subTest·backend·HostRuntime·
workspace·schema 준비는 없다. 구성된 Global 노드 사례는 대화 소유 경계의 보조 증거다.
실제 Part/선행 후보·제안서 builder 실행은 기존 전체 문서 작업 통합으로 검증한다.
known-goal fixture에 없는 planning-goal USER-ref 거절 조건을 임의로 주장하지 않는다.

최신 main#934 반영의 raw44행을 중복 없이 포함한다. 필요시 확대 승인을 정확한
**150645→150770**(+125)에 적용한다. main44+회귀69+정책 회귀10행으로
raw149462이고, 정책 helper2행 후 helper1308이며 전체 상한은 **150770**다.
기존 이력을 유지하고 정확한148783→150770 및150645→150770만 추가한다.
각 base/target ±1은 거절한다. ID2527개·전체 subTest mapping·18000/3600초·
제품12회/2라운드와 조건부22회 통합 시나리오는 변경하지 않는다.
최종 전체 CI·Whole Front·재조정·기술 provider·리뷰·완료 조건을 대체하지 않는다.

### #938 현재 독립 검증과 최종 통합 계약

최종 A/B/C 편성은 기존2527개와 신규17개를 합쳐2544개 ID를 검증한다.
원래2527개와 앞서 분리한16개를 모두 유지한다. 복구 cap은 기존12에서 retained
core2와10개 조합의 각1로 이동하며, 전체 조합의 모의 제출40회를 보존한다.
다른 기존 cap은 그대로이며 신규 C와 B도 cap0이다. 원래 cap-map SHA256은
`e8d0ec716f086485451822317114c27efd70bd895fdcad012a9410ff406aff18`이다.
정확히 고정된17개 ID 이관과 결합한 **148783→151369 /150770→151369**만
허용한다. 이전에 승인된 pre-938 전환도 보존한다.

현재 소스 청구는 **raw149819 + 수동 helper1550 =151369**로 상한151369
이내다. private workflow-context 검증181행도 수동 helper에 포함한다.
budget 도구의 raw 검사와 이 추가 청구를 구분해 기록한다. 임의 ID·cap·상한
증가나 알려진 실패의 삭제·skip을 허용하지 않는다.

`SelectedTaskMaterialCodecTests`는 불변 capture2개를 실제 생산 formatter와
실제 provider wire projection에 통과시켜 독립적으로 적은 최종 두 행과 비교한다.
Runtime·workspace·backend·schema 생성·provider를 준비하지 않는다. 기존 단일
행 기대값은 RED로, 올바른 두 행은 GREEN으로 실제 선택 실행하고 결과까지의
큐·setup·import/발견·검사·정리 시간을 구분한다. 임의120초 기준은 두지 않는다.
작은 계약 수정에도 긴 Runtime prefix가 필요하면 이번 목표 미달을 유지한다.

복구10조합은 각각 fresh fixture로 선택한다. 기존 순수 codec과 여섯 offer·세
provider-fixture 경계, 실제 문서20회 순차 연쇄와 별도2회 목표, 작은27개
assertion과 전체 census·catalogue·부정 검사를 유지한다. 문서 fixture의 추가
readiness2회·Runtime1개는 실제 비용에 포함한다.

현행 v3는 DRAFT1round 뒤 남은 round를 최종 검토용으로 보존한다. 역사 자료
회귀는 이전 revision의 draft_sources 입력을 실제 pending 추천에서 검증하고
공개 REJECT로 닫는다. 새 task에는 이전 DRAFT와 거절 답변을 material로만
캡처하며 foreign draft_sources는 비운다. 원본 event·digest→capture→전달 입력과
새 task의 집필·artifact·검토·Apply를 실제 실행한다. 이전 task의 제출·예산은
초기화하지 않는다. 기존 O의 ‘41+readiness2’를 전체 호출수라고 쓴 설명은
잘못된 부분 집계다. 분리한 A는 실제764.131초/42회, B는320.964초/19회로 통과했다.
B는 seedless 독립 fixture의 신규 cap0 ID로 분리한다. 필요한 실제 재시작은 유지한다.

큰 fixture에만 이력 성분512KiB를 설정하고 종료 시 복원한다. production
기본256KiB·schema/payload 각512KiB·합산1MiB는 유지한다. 실제 제출 accounting의
크기를 검사하고 다중 session은 call ID multiset을 backend 기록과 대조한다.
이는 실제 model 수용량의 증거는 아니다.

Hosted profile은 `audited-162-v6`,162개/21클래스이고 serial2382개다. 기존161개와 원래147개
소속·상대 순서, mixed serial8개, class-LPT·5shard·4worker·18000/3600초를 유지한다.
완료·source/환경 확인을 마친 관측만 비용에 쓰고 실패 prefix는 완료 비용으로
쓰지 않는다. 최종 같은 HEAD의 전체 CI·조정·정리·리뷰를 요구한다. 부분 선택·
Draft·metadata 결과는 전체 통과가 아니다. Whole Front가 실제 timeout이면 중단한다.

아래 숫자 편성·진단 기록은 당시 source의 이력이다. 현재 편성은 이 절과 최종
실제 보고서를 기준으로 하며, 변경별 선택 규칙은 계속 적용한다.

단계 C 실측에서 Actions 등록→보고서 업로드는 corrected RED25초/GREEN29초,
workflow 전체 종료는39초/69초였다. 기존 O 실패의 보고서까지는980초였다.
첫 RED의 wire 필드명 기대값 오류를 수정한 뒤 corrected RED에서 행 수 오류만
확인했고 GREEN은 assertion 한 줄만 바꿔 통과했다. source/환경 검증도 유효하다.
이는 작은 계약 검사의 개선이며 전체 통합 작업량의 속도 비교는 아니다.

최종389클래스 timing 편성은 실제 완료된 per-method 관측의 serial4배/hosted1배
occupancy 휴리스틱을 사용한다. A/B/C와 N의 source·환경 확인을 마친 통과 보고서를
이관하며 실패 prefix는 사용하지 않는다. 클래스 LPT·격리·고정 순서 FIFO는 유지한다.
새 weight fixture SHA256은
`279353794dae30ba8b1b3cba410af89cc40259e3a27986d7ea0c59ea55ed304c`다.
혼합 source 관측의 모델에서 shard2 body는3690.454초, 과거 full residual을 더한
시나리오는3725.151초로3600초를 넘는다. 이는 미래 실행의 상한이나 통과 증거가
아니며 실제 초과 위험이다. 숫자를 맞추는 조정 없이 최종 전체 CI의 실제 완료·
미실행·timeout으로 판정한다. 해당 위험은 PR에도 기록한다.

계산된 현재 partition은686/624/656/577/1개이며 실제 CI 완료 여부와 구분한다.

첫 최종 전체 실행은2544개를 모두 완료했고 timeout·미실행은 없었다. worker
wall 최대3143.315초·순차 환산13485.739초로 고정 예산 안이었다. 세 assertion
실패는 positive QUESTION의 nullable planning_target 누락2곳과 공개 함수의
정확한 context.py 소유 기대값 누락1곳이었다. 이 세 fixture만 정합시켜 최소
세 ID를 먼저 검증하고, 그 뒤 같은 최종 리비전의 전체 CI를 요구한다.

### #938 independent-case inventory and source allocation history

The current split retains all 2,527 original IDs and adds fifteen IDs: ten
submitted-recovery combinations, two codec-contract cases, two document cases,
and one small factoring/ref case. The recovery cap moves12→2+ten×1; other old
caps stay exact, and all five nonmatrix new caps are0. Total caps are conserved.

The exact original cap-map SHA256 is
`e8d0ec716f086485451822317114c27efd70bd895fdcad012a9410ff406aff18`.
Only the complete recorded mapping with source pairs **148783→151083** or
**150770→151083** and unchanged18000/3600 limits is admitted. All pre938 approved
branches remain unchanged. The intermediate twelve-ID iteration is retained in
its immutable source/history; the current guard uses the final fifteen-ID map.

After the main #939 integration, the current charge is **raw149526+helpers1535=151061**,
within the allocated151083 ceiling with22 lines of slack. The upstream guidance
adds18 assertion sites while folding other lines; all old assertions remain. This includes
181 counted lines of the private, maintained workflow-context validation harness.
It grants no unrelated ID/source expansion or failing-test waiver.

The ten recovery combinations retain forty mocked submissions and use fresh
mutable fixtures without the unused default Runtime. Pure codec stays serial;
its six offer bindings and three fixture invocations remain in selected contracts.
The real twenty-call document goal chain and two-call independent goal remain.
The separated document fixture adds two honest baseline-readiness setup calls
and a needed Runtime. Whole-suite speedup is not inferred from smaller selections.
All twenty-seven small factoring assertions move together, with the later full
catalogue/census/negative checks retained. Positive nullable QUESTION fixtures are
explicitly corrected; negative cases and authority rules remain unchanged.

Hosted profile is audited-161-v5:161IDs/20classes, at most4workers. The old147
memberships and their relative launch order remain. Pure codec and small factoring
stay serial. Historical weight transfers are source-responsibility estimates,
not measured CPU/time shares; the codec estimate includes its observed baseline.
The387-group partition is **595/715/582/649/1** and covers2542IDs exactly once.
Actual source-bound execution and complete final reports establish passing gates.

### Change-driven development selections

Use repeated canonical `--id` selectors or the manual `affected` input; do not
filter a parent method's subTests and report that parent as fully verified.

| Changed responsibility | First selection | Expand when |
| --- | --- | --- |
| One fixture or assertion | Its exact method ID. | A shared helper changes: include every affected consumer. |
| One submitted-failure combination | Its `LeadSubmittedFailureRecoveryTests` method, retaining real closure and restart. | Shared submission, correction, taint or accounting changes: run all ten combinations, the retained pre-submission core and affected context lifecycle checks. |
| Scope/review codec | The retained pure codec ID and its direct typed consumer. | Encoded shape, current-offer or transport changes: add the separated QUESTION and selected-v9 contract IDs and relevant producer/decoder checks. |
| Small schema factoring/ref rule | `LeadSchemaFactoringTests.test_small_factoring_annotations_and_owner_refs_are_exact`. | Shared rule owner, schema family, repair or wire vocabulary changes: include the full schema catalogue and affected Lead/specialist/synthesis producers. |
| Workspace root discovery or initialization | Exact dangling-sentinel discovery or scaffold retry case. | Root acceptance, bootstrap ordering, or Git readiness changes: add main/session discovery, schema-v2 initialization, and recovery cases. |
| Ordinary workspace records or debate context codec | Exact persisted context tampering case. | Record serialization, owner paths, or descriptor handling changes: include existing agent/debate history, path guard, context collision, and root replacement cases. |
| Workspace policy material | `PublishedWorkspacePolicyFixtureTests.test_independent_published_bytes_and_current_initializer_are_exact`. | Historical scaffold admission or runtime policy loading changes: add the Git-backed `WorkspacePolicyCompatibilityTests` cases. |
| Session artifact binding or generation pin | Exact session inventory/root invariant or provider process generation-drift case. | Binding, lease, or descriptor lifetime changes: include existing source reads, Apply/Commit, generation cleanup, and publication cases that borrow the affected access. |
| Artifact application journal | `ArtifactApplicationRecoveryTests.test_after_journal_recovers_before_authoritative_reads_and_retry_is_unchanged`. | Shared persisted shape, recovery, or lock changes: include lifecycle, recovery, inspection, and application seam cases. |
| Apply or default-budget boundary | Its matching-Apply or default-budget method. | Document identity, candidate inputs, Confirm or chronology changes: include the real document workflow and affected public history/replay/restart checks. Binder spies cannot replace the actual host transition. |
| Display of unchanged values | The affected view/controller checks. | Controls, DTOs, codecs or forwarded selections change: include their source and host boundaries. |

For multiple responsibilities, deduplicate the conservative union. For unknown
impact, widen the selection rather than infer safety from import neighbors.
If no existing focused witness reaches a new host path, implement that witness
through valid public setup; a pure helper pass cannot certify the missing path.
Record selected/unselected IDs, relevant source changes, setup/queue/execution
time and actual fixture submissions. Final full-CI requirements are unchanged.

### #938 최신 main 통합 소스 편성 — 2026-11-07

최신 main `5d8e5ab7`(#943)을 부모 #839 `a52321a3`와 자식 #938에 반영했다.
이 통합은 기존 테스트 ID·subTest 상한을 바꾸지 않고 raw 소스만29행 늘린다.
혼합 클래스의 정확한 직렬8개 선언과 실제 inventory 회귀를 포함한 현재 편성은
raw149564+기존과 #938 helper 청구1547=151111행이다. 이전151083에서
새 상한151112로29행만 늘려 기존1행 여유를 유지한다. #938 전용 전환은
동일한 cap-map·18000/3600초에서 정확한148783→151112 또는150770→151112만
허용한다. 앞 절의151083 편성은 이전 리비전의 기록이며 이 통합에서 대체한다.

### #938 기준 결함 통합 검증의 정확한 소스 편성 — 2026-11-08

현재 계약의 공개 목록·필드·정책 해시, 세션 이력의 소유자 정렬, 유효한
생성 계약 baseline, 불변 목표의 생성/이력 거절, 합법적인 DISCUSS 검사를
보완한 테스트 변경은 raw42행이다. raw149606+기존 청구 helper1547=151153행을
기준으로 상한을151112에서151154로42행만 늘려1행 여유를 유지한다.
#938 전용 전환은 정확한148783→151154 또는150770→151154에서 동일한
cap-map과18000/3600초를 요구한다. 앞선151083·151112는 이전 리비전 기록이다.
새 ID·subTest 상한·worker·호출/라운드 한도는 늘리지 않는다. Runtime의 기존
두 메서드 결함 보정과 기본 정책 복사본 동기화는 테스트 소스 청구와 구분한다.

첫 전체 실행에서 복구10개는1478.610초였고 기존 클래스 비용 추정은32.083초였다.
shard3의18개 미완료는14개 미시작과4개 결과 미채택으로 구분한다. 기존 불변
리비전7c593e22에서18개를8개 선택 작업으로 모두 통과시켜1577.339초의 메서드
누적 시간을 확보했다. 배치 보정은 직렬 시간×4+호스트 병렬 시간×1의4worker
점유 비용 추정과 실제 수정 사례의 완료 비용을 사용한다. 이는 실제 실행시간의
보장이 아니며 최종 전체 CI를 대체하지 않는다. 비용 보정으로5shard·4worker·
기존147개 상대 실행 순서·161개 병렬 대상과 기존 시간 제한을 변경하지 않는다.

### #938 VCS 설치 fixture의 소스 편성 — 2026-11-08

고정 VCS 소스를 원본 object store로 직접 재지정하던 설치 fixture는 동일 pin의
지연 fetch를3641회 반복한 뒤 인자 길이 한도에 도달했다. 기존 pin export 후
독립적인 depth-one·unfiltered bare mirror를 만들고 완전한 객체 연결 및
promisor/alternates 비의존을 확인한다. 실제 pip VCS 설치·공개 URL·pin·세 설치
방식은 유지한다. 이 보완의 raw22행으로 raw149628+helper1547=151175행이며,
정확한 상한은151176으로1행 여유를 유지한다. #938 전용 전환의 현재 목표도
151176이며 허용 기준148783/150770·cap-map·18000/3600초는 그대로다.
이전151154는 수정본63e40f41의 기록이다. 진단 메시지 추가는 raw0행이다.

### #938 이전 리비전 거절 fixture의 합법적 예산 편성 — 2026-11-08

이미11회 호출·2라운드를 쓴 과업의 RESUME은 provider 제출 없이 거절한다.
뒤의 양성 작성은 실제 NEW_TASK 결정·새 ID@1과 별도 예산으로 실행한다.
이전 리비전 음성4회 호출은 이미 있던1라운드 과업의 실제 RESUME에 배치해
같은 과업의 오래된 초안 거절을 유지한다. 원래40회 예정 호출·역할·출처·
Apply 부정 검사를 보존한다. 이 정합성 보완의 raw40행으로 raw149668+
helper1547=151215행이며 상한151216으로1행 여유를 유지한다. 전용 전환은
정확한148783→151216/150770→151216와 기존 cap-map·18000/3600초만 허용한다.
이전151176은88ce6405의 소스 편성 기록이다.

#938 추가 원인 관측은 응답을 변경하지 않는8건 한정 forwarding observer를 두 실패 사례에 붙인다. 호출 전 쓰기 거절은 공급자 응답을 예약하지 않고 실제0회 제출을 검사하며, 독립 DISCUSS는 SINGLE 모드의 기존2회 응답을 사용한다. 도달 불가능했던 callback의2개 검사는 실행된 증거로 집계하지 않는다. raw149689+helper1547=151236이며 정확한 상한은151237이다. ID·subTest·전체 cap-map·18000/3600초 제한은 유지한다.

#938의 공유 요청 생성 거절은 기존 traceback에서 한도·사용 호출 수·최소 필요 호출 수와 lineage 유무만 추가 관측한다. 상위 고정 실행 프레임은 cap·문서 노드 유무·typed projection의 호출/라운드 정수만 기록한다. 반환·예산 검사·provider 제출은 변경하지 않는다. 이 임시 관측20행을 포함한 raw149709+helper1547=151256의 상한은151257이다. 기존 ID·subTest·cap-map·18000/3600초 제한은 유지한다.

#938의 이전 초안 검증은 초기 pending D@1 제안을 provider-free REJECT한 뒤 공개 RESUME D@2를 먼저 수락한다. 기존 specialist/synthesis4회는 그 제안의 Confirm으로 이동한다. 2front+4draft+6미래검토예약=12로 한도를 지키며, 실제 D@2 초안에 대한 D@3의4개 거절 검사를 유지한다. 기존 총40회와 동일한2개 준비 호출, 최종 task10회/1round는 변하지 않는다. 이 순서 보완1행으로 raw149710+helper1547=151257이며 현재 상한151257에 여유 없이 맞춘다. 시간·ID·subTest·cap-map은 유지한다.

최신 main #931의 이전 USER 근거·준비 평가 정렬을 기준 #839에 통합한 뒤 #938에 반영했다. 기존938 독립27검증·복구40제출·패키징 완전 pin 검사는 보존한다. 병합 후 raw149680+helper1547=151227로 기존 상한151257 안에 들어오며, 최종 원인 관측 제거와 완료 비용 편성 시 정확한 최종 상한을 다시 고정한다. 원래147순서·161대상·5shard·4worker·시간 제한은 유지한다.

#938 마지막 소유 관계 관측44행의 편성을 먼저 고정한다. 최신 통합raw149680에44행을 더한149724+helper1547=151271이며 임시 상한151272로1행 여유를 둔다. 기존cap-map/ID/subTest/시간과 원래147순서는 유지한다. 이 helper는 실제 한도·정확한Confirm 제안·unique budget anchor의 scalar 관계만 관측하고 진단 후 제거한다.

#938의 취소된 Draft guard는 GitHub가 needs평가 전에 취소한 완료 job의 이름을 조건식 원문으로 남기는 경우도 exact일치로 식별한다. 알려진 완료 marker존재·completed·나머지 모든job종료 조건은 그대로 요구하며, 부분 job목록·누락/유사 marker·stale attempt·실행중 peer는 완료로 오인하지 않는다.75분 deadline·기존취소/force-cancel예약·check명·concurrency는 바꾸지 않는다. 실제 취소 실행42399269691에서 다른 job종료 후 약61분 잔류를 관측했고, 실제guard JavaScript의 가상시각8사례에서 기존3570초잔류가 해당완료입력에만 즉시종료로 바뀌는 것을 확인했다. 전체테스트통과 증거는 아니다.

#938의 마지막 예산 원인은 과거 비용 오합산이 아니라 미래 준비1+최종검토4의 정상 예약이었다. 사용6인 B는 front1만 남아2-call 그룹을 시작하지 못한다. B2는 정확한0호출/REQUEST_NOT_SUBMITTED/기존scope유지를 검사하고, 원래혼합premise의긍정검증과실제6호출은새구조화선택C@1로옮긴다. 총provider모의호출은증가하지않는다. 임시observer90행제거와정정31행으로raw149665+helper1547=151212, 최종상한151213의1행여유를고정한다. 기존2542ID/전체cap-map/subTest/147상대순서/161병렬대상/5shard/4worker/18000·3600초를유지한다.

main #947 통합 후 raw149666+helper1547=151213에 D06 한 곳의 history512KiB 설정과 기록된 payload 크기 검사19행을 더한다. 최종 raw149685+helper1547=151232, 상한151233이다. production의 history256KiB와 provider/schema/payload/전체 한도는 변경하지 않고, callback·40+2 provider 호출·ID·subTest·시간을 유지한다.

#938 남은C Confirm의첫실패진단34행은반환/큐/provider호출을바꾸지않고정규화된최초실패와기록된validation label만제한적으로관측한다. raw149719+helper1547=151266, 임시상한151267이며진단후제거한다. product budget/counter·ID·subTest·cap-map·147순서·161대상·시간제한은유지한다.

측정된N Confirm실패는세specialist정상/Lead0호출의history269133>262144였으므로응답을늘리지않고그사례도512KiB history allowance를사용한다. N진단제거·공통기록크기검사·D06완료prefix round1/current-step0분리·한정fixture첫bind진단을합친순증6행으로raw149725+helper1547=151272,상한151273이다. 기존ID/subTest/cap-map/provider호출/시간은유지한다.


## #839 후속 revision 연결의 순수 계약 소스 편성 — 2026-11-08

확인한 같은 문서의 다음 revision을 이전 노드 연결과 비교해 거절하는 AC8 결함은
기존 순수 계약 ID에서 먼저 검증한다. Runtime·workspace·schema·provider를 준비하지 않고,
정상 revise/reserved·단계 전환과 정확한 후보 입력 보존, 오래된 출처·다른 과업·문서·
건너뛴 revision의 거절을 검사한다. 최종 영향 검증과 전체 CI는 계속 요구한다.

기존 #938 통합 소스 151369행에 순수 계약 62행만 더해 **raw149881 + helper1550 = 151431**로
편성한다. fixture 상한은 정확히151431이며 기존 기준148783/150770에서 이 정확한 목표로의
전환만 허용한다. 인접 상한·다른 기준·cap-map 변경은 여전히 거절한다. 기존2544개 ID,
전체 subTest cap-map, K의10개 cap, timing fixture, 5shard·4worker·18000/3600초는 유지한다.

## #1039의 문서 노드 정책 분리 소스 배정

사용자의 테스트 source 행 추가 포괄 승인을 이 전달에도 적용한다.
기준 main `6e5ede108f572ee411f0311c3fd504bcc559363e`의
raw147690/support3425/legacy1550, 총152665행에서
기존 Candidate 조립 Case의 실제 owner/spy/keyword 연결32행,
기존 RAG graph·packaging 검증14행, 기존 예산 정책 Case16행을 계상한다.
최종 raw147752/support3425/legacy1550, 총152727행(+62)이며
정확한 source-only `152665→152727` 전이만 허용한다.
일반 정책 guard11행은 기존 비계상 scope에 있으며 별도로 공개한다.

기존2544 ID·subTest cap합8690과 cap map 원문 및 digest,
394 timing weight group·162 guest profile·기존 실행 순서,
18000/3600초·최대4worker는 유지한다.
이전 source-only 전이와 인접·복합 거부 검증을 보존하며,
새 Case·시나리오·입력·subTest·시간·worker 상한 증가는 없다.
이 배정은 소스 구조 변경에 필요한 검증 비용만 계상하며
Storyruntime의 실제 성능 회귀를 허용하는 예외가 아니다.

## #1040의 현재 Lead 근거 재검증과 기존 Case 분리 배정

사용자의 테스트 source 행 추가 포괄 승인을 이 전달에도 적용한다.
기준 main `263a252ff09c5c9708df93ca0627aff27a8177c1`의
raw147752/support3425/legacy1550, 총152727행에서
기존 두 메서드 본문은 1:1 이동하고 일반 import·클래스 선언20행,
기존 converter 호출의 공개 인자 연결12행,
기존 graph 검증의 새 owner·Root incoming 확인26행,
기존 공개 helper 소유권 검증6행과 packaging 경로1행,
기존 예산 정책 Case19행 및 id_moves 지원3행을 계상한다.
최종 raw147836/support3428/legacy1550, 총152814행(+87)이다.
일반 combined 정책 guard16행은 기존 비계상 scope이며 별도로 공개한다.

허용 전이는 정확한 source `152727→152814`와 기존 두 ID의 1:1 이동을
결합한다. schema1, 전체18000초·shard3600초,2544 ID·cap합8690을 유지하고
cap digest는 `d72ded85920beccddd24ee08ca2be40c8963d0832366ce07d211f67684033335`에서
`c2a287a57fa759f2c1b984c2a3aedf171aa8a08f1ef8032fbd09180079b3fc34`로만 전이한다.
actual origin263a와 기존 receipt 단계를 보존한 닫힌 두 ID 이동을 검증한다.
과거 source/ID 전이, 인접 source·cap·복합 변경의 거부 검증은 유지한다.

기존 class pool3548418706µs를 canonical quotient/remainder 규칙으로 분배해
기존9메서드2903251668µs와 이동2메서드645167038µs로 나눈다.
전체 weight pool53351213361µs를 보존하며 group394→395를 계상한다.
hosted162개 ID는 1:1 이름 전환하고 class25→26, profile은
`audited-162-v7→audited-162-v8`로 갱신한다. runner/LPT 알고리즘과 최대4worker는 유지한다.
실제 편성은504/676/631/732/1이며 기존1773개 메서드의 shard 배치가 달라진다.
이를 같은 전후 실행 편성으로 간주하지 않고 전체 CI·시간 비교에 반영한다.

새 Case·시나리오·subTest·시간·worker 상한 증가는 없다.
필요한 검증 소스 배정과 profile 이름 전환은 실제 Storyruntime 성능 회귀를
허용하는 예외가 아니다. 변경 전 정상 측정으로 고정한 오차 범위를 유지한다.


## #1043의 현재 작성 권한·편집 자료·입력 자격 분리 배정

사용자의 필요한 테스트 source 행 추가 포괄 승인을 적용한다.
기준 main `d66b50e93f3a5a09748fb9a90feecf326124333e`의
raw147836/support3428/legacy1550, 총152814행에서
raw147608/support4671/legacy1550, 총153829행으로 +1015행을 계상한다.
raw는 -228행, support는 +1243행이며 기존 미확인1550행은 유지한다.
이동 본문은 한 번만 세며 source ledger와 실제 counter를 정확히 맞춘다.

Recommendation support의 순증 +799행은 기존 미계상797행과 실제 추가 import2행이다.
앞선 +798 예상은 공유 source-start의 실제 ROSTER import1행이 더 필요해 정정했다.
이동된 기존 helper89행과 specialist/artifact fixture·producer 본문은
기존 charge의 단일 전이이며 별도 신규 코드로 중복 계상하지 않는다.
나머지216행은 실제 새 파일 header·소비 import·공개 인자 연결·기존 구조 검증 등의 비용이다.
`tests/suite_budget.py`의 기존 엄격 pair 검증 추가16행은
기존 frozen source charge 밖의 generic 도구 비용으로 별도 공개한다.
이 계상은 새 Story runtime 기능이나 새 테스트 Case·시나리오를 추가하지 않는다.

기존 Case3개를 1:1 이동하며2544 ID·cap합8690과 나머지 모든 ID별 cap을 보존한다.
`152814→153829`는 해당3개 ID 재편·source ledger·기존 대표 정책 Case의
정확한 closed 검증과 함께 적용한다. schema/format/token은 유지하고
`audited-162-v8`의 실제 내용·manifest digest만 재계산한다.
hosted ID162개·전체 timing weight pool을 유지하면서 실제 class26→29,
weight group395→398을 명시한다. 전체18000초·shard3600초와 최대4worker는 유지한다.

최종 공식 CI와 변경 전 고정 오차범위에 따른 실제 시간 비교는 별도 완료 조건이다.
양의 개별 변화를 기록하고 실제 Story runtime 회귀는 실패로 판단한다.
사용자가 허용한 미세 변동·전체 시간에 큰 지장이 없는 정책 검증 비용은
실제 변화와 근거를 공개해 판단하며 영향이 없다고 표시하지 않는다.

## #1044의 문서 계획 선택·뷰 정책 분리 소스 배정

#1043을 통합한 main `e6bf42bc3e7e9e732f80010c5c16f5c4d792d262`의
raw147,608/support4,671/legacy1,550, 합계153,829행을 기준으로 사용자의 필요한 행
추가 포괄 승인을 적용한다. 기존2Case·전체285assertion·음성17개·cap0/0·입력/준비·MRO와
자원 수명을 보존한다. 순수 Case는 broad history projection의 실제 책임을 반영한
`tests.test_collaboration_history_projection.CollaborationHistoryProjectionTests`로 옮기고,
Runtime Case는 `tests.test_document_plan_views.DocumentPlanViewsTests`로 옮긴다.

실제 재계수는 raw147,717/support4,674/legacy1,550, 합계**153,941행(+112)**이다.
테스트 이동·header/import·원래 goal 연산 전달·필수 graph/API/packaging 검증과
기존 stage 지원은+93행(raw+90/support+3), 기존 예산 정책 Case의 새 정확 전이·이전 snapshot
복원·neighbor/schema/time/caps 거절 검증은+19행이다. generic strict guard16행은 기존
frozen counter 밖의 물리 비용으로 별도 공개하며 이곳으로 assertion이나 시나리오를 옮기지 않는다.
기존 Recommendation 지원797행을 다시 청구하거나 legacy1,550행을 공제하지 않는다.

정확한 source-only `153829→153941` 쌍, schema1·Case2,544/cap합8,690·시간18,000/3,600초와
닫힌 before/after 전체 cap digest를 함께 요구한다. 원래 두 cap0 ID만1:1 rekey하며 다른 cap은
동일하다. 과거 모든 receipt/stage·정책 전이·부정 경계와 snapshot 복원은 유지한다.
weight는398→399 group으로 편성하지만 총pool53,351,213,361µs는 같다. hosted162개 중
Runtime1개 ID만 rekey하고 hosted class29·기존 launch 위치37·worker4·audited-162-v8
token/format/version을 보존한다. 새 Case·subTest·시간/worker 상한 증가는 없다.
실제 실행·성능·공식 리뷰·통합은 별도 증거로 판정하며 source 예외로 면제하지 않는다.

## #1045의 추천 요청·결정·실패 종료 정책 분리 소스 배정

사용자의 필요한 테스트 source 행 추가 포괄 승인을 적용한다.
기준 main `d34eee7385bc869b60cda45c69f6ffaf68c3cf9b`의
raw147,717/support4,674/legacy1,550, 합계153,941행에서
raw147,854/support4,674/legacy1,550, 합계**154,078행(+137)**을 계상한다.
공개 API·결과 타입 및 패키징의 기존 경계 검증은73행, 실제 새 의존을 반영한
graph 검증은48행, 기존 예산 정책 Case의 정확 전이·snapshot 복원·인접 및
schema/time/cap 복합 거절 검증은16행이다. support 순증은0이며 기존 미확인
1,550행을 유지한다. generic strict guard11행은 기존 frozen counter 밖의
물리 비용으로 별도 공개하고, 테스트 본문이나 시나리오를 이곳으로 옮기지 않는다.

정확한 source-only `153941→154078` 전이는 schema1·전체2,544 ID와 각 cap의
완전한 동일성·cap합8,690·시간18,000/3,600초를 함께 요구한다.
새 raw 배정만 source ledger에 기록하고, support 파일·기존 Case 이동 receipt와
과거 모든 source/ID 전이·부정 경계·snapshot 복원은 보존한다.
Case/ID/class/module 이동이나 빈 Case 이동 receipt를 추가하지 않는다.
timing weight와 전체 pool53,351,213,361µs, hosted162개·class29·기존 실행 순서와
명시적 hosted profile 전이는 아래 격리 보완을 따르며, format·최대4worker를 유지한다.

새 requests owner의 기본 focused 선택은 실제 순서 오류를 검출한 기존 응답 별칭
Case이며, 새 decisions owner는 기존 first2를 기본 선택으로 둔다. 기존 preparation의
생산 파일과 owner 선언은 원본 그대로 보존해 기존 full 영향 경로를 유지한다. 기존6Case와
수정 전 first2 정상3회·전체 before full3·별도 원 assertion RED/GREEN은 각 모집단과
source를 구분해 보존한다. 이번 계상으로 기능·시나리오·Case/subTest·시간 상한을
늘리지 않는다. 실제 Story 회귀·미세 변동·예산 정책 Case의 시간은 앞의 현행 기준으로
판정하며, 최종 같은 source의 영향/전체 CI·리뷰·통합은 별도 완료 조건이다.


### #1045의 기존 터미널 Case process 격리 보완

원래 전체44101936014와동일source 재수집44113371385에서 기존
`RawExternalViewLifecycleTests.test_live_host_owns_geometry_color_events_screen_and_restoration`
한Case가 ESC byte당50ms 경계에서오류로종료됐다. 관련production/test11파일과
806Case 선택·serial/launch 순서는같으며, 단독before/current는각PASS였다.
원인과격리효과는미확정이다. 원실패와source/환경/Case13내부시나리오를보존한다.

#1045 전달의 명시profile은 `audited-163-v9`로개정한다. 기존162launch 상대순서와priority를
유지한채해당기존1ID만마지막에명시한다. 같은class의나머지기존10Case는
명시serial목록으로닫아mixed9→19, hosted class29→30을기록한다.
Case본문·MRO·per-Case setUp/cleanup·실제IO·50ms·defaultGC/clock은바꾸지않는다.
unknown/new/missing method·disjointness·full-class union·환경/deadline/capacity/cleanup
거절은유지하고자동eligibility확장을허용하지않는다.

전체2,544Case·cap합8,690·실제subTest8,340·18,000/3,600초·최대4worker를유지한다.
399개classweight group과53,351,213,361µs 수치pool·class/mixed/LPT알고리즘 및
전체shard ID배정을유지한다. full-4의같은806Case는serial754→753/guest52→53으로
배치한다. 추가process·startup·cold import/discovery·정리는실제추가작업이며
Case/원본합산/wholewall의관측과기존사전band로판정한다. 비용0·감소상쇄·clock/GC/order
보정으로인정하지않는다. 격리실패나실제회귀를새상한·skip·Case완화로숨기지않는다.

profile등록11행은현재counted_support_files밖의기존runner설정데이터비용으로
별도공개한다. Case본문/시나리오/검증내용을도구로이관하지않는다.
기존contract7개상수갱신의ordinary행증감0이며현재raw147,854/support4,674/
legacy1,550, source상한154,078을그대로유지한다. source-only153941→154078배정과
기존Case receipt·budget fixture·numeric weights는변경하지않는다. 기존generic
strict guard11행의별도공개와구분하여추가profile설정11행을공개한다.

같은current HEAD의첫전체N1안에있는full-4를격리canary로검증한다. 806Case·target의
실제guest진입·53guest receipt/최대4/정리를확인하고, 나머지4shard까지성공·source/env/
전체receipt가검증된경우에만이동일실행을정상전체N1로인정한다. 별도canary와전체N1을
중복실행하지않는다. 새profile의정상전체3회·모든Case시간/원본합산/wholewall·리뷰종료를
완료조건으로두며원실패2회는정상표본으로재사용하지않는다.


## #1046 첫 D안의 소스 배정 기록

이 절은 성능 게이트를 통과하지 못한 첫 D안의 이력이다. 실행 클래스·weight 그룹·이관 ID·소스 배정의 최신 계약은 뒤의 테스트 정의 파일/실행 정체성 재분리 절과 현행 예산 파일을 따른다.

사용자의 모든 이슈에 대한 행 추가 승인에 따라 기존 실제 154,078행에서
raw148,037/support4,677/legacy1,550, 합계 **154,264행(+186)**을 계상한다.
기존 Case 두 건의 전체 메서드를 1:1 이동하며 새 헤더·클래스 +40행,
기존 RAG/API·의존 그래프·패키징 검증 +124행, 기존 예산 정책 Case의
정확한 전이 검증 +19행, ID 이관 support +3행이다. 기존 Case 본문과
공통 상수의 공개 이름 이관은 순증 0행이며 이전 배정·검증을 삭감해 상쇄하지 않는다.
`tests/suite_budget.py`의 기존 전이 guard는 동결 source 범위 밖의
ordinary16행/physical17행 증가로 별도 공개한다.

정확한 `154078→154264` 전이는 schema1·전후 Case2,544개·각 cap의
실제 digest와 두 건의 닫힌 1:1 ID 이관 receipt·소스 원장만 함께 허용한다.
기존 `153941→154078` 배정과 모든 역사 receipt·negative 검증은 유지한다.
공유 상수는 `tests.lead_fixtures.specialist_routing.ADMISSION_BRIEF` 한 곳이
소유하며 기존 소비자의 로컬 이름과 평가 시점을 보존한다.

현재 hosted 프로필은 `audited-163-v10`이다. #1045의 v9 기록을 보존하고,
기존 두 ID만 새 owner의 ID로 대응시켜 전역 163개 launch의 논리 순서·priority를
유지한다. 실제 class는30→32, mixed는19 그대로이며 최대4worker다.
기존 class pool의 canonical quotient/remainder 몫으로 두 그룹만 분리하여
전체 수치 pool53,351,213,361µs를 유지하고 group399→401로 기록한다.
같은 LPT 알고리즘의 분할은570/540/627/806/1 Case이며, shard 구성은 바뀐다.
기존 개별 shard와 모집단이 같다고 간주해 시간을 직접 비교하지 않는다.

전체 Case2,544개·cap합8,690·실제 subTest8,340과 18,000/3,600초 상한을
유지해야 한다. ID 이관·소유권·프로필·분할·선택 결과는 실제 공식 실행으로
확인하며, 정적 계획이나 오류 검출 실행의 성공을 최종 전체/성능 성공으로
대신하지 않는다. 정상 전후 첫 전체 관측은 각각1회이며 증가 항목만 같은 조건의
각각 총3회 근거로 재판정한다. Story runtime의 실제 회귀·미세 변동·예산 정책
검증 시간은 앞의 현행 기준을 적용한다.


### #1046 테스트 정의 파일과 실행 정체성의 재분리

첫 D안의 별도 TestCase2개는 실제 클래스30→32·weight그룹399→401·1,914ID 재배정을 일으켰고, CLI 도움말의 같은 FULL 문맥 정상3회 중앙값35.112702→40.924419초 증가가 확인돼 통합하지 않았다. 이 원자료와 최초684양수·별도직렬679·동일FULL426 자료를 보존한다. 집중 선택의25.037724→25.035432초로 이 증가를 상쇄하지 않는다.

수정안은 원 concrete Case가 도메인 plain class의 같은 함수 객체를 직접 바인딩한다. 원 MRO·fixture 수명·Case ID와399 weight bytes를 유지하고, 원163 launch순서/mixed19/실제30클래스를 audited-163-v11로 감사한다. 새 도메인 정의 module은 등록 owner의 실제 기존 focused ID로 선택하고, bound 함수의 실제 정의 module도 검증한다. full/shard/hosted/LPT·기본GC·18,000/3,600초·최대4worker는 변경하지 않는다. 실제 collector/모듈선택/동일HEAD CI와 성능 게이트의 통과는 별도 공식 증거가 필요하다.

현행 소스 계상은 raw148,078 + counted support4,677 + 기존미확인1,550 = **154,305행**이다. 기준154,078 대비 총227행(raw224/support3)이며, 실패한 D154,264 이후41행을 포함한다. 필요한 추가 행은 사용자의 모든 이슈 소스 행 포괄 승인을 적용했다. 신규 Case·시나리오·subTest와 시간·worker 예외는 없다. 기존 범용 selector/runner 도구의 변경은 원래 계상 경계 밖의 비용으로 별도 공개하며, 테스트 본문/단언을 도구로 옮겨 누락시키지 않는다. receipt14는 두 실행 ID 재키잉을 취소한 moves0·전후 caps digest동일 상태이며, 앞선13개 단계의 원기록과 검증은 보존한다.


## #1048 응답·요청 자료·Lead 의미 정책 분리 소스 배정

사용자의 필요한 행 추가 포괄 승인을 적용한다. 수락 main
`aac5d831437a5bcb4fdbc35f197eb3d4affb422b`의 raw148,544/support4,680/legacy1,550,
합계154,774행에서 raw148,889/support4,689/legacy1,550, 합계155,128행으로
정확히354행(raw345/support9)을 계상한다. 기존 네 Case의119물리행·35assert·cap3을
정의 모듈로 옮기고 필수 helper3개를 단일 소유로 연결하며, 실제 공개 API·namespace·
graph·packaging·선택/예산 경계의 기존 검증 비용을 포함한다. 이동 본문은 한 번만 세고
기존 미확인1,550행과 이미 계상한 지원 코드를 공제하거나 다시 청구하지 않는다.

source-only `154774→155128` 전이는 기존 schema1·Case2,544·각 ID/cap 및 전체 cap8,690의
동등성, 기존 시간18,000/3,600초와 함께 검증한다. 기존14개 이관 receipt·399 weight·
163 profile/mixed19·30개 실행 클래스와 최대4worker를 바꾸지 않는다.
`tests/suite_budget.py`의 정확 source 전이 guard17ordinary/17physical행은
기존 frozen 계상 경계 밖의 물리 비용으로 별도 공개하며, stage3·stage4 추가분은0행이다.
테스트/단언을 그곳으로 옮겨 비용을 누락시키지 않는다. 신규 Case·시나리오·subTest·
시간/worker 예외는 없다.

이 배정은 #1048의 현재 응답 계약·요청 값·Lead 의미 정책 분리 비용이다. 실제
Story runtime 성능 회귀는 실패로 판단하고, 미세한 정상 측정 변동과 테스트 예산
정책 Case의 전체 시간 영향에 관한 기존 사용자 기준을 유지한다. source 배정은
최종 기능·성능·전체 CI·리뷰 성공이나 이슈 완료를 뜻하지 않는다.

stage1 첫 커밋140행 배정 뒤 기존 incoming 기대집합2행을 보완해142행으로 정정했다.
stage2의9개 요청·전제·진단·정규화 API와 기존4owner 경계 검증은36raw행이다.
이36행은 초기35행과 decoder의 실제 supplier 기대집합 보완1행을 포함한다.
API qualname guard는 이름이 실제 바인딩된 기존 loop로 옮겨 단언과 물리 비용을 유지했다.
stage1+stage2의 현재 전 단계 배정은178행(raw169/support9)이었다.

stage3은 기존 Lead host 의미25개와 front 요청6개를 공개 owner에 연결한다. 필요한
기존 RAG API table31행·module import5행·packaging 경로2행·명시 export37행·
기존 supplier 기대집합9행·신규2owner graph32행, 합계116raw행을 추가 계상한다.
전체 #1048 현재 배정은354행(raw345/support9)이다. 기존 module의 annotation 방식을
보존하고 canonical 타입 공급·raw 주석 스타일·get_type_hints 검증을 구분한다.
기존 assertion·부정 사례를 유지하며 실제 graph와 공개 경계에 검증을 맞춘다.

중간154,914/154,916/154,951/154,952행 관측과 실패는 PR 이력에 보존한다.
미통합 이슈의 중간값마다 source guard를 누적하지 않고 수락 main154,774에서 현재
155,128로 가는 단일 정확 aggregate 전이만 갱신한다. 이후 실제 diff 비용과 기반 변경은
정확히 다시 계상하며 이354행을 다른 작업의 여유나 예산 완화로 전용하지 않는다.

마지막 잔여 단계는 원래 문서·task-offer·revision·front 예산·거절·proposal 판단을
기존7개 owner의22개 공개 API로 옮긴다. 조건부 lineage 값은 원래 guard/read 뒤 그 안에서
별도 순수 예산 함수로 전달하며, current_scope 객체·previous_scope 대입·late decision과
예외·I/O·callback 순서를 유지한다. 실제 기존 API 표22행·import2행·기존 export10행·
history export10행·planned-public-name1행·실제 supplier 기대집합15행,
합계60raw행을 추가 계상한다. stage3의155,068행에서155,128행으로 갱신하며
전체 #1048은 raw345/support9, 합계354행이다. 중간155,068행은 당시 이력으로 보존하고
source guard는 수락154,774에서 최종155,128로 가는 단일 aggregate pair만 유지한다.

실제 현재 graph는286모듈/1,768간선(+14/-0), DAG이다. 계획상1,764간선 전망과 달리
원래 task_identity_for_origin·receipt 타입·동일 USER_ACTOR의 필수 canonical 공급4간선을
실제 구현에서 더 계상했으며 상향 Root 경로·private/globals 위반은 없다. 기존 Case·assertion·
fixture·MRO·receipt·numeric weight·profile·generic17 guard를 보존한다. source 본문과 경계의
정적 복원은 기능·성능·전체 CI·리뷰 완료를 대신하지 않으며 최종 동일 source의 공식 검증을 유지한다.

## #973의 workspace·application journal 분리 소스 배정

`aac5d831` 기준 154,774행에서 기존 테스트의 소유자별 import·patch와 실제 모듈 경계를
확인하는 단언을 갱신하고 기존 Workspace 사례의 정의를 분리합니다. raw 148,630행, 추출 support 4,680행, 기존 보조
1,550행으로 **154,860행(+86)**입니다. 필요한 소스 행에 대한 2026-11-15 포괄 승인을
`154774→154860` 한 번에 적용합니다. 기존 2,544개 ID, cap 합 8,690, 18,000초 및
3,600초의 시간 상한, 최대 4 worker, shard 분할과 hosted profile을 유지합니다.

## #1048과 #973 main 통합의 소스 편성 — 2026-11-19

이 절은 #1048 C4의 155,128행과 #973 main의 154,860행을 통합한 현재 편성이다.
앞의 각 분리·소스 전이·측정 기록은 해당 snapshot의 이력으로 보존한다.
통합 main `3937eaed11e540cfd1a865a9c974e7f14bf1fdf4`와 #1048의 의미 정책 분리를
함께 유지한 실제 비용은 raw148,980 + support4,689 + legacy1,550 = **155,219행**이다.
main 154,860→155,219는 +359행(#1048의 기존354행+통합 정책 검증5행),
#1048 155,128→155,219는 +91행(#973의86행+통합 정책 검증5행)이다.
사용자의 필요한 소스 행 추가 포괄 승인을 적용하며 별도의 추가 여유는 두지 않는다.

정확한 source-only 전이 `154860→155219`와 `155128→155219`만 추가하고,
양쪽의 기존 `154774→155128`·`154774→154860` 및 모든 이전 허용·이웃 거부를 보존한다.
기존 개발 정책 메서드에 통합 전이와 인접 값 거절5행을 더했으며 새 Case·ID·subTest는 없다.
`tests/suite_budget.py`의 기존 frozen 계상 밖 generic guard는17ordinary/17physical행을
그대로 유지한다. 통합 guard는 같은 줄을 교체했으므로 이 부분의 추가 비용은0행이다.
기존 support 원장4,689행과 미확인 legacy1,550행을 누락·공제·중복 청구하지 않는다.

실제 통합 Runtime graph는298모듈/1,822간선, DAG이다. 상대 import graph는1,819간선,
controller graph는1,688간선이며 module index는299행이다. 단순히 두 그래프를 더한
전망값으로 처리하지 않고 실제 선언·공급자·109개 graph 기대를 독립 대조한다.
전체2,544개 ID와 cap-map/cap합8,690·실제 subTest8,340·hosted163개/30클래스·399weight·
최대4worker 및18,000/3,600초 상한을 유지한다. 실제 실행 결과·현재 source identity·
전체 CI·리뷰 종료는 별도 완료 조건이며, 통합 전 C4의 시간 판단을 새 head의 성공으로 쓰지 않는다.

## #974의 Git 리소스·커밋 책임 분리 소스 배정

`ae1fe479` 기준 155,219행에서 Git 경계 패치, 새 책임의 직접 import 그래프 및
예산 경계 검증을 갱신합니다. raw 149,155행, 추출 support 4,689행, 기존 보조
1,550행으로 **155,394행(+175)**입니다. 2026-11-15 포괄 승인을 실제
`155219→155394` 소스 전이에 적용합니다. 기존 2,544개 ID, cap 합 8,690 및
샤드·시간·worker 상한을 유지합니다. 통합 그래프는 314모듈, 1,914간선입니다.

### #1049 Consensus 의미 소유권 분리의 소스 전이

#1049는 기존 세 정의의 의미 법칙을 실제 도메인 owner 3개·공개 API 15개로 옮긴다.
기존 Case·ID·subTest cap·fixture·profile·weight·launch와 시간·worker 상한은 유지한다.
사용자의 모든 이슈에 대한 소스 행 추가 사전 승인을 적용한다.

- 정확 source-only 전이는 **155,219 → 155,318행(+99)**이다.
- raw **149,079** + support **4,689** + legacy **1,550** = **155,318**이다.
- 기존 mapper consumer/import 전이 **+1**, 기존 API·export·namespace·graph·packaging
  검증 **+82**, 기존 예산 정책 Case **+16**을 각각 공개한다.
- generic `suite_budget.py`의 정확 전이 분기는 별도 **ordinary 17 / physical 17행**이다.
  이 비용은 위 canonical charge 밖이며, 기존 support/legacy credit으로 재계상하지 않는다.
- 기존 source 전이 이력·음성 검증·schema와 tuple 계약을 유지한다. 새 strict pair는
  **155,219 → 155,318**만 추가하고 인접 source 값 및 Case/subTest·시간 완화는 거부한다.

같은 테스트 파일의 기존 Root handoff consumer 때문에 원래 collection 단계의
`StoryRuntime` import는 유지한다. 순수 mapper 호출은 실제 공개 owner로 옮기되,
파일 전체의 Root import 독립이나 준비 비용 제거를 주장하지 않는다.
개발 정책 검증에는 승인된 목적별 시간 기준을 적용하고 실제 비용을 기록한다.
Story runtime·CLI·I/O·process·자원 수명 기능의 실제 회귀 기준은 완화하지 않는다.

### #1049와 #974 통합 소스 배정

#974 main `a5824011928ba2a94ef3e454bd102f819e80d022`와 #1049의
`821fd48213edafa1067287ffa34e84ec5ce8ebf7`를 정상 merge로 결합한다.
위 두 source-only 전이 이력과 검증은 각각 보존하며 새 현재 배정을 별도로 기록한다.

- 통합 source 한도는 **155,510행**이다.
  raw **149,271** + support **4,689** + legacy **1,550** = **155,510**이다.
- #974 main **155,394 → 155,510(+116)**은 기존 #1049의99행과
  기존 BudgetCase 안의 통합 검증17행으로 구성한다.
- #1049 이전 head **155,318 → 155,510(+192)**은 main의175행과
  같은 통합 검증17행으로 구성한다.
- 새 generic source-only 분기 **ordinary 17 / physical 17행**은
  canonical Python source charge 밖의 별도 비용이며 숨기거나 support credit으로 돌리지 않는다.
- 두 정확 pair **(155,394,155,510)**, **(155,318,155,510)**만 추가한다.
  원래 history·schema·인접 source 한도·Case/subTest·시간/cap 복합 거부를 유지한다.
- Case/ID·시나리오·subTest cap·fixture/MRO·weight/profile/launch·시간·worker
  상한을 확장하지 않는다. 소스 행 증가는 기존 전역 사전 승인을 적용한다.

기존 소스의 공식 결과와 새 main 통합 결과를 구분한다. 실제 결합 source의
공개 API·graph·source 예산·선택 검증과 필수 전체 CI를 다시 확인한다.

## #1059 — Antigravity rules의 실제 소유와 기존 사례 정의 분리

이번 변경의 실제 소스 계수는 **155,583행 = raw149,344 + support4,689 + legacy1,550**이다.
기준 main `ef92fa9738`의 155,510행 대비 **charged raw +73행**, support/legacy 증감은 0이다.
기존 본문/helper의 단일 이동은 순증 0이며 정의 파일의 import22행과 doc/class/alias3개/
원래 class의 definition import/같은 fake의 두 번째 namespace 연결이 29행, 기존 공개 API·graph·
packaging 정책 Case가 18행, 기존 예산 Case의 정의/정확 전이 검증이 26행이다.
범용 `tests/suite_budget.py`의 신규 정확 guard **17 ordinary/17 physical행**은 기존 도구 계상
범위 밖의 실제 비용으로 별도 공개한다. 테스트/단언을 그 도구로 옮겨 비용을 숨기지 않는다.
필요 행 추가에는 사용자의 포괄 승인을 적용하며 별도 승인 요청을 반복하지 않는다.

first3의 전체 본문·guard와 단일 소비 helper2행을 plain `AntigravityRulesDefinitions`로 한 번
이동하고 원래 TestCase가 동일 함수를 직접 바인딩한다. 기존 Case/MRO/fixture/입력·77개
assertion·원래 first3 cap3/0/10을 보존한다. wrapper·Case/module/id 위장·새 Case·시나리오는 없다.
기존 모듈 import가 남으므로 small-file-only collection 또는 cold import 비용 0을 주장하지 않는다.
실제 definition owner와 bound 함수의 원산지 검증을 등록하고 현재 전체 2,544 ID·cap합8,690,
audited-163-v11·30 profile 클래스·399 weights·원163 launch·기본 GC/clock·시간/worker를 유지한다.

정확한 source-only **155,510→155,583**만 기존 positive/neighbor/schema·ID/cap·시간/worker·
compound negative 보존 하에 허용한다. helper의 FD/inode/read/write/temp/replace/cleanup 순서와
기존 실제 부정 사례를 유지하며 모든 FD 오류 분기에 전용 oracle이 있다는 근거를 만들지 않는다.
동일 newline 오류의 기존 assertion RED, 고정 정상 전후3회, 실제 definition/선택/영향과
최종 현재 소스의 전체 CI·유한 시간 평가·리뷰·통합은 각각 공식 실행 근거가 필요하다.
이 소스 계상과 정적 역AST는 런타임·성능 PASS가 아니며 기능 Case의 회귀를 면제하지 않는다.

공식 첫 후보 검증에서 발견한 future annotations 누락과 예산 Case의 실제 provider 의존성
두 개를 수정했다. 기존 Case/단언/fixture는 유지하며, 실패 후보의 시간은 정상 표본에서 제외한다.

## #1060 — Backend 응답 복원과 실제 테스트 정의 소유권

기준 main `a78d2ec85a`의 155,583행에서 실제 **155,687행 = raw149,448 + support4,689 + legacy1,550**으로
charged raw가 104행 증가한다. 기존 본문과 공용 producer 다섯 개의 단일 이동은 순증 0이다.
직접 테스트 정의·producer 연결 24행, 기존 공개 API·graph·packaging 검증 46행,
기존 예산·실제 정의 선택 검증 34행을 포함한다. 범용 `tests/suite_budget.py` guard 17행은
기존 frozen charge 범위 밖 비용으로 별도 공개한다. 사용자가 포괄 승인한 필요한 행만 추가한다.

`BackendReplyDecodingDefinitions`의 실제 함수 세 개를 기존 Case가 직접 바인딩한다. 원래 41개 단언,
cap 5/13/0과 fixture·MRO를 보존한다. 기존 producer 다섯 개는 새 실제 공개 소유자에 한 번 두고,
원래 소비자는 직접 import한다. 이 모듈의 직접 선택 세 개와 conversation 공개 소비자를 포함한
소스 영향 선택 세 개를 구분한다. 기존 전체 Case/ID·cap·profile·weights·시간·worker 상한은 유지한다.

정확한 source-only **155,583→155,687**만 추가한다. 기존 schema·인접 한도·ID/subTest·시간의
거부 조건과 정확한 이전 전이 쌍을 유지한다. 동일 newline 오류에 대한 기존 단언, 정상 전후 세 번,
영향 범위와 현재 소스 전체 CI를 각각 검증한다. 개발 정책 검증 시간은 실제 비용을 기록하고 전체
영향을 확인한다. Story runtime 기능 사례의 실제 추가 작업이나 회귀는 별도로 조사한다.

## #1063 — Codex 정의 원본과 스테이징 바이트 조립 분리

기준 main `7b40204286`의 155,687행에서 실제 **155,717행 = raw149,478 + support4,689 + legacy1,550**으로
늘어난다. 기존 API·그래프·패키징 검증 26행과 기존 예산 정책 Case의 정확한 소스 전이 검증 4행이다.
`tests/suite_budget.py`의 동일 cap·schema·시간 조건에 정확한 155,687→155,717 쌍을 추가하며
일반 도구의 물리 행 및 계상 행 순증은 0이다. 기존 Case, subTest, ID, 시간과 worker 상한을 유지한다.

`codex.definition-sources` 선택은 기존 집중 3개와 확대 6개를 기존 정규 ID로 연결한다.
기존 줄바꿈 오류는 기존 바이트 합계 단언으로 이동 전후 대조하고, 동일한 집중 전후 3회 및
현재 PR 헤드의 전체 CI를 기록한다.

## #1064 — Antigravity 복구 증거 해석과 판정 분리

기준 main `89439136d8`의 155,717행에서 실제 **155,785행 = raw149,546 + support4,689 + legacy1,550**으로
늘어난다. 기존 복구 사례 7개의 정의 및 별칭 이동 18행, 기존 API·그래프·패키징 대조 31행과
기존 예산 Case의 정확한 소스 전이 및 정의 확인 19행이다.
`tests/suite_budget.py`의 같은 cap·schema·시간 조건에 정확한 155,717→155,785 쌍을 더한다.
일반 도구의 계상 행과 물리 행은 그대로다. 기존 정규 ID와 subTest, 시간 및 worker 한도를 유지한다.

`antigravity.recovery-matching`의 집중 선택은 기존 3개다. 확대 선택은 기존 복구 클래스의 7개와
기존 공개 어댑터의 fresh/resume·불완전 종료 검증 1개다. 정의 모듈 선택은 기존 복구 사례 7개를 연결한다.

## #1067 provider thread 기록과 세션 시각 분리

기준 main `a57b837271`의 테스트 소스 155,785행에서
**155,842행(raw 149,603 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 API·그래프·패키징 검증에 53행, 기존 예산 Case의 정확한 소스 전이 검증에 4행을 쓴다.
기존 안전하지 않은 thread ID 검증은 실제 소유 API를 직접 호출하며 소스 행 증감은 없다.
예산 전이는 기존 제약에 정확한 155,785→155,842행 전이를 추가한다.
기존 정규 Case ID 2,544개, subTest 상한 합계 8,690개, 실행 시간과 worker 상한을 유지한다.

`provider.thread-records`와 `provider.session-timestamps`는 각 파일에서 기존 Case 3개를 집중 선택한다.
두 소유자의 확대 선택에는 같은 기존 Case 11개가 포함된다. 두 집중 선택을 합친 기존 6개로
변경 전후 각각 3회 성능을 측정한다. 기록 저장이 어긋나는 같은 결함이 변경 전후에 기존
Antigravity 공개 경로의 저장 값 단언에서 검출되는지 별도로 확인한다.

## #1069 세션 접근 claim의 파일 잠금 수명 분리

기준 main `f6c54fcfc2`의 155,842행에서 테스트 소스는
**155,869행(raw 149,630 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 Windows guard 소유 경계와 API·그래프·패키징 검증에 순증 23행,
기존 예산 Case의 정확한 소스 전이 검증에 4행을 쓴다.
기존 정규 Case ID 2,544개, subTest 상한 합계 8,690개, 시간·worker 한도를 유지한다.

`provider.session-claim-guard`의 집중 선택은 기존 잠금 파일, Windows 경합, 동시 회수 Case 3개다.
확대 선택에는 공개 생성·해제·회수와 기존 v1 거부를 포함한 기존 Case 7개가 해당한다.
집중 선택으로 전후 정상 실행을 각각 3회 비교하며, Windows 초기화 바이트를 다르게 저장하는
동일 오류가 기존 파일 바이트 단언에서 검출되는지도 확인한다.

## #1071 세션 접근 claim의 값 검증과 소유자 판정 분리

기준 main `ae58f93f3f`의 155,869행에서 테스트 소스는
**155,914행(raw 149,675 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 프로세스 확인 소유 경계와 API·그래프·패키징 검증에 순증 41행,
기존 예산 Case의 정확한 소스 전이 검증에 4행을 쓴다.
기존 정규 Case ID 2,544개, subTest 상한 합계 8,690개, 시간·worker 한도를 유지한다.

`provider.session-access-records`의 집중 선택은 기존 생성·해제, 형식·중복 JSON,
소유자 상태 및 모호한 프로세스 확인 Case 4개다. 확대 선택에는 토큰, 롤백,
동시 회수와 이전 형식 거부를 포함한 기존 Case 8개가 해당한다. 집중 전후 정상 3회를
대조하고 초과 필드 오류가 기존 형식 단언에서 검출되는지 확인한다.

## #1073 세션 manifest와 접근 기록의 파일 처리 분리

기준 main `9146b58f23`의 155,914행에서 테스트 소스는
**155,960행(raw 149,721 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 양쪽 provider의 파일 쓰기·경로 관측와 API·그래프·패키징 검증에 순증 42행,
기존 예산 Case의 정확한 소스 전이 검증에 4행을 쓴다.
기존 정규 Case ID 2,544개, subTest 상한 합계 8,690개, 시간·worker 한도를 유지한다.

`provider.session-artifacts`의 집중 선택은 기존 읽기 전용 조회, 중복 JSON·고아 기록,
이전 형식 거부 및 생성·해제 Case 4개다. 기능 확대는 기존 파일 쓰기, 롤백·토큰,
동시 회수, Windows와 두 provider의 직접 쓰기 관측 Case를 포함해 13개다.
집중 전후 정상 3회를 대조하고 기존 중복 manifest 단언의 동일 결함 검출을 확인한다.

## #1075 세션 조회·목록과 상태 합성 분리

기준 main `609790cf2e`의 155,960행에서 테스트 소스는
**156,009행(raw 149,770 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 조회 소유권과 API·그래프·패키징 검증에 순증 45행,
기존 예산 Case의 정확한 소스 전이 검증에 4행을 쓴다.
기존 정규 Case ID 2,544개, subTest 상한 합계 8,690개, 시간·worker 한도를 유지한다.

`provider.session-lifecycle-queries`의 집중 선택은 기존 부재·목록 순서,
고아 기록·형식, 진단 및 guard 제외 Case 4개다. 기능 확대에는 기존 생성·재열기·
획득 상태 합성과 오류 Case를 포함한 11개가 해당한다. 기존 최신순 단언의
동일 오류와 전후 정상 집중 3회 및 확대 실행을 확인한다.

## #1077 세션 접근 권한 획득·반납·실패 정리 분리

기준 main `c134e6a2c1`의 156,009행에서 테스트 소스는
**156,046행(raw 149,807 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 종료 테스트 대역과 API·그래프·패키징 검증에 순증 33행,
기존 예산 Case의 정확한 소스 전이 검증에 4행을 사용한다. 기존 정규 Case
ID 2,544개, subTest 상한 합계 8,690개, 시간·worker 한도를 유지한다.
`provider.session-access-transactions` 집중 선택은 기존 생성 실패 보상,
로컬 소유 생존성, 다른 주체의 토큰 보존, 동시 재획득 Case 4개로 구성한다.
관련 기능 검증은 기존 생성·재개·종료와 진단을 포함한 14개를 선택한다.
기존 생성 실패 정리 단언의 동일 오류와 전후 정상 집중 3회 및 전체 CI를 확인한다.

## #1079 Provider 문맥 스레드 기록 입출력 분리

기준 main `d5fa1d11bf`의 156,046행에서 테스트 소스는
**156,086행(raw 149,847 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 재시도 테스트 대역과 API·그래프·패키징에 순증 36행,
예산 전이 검증에 4행을 사용한다. 기존 Case ID 2,544개와 서브테스트 상한
합계 8,690개, 시간과 worker 한도를 유지한다.
`provider.context-thread-store`의 집중 선택은 기존 스레드 무효화,
Antigravity 복구와 범위 격리, 인증 재시도 드리프트 Case 3개다.
관련 기능 기존 8개와 개발 정책 Case를 확대 실행한다. 정상 집중 검증을
전후 3회 실행하고, 무효화 정보 저장을 생략했을 때 같은 기존 단언이 실패하는지
양쪽에서 확인한다.

## #1081 Provider 일반 스레드의 세션 manifest 처리 분리

기준 main `5ec8173155`의 156,086행에서 테스트 소스는
**156,132행(raw 149,893 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 스레드 기록 준비·테스트 대역 및 API·그래프·패키징에 순증 42행,
예산 전이 검증에 4행을 사용한다. 기존 정규 Case ID 2,544개,
서브테스트 상한 8,690개, 시간·worker 한도를 유지한다.
`provider.manifest-thread-store` 집중 검증은 기존 재시작 후 재개,
구조화 응답 실패로 무효화, Antigravity 생명주기와 재개 Case 3개다.
기존 기능 10개와 개발 정책 Case를 확대 실행한다. 집중 검증 전후 3회와
동일한 저장 기록 누락 결함에서 기존 재개 단언을 확인한다.

## #1083 세션 생성·재개·일시 정지의 상태 변경 분리

기준 main `9c0ef2bfa9`의 156,132행에서 테스트 소스는
**156,174행(raw 149,935 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 API·그래프·패키징 검증에 순증 38행,
예산 전이 검증에 4행을 사용한다. 기존 정규 Case ID 2,544개,
서브테스트 상한 8,690개, 시간·worker 한도를 유지한다.
`provider.session-transitions`의 집중 검증은 기존 생성·중복,
재개·일시 정지와 무변경 분기, 생성·재개 쓰기 실패 보상 Case 3개다.
기존 기능 7개와 개발 정책 Case를 확대 실행한다. 집중 검증을 전후 3회 수행하고
일시 정지의 잘못된 READY 저장이 같은 기존 단언을 깨뜨리는지 확인한다.

## #1085 Provider 실행 프로필의 설정 우선순위와 지문 계산 분리

기준 main `ddfe6881d0`의 156,174행에서 테스트 소스는
**156,207행(raw 149,968 + support 4,689 + legacy 1,550)**으로 늘어난다.
기존 지문 참조와 API·그래프·패키징 검증에 순증 29행,
예산 전이 검증에 4행을 사용한다. 기존 정규 Case ID 2,544개,
서브테스트 상한 8,690개, 시간·worker 한도를 유지한다.
`provider.execution-profiles`의 집중 검증은 기존 설정 소스와 지문,
실행 옵션과 모델 우선순위, 초기 프로필 진단 Case 3개다.
기능 8개와 기존 개발 정책 Case를 확대 실행한다. 정상 집중 검증은 전후 3회이며
같은 지문 직렬화 결함에서 기존 예상 지문 단언을 확인한다.

## #1087 Codex Backend 기본값·실행 프로필 테스트 파일 분리

기준 main `938d20969d`의 156,207행에서 테스트 소스는
**156,274행(raw 150,005 + support 4,719 + legacy 1,550)**으로 늘어난다.
기존 테스트와 가져오기 재배치 +11행, 기존 예산 정책 Case +26행, 등록
로그 지원 +27행, 기존 ID 이동 등록 도구 +3행이다. 범용 예산 도구 +15행은
기존 계상 범위 밖의 실제 코드로 별도 기록한다.

기존 클래스의 본문을 그대로 전용 파일로 옮겨 정규 ID 10개를 1:1로
대응시킨다. 전체 Case 2,544개, 서브테스트 상한 8,690개, 개별 cap, 기존
클래스 가중치와 5개 shard 배치, worker·시간 한도를 유지한다. 승인한
기준·결과 cap 집합은 기존 영수증과 전체 digest로 검증한다. 세 개의
공통 로그 지원 함수는 기존 본문과 각 호출의 fixture 수명을 유지한다.

공유 로그 지원의 정적 이용처는 이동 10개와 기존 72개를 합한 82개다.
변경 기반 영향 선택은 등록 역의존까지 포함해 110개를 고른다.
독립 파일 전체 10개 또는 정확한 ID를 선택한다. 최소 RED/GREEN은 기존
프로필 지문 구분자 오류를 같은 예상값 단언에서 검출한다. 집중 3개와
전용 파일 전체 10개의 정상 전후 반복, 로그 지원 직접 이용처와 기존
예산 검증, 동일 head의 전체 CI를 확인한다.


## #1089 Backend의 Provider 요청과 응답 스키마 생성 분리

기준 main `32b7301720`의 156,274행에서 테스트 소스는
**156,369행(raw 150,047 + support 4,772 + legacy 1,550)**으로 늘어난다.
일반 테스트 +42행은 기존 Case 재배치·호출 -34행, 기존 그래프·API·설치 검증
+52행, 예산 Case +24행으로 구성된다. 등록 지원 +53행은 기존 순수 함수의
지원 파일 +50행과 기존 ID 이동 검증 +3행이다. 범용 예산 도구 +15행은
기존 계상 범위 밖에 별도로 기록한다.

기존 정규 Case 3개를 실제 전용 파일에 일대일로 옮긴다.
세 Case의 원래 상한 2·0·0과 전체 2,544개 Case·상한 8,690개를 유지한다.
기존 클래스의 수치 가중치에서 세 원래 Case의 몫을 동일 기준으로 옮겨
총량을 유지한다. 기존 5개 분할·163개 hosted worker 목록·최대 4동시 worker와
시간 상한을 유지한다. 실제 클래스 경계에 따라 Case 배치는
570/540/627/806/1에서 611/592/652/688/1로 바뀐다.

새 테스트 파일의 변경 기반 선택은 집중 1개 및 영향 3개다.
기존 검색 스키마에서 기본 READ_HISTORY 분기를 빠뜨린 같은 결함을
전후에 검출하고, 기존 기능 확대 11개와 개발 정책 4개를 확인한다.
정상 비프로파일 측정과 전체 비교에서 같은 논리 Case 및 전체 시간과
최장 분할을 각각 평가한다.

## #1091 Codex 스트림 관찰과 기존 테스트 파일 분리

기준 main `f8090ab80e`의 156,369행에서 테스트 소스는
**156,459행(일반 150,091 + 등록 지원 4,818 + 기존 미확인 1,550)**으로 늘어난다.
일반 테스트 +44행은 파일 분리 −6행, 기존 그래프·API·패키징 검사 +20행,
기존 예산 검사 +30행이다. 기존 그래프 기대값 8개를 교체한 비용은 순증 0행이다.
등록 지원 +46행은 공유 준비 파일 +43행과 ID 이관 검증 +3행이다.
범용 예산 도구의 +7행은 기존 계상 범위 밖에 따로 기록한다.

Codex 스트림의 기존 Case 15개를 독립 파일로 옮긴다. 각 원래 서브테스트 상한은
0이다. 기존 Case 2,544개, 전체 상한 8,690개, 전체·분할 시간 한도와 기존 worker
163개·동시 4개를 유지한다. 전체 클래스 가중치의 기존 합을 보존하며 실제 분할의
Case 수는 611/592/652/688/1에서 658/564/574/747/1로 바뀐다.

테스트 파일만 바뀐 경우 기존 파일 32개 또는 새 Codex 파일 15개를 선택한다.
공통 준비 파일 변경은 양쪽 47개로 확대한다. 실제 스트림 모듈 변경에는 기존
첫 상태 전달 사례를 집중 선택하고, 네이티브 호출·오류 및 기존 그래프·패키징
경계까지 확대할 수 있다. 같은 시작 상태 문자열 결함을 변경 전후의 원래 단언으로
검출하며 실제 런타임 경계와 준비·정리를 보존한다.

## #1093 Codex 호출 파일과 기존 실행 테스트의 실제 소유권 분리

기준 main `ca2c170550`의 156,459행에서 테스트 소스는 **156,558행(일반 149,851, 등록 지원 5,157, 기존 미확인 1,550)**으로 늘어난다. 일반 테스트 −240행은 파일 분리 −297행, 기존 그래프·API·패키징 검사 +18행, 기존 예산·선택 검사 +39행이다. 등록 지원 +339행은 공유 준비 파일 +336행과 정규 ID 이관 검증 +3행이다. 기존 범용 예산 도구의 계상 범위 밖에는 승인된 전이 검증 +2 ordinary/+2 physical행을 별도로 기록한다.

기존 일곱 Case와 원래 가짜 프로세스 코드를 실제 독립 파일 및 공유 fixture로 이동한다. 새 Case나 subTest를 추가하지 않으며, 정규 ID는 실제 모듈·클래스 이름으로 일대일 이관한다. 전체 2,544 Case와 subTest 상한 8,690, 기존 hosted worker 163개와 동시 실행 한도 4개, 시간 한도 18,000초 및 3,600초를 유지한다. 기존 클래스 가중치에서 정규 ID 순서로 배정된 142,466,375µs를 새 클래스에 이관해 1,607,834,800µs를 기존 클래스에 둔다. 이 값은 배정용 추정치이며 실행 시간 검증은 실제 전후 실행에서 한다.

전용 테스트 파일은 실제 정규 Case 7개를 선택한다. 공유 fixture 변경은 양쪽의 기존 Case 93개와 예산 검증 Case 4개를 포함해 97개를 선택한다. 기존 모듈의 네 모델 Case도 공유 문맥 데이터를 사용하며, 파일 단위 소유권은 나머지 소비자를 보수적으로 포함한다. 생산 파일 변경은 이동한 7개로 집중하고 기존 비스트리밍 프로세스 Case를 포함한 8개로 확대한다. 계상 한도는 정확히 156,459→156,558이며 기존 ID·상한, schema, 인접 source 한도, 시간·worker 위반을 검사한다.

## #1095 Codex 명령 구성과 실행 전 경로 검증

테스트 소스 상한은 156,558행에서 **156,611행**으로 변경한다. 기존 모듈·공개 계약·패키징 검사 32행, 파일 경로 선택 확인 18행, 기존 예산 Case의 승인 범위와 인접 입력 확인 3행을 반영했다. 계상 대상은 일반 테스트 149,904행, 등록 지원 5,157행, 기존 미확인 지원 1,550행이다. 예산 도구의 승인 범위 검사 8행은 기존 계상 범위 밖에 별도로 기록한다.

`codex_command_preflight.py` 변경은 실제 native 명령 1개와 옵션 명령 2개를 집중 선택하고, 기존 확대 사례 9개와 서브테스트 상한 19개를 검증한다. 기존 정규 Case 2,544개, 서브테스트 상한 8,690개, 고정 가중치, 전체 18,000초와 분할 3,600초, 호스팅 worker 163개와 동시 실행 한도 4개를 유지한다. 실행 시간은 동일 경계의 실제 전후 실행으로 판정한다.

### #1097 공급자 교환 종료와 테스트 담당 파일 분리

기존 교환 기록 수명 검증 6개와 공급자 진단 검증 7개를 각각의 테스트 파일로 옮겼다. 원래 테스트 ID와 새 ID를 일대일로 기록하고 클래스 가중치 98,440µs와 37,836µs를 같은 값으로 옮겼다. 새 생산 파일은 집중 사례 3개와 확대 사례 8개를 선택한다. 두 테스트 파일과 기존 호출 검증을 함께 바꾸면 기존 사례 19개를 대조하며, 서브테스트 상한의 합은 27개다.

계상한 테스트 소스는 156,611행에서 **156,682행**으로 바꿨다. 기존 사례·공통 fixture의 재배치와 선택·예산·패키징 검증을 포함하며, 일반 테스트 149,890행과 등록 지원 5,242행, 기존 미확인 지원 1,550행을 합산했다. 선택 실행용 테스트 도구 13행과 별도 live 하네스의 가져오기 1행은 계상 대상 밖에 기록했다. 기존 Case 2,544개, 서브테스트 상한 8,690개, 시간 상한 18,000초와 3,600초, 실행 worker 한도를 유지한다.

### #1099 Antigravity 복구 증거와 독립 테스트 파일

어댑터의 기존 복구 증거 사례 7개를 전용 파일의 정규 테스트로 연결한다. 원본 ID의 입력·서브테스트 36개와 기존 클래스 가중치 175,292µs를 보존한다. 새 생산 파일 변경은 해당 7개에 기존 어댑터·스트리밍 사례를 더해 확대 12개와 서브테스트 66개를 선택한다. 공유 기록 fixture 변경에는 실제 소비자 10개와 서브테스트 62개를 선택한다.

계상 테스트 소스는 156,682행에서 **156,715행**으로 변경한다. 일반 테스트 149,920행, 등록 지원 5,245행, 기존 미확인 지원 1,550행을 포함한다. 예산 검사 도구의 승인 범위 13행은 계상 대상 밖에 기록한다. 기존 Case 2,544개와 서브테스트 상한 8,690개, 시간 상한 18,000초와 3,600초, 실행 worker 한도는 그대로 적용한다.

### #1101 Antigravity 정의 설치와 전용 디렉터리 준비

기존 사례 네 개를 정의 설치 테스트 모듈로 옮겼다. 기존 16개 서브테스트가 같은 경로와 파일 오류를 검증한다. 정의 설치 파일은 집중 4개와 영향 10개를 선택한다. 상태 디렉터리 파일은 집중 3개와 영향 7개를 선택하고, 공용 fixture 변경은 실제 사용하는 두 클래스의 기존 34개와 같은 모듈에 있는 렌더링 사례 4개 및 기존 정책 검증 4개를 선택한다.

테스트 소스 상한은 156,715행에서 **156,806행**으로 바뀌었다. 기존 테스트 본문과 import 이동으로 124행이 줄었으며, 공용 fixture 162행, 기존 모듈·패키징 정책 검증 15행, 기존 예산·경로 선택 검증 35행, ID 대응 지원 3행을 계상했다. 일반 테스트 149,846행, 등록 지원 5,410행, 기존 미확인 지원 1,550행이다. 기존 사례 2,544개와 서브테스트 상한 합 8,690개에 일대일 ID 대응을 적용한다. 기존 18,000초와 3,600초 실행 한도 및 최대 4개 워커를 사용한다.

기존 `AntigravityAdapterTests`의 65,204,716µs 가운데 6,309,943µs를 #1099 전체 CI의 기존 메서드 시간 비율로 새 클래스에 배정했다. 두 클래스 가중치의 합을 보존하며 기존 shard 알고리즘으로 전체 배치를 계산한다.


### #1103 Antigravity 실행 옵션과 명령 준비 분리

기준 main `67850903`의 156,806행에서 테스트 소스는 **156,851행**으로 변경한다.
일반 테스트 149,857행(+11), 등록 지원 5,444행(+34),
기존 미확인 지원 1,550행이다. 공용 준비, 기존 정책 검증과 새 테스트 파일을 계상한다.
범용 예산 도구의 정확한 전환 검사 13행은 기존 산정 범위 밖에 따로 기록한다.

기존 Antigravity 사례 다섯 개를 실행 옵션 한 개와 명령 준비 네 개로 옮긴다.
기존 정규 사례 2,544개와 서브테스트 상한 8,690개, 전체 18,000초 및 샤드 3,600초 상한,
호스팅 worker 163개와 동시 실행 한도 4개를 유지한다. 기존 클래스의 가중치에서
명령 준비 3,728,045µs, 실행 옵션 131,336µs를 이전한다. 실제 전후 검증은 각각 집중 5개·상한 29개와
확대 9개·상한 35개를 선택한다. 집중 5개의 실행 순서를 보존해 같은 입력으로 정상 시간을 각각 3회 측정한다.
기존 모델 우선순위 단언에서 같은 오류를 확인하고, 최종 전체 CI에서 원래 사례와 재배치 결과를 대조한다.

### #1105 Antigravity 스트림 관찰 분리

기존 스트림 사례 29개를 검증 14개와 전달 15개로 옮겼다. 제공자 요청 계약과
스트림을 사용하지 않는 호출 두 개는 기존 파일에 남는다. 관찰 모듈은 집중 29개와
영향 31개를 선택한다. 기존 사례 2,544개와 서브테스트 상한 8,690개,
전체 18,000초·샤드 3,600초 및 worker 상한을 유지한다.

기준 `21bff609`의 156,851행을 **156,925행**으로 조정한다. 일반 테스트
+34행과 등록 지원 +40행을 계상하고, 기존 미확인 지원
1,550행을 유지한다. 정확한 상한 전이 검증을 위한 범용 예산 도구 13행은 별도로
기록한다. 이전 전체 CI에서 관측한 기존 스트림 사례 32개의 시간 비중을 적용해
기존 풀 27,726,534µs를 검증 12,312,286µs, 전달 13,663,737µs, 잔류
1,750,511µs로 배정한다.

### #1107 Backend 구성 세대의 공급자 어댑터 생성 분리

기존 사례를 직접 선택할 때 새 공급자 생성 파일은 집중 3개와 영향 9개를
선택합니다. 영향 사례의 기존 서브테스트는 9개입니다. 사례 2,544개,
서브테스트 상한 8,690개와 시간·worker 상한을 유지합니다.

기준 `83b0d83b`의 156,925행에서 **156,942행**으로 조정합니다. 기존 선택·
패키징·그래프 검증에 일반 테스트 17행을 추가하고 등록 지원과 기존
미확인 지원을 유지합니다. 정확한 소스 한도 검증 8행은 예산 도구에 별도로 기록합니다.

### #1109 공급자 대화 검색 핸들러 반환값 재구성 분리

기준 `35231181`의 테스트 소스 156,942행에서 **156,953행**으로 조정합니다.
기존 모듈 그래프·wheel 계약에 4행, 기존 변경 기반 선택과 단조 예산 검증에
7행을 반영합니다. 테스트 지원 소스, 기존 2,544개 사례, subTest 상한 8,690개,
전체 18,000초와 샤드 3,600초, 호스팅 163개 worker와 동시 4개 상한은
유지합니다. 새 모듈 변경은 기존 집중 1개와 영향 8개를 선택합니다.

### #1111 Backend의 공급자 호출 회계와 경과 시간 관찰 분리

기준 `8c4b422d`의 테스트 소스 한도 156,953행을 **156,976행**으로 조정합니다.
기존 모듈 그래프와 패키지 검증에 10행, 기존 변경 기반 선택과 소스 한도
검증에 13행을 배정합니다. 사례 2,544개, subTest 상한 8,690개, 전체 18,000초,
샤드 3,600초와 동시 worker 상한을 유지합니다. 새 회계 모듈 변경은 기존
집중 1개와 영향 12개를 선택하며 영향 사례의 subTest 상한은 8개입니다.

### #1113 바인딩의 호출 진입·퇴역·마지막 정리 분리

기준 8195f07c의 테스트 소스 한도 156,976행을 **157,025행**으로 조정합니다.
기존 바인딩 사례 4개의 본문을 별도 정의 파일로 옮기고 원래 사례 ID와 fixture를
유지합니다. 생산 모듈 경로에서 집중 1개와 영향 6개를 선택합니다. 테스트 정의
경로는 집중 4개와 이를 가져오는 기존 테스트의 영향 90개를 선택합니다.
설치·그래프·소스 한도는 기존 정책 사례에서 확인합니다. 사례 2,544개와 subTest 상한
8,690개, 실행 시간과 동시 worker 상한을 유지합니다.

### #1115 공급자 어댑터 세대의 예약·등록·닫힘 분리

기준 3e499de4의 테스트 소스 한도 157,025행을 **157,080행**으로 조정합니다.
기존 설정 전환 사례 두 개의 본문을 옮기고 원래 ID, fixture와 단언을 유지합니다.
생산 모듈 경로에서 집중 1개와 영향 7개를 선택합니다. 테스트 정의 경로는 집중
2개와 실제 의존 테스트를 포함한 영향 90개를 선택합니다.
기존 전체 사례 2,544개, subTest 상한 8,690개와 기존 시간·worker 한도를 유지합니다.

### #1117 실행 프로필의 확인·상관·스레드 상태 분리

기준 4a71ad52의 테스트 소스 한도 157,080행을 **157,102행**으로 조정합니다.
기존 설정 전환 사례의 ID와 fixture, 본문을 재사용합니다. 생산 모듈 경로에서 집중
1개와 영향 4개를 선택하고 모듈 그래프와 기존 검증 정책을 갱신합니다.
기존 전체 사례 2,544개, subTest 상한 8,690개와 기존 시간·worker 한도를 유지합니다.

### #1119 바인딩된 문맥 공급자의 호출·참조 상태 분리

기준 ed09e208의 테스트 소스 한도 157,102행을 **157,164행**으로 조정합니다.
기존 집중 테스트의 61행 본문을 별도 정의 파일로 이동하고 같은 사례 ID로 연결합니다.
기존 파일, 새 지원 파일, 패키지와 선택 정책 검증의 정확한 소스 순증은 62행입니다.
생산 모듈 경로는 집중 1개와 영향 12개를 선택합니다. 정의 모듈 자체는 기존 사례 한 개를 선택합니다.
전체 사례 2,544개, 서브테스트 상한 8,690개, 가중치·샤드와 실행·worker 상한을 유지합니다.

### #1121 문맥 공급자의 실제 호출·재시도 경계 분리

기준 03c3a80d의 테스트 소스 한도 157,164행을 **157,207행**으로 조정합니다.
기존 요청 형식 사례와 문맥 공급자 영향 12개의 본문, ID와 서브테스트를 유지합니다.
새 운영 경로의 선택 검증과 패키지 경계 검증에 필요한 정확한 소스 순증은 43행입니다.
전체 2,544개 사례, 서브테스트 상한 8,690개, 샤드 배치와 실행·worker 상한을 유지합니다.

### #1123 공급자 참조 읽기와 일반 호출 연결 분리

기준 34fb0cd8의 테스트 소스 한도 157,207행을 **157,235행**으로 조정합니다.
새 참조 읽기 운영 파일의 기존 집중 1개·영향 14개 선택과 의존성·패키징 경계 검증을 기존 정책 테스트에서 확인합니다. 이 검증에 필요한 실제 소스 순증은 28행입니다.
기존 런타임 테스트 본문, 전체 2,544개 ID, 서브테스트 상한 8,690개와 시간·worker 상한 및 샤드 배치를 유지합니다.

### #1125 일반 공급자의 구조화 요청 제출과 복구 분리

기준 4d35c491의 테스트 소스 한도 157,235행을 **157,284행**으로 조정합니다.
새 구조화 호출 운영 파일의 기존 집중 2개·영향 75개 선택과 의존성·패키징 경계 검증을 기존 정책 테스트에서 확인합니다. 이 검증에 필요한 실제 소스 순증은 49행입니다.
기존 런타임 시나리오, 전체 2,544개 ID, 서브테스트 상한 8,690개와 시간·worker 상한 및 샤드 배치를 유지합니다.

### #1127 일반 호출과 작업공간 진입 분리

기준 cba02bf3의 테스트 소스 한도 157,284행을 **157,318행**으로 조정합니다.

일반 호출 모듈의 집중 2개와 영향 90개 선택(기존 공개 API 검증 2개 포함), 의존성 및 패키징 검증을 기존 정책 테스트에서 확인합니다. 실제 소스 순증은 34행입니다.

기존 런타임 시나리오, 전체 2,544개 ID, 서브테스트 상한 8,690개와 시간·worker 상한 및 샤드 배치를 유지합니다.

### #1129 대화 검색 호출 루프와 스레드 정리 분리

기준 054653ce의 테스트 소스 한도 157,318행을 **157,359행**으로 조정합니다.

대화 검색 루프 모듈의 집중 두 사례와 영향 12개 선택, 의존성과 패키징 검증을 기존 정책 테스트에서 확인합니다. 실제 소스 순증은 41행입니다.

기존 런타임 시나리오, 전체 2,544개 ID, 서브테스트 상한 8,690개와 시간·worker 상한 및 샤드 배치를 유지합니다.

### #1131 공급자의 직접 구조화 요청과 대화 응답 분리 비용

기준 `3a0e6b00`의 기존 사례 2,544개와 서브테스트 상한 8,690개를 유지한다. 새 소유자는 기존 집중 2개(상한 14개)와 직접 영향 60개(상한 59개)를 경로로 선택한다. 기존 호출·진입 경계 12개와 개발 정책 13개는 최종 영향 검증에서 함께 확인한다.

직접 호출 모듈의 기존 import·공개 연결·패키징을 확인하기 위해 기존 정책 소스에 27행을 추가한다. `test_rag_module_and_packaging_boundary.py` 17행과 `test_suite_budget.py` 10행이다. 소스 상한 157,359→157,386행에는 이 변경만 반영한다. 기존 장부 유효성 검사의 정확한 허용 전이 한 행은 계상 범위 밖에서 별도로 기록한다. 시간과 worker 상한은 유지한다.

### #1133 공급자 호출 라우팅과 대응 테스트 분리 비용

기존 2,544개 사례와 서브테스트 상한 8,690개를 유지한다. 기존 두 테스트 본문을 전용 라우팅 테스트 파일로 옮기고 기존 두 ID를 보존한다. 이미 등록된 지원 파일 두 곳으로 보조 구현을 옮긴다.

운영 소스 경로는 집중 2개와 직접 영향 76개를 선택한다. 직접 영향에서 기존 서브테스트 103개를 관측했으며 상한은 106개다. 기존 호환 3개와 개발 정책 13개는 최종 영향 검증에 포함한다.

- `tests/test_codex_backend.py` -243행
- `tests/test_provider_invocation_routing.py` +212행
- `tests/test_rag_module_and_packaging_boundary.py` +18행
- `tests/test_suite_budget.py` +19행
- `tests/codex_native_process_fixture.py` +2행
- `tests/conversation_retrieval_wire_fixture.py` +59행

계상 테스트 소스는 +6행, 등록 지원 파일은 +61행이다. 소스 상한은 157,386→157,453행으로, 순증은 67행이다. 기존 장부 전이 검증 도구의 정확한 새 항목 한 행은 계상 범위 밖이다. 기존 시간과 worker 상한을 유지한다.

### #1137 Antigravity 네이티브 출력 스키마 변환과 테스트 분리 비용

기존 2,544개 사례와 서브테스트 상한 8,690개를 유지한다. 렌더링 사례 4개의 기존 본문과 그 공용 단일값 스키마 입력을 전용 테스트 파일로 옮기고 기존 정규 ID를 보존한다.

새 생산 경로의 기존 집중 4개와 전체 경로를 포함한 영향 40개를 대조한다. 새 테스트 파일은 기존 집중 4개와 공용 입력을 쓰는 어댑터 사례를 포함한 영향 7개를 선택한다. 실제 변경의 검토에서 선택을 갱신할 때는 #1134에 따라 근거와 기존 사례를 기록한다.

- `tests/test_antigravity_adapter.py` -72행
- `tests/test_antigravity_native_output_schema.py` +93행
- `tests/test_rag_module_and_packaging_boundary.py` +10행
- `tests/test_suite_budget.py` +20행

계상 테스트 소스는 +51행, 등록 지원 파일은 +0행이다. 소스 상한은 157,453→157,504행으로, 순증은 51행이다. 기존 장부 전이 검증 도구의 정확한 새 항목 한 행은 계상 범위 밖이다. 기존 시간과 worker 상한을 유지한다.

### #1139 Backend 진단 이벤트 테스트 소유권

기존 Lifecycle 정리 사례 본문과 공용 헬퍼를 옮긴다. 새 생산·테스트 경로에서 같은 기존 첫 사례 한 개를 선택한다. 공용 헬퍼 소비자와 정책을 포함한 사전 영향 검증은 기존 36개 및 서브테스트 상한 72개다.

- `tests/test_backend_diagnostic_events.py` +96행
- `tests/test_rag_module_and_packaging_boundary.py` +5행
- `tests/test_session_lifecycle.py` -102행
- `tests/test_suite_budget.py` +2행
- `tests/backend_lifecycle_diagnostic_fixture.py` +29행

계상 테스트 소스 +1행과 등록 지원 파일 +29행으로 소스 한도를 157,504→157,534행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1141 Antigravity 응답 디코딩 테스트 소유권

응답 도메인의 기존 본문 세 개를 옮긴다. 전용 물리 경로의 집중 및 영향은 동일 정규 ID 세 개를 선택하고, 옛 어댑터와 스키마 경로의 선택을 확인한다. 빠른 정상 50개와 긴 기존 문맥 사례 한 개를 포함하는 범위 검증은 기존 51개 및 서브테스트 상한 168개다.

- `tests/test_antigravity_adapter.py` -127행
- `tests/test_antigravity_response_decoding.py` +144행
- `tests/test_suite_budget.py` +31행

계상 테스트 소스 +48행과 등록 지원 파일 +0행으로 소스 한도를 157,534→157,582행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1143 Codex 이벤트 해석의 기존 테스트 소유권

기존 사용량 사례 1개의 본문을 분리하고 원래 정규 ID와 서브테스트를 유지한다.
정의 모듈은 기존 1개를 선택한다. 물리 파일 경로는 기존 정책 역의존 4개를 더해 집중과 영향 각각 5개를 선택한다.
기존 Backend 테스트 경로 90개와 native fixture 경로 97개의 선택을 보존한다.
초기 정상 검증은 런타임 20개와 개발 정책 11개, 기존 서브테스트 상한 46개다.
기존 영향 범위의 나머지 16개와 서브테스트 상한 4개는 공식 전체 CI에서 확인한다.

- `tests/test_codex_backend.py` -11행
- `tests/test_codex_event_decoding.py` +20행
- `tests/test_suite_budget.py` +26행

계상 테스트 소스 +35행과 등록 지원 파일 +0행으로 소스 한도를 157,582→157,617행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1145 공급자 설정 후보 준비의 기존 테스트 선택

후보 준비 모듈의 집중 1개와 영향 9개를 기존 정규 ID로 지정한다. 기존 설정 적용과 사용자 설정 복구를 검증하는 실제 6개를 첫 정상 런타임 검증으로 실행한다.
기존 사례의 본문 위치, 서브테스트, 입력과 fixture를 유지한다. 그래프와 경로 선택의 기존 정책 단언으로 새 모듈과 책임 경계를 기록한다.

- `tests/test_rag_module_and_packaging_boundary.py` +17행
- `tests/test_suite_budget.py` +15행

계상 테스트 소스 +32행과 등록 지원 파일 +0행으로 소스 한도를 157,617→157,649행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1147 공급자 세대 바인딩 해제의 기존 테스트 선택

세대 등록부의 집중 2개와 영향 8개를 기존 정규 ID로 지정한다. 첫 정상 검증은 실제 설정 적용과 마지막 호출 뒤 바인딩 해제를 확인한다.
기존 런타임 사례의 본문, 서브테스트, 입력과 fixture를 유지한다. 기존 그래프와 경로 정책 단언의 기대값을 갱신한다.

- `tests/test_rag_module_and_packaging_boundary.py` +1행
- `tests/test_suite_budget.py` +5행

계상 테스트 소스 +6행과 등록 지원 파일 +0행으로 소스 한도를 157,649→157,655행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1149 공급자 세션 수명주기 조정의 기존 테스트 선택

수명주기 조정 모듈의 집중 3개와 영향 25개를 기존 정규 ID로 지정한다. 기존 테스트 9개의 정의를 전용 모듈로 옮기고 기존 클래스와 정규 ID를 보존한다. 이동한 테스트 정의와 공유 아티팩트 헬퍼에는 실제 사용 범위를 설정한다. 기존 테스트의 시나리오와 단언을 유지하고 그래프 및 패키징 정책 단언의 기대값을 갱신한다.

- `tests/test_provider_session_lifecycle_operations.py` +442행
- `tests/test_rag_module_and_packaging_boundary.py` +22행
- `tests/test_session_lifecycle.py` -403행
- `tests/test_suite_budget.py` +44행
- `tests/provider_session_lifecycle_artifacts_fixture.py` +27행

계상 테스트 소스 +105행과 등록 지원 파일 +27행으로 소스 한도를 157,655→157,787행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1151 공급자 설정 후보 적용의 기존 테스트 선택

설정 적용 모듈 경로는 기존 정규 ID의 집중 3개와 영향 10개를 선택한다. 후보 준비 모듈 경로에 이미 실제 준비를 호출하던 기존 저장 사례 4개를 추가한다. 기존 정상·부정 시나리오와 정규 ID를 보존한다. 의존 그래프·패키징·테스트 선택의 기존 정책 단언을 반영한다.

- `tests/test_rag_module_and_packaging_boundary.py` +28행
- `tests/test_suite_budget.py` +14행

계상 테스트 소스 +42행으로 소스 한도를 157,787→157,829행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1153 Backend 바인딩·전역 자원 정리의 기존 테스트 선택

바인딩 수락과 Backend 전역 자원 정리는 경로별로 기존 집중 1개·영향 6개와 집중 2개·영향 11개를 각각 선택한다.
종료 사례 세 개의 정의를 한 파일로 이동하고 기존 정규 ID와 fixture를 유지한다.
새 정의 모듈의 정규 사례 3개와 파일 경로의 진단 별칭을 포함한 기존 사례 4개를 대조한다.
기존 그래프·패키징·소유권 정책 단언에 새 소유 경계를 반영한다.

- `tests/test_backend_shutdown_resources.py` +158행
- `tests/test_rag_module_and_packaging_boundary.py` +18행
- `tests/test_session_lifecycle.py` -141행
- `tests/test_suite_budget.py` +24행

계상 테스트 소스 +59행으로 소스 한도를 157,829→157,888행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1155 대화·검색 요청 검증 사례 분리

새 생산 경로는 기존 집중 2개와 영향 8개를 선택한다.
기존 두 런타임 사례를 별도 정의 모듈로 옮기고 정규 ID, fixture와 단언을 유지한다.
직접 모듈 선택은 2개다. 정의 파일의 경로 선택은 기존 수집 모듈의 의존 범위 90개를 포함한다.
기존 그래프·배포 경계와 테스트 소유권 정책에 필요한 변경을 반영한다.

- `tests/test_bound_agent_conversation_contracts.py` +156행
- `tests/test_codex_backend.py` -130행
- `tests/test_rag_module_and_packaging_boundary.py` +16행
- `tests/test_suite_budget.py` +25행

계상 테스트 소스 +67행으로 소스 한도를 157,888→157,955행으로 적용한다. 기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1157 기존 공급자 스레드 호환성의 테스트 선택

호환성 지문과 스레드 재사용 판정의 생산 경로에서 기존 집중 2개와 영향
10개를 선택한다. 기존 테스트 정의·정규 ID와 서브테스트를 유지한다.
새 경계의 의존성·패키징과 경로별 선택을 확인하는 기존 개발 정책 검사의
계상 행을 반영한다.

- `tests/test_rag_module_and_packaging_boundary.py` +16행
- `tests/test_suite_budget.py` +14행

계상 테스트 소스 +30행으로 소스 한도를 157,955→157,985행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1159 시작 옵션 검증 분리

시작 옵션 검증을 별도 경로에서 집중 2개와 영향 8개로 선택한다. 기존 테스트 정의와 정규 ID, 서브테스트를 유지한다.
새 모듈의 패키징, 기존 패키지 의존성 및 경로별 영향 선택을 확인하는 개발 정책 검사의 실제 비용을 계상한다.

- `tests/test_rag_module_and_packaging_boundary.py` +10행
- `tests/test_suite_budget.py` +13행

계상 테스트 소스 +23행으로 소스 한도를 157,985→158,008행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1161 공급자 작업공간 권한과 참조 인계 검증

기존 그래프·패키징과 영향 선택 계약이 새 모듈을 검증하도록 갱신한다. 런타임 테스트 ID와 시나리오는 그대로 유지한다.

- `tests/test_rag_module_and_packaging_boundary.py` +22행
- `tests/test_suite_budget.py` +13행

계상 테스트 소스 +35행으로 소스 한도를 158,008→158,043행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1163 Antigravity CLI 결과와 인증 분류 검증

기존 그래프·패키징과 영향 선택 계약이 새 모듈을 검증하도록 갱신한다. 런타임 테스트 ID와 시나리오는 그대로 유지한다.

- `tests/test_rag_module_and_packaging_boundary.py` +19행
- `tests/test_suite_budget.py` +13행

계상 테스트 소스 +32행으로 소스 한도를 158,043→158,075행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1165 공급자 실행 프로필 조회와 최초 성공 확인 검증

기존 의존성 그래프와 관측 모듈의 영향 선택 계약을 갱신한다. 집중 2개를 포함한 영향 9개의 기존 ID와 시나리오를 유지한다.

- `tests/test_rag_module_and_packaging_boundary.py` +7행
- `tests/test_suite_budget.py` +17행

계상 테스트 소스 +24행으로 소스 한도를 158,075→158,099행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1167 Codex CLI 완료 결과와 인증 분류 검증

기존 의존성 그래프와 Codex CLI 완료 결과 모듈의 영향 선택 계약을 갱신한다. 집중 2개를 포함한 영향 10개의 기존 ID와 시나리오를 유지한다.

- `tests/test_rag_module_and_packaging_boundary.py` +25행
- `tests/test_suite_budget.py` +30행

계상 테스트 소스 +55행으로 소스 한도를 158,099→158,154행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한을 유지한다.

### #1013 대화 입력·근거·범위 계약 분리

기존 공개 정의 소유자와 패키징·의존성 단언을 실제 이동에 맞춘다.
`tests/test_conversation_catalog.py` +19행과
`tests/test_rag_module_and_packaging_boundary.py` +12행을 반영해
테스트 소스 상한을 158,154→158,185행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1014 Lead·실행 이벤트 계약 분리

기존 공개 정의 소유자와 패키징·의존성 단언을 실제 이동에 맞춘다.
`tests/test_conversation_catalog.py` +33행과
`tests/test_rag_module_and_packaging_boundary.py` +11행을 반영해
테스트 소스 상한을 158,185→158,229행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1015 산출물 검토·Apply·Commit 이벤트 계약 분리

기존 공개 정의 소유자와 패키징·의존성 단언을 실제 이동에 맞춘다.
`tests/test_conversation_catalog.py` +22행과
`tests/test_rag_module_and_packaging_boundary.py` +6행을 반영해
테스트 소스 상한을 158,229→158,257행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1012 잔여 대화 코덱·방향 검증·append 결과 분리

기존 공개 정의 소유자와 의존성·패키징 단언을 실제 분리에 맞춘다.
`tests/test_conversation_catalog.py` +4행과
`tests/test_rag_module_and_packaging_boundary.py` +5행을 반영해
테스트 소스 상한을 158,257→158,266행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1016 대화 불변 뷰·결과·윈도 검증 분리

기존 공개 정의 위치, 의존성과 배포 파일을 새 소유 모듈에 맞춰 검증한다.
`tests/test_conversation_catalog.py` 30행과
`tests/test_rag_module_and_packaging_boundary.py` 11행을 반영해
테스트 소스 상한을 158,266→158,307행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1017 대화 도메인별 이력 검증 분리

기존 공개 정의 위치, 의존성과 배포 파일을 새 소유 모듈에 맞춰 검증한다.
`tests/test_conversation_catalog.py` 6행과
`tests/test_rag_module_and_packaging_boundary.py` 29행을 반영해
테스트 소스 상한을 158,307→158,342행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1018 대화 시간순 이력과 공개 조회 분리

기존 공개 정의 위치와 의존성·패키징 단언을 실제 소유 모듈에 맞춘다.
`tests/test_conversation_catalog.py` 6행 증가와
`tests/test_rag_module_and_packaging_boundary.py` 1행 감소를 반영해
테스트 소스 상한을 158,342→158,347행으로 적용한다.
기존 Case·서브테스트·시간·worker 상한과 예약 2행을 유지한다.

### #1024 현재 대화 이력 검색과 페이지 검증 분리

현재 이력 계약의 기존 메모리 3개와 파일시스템 3개를 별도 파일로 옮긴다.
동일한 메서드 본문, 기존 SQLite 검색 동등성 사례, 서브테스트 상한 및
각 클래스의 가중치(624,972µs, 1,060,240µs)를 유지한다. 파일별 집중 검증은
메모리 계약 3개이며 파일시스템과 SQLite의 기존 계약으로 확대한다.

기준 `2edcabc7`의 소스 상한을 158,347행에서 **158,380행**으로
조정한다. 일반 테스트 +29행과 등록 지원 +4행을 계상하며
기존 미확인 지원 1,550행과 예약 2행을 유지한다. 예산 도구의 정확한 이행
검증 13행은 별도로 기록한다. 전체 2,544개 Case, 서브테스트 8,690개,
전체 18,000초 및 샤드 3,600초 상한과 worker 한도를 유지한다.

### #1025 RAG generation 형식 검증 분리

기존 형식 테스트 3개를 generation 전용 mixin으로 옮기고 같은 실제 저장소
클래스의 정규 ID 19개와 가중치 8,967,420µs를 보존한다. 기존 메서드를
직접 선택하며 실제 게시·재열기, 재빌드, 실패 후 재시도 및 프로세스 간
잠금 복구 사례로 확대한다.

기준 `79a8d8fb`의 테스트 소스 상한을 158,380행에서 **158,461행**으로
조정한다. 기존 테스트 파일의 순증감 -322행과 등록 지원
+403행을 합산하고 미확인 지원 1,550행과 예약 2행을 보존한다.
예산 도구의 정확한 이행 검증 8행은 별도 기록한다. 기존 Case·서브테스트·
시간·worker 상한을 적용한다.

### #972 대화·교환 저장 형식의 검증 소유권

파일시스템 JSONL과 SQLite 현재 이벤트 행, 교환 레코드·순번 파일에
각각 기존 집중 Case 1개와 영향 Case 2개·2개·3개를 연결한다.
기존 테스트 클래스·ID와 전체 실행 가중치를 사용한다.

기준 `815923d5`의 테스트 소스 상한을 158,461행에서 **158,488행**으로
조정한다. 새 그래프·패키징 경로, 기존 import와 예산 검증에 필요한 일반
테스트 +27행을 반영한다. 등록 지원과 미확인 1,550행을 계상하고 예약
2행을 보존한다. 정확한 예산 이행을 검증하는 도구 3행은 별도 기록한다.

### #1034 Lead 스키마 선택 컴파일 검증 분리

유한 선택 컴파일의 기존 집중 Case 1개를 직접 선택한다. 기존 Lead factory
Case와 전체 화면 스키마 Case로 확대한다. factory Case의 본문을 전용 테스트
지원 파일에 두고, 기존 클래스의 ID와 시나리오를 보존한다.

기준 `179b7d41`의 테스트 소스 상한을 158,488행에서 **158,513행**으로
조정한다. 기존 테스트 파일의 순증감 -20행과 등록 지원 +45행을
합산하고 미확인 지원 1,550행과 예약 2행을 보존한다. 정확한 상한 전이를
기록하는 예산 도구 1행은 별도로 집계한다. Case·서브테스트·시간·worker 상한은
기존 값을 적용한다.

### #1035 구조화 검증 결과와 진단 청크 검증 분리

32KiB를 넘는 진단 청크의 기존 Case 1개를 집중 선택한다. 기존 진단,
활성 조회와 Context 실행 사례로 영향 범위를 확인한다. 기존 테스트 본문은
전용 지원 파일에 두고 같은 클래스 ID와 시나리오를 사용한다.

기준 `7e4103b8`의 테스트 소스 상한을 158,513행에서 **158,560행**으로
조정한다. 기존 테스트 파일의 순증감 +10행과 등록 지원 +37행을
합산하고 미확인 지원 1,550행과 예약 2행을 보존한다. 정확한 상한 전이를
기록하는 예산 도구 1행은 별도로 집계한다. Case·서브테스트·시간·worker 상한은
기존 값을 적용한다.

### #976 Controller 설정 표시와 CLI 인자 문법 검증 분리

설정 값 투영과 CLI 인자 문법을 각각 기존 집중 Case 1개로 직접 선택한다.
기존 설정 패널 Case의 본문을 전용 지원 파일로 옮겨 동일 클래스와 ID, fixture,
시나리오를 사용한다. 기존 공개 CLI 경로, 명령 문법과 설정 작업으로 확대한다.

기준 `4e52c075`의 테스트 소스 상한을 158,560행에서 **158,588행**으로
조정한다. 기존 테스트 파일의 순증감 -10행과 등록 지원 +38행을
합산하고 미확인 지원 1,550행과 예약 2행을 보존한다. 정확한 상한 전이를
기록하는 예산 도구 1행은 별도로 집계한다. Case·서브테스트·시간·worker 상한은
기존 값을 적용한다.

### #977 터미널 시작 화면과 공통 ANSI 검증 분리

기존 시작 화면 스냅샷과 일반 렌더링의 ANSI 동일성 사례를 각 파일의
집중 선택에 연결한다. 기존 스냅샷 본문과 두 fixture 값 생성 함수를
전용 지원 파일에 두고 기존 클래스 ID와 시나리오를 사용한다.

기준 `a58e94f7`의 테스트 소스 상한을 158,588행에서 **158,623행**으로
조정한다. 기존 테스트 파일의 순증감 -27행과 등록 지원 +62행을
합산하고 미확인 지원 1,550행과 예약 2행을 보존한다. 정확한 상한 전이를
기록하는 예산 도구 1행은 별도로 집계한다. Case·서브테스트·시간·worker 상한은
기존 값을 적용한다.

### #840 의미 동기화 검사와 해결 의무 검증

기준 `c34400a2`에서 기존 테스트 ID를 확장했다. 다섯 변경 지점과 초기 미작성,
현재 근거와 미확인 범위를 구분한다. 파일시스템·SQLite에서 동일한 기록을 읽고
잘못된 출처·상태 전이를 거절한다. 분기와 병합, 실제 Lead의 후보 검토,
별도 Apply·Commit 및 복구 경로를 기존 사례에서 검증한다.

소스 상한을 **158,623 → 159,338행**으로 조정한다. 일반 소스 151,307행,
등록 지원 6,481행, 기존 미확인 지원 1,550행의 합계다. 신규 공유 동기화
fixture를 등록 지원에 포함했다. 기존 미계상 fixture의 이벤트 export와
provider 계약 ID 매핑에 추가한 메타데이터 6행, 정확한 상한 전이 1행은
별도로 기록한다. 기존 2,544개 ID, 8,690개 subTest 상한, worker 및
18,000초 합계와 3,600초 shard 상한을 유지한다.

Codex 1차 리뷰 수정으로 후보 없는 현재 검토의 증거 왕복, 해결 전이와
서로 다른 상태 digest 거절을 기존 이력 테스트에 추가했다. 실제 20행을
위 일반 소스와 상한에 반영했다.

전체 5개 shard의 회귀 보고를 확인하고 현재 Apply 증거와 미검사 후보
경계를 기존 이력 테스트에 연결했다. 공개 계약 소유권 검증을 포함한
정규 소스 순증 20행과 기존 미계상 facade 순서 데이터 2행을 반영했다.

### #841 검토된 Apply 묶음과 실제 Commit 트리

기존 Apply·Commit 권한 사례로 전체 묶음 기록, 검증된 부분 기록, 제외된 문서의
불일치, 재시작, 불확실한 Apply 이후의 기록 차단을 검사한다. 기존 저장 전환
사례에 검증된 Commit 요청과 결과를 포함해 파일시스템·SQLite·아카이브에서
동일한 이벤트와 투영을 확인한다. 기존 Git 후보 사례가 런타임 관리 세션에 대한
직접 준비를 차단하고 브랜치 상태를 보존하는지 검사한다.

필요한 테스트 소스 행에 대한 기존 사용자 승인을 적용해 상한을 159,338행에서
**159,552행**으로 조정한다. 일반 테스트 151,515행, 등록 지원
6,487행, 기존 미확인 지원 1,550행을 계상한다.
Case ID 2,544개, 서브테스트 상한 합 8,690개, 5개 shard, 최대 4 worker,
전체 18,000초와 shard당 3,600초를 유지한다.

### #842 조건부 Apply와 동기화 복구

기존 Apply 권한 사례에서 알려진 동기화 문제의 공개와 승인, 오래된 승인 차단,
불확실한 실행 복구, 관련 수정과 재적용, 별도 Commit을 검사한다. 읽기 전용 검토는
동일한 두 문서를 실제로 읽고 기존 적용에 연결해 새 Commit 요청을 준비한다.
기존 저장 전환 사례는 파일시스템·SQLite·아카이브의 동일한 이력과 복구 선택을
검사한다. 소스 한도를 159,552행에서 **160,074행**으로 조정한다. 정규 테스트
151,970행, 등록 지원 6,554행, 기존 1,550행을 합산했으며, ID 2,544개와 하위
테스트 상한 합계 8,690개, 시간 한도 18,000초와 3,600초를 유지한다.

### #843 확정 문체 규칙과 작품 전체 개정

기존 Apply 권한 사례에서 현재 규칙·영향 검토를 선택하지 않은 교체를 차단하고,
세 담당자가 먼 원고까지 실제로 읽은 뒤 후보 없이 영향 검토를 기록하는 경로를
검사한다. 기존 터미널 사례는 여러 보존 조건·예외의 전달과 취소 시 무결정을 확인한다.
기존 저장 전환과 Git 사례는 정확한 규칙 권한, 오래된 영향 근거 차단,
조건부 Apply, 재시작 복구와 커밋 트리를 검사한다. 소스 한도를 160,074행에서
**160,457행**으로 조정한다. 정규 테스트 152,174행, 등록 지원
6,733행, 기존 1,550행을 합산했다. ID 2,544개와 하위테스트 상한
합계 8,690개, 시간 한도 18,000초와 3,600초를 유지한다.

### #1193 공급자 실패 응답 기록

기준 상한 160,457행을 **160,515행**으로 변경한다. 기준 소스 160,454행에
기존 진단, 어댑터, 뷰어 사례의 회귀 검증 61행을 반영했다. 기존 미등록 공용 native fixture에는 실패 출력용 2행을 추가했다. 현재 정규 테스트
152,232행, 등록 지원 6,733행, 기존 보조 1,550행이다. Codex가 남긴 오류 메시지와
응답 본문, Antigravity의 종료 응답과 실패 표시를 기존 사례에서 검증한다.
정확한 소스 상한 전환만 허용한다. 정규 ID, subTest 상한, 시간 및 worker 상한은
기존 기준을 적용한다.

### #1192 Codex 응답 스키마의 설명과 참조

기존 스키마 투영과 Codex 호출 사례에서 설명이 붙은 참조의 전송 형식,
원래 검증 규칙, 요청 기록과 바이트 계상을 검사한다. 모듈 그래프 사례에는
스키마 투영을 호출하는 두 의존성을 반영한다. 사용자의 2026-11-28 승인으로
이번 수정의 실제 증가분 41행을 계상하고, #1193 통합 기준 160,515행에서
**160,556행**으로 조정한다. 정규 테스트 152,273행, 등록 지원 6,733행,
기존 미확인 지원 1,550행을 합산한다. Case ID 2,544개, 서브테스트 상한 합
8,690개, 5개 shard, 최대 4 worker, 전체 18,000초와 shard당 3,600초를 유지한다.


## 테스트 실행 패키지 이관

#1202는 정규 사례 2,544개와 subTest 상한 합계 8,690개를 보존한다.
`tests/fixtures/test_package_moves_v1.json`은 물리적으로 이동한 사례의 이전 ID,
새 ID, 원본 및 메서드 해시를 기록한다. 과거 예산 검증은 이관 전 고정 목록을 읽는다.
테스트 본문은 기존 판단을 유지하며 이동에 필요한 import, 경로와 정규 ID만 연결한다.

실행 말단 패키지의 소유 범위와 공용 입력의 소비자는
`tests/fixtures/test_package_shards_v1.json`에 등록한다.
정규 사례를 수집하지 않는 메서드 정의와 지원 모듈도 소비 패키지 또는 공용 지원 패키지에 둔다.
`verification`은 기존 예산 검사에서 일부 공용 정의의 위치와 정규 ID를 확인하며 자기 사례만 수집한다.
Whole Front는 `lead.front`의 단일 사례다. 이관 후 합산한 소스 비용은 **160,925행**이며
`test_budget_v1.json`과 소스 원장으로 대조한다. 전체 18,000초 및 샤드당 3,600초
한도는 유지한다.

## #1214 문서별 호출 집계와 리뷰 라운드 회귀 소스 배정

`29e566af`의 테스트 소스 상한 160,925행에 문서 계획 검증 41행, 리뷰 라운드와
구·신계약 경계 검증 34행, 필드 스냅샷 4행, 기본 Lead 준비 회귀 검증 21행, 공용
산출물 준비 fixture 검증 18행, 전문가 라우팅 검증 12행, 진행 정책의 6회 호출
검증 25행, 레거시 복구 정책 고정 4행을 계상한다. 2026-11-15 사용자 소스 행 추가
승인을 정확한 **160,925 → 161,084** 전이에 적용한다. 테스트 151,587행,
지원 7,947행, 레거시 1,550행이며 기존 2,544개 정규 ID, subTest cap 합 8,690,
18,000/3,600초 및 worker 한도를 유지한다.

호스팅 영향 검증에서 확인된 준비 실패를 진단하기 위해 산출물 fixture 4행과 문서 계획
테스트 4행을 추가했다. 현재 계상은 테스트 151,591행, 지원 7,951행, 레거시 1,550행이다.
정확한 **160,925 → 161,092**와 **161,084 → 161,092** 전이를 허용하고, 이전 전이 및
동일한 ID, subTest, 시간과 worker 한도를 보존한다.

동일 리뷰 복구의 두 가지 이력 경계를 검증하는 기존 사례에 82행을 추가했다. 현재
정책의 실행 시작과 배정을 검증한 뒤, 공급자 호출 없이 중단된 이력을 별도로 구성한다.
직전 전이와 기존 테스트 ID·subTest·시간·worker 한도를 보존하며 정확한
**160,925 → 161,174**와 **161,092 → 161,174** 전이를 허용한다. 테스트 151,673행,
지원 7,951행, 레거시 1,550행으로 계상한다.

기존 3분야 원고 리뷰 사례에서 같은 준비 실행의 6회 호출과 전체 16회 호출을 정규 원장
및 저장소 이전과 함께 검증하는 23행을 추가했다. 정확한 **160,925 → 161,197**과
**161,174 → 161,197** 전이를 적용한다. 테스트 151,696행, 지원 7,951행, 레거시
1,550행이며 기존 ID, subTest, 시간 및 worker 한도를 유지한다.

기존 리뷰 라운드 경계 사례에서 대화를 건넌 동일 조합의 두 시작, 세 번째 시작 거절,
후보 내용과 승인 범위의 독립적인 변경, 이전 조합 복귀를 검증하는 60행을 추가했다.
정확한 **160,925 → 161,257**과 **161,197 → 161,257** 전이를 적용한다. 테스트
151,756행, 지원 7,951행, 레거시 1,550행이며 기존 ID, subTest, 시간 및 worker
한도를 유지한다.

다섯 번 검색한 뒤 공급자 응답에 제시할 문서 근거를 최종 호출의 정확한 근거 목록에서
선택하도록 기존 테스트를 수정했다. 이 변경에 필요한 2행을 반영해 **160,925 → 161,259**
및 **161,257 → 161,259** 전이를 적용한다. 테스트 151,758행, 지원 7,951행, 레거시
1,550행이며 기존 ID, subTest, 시간 및 worker 한도를 유지한다.

현재 정책의 제안·리뷰·Commit 사례에서 실제 호출과 종합의 의무를 검증하도록 기존
단언을 수정했다. 과거 호출 예산을 재생하는 공유 fixture는 초기 제안에 예전 정책을
명시한다. 테스트 13행과 지원 3행을 반영해 **160,925 → 161,275** 및
**161,259 → 161,275** 전이를 적용한다. 테스트 151,771행, 지원 7,954행, 레거시
1,550행이며 기존 ID, subTest, 시간 및 worker 한도를 유지한다.

리뷰 라운드 모듈 추가에 맞춰 의존 그래프 기준값과 직접 의존성을 교정했다.
기존 공개 이름 검사는 정책 열거형을 정의 모듈에서만 노출하는 계약을 검증한다.
검사 변경에 필요한 12행을 반영해 **160,925 → 161,287**과 **161,275 → 161,287**
전이를 적용한다. 테스트 151,783행, 지원 7,954행, 레거시 1,550행이며 기존 ID,
subTest, 시간 및 worker 한도를 유지한다.

현재 계약의 응답 교정 테스트는 원래 호출에서 발생한 거절 증거를 전달한다.
공유 테스트 코드 2행을 반영해 **160,925 → 161,289**와 **161,287 → 161,289**
전이를 적용한다. 테스트 151,783행, 지원 7,956행, 레거시 1,550행이며 기존 ID,
subTest, 시간 및 worker 한도를 유지한다.

터미널 회귀 사례에서 다른 거절에 대한 교정과 같은 거절의 반복에 따른 중단을
검증하는 4행을 반영했다. **160,925 → 161,293** 및 **161,289 → 161,293**
전이를 적용한다. 테스트 151,787행, 지원 7,956행, 레거시 1,550행이며 기존 ID,
subTest, 시간 및 worker 한도를 유지한다.

인증 복구에서 과거 호출 상한을 확인하는 기존 사례에 과거 정책을 명시했다.
테스트 5행을 반영해 **160,925 → 161,298**과 **161,293 → 161,298** 전이를
적용한다. 테스트 151,792행, 지원 7,956행, 레거시 1,550행이며 기존 ID,
subTest, 시간 및 worker 한도를 유지한다.

1차 리뷰에서 확인한 범위 변경과 미제출 리뷰 복구를 기존 사례에 추가하고,
예전 호출 한도를 검증하는 복구 사례에 해당 정책을 명시했다. 테스트 91행을
반영해 **160,925 → 161,389**와 **161,298 → 161,389** 전이를 적용한다.
테스트 151,883행, 지원 7,956행, 레거시 1,550행이며 기존 ID, subTest,
시간 및 worker 한도를 유지한다.

상담 계획 모듈의 현재 정책 함수와 의존성 세 개를 공개 경계 검사에 반영했다.
테스트 4행을 포함해 **160,925 → 161,393**과 **161,389 → 161,393** 전이를
적용한다. 테스트 151,887행, 지원 7,956행, 레거시 1,550행이며 기존 ID,
subTest, 시간 및 worker 한도를 유지한다.
