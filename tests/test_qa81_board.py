"""Offline checks for S-rank priority on the 万事公契栏 board (#56 / QA81-B).

All OCR, clicks and fresh-frame substitutions are local fakes; no game,
window, input, network or live capture is used.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import street_tasks as st


TITLE = ('万事公契栏', 90, 40)
TOAST = [('悬赏令已接取', 640, 320), ('打开悬赏辑录', 592, 632)]
DONE = [('今日悬赏已完成', 640, 360)]


class BoardRoute:
    """One OCR image per frame() call; click() can substitute a fresh frame."""
    def __init__(self, *frames, plan=False):
        self.frames = iter(frames)
        self.current = []
        self.reader = self
        self.stamp = 0
        self.actions = []
        self.notes = []
        self.replacements = []
        if plan:
            self.plan = SimpleNamespace()

    def frame(self):
        self.current = next(self.frames, self.current)
        return self.current

    def words(self, img, x1, y1, x2, y2, *args):
        return [(t, x, y) for t, x, y in img if x1 <= x < x2 and y1 <= y < y2]

    def click(self, x, y, *, nav_check=None, page_check=None, **kw):
        if page_check:
            fresh = self.replacements.pop(0) if self.replacements else self.current
            if page_check(fresh) != (x, y):
                raise RuntimeError('页面或按钮已变化')
            if nav_check and nav_check(fresh) != (x, y):
                raise RuntimeError('未能复核原目标')
        self.actions.append(('click', x, y))

    def wait(self, seconds):
        pass

    def note(self, text):
        self.notes.append(text)

    def home(self):
        self.actions.append(('home',))


def board(*rows):
    return [TITLE, *rows]


def three_posters(ranks=('A', 'S', 'B'), cooldowns=(False, False, False),
                  titles=('讨伐狼人', '采集药材', '清剿盗匪'), extra=()):
    rows = [TITLE]
    for (px, _), rank, title, cooled in zip(st.BOUNTY_POSTERS, ranks, titles, cooldowns):
        if rank:
            rows.append((f'{rank}级', px - 80, 204))
        rows.append((title, px, 450))
        if cooled:
            rows.append(('??? 刷新时间00:00:40', px, 530))
    return rows + list(extra)


def detail(title='采集药材', rank='S'):
    rows = [(title, 380, 458), ('悬赏奖励', 570, 230), ('铜币x100', 570, 300),
            ('接取悬赏令', 730, 476)]
    if rank:
        rows.append((f'{rank}级奖章', 320, 458))
    return rows


class QA81BoardTests(unittest.TestCase):
    def test_multiple_accepts_with_unique_s_association_prioritizes_s_button(self):
        cases = {
            'separate_rank_row': board(('S级悬赏令', 300, 260), ('接取', 900, 260),
                                       ('A级悬赏令', 300, 380), ('接取', 900, 380)),
            'combined_accept_row': board(('S级 接取', 900, 260), ('A级 接取', 900, 380)),
            'standalone_s_token': board(('S', 300, 260), ('接受委托', 880, 260),
                                        ('A', 300, 380), ('接受委托', 880, 380)),
        }
        for name, rows in cases.items():
            with self.subTest(case=name):
                route = BoardRoute(rows, TOAST)
                runner = st.BountyRunner(route)
                self.assertTrue(runner._take_from_board())
                self.assertEqual(route.actions[0], ('click', 900 if name != 'standalone_s_token' else 880,
                                                     260))
                self.assertNotIn(('click', 900, 380), route.actions)
                self.assertNotIn(('click', 880, 380), route.actions)
                self.assertTrue(any('S 级' in note for note in route.notes))

    def test_single_accept_is_preserved_and_already_accepted_is_not_clicked(self):
        rows = board(('接取悬赏令', 730, 476))
        conflict = BoardRoute(rows + [('已接取', 730, 600)], TOAST)
        self.assertFalse(st.BountyRunner(conflict)._take_from_board())
        self.assertFalse(conflict.actions)
        route = BoardRoute(rows, TOAST)
        self.assertTrue(st.BountyRunner(route)._take_from_board())
        self.assertEqual(route.actions[0], ('click', 730, 476))
        self.assertNotIn(('click', 730, 600), route.actions)

        # Existing poster-detail branch without a board title still works.
        route = BoardRoute(detail(), TOAST)
        self.assertTrue(st.BountyRunner(route)._take_from_board())
        self.assertEqual(route.actions[0], ('click', 730, 476))

    def test_ambiguous_multiple_accepts_never_guess_s_or_other_button(self):
        cases = {
            'no_rank': board(('接取', 900, 260), ('接取', 900, 380)),
            'two_s_targets': board(('S级', 300, 260), ('接取', 900, 260),
                                   ('S级', 300, 380), ('接取', 900, 380)),
            's_between_two_buttons': board(('S级', 640, 260), ('接取', 540, 260),
                                           ('接取', 740, 260)),
            'missing_board_title': [('悬赏令', 300, 260), ('接取', 800, 260),
                                    ('S级', 300, 380), ('接取', 800, 380)],
            'occluded_s_label': board(('S级', 300, 260), ('遮挡', 300, 260),
                                      ('接取', 900, 260), ('接取', 900, 380)),
            'occluded_accept_in_multiple': board(('S级', 300, 260),
                                                 ('接取', 900, 260), ('遮挡', 900, 260),
                                                 ('接取', 900, 380), ('接取', 900, 500)),
        }
        for name, rows in cases.items():
            with self.subTest(case=name):
                route = BoardRoute(rows, TOAST)
                self.assertFalse(st.BountyRunner(route)._take_from_board())
                self.assertEqual(route.actions, [])

    def test_fresh_frame_must_still_be_same_task_and_button(self):
        original = board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                         ('B级采集药材', 300, 380), ('接取', 900, 380))
        changed_frames = {
            'refresh_new_task': board(('S级讨伐盗贼', 300, 260), ('接取', 900, 260),
                                      ('B级采集药材', 300, 380), ('接取', 900, 380)),
            'rank_changed': board(('A级讨伐狼人', 300, 260), ('接取', 900, 260),
                                  ('B级采集药材', 300, 380), ('接取', 900, 380)),
            'already_accepted': board(('S级讨伐狼人', 300, 260), ('已接取', 900, 260),
                                      ('B级采集药材', 300, 380), ('接取', 900, 380)),
            'paid_refresh': board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                                  ('B级采集药材', 300, 380), ('接取', 900, 380),
                                  ('付费刷新', 1000, 600)),
            'unconfirmed_modal': board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                                       ('B级采集药材', 300, 380), ('接取', 900, 380),
                                       ('确认', 700, 420), ('取消', 550, 420)),
            'occluded_target': board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                                     ('遮挡', 900, 260), ('B级采集药材', 300, 380),
                                     ('接取', 900, 380)),
            'occluded_s_label': board(('S级讨伐狼人', 300, 260), ('遮挡', 300, 260),
                                      ('接取', 900, 260), ('B级采集药材', 300, 380),
                                      ('接取', 900, 380)),
            'unconfirmed_text': board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                                      ('未确认', 700, 500), ('B级采集药材', 300, 380),
                                      ('接取', 900, 380)),
            'refreshing_text': board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                                     ('刷新中', 700, 500), ('B级采集药材', 300, 380),
                                     ('接取', 900, 380)),
            'missing_board_title': [('悬赏令', 300, 260), ('接取', 900, 260),
                                    ('B级采集药材', 300, 380), ('接取', 900, 380)],
        }
        for name, changed in changed_frames.items():
            with self.subTest(case=name):
                route = BoardRoute(original, TOAST)
                route.replacements = [changed]
                self.assertFalse(st.BountyRunner(route)._take_from_board())
                self.assertEqual(route.actions, [])

        # Same task and button on the fresh frame is still allowed.
        route = BoardRoute(original, TOAST)
        route.replacements = [list(original)]
        self.assertTrue(st.BountyRunner(route)._take_from_board())
        self.assertEqual(route.actions[0], ('click', 900, 260))

    def test_s_priority_is_wired_into_run_bounty(self):
        board_rows = board(('S级讨伐狼人', 300, 260), ('接取', 900, 260),
                           ('A级采集药材', 300, 380), ('接取', 900, 380))
        route = BoardRoute(board_rows, board_rows, TOAST, DONE, DONE, plan=True)
        out = st.run_bounty(route)
        self.assertTrue(out.ok, out.detail)
        self.assertIn(('click', 900, 260), route.actions)
        self.assertNotIn(('click', 900, 380), route.actions)
        self.assertNotIn(('click', 358, 333), route.actions)

    def test_three_posters_middle_or_right_s_opens_same_detail_and_accepts(self):
        cases = {
            'middle_s': three_posters(('A', 'S', 'B')),
            'right_s_left_cooling': three_posters(('B', 'A', 'S'), cooldowns=(True, False, False)),
        }
        for name, board_rows in cases.items():
            with self.subTest(case=name):
                good = detail('采集药材' if name == 'middle_s' else '清剿盗匪', 'S')
                route = BoardRoute(board_rows, good, TOAST)
                route.replacements = [board_rows, good]
                runner = st.BountyRunner(route)
                self.assertTrue(runner._take_from_board())
                poster = (630, 333) if name == 'middle_s' else (931, 333)
                self.assertEqual(route.actions[0], ('click', *poster))
                self.assertIn(('click', 730, 476), route.actions)
                self.assertNotIn(('click', 358, 333), route.actions)
                other = (931, 333) if name == 'middle_s' else (630, 333)
                self.assertNotIn(('click', *other), route.actions)
                self.assertNotIn(('click', 358, 530), route.actions)

    def test_three_posters_fresh_frame_change_or_uncertain_never_clicks(self):
        board_rows = three_posters(('A', 'S', 'B'))
        good = detail('采集药材', 'S')
        poster_bad = {
            'poster_changed_task': detail('讨伐盗贼', 'S'),
            'poster_changed_rank': detail('采集药材', 'A'),
            'poster_unconfirmed': good + [('未确认', 700, 500)],
            'poster_occluded': good + [('遮挡', 380, 458)],
            'poster_refreshing': good + [('刷新中', 700, 500)],
        }
        for name, bad in poster_bad.items():
            with self.subTest(case=name):
                route = BoardRoute(board_rows, good, TOAST)
                route.replacements = [bad]
                runner = st.BountyRunner(route)
                self.assertFalse(runner._take_from_board())
                self.assertEqual(route.actions, [])
                self.assertEqual(runner._board_state, 'uncertain')

        accept_bad = {
            'accept_changed_task': detail('讨伐盗贼', 'S'),
            'accept_changed_rank': detail('采集药材', 'A'),
            'accept_unconfirmed': good + [('未确认', 700, 500)],
            'accept_occluded': good + [('遮挡', 730, 476)],
            'accept_paid_refresh': good + [('付费刷新', 700, 600)],
            'accept_refresh_action': good + [('刷新', 700, 600)],
        }
        for name, bad in accept_bad.items():
            with self.subTest(case=name):
                route = BoardRoute(board_rows, good, TOAST)
                route.replacements = [board_rows, bad]
                runner = st.BountyRunner(route)
                self.assertFalse(runner._take_from_board())
                self.assertEqual(route.actions, [('click', 630, 333)])
                self.assertNotIn(('click', 730, 476), route.actions)
                self.assertEqual(runner._board_state, 'uncertain')

    def test_accept_text_false_positives_are_not_buttons(self):
        for label in ('接受委托说明', '未接取', '已接受'):
            with self.subTest(label=label):
                rows = board((label, 730, 476))
                self.assertEqual(st._bounty_accept_rows(rows), [])
                route = BoardRoute(rows, TOAST)
                self.assertFalse(st.BountyRunner(route)._take_from_board())
                self.assertEqual(route.actions, [])

    def test_run_bounty_only_all_clear_cooldowns_is_empty_and_uncertain_pauses(self):
        cooled = three_posters(cooldowns=(True, True, True))
        route = BoardRoute(cooled, cooled, plan=True)
        out = st.run_bounty(route)
        self.assertTrue(out.ok, out.detail)
        self.assertTrue(out.skipped)
        self.assertFalse(any(a[0] == 'click' for a in route.actions))

        uncertain = board()
        route = BoardRoute(uncertain, uncertain, plan=True)
        out = st.run_bounty(route)
        self.assertFalse(out.ok, out.detail)
        self.assertFalse(any(a[0] == 'click' for a in route.actions))

        occluded = three_posters(('A', 'S', 'B'), extra=[('遮挡', 550, 204)])
        route = BoardRoute(occluded, occluded, plan=True)
        out = st.run_bounty(route)
        self.assertFalse(out.ok, out.detail)
        self.assertFalse(any(a[0] == 'click' for a in route.actions))

    def test_run_bounty_three_poster_s_path_is_wired_in(self):
        board_rows = three_posters(('A', 'S', 'B'))
        good = detail('采集药材', 'S')
        route = BoardRoute(board_rows, board_rows, good, TOAST, DONE, DONE, plan=True)
        route.replacements = [board_rows, good]
        out = st.run_bounty(route)
        self.assertTrue(out.ok, out.detail)
        self.assertIn(('click', 630, 333), route.actions)
        self.assertIn(('click', 730, 476), route.actions)
        self.assertNotIn(('click', 358, 333), route.actions)
        self.assertNotIn(('click', 931, 333), route.actions)

    def test_real_frame_order_checks_the_wall_before_the_first_click(self):
        cards = three_posters()
        target = detail()
        for before in (target, three_posters(('S','A','B')),
                       three_posters(titles=('讨伐狼人', '新的目标', '清剿盗匪')),
                       three_posters(cooldowns=(False, True, False)),
                       cards + [('已接取', 631, 453)], cards + TOAST):
            r = BoardRoute(cards, target, TOAST)
            r.replacements = [before]
            self.assertFalse(st.BountyRunner(r)._take_from_board(), before)
            self.assertFalse(r.actions)

    def test_disagreeing_detail_never_accepts_and_skipped_click_is_not_retried(self):
        wall = three_posters()
        for view in (detail('讨伐狼人'), detail('采集药材','B'),
                     detail('采集药材') + [('是否使用50盎司刷新', 600, 444)],
                     detail('采集药材') + [('已接取', 630, 570)]):
            r = BoardRoute(wall, view)
            self.assertFalse(st.BountyRunner(r)._take_from_board())
            self.assertEqual(r.actions,[('click',630,333)])
        r = BoardRoute(wall, detail(), detail())
        self.assertFalse(st.BountyRunner(r)._take_from_board())
        self.assertEqual(r.actions,[('click',630,333), ('click',730,476)])

    def test_receipt_timer_and_fee_conflicts_veto_both_accept_layouts(self):
        alerts = [[('悬赏令已接取', 640, 320)], [('00:00:40', 300, 300), ('已接受', 640, 360)],
                  [('刷新悬赏令', 1000, 620), ('60钻石', 1000, 650)],
                  [('刷新悬赏令 60钻石', 1000, 620)], [('锁定', 668, 460)],
                  [('已领取', 672, 348)], [('未接取', 672, 348)]]
        for btn in [('接取悬赏令', 730, 476), ('接取悬赏', 920, 560)]:
            clean = [btn, ('采集药材', 380, 458), ('悬赏奖励', 570, 287)]
            for cue in alerts:
                for original in [clean,clean+cue]:
                    route = BoardRoute(original, TOAST)
                    route.replacements = [clean + cue]
                    self.assertFalse(st.BountyRunner(route)._take_from_board(), cue)
                    self.assertFalse(route.actions)
            for missing in ([btn],clean[:2],[btn,clean[-1]]):
                r = BoardRoute(missing, TOAST)
                self.assertFalse(st.BountyRunner(r)._take_from_board())
                self.assertFalse(r.actions)

    def test_partial_board_missing_entry_and_ambiguous_count_never_complete(self):
        from unittest.mock import patch
        for scene in (board(('0/3', 260, 252)), board(('00:01:21', 357, 533)),
                      board(('???',360,453), ('???',638,452), ('???',940,454)),
                      board(('B',265,207),('先加载',358,450)),
                      board(('00:00:00',358,530),('00:01:23',630,530),('00:01:23',931,530))):
            r = BoardRoute(scene, plan=True)
            self.assertFalse(st.run_bounty(r).ok, scene)
            self.assertFalse(r.actions)
        r = BoardRoute([],plan=True)
        with patch.object(st.BountyRunner, '_open_board', return_value=False):
            self.assertFalse(st.run_bounty(r).ok)

    def test_question_in_story_is_not_a_locked_poster(self):
        page = detail('安保部员“铁心多莉”', 'B') + [('什么样的人，都可以戴上那副铁假面吗？不，不，不。', 684, 196)]
        r = BoardRoute(page, TOAST)
        self.assertTrue(st.BountyRunner(r)._take_from_board())
        self.assertEqual(r.actions[0], ('click',730,476))

    def test_second_check_must_still_have_all_three_cooldowns(self):
        first = three_posters(cooldowns=(True,True,True))
        r = BoardRoute(first, first, three_posters(), plan=True)
        self.assertFalse(st.run_bounty(r).ok)
        self.assertFalse(r.actions)

    def test_badge_rois_need_two_strong_consistent_single_letters(self):
        import numpy as np
        from unittest.mock import Mock
        img = np.zeros((720,1280,3),dtype=np.uint8)
        for first, second, expected in [('S','S','S'),('A','A','A'),('B','B','B'),
                                        ('S','5',''),('S','A',''),('SS','S',''),('5','5','')]:
            reader = Mock()
            reader.ocr.ocr.side_effect = [[[(first,.97)]], [[(second,.98)]]]
            self.assertEqual(st.bounty_flow.poster_rank(reader,img,2),expected)
        reader = Mock()
        reader.ocr.ocr.return_value = [[('S', .52)]]
        self.assertEqual(st.bounty_flow.poster_rank(reader,img,1),'')
        self.assertEqual(st.bounty_flow.poster_rank(reader,None,1),'')
        self.assertEqual(st.bounty_flow.poster_rank(reader,img[:540],2),'')
        self.assertEqual(st.bounty_flow.poster_rank(reader,img,-1),'')

    def test_rank_only_in_artwork_selects_right_s_and_vetoes_conflicting_text(self):
        from unittest.mock import patch
        cards = three_posters(('', '', ''))
        def rank(reader, img, i=None):
            return 'S' if i is None else 'BAS'[i]
        with patch.object(st.bounty_flow,'poster_rank',side_effect=rank):
            r = BoardRoute(cards, detail('清剿盗匪'), TOAST)
            self.assertTrue(st.BountyRunner(r)._take_from_board())
            self.assertEqual(r.actions[:2],[('click',931,333),('click',730,476)])
            r = BoardRoute(three_posters(('B','A','A')), detail('清剿盗匪'), TOAST)
            self.assertFalse(st.BountyRunner(r)._take_from_board())
            self.assertFalse(r.actions)


if __name__ == '__main__':
    unittest.main()
