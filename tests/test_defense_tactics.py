"""Offline defense arbitration and post-input evidence. No capture or input."""
import unittest
from unittest.mock import patch

import numpy as np

from combat import ANCHORS, Guard
from combat_health import CombatHealth, IncidentBuffer
from combat_review import describe_record, describe_summary, filter_records, review_summary
from defense_hp import estimate_hp
from focus_review import COOLDOWN_REASON, focus_summary
from replay import Journal
from tests.test_defense import hud


YELLOW = ('guard', (650, 230))
RED = ('dodge', (630, 210))
CLEAR = ('', ())
BOTH = {'guard': True, 'dodge': True}


def thin_frame(x=640,y=268):
    image = np.full((720,1280,3),35,np.uint8)
    yy,xx=np.ogrid[-30:31,-30:31]
    center=image[y-30:y+31,x-30:x+31]
    center[xx*xx+yy*yy<28**2] = (164,224,252)
    center[xx*xx+yy*yy<14**2] = (250,252,255)
    # Soft ends, a short white core. Each of the four arms extends past
    # the detector's central sample and is brighter than both neighbours.
    image[y,x-205:x+206] = image[y-205:y+206,x] = (145,184,204)
    image[y,x-97:x+98] = image[y-85:y+86,x] = (249,252,255)
    return image


class ThinGoldRays(unittest.TestCase):
    def test_soft_line_is_rechecked_without_changing_the_halo(self):
        from combat import star, _thin_gold_cross
        guard=Guard()
        pic=thin_frame()
        f,xy=star(pic)
        old=f.copy()
        self.assertFalse(guard.is_gold(f))
        verified=_thin_gold_cross(pic,xy,f)
        np.testing.assert_array_equal(f,old)
        np.testing.assert_array_equal(verified[3:],old[3:])
        self.assertTrue(guard.is_gold(verified))
        self.assertEqual(guard.cue(pic),('guard',xy))

    def test_short_or_misaligned_glints_are_not_repaired(self):
        for axis in ('left','right','up','down','offset','wide'):
            with self.subTest(axis=axis):
                pic=thin_frame()
                if axis=='left':pic[268,:490]=35
                if axis=='right':pic[268,790:]=35
                if axis=='up':pic[:118,640]=35
                if axis=='down':pic[418:,640]=35
                if axis=='offset':
                    pic[270,790:]=pic[268,790:]
                    pic[268,790:]=35
                if axis=='wide':
                    pic[261:276,790:840]=(145,184,204)
                self.assertEqual(Guard().cue(pic),('',()))

    def test_four_arms_cannot_replace_color_or_extend_outside_the_image(self):
        from combat import star, _thin_gold_cross
        pic=thin_frame()
        f,xy=star(pic)
        for i,value in ((3,.01),(5,.12),(6,.005),(1,.4),(2,.5)):
            altered=f.copy()
            altered[i]=value
            self.assertIsNone(_thin_gold_cross(pic,xy,altered))
        for edge in ((193,310),(640,50),(640,560),(1090,300)):
            self.assertIsNone(_thin_gold_cross(pic,edge,f))


