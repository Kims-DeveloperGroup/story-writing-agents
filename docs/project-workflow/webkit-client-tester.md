# WebKit 클라이언트 테스터 요구사항 1.2

기존 #1397의 격리된 Terra/high 클라이언트 테스트를 같은 macOS 로그인 세션에서 다른 작업과 병행할 수 있도록 개정한다. 기준 명세 [1.1.2](https://github.com/Kims-DeveloperGroup/story-writing-agents/blob/6bc701fa71a11a473770b8eceffebf5c1ce24a89/docs/project-workflow/webkit-client-tester.md).

- SPEC-1. 기존 명시적 요청/실제 DOM 검증 필요 조건에 따라 Terra/high를 제한 호출한다. Quartz 및 OS 전체 포인터·키 입력 자동화는 제거한다. OS 네이티브 입력이 필요한 기준은 해당 환경의 자동 검증 범위 밖으로 밝혀 기록한다.
- SPEC-2. 요구사항 시나리오의 시작 상태, 실제 DOM 조작, 기대 결과, 스크린샷 촬영 시점을 인수 기준에 연결한다. 기존 SC-01의 네이티브 입력 사례는 은퇴하고 역사적 증거를 유지한다.
- SPEC-3. 기존 worktree별 후보 Python, 합성 원고 및 설정 격리, 외부 증빙 보관과 정리 정책을 유지한다.
- SPEC-4. 임시 호스트 복사본만 비활성 방식으로 실제 WKWebView를 렌더링한다. 호스트가 사용자 앱의 key window/foreground를 가져가지 않고 화면에 테스트 창이나 네이티브 파일 선택창을 띄우지 않으며, DOM 핸들러와 실제 Python 브리지의 동작·스냅샷을 유지한다. 네이티브 피커는 DOM 테스트 범위 밖임을 명시적으로 보고한다. 제품용 host, 실제 사용자의 설정 및 입력을 변경하지 않는다.
- SPEC-5. 기존 검증·통합 이후 로컬 main과 운영 Story 설치 갱신 절차를 유지한다.

## 변경 사용자 시나리오

SC-01은 1.1.2의 실제 입력 사례로 은퇴했다. 승인 및 관측은 기존 [#1397의 증빙](https://github.com/Kims-DeveloperGroup/story-writing-agents/pull/1398#issuecomment-7935766938)에 보존한다.

SC-02 (SPEC-3, SPEC-5). 후보 worktree를 구성한 뒤 실행 파일, Python 및 설치 소스가 해당 후보를 가리키는지 확인한다. 완료·정리 후 보존한 PNG, 로컬 main과 운영 설치의 출처를 다시 확인한다.

SC-03 (SPEC-1~4, 기본 DOM 시범). Ready 상태의 합성 세션을 연다. Documents 메뉴에서 저장된 일반 원고 pilot.md를 선택한다. 개요가 비어 있는 합성 fixture에서는 Open manuscript 경고와 Cancel/Ignore once가 표시되는 것을 확인한 후 Ignore once를 선택한다. 실제 편집기에 해당 문서명과 원문 Pilot이 표시되는지 확인하고 WKWebView의 결과 PNG를 촬영한다. 파일의 동일한 바이트를 독립 확인한다.

SC-04 (SPEC-1~4). 다른 앱이 macOS 전면에서 활성 상태일 때 격리된 DOM 호스트를 실행한다. Ready 세션에서 Documents > Pilot, 정상 경고 확인 후 Ignore once를 선택해 저장된 Pilot 원고와 실제 WKWebView PNG를 확보한다. 시작 전부터 호스트 종료까지 다른 앱의 내용은 열람하지 않고 활성 프로세스 변경을 관측한다. DOM 조작 중에도 테스트 호스트의 활성화/키 창 또는 화면 점유가 없어야 하며 다른 앱이 계속 전면에 남거나 사용자가 전환한 앱으로 정상 이동할 수 있다. 별도로 native picker 경로는 명확한 미지원 결과로 관측하며 OS 선택창을 열지 않는다. 실제 키/포인터 입력은 실행하지 않는다.
