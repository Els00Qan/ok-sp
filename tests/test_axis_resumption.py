"""Replay interruption boundaries without a game, a clock or live input."""
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

from combo_axis import ComboAxis, KEY_WAIT, REPEAT_LIMIT
from local_axis import LocalAxis


TEAM = ('1502', '1509', '1001', '1501')


def enter(axis, slot=1, at=0.):
    axis.observe(at, slot, True, True)
    axis.observe(at + .1, slot, True, True)
    return axis


def combo(script='', *, entry='', ticks=None):
    axis = ComboAxis(TEAM, {TEAM[0]: script}, entry=entry, opener=1 if ticks else 0)
    assert not axis.errors, axis.errors
    if ticks:
        axis.configure(TEAM, dict(timeline=dict(team=list(TEAM), ticks=ticks, repeat=False)))
    return enter(axis)


def drain(axis):
    # Model the driver's ownership of outstanding ups, without dispatching.
    moves = axis.pending_release
    axis.pending_release = ()
    return moves


class DeliveryTests(unittest.TestCase):
    def press(self, axis, now, expected, slot=1, *, uncertain=False):
        self.assertEqual(axis.observe(now, slot, True, True), expected)
        axis.sent(now, expected, uncertain=uncertain)

    def test_preempted_proposals_survive_red_wait_and_adjacent_defense(self):
        for command, move in (
                ('E', 'E'), ('Q', 'Q'), ('switch(3)', '3'), ('switch(5)', '5'),
                ('l_click', 'trial_mdown'), ('r_hold(.2)', 'trial_rdown'),
                ('holdE(.2)', 'trial_down:E'), ('Q(.2)', 'trial_down:Q'),
                ('walk(W,.2)', 'trial_down:W'), ('dodge', 'trial_down:SHIFT'),
                ('jump', 'trial_down:SPACE'), ('keydown(A)', 'trial_down:A'),
                ('mousedown', 'trial_mdown')):
            with self.subTest(command=command):
                a = combo(command + ', switch(4)')
                self.assertEqual(a.observe(.9, 1, True, True), move)
                self.assertEqual(a.position(.9)['axis_proposal'], move)
                a.rejected()
                a.interrupt(.91)
                for now in (.92, 1.02, 1.12):
                    a.defend(now)
                a.sent(1.13, move)  # stale callback after cancellation
                self.assertTrue(a.resume_pending)
                self.assertEqual(a.position(1.13)['axis_presses'], 0)
                self.assertFalse(a.target or a.step or a.held or a.pending_release)
                for now in (1.2, 1.4):
                    self.assertIsNone(a.observe(now, 1, True, True))
                self.press(a, 1.5, move)
                a.sent(1.51, move)  # duplicate callback cannot advance twice
                self.assertFalse(a.resume_pending)
                self.assertEqual(a.position(1.51)['axis_presses'], 1)
                self.assertEqual(a.step, 0 if move == '3' else 1)

    def test_already_pressed_edges_are_released_once_and_never_replayed(self):
        for command, down, up in (
                ('l_click(.4)', 'trial_mdown', 'trial_mup'),
                ('r_hold(.4)', 'trial_rdown', 'trial_rup'),
                ('walk(A,.4)', 'trial_down:A', 'trial_up:A'),
                ('dodge', 'trial_down:SHIFT', 'trial_up:SHIFT'),
                ('holdE(.5)', 'trial_down:E', 'trial_up:E'),
                ('Q(.5)', 'trial_down:Q', 'trial_up:Q'),
                ('keydown(W), keyup(W)', 'trial_down:W', 'trial_up:W'),
                ('keydown(E), keyup(E)', 'trial_down:E', 'trial_up:E'),
                ('mousedown, mouseup', 'trial_mdown', 'trial_mup')):
            with self.subTest(command=command):
                a = combo(command + ', switch(2)')
                self.press(a, .9, down, uncertain=True)
                a.defend(.92)
                a.defend(1.)
                self.assertFalse(a.held or a.timed)
                self.assertEqual(a.observe(1.5, 1, True, True), 'idle')
                self.assertEqual(drain(a), (up,))
                self.assertIsNone(a.observe(1.6, 1, True, True))
                self.press(a, 1.7, '2')
                self.assertEqual(a.position()['axis_presses'], 2)
                self.assertFalse(a.pending_release)

    def test_refused_release_keeps_every_owned_up_and_no_new_down(self):
        a = combo('keydown(A), l_click(.1), switch(2)')
        self.press(a, .9, 'trial_down:A')
        self.press(a, 1., 'trial_mdown')
        self.assertEqual(a.observe(1.15, 1, True, True), 'trial_mup')
        a.rejected()
        a.interrupt(1.2)
        self.assertCountEqual(drain(a), ('trial_up:A', 'trial_mup'))
        self.assertFalse(a.held)
        self.assertIsNone(a.observe(1.65, 1, True, True))
        self.press(a, 1.75, '2')

    def test_skill_veto_releases_a_previous_direction_without_consuming_the_skill(self):
        a = combo('keydown(A),E,keyup(A),switch(2)')
        self.press(a, .9, 'trial_down:A')
        self.assertEqual(a.observe(1.5, 1, True, True), 'E')
        a.rejected()
        self.assertEqual(a.observe(1.6, 1, True, True), 'idle')
        self.assertEqual(drain(a), ('trial_up:A',))
        self.press(a, 1.7, 'E')
        self.press(a, 1.8, '2')

    def test_count_only_real_left_presses_in_a_truncated_sequence(self):
        a = combo('l_click,l_click,l_click,switch(3)')
        self.press(a, .9, 'trial_mdown')
        self.press(a, .96, 'trial_mup')
        self.assertEqual(a.observe(1., 1, True, True), 'trial_mdown')
        a.defend(1.02)
        self.assertEqual(a.position()['axis_clicks'], 1)
        self.assertIsNone(a.observe(1.5, 1, True, True))
        self.press(a, 1.6, 'trial_mdown')
        a.defend(1.605)
        self.assertEqual(drain(a), ('trial_mup',))
        self.assertEqual(a.position()['axis_index'], 2)
        self.assertIsNone(a.observe(2., 1, True, True))
        self.press(a, 2.1, 'trial_mdown')
        self.press(a, 2.15, 'trial_mup')
        self.press(a, 2.2, '3')
        self.assertEqual(a.position()['axis_clicks'], 3)
        self.assertEqual(a.position()['axis_presses'], 4)

    def test_mouse_holds_are_not_counted_as_individual_clicks(self):
        a = combo('mousedown,mouseup,l_hold(.2),l_click,switch(2)')
        for now, move in ((.9, 'trial_mdown'), (1., 'trial_mup'),
                          (1.1, 'trial_mdown'), (1.31, 'trial_mup'),
                          (1.4, 'trial_mdown'), (1.45, 'trial_mup')):
            self.press(a, now, move)
        self.assertEqual(a.position()['axis_presses'], 3)
        self.assertEqual(a.position()['axis_clicks'], 1)

    def test_missing_hud_releases_owned_input_and_rechecks_before_resuming(self):
        a = combo('keydown(A),wait(.3),keyup(A),switch(2)')
        self.press(a, .9, 'trial_down:A')
        self.assertEqual(a.observe(1., 1, True, True), 'idle')
        a.observe(1.05, None, None, None)
        self.assertTrue(a.resume_pending)
        self.assertEqual(drain(a), ('trial_up:A',))
        self.assertIsNone(a.observe(1.4, 1, True, True))
        self.assertTrue(a.resume_pending)
        self.press(a, 1.5, '2')

    def test_wait_and_delegated_attack_keep_the_original_deadline(self):
        for action, result in (('wait', 'idle'), ('attack', None)):
            for late in (False, True):
                with self.subTest(action=action, late=late):
                    a = combo(action + '(2),switch(2)')
                    self.assertEqual(a.observe(.9, 1, True, True), result)
                    a.defend(1.2)
                    a.defend(1.3)
                    self.assertEqual(a.position(1.4)['axis_left_ms'], 1500)
                    self.assertEqual(a.position(1.4)['axis_presses'], 0)
                    self.assertIsNone(a.observe(1.5, 1, True, True))
                    if not late:
                        self.assertEqual(a.observe(1.7, 1, True, True), result)
                        self.assertEqual(a.position(2.1)['axis_left_ms'], 800)
                    self.press(a, 3.8 if late else 2.91, '2')

    def test_rejected_until_attack_does_not_start_a_repeat_interval(self):
        a = combo('until(Q,attack(.2)),switch(2)')
        for n in range(REPEAT_LIMIT + 1):
            self.assertIsNone(a.observe(1. + n*.02, 1, True, False))
            self.assertEqual(a.position()['axis_proposal'], 'attack')
            a.rejected()
            self.assertEqual(a.attack_until, 0.)
        self.assertIsNone(a.observe(2., 1, True, False))
        self.assertEqual(a.observe(2.1, 1, True, True), '2')

    def test_switch_verification_and_retry_budget_survive_repeated_interrupts(self):
        a = combo('switch(3)')
        self.press(a, .9, '3')
        a.defend(1.)
        enter(a, 1, 1.5)
        self.assertEqual(a.observe(2.7, 1, True, True), '3')
        a.rejected()
        a.defend(2.71)
        self.assertEqual((a.retries, a.switches, a.target), (0, 0, 3))
        self.assertIsNone(a.observe(3.2, 3, True, True))
        self.assertIsNone(a.observe(3.3, 3, True, True))
        self.assertEqual((a.switches, a.slot, a.target), (1, 3, None))
        self.assertEqual(a.position()['axis_presses'], 1)

    def test_entry_never_gives_its_tail_to_a_different_actor(self):
        for defense in (True, False):
            with self.subTest(defense=defense):
                a = combo(entry='l_click,Q')
                self.press(a, .9, 'trial_mdown')
                self.press(a, .96, 'trial_mup')
                if defense:
                    a.defend(1.)
                else:
                    a.observe(1., None, None, None)
                for now in (1.5, 1.6, 2.4):
                    self.assertIn(a.observe(now, 2, True, True), (None, 'idle'))
                self.assertTrue(a.resume_pending)
                self.assertIsNone(a.observe(2.5, 1, True, True))
                self.press(a, 2.6, 'Q')
                self.assertTrue(a.entry_done)

    def test_nested_entry_switch_cannot_replay_the_previous_roles_skill(self):
        a = combo(entry='if_(E,E,switch(2),Q),switch(4)')
        self.assertEqual(a.observe(.85, 1, True, True), 'idle')
        self.press(a, .9, 'E')
        self.press(a, 1., '2')
        a.defend(1.1)
        enter(a, 2, 1.5)
        self.press(a, 1.7, 'Q', 2)
        self.press(a, 1.8, '4', 2)

    def test_targeted_execute_requires_fresh_prompt_after_portrait_loss(self):
        a = combo('F(2),switch(3)')
        a.execution_ready = True
        self.press(a, .9, '2')
        a.execution_ready = True
        a.observe(1., None, None, None)
        self.assertFalse(a.execution_ready)
        enter(a, 2, 1.1)
        self.assertEqual(a.observe(1.3, 2, True, True), 'idle')
        self.assertTrue(a.resume_pending)
        a.execution_ready = True
        self.assertEqual(a.observe(1.4, 2, True, True), 'execute')
        self.assertFalse(a.resume_pending)
        a.executed(1.41, True)
        self.assertEqual(a.position()['axis_presses'], 2)
        self.assertIsNone(a.observe(1.5, 2, True, True))

    def test_defense_cancels_targeted_execute_without_resending_the_switch(self):
        a = combo('F(2),switch(3)')
        a.execution_ready = True
        self.press(a, .9, '2')
        a.defend(1.)
        self.assertFalse(a.target or a.pending_exec or a.execution_ready)
        self.assertIsNone(a.observe(1.5, 1, True, True))
        self.press(a, 1.6, '3')

    def test_canceled_targeted_execute_cannot_give_the_entry_tail_to_the_old_slot(self):
        a = combo(entry='F(2),E')
        a.execution_ready = True
        self.press(a, .9, '2')
        a.defend(1.)
        self.assertIsNone(a.observe(1.5, 1, True, True))
        self.assertEqual(a.observe(1.6, 1, True, True), 'idle')
        enter(a, 2, 1.7)
        self.press(a, 1.9, 'E', 2)
        self.assertTrue(a.entry_done)

    def test_interrupted_relative_switch_needs_a_real_change_not_just_a_timer(self):
        for cycle in ('5', '6'):
            with self.subTest(cycle=cycle):
                a = combo(entry=f'if_(E,switch({cycle}),Q),switch(4)')
                self.assertEqual(a.observe(.8, 1, True, True), 'idle')
                self.press(a, .9, cycle)
                a.defend(1.)
                a.defend(1.1)
                self.assertIsNone(a.observe(1.5, 1, True, True))
                for now in (1.7, 2., 2.8):
                    self.assertEqual(a.observe(now, 1, True, True), 'idle')
                    self.assertTrue(a.resume_pending)
                enter(a, 3, 3.)
                self.press(a, 3.2, 'Q', 3)
                self.press(a, 3.3, '4', 3)
                self.assertEqual(a.position()['axis_presses'], 3)

    def test_timeline_returns_to_its_owner_without_replaying_clicks_or_rushing(self):
        a = combo(entry='l_click,l_click,switch(2),E,Q', ticks=[0, 0, 4, 6, 6, 12])
        self.press(a, .9, 'trial_mdown')
        a.defend(.905)
        self.assertEqual(drain(a), ('trial_mup',))
        enter(a, 3, 1.5)
        self.press(a, 1.7, '1', 3)
        self.assertTrue(a.resume_pending)
        enter(a, 1, 1.8)
        self.press(a, 2., 'trial_mdown')
        self.assertFalse(a.resume_pending)
        self.press(a, 2.05, 'trial_mup')
        self.assertEqual(a.observe(2.1, 1, True, True), 'idle')
        self.press(a, 2.21, '2')
        enter(a, 2, 2.3)
        self.press(a, 2.8, 'E', 2)
        a.defend(2.9)
        self.assertIsNone(a.observe(3.25, 2, True, True))
        self.assertEqual(a.observe(3.3, 2, True, True), 'idle')
        self.press(a, 3.41, 'Q', 2)
        self.assertEqual(a.position()['axis_clicks'], 2)
        self.assertTrue(a.entry_done)
        self.assertEqual(a.position()['axis_stage'], 'complete')
        self.assertEqual(a.position()['axis_index'], len(a.entry))


