"""Offline import and playback tests. No production share, game, or network."""
import base64
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QDialog

import i18n
from axis_import import LAB_PATH, MAX_JSON, MAX_SOURCE, preview_axis, read_source
from axis_page import AxisImportDialog, AxisPage
from combo_axis import ComboAxis
from role_policy import Policies, parse_plan
from rotation_driver import Director

TEAM = ['1004', '1011', '1003', '1507']
SITE = 'https://www.bilibili.com' + LAB_PATH


def source(*actions, repeat=True):
    steps = [dict(slot=slot, startTick=tick, actionId=f'{TEAM[slot]}_123_{kind}', timeBasis='display')
             for tick, slot, kind in actions or [(0, 2, 'BasicAttack'), (5, 3, 'SelfSkill'), (13, 3, 'Ultimate')]]
    return dict(title='Demo', team=[dict(slot=i, characterId=rid) for i, rid in enumerate(TEAM)],
                steps=steps, rotationSettings=dict(mode='repeatable' if repeat else 'once'))


def share(payload):
    raw = gzip.compress(payload.encode('utf8'), mtime=0)
    return 'SP1-' + base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def preview(data):
    return preview_axis(json.dumps(data))


class LabImport(TestCase):
    def test_lab_link_code_and_json_are_equivalent(self):
        data=source()
        data['team'].reverse()
        raw=json.dumps(data)
        code=share(raw)
        result=preview_axis(raw)
        for text in (code, SITE+'?share='+code, SITE+'?a=1&share='+code+'#part', '\ufeff '+code+'\n'):
            self.assertEqual(preview_axis(text),result)
        axis=result.axis
        self.assertEqual(axis['opener'],3)
        self.assertEqual(axis['entry'],'l_click,switch(4),E,Q')
        self.assertEqual(axis['timeline'],dict(team=TEAM,repeat=True,ticks=[0,0,5,5,13]))
        self.assertEqual(preview(axis).axis,axis)
        self.assertEqual(len(result.lines),4)

    def test_switch_order_repeated_casts_and_unsupported_inputs_are_visible(self):
        rows=source((10,0,'SelfSkill'),(18,0,'flash_SelfSkill'),(24,2,'ChainSkill'),
                    (34,2,'ChargeAttack'),(47,1,'AssistantAttack'),(47,1,'Execution'),repeat=False)
        result=preview(rows)
        self.assertEqual(result.axis['entry'],'E,holdE(.06),switch(3),l_hold(1.3)')
        self.assertFalse(result.axis['timeline']['repeat'])
        self.assertEqual(result.axis['timeline']['ticks'],[0,0,8,14,24])
        self.assertEqual(len(result.lines),7)
        self.assertEqual(sum(i18n.t('不额外按键') in s for s in result.lines),2)
        self.assertTrue(any('0.06' in s for s in result.notes))
        self.assertEqual(preview(source((0,1,'ChargeAttack'),(59,1,'BasicAttack'))).axis['entry'],
                         'l_hold(2),l_click')

    def test_lab_dodge_without_skill_number_keeps_the_following_skill(self):
        data=source(*[(i,0,'BasicAttack') for i in range(42)],(327,0,'SelfSkill'),
                    (337,0,'ChargeAttack'),(362,0,'dodge'),(366,0,'SelfSkill'))
        data['team'][0]['characterId']='1001'
        for row in data['steps']:
            row['actionId']=row['actionId'].replace(TEAM[0]+'_','1001_',1)
        data['steps'][44]['actionId']='1001_dodge'
        raw=json.dumps(data)
        code=share(raw)
        result=preview_axis(SITE+'?share='+code,include_execution=True)
        self.assertEqual(result,preview_axis(code))
        self.assertEqual(result,preview_axis(raw))
        self.assertEqual(len(result.lines),47)
        self.assertIn('36.2s',result.lines[45])
        self.assertIn('dodge',result.lines[45])
        self.assertTrue(result.axis['entry'].endswith('E,l_hold(2),dodge,holdE(.06)'))
        self.assertEqual(result.axis['timeline']['ticks'][-4:],[327,337,362,366])
        self.assertEqual(preview(result.axis).axis,result.axis)

    def test_dodge_identity_timing_and_timeline_commands_are_strict(self):
        data=source((4,0,'SelfSkill'),(6,1,'dodge'))
        row=data['steps'][1]
        row['actionId']=TEAM[1]+'_dodge'
        axis=preview(data).axis
        self.assertEqual(axis['entry'],'E,switch(2),dodge')
        self.assertEqual(axis['timeline']['ticks'],[0,0,2,2])
        for bad in [TEAM[0]+'_dodge','dodge',TEAM[1]+'_123_dodge',TEAM[1]+'_dodge_extra',
                    TEAM[1]+'_dodge(2)',TEAM[1]+'_dodge\n',TEAM[1]+'_dodge,switch(4)']:
            with self.subTest(action=bad),self.assertRaises(ValueError):
                preview(dict(data,steps=[data['steps'][0],dict(row,actionId=bad)]))
        for change in [dict(slot=True),dict(startTick=1),dict(timeBasis='internal')]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                preview(dict(data,steps=[data['steps'][0],dict(row,**change)]))
        for bad in ['jump','arc','keydown(SHIFT)','F(1)','switch(5)','switch(1,2)','dodge(1)']:
            with self.subTest(command=bad),self.assertRaises(ValueError):
                preview(dict(axis,entry='E,switch(2),'+bad))
        with self.assertRaisesRegex(ValueError,TEAM[1]+'_unmapped'):
            preview(dict(data,steps=[dict(row,actionId=TEAM[1]+'_unmapped')]))

    def test_execution_requires_opt_in_and_correct_actor(self):
        data=source((0,0,'SelfSkill'),(7,0,'Execution'),(10,1,'Execution'),(11,0,'AssistantAttack'))
        self.assertEqual(preview_axis(json.dumps(data)).axis['entry'],'E')
        active=preview_axis(json.dumps(data),include_execution=True)
        self.assertEqual(active.axis['entry'],'E,execute')
        self.assertEqual(active.axis['timeline']['ticks'],[0,0,7])
        self.assertEqual(preview(active.axis).axis,active.axis)
        self.assertEqual(preview_axis(json.dumps(data),include_execution=1).axis['entry'],'E')

    def test_requires_real_lab_host_path_and_unambiguous_parameter(self):
        code=share(json.dumps(source()))
        for bad in (SITE, 'http://www.bilibili.com'+LAB_PATH+'?share='+code,
                    'https://www.bilibili.com@localhost'+LAB_PATH+'?share='+code,
                    'https://www.bilibili.com/other?share='+code,
                    SITE+'?share='+code+'&share='+code, SITE+'?share=&share='+code,
                    SITE+'?'+'&'.join(['x=1']*40)+'&share='+code, 'file:///tmp/demo.json'):
            with self.subTest(value=bad[:60]),self.assertRaises(ValueError):preview_axis(bad)

    def test_corrupt_and_oversized_inputs_are_rejected(self):
        valid=share(json.dumps(source()))
        for text in ('', 'SP1-==', 'SP1-xxx', 'SP1-abc#', valid[:-11], valid+'xyz',
                     'x'*(MAX_SOURCE+1), share('{"a":"'+'x'*MAX_JSON+'"}'),
                     '{"roles":{},"roles":{},"entry":"E"}', '{"roles":', '[1]'):
            with self.subTest(size=len(text)),self.assertRaises(ValueError):preview_axis(text)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'demo.txt'
            path.write_text(valid,encoding='utf-8-sig')
            self.assertEqual(read_source(path),valid)
            for payload in (b'x'*(MAX_SOURCE+1),b'\xff\xff'):
                path.write_bytes(payload)
                with self.assertRaises(ValueError):read_source(path)

    def test_invalid_team_and_event_identity_never_guess_a_slot(self):
        for changes in (dict(slot=True),dict(slot=2),dict(characterId='9999'),dict(characterId=TEAM[1])):
            data=source()
            data['team'][0].update(changes)
            with self.assertRaises(ValueError):preview(data)
        for changes in (dict(slot=1),dict(slot=-1),dict(startTick=-1),dict(startTick=True),
                        dict(startTick=6001),dict(timeBasis='internal'),dict(actionId='1507_1_unknown'),
                        dict(actionId='1507_1_long_SelfSkill'),dict(actionId='1507_switch(1)_BasicAttack')):
            data=source()
            data['steps'][1].update(changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):preview(data)
        data=source()
        data['steps'].reverse()
        with self.assertRaises(ValueError):preview(data)
        with self.assertRaises(ValueError):preview(source((0,1,'Execution')))
        long_axis=source(*[(n,0,'BasicAttack') for n in range(320)])
        long_axis['steps'][-1]['actionId']='1004_123_unknown'
        with self.assertRaises(ValueError):preview(long_axis)

    def test_native_fallback_only_axis_previews_the_actual_actions(self):
        script='E, l_click, switch(5)'
        result=preview(dict(version=3,roles={},fallback=script))
        self.assertEqual(result.axis['fallback'],script)
        self.assertTrue(any(script in line for line in result.lines))
        with self.assertRaises(ValueError):
            preview(dict(version=3,roles={},fallback='F(5)'))

    def test_native_scripts_and_metadata_are_validated(self):
        simple=preview(dict(version=3,roles={TEAM[0]:dict(script='E,Q')},extra='ignored')).axis
        self.assertEqual(simple['roles'][TEAM[0]]['script'],'E,Q')
        self.assertNotIn('extra',simple)
        for change in (dict(version=9),dict(opener=True),dict(entry=None),dict(entry='import os'),
                       dict(roles={'9999':dict(script='E')}),dict(roles={TEAM[0]:dict(script='eval(1)')})):
            with self.assertRaises(ValueError):preview(dict(simple,**change))
        for change in (dict(team=TEAM[:-1]),dict(team=TEAM[:2]*2),dict(repeat='yes'),
                       dict(ticks=[0]),dict(ticks=[0,0,14,5,5]),dict(ticks=[0,False,5,5,13])):
            axis=preview(source()).axis
            axis['timeline'].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):preview(axis)


