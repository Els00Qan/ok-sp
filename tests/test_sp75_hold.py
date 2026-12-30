"""SP75-H tests: same-frame hold confirmation for 1509 loading and 1013 holds under partial HUD occlusion.

Fails before fix (Guard.observe returns None -> worker calls director.interrupt(lost=True),
and same_holder returns False for 1013 held E wings / glare-interfered rims); passes after fix.
"""
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from character_rotation import HOLD_A, HOLD_E
from combat import Guard, active
from rotation_trial import active_slot, same_holder
from tests import test_rotation_trial as portraits
from tests.test_character_rotation import battle_as
from tests.test_gravity_route import PARTY, _wings
from tests.test_rotation_feedback import FRAME, tick_at


OCCLUDED_HUD = (.22, .28, .19, .21, .24, .31)


def _glare_rims(slot, own_white=38, peer_white=20):
    """Simulate arena glow raising a neighbouring rim into the .16..29 margin gap."""
    base = np.zeros(100, np.uint8)
    rims = []
    for i in range(1, 5):
        lit = base.copy()
        count = own_white if i == slot else (peer_white if i == slot % 4 + 1 else 4)
        lit[:count] = 232
        rims.append((base, lit))
    return rims


@contextmanager
def occluded_arena(team=PARTY, slot=2, *, clock=.81):
    guard = Guard()
    marks = {'clock': clock, 'enemy': .12, 'exit': .15, 'objective': .18}
    with patch('combat.hud_scores', return_value=OCCLUDED_HUD) as hud, \
            patch('hotel.score', side_effect=lambda _, k: marks.get(k, 0.)), \
            patch.object(guard, 'cue', return_value=('', ())) as cue:
        yield guard, marks, hud, cue


def worker_frame(row, guard, img, now, *, h=10, cfg=None):
    """Reproduce worker.py / daily.py: guard.observe -> interrupt(lost=True) or director.control."""
    s, d, _, _ = row
    s['clock'] = now
    options = dict(auto_combat=True, guard=True, dodge=True, dodge_ms=0,
                   team_rotation=d.plan, **(cfg or {}))
    d.audio(None, h, now)
    battle = guard.observe(img, now, 0, enabled=options)
    if not battle:
        d.interrupt(now, lost=True)
        return False
    d.control(img, now, None, Mock(), s['dispatch'], h, options, lambda: True, img.shape, guard, battle[2])
    return True


def bind_edges(s, d):
    def dispatch(_h, key, _seen, opts, *_args):
        if key in (HOLD_A, HOLD_E):
            opts['attempt'].pressed_at = s['clock']
        return True

    def release(*_args):
        edge = d.auto_edge
        if edge and edge.released_at is None:
            edge.released_at = s['clock']
        return True

    s['dispatch_impl'] = dispatch
    hook = patch.object(d.holds, 'release', side_effect=release)
    hook.start()
    return hook


