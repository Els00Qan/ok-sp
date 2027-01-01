"""Offline round-trips for #62. Clipboard and all combat delivery are simulated."""
import json
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QDialog

import i18n
import workshop_client as wc
from axis_capture import Observation, Take
from axis_import import preview_axis, share_json
from axis_page import AxisImportDialog, AxisPage
from axis_record import build_recording
from axis_workshop import AxisWorkshopDialog, starter, workshop_cache_path
from combo_axis import ComboAxis
from role_policy import Policies, parse_plan
from rotation_driver import Director
from team_workshop import TEAMS, free_rotation


TEAM=('1002','1010','1003','1505')
TWO_DETECTIVES=('1002','1001','1003','1505')
CONFLICT=('1002','1002','1003','1505')


class DetectiveRoster(TestCase):
    def test_duplicate_portrait_cannot_form_one_timeline(self):
        self.assertIsNone(free_rotation(CONFLICT))
        lab=dict(team=[dict(slot=i,characterId=r) for i,r in enumerate(CONFLICT)],
                 steps=[dict(slot=0,startTick=0,actionId='1002_123_SelfSkill')])
        native=dict(roles={},entry='E',opener=1,
                    timeline=dict(team=list(CONFLICT),ticks=[0,0],repeat=True))
        for data in (lab,native):
            with self.subTest(data=data),self.assertRaises(ValueError):
                preview_axis(json.dumps(data))
        with self.assertRaises(ValueError):
            build_recording(CONFLICT,[(0.,'E',.1)])

    def test_recording_requires_a_fresh_pair_after_conflicting_portraits(self):
        take=Take()
        def observe(t,team):
            return take.observe(Observation(t,1,team,team[0]),t)
        self.assertFalse(observe(.01,CONFLICT))
        self.assertFalse(observe(.06,CONFLICT))
        self.assertFalse(observe(.10,TEAM))
        self.assertTrue(observe(.15,TEAM))
        take.buttons(.15,set())
        take.buttons(.17,{'E'})
        self.assertFalse(observe(.21,CONFLICT))
        self.assertFalse(observe(.24,TEAM))
        self.assertTrue(observe(.31,TEAM))
        take.buttons(.32,set())
        self.assertEqual(take.team,TEAM)
        self.assertFalse(take.events)

    def test_explicit_rotations_keep_the_two_distinct_ids(self):
        self.assertIsNone(free_rotation(TWO_DETECTIVES))
        with self.assertRaises(ValueError):starter(TWO_DETECTIVES)
        recorded=build_recording(TWO_DETECTIVES,[(0.,'E',.1)])
        imported=preview_axis(share_json(recorded.axis,'Original'))
        self.assertEqual(imported.axis['timeline']['team'],list(TWO_DETECTIVES))
        lab=dict(team=[dict(slot=i,characterId=r) for i,r in enumerate(TWO_DETECTIVES)],
                 steps=[dict(slot=0,startTick=0,actionId='1002_123_SelfSkill')])
        self.assertEqual(preview_axis(json.dumps(lab)).axis['timeline']['team'],list(TWO_DETECTIVES))
        with TemporaryDirectory() as folder:
            pol=Policies(folder)
            data=dict(roles={'1001':dict(script='E'),'1002':dict(script='Q')})
            self.assertIsNone(pol.import_axis('Both',data))
            driver=Director(pol.plan(),Mock(snapshot=lambda:[]),Mock())
            self.addCleanup(driver.reset)
            with patch('rotation_driver.read_team',return_value=TWO_DETECTIVES):
                self.assertFalse(driver.match(None,1,fresh=True))
                self.assertTrue(driver.match(None,2,fresh=True))
            with patch('rotation_driver.read_team',return_value=CONFLICT):
                for t in (3,4,5):
                    self.assertFalse(driver.match(None,t,fresh=True))
                    self.assertIsNone(driver.rotation)
            self.assertEqual(pol.saved_axis('Both')['roles'],data['roles'])


