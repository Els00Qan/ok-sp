"""Arm definitions, isolated worker initialization, and strategy adapters."""
from collections import Counter
import hashlib
import importlib
import json
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / 'src'
SNAPSHOT_DIR = Path(__file__).resolve().parent / 'vine_ab_baseline'

_V1_PLAY_DEFAULTS = {
    'five_card_shortcut': True,
    'candidate_cap': 32,
    'stages': ((32, 99), (96, 8), (192, 4), (384, 2)),
    'stop_z': 2.5,
}
_V1_SHOP_DEFAULTS = {
    'shop_mode': 'v1',
    'shop_candidates': 4,
    'shop_decks': 12,
    'shop_beta': 0.05,
    'shop_clue_value': 0.002,
    'shop_allow_skip': False,
    'shop_slot_cost': 0.08,
    'shop_mature_weight': 0.0,
    'shop_target_scale': False,
}
_FINAL_B_CONFIG = {
    'det_solver': True,
    'rollout_v2': True,
    'five_card_shortcut': False,
    'candidate_cap': 28,
    'stages': ((32, 99), (96, 5), (192, 2)),
    'stop_z': 2.0,
    'shop_v2': True,
    'shop_mode': 'v2',
    'shop_allow_skip': True,
    'shop_decks': 16,
    'shop_candidates': 6,
    'shop_beta': 0.60,
    'shop_clue_value': 0.012,
    'shop_slot_cost': 0.12,
    'shop_mature_weight': 0.65,
    'shop_target_scale': True,
    'shop_k': 4.0,
}

ARMS = {
    'A': {
        'kind': 'legacy',
        'dir': SNAPSHOT_DIR,
        'description': 'Frozen 39eb92a precision baseline',
        'config': {},
    },
    'B0': {
        'kind': 'legacy',
        'dir': SRC_DIR,
        'description': 'Current src legacy precision sanity arm',
        'config': {},
    },
    'B1': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2: deterministic multi-play solver only',
        'config': {'det_solver': True, 'rollout_v2': False, 'shop_v2': False, **_V1_PLAY_DEFAULTS, **_V1_SHOP_DEFAULTS},
    },
    'B2': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2: solver + staged paired rollouts',
        'config': {'det_solver': True, 'rollout_v2': True, 'shop_v2': False, **_V1_PLAY_DEFAULTS, **_V1_SHOP_DEFAULTS},
    },
    'B3': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2: solver + rollouts + shop_mode v1',
        'config': {'det_solver': True, 'rollout_v2': True, 'shop_v2': True, **_V1_PLAY_DEFAULTS, **_V1_SHOP_DEFAULTS},
    },
    'B': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2 final (B4b): solver + noshortcut staged rollouts + mature-baseline shop v2',
        'config': dict(_FINAL_B_CONFIG),
    },
    'B3-noshortcut': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2 ablation: five_card_shortcut=False',
        'config': {'det_solver': True, 'rollout_v2': True, 'shop_v2': True, **_V1_PLAY_DEFAULTS, **_V1_SHOP_DEFAULTS, 'five_card_shortcut': False},
    },
    'B3-cap16': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2 ablation: candidate_cap=16',
        'config': {'det_solver': True, 'rollout_v2': True, 'shop_v2': True, **_V1_PLAY_DEFAULTS, **_V1_SHOP_DEFAULTS, 'candidate_cap': 16},
    },
    'B4': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2.1: noshortcut + tuned stages + shop_mode v2 (bundles/skip/slot-cost)',
        'config': {
            'det_solver': True,
            'rollout_v2': True,
            'five_card_shortcut': False,
            'candidate_cap': 28,
            'stages': ((32, 99), (96, 5), (192, 2)),
            'stop_z': 2.0,
            'shop_v2': True,
            'shop_mode': 'v2',
            'shop_allow_skip': True,
            'shop_decks': 16,
            'shop_candidates': 6,
            'shop_beta': 0.55,
            'shop_clue_value': 0.015,
            'shop_slot_cost': 0.08,
            'shop_mature_weight': 0.0,
            'shop_target_scale': False,
            'shop_k': 4.0,
        },
    },
    'B4b': {
        'kind': 'v2',
        'dir': SRC_DIR,
        'description': 'Precision v2.2: B4 + mature-baseline endgame valuation & target-scaled slot cost',
        'config': dict(_FINAL_B_CONFIG),
    },
}