class WarningPriority(unittest.TestCase):
    def setUp(self):
        self.guard = Guard()
        self.img = hud()
        self.journal = Journal()

    def feed(self, now, ray=CLEAR, *, prompt='', enabled=BOTH, delay=200):
        g = self.guard
        img = hud(prompt, prompt) if prompt else self.img
        with patch.object(g, 'cue', return_value=ray):
            move = g.observe(img, now, delay, enabled=enabled)[2]
        event = g.trace(self.journal, now, now+.012, False, 9) if g.details else None
        return move, event

    def test_new_parry_during_red_wait_keeps_the_original_dodge_deadline(self):
        g = self.guard
        _, red = self.feed(1, RED)
        self.assertEqual(red['decision'], 'ray_pending')
        self.assertTrue(g.needs_priority(self.img, None, 1.03, BOTH))
        self.assertFalse(self.feed(1.04, RED)[0])
        self.assertEqual(g.event_link()['warning_id'], red['warning_id'])
        move, yellow = self.feed(1.09, YELLOW)
        self.assertEqual(move, 'guard')
        self.assertEqual(yellow['during_warning'], red['warning_id'])
        self.assertNotEqual(red['warning_id'], yellow['warning_id'])
        self.assertAlmostEqual(g.pending[0], 1.20)
        self.assertFalse(self.feed(1.14, YELLOW)[0])
        move, event = self.feed(1.20, YELLOW)
        self.assertEqual((move, event['warning_id']), ('dodge', red['warning_id']))
        self.assertEqual((event['wait_ms'], event['capture_ms'], event['processing_ms']), (212, 9, 12))
        self.assertIsNone(g.pending)
        self.assertFalse(self.feed(1.24, RED)[0])

    def test_wait_does_not_hide_gold_when_red_cross_remains_visible(self):
        self.feed(1, RED)
        with patch('combat.red_features') as red, patch.object(self.guard, '_gold_cue', return_value=YELLOW):
            self.assertEqual(self.guard.observe(self.img, 1.12)[2], 'guard')
            red.assert_not_called()

    def test_preempted_dodge_expires_on_original_deadline_without_late_press(self):
        self.feed(1., RED)
        self.assertEqual(self.feed(1.21, YELLOW)[0], 'guard')
        move, event = self.feed(1.36)
        self.assertEqual((move, event['cancelled']), ('', 'expired'))
        self.assertIsNone(self.guard.pending)

    def test_disabled_guard_cannot_cancel_a_valid_dodge(self):
        enabled = dict(BOTH, guard=False)
        self.feed(1., RED, enabled=enabled)
        self.assertFalse(self.feed(1.05, YELLOW, enabled=enabled)[0])
        self.assertFalse(self.feed(1.10, prompt='guard', enabled=enabled)[0])
        self.assertEqual(self.feed(1.20, enabled=enabled)[0], 'dodge')
        self.assertFalse(self.feed(2., RED, enabled=dict(BOTH, dodge=False))[0])
        self.assertIsNone(self.guard.pending)

    def test_caption_claims_armed_dodge_once_with_one_id(self):
        _, red = self.feed(1., RED)
        move, event = self.feed(1.09, prompt='dodge')
        self.assertEqual((move, event['source'], event['merged_source']), ('dodge', 'prompt', 'ray'))
        self.assertEqual(red['warning_id'], event['warning_id'])
        self.assertIsNone(self.guard.pending)
        self.assertFalse(self.feed(1.21, RED)[0])

    def test_cancelled_red_known_to_be_unsent_cannot_mask_fresh_caption(self):
        _, red = self.feed(1., RED)
        move, yellow = self.feed(1.05, prompt='guard')
        self.assertEqual((move, yellow['replaces']), ('guard', red['warning_id']))
        move, new = self.feed(1.1, prompt='dodge')
        self.assertEqual(move, 'dodge')
        self.assertNotEqual(new['warning_id'], red['warning_id'])

    def test_pair_after_audio_assisted_ray_does_not_open_another_press_budget(self):
        g = self.guard
        g.repeat_prompts = True
        g.audio_hint = 'guard'
        features = np.array([.5, .75, .69, .08, .07, .05, .03, .1])
        with (patch('combat.star', return_value=(features, YELLOW[1])),
              patch('combat.predict', return_value=.58)):
            self.assertTrue(g.needs_priority(self.img, None, 1., BOTH))
            self.assertEqual(g.details, {})
            self.assertEqual(g.observe(self.img, 1.)[2], 'guard')
        link = g.event_link()
        self.assertEqual(link['source'], 'audio_ray')
        move, echo = self.feed(1.05, prompt='guard')
        self.assertEqual((move, echo['merged_source']), ('', 'prompt'))
        self.assertEqual(g.event_link(), link)
        self.assertFalse(g.repeat_until)
        self.assertFalse(self.feed(1.12, YELLOW)[0])
        self.assertIn('合并按键与文字', describe_record(echo))

    def test_late_caption_after_refusal_is_a_new_opportunity(self):
        self.assertEqual(self.feed(1., YELLOW)[0], 'guard')
        self.guard.unsent_prompt('guard')
        self.assertEqual(self.feed(1.08, prompt='guard')[0], 'guard')

    def test_two_clear_frames_rearm_same_colour_and_peek_does_not_consume_it(self):
        _, first = self.feed(1., YELLOW)
        self.assertFalse(self.feed(1.05, YELLOW)[0])
        self.feed(1.09)
        self.feed(1.13)
        with patch.object(Guard, 'cue', return_value=YELLOW):
            self.assertTrue(self.guard.needs_priority(self.img, None, 1.19, BOTH))
        move, second = self.feed(1.19, YELLOW)
        self.assertEqual(move, 'guard')
        self.assertNotEqual(first['warning_id'], second['warning_id'])
        self.assertFalse(self.feed(1.24, YELLOW)[0])

    def test_retries_and_focus_handoff_keep_caption_identity(self):
        g = self.guard
        first = hud('guard', 'guard')
        self.assertEqual(g.observe(first, 1., prompts_only=True)[2], 'guard')
        link = g.event_link()
        first[196:418,448:832] = 88
        self.assertEqual(g.observe(first, 1.16, prompts_only=True)[2], 'guard')
        self.assertEqual(g.event_link(), link)
        g.switch_focus()
        self.assertFalse(g.observe(first, 1.27, prompts_only=True)[2])
        self.assertEqual(g.event_link(), link)
        g.reset()
        self.assertEqual(g.observe(first, 1.4, prompts_only=True)[2], 'guard')
        self.assertNotEqual(g.event_link(), link)

    def test_simple_preflight_uses_only_enabled_real_key_prompts_and_valid_hud(self):
        cfg = dict(BOTH, prompts_only=True, allow_hotel=True, dodge=False)
        with patch.object(Guard, 'cue', return_value=YELLOW) as flash:
            self.assertFalse(self.guard.needs_priority(self.img, None, 1., cfg))
            self.assertFalse(self.guard.needs_priority(hud('dodge', 'dodge'), None, 1.01, cfg))
            self.assertTrue(self.guard.needs_priority(hud('guard', 'guard'), None, 1.02, cfg))
            self.assertTrue(self.guard.needs_priority(np.zeros_like(self.img), None, 1.03, cfg))
            flash.assert_not_called()
        with patch('combat.active', return_value=True) as check:
            self.guard.needs_priority(self.img, None, 1.04, cfg)
            self.assertTrue(check.call_args.kwargs['allow_hotel'])


