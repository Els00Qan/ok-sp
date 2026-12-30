"""Targeted regression tests for #61 switch / execute / fallback targets.

These tests stay offline: they compile scripts and drive ComboAxis directly,
simulating the driver's observe / sent / executed protocol without input.
"""
import unittest

from combo_axis import ComboAxis, EXECUTE_WAIT, SWITCH_SETTLE
from combo_engine import compile_combo, describe

ROSTER = ('1502', '1509', '1001', '1501')


def axis_for(rid, script, roster=ROSTER, entry='', opener=0, fallback=''):
    axis = ComboAxis(roster, {rid: script}, entry, opener, fallback)
    assert not axis.errors, axis.errors
    return axis


def settle(axis, slot, now=0., e=True, q=True):
    """Two frames adopt the first slot; the next observe runs the script."""
    axis.observe(now, slot, e, q)
    return axis.observe(now + .1, slot, e, q)


class SwitchSyntaxTests(unittest.TestCase):
    def test_original_switch_one_to_four_step_structure_is_preserved(self):
        for slot in (1, 2, 3, 4):
            steps, error = compile_combo(f'switch({slot})')
            self.assertIsNone(error)
            self.assertEqual(steps, [('switch', slot)])

    def test_extended_targets_compile_and_bad_targets_fail(self):
        for script in ('switch(5)', 'switch(6)', 'switch(1502)',
                       'switch(2, 4)', 'switch(1502, 4)', 'switch(5, 1502)'):
            self.assertIsNone(compile_combo(script)[1], script)
        for bad in ('switch()', 'switch(0)', 'switch(7)', 'switch(1, 2, 3)',
                    'switch(True)', 'switch(1502.5)', 'switch(100)', 'switch(10000)'):
            self.assertTrue(compile_combo(bad)[1], bad)

    def test_execute_family_syntax_and_f_cycle_keys_are_disabled(self):
        self.assertEqual(compile_combo('execute')[0], [('execute',)])
        self.assertEqual(compile_combo('F')[0], [('execute',)])
        for script in ('F()', 'F(2)', 'F(1502)', 'if_(Q, F(1502))'):
            self.assertIsNone(compile_combo(script)[1], script)
        for bad in ('execute(1)', 'F(5)', 'F(6)', 'F(0)', 'F(7)',
                    'F(1, 2)', 'F(True)', 'F(100)', 'F(10000)'):
            self.assertTrue(compile_combo(bad)[1], bad)
        names = {name for name, *_ in describe()}
        self.assertIn('F', names)
        self.assertIn('execute', names)
        self.assertNotIn('arc', names)


