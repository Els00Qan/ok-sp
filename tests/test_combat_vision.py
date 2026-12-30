"""Offline combat vision checks. These synthetic HUDs need no game or user captures."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

import combat_resources as cr
import resource_marks as marks
from combo_engine import compile_combo
from resource_slots import ROLE_SLOTS, SLOT_NAMES
from role_policy import default_roles
from rotation_trial import lit_skill, read_portrait, read_team
from skill_icons import load_icons, skill_icons


def blank():
    return np.zeros((720, 1280, 3), np.uint8)


def draw_mark(frame, name, dx=0, dy=0):
    x, y, right, bottom = marks.BOUNDS[name]
    pixels = np.clip(128 + 2*marks._marks()[name][0], 0, 255).astype(np.uint8)
    frame[y+dy:bottom+dy, x+dx:right+dx] = pixels[..., None]


class SkillVisionTests(TestCase):
    def test_resampled_thin_strokes_require_a_bright_high_contrast_core(self):
        frame = blank()
        glyph = skill_icons()['15012']
        soft = cv2.GaussianBlur(glyph, (3,3), .7)
        self.assertLess((soft[glyph>180]>180).mean(), .52)
        crop = frame[570:608,1183:1221]
        crop[:] = soft[...,None]
        self.assertTrue(lit_skill(frame,'1501','E'))
        crop[:] = soft[...,None]//2
        self.assertFalse(lit_skill(frame,'1501','E',use_ring=True))
        # Same fraction of lit strokes over brighter scenery, weaker contrast.
        crop[:] = 90 + soft[...,None]//2
        self.assertLess((crop[...,0][glyph>180]>180).mean(), .52)
        self.assertGreater((crop[...,0][glyph>225]>180).mean(), .58)
        self.assertFalse(lit_skill(frame,'1501','E',use_ring=True))

    def test_retry_shifted_portrait_without_lowering_the_match_threshold(self):
        frame = blank()
        for slot in (0, None, 5):
            self.assertIsNone(read_portrait(frame, slot))
        with patch('rotation_trial.portrait_hint',
                   side_effect=[None, None, None, ('1509', 'skin')]) as lookup:
            self.assertEqual(read_portrait(frame, 2), '1509')
            self.assertEqual(lookup.call_count, 4)
            self.assertTrue(all(c.kwargs.get('runtime') for c in lookup.call_args_list))
        with patch('rotation_trial.portrait_hint',return_value=None):
            self.assertIsNone(read_team(frame))

    def test_all_catalogue_buttons_work_in_both_modes(self):
        icons = skill_icons()
        roles = default_roles()
        self.assertEqual(len(roles), 21)
        self.assertEqual(set(icons), {rid+k for rid in roles for k in '23'})
        for suffix in '23':
            self.assertIs(icons['1002'+suffix], icons['1001'+suffix])
        for rid, role in roles.items():
            self.assertEqual(role['skills'], 'EQ')
            for key, suffix, x, y in [('E','2',1202,589), ('Q','3',1130,651)]:
                with self.subTest(role=rid, key=key):
                    glyph = icons[rid+suffix]
                    self.assertFalse(glyph.flags.writeable)
                    frame = blank()
                    crop = frame[y-20:y+18, x-17:x+21]
                    crop[:] = glyph[..., None]
                    self.assertTrue(lit_skill(frame, rid, key))
                    # Cross a frame where the new portrait and old button differ.
                    for other in roles:
                        self.assertEqual(lit_skill(frame, other, key, use_ring=True),
                                         icons[other+suffix] is glyph, other)
                    for background, contrast in [(0, 110), (235, 20), (255, 0)]:
                        crop[:] = background + glyph.astype(float)[..., None]*(contrast/255)
                        self.assertFalse(lit_skill(frame, rid, key, use_ring=True))

    def test_invalid_or_incomplete_atlas_cannot_authorize_button(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            skills = [{'id':'10012', 'mask':'bad'}, {'id':'10013', 'mask':'absent'},
                      {'id':'10022', 'mask':'good'}]
            (root/'silver_skills.json').write_text(
                json.dumps({'roles':{'1001': {'skills':skills}}}), encoding='utf8')
            good = np.tile(np.arange(64, dtype=np.uint8)*4, (64,1))
            for bad in (good[1:], good.astype(float), np.full_like(good, 235)):
                np.savez(root/'silver_skill_icons.npz', bad=bad, good=good)
                self.assertEqual(load_icons(root), {})
        with patch('rotation_trial._icons', return_value={}):
            self.assertFalse(lit_skill(blank(), '1001', 'E', use_ring=True))
        for frame in (None, blank()[:-1], blank()[:, :, 0], blank().astype(float)):
            self.assertFalse(lit_skill(frame, '1501', 'Q', use_ring=True))


class MeterVisionTests(TestCase):
    def test_supported_names_and_role_scoping(self):
        self.assertEqual(set(SLOT_NAMES), set(cr.SLOT_NAMES))
        self.assertEqual(len(ROLE_SLOTS), 8)
        for rid in default_roles():
            names = cr.slot_names(rid)
            for name in SLOT_NAMES:
                for cond in (f'slot(30, {name})', f'spend(2, 10, {name})'):
                    _, error = compile_combo(f'if_(Q, if_({cond}, switch(2)))', rid=rid)
                    self.assertEqual(error is None, name in names, (rid, cond, error))
        for rid, script in [('1001', 'E, if_(spend(2, 10, ammo), switch(2)), attack(2)'),
                            ('1509', 'if_(slot(1, lance), if_(slot(1, heavy), switch(1))), attack(2)')]:
            self.assertIsNone(compile_combo(script, rid=rid)[1])

    def test_marks_follow_one_pixel_shift_and_reject_other_hud(self):
        self.assertEqual(set(marks.BOUNDS), set(marks._marks()))
        for rid in set(ROLE_SLOTS)-{'1002'}:
            frame = np.full_like(blank(), 128)
            draw_mark(frame, rid, dx=1, dy=-1)
            self.assertTrue(marks.track_visible(frame, rid), rid)
            for other in ROLE_SLOTS:
                self.assertEqual(marks.track_visible(frame, other),
                                 other == rid or (rid,other)==('1001','1002'), (rid,other))

    def test_unknown_is_not_empty_on_flash_missing_or_mismatched_hud(self):
        for frame in (None, blank()[::2], blank().astype(float), blank()[:,:,1],
                      blank(), np.full_like(blank(), 255)):
            for rid, names in ROLE_SLOTS.items():
                for name in names:
                    self.assertIsNone(cr.slot_meter(frame, rid, name))
        frame = blank()
        frame[659,559:736] = (140,145,148)
        frame[654:658,554:738] = (160,145,130)
        self.assertIsNone(cr.gauge(frame, '1502'))  # grey shield switch flash
        frame[654:658,554:738] = (205,176,130)
        self.assertEqual(cr.gauge(frame,'1502'), (100, False))
        # Color alone is insufficient without the shield emblem.
        self.assertIsNone(cr.slot_meter(frame, '1502'))
        self.assertIsNone(cr.slot_meter(frame, '1502', 'ammo'))
        self.assertIsNone(cr.slot_meter(frame, '1011'))
        with patch('resource_marks._marks', return_value={}):
            self.assertIsNone(cr.slot_meter(frame, '1502'))

    def test_haiji_portrait_and_shared_meters_reach_the_axis(self):
        from combo_axis import ComboAxis
        from rotation_trial import CENTERS, DETECTIVE
        from silver_match import ROLES, _heads

        frame = blank()
        roster = ('1002', *DETECTIVE[1:])
        for (x, y), rid in zip(CENTERS, roster):
            head = _heads()[next(iter(ROLES[rid]['skins']))]
            frame[y-15:y+15, x-15:x+15] = cv2.resize(head, (30, 30), interpolation=cv2.INTER_NEAREST)
        self.assertEqual(read_team(frame), roster)
        script = 'if_(slot(50, charge), E, if_(spend(2, 10, ammo), switch(2))), attack(2)'
        axis = ComboAxis(roster, {'1002': script})
        draw_mark(frame, '1001')
        frame[652:654,541:738] = frame[659,541:738] = (94,35,31)
        frame[654:658,533:640] = (245,230,235)
        # The named charge condition authorizes E. Only an observed ammo drop
        # may trigger the following switch.
        actions = []
        for i in range(9):
            if i == 6:
                last = frame[639:650,593:605]
                last[:] = np.minimum(last, 125)
            axis.sample_resource(frame, 1, i*.1)
            key = axis.observe(i*.1, 1, True, False)
            if key and key != 'idle':
                actions.append((key, axis.slot_reading()))
                axis.sent(i*.1, key)
            if key == '2':
                break
        self.assertEqual(actions, [('E', 100), ('2', 83)])
        for i, expected in enumerate((83, 50, 0)):
            off = frame[639:650,605-36*i:605]
            off[:] = np.minimum(off, 125)
            axis.sample_resource(frame, 1, 1+i*.1)
            self.assertEqual(axis.slot_rid, '1002')
            self.assertEqual(axis.slot_reading(), expected)
            self.assertEqual(axis.slots, {'ammo': expected, 'charge': 50})
        frame[659,541:738] = 0
        axis.sample_resource(frame, 1, 1.4)
        self.assertEqual(axis.slots, {'ammo': None, 'charge': None})

    def test_detector_checks_each_bar_of_both_detectives(self):
        frame = blank()
        frame[652:654,541:738] = frame[659,541:738] = (94,35,31)
        frame[654:658,533:640] = (245,230,235)
        for rid in ('1001','1002'):
            self.assertEqual(cr.charge(frame, rid), 50)
            self.assertEqual(cr.bullets(frame, rid), 0)
        for i,count in enumerate((17,33,50,67,83,100)):
            frame[640:649,536+12*i:540+12*i] = 230
            self.assertEqual(cr.bullets(frame, '1001'), count)
        frame[639:650,545:557] = 0
        self.assertIsNone(cr.bullets(frame, '1001'))
        self.assertEqual(cr.charge(frame, '1001'), 50)
        frame[659,541:738] = 0
        self.assertIsNone(cr.charge(frame, '1001'))
        self.assertIsNone(cr.bullets(frame, '1001'))

    def test_heavy_round_is_independent_of_cartridge_count(self):
        frame = blank()
        frame[639:654,520:662] = (135,70,40)
        self.assertEqual(cr.lance(frame, '1509'), 0)
        self.assertIsNone(marks.heavy_round(frame, '1509'))
        draw_mark(frame, '1509_loaded')
        self.assertEqual(marks.heavy_round(frame, '1509'), 100)
        self.assertEqual(cr.lance(frame, '1509'), 0)
        frame[646:653,577:608] = 245  # middle only, not a prefix
        self.assertEqual(cr.lance(frame, '1509'), 33)
        draw_mark(frame, '1509_empty')
        self.assertEqual(marks.heavy_round(frame, '1509'), 0)
        self.assertEqual(cr.lance(frame, '1509'), 33)

    def test_experience_ignores_sparks_and_reads_both_instinct_lights(self):
        frame = blank()
        gold = (36,196,246)
        frame[644:649,696:742] = gold
        frame[651:656,540:573] = gold
        frame[651:656,649:655] = gold
        self.assertEqual(cr.experience(frame,'1006'), 20)
        self.assertEqual(cr.instinct(frame,'1006'), 0)
        frame[650:655,714:719] = gold
        self.assertEqual(cr.instinct(frame,'1006'), 50)
        frame[650:655,727:732] = gold
        self.assertEqual(cr.instinct(frame,'1006'), 100)
        frame[651:656,635:655] = gold
        self.assertIsNone(cr.experience(frame,'1006'))
        frame[650:655,714:719] = 0
        self.assertIsNone(cr.instinct(frame,'1006'))

    def test_rpm_ignores_two_fixed_diamonds_and_reads_both_colors(self):
        frame = blank()
        for x in (631,691):
            frame[648:663,x-2:x+3] = 212
        self.assertEqual(cr.rpm(frame,'1011'), 0)
        frame[654:658,577:620] = 183
        self.assertEqual(cr.rpm(frame,'1011'), 25)
        frame[654:658,577:750] = (105,96,212)
        self.assertEqual(cr.rpm(frame,'1011'), 100)
        frame[648:663,689:694] = 0
        self.assertIsNone(cr.rpm(frame,'1011'))

    def test_candy_has_independent_horizontal_and_vertical_fill(self):
        frame = blank()
        orange = (65,110,190)
        frame[652,532:746] = frame[659,532:746] = orange
        frame[645:653,768:789] = orange
        self.assertEqual(cr.fluff(frame,'1505'), 0)
        self.assertEqual(cr.sugar(frame,'1505'), 0)
        frame[654:658,528:583] = orange
        frame[665:677,773:784] = orange
        self.assertEqual(cr.fluff(frame,'1505'), 25)
        self.assertEqual(cr.sugar(frame,'1505'), 52)
        frame[654:658,583:610] = orange
        self.assertIsNone(cr.fluff(frame,'1505'))
        frame[654:658,528:749] = 0
        frame[654:658,622:654] = 220
        self.assertIsNone(cr.fluff(frame,'1505'))  # flash over a dark bar
        self.assertEqual(cr.sugar(frame,'1505'), 52)
        frame[645:653,768:789] = 0
        self.assertIsNone(cr.sugar(frame,'1505'))
