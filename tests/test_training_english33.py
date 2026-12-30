"""Offline OCR checks for English training reward and settlement controls.

All rows and frames are synthetic.  No game, account, desktop or network input
is used.  The tests also assert that unmeasured English copy stays fail-closed
instead of clicking a generic word or guessing a stamina cost.
"""
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

import daily_vision as dv
import game_text
import training_english as te
from daily_vision import T


def frame_with_f(key='key', size=18):
    img = np.full((720, 1280, 3), 45, np.uint8)
    template = cv2.resize(T[key], (size, size), interpolation=cv2.INTER_AREA)
    x, y = round(631 - size / 2), round(375 - size / 2)
    img[y:y + size, x:x + size] = template[:, :, None]
    return img


RESULT = [('Play Again', 810, 658), ('Exit', 470, 658), ('Cost: 30', 810, 624)]


class EnglishTakePrompt(unittest.TestCase):
    def test_remapped_interaction_verifies_its_key_and_english_action(self):
        img = frame_with_f()
        reader = Mock()
        with (patch('daily_vision.interaction_label', return_value='F3'),
              patch('vision.interaction_label', return_value='F3')):
            for key, caption, want in (('F3', 'Claim Rewards', True), ('[Ｆ３]', 'Collect Rewards', True),
                                       ('F', 'Claim Rewards', False), ('F3', 'Claim', False),
                                       ('F3', 'Buy Rewards', False), ('F3', 'Claim Rewards 30', False)):
                reader.words.side_effect = [[(key,632,375)],[(caption,736,380)]]
                self.assertEqual(dv.prompt(img, 'take', reader), want, (key, caption))
            reader.words.side_effect = [[('F3',632,367)],[('Claim Rewards',736,383)]]
            self.assertFalse(dv.prompt(img, 'take', reader))

    def test_english_gate_requires_matching_dungeon_and_local_group(self):
        reader = Mock()
        title = ('Experimentum Glaciei', 607, 232)
        category = ('Potential Exploration', 616, 253)
        plan = dv.Plan(group='潜质探索', name='凝结实验')
        reader.words.return_value = [title, category]
        self.assertEqual(dv.gate(reader, None, plan), (607,232))
        for words in ([title], [category], [title,title,category],
                      [title, ('Potential Exploration',644,253)], [title, ('Daily Routine',616,253)],
                      [title,category,('Confirm',620,282)], [title,category,('Claim Rewards',620,282)]):
            reader.words.return_value = words
            self.assertIsNone(dv.gate(reader, None, plan), words)

    def test_exact_claim_or_collect_rewards_with_f_keycap_is_accepted(self):
        img = frame_with_f()
        for rows in ([('Claim Rewards', 736, 380)],
                     [('Collect Rewards', 742, 378)],
                     [('claim rewards!', 736, 380)],
                     [('CLAIMREWARDS', 736, 375)],
                     [('Claim', 700, 380), ('Rewards', 760, 380)]):
            reader = Mock()
            reader.words.return_value = list(rows)
            with patch('daily_vision.interaction_label', return_value='F'):
                self.assertTrue(dv.prompt(img, 'take', reader), rows)

    def test_generic_words_wrong_context_or_missing_keycap_are_rejected(self):
        reader = Mock()
        for text in ('Claim', 'Collect', 'Rewards', 'Claim All',
                     'Collect All', 'Claim Reward', 'Collect Reward'):
            reader.words.return_value = [(text, 736, 380)]
            with patch('daily_vision.interaction_label', return_value='F'):
                self.assertFalse(dv.prompt(frame_with_f(), 'take', reader), text)
        good = [('Claim Rewards', 736, 380)]
        for rows in ([('Claim Rewards', 736, 330)],
                     [('Claim Rewards', 840, 380)],
                     [('Claim Rewards', 736, 395)],
                     [('Claim Rewards', 736, 380), ('Purchase', 500, 500)],
                     [('Claim Rewards', 736, 380), ('Charge', 760, 380)],
                     [('Claim Rewards', 736, 380), ('确认', 760, 380)]):
            reader.words.return_value = list(rows)
            with patch('daily_vision.interaction_label', return_value='F'):
                self.assertFalse(dv.prompt(frame_with_f(), 'take', reader), rows)
        reader.words.return_value = good
        blank = np.full((720, 1280, 3), 45, np.uint8)
        with patch('daily_vision.interaction_label', return_value='F'):
            self.assertFalse(dv.prompt(blank, 'take', reader))
        with patch('daily_vision.interaction_label', return_value='G'):
            self.assertFalse(dv.prompt(frame_with_f(), 'take', reader))
        self.assertIsNone(te.take_prompt([('Claim Rewards', 736, 380)], (632, 400)))

    def test_only_confirmed_contextual_labels_are_supported(self):
        self.assertFalse(game_text.risk([('Claim Rewards', 736, 380)]))
        self.assertFalse(game_text.risk([('Collect Rewards', 736, 380)]))
        img = frame_with_f()
        reader = Mock()
        reader.words.return_value = [('Open Training', 736, 380)]
        with patch('daily_vision.interaction_label', return_value='F'):
            self.assertIsNone(dv.open_prompt(img, reader))


