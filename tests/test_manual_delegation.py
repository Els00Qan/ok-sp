"""Exercise real combat dispatch against the repository's in-memory Win32 fixture."""
from types import SimpleNamespace
from unittest.mock import Mock, patch
import threading

import win32con as wc

import actions
from tests.test_input_lifecycle import InputFixture
from tests.test_defense_gap import axis


class ManualDelegation(InputFixture):
    h = 42

    def prepare(self, script):
        self.mode('foreground')
        self.watchers = Mock()
        self.enterContext(patch.object(actions, 'threading', SimpleNamespace(
            Thread=self.watchers, Event=threading.Event, RLock=threading.RLock)))
        r = self.enterContext(axis(script))
        self.enterContext(patch('rotation_driver.down', side_effect=actions.down))
        r.attack = self.attack
        r.state['dispatch_impl'] = actions.perform
        self.addCleanup(r.director.reset)
        self.r = r
        return r

    def control(self, now, prompt=''):
        self.now = now
        owned = self.r.feed(now, prompt)
        if not owned:
            self.update(reaction=bool(prompt))
        return owned

    def test_real_posted_q_does_not_look_like_a_physical_press(self):
        r = self.prepare('Q(.5), switch(2)')
        self.assertTrue(self.control(10.45))
        self.assertTrue(self.control(10.55))
        self.assertFalse(self.physical)
        self.assertEqual(self.count(wc.WM_KEYDOWN), 1)
        self.assertEqual(self.count(wc.WM_KEYUP), 0)
        self.assertEqual(r.director.rotation.held, {'Q': 'trial_up:Q'})
        self.manual.add(81)
        self.assertTrue(self.control(10.65))
        self.assertFalse(r.director.rotation.held)
        self.assertTrue(self.control(10.68))
        self.assertEqual(self.count(wc.WM_KEYUP), 1)
        self.send.assert_not_called()

    def test_delegated_left_down_is_released_for_physical_input(self):
        r = self.prepare('attack(1), switch(2)')
        self.assertFalse(self.control(10.45))
        self.assertFalse(self.control(10.55))
        self.assertTrue(self.attack.held)
        self.assertFalse(self.control(10.67))
        self.assertTrue(self.attack.held)
        self.manual.add(81)
        self.control(10.78)
        self.assertFalse(self.attack.held)
        self.assertEqual([m for m in self.messages if m[0] == 'attack'],
                         [('attack', False, 1), ('attack', True, 1)])
        self.assertAlmostEqual(r.director.rotation.attack_until, 11.45)
        self.assertFalse(r.moves)

    def test_new_attack_offer_cannot_expire_before_manual_key_is_released(self):
        r = self.prepare('attack(.5), switch(2)')
        self.manual.add(81)
        self.control(10.45)
        self.control(10.65)
        self.assertFalse(self.messages)
        self.assertEqual(r.director.rotation.attack_until, 0.)
        self.manual.clear()
        for t in (10.80, 11.05, 11.15, 11.25):
            self.control(t)
        self.assertTrue(self.attack.held)
        self.assertFalse(r.moves)

    def test_player_takeover_lifts_direction_before_delegating_attack(self):
        r = self.prepare('keydown(A),attack(.5),keyup(A),switch(2)')
        self.assertTrue(self.control(10.45))
        self.assertEqual(self.count(wc.WM_KEYDOWN), 1)
        self.manual.add(69)
        self.control(10.56)
        self.assertEqual(self.count(wc.WM_KEYUP), 1)
        self.assertFalse(r.director.rotation.held)
        self.assertFalse(r.director.rotation.attack_until)
        self.manual.clear()
        for t in (10.86, 11.02, 11.16):
            self.control(t)
        self.assertTrue(self.attack.held)
        self.assertEqual(self.count(wc.WM_KEYDOWN), 1)
        self.assertEqual(self.count(wc.WM_KEYUP), 1)

    def test_background_typing_does_not_block_target_window_attack(self):
        r = self.prepare('attack(1), switch(2)')
        self.mode('background')
        r.director.background = True
        self.cfg.update(background=True, combat_background=True)
        self.manual.add(81)
        self.assertFalse(self.control(10.45))
        self.assertFalse(self.control(10.55))
        self.assertEqual(self.count(wc.WM_LBUTTONDOWN), 1)
        self.assertFalse(self.attack.held)
        self.assertTrue(self.attack.posted)
        self.send.assert_not_called()

    def test_daily_director_receives_current_route(self):
        from rotation_driver import Director
        from tests.test_defense_routes import DefenseRoutes, frame
        original = Director.control
        for bg in (False, True):
            routes = []
            def observe(driver, *args, **kwargs):
                routes.append(driver.background)
                return original(driver, *args, **kwargs)
            with self.subTest(background=bg), patch.object(Director, 'control', observe):
                DefenseRoutes().replay('daily', bg, [frame(t) for t in (1., 1.1, 1.2)],
                                       rotation=True)
                self.assertTrue(routes)
                self.assertTrue(all(route is bg for route in routes), routes)

    def test_latched_warning_releases_real_posted_hold_exactly_once(self):
        r = self.prepare('Q(.5), switch(2)')
        self.assertFalse(self.control(10.45, 'guard'))
        for t in (10.54, 10.73, 10.85):
            self.control(t, 'guard')
        self.control(10.88)
        self.control(10.91)
        self.assertEqual(self.count(wc.WM_KEYDOWN), 1)
        self.assertEqual(self.count(wc.WM_KEYUP), 0)
        self.assertTrue(self.control(10.94, 'guard'))
        self.assertTrue(self.control(11.04, 'guard'))
        self.assertEqual(self.count(wc.WM_KEYUP), 1)
        self.assertEqual(r.moves, ['trial_down:Q'])
        self.assertFalse(r.director.rotation.held)
        self.assertFalse(self.physical)
