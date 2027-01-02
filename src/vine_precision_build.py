"""Simulated shop build chooser for 智能精算 v2."""
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from itertools import combinations
import math
from random import Random

import vine_rules as vr
from vine_precision_shop import SUPPORTED_EFFECTS, rank_offers
from vine_roles import role_deck, role_policy
from vine_rooms import ROOM_TARGETS, next_targets
from vine_shop import LAGERS, SHOP_EFFECTS, shop_order

LAGER_PATTERNS = {name: kind for kind, name in LAGERS.items()}
LEVEL_GAIN = {
    '族中秘闻': (40, 5), '四家族': (40, 4), '三二互证': (25, 3),
    '同族': (15, 3), '连环': (30, 3), '三方': (20, 2), '双发': (20, 2),
    '成对': (15, 2), '散证': (10, 2),
}
_DISALLOWED_SHOP_EFFECTS = frozenset({'orphan', 'discard_child'})


@lru_cache(maxsize=64)
def _build_decks(role: int, round_index: int, count: int):
    deck_base = role_deck(role)
    decks = []
    for m in range(count):
        cards = list(deck_base)
        Random(f'vine-build:{role}:{round_index}:{m}').shuffle(cards)
        decks.append(tuple(cards))
    return tuple(decks)


def _simulate_build_round(deck, hand_size, plays_init, discards_init, rules, stop_target):
    hand = list(deck[:hand_size])
    pos = hand_size
    plays = plays_init
    discards = discards_init
    total = 0
    cur_rules = replace(rules, discards=discards, last_play=(plays == 1))
    inf = set(cur_rules.informants)
    has_rhythm = 'rhythm' in inf

    while plays > 0 and total < stop_target and hand:
        hand.sort(key=vr.display_key)
        cur_rules = replace(cur_rules, discards=discards, last_play=(plays == 1))
        gap = stop_target - total
        top = vr.best(hand, cur_rules)
        if top.score >= gap:
            turn = top
        else:
            turn = vr._continue_score(hand, cur_rules, top, gap, plays)
            if turn.name == '弃牌' and discards <= 0:
                turn = top

        pick_set = set(turn.picks)
        new_hand = []
        for idx, card in enumerate(hand):
            if idx not in pick_set:
                new_hand.append(card)
            elif pos < len(deck):
                new_hand.append(deck[pos])
                pos += 1
        hand = new_hand

        if turn.name == '弃牌':
            discards -= 1
            continue

        total += turn.score
        plays -= 1
        if has_rhythm and turn.name in ('连环', '族中秘闻'):
            cur_rules = replace(cur_rules, rhythm_runs=cur_rules.rhythm_runs + 1)
    return total


def _simulate_full_round(deck, hand_size, plays_init, discards_init, rules, *, hold_spare=True):
    """Play all `plays_init` hands with a target-independent policy (no cliff noise)."""
    hand = list(deck[:hand_size])
    pos = hand_size
    plays = plays_init
    discards = discards_init
    total = 0
    cur_rules = replace(rules, discards=discards, last_play=(plays == 1))
    inf = set(cur_rules.informants)
    has_rhythm = 'rhythm' in inf
    has_last_stand = 'last_stand' in inf
    made_hands = ('族中秘闻', '四家族', '三二互证', '同族', '连环')

    while plays > 0 and hand:
        hand.sort(key=vr.display_key)
        cur_rules = replace(cur_rules, discards=discards, last_play=(plays == 1))
        top = vr.best(hand, cur_rules)
        turn = top
        if has_last_stand and plays == 2 and len(top.picks) < len(hand):
            spares = [i for i in range(len(hand)) if i not in top.picks]
            weak = min(spares, key=lambda i: vr.VALUES[hand[i][0]])
            turn = vr.Choice('散证', (weak,), cur_rules.score('散证', [hand[weak]], (weak,)))
        elif discards > 0 and top.name not in made_hands:
            if not (hold_spare and 'spare' in inf and discards == 2):
                cand = vr._continue_score(hand, cur_rules, top, 10**9, plays)
                if cand.name == '弃牌':
                    turn = cand

        pick_set = set(turn.picks)
        new_hand = []
        for idx, card in enumerate(hand):
            if idx not in pick_set:
                new_hand.append(card)
            elif pos < len(deck):
                new_hand.append(deck[pos])
                pos += 1
        hand = new_hand

        if turn.name == '弃牌':
            discards -= 1
            continue

        total += turn.score
        plays -= 1
        if has_rhythm and turn.name in ('连环', '族中秘闻'):
            cur_rules = replace(cur_rules, rhythm_runs=cur_rules.rhythm_runs + 1)
    return total


