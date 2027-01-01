"""Offline paired benchmark for 红藤秘弈. No game, GUI, capture or input imports."""
import argparse
import json
import random
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import vine_roles
import vine_rules
from vine_roles import role_deck
from vine_rooms import ROOM_TARGETS
from vine_rules import BASE, FACE_CARDS, RANKS, Rules, pattern
from vine_shop import COST, LAGERS, SHOP_EFFECTS, shop_order
from vine_precision_shop import SUPPORTED_EFFECTS, rank_offers

ROLE_IDS = tuple(vine_roles.ROLE_POLICIES)
BASE_PLAYS = 4
BASE_DISCARDS = 3
BASE_HAND_SIZE = 8
DEFAULT_STRATEGIES = ('flush', 'precision')
DEFAULT_TARGETS = (150,)
HAND_SIZE_BY_ROLE = {5: 10}
PLAYS_BY_ROLE = {2: BASE_PLAYS - 1}

LEVEL_GAIN = {
    '族中秘闻': (40, 5), '四家族': (40, 4), '三二互证': (25, 3),
    '同族': (15, 3), '连环': (30, 3), '三方': (20, 2), '双发': (20, 2),
    '成对': (15, 2), '散证': (10, 2),
}
LAGER_PATTERNS = {name: kind for kind, name in LAGERS.items()}
INFORMANTS = tuple(name for name, effect in SHOP_EFFECTS.items()
                   if effect in SUPPORTED_EFFECTS and 1 <= COST.get(name, 0) <= 18)


def _format_assumptions(room, shop):
    yield '同一角色、种子和回合使用相同的洗牌结果。策略只能读取当前手牌、已见牌和已购效果。'
    yield '尔阁起手 10 张，阿芙出牌 3 次，劳伦没有 J、Q、K，库拉蒂的月牙和羽毛各有两份，边沁优先节省行动。'
    yield '按所选槽位的计分牌重新核算分数。出牌和弃牌后不放回补牌。每回合重新洗牌。'
    yield '整局需所有目标达标。用时会受机器负载影响。结果仅适用于这些离线条件。'
    if room:
        yield '房间按常规回合目标和弃牌次数模拟，失败即止。未模拟终局加赛、特殊房间事件和印章。'
    else:
        yield '自定义目标默认每回合弃牌 3 次。无商店时各目标独立演算。'
    if shop:
        yield ('简化商店每次从可估分商品中等概率抽取 3 位知情者和 1 份拉格，按标价购买。'
               '初始线索假设为 5，红蔷薇额外获得 10。边沁按剩余行动获得线索，其他角色按房间获得固定线索。'
               '胜利后才购买，失败即止。未模拟刷新、折扣、销售、额外线索及真实商品权重。')
    else:
        yield '未模拟商店、知情者和牌型升级。'


@dataclass(frozen=True)
class RoleConfig:
    role: int
    name: str
    hand_size: int
    plays: int
    discards: int
    deck: tuple
    moon_feather: bool = False
    save_clues: bool = False


def _validate_role(role):
    if isinstance(role, bool) or not isinstance(role, int) or role not in ROLE_IDS:
        raise ValueError(f'角色必须是 1~6 的整数，收到 {role!r}')


def role_config(role):
    _validate_role(role)
    policy = vine_roles.role_policy(role)
    return RoleConfig(
        role=role,
        name=getattr(policy, 'name', f'角色{role}'),
        hand_size=HAND_SIZE_BY_ROLE.get(role, BASE_HAND_SIZE),
        plays=PLAYS_BY_ROLE.get(role, BASE_PLAYS),
        discards=BASE_DISCARDS,
        deck=role_deck(role),
        moon_feather=role == 6,
        save_clues=bool(getattr(policy, 'save_clues', False)),
    )


def shuffled_deck(role, seed, round_index=0):
    """Deterministic role deck for one round; duplicated faces stay as copies."""
    _validate_role(role)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f'种子必须是整数，收到 {seed!r}')
    if (isinstance(round_index, bool) or not isinstance(round_index, int)
            or round_index < 0):
        raise ValueError(f'回合序号必须是非负整数，收到 {round_index!r}')
    deck = list(role_deck(role))
    rng = random.Random(f'vine-benchmark:{seed}:{role}:{round_index}')
    rng.shuffle(deck)
    return deck