class SameFrameHoldContinuity(TestCase):
    def test_tinsley_loading_survives_partial_hud_and_rim_glare_without_new_actions(self):
        frame = portraits.RotationTests.bright_ground(2)
        with battle_as('1509', slot=2, team=PARTY, bars={'lance': 0, 'heavy': 0}, ready='') as row, \
                occluded_arena(PARTY, 2) as (guard, marks, hud, _):
            s, d, j, actions = row
            hook = bind_edges(s, d)
            self.addCleanup(hook.stop)
            s['sight'] = False
            # Full HUD establishes the hold first; weak evidence alone cannot start it.
            self.assertFalse(active(frame))
            self.assertIsNone(guard.observe(frame, .46))
            hud.return_value = (.82, .84, .65, .62, .91, .88)
            for i in range(10, 24):
                worker_frame(row, guard, frame, i / 20)
                if actions:
                    break
            self.assertEqual(actions, [HOLD_A])
            start = s['clock']

            # Occlude HUD and wash rims so active_slot is None and both E/Q are dark.
            hud.return_value = OCCLUDED_HUD
            s['slot'] = None
            rims = _glare_rims(2, own_white=38, peer_white=20)
            with patch('rotation_trial._portrait_rims', return_value=rims), \
                    patch('rotation_trial.read_team', return_value=PARTY), \
                    patch('rotation_trial.skill_signal', return_value=False), \
                    patch('rotation_trial.slot_meter', side_effect=lambda _, r, k: s['meters'].get((r, k))), \
                    patch('rotation_trial.cannon_sight', return_value=False):
                self.assertIsNone(active_slot(frame))
                self.assertFalse(active(frame))  # plain active() negative invariant preserved
                for i in range(1, 84):
                    now = round(start + i / 20, 4)
                    s['meters']['1509', 'lance'] = 0 if i < 38 else 33 if i < 56 else 67 if i < 74 else 100
                    s['meters']['1509', 'heavy'] = 100 if i >= 82 else 0
                    self.assertTrue(worker_frame(row, guard, frame, now))
                    self.assertFalse(guard.in_combat)
                    if i < 83:
                        self.assertEqual(d.rotation.cycle.held, HOLD_A)
                        self.assertEqual(d.auto_edge.holder_at, now)
                # Hold released on full heavy round; weak frame after release cannot start E!
                self.assertFalse(d.rotation.cycle.held)
                s['lit']['E'] = True
                self.assertFalse(worker_frame(row, guard, frame, round(start + 84 / 20, 4)))
                self.assertEqual(actions, [HOLD_A])
                releases = [e for e in j.snapshot() if e['kind'] == 'rotation_release']
                self.assertEqual([(r['reason']) for r in releases], ['重弹已装填'])

    def test_swiftflash_held_e_and_enhanced_charge_survive_occlusion_until_limit_only(self):
        frame = _wings()
        base = portraits.RotationTests.bright_ground(3)
        # Merge portrait hub onto the wings HUD frame.
        frame[490:700, 40:240] = base[490:700, 40:240]
        for mode in ('hold_e', 'hold_a'):
            with self.subTest(mode=mode), \
                    battle_as('1013', slot=3, team=PARTY, ready='E' if mode == 'hold_e' else '') as row, \
                    occluded_arena(PARTY, 3) as (guard, _, hud, _), \
                    patch('rotation_driver.delivery_ready', return_value=mode == 'hold_e'), \
                    patch('rotation_driver.delivery_wings', return_value=mode == 'hold_e'), \
                    patch('rotation_driver.joint_delivery', return_value=0 if mode == 'hold_e' else 100):
                s, d, j, actions = row
                hook = bind_edges(s, d)
                self.addCleanup(hook.stop)
                hud.return_value = (.82, .84, .65, .62, .91, .88)
                expected = HOLD_E if mode == 'hold_e' else HOLD_A
                for i in range(10, 28):
                    worker_frame(row, guard, frame, i / 20)
                    if expected in actions:
                        break
                self.assertEqual(actions, [expected])
                start = s['clock']
                span = .56 if mode == 'hold_e' else .68

                hud.return_value = OCCLUDED_HUD
                s['slot'] = None
                s['lit'] = {'E': False, 'Q': True}
                rims = _glare_rims(3, own_white=40, peer_white=22)
                with patch('rotation_trial._portrait_rims', return_value=rims), \
                        patch('rotation_trial.read_team', return_value=PARTY), \
                        patch('rotation_trial.skill_signal', return_value=None), \
                        patch('rotation_trial.joint_delivery', return_value=None if mode == 'hold_e' else 100):
                    self.assertTrue(same_holder(frame, 3, PARTY, charging=True))
                    for dt in (.10, .25, .40, .50):
                        self.assertTrue(worker_frame(row, guard, frame, round(start + dt, 4)))
                        self.assertEqual(d.rotation.cycle.held, expected)
                    # Exceeding original hold limit must release and never start Q on weak HUD.
                    self.assertFalse(worker_frame(row, guard, frame, round(start + span + .02, 4)))
                    self.assertFalse(d.rotation.cycle.held)
                    self.assertEqual(actions, [expected])

    def test_defense_window_menu_mismatch_duplicate_stamp_and_stalled_load_release(self):
        frame = portraits.RotationTests.bright_ground(2)
        for reason in ('ray_guard', 'ray_dodge', 'window', 'focus', 'menu', 'actor',
                       'same_stamp', 'stalled'):
            with self.subTest(reason=reason), \
                    battle_as('1509', slot=2, team=PARTY, bars={'lance': 0, 'heavy': 0}, ready='') as row, \
                    occluded_arena(PARTY, 2) as (guard, marks, hud, cue):
                s, d, _, actions = row
                hook = bind_edges(s, d)
                self.addCleanup(hook.stop)
                s['sight'] = False
                hud.return_value = (.82, .84, .65, .62, .91, .88)
                for i in range(10, 24):
                    worker_frame(row, guard, frame, i / 20)
                    if actions:
                        break
                self.assertEqual(actions, [HOLD_A])
                start = s['clock']
                hud.return_value = OCCLUDED_HUD
                s['slot'] = None
                rims = _glare_rims(2, own_white=38, peer_white=20)
                with patch('rotation_trial._portrait_rims', return_value=rims), \
                        patch('rotation_trial.read_team', return_value=PARTY) as team_read, \
                        patch('rotation_trial.skill_signal', return_value=False), \
                        patch('rotation_trial.slot_meter', side_effect=lambda _, r, k: s['meters'].get((r, k))), \
                        patch('rotation_trial.cannon_sight', return_value=False), \
                        patch('combat.defense_keys', return_value={'guard': '鼠标右键', 'dodge': 'Shift'}):
                    if reason == 'stalled':
                        for step_no in range(1, 46):
                            worker_frame(row, guard, frame, round(start + step_no * .05, 4))
                            if not d.rotation.cycle.held:
                                break
                        self.assertFalse(d.rotation.cycle.held)
                        self.assertLessEqual(step_no * .05, 2.25)
                        self.assertEqual(actions, [HOLD_A])
                        continue
                    if reason in ('ray_guard', 'ray_dodge'):
                        cue.return_value = (reason[4:], (640, 320))
                    elif reason == 'focus':
                        guard.switch_focus()
                    elif reason == 'menu':
                        marks['clock'] = .10
                        s['meters']['1509', 'lance'] = None
                    elif reason == 'actor':
                        team_read.return_value = PARTY[::-1]
                        s['team'] = PARTY[::-1]
                    stamp = start if reason == 'same_stamp' else round(start + .10, 4)
                    edge = d.auto_edge
                    self.assertIsNotNone(edge)
                    self.assertIsNone(edge.released_at)
                    worker_frame(row, guard, frame, stamp, h=99 if reason == 'window' else 10)
                    self.assertIsNotNone(edge.released_at)
                    self.assertEqual(edge.released_at, s['clock'])
                    if reason == 'window':
                        self.assertIsNone(d.rotation)
                    else:
                        self.assertIsNotNone(d.rotation)
                        self.assertFalse(d.rotation.cycle.held)
                    self.assertIsNone(d.auto_edge)
                    self.assertEqual(actions, [HOLD_A])
