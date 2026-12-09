# 현재 통합 구조와 실행 계약

## 처리 흐름

실제 개발 코드는 이 `integration-skeleton` 폴더에 있다. `week1`은 이전 주차 예제이며
현재 GUI의 실행기로 연결하지 않는다. 일반 모드와 파일 변경 없는 `--demo`를 구분한다.
현재 분류는 LLM 전용이다. 규칙/하이브리드 타입과 인자는 제거되었다.

| 단계 | 모듈 | 결과 |
|---|---|---|
| 탐색·신규 파일 안정화 | scanner, watch_monitor | ScannedFile / WatchNotice |
| 전송 내용 구성 | content, target_request | LLMRequest / MultiTargetRequest |
| 전송 동의·분류 | cli/gui 또는 auto_preview, classifier | 검증된 목적지 제안 |
| 경로 검증·이름 충돌 해결 | workflow, safety, planner | 미승인 Plan |
| 항목별 검토·승인 | cli/gui 또는 auto_review | 승인 항목이 지정된 Plan |
| 실행 환경·원본·기록 경로 사전 검사 | executor.validate_execution | 성공 또는 예외; 파일 변경 없음 |
| 실제 파일 작업·커밋 | executor, txf, journal | JournalEntry 목록과 작업 기록 |
| 완료 확인·되돌리기 | executor.resume_job / rollback_job | 중복 실행 차단 / 역방향 트랜잭션 |

GUI/CLI는 파일 이동 알고리즘을 갖지 않는다. LLM도 승인 여부나 실행 여부를 결정하지 않는다.
실제 정리 작업의 공개 진입점은 executor이며, 파일 작업과 기록 쓰기는 같은 TxF 안에서 처리한다.

## 분류와 실행 환경의 경계

`safety.validate_roots`와 `validate_plan`은 읽기 전용 경로/계획 검증이다.
루트 중첩, 잘못된 상대 경로, 링크·정션을 지나는 경로 등을 차단하며 pywin32를 요구하지 않는다.
`workflow.prepare_review`는 검증 → 이름 충돌 해결 → 재검증을 수행하고 승인을 초기화한다.
목적지 수정이나 계획 불러오기도 이 흐름을 거친다.

`safety.check_execution_support`는 Windows, pywin32, 로컬 NTFS의 TxF 지원 여부를 검사한다.
분류 결과를 얻은 뒤 실행 불가 사유를 별도로 표시하며, 미지원 환경에서도 계획은 검토할 수 있다.
실행 시에는 `executor.validate_execution`으로 기록 경로와 원본 스냅샷, 새 목적지 충돌까지 검사한다.
사전 검사는 실행 성공 보장이 아니다. executor는 트랜잭션 안에서 경로를 잠그고 다시 확인한다.
실제 이동은 같은 볼륨으로 제한한다. 심링크 권한 검사도 실행 전에 수행한다.

## 공통 데이터

- ScannedFile은 file_id, rel_path, name, ext, size_bytes, mtime, selected를 포함한다.
  로컬 선택 필드인 mtime_ns로 새 스캔의 실행 전 변경 여부를 확인한다. permissions에는 Windows 읽기 전용 속성을 보관한다.
  두 필드는 서버에 보내지 않는다. 이전 저장 계획은 기록된 mtime 정밀도로 검증한다.
- PlanItem: plan_id, file_id, action(symlink/move), target_rel_path, reason, approved.
- Plan: source_root, output_root, files, items. 한 Plan은 한 Source와 한 Target, 한 실행 방식이다.
- TargetSpec: target_id, name, output_dirs. target_id와 절대 경로의 매핑은 로컬에 보관한다.
- ExecutionResult: output_root, journal_path, job_id, status, entries, message.
  상태는 NOT_STARTED / COMMITTED / FAILED / ROLLED_BACK이다.
  이는 Target별 실행 시도의 UI 결과이며 파일별 JournalEntry 상태와 구분한다.

루트와 기록 위치는 절대 경로, 파일 목적지는 `/`로 구분한 상대 경로다.
LLM에는 선택된 파일 메타데이터와 Target 이름·하위 폴더만 전달한다.
자동 감시 경로에서는 본문을 읽거나 보내지 않는다. CLI의 본문 추출은 별도 동의가 필요하다.
분류 제안은 미승인 상태이며, 이름이 바뀌면 다시 승인해야 한다.

