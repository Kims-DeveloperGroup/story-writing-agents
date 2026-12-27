# 리팩토링의 개발 피드백과 검증

패키지 리팩토링은 수정에 필요한 최소 검증의 실행 요청부터 실제 실패·성공을
확인하기까지 걸리는 시간을 줄여야 한다. [#938의 사례 접근](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/938)을
[부모 #962](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/962)의 각 전달 단위에 적용한다.

## 사례를 먼저 정한다

코드를 이동하기 전에 원본 ID/사례, 입력, 준비 상태, 실제 생산 경계, assertion과
부정 사례, 새 ID 또는 유지할 통합 ID를 이동표에 적는다. 독립 조합은 직접 선택할
수 있는 사례로 분해하고, 순차 상태 전이가 핵심인 시나리오는 통합 사례로 유지한다.
새 시나리오를 추가하거나 기존 실패를 삭제·완화·skip으로 숨기지 않는다.

순수 codec과 formatter는 실제 생산 함수를 최소 입력으로 검사한다. 불필요한
Runtime·workspace·provider를 만들지 않고 기대값은 결과와 독립적으로 적는다.
문서 binding·권한·Confirm·Apply 변경은 실제 생산 상태 전이를 통과하는 최소 통합
증거를 포함한다. 순수 helper나 binder/spy의 통과는 실제 host 전이를 증명하지 않는다.

mutable fixture·이력·권한은 매번 새로 준비한다. 재사용은 불변임이 확인된 준비에
한정한다. 코드 이동으로 lock·await·호출 수·예외 순서·취소·정리가 달라지지 않게 한다.

## 변경 중에는 정확한 기존 사례를 선택한다

테스트는 GitHub Actions의 **PR validation**에서 실행한다. 집중 검증은 **Run workflow**에서
브랜치와 `affected`를 선택하고 `test_ids`에 정규 ID를 한 줄에 하나씩 입력한다.
아래 `tests.runner run` 예시는 Actions 작업 안에서 적용하는 선택 및 보고서 형식이다.
`tests.runner list`로 실행 전에 ID를 확인할 수 있다.

현재 제공하는 정규 ID 선택으로 필요한 검증부터 실행한다. 다음은 기존 순수 계약의
실행 예시이며 전체 검증의 통과 증거는 아니다.

```bash
PYTHONPATH=src python -m tests.runner run \
  --id tests.test_selected_task_material_codec.SelectedTaskMaterialCodecTests.test_two_captures_keep_closed_wire_shape_and_order \
  --json /tmp/selected-task-material.json
```

공유 fixture는 모든 소비자로, wire shape·offer는 관련 producer/decoder로, 상태·권한은
실제 host·history/replay/restart 경계로 확대한다. 여러 책임은 중복을 제거한 합집합을
선택하고 영향이 불명확하면 범위를 넓힌다. 변경 기반 선택은 다음과 같이 실행한다.

```bash
PYTHONPATH=src python -m tests.runner list --changed-from origin/main --json /tmp/focused-selection.json
PYTHONPATH=src python -m tests.runner run --path tests/module_graph_fixture.py --json /tmp/focused-result.json
PYTHONPATH=src python -m tests.runner run --changed-from origin/main --scope affected --json /tmp/affected-result.json
```

변경 기반 기본 범위는 `focused`다. `--path`는 반복할 수 있고 명시한 ID·module·fast
선택은 합집합으로 처리한다. shard와는 혼용하지 않는다. 변경이 없으면 무실행으로
기록하고 잘못된 ref는 오류로 처리한다. 미등록 책임은 전체 선택으로 확대한다.
선택 결과에는 최소 사례·확장 집합·확대 사유와 실제 수집 방식을 남긴다. inventory
선언에 따른 선택 실행을 실제 전체 discovery나 전체 통과로 해석하지 않는다.

공유 테스트 helper의 정적 소비자 선언은 `python -m tests.runner.owner_map`으로
읽기 전용 검증한다. import 관계를 바꾼 뒤에는 `--write`로 갱신하고 diff를 검토한다.
생산 책임의 사례·소비자 경계는 해당 리팩토링 PR에서 명시적으로 등록한다.

helper 이동의 소비자는 단순 이름 참조뿐 아니라 module alias의 Attribute 접근과
함수 내부 local import에서도 찾는다. 원래 모듈을 통해 helper를 호출하는 기존
소비자가 새 공개 소유자를 가리키는지 확인하고, 그 소비자의 실제 owner
`depends_on`도 함께 갱신한다. 옮긴 Case와 helper 내부의 참조만 확인해서는
공유 fixture의 영향 범위를 닫았다고 판단하지 않는다.

## 실제 피드백 시간을 비교한다

대표 사례에서 같은 오류를 발견하는 RED와 올바른 결과의 GREEN을 기록한다.
RED는 대상 assertion의 실패여야 한다. import 오류·timeout·skip은 대체 증거가 아니다.
작은 수정에 여전히 무관한 Runtime 준비나 긴 전체 prefix가 필요하면 목표 미달로 남긴다.

source SHA·환경·선택/미선택 ID·실제 호출 수·실행/미실행과 함께 setup, import/collection,
실행, 정리, 결과 전달 시간을 기록한다. queue 대기는 구분한다. 같은 CI 환경에서
전후 1회 비교하고 증가 항목은 전후 각각 총 3회의 중앙값으로 재판정한다. 사례를
분해하면 원본별 합산과 중복 준비 비용도 포함한다. 수집 시간·historical weight·추정치만으로
단축을 주장하지 않고 임의의 120초 기준을 두지 않는다.

S01의 같은 오류 비교는 수동 `affected` 검증에 위 codec ID와
`compare_feedback_baseline=true`를 지정해 재현할 수 있다. 기본값은 비활성이다.
동일 CI 작업에서 현재 후보를 먼저 측정하고, 생산·기존 테스트 코드가 수정 전인
`45cf084f`를 별도로 준비해 같은 외부 controller로 측정한다. 기준선에 테스트나
helper를 추가하지 않는다. 같은 Python·locked dependency·vendor revision과
controller hash를 확인하고, checkout 준비 시간과 RED/GREEN 명령 시간을 구분한다.
지정한 영향 ID도 같은 호스트의 기준선에서 실행해 전체·메서드 시간을 짝지어 비교한다.
이는 S01의 고정 기준선 비교이며 일반 개발 실행에 매번 추가하지 않는다.

원인이 남은 시간 차이는 수동 `affected`에 `profile_selection=true`를 지정해
기존 선택을 표준 cProfile로 진단할 수 있다. 같은 고정 기준선 비교 옵션과 함께
사용하면 양쪽 함수별 비용을 확인한다. profiler 결과는 별도 artifact로 보관하고
정상 성능 표본·전체 CI 통과 증거에 포함하지 않는다. GC 관측과 동시에 사용하지 않는다.

## 전달 전에 전체 검증을 완료한다

개발 중 선택 검증과 최종 통합 검증을 구분한다. 각 PR의 최종 동일 HEAD에서 fast,
영향 테스트, 전체 5개 shard와 조정을 완료한다. 기존 최대 4 worker, 전체 18,000초와
shard별 3,600초 상한을 유지한다. 테스트 소스는 [현행 정책](../../TEST_POLICY.md)의
승인 상한과 이슈별 정확한 전이를 따른다. 이동한 테스트·fixture는 출처를 추적해
한 번만 계상하고, 하위 패키지 이동으로 비용을 누락시키지 않는다.
현재 기준 실패와 새 실패를 구분하고 미완료·시간 회귀를 완료로 표시하지 않는다.

## 계약 경계 분리와 사례 이동 — S02

계약·payload·순수 planning을 분리할 때는 승인 기반의 원본 소스와 기존 ID·assertion·부정 입력·fixture 수명·subTest 상한을 먼저 고정한다. 공개 import 경계와 도메인별 테스트 파일을 함께 옮기며, 이전 ID와 실제 새 모듈 ID를 일대일로 대응시킨다. 실제 런타임 상태 전환을 확인하는 기존 host 사례도 유지한다.

ID 이동은 사례 수나 검증 범위를 늘리거나 줄이는 허가가 아니다. 기존 수치 weight와 cap은 같은 사례로 이관하고, 등록되지 않은 새 ID는 계속 거절한다. 옛 Python 경로용 shim이나 `Case.__module__`·`id()` 위장은 사용하지 않는다. 추출 fixture와 support도 기존 소스 상한에서 계상한다.

수정 전 측정은 해당 단계의 승인 기반에 고정한다. 수동 CI가 현재 main과 같은 SHA를 거절하면 런타임·테스트가 동일한 문서 전용 체크포인트에서 실행하고, 두 경로의 diff와 소스 hash를 보존한다. S01에 고정된 `45cf084f` 비교 옵션을 후속 단계의 수정 전 기준선으로 사용하지 않는다. 정상 명령의 환경·로그·timeout 조건을 맞추고 진단 profile과 구분한다.

각 서브이슈는 상세 계획과 브랜치 준비 후 런타임·테스트 코드 편집 전에 DRAFT PR을 만든다. 구현과 검증 결과는 그 PR에 계속 갱신하며, 준비가 끝난 뒤 ready for review로 전환하고 관리 리뷰·같은 head의 전체 CI·수동 squash 종료 절차를 따른다.

helper를 외부 공개 이름으로 옮길 때는 원본 global 참조의 심볼 해석도 비교한다. 같은 이름의 인자·지역 변수·comprehension·closure가 새 이름을 포획하는지 `symtable` 또는 bytecode로 확인한다. 생성 함수에는 `make_scope`, `make_entry`처럼 실제 역할이 드러나고 기존 지역 이름과 겹치지 않는 이름을 쓴다. 함수 내부의 지연 import와 mock patch도 각 실제 소유자에 대응시킨다.
기존 Root 메서드를 새 객체로 이동할 때는 모든 self 속성의 출처도 확인한다.
전역 이름과 정규화 AST가 같아도 receiver의 메서드가 존재한다는 뜻은 아니다.
새 소유자의 필드·메서드와 외부 협력자를 구분하고, 기존 공개 콜백은 실제 호출 지점에
명시적으로 전달한 뒤 최소 기존 사례로 실행 경로를 확인한다.

검증 순서는 실제 메서드 수집·원본 대응과 정적 import 점검 뒤, 기존 최소 사례·영향 사례·최종 전체 실행으로 이어진다. 확대 실행에서 발견한 이동 오류는 같은 시나리오·assertion·부정 입력을 유지하며 한 묶음으로 교정한다. 실패로 작업량이 줄어든 실행 시간은 성능 비교에서 제외한다.

선언 이동은 decorator와 module docstring까지 원본 의미를 보존한다. 원본 소스 범위는 decorator의 시작 행을 포함하며, 클래스의 기반 타입·필드·기본값·생성자·frozen/slots와 static/class method·property 형태를 함께 대조한다. 모듈 docstring은 첫 문장으로 유지하고 그 뒤 future import를 둔다.

## S03 검증 준비

S03 #965는 실행·원장·소스 어댑터의 소유 경계를 분리한다. [동결 이동 계획](../design/refactoring/issue-965-moves.json)은 기존176개 정의·53개 공개명·117개 기존 테스트의 대응과 cap을 담는다.
승인 기반은 `a18dfc6b3faa8dc326668c77d0da12441be388f8`이며 이 문서 전용 checkpoint의 runtime·테스트·의존 파일은 그 기반과 같다.
이슈의 상세 계획과 native Ready 확인 뒤 Draft PR을 먼저 생성하고, runtime/test 편집은 그 다음에 시작한다.
Draft 이후 검증 지원을 준비하면 생산·기존 Case/fixture·runner 실행의 동등성과 controller/source hash를 별도로 고정한다. 실제 source privacy의 RED/복구 GREEN과 최소/영향/최종 전체 검증은 아직 수행하지 않았다.


## Apply·Commit 소유와 사례 선택 — #1006

[#1006](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1006)은
검토된 Apply 권한과 pending Commit의 실제 상태·generation pin 수명을
`artifact_transactions`로 이동한다. 구현 전에는 문서만 담은
[Draft PR #1009](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1009)를 먼저 생성했다.

`ArtifactApplicationAuthority`는 capability 발급·소비와 Apply·결과 게시를,
`PendingStoryCommits`는 실제 registry·교체·retire·archive 정리를,
`StoryCommitDecisions`는 재준비와 Commit·Reject/Revise를 소유한다.
`PreparedStoryCommit`은 원래 request·service·pin을 보유하며 pin을 None으로 만든 뒤 닫는다.
Root는 기존 진입점을 구성·위임하고, 두 실제 협력자는 같은 registry를 사용한다.

registry의 `observe_for_commit`은 기존 get 한 번과 단락 평가로 관측 객체와 일치 객체를
구분한다. 닫힌 항목도 감추지 않으므로 등록 부재 검사는 같은 잔류 결함을 검출한다.
교체는 원래 관측→retire→조건부 install을 보존하며, 성공 시 caller의 local 소유권을
해제하고 실패 시 기존 finally가 같은 자원을 정리한다. journal readback·lock의
implicit await·예외와 cleanup note 순서를 바꾸지 않는다.

Application 파일 1032행은 같은 request/tail/secret·pin 이전·게시·finally 불변식의
한정된 크기 예외다. registry·prepared resource·Commit 결정은 별도 파일로 분리한다.
공유 결과의 `CollaborationInvocationResult`는 binding과 pin을 실제로 보유한다.
event 함수와 pin cleanup 함수는 각각 구체적인 별도 모듈에서 원래 본문을 사용한다.

Root의 좁은 의미 함수와 기존 공개 이벤트 게시 콜백을 작업별 인자로 전달한다. callback 선택이 작업 진입 시점으로
앞당겨지고 위임 frame·await와 registry tuple이 추가되므로 비용이 0이라고 가정하지 않는다.
이미 닫힌 predecessor의 Python 객체 보유는 registry frame 반환 때 끝날 수 있지만,
명시적인 pin close·map 변경·예외 순서는 보존한다. 실제 회귀는 별도 정상 실행으로 판정한다.

기존 Apply 6개와 Commit 2개는 `tests/test_lead_artifact_application_authority.py`,
`tests/test_lead_story_commit_authority.py`의 같은 클래스·메서드로 1:1 이동한다. 입력·실제 producer·
assertion·부정 사례·subTest·수치 weight를 유지한다. 두 기존 pin 캡처 구간에서 실제
생성자를 원본 호출하는 표준 mock 관측을 사용한다. 실제 registry 부재→pin None→
여섯 FD 종료 관측을 같은 두 사례가 공유하며 테스트 전용 생산 getter는 추가하지 않는다.

파일 이관 뒤에는 새 ID와 원본 ID를 대응해 실제 발견·serial·hosted 실행 순서를 각각 확인한다.
같은 단일 클래스 테스트를 경계별 파일로 배치해 원래 순서와 준비 조건을 보존한다.
파일명 정렬에 따른 순서 변화와 코드의 실제 비용을 구분하며, 전체 시간 증가는 고정 기준으로 조사한다.

수정한 소유 파일의 선택 목록부터 확인하고 같은 경로로 실행한다.

```bash
PYTHONPATH=src python -m tests.runner list \
  --path src/story_writing_agents/artifact_transactions/artifact_application_authority.py \
  --json /tmp/application-selection.json
PYTHONPATH=src python -m tests.runner run \
  --path src/story_writing_agents/artifact_transactions/artifact_application_authority.py \
  --json /tmp/application-focused.json
```

이 선택은 전체 통과 증거가 아니다. 공유 Root·공통 계약 변경은 소비자 합집합으로
확대하며 최종 동일 HEAD의 affected·전체 5 shard와 조정을 유지한다. 동일 오류의
RED/원본 GREEN과 정상 시간 비교를 구분하고 source·환경·GC·순서·원자료를 보존한다.

이번 전달은 기존 공통 fixture와 실제 Commit의 readiness·review·synthesis 준비를 유지한다.
약 20개 소비 파일에 걸친 provider·response·Runtime fixture 소유와 전이 import 정리는
Parent #968의 미완료 범위다. 경로 이동만으로 그 의존성이 없어졌다고 주장하지 않는다.
#1007의 Confirm·전문가 실행/복구 구현은 #1006 완료 뒤 진행한다.
테스트 소스는 151429 이내로 유지해 #1004의 예약 2행을 보존하며 legacy 1550행을
출처 증명 없이 공제하지 않는다. 현재 source·실행·시간·리뷰 상태는 PR에서 확인한다.

## Confirm 결정과 실행·복구의 변경 범위

[#1007의 구현 계획](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1007#구현-계획)에
따라 `lead_execution/lead_step_decisions.py`는 Lead의 Confirm·Reject·Revise 분기를,
`lead_execution/confirmed_step_execution.py`는 확정 권한의 발급·단일 소비,
전문가 Task의 취소·join과 실행 표식 정리, 재시작 상태의 정규화를 맡는다.
`ConfirmedStepExecution`이 기존 권한 dict와 실행 표식 set의 수명을 소유하며,
Root는 같은 객체의 별칭을 유지하지 않고 소유자의 공개 동작을 호출한다.
동기 발급 뒤에 원래 실행 coroutine을 즉시 await하는 순서를 유지한다.
기존 결과·제어 이벤트·문맥 계약 helper는 각 도메인의 기존 소유 모듈로 이동한다.

기존 Specialist 실행 20개와 회계 2개 사례는 각각
`tests/test_specialist_orchestration_execution.py`와
`tests/test_specialist_orchestration_accounting.py`로 1:1 이동한다.
입력·준비·assertion·부정 조건·subTest와 fixture 수명은 보존한다.
권한과 실행 표식은 실제 소유자의 생성자를 원본 호출하는 기존 mock 방식으로 관측하며,
테스트 전용 생산 getter나 Root의 중복 상태를 추가하지 않는다.
ID 이관표와 owner·가중치·hosted 선택을 함께 바꿔 자연·분할·실행 순서를 보존한다.

실행 정리 책임을 고쳤다면 해당 파일의 선택 목록을 먼저 확인하고 좁은 범위를 실행한다.

```bash
PYTHONPATH=src python -m tests.runner list \
  --path src/story_writing_agents/lead_execution/confirmed_step_execution.py \
  --json /tmp/confirmed-execution-selection.json
PYTHONPATH=src python -m tests.runner run \
  --path src/story_writing_agents/lead_execution/confirmed_step_execution.py \
  --json /tmp/confirmed-execution-focused.json
```

Root·공유 계약 변경은 실제 소비자의 합집합으로 확대하고 최종 전체 CI를 유지한다.
[#938](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/938)의 방식에 따라
같은 취소 표식 오류를 같은 기존 사례가 잡는지 RED/GREEN으로 확인한다.
정상 시간은 같은 선택·준비·GC·worker·profile 조건의 고정 3회로 비교하며,
진단 실행은 정상 표본에 섞지 않는다. 오차 경계를 넘긴 값은 원인을 조사하고,
리팩토링에 따른 실제 추가 작업으로 확인된 회귀는 수정한다.
구현 후 통과 여부와 원자료는 [#1019의 검증 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1019)에서 확인한다.
공통 fixture와 나머지 Lead synthesis·consensus 분리는 #968의 후속 범위다.

### Workspace 세션 기록 검증의 공개 소유자 — #1004

`workspace/session_record_validation.py`는 agent state·debate state/result·ownership
검증 네 함수를 소유한다. Workspace와 SessionSourceWorkspace의 기존 13호출은
공개 함수를 직접 사용하며 원래 입력·오류·검사 순서와 regex pattern/flags를 유지한다.

이 파일만 수정한 개발 반복의 첫 선택은
`tests.agent_context.sources.test_authority_adapters.RealAuthorityAdapterTests.test_active_debate_and_all_four_owner_states_are_public_exact_and_isolated`다.
공개 facade/signature 확인은 기존
`tests.test_workspace_and_config.WorkspaceContractTests.test_workspace_facade_exports_and_signatures_are_exact`로 확대한다.
이 두 ID는 명시된 동작 선택이며 현재 `affected_full=true`이므로 formal affected 선택은
전체 2544개다. 첫 사례가 result validator·regex의 모든 부정 분기를 덮거나 이 두 사례가
전체 영향 검증을 대신한다고 주장하지 않는다. 공유 core/error 변경도 소비자 범위로 확대한다.

기존 RAG 의존 경로와 packaging source-byte 검증에 예약 두 행을 사용해 테스트 소스
151431행과 기존 상한을 유지한다. Case/ID/subTest, 가중치·profile·worker와 시간
상한은 바꾸지 않는다. 실제 같은 debate schema 오류 RED/GREEN·정상 성능·최종 전체
CI는 [출처 PR](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1023)의
source와 Evidence를 확인한다. 구현 전 Draft는 문서 전용 commit으로 먼저 생성했다.


### FD로 제한된 세션 소스 Workspace — #1005

`workspace/session_source_workspace.py`는 `SessionSourceWorkspace`와 전용 상수
다섯 개를 소유한다. 실제 소비자인 orchestrator의 기존 factory 다섯 호출은
같은 인자를 전달한다. Workspace 상속과 공개 세션 기록 검증 함수를
유지하며 FD open/verify/read/close, binding/root identity와 예외 순서는 바꾸지 않는다.

첫 기존 선택은
`tests.test_lead_orchestration.LeadRecoveryAndAccountingTests.test_minimal_reference_answer_needs_no_provider_correction`다.
기존 10개 assertion과 실제 준비·정리를 유지한다. binding/source 공유 변경은
[#1005의 기존 6개 선택과 영향 범위](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1005#구현-계획)로
확대한다. 첫 사례만으로 inode·hardlink·race·secondary-close 모든 부정 경로를
직접 덮는다고 주장하지 않는다. 같은 regular-file guard 오류의 전후 RED/GREEN과
최종 전체 CI·개별/합산/전체 정상 시간은
[PR #1026의 검증 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1026)에서
실제 실행·미실행을 구분한다.

이슈별 승인 소스 +25행은 모듈·패키징 9행과 기존 예산 정책 검증 16행에 한정한다.
현재 151,431→151,456행 전이이며 Case/subTest·시간·worker 한도는 늘리지 않는다.
[#1020](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1020)의
별도 +60행 배정과 섞지 않는다. 구현은 Development-linked 문서 전용 Draft PR을
확인한 뒤 시작했다.

### 협업 결과 게시 경계와 첫 검증 #1020

`lead_execution/collaboration_result_publication.py`의
`CollaborationResultPublication`은 동기 결과 게시와 합성 generation pin 정리를
맡는다. 같은 storage 객체만 보관하며, Root는 공개 진입 시점에 선택한 read·append·
추천 준비 동작을 호출별 인자로 전달한다. 실제 이벤트 조회·추가·추천 준비와
pin finally, 바깥 실행 표식 정리의 위치는 보존한다. 호출 도중 Root 메서드를
교체하는 임의의 사용 방식까지 호환한다고 주장하지 않는다.

게시 코드를 수정하면 기존 실제 저장 실패를 다루는 첫 Case부터 실행한다.
네 Case는 입력·준비·assertion·부정/취소 조건을 유지하며 새 소유자 테스트로
1:1 이동했다. 이 첫 Case 하나가 모든 취소·실패 경로를 덮지는 않는다.

```bash
PYTHONPATH=src python -m tests.runner run \
  --id tests.test_collaboration_result_publication.CollaborationResultPublicationTests.test_result_persistence_failure_cleans_marker_after_provider_completion \
  --json /tmp/collaboration-publication-first.json
```

게시 모듈의 변경은 [#1020의 기존 8개 기능 사례와 구조 검증 범위](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1020#구현-계획)로
확대한다. Root나 전달 계약·공유 helper의 변경은 실제 소비자 합집합을 확인하고
전체 CI를 유지한다. 새 테스트를 추가하거나 준비·resource 수명을 줄여 시간을
만들지 않는다. `event_journal`의 실제 모듈 patch와 공개 소유자의 내부 게시
메서드 spy는 기존 실패·예산 거절 관측을 유지한다.

[#938](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/938)의 접근에
따라 최종 결과 batch를 생략하는 같은 오류가 같은 기존 Case에서 RED가 되고,
정상 소스에서 GREEN이 되는지 전후에 확인한다. 정상 3회는 같은 선택·준비·GC·
worker 조건으로 비교하며 진단 실행과 섞지 않는다. 변경 전 개별·원본 합산·전체
허용 범위를 먼저 고정하고 초과 원인을 조사한다. 리팩토링 때문에 실제로
느려진 결과는 실패다. 고정 범위 안이라는 이유만으로 자동 통과시키지 않는다.

예산·partition 검증은 runner의 fresh census가 만든 실제 전체 collection을
실행 소유자의 공개 API로 받아 사용한다. 같은 실행에서 두 번째로 구성한
객체가 필요한 시나리오가 아니라면 기존 원본의 ID·정렬·객체 관계를 유지해
재사용한다. 전달이 없는 실행은 기존 discovery로 돌아가며, 원본의
full/subset provenance·fixture 수명·source binding을 바꾸거나 가짜 inventory를
대신 넣지 않는다.

이슈별 승인 소스 +60행은 현재151456→151516에만 배정한다. Case/subTest·시간·
worker 한도와 별도 이슈의 승인량은 늘리지 않는다. 구현 전 문서 전용
[Draft PR #1029](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1029)를
생성·확인했다. 실제 source/graph/receipt, 같은 오류, 정상 시간과 최종 CI의
관측 결과 및 남은 검증은 이 PR의 검증 기록에서 확인한다.

### Task·전제·조언 경계의 선택 검증 #1046

Task·공유 전제·조언/admission의 책임 분리와 수락 기준은
[#1046의 구현 계획](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1046#구현-계획)에서 관리한다.
이 전달의 첫 선택은 기존 scope·다섯 결과·실제 조언 실행·공유 전제의 네 사례다.
변경한 API를 실제로 통과하지 않는 경로는 해당 결정·권한 guard로 확대하고,
Root·공통 fixture가 바뀌면 실제 역소비자와 최종 전체 검증까지 확인한다.
첫 집합의 성공과 전체 영향 검증의 성공을 구별한다.

같은 production 오류가 assertion 이전의 domain 예외로 검출돼도 RED 후보가 될 수 있다.
원래 정상 fixture가 통과하고 변이가 실제 정책 경계를 거쳐 해당 예외를 유발했는지,
같은 오류를 전후에 검출하는지 source·원인 체인·선택/완료·정리 증거로 확인한다.
setup·선행 조건·cleanup 실패를 정책 오류 검출로 대신하지 않는다.

파일별 첫 실행은 다음 기존 Case를 선택한다. 실행은 저장소 루트에서 하며,
각 명령의 JSON 경로는 새 보고 디렉터리 안의 아직 존재하지 않는 파일로 둔다.

| 변경 소유자 | 첫 선택 |
| --- | --- |
| `lead_preparation/premise_preparation.py` | `tests.lead.specialist_routing.test_specialist_routing_runtime.SpecialistRoutingRuntimeTests.test_empty_inventory_does_not_add_unaffected_owners_and_mixed_scope_does` |
| `lead_preparation/lead_task_control.py` | `tests.test_lead_orchestration.LeadOutcomeAndProposalTests.test_all_five_outcomes_have_exact_visible_next_actions` |
| `lead_preparation/specialist_advisory_values.py` | `tests.lead.specialist_routing.test_specialist_routing_runtime.SpecialistRoutingRuntimeTests.test_provider_free_advisory_requires_scope_and_separate_confirmation`와 `tests.test_specialist_orchestration_execution.SpecialistExecutionAcceptanceTests.test_provider_free_advisory_confirms_one_specialist_without_synthesis_or_chain` |

예를 들어 task의 다섯 결과를 바꾸는 편집의 첫 확인은 다음과 같다.

```bash
report_dir="$(mktemp -d "${TMPDIR:-/tmp}/story-task-feedback.XXXXXXXXXX")"
chmod 700 "$report_dir"
PYTHONPATH=src .venv/bin/python -m tests.runner run \
  --id tests.test_lead_orchestration.LeadOutcomeAndProposalTests.test_all_five_outcomes_have_exact_visible_next_actions \
  --json "$report_dir/task.json"
```

추천/전제의 결정·권한·재시작 등 이 선택이 실제로 통과하지 않는 API를 편집하면
[#1046의 기존 통합 guard 목록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1046#구현-계획)에서
그 경로를 추가한다. 16개 도메인 사례 목록은 전체 영향 범위의 상한이 아니다.
특히 Root 호출자나 공유 `ADMISSION_BRIEF`의 수정은 실제 역소비자를 확인해야 한다.
전달 전 전체 검증은 이 첫 선택과 별개로 유지한다.

공유 전제의 기존 Case는 같은 Runtime·history를 이어 쓰므로 원래의 긴 준비·실행을
보존한다. 첫 선택이라는 이유로 짧은 실행이라고 간주하거나 공개 경로를 순수 함수·spy로
대체하지 않는다. 오류 검출 자료와 정상 성능 자료도 별개로 보존하며, 서로 다른
부분 선택·hosted 프로필·shard 모집단의 시간을 합쳐 성능 통과로 판정하지 않는다.


### 테스트 정의 파일과 실행 정체성 보존

작은 도메인 파일로 기존 테스트 메서드를 옮길 때는 실제 Case ID·fixture 수명·weight 그룹·shard 배정도 확인한다. 함수 정의를 가진 plain class와 기존 concrete TestCase의 직접 함수 바인딩은 wrapper 없이 기존 실행 정체성을 보존할 수 있다. 함수의 실제 정의 모듈과 concrete 클래스의 모듈은 다르며, 둘을 가짜 __module__ 값으로 숨기지 않는다.

등록된 도메인 정의 모듈은 기존 owner map의 실제 파일과 focused/affected ID가 같은 닫힌 선택으로 해석한다. 원래 ID/module 선택 경로를 보존하고, 실제로 로드한 bound 함수의 정의 모듈까지 검증한다. 빈 모듈이나 다른 모듈의 함수를 선택해 성공을 표시하지 않는다. 예를 들어 아래 도메인 파일 선택은 원래 SpecialistRoutingRuntimeTests의 실제 Case 한 개를 실행한다.

```bash
PYTHONPATH=src python -m tests.runner run \
  --module tests.lead_fixtures.test_specialist_advisory_scope \
  --json "$report_dir/advisory-scope.json"
```

이 경로의 Case ID는 기존 tests.lead.specialist_routing.test_specialist_routing_runtime.SpecialistRoutingRuntimeTests.test_provider_free_advisory_requires_scope_and_separate_confirmation이다. 정의 위치 이동만으로 전체 suite의 fixture 그룹을 다시 나누거나 관측 시간에 맞춰 weight를 조정하지 않는다. 실제 canonical ID·MRO·launch 순서·원래 weight bytes와 shard ID집합을 함께 확인한다.

### Artifact·작성 목표·terminal 경계의 선택 검증 #1047

[#1047의 구현 계획](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1047#구현-계획)은 Artifact 검토·consultation·작성 목표·실패/fallback의 기존 정책과 실제 실행 수명 경계를 관리한다. 값 정책은4개 owner가, 원래 read/capture/lock/append/provider·정리는 기존 실행 경계가 소유한다.

기여자는 바꾼 정책을 실제로 통과하는 기존 Case부터 선택한다. 일반 history projection, incomplete-core-workflow, unread/truncated grounding이 전체5정의 변경의 최초3개 집합이다. fallback 값만 바꾸면 기존 drafting/review-routing witness가 더 작은 첫 선택이며, 실패 draft까지 바뀌면 grounding의 실제 실패 이벤트·복구 경로도 포함한다. 예전 D의151/839초를 현재 source나 다른 실행 문맥의 측정값으로 사용하지 않는다.

기존 Artifact8개 메서드의 정의는 다음 도메인 파일에 있으며 원래 구체 TestCase와 canonical ID·MRO·fixture·hosted/weight 구성을 유지한다. 각 정의 모듈은 등록된 기존 ID 집합으로 선택되고 실제 bound function의 정의 모듈·receiver를 모든 ID에 대해 확인한다.

| 정의 모듈 | 기존 Case 수 | 책임 |
| --- | --- | --- |
| `tests.lead_fixtures.test_artifact_candidate_creation` | 2 | Confirm 전후 후보 생성과 검색/읽기 근거 |
| `tests.lead_fixtures.test_artifact_candidate_revisions` | 3 | 충돌·수정·fresh authority·후보 교체 |
| `tests.lead_fixtures.test_artifact_authority_boundaries` | 2 | ordinary discussion과 provider 권한 경계 |
| `tests.lead_fixtures.test_artifact_review_recovery` | 1 | 합성 실패와 재시작의 권한/결과 |

예를 들어 Actions의 체크아웃에서 canonical runner로 후보 생성의 기존2개 Case를 선택한다.

```bash
report_dir="$(mktemp -d "${TMPDIR:-/tmp}/story-artifact-feedback.XXXXXXXXXX")"
chmod 700 "$report_dir"
PYTHONPATH=src .venv/bin/python -m tests.runner run \
  --module tests.lead_fixtures.test_artifact_candidate_creation \
  --json "$report_dir/candidate-creation.json"
```

정의 모듈의 `--module` 선택과 `--path`의 보수적인 depends_on 역closure는 별도다. canonical 파일이 새 정의를 import하는 실제 의존 때문에 경로 기반 선택은 원래 통합 owner까지 확대될 수 있다. 좁은 선택의 성공을 전체 영향 성공으로 표시하지 않고, 필요한 기존15개 직접 Case·별도 witness·실제 역소비자와 최종 FAST/전체5shard/reconcile을 확인한다. 실제 같은 ReplyTrace 오류의 RED/GREEN, 정상 시간과 진단 자료도 서로 구분한다. Case·subTest·시간·worker 상한은 유지하고 Root와 공유 fixture를 바꾼 경우 전체 검증 fallback을 보존한다.

## 전문가·합성 응답과 host 경계 — #1048

[#1048의 수락 계획](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1048#구현-계획)은
응답 계약·해석과 공통 revision 판정을 먼저 분리하고, 같은 이슈에서 실제 host 정책과
실행 수명을 순차적으로 정리한다. 첫 계약 전달 뒤에도 전체 완료 조건과 기존 관측을
유지하며, 후속 경계는 편집 전에 준비를 재검증한다. 구현 전 Draft는 이 계획 링크로 시작한다.