class Templates(TestCase):
    def test_starters_follow_role_ids_after_slot_changes_and_return_to_first(self):
        for _,team in (*TEAMS.values(),('custom',TEAM)):
            with self.subTest(team=team), TemporaryDirectory() as folder:
                policies=Policies(folder)
                data=preview_axis(share_json(starter(team),'First')).axis
                self.assertIsNone(policies.import_axis('First',data))
                plan=parse_plan(Policies(folder).plan())
                self.assertFalse(plan['auto_execute'])
                roster=team[1:]+team[:1]
                rows={rid:row['script'] for rid,row in plan['policies'].items()}
                player=ComboAxis(roster,rows,plan['entry'],plan['opener']).configure(roster,plan)
                self.assertFalse(player.errors)
                slot=1
                actions=[]
                for tick in range(500):
                    now=tick*.05
                    move=player.observe(now,slot,True,True)
                    if not move or move=='idle':continue
                    actions.append((now,roster[slot-1],move))
                    player.sent(now,move)
                    if move.isdigit():slot=int(move)
                    if len(actions)==30:break
                self.assertEqual([rid for _,rid,m in actions if m=='E'],[*team,team[0]])
                self.assertEqual([rid for _,rid,m in actions if m=='Q'],list(team))
                self.assertEqual([m for _,_,m in actions if m.isdigit()],['4','1','2','3','4'])
                for n,rid in enumerate(team):
                    steps=actions[1+7*n:8+7*n]
                    self.assertEqual([m for _,_,m in steps[2:6]],['trial_mdown','trial_mup']*2)
                    self.assertGreaterEqual(steps[-1][0]-steps[1][0],1.2)

    def test_no_lit_skill_still_taps_twice_then_switches(self):
        data=starter(TEAM)
        player=ComboAxis(TEAM,{k:v['script'] for k,v in data['roles'].items()},data['entry'])
        moves=[]
        for tick in range(48):
            now=tick*.05
            key=player.observe(now,1,False,False)
            if not key or key=='idle':continue
            moves.append(key)
            player.sent(now,key)
            if key.isdigit():break
        self.assertEqual(moves,['trial_mdown','trial_mup']*2+['2'])

    def test_party_validation(self):
        for bad in (TEAM[:3],TEAM+('1014',),TEAM[:3]+('1002',),
                    TEAM[:3]+('1001',),TEAM[:3]+('9999',),TEAM[:3]+(1014,)):
            with self.subTest(team=bad), self.assertRaises(ValueError):starter(bad)

    def test_share_preserves_timeline_dodge_and_only_exports_rotation_fields(self):
        axis=dict(version=3,entry='E,dodge,switch(3),Q',opener=1,roles={},
                  timeline=dict(team=list(TEAM),ticks=[0,0,4,10,13],repeat=True,secret='private'),
                  name='wrong',folder='private',settings={'token':'private'})
        text=share_json(axis,'Party')
        self.assertNotIn('private',text)
        imported=preview_axis(text)
        self.assertEqual(imported.axis['name'],'Party')
        self.assertEqual(imported.axis['entry'],axis['entry'])
        self.assertEqual(imported.axis['timeline'],dict(team=list(TEAM),ticks=[0,0,4,10,13],repeat=True))

    def test_normal_and_fallback_share_without_extra_fields(self):
        data=starter(TEAM)
        data['roles']['1002']['private']='private'
        data['fallback']='l_click'
        text=share_json(data,'Copy')
        self.assertNotIn('private',text)
        self.assertEqual(preview_axis(text).axis['fallback'],'l_click')
        for bad in ('../other','active',''):
            with self.assertRaises(ValueError):share_json(data,bad)
        with patch('axis_import.MAX_SOURCE',50), self.assertRaises(ValueError):
            share_json(data,'Large')


