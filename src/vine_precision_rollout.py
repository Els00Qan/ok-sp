"""Staged paired rollout evaluation and wider discard candidates for 智能精算 v2."""
from collections import Counter
from dataclasses import replace
import math

import vine_rules as vr
from vine_precision_extras import attach_extras
from vine_precision_finish import bonus_plays
from vine_rules import RUNS, SCORING_EFFECTS, SUIT_BONUS, Choice, display_key


def _rollout_play_out(cards, rules, needed, plays, discards, sample, action, save_clues):
    """Simulate remaining turns on one unseen sample without leaking future cards."""
    discard = action.name == '弃牌'
    left = plays - int(not discard)
    r_inc = int('rhythm' in rules.informants and action.name in ('连环', '族中秘闻'))
    u_inc = 4 if ('orphan' in rules.informants and action.name == '散证' and len(action.picks) == 5) else 0
    context = replace(
        rules,
        discards=discards - int(discard),
        marks={k: v for k, v in rules.marks.items() if k not in action.picks},
        rhythm_runs=rules.rhythm_runs + r_inc,
        unscored=rules.unscored + u_inc,
        last_play=(left == 1),
    )
    hand = list(cards)
    rank_order = sorted(cards, key=display_key) == hand
    total = action.score
    offset = 0
    picks = action.picks
    inf = set(context.informants)
    has_last_stand = 'last_stand' in inf
    has_rhythm = 'rhythm' in inf
    has_orphan = 'orphan' in inf

    while left > 0:
        if total >= needed or offset + len(picks) > len(sample):
            break
        for i in picks:
            hand[i] = sample[offset]
            offset += 1
        if rank_order and not context.marks:
            hand.sort(key=display_key)

        gap = needed - total
        top = vr.best(hand, context)
        if top.score >= gap:
            turn = top
        elif left >= 2 and top.score * min(left, 3) * (3 if has_last_stand else 1) >= gap:
            turn = vr._finish(
                vr._choices(hand, context),
                gap,
                min(left, 3),
                last_stand=(left == 2 and has_last_stand),
            )
            if turn is None:
                turn = vr._continue_score(hand, context, top, gap, left)
        else:
            turn = vr._continue_score(hand, context, top, gap, left)

        if turn.name == '弃牌':
            if context.discards <= 0:
                turn = top
            else:
                context = replace(
                    context,
                    discards=context.discards - 1,
                    marks={k: v for k, v in context.marks.items() if k not in turn.picks},
                )
                picks = turn.picks
                continue

        total += turn.score
        left -= 1
        picks = turn.picks
        r_step = int(has_rhythm and turn.name in ('连环', '族中秘闻'))
        u_step = 4 if (has_orphan and turn.name == '散证' and len(picks) == 5) else 0
        context = replace(
            context,
            marks={k: v for k, v in context.marks.items() if k not in picks},
            rhythm_runs=context.rhythm_runs + r_step,
            unscored=context.unscored + u_step,
            last_play=(left == 1),
        )
    return total, left, (context.discards if save_clues else 0)


def _extra_discard_cores(cards, rules, moves, max_draw):
    """Yield broader structured discard drops (pairs, trips, two-pairs, straights, flushes, K/Q)."""
    inf = set(rules.informants)
    alliance = 'alliance' in inf
    n = len(cards)

    def to_drop(core):
        keep = list(dict.fromkeys(core))
        if not keep or len(keep) >= n:
            return None
        drop = vr._drop(cards, keep[:5])
        if 1 <= len(drop) <= max_draw:
            return drop
        return None

    for m in [m for m in moves if m.name == '成对'][:3]:
        d = to_drop(m.picks)
        if d:
            yield d
    for m in [m for m in moves if m.name == '三方'][:2]:
        d = to_drop(m.picks)
        if d:
            yield d
    for m in [m for m in moves if m.name == '双发'][:2]:
        d = to_drop(m.picks)
        if d:
            yield d

    byrank = {}
    for i, c in enumerate(cards):
        byrank.setdefault(c[0], []).append(i)

    def best_rank_slot(r):
        ids = byrank[r]
        if len(ids) == 1:
            return ids[0]
        return max(
            ids,
            key=lambda i: (
                i in rules.marks or cards[i] in rules.marks,
                SUIT_BONUS[cards[i][1]] in inf,
            ),
        )

    for run in RUNS[::-1]:
        ids = [best_rank_slot(r) for r in run if r in byrank]
        if len(ids) == 4:
            d = to_drop(ids)
            if d:
                yield d

    if rules.discards >= 2:
        groups = {}
        for i, c in enumerate(cards):
            groups.setdefault(vr._family(c, alliance), []).append(i)
        for ids in sorted(groups.values(), key=len, reverse=True):
            if 3 <= len(ids) < 5:
                d = to_drop(ids)
                if d:
                    yield d

    if inf & {'coronation', 'encore', 'debut', 'elite'}:
        kq = [i for i, c in enumerate(cards) if c[0] in 'KQ']
        if kq:
            d = to_drop(kq)
            if d:
                yield d


