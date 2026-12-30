"""Offline tests for the precision final-redraw core."""
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from itertools import combinations
from math import comb
import re
from unittest import TestCase

import vine_rules
from vine_rules import DECK, Rules, _unseen
from vine_precision_end import final_redraw


def display_sorted(cards):
    return sorted(cards, key=lambda card: (
        -vine_rules.VALUES[card[0]], vine_rules.SUITS.index(card[1])))


def standard_seen(cards, unknown):
    unknown = set(unknown)
    assert not (set(cards) & unknown)
    return set(DECK) - set(cards) - unknown


def brute_force(cards, rules, needed, seen, only=None):
    deck = list(_unseen(cards, seen, rules.moon_feather))
    after = replace(rules, discards=0, last_play=True, marks={})
    n, m = len(cards), len(deck)
    found = {}
    for k in range(1, min(5, m, n - 1) + 1):
        draws = list(combinations(range(m), k))
        for picks in combinations(range(n), k):
            if only is not None and picks not in only:
                continue
            kept = [cards[i] for i in range(n) if i not in picks]
            wins = 0
            for draw in draws:
                hand = display_sorted(kept + [deck[j] for j in draw])
                if vine_rules.best(hand, after).score >= needed:
                    wins += 1
            if wins:
                found[picks] = (wins, len(draws))
    return found


def best_from(found):
    best = None
    for picks, (wins, total) in found.items():
        prob = Fraction(wins, total)
        if (best is None or prob > best[0] or
                (prob == best[0] and
                 (len(picks) < len(best[1]) or
                  (len(picks) == len(best[1]) and picks < best[1])))):
            best = (prob, picks, wins, total)
    return best


def reason_counts(reason):
    match = re.search(r'(\d+)/(\d+)', reason)
    assert match, reason
    return int(match.group(1)), int(match.group(2))