@lru_cache(maxsize=512)
def _eval_build_scores_cached(
    role: int,
    round_index: int,
    discards_init: int,
    levels_key: tuple,
    informants_key: tuple,
    upgrades: int,
    rhythm: int,
    unscored: int,
    shop_decks: int,
    hold_spare: bool = True,
):
    decks = _build_decks(role, round_index, shop_decks)
    hand_size = 10 if role == 5 else 8
    plays_init = 3 if role == 2 else 4
    rules = vr.Rules(
        levels={pat: vals for pat, vals in levels_key},
        informants=informants_key,
        discards=discards_init,
        rhythm_runs=rhythm,
        upgrades=upgrades,
        unscored=unscored,
        moon_feather=(role == 6),
    )
    return tuple(
        _simulate_full_round(deck, hand_size, plays_init, discards_init, rules, hold_spare=hold_spare)
        for deck in decks
    )


def _sigmoid(x: float) -> float:
    x = max(-40.0, min(40.0, x))
    return 1.0 / (1.0 + math.exp(-x))


def _pass_prob(scores: tuple, targets: tuple, weights: tuple, k: float) -> float:
    if not scores or not targets:
        return 0.0
    n = len(scores)
    total_w = 0.0
    acc = 0.0
    for idx, target in enumerate(targets):
        w = weights[idx] if idx < len(weights) else weights[-1]
        mean_sig = sum(_sigmoid(k * math.log(max(s, 1) / target)) for s in scores) / n
        acc += w * mean_sig
        total_w += w
    return acc / total_w if total_w > 0 else 0.0


def _mean_log_ratio(after_scores: tuple, base_scores: tuple) -> float:
    if not base_scores:
        return 0.0
    return sum(
        math.log(max(a, 1) / max(b, 1))
        for a, b in zip(after_scores, base_scores)
    ) / len(base_scores)


@lru_cache(maxsize=256)
def _eval_build_cached(
    role: int,
    round_index: int,
    discards_init: int,
    levels_key: tuple,
    informants_key: tuple,
    upgrades: int,
    rhythm: int,
    unscored: int,
    upcoming: tuple,
    shop_decks: int,
    weights: tuple,
    k: float,
    beta: float,
):
    decks = _build_decks(role, round_index, shop_decks)
    hand_size = 10 if role == 5 else 8
    plays_init = 3 if role == 2 else 4
    rules = vr.Rules(
        levels={pat: vals for pat, vals in levels_key},
        informants=informants_key,
        discards=discards_init,
        rhythm_runs=rhythm,
        upgrades=upgrades,
        unscored=unscored,
        moon_feather=(role == 6),
    )
    stop_target = max(upcoming)
    scores = [
        _simulate_build_round(deck, hand_size, plays_init, discards_init, rules, stop_target)
        for deck in decks
    ]
    n = len(scores)
    value = 0.0
    for h, t_h in enumerate(upcoming):
        w_h = weights[h] if h < len(weights) else weights[-1]
        sig_sum = 0.0
        for s in scores:
            x = k * math.log(max(s, 1) / t_h)
            x = max(-40.0, min(40.0, x))
            sig_sum += 1.0 / (1.0 + math.exp(-x))
        value += w_h * (sig_sum / n)
    t1 = upcoming[0]
    log_sum = sum(math.log(max(s, 1) / t1) for s in scores)
    value += beta * (log_sum / n)
    return value


