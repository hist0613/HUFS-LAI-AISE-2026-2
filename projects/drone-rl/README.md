# drone-rl

팀 **추락도 樂이다**(최서연 · 이승호 · 양수찬)의 MuJoCo 드론 자율 비행 프로젝트입니다.

땅 위를 달리는 작은 차를 드론(Skydio X2)이 따라갑니다.
길에는 빔과 기둥이 있어서, 드론은 차를 놓치지 않으면서 부딪히지도 않게 날아야 합니다.
같은 코스에서 **판단 방식만 바꿔**(판단 없음 / 규칙 / Laya) 날려 보고, 완주 여부와 충돌 횟수, 걸린 시간을 비교합니다.

프로젝트 목표와 계획은 [PROPOSAL.md](PROPOSAL.md)에 있습니다.

## 코스

| 위치 (x) | 무엇이 있나 | 드론이 할 일 |
|---|---|---|
| 0 m | 드론 출발 (높이 1.6 m) | |
| 1.25 m | 차 출발. 1초에 1 m씩 달립니다 | 차를 따라가기 |
| 2 m | 가로 빔. 드론과 같은 높이(1.6 m)이고 코스 양쪽 끝까지 막혀 있습니다 | 위로 넘기 |
| 7 m, 9 m, 10.5 m | 기둥 3개 (왼쪽, 오른쪽, 왼쪽) | 옆으로 피하기 |
| 11.5 m | 결승 빔 | 넘으면 완주 |
| 12 m | 차가 멈추는 곳 | |

차는 빔 밑과 기둥 사이를 지그재그로 지나갑니다. 코스는 `drone_rl/sim.py`에 코드로 만들어져 있습니다.

## 어떻게 돌아가나

```mermaid
flowchart LR
    sim["sim.py<br/>코스와 드론"] --> sensors["sensors.py<br/>장면 요약"]
    sensors -->|"1초에 최대 3번"| decide["rule.py / judge.py<br/>행동 고르기"]
    decide -->|"행동 6개 중 하나"| pilot["pilot.py<br/>모터 4개 추력"]
    sensors -->|"매 스텝"| pilot
    pilot -->|"2 ms마다"| sim
```

1. **센서** (`sensors.py`): 거리 센서로 앞이 얼마나 트였는지, 어느 쪽이 막혔는지, 차가 보이는지를 숫자로 요약합니다.
2. **판단** (`rule.py`, `judge.py`): 장면 요약을 보고 행동 6개 중 하나를 고릅니다. 1초에 최대 3번만 합니다.
3. **조종** (`pilot.py`): 고른 행동을 X2 모터 4개의 추력으로 바꿉니다. 2 ms마다 합니다.
4. **실행** (`run.py`): 이 셋을 이어서 드론을 출발부터 끝까지 날리고 결과를 셉니다.

판단은 느리게, 조종은 빠르게 합니다. 판단과 판단 사이에는 가장 최근에 고른 행동을 계속 따릅니다.

### 행동 6개

| 행동 | 뜻 |
|---|---|
| `hold_course` | 차를 향해 직진 |
| `gap_left` | 왼쪽 틈으로 돌아가기 |
| `gap_right` | 오른쪽 틈으로 돌아가기 |
| `climb` | 위로 넘어가기 |
| `brake` | 멈추기 |
| `reacquire` | 놓친 차를 다시 찾기 |

### 판단 방식 3가지

| `--decide` | 행동을 고르는 방법 |
|---|---|
| `none` | 판단하지 않고 끝까지 `hold_course` |
| `rule` | 정해 둔 규칙. 앞길이 3 m보다 짧으면 더 트인 쪽으로 피하고, 좌우가 거의 다 막혔으면 위로 넘습니다(위도 막혔으면 멈춤). 차가 2초 이상 안 보이면 다시 찾습니다 |
| `laya` | Laya 기본 모델에게 장면 요약을 보여 주고 행동, 위험도, 차를 놓쳤는지를 묻습니다 |

## 설치

Python 3.12와 git이 필요합니다. `projects/drone-rl` 폴더에서 실행합니다.

```bash
python3.12 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### X2 드론 모델 받기

X2 모델 파일은 저장소에 넣지 않았습니다.
처음 실행할 때 `robot_descriptions`가 MuJoCo Menagerie 저장소를 `~/.cache/robot_descriptions`에 자동으로 받아 옵니다 (약 640 MB를 받고, 디스크는 약 2 GB를 씁니다).

- 출처: [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie)의 [`skydio_x2`](https://github.com/google-deepmind/mujoco_menagerie/tree/main/skydio_x2) (Skydio 제공, Apache-2.0)
- 이미 받아 둔 `x2.xml`이 있으면 아래처럼 경로를 지정해 다운로드 없이 쓸 수 있습니다. 단, `tests/test_pilot.py`는 항상 `robot_descriptions`로 받아 옵니다.

```bash
export DRONE_RL_X2_XML=/내/경로/mujoco_menagerie/skydio_x2/x2.xml
```

## 실행

```bash
python -m drone_rl.run --seed 0 --decide rule
python -m drone_rl.run --seed 0 --decide laya --video flight.mp4
```

| 옵션 | 뜻 | 기본값 |
|---|---|---|
| `--seed` | 코스 번호 | `0` |
| `--decide` | 판단 방식: `none` / `rule` / `laya` | `rule` |
| `--seconds` | 최대 비행 시간(초) | `30` |
| `--video` | 비행 영상(mp4)을 저장할 경로 | 저장 안 함 |

- 비행이 끝나면 완주 여부, 충돌 횟수, 걸린 시간, 가장 멀리 간 거리를 한 줄로 출력합니다. 드론이 결승 빔을 넘으면 완주입니다.
- 여러 시드로 반복해 날리면 [PROPOSAL.md](PROPOSAL.md)의 평가 기준(성공률, 충돌률, 도달 시간)을 잴 수 있습니다.
- `laya`는 처음 실행할 때 Hugging Face에서 Laya 기본 모델(`convaiinnovations/laya`의 `multilingual`)을 받아 옵니다.

## 테스트

```bash
python -m pytest
```

## 파일

| 파일 | 하는 일 | 만든 사람 |
|---|---|---|
| `drone_rl/sim.py` | 코스와 X2 드론, 충돌 세기 | 최서연 |
| `drone_rl/sensors.py` | 장면 요약 | 최서연 |
| `drone_rl/pilot.py` | 행동 → 모터 4개 추력 | 양수찬 |
| `drone_rl/rule.py` | 규칙 판단 | 이승호 |
| `drone_rl/judge.py` | Laya 판단 | 이승호 |
| `drone_rl/run.py` | 판단과 조종을 이어 드론을 날리고 결과 세기 | 이승호 |
| `tests/` | 파일별 테스트 | 각자 |

## 다음 단계

이번에는 판단 방식을 같은 조건에서 비교할 수 있는 환경까지 만들었습니다. 다음에는

1. 규칙 판단으로 날리면서 장면을 모으고, 그 장면으로 Laya를 학습시킵니다. 정답 행동 하나만 주는 라벨(하드 라벨)과 행동마다 점수를 나눠 주는 라벨(소프트 라벨)로 각각 학습해 비교합니다.
2. 그 결과를 보고 강화학습 방법을 정합니다.
