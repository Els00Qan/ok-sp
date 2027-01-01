import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import street_tasks as st


class FakeReader:
    def __init__(self, frames_words):
        self._frames = list(frames_words)
        self._idx = 0

    def words(self, img, x1, y1, x2, y2):
        if not self._frames:
            return []
        cur = self._frames[min(self._idx, len(self._frames) - 1)]
        if self._idx < len(self._frames) - 1:
            self._idx += 1
        return cur


class FakeRoute:
    def __init__(self, frames_words):
        self.reader = FakeReader(frames_words)
        self.actions = []

    def frame(self):
        return object()

    def send(self, kind, *args):
        self.actions.append((kind, *args))

    def click(self, x, y):
        self.actions.append(('click', x, y))

    def wait(self, s):
        self.actions.append(('wait', s))

    def home(self):
        self.actions.append(('home',))


class StreetTasksTests(unittest.TestCase):
    def test_classify_clue_lines_prioritizes_werewolf_anomaly(self):
        v_wolf = st.classify_clue_lines(['袖口沾有血腥与兽毛', '靠近银器有反应'])
        self.assertEqual(v_wolf.kind, 'werewolf')
        self.assertIn('血腥', v_wolf.matched)

        v_passer = st.classify_clue_lines(['普通市民', '体征正常，无异常'])
        self.assertEqual(v_passer.kind, 'passerby')

        # Disguised werewolf mentioning "普通市民" or "表情自然" still triggers werewolf verdict.
        v_mixed = st.classify_clue_lines(['自称普通市民，但瞳孔异常且露出獠牙'])
        self.assertEqual(v_mixed.kind, 'werewolf')

        # Live screenshot panel: 表情自然 + 骨骼粗壮 + 狼人 + 危险等级
        v_live = st.classify_clue_lines(['表情自然', '骨骼粗壮', '狼人', '疯狂', '敏锐', '危险等级'])
        self.assertEqual(v_live.kind, 'werewolf')
        self.assertIn('骨骼粗壮', v_live.matched)

        # Pure passerby with only 表情自然
        self.assertEqual(st.classify_clue_lines(['表情自然']).kind, 'passerby')

        self.assertEqual(st.classify_clue_lines(['今天天气不错']).kind, 'unknown')

    def test_bounty_runner_full_cycle(self):
        fights = []
        route = FakeRoute([
            [('悬赏缉录', 420, 300)],
            [('接取悬赏', 920, 560), ('邪恶偷窥者', 380, 458), ('悬赏奖励', 570, 286)],
            [('悬赏令已接取', 640, 320), ('打开悬赏缉录', 592, 632)],
            [('查验线索', 640, 480)],
            [('开始悬赏', 960, 620)],
            [('悬赏缉录', 106, 43), ('领取奖励', 900, 580)],
            [('恭喜获得', 640, 220)],
            [('今日悬赏已完成', 640, 360)],
            [('今日悬赏已完成', 640, 360)],
        ])
        out = st.run_bounty(route, max_orders=3, combat_hook=lambda _r, tag: fights.append(tag))
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(fights, ['bounty_fight'])
        self.assertEqual(route.actions.count(('click', 920, 560)), 1)
        self.assertIn(('click', 592, 632), route.actions)
        self.assertIn(('click', 640, 480), route.actions)
        self.assertIn(('click', 900, 580), route.actions)

    def test_bounty_runner_aborts_on_paid_refresh(self):
        route = FakeRoute([
            [('公契栏', 420, 300)],
            [('付费刷新', 880, 560), ('消耗50哲人石', 880, 600)],
        ])
        out = st.run_bounty(route)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)

    def test_street_hunt_excludes_passerby_and_engages_werewolf(self):
        fights = []
        route = FakeRoute([
            # Cycle 0: empty street -> patrol 'w'
            [('白银大道', 200, 60)],
            # Cycle 1: empty street -> patrol 's' (alternating straight-line)
            [('白银大道', 200, 60)],
            # Cycle 2: near NPC -> interact
            [('F', 632, 375), ('盘问', 740, 375)],
            # Cycle 3: passerby clue -> exclude
            [('普通市民，体征正常', 640, 520), ('排除', 900, 600)],
            # Cycle 4: another NPC -> interact
            [('F', 632, 375), ('盘问', 740, 375)],
            # Cycle 5: werewolf clue -> engage + combat_hook
            [('发现银器反应与利爪破绽', 640, 520), ('揭穿', 900, 600)],
            # dismiss_got check after kill
            [('白银大道', 200, 60)],
        ])
        runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=10,
                                     combat_hook=lambda _r, tag: (fights.append(tag) or 'victory'))
        out = runner.run()
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(runner.excluded_passers, 1)
        self.assertEqual(fights, ['street_hunt'])
        import actions
        moves = [a for a in route.actions if a[0] in ('hold', 'walk', 'back', 'near')]
        self.assertEqual([m[0] for m in moves], ['walk', 'back'])
        self.assertEqual([chr(actions.VIRTUAL[m[0]]) for m in moves], ['W', 'S'])
        self.assertEqual(route.actions.count(('F',)), 2)

    def test_street_hunt_stops_on_redline(self):
        route = FakeRoute([
            [('商城特惠礼包', 640, 320), ('立即购买', 640, 420)],
        ])
        out = st.run_street_hunt(route, target_kills=1, max_cycles=5)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)


    def test_bounty_combat_settled_exit_predicates(self):
        r_done = FakeRoute([[('悬赏日标已达成', 640, 469), ('查看其他悬赏', 808, 658)]])
        self.assertEqual(st.bounty_combat_settled(r_done, object()), 'done')

        r_step = FakeRoute([[('悬赏目标已发现', 640, 190), ('前往', 640, 658)]])
        self.assertEqual(st.bounty_combat_settled(r_step, object()), 'step')

        r_win = FakeRoute([[('挑战成功', 638, 160)]])
        self.assertEqual(st.bounty_combat_settled(r_win, object()), 'victory')

        r_fail = FakeRoute([[('战斗失败', 640, 220), ('复苏', 640, 620)]])
        self.assertEqual(st.bounty_combat_settled(r_fail, object()), 'failed')

        r_mid = FakeRoute([[('剩余敌人', 120, 220)]])
        self.assertIsNone(st.bounty_combat_settled(r_mid, object()))

    def test_bounty_runner_multi_round_and_all_cooldown_exit(self):
        route = FakeRoute([
            # Open menu -> 悬赏缉录
            [('悬赏缉录', 420, 300)],
            # Round 1: lead settled -> 前往 -> 挑战成功 -> 悬赏目标已达成 -> 查看其他悬赏
            [('悬赏目标已发现', 640, 190), ('前往', 640, 658)],
            [('挑战成功', 638, 160)],
            [('悬赏目标已达成', 640, 190), ('查看其他悬赏', 808, 658)],
            # Round 2: empty -> 前往万事公契栏 -> 快速移动 -> 万事公契栏 (slot 1 cooldown, slot 2 open)
            [('悬赏缉录', 80, 40), ('前往万事公契栏', 644, 380)],
            [('快速移动', 1078, 658)],
            [('白银大道', 200, 60)],  # confirm dialog check
            [('万事公契栏', 90, 40)],  # _walk_to_board_and_open
            [('万事公契栏', 90, 40), ('00:02:14', 358, 520), ('安保部员', 631, 450), ('B', 583, 195), ('00:03:12', 931, 520)],  # main loop sees board
            [('万事公契栏', 90, 40), ('00:02:14', 358, 520), ('安保部员', 631, 450), ('B', 583, 195), ('00:03:12', 931, 520)],  # _take_from_board initial read
            [('安保部员', 380, 458), ('悬赏奖励', 570, 285), ('接取悬赏令', 730, 476)],  # slot 2 poster detail
            [('悬赏令已接取', 640, 320), ('打开悬赏辑录', 592, 632)],  # open case toast
            [('悬赏日标已达成', 640, 469), ('查看其他悬赏', 808, 658)],
            # Round 3: board with all 3 posters on cooldown -> clean exit
            [('万事公契栏', 90, 40), ('00:01:10', 358, 520), ('00:03:50', 630, 520), ('00:02:38', 931, 520)],
            [('万事公契栏', 90, 40), ('00:01:10', 358, 520), ('00:03:50', 630, 520), ('00:02:38', 931, 520)],
        ])
        out = st.run_bounty(route, max_orders=5)
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 2)
        self.assertIn(('click', 640, 658), route.actions)
        self.assertIn(('click', 808, 658), route.actions)
        self.assertIn(('click', 592, 632), route.actions)
        self.assertNotIn(('click', 358, 333), route.actions)
        self.assertIn(('click', 630, 333), route.actions)


if __name__ == '__main__':
    unittest.main()
