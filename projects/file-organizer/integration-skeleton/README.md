# 자동 파일 정리: 최소 통합 스켈레톤

기준 문서는 `../MILESTONE.md`의 **5절 주차별 표**입니다.
1~3주차 전체(M0~M5, 선택 M4.3 포함)와 4주차 GUI(M6.1)만 다룹니다.
기존 코드와 독립적인 새 폴더이며 기존 모듈을 가져오지 않습니다.

## 시작하기

Python 3.11 이상, 이 폴더를 작업 디렉터리로 사용합니다.

```powershell
python main.py
python main.py --gui
python -m unittest discover -s tests -v
```

`main.py`는 안내를 출력합니다. `--gui`는 폴더 선택, 빈 표/트리, 버튼을 표시합니다.
GUI 처리 버튼은 미구현 안내를 띄웁니다. 실제 탐색·분류·API 호출·파일 변경은 하지 않습니다.
`python main.py --cli SOURCE OUTPUT`은 미구현 안내와 종료 코드 1을 반환합니다.

## Windows에서 저장된 Plan 실행·원복

관리자 권한의 Windows Python 3.11 이상과 TxF를 지원하는 로컬 NTFS 볼륨을 사용합니다.
원본 폴더, 출력 폴더의 부모, 작업 기록의 부모가 있어야 합니다. 실제 이동은 동일 볼륨에서 실행합니다.
아직 스캔·분류 UI가 연결되지 않아 이 경로의 입력은 [models.py](models.py)의 Plan 형식 JSON입니다.

```powershell
python -m pip install -r requirements.txt
python main.py --plan plan.json --journal job.jsonl
python main.py --undo job.jsonl
```

첫 명령행 실행은 출력 폴더 옆에 `<출력 이름>.japa-<작업 ID>` 미리보기를 만듭니다.
탐색기에서 확인한 뒤 콘솔에서 `y`를 입력하면 제안 목록 전체를 새로 승인합니다.
저장된 승인 값은 실행 동의로 사용하지 않습니다. 거절하면 미리보기만 정리합니다.
미리보기를 보는 도중 프로세스를 강제 종료한 경우 해당 임시 폴더가 남을 수 있습니다.

작업마다 새 기록 경로를 지정하세요. 최종 파일 작업과 원복에 필요한 기록은 한 번에 커밋됩니다.
원복은 커밋 직후의 파일 식별 정보·크기·수정 시각, 링크 대상, 원래 경로의 점유 여부를 확인합니다.
충돌 시 이번 원복 전체를 취소합니다. 다른 파일이 들어간 폴더는 보존합니다.
미리보기부터 원복까지의 Windows 통합 테스트는 `python -m unittest discover -s tests -v`로 실행합니다.

## Mock 데이터로 실행하기

```powershell
python main.py --gui --demo
python main.py --demo
```

GUI: 샘플 파일 행 더블클릭으로 선택 → 계획 미리보기 → 오른쪽 행 더블클릭으로 승인
→ 승인 항목 실행 → 실행 이력/되돌리기. 선택을 바꾸면 이전 계획과 승인을 폐기합니다.
CLI: 안내에 따라 file_id를 공백으로 구분해 입력합니다. 빈 입력은 선택/승인하지 않습니다.
`demo.py`의 고정 데이터만 사용하며, 일반 모드의 NotImplementedError는 그대로 유지합니다.
데모의 경로는 표시용이고 실제 파일 조회/변경/API 호출은 없습니다. 이력은 이번 창의 마지막
실행 결과만 메모리에 보관합니다. 검증/분류는 가짜이므로 안전 기능의 구현을 뜻하지 않습니다.

마일스톤의 pytest 환경을 사용하려면:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest -q
```

동일한 테스트를 표준 라이브러리 unittest로도 실행할 수 있습니다.
tkinter는 Windows 일반 Python 설치에 포함됩니다. Linux에서 GUI를 실행하려면
배포판의 Tk 패키지와 디스플레이가 필요합니다. PDF/DOCX/API 패키지는 해당 TODO를
구현할 때 필요한 것만 선정합니다.

## 먼저 읽을 문서

- [ARCHITECTURE.md](ARCHITECTURE.md): 범위, 파일 책임, 데이터/함수 규약, 호출 순서, 분담, TODO, AI 작업 규칙.
- [models.py](models.py): 모든 모듈이 공유하는 JSON 데이터 타입.
- [workflow.py](workflow.py): 실제로 작성된 최소 연결 코드.

스켈레톤 계약 테스트는 import/타입/Mock 기반 연결을 확인합니다. C의 Windows 동작은 tests/test_txf.py가 실제 임시 NTFS 파일로 검증합니다.
