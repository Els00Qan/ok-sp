"""Tests for precision v2 deterministic visible-card solver and plan2."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
import random
import subprocess
import sys
from unittest import TestCase

import vine_rules as vr
from vine_precision2 import PrecisionConfig, plan2
from vine_precision_shop import SUPPORTED_EFFECTS
from vine_precision_solve import solve_visible
from vine_rules import DECK, Rules, display_key
from tools import vine_ab_env
from tests.vine_oracle import oracle_can_win


def _replay_play_only(hand, deck_tail, rules, start_score, target, plays, used_init, *, config):
    hand = list(sorted(hand, key=display_key))
    used = Counter(used_init)
    pos = 0
    score = start_score
    first_choice = None
    actions = []
    cur_rules = rules
    while plays > 0 and score < target and hand:
        hand.sort(key=display_key)
        seen = set(used) | set(hand)
        key, move = plan2(
            tuple(hand),
            cur_rules,
            target - score,
            plays,
            0,
            (),
            seen=seen,
            round_target=target,
            config=config,
        )
        assert key == '', f'Unexpected seal key {key}'
        if first_choice is None:
            first_choice = move
        env_rules = vine_ab_env.vine_env_rules.Rules(
            levels=dict(cur_rules.levels),
            informants=tuple(cur_rules.informants),
            discards=0,
            marks=dict(cur_rules.marks),
            rhythm_runs=cur_rules.rhythm_runs,
            upgrades=cur_rules.upgrades,
            last_play=(plays == 1),
            unscored=cur_rules.unscored,
            moon_feather=cur_rules.moon_feather,
            cunning=cur_rules.cunning,
        )
        scored = vine_ab_env.score_selected(hand, env_rules, move.name, move.picks)
        score += scored
        actions.append((move.name, move.picks, scored))
        r_inc = int('rhythm' in cur_rules.informants and move.name in ('连环', '族中秘闻'))
        u_inc = 4 if ('orphan' in cur_rules.informants and move.name == '散证' and len(move.picks) == 5) else 0
        cur_rules = replace(
            cur_rules,
            rhythm_runs=cur_rules.rhythm_runs + r_inc,
            unscored=cur_rules.unscored + u_inc,
        )
        pick_set = set(move.picks)
        for idx in sorted(pick_set):
            used[hand[idx]] += 1
        new_hand = []
        for idx, card in enumerate(hand):
            if idx not in pick_set:
                new_hand.append(card)
            elif pos < len(deck_tail):
                new_hand.append(deck_tail[pos])
                pos += 1
        hand = new_hand
        plays -= 1
    return score, first_choice, actions


class KnownScoreTests(TestCase):
    def test_hand_computed_scores(self):
        rules = Rules()
        env_rules = vine_ab_env.vine_env_rules.Rules()
        cases = [
            ('成对', ('KY', 'KG'), (0, 1), 100),
            ('成对', ('QY', 'QB'), (0, 1), 100),
            ('成对', ('5R', '5G'), (0, 1), 80),
            ('双发', ('KY', 'KG', '5R', '5G'), (0, 1, 2, 3), 140),
        ]
        for name, cards, picks, expected in cases:
            with self.subTest(name=name, cards=cards):
                self.assertEqual(rules.score(name, cards, picks), expected)
                self.assertEqual(vine_ab_env.score_selected(cards, env_rules, name, picks), expected)


class RegressionSection21Tests(TestCase):
    HAND = tuple('KY KG QY QB TY 5R 5G 4R'.split())
    USED = tuple('JB AG 7B 2R 9B 6R 4G 9Y 3Y 8Y 4B JR TR'.split())
    PREFIX = tuple('5B AR JY 9G 6B KR 2B 5Y 7G 3R'.split())

    def test_baseline_a_fails_280_in_snapshot(self):
        snap_dir = Path(__file__).resolve().parents[1] / 'tools' / 'vine_ab_baseline'
        script = (
            "import sys; sys.path.insert(0, sys.argv[1]);"
            "import vine_rules as vr;"
            "hand = tuple(sorted('KY KG QY QB TY 5R 5G 4R'.split(), key=vr.display_key));"
            "seen = set('JB AG 7B 2R 9B 6R 4G 9Y 3Y 8Y 4B JR TR'.split()) | set(hand);"
            "k, m = vr.plan(hand, vr.Rules(discards=0), 280, 3, 0, (), strategy='precision', seen=seen, round_target=300);"
            "print(m.picks); assert m.picks == (0, 1, 5, 6, 7), m"
        )
        res = subprocess.run([sys.executable, '-c', script, str(snap_dir)], check=True, capture_output=True, text=True)
        self.assertIn('(0, 1, 5, 6, 7)', res.stdout)

        # Replay baseline picks (0, 1, 5, 6, 7) on the prefix -> 140 + 100 + 20 = 260 (+20 = 280).
        rem = [c for c in DECK if c not in self.HAND and c not in self.USED and c not in self.PREFIX]
        deck_tail = list(self.PREFIX) + rem
        hand = list(self.HAND)
        pos = 0
        env_rules = vine_ab_env.vine_env_rules.Rules()
        total = 20
        for picks in ((0, 1, 5, 6, 7), None, None):
            hand.sort(key=display_key)
            if picks is None:
                # Replicate baseline precision choice after draw
                script_step = (
                    "import json, sys; sys.path.insert(0, sys.argv[1]);"
                    "import vine_rules as vr;"
                    "hand = tuple(json.loads(sys.argv[2]));"
                    "seen = set(json.loads(sys.argv[3]));"
                    "needed = int(sys.argv[4]); plays = int(sys.argv[5]);"
                    "_, m = vr.plan(hand, vr.Rules(discards=0), needed, plays, 0, (), strategy='precision', seen=seen, round_target=300);"
                    "print(json.dumps(list(m.picks)))"
                )
                seen = set(self.USED) | set(hand)
                if pos > 0:
                    pass
                out = subprocess.check_output(
                    [sys.executable, '-c', script_step, str(snap_dir),
                     '["' + '","'.join(hand) + '"]',
                     '["' + '","'.join(sorted(seen)) + '"]',
                     str(300 - total), str(3 - (1 if pos == 5 else 2))],
                    text=True,
                )
                picks = tuple(int(x) for x in out.strip('[] \n\r').split(','))
            sc = vine_ab_env.score_selected(hand, env_rules, '成对', picks)
            total += sc
            pick_set = set(picks)
            new_hand = []
            for idx, c in enumerate(hand):
                if idx not in pick_set:
                    new_hand.append(c)
                else:
                    new_hand.append(deck_tail[pos])
                    pos += 1
            hand = new_hand
        self.assertEqual(total, 280)

    def test_v2_wins_and_is_invariant_to_hidden_tail(self):
        cfg = PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False)
        rem = [c for c in DECK if c not in self.HAND and c not in self.USED and c not in self.PREFIX]
        first_picks = None
        for seed in (1, 2, 3):
            tail_rem = list(rem)
            random.Random(seed).shuffle(tail_rem)
            deck_tail = list(self.PREFIX) + tail_rem
            final_score, first, actions = _replay_play_only(
                self.HAND, deck_tail, Rules(discards=0), 20, 300, 3, self.USED, config=cfg
            )
            self.assertGreaterEqual(final_score, 300, actions)
            self.assertEqual(first.name, '成对')
            self.assertEqual(len(first.picks), 2)
            self.assertEqual({self.HAND[i][0] for i in first.picks}, {self.HAND[first.picks[0]][0]})
            self.assertIn(self.HAND[first.picks[0]][0], ('K', 'Q', '5'))
            if first_picks is None:
                first_picks = first.picks
            else:
                self.assertEqual(first.picks, first_picks)


class SolverScenariosTests(TestCase):
    def test_four_plays_visible_finish(self):
        # 4 disjoint pairs: AA (52*2=104), KK (100), QQ (100), JJ (100) -> 404.
        # Double pairs AK/QJ would block using 4 separate pairs if needed, or let's pick ranks:
        # 4 pairs of 8,7,6,5? 88=92, 77=88, 66=84, 55=80 -> 344 in 4 plays, while any two-pair is
        # 8877 = (40+16+14)*2 = 140 < 92+88 = 180! Wait: 344 > 140+84+80=304. Target 340 forces 4 separate pairs!
        hand = tuple(sorted('8Y 8G 7R 7B 6Y 6G 5R 5B'.split(), key=display_key))
        cfg = PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False)
        rem = [c for c in DECK if c not in hand]
        score, first, actions = _replay_play_only(hand, rem, Rules(discards=0), 0, 340, 4, (), config=cfg)
        self.assertGreaterEqual(score, 340, actions)
        self.assertEqual(len(first.picks), 2)

    def test_last_stand_saves_big_hand_for_final_play(self):
        # Hand: 3 pairs (KK, 55, 22). Needed = 445 with plays=3 and last_stand.
        # Saving KK for last gives 55 (80) + 22 (68) + KK*3 (300) = 448 >= 445.
        # Playing KK first + 9R + 5522*3 gives 100 + 19 + 324 = 443 < 445.
        hand = tuple(sorted('KY KG 5R 5G 2Y 2B 9R 4G'.split(), key=display_key))
        rules = Rules(informants=('last_stand',), discards=0)
        cfg = PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False)
        rem = [c for c in DECK if c not in hand]
        score, first, actions = _replay_play_only(hand, rem, rules, 0, 445, 3, (), config=cfg)
        self.assertGreaterEqual(score, 445, actions)
        self.assertNotEqual({hand[i][0] for i in first.picks}, {'K'})

    def test_moon_feather_duplicate_faces(self):
        # Two identical KY, two identical 5G, two identical 2Y, plus 4G 3G (no 5-card flush).
        # 3 pairs: 100 + 80 + 68 = 248 >= 240, while double-pair KK55 (140) + 22 (68) + 4G (14) = 222 < 240.
        hand = tuple(sorted('KY KY 5G 5G 2Y 2Y 4G 3G'.split(), key=display_key))
        rules = Rules(discards=0, moon_feather=True)
        seen = Counter(hand)
        key, move = plan2(
            hand, rules, 240, 3, 0, (), seen=seen, round_target=240,
            config=PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False),
        )
        self.assertEqual(key, '')
        self.assertEqual(len(move.picks), 2)
        # 100 + 80 + 68 = 248 >= 240; playing double pair KK55 (140) + 22 (68) + 14 (AY) = 222 < 240!
        env_rules = vine_ab_env.vine_env_rules.Rules(moon_feather=True)
        self.assertGreaterEqual(vine_ab_env.score_selected(hand, env_rules, move.name, move.picks), 68)
        solved = solve_visible(hand, rules, 240, 3)
        self.assertIsNotNone(solved)
        self.assertGreaterEqual(solved.total, 240)

    def test_rhythm_growth_order(self):
        # With rhythm: playing 连环 first gives +15 chips on first (rhythm_runs+1) and +30 on second?
        # Even simpler: 连环 (9-8-7-6-5) + 成对 (K-K).
        # Wait: 连环 base (40+9+8+7+6+5 = 75) * 4 = 300; with rhythm (+15*(0+1)=15): 90*4=360.
        # Pair K-K after 连环: (30+20+15*1)*2 = 130 (vs 100 without rhythm? No, rhythm only adds to ALL hands via rhythm_runs!).
        # Wait: Rules.score adds 15*(rhythm_runs + int(name in ('连环','族中秘闻'))) to ANY hand!
        # So 连环 first: (75+15)*4 = 360, then K-K: (50+15)*2 = 130 -> total 490.
        # K-K first: (50+0)*2 = 100, then 连环: (75+15)*4 = 360 -> total 460!
        # Target = 480 forces 连环 FIRST!
        hand = tuple(sorted('KY KG 9B 8R 7Y 6G 5B 2R'.split(), key=display_key))
        rules = Rules(informants=('rhythm',), discards=0)
        cfg = PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False)
        rem = [c for c in DECK if c not in hand]
        score, first, actions = _replay_play_only(hand, rem, rules, 0, 480, 2, (), config=cfg)
        self.assertEqual(first.name, '连环')
        self.assertGreaterEqual(score, 480, actions)

    def test_orphan_growth_order(self):
        # Play 5-card 散证 first (increases unscored by 4 -> +16 mult on second play),
        # then remaining K pair gets (30+20)*(2 + 16) = 900!
        # Playing K pair first gives 100, then 5-card 散证 gives (10+10)*(1+16) = 340 -> 440.
        # 5-card 散证 (using A-9-7-5-3) first gives (10+11)*(1+16) = 357, then K pair gives 50*18 = 900 -> 1257.
        hand = tuple(sorted('KY KG AY 9B 7R 5G 3Y 2B'.split(), key=display_key))
        rules = Rules(informants=('orphan',), discards=0)
        cfg = PrecisionConfig(det_solver=True, rollout_v2=False, shop_v2=False)
        rem = [c for c in DECK if c not in hand]
        score, first, actions = _replay_play_only(hand, rem, rules, 0, 1000, 2, (), config=cfg)
        self.assertEqual(first.name, '散证')
        self.assertEqual(len(first.picks), 5)
        self.assertGreaterEqual(score, 1000, actions)


class SolverPropertyAndFidelityTests(TestCase):
    def test_solver_matches_oracle_on_300_random_states(self):
        rng = random.Random(20270102)
        pure_effects = sorted(SUPPORTED_EFFECTS - {'orphan', 'discard_child'})
        for idx in range(300):
            hand_size = 8 if idx % 4 else 10
            hand = tuple(sorted(rng.sample(DECK, hand_size), key=display_key))
            inf = tuple(rng.sample(pure_effects, rng.randint(0, 4)))
            plays = rng.randint(2, 4)
            discards = rng.randint(0, 3)
            rules = Rules(informants=inf, discards=discards)
            top = vr.best(hand, rules).score
            needed = max(50, int(top * rng.uniform(1.1, plays * 1.15)))
            solved = solve_visible(hand, rules, needed, plays, budget=300_000)
            if solved is not None and solved.exhausted:
                continue
            expected = oracle_can_win(hand, rules, needed, plays)
            self.assertEqual(bool(solved), expected, f'Mismatch at idx={idx}, inf={inf}, plays={plays}, needed={needed}')

    def test_solver_sound_with_orphan_and_discard_child(self):
        rng = random.Random(20270103)
        all_effects = sorted(SUPPORTED_EFFECTS)
        for idx in range(100):
            hand = tuple(sorted(rng.sample(DECK, 8), key=display_key))
            chosen = set(rng.sample(all_effects, rng.randint(0, 3)))
            chosen.add(rng.choice(('orphan', 'discard_child')))
            plays = rng.randint(2, 3)
            rules = Rules(informants=tuple(sorted(chosen)), discards=rng.randint(0, 2))
            top = vr.best(hand, rules).score
            needed = max(50, int(top * rng.uniform(1.1, plays * 1.4)))
            solved = solve_visible(hand, rules, needed, plays, budget=300_000)
            if solved and solved.first is not None:
                self.assertTrue(oracle_can_win(hand, rules, needed, plays))
                self.assertGreaterEqual(solved.total, needed)

    def test_plan2_fidelity_when_v2_flags_disabled(self):
        from unittest.mock import patch
        rng = random.Random(20270104)
        effects_pool = sorted(SUPPORTED_EFFECTS)
        cfg = PrecisionConfig(det_solver=False, rollout_v2=False, five_card_shortcut=True, shop_v2=False)
        with patch('vine_rules.PRECISION_ENGINE', 'v1'):
            for idx in range(300):
                hand = tuple(sorted(rng.sample(DECK, 8 if idx % 5 else 10), key=display_key))
                inf = tuple(rng.sample(effects_pool, rng.randint(0, 4)))
                plays = rng.randint(1, 4)
                discards = rng.randint(0, 3)
                rem_cards = [c for c in DECK if c not in hand]
                seen = set(hand) | set(rng.sample(rem_cards, rng.randint(0, min(20, len(rem_cards)))))
                stamps = tuple(rng.sample(('rose', 'moon', 'quill', 'gift'), rng.randint(0, 2)))
                rules = Rules(informants=inf, discards=discards)
                needed = rng.randint(120, 1800)
                save_clues = (idx % 6 == 0)

                k1, m1 = vr.plan(
                    hand, rules, needed, plays, discards, stamps,
                    strategy='precision', seen=seen, save_clues=save_clues, round_target=needed + 100,
                )
                k2, m2 = plan2(
                    hand, rules, needed, plays, discards, stamps,
                    seen=seen, save_clues=save_clues, round_target=needed + 100, config=cfg,
                )
                self.assertEqual((k2, m2.name, m2.picks, m2.score), (k1, m1.name, m1.picks, m1.score), f'idx={idx}')