def bar(percent):
    img = hud()
    img[662:680, 520:562] = ANCHORS['hp'][:,:,None]
    img[666:676, 562:756] = 205
    img[667:675, 562:756] = 130
    img[668:674, 562:756] = 80
    img[668:674, 562:524+round(232*percent/100)] = 226
    img[666:675, 613:668:3] = 50
    return img


class HealthEvidence(unittest.TestCase):
    def setUp(self):
        self.log = Journal()
        self.health = CombatHealth(self.log, IncidentBuffer(), self.fail)
        for name, value in (('active_slot', 2), ('read_portrait', 'actor')):
            mocked = patch('defense_hp.' + name, return_value=value)
            self.addCleanup(mocked.stop)
            setattr(self, name, mocked.start())

    def observe(self, t, percent, kind='', number=1, *, seen=None, move='guard'):
        evidence = dict(decision=kind, move=move, warning_id=number, source='ray',
                        seen_at=t if seen is None else seen, decided_at=t+.01) if kind else None
        img = bar(percent) if percent is not None else hud()
        self.health.observe(img, t, False, '', kind, evidence=evidence)
        return img

    def send(self, t=1., percent=95, number=1, *, seen=None, result='sent', sent_at=1.03, move='guard'):
        img = self.observe(t, percent, 'ray', number, seen=seen, move=move)
        row = self.log.add('input', move=move, background=False, result=result, warning_id=number)
        self.health.dispatched(row, t, 'ray', frame=img, sent_at=sent_at)

    def results(self):
        return [r for r in self.log.snapshot() if r['kind'] == 'defense_hp']

    def test_visible_bar_estimate_rejects_text_occlusion_shield_and_partial_cover(self):
        for value in (22, 70, 91, 100):
            self.assertEqual(estimate_hp(bar(value)), value)
        shield = bar(95)
        shield[668:674, 697:740] = (88, 200, 220)
        covered = bar(95)
        covered[664:677, 708:755] = 0
        split = bar(95)
        split[668:674, 685:702] = 65
        for image in (None, hud(), bar(50), shield, covered, split,
                      np.full((720, 1280, 3), 255, np.uint8)):
            self.assertIsNone(estimate_hp(image))

    def test_read_original_frame_only_after_delivery_and_wait_for_stable_lower_bar(self):
        self.send()
        self.observe(1.20, 83)
        self.assertFalse(self.results())
        self.observe(1.39, 83)
        row, = self.results()
        self.assertEqual((row['slot'], row['hp_before'], row['hp_after']), (2, 95, 83))
        self.assertEqual((row['direction'], row['injury']), ('down', 'possible'))
        self.assertEqual((row['seen_at'], row['decided_at'], row['sent_at'], row['observed_at']),
                         (1., 1.01, 1.03, 1.39))
        self.assertIn('可能受伤，来源不明', describe_record(row))
        self.assertIn('观察 +390 ms', describe_record(row))
        self.assertEqual(filter_records([row], text='预警 #1 下降'), [row])

    def test_red_uses_first_warning_baseline_even_if_bar_changes_before_dispatch(self):
        self.observe(1., 94, 'ray_pending', move='dodge')
        self.send(1.2, 82, seen=1., sent_at=1.23, move='dodge')
        self.observe(1.45, 82)
        self.observe(1.61, 82)
        row, = self.results()
        self.assertEqual((row['hp_before'], row['hp_after'], row['direction']), (94, 82, 'down'))

    def test_rise_and_small_noise_are_not_damage_or_success(self):
        self.send(percent=84)
        self.observe(1.21, 92)
        self.observe(1.4, 92)
        self.send(2., 95, number=2, sent_at=2.03)
        self.observe(2.24, 94)
        self.observe(2.41, 94)
        self.assertEqual([(r['direction'], r['injury']) for r in self.results()],
                         [('up', 'unknown'), ('steady', 'unknown')])
        self.assertIn('可比 2/2', describe_summary(review_summary(self.results())))

    def test_unreadable_role_or_bar_and_reversed_health_remain_unknown(self):
        for index, reason in enumerate(('slot_unknown', 'switched', 'bar_unknown', 'role_unknown', 'mixed')):
            with self.subTest(reason=reason):
                self.active_slot.return_value = 2
                self.read_portrait.return_value = 'actor'
                t = 1.+index
                self.send(t, 89, number=index+1, sent_at=t+.03)
                if reason == 'slot_unknown': self.active_slot.return_value = None
                if reason == 'switched': self.active_slot.return_value = 3
                if reason == 'role_unknown': self.read_portrait.return_value = None
                self.observe(t+.2, None if reason == 'bar_unknown' else 82)
                self.observe(t+.4, 95)
                row = self.results()[-1]
                self.assertEqual((row['direction'], row['injury'], row['reason']), ('unknown', 'unknown', reason))

    def test_unknown_baseline_cannot_be_replaced_by_later_actor_or_hud(self):
        self.active_slot.return_value = None
        self.observe(1., 93, 'ray_pending', move='dodge')
        self.active_slot.return_value = 2
        self.send(1.2, 83, seen=1., sent_at=1.24, move='dodge')
        self.observe(1.4, 72)
        self.assertEqual(self.results()[-1]['reason'], 'slot_unknown')
        self.observe(2., 95, 'ray_pending', number=2, move='dodge')
        self.health.pause('HUD lost', cut=False)
        self.send(2.2, 93, 2, seen=2., sent_at=2.24, move='dodge')
        self.observe(2.4, 73)
        self.assertEqual(self.results()[-1]['reason'], 'baseline_missing')

    def test_no_fake_press_or_health_observation_for_refusals(self):
        for result in ('unknown', 'not_sent'):
            self.send(result=result)
        self.read_portrait.assert_not_called()
        self.assertEqual(self.results(), [])
        self.send(sent_at=None)
        self.observe(1.2, 75)
        row, = self.results()
        self.assertIsNone(row['sent_at'])
        self.assertEqual(row['reason'], 'time_unknown')

    def test_new_warning_or_lost_capture_cuts_the_previous_comparison(self):
        self.send()
        self.send(1.25, 90, 2, sent_at=1.28)
        self.health.lost_capture(1.31)
        self.assertEqual([r['reason'] for r in self.results()], ['overlap', 'capture_lost'])
        self.assertTrue(all(r['injury'] == 'unknown' for r in self.results()))