class EnglishResult(unittest.TestCase):
    def test_result_page_needs_exact_retry_and_exit_at_their_slots(self):
        self.assertTrue(te.result_page(RESULT))
        self.assertEqual(te.result_charge(RESULT), 30)
        self.assertEqual(te.result_receipt(RESULT), 30)
        self.assertEqual(te.result_page(
            [('Retry', 810, 658), ('Return', 470, 660), ('Vitality Cost: 60', 810, 622)]),
            True)
        self.assertEqual(
            te.result_charge([('Retry', 810, 658), ('Vitality Cost: 60', 810, 622)]), 60)
        self.assertFalse(te.result_page([('Play Again', 810, 658), ('Cost: 30', 810, 624)]))
        self.assertEqual(
            te.result_charge([('Play Again', 810, 658), ('Cost: 30', 810, 624)]), 30)
        for rows in (
                [('Play Again', 810, 658), ('Cost: 30', 810, 624)],
                [('Play Again', 810, 658), ('Exit', 810, 658), ('Cost: 30', 810, 624)],
                [('Exit', 810, 658), ('Play Again', 470, 658), ('Cost: 30', 810, 624)],
                [('Play Again', 600, 658), ('Exit', 470, 658), ('Cost: 30', 810, 624)],
                [('Play Again', 810, 658), ('Exit', 400, 658), ('Cost: 30', 810, 624)],
                [('Play Again', 810, 658), ('Exit', 470, 658),
                 ('Cost: 30', 810, 624), ('Purchase', 600, 500)],
                [('Play Again', 810, 658), ('Exit', 470, 658), ('Cost: $30', 810, 624)],
                [('Play Again', 810, 658), ('Exit', 470, 658), ('Cost: -30', 810, 624)],
                [('Play Again', 810, 658), ('Exit', 470, 658),
                 ('Cost: 30', 810, 624), ('Cost: 60', 810, 620)],
                [('Play Again', 810, 658), ('Exit', 470, 658),
                 ('Cost:', 789, 625), ('30', 825, 624)]):
            with self.subTest(rows=rows):
                self.assertFalse(te.result_page(rows))
                if rows[0][0] != 'Play Again' or len(rows) != 2:
                    self.assertIsNone(te.result_charge(rows))

    def test_cost_requires_retry_context_and_exact_amount(self):
        reader = Mock()
        img = np.zeros((720, 1280, 3), np.uint8)
        for rows, expected in (
                (RESULT, 30),
                ([('Play Again', 810, 658), ('Cost: 30', 810, 624)], 30),
                ([('Retry', 810, 658), ('Vitality Cost: 60', 810, 622)], 60),
                ([('Cost: 30', 810, 624)], None),
                ([('Play Again', 810, 658), ('Cost: 60', 460, 624)], None),
                ([('Play Again', 810, 658), ('Cost: 30', 810, 650)], None),
                ([('Play Again', 810, 658), ('Purchase 30', 810, 624)], None),
                ([('Play Again', 810, 658), ('Cost: 30', 810, 624),
                  ('Charge', 600, 500)], None)):
            reader.words.return_value = list(rows)
            self.assertEqual(dv.cost(reader, img, True), expected, rows)

    def test_receipt_combines_result_buttons_cost_and_x2_badge(self):
        reader = Mock()
        reader.words.return_value = list(RESULT)
        img = np.zeros((720, 1280, 3), np.uint8)
        self.assertEqual(dv.receipt(reader, img), (30, 1))
        with patch.object(dv, 'has', side_effect=lambda g, key, q=.77, box=None: key == 'x2'):
            self.assertEqual(dv.receipt(reader, img), (30, 2))
        reader.words.return_value = [('Play Again', 810, 658), ('Cost: 30', 810, 624)]
        self.assertIsNone(dv.receipt(reader, img))
        reader.words.return_value = list(RESULT) + [('Purchase', 600, 500)]
        self.assertIsNone(dv.receipt(reader, img))
        reader.words.side_effect = RuntimeError('unavailable')
        self.assertIsNone(dv.receipt(reader, img))

    def test_scene_accepts_verified_result_only_when_reader_is_supplied(self):
        reader = Mock()
        reader.words.return_value = list(RESULT)
        img = np.zeros((720, 1280, 3), np.uint8)
        with patch.object(dv, 'has', return_value=False):
            self.assertEqual(dv.scene(img, reader), 'result')
            self.assertEqual(dv.navigation(img, reader), 'result')
            reader.words.return_value = [('Play Again', 810, 658), ('Cost: 30', 810, 624)]
            self.assertNotEqual(dv.scene(img, reader), 'result')

    def test_bad_ocr_output_cannot_form_buttons_or_a_fee(self):
        for rows in (None, Mock(), 4, [None], [(None, 710, 645)],
                     [('Claim Rewards', None, 375)], RESULT+[('x', 730, float('nan'))]):
            for parse in (te.take_prompt, te.result_charge, te.result_receipt,
                          te.confirm_button, te.weekly_choice):
                self.assertIsNone(parse(rows))

    def test_daily_reconnect_prefers_a_full_receipt_to_generic_back(self):
        import daily
        reader = Mock()
        frame = np.zeros((720, 1280, 3), np.uint8)
        plan = dv.Plan(budget=0, rewards=False)
        with patch.object(dv, 'navigation', return_value='') as navigation, \
                patch.object(daily, 'service_screen', return_value=''), \
                patch.object(dv, 'cafe_exit_dialog', return_value=None), \
                patch.object(daily.return_navigation, 'available', return_value=True):
            reader.words.return_value = list(RESULT)
            self.assertEqual(daily.start_stage(frame, reader, plan), 'result')
            reader.words.return_value = RESULT[:2]
            self.assertEqual(daily.start_stage(frame, reader, plan), 'return_ui')
            reader.words.return_value = RESULT + [('Buy', 520, 590)]
            self.assertEqual(daily.start_stage(frame, reader, plan), 'return_ui')
            reader.words.reset_mock()
            navigation.return_value = 'world'
            self.assertEqual(daily.start_stage(frame, reader, plan), 'world')
            reader.words.assert_not_called()

    def test_legacy_scene_result_path_still_uses_cost_reader(self):
        reader = Mock()
        reader.words.return_value = [('Play Again', 810, 658), ('Cost: 30', 810, 624)]
        img = np.zeros((720, 1280, 3), np.uint8)
        with patch.object(dv, 'scene', return_value='result'):
            self.assertEqual(dv.receipt(reader, img), (30, 1))


