"""Enhanced precision planner (智能精算 v2)."""
from dataclasses import asdict, dataclass, replace
import hashlib
from itertools import combinations
import json

from vine_precision_end import final_redraw
from vine_precision_finish import bonus_plays, finish_two
from vine_precision_solve import is_certain, solve_visible
from vine_rules import (
    POINTS,
    Choice,
    _choices,
    _finish,
    _flush_draws,
    _forecast,
    _redraw_dominated,
    _seal_finish,
    best,
    mark_key,
    transmute,
)


@dataclass(frozen=True)
class PrecisionConfig:
    det_solver: bool = True
    solver_budget: int = 300_000
    rollout_v2: bool = True
    five_card_shortcut: bool = False
    candidate_cap: int = 28
    stages: tuple = ((32, 99), (96, 5), (192, 2))
    stop_z: float = 2.0
    shop_v2: bool = True
    shop_candidates: int = 6
    shop_decks: int = 16
    shop_horizon: int = 3
    shop_weights: tuple = (1.0, 0.5, 0.25)
    shop_k: float = 4.0
    shop_beta: float = 0.60
    shop_clue_value: float = 0.012
    shop_delta: float = 0.01
    shop_allow_skip: bool = True
    shop_skip_margin: float = 0.02
    shop_mode: str = 'v2'
    shop_slot_cost: float = 0.12
    shop_mature_weight: float = 0.65
    shop_target_scale: bool = True


DEFAULT_CONFIG = PrecisionConfig()


def config_digest(config: PrecisionConfig = DEFAULT_CONFIG) -> str:
    payload = json.dumps(asdict(config), sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _precision_move2(
    cards,
    rules,
    moves,
    needed,
    plays,
    discards,
    stamps,
    seen,
    save_clues,
    progress,
    config,
    *,
    skip_finish_fallback: bool = False,
):
    top = moves[0]
    if plays == 1:
        if not discards:
            return '', top
        if discards == 1:
            drop = final_redraw(cards, rules, needed, seen, progress=progress)
            if drop is not None:
                return '', drop
        if _redraw_dominated(rules, top.score, needed, stamps):
            return '', replace(top, reason='保留弃牌次数加成')
    else:
        if not skip_finish_fallback:
            first = (
                finish_two(cards, rules, needed, progress=progress)
                if plays == 2
                else _finish(moves, needed, 2)
            )
            if first:
                return '', first
        if stamps:
            line = _seal_finish(cards, rules, needed, plays, stamps)
            if line:
                return line

        if (
            config.five_card_shortcut
            and len(top.picks) == 5
            and top.score * (plays + int(plays > 2)) >= needed
            and 'last_stand' not in rules.informants
        ):
            return '', replace(top, reason='保留弃牌次数，先打成型牌')

    if config.rollout_v2:
        from vine_precision_rollout import forecast2

        move = forecast2(
            cards,
            rules,
            moves,
            needed,
            plays,
            discards,
            seen,
            save_clues=save_clues,
            progress=progress,
            config=config,
        )
    else:
        move = _forecast(
            cards,
            rules,
            moves,
            needed,
            plays,
            discards,
            seen,
            _flush_draws(cards, rules, seen),
            full=True,
            save_clues=save_clues,
            progress=progress,
            precision=True,
            highscore=True,
        )
    if move.name == '弃牌' and not move.reason:
        move = replace(move, reason='模拟补牌后比较达标机会')
    return '', move


def plan2(
    cards,
    rules,
    needed,
    plays,
    discards,
    stamps=(),
    *,
    seen=(),
    save_clues=False,
    round_target=None,
    progress=None,
    config: PrecisionConfig = DEFAULT_CONFIG,
):
    """Enhanced precision planner; falls back to legacy logic per config flags."""
    if progress:
        progress(0, 1)
    rules = replace(rules, discards=discards, last_play=plays == 1)
    moves = _choices(cards, rules)
    play = moves[0]
    if play.score < needed and (
        'orphan' in rules.informants or 'discard_child' in rules.informants
    ):
        bonus = max(bonus_plays(cards, rules), key=lambda m: m.score, default=None)
        if bonus and bonus.score > play.score and (plays == 1 or bonus.score >= needed):
            play = bonus
            moves.insert(0, play)
    if round_target is None:
        round_target = needed
    if play.score >= needed:
        return '', play

    skip_finish_fallback = False
    if config.det_solver and plays > 1 and is_certain(cards, rules):
        solved = solve_visible(
            cards,
            rules,
            needed,
            plays,
            budget=config.solver_budget,
            progress=progress,
        )
        if solved and solved.first is not None:
            parts = ' + '.join(str(step.score) for step in solved.steps)
            reason = f'确定路径 · {parts} = {solved.total} ≥ {needed}'
            return '', replace(solved.first, reason=reason)
        if solved is None:
            skip_finish_fallback = True

    for item, suit in (('rose', 'R'), ('moon', 'Y')):
        if item not in stamps:
            continue
        turn = transmute(cards, rules, needed, suit)
        if turn:
            return item, turn
    if not rules.marks:
        for item, n in [('quill', 2), ('gift', 1)]:
            if item not in stamps:
                continue
            plans = []
            for idx in combinations(range(len(cards)), n):
                stamped = replace(rules, marks={mark_key(cards, i): item for i in idx})
                turn = best(cards, stamped)
                if turn.score >= needed and set(idx) <= set(turn.picks):
                    plans.append((turn.score, idx))
            if plans:
                score, idx = max(
                    plans,
                    key=lambda p: (p[0], sum(POINTS[cards[i][0]] for i in p[1])),
                )
                return item, Choice('印记', idx, score)

    return _precision_move2(
        cards,
        rules,
        moves,
        needed,
        plays,
        discards,
        stamps,
        seen,
        save_clues,
        progress,
        config,
        skip_finish_fallback=skip_finish_fallback,
    )
