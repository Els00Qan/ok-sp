"""Manual hotel tasks can start from the world or a game menu."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import hotel_entry
from daily import F2, PASS


class ManualEntry(unittest.TestCase):
    def test_needs_travel_matches_world_menu_and_overlays(self):
        for state in ('world', 'menu', F2[0], PASS[0]):
            with patch.object(hotel_entry.dv, 'navigation', return_value=state):
                self.assertTrue(hotel_entry.needs_travel(object()), state)
        for state in ('', 'combat', 'result'):
            with patch.object(hotel_entry.dv, 'navigation', return_value=state):
                self.assertFalse(hotel_entry.needs_travel(object()), state)

    def test_manual_travel_reuses_worker_cam_and_reader(self):
        worker = SimpleNamespace(exit=Mock(), status=Mock(), event=Mock())
        own = Mock()
        fake_route = SimpleNamespace(cam=own, reader=None)
        plan = Mock()
        book = SimpleNamespace(plan=plan)
        cam, vision, attack = Mock(), Mock(), Mock()
        seen = {}

        def make_route(job, h):
            fake_route.job = job
            return fake_route

        def fake_travel(route):
            seen['cam'], seen['reader'] = route.cam, route.reader
            route.job.progress.emit('已进入希尔伯特旅馆大厅')

        with (patch.object(hotel_entry, 'Route', side_effect=make_route) as route_cls,
              patch.object(hotel_entry, 'Ledger', return_value=book),
              patch.object(hotel_entry.dv, 'Plan', return_value=plan),
              patch.object(hotel_entry, 'travel', side_effect=fake_travel)):
            hotel_entry.travel_from_worker(worker, 123, cam, vision,
                                           {'background': False}, attack)
        route_cls.assert_called_once()
        self.assertEqual(seen, {'cam': cam, 'reader': vision})
        own.close.assert_called_once()
        self.assertIsNone(fake_route.cam)
        self.assertTrue(worker.status.emit.called)
        self.assertEqual(worker.status.emit.call_args[0][0],
                         '希尔伯特旅馆 · 前往旅馆 · 已进入希尔伯特旅馆大厅')

    def test_manual_travel_plan_carries_background_settings(self):
        worker = SimpleNamespace(exit=Mock(), status=Mock(), event=Mock())
        own = Mock()
        fake_route = SimpleNamespace(cam=own, reader=None)
        plan = Mock()
        opts = {}
        def make_plan(**kwargs):
            opts.update(kwargs)
            return plan
        with (patch.object(hotel_entry, 'Route', return_value=fake_route),
              patch.object(hotel_entry, 'Ledger', return_value=SimpleNamespace(plan=plan)),
              patch.object(hotel_entry.dv, 'Plan', side_effect=make_plan),
              patch.object(hotel_entry, 'travel')):
            hotel_entry.travel_from_worker(
                worker, 123, Mock(), Mock(),
                {'background': True, 'cursor_sync': False, 'mouse_guard': True}, Mock())
        self.assertTrue(opts['background'])
        self.assertFalse(opts['cursor_sync'])
        self.assertTrue(opts['mouse_guard'])
