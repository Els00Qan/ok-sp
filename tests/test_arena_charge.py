"""Bright arena effects, Tinsley charge continuity and defense priority."""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A
from combat import active
from tests.test_character_rotation import battle_as
from tests.test_rotation_feedback import FRAME, tick_at


# guard, dodge, E, Q, health ornament, objective. Three independent
# interruptions in a 720p challenge. All numbers are frame scores.
FLASHES = (
    (.841, .867, .512, .465, .441, .959),
    (.354, .845, .617, .607, .898, .968),
    (.522, .683, .699, .543, .846, .854),
    (.306, .591, .681, .567, .897, .870),
    (.457, .668, .699, .589, .929, .681),
    (.468, .685, .638, .598, .929, .746),
)


@contextmanager
def arena():
    marks = dict(clock=.81, enemy=.58, exit=.95, objective=.90)
    with patch('combat.hud_scores', return_value=FLASHES[0]) as hud, \
            patch('hotel.score', side_effect=lambda _, k: marks.get(k, 0.)), \
            patch('rotation_trial.active_slot', return_value=2) as slot, \
            patch('rotation_trial.read_portrait', return_value='1509') as face, \
            patch('rotation_trial.skill_signal', side_effect=lambda _, rid, key: key == 'Q') as icon:
        yield marks, hud, slot, face, icon


class TimedArena(TestCase):
    def test_flash_requires_a_clock_target_exit_and_verified_live_character(self):
        with arena() as (marks, hud, slot, face, icon):
            for metric in FLASHES:
                hud.return_value = metric
                self.assertTrue(active(FRAME))
                self.assertFalse(active(FRAME[:, :, 0]))
                for missing, value in marks.copy().items():
                    marks[missing] = .1
                    self.assertFalse(active(FRAME), missing)
                    marks[missing] = value
                for source in (slot, face):
                    value = source.return_value
                    source.return_value = None
                    self.assertFalse(active(FRAME))
                    source.return_value = value
                check = icon.side_effect
                for absent in (None, False):
                    icon.side_effect = None
                    icon.return_value = absent
                    self.assertFalse(active(FRAME))
                icon.side_effect = check

    def test_unrelated_bright_widgets_do_not_count(self):
        with arena() as (_, hud, *_):
            for values in ((.2, .9, .7, .6, .9, .9), (.50, .50, .7, .6, .9, .9),
                           (.4, .83, .3, .4, .92, .95), (.4, .8, .7, .6, .38, .95),
                           (.5, .8, .7, .6, .9, .3), (.40, .85, .95, .9, .64, .97)):
                hud.return_value = values
                self.assertFalse(active(FRAME))

    def start_charge(self, s, d, actions):
        def dispatch(_, key, seen, cfg, *args):
            cfg['attempt'].pressed_at = s['clock']
            return True

        def release():
            edge = d.auto_edge
            if edge and edge.released_at is None:
                edge.released_at = s['clock']
            return True

        s['dispatch_impl'] = dispatch
        hold = patch.object(d.holds, 'release', side_effect=release)
        hold.start()
        self.addCleanup(hold.stop)
        s['sight'] = False
        for i in range(10, 30):
            tick_at(s, d, i/20)
            if actions:
                break
        self.assertEqual(actions, [HOLD_A])
        return s['clock']

    def test_charge_survives_effects_and_fires_only_after_meter_and_scope(self):
        with battle_as('1509', bars=dict(lance=0, heavy=0)) as (s, d, j, actions), arena() as (_, hud, *_):
            start = self.start_charge(s, d, actions)
            for i in range(1, 84):
                s['clock'] = start+i/20
                hud.return_value = FLASHES[i % len(FLASHES)]
                if not active(FRAME):
                    d.interrupt(s['clock'], lost=True)
                else:
                    s['meters']['1509', 'lance'] = (0 if i < 42 else 33 if i < 56 else
                                                     67 if i < 72 else 100)
                    s['meters']['1509', 'heavy'] = 100 if i >= 82 or i == 14 else 0
                    tick_at(s, d, s['clock'])
                if i < 83:
                    self.assertEqual(d.rotation.cycle.held, HOLD_A)
                self.assertEqual(actions, [HOLD_A])
            self.assertFalse(d.rotation.cycle.held)
            releases = [e for e in j.snapshot() if e['kind'] == 'rotation_release']
            self.assertEqual([(r['held_ms'], r['reason']) for r in releases], [(4150, '重弹已装填')])
            fired = 0
            for i in range(84, 220):
                s['sight'] = i >= 115
                previous = len(actions)
                tick_at(s, d, start+i/20)
                if len(actions) == previous:
                    continue
                if actions[-1] == 'trial_E':
                    s['lit']['E'] = False
                elif actions[-1] == 'attack':
                    self.assertGreater(i, 115)
                    fired += 1
                    self.assertLessEqual(fired, 4)
                    s['meters']['1509', 'lance'] = (67, 33, 0, 0)[fired-1]
                    if fired == 4:
                        s['meters']['1509', 'heavy'] = 0
                else:
                    break
            self.assertEqual(actions, [HOLD_A, 'trial_E'] + ['attack']*4 + ['trial_Q'])
            self.assertEqual(d.rotation.cycle.rounds_verified, 4)

    def test_guard_dodge_manual_and_real_hud_loss_still_release_immediately(self):
        for cause in ('guard', 'dodge', 'manual', 'lost'):
            with self.subTest(cause=cause), battle_as('1509', bars=dict(lance=0, heavy=0)) as row:
                s, d, j, actions = row
                start = self.start_charge(s, d, actions)
                edge = d.auto_edge
                s['clock'] = start+.20
                d.interrupt(s['clock'], defense=cause if cause in ('guard', 'dodge') else '',
                            lost=cause == 'lost')
                self.assertEqual(edge.released_at, s['clock'])
                self.assertFalse(d.rotation.cycle.held)
                self.assertEqual(actions, [HOLD_A])