class ReceiptAndConditionTests(unittest.TestCase):
    def test_unconfirmed_skill_cannot_be_replayed_by_plain_timed_or_raw_steps(self):
        for script, key, move in (
                ('Q', 'Q', 'Q'), ('E', 'E', 'E'), ('Q(.2)', 'Q', 'trial_down:Q'),
                ('holdE(.3)', 'E', 'trial_down:E'), ('arc', 'E', 'trial_down:E'),
                ('keydown(E),keyup(E)', 'E', 'trial_down:E'),
                ('keydown(Q),keyup(Q)', 'Q', 'trial_down:Q')):
            for uncertain in (True, False):
                with self.subTest(script=script, uncertain=uncertain):
                    a = combo(script)
                    self.assertEqual(a.observe(.9, 1, True, True), move)
                    a.sent(.91, move, uncertain=uncertain)
                    a.defend(1.)
                    drain(a)
                    a.confirm(1.5, 2, key, .91)
                    a.confirm(1.6, 1, key, .9)
                    for now in (1.7, 1.8, 2.4, 3.7, 4.5, 4.6):
                        self.assertIn(a.observe(now, 1, True, True), (None, 'idle'))
                    self.assertIn((1, key), a.uncertain)
                    self.assertEqual(a.position()['axis_presses'], 1)
                    a.confirm(4.7, 1, key, .91)
                    self.assertNotIn((1, key), a.uncertain)

    def test_gaps_unknown_and_wrong_actor_are_not_two_dark_frames(self):
        a = combo('Q')
        self.assertEqual(a.observe(.9, 1, True, True), 'Q')
        a.sent(.9, 'Q')
        a.defend(1.)
        for now, slot, q in ((1.5, 1, False), (1.6, 1, False), (1.7, 1, None),
                             (1.8, 1, False), (2.4, 1, False), (2.5, 2, False),
                             (2.6, 2, False), (2.7, 2, False), (2.8, 1, True),
                             (2.9, 1, True), (3.7, 1, False), (3.8, 1, None),
                             (3.9, 1, False)):
            self.assertNotEqual(a.observe(now, slot, True, q), 'Q')
            self.assertIn((1, 'Q'), a.uncertain)
        a.observe(4., 1, True, False)
        self.assertNotIn((1, 'Q'), a.uncertain)
        self.assertEqual(a.observe(4.1, 1, True, True), 'Q')

    def test_matching_receipt_before_defense_does_not_freeze_the_next_legal_tick(self):
        a = combo(entry='E,E,Q', ticks=[0, 0, 6, 12])
        self.assertEqual(a.observe(.9, 1, True, True), 'E')
        a.sent(.9, 'E')
        a.confirm(1., 1, 'E', .9, resource=True)
        a.defend(1.1)
        a.observe(1.5, 1, True, True)
        self.assertEqual(a.observe(1.6, 1, True, True), 'E')
        a.sent(1.6, 'E')
        a.defend(1.7)
        a.confirm(1.8, 1, 'E', .9)
        self.assertIn((1, 'E'), a.uncertain)

    def test_interrupted_uncommitted_branch_rechecks_its_own_meter(self):
        a = combo('if_(full,if_(slot(20),Q),switch(2)),switch(3)')
        a.resource_level, a.slot_meter = 'full', 10
        self.assertEqual(a.observe(.8, 1, True, True), 'idle')
        self.assertEqual(a.observe(.9, 1, True, True), 'idle')
        self.assertEqual(a.observe(1., 1, True, True), 'Q')
        self.assertEqual(a.position()['axis_branch'], [0, 0])
        a.defend(1.01)
        a.observe(1.5, 1, True, True)
        self.assertEqual(a.observe(1.6, 1, True, True), 'idle')
        a.resource_level, a.slot_meter = 'full', 70
        self.assertEqual(a.observe(1.7, 1, True, True), '2')
        self.assertEqual(a.position()['axis_branch'], [1])

    def test_committed_branch_keeps_the_parent_tail_when_spend_evidence_is_lost(self):
        a = combo('if_(Q,Q,if_(spend(2),E),switch(2)),switch(4)')
        a.slot_meter = 90
        self.assertEqual(a.observe(.8, 1, True, True), 'idle')
        self.assertEqual(a.observe(.9, 1, True, True), 'Q')
        a.sent(.9, 'Q')
        self.assertEqual(a.observe(1., 1, True, True), 'idle')
        self.assertEqual(a.position()['axis_step'], 'spend')
        a.defend(1.1)
        a.defend(1.2)
        a.observe(1.6, 1, True, False)
        a.slot_meter = 0
        self.assertEqual(a.observe(1.7, 1, True, False), '2')

    def test_resource_drop_after_a_missing_hud_cannot_revive_an_expired_watcher(self):
        a = combo('if_(spend(.5),Q),switch(2)')
        a.slot_meter = 80
        self.assertEqual(a.observe(.9, 1, True, True), 'idle')
        a.observe(1., None, None, None)
        self.assertIsNone(a.observe(1.5, 1, True, True))
        a.slot_meter = 10
        self.assertEqual(a.observe(1.6, 1, True, True), '2')

    def test_unknown_condition_cannot_authorize_an_until_action_and_wait_is_bounded(self):
        for script in ('until(Q,E)', 'if_(Q,E)'):
            with self.subTest(script=script):
                a = combo(script + ',switch(2)')
                self.assertEqual(a.observe(.9, 1, True, None), 'idle')
                self.assertEqual(a.observe(1.2, 1, True, None), 'idle')
                self.assertEqual(a.observe(1. + KEY_WAIT, 1, True, None), '2')

    def test_rejected_until_actions_neither_consume_presses_nor_arm_repeat_delays(self):
        for inner, move in (('E', 'E'), ('E(.2)', 'trial_down:E'),
                            ('l_click', 'trial_mdown'), ('holdE(.1)', 'trial_down:E')):
            with self.subTest(inner=inner):
                a = combo(f'until(Q,{inner}),switch(2)')
                for n in range(REPEAT_LIMIT + 1):
                    self.assertEqual(a.observe(.9 + n*.1, 1, True, False), move)
                    a.rejected()
                self.assertEqual(a.position()['axis_repeats'], 0)
                self.assertEqual(a.observe(5., 1, True, False), move)
                a.sent(5., move)
                self.assertEqual(a.position()['axis_repeats'], 1)
                a.defend(5.01)
                drain(a)
                a.observe(5.4, 1, True, True)
                self.assertEqual(a.observe(5.5, 1, True, True), '2')

    def test_unreadable_until_inner_is_bounded_without_inventing_presses(self):
        a = combo('until(Q,E),switch(2)')
        for n in range(REPEAT_LIMIT):
            self.assertEqual(a.observe(1. + n*.5, 1, False, False), 'idle')
        self.assertEqual(a.position()['axis_repeats'], 0)
        self.assertEqual(a.observe(1. + REPEAT_LIMIT*.5, 1, False, False), '2')

    def test_until_spend_requires_a_new_baseline_only_if_the_press_was_unsent(self):
        for sent in (True, False):
            with self.subTest(sent=sent):
                a = combo('until(spend(2),E),switch(2)')
                a.slot_meter = 90
                self.assertEqual(a.observe(.9, 1, True, True), 'E')
                if sent:
                    a.sent(.9, 'E')
                a.defend(1.)
                a.defend(1.1)
                a.observe(1.5, 1, True, True)
                a.slot_meter = 40
                self.assertEqual(a.observe(1.6, 1, True, True), '2' if sent else 'E')


