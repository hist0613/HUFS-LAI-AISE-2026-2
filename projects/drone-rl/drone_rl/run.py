"""드론을 코스 출발부터 끝까지 날리고 완주, 충돌, 길을 지켰는지, 걸린 시간을 잰다."""

import argparse
from contextlib import nullcontext

import numpy as np

from drone_rl.judge import judge
from drone_rl.pilot import Pilot
from drone_rl.recording import record, save_mp4
from drone_rl.rule import rule
from drone_rl.sensors import observe
from drone_rl.sim import COURSE_FINISH_X, Sim

DECISIONS_PER_S = 3  # 판단은 1초에 최대 3번만 부르고, 조종은 시뮬레이션 한 스텝마다 한다
SENSORS_PER_S = 30  # 센서는 카메라처럼 1초에 30번 읽는다. 스텝마다(1초에 500번) 읽으면 비행이 3배 느리다
ROAD_HALF_M = 4.0  # 차가 지나간 길에서 옆으로 이보다 멀어지면 길을 벗어난 것이다. 피하느라 비킨 비행은 3.1 m까지였다


def run_episode(seed, decide, seconds, video=None):
    """decide("none", "rule", "laya")로 드론을 날리고 결과를 돌려준다."""
    if decide not in ("none", "rule", "laya"):
        raise ValueError(f"decide는 none, rule, laya 중 하나여야 한다: {decide!r}")
    sim = Sim(seed, randomize_obstacles=True)  # 시드마다 장애물 순서와 위치도 달라진다
    pilot = Pilot(sim.model)
    if decide == "laya":
        import laya  # torch까지 불러와서 느리니 Laya를 쓸 때만 불러온다
        model = laya.load("convaiinnovations/laya", subfolder="multilingual")
    max_x = clean_x = float(sim.drone_state["pos"][0])  # 가장 멀리 간 곳, 부딪히거나 길을 벗어나기 전까지 간 곳
    mv = "hold_course"  # 판단 없음이면 끝까지 이 행동으로 난다
    answer = {}  # 가장 최근 판단 결과. 영상에 함께 보여 준다
    next_sense_s = next_decide_s = 0.0
    road_x, road_y = [], []  # 판단할 때마다 적은 차의 위치. 이 점들을 이은 것이 길이다
    off_road_m = 0.0  # 길에서 옆으로 가장 멀리 벗어난 거리

    with (  # 중간에 오류가 나도 영상 파일과 녹화 도구를 알아서 정리한다
        (save_mp4(video) if video else nullcontext()) as writer,
        (record(sim, hud=True) if video else nullcontext()) as capture,
    ):
        while sim.t < seconds and max_x < COURSE_FINISH_X:
            if sim.t >= next_sense_s:
                obs = observe(sim)
                next_sense_s += 1 / SENSORS_PER_S
            if sim.t >= next_decide_s:
                if decide == "rule":
                    mv, risk, lost = rule(obs)
                    answer = {"maneuver": mv, "risk": risk, "target_truly_lost": lost}
                elif decide == "laya":
                    answer = judge(obs, model)
                    mv = answer["maneuver"]
                next_decide_s += 1 / DECISIONS_PER_S
                car = sim.data.body("target").xpos
                road_x.append(car[0])
                road_y.append(car[1])
            if video:
                frame = capture(decision=answer, applied=mv, observation=obs, source=decide)
                if frame is not None:  # 화면은 1초에 30장만 나오고, 그 사이에는 None이 온다
                    writer.append_data(frame)
            sim.step(pilot.act(mv, obs, sim.drone_state))
            x, y = sim.drone_state["pos"][:2]
            max_x = max(max_x, float(x))
            off_road_m = max(off_road_m, float(abs(y - np.interp(x, road_x, road_y))))  # 드론 옆을 지나는 길과의 거리
            if sim.collisions == 0 and off_road_m <= ROAD_HALF_M:
                clean_x = max_x
    finished = max_x >= COURSE_FINISH_X
    on_road = off_road_m <= ROAD_HALF_M
    return {"success": finished and on_road and sim.collisions == 0,
            "finished": finished, "collisions": sim.collisions,
            "on_road": on_road, "off_road_m": round(off_road_m, 2),
            "time_s": round(sim.t, 2), "max_x_m": round(max_x, 2), "clean_x_m": round(clean_x, 2)}


def main():
    parser = argparse.ArgumentParser(description="드론을 코스 출발부터 끝까지 날린다.")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--decide", choices=["none", "rule", "laya"], default="rule")
    parser.add_argument("--seconds", type=float, default=60.0, help="최대 비행 시간(초)")
    parser.add_argument("--video", help="비행 영상(mp4)을 저장할 경로")
    args = parser.parse_args()
    result = run_episode(args.seed, args.decide, args.seconds, args.video)
    print(f"성공: {'예' if result['success'] else '아니오'}, 완주: {'예' if result['finished'] else '아니오'}, "
          f"충돌: {result['collisions']}번, 길: {'지킴' if result['on_road'] else '벗어남'} ({result['off_road_m']} m), "
          f"시간: {result['time_s']}초, 가장 멀리 간 거리: {result['max_x_m']} m, 무사히 간 거리: {result['clean_x_m']} m")


if __name__ == "__main__":
    main()