def _normalise_ints(values, label, *, allow_scalar=True):
    if allow_scalar and isinstance(values, int) and not isinstance(values, bool):
        values = (values,)
    elif isinstance(values, (str, bytes)):
        raise ValueError(f'{label}必须是整数序列')
    else:
        try:
            values = tuple(values)
        except TypeError:
            raise ValueError(f'{label}必须是整数序列')
    if not values:
        raise ValueError(f'{label}不能为空')
    result = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f'{label}必须是整数，收到 {value!r}')
        if value not in result:
            result.append(value)
    return tuple(result)


def _normalise_roles(roles):
    roles = _normalise_ints(roles, '角色')
    for role in roles:
        _validate_role(role)
    return roles


def _normalise_seeds(seeds):
    return _normalise_ints(seeds, '种子')


def _normalise_targets(targets):
    if isinstance(targets, int) and not isinstance(targets, bool):
        targets = (targets,)
    elif isinstance(targets, (str, bytes, bytearray)):
        raise ValueError('目标必须是正整数序列')
    else:
        try:
            targets = tuple(targets)
        except TypeError:
            raise ValueError('目标必须是正整数序列')
    if not targets:
        raise ValueError('目标不能为空')
    for target in targets:
        if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
            raise ValueError(f'目标必须是正整数，收到 {target!r}')
    return targets


def _resolve_strategies(strategies):
    if strategies is None:
        strategies = DEFAULT_STRATEGIES
    elif isinstance(strategies, str):
        strategies = tuple(part.strip() for part in strategies.split(',')
                           if part.strip())
    elif isinstance(strategies, (bytes, bytearray)):
        raise ValueError('策略必须是名称序列')
    else:
        try:
            strategies = tuple(strategies)
        except TypeError:
            raise ValueError('策略必须是名称序列')
    result = []
    for strategy in strategies:
        if not isinstance(strategy, str):
            raise ValueError(f'策略名称必须是字符串，收到 {strategy!r}')
        if strategy not in vine_rules.STRATEGIES:
            known = ', '.join(sorted(vine_rules.STRATEGIES))
            raise ValueError(f'未知策略 {strategy!r}。可用策略有 {known}')
        if strategy not in result:
            result.append(strategy)
    if not result:
        raise ValueError('至少需要一个策略')
    return tuple(result)


def _validate_picks(hand, move):
    picks = tuple(getattr(move, 'picks', ()))
    if not 1 <= len(picks) <= 5:
        raise ValueError('动作必须选择 1~5 张牌')
    if len(set(picks)) != len(picks):
        raise ValueError('动作不能重复选择同一槽位')
    for index in picks:
        if (isinstance(index, bool) or not isinstance(index, int)
                or not 0 <= index < len(hand)):
            raise ValueError(f'动作槽位越界，收到 {index!r}')
    return picks


def score_selected(hand, rules, move):
    """Recalculate actual score from the selected slots, ignoring move.score."""
    if move.name == '弃牌':
        return 0
    picks = _validate_picks(hand, move)
    # A submitted pair with spare cards scores only the pair.
    mixed = vine_rules._cycle(hand, picks, rules)
    if mixed is not None:
        return mixed.score
    selected = tuple(hand[index] for index in picks)
    name = pattern(selected, 'alliance' in rules.informants)
    if name is None:
        raise ValueError('所选牌面无法计分')
    return rules.score(name, selected, picks)


@dataclass
class RunState:
    """Only public, already confirmed progress is passed to the strategy."""
    clues: int
    owned: list = field(default_factory=list)
    played: Counter = field(default_factory=Counter)
    levels: dict = field(default_factory=dict)
    upgrades: int = 0
    rhythm: int = 0
    unscored: int = 0

    def rules(self, config, plays, discards):
        return Rules(levels=self.levels.copy(),
                     informants=tuple(SHOP_EFFECTS[name] for name in self.owned),
                     discards=discards, last_play=plays==1, rhythm_runs=self.rhythm,
                     upgrades=self.upgrades, unscored=self.unscored,
                     moon_feather=config.moon_feather)

    def record(self, name, count):
        self.played[name] += 1
        if name in ('连环', '族中秘闻') and '节律之冠' in self.owned:
            self.rhythm += 1
        if name == '散证' and count == 5 and '孤行之冠' in self.owned:
            self.unscored += 4

    def buy(self, name):
        self.clues -= COST[name]
        if name in LAGER_PATTERNS:
            kind = LAGER_PATTERNS[name]
            chips, mult = self.levels.get(kind, BASE[kind])
            a, b = LEVEL_GAIN[kind]
            self.levels[kind] = chips+a, mult+b
            self.upgrades += 1
        else:
            self.owned.append(name)


