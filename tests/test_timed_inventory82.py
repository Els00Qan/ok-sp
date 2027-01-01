"""Schedule settings belong to a dispatch. They must not become manual consent."""
import json
import unittest
from unittest.mock import patch

from tests import test_task_plan


class TimedInventory(unittest.TestCase):
    setUpClass = classmethod(test_task_plan.Dispatch.setUpClass.__func__)
    setUp = test_task_plan.Dispatch.setUp

    def timed_handoff(self, accepted):
        p, q = self.p, self.q
        p.cafe_claim.setChecked(False)
        p.daily_gift.setChecked(False)
        p.vine_claim.setChecked(False)
        prior = q.plans.temporary()
        p.child_mode = True
        q.ready = True
        frozen = dict(prior, daily_gift=True, cafe_claim=True, vine_claim=True)
        q.j.timed_options = frozen
        q.j.paid = True
        seen = []
        def handoff(task):
            import child_link
            seen.append(child_link.snapshot(p, task)['temporary'])
            return accepted
        with patch.object(q.j, 'scheduled', return_value=True), \
             patch.object(p.child_control, 'start', side_effect=handoff), \
             patch.object(q, 'busy', return_value=False), \
             patch.object(p.updates, 'busy', return_value=False):
            q.tick(0)
        self.assertEqual(seen, [frozen])
        self.assertIsNone(q.plans.before_timed)
        self.assertEqual(q.plans.temporary(), prior)
        p.save_config()
        saved = json.loads(p.cfgpath.read_text('utf8'))
        self.assertFalse(saved['daily_gift'] or saved['cafe_claim'])

    def test_rejected_child_dispatch_restores_previous_claims(self):
        self.timed_handoff(False)

    def test_child_keeps_snapshot_but_local_switches_are_restored(self):
        self.timed_handoff(True)

    def test_actual_child_session_rejection_cannot_leave_any_spending_enabled(self):
        p, q = self.p, self.q
        p.child_mode = True
        q.ready = True
        prior = q.plans.temporary()
        q.j.timed_options = dict(prior, daily_gift=True, cafe_claim=True, vine_claim=True)
        with patch.object(p, 'session', 'bound'), \
             patch.object(q.j, 'scheduled', return_value=True), \
             patch.object(p.updates, 'busy', return_value=False), \
             patch('child_desktop.ensure_connected') as connect:
            q.tick(0)
            self.assertIn('账号绑定', p.child_control._last_status_text)
            self.assertFalse(p.child_control.active)
            connect.assert_not_called()
        self.assertEqual(q.plans.temporary(), prior)
        self.assertIsNone(q.plans.before_timed)

    def delayed_game(self, outcome, manual=True):
        from unittest.mock import Mock
        import game_start
        p, q = self.p, self.q
        p.child_mode = False
        p.auto_start_game.setChecked(True)
        p.running_game_only.setChecked(False)
        p.launcher_path = 'dummy-launcher.exe'
        p.launcher_setup_done = True
        p.vine_claim.setChecked(manual)
        p.cafe_claim.setChecked(manual)
        p.daily_gift.setChecked(manual)
        prior = q.plans.temporary()
        frozen = dict(prior, daily_gift=not manual, cafe_claim=not manual, vine_claim=not manual)
        q.ready = True
        q.j.order = ['vine', 'daily']
        q.j.timed_options = frozen
        q.j.paid = True
        jobs = []
        def launcher(host, done, fail, **kwargs):
            jobs.append((done, fail))
            return Mock()
        with patch.object(q.j, 'scheduled', return_value=True), \
             patch.object(p.updates, 'busy', return_value=False), \
             patch.object(p, 'window_guard', Mock()), \
             patch('screen.locate', return_value=0) as window, \
             patch('child_game._GameEntry', side_effect=launcher), \
             patch.object(q, 'prepare_next') as launch:
            q.tick(0)
            self.assertEqual(len(jobs), 1)
            self.assertFalse(q.running or q.j.pending)
            finish, fail = jobs[0]
            if outcome == 'success':
                window.return_value = 102
                finish()
                launch.assert_called_once()
                self.assertTrue(q.running)
                self.assertEqual(q.plans.temporary(), frozen)
                q.interrupt()
            else:
                if outcome == 'cancel':
                    self.assertTrue(game_start.cancel(p))
                    p._game_boot.stop.set.assert_called_once()
                fail('已取消' if outcome == 'cancel' else '游戏未启动')
                finish()  # stale late callback
                launch.assert_not_called()
                self.assertFalse(q.running or q.j.pending)
        self.assertEqual(q.plans.temporary(), prior)
        self.assertIsNone(q.plans.before_timed)

    def test_cold_start_does_not_inherit_manual_consent(self):
        self.delayed_game('success')

    def test_cold_start_keeps_only_explicit_scheduled_consent(self):
        self.delayed_game('success', manual=False)

    def test_cold_start_failure_keeps_manual_options(self):
        self.delayed_game('failure')

    def test_cancelled_cold_start_ignores_late_callback(self):
        self.delayed_game('cancel')
