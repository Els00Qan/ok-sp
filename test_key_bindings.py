"""Key binding validation, persistence, actions synchronization and page tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import actions
from key_bindings import (ACTIONS, CATALOG, DEFAULTS, FILE, OPTIONS, KeyBindings,
                          build_maps, key_codes, normalize_key, read_bindings,
                          recover_bindings, validate_binding, validate_bindings)


class KeyBase(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self._scans=dict(actions.SCANS)
        self._virtual=dict(actions.VIRTUAL)
        self.addCleanup(self._restore)

    def _restore(self):
        actions.SCANS.clear()
        actions.SCANS.update(self._scans)
        actions.VIRTUAL.clear()
        actions.VIRTUAL.update(self._virtual)


class Validation(KeyBase):
    def test_key_codes_match_action_defaults(self):
        self.assertEqual(key_codes('F'),(0x21,ord('F')))
        self.assertEqual(key_codes(' f '),(0x21,ord('F')))
        self.assertEqual(key_codes('F2'),(60,0x71))
        self.assertEqual(key_codes('1'),(2,ord('1')))
        self.assertEqual(key_codes('Space'),(57,0x20))
        self.assertEqual(key_codes('Shift'),(42,0x10))
        self.assertEqual(normalize_key('esc'),'Escape')
        with self.assertRaises(ValueError):
            normalize_key('不存在')
        with self.assertRaises(ValueError):
            normalize_key(None)

    def test_rejects_duplicate_motion_and_reserved_keys(self):
        current=dict(DEFAULTS)
        for bad in ('Q','W','A','S','D','Up','Left','F8','F1','Escape','Tab'):
            with self.assertRaises(ValueError):
                validate_binding('F',bad,current)
        self.assertEqual(validate_binding('F','G',current),'G')
        duplicate=dict(DEFAULTS)
        duplicate['dodge']=duplicate['F']
        with self.assertRaises(ValueError):
            validate_bindings(duplicate)
        missing=dict(DEFAULTS)
        del missing['F']
        with self.assertRaises(ValueError):
            validate_bindings(missing)
        self.assertEqual(validate_bindings(DEFAULTS),DEFAULTS)
        scans,virtual=build_maps(DEFAULTS)
        self.assertEqual(scans['Space'],57)
        self.assertEqual(virtual['settings_next'],ord('E'))

    def test_recover_keeps_valid_rows_and_rejects_bad_ones(self):
        out=recover_bindings({'F':'G','settings_prev':'Z','settings_next':'G',
                              'todo':'F8','hotel_card':3,'dodge':'W','extra':'X'})
        self.assertEqual(out['F'],'G')
        self.assertEqual(out['settings_prev'],'Z')
        self.assertEqual(out['settings_next'],'E')
        self.assertEqual(out['todo'],'F2')
        self.assertEqual(out['hotel_card'],'2')
        self.assertEqual(out['dodge'],'Shift')
        self.assertEqual(recover_bindings([]),DEFAULTS)


class Storage(KeyBase):
    def test_init_applies_defaults_and_keeps_fixed_mappings(self):
        kb=KeyBindings(None,self.folder)
        for action,key in DEFAULTS.items():
            scan,vk=CATALOG[key]
            self.assertEqual(actions.SCANS[action],scan)
            self.assertEqual(actions.VIRTUAL[action],vk)
        self.assertEqual(actions.SCANS['walk'],0x11)
        self.assertEqual(actions.VIRTUAL['left'],ord('A'))
        self.assertEqual(actions.VIRTUAL['menu'],0x1B)
        self.assertEqual(kb.path,self.folder/FILE)

    def test_change_saves_atomically_updates_actions_and_reloads(self):
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.set_binding('F','G'),'G')
        self.assertEqual(kb.set_binding('todo','F3'),'F3')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertEqual(actions.VIRTUAL['todo'],CATALOG['F3'][1])
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['F'],'G')
        self.assertEqual(saved['todo'],'F3')
        self.assertFalse((self.folder/(FILE+'.tmp')).exists())
        reloaded=KeyBindings(None,self.folder)
        self.assertEqual(reloaded.bindings['F'],'G')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])

    def test_invalid_change_and_write_failure_leave_state_untouched(self):
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.set_binding('F','G'),'G')
        before=dict(kb.bindings)
        scans=dict(actions.SCANS)
        for action,key in (('F','Q'),('F','W'),('F','F8'),('nope','G')):
            with self.assertRaises(ValueError):
                kb.set_binding(action,key)
        self.assertEqual(kb.bindings,before)
        with patch('key_bindings.atomic_write_text',side_effect=OSError('disk')):
            self.assertFalse(kb.set_binding('F','H'))
        self.assertEqual(kb.bindings,before)
        self.assertEqual(actions.SCANS,scans)
        saved=json.loads((self.folder/FILE).read_text(encoding='utf8'))
        self.assertEqual(saved['F'],'G')

    def test_corrupt_and_invalid_file_falls_back_without_overwriting(self):
        path=self.folder/FILE
        path.write_text('{broken',encoding='utf8')
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.bindings,DEFAULTS)
        self.assertEqual(path.read_text(encoding='utf8'),'{broken')
        path.write_text(json.dumps({'F':'G','settings_prev':'Z','settings_next':'G',
                                    'todo':'F8','dodge':'W','hotel_card':3}),
                        encoding='utf8')
        raw=path.read_text(encoding='utf8')
        kb=KeyBindings(None,self.folder)
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(kb.bindings['settings_prev'],'Z')
        self.assertEqual(kb.bindings['settings_next'],'E')
        self.assertEqual(kb.bindings['todo'],'F2')
        self.assertEqual(kb.bindings['dodge'],'Shift')
        self.assertEqual(kb.bindings['hotel_card'],'2')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertEqual(path.read_text(encoding='utf8'),raw)

    def test_missing_folder_and_directory_path_are_safe(self):
        missing=KeyBindings(None,self.folder/'new')
        self.assertEqual(missing.bindings,DEFAULTS)
        (self.folder/FILE).mkdir()
        blocked=KeyBindings(None,self.folder)
        self.assertEqual(blocked.bindings,DEFAULTS)
        self.assertEqual(read_bindings(self.folder/FILE),DEFAULTS)


class Page(KeyBase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_page_shows_hint_and_bindings_and_rejects_duplicate(self):
        from PySide6.QtWidgets import QWidget
        kb=KeyBindings(None,self.folder)
        page=kb.page
        self.assertIsInstance(page,QWidget)
        self.assertIn('游戏键位须一致',kb.hint_label.text())
        self.assertEqual(set(kb.combos),set(ACTIONS))
        combo=kb.combos['F']
        combo.setCurrentIndex(OPTIONS.index('G'))
        self.qt.processEvents()
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(actions.SCANS['F'],CATALOG['G'][0])
        self.assertIn('已保存',kb.status_label.text())
        combo.setCurrentIndex(OPTIONS.index('Q'))
        self.qt.processEvents()
        self.assertEqual(kb.bindings['F'],'G')
        self.assertEqual(OPTIONS[combo.currentIndex()],'G')
        self.assertIn('已被',kb.status_label.text())
        kb.reset_button.click()
        self.qt.processEvents()
        self.assertEqual(kb.bindings,DEFAULTS)
        self.assertEqual(OPTIONS[combo.currentIndex()],'F')
        self.assertEqual(actions.SCANS['F'],CATALOG['F'][0])
