# Codex App Server 연동 프로파일

## 범위와 기준

Story v3의 공급자 ID는 `codex`다. 이 프로파일은 v3 집필 Advice·Plot의 Codex App Server 경로를 설명한다. [승인된 동등 지원 0.1.7](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8140806514)과 [공통 계약 인덱스](../INDEX.md)를 함께 읽는다. 비교 소스는 `71f606a4`다. [OpenAI App Server 명세](https://learn.chatgpt.com/docs/app-server)와 Story가 추가로 관찰·검증하는 항목을 구분한다.

## 공급자 요구사항

| ID | 요구사항 |
| --- | --- |
| CODEX-01 | Story가 확인한 외부 `codex` 바이너리와 기존 Codex 로그인 경로를 사용한다. AGY 인증과 실행 상태에 접근하지 않는다. 제공자가 알려준 모델 및 해당 모델의 추론 수준으로 역할별 확정 선택을 검증한다. |
| CODEX-02 | 임시 App Server 스레드와 승인된 가상 읽기 도구로 역할별 질문, 전체·범위 검토 및 Plot을 실행한다. 총괄 경고는 원문과 도구 권한 없이 설명한다. |
| CODEX-03 | 현재 네이티브 명령의 반환과 모델 입력에 포함된 해당 결과의 정확한 바이트를 독립적으로 연결한 경우 `model_delivery`로 판정한다. 공급자 응답의 자기 진술만으로 범위 전달을 판정하지 않는다. |
| CODEX-04 | 해당 턴의 논리 제약을 `turn/start.outputSchema`로 실제 제출한다. 동일 스레드·턴의 수용, 정상 완료와 실제 최종 응답을 확인한 뒤 Story가 원본 계약과 현재 자료 근거를 다시 검증한다. |
| CODEX-05 | 호환되는 Codex 연결에서는 현재 요청의 새 근거와 스레드의 기존 맥락을 구분한다. 설정·공급자 또는 요청 범위가 호환되지 않거나 종료가 불확실하면 새 연결을 사용하고 Story가 허용한 맥락만 싣는다. |
| CODEX-06 | 로그인 필요, 실행 불가, 응답·근거·프로세스 실패, 제한 시간과 취소는 요청 상태로 보고한다. 진행 및 사용량은 관찰하고 해당 호출에 귀속할 수 있는 값만 쓴다. |

## 기술 명세

1. **설치와 모델 선택.** 워크스페이스 바깥의 검증된 실행 파일을 사용한다. Codex 모델 목록과 수준을 Story의 공급자 설정에 연결한다. 기존 로그인 여부와 저장된 확정 모델은 별도이며, 요청 시 선택한 모델·effort 및 확인된 실행 신호를 구분한다. [바이너리 탐색](../../../src/story_writing_agents/writing_codex_path.py) · [모델 목록](../../../src/story_writing_agents/provider_catalog.py) · [인증 경로](../../../src/story_writing_agents/writing_desktop_auth.py)
2. **연결.** `codex app-server`의 JSON-RPC 연결에서 초기화, 설정 확인 및 가상 읽기 환경 등록 뒤 `thread/start`를 수행한다. Story는 `ephemeral`, 읽기 전용 설정과 `approvalPolicy=never`를 사용한다. 현재 요청에서 인증된 루프백 가상 실행기는 승인된 가상 자료 읽기를 처리하며 로컬 파일 검색·셸·파일 쓰기 권한을 제공하지 않는다. [App Server 어댑터](../../../src/story_writing_agents/advisory_native_read/_codex_app_server.py) · [가상 실행기](../../../src/story_writing_agents/advisory_native_read/_codex_executor.py)
3. **자료 증거.** 현재 호출의 정확한 읽기 ID 및 범위를 도구 반환과 모델 입력 관찰에 결합한다. 모델 입력 관찰은 Code Mode의 잘린 결과나 다른 명령 결과를 완전한 전달로 인정하지 않는다. 현재 Story가 사용하는 원시 이벤트 연결은 구현의 호환성 확인 대상이다. 공식 App Server 문서의 안정적 범용 관측 계약으로 해석하지 않는다. 자료를 읽을 수 없는 호출은 해당 원문을 근거로 채택하지 않는다. [Story의 원시 근거 검증](../../../src/story_writing_agents/advisory_native_read/_codex_witness.py)
4. **제출과 종료.** `turn/start`의 `outputSchema`에 단계별 스키마를 전달한다. 공식 API에서 턴 시작과 완료는 별도다. Story는 수락된 스레드/턴에서 후속 아이템과 정상 완료를 확인하고, 실제 완성된 JSON을 엄격히 디코딩하고 원본 스키마로 검사한다. 일회 실행은 정상 프로세스 종료까지 확인하고, 유지 연결은 프로세스를 유지한 상태에서 각 턴의 완료를 검증한다. 작업 의미, 선택권·자료·버전과의 관계는 Advice/Plot에서 확인한다. 총괄 경고, 전문 질문/검토, Plot 단계는 각 목적에 맞는 응답 형태를 유지한다. [공식 턴 명세](https://learn.chatgpt.com/docs/app-server#turns) · [Story 구현](../../../src/story_writing_agents/advisory_native_read/_codex_app_server.py) · [Advice 검증](../../../src/story_writing_agents/writing_advice.py)
5. **재사용과 중단.** Advice는 공급자·자료·버전·실행 파일·모델·수준·지시와 이력 커서까지 호환할 때만 살아 있는 연결을 재사용한다. Plot의 유지 연결은 현재 작업과 실행 프로필에 결합하며 현재 가상 자료를 다시 구성할 수 있다. 공급자 왕복 전환은 새 `thread/start`를 실행한다. 앱 오류와 불확실한 종료는 기존 연결을 재사용할 근거가 되지 않는다. [Advice 연결](../../../src/story_writing_agents/writing_advisory_continuation.py) · [Plot 연결](../../../src/story_writing_agents/writing_outline/transport.py)
6. **제한과 관찰.** 현 구현에서 App Server 메시지는 1 MiB, 수신 총 스트림은 8 MiB, 일반 이벤트는 4,096개로 제한한다. 검토 수신에는 답변 조각 32,768개의 별도 예산이 있다. 이 수치는 Story 로컬 전송 경계다. 자료 한도 및 모델 서비스 한도와 별도로 확인한다. 확인된 모델·추론·진행·턴별 사용량은 제품이 관측한 의미로만 정규화한다. [전송 상한과 관찰 코드](../../../src/story_writing_agents/advisory_native_read/_codex_app_server.py)

## 인수 근거 및 한계

- 과거 #1454 동일 후보 실테스트에서 `gpt-6.1-sol / low`의 전체 개요 완성·저장·재열기 및 Pilot 5–8행의 `model_delivery`를 확인했다. 같은 Story 작업에서 AGY 사용 뒤 돌아온 Codex는 새 스레드를 만들었다. 이 관찰은 해당 모델, 후보와 테스트 조건의 근거다. [실행 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8175418923) · [전환 기록](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1455#issuecomment-8175310069)
- 새 Codex 모델을 승인할 때 현재 CLI·계정에서 정확한 선택, 출력 스키마 수용, 실제 근거, 새 연결·유지 연결·실패의 구분을 재확인한다. 네이티브 완료, 검토 응답 성공, 작가의 저장·커밋은 독립 판정이다. [통합 인수 기준](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1454#issuecomment-8175807333)
