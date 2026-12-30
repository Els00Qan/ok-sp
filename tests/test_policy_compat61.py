"""Compatibility tests for #61 fallback, old axes and separate role rows."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from role_policy import (Policies, default_roles, parse_plan,
                         validated_import, validated_timeline)


TEAM = ['1004', '1011', '1003', '1507']


class PolicyCompat61Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='policy61-'))
        self.folder = self.tmp / 'automation'
        self.folder.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_new_axis_and_missing_fallback_are_both_empty(self):
        p = Policies(self.folder)
        self.assertEqual(p.fallback, '')
        self.assertEqual(p.plan()['fallback'], '')
        self.assertEqual(parse_plan(p.plan())['fallback'], '')

        self.assertIsNone(p.create('新轴'))
        self.assertEqual(p.fallback, '')
        self.assertEqual(p.plan()['fallback'], '')
        self.assertEqual(parse_plan(p.plan())['fallback'], '')
        saved = json.loads(p.path.read_text(encoding='utf8'))
        self.assertEqual(saved['fallback'], '')

    def test_legacy_migration_and_old_axis_without_fallback_keep_old_behaviour(self):
        legacy = self.folder / 'role_policy.json'
        legacy.write_text(json.dumps({
            'version': 3, 'entry': 'switch(4)', 'opener': 4,
            'roles': {'1509': {'script': 'attack(2)'}},
        }, ensure_ascii=False), encoding='utf8')
        p = Policies(self.folder)
        self.assertEqual(p.fallback, '')
        self.assertEqual(p.roles['1509']['script'], 'attack(2)')
        self.assertEqual(p.plan()['fallback'], '')
        self.assertEqual(parse_plan(p.plan())['fallback'], '')
        migrated = json.loads(p.path.read_text(encoding='utf8'))
        self.assertNotIn('fallback', migrated)

        self.assertIsNone(p.create('旧轴'))
        old = p.axes_dir / '旧轴.json'
        old.write_text(json.dumps({
            'version': 3, 'name': '旧轴', 'opener': 0, 'entry': '',
            'roles': {'1001': {'script': 'E'}},
        }, ensure_ascii=False), encoding='utf8')
        self.assertTrue(p.load('旧轴'))
        self.assertEqual(p.fallback, '')
        self.assertEqual(p.plan()['fallback'], '')
        self.assertEqual(parse_plan(p.plan())['fallback'], '')

    def test_import_old_axis_gains_no_fallback_and_new_field_is_validated(self):
        old_axis = dict(version=3, opener=1, entry='E,switch(2)',
                        roles={TEAM[0]: {'script': 'E'}})
        imported = validated_import(old_axis)
        self.assertNotIn('fallback', imported)

        p = Policies(self.folder)
        self.assertIsNone(p.import_axis('旧导入', old_axis))
        self.assertEqual(p.fallback, '')
        self.assertEqual(p.plan()['fallback'], '')
        self.assertEqual(parse_plan(p.plan())['fallback'], '')
        on_disk = json.loads(p.path.read_text(encoding='utf8'))
        self.assertNotIn('fallback', on_disk)

        for bad in ({'fallback': None}, {'fallback': 5},
                    {'fallback': ['E']}, {'fallback': 'E('}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validated_import(dict(old_axis, **bad))

        explicit = validated_import(dict(old_axis, fallback='Q'))
        self.assertEqual(explicit['fallback'], 'Q')
        self.assertIsNone(p.import_axis('显式兜底', dict(old_axis, fallback='Q')))
        self.assertEqual(p.fallback, 'Q')
        self.assertEqual(p.plan()['fallback'], 'Q')
        self.assertEqual(parse_plan(p.plan())['fallback'], 'Q')

    def test_fallback_follows_draft_validation_clear_and_reload(self):
        p = Policies(self.folder)
        self.assertIsNone(p.create('手工'))
        self.assertIsNone(p.set_fallback('E, l_click'))
        self.assertTrue(p.dirty)
        # A draft fallback is not armed; the saved snapshot is still used.
        self.assertEqual(p.plan()['fallback'], '')
        self.assertTrue(p.save())
        self.assertEqual(p.plan()['fallback'], 'E, l_click')
        self.assertEqual(Policies(self.folder).fallback, 'E, l_click')

        self.assertIsNone(p.set_script(TEAM[0], 'attack(1)'))
        self.assertIsNone(p.set_entry('Q'))
        self.assertTrue(p.save())
        self.assertTrue(p.clear())
        self.assertEqual(p.fallback, 'E, l_click')
        self.assertEqual(p.roles[TEAM[0]]['script'], '')
        self.assertEqual(p.entry, '')
        self.assertEqual(p.plan()['fallback'], 'E, l_click')
        self.assertEqual(parse_plan(p.plan())['fallback'], 'E, l_click')

        self.assertIsNone(p.set_fallback(''))
        self.assertEqual(p.plan()['fallback'], 'E, l_click')
        self.assertTrue(p.save())
        self.assertEqual(Policies(self.folder).fallback, '')
        self.assertEqual(Policies(self.folder).plan()['fallback'], '')

        self.assertTrue(p.dirty is False)
        self.assertIsNotNone(p.set_fallback('E('))
        self.assertIsNotNone(p.set_fallback(123))
        self.assertIsNotNone(p.set_fallback('x' * 401))
        self.assertEqual(p.fallback, '')
        self.assertFalse(p.dirty)

    def test_corrupt_axis_or_bad_fallback_type_never_authorizes_a_script(self):
        p = Policies(self.folder)
        self.assertIsNone(p.create('损坏'))
        self.assertIsNone(p.set_fallback('E, l_click'))
        self.assertIsNone(p.set_script(TEAM[0], 'attack(1)'))
        self.assertTrue(p.save())
        before = p.path.read_bytes()
        p.path.write_bytes(b'{')
        plan = p.plan()
        self.assertTrue(p.issue)
        self.assertEqual(plan['fallback'], '')
        self.assertEqual(plan['entry'], '')
        self.assertEqual(plan['policies'][TEAM[0]]['script'], '')
        self.assertFalse(p.save())
        self.assertEqual(p.path.read_bytes(), b'{')
        p.path.write_bytes(before)
        restored = Policies(self.folder)
        self.assertFalse(restored.issue)
        self.assertEqual(restored.plan()['fallback'], 'E, l_click')

        data = json.loads(before.decode('utf8'))
        data['fallback'] = 123
        p.path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
        broken = Policies(self.folder)
        self.assertTrue(broken.issue)
        self.assertEqual(broken.plan()['fallback'], '')
        self.assertEqual(broken.plan()['policies'][TEAM[0]]['script'], '')
        self.assertFalse(broken.save())

        legacy_dir = self.tmp / 'legacy'
        legacy_dir.mkdir()
        (legacy_dir / 'role_policy.json').write_text(
            json.dumps({'version': 3, 'fallback': 'E', 'roles': []}), encoding='utf8')
        legacy = Policies(legacy_dir)
        self.assertTrue(legacy.issue)
        self.assertEqual(legacy.plan()['fallback'], '')
        self.assertTrue((legacy_dir / 'role_policy.json').is_file())

    def test_1001_and_1002_keep_their_own_scripts(self):
        roles = default_roles()
        self.assertIn('1001', roles)
        self.assertIn('1002', roles)
        p = Policies(self.folder)
        self.assertIsNone(p.set_script('1001', 'if_(Q, Q, attack(2))'))
        self.assertIsNone(p.set_script('1002', 'E, switch(2)'))
        self.assertTrue(p.save())

        reopened = Policies(self.folder)
        self.assertEqual(reopened.roles['1001']['script'], 'if_(Q, Q, attack(2))')
        self.assertEqual(reopened.roles['1002']['script'], 'E, switch(2)')
        resumed = parse_plan(reopened.plan())
        self.assertEqual(resumed['policies']['1001']['script'], 'if_(Q, Q, attack(2))')
        self.assertEqual(resumed['policies']['1002']['script'], 'E, switch(2)')

    def test_timeline_round_trip_has_no_automatic_fallback(self):
        entry = 'E,switch(2)'
        timeline = validated_timeline(
            dict(team=TEAM, repeat=False, ticks=[0, 0, 5]), entry, 1)
        axis = dict(version=3, opener=1, entry=entry, roles={}, timeline=timeline)
        imported = validated_import(axis)
        self.assertNotIn('fallback', imported)
        self.assertEqual(imported['timeline'], timeline)

        p = Policies(self.folder)
        self.assertIsNone(p.import_axis('时间轴', axis))
        self.assertEqual(p.timeline, timeline)
        self.assertEqual(p.fallback, '')
        plan = p.plan()
        self.assertEqual(plan['fallback'], '')
        parsed = parse_plan(plan)
        self.assertEqual(parsed['timeline'], timeline)
        self.assertEqual(parsed['fallback'], '')
        self.assertTrue(p.save())
        reopened = Policies(self.folder)
        self.assertEqual(reopened.timeline, timeline)
        self.assertEqual(reopened.fallback, '')
        self.assertEqual(reopened.plan()['fallback'], '')

    def test_timeline_cannot_smuggle_dynamic_targets_or_fallback(self):
        timeline = dict(team=TEAM, repeat=False, ticks=[0, 0, 5])
        axis = dict(version=3, opener=1, roles={}, timeline=timeline)
        for entry in ('switch(5),E', 'switch(6),E', 'switch(1001),E',
                      'switch(1,2),E', 'F(1),E', 'F(1002),E'):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                validated_import(dict(axis, entry=entry))
        with self.assertRaises(ValueError):
            validated_import(dict(axis, entry='E,Q', fallback='Q'))

    def test_execute_style_timeline_remains_accepted(self):
        entry = 'execute'
        timeline = validated_timeline(
            dict(team=TEAM, repeat=False, ticks=[0, 0]), entry, 1)
        self.assertEqual(timeline['ticks'], [0, 0])


if __name__ == '__main__':
    unittest.main()
