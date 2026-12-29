# 세션 대화 및 에이전트 통신 이력 설계 v3

[최종 요구사항 명세 v3](../requirements/session-agent-history.md)의 요구사항과 결정 01–03을 구현 기준으로 한다. Source 기준 175dd5787913af7a904aa8f6912ddcbe9f9d6bca 및 [승인 설계 스냅샷](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1342#issuecomment-7831397666). [이전 설계](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1342#issuecomment-7829865894)의 물리 세대, 비공개 저장, passive observation, 구분된 조회 설계를 재사용한다. 이는 #1342와 #1343의 적용 대상 설계다.

## SPEC-1. 실제 활동·관련 상태와 영속 보존

FR-01·03·06·08, NFR-01, 명세 AC-01·07·09·10·12·13·16·17. 현재 후보의 WritingHistoryStore와 WritingSession을 사용하여 실제 실행이 시작된 활동만 durable record에 귀속시킨다. WritingAdvisoryHost의 실행/승인 시점에서 기존 claims와 활성 generation 검사를 먼저 수행하고 기록을 준비한다. 기존 idempotent response 재사용은 새 호출로 추가하지 않는다. 일반 질문, 검토, 명시적 대화, Lead 경고, Outline Help의 당시 writer task와 실제 결과를 연결한다. Lead 설명의 기록은 실제 warning 입력과 안전한 작업 유형만 포함하고 held Ask 질문과 참고 원문을 복사하지 않는다. 정확한 pending 명령을 소비한 기존 Cancel/Ignore 및 실제 후속 실행·차단·로컬 결과를 확인 가능한 disposition으로 연결한다. 대화와 새 호출의 안정적 관계 및 확인 가능한 Retry/re-review/continuation 연결을 반환한다.

신규 기록은 비공개 Git metadata의 현재 물리 세대에 귀속한다. 전체 용량이나 기간에 따른 자동 삭제를 하지 않고 짧은 기록 단위로 게시한다. 기존 의사 결정, 문서 저장과 Commit, 필수 대화 주장 및 복구 상태는 각각 기존 소유자가 유지한다.

## SPEC-2. 실제 실행 경계의 관찰

FR-02·03, NFR-02, 명세 AC-02·08·11·12·13·14. optional passive observer를 기존 native-read 경계 내부에 두고 Story의 제출 시도, 닫히지 않은 transport의 write 반환, provider의 유효 turn acceptance를 별개로 기록한다. 전송 시도 전 실패 → 미전송, 시도 후 확인 없음 → 전송 확인 불가, write 확인 이후 ack 없음 → 전송 관찰/접수 확인 불가, 유효 ack → 접수 확인. 기록 불완전으로 확정할 수 없는 상태는 따로 표시한다. 실제 Story-visible 지시, prompt/schema, 신규/이어진 thread 관계, 접근 설정, raw answer를 기록한다. 응답이 끝나기 전 관찰된 동일 thread/turn의 메시지 조각은 별도 partial 이벤트로 보존하며 응답 검증에는 완료된 메시지를 사용한다. 확인된 제공자 turn 종료 상태와 오류 종류는 작업 자체의 결과와 함께 보존한다.

Plot 전체 개요 평가와 항목 검토의 연속된 동일 메시지 응답 조각은 최대 1,024자 단위로 묶어 partial 이벤트에 기록한다. 메시지 식별자, 원문과 순서, 다른 기록 이벤트 및 종료 상태와의 경계를 유지하며 저장된 각 partial 이벤트의 ordinal은 독립 조회할 수 있다. 기존 History 기록과 일반 창작 대화 및 일반 자문 기록의 조각 단위는 그대로 유지한다.

기존 승인된 source capture에서 선택된 자료와 호스트 읽기 metadata를 구별한다. 실제 virtual executor가 반환한 source output 및 관찰된 model tool result, 확인 가능한 delivery witness를 별개 사실로 기록하며, 이미 한 읽기를 다시 수행하거나 원문 미전송 자료를 추가로 수집하지 않는다. delivery 관찰은 기존 evidence 검증·receipt 발급과 provider 응답 schema, role instructions, 읽기 범위 및 권한에 영향을 주지 않는다. 실제 관찰값만 추적하고 설정 및 인증/환경 등록 토큰을 제외한다. Raw provider 응답과 검증된 user-visible guidance를 구별한다.

## SPEC-3. 공통 읽기 API와 기존 대화

FR-04~06, NFR-03, 명세 AC-04·05·08·17. WritingSession의 list_history, read_history 계약을 확장해 page/cursor와 group/agent/activity 조건, stable ID, raw details와 관련 기록을 제공한다. 기존 완료·대기/미전송·실패/중단 기록은 기존 권한 저장소를 변경하지 않고 읽기 projection으로 제시한다. 확정하지 못한 시간·통신·실행 상태는 미상으로 표시한다. 현재와 기존 저장소에 동일한 요청이 있으면 실제 대응 관계가 있는 기록을 결합한다. provider 없이 읽을 수 있다.

## SPEC-4. 통합 이력 장애를 해당 작업에 알림

FR-03 및 명세 AC-03·15·16. 신규 이력의 예약/이벤트/결과 게시 실패를 기존 필수 대화 저장 실패 및 provider·작업 오류로부터 구별한다. 통합 이력 failure 때문에 기존에 허용된 작업을 막지 않는다. per-operation/command/group의 typed warning을 요청 중 또는 해당 결과/오류까지 소비할 수 있게 한다. 일반·Conversation/Lead outcome 및 Outline operation state/exception에 관계 있는 경고를 전달하고 후속 정상 작업에 이전 경고를 붙이지 않는다. worker 취소 후 confirmed quiescence와 warning delivery를 보장하는 경계는 두 host adapter의 책임과 상호작용한다. 후속 화면의 사용자 표시를 #1343이 소유하되 API에서 확인된 경고를 실제 작업 상태와 연결한다. 작업 결과는 기존 권한 계약에 따라 처리되며, 이력 완료 상태는 통신 발생 유무나 provider 성공 여부와 별개다.

## SPEC-5. 부분 및 전체 조회 실패

FR-05, NFR-01·03 및 명세 AC-18. 공통 Git/session/generation 저장 경계를 확인한 뒤 독립적인 record/header/section 귀속·ordinal을 확인한다. 특정 기록의 변조·훼손·읽기 실패는 확인 가능한 항목과 안전한 식별자/원인 범위를 반환하고 다른 독립적으로 검증된 기록을 계속 조회한다. 공통 경계 자체가 불확실하면 전체 실패로 처리하고 원문이 노출되지 않게 한다. 기존 Conversation의 읽기 projection은 파일별 실패 구분을 제공하되 기존 continuation/claim 및 저장 검증 동작을 유지한다. 새 store는 아직 릴리스되지 않은 구현 후보이므로 기록 형식을 필요한 만큼 수정한다. 기존 v3 Conversation 자료 수명은 그대로 유지한다.

## UI 설계 참조

[UI 승인 계획 v3](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1343#issuecomment-7831382342)는 [v3-r15 승인본](https://www.figma.com/design/wO0JlcIZSAq8nYSAITRPJ4?node-id=364-30848)을 기반으로 [History 작업 페이지의 승격 전 checkpoint](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1056-33554&version-id=2434238230448818148)를 준비했다. [추가 상태 38개](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1343#issuecomment-7831714339)는 부분 조회, 전송 및 접수 상태, 자료 전달 증거, Lead 결정, legacy 대기 상태와 작업 결과별 경고의 기준이다. 최종 구현과 독립 QA를 반영한 [공식 v3-r16 승인 checkpoint](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=364-30848&version-id=2434260689919682060)는 [발행 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1343#issuecomment-7835671417)에 연결되어 있다.

양 편집기는 기존 More Advice options에서 History를 열고 현재 세션의 대화·에이전트·활동별 조건과 cursor를 사용한다. 목록은 기록이 비어 있는 상태, 조건과 일치하는 기록 없음, 일부 기록을 읽지 못한 상태 및 전체 조회 실패를 구별한다. Transcript는 저장된 제출 내용과 표시 응답을 읽고, Exchanges는 개별 이벤트의 실제 ordinal로 긴 원문을 열며, related call과 Lead 결정 상태를 탐색한다. 두 renderer는 공통 표시 projection의 상태 이름을 사용하며 실제 기록의 원문을 실행하거나 현재 파일로 대체하지 않는다. Back/Esc로 관련 화면과 기존 편집 문맥에 복귀한다.

Advice·Conversation·Lead 및 Outline의 실행 결과와 오류 화면에는 해당 operation의 기록 경고만 별도로 표시한다. 새 실제 요청을 시작할 때 이전 경고를 정리하고, 취소가 발생하면 worker 종료와 해당 경고 소비를 확인한다. 필터·탐색과 응답 열기는 offline read API를 사용한다. 사용자가 기존 승인 또는 작성 진행을 우회하지 않도록 More의 기존 진입 경계를 유지한다.

현재 승인 비교 기준은 [WebKit 탐색 및 상세](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1056-33555)와 [기록·자료 상태](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1068-33863), [Terminal 탐색 및 상세](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1056-33556)와 [기록·자료 상태](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1068-33864)이다. 실제 구현의 [독립 design QA](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1343#issuecomment-7834345910) 및 [등록 WebKit 시각 검증](https://github.com/Kims-DeveloperGroup/story-writing-agents/actions/runs/50251568452)이 통과했다.

## SPEC-6. 실행 설정과 요청 시간 관찰

[FR-09와 AC-19](../requirements/session-agent-history.md) 및 [#1363 승인 기준](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1363#issuecomment-7882068302). 기존 이력 기록과 상세 조회가 호출의 요청 설정, 관찰된 제공자 구성, 상관관계가 확인된 설정 변경, 제한 시간과 경과 시간의 출처를 소유한다. 요청 설정을 실제 실행 관찰값으로 단정하지 않는다. 제공자 이벤트가 보고한 구성과 모델 변경은 호출과 연결된 사실로 유지하며 확인할 수 없는 값은 구별한다. 기존 기록의 누락 필드를 읽을 수 있고 현재 설정으로 바꾸지 않는다. 기존 상세 정보 영역에서 두 편집기가 같은 실행 정보를 표시한다.

## SPEC-7. JSON 및 응답 메시지 조회

[History 조회 수정 #1377 재오픈 기준](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1377#issuecomment-7906358900)에 따라 FR-02·05·07, NFR-01~03과 SPEC-2·3·5의 표시를 구체화한다. Exchanges는 JSON 객체·배열 형태의 입력과 수신 응답 및 schema를 공통 읽기용 JSON 문서로 표시한다. 전송용 구조화 필드(`text`, `user_request`, `schema`, 도구의 `arguments`/`input`/`output`)의 직렬화된 객체·배열도 읽기 표현에서 펼쳐 중첩 구조를 조회한다. 일반 문자열과 작성 본문, 숫자 표현, 유효하지 않은 문자열을 보존하고, 정확한 저장 원문은 별도의 단일 원문 상세에서 열 수 있다. 표현 변환은 조회 경계에서만 수행한다. WebKit은 기존 테마의 색상과 코드 글꼴로 JSON key, 문자열, 숫자, boolean 및 null을 구분하고 긴 줄을 줄바꿈한다. 구문 강조는 텍스트 내용과 복사 결과, 미완성 토큰을 바꾸지 않는다. 큰 문서의 추가 렌더 노드 수는 제한한다.

동일 기록에서 item ID와 이벤트 ordinal로 확인된 응답 조각을 묶는다. 완료 메시지가 관찰되면 해당 전체 메시지를 표시하고, 완료 메시지가 없으면 기록된 조각을 ordinal 순으로 연결하여 Partial response로 표시한다. JSON prefix는 실제 받은 부분만 들여쓰기하며 닫히지 않은 문자열·배열·객체를 임의로 완성하지 않는다. 원문 상세는 완료 응답 또는 연결된 전체 부분 응답을 한 문서로 연다. 확인된 그룹의 스트리밍 조각별 항목은 사용자 화면에 표시하지 않으며 저장된 원문, 개별 event ordinal 및 기존 읽기 API에서의 접근을 보존한다. 상관관계가 불확실한 이벤트와 읽기 오류는 기존 조회 범위에서 독립적으로 접근할 수 있다. 두 편집기는 기존 목록·상세·복귀 동작을 사용한다. 기존 저장 형식과 응답 검증, Transcript 및 자료 전달 증거의 권한 경계를 보존한다.

History 활동 목록은 실제 요청 제목을 먼저 표시한다. Exchanges 행은 저장된 요청·응답 내용의 짧은 제목, 관찰된 실행 단계와 상태, 도구 이름·자료 경로를 실제로 확인할 수 있는 경우 제목으로 사용한다. 유형과 ordinal, 목록 순서 및 선택 대상은 별도로 보존된다. 제목 추출은 기록된 데이터만 이용하며 제목을 80 Unicode 문자 이내로 표시하고, 일반 문자열·불완전 JSON·결손 값은 확인 가능한 내용으로 대체한다.

기본 Exchanges는 실제 관찰된 모델 입출력 행만 시간순으로 표시한다. 새로 전송한 역할 지시(`inherited: false`), 제출 관찰 프롬프트 및 제공자 도구 결과는 Input, 완성·확인된 부분 모델 메시지 및 제공자 도구 호출은 Output으로 표시한다. 재사용된 문맥 지시, 전송 시도·접수, 설정과 실행 결과, 오류, 호스트 읽기·도구 반환·전달 확인 및 상관관계 불확실 조각은 Transcript의 별도 Execution details에서 정확한 original ordinal과 상세를 확인한다. References and evidence 접근도 Transcript에서 유지한다. 공통 projection의 전체 이벤트 목록과 기존 ordinal API, 전달 확인 및 기록 상태 계약을 보존한다. 모델 입출력이 없는 경우와 읽기 불완전은 구별하며 실제 제공자의 미확인 수신이나 성공 상태를 추정하지 않는다.

## SPEC-8. 완료 응답 실행 정보

[승인 요구사항](../requirements/agent-response-metadata.md)의 응답 하단은 실행 정보를 권한이나 본문의 일부로 사용하지 않는다. History가 이미 관측하는 해당 호출의 모델·추론 수준과 로컬 경과 시간을 공통 표시값으로 투영한다. 선택적 기록 장애는 현재 호출에서 확인한 값과 완료된 응답을 분리해 처리한다. 기존 대화의 값은 대화·요청·에이전트·활동이 일치하는 완료 기록에 한정하며, Plot 대화는 연결된 History 기록 ID로 읽는다. 정확히 연결되지 않는 항목은 `미확인`으로 표시한다.

WebKit과 Terminal은 완료 본문과 카드 내 조작 뒤에 얇은 구분선을 두고, 오른쪽 한 줄에 `(입력) 124,560 -> (출력) 8,217`과 `모델/추론수준  시간`을 차례로 표시한다. 좁은 폭에서는 실행 정보 아래에 사용량을 배치하며 각 라벨과 값이 함께 읽힌다. 사용량은 기존 실행 정보보다 낮은 강조를 사용한다. 추론 수준은 `high`처럼 확인한 원값을 그대로 표시한다. 별도 푸터가 없는 History Transcript에서는 완료 본문 아래에 사용량만 표시한다. [승인된 WebKit·Terminal 비교](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=1600-48049)

WebKit 항목 검토는 확정된 결과와 같은 호출의 실행 정보만 저장한다. 복원할 때 결과 카드의 세부 내용 아래에 공통 푸터를 표시한다.

### 응답 토큰 사용량

공급자 전송 구현이 응답에 귀속되는 입력·출력 카운터만 공통 실행 관찰 경계로 전달한다. 관찰은 선택적이며 두 카운터를 각각 검증한다. 동일한 제출과 공급자의 요청 경계를 검증할 수 있을 때만 완료 응답 메타데이터에 포함한다. 값이 없는 경우 본문 수용과 저장은 기존 규칙을 따른다. 기존 History와 비공개 체크포인트를 읽을 때 필드가 없는 기록을 허용한다.

Codex CLI의 공식 `turn.completed.usage`는 턴 단위다. Codex App Server의 `rawResponse/completed`는 상위 공급자 완료 단위여서, 같은 스레드와 턴에 속하고 공개 응답에 기여한 호출이 확인되는 경우에만 값을 사용한다. `thread/tokenUsage/updated`의 누적 카운터나 직전 공급자 완료 값은 현재 답변 전체의 사용량으로 전달하지 않는다. [공식 exec 이벤트](https://github.com/openai/codex/blob/main/codex-rs/exec/src/exec_events.rs), [Codex App Server 0.179.0의 응답 관측](https://github.com/openai/codex/blob/def35dcf1e9d26e96d542cbe87d9db15d088cb6b/codex-rs/app-server-protocol/src/protocol/v2/thread.rs#L2358-L2369).

AGY headless JSON의 `usage`는 세션 누적값이다. 재개하지 않은 호출이 복구 없이 정상 완료되고 `num_turns`가 정확히 정수 1이면 그 값은 해당 요청에 귀속된다. 이어진 호출이나 턴 수를 확인할 수 없는 결과는 요청별 사용량으로 정규화하지 않는다. 현재 v3의 AGY ACP `usage_update`는 세션 단위다. 해당 프롬프트에 귀속된 공식 카운터를 확인할 수 없는 ACP 경로는 값을 제공하지 않는다. [AGY headless JSON](https://antigravity.google/docs/cli/headless/), [AGY ACP /usage](https://antigravity.google/docs/cli/commands/usage/).

응답별 카운터는 수용된 응답의 메타데이터로만 보존한다. 개요 이력에는 표시 본문이 수용된 공급자 답변을 포함하는지 기록한다. 로컬 안내가 답변에 이어지는 경우에는 같은 응답의 메타데이터를 복원하고, 표시 본문이 로컬 안내로만 구성된 경우에는 푸터를 표시하지 않는다. 모델이 생성하는 본문과 그 JSON 스키마, 통신 원문, 작업 공간의 공개 사이드카는 기존 계약을 따른다.