class ImportedPolicy(TestCase):
    def setUp(self):
        self.folder=self.enterContext(TemporaryDirectory())
        self.pol=Policies(self.folder)
        self.axis=preview(source()).axis

    def test_round_trip_and_edit_conversion(self):
        self.assertIsNone(self.pol.import_axis('Demo',self.axis))
        path=self.pol.path
        self.assertEqual(json.loads(path.read_text('utf8')),self.axis)
        reopened=Policies(self.folder)
        self.assertEqual(reopened.timeline,self.axis['timeline'])
        self.assertEqual(parse_plan(reopened.plan())['timeline'],reopened.timeline)
        self.assertIsNone(reopened.set_entry('Q'))
        self.assertIsNone(reopened.timeline)
        self.assertEqual(reopened.plan()['timeline'],self.axis['timeline'])
        self.assertTrue(reopened.save())
        self.assertNotIn('timeline',json.loads(path.read_text('utf8')))
        self.assertEqual(Policies(self.folder).entry,'Q')

    def test_rejects_duplicate_racing_or_invalid_files_and_dirty_editor(self):
        for bad in ('../unexpected','CON','A:B',''):
            self.assertTrue(self.pol.import_axis(bad,self.axis))
        self.assertTrue(self.pol.import_axis('invalid',dict(self.axis,entry='eval(0)')))
        self.assertFalse((self.pol.axes_dir/'invalid.json').exists())
        self.assertIsNone(self.pol.import_axis('demo',self.axis))
        before=self.pol.path.read_bytes()
        self.assertTrue(self.pol.import_axis('DEMO',self.axis))
        with patch.object(self.pol,'_exists',return_value=False):
            self.assertTrue(self.pol.import_axis('demo',dict(version=3,roles={},entry='Q')))
        self.assertEqual(before,self.pol.path.read_bytes())
        self.assertFalse(list(self.pol.axes_dir.glob('*.tmp')))
        self.pol.set_entry('Q')
        self.assertTrue(self.pol.import_axis('other',self.axis))
        self.assertTrue(self.pol.dirty)
        self.assertEqual(self.pol.entry,'Q')
        self.assertEqual(self.pol.name,'demo')

    def test_save_as_preserves_the_original_timeline_and_drops_edited_metadata(self):
        self.assertIsNone(self.pol.import_axis('Original',self.axis))
        self.assertIsNone(self.pol.duplicate('Copy'))
        self.assertEqual(self.pol.timeline,self.axis['timeline'])
        self.assertIsNone(self.pol.set_entry('Q'))
        self.assertIsNone(self.pol.duplicate('Edited'))
        self.assertIsNone(self.pol.timeline)
        self.assertEqual(self.pol.entry,'Q')
        self.assertIsNone(self.pol.select('Original'))
        self.assertEqual(self.pol.timeline,self.axis['timeline'])

    def test_malformed_timeline_cannot_fall_back_to_unrestricted_entry(self):
        self.assertIsNone(self.pol.import_axis('demo',self.axis))
        plan=self.pol.plan()
        plan['policies'][TEAM[1]]['script']='E'
        with self.assertRaises(ValueError):parse_plan(plan)
        data=json.loads(self.pol.path.read_text('utf8'))
        data['timeline']['ticks']=[0]
        self.pol.path.write_text(json.dumps(data),encoding='utf8')
        p=Policies(self.folder)
        self.assertTrue(p.issue)
        self.assertFalse(p.plan()['entry'])

    def test_driver_requires_the_four_slots_in_exact_order(self):
        self.assertIsNone(self.pol.import_axis('demo',self.axis))
        director=Director(self.pol.plan(),Mock(snapshot=lambda:[]),Mock())
        with patch('rotation_driver.read_team',return_value=tuple(reversed(TEAM))):
            self.assertFalse(director.match(None,0,fresh=True))
            self.assertFalse(director.match(None,1,fresh=True))
        with patch('rotation_driver.read_team',return_value=tuple(TEAM)):
            self.assertFalse(director.match(None,2,fresh=True))
            self.assertTrue(director.match(None,3,fresh=True))
        self.assertEqual(director.rotation.timeline['team'],TEAM)
        with patch('rotation_driver.read_team',return_value=tuple(reversed(TEAM))):
            self.assertFalse(director.match(None,4,fresh=True))

    def play(self,axis,frames=500):
        self.assertIsNone(self.pol.import_axis('Demo',axis))
        plan=parse_plan(self.pol.plan())
        player=ComboAxis(TEAM,{},plan['entry'],plan['opener']).configure(TEAM,plan)
        actions=[]
        slot=1
        for i in range(frames):
            now=i*.05
            move=player.observe(now,slot,True,True)
            if move and move!='idle':
                actions.append((now,slot,move))
                player.sent(now,move)
                if move.isdigit():slot=int(move)
            if player.rounds==2 or player.entry_done:break
        return player,actions

    def test_long_share_keeps_last_action_and_repeats_from_the_start(self):
        data=source(*[(n,0,'BasicAttack') for n in range(320)],(320,0,'Ultimate'))
        axis=preview_axis(SITE+'?share='+share(json.dumps(data))).axis
        self.assertEqual(axis['entry'],'l_click,'*320+'Q')
        self.assertEqual(axis['timeline']['ticks'],[0,*range(321)])
        player,actions=self.play(axis,frames=5000)
        self.assertEqual(player.rounds,2)
        self.assertEqual([move for _,_,move in actions],
                         (['trial_mdown','trial_mup']*320+['Q'])*2)

    def test_dodge_releases_once_each_round_and_preserves_the_next_tick(self):
        data=source((337,0,'ChargeAttack'),(362,0,'dodge'),(366,0,'SelfSkill'))
        data['steps'][1]['actionId']=TEAM[0]+'_dodge'
        player,actions=self.play(preview(data).axis)
        self.assertEqual(player.rounds,2)
        self.assertEqual([m for _,_,m in actions],
                         ['trial_mdown','trial_mup','trial_down:SHIFT','trial_up:SHIFT','E']*2)
        for offset in (0,5):
            gap=actions[offset+4][0]-actions[offset+2][0]
            self.assertGreaterEqual(gap,.399)
            self.assertLess(gap,.46)
        self.assertFalse(player.held)

    def test_dodge_does_not_erase_a_previous_skill_delay(self):
        data=source((0,0,'SelfSkill'),(1,0,'dodge'),(2,0,'Ultimate'),repeat=False)
        data['steps'][1]['actionId']=TEAM[0]+'_dodge'
        player,actions=self.play(preview(data).axis)
        self.assertTrue(player.entry_done)
        self.assertEqual([m for _,_,m in actions],['E','trial_down:SHIFT','trial_up:SHIFT','Q'])
        self.assertGreaterEqual(actions[-1][0]-actions[0][0],.55)
        self.assertLess(actions[-1][0]-actions[0][0],.65)

    def test_simple_timeline_repeats_and_respects_relative_gaps(self):
        player,actions=self.play(self.axis)
        self.assertEqual(player.rounds,2)
        expected=['3','trial_mdown','trial_mup','4','E','Q']
        self.assertEqual([m for _,_,m in actions],expected*2)
        for offset in (0,6):
            self.assertGreaterEqual(actions[offset+5][0]-actions[offset+4][0],.799)
            self.assertEqual(actions[offset+4][1],4)

    def test_same_slot_at_loop_boundary_still_casts_each_time(self):
        player,actions=self.play(preview(source((0,0,'SelfSkill'))).axis)
        self.assertEqual(player.rounds,2)
        self.assertEqual([a[2] for a in actions],['E','E'])

    def test_single_execution_finishes(self):
        player,actions=self.play(preview(source(repeat=False)).axis)
        self.assertTrue(player.entry_done)
        self.assertEqual([a[2] for a in actions].count('Q'),1)


