"""Offline tests for the pure recording-to-axis converter. No device or network."""
import json
import math
from tempfile import TemporaryDirectory
from unittest import TestCase

from axis_import import Preview
from axis_record import MAX_TIME, TAP_SECONDS, build_recording
from combo_axis import ComboAxis
from combo_engine import MAX_ARG
from role_policy import Policies, clean_axis_name, parse_plan, validated_import

TEAM = ['1004', '1011', '1003', '1507']


class RecordingMappingTests(TestCase):
    def test_full_recording_maps_actions_and_preserves_timeline(self):
        events = [
            (0.0, 'E', 0.08),
            (0.5, 'attack', 0.05),
            (0.8, 'attack', 1.25),
            (2.2, 'Q', 0.06),
            (2.5, 'switch', 3),
            (2.6, 'E', 1.4),
            (4.2, 'attack', 0.05),
        ]
        result = build_recording(TEAM, events, name='录制 Demo', repeat=True, opener=2)
        self.assertIsInstance(result, Preview)
        axis = result.axis
        self.assertEqual(axis['entry'],
                         'E,l_click,l_hold(1.25),Q,switch(3),holdE(1.4),l_click')
        self.assertEqual(axis['opener'], 2)
        self.assertEqual(axis['name'], '录制 Demo')
        self.assertEqual(axis['version'], 3)
        self.assertEqual(axis['roles'], {})
        self.assertEqual(axis['timeline'], dict(
            team=TEAM, repeat=True, ticks=[0, 0, 5, 8, 22, 25, 26, 42]))
        self.assertEqual(result.notes, ())
        self.assertEqual(len(result.lines), 8)
        self.assertIn('按顺序循环', result.lines[0])
        self.assertTrue(any('switch(3)' in line for line in result.lines[1:]))
        self.assertTrue(any('holdE(1.4)' in line for line in result.lines[1:]))
        self.assertEqual(validated_import(axis)['timeline'], axis['timeline'])

    def test_short_presses_and_holds_use_expected_commands(self):
        events = [
            (0.0, 'attack', 0),
            (0.5, 'attack', TAP_SECONDS),
            (1.0, 'attack', 2),
            (1.5, 'attack', 2.5),
            (2.0, 'E', 0),
            (2.5, 'E', TAP_SECONDS),
            (3.0, 'E', 3),
            (3.5, 'E', 1.25),
            (4.0, 'Q', 0),
            (4.5, 'Q', TAP_SECONDS),
            (5.0, 'Q', .5),
        ]
        result = build_recording(TEAM, events)
        self.assertEqual(
            result.axis['entry'],
            'l_click,l_click,l_hold(2),l_hold(2.5),E,E,holdE(3),holdE(1.25),'
            'Q,Q,Q(0.5)')

    def test_first_event_starts_timeline_and_later_gaps_are_kept(self):
        events = [(1.25, 'E', 0.05), (1.75, 'Q', 0.05), (2.25, 'attack', 0.05)]
        result = build_recording(TEAM, events)
        self.assertEqual(result.axis['entry'], 'E,Q,l_click')
        self.assertEqual(result.axis['timeline']['ticks'], [0, 0, 5, 10])

    def test_switches_and_repeated_attacks_keep_order_and_count(self):
        events = [
            (0.0, 'switch', 4),
            (0.1, 'attack', 0.02),
            (0.1, 'attack', 0.02),
            (0.3, 'attack', 0.02),
            (0.4, 'E', 0.05),
            (0.5, 'switch', 2),
        ]
        result = build_recording(TEAM, events, opener=1)
        self.assertEqual(result.axis['entry'],
                         'switch(4),l_click,l_click,l_click,E,switch(2)')
        self.assertEqual(result.axis['timeline']['ticks'], [0, 0, 1, 1, 3, 4, 5])
        self.assertEqual(result.axis['entry'].count('l_click'), 3)
        self.assertTrue(result.lines[-1].endswith('switch(2)'))

    def test_overlapping_long_hold_is_reported_without_dropping_events(self):
        events = [(0.0, 'attack', 1.0), (0.5, 'E', 0.05), (1.5, 'E', 0.05)]
        result = build_recording(TEAM, events)
        self.assertEqual(result.axis['entry'], 'l_hold(1),E,E')
        self.assertEqual(result.axis['timeline']['ticks'], [0, 0, 5, 15])
        self.assertEqual(len(result.notes), 1)
        self.assertIn('重叠', result.notes[0])
        self.assertIn('长按', result.notes[0])
        held = build_recording(TEAM, [(0.0, 'E', 1.0), (0.5, 'Q', 0.05)])
        self.assertEqual(held.axis['entry'], 'holdE(1),Q')
        self.assertTrue(held.notes)
        touching = build_recording(TEAM, [(0.0, 'attack', .5), (.5, 'E', 0.05)])
        self.assertEqual(touching.axis['entry'], 'l_hold(0.5),E')
        self.assertEqual(touching.notes, ())

    def test_repeat_option_is_preserved_without_auto_trimming(self):
        events = [
            (0.0, 'E', 0.05), (0.2, 'Q', 0.05), (0.4, 'attack', 0.05),
            (0.6, 'E', 0.05), (0.8, 'Q', 0.05), (1.0, 'attack', 0.05),
        ]
        for repeat in (False, True):
            result = build_recording(TEAM, events, repeat=repeat)
            self.assertIs(result.axis['timeline']['repeat'], repeat)
            self.assertEqual(result.axis['entry'], 'E,Q,l_click,E,Q,l_click')
            self.assertEqual(result.axis['timeline']['ticks'], [0, 0, 2, 4, 6, 8, 10])
        for bad in (1, 0, 'yes', None, []):
            with self.subTest(repeat=bad), self.assertRaises(ValueError):
                build_recording(TEAM, [(0.0, 'E', 0.05)], repeat=bad)

    def test_inputs_are_not_mutated_and_result_is_deterministic(self):
        team = list(TEAM)
        events = [(0.0, 'attack', 0.05), (0.5, 'switch', 3), (0.8, 'E', 0.4)]
        before_team, before_events = list(team), list(events)
        first = build_recording(team, events, name='Stable', opener=2)
        second = build_recording(team, events, name='Stable', opener=2)
        self.assertEqual(first, second)
        self.assertEqual(team, before_team)
        self.assertEqual(events, before_events)


