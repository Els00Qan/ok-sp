"""Offline ComboAxis regressions: resource ownership, switching, interrupts and holds."""
import json
import unittest
from unittest.mock import patch

from combo_axis import ComboAxis, KEY_WAIT, REPEAT_LIMIT

ROSTER = ('1001', '1509', '1502', '1501')


def axis_for(rid, script, roster=ROSTER, entry='', opener=0):
    axis = ComboAxis(roster, {rid: script}, entry, opener)
    assert not axis.errors, axis.errors
    return axis


def settle(axis, slot, now, e=True, q=True):
    axis.observe(now, slot, e, q)
    return axis.observe(now + .1, slot, e, q)


class ResourceOwnershipTests(unittest.TestCase):
    def test_sample_resource_uses_slot_names_and_primary_slot_meter(self):
        axis = axis_for('1001', 'switch(2)')
        calls = []
        values = {'ammo': 66, 'charge': 33}

        def meter(img, rid, name=None):
            calls.append((rid, name))
            return values[name]

        with patch('combat_resources.reactor', return_value=(60, False)), \
                patch('combat_resources.reactor_state', return_value='partial'), \
                patch('combat_resources.slot_names', return_value=('ammo', 'charge')), \
                patch('combat_resources.slot_meter', side_effect=meter):
            axis.sample_resource(object(), 1, 1.)
        self.assertEqual(axis.slot_rid, '1001')
        self.assertEqual(axis.slot_meter, 66)
        self.assertEqual(axis.slot_reading(), 66)
        self.assertEqual(axis.slot_reading('ammo'), 66)
        self.assertEqual(axis.slot_reading('charge'), 33)
        self.assertEqual(axis.resource_level, 'partial')
        self.assertCountEqual(calls, [('1001', 'ammo'), ('1001', 'charge')])

        # A missing or out-of-range slot cannot keep another role's readings.
        with patch('combat_resources.reactor', return_value=(60, False)) as reactor, \
                patch('combat_resources.reactor_state', return_value='partial'), \
                patch('combat_resources.slot_names', return_value=('ammo', 'charge')), \
                patch('combat_resources.slot_meter', return_value=50):
            axis.sample_resource(object(), None, 2.)
            reactor.assert_not_called()
        self.assertIsNone(axis.slot_rid)
        self.assertIsNone(axis.slot_meter)
        self.assertIsNone(axis.slot_reading())
        self.assertIsNone(axis.slot_reading('ammo'))
        self.assertEqual(axis.slots, {})
        self.assertIsNone(axis.resource)
        self.assertIsNone(axis.resource_level)

        with patch('combat_resources.reactor', return_value=(60, False)) as reactor, \
                patch('combat_resources.reactor_state', return_value='partial'), \
                patch('combat_resources.slot_names', return_value=('lance',)), \
                patch('combat_resources.slot_meter', return_value=50):
            axis.sample_resource(object(), 1, 3.)
            axis.sample_resource(object(), 5, 4.)
            reactor.assert_called_once()
        self.assertIsNone(axis.slot_meter)
        self.assertIsNone(axis.resource_level)

    def test_multi_bar_spend_reads_named_and_primary_bars(self):
        # A named charge drop triggers the branch even when ammo is unchanged.
        axis = axis_for('1001', 'E, if_(spend(2, 15, charge), switch(2)), switch(4)')
        settle(axis, 1, 0.)
        axis.slot_meter = 100
        axis.slots = {'ammo': 100, 'charge': 100}
        self.assertEqual(axis.observe(.2, 1, True, True), 'E')
        axis.sent(.2, 'E')
        axis.slots = {'ammo': 100, 'charge': 80}
        self.assertEqual(axis.observe(.3, 1, True, True), 'idle')
        self.assertEqual(axis.observe(.4, 1, True, True), '2')

        # An unnamed spend watches the primary bar (ammo), not the charge bar.
        axis = axis_for('1001', 'E, if_(spend(2), switch(2)), switch(4)')
        settle(axis, 1, 0.)
        axis.slot_meter = 100
        axis.slots = {'ammo': 100, 'charge': 100}
        self.assertEqual(axis.observe(.2, 1, True, True), 'E')
        axis.sent(.2, 'E')
        axis.slot_meter = 100
        axis.slots = {'ammo': 100, 'charge': 20}
        self.assertEqual(axis.observe(.3, 1, True, True), 'idle')
        self.assertEqual(axis.observe(.4, 1, True, True), 'idle')
        self.assertEqual(axis.observe(2.4, 1, True, True), '4')

    def test_interrupt_expires_old_role_readings_and_never_reads_none_as_zero(self):
        for script in ('if_(full, switch(3)), switch(4)',
                       'if_(slot(5, lance), switch(3)), switch(4)'):
            with self.subTest(script=script):
                axis = axis_for('1509', script, roster=('1509', '1001', '1502', '1501'))
                settle(axis, 1, 0.)
                if 'full' in script:
                    axis.resource_level = 'full'
                else:
                    axis.slots = {'lance': 0}
                    axis.slot_meter = 0
                axis.interrupt(.25)
                self.assertIsNone(axis.resource_level)
                self.assertIsNone(axis.slot_meter)
                self.assertIsNone(axis.slot_reading('lance'))
                # Re-adopting the slot after defense must not reuse the old level/meter.
                self.assertIsNone(axis.observe(.7, 1, True, True))
                self.assertEqual(axis.observe(.8, 1, True, True), '4')

    def test_missing_named_bar_is_not_zero_for_slot_condition(self):
        axis = axis_for('1509', 'if_(slot(5, lance), switch(3)), switch(4)')
        settle(axis, 2, 0.)
        self.assertIsNone(axis.slot_reading('lance'))
        self.assertEqual(axis.observe(.2, 2, True, True), '4')