def shelf(role, seed, index):
    # Independent stream so changing the strategy cannot shift later shelves.
    rng = random.Random(f'vine-shop:{seed}:{role}:{index}')
    return (*rng.sample(INFORMANTS, 3), rng.choice(tuple(LAGERS.values())))


def shop_round(state, result, strategy, offers, total_rounds, room=None):
    """One hypothetical shop. A lager suspends repricing until levels are read."""
    role = result['role']
    config = role_config(role)
    cap = {2: 6, 5: 4}.get(role, 5)
    if role == 4:
        state.clues += result['plays_left'] + result['discards_left']
    else:
        state.clues += 4 if room in (1, 2, 3) else 3
    bought = []
    dirty = False
    difficulty = room - (1 if role == 1 else 6) if room else None
    for _ in range(4):
        prices = {name: COST[name] for name in offers
                  if name not in state.owned and name not in bought
                  and 1 <= COST[name] <= min(18, state.clues)
                  and (name in LAGER_PATTERNS or len(state.owned) < cap)}
        if not prices:
            break
        order = shop_order(strategy, state.played, state.owned, role, difficulty)
        if strategy == 'precision' and not dirty:
            order, _ = rank_offers(order, prices, state.owned, SHOP_EFFECTS,
                                   state.rules(config, config.plays, config.discards),
                                   hero=role, round_num=result['round_index']+1,
                                   total_rounds=total_rounds, target=result['target'],
                                   cap=cap, difficulty=difficulty)
        name = next((name for name in order if name in prices), None)
        if not name:
            break
        state.buy(name)
        bought.append(name)
        dirty |= name in LAGER_PATTERNS
    result.update(offers=offers, bought=bought, clues=state.clues, owned=state.owned.copy())


def _seen_for(config, hand, used):
    if config.moon_feather:
        # Multiplicity matters for the duplicated Moon/Feather deck.
        return used + Counter(hand)
    seen = set(used) | set(hand)
    if config.role == 3:
        # Faces are absent from 劳伦's deck; tell the planner they are unseen/absent.
        seen.update(FACE_CARDS)
    return seen


def _spend_and_refill(hand, picks, deck, position, used):
    pick_set = set(picks)
    for index in sorted(pick_set):
        used[hand[index]] += 1
    new_hand = []
    drawn = 0
    for index, card in enumerate(hand):
        if index not in pick_set:
            new_hand.append(card)
        elif position < len(deck):
            new_hand.append(deck[position])
            position += 1
            drawn += 1
        # If the deck is exhausted, the slot simply leaves the hand.
    return new_hand, position, drawn


def _validate_deck(deck):
    if isinstance(deck, (str, bytes, bytearray)):
        raise ValueError('牌堆必须是牌面字符串序列')
    try:
        cards = tuple(deck)
    except TypeError:
        raise ValueError('牌堆必须是牌面字符串序列')
    if not cards:
        raise ValueError('牌堆不能为空')
    for card in cards:
        if (not isinstance(card, str) or len(card) != 2
                or card[0] not in RANKS or card[1] not in 'YBRG'):
            raise ValueError(f'牌面不完整或花色无效，收到 {card!r}')
    return cards


