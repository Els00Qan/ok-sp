"""Pinned facts, conservative decisions and actual PhoneEvent timing without game input."""
from collections import Counter
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

import hotel_event_guard as guard
import hotel_events as db
from hotel_route import PhoneEvent
from project_paths import ASSETS


class WikiIndex(unittest.TestCase):
    def test_unique_menus_and_complete_themes(self):
        self.assertEqual(len(db.EVENTS), 40)
        self.assertEqual(len(db.QUESTIONS), 40)
        self.assertEqual(len(db.BY_MENU), 40)
        self.assertEqual(Counter(e.themes for e in db.EVENTS),
                         {(101,102,103):25, (101,):5, (102,):5, (103,):5})
        options = [o for e in db.EVENTS for o in e.options]
        self.assertEqual(len(options), 96)
        self.assertEqual(len({o.id for o in options}), 96)
        self.assertEqual(sum(bool(o.costs) for o in options), 21)
        self.assertEqual(sum(o.can_fail for o in options), 11)
        self.assertEqual({bid for o in options for bid,_ in o.battles},
                         {1193,1194,20903,20904})
        self.assertEqual({e.id for e in db.EVENTS if e.preferred is None},
                         {110,119,120,124,208,209,213})
        self.assertEqual({e.id for e in db.EVENTS if e.preferred is not None},set(db.CHOICES))
        for e in db.EVENTS:
            if e.preferred is not None:
                self.assertTrue(e.options[e.preferred].eligible)
                self.assertEqual(e.options[e.preferred].id, db.CHOICES[e.id])

    def test_explicit_choice_cannot_override_cost_failure_or_chain(self):
        for event in db.EVENTS:
            for o in event.options:
                if o.eligible:
                    continue
                with self.subTest(option=o.id), patch.dict(db.CHOICES, {event.id:o.id}):
                    self.assertIsNone(event.preferred)
        with patch.dict(db.CHOICES, {}, clear=True):
            self.assertTrue(all(e.preferred is None for e in db.EVENTS))

    def test_partial_or_updated_index_cannot_reuse_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / 'probe.json'
            self.assertEqual(db.load_events(file), ())
            raw = (ASSETS / 'hotel_events.json').read_bytes().replace(b'\r\n', b'\n')
            file.write_bytes(raw.replace(b'\n', b'\r\n'))
            self.assertEqual(db.load_events(file), db.EVENTS)
            for bad in (raw[:-23], raw + b'*', raw.replace(b'1013', b'1012')):
                file.write_bytes(bad)
                self.assertEqual(db.load_events(file), ())
        self.assertEqual(guard.match_verified_free_choice(
            '地狱厨神',guard.MENU_LINE,guard.MEALS,guest=False).index,0)

    def test_punctuation_does_not_normalize_away_amounts(self):
        self.assertEqual(db.fingerprint('选择——商品'), db.fingerprint('选择商品'))
        self.assertNotEqual(db.fingerprint('选择——20'), db.fingerprint('选择20'))
        line = '你的答复'
        self.assertEqual(db.fingerprint(line), db.fingerprint('你 的答复？！'))
        for suffix in ('+1','-1','￥','%','勿','0','免费','!3'):
            self.assertNotEqual(db.fingerprint(line), db.fingerprint(line+suffix))
        for term in ('-4','＋5','¥36','35点','10%','精力','扣除'):
            self.assertTrue(guard.has_risk_text(term),term)
        self.assertFalse(guard.has_risk_text('第217和237号房'))