def _apply_item_state(name, levels_dict, informants_tuple, upgrades):
    if name in LAGER_PATTERNS:
        kind = LAGER_PATTERNS[name]
        chips, mult = levels_dict.get(kind, vr.BASE[kind])
        a, b = LEVEL_GAIN[kind]
        new_levels = dict(levels_dict)
        new_levels[kind] = (chips + a, mult + b)
        return new_levels, informants_tuple, upgrades + 1
    effect = SHOP_EFFECTS[name]
    new_inf = informants_tuple if effect in informants_tuple else informants_tuple + (effect,)
    return levels_dict, new_inf, upgrades


def _legacy_prior(view):
    prices = view['prices']
    owned = view['owned']
    role = view['role']
    difficulty = view['difficulty']
    order = shop_order('precision', Counter(view['played']), owned, role, difficulty)
    dirty = any(item in LAGER_PATTERNS for item in view['bought'])
    if not dirty:
        order, _ = rank_offers(
            order,
            prices,
            owned,
            SHOP_EFFECTS,
            vr.Rules(**view['fields']),
            hero=role,
            round_num=view['round_index'] + 1,
            total_rounds=view['total_rounds'],
            target=view['target'],
            cap=view['cap'],
            difficulty=difficulty,
        )
    return [name for name in order if name in prices]


