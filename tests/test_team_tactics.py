"""Offline tests of free-party routes, independent of capture and input."""
import itertools
import unittest

from combat_planner import AdaptiveRotation, SkillState
from rotation_trial import CINDERELLA, DETECTIVE, LONGWIND
from team_tactics import Action, TeamTactics
from team_workshop import free_rotation, preset


PARTY = ('1001', '1509', '1013', '1505')


def make(roster=PARTY):
    return AdaptiveRotation(SkillState(roster, {})).configure(roster, free_rotation(roster))


def arrive(r, slot, now):
    for t in (now, now+.1):
        r.observe(t, slot, False, False)
    assert r.slot == slot


def setup(r, now=1., slot=3, *, feedback=True):
    arrive(r, slot, now-.3)
    r.sent(now, 'Q')
    if feedback:
        r.confirm(now+.15, slot, 'Q', now)


def offer(slot, key='Q', evidence=0, score=3):
    return Action(slot, key, score, evidence)


class RelayTests(unittest.TestCase):
    def test_every_permutation_and_both_detectives(self):
        for detective in ('1001','1002'):
            for ids in itertools.permutations((detective, *PARTY[1:])):
                with self.subTest(team=ids):
                    r = make(ids)
                    start, pull, carry = (ids.index(k)+1 for k in ('1013','1505',detective))
                    setup(r, slot=start)
                    t = r.tactics
                    self.assertEqual((t.relay.setup, t.relay.receiver), (pull, carry))
                    self.assertEqual(r.observe(1.9, start, True, False), str(pull))
                    self.assertFalse(r.visited)
                    arrive(r, pull, 2.)
                    self.assertEqual(r.switches, 1)
                    self.assertEqual(r.visited, {start})
                    self.assertEqual(r.observe(2.2, pull, True, True), 'idle')
                    self.assertEqual(r.observe(2.3, pull, True, True), 'Q')
                    r.sent(2.3, 'Q')
                    r.confirm(5.2, pull, 'Q', 2.3)
                    # A real animation consumes the 5 s budget.
                    self.assertEqual(t.relay.until, 7.3)
                    self.assertFalse(t.relay.setup)
                    self.assertEqual(r.observe(5.3, pull, True, False), str(carry))
                    arrive(r, carry, 5.4)
                    self.assertIsNone(t.relay)
                    self.assertEqual(t.burst.slot, carry)
                    self.assertEqual(t.burst.until, 7.3)
                    r.observe_resource(5.6, carry, {'ammo': 33})
                    self.assertEqual(r.observe(5.6, carry, True, False), 'idle')
                    r.observe_resource(5.7, carry, {'ammo': 33})
                    self.assertEqual(r.observe(5.7, carry, True, False), 'E')
                    self.assertEqual(r.switches, 2)

    def test_score_uses_best_action_not_sum(self):
        r = make()
        arrive(r, 4, 1.)
        r.state.record_icons(1, 1.1, True, True)
        r.state.record_icons(3, 1.1, False, True)
        self.assertGreater(r.priority(3, 1.3, 4), r.priority(1, 1.3, 4))
        r.state.ends[3, 'Q'] = 4.
        self.assertEqual(r.priority(3, 1.3, 4)[0], 0)
        self.assertGreater(r.priority(3, 4.1, 4)[0], 0)

    def test_known_pressured_actor_over_unknown_nominal_dps(self):
        t = TeamTactics(('1502','1509','1501','1001'))
        t.confirm(1., 1, 'Q', .5, [offer(3), offer(4), offer(2,'E',2,4)])
        self.assertEqual(t.relay.receiver, 2)
        self.assertFalse(t.relay.setup)

    def test_elemental_routes_and_no_wrong_element_bonus(self):
        t = TeamTactics(('1010','1009','1501','1003'))
        t.confirm(12., 1, 'Q', 10., [offer(3,'Q',2), offer(2), offer(4)])
        self.assertEqual(t.relay.receiver, 2)
        self.assertEqual(t.bonus(22., 3, 'E'), 0)
        self.assertEqual(t.bonus(22., 2, 'E'), 1)
        self.assertEqual(t.bonus(60., 2, 'E'), 0)
        t.confirm(65., 1, 'Q', 62., [offer(3), offer(4)])
        self.assertIsNone(t.relay)

    def test_no_phantom_request_on_a_press_wrong_actor_or_wrong_cast(self):
        r = make()
        setup(r, feedback=False)
        r.confirm(1.1, 1, 'Q', 1.)
        r.confirm(1.2, 3, 'E', 1.)
        r.confirm(1.3, 3, 'Q', .99)
        self.assertFalse(r.tactics.effects)
        self.assertIsNone(r.tactics.relay)
        r.confirm(1.4, 3, 'Q', 1.)
        first = r.tactics.relay
        r.confirm(1.5, 3, 'Q', 1.)
        self.assertIs(r.tactics.relay, first)

    def test_optional_unready_or_empty_does_not_trap_the_route(self):
        for disabled in ('exhausted', 'cooldown', 'missed', 'quiet', 'dark'):
            with self.subTest(disabled=disabled):
                r = make()
                if disabled == 'exhausted':
                    r.exhausted.add(4)
                if disabled == 'cooldown':
                    r.state.ends[4, 'Q'] = 5.
                if disabled == 'missed':
                    r.missed_switches.add(4)
                if disabled == 'quiet':
                    r.quiet_visits[4] = (1, .8)
                if disabled == 'dark':
                    r.state.record_icons(4, .8, True, False)
                setup(r)
                self.assertFalse(r.tactics.relay.setup)
                self.assertEqual(r.observe(2., 3, True, False), '1')

    def test_assist_needs_two_adjacent_ready_frames_even_during_the_grace_period(self):
        for dimmed in (False, None, 'veto'):
            with self.subTest(interruption=dimmed):
                r = make()
                setup(r)
                self.assertEqual(r.observe(1.9, 3, True, False), '4')
                arrive(r, 4, 2.)
                self.assertEqual(r.observe(2.16, 4, False, True), 'idle')
                if dimmed == 'veto':
                    r.state.uncertain.add((4, 'Q'))
                self.assertEqual(r.observe(2.21, 4, False, dimmed=='veto' or dimmed), 'idle')
                r.state.uncertain.clear()
                self.assertEqual(r.observe(2.25, 4, False, True), 'idle')
                self.assertEqual(r.observe(2.31, 4, False, True), 'Q')

    def test_one_new_portrait_on_either_side_of_a_long_gap_is_not_a_switch(self):
        r = make()
        arrive(r, 1, .1)
        r.target = 3
        r.observe(.3, 3, True, True)
        r.observe(1.1, 3, True, True)
        self.assertEqual((r.slot, r.target, r.switches), (1, 3, 0))
        r.observe(1.2, 3, True, True)
        self.assertEqual((r.slot, r.target, r.switches), (3, None, 1))

    def test_dark_or_unknown_assist_gives_way_quickly(self):
        for signal in (None,False):
            with self.subTest(signal=signal):
                r = make()
                setup(r)
                self.assertEqual(r.observe(1.9,3,True,False),'4')
                arrive(r,4,2.)
                self.assertEqual(r.observe(2.2,4,True,signal),'idle')
                self.assertEqual(r.observe(2.7,4,True,signal),'idle')
                self.assertEqual(r.observe(3.,4,True,signal),'1')
                self.assertNotIn(4, r.tactics.effects)

    def test_optional_switch_timeout_skips_even_the_old_retry(self):
        r = make()
        setup(r)
        self.assertEqual(r.observe(1.9,3,True,False),'4')
        self.assertEqual(r.observe(2.9,3,True,False),'1')
        self.assertEqual(r.target,1)
        self.assertEqual(r.switches,0)
        self.assertEqual(r.probes,0)
        self.assertFalse(r.visited)

    def test_explicit_skip_and_no_deferred_carry(self):
        r = make()
        setup(r)
        r.observe(1.9,3,True,False)
        r.skip_exhausted(2.)
        self.assertEqual(r.tactics.relay.next_slot,1)
        r.observe(2.2,3,True,False)
        self.assertEqual(r.observe(2.5,3,True,False),'1')
        r.defer_switch(2.6)
        self.assertIsNone(r.tactics.relay)
        self.assertIn(1,r.missed_switches)

    def test_no_futile_requests_when_only_receiver_is_locked_out(self):
        for block in ('cooldown', 'exhausted', 'quiet'):
            r = make()
            if block == 'exhausted':
                r.exhausted.add(1)
            elif block == 'quiet':
                r.quiet_visits[1] = (2, .9)
            else:
                for k in 'EQ':
                    r.state.ends[1,k] = 20.
            setup(r)
            self.assertIsNone(r.tactics.relay)

    def test_interruption_does_not_extend_the_route_or_invent_arrival(self):
        r = make()
        setup(r)
        end = r.tactics.relay.until
        r.observe(1.9,3,True,False)
        r.defend(2.)
        self.assertEqual(r.tactics.relay.until, end)
        r.observe(end+.1,3,True,False)
        self.assertIsNone(r.tactics.relay)
        self.assertIsNone(r.target)
        self.assertFalse(r.visited)
        self.assertEqual(r.switches,0)
        self.assertIsNone(r.tactics.burst)

    def test_unplanned_actor_cancels_remaining_steps(self):
        r = make()
        setup(r)
        r.observe(1.9,3,True,False)
        arrive(r,2,2.)
        self.assertIsNone(r.tactics.relay)
        self.assertIsNone(r.tactics.burst)
        self.assertEqual(r.switches,0)

    def test_optional_buffs_do_not_recursively_add_another_assist(self):
        t = TeamTactics(('1016','1502','1504','1503'))
        options = [offer(2,'Q',1),offer(3,'Q',2),offer(4,'E',1)]
        t.confirm(2.,1,'Q',.1,options)
        self.assertEqual(t.relay.setup,3)
        t.sent(2.7,3,'Q')
        t.confirm(4.,3,'Q',2.7,[offer(2,'Q',2),offer(4)])
        self.assertEqual(t.relay.next_slot,4)
        self.assertEqual(t.relay.until,10.)
        self.assertEqual(t.relay.setup,0)

    def test_no_automatic_steps_leak_across_modes(self):
        r = make()
        setup(r)
        for team, ids in (('detective',DETECTIVE),('longwind',LONGWIND),
                          ('cinderella',CINDERELLA)):
            r.configure(ids,preset(team))
            self.assertIsNone(r.tactics)
            self.assertFalse(r.free_team)
            self.assertIsNone(r.dispatched)
            self.assertFalse(r.spent)