## 실행 단위와 승인

`execute_plan(plan, journal_path, move_confirmed=False)`은 승인한 항목만 처리한다.
move는 이번 호출의 최종 동의가 있어야 한다. 실패한 Plan의 변경은 TxF 롤백 대상이다.
`review_and_execute`는 `--plan`에서 사용하는 별도 흐름으로, 임시 심링크 미리보기를 만들고
전달된 제안 전체에 대한 승인을 받는다. 항목별 제외가 있는 GUI에 이 함수를 그대로 붙이지 않는다.

복수 Target은 표준 Plan 여러 개로 나누어 직렬 실행한다. **원자성은 Plan별이며 전체 묶음이 아니다.**
AutoReview는 모든 승인 대상과 기록 경로를 먼저 검사한 뒤 실행한다.
첫 Target 커밋 뒤 다음 Target이 실패하면 첫 커밋은 유지되고 나머지는 미실행으로 남는다.
성공·실패·미실행 및 각 기록 경로를 검토 창과 메인 GUI에 전달한다.
실패한 검토 창에서 전체 묶음을 재실행하지 않는다. 성공 기록을 선택해 해당 Target만 되돌릴 수 있다.
복구 실패 시 성공 기록을 지우지 않으며 외부 변경을 강제로 덮어쓰지 않는다.

## 실제 기록 형식과 재개

확장자는 호환을 위해 `.jsonl`을 유지하지만 실제 저장 내용은 **작업 하나를 담은 JSON 객체**다.
`version`, `job_id`, `source_root`, `output_root`, `entries`, `objects`, `folders`, `undone`을 저장한다.
PENDING 줄을 추가하다가 COMMITTED 줄을 추가하는 이전 설계와 다르다.
파일 변경과 작업 기록이 함께 커밋된다. 조회는 `journal.read_entries`만 사용하며,
원복 후에는 이 함수가 COMMITTED 항목과 ROLLED_BACK 항목을 함께 반환한다.

- 기존 완료 기록: 저장 계획과 항목·경로·실행 방식을 비교하고 중복 실행하지 않는다.
  `load_plan`이 승인을 해제했어도 기록된 항목의 일치 여부를 확인할 수 있다.
- 기록 없음: GUI/CLI가 계획을 다시 검토하고 항목별 승인을 받는다. 무승인 자동 재실행은 없다.
- 원복된 기록: 다시 재개하지 않는다. 새 계획을 검토한다.
- 기록이 손상되었거나 계획과 불일치: 오류를 표시하고 작업하지 않는다.

자동 실행 이력 목록은 현재 GUI 세션 동안 보관한다. 창을 닫아도 메인 GUI에서 선택할 수 있다.
프로그램을 완전히 종료한 뒤에는 저장된 작업 기록 파일을 열어 조회/되돌리기한다.

## 검증

단위 테스트의 Mock 성공은 실제 파일 실행 성공을 뜻하지 않는다.
`tests/test_txf.py`는 Windows 임시 폴더에서 커밋, 충돌 전체 취소, 프로세스 중단, 원복을 검사한다.
`tests/test_execution_connection.py`는 실행 환경 없는 분류, 전체 Target 사전 검사,
실제 복수 Target 중간 실패와 첫 커밋 원복, 저장 계획의 중복 실행 차단을 검사한다.
GUI 테스트는 실행 불가 표시 및 실패 시에도 결과/원복 경로가 유지되는지 검사한다.
심링크·정션 검사는 환경 권한에 따라 별도 실행 조건이 필요할 수 있다.

## 협업 범위

분류·충돌 해결은 classifier/planner, 경로·실행·기록·복구는 safety/executor/txf/journal,
화면 상태와 승인 연결은 gui/cli/auto_review/auto_preview에서 담당한다.
공유 계약을 변경할 때는 models, 호출자, 문서, 테스트를 함께 맞춘다.
순환 import나 GUI 안의 별도 파일 실행기를 추가하지 않는다.
