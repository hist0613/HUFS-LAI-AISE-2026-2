<div align="center">

# drone-rl

**Laya 판단과 강화학습으로 장애물을 피하며 차를 따라가는 MuJoCo 드론**

팀 추락도 樂이다 · [최서연](https://github.com/torilove11), [이승호](https://github.com/hufs24lsh), [양수찬](https://github.com/EricYang544)<br/>
한국외국어대학교 Language & AI 융합학부 · 인공지능소프트웨어공학 (2026-2)

[제안서](PROPOSAL.md) · [인터페이스 합의 (#37)](https://github.com/hist0613/HUFS-LAI-AISE-2026-2/issues/37) · [X2 모델](https://github.com/google-deepmind/mujoco_menagerie/tree/main/skydio_x2)

현재 단계: **4단계 평가 완료** ([로드맵](#로드맵) · [결과](#결과))

<img src="assets/course.png" width="100%" alt="시드 0 코스의 시작 상태"/>

<sub>시드 0 코스의 시작 상태. 드론(Skydio X2)은 빨간 차를 따라 기둥은 옆으로 피하고 노란 빔은 위로 넘어, 완주선을 지나야 합니다. 사진은 앞쪽 구간입니다.</sub>

</div>

## 개요

땅 위를 달리는 차를 쿼드콥터 Skydio X2가 따라갑니다. 길에는 드론과 같은 높이의 빔과 기둥이 있어서, 드론은 차를 시야에 두면서도 부딪히지 않아야 합니다.
**최종 목표**는 Laya와 강화학습으로 학습한 판단을 드론에 적용해, 장애물과 충돌하지 않고 끝까지 자율 비행하게 만드는 것입니다([제안서](PROPOSAL.md)).
코스·센서·조종을 똑같이 두고 **판단 방식만 바꿔**, 규칙과 강화학습 모델, 그리고 둘에게 각각 배운 Laya를 같은 코스에서 비교했습니다([결과](#결과)).

- **같은 조건 비교**: 같은 시드의 코스에서 판단 없음, 규칙, 강화학습 모델, 기본 Laya, 배운 Laya를 `--decide` 하나로 바꿉니다.
- **판단은 느리게, 조종은 빠르게**: 판단은 1초에 최대 3번, 조종은 2 ms마다 합니다.
- **실제 쿼드콥터 모델**: 모터 4개(각 0–13 N)의 추력만으로 나는 X2를 그대로 씁니다. 그래서 자세를 잡으면서 속도를 맞추는 조종기를 직접 만듭니다.

판단 모델은 제안서의 Jev(유료 API) 대신, 같은 방식으로 질문할 수 있는 무료 모델 Laya를 씁니다.

## 구조

<div align="center">

<img src="assets/pipeline.png" width="90%" alt="판단과 조종 구조"/>

<sub>판단(주황)은 1초에 최대 3번, 장면 요약은 1초에 30번 합니다. 그 사이 조종 루프(파랑)는 가장 최근 행동과 장면 요약, 그때그때의 드론 상태로 2 ms마다 모터 4개의 추력을 정합니다.</sub>

</div>

| 단계 | 파일 | 하는 일 | 주기 |
|---|---|---|---|
| 장면 요약 | `sensors.py` | 구역별 거리, 앞길, 위아래 여유, 차가 보이는지를 숫자로 요약 | 1초에 30번 |
| 판단 | `rule.py`, `judge.py` | 장면 요약을 보고 행동 6개 중 하나를 고름 | 1초에 최대 3번 |
| 조종 | `pilot.py` | 행동 → 목표 속도 → 자세를 잡으며 모터 4개 추력 결정 | 2 ms마다 |
| 실행 | `run.py` | 위 셋을 이어 출발부터 끝까지 날리고 결과를 셈 | |
| 문제집 | `collect.py` | 드론이 나는 동안 장면마다 선생님의 답을 적어, Laya가 배울 문제집을 만듦 | 1초에 한 장면쯤 |
| 공부 | `finetune.py` | 문제집으로 Laya를 가르쳐 `models/`에 저장 | |
| 영상 | `recording.py` | 비행 화면 옆에 장면 요약과 판단을 함께 그려 mp4로 저장 (`--video`) | 1초에 30장 |

## 코스

| x | 구성 | 드론이 할 일 |
|---|---|---|
| 0 m | 드론 출발 (높이 1.6 m). 시드에 따라 앞뒤 최대 0.3 m, 좌우 최대 0.5 m 달라짐 | |
| 1.25 m | 차 출발, 초속 1 m | 차 따라가기 |
| 2.2–11.3 m | 가로 빔 2개와 기둥 3개. 순서와 위치가 시드마다 다름 | 빔은 위로 넘고, 기둥은 옆으로 피하기 |
| 13.1–22.5 m | 기둥 3개, 회전 빔 1개, 이동 게이트 1개 | 회전 빔을 피하고 게이트의 틈 통과 |
| 25 m | 드론 완주선 | 선에 도달하면 완주 |
| 30 m | 차량 종점 | |

고정 빔은 모두 중심 높이 1.6 m, 지름 0.30 m, 길이 90 m입니다. 같은 시드는 항상 같은 코스입니다.
세로 기둥은 바닥부터 높이 4 m입니다. 차는 기존 11.5 m까지의 지그재그 경로를 유지한 뒤
30 m까지 y=0으로 직진하고 정지합니다. 후반부는 시드에 따라 세 가지 순서 중 하나를 고르고, 각 장애물의 x 위치를 최대 0.2 m씩 옮깁니다.
시드 0에는 기준 위치를 사용합니다. 회전 빔은 길이 3.0 m, 각속도 0.60 rad/s이며 시작 각도는 시드마다 달라집니다. 이동 게이트의 틈은 2.3 m이며, 차량이 통과한 뒤 약 8.1초 주기로 좌우로 움직입니다.

## 행동과 판단

| 행동 | 뜻 | 규칙(`rule`)이 고르는 때 |
|---|---|---|
| `hold_course` | 차 따라가기 (약 2 m 뒤에서 멈춤, 차가 안 보이면 직진) | 아래 어디에도 해당하지 않을 때 |
| `gap_left` | 왼쪽 틈으로 돌아가기 | 앞길 < 3 m, 막힌 구역 ≤ 3, 왼쪽 거리 ≥ 오른쪽 거리 |
| `gap_right` | 오른쪽 틈으로 돌아가기 | 앞길 < 3 m, 막힌 구역 ≤ 3, 왼쪽 거리 < 오른쪽 거리 |
| `climb` | 위로 넘어가기 | 앞길 < 3 m, 막힌 구역 ≥ 4, 위 여유 ≥ 3 m |
| `brake` | 멈추기 | 앞길 < 3 m, 막힌 구역 ≥ 4, 위 여유 < 3 m |
| `reacquire` | 놓친 차 다시 찾기 | 앞길 ≥ 3 m, 차가 2초 이상 안 보임 |

앞길은 가운데 세 구역에서 가장 가까운 장애물까지의 거리, 막힌 구역은 앞쪽 다섯 구역 중 3 m 안에 장애물이 있는 구역 수, 위 여유는 드론보다 0.8–2.2 m 높은 곳에서 가장 가까운 앞쪽 장애물까지의 거리입니다.

| `--decide` | 행동을 고르는 방법 |
|---|---|
| `none` | 판단 없이 끝까지 `hold_course` (기준선) |
| `rule` | 위 표의 규칙 (`rule.py`) |
| `rl` | 강화학습 모델(`models/ppo-final.pt`)이 장면 요약과 직전 행동을 보고 고름 (`rl.py`) |
| `laya` | Laya 기본 모델에 장면 요약과 직전 행동을 주고, 여섯 행동 중 무엇을 할지 물음 (`judge.py`) |
| `laya-rule`, `laya-rl` | 같은 질문을 규칙에게 배운 Laya, 강화학습 모델에게 배운 Laya에게 함 |
| `laya-rl-sharp` | `laya-rl`과 같지만, 강화학습 모델의 행동별 확률을 날카롭게(온도 0.1) 만든 답으로 배운 Laya에게 함 |

## 평가 지표

| 지표 | 정의 |
|---|---|
| `success` | 완주했고, 부딪히지 않았고, 길을 지켰는가 |
| `finished` | 드론이 x=25 m에 도달했는가 |
| `collisions` | 드론이 장애물이나 바닥에 새로 닿은 횟수 |
| `on_road` | 드론이 차가 지나간 길에서 옆으로 4 m 넘게 벗어난 적이 없는가 (장애물을 피하느라 비키는 것은 괜찮다) |
| `off_road_m` | 드론이 그 길에서 옆으로 가장 멀리 벗어난 거리 |
| `time_s` | 비행이 끝난 시각. 완주하면 그 시각, 아니면 `--seconds` |
| `max_x_m` | 드론이 가장 멀리 간 x 위치 |
| `clean_x_m` | 부딪히거나 길을 벗어나기 전까지 드론이 간 x 위치. 12 이상이면 기둥과 고정 빔만 있는 앞 절반을 무사히 지난 것 |

## 결과

시드 0–49의 코스 50개에서 판단마다 50번씩 날렸습니다. 코스, 센서, 조종은 같고 판단만 다릅니다.

| 판단 | 성공 | 완주 | 앞 절반 | 부딪힌 비행 |
|---|---:|---:|---:|---:|
| `laya` (안 배운 Laya) | 0 | 0 | 0 | 50 |
| `rule` (규칙) | 2 | 19 | 48 | 38 |
| `laya-rule` (규칙에게 배운 Laya) | 2 | 17 | 48 | 37 |
| `rl` (강화학습 모델) | 9 | 24 | 38 | 27 |
| `laya-rl` (강화학습 모델에게 배운 Laya) | 12 | 24 | 40 | 24 |
| `laya-rl-sharp` (날카롭게 만든 답으로 배운 Laya) | 14 | 29 | 41 | 23 |

성공과 완주는 `success`, `finished`인 비행, 앞 절반은 `clean_x_m`이 12 이상인 비행, 부딪힌 비행은 `collisions`가 1 이상인 비행의 수입니다([평가 지표](#평가-지표)).

50번으로는 작은 차이를 가리기 어려워서, 학습에도 모델 고르기에도 쓰지 않은 시드 2000–2199에서 200번씩 더 날렸습니다. 안 배운 Laya는 뺐습니다.

| 판단 | 성공 | 완주 | 앞 절반 | 부딪힌 비행 |
|---|---:|---:|---:|---:|
| `rule` | 18 | 63 | 192 | 148 |
| `laya-rule` | 19 | 53 | 192 | 149 |
| `rl` | 31 | 76 | 142 | 91 |
| `laya-rl` | 35 | 68 | 148 | 80 |
| `laya-rl-sharp` | 36 | 72 | 147 | 81 |

두 판단은 같은 시드에서 한쪽만 성공한 비행을 세어 비교했습니다. p는 실제로는 차이가 없을 때 이만큼 치우칠 확률입니다(부호 검정).

| 비교 (한쪽만 성공한 비행) | 시드 0–49 | 시드 2000–2199 |
|---|---|---|
| `laya-rule` 대 `rule` | 0 대 0 | 4 대 3 (p = 1.000) |
| `laya-rl` 대 `rl` | 4 대 1 (p = 0.375) | 16 대 12 (p = 0.572) |
| `laya-rl-sharp` 대 `rl` | 6 대 1 (p = 0.125) | 14 대 9 (p = 0.405) |
| `rl` 대 `rule` | 8 대 1 (p = 0.039) | 27 대 14 (p = 0.060) |
| `laya-rl` 대 `laya-rule` | 11 대 1 (p = 0.006) | 33 대 17 (p = 0.033) |
| `laya-rl-sharp` 대 `laya-rl` | 5 대 3 (p = 0.727) | 13 대 12 (p = 1.000) |

- **안 배운 Laya는 날지 못합니다.** 50번 모두 앞 절반에서 부딪혔습니다.
- **배운 Laya는 선생님만큼 납니다.** 위 표의 앞 세 줄은 모두 우연으로 볼 수 있는 차이입니다. 규칙에게 배운 Laya는 200번 중 138번을 성공, 충돌, 시간, 거리까지 규칙과 똑같이 날았습니다.
- **잘 나는 선생님에게 배운 Laya가 더 잘 납니다.** 강화학습 모델이 규칙보다 자주 성공했고, 그 모델에게 배운 Laya도 규칙에게 배운 Laya보다 자주 성공했습니다. 앞 절반은 잘 지나고(200번 중 192번) 뒤 절반에서 막히는 규칙의 모양도 규칙에게 배운 Laya가 그대로 닮았습니다.
- **확률을 날카롭게 만든 답으로 배워도 달라지지 않았습니다.**

다시 재려면 `models/`에 배운 Laya 셋이 있어야 합니다. 첫 명령은 M2 맥에서 1시간 반쯤 걸립니다.

```bash
python -m drone_rl.evaluate laya rule laya-rule rl laya-rl laya-rl-sharp --output results/seeds-0-49
python -m drone_rl.evaluate rule laya-rule rl laya-rl laya-rl-sharp --seed-start 2000 --episodes 200 --output results/seeds-2000-2199
```

결과 폴더의 `summary.md`에 판단마다 성공과 부딪힌 비행 수가, `episodes.jsonl`에 비행마다의 결과가 남습니다.

## 설치

Python 3.12와 git이 필요합니다. `projects/drone-rl`에서 실행합니다.

```bash
python3.12 -m venv .venv         # Windows: py -3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

X2 모델 파일은 저장소에 넣지 않았습니다. 처음 실행할 때 `robot_descriptions`가 MuJoCo Menagerie를 `~/.cache/robot_descriptions`에 받아 옵니다 (약 640 MB, 디스크 약 2 GB).
이미 받아 둔 `x2.xml`이 있으면 환경 변수 `DRONE_RL_X2_XML`에 그 경로를 지정해 다운로드 없이 쓸 수 있습니다 (`tests/test_pilot.py`는 제외).

## 빠른 시작

```bash
python -m drone_rl.run --decide rule                      # 규칙으로 비행
python -m drone_rl.run --decide laya --video flight.mp4   # Laya로 비행하고 영상 저장
python -m drone_rl.collect rule data/rule.jsonl           # 규칙이 답을 적은 문제집 만들기 (3,000장면)
python -m drone_rl.collect rl data/rl_sharp.jsonl --sharpen  # 연습생의 확률을 날카롭게 만든 문제집
python -m drone_rl.finetune data/rule.jsonl models/laya-rule  # 문제집으로 Laya 가르치기 (M2 맥에서 2시간쯤)
python -m pytest                                          # 테스트
```

| 옵션 | 뜻 | 기본값 |
|---|---|---|
| `--decide` | `none` / `rule` / `rl` / `laya` / `laya-rule` / `laya-rl` / `laya-rl-sharp` | `rule` |
| `--seed` | 시드. 바꾸면 드론 출발 위치와 장애물 배치가 달라짐 | `0` |
| `--seconds` | 최대 비행 시간(초) | `60` |
| `--video` | 비행 영상(mp4) 저장 경로 | 저장 안 함 |

비행이 끝나면 성공 여부, 완주 여부, 충돌 횟수, 길을 지켰는지(괄호 안은 길에서 가장 멀리 벗어난 거리), 걸린 시간, 가장 멀리 간 거리, 무사히 간 거리를 한 줄로 출력합니다.
`laya`는 처음 실행할 때 Hugging Face에서 Laya 기본 모델(`convaiinnovations/laya`, `multilingual`)을 받아 옵니다.
`laya-rule`, `laya-rl`, `laya-rl-sharp`는 `models/` 안의 같은 이름 폴더에 배운 모델이 있어야 합니다. 하나에 약 0.6 GB라 저장소에는 올리지 않습니다.

## 팀

| 이름 | 맡은 부분 |
|---|---|
| 최서연 | 시뮬레이터와 코스(`sim.py`), 센서와 장면 요약(`sensors.py`), 비행 영상 기록(`recording.py`), 강화학습 모델(`train_ppo.py`, `rl.py`) |
| 양수찬 | X2 비행 조종: 모터 배분, 자세 안정화, 고도 유지, 속도 추종, 행동 6개(`pilot.py`), 반복 비행 평가(`evaluate.py`) |
| 이승호 | 규칙 판단과 Laya 판단(`rule.py`, `judge.py`), 판단 루프와 통합, 채점(`run.py`), 문제집과 Laya 학습, 설치 가이드 |

## 로드맵

| 단계 | 내용 | 상태 |
|---|---|---|
| 1. 비교 환경 | 판단 방식만 바꿔 같은 조건에서 날리는 환경 | 완료 |
| 2. 강화학습 | 작은 모델이 점수만 받으며 PPO로 스스로 나는 법을 배움([PPO.md](PPO.md)) | 완료 |
| 3. Laya 학습 | 규칙과 강화학습 모델이 장면마다 적은 행동별 확률로 Laya를 가르치고, 두 선생님에게 배운 Laya를 비교 | 완료 |
| 4. 평가 | 반복 비행으로 성공, 완주, 충돌 비교([결과](#결과)) | 완료 |

Laya는 선생님이 고른 행동 하나가 아니라 행동마다의 확률(소프트 라벨)을 배웁니다. 규칙은 고른 행동에 확률 1을 주고, 강화학습 모델은 확률을 여러 행동에 고르게 나눠 줍니다(가장 높은 확률의 가운데값 0.23). 그래서 강화학습 모델의 확률을 날카롭게 만든 답(`laya-rl-sharp`)으로도 가르쳐 비교했습니다.

## 감사의 말

- **Skydio X2 모델**: [MuJoCo Menagerie](https://github.com/google-deepmind/mujoco_menagerie/tree/main/skydio_x2) (Skydio 제공, Apache-2.0)
- **jev-drone**: 코스 구성, 행동 6개, 장면 요약 방식(카메라 설정값 포함), 판단·조종을 나누는 구조, 비행 영상 화면 구성을 [jev-drone](https://github.com/RomanSlack/jev-drone)(MIT 라이선스)에서 참고했습니다. 코드는 가져오지 않고 새로 작성했습니다.
- **Laya**: [convaiinnovations/laya](https://huggingface.co/convaiinnovations/laya)
- **MuJoCo**: [google-deepmind/mujoco](https://github.com/google-deepmind/mujoco)
