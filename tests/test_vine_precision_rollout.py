"""Tests for precision v2 staged paired rollouts and final_redraw."""
from collections import Counter
from dataclasses import replace
from itertools import combinations
import random
from unittest import TestCase

import vine_rules as vr
from vine_precision2 import PrecisionConfig, plan2
from vine_precision_end import final_redraw
from vine_precision_rollout import forecast2
from vine_rules import DECK, Rules, display_key
from tools import vine_ab_env


def _exact_final_redraw_probs(cards, rules, needed, seen):
    deck = vr._unseen(cards, seen, rules.moon_feather)
    after = vine_ab_env.vine_env_rules.Rules(
        levels=dict(rules.levels),
        informants=tuple(rules.informants),
        discards=0,
        marks=dict(rules.marks),
        rhythm_runs=rules.rhythm_runs,
        upgrades=rules.upgrades,
        last_play=True,
        unscored=rules.unscored,
        moon_feather=rules.moon_feather,
        cunning=rules.cunning,
    )
    n = len(cards)
    max_k = min(5, n - 1, len(deck))
    probs = {}
    for k in range(1, max_k + 1):
        combos = list(combinations(range(len(deck)), k))
        total = len(combos)
        for picks in combinations(range(n), k):
            wins = 0
            for draw_idx in combos:
                hand = list(cards)
                for slot, d_i in zip(picks, draw_idx):
                    hand[slot] = deck[d_i]
                hand.sort(key=display_key)
                best_move = vine_ab_env.vine_env_rules.best(hand, after)
                if best_move.score >= needed:
                    wins += 1
            probs[picks] = (wins, total)
    return probs


class FinalRedrawBruteForceTests(TestCase):
    def test_exact_8_10_11_card_hands(self):
        rng = random.Random(20270105)
        for hand_size in (8, 10, 11):
            with self.subTest(hand_size=hand_size):
                hand = tuple(sorted(rng.sample(DECK, hand_size), key=display_key))
                rem = [c for c in DECK if c not in hand]
                # Leave <= 10 unseen cards so exact brute force is fast.
                seen = set(hand) | set(rng.sample(rem, len(rem) - 9))
                rules = Rules(informants=('pair_mult',), discards=1)
                best_cur = vr.best(hand, replace(rules, last_play=True)).score
                needed = best_cur + 25
                choice = final_redraw(hand, rules, needed, seen)
                probs = _exact_final_redraw_probs(hand, rules, needed, seen)
                max_prob = max(w / t for w, t in probs.values())
                if max_prob == 0:
                    self.assertIsNone(choice)
                else:
                    self.assertIsNotNone(choice)
                    w, t = probs[choice.picks]
                    self.assertAlmostEqual(w / t, max_prob, places=12)
                    self.assertIn(f'{w}/{t}', choice.reason)

    def test_moon_feather_duplicate_cards(self):
        # 26+26 YG deck with duplicate faces in hand and seen Counter.
        yg_deck = [r + s for r in vr.RANKS for s in 'YG' for _ in range(2)]
        hand = tuple(sorted('KY KY QY QY 5G 4Y 3G 2Y'.split(), key=display_key))
        used = Counter(yg_deck) - Counter(hand)
        # Keep 8 unseen cards by leaving 8 out of used.
        keep_unseen = ['KG', 'KG', 'QG', 'AG', 'AY', '5Y', '3Y', '2G']
        for c in keep_unseen:
            used[c] -= 1
        seen = used + Counter(hand)
        rules = Rules(discards=1, moon_feather=True)
        needed = 110  # Need a higher pair or flush/straight
        choice = final_redraw(hand, rules, needed, seen)
        probs = _exact_final_redraw_probs(hand, rules, needed, seen)
        max_prob = max(w / t for w, t in probs.values())
        self.assertIsNotNone(choice)
        w, t = probs[choice.picks]
        self.assertAlmostEqual(w / t, max_prob, places=12)
        self.assertIn(f'{w}/{t}', choice.reason)

    def test_sampled_mode_within_0_05_of_exact(self):
        # Use 22 unseen cards (> EXACT_DECK_LIMIT=20) on an 8-card hand, k=1..2 check via exact k=1..2 or small hand.
        # On an 8-card hand with 22 unseen cards, k=1 is exact (22<=1024), k=2 is 231<=1024, k=3 is 1540>1024 (sampled!).
        # Compare best sampled probability against exact brute force on a constructed hand needing 3 cards of same suit.
        hand = tuple(sorted('AY KY 9B 7R 5G 4B 3R 2G'.split(), key=display_key))
        rem = [c for c in DECK if c not in hand]
        # Keep 22 unseen cards with plenty of Y cards.
        y_cards = [c for c in rem if c[1] == 'Y']
        other = [c for c in rem if c[1] != 'Y']
        unseen_22 = y_cards[:8] + other[:14]
        seen = set(DECK) - set(unseen_22)
        rules = Rules(discards=1)
        needed = 250  # Flush of Y needs 5 Y cards (already 2 in hand -> need 3 more!)
        choice = final_redraw(hand, rules, needed, seen)
        self.assertIsNotNone(choice)
        self.assertIn('抽样估算', choice.reason)
        # Extract reported probability from reason: "按已见牌抽样估算达标概率 H/1024"
        frac = choice.reason.split('概率 ')[1].split('（')[0]
        h_str, n_str = frac.split('/')
        reported_p = int(h_str) / int(n_str)
        # Exact probability for discarding 3 non-Y cards (or 5 non-Y cards)
        probs = _exact_final_redraw_probs(hand, rules, needed, seen)
        exact_p = probs[choice.picks][0] / probs[choice.picks][1]
        self.assertLess(abs(reported_p - exact_p), 0.05)


