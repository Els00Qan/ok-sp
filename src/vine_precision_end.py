"""Final redraw for 智能精算. One bit represents one physical draw outcome."""
from dataclasses import replace
from functools import lru_cache
from itertools import combinations
from math import comb
from random import Random

import vine_rules as vr

EXACT_DECK_LIMIT = 20
SAMPLE_CAP = 1024


@lru_cache(maxsize=24)
def _draw_events(size, max_k):
    """Bit sets of draws containing each unseen slot, grouped by draw size.

    Copies with the same face occupy different slots. For a large deck all
    candidates of size k share exactly the same random prefixes. Even then
    enumerate the small draw sizes when that is cheaper than sampling.
    """
    rng = Random(0)
    samples = [] if size <= EXACT_DECK_LIMIT else [
        rng.sample(range(size), max_k) for _ in range(SAMPLE_CAP)]
    by_slot = [0] * size
    spans = []
    offset = 0
    for k in range(1, max_k + 1):
        count = comb(size, k)
        sampled = bool(samples) and count > SAMPLE_CAP
        if sampled:
            count = len(samples)
            outcomes = (order[:k] for order in samples)
        else:
            outcomes = combinations(range(size), k)
        buffers = [bytearray((count + 7) // 8) for _ in range(size)]
        for index, draw in enumerate(outcomes):
            byte, bit = index >> 3, 1 << (index & 7)
            for slot in draw:
                buffers[slot][byte] |= bit
        for i, raw in enumerate(buffers):
            by_slot[i] |= int.from_bytes(raw, 'little') << offset
        spans.append((offset, count, sampled))
        offset += count
    return tuple(by_slot), tuple(spans), (1 << offset) - 1


def _winning_draws(cards, deck, rules, needed, max_k, progress, total):
    """Index every attainable score once, then union successes by keep mask."""
    events, spans, all_events = _draw_events(len(deck), max_k)
    # Restore table order before scoring. Multipliers can depend on the order
    # of K/Q and other cards. Keep the original slot numbers for the action.
    entries = [(face, 1 << i, all_events) for i, face in enumerate(cards)]
    entries.extend((face, 0, event) for face, event in zip(deck, events))
    entries.sort(key=lambda x: vr.display_key(x[0]))
    faces = [row[0] for row in entries]
    wins = [0] * (1 << len(cards))
    alliance = 'alliance' in rules.informants
    for i, (name, idx) in enumerate(vr._groups(faces, alliance)):
        if progress and i % 2048 == 0:
            progress(0, total)
        required, hit = 0, all_events
        for j in idx:
            required |= entries[j][1]
            hit &= entries[j][2]
            if not hit:
                break
        if not hit or hit & wins[required] == hit:
            continue
        try:
            score = rules.score(name, [faces[j] for j in idx], idx)
            if score >= needed:
                wins[required] |= hit
        except (KeyError, TypeError, ValueError, IndexError):
            return None
    # Keeping extra cards cannot invalidate a scoring subset. Propagate its
    # winning draws to all supersets without counting overlapping wins twice.
    for i in range(len(cards)):
        bit = 1 << i
        for mask in range(len(wins)):
            if mask & bit:
                wins[mask] |= wins[mask ^ bit]
    return wins, spans


def final_redraw(cards, rules, needed, seen, *, progress=None):
    """Maximize the chance of reaching the target with one discard and play."""
    if (not cards or len(cards) > 11 or needed <= 0 or rules.discards != 1
            or rules.marks or set(rules.informants) - vr.SCORING_EFFECTS - {'hand_limit'}
            or any(not isinstance(c, str) or len(c) != 2 or c[0] not in vr.RANKS
                   or c[1] not in vr.SUITS for c in cards)):
        return None
    # A per-card addition before a K/Q doubling differs from the same
    # addition after it. A suit-sorted hand is not evidence of rank order.
    order_sensitive = {'even_mult', 'debut', *vr.SUIT_BONUS.values()}
    if ('coronation' in rules.informants and order_sensitive.intersection(rules.informants)
            and sorted(cards, key=vr.display_key) != list(cards)):
        return None
    deck = vr._unseen(cards, seen, rules.moon_feather)
    n = len(cards)
    max_k = min(5, n - 1, len(deck))
    if max_k < 1:
        return None
    total = sum(comb(n, k) for k in range(1, max_k + 1))
    if progress:
        progress(0, total)
    after = replace(rules, discards=0, last_play=True)
    result = _winning_draws(cards, deck, after, needed, max_k, progress, total)
    if result is None:
        return None
    wins, spans = result
    # Visit smaller discards first and keep the first tie. Cross-multiplication
    # makes this deterministic even with different denominators.
    best_hits, best_count, best_picks = 0, 1, ()
    done = 0
    for k, (offset, count, sampled) in enumerate(spans, 1):
        window = (1 << count) - 1
        for picks in combinations(range(n), k):
            keep = (1 << n) - 1
            for i in picks:
                keep ^= 1 << i
            hits = ((wins[keep] >> offset) & window).bit_count()
            if hits * best_count > best_hits * count:
                best_hits, best_count, best_picks = hits, count, picks
        done += comb(n, k)
        if progress:
            progress(done, total)
    if not best_hits:
        return None
    mode = '抽样估算' if any(sampled for _, _, sampled in spans) else '精算'
    reason = f'按已见牌{mode}达标概率 {best_hits}/{best_count}（{100 * best_hits / best_count:.1f}%）'
    return vr.Choice('弃牌', best_picks, 0, reason)
