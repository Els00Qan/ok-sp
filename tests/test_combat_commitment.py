"""Regression cases from a live automatic battle. All commands go to a fake sink."""
from unittest import TestCase
from unittest.mock import patch

from character_rotation import HOLD_A, HOLD_E, RoleCycle
from combat_planner import AdaptiveRotation, SkillState
from combat_review import describe_record
from defense_hp import DefenseHP, _red_trail, estimate_hp
from replay import Journal
from team_workshop import free_rotation
from tests.test_character_rotation import SWAPS, battle_as
from tests.test_defense_tactics import bar
from tests.test_gravity_route import PARTY
from tests.test_main_execution import blank, own, prompt_frame, step
from tests.test_rotation_feedback import tick_at


def arm(row):
    """Simulate both edges. A decision alone is not proof of a hold."""
    state, director, _, actions = row

    def dispatch(_h, key, _seen, options, *_args):
        if key in (HOLD_A, HOLD_E):
            options['attempt'].pressed_at = state['clock']
        return True

    def release(*_args):
        edge = director.auto_edge
        if edge and edge.released_at is None:
            edge.released_at = state['clock']
        return True

    state['dispatch_impl'] = dispatch
    director.holds.release = release
    for n in range(10, 34):
        tick_at(state, director, n/20)
        if actions:
            return state['clock']
    raise AssertionError('missing opener')


def follow(row, start, limit, dt=.05):
    s, dr, _, actions = row
    for i in range(1, limit+1):
        tick_at(s, dr, start+dt*i)
        if actions[-1] in SWAPS:
            break


class HoldsAndAmmo(TestCase):
    def test_short_letter_gap_requires_fresh_same_seal(self):
        for case in ('ready', 'paid', 'flicker', 'unknown', 'late', 'manual', 'dodge', 'owner', 'long'):
            with self.subTest(case=case), battle_as('1013', ready='') as row, \
                    patch('rotation_driver.joint_delivery', return_value=100) as seal:
                s, dr, _, actions = row
                begin = arm(row)
                self.assertEqual(actions, [HOLD_A])
                gap = begin + (.56 if case == 'long' else .328)
                # Short gap after an uninterrupted hold until the last HUD.
                for i in range(1, int((gap-begin)*20)):
                    tick_at(s, dr, begin+i/20)
                s['clock'] = gap
                dr.interrupt(gap, lost=True)
                self.assertFalse(dr.rotation.cycle.held)
                if case in ('manual', 'dodge'):
                    dr.interrupt(gap+.01, defense='dodge' if case == 'dodge' else '')
                if case == 'owner':
                    s['slot'] = 2
                if case == 'late':
                    gap += 1
                if case in ('paid', 'unknown'):
                    seal.return_value = 0 if case == 'paid' else None
                if case == 'flicker':
                    seal.side_effect = lambda _: 0 if s['clock']-gap < .12 else 100
                follow(row, gap, 3)
                self.assertEqual(actions.count(HOLD_A), 1)
                follow(row, gap+.15, 26)
                self.assertEqual(actions.count(HOLD_A), 2 if case == 'ready' else 1)

    def test_one_dodge_after_a_brief_gap_cannot_steal_the_magazine(self):
        for case in ('empty', 'partial', 'unknown', 'manual', 'other_warning'):
            with self.subTest(case=case), battle_as(
                    '1509', ready='E', bars={'lance': 0, 'heavy': 0}) as row:
                s, dr, _, actions = row
                gap = arm(row)+.032
                self.assertEqual(actions, [HOLD_A])
                s['clock'] = gap
                dr.interrupt(gap, lost=True)
                follow(row, gap, 14)
                self.assertEqual(actions, [HOLD_A, HOLD_A])
                c = dr.rotation.cycle
                self.assertTrue(c.hold_rechecked)
                self.assertFalse(c.load_retried)
                s['clock'] = gap+.74
                dr.interrupt(gap+.74, defense='pending', warning_id=52)
                self.assertFalse(c.held)
                if case == 'manual':
                    dr.interrupt(gap+.76)
                s['clock'] = gap+.81
                dr.interrupt(gap+.81, defense='dodge', warning_id=53 if case=='other_warning' else 52)
                s['meters']['1509','lance'] = {'partial':33, 'unknown':None}.get(case, 0)
                follow(row, gap+.81, 19)
                self.assertEqual(actions.count(HOLD_A), 3 if case == 'empty' else 2)
                if case == 'empty':
                    self.assertTrue(c.load_retried)
                    s['clock'] = gap+1.8
                    dr.interrupt(gap+1.8, defense='guard', warning_id=53)
                    follow(row, gap+1.8, 22)
                    self.assertEqual(actions.count(HOLD_A), 3)

    def test_pending_warning_does_not_extend_charge_deadline(self):
        for case in ('same', 'expired', 'other', 'lost', 'pause'):
            with self.subTest(case=case), battle_as(
                    '1509', ready='E', bars={'lance': 0, 'heavy': 0}) as row:
                s, dr, _, actions = row
                t = arm(row)+.05
                c = dr.rotation.cycle
                s['clock'] = t
                dr.interrupt(t, defense='pending', warning_id=83)
                dr.interrupt(t+.07, defense='pending', warning_id=83)
                if case in ('lost', 'pause'):
                    dr.interrupt(t+.08, lost=case=='lost')
                if case == 'same':
                    tick_at(s, dr, t+.09)
                dr.interrupt(t+(1.0 if case=='expired' else .14), defense='dodge',
                             warning_id=84 if case=='other' else 83)
                self.assertAlmostEqual(c.load_retry_until, t+.95 if case=='same' else 0.)
                self.assertEqual(actions.count(HOLD_A), 1)

    def test_first_round_lights_at_old_timeout_and_requires_a_pair(self):
        for case in ('steady', 'flicker', 'stale'):
            with self.subTest(case=case):
                c = RoleCycle(PARTY)
                c.reset_visit(2)
                c.bars = {'lance':0, 'heavy':0}
                c.start_loading()
                c.sent(0., HOLD_A)
                for i in range(1,22):
                    self.assertIsNone(c.load_status(i/10,0,0))
                self.assertIsNone(c.load_status(2.17,33,0))
                self.assertEqual(c.loaded, 0)
                if case=='steady':
                    self.assertIsNone(c.load_status(2.24,33,0))
                    self.assertEqual(c.loaded, 33)
                elif case=='flicker':
                    self.assertIsNone(c.load_status(2.26,0,0))
                    self.assertTrue(c.load_status(2.43,33,0))
                    self.assertEqual(c.loaded, 0)
                else:
                    self.assertTrue(c.load_status(2.44,33,0))
                    self.assertEqual(c.loaded, 0)
                self.assertAlmostEqual(c.held_until, 4.8)

