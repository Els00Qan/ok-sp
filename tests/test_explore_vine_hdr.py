import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import explore_assist as ea
import hdr_compat as hc
import vine_campaign as vc


class ExploreAssistTests(unittest.TestCase):
    def test_auto_grapple_interact_and_fast_travel(self):
        from tests.test_explore_actions import map_frame, prompt
        assist = ea.ExploreAssist(grapple_key='t', interact_key='f',
                                  grapple_cd=1.0, interact_cd=0.5, travel_cd=1.5)

        # 1. Auto grapple triggers cleanly outside combat and respects cooldown
        act = assist.evaluate([('使用钩索', 640, 420)], auto_grapple=True, now=10.0)
        self.assertIsNotNone(act)
        self.assertEqual((act.kind, act.key), ('grapple', 't'))
        self.assertIsNone(assist.evaluate([('使用钩索', 640, 420)], auto_grapple=True, now=10.4))
        self.assertIsNone(assist.evaluate([('使用钩索', 640, 420)], in_combat=True, auto_grapple=True, now=12.0))

        # 2. Auto F interact allows chests/pickups/waypoints, blocks shops/talks/redlines
        pick = assist.evaluate([('开启宝箱', 720, 375)], frame=prompt(), auto_interact=True, now=10.0)
        self.assertIsNotNone(pick)
        self.assertEqual((pick.kind, pick.key), ('interact', 'f'))
        self.assertIsNone(assist.evaluate([('前往商店购买', 720, 375)], frame=prompt(), auto_interact=True, now=12.0))
        self.assertIsNone(assist.evaluate([('与路人交谈', 720, 375)], frame=prompt(), auto_interact=True, now=12.0))

        # 3. Map fast travel clicks right-side 快速移动 when map is open
        tp = assist.evaluate(
            [('大地图', 120, 60), ('快速移动', 1100, 640)],
            frame=map_frame(1100, 640), fast_travel=True, now=20.0,
        )
        self.assertIsNotNone(tp)
        self.assertEqual(tp.kind, 'fast_travel')
        self.assertEqual(tp.point, (1100, 640))


class VineCampaignTests(unittest.TestCase):
    def test_double_speed_toggle_and_pause_scaling(self):
        clicks = []
        ok, clicked = vc.ensure_double_speed([('1倍速', 1160, 60)], lambda x, y: clicks.append((x, y)))
        self.assertFalse(ok)  # click is not proof of state
        self.assertTrue(clicked)
        self.assertEqual(clicks, [(1160, 60)])

        ok2, clicked2 = vc.ensure_double_speed([('2x', 1160, 60)], lambda x, y: clicks.append((x, y)))
        self.assertTrue(ok2)
        self.assertFalse(clicked2)
        self.assertEqual(len(clicks), 1)

        self.assertAlmostEqual(vc.scaled_pause(1.0, speed_2x=False), 1.0)
        self.assertAlmostEqual(vc.scaled_pause(1.0, speed_2x=True), 0.55)
        self.assertGreaterEqual(vc.scaled_pause(0.05, speed_2x=True), 0.08)

    def test_difficulty_roman_parsing_and_six_role_campaign(self):
        for idx, roman in enumerate(('I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII'), start=1):
            self.assertEqual(vc.parse_difficulty(f'难度 {roman}'), idx)
            self.assertEqual(vc.difficulty_label(idx), roman)

        planner = vc.VineCampaignPlanner()
        progress = {1: 8, 2: 5}
        # Role 1 finished VIII -> picks Role 2 highest unlocked VI (6)
        t1 = planner.next_target(progress)
        self.assertEqual((t1.role, t1.difficulty, t1.roman), (2, 6, 'VI'))

        # Finish Role 2 through VIII -> rolls over to Role 3 Tier I, eventually Role 6 Tier VIII
        for tier in (6, 7, 8):
            progress = planner.record_clear(progress, 2, tier)
        t2 = planner.next_target(progress)
        self.assertEqual((t2.role, t2.difficulty, t2.roman), (3, 1, 'I'))

        full_done = {r: 8 for r in range(1, 7)}
        self.assertIsNone(planner.next_target(full_done))