class ImportWidgets(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        folder=self.enterContext(TemporaryDirectory())
        self.page=AxisPage(Policies(folder))
        self.page.policy_watch.stop()
        self.addCleanup(self.close_widget,self.page)

    @staticmethod
    def close_widget(widget):
        widget.close()
        widget.deleteLater()
        QApplication.sendPostedEvents(widget,QEvent.DeferredDelete)

    def test_preview_is_read_only_and_input_change_invalidates_it(self):
        dlg=AxisImportDialog(self.page)
        self.addCleanup(self.close_widget,dlg)
        before=self.page.policies.name
        dlg.source.setPlainText(SITE+'?share='+share(json.dumps(source())))
        dlg.decode()
        self.assertTrue(dlg.confirm.isEnabled())
        self.assertTrue(dlg.details.isReadOnly())
        self.assertIn('switch(4)',dlg.details.toPlainText())
        self.assertEqual(self.page.policies.name,before)
        self.assertNotIn('Demo',self.page.policies.axis_names())
        dlg.name.setText('../forbidden')
        self.assertFalse(dlg.confirm.isEnabled())
        dlg.source.setPlainText('SP1-broken')
        self.assertFalse(dlg.confirm.isEnabled())
        self.assertIsNone(dlg.preview)
        dlg.decode()
        self.assertTrue(dlg.status.text())
        self.assertFalse(dlg.confirm.isEnabled())

    def test_confirm_saves_active_axis_and_offers_readable_rows(self):
        def accept(dlg):
            dlg.source.setPlainText(json.dumps(source()))
            dlg.decode()
            return QDialog.Accepted
        with patch.object(AxisImportDialog,'exec',accept):self.page._import_axis()
        self.assertEqual(self.page.axis_select.currentData(),'Demo')
        self.assertEqual(self.page.policies.name,'Demo')
        self.assertEqual(self.page.policy_entry.text(),'l_click,switch(4),E,Q')
        self.page.resize(975,620)
        self.page.show()
        self.app.processEvents()
        self.assertGreater(self.page.area.verticalScrollBar().maximum(),0)
        self.assertTrue(all(widget.height()>=32 for widget,_ in self.page.policy_rows.values()))
        self.assertFalse(self.page.axis_hint.isHidden())
        self.page.policies.set_entry('Q')
        with patch.object(AxisImportDialog,'exec') as execute:self.page._import_axis()
        execute.assert_not_called()

    def test_long_entry_role_and_fallback_survive_editor_save_and_reload(self):
        page=self.page
        role=TEAM[0]
        prefix='l_click,'*4200  # longer than Qt's default for a single-line editor
        fields=(page.policy_entry,page.policy_rows[role][0],page.policy_fallback)
        scripts=[prefix+last for last in ('Q','E','jump')]
        for field,script in zip(fields,scripts):
            field.setText(script)
            self.assertEqual(field.text(),script)
        page._save_policies()
        loaded=Policies(page.policies.folder)
        plan=parse_plan(loaded.plan())
        self.assertEqual([plan['entry'],plan['policies'][role]['script'],plan['fallback']],scripts)
        saved=loaded.path.read_bytes()
        page.policy_entry.setText(prefix+'invalid')
        page._save_policies()
        self.assertEqual(loaded.path.read_bytes(),saved)
        page._fill_policy_widgets()
        self.assertEqual([field.text() for field in fields],scripts)

    def test_clipboard_long_e_requires_opt_in_and_fresh_preview(self):
        doc=source()
        doc['steps'][1]['actionId']='1507_123_long_SelfSkill'
        code=share(json.dumps(doc))
        def accept(dlg):
            self.assertEqual(dlg.source.toPlainText(),code)
            self.assertFalse(dlg.include_long_skill.isChecked())
            self.assertIn('第 2 步',dlg.status.text())
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.include_long_skill.setChecked(True)
            self.assertFalse(dlg.confirm.isEnabled())
            dlg.decode()
            self.assertTrue(dlg.confirm.isEnabled(),dlg.status.text())
            self.assertIn('holdE(0.8)',dlg.details.toPlainText())
            self.assertIn('1.8',dlg.notes.toPlainText())
            dlg.include_long_skill.setChecked(False)
            self.assertFalse(dlg.confirm.isEnabled())
            self.assertIsNone(dlg.preview)
            dlg.include_long_skill.setChecked(True)
            dlg.decode()
            return QDialog.Accepted
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec',accept):
            qt.clipboard.return_value.text.return_value=code
            self.page.clipboard_button.click()
            qt.clipboard.return_value.text.assert_called_once_with()
        saved=json.loads(self.page.policies.path.read_text('utf8'))
        self.assertEqual(saved,preview_axis(code,include_long_skill=True).axis)

    def test_long_e_before_an_invalid_action_cannot_expose_clipboard(self):
        doc=source()
        doc['steps'][1]['actionId']='1507_123_long_SelfSkill'
        doc['steps'][2]['actionId']='1507_123_Unknown'
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec') as ask:
            qt.clipboard.return_value.text.return_value=share(json.dumps(doc))
            self.page.clipboard_button.click()
            ask.assert_not_called()
        self.assertEqual(self.page.policies.axis_names(),[])

    def test_clipboard_button_reads_once_and_commits_the_previewed_share(self):
        link=SITE+'?share='+share(json.dumps(source()))
        other=share(json.dumps(dict(source(),title='Changed')))
        pol=self.page.policies
        with patch('axis_page.QApplication') as qt:
            clipboard=qt.clipboard.return_value
            clipboard.text.return_value=link
            def accept(dlg):
                self.assertEqual(dlg.source.toPlainText(),link)
                self.assertTrue(dlg.confirm.isEnabled())
                self.assertIn('switch(4)',dlg.details.toPlainText())
                self.assertTrue(dlg.notes.toPlainText())
                self.assertEqual(pol.axis_names(),[])
                self.assertFalse(pol.active_path.exists())
                clipboard.text.return_value=other
                return QDialog.Accepted
            with patch.object(AxisImportDialog,'exec',accept):
                self.page.clipboard_button.click()
            clipboard.text.assert_called_once_with()
        self.assertEqual(pol.name,'Demo')
        self.assertEqual(self.page.axis_select.currentData(),'Demo')
        self.assertEqual(pol.axis_names(),['Demo'])
        self.assertEqual(json.loads(pol.path.read_text('utf8')),preview_axis(link).axis)
        self.assertEqual(Policies(pol.folder).timeline,preview_axis(link).axis['timeline'])

    def test_cancel_clipboard_preview_and_duplicate_preserve_existing_files(self):
        pol=self.page.policies
        self.assertIsNone(pol.import_axis('Demo',preview(source()).axis))
        self.page._poll_policy_file()
        before={f.name:f.read_bytes() for f in pol.axes_dir.iterdir()}
        code=share(json.dumps(source((0,0,'SelfSkill'),(7,0,'Execution'))))
        reviewed=[]
        def cancel(dlg):
            self.assertIsNotNone(dlg.preview)
            self.assertFalse(dlg.confirm.isEnabled())
            self.assertTrue(dlg.status.text())
            self.assertEqual(dlg.preview.axis['entry'],'E')
            dlg.include_execution.setChecked(True)
            self.assertIsNone(dlg.preview)
            dlg.decode()
            self.assertEqual(dlg.preview.axis['entry'],'E,execute')
            dlg.name.setText('Second')
            self.assertTrue(dlg.confirm.isEnabled())
            reviewed.append(dlg.preview.axis['name'])
            return QDialog.Rejected
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec',cancel):
            qt.clipboard.return_value.text.return_value='  '+code+'\n'
            self.page.clipboard_button.click()
        self.assertEqual(reviewed,['Demo'])
        self.assertEqual(before,{f.name:f.read_bytes() for f in pol.axes_dir.iterdir()})
        self.assertEqual(pol.active_name(),'Demo')

    def test_bad_clipboard_data_is_not_displayed_or_written(self):
        private='private-unrelated-text'
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec') as show:
            for content in ('','   ',private,SITE,SITE+'?share=SP1-corrupt',
                            'https://elsewhere.example/?share='+share(json.dumps(source())),
                            'x'*(MAX_SOURCE+1),OSError('clipboard busy'),RuntimeError('unavailable')):
                with self.subTest(content=str(content)[:15]):
                    self.page.axis_status.clear()
                    qt.clipboard.return_value.text.side_effect=[content]
                    self.page.clipboard_button.click()
                    self.assertTrue(self.page.axis_status.text())
                    self.assertNotIn(private,self.page.axis_status.text())
                    show.assert_not_called()
        self.assertEqual(self.page.policies.axis_names(),[])
        self.assertFalse(self.page.policies.active_path.exists())

    def test_clipboard_json_can_be_renamed_and_language_switch_does_not_read_clipboard(self):
        self.addCleanup(i18n.set_language,i18n.get_language())
        axis=preview(source()).axis
        def rename(dlg):
            self.assertEqual(dlg.preview.axis,axis)
            dlg.name.setText('From JSON')
            return QDialog.Accepted
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec',rename):
            i18n.set_language('en_US')
            self.assertEqual(self.page.clipboard_button.text(),'Import from clipboard')
            qt.clipboard.assert_not_called()
            qt.clipboard.return_value.text.return_value=json.dumps(axis)
            self.page.clipboard_button.click()
            qt.clipboard.return_value.text.assert_called_once_with()
        pol=self.page.policies
        self.assertEqual(pol.active_name(),'From JSON')
        self.assertEqual(json.loads(pol.path.read_text('utf8')),dict(axis,name='From JSON'))

    def test_manual_import_and_unsaved_draft_never_read_clipboard(self):
        with patch('axis_page.QApplication') as qt,patch.object(AxisImportDialog,'exec',return_value=QDialog.Rejected) as show:
            self.page.import_button.click()
            show.assert_called_once()
            self.page.policies.set_entry('Q')
            self.page.clipboard_button.click()
            show.assert_called_once()
            qt.clipboard.assert_not_called()
        self.assertTrue(self.page.policies.dirty)
        self.assertEqual(self.page.policies.entry,'Q')

    def test_external_axis_switch_during_preview_cannot_commit(self):
        def accept(dlg):
            dlg.source.setPlainText(json.dumps(source()))
            dlg.decode()
            other=Policies(self.page.policies.folder)
            self.assertIsNone(other.create('external'))
            return QDialog.Accepted
        with patch.object(AxisImportDialog,'exec',accept):self.page._import_axis()
        self.assertEqual(self.page.policies.name,'external')
        self.assertNotIn('Demo',self.page.policies.axis_names())
