"""Conservatively cycle low-value, non-scoring cards on non-winning plays."""
from collections import Counter
from dataclasses import replace

import vine_rules as vr


def _protected(cards, rules, core):
    effects = set(rules.informants)
    alliance = 'alliance' in effects
    ranks = Counter(card[0] for card in cards)
    families = Counter(vr._family(card, alliance) for card in cards)
    family_min = 2 if effects & {'flush_mult', 'love_flush', 'blood'} else 3
    run_min = 3 if effects & {'straight_x3', 'run_mult', 'chain', 'rhythm'} else 4
    keep = set('TJQKA')
    if effects & {'even', 'even_mult'}:
        keep.update('2468T')
    if 'odd' in effects:
        keep.update('A9753')
    for run in vr.RUNS:
        if len(set(run).intersection(ranks)) >= run_min:
            keep.update(run)
    protected = set(core)
    for i, card in enumerate(cards):
        if (i in rules.marks or card in rules.marks or ranks[card[0]] > 1
                or families[vr._family(card, alliance)] >= family_min
                or card[0] in keep or vr.SUIT_BONUS[card[1]] in effects):
            protected.add(i)
    return protected


def attach_extras(cards, rules, move, needed, plays, *, seen=()):
    """Only attach cards if the game still scores the exact original slots."""
    if (not isinstance(move, vr.Choice) or move.name not in vr.BASE
            or plays <= 1 or move.score >= needed or not cards
            or set(rules.informants) - vr.SCORING_EFFECTS):
        return move
    core = move.picks
    if (not core or len(core) >= 5 or len(set(core)) != len(core)
            or any(type(i) is not int or not 0 <= i < len(cards) for i in core)
            or any(not isinstance(c, str) or c not in vr.DECK for c in cards)):
        return move
    alliance = 'alliance' in rules.informants
    hand = [cards[i] for i in core]
    if vr.pattern(hand, alliance) != move.name or rules.score(move.name, hand, core) != move.score:
        return move

    # The scoring slots also draw replacements. A nearly empty deck may have
    # no spare draw at all. Preserve Counter multiplicity for Moon/Feather.
    limit = min(5, len(vr._unseen(cards, seen, rules.moon_feather)))
    if limit <= len(core):
        return move
    protected = _protected(cards, rules, core)
    spare = sorted((i for i in range(len(cards)) if i not in protected),
                   key=lambda i: (vr.VALUES[cards[i][0]], i))
    picks = core
    for i in spare:
        if len(picks) >= limit:
            break
        trial = tuple(sorted((*picks, i)))
        if vr._cycle_core(cards, trial, alliance) != core:
            continue
        if rules.score(move.name, hand, core, extras=len(trial)-len(core)) == move.score:
            picks = trial
    if picks == core:
        return move
    extra = '、'.join(f'{i+1}号' for i in picks if i not in core)
    detail = f'智能精算 · 附带杂牌 {extra} 补牌，牌型与得分不变'
    return replace(move, picks=picks, reason=' · '.join(filter(None, (move.reason, detail))))
