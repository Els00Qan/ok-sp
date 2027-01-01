"""Independent brute-force oracle for visible-card multi-play tests."""
from itertools import combinations

from tools import vine_ab_env


def _env_rules(rules_obj, rhythm_runs, unscored, last_play):
    return vine_ab_env.vine_env_rules.Rules(
        levels={k: tuple(v) for k, v in rules_obj.levels.items()},
        informants=tuple(rules_obj.informants),
        discards=rules_obj.discards,
        marks=dict(rules_obj.marks),
        rhythm_runs=rhythm_runs,
        upgrades=rules_obj.upgrades,
        last_play=last_play,
        unscored=unscored,
        moon_feather=rules_obj.moon_feather,
        cunning=rules_obj.cunning,
    )


def oracle_can_win(cards, rules, needed, plays):
    """Brute-force DFS over all non-empty subsets of size 1..5 of unused slots."""
    if needed <= 0:
        return True
    if plays <= 0 or not cards:
        return False
    n = len(cards)
    alliance = 'alliance' in rules.informants
    has_rhythm = 'rhythm' in rules.informants
    has_orphan = 'orphan' in rules.informants
    memo = {}

    def dfs(used_mask, left, r, u, gap):
        if gap <= 0:
            return True
        if left <= 0:
            return False
        key = (used_mask, left, r, u)
        if memo.get(key, 0) >= gap:
            return False
        unused = [i for i in range(n) if not (used_mask & (1 << i))]
        env_rules = _env_rules(rules, r, u, left == 1)
        for size in range(1, min(5, len(unused)) + 1):
            for picks in combinations(unused, size):
                mixed = vine_ab_env.vine_env_rules._cycle(cards, picks, env_rules)
                if mixed is not None:
                    name = mixed.name
                    score = mixed.score
                else:
                    selected = tuple(cards[i] for i in picks)
                    name = vine_ab_env.vine_env_rules.pattern(selected, alliance)
                    if name is None:
                        continue
                    score = env_rules.score(name, selected, picks)
                if score >= gap:
                    return True
                if left > 1:
                    r_next = r + int(has_rhythm and name in ('连环', '族中秘闻'))
                    u_next = u + (4 if (has_orphan and name == '散证' and size == 5) else 0)
                    mask = used_mask
                    for i in picks:
                        mask |= 1 << i
                    if dfs(mask, left - 1, r_next, u_next, gap - score):
                        return True
        if memo.get(key, 0) < gap:
            memo[key] = gap
        return False

    return dfs(0, plays, rules.rhythm_runs, rules.unscored, needed)
