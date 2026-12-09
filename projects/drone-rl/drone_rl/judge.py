"""누가 판단할지 고른다. 규칙도 Laya도 choose(obs, last) 모양이라 서로 바꿔 끼울 수 있다."""

import json
from pathlib import Path

from drone_rl.rule import rule

QUESTIONS = {
    "maneuver": {
        "type": "choice",
        "instructions": "A quadrotor is chasing a ground rover past beams and pillars. "
                        "Which maneuver should it take now?",
        "criteria": {
            "hold_course": "Keep flying toward the rover; the way ahead is open.",
            "gap_left": "Steer left around an obstacle that blocks the front.",
            "gap_right": "Steer right around an obstacle that blocks the front.",
            "climb": "Fly up over an obstacle that blocks the whole width.",
            "brake": "Slow down and stop; there is no way through.",
            "reacquire": "Search for the rover after losing sight of it.",
        },
    },
}
MANEUVERS = tuple(QUESTIONS["maneuver"]["criteria"])
DECIDERS = ("none", "rule", "rl", "laya", "laya-rule", "laya-rl", "laya-rl-sharp")
MODELS = Path(__file__).resolve().parent.parent / "models"  # 배운 Laya를 두는 폴더. 하나에 0.6 GB라 저장소에는 올리지 않는다


def scene(obs, last):
    """Laya에게 보여 줄 장면. 장면 요약에 직전 행동을 더하고, 숫자는 소수 둘째 자리까지만 적는다."""
    return json.loads(json.dumps({**obs, "last_maneuver": last}), parse_float=lambda v: round(float(v), 2))


def certain(mv):
    """확률이 없는 판단의 답. 고른 행동만 1이다."""
    return mv, {name: float(name == mv) for name in MANEUVERS}


def load_decider(name):
    """이름으로 판단을 고른다. choose(장면 요약, 직전 행동)은 (고른 행동, 행동별 확률)을 돌려준다."""
    if name not in DECIDERS:
        raise ValueError(f"판단은 {', '.join(DECIDERS)} 중 하나여야 한다: {name!r}")
    if name == "none":
        return lambda obs, last: certain("hold_course")
    if name == "rule":
        return lambda obs, last: certain(rule(obs)[0])
    if name == "rl":
        from drone_rl.rl import load_rl  # torch를 불러오니 연습생을 쓸 때만 불러온다
        return load_rl(MODELS / "ppo-final.pt")
    if name != "laya" and not (MODELS / name).is_dir():
        raise FileNotFoundError(f"배운 Laya 폴더가 없다: {MODELS / name}")

    import laya  # torch까지 불러와서 느리니 Laya를 쓸 때만 불러온다
    model = laya.load("convaiinnovations/laya", subfolder="multilingual") if name == "laya" else laya.load(str(MODELS / name))

    def choose(obs, last):
        answer = model.predict(scene(obs, last), QUESTIONS)["answers"]["maneuver"]
        return answer["choice"], answer["probabilities"]
    return choose