def simulate_round(role, strategy, deck, target, *, seed=None, round_index=0,
                   state=None, room=None, sort_hand=False):
    """Run one round on the supplied shuffled deck (which is never mutated)."""
    config = role_config(role)
    if not isinstance(strategy, str):
        raise ValueError(f'策略名称必须是字符串，收到 {strategy!r}')
    if strategy not in vine_rules.STRATEGIES:
        known = ', '.join(sorted(vine_rules.STRATEGIES))
        raise ValueError(f'未知策略 {strategy!r}。可用策略有 {known}')
    if isinstance(target, bool) or not isinstance(target, int) or target <= 0:
        raise ValueError(f'目标必须是正整数，收到 {target!r}')
    cards = _validate_deck(deck)
    if len(cards) < config.hand_size:
        raise ValueError('牌堆不足起手牌数量')

    hand = list(cards[:config.hand_size])
    position = config.hand_size
    used = Counter()
    score = 0
    plays = config.plays
    discards = 4 if room and room <= 6 else config.discards
    initial_discards = discards
    if state is None:
        state = RunState(0)
    actions = 0
    total_draws = 0

    while plays > 0 and score < target and hand:
        if sort_hand:
            hand.sort(key=vine_rules.display_key)
        rules = state.rules(config, plays, discards)
        seen = _seen_for(config, hand, used)
        _, move = vine_rules.plan(
            tuple(hand),
            rules,
            target - score,
            plays,
            discards,
            (),
            strategy=strategy,
            seen=seen,
            save_clues=config.save_clues,
            round_target=target,
        )
        picks = _validate_picks(hand, move)
        if move.name == '弃牌':
            if discards <= 0:
                raise ValueError('策略在弃牌次数为 0 时要求弃牌')
            hand, position, drawn = _spend_and_refill(
                hand, picks, cards, position, used)
            discards -= 1
            total_draws += drawn
            actions += 1
            continue

        score += score_selected(hand, rules, move)
        state.record(move.name, len(picks))
        plays -= 1
        hand, position, drawn = _spend_and_refill(
            hand, picks, cards, position, used)
        total_draws += drawn
        actions += 1

    return {
        'role': config.role,
        'role_name': config.name,
        'strategy': strategy,
        'seed': seed,
        'round_index': round_index,
        'target': target,
        'won': score >= target,
        'score': score,
        'plays_left': plays,
        'discards_left': discards,
        'plays_used': config.plays - plays,
        'discards_used': initial_discards - discards,
        'actions': actions,
        'spent': sum(used.values()),
        'draws': total_draws,
        'hand': hand,
    }


def simulate_round_seeded(role, strategy, seed, target, *, round_index=0):
    """Convenience wrapper that creates the deterministic round deck first."""
    return simulate_round(
        role,
        strategy,
        shuffled_deck(role, seed, round_index),
        target,
        seed=seed,
        round_index=round_index, sort_hand=True,
    )


def run_scenario(role, seed, targets, strategies, *, decks=None, shop=False, room=None):
    """Run the same role/seed/target sequence for every strategy."""
    role_config(role)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f'种子必须是整数，收到 {seed!r}')
    targets = _normalise_targets(targets)
    strategies = _resolve_strategies(strategies)
    sort_hand = decks is None
    if room is not None and (type(room) is not int or room not in ROOM_TARGETS
                             or (role != 1 and room < 6)):
        raise ValueError('房间 1–5 只有红蔷薇可用，其他角色可选房间 6–8')
    if decks is None:
        decks = [shuffled_deck(role, seed, index)
                 for index in range(len(targets))]
    else:
        decks = [tuple(d) for d in decks]
        if len(decks) != len(targets):
            raise ValueError('牌堆数量必须与目标回合数一致')

    outcomes = {}
    round_results = {}
    timings = {}
    for strategy in strategies:
        started = time.perf_counter()
        rounds = []
        state = RunState(15 if role == 1 else 5)
        for index, (target, deck) in enumerate(zip(targets, decks)):
            result = simulate_round(role, strategy, deck, target, seed=seed, round_index=index,
                                    state=state, room=room, sort_hand=sort_hand)
            rounds.append(result)
            if (room or shop) and not result['won']:
                break
            if shop and index + 1 < len(targets):
                shop_round(state, result, strategy, shelf(role, seed, index), len(targets), room)
        timings[strategy] = time.perf_counter() - started
        outcomes[strategy] = all(item['won'] for item in rounds)
        round_results[strategy] = rounds
    return {
        'role': role,
        'seed': seed,
        'targets': list(targets),
        'outcomes': outcomes,
        'round_results': round_results,
        'elapsed_seconds': timings,
    }