class Opportunities(TestCase):
    def setUp(self):
        key = patch('rotation_driver.resolve_interaction_key', return_value='F')
        key.start()
        self.addCleanup(key.stop)

    def test_auto_execute_from_a_cold_start_before_the_first_slot_pair(self):
        # Do not seed r.slot. The prompt observer runs before observe()
        # has accepted the very first pair of portraits.
        for i, rid in enumerate(PARTY,1):
            with self.subTest(slot=i), battle_as(rid, team=PARTY, slot=i, ready='') as row:
                s, dr, _, actions = row
                r = dr.rotation
                self.assertIsNone(r.slot)
                step(row, .55, frame=blank())
                self.assertFalse(actions)
                self.assertFalse(r.volley_open(.55))
                for n in range(6,12):
                    step(row, n/10, frame=blank())
                    if r.slot==i:
                        break
                self.assertEqual(r.slot, i)
                self.assertNotIn('F',actions)

    def test_another_prompt_needs_a_real_break_in_visibility(self):
        for case in ('cleared', 'single', 'continuous', 'lost'):
            with self.subTest(case=case), battle_as('1001', team=PARTY, ready='') as row:
                s, _, _, a = row
                own(row, ready='')
                s['lit'] = {}
                present = prompt_frame(center=(640,360))
                next_event = prompt_frame(center=(840,380))
                step(row, 1., frame=present)
                step(row, 1.08, frame=present)
                self.assertEqual(a,['F'])
                for n in range(12,35):
                    gap = n < 31
                    image = present if case in ('single','continuous') else next_event
                    if gap and (case in ('cleared','lost') or case=='single' and n==30):
                        image = blank()
                    step(row, n/10, frame=image, combat=not (gap and case=='lost'))
                self.assertEqual(a.count('F'), 2 if case=='cleared' else 1)

    def test_support_finishes_recovery_then_returns_to_damage_for_execution(self):
        with battle_as('1505', slot=4, team=PARTY, ready='E') as row:
            _, _, _, a = row
            r = own(row, ready='E')
            r.gravity = None
            r.tried.add('Q')
            r.cycle.charge_attempted = True
            r.next_cast = r.cycle.swap_after = 2.
            for t in (1.83, 1.91):
                step(row, t)
                self.assertEqual(a, [])
            step(row, 2.01)
            self.assertEqual(a, ['trial_1'])