class PrecisionSmallDeck(TestCase):
    hand = tuple('AY KR QY JB 9G 7B 5G 3B'.split())
    unknown = tuple('2Y 2B 2R 2G 3Y 3R 3G 4Y 4B 4R'.split())

    def test_exact_standard_ten_deck_matches_independent_brute_force(self):
        seen = standard_seen(self.hand, self.unknown)
        rules = Rules(discards=1)
        result = final_redraw(self.hand, rules, 40, seen)
        self.assertIsNotNone(result)
        self.assertEqual((result.name, result.score), ('弃牌', 0))
        self.assertEqual(result.picks, tuple(sorted(result.picks)))
        self.assertTrue(1 <= len(result.picks) <= 5)
        self.assertIn('精算', result.reason)
        self.assertIn('概率', result.reason)
        wins, total = reason_counts(result.reason)

        found = brute_force(self.hand, rules, 40, seen)
        expected_score, expected_picks, expected_wins, expected_total = \
            best_from(found)
        self.assertEqual(result.picks, expected_picks)
        self.assertEqual(Fraction(wins, total),
                         Fraction(expected_wins, expected_total))
        self.assertEqual(result.reason, (
            f'按已见牌精算达标概率 {expected_wins}/{expected_total}'
            f'（{float(expected_score) * 100:.1f}%）'))
        self.assertEqual(rules.discards, 1)
        self.assertFalse(rules.last_play)

    def test_exact_twenty_deck_probability_matches_brute_force(self):
        unknown = tuple(c for c in DECK if c not in self.hand)[:20]
        seen = standard_seen(self.hand, unknown)
        rules = Rules(discards=1)
        result = final_redraw(self.hand, rules, 40, seen)
        self.assertIsNotNone(result)
        self.assertIn('精算', result.reason)
        wins, total = reason_counts(result.reason)
        checked = brute_force(self.hand, rules, 40, seen,
                              only={result.picks})
        self.assertIn(result.picks, checked)
        brute_wins, brute_total = checked[result.picks]
        self.assertEqual(Fraction(wins, total),
                         Fraction(brute_wins, brute_total))
        # Also check representative larger discards do not beat the winner.
        sample = {(i,) for i in range(len(self.hand))}
        sample.update((0, i) for i in range(1, len(self.hand)))
        sample.update((i, j) for i in range(4) for j in range(i + 1, 8))
        for picks, (other_wins, other_total) in brute_force(
                self.hand, rules, 40, seen, only=sample).items():
            self.assertLessEqual(
                Fraction(other_wins, other_total),
                Fraction(wins, total))

    def test_moon_feather_physical_duplicates_are_counted_exactly(self):
        cards = tuple('2Y 4G 6Y 8G 9Y TG QY AG'.split())
        seen = Counter()
        for rank in {card[0] for card in cards} | {'J', 'K'}:
            seen[rank + 'Y'] = 2
            seen[rank + 'G'] = 2
        seen['7G'] = 2
        deck = _unseen(cards, seen, True)
        self.assertEqual(len(deck), 10)
        self.assertEqual((deck.count('3Y'), deck.count('3G'),
                          deck.count('7Y')), (2, 2, 2))

        rules = Rules(discards=1, moon_feather=True)
        result = final_redraw(cards, rules, 40, seen)
        self.assertIsNotNone(result)
        self.assertIn('精算', result.reason)
        found = brute_force(cards, rules, 40, seen)
        expected_score, expected_picks, expected_wins, expected_total = \
            best_from(found)
        self.assertEqual(result.picks, expected_picks)
        wins, total = reason_counts(result.reason)
        self.assertEqual(Fraction(wins, total),
                         Fraction(expected_wins, expected_total))

    def test_discard_context_resets_discards_and_marks_last_play(self):
        seen = standard_seen(self.hand, self.unknown)
        contexts = []

        class RecordingRules(Rules):
            def score(self, *args, **kwargs):
                contexts.append((self.discards, self.last_play, self.marks))
                return super().score(*args, **kwargs)

        rules = RecordingRules(
            levels={'成对': (40, 3)}, informants=('last_stand',),
            discards=1, marks={})
        result = final_redraw(self.hand, rules, 300, seen)
        self.assertIsNotNone(result)
        self.assertTrue(contexts)
        self.assertTrue(all(ctx==(0, True, {}) for ctx in contexts))
        self.assertEqual(rules.discards, 1)
        self.assertFalse(rules.last_play)

    def test_fallbacks_are_explicit(self):
        seen = standard_seen(self.hand, self.unknown)
        for rules in (
                Rules(discards=1, marks={'AY': 'quill'}),
                Rules(discards=1, informants=('unknown',)),
                Rules(discards=1, informants=('extra_draw',)),
                Rules(discards=1, informants=('orphan',)),
                Rules(discards=0),
                Rules(discards=1, levels={'成对': ('bad', 1)})):
            self.assertIsNone(final_redraw(self.hand, rules, 40, seen))
        self.assertIsNone(final_redraw(
            ('ZZ',) + self.hand[1:], Rules(discards=1), 40, seen))
        self.assertIsNone(final_redraw(
            self.hand, Rules(discards=1), 10 ** 9, seen))


class PrecisionSamplingAndProgress(TestCase):
    hand = tuple('AY KR QY JB 9G 7B 5G 3B'.split())

    def test_large_deck_is_fixed_seed_shared_sampling(self):
        seen = set(self.hand)
        rules = Rules(discards=1)
        first = final_redraw(self.hand, rules, 80, seen)
        second = final_redraw(self.hand, rules, 80, seen)
        self.assertIsNotNone(first)
        self.assertEqual(first, second)
        self.assertEqual(first.picks, tuple(sorted(first.picks)))
        self.assertTrue(1 <= len(first.picks) <= 5)
        self.assertIn('抽样', first.reason)
        self.assertIn('概率', first.reason)

    def test_progress_final_count_and_cancellation_are_not_swallowed(self):
        unknown = tuple(c for c in DECK if c not in self.hand)[:10]
        seen = standard_seen(self.hand, unknown)
        calls = []
        final_redraw(self.hand, Rules(discards=1), 40, seen,
                     progress=lambda done, count: calls.append((done, count)))
        self.assertTrue(calls)
        self.assertEqual(calls[-1][0], calls[-1][1])
        self.assertEqual([done for done, _ in calls],
                         sorted(done for done, _ in calls))
        self.assertTrue(all(0 <= done <= count for done, count in calls))

        class Cancelled(Exception):
            pass

        def cancel(done, count):
            if len(seen) and count:
                raise Cancelled()

        with self.assertRaises(Cancelled):
            final_redraw(self.hand, Rules(discards=1), 40, seen,
                         progress=cancel)
        with self.assertRaises(Cancelled):
            final_redraw(self.hand, Rules(discards=1), 80, self.hand,
                         progress=cancel)