class SwitchFeedbackTests(unittest.TestCase):
    def test_switch_resets_loop_budget_and_clears_previous_role_readings(self):
        roster = ('1502', '1509', '1001', '1501')
        axis = ComboAxis(roster, {
            '1502': 'until(slot(1), E), switch(2)',
            '1509': 'until(slot(1), E), switch(4)',
        })
        self.assertFalse(axis.errors)
        settle(axis, 1, 0.)
        axis.slot_meter = 100
        now = .2
        for _ in range(REPEAT_LIMIT):
            self.assertEqual(axis.observe(now, 1, True, True), 'E')
            axis.sent(now, 'E')
            now += .4
        self.assertEqual(axis._loops, REPEAT_LIMIT)

        self.assertIsNone(axis.observe(now, 2, True, True))
        self.assertIsNone(axis.observe(now + .05, 2, True, True))
        self.assertIsNone(axis.slot_meter)
        self.assertIsNone(axis.slot_reading())
        self.assertEqual(axis._loops, 0)
        self.assertEqual(axis.step, 0)

        axis.slot_meter = 100
        self.assertEqual(axis.observe(now + .1, 2, True, True), 'E')

    def test_switching_away_does_not_acknowledge_a_cast(self):
        roster = ('1502', '1509', '1001', '1501')
        axis = ComboAxis(roster, {'1502': 'E, switch(2)', '1509': 'switch(1)'})
        self.assertFalse(axis.errors)
        settle(axis, 1, 0.)
        self.assertEqual(axis.observe(.2, 1, True, True), 'E')
        axis.sent(.2, 'E', uncertain=True)
        self.assertIn((1, 'E'), axis.uncertain)
        self.assertEqual(axis.observe(.3, 1, True, True), '2')
        axis.sent(.3, '2')
        self.assertIsNone(axis.observe(.4, 2, True, True))
        self.assertIsNone(axis.observe(.5, 2, True, True))
        self.assertIn((1, 'E'), axis.uncertain)
        self.assertEqual(axis.observe(.6, 2, True, True), '1')
        axis.sent(.6, '1')
        self.assertIsNone(axis.observe(.7, 1, True, True))
        self.assertIsNone(axis.observe(.8, 1, True, True))
        for t in (.9, 1.2, 1.6):
            self.assertNotEqual(axis.observe(t, 1, True, True), 'E')
        axis.observe(1.7, 1, False, True)
        self.assertIn((1, 'E'), axis.uncertain)
        axis.observe(1.8, 1, False, True)
        self.assertNotIn((1, 'E'), axis.uncertain)
        self.assertEqual(axis.observe(1.9, 1, True, True), 'E')

    def test_interrupt_refreshes_icon_wait_instead_of_using_expired_deadline(self):
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., False, False)
        self.assertIsNone(axis.observe(.9, 3, False, False))
        self.assertEqual(axis.key_wait, .9 + KEY_WAIT)
        axis.interrupt(1.0)
        self.assertEqual(axis.key_wait, 0.)
        self.assertIsNone(axis.observe(1.4, 3, False, False))
        self.assertIsNone(axis.observe(1.5, 3, False, False))
        self.assertEqual(axis.key_wait, 1.5 + KEY_WAIT)
        self.assertIsNone(axis.observe(2.6, 3, False, False))
        self.assertEqual(axis.observe(3.1, 3, False, False), '2')


