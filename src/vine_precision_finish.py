"""Look for a two-play finish using only visible physical slots."""
from dataclasses import replace
from itertools import combinations

from vine_rules import SCORING_EFFECTS, _choices, _cycle


def bonus_plays(cards, rules):
    """Extra cards can score only with specific, known informants."""
    effects = set(rules.informants)
    if (not effects.intersection({'orphan', 'discard_child'})
            or effects - SCORING_EFFECTS - {'orphan', 'discard_child'}):
        return
    # The live counter for 孤行之冠 confirms four extra cards only after
    # a five-card 散证. Never assume a partial trigger has been recorded.
    start = 5 if 'orphan' in effects else 2
    for size in range(start, min(5, len(cards)) + 1):
        for slots in combinations(range(len(cards)), size):
            move = _cycle(cards, slots, rules)
            if move and ('orphan' not in effects or move.name == '散证'):
                yield move


def _moves(cards, rules):
    moves = _choices(cards, rules)
    moves.extend(bonus_plays(cards, rules))
    moves.sort(key=lambda m: (-m.score, len(m.picks), m.picks))
    return [(move, sum(1 << i for i in move.picks)) for move in moves]


def finish_two(cards, rules, needed, *, progress=None):
    """Return only the first play. New cards and actual marks are read again."""
    base = replace(rules, last_play=False)
    moves = _moves(cards, base)
    total = len(moves)
    top = moves[0][0]
    if top.score >= needed:
        if progress:
            progress(total, total)
        return replace(top, reason=f'直接达标 {top.score} ≥ {needed}')

    # Rescore only once per distinct growth outcome. Slot indices stay in
    # their original positions so a mark on one copy never transfers to another.
    tails = {}
    for i, (first, mask) in enumerate(moves, 1):
        if progress and i % max(1, total // 32) == 0:
            progress(i, total)
        rhythm = int('rhythm' in base.informants and first.name in ('连环', '族中秘闻'))
        grow = 'orphan' in base.informants and first.name == '散证' and len(first.picks) == 5
        key = rhythm, grow
        if key not in tails:
            after = replace(base, last_play=True, rhythm_runs=base.rhythm_runs + rhythm,
                            unscored=base.unscored + 4 * grow)
            tails[key] = _moves(cards, after)
        for second, other in tails[key]:
            score = first.score + second.score
            if score < needed:
                break
            if mask & other:
                continue
            if progress and i != total:
                progress(total, total)
            slots = '、'.join(str(slot + 1) for slot in second.picks)
            notes = [f'两手预计 {first.score} + {second.score} = {score} 分',
                     f'保留原第 {slots} 张打{second.name}']
            if 'last_stand' in base.informants:
                notes.append('最后一战 ×3')
            if rhythm:
                notes.append(f'节律累计 {base.rhythm_runs + rhythm} 次')
            if grow:
                notes.append(f'孤行累计 {base.unscored + 4} 张')
            if base.marks:
                notes.append('按当前印记估算')
            return replace(first, reason=' · '.join(notes))
    if progress and total % max(1, total // 32):
        progress(total, total)
    return None