def _choose_purchase_v2(view, config, prior):
    prices = view['prices']
    role = view['role']
    difficulty = view['difficulty']
    round_index = view['round_index']
    total_rounds = view['total_rounds']
    target = view['target']
    cap = view['cap']
    owned = view['owned']
    clues = view['clues']

    policy = role_policy(role)
    drops = set(policy.drop) if policy else set()

    def is_allowed(name):
        if name in drops:
            return False
        if name in LAGER_PATTERNS:
            return True
        eff = SHOP_EFFECTS.get(name)
        return eff in SUPPORTED_EFFECTS and eff not in _DISALLOWED_SHOP_EFFECTS

    ordered_names = list(dict.fromkeys(list(prior) + list(prices.keys())))
    legal_items = [name for name in ordered_names if name in prices and is_allowed(name)][:config.shop_candidates]
    if not legal_items:
        return (prior[0], '无适用对比候选，沿用基线顺序') if prior else (None, '没有可买商品')

    room = None
    all_remaining = ()
    if type(difficulty) is int and difficulty >= 0:
        cand_room = difficulty + (1 if role == 1 else 6)
        goals = ROOM_TARGETS.get(cand_room, ())
        if (
            1 <= round_index + 1 < total_rounds == len(goals)
            and goals[round_index] == target
        ):
            room = cand_room
            all_remaining = goals[round_index + 1:]
    if not all_remaining:
        all_remaining = next_targets(role, difficulty, round_index + 1, total_rounds, target)
    if not all_remaining:
        return (prior[0], '无后续常规回合参考，沿用基线顺序') if prior else (None, '没有可买商品')

    if room is None:
        room = view.get('room')
    discards_init = 4 if room is not None and room <= 6 else 3

    near_targets = all_remaining[:2]
    final_target = all_remaining[-1]

    base_levels = {k: tuple(v) for k, v in view['levels'].items()}
    base_inf = tuple(view['fields']['informants'])
    base_upgrades = view['upgrades']
    rhythm = view['rhythm']
    unscored = view['unscored']

    free_slots = max(0, cap - len(owned))
    future_shops = max(0, len(all_remaining) - 1)
    rem_frac = future_shops / max(1, total_rounds - 1)

    mature_w = getattr(config, 'shop_mature_weight', 0.0) * rem_frac
    use_mature = mature_w > 0.0
    cur_decks = max(8, config.shop_decks - 6) if use_mature else config.shop_decks
    mat_decks = 6 if use_mature else 0
    hold_spare = not use_mature

    def eval_scores(levels_d, inf_t, upg, decks_n, *, spare_flag=hold_spare):
        levels_key = tuple(sorted((k, tuple(v)) for k, v in levels_d.items()))
        inf_key = tuple(sorted(inf_t))
        return _eval_build_scores_cached(
            role,
            round_index,
            discards_init,
            levels_key,
            inf_key,
            upg,
            rhythm,
            unscored,
            decks_n,
            spare_flag,
        )

    def mature_state(levels_d, inf_t, upg):
        m_levels = {}
        for pat, (bc, bm) in vr.BASE.items():
            cc, cm = levels_d.get(pat, (bc, bm))
            m_levels[pat] = (max(cc, bc + 30), max(cm, bm + 16))
        m_upg = upg + int(future_shops * 0.4)
        return m_levels, inf_t, m_upg

    base_scores = eval_scores(base_levels, base_inf, base_upgrades, cur_decks)
    p_near_base = _pass_prob(base_scores, near_targets, (1.0, 0.5), config.shop_k)
    p_end_base = _pass_prob(base_scores, (final_target,), (1.0,), config.shop_k)
    if use_mature:
        ml, mi, mu = mature_state(base_levels, base_inf, base_upgrades)
        mat_base_scores = eval_scores(ml, mi, mu, mat_decks, spare_flag=False)
    else:
        mat_base_scores = ()

    target_mult = 1.0
    if getattr(config, 'shop_target_scale', False):
        target_mult = max(1.0, math.log(max(final_target, 10_000) / 10_000.0) + 0.55)

    bundles = []
    if config.shop_allow_skip:
        bundles.append(())
    for item in legal_items:
        bundles.append((item,))
    for c1, c2 in combinations(legal_items, 2):
        if prices[c1] + prices[c2] > clues:
            continue
        n_inf = (0 if c1 in LAGER_PATTERNS else 1) + (0 if c2 in LAGER_PATTERNS else 1)
        if n_inf <= free_slots:
            bundles.append((c1, c2))

    singleton_net = {}
    scored_bundles = []
    for idx, bundle in enumerate(bundles):
        if not bundle:
            scored_bundles.append((0.0, 0, -idx, bundle))
            continue
        lv, inf_t, upg = base_levels, base_inf, base_upgrades
        for item in bundle:
            lv, inf_t, upg = _apply_item_state(item, lv, inf_t, upg)
        after_scores = eval_scores(lv, inf_t, upg, cur_decks)
        d_near = _pass_prob(after_scores, near_targets, (1.0, 0.5), config.shop_k) - p_near_base
        d_end = _pass_prob(after_scores, (final_target,), (1.0,), config.shop_k) - p_end_base
        d_log_cur = _mean_log_ratio(after_scores, base_scores)
        if use_mature:
            ml, mi, mu = mature_state(lv, inf_t, upg)
            mat_after_scores = eval_scores(ml, mi, mu, mat_decks, spare_flag=False)
            d_log_mat = _mean_log_ratio(mat_after_scores, mat_base_scores)
            d_log = (1.0 - mature_w) * d_log_cur + mature_w * d_log_mat
        else:
            d_log = d_log_cur
        gain = d_near + 0.5 * d_end + config.shop_beta * d_log

        total_price = sum(prices[item] for item in bundle)
        clue_cost = config.shop_clue_value * total_price * rem_frac
        n_inf = sum(0 if item in LAGER_PATTERNS else 1 for item in bundle)
        slot_cost = 0.0
        if n_inf > 0 and rem_frac > 0.0:
            for s in range(free_slots - n_inf + 1, free_slots + 1):
                slot_cost += config.shop_slot_cost * target_mult * rem_frac * (cap / max(1, s))
        net = gain - clue_cost - slot_cost
        if len(bundle) == 1:
            singleton_net[bundle[0]] = net
        scored_bundles.append((net, -len(bundle), -idx, bundle))

    best_net, _, _, best_bundle = max(scored_bundles)
    if not best_bundle:
        return None, '当前货架净收益为负，保留线索与槽位'
    if len(best_bundle) == 1:
        pick = best_bundle[0]
        return pick, f'模拟构筑v2优选 {pick} (净收益 {best_net:+.4f})'
    pick = max(
        best_bundle,
        key=lambda item: (
            singleton_net.get(item, -1e9),
            0 if item in LAGER_PATTERNS else 1,
            prices[item],
        ),
    )
    return pick, f'模拟构筑v2组合优选 {"+".join(best_bundle)}，先买 {pick} (净收益 {best_net:+.4f})'