class SwitchTargetTests(unittest.TestCase):
    def test_role_id_switch_waits_for_slot_avatar_confirmation(self):
        axis = axis_for('1502', 'switch(1509), switch(4)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')
        axis.sent(.2, '2')
        self.assertEqual(axis.target, 2)
        # Old slot still on screen: no confirmation and no advance.
        axis.observe(.3, 1, True, True)
        self.assertEqual(axis.switches, 0)
        # Switching target is confirmed only after the new slot is seen.
        axis.observe(.5, 2, True, True)
        axis.observe(.6, 2, True, True)
        self.assertEqual(axis.switches, 1)
        self.assertIsNone(axis.target)

    def test_dual_targets_prefer_first_available_and_skip_missing_roles(self):
        axis = axis_for('1502', 'switch(1509, 1501)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')

        axis = axis_for('1502', 'switch(9999, 3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '3')

        axis = axis_for('1502', 'switch(9998, 9999), switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '3')

    def test_dual_target_already_on_first_slot_does_not_try_second(self):
        axis = axis_for('1502', 'switch(1, 2), switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '3')

    def test_cycle_keys_wait_for_delivery_then_animation_without_repeating(self):
        for key in ('5', '6'):
            with self.subTest(key=key):
                axis = axis_for('1502', f'switch({key})')
                settle(axis, 1)
                self.assertEqual(axis.observe(.2, 1, True, True), key)
                axis.rejected()
                # Rejected input must not consume the step or start the wait.
                self.assertEqual(axis._cycle_until, 0.)
                self.assertEqual(axis.observe(.25, 1, True, True), key)
                axis.sent(.3, key)
                self.assertEqual(axis._cycle_until, .3 + SWITCH_SETTLE)
                self.assertIsNone(axis.target)
                self.assertEqual(axis.retries, 0)
                self.assertEqual(axis.observe(.4, 1, True, True), 'idle')
                # After the animation the looping step may propose it again.
                later = .3 + SWITCH_SETTLE + .01
                self.assertEqual(axis.observe(later, 1, True, True), key)

    def test_alias_roles_find_each_other_for_switching(self):
        axis = ComboAxis(('1502', '1002', '1509', '1501'),
                         {'1502': 'switch(1001)'})
        self.assertFalse(axis.errors)
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')

        axis = ComboAxis(('1502', '1001', '1509', '1501'),
                         {'1502': 'switch(1002)'})
        self.assertFalse(axis.errors)
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')

    def test_alias_scripts_prefer_exact_id_and_keep_both(self):
        roster = ('1002', '1502', '1509', '1501')
        both = ComboAxis(roster, {'1002': 'switch(2)', '1001': 'switch(3)'})
        self.assertFalse(both.errors)
        self.assertIn('1002', both.combos)
        self.assertIn('1001', both.combos)
        settle(both, 1)
        self.assertEqual(both.observe(.2, 1, True, True), '2')

        fallback = ComboAxis(roster, {'1001': 'switch(3)'})
        self.assertFalse(fallback.errors)
        settle(fallback, 1)
        self.assertEqual(fallback.observe(.2, 1, True, True), '3')

        reverse = ComboAxis(('1001', '1502', '1509', '1501'),
                            {'1002': 'switch(3)'})
        self.assertFalse(reverse.errors)
        settle(reverse, 1)
        self.assertEqual(reverse.observe(.2, 1, True, True), '3')

        empty_exact = ComboAxis(roster, {'1002': '', '1001': 'switch(3)'})
        self.assertFalse(empty_exact.errors)
        settle(empty_exact, 1)
        self.assertEqual(empty_exact.observe(.2, 1, True, True), '3')


class ExecuteTargetTests(unittest.TestCase):
    def test_bare_execute_and_f_use_the_existing_execute_step(self):
        for command in ('execute', 'F'):
            with self.subTest(command=command):
                axis = axis_for('1502', command + ', switch(3)')
                settle(axis, 1)
                self.assertEqual(axis.observe(.2, 1, True, True), 'idle')
                axis.execution_ready = True
                self.assertEqual(axis.observe(.3, 1, True, True), 'execute')
                axis.executed(.3, True)
                self.assertEqual(axis.observe(.4, 1, True, True), '3')

    def test_bare_execute_still_times_out_and_moves_on(self):
        axis = axis_for('1502', 'execute, switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), 'idle')
        later = .2 + EXECUTE_WAIT + .01
        self.assertEqual(axis.observe(later, 1, True, True), '3')

    def test_f_on_current_slot_uses_execute_without_switching(self):
        axis = axis_for('1502', 'F(1), switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), 'idle')
        axis.execution_ready = True
        self.assertEqual(axis.observe(.3, 1, True, True), 'execute')
        axis.executed(.3, True)
        self.assertEqual(axis.observe(.4, 1, True, True), '3')

    def test_f_role_target_switches_then_uses_existing_execute_driver(self):
        axis = axis_for('1502', 'F(1509), switch(4)')
        settle(axis, 1)
        # The prompt must be visible before switching.
        self.assertEqual(axis.observe(.2, 1, True, True), 'idle')
        axis.execution_ready = True
        self.assertEqual(axis.observe(.3, 1, True, True), '2')
        self.assertEqual(axis.pending_exec, 0)
        axis.sent(.3, '2')
        self.assertEqual(axis.pending_exec, 2)
        self.assertEqual(axis.target, 2)
        # Let the new slot arrive and be adopted.
        axis.observe(.5, 2, True, True)
        axis.observe(.6, 2, True, True)
        self.assertEqual(axis.slot, 2)
        self.assertFalse(axis.execution_ready)
        # No fresh prompt confirmation yet: wait, do not press on the wrong role.
        self.assertEqual(axis.observe(.7, 2, True, True), 'idle')
        axis.execution_ready = True
        self.assertEqual(axis.observe(.8, 2, True, True), 'execute')
        axis.executed(.8, True)
        self.assertEqual(axis.pending_exec, 0)
        # The new role has no script; the consumed switch step is not replayed.
        self.assertIsNone(axis.observe(.9, 2, True, True))

    def test_f_missing_role_is_skipped_and_never_falls_back_to_current(self):
        for script in ('F(9999), switch(3)', 'F(9999)'):
            with self.subTest(script=script):
                axis = axis_for('1502', script)
                settle(axis, 1)
                axis.execution_ready = True
                first = axis.observe(.2, 1, True, True)
                self.assertNotIn(first, ('execute', 'F', 'trial_down:F'))
                if script.endswith('switch(3)'):
                    self.assertEqual(first, '3')
                else:
                    self.assertIn(first, (None, 'idle'))

    def test_f_target_waits_for_prompt_before_switching(self):
        axis = axis_for('1502', 'F(2), switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), 'idle')
        later = .2 + EXECUTE_WAIT + .01
        self.assertEqual(axis.observe(later, 1, True, True), '3')

    def test_f_pending_switch_times_out_without_pressing_on_old_slot(self):
        axis = axis_for('1502', 'F(2), switch(3)')
        settle(axis, 1)
        axis.execution_ready = True
        self.assertEqual(axis.observe(.2, 1, True, True), '2')
        axis.sent(.2, '2')
        self.assertEqual(axis.pending_exec, 2)
        self.assertEqual(axis.observe(.3, 1, True, True), 'idle')
        later = .2 + EXECUTE_WAIT + .01
        self.assertIsNone(axis.observe(later, 1, True, True))
        self.assertEqual(axis.pending_exec, 0)
        self.assertEqual(axis.observe(later + .1, 1, True, True), '3')

    def test_f_alias_role_target_resolves_to_alias_slot(self):
        roster = ('1502', '1002', '1509', '1501')
        axis = ComboAxis(roster, {'1502': 'F(1001), switch(4)'})
        self.assertFalse(axis.errors)
        settle(axis, 1)
        axis.execution_ready = True
        self.assertEqual(axis.observe(.2, 1, True, True), '2')
        axis.sent(.2, '2')
        self.assertEqual(axis.pending_exec, 2)

    def test_f_and_fallback_f_claim_the_axis_execute_driver(self):
        self.assertTrue(ComboAxis(ROSTER, {'1502': 'F(1502)'}).uses_execute)
        self.assertTrue(ComboAxis(ROSTER, {'1502': 'execute'}).uses_execute)
        self.assertTrue(ComboAxis(ROSTER, {}, fallback='F(1502)').uses_execute)
        self.assertFalse(ComboAxis(ROSTER, {'1502': 'E'}).uses_execute)


class FallbackTests(unittest.TestCase):
    def test_default_and_empty_fallback_do_nothing(self):
        axis = ComboAxis(ROSTER, {})
        self.assertFalse(axis.fallback)
        self.assertFalse(axis.fallback_steps)
        settle(axis, 1)
        self.assertIsNone(axis.observe(.2, 1, True, True))
        self.assertFalse(axis.fallback)

    def test_explicit_fallback_runs_even_when_role_script_is_empty(self):
        axis = ComboAxis(ROSTER, {}, fallback='switch(3)')
        self.assertFalse(axis.fallback)
        self.assertTrue(axis.fallback_steps)
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '3')

    def test_unconditional_own_script_never_uses_fallback(self):
        axis = axis_for('1502', 'switch(2)', fallback='switch(3)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')

    def test_all_conditional_script_uses_fallback_only_when_no_branch_hits(self):
        miss = axis_for('1502', 'if_(Q, switch(2))', fallback='switch(3)')
        settle(miss, 1, 0., True, False)
        self.assertEqual(miss.observe(1., 1, True, False), '3')

        hit = axis_for('1502', 'if_(Q, switch(2))', fallback='switch(3)')
        settle(hit, 1, 0., True, True)
        self.assertEqual(hit.observe(.2, 1, True, True), 'idle')
        self.assertEqual(hit.observe(.3, 1, True, True), '2')

    def test_script_with_its_own_unconditional_step_does_not_use_fallback(self):
        axis = axis_for('1502', 'if_(Q, switch(2)), switch(3)',
                        fallback='switch(4)')
        settle(axis, 1, 0., True, False)
        self.assertEqual(axis.observe(1., 1, True, False), '3')

    def test_broken_fallback_is_ignored_and_keeps_role_scripts(self):
        axis = ComboAxis(ROSTER, {'1502': 'switch(2)'}, fallback='bad(')
        self.assertIn('fallback', axis.errors)
        self.assertFalse(axis.fallback_steps)
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), '2')

    def test_timeline_never_auto_falls_back(self):
        axis = ComboAxis(ROSTER, {}, fallback='switch(3)')
        axis.configure(ROSTER, dict(timeline=dict(
            team=list(ROSTER), ticks=[0, 0], repeat=False)))
        settle(axis, 1, 0., True, True)
        self.assertIsNone(axis._role_steps())
        self.assertIsNone(axis.observe(.2, 1, True, True))

    def test_fallback_pass_releases_held_keys(self):
        axis = ComboAxis(ROSTER, {}, fallback='keydown(A)')
        settle(axis, 1)
        self.assertEqual(axis.observe(.2, 1, True, True), 'trial_down:A')
        axis.sent(.2, 'trial_down:A')
        self.assertEqual(axis.pending_release, ('trial_up:A',))
        self.assertFalse(axis.held)

    def test_all_skipped_pass_yields_to_attack_without_inventing_rounds(self):
        for script in ('switch(1)', 'if_(Q, Q)', 'F(1006)', 'switch(1006, 1011)',
                       'if_(Q, Q), switch(1), F(1006)'):
            with self.subTest(script=script):
                axis = axis_for('1502', script)
                settle(axis, 1, q=False)
                for tick in range(60):
                    self.assertIsNone(axis.observe(1. + tick * .1, 1, True, False))
                self.assertEqual(axis.rounds, 0)
                self.assertFalse(axis.fallback)

    def test_miss_is_rechecked_and_timed_wait_still_owns_input(self):
        axis = axis_for('1502', 'if_(Q, Q)')
        settle(axis, 1, q=False)
        self.assertIsNone(axis.observe(1., 1, True, False))
        self.assertEqual(axis.observe(1.1, 1, True, True), 'idle')
        self.assertEqual(axis.observe(1.2, 1, True, True), 'Q')
        axis.sent(1.2, 'Q')
        self.assertEqual(axis.rounds, 1)
        wait = axis_for('1502', 'switch(1), wait(1), switch(2)')
        settle(wait, 1)
        self.assertEqual(wait.observe(1., 1, True, True), 'idle')
        self.assertEqual(wait.observe(1.9, 1, True, True), 'idle')
        self.assertEqual(wait.observe(2.1, 1, True, True), '2')

    def test_conditional_fallback_loop_is_bounded(self):
        axis = axis_for('1502', 'if_(Q, Q)', fallback='if_(Q, Q)')
        settle(axis, 1, 0., True, False)
        result = axis.observe(1., 1, True, False)
        self.assertIsNone(result)
        self.assertEqual(axis.rounds, 0)


if __name__ == '__main__':
    unittest.main()