class HdrCompatTests(unittest.TestCase):
    def test_hdr_tone_analysis_and_normalization(self):
        # Simulated overexposed HDR / bright ground frame
        washed = np.full((720, 1280, 3), 232, dtype=np.uint8)
        washed[200:260, 400:880] = 248
        tone = hc.analyze_frame_tone(washed)
        self.assertTrue(tone.needs_hdr_fix)

        fixed_gray = hc.normalize_hdr_gray(washed)
        self.assertEqual(fixed_gray.shape, (720, 1280))
        self.assertGreater(float(fixed_gray.std()), float(washed.std()))

        fixed_bgr = hc.normalize_hdr_bgr(washed)
        self.assertEqual(fixed_bgr.shape, (720, 1280, 3))

    def test_bright_ground_combat_detection_and_hotel_confirm_hdr(self):
        bright = np.full((720, 1280), 225, dtype=np.uint8)
        # Simulated hud_scores callback that succeeds once CLAHE recovers local contrast
        calls = []
        def fake_scores(g):
            calls.append(float(g.mean()))
            return (0.62, 0.58, 0.56, 0.55, 0.72, 0.64)

        self.assertTrue(hc.bright_ground_hud_active(bright, fake_scores))
        self.assertEqual(len(calls), 1)

        # Normal dark exploration frame should NOT trigger bright-ground fallback
        dark = np.random.RandomState(7).randint(0, 120, (720, 1280), dtype=np.uint8)
        self.assertFalse(hc.bright_ground_hud_active(dark, fake_scores))

        # Hotel confirm button HDR fallback
        class FakeReader:
            def __init__(self):
                self.n = 0
            def words(self, img, x1, y1, x2, y2, thr=0.74, scale=2.0):
                self.n += 1
                # Miss on raw washed-out frame, hit on HDR-normalized second pass
                if self.n == 1:
                    return []
                return [('确认选择', 640, 635)]

        btn = hc.hotel_confirm_button_hdr(np.full((720, 1280, 3), 235, dtype=np.uint8), FakeReader())
        self.assertEqual(btn, (640, 635))


