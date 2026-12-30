"""Offline six-role paired benchmark tests.  Standard library unittest only."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch

import vine_rules
from vine_rules import Choice, DECK, FACE_CARDS, Rules
from tools import vine_benchmark as bench


class RoleDeckTests(TestCase):
    def test_six_roles_and_invalid_roles_rejected(self):
        self.assertEqual(bench.ROLE_IDS, (1, 2, 3, 4, 5, 6))
        for role in range(1, 7):
            config = bench.role_config(role)
            self.assertEqual(config.role, role)
            self.assertTrue(config.name)
        for bad in (0, 7, -1, '1', None, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bench.role_config(bad)

    def test_role_specific_hand_play_discard_and_policy_differences(self):
        configs = {role: bench.role_config(role) for role in range(1, 7)}
        self.assertEqual((configs[1].hand_size, configs[5].hand_size), (8, 10))
        self.assertEqual((configs[1].plays, configs[2].plays), (4, 3))
        self.assertTrue(all(config.discards == 3 for config in configs.values()))
        self.assertTrue(configs[4].save_clues)
        self.assertFalse(configs[1].save_clues)
        self.assertTrue(configs[6].moon_feather)
        self.assertFalse(configs[1].moon_feather)

    def test_role_decks_match_rules_and_duplicate_moon_feather_cards(self):
        normal = bench.role_deck(1)
        self.assertEqual(len(normal), 52)
        self.assertEqual(len(set(normal)), 52)
        self.assertEqual(normal, DECK)

        lawren = bench.role_deck(3)
        self.assertEqual(len(lawren), 40)
        self.assertEqual(set(lawren), set(DECK) - set(FACE_CARDS))
        self.assertFalse(set(lawren) & set(FACE_CARDS))

        gratia = bench.role_deck(6)
        self.assertEqual(len(gratia), 52)
        suit_counts = Counter(card[1] for card in gratia)
        self.assertEqual((suit_counts['Y'], suit_counts['G']), (26, 26))
        self.assertEqual((gratia.count('AY'), gratia.count('AG')), (2, 2))
        self.assertEqual(set(suit_counts), {'Y', 'G'})

    def test_seeded_decks_are_deterministic_and_change_by_seed_or_round(self):
        first = bench.shuffled_deck(6, 42, 0)
        second = bench.shuffled_deck(6, 42, 0)
        self.assertEqual(first, second)
        self.assertIsNot(first, second)
        self.assertEqual(Counter(first), Counter(bench.role_deck(6)))
        self.assertNotEqual(first, bench.shuffled_deck(6, 42, 1))
        self.assertNotEqual(first, bench.shuffled_deck(6, 43, 0))
        self.assertTrue(all(card[0] in '23456789TJQKA' and card[1] in 'YG'
                            for card in first))


class SimulationTests(TestCase):
    def test_actual_score_is_recalculated_from_selected_slots(self):
        deck = ['AY', '5Y', '5G', '2B', '3R', '4G', '6Y', '7B', '8Y', '9G']
        expected = Rules().score('成对', ['5Y', '5G'], (1, 2))
        self.assertEqual(expected, 80)
        stale = Choice('成对', (1, 2), 999999)
        with patch('vine_rules.plan', return_value=('', stale)) as planner:
            result = bench.simulate_round(1, 'flush', deck, target=expected, seed=1)
        planner.assert_called_once()
        self.assertTrue(result['won'])
        self.assertEqual(result['score'], expected)
        self.assertEqual(result['actions'], 1)

    def test_invalid_or_repeated_slots_are_rejected(self):
        deck = ['AY', '5Y', '5G', '2B', '3R', '4G', '6Y', '7B', '8Y', '9G']
        for picks in ((0, 0), (), (0, 8), (True,)):
            with self.subTest(picks=picks):
                with patch('vine_rules.plan',
                           return_value=('', Choice('散证', picks, 0))):
                    with self.assertRaises(ValueError):
                        bench.simulate_round(1, 'flush', deck, target=10)

    def test_discard_then_play_consume_counts_refill_and_update_seen(self):
        deck = ['AY', '2Y', '3Y', '4Y', '5Y', '6Y', '7Y', '8Y',
                '9Y', 'TY', 'JY', 'QY']
        captured = []

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            captured.append({
                'hand': tuple(hand),
                'needed': needed,
                'plays': plays,
                'discards': discards,
                'seen': set(kwargs['seen']),
            })
            if len(captured) == 1:
                return '', Choice('弃牌', (7,), 0)
            return '', Choice('散证', (0,), 99999)

        with patch('vine_rules.plan', side_effect=fake):
            result = bench.simulate_round(1, 'flush', deck, target=21, seed=3)

        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[0]['hand'], tuple(deck[:8]))
        self.assertEqual(captured[0]['needed'], 21)
        self.assertEqual((captured[0]['plays'], captured[0]['discards']), (4, 3))
        self.assertEqual((captured[1]['plays'], captured[1]['discards']), (4, 2))
        # First action spent 8Y and drew 9Y into slot 7; it is visible next turn.
        self.assertIn('8Y', captured[1]['seen'])
        self.assertIn('9Y', captured[1]['seen'])
        self.assertTrue(captured[1]['seen'].isdisjoint({'TY', 'JY', 'QY'}))
        self.assertTrue(result['won'])
        self.assertEqual(result['score'], Rules().score('散证', ['AY'], (0,)))
        self.assertEqual((result['plays_left'], result['discards_left']), (3, 2))
        self.assertEqual((result['actions'], result['spent'], result['draws']),
                         (2, 2, 2))
        # Second action spent AY and drew TY into slot 0; no card was reused.
        self.assertEqual(result['hand'], ['TY', '2Y', '3Y', '4Y', '5Y',
                                          '6Y', '7Y', '9Y'])

    def test_role_differences_reach_plan_arguments(self):
        def first_call(role):
            calls = []

            def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
                if not calls:
                    calls.append({
                        'hand': tuple(hand),
                        'rules': rules,
                        'seen': kwargs['seen'],
                        'save_clues': kwargs['save_clues'],
                        'round_target': kwargs['round_target'],
                    })
                return '', Choice('散证', (0,), 0)

            with patch('vine_rules.plan', side_effect=fake):
                result = bench.simulate_round(
                    role, 'flush', bench.shuffled_deck(role, 5, 0),
                    target=10 ** 9, seed=5)
            return calls[0], result

        call1, result1 = first_call(1)
        call2, result2 = first_call(2)
        call3, _ = first_call(3)
        call4, _ = first_call(4)
        call5, _ = first_call(5)
        call6, _ = first_call(6)

        self.assertEqual(len(call1['hand']), 8)
        self.assertFalse(call1['rules'].moon_feather)
        self.assertFalse(call1['save_clues'])
        self.assertEqual(result1['plays_used'], 4)
        self.assertEqual(call1['round_target'], 10 ** 9)
        self.assertEqual(call2['rules'].discards, 3)
        self.assertEqual(call2['rules'].last_play, False)
        self.assertEqual(result2['plays_used'], 3)
        self.assertEqual(call2['rules'].discards, 3)
        # 劳伦: no faces in hand, but faces are marked unavailable to the planner.
        self.assertFalse(set(call3['hand']) & set(FACE_CARDS))
        self.assertTrue(set(FACE_CARDS) <= set(call3['seen']))
        self.assertFalse(call3['rules'].moon_feather)
        self.assertTrue(call4['save_clues'])
        self.assertEqual(len(call5['hand']), 10)
        self.assertTrue(call6['rules'].moon_feather)
        self.assertIsInstance(call6['seen'], Counter)

    def test_moon_feather_duplicates_are_counted_with_multiplicity_in_seen(self):
        # Two copies of AY exist in the deck; the second is drawn after the first
        # AY is discarded.  The two 2G copies must remain distinct in seen.
        deck = ['AY', '2G', '2G', '3Y', '3G', '4Y', '4G', '5G', 'AY', '5Y']
        captured = []

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            captured.append((tuple(hand), kwargs['seen']))
            if len(captured) == 1:
                return '', Choice('弃牌', (0,), 0)
            return '', Choice('散证', (0,), 0)

        with patch('vine_rules.plan', side_effect=fake):
            result = bench.simulate_round(6, 'flush', deck, target=21, seed=1)

        self.assertEqual(len(captured), 2)
        first_hand, first_seen = captured[0]
        self.assertIsInstance(first_seen, Counter)
        self.assertEqual((first_seen['AY'], first_seen['2G']), (1, 2))
        second_hand, second_seen = captured[1]
        self.assertEqual(second_hand[0], 'AY')
        self.assertEqual((second_seen['AY'], second_seen['2G']), (2, 2))
        self.assertEqual(result['score'], 21)
        self.assertTrue(result['won'])
        self.assertEqual((result['spent'], result['draws']), (2, 2))
        self.assertEqual(result['hand'][0], '5Y')

    def test_exhausted_deck_shrinks_hand_without_reusing_cards(self):
        deck = ['AY', '2Y', '3Y', '4Y', '5Y', '6Y', '7Y', '8Y', '9Y']
        calls = 0

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return '', Choice('弃牌', (0, 1, 2, 3, 4), 0)
            return '', Choice('散证', (0,), 0)

        with patch('vine_rules.plan', side_effect=fake):
            result = bench.simulate_round(1, 'flush', deck,
                                          target=10 ** 9, seed=1)
        self.assertEqual((result['spent'], result['draws']), (9, 1))
        self.assertEqual((result['plays_left'], result['discards_left']), (0, 2))
        self.assertEqual(result['actions'], 5)
        self.assertEqual(result['hand'], [])
        self.assertFalse(result['won'])


class BenchmarkTests(TestCase):
    def test_pairwise_outcomes_success_rates_reversals_and_timing(self):
        def fake_simulate(role, strategy, deck, target, *, seed=None,
                          round_index=0, **kwargs):
            wins = (strategy == 'flush') == (seed == 1)
            return {
                'role': role,
                'role_name': '红蔷薇',
                'strategy': strategy,
                'seed': seed,
                'round_index': round_index,
                'target': target,
                'won': wins,
                'score': target if wins else 0,
                'plays_left': 0 if wins else 1,
                'discards_left': 0,
            }

        with patch.object(bench, 'simulate_round', side_effect=fake_simulate):
            report = bench.benchmark(
                roles=[1], seeds=[1, 2], targets=[10, 20],
                strategies=['flush', 'classic'])

        self.assertEqual(report['scenarios'], 2)
        self.assertEqual(report['summary']['flush']['runs'], 2)
        self.assertEqual(report['summary']['flush']['wins'], 1)
        self.assertEqual(report['summary']['flush']['success_rate'], 0.5)
        self.assertEqual(report['summary']['flush']['rounds'], 4)
        self.assertEqual(report['summary']['flush']['round_wins'], 2)
        self.assertEqual(report['summary']['flush']['round_success_rate'], 0.5)
        self.assertEqual(report['pairwise'], [{
            'a': 'flush', 'b': 'classic',
            'a_only': 1, 'b_only': 1,
            'both_win': 0, 'both_fail': 0, 'reversals': 2,
        }])
        self.assertEqual(report['by_role']['1']['flush']['success_rate'], 0.5)
        self.assertGreaterEqual(report['elapsed_seconds'], 0.0)
        self.assertGreaterEqual(report['summary']['flush']['elapsed_seconds'], 0.0)
        self.assertGreaterEqual(report['summary']['flush']['mean_seconds'], 0.0)
        json.dumps(report)

    def test_multiple_targets_run_as_rounds_and_require_all_rounds(self):
        deck = ['AY', '2Y', '3Y', '4Y', '5Y', '6B', '7R', '8G',
                '9B', 'TR', 'JG', 'QY', 'KB', 'KR', 'KG', 'QB']
        # 族中秘闻 on A,2,3,4,5 of Moon is (100+11+2+3+4+5)*10 = 1250.
        straight_flush_score = Rules().score('族中秘闻', ['AY', '2Y', '3Y', '4Y', '5Y'],
                                    (0, 1, 2, 3, 4))
        self.assertEqual(straight_flush_score, 1250)

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            if kwargs['strategy'] == 'flush':
                return '', Choice('族中秘闻', (0, 1, 2, 3, 4), 0)
            return '', Choice('散证', (1,), 0)

        with patch('vine_rules.plan', side_effect=fake):
            scenario = bench.run_scenario(
                1, 7, [1250, 1250], ['flush', 'classic'],
                decks=[deck, deck])

        self.assertTrue(scenario['outcomes']['flush'])
        self.assertFalse(scenario['outcomes']['classic'])
        self.assertEqual(len(scenario['round_results']['flush']), 2)
        self.assertTrue(all(r['won'] and r['score'] == 1250
                            for r in scenario['round_results']['flush']))
        classic = scenario['round_results']['classic']
        self.assertEqual(len(classic), 2)
        self.assertTrue(all(not r['won'] and r['score'] < 1250 for r in classic))
        self.assertTrue(all(r['plays_left'] == 0 and r['discards_left'] == 3
                            for r in classic))

    def test_benchmark_shares_paired_initial_hands_and_targets_across_strategies(self):
        records = []

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            records.append((
                kwargs['strategy'], tuple(hand), needed,
                kwargs['round_target'], plays, discards,
                tuple(sorted(kwargs['seen'])),
            ))
            return '', Choice('散证', (0,), 0)

        with patch('vine_rules.plan', side_effect=fake):
            report = bench.benchmark(
                roles=[1], seeds=[9], targets=[1, 1],
                strategies=['flush', 'smart'])

        self.assertEqual(report['scenarios'], 1)
        flush = [item[1:] for item in records if item[0] == 'flush']
        smart = [item[1:] for item in records if item[0] == 'smart']
        self.assertEqual(len(flush), 2)  # one winning play per target round
        self.assertEqual(flush, smart)
        self.assertTrue(all(item[2] == 1 and item[3] == 4 and item[4] == 3
                            for item in flush))

    def test_default_strategy_list_is_dynamic_and_unknown_strategy_is_clear(self):
        self.assertEqual(bench.DEFAULT_STRATEGIES, ('flush', 'precision'))
        with self.assertRaises(ValueError) as raised:
            bench.benchmark(roles=[1], seeds=[1], targets=[1],
                            strategies=['flush', '__missing__'])
        self.assertIn('__missing__', str(raised.exception))

        def fake(hand, rules, needed, plays, discards, stamps=(), **kwargs):
            return '', Choice('散证', (0,), 0)

        with patch.dict(vine_rules.STRATEGIES,
                        {'precision': '测试用精准策略'}, clear=False):
            with patch('vine_rules.plan', side_effect=fake):
                report = bench.benchmark(
                    roles=[1], seeds=[1], targets=[10 ** 9], strategies=None)
        self.assertEqual(report['strategies'], ['flush', 'precision'])
        self.assertEqual(report['summary']['precision']['runs'], 1)
        self.assertEqual(len(report['pairwise']), 1)

    def test_real_plan_small_sample_across_all_roles_is_json_serialisable(self):
        report = bench.benchmark(
            roles=list(range(1, 7)), seeds=[7], targets=[1],
            strategies=['flush', 'smart'])
        self.assertEqual(report['scenarios'], 6)
        for name in ('flush', 'smart'):
            self.assertEqual(report['summary'][name]['runs'], 6)
            self.assertEqual(report['summary'][name]['rounds'], 6)
        for role in range(1, 7):
            self.assertIn(str(role), report['by_role'])
        json.dumps(report, ensure_ascii=False)


class PairedRooms(TestCase):
    def test_23_regular_routes_with_verified_room_counts(self):
        self.assertEqual([len(v) for v in bench.ROOM_TARGETS.values()], [6, 8, 10, 12, 12, 12, 14, 14])
        self.assertEqual([v[-1] for v in bench.ROOM_TARGETS.values()],
                         [2000, 4500, 7000, 14000, 16000, 16000, 30000, 37500])
        self.assertEqual(sum(1 if i <= 5 else 6 for i in bench.ROOM_TARGETS), 23)
        for room, allowed in ((1, 4), (6, 4), (7, 3), (8, 3)):
            data = bench.simulate_round(1, 'precision', DECK[:8], 1, room=room)
            self.assertEqual(data['discards_left'], allowed)
        with self.assertRaises(ValueError):
            bench.benchmark(roles=[2], room=1)
        with self.assertRaises(ValueError):
            bench.benchmark(roles=[1], room=8, targets=[1])

    def test_shop_uses_independent_shared_shelves_and_terminates_after_loss(self):
        trial = bench.run_scenario(2, 92, [1, 1, 10**8, 1], ['classic', 'flush'], shop=True, room=6)
        for rounds in trial['round_results'].values():
            self.assertEqual([r['won'] for r in rounds], [True, True, False])
            self.assertNotIn('bought', rounds[-1])
            for i, item in enumerate(rounds[:-1]):
                self.assertEqual(item['offers'], bench.shelf(2, 92, i))
                self.assertTrue(set(item['bought']) <= set(item['offers']))
                self.assertGreaterEqual(item['clues'], 0)
        self.assertFalse(any(trial['outcomes'].values()))

    def test_only_real_scoring_cards_count_when_cycling_a_pair(self):
        hand = '7Y 7B 2G 5R 9B KG'.split()
        move = Choice('成对', (0, 1, 2, 3, 4), 999999)
        self.assertEqual(bench.score_selected(hand, Rules(), move), 88)
        self.assertEqual(bench.score_selected(hand, Rules(informants=('discard_child',)), move), 208)

    def test_shop_can_buy_lagers_with_full_slots_and_records_their_gains(self):
        state = bench.RunState(17, owned=['同盟', '同乐之冠', '加冕', '同谋'])
        result = dict(role=5, round_index=3, target=1100, plays_left=1, discards_left=2)
        bench.shop_round(state, result, 'precision', ('公信之冠', '同心拉格'), 12, 6)
        self.assertEqual(result['bought'], ['同心拉格'])
        self.assertEqual(state.clues, 17)
        self.assertEqual(len(state.owned), 4)
        self.assertEqual(state.levels, {'同族': (65, 9)})
        self.assertEqual(state.upgrades, 1)

    def test_bentham_only_receives_unspent_actions(self):
        state = bench.RunState(0)
        result = dict(role=4, round_index=0, target=150, plays_left=1, discards_left=0)
        bench.shop_round(state, result, 'precision', ('公信之冠',), 14, 7)
        self.assertEqual((state.clues, state.owned), (1, []))

    def test_non_scoring_cards_and_rhythm_accrue_only_after_obtaining_effect(self):
        state = bench.RunState(50)
        state.record('散证', 5)
        state.record('连环', 5)
        self.assertEqual((state.unscored, state.rhythm), (0, 0))
        state.buy('孤行之冠')
        state.buy('节律之冠')
        state.record('散证', 5)
        state.record('族中秘闻', 5)
        rules = state.rules(bench.role_config(6), 1, 1)
        self.assertEqual((rules.unscored, rules.rhythm_runs), (4, 1))
        self.assertTrue(rules.moon_feather and rules.last_play)

    def test_last_round_never_shops_and_results_repeat(self):
        args = (1, 8, [1, 1, 1], ['flush', 'precision'])
        a = bench.run_scenario(*args, shop=True)
        b = bench.run_scenario(*args, shop=True)
        self.assertEqual(a['round_results'], b['round_results'])
        for rounds in a['round_results'].values():
            self.assertNotIn('offers', rounds[-1])

    def test_room_report_describes_simplified_shop(self):
        out = StringIO()
        with redirect_stdout(out):
            result = bench.main(['--roles', '1', '--room', '1', '--shop',
                                 '--seeds', '5', '--strategies', 'classic', '--json'])
        data = json.loads(out.getvalue())
        self.assertEqual((result, data['room'], data['shop']), (0, 1, True))
        self.assertEqual(data['targets'], list(bench.ROOM_TARGETS[1]))
        self.assertTrue(any('简化商店' in s for s in data['assumptions']))


class CliTests(TestCase):
    def test_cli_json_output_contains_summary_reversals_and_timing(self):
        out = StringIO()
        with redirect_stdout(out):
            code = bench.main([
                '--roles', '1', '--seeds', '1', '--targets', '1',
                '--strategies', 'flush,smart', '--json',
            ])
        self.assertEqual(code, 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report['roles'], [1])
        self.assertEqual(report['seeds'], [1])
        self.assertEqual(report['targets'], [1])
        self.assertEqual(report['strategies'], ['flush', 'smart'])
        self.assertEqual(set(report['summary']), {'flush', 'smart'})
        for name in ('flush', 'smart'):
            stats = report['summary'][name]
            self.assertEqual(stats['runs'], 1)
            self.assertEqual(stats['rounds'], 1)
            self.assertGreaterEqual(stats['success_rate'], 0.0)
            self.assertLessEqual(stats['success_rate'], 1.0)
            self.assertGreaterEqual(stats['elapsed_seconds'], 0.0)
        self.assertEqual(len(report['pairwise']), 1)
        pair = report['pairwise'][0]
        for key in ('a', 'b', 'a_only', 'b_only', 'both_win', 'both_fail',
                    'reversals'):
            self.assertIn(key, pair)
        self.assertEqual(pair['reversals'], pair['a_only'] + pair['b_only'])
        self.assertTrue(report['assumptions'])
        self.assertTrue(any('未模拟商店' in item for item in report['assumptions']))
        self.assertGreaterEqual(report['elapsed_seconds'], 0.0)

    def test_cli_human_output_and_invalid_inputs(self):
        out = StringIO()
        with redirect_stdout(out):
            code = bench.main([
                '--roles', '1-2', '--seeds', '1', '--targets', '1',
                '--strategies', 'flush,smart',
            ])
        self.assertEqual(code, 0)
        text = out.getvalue()
        for token in ('flush', 'smart', '胜率', '反转', '耗时', '假设'):
            self.assertIn(token, text)

        for argv in (
            ['--roles', '0', '--targets', '1', '--strategies', 'flush'],
            ['--roles', '1', '--targets', '-5', '--strategies', 'flush'],
            ['--roles', '1', '--targets', '1', '--strategies', '__missing__'],
        ):
            with self.subTest(argv=argv):
                with redirect_stderr(StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        bench.main(argv)
                self.assertNotEqual(raised.exception.code, 0)

        self.assertEqual(
            bench.parse_int_list('1,3-4', allow_ranges=True, name='角色'),
            [1, 3, 4])
        for text, ranges in (('4-1', True), ('abc', True), ('1-3', False),
                             ('', False)):
            with self.subTest(text=text, ranges=ranges):
                with self.assertRaises(ValueError):
                    bench.parse_int_list(text, allow_ranges=ranges, name='值')


if __name__ == '__main__':
    import unittest
    unittest.main()