def _build_candidates(cards, rules, moves, needed, plays, discards, seen, max_draw, cap):
    play_options = []
    play_keys = set()
    discard_options = []
    discard_keys = set()

    def add_play(action):
        if action is None or action.name == '弃牌':
            return
        key = (action.name, action.picks)
        if key not in play_keys:
            play_keys.add(key)
            play_options.append(action)

    def add_discard(action):
        if action is None or action.name != '弃牌':
            return
        if not 1 <= len(action.picks) <= max_draw:
            return
        key = (action.name, action.picks)
        if key not in discard_keys:
            discard_keys.add(key)
            discard_options.append(action)

    draws = vr._flush_draws(cards, rules, seen)
    hs_drops = list(vr._highscore_holds(cards, rules, moves))
    base_drops = [d for d in vr._discard_options(cards, moves) if 1 <= len(d) <= max_draw]
    uncertain = bool(rules.marks or set(rules.informants) - SCORING_EFFECTS)

    if plays > 1:
        for m in moves[:5]:
            add_play(m)
        made5 = [m for m in moves[1:] if m.name in ('同族', '连环', '族中秘闻', '三二互证')]
        for m in made5[:4]:
            add_play(m)
        if draws:
            draw_set = set(draws[0].picks)
            spare = next((m for m in moves if set(m.picks).issubset(draw_set)), None)
            if spare:
                add_play(spare)
        for drop in base_drops:
            keep = set(range(len(cards))) - set(drop)
            spare = next((m for m in moves if keep.isdisjoint(m.picks)), None)
            if spare:
                add_play(spare)
        for lead in tuple(play_options):
            add_play(attach_extras(cards, rules, lead, needed, plays, seen=seen))
        for m in sorted(bonus_plays(cards, rules), key=lambda x: -x.score)[:2]:
            add_play(m)
        if 'orphan' not in rules.informants and not uncertain:
            all_drops = list(dict.fromkeys([d.picks for d in draws] + hs_drops + base_drops))
            for drop in all_drops:
                if drop:
                    add_play(vr._cycle(cards, drop, rules))
        if 'last_stand' in rules.informants and plays == 2:
            spares = tuple(i for i in range(len(cards)) if i not in moves[0].picks)
            if spares:
                if 'orphan' not in rules.informants and not uncertain:
                    add_play(vr._cycle(cards, spares[:5], rules))
                weak = min(spares, key=lambda i: vr.VALUES[cards[i][0]])
                add_play(Choice('散证', (weak,), rules.score('散证', [cards[weak]], (weak,))))

    if discards > 0:
        for d in draws:
            add_discard(d)
        for drop in hs_drops:
            add_discard(Choice('弃牌', drop, 0, '按知情者构筑保留核心牌'))
        for drop in base_drops:
            add_discard(Choice('弃牌', drop, 0, '比较补牌后保留高分组合'))
        for drop in _extra_discard_cores(cards, rules, moves, max_draw):
            add_discard(Choice('弃牌', drop, 0, '比较补牌后保留核心牌型'))

    plays_capped = play_options[:cap]
    rem_cap = max(0, cap - len(plays_capped))
    return plays_capped + discard_options[:rem_cap]


def forecast2(cards, rules, moves, needed, plays, discards, seen, *,
              save_clues=False, progress=None, config=None):
    """Compare play/discard candidates on paired samples using staged pruning."""
    deck = vr._unseen(cards, seen, rules.moon_feather)
    if len(deck) < 5:
        return (
            vr._redraw(cards, rules, moves, needed, plays, discards, seen)
            if plays == 1 and discards
            else moves[0]
        )

    stages = config.stages if config is not None else ((32, 99), (96, 8), (192, 4), (384, 2))
    cap = config.candidate_cap if config is not None else 32
    stop_z = config.stop_z if config is not None else 2.5

    max_stage_n = max(n for n, _ in stages)
    samples = vr._samples(cards, seen, max_stage_n, moon_feather=rules.moon_feather)
    if not samples:
        return moves[0]

    options = _build_candidates(cards, rules, moves, needed, plays, discards, seen, min(5, len(deck)), cap)
    if not options:
        return moves[0]

    stats = {
        action: {
            'wins_mask': 0,
            'wins': 0,
            'remaining': 0,
            'points': 0,
            'gen_idx': idx,
        }
        for idx, action in enumerate(options)
    }

    active = list(options)
    start = 0
    evaluated = 0
    total_samples = len(samples)

    def rank_key(action):
        st = stats[action]
        return (
            st['wins'],
            st['remaining'],
            st['points'],
            action.name != '弃牌',
            -st['gen_idx'],
        )

    for stage_n, keep_k in stages:
        target_n = min(stage_n, total_samples)
        if start >= target_n:
            break
        active = active[:keep_k]
        if not active:
            break
        for c_start in range(start, target_n, 4):
            batch = samples[c_start:min(c_start + 4, target_n)]
            for action in active:
                st = stats[action]
                for s_offset, sample in enumerate(batch):
                    s_idx = c_start + s_offset
                    total, left, dleft = _rollout_play_out(
                        cards, rules, needed, plays, discards, sample, action, save_clues
                    )
                    if total >= needed:
                        st['wins_mask'] |= 1 << s_idx
                        st['wins'] += 1
                        st['remaining'] += left + dleft
                    st['points'] += min(total, needed)
                if progress:
                    progress(c_start + len(batch), target_n)
            evaluated = c_start + len(batch)
        start = target_n

        active.sort(key=rank_key, reverse=True)
        if len(active) <= 1 or start >= total_samples:
            break
        m1 = stats[active[0]]['wins_mask']
        m2 = stats[active[1]]['wins_mask']
        b = (m1 & ~m2).bit_count()
        c = (m2 & ~m1).bit_count()
        if b + c > 0 and (b - c) / math.sqrt(b + c) >= stop_z:
            break

    active.sort(key=rank_key, reverse=True)
    winner = active[0]
    wins = stats[winner]['wins']
    return replace(winner, reason=f'智能精算v2 · 模拟达标 {wins}/{evaluated}')