def benchmark(roles=ROLE_IDS, seeds=(1,), targets=None, strategies=None, *, room=None, shop=False):
    """Pairwise compare strategies over the same seeded role decks and targets."""
    roles = _normalise_roles(roles)
    seeds = _normalise_seeds(seeds)
    if room is not None:
        if targets is not None or type(room) is not int or room not in ROOM_TARGETS:
            raise ValueError('请选择房间 1 到 8 或自定义目标，不能同时设置')
        targets = ROOM_TARGETS[room]
    targets = _normalise_targets(DEFAULT_TARGETS if targets is None else targets)
    strategies = _resolve_strategies(strategies)
    for role in roles:
        role_config(role)

    summary = {
        name: {
            'runs': 0,
            'wins': 0,
            'rounds': 0,
            'round_wins': 0,
            'elapsed_seconds': 0.0,
            'total_round_score': 0,
        }
        for name in strategies
    }
    by_role = {
        str(role): {
            name: {'runs': 0, 'wins': 0}
            for name in strategies
        }
        for role in roles
    }
    outcomes = []
    total_started = time.perf_counter()

    for role in roles:
        for seed in seeds:
            scenario = run_scenario(role, seed, targets, strategies, room=room, shop=shop)
            scenario_outcomes = scenario['outcomes']
            for strategy in strategies:
                rounds = scenario['round_results'][strategy]
                elapsed = scenario['elapsed_seconds'][strategy]
                won = scenario_outcomes[strategy]
                stats = summary[strategy]
                stats['runs'] += 1
                stats['wins'] += int(won)
                stats['rounds'] += len(rounds)
                stats['round_wins'] += sum(int(item['won']) for item in rounds)
                stats['elapsed_seconds'] += elapsed
                stats['total_round_score'] += sum(item['score'] for item in rounds)
                role_stats = by_role[str(role)][strategy]
                role_stats['runs'] += 1
                role_stats['wins'] += int(won)
            outcomes.append({
                'role': role,
                'seed': seed,
                'outcomes': scenario_outcomes,
            })

    total_elapsed = time.perf_counter() - total_started
    for name in strategies:
        stats = summary[name]
        runs = stats['runs']
        rounds = stats['rounds']
        stats['success_rate'] = stats['wins'] / runs if runs else 0.0
        stats['round_success_rate'] = stats['round_wins'] / rounds if rounds else 0.0
        stats['mean_seconds'] = stats['elapsed_seconds'] / runs if runs else 0.0
        stats['mean_round_score'] = (
            stats['total_round_score'] / rounds if rounds else 0.0)

    for role_values in by_role.values():
        for stats in role_values.values():
            stats['success_rate'] = (
                stats['wins'] / stats['runs'] if stats['runs'] else 0.0)

    pairwise = []
    for index, first in enumerate(strategies):
        for second in strategies[index + 1:]:
            first_only = second_only = both_win = both_fail = 0
            for item in outcomes:
                first_won = item['outcomes'][first]
                second_won = item['outcomes'][second]
                if first_won and second_won:
                    both_win += 1
                elif first_won:
                    first_only += 1
                elif second_won:
                    second_only += 1
                else:
                    both_fail += 1
            pairwise.append({
                'a': first,
                'b': second,
                'a_only': first_only,
                'b_only': second_only,
                'both_win': both_win,
                'both_fail': both_fail,
                'reversals': first_only + second_only,
            })

    return {
        'assumptions': list(_format_assumptions(room, shop)),
        'room': room, 'shop': shop,
        'roles': list(roles),
        'seeds': list(seeds),
        'targets': list(targets),
        'strategies': list(strategies),
        'scenarios': len(outcomes),
        'elapsed_seconds': total_elapsed,
        'summary': summary,
        'by_role': by_role,
        'pairwise': pairwise,
        'outcomes': outcomes,
    }


