"""Offline movement of real automatic plans through the live decision/dispatch path."""
from contextlib import contextmanager
import unittest
from unittest.mock import patch

import numpy as np

from combat_planner import SkillState
from rotation_trial import skill_signal, lit_skill
from silver_match import ROLES
from skill_icons import skill_icons
from team_workshop import automatic_rotation
from tests.test_rotation_feedback import harness, tick_at
from tests.test_team_tactics import make, arrive, PARTY


@contextmanager
def battle(team=PARTY, slot=3, **kw):
    with harness(team, automatic_rotation(), slot=slot, **kw) as row, \
            patch('rotation_driver.exhausted_slot', return_value=False):
        s, d, _, _ = row
        with patch('rotation_driver.lit_skill', side_effect=lambda _, rid, k, **opts: s['lit'].get(k, False)):
            for stamp in (0., .21, .42):
                s['clock'] = stamp
                d.match(None, stamp)
            assert d.rotation.tactics is not None
            yield row


def frames(s, d, start, end):
    for tick in range(start, end+1):
        tick_at(s, d, tick/10)


def feedback(journal):
    return [item for item in journal.snapshot() if item['kind']=='skill_feedback']


class IconSignals(unittest.TestCase):
    def test_complete_catalogue_lit_dim_and_unknown_masks(self):
        icons = skill_icons()
        self.assertEqual(len(ROLES), 21)
        img = np.zeros((720, 1280, 3), np.uint8)
        for rid in ROLES:
            for key, suffix, x, y in [('E','2',1202,589), ('Q','3',1130,651)]:
                tpl = icons[rid+suffix][:,:,None]
                with self.subTest(rid=rid, key=key):
                    for scale, expected in [(1,True), (.42,False)]:
                        img[y-19:y+19,x-19:x+19] = np.uint8(tpl*scale)
                        self.assertIs(skill_signal(img, rid, key), expected)
                        self.assertIs(lit_skill(img, rid, key), expected)
                    for gray in (0,125,255):
                        img[y-22:y+22,x-22:x+22] = gray
                        self.assertIsNone(skill_signal(img, rid, key))
                        self.assertFalse(lit_skill(img, rid, key))

    def test_cannot_borrow_another_actors_glyph_or_a_different_button(self):
        img = np.zeros((720,1280,3),np.uint8)
        icons = skill_icons()
        for index in ('15092','15093','10013'):
            for k in (1.,.42):
                img[570:608,1183:1221] = np.uint8(icons[index][:,:,None]*k)
                self.assertIsNone(skill_signal(img,'1001','E'))

    def test_unreadable_layout(self):
        for img in (None,np.zeros((720,1280)),np.zeros((720,1280,3)),np.zeros((1,8,3),np.uint8)):
            self.assertIsNone(skill_signal(img,'1001','Q'))

    def test_countdown_pair_requires_one_owner_time_and_consistent_icon(self):
        img = np.zeros((720,1280,3),np.uint8)
        state = SkillState(PARTY,{})
        def read(slot, stamp, seconds, bright=()):
            with patch('combat_planner.read_seconds',side_effect=[None,seconds]):
                return state.observe(img,slot,stamp,bright=bright)
        self.assertFalse(read(3,1,10.))
        self.assertFalse(read(4,1.1,9.9))
        self.assertFalse(read(4,1.1,9.9))
        self.assertFalse(read(4,1.6,9.4))
        self.assertFalse(read(4,1.7,9.3,'Q'))
        self.assertFalse(read(4,1.8,9.2))
        self.assertFalse(read(4,1.9,3.2))
        self.assertFalse(read(4,2.,None))
        self.assertFalse(read(4,2.1,9.))
        self.assertFalse(state.ends)
        self.assertEqual(read(4,2.2,8.9),{'Q'})
        self.assertAlmostEqual(state.ends[4,'Q'],11.1)


