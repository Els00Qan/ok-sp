"""Offline review checks for English UI text and supported English game labels.

Synthetic OCR rows only; no desktop, game, account or network input.
"""
from itertools import combinations
import json
from pathlib import Path
from unittest import TestCase

import game_text
import i18n


ROOT = Path(__file__).resolve().parents[1]
CJK = __import__('re').compile(r'[\u3400-\u9fff]')


def no_cjk(test, text):
    test.assertFalse(CJK.search(text), text)


class EnglishCatalog(TestCase):
    def setUp(self):
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('en_US')

    def test_agenda_and_training_instructions_match_english_client(self):
        self.assertEqual(i18n.t('待办事项'), 'Agenda')
        self.assertEqual(i18n.t('待办'), 'Agenda')
        self.assertIn('Training Target', i18n.t('跟随游戏内培养目标'))
        for source, label in (
            ('打开待办事项', 'Agenda'),
            ('历练 · 从待办事项直接接手，沿用当前游戏战斗设置', 'Agenda'),
            ('历练 · 点击顶部「历练」', "Detective's Gauntlets"),
            ('历练 · 再次点击顶部「历练」', "Detective's Gauntlets"),
        ):
            with self.subTest(source=source):
                self.assertIn(label, i18n.translate_event(source))

    def test_resize_status_and_dispatch_messages_have_english_catalog_entries(self):
        for message, expected in (
            ('游戏窗口已调整为 1600×900 · 16:9', '1600×900'),
            ('一键派遣 · 未确认协助画面，未重复派遣或召回', 'Quick Dispatch'),
            ('一键派遣 · 打开右侧协助总览', 'Quick Dispatch'),
            ('一键派遣 · 确认两名角色，开始 12 小时协助', 'Quick Dispatch'),
            ('一键派遣 · 未能确认派遣结果', 'Quick Dispatch'),
            ('历练 · 点击后未确认副本列表，请检查游戏画面', 'Training'),
            ('侦探行令 · 切换页签', "Truthfinder's Warrant"),
        ):
            translated = i18n.translate_event(message)
            self.assertIn(expected, translated)
            no_cjk(self, translated)

    def test_merged_daily_resume_and_reward_diagnostics(self):
        for msg in (
            '奖励点靠近没有进展，已停止，请对准后重新接手',
            '存在未决扣费待核对，请先核对账单后再续跑',
            '重试期间游戏窗口已变化，未转交任务或重启游戏',
            '当前游戏窗口或进程与原队列记录不一致，无法核验同一原身份；本次未续跑',
            '命令行 · 继续上次未完成的每日任务，保留原队列与账单，本次不消费',
        ):
            with self.subTest(msg=msg):
                no_cjk(self, i18n.translate_event(msg))
        text = i18n.t('显式 --resume-no-spend 不消费续跑')
        no_cjk(self, text)
        self.assertIn('--resume-no-spend', text)

    def test_english_game_names_and_fixed_axes(self):
        for source, target in (
            ('库拉蒂', 'Gratia'), ('库拉蒂 · 骑士', 'Gratia · Knight'),
            ('灰姑娘 · 库拉蒂', 'Cinderella · Gratia'),
            ('瓶中小人胚胎', 'Embryo in a Bottle'),
            ('不灭的淬火链剑', 'Everburning Chainsword'),
            ('辉煌岁月', 'Tiers of Glory'), ('窃语与秘辛', 'Tiers of Hardship'),
            ('摩登时代', 'Tiers of Modernity'),
        ):
            self.assertEqual(i18n.t(source), target)
        for summary in (
            '厄什栗起手，库拉蒂与队友铺垫，厄什栗爆发后由馨西亚接回。',
            '仅侦探与汀思黎两人轮换，依照子弹和势能安排蓄力。下排两人仅用于编队核对。',
            '四人轮换，侦探首次短驻场保留蓄力，第二次驻场按势能释放。',
        ):
            translated = i18n.translate_event('固定轴 · ' + summary)
            self.assertTrue(translated.startswith('Fixed axis · '))
            no_cjk(self, translated)

    def test_role_outfit_and_training_options_are_localized(self):
        data = json.loads((ROOT / 'assets' / 'silver_index.json').read_text(encoding='utf-8'))
        for role in data['roles'].values():
            for title in (role['name'] + ' · 全部皮肤',
                          role['name'] + ' · ' + role['alias'],
                          *(role['name'] + ' · ' + skin for skin in role['skins'].values())):
                translated = i18n.t(title)
                self.assertNotEqual(translated, title)
                no_cjk(self, translated)

        groups = {
            '日常筹备': ('角色经验 · 实战锻炼', '武器经验 · 动机分析', '盎司 · 资金筹集'),
            '潜质探索': ('燃烧实验', '凝结实验', '电激实验', '重力实验', '辐射实验', '纯化实验', '腐化实验'),
            '行装整顿': ('狼王的狩猎', '督察的管制', '乱党的骚动', '滚石的炮火',
                         '异国的挑战', '骑士的决斗', '飞驰的灯影', '逃犯的计谋'),
            '手法积累': ('英雄的道路', '护卫的刚韧', '凶手的执意', '亡者的谕示', '救星的援手', '证人的裁决'),
            '重案回顾': ('永恒与瞬息', '告别与焚毁'),
        }
        for group, names in groups.items():
            for name in names:
                title = group + ' · ' + name
                translated = i18n.t(title)
                self.assertNotEqual(translated, title)
                no_cjk(self, translated)

    def test_hotel_drop_pairs_and_about_composites_are_localized(self):
        books = ('莫戈街惨案', '荒岛生存记', '奉承与真心', '灰姑娘', '红舞鞋', '银中剑', '最后一叶')
        for left, right in combinations(books, 2):
            title = left + ' + ' + right
            translated = i18n.t(title)
            self.assertNotEqual(translated, title)
            no_cjk(self, translated)

        for key in ('窗口采集 · 源码', '咖啡工坊 · 发布页',
                    '红藤秘弈策略参考 · 源码', '任务调度参考 · 发布页',
                    '设置与交互参考 · 源码', 'ok-script 源码', 'OK-NTE 发布页'):
            translated = i18n.t(key)
            self.assertNotEqual(translated, key)
            no_cjk(self, translated)