class RolloutForecastTests(TestCase):
    def test_sample_prefixes_identical_across_counts(self):
        hand = tuple(sorted('AY KY QY 9B 7R 5G 4B 2G'.split(), key=display_key))
        seen = set(hand)
        s32 = vr._samples(hand, seen, 32)
        s96 = vr._samples(hand, seen, 96)
        s192 = vr._samples(hand, seen, 192)
        s384 = vr._samples(hand, seen, 384)
        self.assertEqual(s384[:32], s32)
        self.assertEqual(s384[:96], s96)
        self.assertEqual(s384[:192], s192)

    def test_cancellation_aborts_immediately_and_propagates(self):
        class CancelledError(RuntimeError):
            pass

        hand = tuple(sorted('AY KR QG 9B 7Y 5R 4G 2B'.split(), key=display_key))
        rules = Rules(discards=3)
        cfg = PrecisionConfig(det_solver=False, rollout_v2=True, shop_v2=False)
        calls = 0

        def progress(done, total):
            nonlocal calls
            calls += 1
            if calls >= 5:
                raise CancelledError('stop')

        with self.assertRaises(CancelledError):
            plan2(hand, rules, 800, 4, 3, seen=set(hand), progress=progress, config=cfg)
        self.assertEqual(calls, 5)

    def test_forecast2_determinism_and_legal_actions(self):
        rng = random.Random(20270106)
        cfg = PrecisionConfig(det_solver=True, rollout_v2=True, shop_v2=False)
        for _ in range(30):
            hand = tuple(sorted(rng.sample(DECK, 8), key=display_key))
            plays = rng.randint(1, 4)
            discards = rng.randint(0, 3)
            rules = Rules(informants=('pair_mult', 'flush_mult'), discards=discards)
            seen = set(hand) | set(rng.sample([c for c in DECK if c not in hand], 6))
            needed = rng.randint(250, 1200)
            m1 = plan2(hand, rules, needed, plays, discards, seen=seen, config=cfg)
            m2 = plan2(hand, rules, needed, plays, discards, seen=seen, config=cfg)
            self.assertEqual(m1, m2)
            key, move = m1
            self.assertEqual(key, '')
            self.assertTrue(1 <= len(move.picks) <= 5)
            self.assertEqual(len(set(move.picks)), len(move.picks))
            self.assertTrue(all(0 <= i < len(hand) for i in move.picks))
            if move.name == '弃牌':
                self.assertGreater(discards, 0)
            else:
                env_rules = vine_ab_env.vine_env_rules.Rules(informants=rules.informants, discards=discards, last_play=(plays == 1))
                sc = vine_ab_env.score_selected(hand, env_rules, move.name, move.picks)
                self.assertGreater(sc, 0)
