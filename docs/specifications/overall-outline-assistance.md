# 전체 개요 도움의 코어 설계

## 범위와 기준

[전체 개요 도움 요구사항 v1](https://github.com/Kims-DeveloperGroup/story-writing-agents/blob/412371e03134ca87759592dcff536e86406f7bb9/docs/requirements/overall-outline-assistance.md)과 [코어 설계 스냅샷](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1336#issuecomment-7792663949)을 따른다. [코어와 API](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1336)는 대화 요청, 미리보기의 작업 상태, 문서 변경 제안과 명시적 반영을 소유한다. [WebKit과 터미널 UI](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1337)는 화면에 상태를 표시하고 편집기 동작에 연결한다.

[전체 개요 작성 지원 v2.0](https://github.com/Kims-DeveloperGroup/story-writing-agents/blob/ae52aca0290f6d84490b1923e7504c11af72d6aa/docs/requirements/overall-outline-assistance.md)은 새 가이드의 작성 지원과 작업 상태 요구사항을 확장한다. [#1347 합의 기준](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1347#issuecomment-7845544115), [#1348 선행 Git 계약](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1348#issuecomment-7845739652), [#1349 공통 가이드](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1349#issuecomment-7845638620), [#1350 화면](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1350#issuecomment-7845639180)의 전달 단위를 따른다. 선행 Git 계약은 SPEC-5에 추가한다. 공통 가이드와 화면의 세부 설계는 각각의 전달에서 갱신한다.

## 책임과 인터페이스

| 구성 요소 | 책임 |
|---|---|
| `writing_outline` | 프리셋과 Markdown 구조, 임시 편집본과 포함된 작가 답변, 평가와 제안의 출처 확인, 본문 조립 및 반영 조건을 소유한다. |
| Plot 호출 어댑터 | 현재 작업에 필요한 대화, 고정된 입력과 허용 식별자를 조립한다. Codex App Server의 기존 격리 전송에서 저장본 읽기를 승인하지 않은 채 응답을 받는다. |
| `WritingSession` | 현재 첨부 세션의 전체 개요 도움 수명을 소유한다. 기존 Plot 프로필과 실행기를 구성하고 첨부가 끝나면 미리보기 상태를 폐기한다. |
| 두 편집기 | 시작할 때 전체 개요의 현재 버퍼를 전달하고, 적용할 때 출처 버퍼의 일치를 다시 확인한다. 반환된 전체 교체를 하나의 Undo 단위로 반영한다. |

하위 코어는 편집기 구현을 참조하지 않는다. 일반 Advice의 저장본 근거·대화 기록·읽기 승인과 개요 도움의 임시 내용은 수명이 다르다. 저장·Commit은 편집기와 문서 명령의 기존 공개 경로에서 실행한다.

## SPEC-1. 프리셋과 평가

세 프리셋의 핵심 항목 키와 표시 제목은 앱이 정의한다. 문서 구조는 `# 전체 개요`와 `- 기본 조합: 소설` 같은 메타데이터, H2 항목과 해당 H3 세부 항목으로 구성된다. 제목만 있는 항목, 잘못된 계층, 중복, 보류와 실제 내용은 별개로 판단한다. 항목의 순서는 판단에 포함하지 않는다.

Plot에는 선택된 프리셋의 모든 핵심 항목과 현재 초안에 있는 근거를 보낸다. 충족 근거는 해당 항목에 있는 현재 텍스트여야 한다. 완성 판정은 앱의 구조 결과와 현재 출처에 대응하는 Plot 내용 평가를 합쳐 계산한다. 초안의 리비전이 바뀌거나 평가가 실패하면 이전 평가는 만료된다. 대화에서는 현재 작가 요청, 활성 항목, 선행할 항목, 미충족 핵심 항목, 선택 항목 순으로 하나의 목표를 정한다.

프리셋을 선언한 v3 전체 개요의 완성 여부는 도움 흐름에서 안내에 활용한다. 기존 v2 검증과 프리셋 없는 v3 문서의 읽기·사전 검사 계약은 계속 지원한다. 기존 양식은 작가가 선택했을 때만 새 조합으로 변환한다.

## SPEC-2. 대화와 임시 편집본의 수명

1. 도움을 열면 현재 버퍼와 편집 출처를 캡처한다. 기본 조합 없이 시작할 수 있다. 작가의 한 줄과 다음 질문이 생기면 미리보기를 열 수 있다. 기존 작성본은 즉시 가져올 수 있다.
2. 미리보기는 시작 버퍼와 단일 임시 편집본, 임시 리비전을 가진다. 대화 중 반환된 의견은 제안이며 현재 초안을 고칠 권한을 주지 않는다. 초안이 직접 수정되어 답변이 늦게 도착하면 그 버전의 수정 제안을 재사용할 수 없다.
3. 작가가 답변을 선택해 배치를 실행하면 앱이 선택한 원문을 조립한다. 이전 선택, 복수 선택, 재선택은 임시 편집본 범위에서 관리한다. 기존 섹션은 보존하고 필요한 항목만 만든다. 수정안은 대상과 변경 내용을 확인한 뒤 작가가 선택해야 적용된다.
4. 자동 쓰기 작업 하나가 실행 중일 때 다른 쓰기를 거절한다. 조회와 가이드 생성에 쓰기 권한을 부여하지 않는다. 작업 식별자·대상 리비전이 맞는 응답만 채택하고, 도중에 실패하면 해당 쓰기 권한을 해제한다.
5. 편집기 반영은 전체 임시본을 원래 버퍼의 교체 후보로 반환한다. 호출자는 정확한 현재 버퍼가 여전히 출처와 같을 때만 이를 새 편집기로 받아들인다. 결과와 조합은 기존 Save로 파일에 저장할 수 있다. Commit은 별도 절차다. 작가가 임시본을 폐기한 후에도 원래 편집 내용으로 이어갈 수 있다.

## SPEC-3. 문서 변환과 기본 조합 변경

변환 전에 Markdown 원문과 원문 위치를 저장한다. 일반 문단을 보수적인 문장 경계에서 다룰 수 있고, 분리 시 깨지는 목록과 인용 같은 블록은 함께 유지한다. 앱이 겹치지 않는 ID를 부여하고 Plot이 원문 유지 또는 허용 경로의 재구성 결과를 제안한다. 병합할 부분 중 원문에서 가장 앞선 텍스트 조각이 재구성된 결과를 제공하고, 뒤의 조각은 그 순번을 참조한다. 의미를 바꾸지 않는 표현 수정과 재배치를 허용한다.

앱은 원문 전체의 대응, 중복, 허용 경로, 현재 임시 버전과 같은 구조적 사실을 확인한다. 병합 기준 조각에 대체 문장이 없으면 연결된 조각을 개별 원문으로 보존한다. 내용의 의미는 작가가 원문과 전체 결과를 확인하며 조정한다. 배치하기 어려운 내용도 보관하며, 취소·검증 실패 시 작업 직전 원문을 보존한다.

Plot은 글의 주된 목적이 달라졌고 현재 기본 조합이 덜 적합하며 더 알맞은 조합이 있을 때 전환을 제안한다. 작가가 같은 제안을 거절한 경우 새로운 변화까지 반복 제안을 피한다. 변경을 선택한 경우 기존 변환 계획과 함께 초안을 만들고, 새 핵심 항목으로 평가한다. 새 기본 조합을 편집기에 반영하는 책임 역시 작가에게 있다.

## SPEC-4. 에이전트 검증과 실패

일반 안내·답변 배치·수정안·변환에서 사용하는 출력의 필수 키와 허용 값은 작업별로 정의한다. 제공자에게 제출한 초안, 현재 소스 범위, 허용 경로와 원문 식별자만 근거로 쓴다. Markdown과 답변 본문은 자료로 취급한다. Plot이 제안한 선택적 세부 제목이 상위 항목과 맞지 않으면 앱은 제안된 상위 항목을 사용한다. 작가는 기본 조합과 보류 항목 등 문서의 머리말을 별도 동작으로 바꿀 수 있다. 앱에서 응답을 다시 검사하고 안전하게 조립할 수 없는 결과는 반영하지 않는다. 용량을 초과하거나 에이전트가 실패하면 작가는 직접 수정하거나 작업 범위를 줄일 수 있다.

[Codex App Server의 턴별 입력과 스키마](https://learn.chatgpt.com/docs/app-server#turns)를 사용한다. Story는 CLI 릴리스 번호를 비교하지 않는다. macOS App Server의 식별 정보, 격리된 실행 환경, MCP 상태와 구조화 응답을 실제 프로토콜로 검증한다. Settings는 설치된 CLI의 묶음 모델 목록을 검증해 표시한다. 검증 기록에는 사용한 CLI와 실제 전송 결과를 남긴다.

## 편집기 연결

[UI 기준](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1337#issuecomment-7795607321)을 따른다. 전체 개요의 Tools에서 현재 버퍼로 도움을 연다. 한 작업에서 Guide, Draft, Original을 제공한다. 빈 개요의 Guide는 첫 줄을 받고, 기존 개요의 Guide는 현재 내용으로 시작한다. Draft를 처음 열 때 권장 조합과 설명을 볼 수 있고, 변환과 조합 변경은 별도 조작으로 선택한다. Original은 진입 당시 내용과 변환 직전 사본에 대한 읽기 전용 보기다.

편집기가 열린 동안 각 화면은 하나의 현재 작업 상태를 표시한다. WebKit의 비공개 편집기 브리지는 문서 하나와 상태를 별도 메시지로 가져온다. 터미널과 WebKit은 Plot 응답을 기다리는 동안 화면을 계속 처리한다. 일반 안내나 수정안 생성을 기다리는 중에도 직접 수정할 수 있다. 자동 쓰기 중에는 화면 전환과 본문 읽기를 유지하고 직접 수정의 제한 이유를 표시한다. 각 편집기는 현재 리비전과 변환·수정안의 식별자를 함께 보내며, 실패하면 코어가 보존한 현재 초안으로 이어간다.

편집기 반영은 진입 시점의 버퍼와 현재 버퍼가 일치할 때만 가능하다. WebKit은 제목까지 포함하는 전체 교체를 기존 Markdown Source 이력에 추가하고 해당 편집기로 포커스를 옮긴다. 터미널은 기존 편집 이력에 전체 교체를 하나의 항목으로 기록한다. 취소 후에는 진입 전 편집 내용과 포커스로 돌아간다. 저장과 Commit은 기존 편집기 액션이다.


## SPEC-5. 저장된 검토 정보의 버전 관리와 main 계승

요구사항 FR-46·47 및 AC-42–44, AC-52, AC-59, AC-62의 Git 및 저장 경계다.

### Git의 초기화·현재 main 및 세션 생성 기준

기존 initializer와 v2 baseline의 parentless 초기화 커밋 및 manifest 검증을 유지한다. v3의 검증된 main HEAD는 초기화 커밋에서 발전한 작품의 커밋을 포함할 수 있다. 현재 main 및 생성 시점의 tree에서 네 core Markdown 파일을 요구한다. canonical manuscript 경로와 전용 saved review 경로는 선택적으로 존재할 수 있다. 이외 초기화 scaffold의 protected paths, modes 및 contents는 초기화 근원과 대조한다. 잘못된 repository topology, 다른 root, unsafe Git entry, staged/uncommitted protected changes는 기존 검증 경계를 적용한다. 기존 설정 저장의 허용 경계도 유지한다.

새 세션은 검증된 현재 main HEAD를 생성 기준으로 캡처하고 provisioning journal 및 durable seed에 연결한다. 과거 seed는 기존 단일 초기화 root에서 시작한 것으로 읽는다. 소유가 검증된 이전 세션은 현재 main의 전진으로 동일성을 잃지 않는다. Git operations 및 recovery는 기존 Guard/CAS, exact worktree binding 및 clean index를 사용한다. 초기화 근원, 현재 main과 session start를 각각의 책임에 따라 구별한다. main을 갱신하거나 다른 세션의 변경 사항을 적용하는 작업은 이 API의 책임에 포함하지 않는다.

### 저장·선택적 Commit 전용 상태

전용 경로는 `core_documents/global_outline.review.json`이다. 저장 상태는 versioned UTF-8 JSON envelope, 관련 저장 개요의 SHA-256 식별 정보 및 core guide의 review/context payload를 담는다. 평가 대상의 버전 식별 정보로 대응 관계를 확인한다. Writing artifact storage의 dedicated saved-review read/save 경로는 일반 manuscript 및 Agent publication/reference 대상과 독립된 path 및 custody 계약을 사용한다. 저장 시 expected outline digest 및 review digest를 확인하고 원자적 저장과 기록을 제공한다. Core는 payload의 평가/작가 결정 및 요약 맥락을 검증한다. 저장 대상 개요와 평가 대상이 일치하지 않으면 작가에게 현재 평가로 표시하지 않는다.

Selected Commit은 위 경로를 전용 적격 경로로 분류하고 검증된 저장본, 고정 preview, 명시 확인, 정확한 ref/index publication 및 recovery의 기존 절차로 별도 또는 개요와 함께 선택한다. Link/readiness 검사는 기존 Markdown 문서를 대상으로 한다. 이전 main에서 계승된 상태는 B의 committed baseline으로 인식한다. 해당 세션의 변경을 다시 저장한 뒤 선택할 수 있다. 리뷰 상태 부재는 정상 상태이며 손상된 review는 기존 개요 편집을 막는 문서로 취급하지 않는다. Full History와 미저장 임시 작업 원문은 세션별 저장 경계에 둔다.
