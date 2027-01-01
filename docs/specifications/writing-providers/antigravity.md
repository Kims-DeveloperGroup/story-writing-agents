# AGY ACP 연동 프로파일

## 범위와 기준

Story v3의 공급자 ID는 `antigravity`, 화면 제품 이름은 AGY다. v3 집필 Advice·Plot은 제품에 설치된 `agy acp`의 표준 입출력에서 ACP v1을 사용한다. [승인된 동등 지원 0.1.7](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8140806514)과 [공통 계약 인덱스](../INDEX.md)를 함께 읽는다. 비교 소스는 `71f606a4`다. [초기 저장 범위 검토](../../requirements/writing-agy-acp-review.md)는 0.1.6-ACP.1의 초기 범위이며 후속 Ask·전체/범위 검토·Plot 지원은 승인된 0.1.7과 현재 코드로 판정한다. [Google AGY ACP 안내](https://antigravity.google/docs/ide/extensions/acp/) · [ACP v1](https://agentclientprotocol.com/protocol/v1/session-setup)

## 공급자 요구사항

| ID | 요구사항 |
| --- | --- |
| AGY-01 | 외부 `agy`와 기존 Google 계정을 사용하는 Story의 AGY 전용 파일 자격을 사용한다. 로그인 필요 안내와 브라우저 연결, Story 일회용 코드 입력과 인증 결과, 제출 전 대기 요청의 재검증·재개를 구분한다. 운영 경로는 macOS Keychain 접근에 의존하지 않는다. |
| AGY-02 | 새 ACP 세션에서 현재 계정의 모델과 선택 모델에 속한 추론 수준을 대조한다. 부분 카탈로그는 미확인으로 표시하고, 명시적으로 현재 세션에서 이용 불가가 확인되면 설정을 바꿔 작가가 다시 요청할 수 있게 한다. |
| AGY-03 | 현재 ACP 세션·프롬프트의 도구 출력과 후속 정상 답변을 정확히 연결해 `acp_same_turn`을 기록한다. 이것은 해당 ACP 턴의 증거다. 별도의 모델 입력 기록이나 네이티브 스키마 수용을 관찰한 것으로 간주하지 않는다. |
| AGY-04 | 단계별 논리 스키마를 프롬프트에 전달하고, 같은 프롬프트의 최종 응답과 `end_turn`이 모인 뒤 Story에서 스키마·자료·권한을 검사한다. 잘못된 결과, 미확인 근거, 전송 취소와 길이 초과는 해당 작업의 성공으로 판정하지 않는다. |
| AGY-05 | 파일·권한·목록·진행 이벤트를 해당 요청에 귀속해 처리한다. 매 호출의 새 ACP 연결에는 Story가 허용한 작업 맥락만 전달한다. 이전 네이티브 세션과 자격은 공급자 간 인계 범위에서 제외한다. |

## 기술 명세

1. **설치와 인증.** `agy acp --login`은 공식 Google 인증을 연다. Story는 일회용 코드를 사용자에게 받아 네이티브 로그인에 전달하고 자격 파일의 성공을 확인한다. 그 뒤 같은 대기 요청의 연결·설정·리비전·자료 권한이 유효한 경우 원래 요청을 한 번 재개한다. 인증을 취소했거나 이미 제출했는지 불확실하면 그 경로로 자동 재개할 근거가 없다. 브라우저 승인만으로 코드 입력이 항상 생략되는 동작은 이 프로파일의 계약 범위에서 제외한다. [네이티브 인증 구현](../../../src/story_writing_agents/advisory_native_read/antigravity_auth.py) · [요청 인증 상태](../../../src/story_writing_agents/writing_request_auth.py)
2. **격리.** macOS의 별도 실행 경계, 임시 호출 디렉터리, 전용 상태·자격 파일과 제한된 도구를 사용한다. 자격을 승인된 로그인 또는 요청에만 임대하고 파일 상태를 검증한다. 로그인·모델 조회·실제 실행의 요청 범위를 분리하며, 임의 승인·외부 프로세스·자료 탐색과 다른 공급자 상태 접근은 실행 경계에서 허용하지 않는다. [ACP 실행 경계](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp_launch.py) · [전용 자격 파일 경계](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp_credentials.py)
3. **세션과 모델.** `initialize`, `session/new` 뒤 세션의 `configOptions`와 실제 선택 반환을 점검한다. Story가 확인한 AGY의 모델과 `thought_level`을 사용하고 필요한 경우 `session/set_config_option`으로 확정한다. 명시 요청한 모델 또는 추론 수준이 현재 세션에서 거절되면 프롬프트를 보내지 않는다. 총괄 경고도 같은 공통 포트를 사용하며 자료 읽기 권한은 비어 있다. [ACP 구성과 실행](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp.py) · [AGY 어댑터](../../../src/story_writing_agents/advisory_native_read/antigravity.py)
4. **읽기와 후속 답변.** 현재 호출의 허용 가상 경로, 범위, 버전과 도구 완료를 대조하고 반환 텍스트의 바이트와 승인 범위를 검증한다. 전문 요청의 필수 읽기와 실제 인용한 읽기는 답변 첫 조각에 앞서야 한다. 정확한 출력과 이후 `agent_message_chunk` 및 동일 `session/prompt`의 `stopReason=end_turn`을 연결한다. Plot 항목과 전체 평가는 각 권한에 맞는 가상 색인·페이지를 사용할 수 있다. 전체 평가의 `complete`는 같은 SHA-256의 현재 초안 전체가 처음부터 끝까지 빠짐없이 연결된 읽기 근거를 요구한다. 같은 턴에서 읽기 실패가 확인된 범위는 한 번 재시도하거나 더 작은 승인 페이지로 읽을 수 있다. 전체 범위 근거를 확보하지 못하면 `insufficient`를 사용한다. [동일 턴 확인](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp_witness.py) · [Plot 자료 및 평가](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp_plot.py) · [공식 프롬프트 턴](https://agentclientprotocol.com/protocol/v1/prompt-turn)
5. **스키마와 완료.** 단계별 Story 스키마는 `session/prompt` 텍스트에 포함된다. Story 관찰 값은 `schema_mode=host_validated`다. 정상 종료한 현재 프롬프트의 최종 단일 JSON을 엄격히 해석하고 원래 스키마와 대조한다. 최종 성공에는 인증된 응답과 근거에 이어 ACP 프로세스 종료 코드 0도 필요하다. Google headless print의 `--json-schema` 및 `structured_output`·`json_schema` 결과의 수용 증거는 별도 실행 경로다. ACP 프로파일에는 그 필드의 echo나 모델 입력 응답을 요구하거나 확인했다고 기록하지 않는다. [Story의 ACP 결과 검사](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp.py) · [Google headless 명세](https://antigravity.google/docs/cli/headless/#structured-output)
6. **제한·소유권.** 현재 Story의 ACP 프레임은 1 MiB, 총 수신은 8 MiB, 일반 이벤트 4,096개로 제한한다. 일반 이벤트와 별도로 항목 검토와 전체 평가에서 답변 조각을 32,768개까지 허용한다. 최종 응답 조립 한도는 Advice 32 KiB, 모든 Plot 단계 256 KiB다. 확대 예산을 사용한 항목 검토의 평가 범위는 승인된 항목에 한정된다. Plot ACP 연결은 호출마다 새로 열며, Story 논리 작업이나 명명 대화의 허용된 맥락은 이어질 수 있다. 세션 누적 사용량은 현재 프롬프트에 귀속이 확인되지 않으면 요청별 사용량으로 정규화하지 않는다. [로컬 예산](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp.py) · [응답·Plot 한도](../../../src/story_writing_agents/advisory_native_read/_antigravity_acp_plot.py) · [메타데이터 계약](../session-agent-history.md)

## 인수 근거 및 한계

- 과거 #1454에서 AGY CLI 1.6.4 및 `gemini-4-hydrogen / low`를 사용해 실제 Story의 Google 로그인 후 요청 재개, Pilot 5–8행, 전체 개요 완성·저장·재열기를 검증했다. Story의 근거는 당시 ACP 같은 턴이다. [동일 후보의 실제 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8175418923) · [검증 모델 승인](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8140806514)
- 자격 접근 검증은 승인 범위의 합성 파일과 모의 Keychain 경계에 적용된다. 실제 로그인 Keychain의 다른 비밀 항목을 대상으로 한 검증은 포함하지 않는다. 새 CLI·모델 조합은 정확한 선택과 같은 턴 근거의 독립 기준을 다시 적용한다. [경계 근거](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8175572026)