_FORBIDDEN_PREFIXES = (
    'vine_rules',
    'vine_shop',
    'vine_roles',
    'vine_rooms',
    'vine_precision',
)

_WORKER_ADAPTER = None
_WORKER_ARM = None
_WORKER_DIGEST = None


def _strategy_files(arm_dir: Path) -> list[Path]:
    names = [
        'vine_rules.py',
        'vine_shop.py',
        'vine_roles.py',
        'vine_rooms.py',
    ]
    files = [arm_dir / name for name in names]
    files.extend(sorted(arm_dir.glob('vine_precision*.py'), key=lambda p: p.name))
    return [p for p in files if p.exists()]


def compute_arm_digest(arm: str) -> str:
    if arm not in ARMS:
        raise ValueError(f'Unknown arm: {arm!r}')
    spec = ARMS[arm]
    arm_dir = Path(spec['dir']).resolve()
    h = hashlib.sha256()
    for path in _strategy_files(arm_dir):
        raw = path.read_bytes().replace(b'\r\n', b'\n')
        h.update(path.name.encode('utf-8'))
        h.update(b'\0')
        h.update(raw)
        h.update(b'\0')
    cfg_json = json.dumps(spec['config'], sort_keys=True, separators=(',', ':'))
    h.update(spec['kind'].encode('utf-8'))
    h.update(b'\0')
    h.update(cfg_json.encode('utf-8'))
    return h.hexdigest()


class LegacyPrecisionAdapter:
    """Adapter calling frozen or current legacy `vine_rules.plan` and `rank_offers`."""

    def __init__(self, vine_rules, vine_shop, vine_precision_shop):
        self.vine_rules = vine_rules
        self.Rules = vine_rules.Rules
        self.shop_order = vine_shop.shop_order
        self.SHOP_EFFECTS = vine_shop.SHOP_EFFECTS
        self.LAGERS = set(vine_shop.LAGERS.values())
        self.rank_offers = vine_precision_shop.rank_offers

    def play(self, hand, fields, needed, plays, discards, seen, save_clues, round_target):
        _, move = self.vine_rules.plan(
            hand,
            self.Rules(**fields),
            needed,
            plays,
            discards,
            (),
            strategy='precision',
            seen=seen,
            save_clues=save_clues,
            round_target=round_target,
        )
        return move.name, move.picks

    def shop(self, view):
        prices = view['prices']
        owned = view['owned']
        role = view['role']
        difficulty = view['difficulty']
        order = self.shop_order('precision', Counter(view['played']), owned, role, difficulty)
        dirty = any(item in self.LAGERS for item in view['bought'])
        if not dirty:
            order, _ = self.rank_offers(
                order,
                prices,
                owned,
                self.SHOP_EFFECTS,
                self.Rules(**view['fields']),
                hero=role,
                round_num=view['round_index'] + 1,
                total_rounds=view['total_rounds'],
                target=view['target'],
                cap=view['cap'],
                difficulty=difficulty,
            )
        return next((name for name in order if name in prices), None)


class V2PrecisionAdapter:
    """Adapter calling `vine_precision2.plan2` and `vine_precision_build.choose_purchase`."""

    def __init__(self, vine_rules, vine_precision2, vine_precision_build, config):
        self.Rules = vine_rules.Rules
        self.plan2 = vine_precision2.plan2
        self.choose_purchase = vine_precision_build.choose_purchase
        self.config = config

    def play(self, hand, fields, needed, plays, discards, seen, save_clues, round_target):
        _, move = self.plan2(
            hand,
            self.Rules(**fields),
            needed,
            plays,
            discards,
            (),
            seen=seen,
            save_clues=save_clues,
            round_target=round_target,
            config=self.config,
        )
        return move.name, move.picks

    def shop(self, view):
        choice, _ = self.choose_purchase(view, self.config)
        return choice