class LocalAxisResumeTests(unittest.TestCase):
    def test_rejected_initial_switch_and_retry_restore_the_previous_state(self):
        a = enter(LocalAxis(TEAM, [(TEAM[2], 'Q', 900)]))
        self.assertEqual(a.observe(.2, 1, True, True), '3')
        a.rejected()
        self.assertEqual((a.target, a.retries, a.retry_at), (None, 0, 0.))
        self.assertEqual(a.observe(.3, 1, True, True), '3')
        a.sent(.31, '3')
        before = a.target, a.retries, a.retry_at
        self.assertEqual(a.observe(2.1, 1, True, True), '3')
        a.defend(2.11)
        self.assertEqual((a.target, a.retries, a.retry_at), before)
        enter(a, 3, 2.5)
        self.assertEqual((a.switches, a.target, a.slot), (1, None, 3))
        self.assertEqual(a.position()['axis_presses'], 1)
        self.assertIsNone(a.observe(2.7, 3, True, True))
        self.assertEqual(a.observe(2.8, 3, True, True), 'Q')

    def test_taps_need_live_ack_and_never_catch_up_after_a_late_defense(self):
        a = enter(LocalAxis(TEAM, [(TEAM[0], 'tap', 800)]))
        self.assertEqual(a.observe(.2, 1, False, False), 'tap')
        a.defend(.21)
        a.sent(.22, 'tap')
        self.assertEqual(a.rounds, 0)
        a.observe(.6, 1, False, False)
        self.assertEqual(a.observe(.7, 1, False, False), 'tap')
        a.sent(.71, 'tap')
        a.sent(.72, 'tap')
        a.defend(.8)
        a.defend(.85)
        a.observe(3.5, 1, False, False)
        self.assertEqual(a.observe(3.6, 1, False, False), 'tap')
        a.sent(3.61, 'tap')
        self.assertIsNone(a.observe(3.7, 1, False, False))
        self.assertEqual(a.position()['axis_clicks'], 2)
        self.assertEqual(a.rounds, 2)

    def test_interrupted_e_cannot_rearm_on_another_slots_dark_icon(self):
        a = enter(LocalAxis(TEAM, [(TEAM[0], 'E', 3000)]))
        self.assertIsNone(a.observe(.2, 1, True, False))
        self.assertEqual(a.observe(.3, 1, True, False), 'E')
        a.sent(.3, 'E')
        a.defend(.31)
        enter(a, 2, .7)
        self.assertEqual(a.observe(.9, 2, False, False), '1')
        a.sent(.91, '1')
        enter(a, 1, 1.)
        for now, e in ((1.2, True), (1.3, True), (1.4, False), (1.5, None),
                       (1.6, False), (1.7, True), (1.8, True)):
            self.assertIsNone(a.observe(now, 1, e, False))
        self.assertIn((1, 'E'), a.spent)
        for now, e in ((1.9, False), (2., False), (2.1, True)):
            self.assertIsNone(a.observe(now, 1, e, False))
        self.assertEqual(a.observe(2.2, 1, True, False), 'E')

    def test_long_sample_gap_breaks_both_first_cast_and_rearm_evidence(self):
        a = enter(LocalAxis(TEAM, [(TEAM[0], 'Q', 4000)]))
        self.assertIsNone(a.observe(.2, 1, True, True))
        self.assertIsNone(a.observe(.8, 1, True, True))
        self.assertEqual(a.observe(.9, 1, True, True), 'Q')
        a.sent(.91, 'Q')
        for now, lit in ((1., False), (1.8, False), (1.9, True), (2., True)):
            self.assertIsNone(a.observe(now, 1, False, lit))
        self.assertIn((1, 'Q'), a.spent)


