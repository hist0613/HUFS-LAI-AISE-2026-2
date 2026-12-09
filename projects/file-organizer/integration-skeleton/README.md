# JAPA 파일 정리

Python 3.11 이상. 이 폴더에서 실행한다.

```powershell
python -m pip install -r requirements.txt
python main.py --gui
```

`git pull`은 패키지를 설치하지 않는다. 의존성이 바뀌었으면 설치 명령을 다시 실행한다.
분류·계획 검토와 실제 파일 실행은 분리된다. 실행에는 Windows, pywin32,
TxF를 지원하는 로컬 NTFS가 필요하다. 심링크는 별도 Windows 권한이 필요할 수 있다.

## LLM 서버

팀 서버의 접속 조건은 [상위 README](../README.md)를 따른다. 현재 문서상 교내망에서 접속 가능하다.
수동 GUI에서는 **파일 탐색 → 파일 선택 → 계획 미리보기**를 누르면 전송 확인 창이 열린다.
이 창과 자동 감시 검토 창에서 서버와 모델을 변경할 수 있다. 기본값은 다음과 같다.

| 항목 | 값 |
|---|---|
| endpoint | `https://oss-japa.hufs.jae.one/v1/chat/completions` |
| 모델 | `placeholder` |

`JAPA_LLM_ENDPOINT`, `JAPA_LLM_MODEL` 환경 변수로 기본값을 지정할 수 있다.
선택적으로 `JAPA_LLM_TIMEOUT`(초, 기본 30), `JAPA_LLM_API_KEY`를 지원한다.
전송 확인 창에서 보낼 파일 메타데이터와 Target 하위 폴더를 확인한다.
수동 GUI는 **위 내용을 이 서버에 전송하고 분류**를 눌렀을 때 요청한다.
직접 입력한 주소와 모델은 같은 수동 GUI 세션의 다음 요청에도 표시된다.
자동 감시에서는 Target 후보 이름과 폴더 구조도 보내며 파일 본문은 제외한다.

## 수동 정리에서 원본 파일 이동

**탐색 조건**에서 수정일 범위, 확장자, 깊이와 제외 폴더를 지정하고 **파일 탐색**을 누른다.
파일 행을 더블클릭하거나 전체 선택 버튼으로 분류 대상을 고른다. 정리 후 목록에는 원본 경로와
분류 이유가 함께 표시된다. 목적지를 직접 수정하거나 현재 계획을 JSON 파일로 저장할 수 있다.
계획 미리보기에서 목적지를 확인하고 **정리 후**의 **원본 파일 이동**을 선택한다. 기본 실행 방식은 **심링크 만들기**다.
실행 방식을 바꾸면 승인이 초기화된다. 실제로 옮길 파일만 다시 승인하고 **승인 항목 실행**에서 최종 확인한다.
실제 이동은 Source와 Target이 같은 로컬 NTFS 볼륨에 있을 때 가능하며, 실행 이력에서 해당 작업을 되돌릴 수 있다.

## 수동으로 여러 폴더 정리

manual의 **여러 폴더 정리 (Source / Target)**에서 Source와 Target을 각각 추가하거나 삭제한다.
기존 수동 입력값을 시작 목록으로 사용하며 default 설정과 감시는 변경하지 않는다.
메인 화면에서 지정한 탐색 조건으로 모든 Source를 탐색하고, 파일 또는 Source 행을 더블클릭하거나
전체 선택으로 정리할 파일을 고른다. **선택 파일 검토**는 선택된 Source를 위에서부터 하나씩 연다.
각 검토 창에서 전송에 동의하면 LLM이 여러 Target 중 목적지를 제안한다. 항목 승인 후 실행하며,
검토 창을 닫고 **선택 파일 검토**를 다시 누르면 남은 Source를 검토한다.
실행 결과는 메인 화면 이력에도 남으며 성공한 Target별로 되돌릴 수 있다.

## 자동 감시와 실행

1. default 폴더 설정에서 Source/Target을 저장하고 폴더 감시하기를 켠다.
2. Source에 새 파일이 들어오면 안정화를 기다린 뒤 검토 창을 연다.
3. 서버·모델·실행 방식을 선택하고 전송 내용을 확인하여 분류한다.
4. 목적지를 확인하고 실행할 파일만 승인한다. 실행 환경이 부족하면 사유가 표시되고 실행은 차단된다.
5. 승인 항목 실행에서 최종 확인 후, 승인한 Target이 있는 드라이브마다 Source 밖의 실행 기록 폴더를 한 번 선택한다.
   move는 Source도 해당 Target과 같은 드라이브여야 한다.
6. Target별 성공·실패·미실행 및 기록 경로를 확인한다. 성공 작업을 선택해 되돌릴 수 있다.
   검토 창을 닫아도 메인 GUI의 이력 목록에 결과가 남는다.

여러 Target은 각각 별도의 트랜잭션이다. 뒤 Target이 실패해도 앞 Target의 성공은 유지된다.
외부에서 바뀐 파일을 강제로 원복하지 않는다. 원복 실패 사유와 기록을 확인한다.
프로그램 재시작 후에는 실행 이력에서 저장된 `.jsonl` 기록을 직접 열 수 있다.

## 저장 계획과 기록

```powershell
python main.py --cli SOURCE OUTPUT
python main.py --plan plan.json --journal job.jsonl
python main.py --undo job.jsonl
```

`--plan`은 별도 임시 심링크 폴더를 만들고 제안 전체를 확인받는 경로다.
GUI의 항목별 승인 실행은 `execute_plan`을 직접 호출한다.
기록 확장자는 `.jsonl`이지만 내부는 작업 전체와 복구 정보를 담은 JSON 객체다.
직접 줄별로 해석하지 말고 공통 `journal.read_entries`를 사용한다.

저장 계획 재검토 / 완료 확인은 기존 커밋이 있으면 중복 실행하지 않고 조회한다.
기록이 없으면 미승인 계획을 다시 열어 검토·승인을 받고 실행 결과를 지정한 기록 경로에 쓴다.
새 수동 계획은 Target에, Target이 아직 없으면 가장 가까운 기존 상위 폴더에 기본 기록을 저장한다.
재검토 중 목적지나 실행 방식을 변경한 경우 **계획 저장**으로 최종 계획을 보관한다.
완료 확인에서 실행 기록과 대조할 때 이 파일을 사용한다.
이미 되돌린 기록은 재실행하지 않는다.

## 개발 검증

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python main.py --gui --demo
```

`--demo`는 가상 데이터로 동작하며 실제 파일/API 작업을 하지 않는다.
Windows 실파일 검증은 `tests/test_txf.py`, 분류·복수 Target·복구 연결 검증은
`tests/test_execution_connection.py`를 참고한다. 상세 계약은 [ARCHITECTURE.md](ARCHITECTURE.md)에 있다.