class RecordingValidationTests(TestCase):
    def test_execute_and_unsupported_actions_are_rejected(self):
        for action, value in (('execute', 0), ('execute', .5), ('R', .05),
                              ('e', .05), ('Q ', .05), ('move', .1), ('', 0)):
            with self.subTest(action=action), self.assertRaises(ValueError):
                build_recording(TEAM, [(0.0, action, value)])
        for action in (None, 1, True, b'Q'):
            with self.subTest(action=action), self.assertRaises(ValueError):
                build_recording(TEAM, [(0.0, action, 0.05)])

    def test_invalid_team_opener_and_name_are_handled(self):
        for team in ([TEAM[0], TEAM[1], TEAM[2]], TEAM + ['1001'],
                     [TEAM[0], TEAM[0], TEAM[1], TEAM[2]],
                     ['9999', TEAM[1], TEAM[2], TEAM[3]],
                     [1004, TEAM[1], TEAM[2], TEAM[3]], None, 'TEAM', {}):
            with self.subTest(team=team), self.assertRaises(ValueError):
                build_recording(team, [(0.0, 'E', 0.05)])
        for opener in (0, 5, -1, True, False, 1.0, '1', None):
            with self.subTest(opener=opener), self.assertRaises(ValueError):
                build_recording(TEAM, [(0.0, 'E', 0.05)], opener=opener)
        self.assertEqual(build_recording(TEAM, [(0.0, 'E', 0.05)]).axis['opener'], 1)
        for raw in ('', '  Demo  ', 'a/b:c*?', 'CON', 'x' * 40, 123, None):
            with self.subTest(name=raw):
                result = build_recording(TEAM, [(0.0, 'E', 0.05)], name=raw)
                name, error = clean_axis_name(result.axis['name'])
                self.assertIsNone(error)
                self.assertEqual(name, result.axis['name'])
                self.assertLessEqual(len(result.axis['name']), 32)

    def test_invalid_events_times_and_switch_slots_are_rejected(self):
        for events in (None, [], 'E', {}, [(0.0, 'E')], [(0.0, 'E', 0.05, 1)],
                       ['bad']):
            with self.subTest(events=type(events)), self.assertRaises(ValueError):
                build_recording(TEAM, events)
        for bad in (-0.001, math.nan, math.inf, -math.inf, True, '0', None,
                    MAX_TIME + 0.01, 601):
            with self.subTest(time=bad), self.assertRaises(ValueError):
                build_recording(TEAM, [(bad, 'E', 0.05)])
        with self.assertRaises(ValueError):
            build_recording(TEAM, [(1.0, 'E', 0.05), (0.9, 'Q', 0.05)])
        self.assertEqual(build_recording(TEAM, [(MAX_TIME, 'E', 0.05)]).axis['timeline']['ticks'],
                         [0, 0])
        for value in (0, 5, -1, 2.0, True, '2', None):
            with self.subTest(slot=value), self.assertRaises(ValueError):
                build_recording(TEAM, [(0.0, 'switch', value)])

    def test_invalid_durations_and_overlong_actions_are_rejected(self):
        for action in ('E', 'Q', 'attack'):
            for value in (-0.01, math.nan, math.inf, True, '0.1', None):
                with self.subTest(action=action, value=value), self.assertRaises(ValueError):
                    build_recording(TEAM, [(0.0, action, value)])
        for action, limit in (('E', MAX_ARG['holdE']), ('attack', MAX_ARG['l_hold']),
                              ('Q', MAX_ARG['Q'])):
            with self.subTest(action=action, limit=limit):
                build_recording(TEAM, [(0.0, action, limit)])
                with self.assertRaises(ValueError):
                    build_recording(TEAM, [(0.0, action, limit + 0.01)])

    def test_long_recordings_are_complete_and_switch_only_takes_are_rejected(self):
        for count in (200, 201, 257, 1024):
            with self.subTest(count=count):
                axis = build_recording(TEAM, [(0.0, 'Q', 0.0)] * count).axis
                self.assertEqual(axis['entry'], ','.join(['Q'] * count))
                self.assertEqual(axis['timeline']['ticks'], [0] * (count + 1))
        for events in ([(0.0, 'switch', 2)],
                       [(0.0, 'switch', 2), (0.5, 'switch', 3)]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                build_recording(TEAM, events)


class RecordingStorageAndPlaybackTests(TestCase):
    def test_native_save_round_trip_and_timeline_playback(self):
        events = [(0.0, 'attack', 0.05), (0.5, 'E', 0.05),
                  (1.0, 'switch', 3), (1.3, 'Q', 0.05)]
        result = build_recording(TEAM, events, name='Recorded', opener=2)
        with TemporaryDirectory() as folder:
            policy = Policies(folder)
            self.assertIsNone(policy.import_axis('Recorded', result.axis))
            self.assertEqual(json.loads(policy.path.read_text('utf8')), result.axis)
            reopened = Policies(folder)
            self.assertEqual(reopened.timeline, result.axis['timeline'])
            self.assertEqual(parse_plan(reopened.plan())['timeline'],
                             result.axis['timeline'])
        player = ComboAxis(TEAM, {}, result.axis['entry'], result.axis['opener'])
        player.configure(TEAM, result.axis)
        self.assertFalse(player.errors)
        moves, slot = [], 1
        for i in range(400):
            now = i * .05
            move = player.observe(now, slot, True, True)
            if move and move != 'idle':
                moves.append(move)
                player.sent(now, move)
                if move.isdigit():
                    slot = int(move)
            if player.entry_done:
                break
        self.assertTrue(player.entry_done)
        self.assertEqual(moves, ['2', 'trial_mdown', 'trial_mup', 'E', '3', 'Q'])
