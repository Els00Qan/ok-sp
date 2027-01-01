"""Frozen paired evaluation environment for 红藤秘弈.

Loads the baseline scoring rules (`vine_rules.py`) and room targets
(`vine_rooms.py`) from `tools/vine_ab_baseline/` under private module aliases
so strategy modules can never interfere with environment scoring.
"""
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import importlib.util
from pathlib import Path
import random
import sys
import time
import traceback

BASELINE_DIR = Path(__file__).resolve().parent / 'vine_ab_baseline'


def _load_alias(alias: str, path: Path):
    if alias in sys.modules:
        return sys.modules[alias]
    spec = importlib.util.spec_from_file_location(alias, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load {alias} from {path}')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[alias] = mod
    spec.loader.exec_module(mod)
    return mod


vine_env_rules = _load_alias('vine_env_rules', BASELINE_DIR / 'vine_rules.py')
vine_env_rooms = _load_alias('vine_env_rooms', BASELINE_DIR / 'vine_rooms.py')

ROOM_TARGETS = vine_env_rooms.ROOM_TARGETS
BASE = vine_env_rules.BASE
DECK = vine_env_rules.DECK
FACE_CARDS = vine_env_rules.FACE_CARDS
RANKS = vine_env_rules.RANKS

ROLE_IDS = (1, 2, 3, 4, 5, 6)
ROLE_NAMES = {
    1: '红蔷薇',
    2: '阿芙',
    3: '劳伦',
    4: '边沁',
    5: '尔阁',
    6: '库拉蒂',
}
SAVE_CLUES_ROLES = frozenset({4})
BASE_PLAYS = 4
BASE_DISCARDS = 3
BASE_HAND_SIZE = 8
HAND_SIZE_BY_ROLE = {5: 10}
PLAYS_BY_ROLE = {2: BASE_PLAYS - 1}
CAP_BY_ROLE = {2: 6, 5: 4}

# Copied verbatim from snapshot tools/vine_benchmark.py (39eb92a).
COST = {
    '孤行之冠': 8, '三位之冠': 4, '同心拉格': 3, '五月拉格': 3, '烟熏拉格': 3, '双料拉格': 3,
    '承继之冠': 4, '赋权': 3, '血亲之冠': 4, '生息': 2, '节俭': 5, '偶数至上': 6,
    '趋光': 2, '长风之冠': 5, '同谋': 4, '三花拉格': 3,
    '双射之冠': 5, '饱和集': 7, '首秀': 5, '众者之冠': 4, '流淌之冠': 4, '四彩拉格': 3,
    '琥珀拉格': 3, '孤独拉格': 3,
    '穷途之冠': 5, '镜中之冠': 5, '偶合之冠': 4, '节律之冠': 5, '完美拉格': 3,
    '储君之冠': 5, '安可': 6, '公信之冠': 6,
    '同盟': 7, '挑剔': 7, '同乐之冠': 4, '金月之冠': 8, '霜雪之冠': 5, '血蔷之冠': 5,
    '二进之冠': 4, '苦修': 10, '加冕': 8, '辐射': 3, '上流阶层': 4, '孪生之冠': 3, '双子之冠': 3,
    '最后一战': 11, '顺与从': 8, '跳跃': 7, '奇数至上': 10, '特权': 4, '默契之冠': 9,
    '高等教育': 5, '笼络': 5, '偏爱之冠': 7, '弃子之冠': 3, '互斥集': 3, '奇巧之冠': 4,
    '白银生长': 6, '全成就者': 10, '守财奴': 6, '强盗': 6, '蛰伏者': 7, '亲与爱': 99,
}

SHOP_EFFECTS = {
    '同盟': 'alliance', '挑剔': 'extra_draw', '同乐之冠': 'flush_mult',
    '金月之冠': 'gold_moon', '霜雪之冠': 'snow', '血蔷之冠': 'rose_bonus',
    '储君之冠': 'heir', '安可': 'encore', '公信之冠': 'trust',
    '穷途之冠': 'spare', '镜中之冠': 'two_pair_mult', '偶合之冠': 'even_mult', '节律之冠': 'rhythm',
    '双射之冠': 'pair_mult', '饱和集': 'five_mult', '首秀': 'debut', '众者之冠': 'triple_mult', '流淌之冠': 'run_mult',
    '三位之冠': 'crown', '承继之冠': 'chain', '血亲之冠': 'blood',
    '偶数至上': 'even', '节俭': 'saving', '同谋': 'partners', '长风之冠': 'wind',
    '二进之冠': 'two_in', '加冕': 'coronation', '上流阶层': 'elite',
    '孪生之冠': 'twin', '双子之冠': 'pairs_plus', '最后一战': 'last_stand',
    '顺与从': 'straight_x3', '奇数至上': 'odd', '默契之冠': 'rapport',
    '亲与爱': 'love_flush', '互斥集': 'mutual', '苦修': 'kuxiu', '辐射': 'radiate',
    '跳跃': 'jump', '特权': 'hand_limit', '高等教育': 'education', '笼络': 'networking',
    '偏爱之冠': 'preferred', '弃子之冠': 'discard_child', '奇巧之冠': 'odd_chips',
    '白银生长': 'income', '全成就者': 'achiever', '守财奴': 'miser', '强盗': 'robber',
    '蛰伏者': 'dormant', '孤行之冠': 'orphan',
}

LAGERS = {
    '族中秘闻': '完美拉格', '同族': '同心拉格', '三二互证': '烟熏拉格', '四家族': '四彩拉格',
    '连环': '五月拉格', '三方': '三花拉格', '双发': '双料拉格', '成对': '琥珀拉格', '散证': '孤独拉格',
}

LAGER_PATTERNS = {
    '完美拉格': '族中秘闻', '同心拉格': '同族', '烟熏拉格': '三二互证', '四彩拉格': '四家族',
    '五月拉格': '连环', '三花拉格': '三方', '双料拉格': '双发', '琥珀拉格': '成对', '孤独拉格': '散证',
}

LEVEL_GAIN = {
    '族中秘闻': (40, 5), '四家族': (40, 4), '三二互证': (25, 3),
    '同族': (15, 3), '连环': (30, 3), '三方': (20, 2), '双发': (20, 2),
    '成对': (15, 2), '散证': (10, 2),
}

INFORMANTS = (
    '同盟', '同乐之冠', '金月之冠', '霜雪之冠', '血蔷之冠', '储君之冠', '安可', '公信之冠',
    '穷途之冠', '镜中之冠', '偶合之冠', '节律之冠', '双射之冠', '饱和集', '首秀', '众者之冠',
    '流淌之冠', '三位之冠', '承继之冠', '血亲之冠', '偶数至上', '节俭', '同谋', '长风之冠',
    '二进之冠', '加冕', '上流阶层', '孪生之冠', '双子之冠', '最后一战', '顺与从', '奇数至上',
    '默契之冠', '互斥集', '弃子之冠', '孤行之冠',
)


class IllegalAction(ValueError):
    """Raised when a strategy returns an illegal play, discard, or purchase."""


def compute_env_digest() -> str:
    h = hashlib.sha256()
    for path in (
        Path(__file__).resolve(),
        BASELINE_DIR / 'vine_rules.py',
        BASELINE_DIR / 'vine_rooms.py',
    ):
        raw = path.read_bytes().replace(b'\r\n', b'\n')
        h.update(path.name.encode('utf-8'))
        h.update(b'\0')
        h.update(raw)
        h.update(b'\0')
    return h.hexdigest()


ENV_DIGEST = compute_env_digest()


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


def role_deck(role):
    _validate_role(role)
    if role == 3:
        return tuple(card for card in DECK if card not in FACE_CARDS)
    if role == 6:
        return tuple(rank + suit for rank in RANKS for suit in 'YG' for _ in range(2))
    return DECK


def role_config(role):
    _validate_role(role)
    return RoleConfig(
        role=role,
        name=ROLE_NAMES[role],
        hand_size=HAND_SIZE_BY_ROLE.get(role, BASE_HAND_SIZE),
        plays=PLAYS_BY_ROLE.get(role, BASE_PLAYS),
        discards=BASE_DISCARDS,
        deck=role_deck(role),
        moon_feather=role == 6,
        save_clues=role in SAVE_CLUES_ROLES,
    )


def shuffled_deck(role, seed, round_index=0):
    _validate_role(role)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError(f'种子必须是整数，收到 {seed!r}')
    if isinstance(round_index, bool) or not isinstance(round_index, int) or round_index < 0:
        raise ValueError(f'回合序号必须是非负整数，收到 {round_index!r}')
    deck = list(role_deck(role))
    rng = random.Random(f'vine-benchmark:{seed}:{role}:{round_index}')
    rng.shuffle(deck)
    return deck


def shelf(role, seed, index):
    rng = random.Random(f'vine-shop:{seed}:{role}:{index}')
    return (*rng.sample(INFORMANTS, 3), rng.choice(tuple(LAGERS.values())))


def _seen_for(config, hand, used):
    if config.moon_feather:
        return used + Counter(hand)
    seen = set(used) | set(hand)
    if config.role == 3:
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
    return new_hand, position, drawn


def validate_picks(hand, picks):
    if not isinstance(picks, (tuple, list)):
        raise IllegalAction(f'动作槽位必须是序列，收到 {type(picks).__name__}')
    picks = tuple(picks)
    if not 1 <= len(picks) <= 5:
        raise IllegalAction(f'动作必须选择 1~5 张牌，收到 {len(picks)}')
    if len(set(picks)) != len(picks):
        raise IllegalAction('动作不能重复选择同一槽位')
    for index in picks:
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(hand):
            raise IllegalAction(f'动作槽位越界，收到 {index!r}')
    return picks


def score_selected(hand, env_rules_obj, name, picks):
    """Recalculate actual score from selected slots using frozen env rules."""
    if name == '弃牌':
        validate_picks(hand, picks)
        return 0
    picks = validate_picks(hand, picks)
    mixed = vine_env_rules._cycle(hand, picks, env_rules_obj)
    if mixed is not None:
        return mixed.score
    selected = tuple(hand[index] for index in picks)
    actual_name = vine_env_rules.pattern(selected, 'alliance' in env_rules_obj.informants)
    if actual_name is None:
        raise IllegalAction('所选牌面无法计分')
    return env_rules_obj.score(actual_name, selected, picks)


@dataclass
class RunState:
    clues: int
    owned: list = field(default_factory=list)
    played: Counter = field(default_factory=Counter)
    levels: dict = field(default_factory=dict)
    upgrades: int = 0
    rhythm: int = 0
    unscored: int = 0

    def rule_fields(self, config, plays, discards):
        return {
            'levels': {k: tuple(v) for k, v in self.levels.items()},
            'informants': tuple(SHOP_EFFECTS[name] for name in self.owned),
            'discards': discards,
            'last_play': plays == 1,
            'rhythm_runs': self.rhythm,
            'upgrades': self.upgrades,
            'unscored': self.unscored,
            'moon_feather': config.moon_feather,
        }

    def env_rules(self, config, plays, discards):
        return vine_env_rules.Rules(**self.rule_fields(config, plays, discards))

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
            self.levels[kind] = (chips + a, mult + b)
            self.upgrades += 1
        else:
            self.owned.append(name)


def _record_slowest(slowest, kind, round_num, ms):
    slowest.append({'kind': kind, 'round': round_num, 'ms': round(ms, 3)})
    slowest.sort(key=lambda item: -item['ms'])
    if len(slowest) > 3:
        del slowest[3:]


def run_game(adapter, room, role, seed, *, exp='', arm='', arm_digest='',
             trace=False, game_timeout=1800.0):
    """Run one complete room campaign for (room, role, seed) against adapter."""
    if type(room) is not int or room not in ROOM_TARGETS or (role != 1 and room < 6):
        raise ValueError(f'非法房间/角色组合: room={room!r}, role={role!r}')
    config = role_config(role)
    targets = ROOM_TARGETS[room]
    total_rounds = len(targets)
    cap = CAP_BY_ROLE.get(role, 5)
    difficulty = room - (1 if role == 1 else 6)

    state = RunState(15 if role == 1 else 5)
    rounds_out = []
    trace_steps = [] if trace else None
    t_play = []
    t_shop = []
    slowest = []
    total_plays_used = 0
    total_discards_used = 0
    total_actions = 0
    fail_round = None
    error = None
    started = time.perf_counter()

    try:
        for round_index, target in enumerate(targets):
            round_num = round_index + 1
            deck = shuffled_deck(role, seed, round_index)
            hand = list(deck[:config.hand_size])
            position = config.hand_size
            used = Counter()
            score = 0
            plays = config.plays
            initial_discards = 4 if room <= 6 else config.discards
            discards = initial_discards
            actions = 0

            while plays > 0 and score < target and hand:
                if time.perf_counter() - started > game_timeout:
                    raise TimeoutError(f'Game exceeded {game_timeout}s at round {round_num}')
                hand.sort(key=vine_env_rules.display_key)
                fields = state.rule_fields(config, plays, discards)
                env_rules_obj = state.env_rules(config, plays, discards)
                seen = _seen_for(config, hand, used)
                needed = target - score

                t0 = time.perf_counter()
                name, picks = adapter.play(
                    tuple(hand), fields, needed, plays, discards,
                    seen, config.save_clues, target,
                )
                ms = (time.perf_counter() - t0) * 1000.0
                t_play.append(round(ms, 3))
                _record_slowest(slowest, 'play', round_num, ms)

                if not isinstance(name, str):
                    raise IllegalAction(f'动作名称必须是字符串，收到 {name!r}')
                picks = validate_picks(hand, picks)
                if name == '弃牌':
                    if discards <= 0:
                        raise IllegalAction('策略在弃牌次数为 0 时要求弃牌')
                    if trace_steps is not None:
                        trace_steps.append({
                            'kind': 'play',
                            'round': round_num,
                            'hand': list(hand),
                            'needed': needed,
                            'plays': plays,
                            'discards': discards,
                            'name': name,
                            'picks': list(picks),
                            'scored': 0,
                        })
                    hand, position, _ = _spend_and_refill(hand, picks, deck, position, used)
                    discards -= 1
                    actions += 1
                    continue

                if name not in BASE:
                    raise IllegalAction(f'主实验不允许非计分动作 {name!r}')
                scored = score_selected(hand, env_rules_obj, name, picks)
                if trace_steps is not None:
                    trace_steps.append({
                        'kind': 'play',
                        'round': round_num,
                        'hand': list(hand),
                        'needed': needed,
                        'plays': plays,
                        'discards': discards,
                        'name': name,
                        'picks': list(picks),
                        'scored': scored,
                    })
                score += scored
                state.record(name, len(picks))
                plays -= 1
                hand, position, _ = _spend_and_refill(hand, picks, deck, position, used)
                actions += 1

            plays_used = config.plays - plays
            discards_used = initial_discards - discards
            total_plays_used += plays_used
            total_discards_used += discards_used
            total_actions += actions
            won_round = score >= target

            bought = []
            if won_round and round_index + 1 < total_rounds:
                if role == 4:
                    state.clues += plays + discards
                else:
                    state.clues += 4 if room in (1, 2, 3) else 3
                offers = shelf(role, seed, round_index)
                for _ in range(4):
                    if time.perf_counter() - started > game_timeout:
                        raise TimeoutError(f'Game exceeded {game_timeout}s in shop {round_num}')
                    prices = {
                        item: COST[item]
                        for item in offers
                        if item not in state.owned
                        and item not in bought
                        and 1 <= COST[item] <= min(18, state.clues)
                        and (item in LAGER_PATTERNS or len(state.owned) < cap)
                    }
                    if not prices:
                        break
                    view = {
                        'role': role,
                        'room': room,
                        'difficulty': difficulty,
                        'round_index': round_index,
                        'total_rounds': total_rounds,
                        'target': target,
                        'offers': offers,
                        'prices': prices,
                        'clues': state.clues,
                        'owned': list(state.owned),
                        'bought': list(bought),
                        'played': dict(state.played),
                        'levels': {k: tuple(v) for k, v in state.levels.items()},
                        'upgrades': state.upgrades,
                        'rhythm': state.rhythm,
                        'unscored': state.unscored,
                        'cap': cap,
                        'fields': state.rule_fields(config, config.plays, config.discards),
                        'plays_left': plays,
                        'discards_left': discards,
                    }
                    t0 = time.perf_counter()
                    choice = adapter.shop(view)
                    ms = (time.perf_counter() - t0) * 1000.0
                    t_shop.append(round(ms, 3))
                    _record_slowest(slowest, 'shop', round_num, ms)
                    if choice is None:
                        break
                    if choice not in prices:
                        raise IllegalAction(f'商店选择非法或买不起: {choice!r}')
                    state.buy(choice)
                    bought.append(choice)
                if trace_steps is not None:
                    trace_steps.append({
                        'kind': 'shop',
                        'round': round_num,
                        'offers': list(offers),
                        'bought': list(bought),
                        'clues': state.clues,
                    })

            rounds_out.append({
                'target': target,
                'score': score,
                'won': won_round,
                'plays_used': plays_used,
                'discards_used': discards_used,
                'actions': actions,
                'bought': bought,
                'clues': state.clues,
            })
            if not won_round:
                fail_round = round_num
                break
    except TimeoutError as exc:
        error = {'kind': 'timeout', 'message': str(exc), 'traceback': traceback.format_exc()}
    except IllegalAction as exc:
        error = {'kind': 'illegal_action', 'message': str(exc), 'traceback': traceback.format_exc()}
    except Exception as exc:
        error = {'kind': 'exception', 'message': str(exc), 'traceback': traceback.format_exc()}

    elapsed = round(time.perf_counter() - started, 4)
    rounds_passed = sum(1 for item in rounds_out if item['won'])
    won_game = (error is None) and (rounds_passed == total_rounds)

    record = {
        'exp': exp,
        'arm': arm,
        'arm_digest': arm_digest,
        'env_digest': ENV_DIGEST,
        'room': room,
        'role': role,
        'seed': seed,
        'won': won_game,
        'rounds_total': total_rounds,
        'rounds_passed': rounds_passed,
        'fail_round': fail_round,
        'rounds': rounds_out,
        'owned': list(state.owned),
        'levels': {k: list(v) for k, v in state.levels.items()},
        'clues_left': state.clues,
        'plays_used': total_plays_used,
        'discards_used': total_discards_used,
        'actions': total_actions,
        'elapsed': elapsed,
        't_play': t_play,
        't_shop': t_shop,
        'slowest': slowest,
        'error': error,
    }
    if trace_steps is not None:
        record['trace'] = trace_steps
    return record