def parse_int_list(text, *, allow_ranges, name):
    """Parse CLI integer lists such as '1-3,5' or '150,500'."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError(f'{name}不能为空')
    values = []
    for raw in text.split(','):
        token = raw.strip()
        if not token:
            continue
        if allow_ranges and '-' in token:
            parts = token.split('-')
            if len(parts) != 2 or not all(part.strip().isdigit() for part in parts):
                raise ValueError(f'无法解析{name}，收到 {token!r}')
            start, end = int(parts[0]), int(parts[1])
            if end < start:
                raise ValueError(f'{name}范围倒序，收到 {token!r}')
            if end - start > 1000:
                raise ValueError(f'{name}范围过大，收到 {token!r}')
            values.extend(range(start, end + 1))
        else:
            try:
                values.append(int(token))
            except ValueError:
                raise ValueError(f'无法解析{name}，收到 {token!r}')
    if not values:
        raise ValueError(f'{name}不能为空')
    return values


def format_report(report):
    lines = [
        f"红藤离线基准 · 角色 {report['roles']} · 种子 {report['seeds']} "
        f"· 目标 {report['targets']}",
        '模拟假设', *('  ' + item for item in report['assumptions']),
        '策略结果',
    ]
    for name in report['strategies']:
        stats = report['summary'][name]
        lines.append(
            f"  {vine_rules.STRATEGIES[name]} ({name}) · 整局通关 {stats['wins']}/{stats['runs']} "
            f"胜率 {stats['success_rate'] * 100:.1f}% · "
            f"回合 {stats['round_wins']}/{stats['rounds']} "
            f"({stats['round_success_rate'] * 100:.1f}%) · "
            f"耗时 {stats['elapsed_seconds']:.3f}s "
            f"(平均 {stats['mean_seconds']:.3f}s)")
    lines.append('配对比较（胜负反转）')
    if report['pairwise']:
        for item in report['pairwise']:
            lines.append(
                f"  {item['a']} 与 {item['b']} · "
                f"{item['a']}独胜 {item['a_only']} · "
                f"{item['b']}独胜 {item['b_only']} · "
                f"同胜 {item['both_win']} · 同负 {item['both_fail']} · "
                f"反转 {item['reversals']}")
    else:
        lines.append('  (仅一个策略，无配对)')
    lines.append('按角色统计')
    for role in report['roles']:
        details = ' · '.join(
            f"{name} {values['wins']}/{values['runs']}"
            for name, values in report['by_role'][str(role)].items())
        lines.append(f"  {vine_roles.role_policy(role).name} · {details}")
    lines.append(f"总耗时 {report['elapsed_seconds']:.3f}s")
    return '\n'.join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description='红藤秘弈离线六角色配对基准（纯标准库 + vine_rules/vine_roles）')
    parser.add_argument(
        '--roles',
        help='角色 1~6，逗号或范围，如 1,3,5-6（默认本房间所有角色）')
    parser.add_argument(
        '--seeds', default='1',
        help='整数种子，逗号或范围，如 1-3,8（默认 1）')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--room', type=int, choices=range(1, 9),
                       help='常规房间 1–8。房间 1–5 仅红蔷薇，其余角色用 6、7、8 对应 I、II、III')
    parser.add_argument('--shop', action='store_true', help='模拟简化商店并保留本局成长')
    group.add_argument(
        '--targets',
        help='每回合目标分数，逗号分隔表示多回合，如 150,500（默认 150）')
    parser.add_argument(
        '--strategies', default=','.join(DEFAULT_STRATEGIES),
        help='待比较策略，逗号分隔（默认 flush,precision）')
    parser.add_argument(
        '--json', action='store_true',
        help='输出 JSON（假设、成功率、配对胜负反转、耗时）')
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        default_roles = '1' if args.room and args.room <= 5 else '1-6'
        roles = parse_int_list(default_roles if args.roles is None else args.roles,
                               allow_ranges=True, name='角色')
        seeds = parse_int_list(args.seeds, allow_ranges=True, name='种子')
        targets = None if args.targets is None else parse_int_list(args.targets, allow_ranges=False, name='目标')
        raw_strategies = [part.strip() for part in args.strategies.split(',')
                          if part.strip()]
        if not raw_strategies:
            raise ValueError('至少需要一个策略')
        report = benchmark(
            roles=roles,
            seeds=seeds,
            targets=targets,
            strategies=raw_strategies, room=args.room, shop=args.shop,
        )
    except ValueError as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
