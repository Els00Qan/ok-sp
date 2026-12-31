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
            [('接取悬赏', 920, 560)],
            [('查验线索', 640, 480)],
            [('开始悬赏', 960, 620)],
            [('领取奖励', 900, 580)],
            [('恭喜获得', 640, 220)],
            [('今日悬赏已完成', 640, 360)],
            [('今日悬赏已完成', 640, 360)],
        ])
        out = st.run_bounty(route, max_orders=3, combat_hook=lambda _r, tag: fights.append(tag))
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(fights, ['bounty_fight'])
        self.assertIn(('click', 920, 560), route.actions)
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
            [('盘问', 740, 420)],
            # Cycle 3: passerby clue -> exclude
            [('普通市民，体征正常', 640, 520), ('排除', 900, 600)],
            # Cycle 4: another NPC -> interact
            [('盘问', 740, 420)],
            # Cycle 5: werewolf clue -> engage + combat_hook
            [('发现银器反应与利爪破绽', 640, 520), ('揭穿', 900, 600)],
            # dismiss_got check after kill
            [('白银大道', 200, 60)],
        ])
        runner = st.StreetHuntRunner(route, target_kills=1, max_cycles=10,
                                     combat_hook=lambda _r, tag: (fights.append(tag) or True))
        out = runner.run()
        self.assertTrue(out.ok)
        self.assertEqual(out.claimed, 1)
        self.assertEqual(runner.excluded_passers, 1)
        self.assertEqual(fights, ['street_hunt'])
        holds = [a for a in route.actions if a[0] == 'hold']
        self.assertEqual([h[1] for h in holds[:2]], ['w', 's'])

    def test_street_hunt_stops_on_redline(self):
        route = FakeRoute([
            [('商城特惠礼包', 640, 320), ('立即购买', 640, 420)],
        ])
        out = st.run_street_hunt(route, target_kills=1, max_cycles=5)
        self.assertFalse(out.ok)
        self.assertEqual(out.claimed, 0)


if __name__ == '__main__':
    unittest.main()
