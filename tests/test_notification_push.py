"""Exercise the real ok-script queue with no network, desktop input or user data."""
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication, QLineEdit
import ok.util.GlobalConfig as g
import i18n
import notification_push as push
from notifications import Notifications, PushRow

SAMPLES = {
    'wecom': {g.WECOM_WEBHOOK: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=sample-only-1234'},
    'onebot': {push.OB_KIND: 'user', push.OB_TARGET: '787878', push.OB_PORT: 3111,
               push.OB_TOKEN: 'local-mock-token'},
    'qq_bot': {g.QQ_BOT_APP_ID: '12345', g.QQ_BOT_CHANNEL_ID: '67890', g.QQ_BOT_TOKEN: 'qq-fake-token'},
    'pushplus': {g.PUSHPLUS_TOKEN: 'push-fake-token', g.PUSHPLUS_TOPIC: 'mock-topic'},
    'bark': {g.BARK_DEVICE_KEY: 'bark-fake-key'},
    'discord': {g.DISCORD_WEBHOOK: 'https://discord.com/api/webhooks/12345/mock-token'},
    'telegram': {g.TELEGRAM_BOT_TOKEN: '9876:fake-token', g.TELEGRAM_CHAT_ID: '-1001234'},
    'ntfy': {g.NTFY_TOPIC_URL: 'https://ntfy.example.org/topic', g.NTFY_TOKEN: 'fake-token'},
    'smtp': {g.SMTP_HOST: 'mail.example.org', g.SMTP_PORT: 587, g.SMTP_USERNAME: 'sender',
             g.SMTP_PASSWORD: ' password ', g.SMTP_DEFAULT_SENDER: 'from@example.org',
             g.SMTP_DEFAULT_RECIPIENT: 'to@example.org'},
    'qq': {g.QQ_NICKNAME: 'Mock chat QQ'},
    'wechat': {g.WECHAT_NICKNAME: 'Mock chat WeChat'},
}


class ChannelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.n = Notifications(None, self.folder)
        self.push = self.n.push
        self.post = self.replace('ok.notification.providers.requests.post')
        self.mail = self.replace('ok.notification.providers.SmtpProvider._deliver')
        self.desktop = self.replace('ok.notification.manager.MessengerAutomation.send')
        self.desktop.return_value = True
        self.connection = self.replace('notification_push.http.client.HTTPConnection')
        reply = self.connection.return_value.getresponse.return_value
        reply.status = 200
        reply.read.return_value = b'{"status":"ok","retcode":0}'
        self.post.return_value.status_code = 200
        self.post.return_value.history = []
        self.post.return_value.json.return_value = {'ok': True, 'code': 200, 'errcode': 0}
        self.addCleanup(self.push.close)
        self.addCleanup(i18n.set_language, i18n.get_language())
        i18n.set_language('zh_CN')

    def replace(self, target):
        item = patch(target)
        self.addCleanup(item.stop)
        return item.start()

    def enable(self, key):
        self.push.save(key, SAMPLES[key], desktop_confirmed=key in push.DESKTOP)

    def test_default_off_and_disabled_types(self):
        self.assertTrue(self.n.publish('failure', '咖啡工坊', '任务失败'))
        self.assertIsNone(self.push.manager)
        self.enable('wecom')
        self.n.set_enabled('success', False)
        self.assertFalse(self.n.publish('success', '每日任务', '任务完成'))
        self.assertIsNone(self.push.manager)
        self.post.assert_not_called()

    def test_native_dispatch_encrypted_reload_dedup_and_status_only(self):
        self.assertEqual(set(SAMPLES), set(push.CHANNELS))
        for key in SAMPLES:
            self.enable(key)
            config = push.read_config(self.push.path(key), key)
            self.assertEqual(config, push.settings(key, SAMPLES[key]))
            for value in SAMPLES[key].values():
                if isinstance(value, str) and len(value) >= 6:
                    self.assertNotIn(value.encode(), self.push.path(key).read_bytes())
        self.post.assert_not_called()
        self.mail.assert_not_called()
        self.desktop.assert_not_called()
        reloaded = Notifications(None, self.folder)
        self.addCleanup(reloaded.push.close)
        delivered = []
        reloaded.push.finished.connect(lambda *event: delivered.append(event))
        info = ('success', 'PRIVATE-TITLE', 'PRIVATE-DETAILS')
        self.assertTrue(reloaded.publish(*info))
        self.assertFalse(reloaded.publish(*info))
        queue = reloaded.push.manager
        self.assertFalse(queue.system_enabled)
        reloaded.push.close()
        queue.thread.join(1)
        self.assertFalse(queue.thread.is_alive())
        self.qt.processEvents()
        self.assertCountEqual(delivered, [(key, 0, True) for key in SAMPLES])
        self.assertEqual(self.post.call_count, 7)
        self.assertEqual(self.mail.call_count, 1)
        self.assertEqual(self.desktop.call_count, 2)
        for mock in (self.post, self.desktop):
            for call in mock.call_args_list:
                self.assertNotIn('PRIVATE-', str(call))
                self.assertIn('任务完成', str(call))
                self.assertNotIn('image/png', str(call))
        message = self.mail.call_args.args[0]
        self.assertEqual(message['Subject'], '发条雀 · 自动任务')
        self.assertEqual(message.get_content().strip(), '任务完成')
        self.assertFalse(message.is_multipart())
        self.assertCountEqual([x.args[0] for x in self.desktop.call_args_list],
                              ['Mock chat QQ', 'Mock chat WeChat'])
        for call in self.desktop.call_args_list:
            self.assertEqual(call.args[2], '发条雀 · 自动任务\n任务完成')
        discord = next(c for c in self.post.call_args_list if c.args[0] == SAMPLES['discord'][g.DISCORD_WEBHOOK])
        self.assertEqual(discord.kwargs['data']['username'], 'SilverPinion')
        self.assertIn('https://api.sgroup.qq.com/channels/67890/messages',
                      [x.args[0] for x in self.post.call_args_list])

    def test_english_title_and_status_exclude_task_details(self):
        self.enable('onebot')
        i18n.set_language('en_US')
        self.assertTrue(self.n.publish('success', '每日任务', 'PRIVATE-DETAILS'))
        self.push.close()
        request = self.connection.return_value.request
        request.assert_called_once()
        self.assertEqual(json.loads(request.call_args.args[2])['message'],
                         'SilverPinion · Daily Tasks\nTask Completed')
        self.desktop.assert_not_called()
        self.post.assert_not_called()
        self.mail.assert_not_called()

    def test_bad_settings_do_not_replace_existing_recipient(self):
        invalid = [
            ('onebot', {push.OB_PORT: 0}), ('onebot', {push.OB_PORT: 65536}),
            ('onebot', {push.OB_PORT: True}), ('onebot', {push.OB_PORT: '3000/header'}),
            ('onebot', {push.OB_KIND: 'all'}), ('onebot', {push.OB_TARGET: '12/345'}),
            ('onebot', {push.OB_TARGET: '1'*21}), ('onebot', {push.OB_TOKEN: 'x\r\nheader'}),
            ('onebot', {'host': 'external.example.org'}),
            ('wecom', {g.WECOM_WEBHOOK: 'https://qyapi.weixin.qq.com.evil.invalid/foo'}),
            ('wecom', {g.WECOM_WEBHOOK: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=x\n'}),
            ('wecom', {g.QQ_BOT_NOTIFICATION_ENABLED: True}),
            ('discord', {g.DISCORD_WEBHOOK: 'http://discord.com/api/webhooks/1234/a'}),
            ('qq_bot', {g.QQ_BOT_CHANNEL_ID: '../../other'}),
            ('telegram', {g.TELEGRAM_BOT_TOKEN: '12345:/wrong'}),
            ('bark', {g.BARK_LEVEL: 'unknown'}),
            ('bark', {g.BARK_SERVER_URL: 'http://example.org'}),
            ('ntfy', {g.NTFY_TOPIC_URL: 'https://ntfy.example.org'}),
            ('ntfy', {g.NTFY_TOPIC_URL: 'https://user:secret@host/topic'}),
            ('smtp', {g.SMTP_PORT: 65536}),
            ('smtp', {g.SMTP_USE_TLS: False}),
            ('smtp', {g.SMTP_DEFAULT_RECIPIENT: 'a@example.org\nBcc: other@example.org'}),
        ]
        for key, bad in invalid:
            with self.subTest(key=key, field=next(iter(bad))):
                self.enable(key)
                before = self.push.path(key).read_bytes()
                with self.assertRaises(ValueError):
                    self.push.save(key, {**SAMPLES[key], **bad})
                self.assertEqual(before, self.push.path(key).read_bytes())
        for key in push.DESKTOP:
            with self.assertRaises(ValueError):
                self.push.save(key, SAMPLES[key])
        self.post.assert_not_called()
        self.desktop.assert_not_called()

    def test_row_uses_framework_fields_and_requires_separate_desktop_consent(self):
        self.assertEqual(set(push.FIELD_LABELS), set().union(*push.FIELDS.values()))
        for key, (_, flag, title) in push.CHANNELS.items():
            row = PushRow(self.push, key, title)
            row.configure()
            if key != 'onebot':
                self.assertEqual(list(row.fields), g.notification_options.config_type[flag]['sub_configs'][True])
            for field, value in SAMPLES[key].items():
                if isinstance(row.fields[field], QLineEdit):
                    row.fields[field].setText(str(value))
                else:
                    row.fields[field].setCurrentIndex(row.fields[field].findData(value))
            if key in push.DESKTOP:
                row.enable()
                self.assertFalse(self.push.enabled(key))
                row.consent.setChecked(True)
            row.enable()
            self.assertTrue(self.push.enabled(key), key)
            self.assertEqual(push.read_config(self.push.path(key), key), push.settings(key, SAMPLES[key]))
            for name, item in row.fields.items():
                if isinstance(item, QLineEdit):
                    self.assertEqual(item.text(), str(push.DEFAULTS[name]))
            if row.consent is not None:
                self.assertFalse(row.consent.isChecked())
            row.disable()
            self.assertFalse(self.push.enabled(key))
        self.post.assert_not_called()
        self.mail.assert_not_called()
        self.desktop.assert_not_called()

    def test_corrupt_store_and_missing_dependencies_leave_local_notifications(self):
        self.enable('wecom')
        self.push.path('qq_bot').write_bytes(self.push.path('wecom').read_bytes())
        self.push.path('ntfy').write_bytes(b'x' * (push.MAX_FILE + 1))
        self.assertTrue(self.n.publish('failure', '每日任务', '任务失败'))
        self.push.close()
        self.assertEqual(self.post.call_count, 1)
        with patch('notification_push.create_manager', side_effect=ImportError('requests')):
            self.assertTrue(self.n.publish('manual', '每日任务', '需要手动核对'))
        self.assertEqual(len(self.n.records), 2)

    def test_upstream_error_log_is_private_and_filters_are_removed(self):
        self.enable('wecom')
        self.post.side_effect = RuntimeError('private-error-12345')
        events = []
        self.push.finished.connect(lambda *event: events.append(event))
        with self.assertLogs('ok') as logs:
            self.assertTrue(self.n.publish('failure', '每日任务', '任务失败'))
            self.push.close()
            logging.getLogger('ok').warning('unrelated')
        self.qt.processEvents()
        self.assertEqual(events, [('wecom', 1, False)])
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn('private-error', repr(logs.output))
        self.assertNotIn('private-error', self.n.path.read_text('utf8'))

    def test_edit_cancels_old_pending_destinations(self):
        self.enable('wecom')
        self.enable('qq')
        ready, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        response = self.post.return_value

        def block(*args, **kwargs):
            ready.set()
            release.wait(3)
            return response

        self.post.side_effect = block
        self.push.publish('success', '每日任务')
        old = self.push.manager
        try:
            self.assertTrue(ready.wait(2))
            self.push.save('qq', None)
        finally:
            release.set()
        old.thread.join(2)
        self.assertFalse(old.thread.is_alive())
        self.desktop.assert_not_called()

    def test_onebot_sends_to_local_user_or_group_without_desktop_or_redirects(self):
        for target, path, key in (('user', '/send_private_msg', 'user_id'),
                                  ('group', '/send_group_msg', 'group_id')):
            with self.subTest(target=target):
                self.connection.reset_mock()
                values = {**SAMPLES['onebot'], push.OB_KIND: target}
                self.push.save('onebot', values)
                self.push.publish('success', '每日任务')
                self.push.close()
                self.connection.assert_called_once_with('127.0.0.1', 3111, timeout=3)
                conn = self.connection.return_value
                conn.request.assert_called_once()
                method, route, raw, headers = conn.request.call_args.args
                self.assertEqual((method, route), ('POST', path))
                self.assertEqual(json.loads(raw), {key: 787878, 'auto_escape': True,
                                                   'message': '发条雀 · 每日任务\n任务完成'})
                self.assertEqual(headers['Authorization'], 'Bearer local-mock-token')
                conn.close.assert_called_once_with()
        self.desktop.assert_not_called()
        self.post.assert_not_called()

    def test_wecom_requires_explicit_confirmation(self):
        self.enable('wecom')
        reply = self.post.return_value
        for status, response, history, expected in [
            (200, {'errcode': 0}, [], True), (200, {}, [], False),
            (200, {'errcode': False}, [], False), (200, {'errcode': 99}, [], False),
            (302, {'errcode': 0}, [], False), (200, {'errcode': 0}, [302], False),
        ]:
            with self.subTest(status=status, response=response, history=history):
                self.post.reset_mock()
                reply.status_code, reply.json.return_value, reply.history = status, response, history
                results = []
                def record(*args):
                    results.append(args)
                self.push.finished.connect(record)
                self.push.publish('success', '红藤秘弈')
                self.push.close()
                self.qt.processEvents()
                self.push.finished.disconnect(record)
                self.assertEqual(results, [('wecom', 1, expected)])
                self.post.assert_called_once()

    def test_onebot_trusts_only_confirmed_success(self):
        self.enable('onebot')
        response = self.connection.return_value.getresponse.return_value
        for status, raw, expected in [
            (200, b'{"status":"ok","retcode":0}', True),
            (200, b'{"status":"async","retcode":1}', False),
            (200, b'{"status":"failed","retcode":0}', False),
            (200, b'{"status":"ok","retcode":false}', False),
            (200, b'{"status":"ok","retcode":0}' + b' '*4096, False),
            (200, b'invalid reply', False), (302, b'', False), (403, b'', False),
        ]:
            with self.subTest(status=status, raw=raw[:32]):
                self.connection.reset_mock()
                response.status = status
                response.read.return_value = raw
                receiver = Mock()
                self.push.finished.connect(receiver)
                self.push.publish('failure', '任务暂停')
                self.push.close()
                self.qt.processEvents()
                self.push.finished.disconnect(receiver)
                receiver.assert_called_once_with('onebot', 1, expected)
                self.connection.return_value.request.assert_called_once()
                self.connection.return_value.close.assert_called_once()

    def test_offline_onebot_does_not_block_wecom(self):
        self.enable('onebot')
        self.enable('wecom')
        self.connection.side_effect = ConnectionRefusedError
        self.push.publish('success', '咖啡工坊')
        self.push.close()
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[0], SAMPLES['wecom'][g.WECOM_WEBHOOK])

    def test_managed_notifications_follow_the_final_exit_code(self):
        import app
        self.enable('wecom')
        panel = SimpleNamespace(suite=SimpleNamespace(notices=self.n, command_result=''),
                                managed_task=True, prev={})
        with patch('app.down', return_value=False):
            app.Panel.task_stopped(panel, False, '每日任务', '日常结束 · 共领奖 0 次')
        self.assertFalse(self.n.records)
        app.notify_managed(panel, 'daily', 1)
        self.push.manager.pipeline.interval = 0
        panel.suite.command_result = '已暂停 · 培养目标需核对 · 无法保存'
        app.notify_managed(panel, 'daily', 1)
        panel.suite.command_result = ''
        app.notify_managed(panel, 'hotel', 0)
        self.push.close()
        self.assertEqual([r['kind'] for r in self.n.records], ['failure', 'manual', 'success'])
        messages = [c.kwargs['json']['markdown']['content'] for c in self.post.call_args_list]
        self.assertEqual(len(messages), 3)
        for message, expected in zip(messages, ('任务失败', '需要用户接管', '任务完成')):
            self.assertIn(expected, message)
            self.assertNotIn('无法保存', message)
        with patch('app.down', return_value=False):
            app.Panel.task_stopped(panel, True, '每日任务', '日常已停止')
        self.assertTrue(panel.managed_silent)
        self.n.publish = Mock()
        app.notify_managed(panel, 'daily', 1)
        self.n.publish.assert_not_called()

    def test_managed_exceptions_report_once_before_closing(self):
        import app
        import sys
        from contextlib import ExitStack

        for mode in ('startup', 'callback'):
            with self.subTest(mode=mode), ExitStack() as stack:
                driver = Mock()
                win = Mock(child_mode=True, cfgpath='test', buttons={'background': Mock()})
                win.suite.command_result = None
                win.suite.notices.classify.return_value = 'failure'
                command = SimpleNamespace(task='coffee', budget=0, headless=True,
                                          check_config=False, resolution=None)
                win.suite.resolve_command.return_value = command
                calls = []
                win.suite.notices.publish.side_effect = lambda *a: calls.append(a[:2])
                win.close.side_effect = lambda: calls.append('close')
                if mode == 'startup':
                    win.suite.command.side_effect = RuntimeError('synthetic startup error')
                else:
                    driver.exec.side_effect = lambda: sys.excepthook(RuntimeError, RuntimeError('slot'), None)
                timer = stack.enter_context(patch.object(app, 'QTimer'))
                timer.singleShot.side_effect = lambda ms, f: f()
                stack.enter_context(patch.object(app, 'managed_session', auto_close_task=lambda _: ''))
                stack.enter_context(patch.object(app, 'traceback'))
                stack.enter_context(patch.object(app, 'task_awake'))
                stack.enter_context(patch.object(app, 'command_log'))
                self.assertEqual(app.run_managed(driver, win, command), 1)
                driver.exit.assert_called_once_with(1)
                self.assertEqual(calls, [('failure', '咖啡工坊'), 'close'])

    def test_cancelled_exit_does_not_post_a_failure(self):
        import app
        win = SimpleNamespace(managed_task=True, suite=SimpleNamespace(command_result='', notices=self.n))
        for message in ('已取消退出', '已取消后续清理'):
            win._manager_exit = SimpleNamespace(result=message)
            app.notify_managed(win, 'daily', 1)
        self.assertFalse(self.n.records)

    def test_handoff_timeout_reports_but_manual_pause_does_not(self):
        import automation_ui
        from threading import RLock
        suite = SimpleNamespace(stop_reason='', handoff=None, attempt=None, p=Mock(managed_task=False),
                                j=SimpleNamespace(accounts=SimpleNamespace(lock=RLock())),
                                show_plan=Mock(), notices=self.n)
        automation_ui.Suite.interrupt(suite)
        self.assertFalse(self.n.records)
        automation_ui.Suite.interrupt(suite, '交接超时，请核对游戏画面后继续')
        self.assertEqual([(r['kind'], r['title']) for r in self.n.records],
                         [('failure', '已保存的任务队列')])