class WorkshopWidgets(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.page=AxisPage(Policies(folder))
        self.page.policy_watch.stop()
        self.addCleanup(self.close_widget,self.page)
        self.policies=self.page.policies

    @staticmethod
    def close_widget(widget):
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(widget,QEvent.DeferredDelete)

    def dialog(self):
        dlg=AxisWorkshopDialog(self.page)
        self.addCleanup(self.close_widget,dlg)
        return dlg

    def saved(self,name='Test'):
        self.assertIsNone(self.policies.import_axis(name,starter(TEAM)))
        self.page._poll_policy_file()
        return self.policies.path

    def test_new_party_save_reload_and_copy_preserve_other_files(self):
        original=self.saved()
        content=original.read_bytes()
        clip=Mock()
        def choose(dlg):
            dlg.name.setText('Custom')
            for pick,rid in zip(dlg.roles,TEAM):
                pick.setCurrentIndex(pick.findData(rid))
            self.assertEqual(dlg.name.text(),'Custom')
            self.assertTrue(dlg.confirm.isEnabled(),dlg.status.text())
            dlg.copy_button.click()
            clip.setText.assert_called_once()
            self.assertEqual(self.policies.active_name(),'Test')
            self.assertFalse((original.parent/'Custom.json').exists())
            return QDialog.Accepted
        with patch.object(AxisWorkshopDialog,'exec',choose), patch.object(QApplication,'clipboard',return_value=clip):
            self.page.workshop_button.click()
        self.assertEqual(self.policies.active_name(),'Custom')
        self.assertEqual(original.read_bytes(),content)
        shared=clip.setText.call_args.args[0]
        self.assertEqual(preview_axis(shared).axis,dict(starter(TEAM),name='Custom'))
        self.assertEqual(Policies(self.policies.folder).entry,'switch(1002)')
        self.assertEqual(self.page.axis_select.currentData(),'Custom')

    def test_copy_saved_uses_existing_clipboard_import_and_cancel_has_no_effect(self):
        path=self.saved('Team A')
        clip=Mock()
        def browse(dlg):
            dlg.search.setText('Team 1002')
            self.assertEqual(dlg.saved_name,'Team A')
            self.assertTrue(dlg.name.isReadOnly())
            dlg.copy_button.click()
            return QDialog.Rejected
        def receive(dlg):
            self.assertEqual(dlg.name.text(),'Team A')
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.name.setText('Team B')
            self.assertTrue(dlg.confirm.isEnabled())
            return QDialog.Accepted
        with patch.object(QApplication,'clipboard',return_value=clip):
            with patch.object(AxisWorkshopDialog,'exec',browse):
                self.page.workshop_button.click()
            clip.text.assert_not_called()
            self.assertEqual(self.policies.axis_names(),['Team A'])
            clip.text.return_value=clip.setText.call_args.args[0]
            with patch.object(AxisImportDialog,'exec',receive):
                self.page.clipboard_button.click()
        self.assertEqual(self.policies.active_name(),'Team B')
        self.assertEqual(self.policies.saved_axis('Team B')['roles'],json.loads(path.read_bytes())['roles'])

    def test_search_empty_and_invalid_team_invalidate_previous_preview(self):
        dlg=self.dialog()
        dlg.search.setText('1001 1509 1013')
        self.assertEqual(dlg.roles[2].currentData(),'1013')
        dlg.roles[2].setCurrentIndex(dlg.roles[2].findData('1002'))
        self.assertIsNone(dlg.preview)
        self.assertFalse(dlg.confirm.isEnabled())
        self.assertFalse(dlg.copy_button.isEnabled())
        dlg.roles[2].setCurrentIndex(dlg.roles[2].findData('1013'))
        self.assertTrue(dlg.confirm.isEnabled())
        dlg.search.setText('no results')
        self.assertIsNone(dlg.preview)
        self.assertEqual(dlg.details.toPlainText(),'')
        self.assertFalse(dlg.confirm.isEnabled())
        dlg.search.clear()
        self.assertTrue(dlg.confirm.isEnabled())

    def test_workshop_requires_opt_in_for_each_long_e_rotation_and_revision(self):
        from tests.test_workshop_client import _make_sp1, _sample_lab_dict
        sp1=_make_sp1(_sample_lab_dict(long_e=True))
        entry=wc.parse_entry(dict(id='held',title='E sample',sp1=sp1,
                             roles=['1501','1502','1503','1504'],sha256=wc.canonical_sha256(sp1)))
        dlg=self.dialog()
        with patch.object(wc.WorkshopClient,'fetch_index',return_value=([entry],'加载完成')):
            dlg._load_online()
            dlg.list.setCurrentRow(len(dlg.items)-1)
            self.assertFalse(dlg.include_long_skill.isHidden())
            self.assertFalse(dlg.include_long_skill.isChecked())
            self.assertFalse(dlg.confirm.isEnabled())
            self.assertFalse(dlg.copy_button.isEnabled())
            self.assertIn('1',dlg.status.text())
            dlg.include_long_skill.setChecked(True)
            self.assertTrue(dlg.confirm.isEnabled())
            self.assertIn('holdE(1)',dlg.preview.axis['entry'])
            self.assertIn('1.8',dlg.details.toPlainText())
            dlg._load_online()
            self.assertFalse(dlg.include_long_skill.isChecked())
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.list.setCurrentRow(0)
            self.assertTrue(dlg.include_long_skill.isHidden())
            self.assertTrue(dlg.confirm.isEnabled())

    def test_online_workshop_uses_default_mirrors_cache_and_previews(self):
        payload=starter(TEAM)
        entry=wc.parse_entry({
            'id':'online-demo','title':'在线演示轴','author':'tester',
            'roles':list(TEAM),'tags':['在线'],'version':'1.2.0',
            'sha256':wc.canonical_sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':'))),
            'source_type':'native','payload':payload,
        })
        seen={}
        class FakeClient:
            def __init__(self,*,mirrors=None,cache_path=None,timeout_s=8.,fetcher=None):
                seen.setdefault('mirrors',mirrors)
                seen.setdefault('cache_path',cache_path)
            def fetch_index(self,*,allow_cache_fallback=True):
                return [entry],'在线工坊已更新（1 套）'
            def resolve_preview(self,item,*,include_execution=False,include_long_skill=False):
                return preview_axis(json.dumps(item.payload,ensure_ascii=False))
        dlg=self.dialog()
        with patch.object(wc,'WorkshopClient',FakeClient):
            dlg._load_online()
            self.assertIn('在线工坊已更新',dlg.status.text())
            self.assertEqual(seen['mirrors'],wc.DEFAULT_MIRRORS)
            self.assertEqual(seen['cache_path'],self.policies.folder/'workshop_cache.json')
            row=next(i for i,item in enumerate(dlg.items) if item[3] is not None)
            dlg.list.setCurrentRow(row)
            self.assertTrue(dlg.preview)
            self.assertIn('在线工坊',dlg.heading.text())
            self.assertTrue(dlg.confirm.isEnabled())
            self.assertEqual(dlg.name.text(),'在线演示轴')
        with TemporaryDirectory() as root:
            runtime=Path(root)/'runtime'
            runtime.mkdir()
            self.assertEqual(workshop_cache_path(SimpleNamespace(folder=runtime/'automation')),
                             runtime/'workshop_cache.json')

    def test_online_refresh_updates_in_place_and_removes_the_selected_item(self):
        saved=self.saved('Local')
        before=saved.read_bytes()
        dlg=self.dialog()
        def item(key,title,version,entry):
            data=dict(starter(TEAM),name=title,entry=entry)
            return wc.parse_entry(dict(id=key,title=title,roles=list(TEAM),version=version,payload=data))
        a=item('a','Old','1.0.1','Q')
        b=item('b','Other','1.0.1','E')
        new=item('a','New','1.0.2','E,Q')
        local=dlg.items.copy()
        dlg.name.setText('Draft')
        with patch.object(wc.WorkshopClient,'fetch_index',
                          side_effect=[([a],'one'),([b,new],'two'),([b],'three'),([],'empty')]):
            dlg._load_online()
            self.assertEqual(dlg.name.text(),'Draft')
            dlg.list.setCurrentRow(len(local))
            self.assertEqual(dlg.preview.axis['entry'],'Q')
            dlg._load_online()
            self.assertEqual(dlg.current_online,new)
            self.assertEqual(dlg.name.text(),'New')
            self.assertIn('1.0.2',dlg.summary.text())
            self.assertEqual(dlg.preview.axis['entry'],'E,Q')
            self.assertTrue(dlg.confirm.isEnabled(),dlg.status.text())
            dlg._load_online()
            self.assertEqual(dlg.list.currentRow(),-1)
            self.assertIsNone(dlg.preview)
            self.assertFalse(dlg.confirm.isEnabled())
            self.assertFalse(dlg.copy_button.isEnabled())
            self.assertEqual(dlg.online_entries,{'b':b})
            self.assertEqual(dlg.list.count(),len(local)+1)
            dlg.search.setText('Other')
            self.assertEqual(dlg.current_online,b)
            dlg._load_online()
            self.assertIsNone(dlg.current_online)
            self.assertEqual(dlg.items,local)
        self.assertEqual(saved.read_bytes(),before)

    def test_saved_selection_is_checked_against_the_preview(self):
        path=self.saved('First')
        self.saved('Second')
        before=self.policies.active_path.read_bytes()
        def change(dlg):
            dlg.search.setText('first')
            self.assertEqual(dlg.saved_name,'First')
            path.write_text(share_json(dict(starter(TEAM),entry='Q'),'First'),encoding='utf8')
            return QDialog.Accepted
        with patch.object(AxisWorkshopDialog,'exec',change):
            self.page.workshop_button.click()
        self.assertEqual(self.policies.active_path.read_bytes(),before)
        self.assertEqual(self.policies.name,'Second')
        self.assertIn(i18n.t('当前轴已变化，请重新预览'),self.page.axis_status.text())
        def select(dlg):
            dlg.search.setText('first')
            self.assertEqual(dlg.preview.axis['entry'],'Q')
            return QDialog.Accepted
        with patch.object(AxisWorkshopDialog,'exec',select):
            self.page.workshop_button.click()
        self.assertEqual(self.policies.name,'First')
        self.assertEqual(self.page.policy_entry.text(),'Q')
        self.assertEqual(self.policies.axis_names(),['First','Second'])

    def test_broken_file_does_not_block_other_items_or_allow_sharing(self):
        path=self.saved()
        path.with_name('Broken.json').write_bytes(b'{"version":3,"roles":{},"roles":{}}')
        dlg=self.dialog()
        dlg.search.setText('broken')
        self.assertIsNone(dlg.preview)
        self.assertFalse(dlg.copy_button.isEnabled())
        self.assertTrue(dlg.status.text())
        dlg.search.setText('test')
        self.assertTrue(dlg.confirm.isEnabled())
        self.assertEqual(self.policies.name,'Test')

    def test_no_clipboard_or_save_on_browse_and_no_draft_loss(self):
        path=self.saved()
        with patch.object(QApplication,'clipboard') as clip:
            dlg=self.dialog()
            dlg.name.setText('Test')
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.reject()
            clip.assert_not_called()
        data=path.read_bytes()
        self.policies.set_entry('E')
        with patch.object(AxisWorkshopDialog,'exec') as execute:
            self.page.workshop_button.click()
            execute.assert_not_called()
        self.assertEqual(path.read_bytes(),data)
        self.assertTrue(self.policies.dirty)