class EnglishRecognition(TestCase):
    def test_supported_menu_and_training_labels_map_exactly(self):
        for source, expected in (
            ('Agenda', '待办事项'), ('To-Do List', '待办事项'),
            ('Detective Pass', '侦探行令'), ("Truthfinder's Warrant", '侦探行令'),
            ('Truthfinder’s Warrant', '侦探行令'),
            ('Stage Plan', '阶段计划'), ('Phase Plan', '阶段计划'),
            ('City Events', '城中大事'), ('City Estate', '地产'),
            ('Property', '地产'), ('Inventory', '背包'),
        ):
            self.assertEqual(game_text.label('menu', source), expected, source)
        for source, expected in (
            ('Training', '历练'), ("Detective's Gauntlets", '历练'),
            ('Detective’s Gauntlets', '历练'),
            ('Daily Routine', '日常筹备'), ('Daily Prep', '日常筹备'),
            ('Potential Exploration', '潜质探索'),
            ('Implement Overhaul', '行装整顿'),
            ('Method Mastery', '手法积累'),
            ('Case Review', '重案回顾'),
            ('Go', '前往'), ('Go To', '前往'),
        ):
            self.assertEqual(game_text.label('training', source), expected, source)
        for source, expected in (
            ('Assist', '协助'), ('Claim', '领取'), ('Collect', '收取'),
            ('Claim All', '一键领取'), ('Collect All', '一键收取'),
            ('Claim Rewards', '领取奖励'), ('Recall', '召回'),
        ):
            self.assertEqual(game_text.label('estate', source), expected, source)

    def test_wrapped_truthfinder_label_only_joins_inside_its_tile(self):
        class Reader:
            def __init__(self, rows):
                self.rows = rows
            def words(self, *_args):
                return list(self.rows)

        reader = game_text.MenuReader(Reader([("Truthfinder’s", 977, 315), ('Warrant', 964, 328)]))
        self.assertEqual(reader.words(), [('侦探行令', 977, 321)])
        self.assertFalse(reader.blocked)
        reader = game_text.MenuReader(Reader([("Truthfinder’s", 977, 315), ('Warrant', 840, 328)]))
        self.assertEqual(reader.words()[0][0], 'Truthfinder’s')

    def test_english_title_labels_are_not_misread_as_account_or_risk(self):
        title = [('Notices', 1221, 181), ('Settings', 1218, 248), ('Log Out', 1228, 314),
                 ('Repair', 1230, 380), ('Exit', 1236, 664), ('Version 1.0.0.41', 109, 682)]
        caption = [('CLICK TO START', 640, 509)]
        self.assertEqual(game_text.identity_prompt(title), '')
        self.assertFalse(game_text.risk(title))
        self.assertFalse(game_text.risk(caption))
        self.assertEqual(game_text.identity_prompt([('Select a Server', 640, 300)]), 'server')
        self.assertEqual(game_text.identity_prompt([('Terms of Service', 640, 300)]), 'review')
        self.assertTrue(game_text.skip_question('Skip the current story?'))

    def test_unknown_labels_are_not_guessed(self):
        self.assertEqual(game_text.label('menu', 'City Property'), 'City Property')
        self.assertEqual(game_text.label('training', 'Combat Training'), 'Combat Training')
        self.assertEqual(game_text.opening_goal('Main Quest', 'Talk to Alice and buy a shop item'), '')
        self.assertEqual(game_text.opening_goal('Main Quest', 'Investigate the scene (3/3)'), '')
