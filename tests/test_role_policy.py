"""Unit tests for multi-axis storage and migration."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, r'G:\sptools\ok-sp\data\apps\ok-sp\working\src')
from role_policy import (DEFAULT_AXIS, Policies, clean_axis_name, parse_plan)


class AxisNameTests(unittest.TestCase):
    def test_clean_axis_name(self):
        self.assertEqual(clean_axis_name('  ' + DEFAULT_AXIS + '.json  '), (DEFAULT_AXIS, None))
        self.assertEqual(clean_axis_name('打本A'), ('打本A', None))
        for bad in ('', '   ', 'a/b', 'a:b', 'a?b', '..', 'x' * 40):
            self.assertIsNotNone(clean_axis_name(bad)[1], bad)


class PoliciesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='axis-test-'))
        self.folder = self.tmp / 'automation'
        self.folder.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _legacy(self, script='attack(2)'):
        (self.folder / 'role_policy.json').write_text(
            json.dumps({'version': 3, 'entry': 'switch(4)', 'opener': 4,
                        'roles': {'1509': {'script': script}}}, ensure_ascii=False),
            encoding='utf8')

    def test_legacy_file_migrates_to_default_axis(self):
        self._legacy()
        p = Policies(self.folder)
        self.assertEqual(p.axis_names(), [DEFAULT_AXIS])
        self.assertEqual(p.active_name(), DEFAULT_AXIS)
        self.assertFalse((self.folder / 'role_policy.json').exists())
        self.assertEqual((self.folder / 'axes' / (DEFAULT_AXIS + '.json')).is_file(), True)
        self.assertEqual(p.entry, 'switch(4)')
        self.assertEqual(p.opener, 4)
        self.assertEqual(p.roles['1509']['script'], 'attack(2)')
        plan = p.plan()
        self.assertEqual(plan['axis'], DEFAULT_AXIS)
        self.assertEqual(parse_plan(plan)['axis'], DEFAULT_AXIS)

    def test_multiple_named_axes_and_selection(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('鍛ㄦ湰'), None)
        self.assertEqual(p.active_name(), '鍛ㄦ湰')
        self.assertIsNone(p.set_script('1501', 'if_(Q, Q, attack(15))'))
        self.assertTrue(p.save())
        self.assertEqual(p.create('鏃ュ父'), None)
        self.assertIsNone(p.set_script('1502', 'E, switch(2)'))
        self.assertTrue(p.save())
        self.assertEqual(sorted(p.axis_names()), ['鍛ㄦ湰', '鏃ュ父'])
        # The non-active axis is untouched on disk.
        other = json.loads((p.axes_dir / '鍛ㄦ湰.json').read_text(encoding='utf8'))
        self.assertEqual(other['roles']['1501']['script'], 'if_(Q, Q, attack(15))')
        self.assertEqual(p.select('鍛ㄦ湰'), None)
        self.assertEqual(p.active_name(), '鍛ㄦ湰')
        self.assertEqual(p.roles['1501']['script'], 'if_(Q, Q, attack(15))')
        self.assertEqual(p.roles['1502']['script'], '')
        # Switching axes picks up the other script.
        self.assertEqual(p.select('鏃ュ父'), None)
        self.assertEqual(p.roles['1502']['script'], 'E, switch(2)')

    def test_duplicate_rename_delete(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('A'), None)
        self.assertIsNone(p.set_script('1501', 'attack(3)'))
        self.assertTrue(p.save())
        self.assertEqual(p.duplicate('B'), None)
        b = json.loads((p.axes_dir / 'B.json').read_text(encoding='utf8'))
        self.assertEqual(b['roles']['1501']['script'], 'attack(3)')
        self.assertEqual(p.rename('B', 'C'), None)
        self.assertFalse((p.axes_dir / 'B.json').exists())
        self.assertEqual(p.active_name(), 'C')
        self.assertEqual(p.delete('C'), None)
        self.assertEqual(p.active_name(), 'A')
        self.assertIsNotNone(p.delete(DEFAULT_AXIS))

    def test_dirty_state_ignores_external_edits(self):
        p = Policies(self.folder)
        self.assertEqual(p.create('A'), None)
        self.assertIsNone(p.set_script('1501', 'attack(1)'))
        self.assertTrue(p.dirty)
        (p.axes_dir / 'A.json').write_text(
            json.dumps({'roles': {'1501': {'script': 'attack(9)'}}}), encoding='utf8')
        self.assertFalse(p.reload_if_changed())
        self.assertEqual(p.roles['1501']['script'], 'attack(1)')
        self.assertTrue(p.save())
        self.assertFalse(p.dirty)
        self.assertFalse(p.reload_if_changed())


if __name__ == '__main__':
    unittest.main()