class PlanningEvidence(TestCase):
    def test_seen_ready_e_beats_unseen_q(self):
        team = ('1004','1005','1008','1014')
        r = AdaptiveRotation(SkillState(team, {}), automatic=True).configure(team, free_rotation(team))
        for i in range(61):
            now = i/10
            if i==2:
                r.visited = {2,4}
                r.state.record_icons(2, .1, True, False)
                r.state.record_icons(4, .1, False, False)
            r.observe_resource(now, 1, {}, reactor=False)
            r.state.record_icons(1, now, False, False)
            k = r.observe(now,1,False,False)
            if k and k.isdigit():
                self.assertEqual(k, '2')
                return
            if k=='tap':
                r.sent(now, k)
        self.fail('no useful handoff')

    def test_last_visit_is_not_evidence_of_a_full_route(self):
        for missing in (None,'shot','main','support','late'):
            with self.subTest(missing=missing), battle_as('1001', team=PARTY) as row:
                r = own(row)
                g = r.gravity
                g.index = len(g.visits)-1
                g.rounds_verified = 3 if missing=='shot' else 4
                g.acknowledged = {(s,'Q') for s in (1,2,3,4)}
                r.confirmed.clear()
                if missing!='late':
                    r.confirmed.add('Q')
                if missing in ('main','support'):
                    g.acknowledged.remove((1 if missing=='main' else 4,'Q'))
                self.assertIsNone(g.next_visit(r, 5.))
                self.assertTrue(g.finished)
                self.assertEqual(g.complete, missing is None)

    def test_satisfied_load_keeps_the_same_support_for_the_next_job(self):
        with battle_as('1505', team=PARTY, slot=4) as row:
            r = own(row, job='gather')
            g = r.gravity
            g.index = g.visits.index((4,'gather'))
            g.loaded_until = 7.
            r.confirmed.add('Q')
            self.assertEqual(g.next_visit(r,2.), 'idle')
            self.assertEqual((g.job,r.cycle.job), ('bounce','bounce'))
            self.assertIn('Q',r.confirmed)
            self.assertIsNone(r.target)

class RedTrailContext(TestCase):
    @staticmethod
    def trail():
        image = bar(85)
        image[668:674, 721:741] = (57,60,192)
        return image

    def test_trail_is_not_a_health_estimate(self):
        image = self.trail()
        self.assertTrue(_red_trail(image))
        self.assertIsNone(estimate_hp(image))
        split = self.trail()
        split[668:674,729:731] = 85
        shield = self.trail()
        shield[668:674,721:741] = (45,154,205)
        cover = self.trail()
        cover[662:679,706:748] = 0
        for invalid in (bar(99),bar(50),None,split,shield,cover):
            self.assertFalse(_red_trail(invalid))

    @patch('defense_hp.active_slot',return_value=2)
    @patch('defense_hp.read_portrait',return_value='1509')
    def test_trail_keeps_timing_but_never_credits_or_blames_a_defense(self, role, slot):
        for case in ('before','after','wait','switched'):
            with self.subTest(case=case):
                slot.return_value = 2
                log = Journal()
                hp = DefenseHP(log)
                event = dict(warning_id=41, move='dodge', decision='ray',
                             seen_at=.89 if case=='wait' else 1., decided_at=1., source='ray')
                if case=='wait':
                    hp.observe(bar(98),.89,dict(event,decision='ray_pending'))
                    hp.observe(self.trail(),.95,{})
                image = self.trail() if case=='before' else bar(98)
                hp.observe(image,1.,event)
                cmd = log.add('input',move='dodge',background=False,result='sent',warning_id=41)
                hp.dispatched(cmd,1.,1.02,image)
                if case=='switched':
                    slot.return_value = 1
                hp.observe(self.trail(),1.21,{})
                row = log.snapshot()[-1]
                self.assertEqual(row['kind'],'defense_hp')
                self.assertEqual((row['direction'],row['injury']),('unknown','unknown'))
                self.assertIsNone(row['hp_after'])
                if case=='switched':
                    self.assertEqual(row['reason'],'switched')
                    self.assertNotIn('hp_red_tail',row)
                else:
                    self.assertEqual(row['hp_red_tail'],'after' if case=='after' else 'before')
                    self.assertIn('按键后' if case=='after' else '按键前',str(describe_record(row)))
