"""QA85 bounded-fallback regressions for hotel recovery and renewal."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from hotel_motion import Feedback
from hotel_resume import DoorRecovery, renew
from hotel_route import Route, TargetMemory


def renewed_route():
    route = Route()
    route.background = True
    route.window = 52
    route.client_size = (1920, 1200)
    route.floor, route.total = 4, 12
    route.confirmed_room = route.marker_room = (4, 12)
    route.inside_shop = True
    route.vendor = True
    route.door_id = 2
    route.markers = {2: (('supply', 610, 180), ())}
    route.strafe_window = ((52, (1920, 1200)), 10.)
    return route


class RenewedRoute(unittest.TestCase):
    def seed_old_navigation(self, route):
        route.door_hint = ('normal', 900, 200)
        route.quiet_turn = (('search', 0), 10.)
        route.approach_x = 535
        route.target_memory = TargetMemory(
            (4, 12), 'normal', 610, 180, door_id=2, approach_x=535)
        route.space.remember(1, ('normal', 610, 180))

    def test_renewal_keeps_same_room_shop_and_door_memory_but_not_view_state(self):
        route = renewed_route()
        self.seed_old_navigation(route)
        renewed = route.renewed()
        self.assertTrue(renewed.inside_shop)
        self.assertTrue(renewed.vendor)
        self.assertEqual((renewed.floor, renewed.total), (4, 12))
        self.assertEqual(renewed.confirmed_room, (4, 12))
        # Same-room door identity and target memory survive the camera change.
        self.assertEqual(renewed.markers, {2: (('supply', 610, 180), ())})
        self.assertEqual(renewed.door_id, 2)
        self.assertEqual(renewed.marker_room, (4, 12))
        self.assertIsNotNone(renewed.target_memory)
        self.assertEqual(renewed.target_memory.door_id, 2)
        # View-local hints and bearings are still discarded.
        self.assertIsNone(renewed.door_hint)
        self.assertIsNone(renewed.approach_x)
        self.assertFalse(renewed.space.bearings)
        self.assertIsNone(renewed.quiet_turn)
        # First navigation after renewal is the same room, not a new entry.
        renewed._door_enter_room(np.zeros((720, 1280), np.uint8), 1., 4)
        self.assertTrue(renewed.inside_shop)
        self.assertTrue(renewed.vendor)
        self.assertEqual(renewed.door_id, 2)
        self.assertIsNotNone(renewed.target_memory)
        reset = route.renewed(reset=True)
        self.assertFalse(reset.inside_shop)
        self.assertFalse(reset.vendor)
        self.assertIsNone(reset.confirmed_room)
        self.assertEqual(reset.markers, {})
        self.assertEqual(reset.door_id, 0)
        self.assertIsNone(reset.marker_room)
        self.assertIsNone(reset.target_memory)

    def test_shop_and_vendor_do_not_carry_across_rooms(self):
        route = renewed_route()
        self.seed_old_navigation(route)
        route._door_enter_room(np.zeros((720, 1280), np.uint8), 1., 5)
        self.assertEqual(route.floor, 5)
        self.assertFalse(route.inside_shop)
        self.assertFalse(route.vendor)
        self.assertEqual(route.markers, {})
        self.assertEqual(route.door_id, 0)
        self.assertIsNone(route.marker_room)
        self.assertIsNone(route.target_memory)
        self.assertEqual(route.motion.failures(), ())
        # A renewal whose confirmation still names another room drops them too.
        stale = renewed_route()
        stale.floor = 5
        self.seed_old_navigation(stale)
        renewed = stale.renewed()
        self.assertFalse(renewed.inside_shop)
        self.assertFalse(renewed.vendor)
        self.assertIsNone(renewed.confirmed_room)
        self.assertEqual(renewed.markers, {})
        self.assertEqual(renewed.door_id, 0)
        self.assertIsNone(renewed.target_memory)

    def test_same_room_renewal_restores_failure_budget_but_reset_clears_it(self):
        route = renewed_route()
        route.motion.block('right')
        failures = route.motion.failures()
        self.assertEqual(failures, ((1, 1),))
        route.markers = {2: (('normal', 610, 180), failures)}
        route.target_memory = TargetMemory(
            (4, 12), 'normal', 610, 180, door_id=2, failures=failures,
            sides=('right',), reliable=2)
        renewed = route.renewed()
        self.assertEqual(renewed.motion.failures(), failures)
        self.assertEqual(renewed.markers[2][1], failures)
        self.assertEqual(renewed.target_memory.failures, failures)
        self.assertEqual(renewed.target_memory.sides, ('right',))
        reset = route.renewed(reset=True)
        self.assertEqual(reset.motion.failures(), ())
        self.assertEqual(reset.markers, {})
        self.assertIsNone(reset.target_memory)

    def test_reset_door_keeps_same_room_door_ids_and_side_budget(self):
        route = renewed_route()
        route.markers = {2: (('supply', 610, 180), ((1, 1),))}
        route.target_memory = TargetMemory(
            (4, 12), 'supply', 610, 180, door_id=2, failures=((1, 1),),
            sides=('right',), reliable=2)
        route.motion.block('right')
        route.reset_door()
        self.assertEqual(route.markers, {2: (('supply', 610, 180), ((1, 1),))})
        self.assertEqual(route.door_id, 2)
        self.assertEqual(route.marker_room, (4, 12))
        self.assertTrue(route.motion.failures())
        self.assertIsNone(route.target_memory)

    def test_renew_or_reset_preserves_yaw_window_without_bearing_leak(self):
        for reset in (False, True):
            with self.subTest(reset=reset):
                route = renewed_route()
                self.seed_old_navigation(route)
                renewed = route.renewed(reset=reset)
                self.assertEqual(renewed.strafe_window,
                                 ((52, (1920, 1200)), 10.))
                self.assertTrue(renewed.prefer_strafe(20.))
                self.assertFalse(renewed.prefer_strafe(70.))
                self.assertFalse(renewed.space.bearings or renewed.door_hint
                                 or renewed.quiet_turn)
                if reset:
                    self.assertFalse(renewed.inside_shop or renewed.vendor)
                    self.assertIsNone(renewed.target_memory)
                    self.assertEqual(renewed.markers, {})
                    self.assertEqual(renewed.door_id, 0)
                    self.assertIsNone(renewed.marker_room)
                else:
                    self.assertTrue(renewed.inside_shop)
                    self.assertTrue(renewed.vendor)
                    self.assertIsNotNone(renewed.target_memory)
                    self.assertEqual(renewed.markers,
                                     {2: (('supply', 610, 180), ())})
                    self.assertEqual(renewed.door_id, 2)
                    self.assertEqual(renewed.marker_room, (4, 12))
                changed = route.renewed(reset=reset)
                changed.client_size = (1280, 720)
                self.assertFalse(changed.prefer_strafe(20.))


class RecoveryContextStability(unittest.TestCase):
    def test_repeated_context_changes_stop_instead_of_spinning(self):
        recovery = DoorRecovery()
        entries = [('辉煌岁月层级', 4), ('窃语与秘辛层级', 2)]
        seen = []
        for i, now in enumerate((1., 1.2, 1.4, 1.6, 1.8, 2.)):
            seen.append(recovery.watch(
                3, True, now, total_rooms=12, entry=entries[i % 2],
                stalled='侧移仍未对准'))
            if recovery.halted:
                break
        self.assertTrue(recovery.halted)
        self.assertTrue(all(not s.action for s in seen))
        self.assertIn('请手动', seen[-1].label)

    def test_repeated_sweep_stops_searching_with_recovery_reason(self):
        route = Route()
        now = 5.
        route.background = True
        route.window = 52
        route.client_size = (1920, 1200)
        route.floor, route.total = 4, 12
        route.confirmed_room = (4, 12)
        route.observed_floor = 4
        route.room_probe = ((4, 12), now - .1)
        route.now = now
        route.door_progress = False
        route.sweep_seen = True
        route.sweep_pending = False
        route.sweep_complete = False
        route.sweep_result = None
        route.sweep = SimpleNamespace(repeated_views=True)
        g = np.zeros((720, 1280), np.uint8)
        seen = route._door_missing_target(None, g, now, None, None, None, None, Feedback())
        self.assertEqual(route.recovery_reason, '镜头重复扫过相同景物')
        self.assertIn('等待核对暂停恢复', seen.label)
        self.assertFalse(seen.action)


class RenewButtonSafety(unittest.TestCase):
    class Reader:
        def __init__(self, rows):
            self.rows = rows

        def words(self, img, left, *args):
            return self.rows if left == 705 else []

    def check(self, rows, context=('辉煌岁月层级', 4)):
        reader = self.Reader(rows)
        img = np.zeros((720, 1280, 3), np.uint8)
        with patch('hotel_resume.level_info', return_value=context):
            return renew(reader, img, context)

    def test_right_renew_button_is_clicked(self):
        self.assertEqual(self.check([('终止并结算', 802, 650), ('续订客房', 1120, 651)]),
                         (1120, 651))
        self.assertEqual(self.check([('续订客房', 1120, 651)]), (1120, 651))

    def test_left_checkout_or_overlapping_end_button_is_rejected(self):
        cases = (
            [('续订客房', 802, 650)],
            [('续订客房', 968, 650)],
            [('终止并结算', 802, 650), ('续订客房', 802, 650)],
            [('终止并结算', 1120, 650), ('续订客房', 1120, 651)],
            [('重新挑战', 1120, 650), ('续订客房', 1120, 651)],
            [('退出战斗', 1120, 651), ('续订客房', 1120, 651)],
        )
        for rows in cases:
            with self.subTest(rows=rows):
                self.assertIsNone(self.check(rows))


if __name__ == '__main__':
    unittest.main()