class MainFlowWiringTests(unittest.TestCase):
    def test_explore_assist_wired_into_worker_and_actions(self):
        import actions
        import worker
        from tests.test_explore_actions import map_frame, prompt

        self.assertEqual(actions.VIRTUAL['grapple'], ord('T'))
        self.assertEqual(actions.SCANS['grapple'], 20)
        self.assertFalse(actions.DEFAULTS['auto_grapple'])
        self.assertFalse(actions.DEFAULTS['auto_interact'])
        self.assertFalse(actions.DEFAULTS['fast_travel'])

        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        class FakeVision:
            def __init__(self, rows):
                self._rows = rows
            def words(self, img, x1, y1, x2, y2, thr=0.75, scale=1.0):
                return list(self._rows)

        assist = ea.ExploreAssist()
        # All toggles off -> None
        self.assertIsNone(worker.explore_assist_seen(assist, FakeVision([('钩索', 640, 360)]), frame, dict(actions.DEFAULTS), now=1.0))
        # Grapple enabled -> 'grapple' with 2560x1440 scaled coordinates
        seen = worker.explore_assist_seen(assist, FakeVision([('钩索', 640, 360)]), frame, dict(actions.DEFAULTS, auto_grapple=True), now=2.0)
        self.assertIsNotNone(seen)
        self.assertEqual(seen.action, 'grapple')
        self.assertEqual(seen.point, ())
        # Combat blocks assist
        self.assertIsNone(worker.explore_assist_seen(assist, FakeVision([('采集', 780, 420)]), frame, dict(actions.DEFAULTS, auto_interact=True), in_combat=True, now=5.0))
        # Safe interact -> 'F'
        self.assertIsNone(worker.explore_assist_seen(assist, FakeVision([('采集', 780, 420)]), frame, dict(actions.DEFAULTS, auto_interact=True), now=6.0))
        seen_f = worker.explore_assist_seen(assist, FakeVision([('采集', 780, 376)]), prompt(), dict(actions.DEFAULTS, auto_interact=True), now=6.0)
        self.assertIsNotNone(seen_f)
        self.assertEqual(seen_f.action, 'F')
        # Fast travel -> 'click'
        seen_ft = worker.explore_assist_seen(assist, FakeVision([('银港地图', 120, 50), ('快速传送', 1020, 620)]), map_frame(1020, 620), dict(actions.DEFAULTS, fast_travel=True), now=10.0)
        self.assertIsNotNone(seen_ft)
        self.assertEqual(seen_ft.action, 'click')
        self.assertEqual(seen_ft.point, (2040, 1240))

    def test_vine_speed_2x_and_campaign_wired_into_vine(self):
        from unittest.mock import Mock
        import vine

        bridge = Mock()
        waits = []
        bridge.stop.wait.side_effect = lambda t: (waits.append(t), False)[1]
        reader = Mock()
        reader.words.side_effect = [[(state, 137, 39)] for state in
                                    ('1.0x','1.0x','2.0x','2.0x','2.0x')]

        bot = vine.Vine(bridge, Mock(), vine.VinePlan(speed_2x=True, all_roles=True), reader)
        self.assertIsNotNone(bot.campaign)
        clicks = []
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        bot.sample = lambda: frame
        def click(x,y,d=0,*,entry_check):
            if not entry_check(): return False
            clicks.append((x,y,d))
            return True
        bot.click = click
        from unittest.mock import patch
        with patch('vine.stage', return_value='table'):
            self.assertTrue(bot.ensure_table_speed_2x(frame))
            self.assertTrue(bot.speed_2x_checked)
            self.assertEqual(len(clicks), 1)
            self.assertEqual(clicks[0][:2], (137, 39))
            # A later hand still reads 2x, no repeat click.
            self.assertFalse(bot.ensure_table_speed_2x(frame))

        # Active running pause is scaled down under 2x
        bot.running = True
        bot.pause(1.0)
        self.assertAlmostEqual(waits[-1], 0.55)

    def test_autohdr_bidirectional_tone_and_template_and_ocr_fallback(self):
        import hdr_compat as hc
        import vision

        # Dim WGC HDR (0.25x quarter-exposure) frame -> triggers HDR fix
        dim = np.full((120, 200, 3), 24, dtype=np.uint8)
        dim[20:100, 40:160] = 48
        self.assertTrue(hc.analyze_frame_tone(dim).needs_hdr_fix)

        # Pitch-black loading frame -> must NOT trigger HDR fix
        black = np.zeros((120, 200, 3), dtype=np.uint8)
        self.assertFalse(hc.analyze_frame_tone(black).needs_hdr_fix)

        # match_template_hdr recovers match on dim WGC HDR ROI
        tpl = np.zeros((24, 24), dtype=np.uint8)
        tpl[6:18, 6:18] = 220
        dim_roi = np.full((40, 40), 18, dtype=np.uint8)
        dim_roi[8:32, 8:32] = np.where(tpl > 100, 38, 18)
        q, pt = hc.match_template_hdr(dim_roi, tpl, min_std_ratio=0.55)
        self.assertGreater(q, 0.85)
        self.assertEqual(pt, (8, 8))

        # Reader.words retries with normalize_hdr_bgr when first OCR pass is empty on dim HDR ROI
        calls = []
        class _FakeOCR:
            def ocr(self, img, cls=False):
                calls.append(float(img.mean()))
                if len(calls) == 1:
                    return [[]]
                return [[[[[10, 10], [50, 10], [50, 30], [10, 30]], ('交付印版', 0.96)]]]

        r = object.__new__(vision.Vision)
        r.ocr = _FakeOCR()
        out = r.words(dim, 0, 0, 200, 120, threshold=0.83, scale=1.0)
        self.assertEqual(len(calls), 2)
        self.assertGreater(calls[1], calls[0])
        self.assertEqual(out[0][0], '交付印版')


if __name__ == '__main__':
    unittest.main()
