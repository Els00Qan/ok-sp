"""Exact visible-card multi-play deterministic solver for 智能精算 v2."""
from dataclasses import dataclass, replace

from vine_precision_finish import bonus_plays
from vine_rules import (
    SCORING_EFFECTS,
    SUIT_BONUS,
    Choice,
    _choices,
    display_key,
)

SUPPORTED_SOLVER_EFFECTS = SCORING_EFFECTS | {'orphan', 'discard_child'}
_ORDER_SENSITIVE_CORONATION = frozenset({'even_mult', 'debut', *SUIT_BONUS.values()})


@dataclass(frozen=True)
class SolveResult:
    first: Choice | None
    length: int
    total: int
    steps: tuple
    exhausted: bool = False

    def __bool__(self):
        return self.first is not None


def is_certain(cards, rules) -> bool:
    """True when all active effects and card ordering are deterministically modelled."""
    inf_set = set(rules.informants)
    if inf_set - SUPPORTED_SOLVER_EFFECTS:
        return False
    if (
        'coronation' in inf_set
        and inf_set.intersection(_ORDER_SENSITIVE_CORONATION)
        and list(cards) != sorted(cards, key=display_key)
    ):
        return False
    return True


def _moves_for_state(cards, state_rules, has_rhythm: bool, has_orphan: bool):
    """Build sorted (move, mask, r_delta, u_delta) entries, deduplicated by effect."""
    moves = _choices(cards, state_rules)
    moves.extend(bonus_plays(cards, state_rules))
    moves.sort(key=lambda m: (-m.score, len(m.picks), m.picks))

    entries = []
    seen_keys = set()
    for move in moves:
        mask = 0
        for i in move.picks:
            mask |= 1 << i
        r_delta = 1 if (has_rhythm and move.name in ('连环', '族中秘闻')) else 0
        u_delta = 4 if (has_orphan and move.name == '散证' and len(move.picks) == 5) else 0
        dedup_key = (mask, r_delta, u_delta)
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        entries.append((move, mask, r_delta, u_delta))
    return entries


def solve_visible(cards, rules, needed, plays, *, budget=300_000, progress=None):
    """Find a minimum-length winning line using only currently visible physical slots.

    Never counts a physical slot twice and never uses unknown future draws.
    Returns:
        SolveResult(first=Choice, ...) on a verified winning path;
        SolveResult(first=None, ..., exhausted=True) if the search budget ran out;
        None if proved impossible within `plays` moves.
    """
    if plays <= 0:
        return None
    if needed <= 0:
        moves = _choices(cards, rules)
        first = moves[0]
        return SolveResult(first=first, length=1, total=first.score, steps=(first,), exhausted=False)

    inf_set = set(rules.informants)
    has_rhythm = 'rhythm' in inf_set
    has_orphan = 'orphan' in inf_set
    has_last_stand = 'last_stand' in inf_set

    base_r = rules.rhythm_runs
    base_u = rules.unscored

    # Optimistic upper bound on any single move's score across all reachable states.
    ub_rules = replace(
        rules,
        rhythm_runs=base_r + (plays if has_rhythm else 0),
        unscored=base_u + (4 * plays if has_orphan else 0),
        last_play=has_last_stand,
    )
    ub_moves = _moves_for_state(cards, ub_rules, has_rhythm, has_orphan)
    if not ub_moves:
        return None
    ub_step = ub_moves[0][0].score
    if ub_step * plays < needed:
        return None

    state_cache = {}

    def get_moves(d, r, u):
        last_play = (plays - d) == 1
        key = (r, u, last_play)
        cached = state_cache.get(key)
        if cached is None:
            st_rules = replace(rules, rhythm_runs=r, unscored=u, last_play=last_play)
            cached = _moves_for_state(cards, st_rules, has_rhythm, has_orphan)
            state_cache[key] = cached
        return cached

    checks = 0
    budget_hit = False

    for length in range(1, plays + 1):
        memo = {}

        def dfs(d, used_mask, r, u, gap):
            nonlocal checks, budget_hit
            rem = length - d
            if gap <= 0:
                return ()
            if rem == 0 or rem * ub_step < gap:
                return None

            memo_key = (used_mask, d, r, u)
            if memo.get(memo_key, 0) >= gap:
                return None

            entries = get_moves(d, r, u)
            if rem == 1:
                for move, mask, _, _ in entries:
                    checks += 1
                    if progress and (checks & 4095) == 0:
                        progress(checks, budget)
                    if move.score < gap:
                        break
                    if not (mask & used_mask):
                        return (move,)
                    if checks >= budget:
                        budget_hit = True
                        return None
                if checks >= budget:
                    budget_hit = True
                    return None
                if memo.get(memo_key, 0) < gap:
                    memo[memo_key] = gap
                return None

            min_first = gap - (rem - 1) * ub_step
            for move, mask, r_delta, u_delta in entries:
                checks += 1
                if progress and (checks & 4095) == 0:
                    progress(checks, budget)
                if move.score < min_first:
                    break
                if mask & used_mask:
                    if checks >= budget:
                        budget_hit = True
                        return None
                    continue
                if move.score >= gap:
                    return (move,)
                tail = dfs(
                    d + 1,
                    used_mask | mask,
                    r + r_delta,
                    u + u_delta,
                    gap - move.score,
                )
                if tail is not None:
                    return (move,) + tail
                if budget_hit or checks >= budget:
                    budget_hit = True
                    return None

            if memo.get(memo_key, 0) < gap:
                memo[memo_key] = gap
            return None

        path = dfs(0, 0, base_r, base_u, needed)
        if path is not None:
            total = sum(step.score for step in path)
            return SolveResult(
                first=path[0],
                length=len(path),
                total=total,
                steps=path,
                exhausted=False,
            )
        if budget_hit:
            return SolveResult(first=None, length=0, total=0, steps=(), exhausted=True)

    return None