def choose_purchase(view, config=None):
    """Choose the best affordable item from `view['prices']` or None to skip."""
    prices = view['prices']
    if not prices:
        return None, '没有可买商品'

    prior = _legacy_prior(view)
    if config is None or not config.shop_v2:
        if not prior:
            return None, '没有符合优先级的商品'
        return prior[0], '沿用基线顺序'

    if getattr(config, 'shop_mode', 'v1') == 'v2':
        return _choose_purchase_v2(view, config, prior)

    if not prior:
        return None, '没有符合优先级的商品'

    role = view['role']
    difficulty = view['difficulty']
    round_index = view['round_index']
    total_rounds = view['total_rounds']
    target = view['target']
    policy = role_policy(role)
    drops = set(policy.drop) if policy else set()

    def is_allowed(name):
        if name in drops:
            return False
        if name in LAGER_PATTERNS:
            return True
        eff = SHOP_EFFECTS.get(name)
        return eff in SUPPORTED_EFFECTS and eff not in _DISALLOWED_SHOP_EFFECTS

    candidates = [name for name in prior if is_allowed(name)][:config.shop_candidates]
    if not candidates:
        return prior[0], '无适用对比候选，沿用基线顺序'

    upcoming = next_targets(role, difficulty, round_index + 1, total_rounds, target)[:config.shop_horizon]
    if not upcoming:
        return prior[0], '无后续常规回合参考，沿用基线顺序'

    if type(difficulty) is int and difficulty >= 0:
        room = difficulty + (1 if role == 1 else 6)
    else:
        room = view.get('room')
    discards_init = 4 if room is not None and room <= 6 else 3

    base_levels = {k: tuple(v) for k, v in view['levels'].items()}
    base_inf = tuple(view['fields']['informants'])
    base_upgrades = view['upgrades']
    rhythm = view['rhythm']
    unscored = view['unscored']

    def eval_state(levels_d, inf_t, upg):
        levels_key = tuple(sorted((k, tuple(v)) for k, v in levels_d.items()))
        inf_key = tuple(sorted(inf_t))
        return _eval_build_cached(
            role,
            round_index,
            discards_init,
            levels_key,
            inf_key,
            upg,
            rhythm,
            unscored,
            upcoming,
            config.shop_decks,
            config.shop_weights,
            config.shop_k,
            config.shop_beta,
        )

    v_base = eval_state(base_levels, base_inf, base_upgrades)
    scored = []
    for name in candidates:
        lv, inf_t, upg = _apply_item_state(name, base_levels, base_inf, base_upgrades)
        v_after = eval_state(lv, inf_t, upg)
        net = (v_after - v_base) - config.shop_clue_value * prices[name]
        scored.append((net, name))

    best_net, best_name = max(scored, key=lambda item: (item[0], -candidates.index(item[1])))
    if config.shop_allow_skip and best_net < -config.shop_skip_margin:
        return None, f'净收益 {best_net:.4f} 低于跳过阈值，保留线索'

    if prior[0] in candidates:
        prior_net = next(net for net, name in scored if name == prior[0])
        if best_name != prior[0] and (best_net - prior_net) < config.shop_delta:
            return prior[0], f'收益差不足 {config.shop_delta:.3f}，沿用 {prior[0]}'

    return best_name, f'模拟构筑优选 {best_name} (净收益 {best_net:+.4f})'
