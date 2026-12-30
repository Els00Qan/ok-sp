"""Axis page fallback editor regressions for the PR #61 integration."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox

import i18n
from axis_import import preview_axis
from axis_page import AxisPage
from role_policy import Policies


class AxisPageFallbackTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    @staticmethod
    def _close_page(page):
        page.close()
        page.deleteLater()
        QApplication.sendPostedEvents(page,QEvent.DeferredDelete)

    def setUp(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        i18n.set_language('zh_CN')

    @staticmethod
    def _edit(widget,text):
        widget.setText(text)
        widget.textEdited.emit(text)

    def _legacy_page(self):
        folder=self.enterContext(TemporaryDirectory())
        axes=Path(folder)/'axes'
        axes.mkdir(parents=True)
        (axes/'Legacy.json').write_text(json.dumps({
            'version':3,'name':'Legacy','opener':0,'entry':'',
            'roles':{'1509':{'script':'E'}},
        }),encoding='utf8')
        (axes/'active.json').write_text(json.dumps({'active':'Legacy'}),encoding='utf8')
        page=AxisPage(Policies(folder))
        self.addCleanup(self._close_page,page)
        page.policy_watch.stop()
        return page,folder

    def test_old_axis_defaults_to_empty_fallback_and_blank_restores_it(self):
        page,folder=self._legacy_page()
        self.assertEqual(page.policy_fallback.text(),'')
        self.assertEqual(page.policies.fallback,'')
        self.assertEqual(page.policies.plan()['fallback'],'')

        self._edit(page.policy_fallback,'attack')
        self.assertEqual(page.policy_fallback_mark.text(),'')
        self.assertTrue(page.policies.dirty)
        page._save_policies()
        path=Path(folder)/'axes'/'Legacy.json'
        self.assertEqual(json.loads(path.read_text('utf8'))['fallback'],'attack')
        self.assertEqual(Policies(folder).fallback,'attack')
        self.assertEqual(Policies(folder).plan()['fallback'],'attack')
        self.assertEqual(page.policy_fallback.text(),'attack')

        self._edit(page.policy_fallback,'')
        page._save_policies()
        self.assertEqual(json.loads(path.read_text('utf8')).get('fallback',''),'')
        reopened=Policies(folder)
        self.assertEqual(reopened.fallback,'')
        self.assertEqual(reopened.plan()['fallback'],'')
        self.assertEqual(page.policy_fallback.text(),'')

    def test_invalid_fallback_draft_survives_watcher_and_reload_without_saving_prefix(self):
        page,folder=self._legacy_page()
        self._edit(page.policy_fallback,'attack')
        page._save_policies()

        self._edit(page.policy_fallback,'Q(')
        self.assertEqual((page.policy_fallback.text(),page.policy_fallback_mark.text()),('Q(','!'))
        self.assertTrue(page.policies.dirty)
        self.assertEqual(page.policies.plan()['fallback'],'attack')
        page._poll_policy_file()
        for language in ('en_US','zh_CN'):
            i18n.set_language(language)
            self.assertEqual(page.policy_fallback.text(),'Q(')
            self.assertEqual(page.policy_fallback_mark.text(),'!')
        page._save_policies()
        self.assertEqual(Policies(folder).fallback,'attack')
        self.assertEqual(page.policy_fallback.text(),'Q(')

        page._reload_policies()
        self.assertEqual(page.policy_fallback.text(),'attack')
        self.assertEqual(page.policy_fallback_mark.text(),'')

    def test_blank_role_hint_tracks_alias_fallback_and_language(self):
        page,_=self._legacy_page()
        left=page.policy_rows['1001'][0]
        right=page.policy_rows['1002'][0]
        other=page.policy_rows['1003'][0]
        self.assertIn('普攻',left.placeholderText())
        self._edit(page.policy_fallback,'Q')
        self.assertIn('兜底',left.placeholderText())
        self.assertIn('兜底',other.placeholderText())
        self._edit(right,'E')
        self.assertIn('海基',left.placeholderText())
        i18n.set_language('en_US')
        self.assertNotRegex(left.placeholderText(),r'[一-龥]')
        self.assertIn('ammo',left.placeholderText())
        self.assertIn('fallback',other.placeholderText())
        self.assertEqual(right.text(),'E')
        self._edit(right,'')
        self.assertIn('fallback',left.placeholderText())
        self._edit(page.policy_fallback,'')
        self.assertIn('basic attacks',other.placeholderText())

    def test_clear_all_keeps_fallback_in_editor_and_saved_axis(self):
        page,folder=self._legacy_page()
        self._edit(page.policy_entry,'switch(2)')
        page._save_policies()
        self._edit(page.policy_fallback,'E, attack')
        page._save_policies()

        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):
            page._clear_policies()
        self.assertEqual(page.policy_fallback.text(),'E, attack')
        self.assertEqual(page.policy_entry.text(),'')
        self.assertEqual(page.policy_rows['1509'][0].text(),'')
        saved=Policies(folder)
        self.assertEqual(saved.fallback,'E, attack')
        self.assertEqual(saved.entry,'')
        self.assertEqual(saved.roles['1509']['script'],'')
        self.assertEqual(saved.plan()['fallback'],'E, attack')

        # A valid fallback draft is also kept and written with the clear.
        self._edit(page.policy_fallback,'Q')
        self.assertTrue(page.policies.dirty)
        with patch.object(QMessageBox,'question',return_value=QMessageBox.Yes):
            page._clear_policies()
        self.assertEqual(page.policy_fallback.text(),'Q')
        self.assertEqual(Policies(folder).fallback,'Q')

    def test_save_as_syncs_fallback_draft_and_copy_keeps_it(self):
        folder=self.enterContext(TemporaryDirectory())
        other=Policies(folder)
        self.assertIsNone(other.create('Alpha'))
        self.assertIsNone(other.set_script('1509','E'))
        self.assertIsNone(other.set_fallback('attack'))
        self.assertTrue(other.save())
        page=AxisPage(Policies(folder))
        self.addCleanup(self._close_page,page)
        page.policy_watch.stop()

        page.policy_fallback.setText('Q')
        self.assertEqual(page.policies.fallback,'attack')
        with patch.object(page,'_prompt_name',return_value='Copy'):
            page._duplicate_axis()
        self.assertEqual(page.axis_select.currentData(),'Copy')
        self.assertEqual(page.policy_fallback.text(),'Q')
        reader=Policies(folder)
        self.assertEqual(reader.name,'Copy')
        self.assertEqual(reader.fallback,'Q')
        self.assertTrue(reader.load('Alpha'))
        self.assertEqual(reader.fallback,'attack')
        self.assertEqual(Policies(folder).name,'Copy')

    def test_timeline_axis_does_not_gain_a_fallback(self):
        folder=self.enterContext(TemporaryDirectory())
        team=['1004','1011','1003','1507']
        data=dict(
            title='Demo',
            team=[dict(slot=i,characterId=rid) for i,rid in enumerate(team)],
            steps=[
                dict(slot=2,startTick=0,actionId=f'{team[2]}_1_BasicAttack',timeBasis='display'),
                dict(slot=3,startTick=5,actionId=f'{team[3]}_2_SelfSkill',timeBasis='display'),
            ],
            rotationSettings=dict(mode='repeatable'),
        )
        axis=preview_axis(json.dumps(data)).axis
        self.assertIsNone(Policies(folder).import_axis('Imported',axis))
        page=AxisPage(Policies(folder))
        self.addCleanup(self._close_page,page)
        page.policy_watch.stop()

        self.assertIsNotNone(page.policies.timeline)
        self.assertFalse(page.policy_fallback.isEnabled())
        self.assertEqual(page.policy_fallback.text(),'')
        self.assertEqual(page.policies.fallback,'')
        plan=page.policies.plan()
        self.assertEqual(plan['fallback'],'')
        self.assertEqual(plan['timeline'],axis['timeline'])

    def test_help_and_placeholder_describe_switch_f_execute_and_fallback(self):
        page,_=self._legacy_page()
        text='\n'.join(
            [widget.text() for widget in page.findChildren(QLabel)]
            + [widget.placeholderText() for widget in page.findChildren(QLineEdit)])
        for token in ('switch(', '4位角色ID', '[,备选]', '5/6', 'F(', 'execute',
                      'F(5/6) 不可用', '角色不在队中', '兜底脚本', '时间轴不执行兜底'):
            self.assertIn(token,text)
        placeholder=page.policy_fallback.placeholderText()
        self.assertIn('if_',placeholder)
        self.assertIn('留空',placeholder)
        self.assertIn('只普攻',placeholder)