class EnglishWeeklySettlement(unittest.TestCase):
    def test_weekly_receipt_reads_only_one_localized_confirm(self):
        reader = Mock()
        img = np.zeros((720, 1280, 3), np.uint8)
        reader.words.return_value = [('Confirm', 640, 580)]
        with patch.object(dv, 'scene', return_value=''):
            self.assertEqual(dv.weekly_receipt(reader, img), (640, 580))
        for rows in ([('Continue', 640, 580)],
                     [('Claim', 640, 580)],
                     [('Confirm Purchase', 640, 580)],
                     [('Confirm', 400, 580)],
                     [('Confirm', 640, 300)],
                     [('Confirm', 640, 580), ('Purchase', 640, 400)]):
            reader.words.return_value = list(rows)
            with patch.object(dv, 'scene', return_value=''):
                self.assertIsNone(dv.weekly_receipt(reader, img), rows)

    def test_weekly_decline_accepts_exact_left_abandon_and_right_claim(self):
        reader = Mock()
        reader.words.return_value = [('Abandon Reward', 525, 508),
                                     ('Claim Rewards', 755, 508)]
        with patch.object(dv, 'bill', return_value=dv.Bill(221, 60, 1, 1)):
            self.assertEqual(dv.weekly_decline(reader, None), (525, 509))
        for rows in ([('Claim Rewards', 755, 508), ('Abandon Reward', 525, 508)],
                     [('Abandon', 525, 508), ('Claim Rewards', 755, 508)],
                     [('Abandon Reward', 525, 508), ('Claim', 755, 508)],
                     [('Abandon Reward', 525, 508), ('Claim Rewards', 700, 508)],
                     [('Abandon Reward', 525, 408), ('Claim Rewards', 755, 408)],
                     [('Abandon Reward', 525, 508), ('Claim Rewards', 755, 508),
                      ('Purchase', 640, 480)]):
            reader.words.return_value = list(rows)
            with patch.object(dv, 'bill', return_value=dv.Bill(221, 60, 1, 1)):
                self.assertIsNone(dv.weekly_decline(reader, None), rows)

    def test_unmeasured_english_claim_tier_copy_stays_paused(self):
        reader = Mock()
        reader.words.return_value = [('Consume 30 to claim rewards', 540, 320)]
        img = np.zeros((720, 1280, 3), np.uint8)
        with patch.object(dv, 'scene', return_value='claim'), \
             patch.object(dv, 'energy', return_value=240), \
             patch.object(dv, 'has', return_value=False), \
             patch.object(dv, 'locate', return_value=None):
            self.assertIsNone(dv.bill(reader, img))


if __name__ == '__main__':
    unittest.main()