class DirectorRecoveryTests(unittest.TestCase):
    """Run actual proposal/dispatch/recovery handoffs against fake HUD frames."""

    def start(self, script):
        from replay import Journal
        from role_policy import Policies
        from rotation_driver import Director

        policies = Policies(None)
        self.assertIsNone(policies.set_script(TEAM[0], script))
        self.cfg = dict(guard=True, dodge=True, auto_combat=True, team_rotation=policies.plan())
        self.driver = Director(self.cfg['team_rotation'], Journal(), Mock())
        self.attack = Mock()
        self.dispatch = Mock(return_value=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.addCleanup(self.driver.reset)
        self.clock = stack.enter_context(patch('rotation_driver.time')).monotonic
        stack.enter_context(patch('rotation_driver.read_team', return_value=TEAM))
        stack.enter_context(patch('rotation_driver.active_slot', return_value=1))
        stack.enter_context(patch('rotation_driver.down', return_value=False))
        self.icon = stack.enter_context(patch('rotation_driver.lit_skill', return_value=True))
        stack.enter_context(patch('rotation_driver.SkillState.observe', return_value=()))
        stack.enter_context(patch.object(ComboAxis, 'sample_resource'))
        for now in (10., 10.25, 10.35):
            self.tick(now)
        self.dispatch.assert_not_called()

    def tick(self, now, move='', pending=False, *, age=0., recheck=None):
        self.clock.return_value = now + age
        guard = SimpleNamespace(pending=pending, details={}, in_combat=True,
                                warning_number=lambda waiting=False: 15 if waiting or move=='dodge' else 16)
        return self.driver.control(None, now, None, self.attack, self.dispatch,
                                   42, self.cfg, lambda: True, (720, 1280, 3), guard, move,
                                   recheck=recheck)

    def moves(self):
        return [call.args[1] for call in self.dispatch.call_args_list]

    def test_red_wait_and_two_defenses_cannot_insert_an_outer_left_down(self):
        self.start('l_click,l_click,switch(2)')
        self.assertTrue(self.tick(10.45))
        for now in (10.46, 10.55):
            self.assertTrue(self.tick(now, pending=True))
        self.assertFalse(self.tick(10.62, 'dodge'))
        self.assertFalse(self.tick(10.74, 'guard'))
        for now in (10.8, 11.):
            self.assertTrue(self.tick(now))
        self.assertEqual(self.moves(), ['trial_mdown'])
        for now in (11.2, 11.25, 11.33):
            self.assertTrue(self.tick(now))
        self.assertEqual(self.moves(), ['trial_mdown', 'trial_mdown', 'trial_mup', 'trial_2'])
        events = self.driver.journal.snapshot()
        wait = next(row for row in events if row.get('key') == 'pending')
        self.assertEqual(wait['axis_hold'], ['L'])
        self.assertEqual(wait['axis_clicks'], 1)
        self.assertEqual(wait['warning_id'], 15)
        resumed = [row for row in events if row.get('reason') == '防御后已续轴']
        self.assertEqual(len(resumed), 1)
        self.assertEqual((resumed[0]['axis_index'], resumed[0]['axis_clicks']), (1, 1))
        self.assertEqual(resumed[0]['warning_id'], 16)

    def test_delegated_attack_resumes_only_for_remaining_time(self):
        self.start('attack(1),switch(3)')
        self.assertFalse(self.tick(10.45))
        self.assertFalse(self.tick(10.7, 'guard'))
        self.assertFalse(self.tick(10.95, 'dodge'))
        self.assertTrue(self.tick(11.19))
        self.assertFalse(self.tick(11.35))
        self.assertTrue(self.tick(11.46))
        self.assertEqual(self.moves(), ['trial_3'])

    def test_priority_recheck_before_first_handoff_keeps_the_whole_attack_step(self):
        self.start('attack(.2),switch(3)')
        check = Mock(return_value=True)
        self.assertTrue(self.tick(10.45, age=.024, recheck=check))
        check.assert_called_once()
        self.assertEqual(self.driver.rotation.attack_until, 0.)
        self.assertFalse(self.tick(10.5, 'guard'))
        self.assertTrue(self.tick(10.7))
        self.assertFalse(self.tick(10.9))
        self.assertFalse(self.tick(11.05))
        self.assertTrue(self.tick(11.11))
        self.assertEqual(self.moves(), ['trial_3'])

    def test_priority_recheck_during_an_active_attack_preserves_elapsed_time(self):
        self.start('attack(.8),switch(3)')
        self.assertFalse(self.tick(10.45))
        check = Mock(return_value=True)
        self.assertTrue(self.tick(10.65, age=.024, recheck=check))
        check.assert_called_once()
        self.assertAlmostEqual(self.driver.rotation.attack_until, 11.25)
        self.assertFalse(self.tick(10.7, 'guard'))
        self.assertTrue(self.tick(10.9))
        self.assertFalse(self.tick(11.1))
        self.assertTrue(self.tick(11.26))
        self.assertEqual(self.moves(), ['trial_3'])

    def test_frame_expiring_inside_decide_cannot_start_a_delegated_attack(self):
        self.start('attack(.2),switch(3)')
        decide = self.driver.decide

        def slow_decision(*args):
            move = decide(*args)
            self.clock.return_value += .2
            return move

        with patch.object(self.driver, 'decide', side_effect=slow_decision):
            self.assertTrue(self.tick(10.45))
        self.assertEqual(self.driver.rotation.attack_until, 0.)
        self.assertTrue(self.tick(10.8))
        self.assertFalse(self.tick(11.1))
        self.assertTrue(self.tick(11.31))
        self.assertEqual(self.moves(), ['trial_3'])

    def test_rejected_skill_lifts_the_previous_direction_before_the_backoff(self):
        self.start('keydown(A),E,keyup(A),switch(2)')
        self.assertTrue(self.tick(10.45))
        self.assertEqual(self.driver.rotation.held, {'A': 'trial_up:A'})
        self.dispatch.return_value = False
        with patch.object(self.driver.holds, 'release', return_value=True) as lift:
            self.assertTrue(self.tick(11.1))
            lift.assert_called_once_with()
        self.assertEqual(self.moves(), ['trial_down:A', 'trial_E'])
        self.assertFalse(self.driver.rotation.held or self.driver.rotation.pending_release)
        self.assertEqual(self.driver.rotation.step, 1)

    def test_unknown_icon_after_guard_does_not_rearm_q(self):
        self.start('Q')
        self.tick(10.45)
        self.tick(10.6, 'guard')
        self.icon.return_value = None
        for now in (10.9, 11., 11.1, 11.2):
            self.tick(now)
        self.icon.return_value = True
        self.tick(11.3)
        self.assertEqual(self.moves(), ['trial_Q'])
        self.icon.return_value = False
        self.tick(11.4)
        self.tick(11.5)
        self.icon.return_value = True
        self.tick(11.6)
        self.assertEqual(self.moves(), ['trial_Q', 'trial_Q'])


if __name__ == '__main__':
    unittest.main()
