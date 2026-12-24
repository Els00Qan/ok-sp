"""The combo axis must always make progress.

A real fight exposed two ways it could stall: a plain key step whose icon read
dark sat there forever, so the switch behind it never ran, and a switch
animation washes the icons out, which made an "if lit" branch skip itself.
Both looked like "this role never switches and never casts".
"""
import unittest

from combo_axis import ComboAxis, KEY_WAIT, SWITCH_SETTLE

ROSTER = ('1505', '1509', '1502', '1501')


def axis_for(rid, script):
    axis = ComboAxis(ROSTER, {rid: script})
    assert not axis.errors, axis.errors
    return axis


def settle(axis, slot, now, e=True, q=True):
    """Two frames are needed before the slot is adopted and the script runs."""
    axis.observe(now, slot, e, q)
    return axis.observe(now + .1, slot, e, q)


class KeyStepTests(unittest.TestCase):
    def test_dark_key_does_not_stall_the_switch_behind_it(self):
        # 库拉蒂's real script: E sits in front of the switch to slot 2.
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., False, False)
        now, seen = .1, []
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        self.assertEqual(seen, ['2'], 'the switch must still happen when E never lights')
        self.assertLessEqual(now, SWITCH_SETTLE + KEY_WAIT + .5, 'the wait must be bounded')

    def test_a_key_that_lights_in_time_is_pressed(self):
        axis = axis_for('1502', 'E, switch(2)')
        settle(axis, 3, 0., True, False)
        self.assertEqual(axis.observe(.2, 3, True, False), 'E')


class SwitchAnimationTests(unittest.TestCase):
    SCRIPT = 'if_(Q, Q, switch(2)), switch(4)'

    def test_a_wash_out_right_after_a_switch_does_not_skip_the_branch(self):
        # On arrival the icons read dark, which is the animation, not a "no".
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        # Land on slot 3; Q reads dark through the settle window, then returns.
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        self.assertEqual(axis.observe(.4, 3, False, False), 'idle',
                         'the wash-out must hold, not skip')
        lit = None
        for tick in range(8):
            now = .5 + tick * .1
            key = axis.observe(now, 3, False, True)
            if key and key != 'idle':
                lit = key
                break
        self.assertEqual(lit, 'Q', 'the branch must survive the wash-out')

    def test_dark_icons_after_the_window_are_a_real_no(self):
        axis = axis_for('1502', self.SCRIPT)
        settle(axis, 1, 0., True, True)
        axis.observe(.2, 3, False, False)
        axis.observe(.3, 3, False, False)
        seen, now = [], .3
        for tick in range(40):
            now += .1
            key = axis.observe(now, 3, False, False)
            if key and key != 'idle':
                seen.append(key)
                break
        # Q is genuinely dark, so the if_ branch is skipped and the step after
        # it runs. Skipping too early would have thrown the Q branch away.
        self.assertEqual(seen, ['4'], 'the fallthrough step runs once the window ends')
        self.assertGreater(now, SWITCH_SETTLE)


if __name__ == '__main__':
    unittest.main()