class LivePlanner(unittest.TestCase):
    def test_two_support_ultimates_then_three_verified_uses_of_ammo(self):
        for rid in ('1001','1002'):
            with self.subTest(detective=rid), battle((rid,*PARTY[1:]),lit={'Q':True},
                                                    meters={(rid,'ammo'):100}) as (s,d,j,actions):
                ammo = iter([83,67,50])
                for tick in range(5,67):
                    prev = len(actions)
                    tick_at(s,d,tick/10)
                    if len(actions)==prev:
                        continue
                    key = actions[-1]
                    if key=='trial_Q':
                        s['lit']['Q']=False
                    if key=='trial_E':
                        s['meters'][rid,'ammo']=next(ammo)
                    if key in ('trial_4','trial_1'):
                        s['slot']=int(key[-1])
                        s['lit']={'Q':s['slot']==4, 'E':s['slot']==1}
                    if key=='trial_2':
                        break
                steps = [k[6:] for k in actions if k!='attack']
                self.assertEqual(steps,['Q','4','Q','1','E','E','E','2'])
                self.assertLess(tick,55)
                self.assertEqual(actions[-2],'attack')
                self.assertEqual(d.rotation.switches,2)
                self.assertEqual(d.rotation.visited,{3,4})
                self.assertEqual([x['reason'] for x in feedback(j)],
                                 ['图标已连续两帧变暗']*2+['资源条连续下降']*3)
                self.assertEqual([x['after'] for x in feedback(j)[2:]],[83,67,50])
                self.assertTrue(any('重力增伤＋聚怪' in x.get('route','') for x in j.snapshot()))

    def test_cannot_chain_on_unchanged_ammo_or_a_single_drop(self):
        for readings in ([100]*9,[83,83,100,100,100,100,100,100,100]):
            with battle(slot=1,lit={'E':True},meters={('1001','ammo'):100}) as (s,d,j,a):
                frames(s,d,5,8)
                self.assertEqual(a[-1],'trial_E')
                for tick,n in enumerate(readings,9):
                    s['meters']['1001','ammo']=n
                    tick_at(s,d,tick/10)
                frames(s,d,18,24)
                self.assertEqual(a.count('trial_E'),1)
                self.assertEqual(feedback(j)[-1]['reason'],'未确认图标变化')

    def test_unknown_and_gap_break_a_dark_pair_without_crediting_other_slots(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            for tick,value in ((9,False),(10,None),(11,False),(15,False)):
                s['lit']['Q']=value
                tick_at(s,d,tick/10)
                self.assertFalse(feedback(j))
            s['slot']=2
            frames(s,d,16,17)
            self.assertEqual(feedback(j)[0]['reason'],'切人，停止复核')
            self.assertFalse(d.rotation.tactics.effects)

    def test_defense_preserves_receipt_but_requires_two_new_readings(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            s['lit']['Q']=False
            frames(s,d,9,9)
            d.interrupt(.96,defense='guard')
            frames(s,d,10,10)
            self.assertFalse(feedback(j))
            frames(s,d,11,14)
            self.assertEqual(feedback(j)[0]['reason'],'图标已连续两帧变暗')
            self.assertEqual(a.count('trial_Q'),1)
            self.assertEqual(d.rotation.tactics.relay.receiver,1)

    def test_partial_press_does_not_create_a_request_or_allow_an_early_repeat(self):
        def partial(h,key,seen,opts,valid,shape):
            if key=='trial_Q':
                opts['attempt'].pressed=True
                return False
            return True
        with battle(lit={'Q':True}) as (s,d,j,a):
            s['dispatch_impl']=partial
            frames(s,d,5,8)
            self.assertIn((3,'Q'),d.uncertain)
            s['lit']['Q']=False
            for tick in (9,14,14):
                tick_at(s,d,tick/10)
                self.assertIn((3,'Q'),d.uncertain)
            frames(s,d,15,16)
            self.assertNotIn((3,'Q'),d.uncertain)
            self.assertFalse(feedback(j)[-1]['delivered'])
            self.assertIsNone(d.rotation.tactics.relay)
            self.assertFalse(d.rotation.tactics.effects)
            self.assertEqual(a.count('trial_Q'),1)

    def test_cooldown_can_confirm_even_if_glyph_becomes_unreadable(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            s['lit']['Q']=None
            with patch('combat_planner.read_seconds',side_effect=[None,18.,None,17.9]):
                frames(s,d,9,10)
            item=feedback(j)[0]
            self.assertEqual((item['slot'],item['reason'],item['cd_seconds']),
                             (3,'已连续核对技能冷却',17.9))
            self.assertEqual(d.rotation.tactics.relay.receiver,1)

    def test_two_real_dispatch_rejections_do_not_become_confirmations(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            s['dispatch_impl']=lambda _,k,*args:k!='trial_Q'
            frames(s,d,5,25)
            self.assertEqual(a.count('trial_Q'),2)
            self.assertFalse(feedback(j))
            self.assertFalse(d.rotation.tactics.effects)
            self.assertFalse(d.rotation.spent)

    def test_tingsili_gets_a_paced_shot_before_q_only_after_delivery(self):
        for delivered in (True,False):
            with battle(slot=2,lit={'E':True,'Q':True},
                        meters={('1509','lance'):33,('1509','heavy'):0}) as (s,d,j,a), \
                    patch('rotation_driver.cannon_sight',return_value=False) as sight:
                def send(_,key,seen,opts,*args):
                    if key=='trial_E':
                        opts['attempt'].pressed=True
                        sight.return_value=delivered
                        return delivered
                    if key=='attack':
                        self.assertTrue(sight.return_value)
                        s['meters']['1509','lance']=0
                    return True
                s['dispatch_impl']=send
                frames(s,d,5,24)
                self.assertEqual([k for k in a if k!='attack'],['trial_E','trial_Q'])
                i,k=a.index('trial_E'),a.index('trial_Q')
                self.assertEqual('attack' in a[i+1:k],delivered)
                self.assertLessEqual(k-i,3)

    def test_loaded_vs_unloaded_or_missing_secondary_meter(self):
        for rid,values,expected in [
              ('1001',{'ammo':0,'charge':None},False),
              ('1002',{'ammo':17,'charge':None},True),
              ('1509',{'lance':0,'heavy':100},True),
              ('1509',{'lance':None,'heavy':None},False),
              ('1509',{'lance':0,'heavy':66},False),
              ('1006',{'experience':100,'instinct':None},True),
              ('1006',{'experience':80,'instinct':100},False),
              ('1003',{},True),('1016',{},False)]:
            team=(rid,'1004','1013','1505')
            with self.subTest(rid=rid,meters=values),battle(team,slot=1,lit={'E':True},
                    meters={(rid,k):v for k,v in values.items()}) as (s,d,j,a):
                frames(s,d,5,12)
                self.assertEqual('trial_E' in a,expected)
                if rid=='1001':
                    self.assertIn(1,d.rotation.empty_at)
                if rid=='1509' and values['lance'] is None:
                    self.assertNotIn(1,d.rotation.empty_at)

    def test_staying_in_needs_a_new_cooldown_and_two_live_frames_to_cast_again(self):
        for key in ('E','Q'):
            with self.subTest(key=key), battle(('1003','1004','1013','1505'),slot=1,
                    lit={key:True}) as (s,d,j,a):
                r=d.rotation
                r.exhausted.update((2,3,4))
                frames(s,d,5,8)
                self.assertEqual(a.count('trial_'+key),1)
                s['lit'][key]=False
                frames(s,d,9,10)
                # A brief dim and relight alone must not start a repeat.
                s['lit'][key]=True
                frames(s,d,11,31)
                self.assertEqual(a.count('trial_'+key),1)
                s['lit'][key]=None
                values=[2.0,None,1.9,None] if key=='E' else [None,2.,None,1.9]
                with patch('combat_planner.read_seconds',side_effect=values):
                    frames(s,d,32,33)
                s['lit'][key]=True
                frames(s,d,34,52)
                self.assertEqual(a.count('trial_'+key),1)
                frames(s,d,53,70)
                self.assertEqual(a.count('trial_'+key),2)
                self.assertNotIn('trial_holdE',a)

    def test_failed_or_uncertain_input_cannot_rearm_even_with_decaying_digits(self):
        for uncertain in (True,False):
            r=make()
            arrive(r,3,.3)
            r.exhausted.update((1,2,4))
            if uncertain:
                r.sent(1.,'Q',uncertain=True)
            else:
                r.rejected('Q')
                r.rejected('Q')
            r.state.ends[3,'Q']=4.
            self.assertNotIn('Q',[r.observe(n/10,3,False,True) for n in range(20,75)])

    def test_late_assist_receipt_does_not_create_a_second_route(self):
        for expired in (False,True):
            r=make()
            arrive(r,3,.6)
            r.sent(1.,'Q')
            r.confirm(1.1,3,'Q',1.)
            self.assertEqual(r.observe(1.9,3,False,False),'4')
            arrive(r,4,2.)
            r.sent(2.25,'Q')
            # A brief disappearance of the HUD need not finish an assist.
            self.assertEqual(r.observe(5.,4,False,False),'idle')
            if expired:
                r.confirm(7.4,4,'Q',2.25)
                self.assertNotIn(4,r.tactics.effects)
            else:
                r.confirm(5.1,4,'Q',2.25)
                self.assertIn(4,r.tactics.effects)
                self.assertEqual(r.tactics.relay.until,7.25)
            self.assertEqual(r.tactics.relay.receiver,1)
            self.assertFalse(r.tactics.relay.setup)
            r.tactics.expire(10.)
            self.assertIsNone(r.tactics.relay)

    def test_ended_fight_leaves_one_unconfirmed_receipt(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            d.reset()
            d.reset()
            self.assertEqual(len(feedback(j)),1)
            self.assertEqual(feedback(j)[0]['skill'],'Q')
            self.assertIn('停止复核',feedback(j)[0]['reason'])

    def test_clear_sample_invalidates_dim_digit_and_resource_evidence(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            s['lit']['Q']=False
            with patch('combat_planner.read_seconds',side_effect=[None,18.,None,17.9]):
                tick_at(s,d,.9)
                d.clear_sample(.95)
                tick_at(s,d,1.)
            self.assertFalse(feedback(j))
            tick_at(s,d,1.1)
            self.assertEqual(feedback(j)[0]['reason'],'图标已连续两帧变暗')

    def test_post_e_followers_do_not_use_a_hold_or_jump_straight_to_a_switch(self):
        for rid in ('1004','1008','1011','1014'):
            with self.subTest(role=rid):
                r=make((rid,'1003','1013','1505'))
                arrive(r,1,0.)
                r.sent(2.4,'E')
                self.assertIsNone(r.observe(3.3,1,True,True))
                self.assertIn('点按普攻',r.reason)
                self.assertEqual(r.observe(3.9,1,False,True),'idle')
                self.assertEqual(r.observe(4.,1,False,True),'Q')

    def test_full_bounce_requires_full_fluff_not_candy(self):
        for fluff,sugar,ordered in ((100,0,True),(75,100,False),(0,100,False)):
            with battle(slot=4,lit={'E':True},meters={('1505','fluff'):fluff,
                        ('1505','sugar'):sugar}) as (s,d,j,a):
                frames(s,d,5,8)
                s['meters']['1505','fluff']=s['meters']['1505','sugar']=0
                frames(s,d,9,13)
                self.assertEqual(bool(d.rotation.tactics.relay),ordered)
                if ordered:
                    self.assertEqual(feedback(j)[0]['reason'],'资源条连续下降')

    def test_ashley_stance_never_repeats_q_to_end_burst(self):
        r=make(('1501','1509','1013','1505'))
        arrive(r,1,0.)
        r.sent(.4,'Q')
        r.confirm(1.,1,'Q',.4)
        r.spent.clear()
        self.assertFalse(r.score(1,'Q',12.3))
        self.assertTrue(r.score(1,'Q',12.5))

    def test_optional_starved_switch_returns_to_available_target(self):
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            s['lit']['Q']=False
            frames(s,d,9,18)
            self.assertEqual(a[-1],'trial_4')
            s['slot']=4
            frames(s,d,19,32)
            self.assertEqual([k for k in a if k!='attack'],['trial_Q','trial_4','trial_1'])
            self.assertNotIn(1,d.rotation.visited)


class SwitchVisits(unittest.TestCase):
    @staticmethod
    def sample():
        def row(n,slot=2,**kw):
            return dict(seq=n,time=100.+n/4,team='free',slot=slot,**kw)
        return [
            row(1,kind='rotation',round=3,reason='切人已确认',op_id=7,lance=0,heavy=0),
            row(2,kind='rotation_tap',sent=True),
            row(3,kind='rotation',round=3,reason='防御优先',combat_action='guard'),
            row(4,kind='rotation',round=4,reason='等待主控头像',lance=0,heavy=0,cd_q=7.5),
            row(5,kind='rotation_tap',sent=False),
            row(6,kind='rotation',target_slot=4,sent=True,key='<redacted>'),
            row(7,4,kind='rotation',round=4,reason='切人已确认',op_id=8),
            row(8,4,kind='rotation',round=4,reason='组合技，补充辅助',skill='Q',sent=True,key='<redacted>'),
            row(9,4,kind='skill_feedback',skill='Q',reason='图标已连续两帧变暗'),
            row(10,1,kind='rotation',round=4,reason='切人已确认',op_id=9),
        ]

    def test_completed_visits_cross_a_round_and_use_the_unfiltered_journal(self):
        from combat_review import review_timeline,filter_records,event_details
        rows = self.sample()
        timeline = review_timeline(reversed(rows))
        self.assertFalse(any('_visit' in r for r in rows))
        self.assertEqual(rows[7]['key'],'<redacted>')
        self.assertNotIn('_visit',timeline[-1])
        first, = filter_records(timeline,text='本段未见 E/Q',round_no=3)
        self.assertEqual(first['_visit'].seconds,1.5)
        self.assertEqual(first['_visit'].taps,1)
        details = event_details(first,timeline)
        for text in ('防御中断','有 Q 冷却记录','多次读到弹药为零'):
            self.assertIn(text,details)
        second = timeline[6]
        self.assertEqual(second['_visit'].q,1)
        self.assertIn('核对辅助技能',event_details(second,timeline))
        self.assertNotIn('未见 E/Q',event_details(second,timeline))

    def test_masked_red_wait_does_not_count_as_another_defense(self):
        from combat_review import review_summary,round_summary,describe_summary
        rows = [dict(seq=i+1,time=10.+i,kind='rotation',round=1,slot=2,
                     reason=reason,key='<redacted>')
                for i,reason in enumerate(('等待红光闪避','防御优先'))]
        summary = review_summary(rows)
        self.assertEqual(summary['characters'][0]['defense_interrupts'],1)
        self.assertEqual(summary['defense']['total'],1)
        self.assertEqual(summary['defense']['keys'],{'pending':1,'防御':1})
        self.assertEqual(round_summary(rows)[0]['defense_keys'],{'pending':1,'防御':1})
        text = describe_summary(summary)
        self.assertIn('防御类型未知×1',text)
        self.assertIn('等待闪避 ×1',text)

    def test_partial_or_untyped_input_never_counts_as_a_cast(self):
        from combat_review import review_timeline
        for fields,tag in ((dict(skill='E',pressed=True,sent=False),'已按下，送达未确认'),
                           (dict(key='<redacted>',sent=True),'存在未标明的按键')):
            rows = self.sample()
            rows[3].update(fields,heavy=None)
            visit = review_timeline(rows)[0]['_visit']
            self.assertEqual(visit.e+visit.q,0)
            self.assertIn(tag,visit.observations)
            self.assertNotIn('多次读到弹药为零',visit.observations)

    def test_partial_journals_manual_control_or_unknown_actors_break_the_visit(self):
        from combat_review import review_timeline
        for fields in (dict(seq=91),dict(time=None),dict(team='pending'),dict(slot=None),
                       dict(slot=3),dict(kind='configure'),dict(kind='trial_end'),
                       dict(reason='手动操作，暂停打轴'),dict(reason='已检测到换人，复核后续轴')):
            rows = self.sample()
            rows[3].update(fields)
            self.assertNotIn('_visit',review_timeline(rows)[0],fields)
        rows = self.sample()
        for r in rows[3:]:
            r['time'] += 7
        self.assertNotIn('_visit',review_timeline(rows)[0])
        rows = self.sample()
        rows[6]['slot'] = 2
        self.assertNotIn('_visit',review_timeline(rows)[0])
        self.assertNotIn('_visit',review_timeline(rows[:4])[0])

    def test_switch_and_first_attack_are_measured_separately_on_partial_visits(self):
        from combat_review import review_timeline, filter_records, event_details
        rows = self.sample()
        rows[5]['op_id'] = 8
        rows[7].update(sent=False,pressed=True)
        rows[8].update(kind='rotation',key='guard',sent=True)
        rows[9].update(slot=4,kind='rotation',key='attack',held_skill=True,sent=True,
                       reason='蓄力备弹')
        rows.append(dict(seq=11,time=102.942,slot=4,kind='rotation',team='free',
                         key='<redacted>',skill='E',sent=True))
        out = review_timeline(reversed(rows))
        self.assertNotIn('_entry',rows[6])
        self.assertNotIn('_visit',out[6])
        entry = out[6]['_entry']
        self.assertEqual((entry.switch_ms,entry.first,entry.first_ms),(250,'长 A',750))
        self.assertEqual((entry.skill,entry.skill_ms),('E',1192))
        self.assertEqual(filter_records(out,text='首招 750 首个技能 1192'),[out[6]])
        self.assertIsNone(out[0]['_entry'].switch_ms)
        self.assertEqual(out[0]['_entry'].first,'A')
        self.assertEqual(out[0]['_visit'].exit_ms,1000)
        self.assertEqual(filter_records(out,text='末招到切人请求 1000'),[out[0]])
        self.assertIn('切人耗时 250 毫秒',event_details(out[6],out))

    def test_never_infer_a_switch_delay_from_a_neighbour_or_an_unverified_input(self):
        from combat_review import review_timeline
        for fields in (dict(op_id=True),dict(op_id=None),dict(op_id=6),dict(sent=False),
                       dict(target_slot=1),dict(seq=123),dict(kind='configure')):
            rows=self.sample()
            rows[5]['op_id']=8
            rows[5].update(fields)
            timeline=review_timeline(rows)
            entry=timeline[6]['_entry']
            self.assertIsNone(entry.switch_ms,fields)
            if '_visit' in timeline[0]:
                self.assertIsNone(timeline[0]['_visit'].exit_ms,fields)
            self.assertEqual((entry.first,entry.first_ms),('Q',250))
        for fields in (dict(seq=95),dict(sent=False),dict(slot=1),dict(kind='skill_feedback'),
                       dict(kind='configure'),dict(key='pending'),dict(reason='手动操作，暂停打轴')):
            rows=self.sample()
            rows[7].update(fields)
            entry=review_timeline(rows)[6]['_entry']
            self.assertIsNone(entry.first_ms,fields)

    def test_switch_timing_english_search_with_a_held_skill(self):
        import i18n
        from combat_review import review_timeline,filter_records,event_details
        rows=self.sample()
        rows[5]['op_id']=8
        rows[7].update(skill='holdE',held_skill=True)
        out=review_timeline(rows)
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('en_US')
        row,=filter_records(out,text='First action Hold E',localized=True)
        text=event_details(row,out)
        self.assertIn('Switch took 250 ms',text)
        self.assertLess(text.index('Switch took 250 ms'),text.index('Switch confirmed'))
        self.assertIn('First action Hold E, 250 ms after entry',text)
        self.assertNotIn('First skill',text)

    def test_english_search_and_return_to_chinese_do_not_reuse_translations(self):
        import i18n
        from combat_review import review_timeline,filter_records,event_details
        rows = review_timeline(self.sample())
        self.addCleanup(i18n.set_language,'zh_CN')
        i18n.set_language('en_US')
        first, = filter_records(rows,text='no e/q recorded',localized=True)
        self.assertNotRegex(event_details(first,rows),'[一-龥]')
        self.assertNotRegex(event_details(rows[6],rows),'[一-龥]')
        i18n.set_language('zh_CN')
        self.assertIn('本段未见 E/Q',event_details(first,rows))


class CombatHistory(unittest.TestCase):
    def test_returning_ultimate_fraction_may_move_one_pixel_but_dot_is_required(self):
        from combat_planner import _digits, read_seconds
        labels, bank = _digits()
        for shift in (0, 1):
            img = np.zeros((18,36,3),np.uint8)
            for x, digit in zip((5,12,24+shift),(1,8,0)):
                glyph=bank[labels==digit][0].reshape(11,8)
                img[3:14,x:x+8]=((glyph-glyph.min())*255/np.ptp(glyph))[:,:,None]
            img[11:13,21:23]=245
            img[5:10,21:23]=197
            self.assertEqual(read_seconds(img),18.)
            img[11:13,21:23]=0
            self.assertIsNone(read_seconds(img))

    def test_export_keeps_skill_receipts_without_unmasking_arbitrary_keys(self):
        from combat_review import character_summary, describe_record
        from focus_review import focus_summary
        from replay import load_jsonl, to_jsonl
        with battle(lit={'Q':True}) as (s,d,j,a):
            frames(s,d,5,8)
            s['lit']['Q']=False
            frames(s,d,9,18)
            d.interrupt(1.81,defense='guard')
            j.add('other',key='sensitive_value')
            before = j.snapshot()
            archive = to_jsonl(before)
            self.assertNotIn('sensitive_value',archive)
            exported = load_jsonl(archive)
            self.assertFalse(any(x.get('key') in ('E','Q','guard','4') for x in exported))
            self.assertEqual(character_summary(before),character_summary(exported))
            self.assertEqual(focus_summary(before),focus_summary(exported))
            self.assertTrue(any('按键 4' in describe_record(x) for x in exported))
            self.assertTrue(any('按键 guard' in describe_record(x) for x in exported))
            self.assertIn('Q 图标',describe_record(next(x for x in exported if x['kind']=='skill_feedback')))
            self.assertIn('重力增伤',archive)
            self.assertIn('汀思黎',archive)

    def test_partial_visual_observations_are_not_credited_as_receipts(self):
        from combat_review import character_summary, describe_record
        from focus_review import focus_summary
        rows=[dict(kind='skill_feedback',slot=1,key=k,seq=i,time=i,elapsed_ms=200,
                   delivered=False,reason=reason) for i,(k,reason) in enumerate((
                   ('Q','已连续核对技能冷却'),('E','资源条连续下降'),('E','图标已连续两帧变暗')),1)]
        for row in rows:
            self.assertIn('输入未确认',describe_record(row))
        self.assertFalse(character_summary(rows))
        summary=focus_summary(rows)[0]['skill_feedback']
        self.assertEqual((summary['total'],summary['other']),(3,3))

    def test_review_explains_bench_cooldown_and_missed_handoff(self):
        r=make()
        arrive(r, 1, .2)
        r.state.ends[2,'E']=4.1
        r.state.ends[2,'Q']=6.1
        r.quiet_visits[3]=(2,.1)
        r.missed_switches.add(4)
        self.assertFalse(r.best_action(3,1.1))
        b=r.bench(1.1)
        self.assertIn('汀思黎',b[0])
        self.assertIn('冷却 3.0 秒',b[0])
        self.assertIn('冷却 5.0 秒',b[0])
        self.assertIn('15.0 秒后重看',b[1])
        self.assertIn('切人未响应',b[2])
        r.state.record_icons(3,1.2,False,True)
        self.assertTrue(r.best_action(3,1.2))
        self.assertIn('Q 近期亮起',r.bench(1.2)[1])
        self.assertEqual(r.visited,set())
        self.assertEqual(r.switches,0)

    def test_linked_records_never_match_by_time_or_by_a_shared_untyped_number(self):
        from combat_review import related_events,event_details
        skill=dict(kind='rotation',time=1.,slot=3,skill='Q',key='<redacted>',sent=True,op_id=7)
        receipt=dict(kind='skill_feedback',time=1.5,slot=3,skill='Q',key='<redacted>',op_id=7,
                     reason='已连续核对技能冷却',delivered=True,elapsed_ms=500,cd_seconds=18.)
        guard=dict(kind='defense',time=1.2,decision='first',warning_id=7,move='guard')
        hp=dict(kind='defense_hp',time=1.8,warning_id=7,reason='slot_unknown')
        other=dict(kind='input',time=1.3,move='guard',warning_id=8)
        rows=[skill,guard,other,receipt,hp,dict(kind='other',time=1.9,warning_id=7)]
        self.assertEqual(related_events(receipt,rows),[skill,receipt])
        self.assertEqual(related_events(hp,rows),[guard,hp])
        self.assertEqual(related_events(other,rows),[other])
        self.assertIn('18.0',event_details(skill,rows))
        self.assertNotIn('<redacted>',event_details(receipt,rows))
        for value in (None,False,True,0,-1,'7',[7],{}):
            row=dict(guard,warning_id=value)
            self.assertEqual(related_events(row,[row,dict(hp,warning_id=value)]),[row])

    def test_review_selection_includes_filtered_receipt_and_clears_stale_details(self):
        from PySide6.QtWidgets import QApplication
        from combat_review import CombatReviewDialog
        app=QApplication.instance() or QApplication([])
        rows=[dict(kind='rotation',seq=1,time=1.,slot=1,round=1,op_id=22,skill='E',
                   key='<redacted>',reason='可出招',sent=True,bench=['备用角色 · '*35]),
              dict(kind='skill_feedback',seq=2,time=1.2,slot=1,skill='E',op_id=22,round=1,
                   reason='资源条连续下降',before=100,after=83,delivered=True)]
        dlg=CombatReviewDialog(rows)
        try:
            from PySide6.QtCore import Qt
            dlg.setAttribute(Qt.WA_DontShowOnScreen)
            dlg.resize(675,480)
            dlg.show()
            dlg.search.setText('可出招')
            dlg.table.selectRow(0)
            app.processEvents()
            text=dlg.detail.toPlainText()
            self.assertEqual(dlg.table.rowCount(),1)
            self.assertIn('83%',text)
            self.assertIn('备用角色',text)
            self.assertTrue(dlg.detail.isReadOnly())
            self.assertFalse(dlg.detail.horizontalScrollBar().isVisible())
            self.assertGreaterEqual(dlg.table.height(),134)
            dlg.search.setText('no-such-event')
            self.assertFalse(dlg.detail.toPlainText())
            self.assertTrue(dlg.detail.isHidden())
        finally:
            dlg.close()
            app.processEvents()

    def test_english_review_finds_the_same_skill_and_preserves_original_labels(self):
        import i18n
        from combat_review import event_details, filter_records, review_summary, describe_summary
        self.addCleanup(i18n.set_language,i18n.get_language())
        r=make()
        arrive(r,4,.2)
        rows=[dict(kind='rotation',seq=1,time=2.,slot=4,team='free',round=1,
                   reason='重力增伤＋聚怪，输出接力',route='重力增伤＋聚怪 · 1号位接力',
                   skill='Q',key='<redacted>',op_id=8,sent=True,bench=r.bench(.8)),
              dict(kind='skill_feedback',seq=2,time=2.2,slot=4,skill='Q',op_id=8,round=1,
                   reason='图标已连续两帧变暗',elapsed_ms=200,delivered=True)]
        i18n.set_language('en_US')
        details=event_details(rows[0],rows)
        self.assertIn('Slot 1',details)
        self.assertNotRegex(details,'[一-龥]')
        self.assertNotRegex(describe_summary(review_summary(rows),i18n.t),'[一-龥]')
        self.assertEqual(len(filter_records(rows,text='gravity',localized=True)),1)
        self.assertNotRegex(i18n.translate_event('自动循环 · 自由编队 · 重力增伤，先切辅助 · 4'),'[一-龥]')
        event=dict(kind='defense_hp',warning_id=3,hp_before=100,hp_after=94,reason='measured',
                   direction='down',slot=1,seen_at=1.,observed_at=1.45)
        self.assertNotRegex(event_details(event,[event]),'[一-龥]')
        i18n.set_language('zh_CN')
        self.assertIn('重力增伤＋聚怪',event_details(rows[0],rows))
        self.assertEqual(rows[0]['key'],'<redacted>')