class MenuVerification(unittest.TestCase):
    def setUp(self):
        self.img=np.zeros((720,1280,3),np.uint8)
        self.reader=Mock()
        self.reader.words.side_effect=self.words
        self.events={e.id:e for e in db.EVENTS}
        self.title=[('随机事件',546,256)]
        self.floor='3/8'
        self.line='这是离线菜单核对'
        self.speaker='测试说话人'
        self.rows=[]
        self.verify=[]
        self.ev=PhoneEvent()

    def words(self,img,x,*rest):
        return {19:[(self.floor,56,103)],477:self.title,
                330:self.title+self.rows+[(self.speaker,447,566),(self.line,640,598)],
                775:self.verify}[x]

    def setup_menu(self,eid=112):
        event=self.events[eid]
        self.speaker=event.speaker
        centres=(325,371,416) if len(event.options)==3 else (347,393)
        self.rows=[(t,915,y)for t,y in zip(event.labels,centres)]
        self.verify=list(self.rows)
        original=db.fingerprint
        # The repository stores fingerprints only. Inject the hash of this
        # known question; the external snapshot replay tests the real text.
        fp=patch.object(db,'fingerprint',side_effect=lambda t:event.question if
                        t=='这是离线菜单核对' else original(t))
        fp.start()
        self.addCleanup(fp.stop)
        return event

    def twice(self,start=1.):
        self.assertFalse(self.ev.observe(self.img,None,self.reader,start).action)
        return self.ev.observe(self.img,None,self.reader,start+.34)

    def draw_continue(self):
        for y,row in enumerate(('..#..#..','.##..##.','###..###','.#....#.','..#..##.',
                                '..####..','...##...','...##...')):
            for x,pixel in enumerate(row):
                if pixel=='#':self.img[666+y,636+x]=[86,172,215]

    def test_question_before_controls_advances_only_at_the_neutral_point(self):
        self.setup_menu(112)
        menu=self.rows
        self.rows=self.verify=[]
        self.assertFalse(self.twice().action)
        self.draw_continue()
        step=self.twice(3.)
        self.assertEqual((step.action,step.point),('click',(1282,1338)))
        self.assertFalse(self.ev.choice_rows)
        self.assertTrue(self.ev.still_valid(self.img,self.reader))
        self.verify=[('支付',903,347)]
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.verify=[]
        self.img[666:674,636:644]=[86,172,215]
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.img[:]=0
        self.draw_continue()
        self.rows=self.verify=menu
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.ev.record(3.6)
        self.assertFalse(self.ev.chosen)
        step=self.twice(6.)
        self.assertEqual(step.point,(1830,694))

    def test_question_strict_on_risk_or_partial_control(self):
        self.setup_menu(119)
        self.rows=self.verify=[]
        self.draw_continue()
        self.assertFalse(self.twice().action)
        self.assertFalse(self.ev.pending)

    def test_verified_guest_dismiss_marker_is_not_a_price(self):
        self.setup_menu(210)
        self.title=[]
        self.img[670:674,637:646]=[86,172,215]
        self.rows[1]=('別的女王更伟大',915,371)
        indicator=[('-',642,672)]
        self.reader.words.side_effect=lambda img,x,*a: {
            19:[(self.floor,56,103)],477:[],380:[(self.speaker,447,566)],
            330:self.rows+[(self.speaker,447,566),(self.line,640,598)]+indicator,
            775:self.verify}[x]
        self.assertEqual(self.twice().point,(1830,832))
        self.assertTrue(self.ev.still_valid(self.img,self.reader))
        for noise in [('−10',642,672),('-',618,672),('-',920,371),('30',890,432)]:
            indicator[:]=[noise]
            self.assertFalse(self.ev.still_valid(self.img,self.reader))
        indicator[:]=[('-',642,672)]
        self.img[:]=0
        self.assertFalse(self.ev.still_valid(self.img,self.reader))

    def test_split_leading_character_must_still_match_meal_question(self):
        self.speaker='地狱厨神'
        self.rows=[(t,915,y) for t,y in zip(PhoneEvent.MEALS,(347,393))]
        self.verify=list(self.rows)
        self.rows.extend([('第',374,595)])
        self.line=PhoneEvent.MENU_LINE[1:]
        self.assertEqual(self.twice().point,(1830,694))
        self.rows[-1]=('付',374,595)
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.rows[-1]=('第',336,595)
        self.assertFalse(self.ev.still_valid(self.img,self.reader))

    def test_investment_full_prompt_with_ocr_period_missing_only(self):
        self.speaker='希尔伯特旅馆'
        self.rows=[(t,915,y) for t,y in zip(PhoneEvent.FRIEND,(325,371,416))]
        self.verify=list(self.rows)
        self.line=PhoneEvent.FRIEND_LINE[:-1]
        self.assertEqual(self.twice().point,(1830,650))
        self.line=PhoneEvent.FRIEND_LINE
        self.assertTrue(self.ev.still_valid(self.img,self.reader))
        self.line=self.line[:-2]
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.line+='20'
        self.assertFalse(self.ev.still_valid(self.img,self.reader))

    def test_hangup_inside_menu_is_a_choice_and_cannot_repeat(self):
        event=self.setup_menu()
        result=self.twice()
        self.assertEqual(result.point,(1830,694))
        self.assertIn(event.name,result.label)
        self.assertIn('挂断电话',result.label)
        self.assertTrue(self.ev.still_valid(self.img,self.reader))
        self.verify.append(('10',955,449))
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.verify.pop()
        self.floor='3/12'
        self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.floor='3/8'
        self.ev.record(1.5)
        self.assertTrue(self.ev.chosen)
        self.assertFalse(self.ev.exited)
        self.assertFalse(self.twice(3.).action)

    def test_partial_hangup_can_never_become_a_free_exit(self):
        self.setup_menu()
        self.rows=self.verify=self.rows[:1]
        self.assertFalse(self.twice().action)
        self.rows=self.verify=[('挂断电话',1012,393)]
        self.assertFalse(self.twice(3.).action)
        self.rows=self.verify=[]
        self.assertFalse(self.twice(5.).action)

    def test_changed_or_overlapping_options_and_stale_text(self):
        e=self.setup_menu(101)
        self.assertEqual(e.preferred,2)
        self.verify.reverse()
        self.assertFalse(self.twice().action)
        self.verify=list(self.rows)
        self.rows[1]=(self.rows[1][0],915,328)
        self.assertFalse(self.twice(3.).action)
        self.rows=list(self.verify)
        self.speaker='商店'
        self.assertFalse(self.twice(5.).action)
        self.speaker=e.speaker
        self.line+='￥2'
        self.assertFalse(self.twice(7.).action)
        self.line='这是离线菜单核对'
        self.assertEqual(self.twice(9.).point,(1830,832))
        self.rows.reverse()
        self.assertFalse(self.ev.still_valid(self.img,self.reader))

    def test_battle_after_dialogue_requires_handoff(self):
        self.setup_menu(119)
        status=self.twice()
        self.assertFalse(status.action)
        self.assertIn('额外战斗',status.label)
        self.assertIsNone(self.ev.pending)

    def test_narrative_exception_requires_chosen_branch_and_no_controls(self):
        e=self.events[106]
        key,self.speaker,sig,after=e.dialogue[0]
        self.assertEqual(after,1061)
        self.line='故事里提到了挂断电话'
        with patch.object(db,'fingerprint',return_value=sig):
            self.assertFalse(self.twice().action)
            self.ev.chosen=True
            self.ev.chosen_group=self.events[101].labels
            self.assertFalse(self.twice(3.).action)
            self.ev.chosen_group=e.labels
            self.assertEqual(self.twice(5.).point,(1282,1338))
            self.assertTrue(self.ev.still_valid(self.img,self.reader))
            self.verify=[('确认',924,393)]
            self.assertFalse(self.ev.still_valid(self.img,self.reader))
        self.verify=[]
        self.assertFalse(self.twice(7.).action)

    def test_narrative_ellipsis_requires_immediate_context_same_room(self):
        self.ev.enter(3)
        e=self.events[103]
        key,sp,sig,after=e.dialogue[0]
        self.line='……'
        self.assertFalse(self.twice().action)
        with patch.object(db,'fingerprint',side_effect=lambda x:sig if x=='上句' else 'unknown'):
            self.ev.last_dialogue=(sp,'上句','')
            self.assertEqual(self.twice(3.).point,(1282,1338))
            self.assertTrue(self.ev.still_valid(self.img,self.reader))
            self.floor='4/8'
            self.assertFalse(self.ev.still_valid(self.img,self.reader))
            self.assertFalse(self.twice(5.).action)
