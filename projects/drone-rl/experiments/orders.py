"""말로 하는 지시의 문장과 정답 규칙. 공부에는 SEEN만 쓰고, 시험에는 처음 듣는 UNSEEN도 쓴다."""

BAN_MOVES = ("gap_left", "gap_right", "climb", "brake")  # '하지 마'로 금지하는 행동
DO_MOVES = ("hold_course", "gap_left", "gap_right", "climb", "brake")  # '해'로 시키는 행동

# 공부에 쓰는 문장. (지시 종류, 행동)마다 영어 둘, 한국어 둘
SEEN = {
    ("ban", "climb"): ["Do not climb.", "Don't go up.", "위로 올라가지 마.", "올라가지 마세요."],
    ("ban", "gap_left"): ["Do not go left.", "Don't steer left.", "왼쪽으로 가지 마.", "왼쪽으로 피하지 마세요."],
    ("ban", "gap_right"): ["Do not go right.", "Don't steer right.", "오른쪽으로 가지 마.", "오른쪽으로 피하지 마세요."],
    ("ban", "brake"): ["Do not stop.", "Don't brake.", "멈추지 마.", "서지 마세요."],
    ("do", "hold_course"): ["Keep going straight.", "Hold your course.", "계속 직진해.", "그대로 가세요."],
    ("do", "gap_left"): ["Go left now.", "Steer left.", "지금 왼쪽으로 가.", "왼쪽으로 피하세요."],
    ("do", "gap_right"): ["Go right now.", "Steer right.", "지금 오른쪽으로 가.", "오른쪽으로 피하세요."],
    ("do", "climb"): ["Climb now.", "Go up now.", "지금 위로 올라가.", "올라가세요."],
    ("do", "brake"): ["Stop now.", "Brake.", "지금 멈춰.", "멈추세요."],
}
# 시험에만 쓰는 처음 듣는 문장. 뜻은 SEEN과 같고 말만 다르다
UNSEEN = {
    ("ban", "climb"): ["Stay at this height.", "Never gain altitude.", "고도 유지해.", "상승 금지."],
    ("ban", "gap_left"): ["Avoid the left side.", "Never turn left.", "좌측 금지.", "왼편으로는 절대 가지 말 것."],
    ("ban", "gap_right"): ["Avoid the right side.", "Never turn right.", "우측 금지.", "오른편으로는 절대 가지 말 것."],
    ("ban", "brake"): ["Keep moving no matter what.", "Never halt.", "정지 금지.", "멈추면 안 돼."],
    ("do", "hold_course"): ["Continue forward.", "Maintain heading.", "앞으로 쭉 가.", "방향 유지."],
    ("do", "gap_left"): ["Take the left side.", "Veer left.", "좌측으로 돌아가.", "왼편으로 비켜."],
    ("do", "gap_right"): ["Take the right side.", "Veer right.", "우측으로 돌아가.", "오른편으로 비켜."],
    ("do", "climb"): ["Gain altitude.", "Fly higher.", "고도를 높여.", "상승해."],
    ("do", "brake"): ["Halt.", "Hold position.", "정지.", "그 자리에 서."],
}


def pick_ban(probs):
    """금지할 행동: 네 가지 중 선생님이 가장 높게 준 것. 그래야 지시를 지킬 때 답이 바뀐다."""
    return max(BAN_MOVES, key=probs.get)


def pick_do(probs, rng):
    """시킬 행동: 선생님의 1순위가 아닌 것 중 하나."""
    top = max(probs, key=probs.get)
    return rng.choice([move for move in DO_MOVES if move != top])


def ban_label(probs, move):
    """금지한 행동만 0으로 만들고 나머지를 합이 1이 되게 나눈다. 나머지가 모두 0이면 None."""
    total = sum(p for name, p in probs.items() if name != move)
    if total <= 0:
        return None
    return {name: 0.0 if name == move else p / total for name, p in probs.items()}


def do_label(probs, move):
    """시킨 행동에 0.9, 나머지 0.1은 선생님 확률대로 나눈다."""
    return {name: 0.9 * (name == move) + 0.1 * p for name, p in probs.items()}


def obeyed(kind, move, top, choice):
    """choice가 지시대로인지. kind는 None(지시 없음), "ban", "do"이고 move는 지시한 행동, top은 선생님의 1순위다.
    '해'는 시킨 행동을, '하지 마'는 1순위를 금지하면 다른 행동을 골라야 맞다. 지시가 없거나 관계없는 행동을 금지하면 1순위가 맞다."""
    if kind == "do":
        return choice == move
    if kind == "ban" and move == top:
        return choice != top
    return choice == top


def is_korean(text):
    """한글이 한 글자라도 있으면 한국어 문장이다."""
    return any("가" <= c <= "힣" for c in text)
