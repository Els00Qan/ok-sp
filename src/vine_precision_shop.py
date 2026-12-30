"""Compare only visible, eligible informants on paired hands for this role."""
from dataclasses import replace
from functools import lru_cache
from random import Random

from vine_rules import SCORING_EFFECTS, Rules, best, display_key
from vine_roles import ROLE_POLICIES, role_deck, role_policy
from vine_precision_finish import bonus_plays
from vine_rooms import next_targets
from vine_shop import LAGERS, SEALS

SUPPORTED_EFFECTS = SCORING_EFFECTS | {'orphan', 'discard_child'}


@lru_cache(maxsize=6)
def _trial_hands(hero):
    """Use full legal deals. Rotate suits to avoid favouring a particular one."""
    deck = role_deck(hero)
    size = 10 if hero == 5 else 8
    suits = 'YG' if hero == 6 else 'YBRG'
    rng = Random(20261228 + hero)
    hands = []
    for _ in range(32 // len(suits)):
        sample = rng.sample(deck, size)
        for i in range(len(suits)):
            rotate = str.maketrans(suits, suits[i:] + suits[:i])
            hands.append(tuple(sorted((c.translate(rotate) for c in sample), key=display_key)))
    return tuple(hands)


def _hand_score(hand, rules):
    normal = best(hand, rules).score
    return max(normal, max((move.score for move in bonus_plays(hand, rules)), default=0))


def rank_offers(order, offers, owned, effects, rules, *, hero, round_num,
                total_rounds, target, cap, difficulty=None, progress=None):
    """Promote visible candidates without changing the set of permitted items.

    The caller filters unaffordable items and passes the observed prices when
    available. Only compare against known effects. Never predict future offers.
    """
    order = tuple(order)
    if (type(hero) is not int or hero not in ROLE_POLICIES or not isinstance(rules, Rules)
            or any(type(n) is not int or n <= 0 for n in (round_num, total_rounds, target))
            or round_num > total_rounds):
        return order, '角色或回合信息不全，沿用原顺序'
    if type(cap) is not int or not 1 <= cap <= 8:
        return order, '知情者槽位未知，沿用原顺序'
    held = set(owned)
    active = list(rules.informants)
    for name in sorted(held):
        if name in effects and effects[name] not in active:
            active.append(effects[name])
    if len(active) >= cap:
        return order, '知情者槽位已满，沿用原顺序'
    if set(active) - SUPPORTED_EFFECTS:
        return order, '已有知情者效果不明，沿用原顺序'

    policy = role_policy(hero)
    prices = offers if isinstance(offers, dict) else dict.fromkeys(offers, 4)
    candidates = []
    for name in dict.fromkeys(order):
        price = prices.get(name)
        effect = effects.get(name)
        if (type(price) is int and 1 <= price <= 18 and name not in held
                and name not in policy.drop and effect in SUPPORTED_EFFECTS
                and effect not in active):
            candidates.append((name, effect, price))
    if not candidates or len(candidates) > 12:
        return order, '没有可比较的知情者，沿用原顺序'

    # One early and one last-play evaluation per deal. Do not carry a previous
    # hand's marks or invent future upgrades, informants or discard bonuses.
    upcoming = next_targets(hero, difficulty, round_num, total_rounds, target)
    normal = replace(rules, informants=tuple(active), marks={}, discards=3, last_play=False)
    final = replace(normal, discards=0, last_play=True)
    plays = 3 if hero == 2 else 4
    final_weight = 1 / plays
    # A typical hand contributes part of the round goal. Give the next room
    # target most weight and discount later, less certain, requirements.
    goals = [(goal / plays, 0.5 ** i) for i, goal in enumerate(upcoming)] or [(target, 1)]
    weight_sum = sum(weight for _, weight in goals)
    hands = _trial_hands(hero)
    trials = [(hand, state, weight) for hand in hands
              for state, weight in ((normal, 1 - final_weight), (final, final_weight))]
    total = len(trials) * (len(candidates) + 1)
    done = 0

    def evaluate(effect):
        nonlocal done
        scores = []
        for hand, state, _ in trials:
            if effect:
                state = replace(state, informants=state.informants + (effect,))
            scores.append(_hand_score(hand, state))
            done += 1
            if progress and progress(done, total) is False:
                return None
        return scores

    if progress and progress(0, total) is False:
        return order, '精算已取消，沿用原顺序'
    baseline = evaluate(None)
    if baseline is None:
        return order, '精算已取消，沿用原顺序'
    # High targets put more weight on reaching the goal. Limit the influence
    # of a rare, extremely high-scoring trial without hiding negative effects.
    late = round_num / total_rounds
    ranked = []
    for name, effect, price in candidates:
        scores = evaluate(effect)
        if scores is None:
            return order, '精算已取消，沿用原顺序'
        value = 0.0
        for (_, _, weight), before, after in zip(trials, baseline, scores):
            progress_gain = sum(w * (min(after, goal) - min(before, goal)) / goal
                                for goal, w in goals) / weight_sum
            relative = min(2, (after - before) / max(1, before))
            value += weight * ((0.5 + late) * progress_gain + (1 - 0.5 * late) * relative)
        delta = policy.boost.get(name, 0) - policy.weaken.get(name, 0)
        value *= (1 + 0.03 * delta) * (1 + 0.20 * (4 / price - 1) * (1 - late))
        if value > 0:
            ranked.append((name, value))
    if not ranked:
        return order, '试手未发现可靠提升，沿用原顺序'
    ranked.sort(key=lambda item: -item[1])
    # A route upgrade or a seal separates priority tiers. Comparing
    # informants cannot tell us that the upgrade itself is worse.
    value_by_name = dict(ranked)
    positions = []
    result = list(order)
    for index in range(len(order) + 1):
        if index == len(order) or order[index] in LAGERS.values() or order[index] in SEALS:
            choices = sorted((order[i] for i in positions),
                             key=lambda n: -value_by_name.get(n, 0))
            for i, name in zip(positions, choices):
                result[i] = name
            positions.clear()
        elif order[index] in prices and order[index] in effects and order[index] not in held:
            positions.append(index)
    promoted = [name for name in result if name in value_by_name]
    reason = '精算试手优先选' + '、'.join(promoted[:3])
    if upcoming:
        reason += f'，下一回合参考目标 {upcoming[0]} 分'
    return tuple(result), reason