def _is_inside(path_str: str, directory: Path) -> bool:
    p = Path(path_str).resolve()
    d = directory.resolve()
    return p == d or d in p.parents


def init_worker(arm: str):
    """Initialize an isolated worker process for one arm."""
    global _WORKER_ADAPTER, _WORKER_ARM, _WORKER_DIGEST
    if arm not in ARMS:
        raise ValueError(f'Unknown arm: {arm!r}')
    spec = ARMS[arm]
    arm_dir = Path(spec['dir']).resolve()
    excluded = {SRC_DIR.resolve(), SNAPSHOT_DIR.resolve()}

    cleaned = []
    for entry in sys.path:
        try:
            resolved = Path(entry or '.').resolve()
        except OSError:
            cleaned.append(entry)
            continue
        if resolved not in excluded:
            cleaned.append(entry)
    sys.path[:] = [str(arm_dir)] + cleaned

    loaded_forbidden = [
        mod_name for mod_name in sys.modules
        if mod_name == 'vine_rules' or mod_name.startswith(_FORBIDDEN_PREFIXES)
    ]
    assert not loaded_forbidden, f'Strategy modules already loaded before init_worker: {loaded_forbidden}'

    vine_rules = importlib.import_module('vine_rules')
    assert vine_rules.__file__ is not None and _is_inside(vine_rules.__file__, arm_dir), (
        f'vine_rules loaded from {vine_rules.__file__}, expected inside {arm_dir}'
    )

    if spec['kind'] == 'legacy':
        vine_shop = importlib.import_module('vine_shop')
        vine_precision_shop = importlib.import_module('vine_precision_shop')
        assert _is_inside(vine_shop.__file__, arm_dir)
        assert _is_inside(vine_precision_shop.__file__, arm_dir)
        _WORKER_ADAPTER = LegacyPrecisionAdapter(vine_rules, vine_shop, vine_precision_shop)
    elif spec['kind'] == 'v2':
        vine_precision2 = importlib.import_module('vine_precision2')
        assert _is_inside(vine_precision2.__file__, arm_dir)
        cfg = vine_precision2.PrecisionConfig(**spec['config'])
        if cfg.shop_v2:
            vine_precision_build = importlib.import_module('vine_precision_build')
            assert _is_inside(vine_precision_build.__file__, arm_dir)
        else:
            vine_shop = importlib.import_module('vine_shop')
            vine_precision_shop = importlib.import_module('vine_precision_shop')
            legacy_shop = LegacyPrecisionAdapter(vine_rules, vine_shop, vine_precision_shop)

            class _LegacyShopStub:
                @staticmethod
                def choose_purchase(view, _cfg):
                    return legacy_shop.shop(view), 'legacy_shop'

            vine_precision_build = _LegacyShopStub
        _WORKER_ADAPTER = V2PrecisionAdapter(vine_rules, vine_precision2, vine_precision_build, cfg)
    else:
        raise ValueError(f'Unknown arm kind: {spec["kind"]!r}')

    _WORKER_ARM = arm
    _WORKER_DIGEST = compute_arm_digest(arm)


def run_task_in_worker(task: tuple):
    """Execute one (exp, room, role, seed, trace) tuple using the worker's initialized adapter."""
    from tools import vine_ab_env

    exp, room, role, seed, trace = task
    return vine_ab_env.run_game(
        _WORKER_ADAPTER,
        room,
        role,
        seed,
        exp=exp,
        arm=_WORKER_ARM,
        arm_digest=_WORKER_DIGEST,
        trace=trace,
    )