class HoldAndInterruptTests(unittest.TestCase):
    def test_expiring_hold_in_middle_preserves_explicit_direction(self):
        axis = axis_for('1502', 'keydown(A), holdE(.2), wait(.5), keyup(A)')
        settle(axis, 3, 0.)
        for t, move in ((.2, 'trial_down:A'), (.8, 'trial_down:E'), (1.05, 'trial_up:E')):
            self.assertEqual(axis.observe(t, 3, True, True), move)
            axis.sent(t, move)
        self.assertEqual(axis.held, {'A': 'trial_up:A'})
        self.assertEqual(axis.pending_release, ())
        axis.observe(1.2, 3, True, True)
        self.assertEqual(axis.observe(1.8, 3, True, True), 'trial_up:A')
        axis.sent(1.8, 'trial_up:A')
        self.assertEqual(axis.held, {})

    def test_timed_hold_releases_other_script_holds_at_expiry(self):
        axis = axis_for('1502', 'keydown(A), holdE(.2)')
        settle(axis, 3, 0.)
        self.assertEqual(axis.observe(.2, 3, True, True), 'trial_down:A')
        axis.sent(.2, 'trial_down:A')
        self.assertEqual(axis.observe(.3, 3, True, True), 'idle')
        self.assertEqual(axis.observe(.8, 3, True, True), 'trial_down:E')
        axis.sent(.8, 'trial_down:E')
        self.assertEqual(axis.held, {'A': 'trial_up:A', 'E': 'trial_up:E'})
        self.assertEqual(axis.pending_release, ())
        self.assertEqual(axis.observe(.9, 3, True, True), 'idle')
        self.assertEqual(axis.observe(1.05, 3, True, True), 'trial_up:E')
        self.assertEqual(axis.held, {})
        self.assertEqual(axis.pending_release, ('trial_up:A',))

    def test_interrupt_preserves_queued_release_and_lifts_timed_hold(self):
        axis = axis_for('1502', 'keydown(A)')
        settle(axis, 3, 0.)
        self.assertEqual(axis.observe(.2, 3, True, True), 'trial_down:A')
        axis.sent(.2, 'trial_down:A')
        self.assertEqual(axis.pending_release, ('trial_up:A',))
        axis.interrupt(.3)
        self.assertEqual(axis.pending_release, ('trial_up:A',))
        self.assertFalse(axis.held)

        axis = axis_for('1502', 'holdE(.5), switch(2)')
        settle(axis, 3, 0.)
        self.assertEqual(axis.observe(.2, 3, True, True), 'trial_down:E')
        axis.sent(.2, 'trial_down:E')
        axis.interrupt(.3)
        self.assertEqual(axis.pending_release, ('trial_up:E',))
        self.assertEqual(axis.held, {})
        self.assertIsNone(axis.timed)


class ImportedAxisFeedbackTests(unittest.TestCase):
    def test_imported_lab_axis_executes_new_roles_in_order(self):
        from axis_import import preview_axis
        team = ('1509', '1001', '1502', '1501')
        data = dict(
            title='新角色',
            team=[dict(slot=i, characterId=rid) for i, rid in enumerate(team)],
            steps=[
                dict(slot=0, startTick=0, actionId='1509_1_BasicAttack', timeBasis='display'),
                dict(slot=1, startTick=5, actionId='1001_2_SelfSkill', timeBasis='display'),
                dict(slot=1, startTick=9, actionId='1001_3_Ultimate', timeBasis='display'),
            ],
            rotationSettings=dict(mode='once'),
        )
        axis = preview_axis(json.dumps(data)).axis
        self.assertEqual(axis['entry'], 'l_click,switch(2),E,Q')
        self.assertEqual(axis['timeline']['team'], list(team))
        player = ComboAxis(team, {}, axis['entry'], axis['opener']).configure(team, axis)
        self.assertFalse(player.errors)
        moves = []
        slot = 1
        for i in range(300):
            now = i * .05
            move = player.observe(now, slot, True, True)
            if move and move != 'idle':
                moves.append(move)
                player.sent(now, move)
                if move.isdigit():
                    slot = int(move)
            if player.entry_done:
                break
        self.assertEqual(moves, ['trial_mdown', 'trial_mup', '2', 'E', 'Q'])
        self.assertTrue(player.entry_done)

    def test_imported_native_script_uses_new_named_slot_bar(self):
        from axis_import import preview_axis
        data = dict(version=3, roles={
            '1001': {'script': 'if_(slot(20, charge), E), switch(2)'},
        })
        axis = preview_axis(json.dumps(data)).axis
        scripts = {rid: row['script'] for rid, row in axis['roles'].items()}

        player = ComboAxis(ROSTER, scripts, axis['entry'], axis['opener'])
        self.assertFalse(player.errors)
        settle(player, 1, 0.)
        player.slots = {'ammo': 100, 'charge': 15}
        player.slot_meter = 100
        self.assertEqual(player.observe(.2, 1, True, True), 'idle')
        self.assertEqual(player.observe(.3, 1, True, True), 'E')

        missing = ComboAxis(ROSTER, scripts, axis['entry'], axis['opener'])
        settle(missing, 1, 0.)
        missing.slots = {'ammo': 100}
        missing.slot_meter = 100
        self.assertEqual(missing.observe(.2, 1, True, True), '2')


if __name__ == '__main__':
    unittest.main()