class ReviewDetails(unittest.TestCase):
    def test_unknown_icons_route_window_and_axis_cursor(self):
        row = dict(kind='rotation', e=None, q=False, route='辅助后切输出', window_left=2.3)
        text = describe_record(row)
        for label in ('E 未知', 'Q 暗', '计划 辅助后切输出', '剩余 2.3 秒'):
            self.assertIn(label, text)
        row.update(e=True, q=None, window_left=None, axis_resume=True, axis_stage='role',
                   axis_step='holdE', axis_index=3, axis_presses=2)
        text = describe_record(row)
        self.assertIn('Q 未知', text)
        self.assertIn('角色轴步骤 3 holdE', text)
        self.assertIn('已按 2 次', text)
        self.assertNotIn('剩余', text)

    def test_late_cooldown_is_separate_from_icon_and_resource_receipts(self):
        row = dict(kind='skill_feedback', seq=1, time=1., key='E', slot=3,
                   reason=COOLDOWN_REASON, elapsed_ms=3600, cd_seconds=4.3)
        rows = [row, dict(row, seq=2, time=2., cd_seconds=-1)]
        self.assertIn('冷却 4.3 秒', describe_record(row))
        self.assertEqual(focus_summary(rows)[0]['skill_feedback'],
                         {'total': 2, 'dim': 0, 'drops': 0, 'other': 1, 'cooldown': 1})
        self.assertIn('冷却复核 1', describe_summary(review_summary(rows)))

    def test_preflight_and_refusal_explain_the_deferred_step(self):
        details = describe_record(dict(kind='rotation_recheck', reason='new_frame', key='E',
                                       axis_stage='timeline', axis_index=4, axis_step='E'))
        self.assertIn('暂缓出招', details)
        self.assertIn('时间轴步骤 4 E', details)
        self.assertIn('窗口尺寸已变化', describe_record(dict(kind='rotation_tap', sent=False,
                                                           refused_by='size_changed')))
