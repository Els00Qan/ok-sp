"""Regular rounds used for optional shop estimates and offline comparisons."""

# Normal rounds only. Roles 2–6 use the last three rooms as their I–III.
_STANDARD = (150, 225, 300, 1000, 1500, 2000, 3000, 4500, 6000, 7000, 10500, 14000)
_LATE = (150, 225, 300, 1100, 1650, 2200, 3500, 5250, 7000, 8000, 12000, 16000)
ROOM_TARGETS = {
    1: (120, *_STANDARD[1:6]), 2: _STANDARD[:8], 3: _STANDARD[:10],
    4: _STANDARD, 5: _LATE, 6: _LATE, 7: _LATE + (20000, 30000),
    8: (150, 225, 300, 1500, 2250, 3000, 4000, 6000, 8000, 10000, 15000,
        20000, 25000, 37500),
}


def next_targets(hero, difficulty, current, total, target):
    """Use the room table only if every check against the current HUD passes."""
    if type(difficulty) is not int or difficulty < 0 or type(hero) is not int or not 1 <= hero <= 6:
        return ()
    # Difficulty is the zero-based index on this character's menu.
    room = difficulty + (1 if hero == 1 else 6)
    goals = ROOM_TARGETS.get(room, ())
    if not 1 <= current < total == len(goals) or goals[current - 1] != target:
        return ()
    return goals[current:current + 6]
