"""Simulated shop build chooser for 智能精算 v2."""
from collections import Counter
from dataclasses import replace
from functools import lru_cache
import math
from random import Random

import vine_rules as vr
from vine_precision_shop import SUPPORTED_EFFECTS, rank_offers
from vine_roles import role_deck, role_policy
from vine_rooms import next_targets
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


def choose_purchase(view, config=None):
    """Choose the best affordable item from `view['prices']` or None to skip."""
    prices = view['prices']
    if not prices:
        return None, '没有可买商品'

    prior = _legacy_prior(view)
    if not prior:
        return None, '没有符合优先级的商品'
    if config is None or not config.shop_v2:
        return prior[0], '沿用基线顺序'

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
