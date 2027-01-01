"""QA85 R4 offline positive & negative verification tests.

All test fixtures are synthetic offline OCR rows, synthetic numpy frames, and
local read-only JSON facts (no network, no live game control, no copied
upstream assets). Existing test files are left untouched.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np

import hotel_event_guard as guard
import hotel_events as db
from hotel_route import PhoneEvent
from project_paths import ASSETS

FACTS_PATH = ROOT / 'event-facts.json'
MANUAL_IDS = frozenset({110, 119, 120, 124, 208, 209, 213})


class EventFactsCrossAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = json.loads(FACTS_PATH.read_text(encoding='utf-8'))
        cls.facts_by_id = {row['id']: row for row in cls.facts}
        cls.events_by_id = {ev.id: ev for ev in db.EVENTS}

    def test_all_33_auto_choices_match_event_facts_and_zero_risk(self):
        self.assertEqual(len(self.facts_by_id), 40)
        self.assertEqual(len(self.events_by_id), 40)
        self.assertEqual(len(db.CHOICES), 33)
        self.assertEqual(set(self.events_by_id) - set(db.CHOICES), set(MANUAL_IDS))

        for eid, chosen_opt_id in sorted(db.CHOICES.items()):
            with self.subTest(event_id=eid, option_id=chosen_opt_id):
                fact = self.facts_by_id[eid]
                ev = self.events_by_id[eid]
                fact_opts = fact['opt']

                # Menu text and order must match event-facts.json verbatim.
                self.assertEqual([o[0] for o in fact_opts], [o.id for o in ev.options])
                self.assertEqual([o[1] for o in fact_opts], list(ev.labels))

                # Selected option must exist at ev.preferred with zero cost/fail/fight.
                self.assertIsNotNone(ev.preferred)
                sel = ev.options[ev.preferred]
                self.assertEqual(sel.id, chosen_opt_id)
                fact_sel = fact_opts[ev.preferred]
                self.assertEqual(fact_sel[0], chosen_opt_id)
                self.assertEqual(fact_sel[1], sel.text)
                self.assertEqual(fact_sel[2], [])   # costs empty
                self.assertEqual(fact_sel[4], 0)    # may_fail == 0
                self.assertEqual(fact_sel[5], 0)    # direct_fight == 0
                self.assertEqual(fact['fight'], []) # no subsequent combat button

    def test_all_7_manual_events_cannot_be_auto_selected(self):
        for eid in sorted(MANUAL_IDS):
            with self.subTest(event_id=eid):
                ev = self.events_by_id[eid]
                self.assertNotIn(eid, db.CHOICES)
                self.assertIsNone(ev.preferred)
                with patch.object(db, 'fingerprint', return_value=ev.question):
                    rep = guard.classify_event_safety(ev.speaker, '离线核对问题', ev.labels)
                self.assertEqual(rep.decision, 'manual_risk')
                self.assertIsNone(rep.choice_index)

    def test_empty_effect_zero_cost_options_121_and_210_are_safe_auto(self):
        for eid, opt_id, expected_idx, expected_text in (
            (121, 1213, 2, '你找错人了'),
            (210, 21003, 2, '还是算了'),
        ):
            with self.subTest(event_id=eid):
                fact = self.facts_by_id[eid]
                ev = self.events_by_id[eid]
                self.assertEqual(ev.preferred, expected_idx)
                self.assertEqual(ev.options[expected_idx].id, opt_id)
                self.assertEqual(ev.options[expected_idx].text, expected_text)
                self.assertEqual(fact['opt'][expected_idx][2], [])
                self.assertEqual(fact['opt'][expected_idx][3], [])
                self.assertEqual(fact['opt'][expected_idx][4], 0)
                self.assertEqual(fact['opt'][expected_idx][5], 0)
                self.assertEqual(fact['fight'], [])

    def test_hidden_subsequent_fight_119_and_209_always_manual(self):
        for eid, expected_fights in (
            (119, {1193, 1194}),
            (209, {20903, 20904}),
        ):
            with self.subTest(event_id=eid):
                fact = self.facts_by_id[eid]
                ev = self.events_by_id[eid]
                self.assertEqual({row[0] for row in fact['fight']}, expected_fights)
                self.assertIsNone(ev.preferred)
                for opt in ev.options:
                    self.assertFalse(opt.eligible)
                    with patch.dict(db.CHOICES, {eid: opt.id}):
                        self.assertIsNone(ev.preferred)


class PhoneEventR4SafetyTests(unittest.TestCase):
    def setUp(self):
        self.img = np.zeros((720, 1280, 3), np.uint8)
        self.reader = Mock()
        self.reader.words.side_effect = self.words
        self.events = {e.id: e for e in db.EVENTS}
        self.title = [('随机事件', 546, 256)]
        self.floor = '3/8'
        self.line = '离线R4核对对白'
        self.speaker = '测试说话人'
        self.rows = []
        self.verify = []
        self.ev = PhoneEvent()

    def words(self, img, x, *rest):
        return {
            19: [(self.floor, 56, 103)],
            477: self.title,
            380: [(self.speaker, 447, 566)] if not self.title else [],
            330: self.title + self.rows + [(self.speaker, 447, 566), (self.line, 640, 598)],
            775: self.verify,
        }[x]

    def setup_event(self, eid: int, *, guest: bool = False):
        event = self.events[eid]
        self.speaker = event.speaker
        self.title = [] if guest else [('随机事件', 546, 256)]
        centres = (325, 371, 416) if len(event.options) == 3 else (347, 393)
        self.rows = [(t, 915, y) for t, y in zip(event.labels, centres)]
        self.verify = list(self.rows)
        if guest:
            self.img[666:672, 637:643] = (108, 174, 203)
        original = db.fingerprint
        fp = patch.object(
            db,
            'fingerprint',
            side_effect=lambda t: event.question if t == self.line else original(t),
        )
        fp.start()
        self.addCleanup(fp.stop)
        return event

    def twice(self, start: float = 1.0):
        self.assertFalse(self.ev.observe(self.img, None, self.reader, start).action)
        return self.ev.observe(self.img, None, self.reader, start + 0.34)

    # 1. Misordered options & missing rows
    def test_misordered_options_and_missing_row_rejected(self):
        event = self.setup_event(108)  # 满意 / 相当满意 / 特别满意
        # Reversed order
        self.rows = [(t, 915, y) for t, y in zip(reversed(event.labels), (325, 371, 416))]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(1.0).action)

        # Swapped first two rows (puts may_fail 相当满意 at index 0)
        swapped = (event.labels[1], event.labels[0], event.labels[2])
        self.rows = [(t, 915, y) for t, y in zip(swapped, (325, 371, 416))]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(3.0).action)

        # Missing one row (only 2 of 3)
        self.rows = [(t, 915, y) for t, y in zip(event.labels[:2], (347, 393))]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(5.0).action)

        # Classifier also rejects misordered and truncated menus
        with patch.object(db, 'fingerprint', return_value=event.question):
            self.assertEqual(
                guard.classify_event_safety(event.speaker, self.line, swapped).decision,
                'manual_unverified',
            )
            self.assertEqual(
                guard.classify_event_safety(event.speaker, self.line, event.labels[:2]).decision,
                'manual_unverified',
            )

    # 2. Extra price / cost tokens
    def test_extra_price_in_option_or_right_column_blocks_choice(self):
        event = self.setup_event(105)  # 委婉拒绝 / 优雅玫瑰 / 纯洁百合
        self.verify = list(self.rows) + [('100银币', 970, 371)]
        self.assertFalse(self.twice(1.0).action)

        # Extra numeric badge next to preferred row
        self.verify = list(self.rows) + [('-50', 970, 325)]
        self.assertFalse(self.twice(3.0).action)

        # Price appended into dialogue line
        self.verify = list(self.rows)
        self.line = '离线R4核对对白，需付费200银币'
        self.assertFalse(self.twice(5.0).action)

    # 3. may_fail options & confusable substrings / digits / single chars / punctuation
    def test_confusable_options_and_may_fail_never_misclicked(self):
        # 108 substring: must pick index 0 (满意), never 相当满意/特别满意 (may_fail)
        self.setup_event(108)
        step = self.twice(1.0)
        self.assertEqual((step.action, step.point), ('click', (1830, 650)))

        # 122 digit confusable: 217号 vs 237号; swapped order must block
        self.ev = PhoneEvent()
        e122 = self.setup_event(122)
        self.assertEqual(self.twice(1.0).point, (1830, 694))
        self.ev = PhoneEvent()
        self.rows = [('237号', 915, 347), ('217号', 915, 393)]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(1.0).action)
        self.assertEqual(e122.labels, ('217号', '237号'))

        # 202 single-char diff: 你走错了 vs 你没走错; OCR typo blocks
        self.ev = PhoneEvent()
        self.setup_event(202)
        self.assertEqual(self.twice(1.0).point, (1830, 694))
        self.ev = PhoneEvent()
        self.rows = [('你没走错', 915, 347), ('你走错了', 915, 393)]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(1.0).action)

        # 116 fullwidth comma & 205 sentence-ending period: altered punctuation fails menu match
        for eid, broken_first in ((116, '哈哈哈,我不买'), (205, '不要回头')):
            with self.subTest(eid=eid, broken=broken_first):
                self.ev = PhoneEvent()
                ev_obj = self.setup_event(eid)
                idx = ev_obj.preferred
                self.rows[idx] = (broken_first, 915, self.rows[idx][2])
                self.verify = list(self.rows)
                self.assertFalse(self.twice(1.0).action)

        # 208 1-char diff gamble (我赌女王是对的 / 我赌女王是错的) always manual
        self.ev = PhoneEvent()
        self.setup_event(208)
        res = self.twice(1.0)
        self.assertFalse(res.action)
        self.assertIn('手动', res.label)

    # 4. Subsequent combat buttons (119 / 209) and late-appearing combat button
    def test_subsequent_combat_events_and_combat_button_force_manual(self):
        for eid in (119, 209):
            with self.subTest(eid=eid):
                self.ev = PhoneEvent()
                self.setup_event(eid)
                res = self.twice(1.0)
                self.assertFalse(res.action)
                self.assertIn('额外战斗', res.label)
                self.assertIsNone(self.ev.pending)

        # Subsequent combat button '开启战斗' alone in right column must block
        self.ev = PhoneEvent()
        self.speaker = '狂热的赌徒'
        self.line = '让我们开始吧。'
        self.rows = [('开启战斗', 915, 371)]
        self.verify = list(self.rows)
        res = self.twice(1.0)
        self.assertFalse(res.action)
        self.assertIn('手动', res.label)

    # 5. Hang-up words vs EXITS (112 / 215)
    def test_hangup_menu_choices_112_and_215_and_no_reclick(self):
        for eid, expected_word, expected_point in (
            (112, '挂断电话', (1830, 694)),  # 2 options -> y=347 -> 694
            (215, '挂断', (1830, 650)),      # 3 options -> y=325 -> 650
        ):
            with self.subTest(eid=eid, word=expected_word):
                self.ev = PhoneEvent()
                self.setup_event(eid)
                step = self.twice(1.0)
                self.assertEqual((step.action, step.point), ('click', expected_point))
                self.assertIn(expected_word, step.label)
                self.assertTrue(self.ev.still_valid(self.img, self.reader))

                # Record choice: must mark chosen=True, exited=False, and refuse re-click
                self.ev.record(1.5)
                self.assertTrue(self.ev.chosen)
                self.assertFalse(self.ev.exited)
                self.assertFalse(self.twice(3.0).action)
                self.assertFalse(self.ev.still_valid(self.img, self.reader))

                # Partial hangup row on unknown prompt must never act as free exit
                self.ev = PhoneEvent()
                self.setup_event(eid)
                self.rows = [(expected_word, 915, 347)]
                self.verify = list(self.rows)
                self.assertFalse(self.twice(1.0).action)

    # 6. Shared speaker (117 / 118) & live-vs-Wiki speaker mismatch (111)
    def test_shared_speaker_117_118_and_live_speaker_111(self):
        # 117 and 118 share frame speaker '希尔伯特旅馆' but have distinct menus & questions
        e117 = self.events[117]
        e118 = self.events[118]
        self.assertEqual(e117.speaker, '希尔伯特旅馆')
        self.assertEqual(e118.speaker, '希尔伯特旅馆')
        self.assertNotEqual(e117.labels, e118.labels)
        self.assertNotEqual(e117.question, e118.question)

        # Crossed question (117 menu with 118 question hash) must be rejected
        with patch.object(db, 'fingerprint', return_value=e118.question):
            self.assertIsNone(db.identify(e117.speaker, '错配问题', e117.labels))

        # 111 live speaker is '希尔伯特旅馆'; Wiki speaker '投资顾问' must NOT match
        self.ev = PhoneEvent()
        self.speaker = '投资顾问'
        self.line = PhoneEvent.FRIEND_LINE
        self.rows = [(t, 915, y) for t, y in zip(PhoneEvent.FRIEND, (325, 371, 416))]
        self.verify = list(self.rows)
        self.assertFalse(self.twice(1.0).action)

    # 7. Unknown menu never clicks
    def test_unknown_menu_never_clicks(self):
        self.speaker = '希尔伯特旅馆'
        self.line = '一段完全未知的随机事件对白。'
        self.rows = [('未知选项甲', 915, 347), ('未知选项乙', 915, 393)]
        self.verify = list(self.rows)
        res = self.twice(1.0)
        self.assertFalse(res.action)
        self.assertIn('手动', res.label)

    # 8. Cross-floor reset
    def test_cross_floor_reset_clears_chosen_state_and_allows_new_floor_event(self):
        self.floor = '3/8'
        self.setup_event(101)  # preferred index 2 -> y=416 -> click (1830, 832)
        step = self.twice(1.0)
        self.assertEqual((step.action, step.point), ('click', (1830, 832)))
        self.ev.record(1.5)
        self.assertTrue(self.ev.chosen)
        self.assertEqual(self.ev.floor, 3)

        # Same floor: re-presenting chosen menu must NOT click again
        self.assertFalse(self.twice(3.0).action)

        # Move to next floor 4/8: still_valid on old pending is False, and observe resets state
        self.floor = '4/8'
        self.assertFalse(self.ev.still_valid(self.img, self.reader))
        step_next = self.twice(5.0)
        self.assertEqual(self.ev.floor, 4)
        self.assertEqual((step_next.action, step_next.point), ('click', (1830, 832)))

    # 9. Exact-prompt '不退房' exception on 204
    def test_event_204_no_checkout_exception_is_exact_prompt_only(self):
        e204 = self.events[204]
        with patch.object(db, 'fingerprint', return_value=e204.question):
            ok = guard.classify_event_safety(e204.speaker, '请问为什么不退房？', e204.labels)
        self.assertEqual(ok.decision, 'allow_indexed')
        self.assertEqual(ok.choice_index, 0)

        # Altered prompt (does not match e204.question) containing '退房' must be manual_risk
        bad = guard.classify_event_safety(e204.speaker, '现在立刻退房吗？', e204.labels)
        self.assertEqual(bad.decision, 'manual_risk')
        self.assertIsNone(bad.choice_index)

    # 10. Index hash mismatch falls back to original 5 verified free choices
    def test_bad_index_hash_disables_wiki_index_and_preserves_original_five(self):
        with tempfile.TemporaryDirectory() as tmp:
            tampered = Path(tmp) / 'hotel_events.json'
            raw = (ASSETS / 'hotel_events.json').read_bytes().replace(b'\r\n', b'\n')
            tampered.write_bytes(raw + b' ')
            self.assertEqual(db.load_events(tampered), ())

        # Simulate empty index after hash failure
        with (
            patch.object(db, 'EVENTS', ()),
            patch.object(db, 'BY_MENU', {}),
            patch.object(db, 'LABELS', frozenset()),
            patch.object(db, 'QUESTIONS', {}),
            patch.object(db, 'DIALOGUE', {}),
        ):
            # Newly indexed event (e.g. 101) cannot auto-select when index is empty
            e101 = self.events[101]
            self.ev = PhoneEvent()
            self.speaker = e101.speaker
            self.rows = [(t, 915, y) for t, y in zip(e101.labels, (325, 371, 416))]
            self.verify = list(self.rows)
            self.assertFalse(self.twice(1.0).action)
            self.assertEqual(
                guard.classify_event_safety(e101.speaker, '任意问题', e101.labels).decision,
                'manual_unverified',
            )

            # All 5 original verified free choices remain fully usable
            legacy_cases = (
                ('地狱厨神', PhoneEvent.MENU_LINE, PhoneEvent.MEALS, False, 0),
                (
                    '行李寄存处',
                    '一件是镶嵌着家徽浮雕的华贵行李箱，一件是用厚重牛皮包裹的破旧行李箱。请问您丢的是哪一件？',
                    PhoneEvent.LUGGAGE,
                    False,
                    0,
                ),
                ('希尔伯特旅馆', PhoneEvent.FRIEND_LINE, PhoneEvent.FRIEND, False, 0),
                ('迷路的客人', PhoneEvent.GUEST_LINE, PhoneEvent.GUEST, True, 1),
                ('主持人', PhoneEvent.QUIZ_INTRO, PhoneEvent.QUIZ, True, 1),
            )
            for sp, ln, opts, is_guest, expected_idx in legacy_cases:
                with self.subTest(legacy_speaker=sp):
                    matched = guard.match_verified_free_choice(sp, ln, opts, guest=is_guest)
                    self.assertIsNotNone(matched)
                    self.assertEqual(matched.index, expected_idx)
                    rep = guard.classify_event_safety(sp, ln, opts)
                    self.assertEqual(rep.decision, 'allow_verified_free')
                    self.assertEqual(rep.choice_index, expected_idx)

            # End-to-end PhoneEvent check on legacy meal while index is empty
            self.ev = PhoneEvent()
            self.title = [('随机事件', 546, 256)]
            self.speaker = '地狱厨神'
            self.line = PhoneEvent.MENU_LINE
            self.rows = [(t, 915, y) for t, y in zip(PhoneEvent.MEALS, (347, 393))]
            self.verify = list(self.rows)
            step = self.twice(1.0)
            self.assertEqual((step.action, step.point), ('click', (1830, 694)))


if __name__ == '__main__':
    unittest.main()
