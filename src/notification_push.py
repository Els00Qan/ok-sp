"""Opt-in, status-only delivery through ok-script's shared notification providers."""
import base64
import http.client
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import re
import threading
from types import SimpleNamespace
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Signal
import ok.util.GlobalConfig as g

from config_store import atomic_write_text
import i18n

OB_ENABLED = 'OneBot 11 Notification'
OB_KIND = 'OneBot Recipient Type'
OB_TARGET = 'OneBot Recipient ID'
OB_PORT = 'OneBot HTTP Port'
OB_TOKEN = 'OneBot Access Token'
OB_DEFAULTS = {OB_KIND: 'user', OB_TARGET: '', OB_PORT: 3000, OB_TOKEN: ''}

# Provider names are the names used by NotificationManager._safe_send.
CHANNELS = {
    'wecom': ('WeCom', g.WECOM_NOTIFICATION_ENABLED, '企业微信群机器人'),
    'onebot': ('OneBot', OB_ENABLED, 'QQ 机器人（本机 OneBot 11）'),
    'qq_bot': ('QQ Bot', g.QQ_BOT_NOTIFICATION_ENABLED, 'QQ 频道机器人'),
    'pushplus': ('PushPlus', g.PUSHPLUS_NOTIFICATION_ENABLED, 'PushPlus'),
    'bark': ('Bark', g.BARK_NOTIFICATION_ENABLED, 'Bark'),
    'discord': ('Discord', g.DISCORD_NOTIFICATION_ENABLED, 'Discord'),
    'telegram': ('Telegram', g.TELEGRAM_NOTIFICATION_ENABLED, 'Telegram'),
    'ntfy': ('ntfy', g.NTFY_NOTIFICATION_ENABLED, 'ntfy'),
    'smtp': ('SMTP', g.SMTP_NOTIFICATION_ENABLED, 'SMTP 邮件'),
    'qq': ('QQ', g.QQ_NOTIFICATION_ENABLED, 'QQ 桌面版'),
    'wechat': ('WeChat', g.WECHAT_NOTIFICATION_ENABLED, '微信桌面版'),
}
DESKTOP = {'qq', 'wechat'}
OPTIONS = g.notification_options
DEFAULTS = {**OPTIONS.default_config, **OB_DEFAULTS}
FIELDS = {key: tuple(OB_DEFAULTS if flag == OB_ENABLED else OPTIONS.config_type[flag]['sub_configs'][True])
          for key, (_, flag, _) in CHANNELS.items()}
CHOICES = {
    OB_KIND: [('QQ 好友', 'user'), ('QQ 群', 'group')],
    g.SMTP_USE_TLS: [('开启', True), ('关闭', False)],
    g.BARK_LEVEL: list(zip(('正常', '静默', '时效性', '紧急'), OPTIONS.config_type[g.BARK_LEVEL]['options'], strict=True)),
    g.BARK_ARCHIVE: list(zip(('跟随应用', '保存', '不保存'), OPTIONS.config_type[g.BARK_ARCHIVE]['options'], strict=True)),
}
FIELD_LABELS = {
    OB_KIND: '接收类型',
    OB_TARGET: 'QQ 号或群号',
    OB_PORT: '本机 HTTP 端口',
    OB_TOKEN: '访问令牌（可选）',
    g.WECOM_WEBHOOK: '企业微信 Webhook 地址',
    g.QQ_BOT_APP_ID: '应用 ID',
    g.QQ_BOT_TOKEN: '机器人令牌',
    g.QQ_BOT_CHANNEL_ID: '子频道 ID',
    g.PUSHPLUS_TOKEN: '推送令牌',
    g.PUSHPLUS_TOPIC: '群组编码（可选）',
    g.BARK_SERVER_URL: '服务器地址',
    g.BARK_DEVICE_KEY: '设备密钥',
    g.BARK_GROUP: '消息分组（可选）',
    g.BARK_ICON: '图标地址（可选）',
    g.BARK_SOUND: '提示音（可选）',
    g.BARK_LEVEL: '通知级别',
    g.BARK_URL: '跳转地址（可选）',
    g.BARK_ARCHIVE: '保留消息',
    g.DISCORD_WEBHOOK: 'Discord Webhook 地址',
    g.TELEGRAM_BOT_TOKEN: '机器人令牌',
    g.TELEGRAM_CHAT_ID: '聊天 ID 或 @频道名',
    g.NTFY_TOPIC_URL: '主题地址',
    g.NTFY_TOKEN: '访问令牌（可选）',
    g.SMTP_HOST: '邮件服务器',
    g.SMTP_PORT: '端口',
    g.SMTP_USERNAME: '用户名（可选）',
    g.SMTP_PASSWORD: '密码或授权码（可选）',
    g.SMTP_USE_TLS: '使用 TLS',
    g.SMTP_DEFAULT_SENDER: '发件人地址',
    g.SMTP_DEFAULT_RECIPIENT: '收件人地址',
    g.QQ_NICKNAME: '联系人或群聊的唯一昵称',
    g.WECHAT_NICKNAME: '联系人或群聊的唯一昵称',
}
OPTIONAL = {OB_TOKEN, g.PUSHPLUS_TOPIC, g.NTFY_TOKEN, g.BARK_GROUP, g.BARK_ICON, g.BARK_SOUND,
            g.BARK_URL, g.SMTP_USERNAME, g.SMTP_PASSWORD}
TITLES = ('每日任务', '咖啡工坊', '红藤秘弈', '希尔伯特旅馆', '自动任务', '任务暂停', '已保存的任务队列')
KINDS = {'success': '任务完成', 'failure': '任务失败', 'manual': '需要用户接管'}
MAX_FILE = 65536


def _server(url):
    parsed = urlsplit(url)
    return (parsed.hostname and parsed.port != 0 and parsed.username is None and
            not parsed.fragment and not parsed.query and '\\' not in url and
            not any(c.isspace() for c in url) and (parsed.scheme == 'https' or (
                parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1'))))


def settings(channel, values):
    """Validate only this provider's own ok-script keys, never a global config."""
    if channel not in CHANNELS or not isinstance(values, dict) or values.keys() - set(FIELDS[channel]):
        raise ValueError
    config = {}
    for key in FIELDS[channel]:
        default = DEFAULTS[key]
        value = values.get(key, default)
        if key in (OB_PORT, g.SMTP_PORT) and isinstance(value, str) and re.fullmatch('[0-9]{1,5}', value):
            value = int(value)
        if type(value) is not type(default):
            raise ValueError
        if isinstance(value, str):
            if len(value) > 1024 or not value.isprintable():
                raise ValueError
            if key != g.SMTP_PASSWORD:
                value = value.strip()
            if not value and key not in OPTIONAL:
                raise ValueError
        if key in CHOICES and value not in (v for _, v in CHOICES[key]):
            raise ValueError
        config[key] = value
    if channel == 'onebot' and not (1 <= config[OB_PORT] <= 65535
            and re.fullmatch('[1-9][0-9]{0,17}', config[OB_TARGET])
            and re.fullmatch('[!-~]{0,512}', config[OB_TOKEN])):
        raise ValueError
    if channel == 'wecom' and not re.fullmatch(
            r'https://qyapi\.weixin\.qq\.com/cgi-bin/webhook/send\?key=[\w-]+', config[g.WECOM_WEBHOOK], re.ASCII):
        raise ValueError
    if channel == 'discord' and not re.fullmatch(
            r'https://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/api/(?:v[0-9]+/)?webhooks/[0-9]+/[\w.-]+',
            config[g.DISCORD_WEBHOOK], re.ASCII):
        raise ValueError
    if channel == 'qq_bot' and not all(re.fullmatch('[0-9]+', config[k])
                                       for k in (g.QQ_BOT_APP_ID, g.QQ_BOT_CHANNEL_ID)):
        raise ValueError
    if channel == 'telegram' and not (re.fullmatch(r'[0-9]+:[\w-]+', config[g.TELEGRAM_BOT_TOKEN], re.ASCII)
                                      and re.fullmatch(r'-?[0-9]+|@[A-Za-z0-9_]+', config[g.TELEGRAM_CHAT_ID])):
        raise ValueError
    if channel == 'bark' and not _server(config[g.BARK_SERVER_URL]):
        raise ValueError
    if channel == 'ntfy':
        from ok.notification.providers import NtfyProvider
        if not _server(config[g.NTFY_TOPIC_URL]) or not NtfyProvider._destination(config[g.NTFY_TOPIC_URL]):
            raise ValueError
    if channel == 'smtp':
        user, password = config[g.SMTP_USERNAME], config[g.SMTP_PASSWORD]
        if not (1 <= config[g.SMTP_PORT] <= 65535 and bool(user) == bool(password)
                and (not password or config[g.SMTP_USE_TLS])
                and re.fullmatch(r'[A-Za-z0-9_.:-]+', config[g.SMTP_HOST])
                and all(re.fullmatch(r'[^@\s,;<>]+@[^@\s,;<>]+', config[k])
                        for k in (g.SMTP_DEFAULT_SENDER, g.SMTP_DEFAULT_RECIPIENT))):
            raise ValueError
    return config


def protect(channel, values):
    import win32crypt
    data = json.dumps([channel, settings(channel, values)], ensure_ascii=False).encode()
    encrypted = win32crypt.CryptProtectData(data, 'OK-SP', None, None, None, 1)
    return base64.b64encode(encrypted).decode('ascii')


def read_config(path, channel):
    import win32crypt
    with path.open('rb') as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError
    raw = base64.b64decode(data, validate=True)
    _, payload = win32crypt.CryptUnprotectData(raw, None, None, None, 1)
    saved, values = json.loads(payload)
    if saved != channel:
        raise ValueError
    return settings(channel, values)


def send_onebot(config, title, message):
    """OneBot 11 HTTP on IPv4 loopback only. Never follow redirects or retry sends."""
    group = config[OB_KIND] == 'group'
    path = '/send_group_msg' if group else '/send_private_msg'
    payload = {'group_id' if group else 'user_id': int(config[OB_TARGET]),
               'message': f'{title}\n{message}', 'auto_escape': True}
    headers = {'Content-Type': 'application/json; charset=utf-8'}
    if config[OB_TOKEN]:
        headers['Authorization'] = 'Bearer ' + config[OB_TOKEN]
    conn = http.client.HTTPConnection('127.0.0.1', config[OB_PORT], timeout=3)
    try:
        conn.request('POST', path, json.dumps(payload, ensure_ascii=False).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            return False
        data = response.read(4097)
        if len(data) > 4096:
            return False
        result = json.loads(data)
        return (isinstance(result, dict) and result.get('status') == 'ok'
                and type(result.get('retcode')) is int and result['retcode'] == 0)
    finally:
        conn.close()


@contextmanager
def _private_delivery():
    # Provider exceptions can include the webhook URL or an API response.
    # Suppress only this delivery thread while leaving task logging intact.
    worker = threading.get_ident()
    def keep(record):
        return record.thread != worker

    streams = [logging.getLogger(name) for name in ('ok', 'urllib3.connectionpool', 'urllib3.util.retry')]
    for stream in streams:
        stream.addFilter(keep)
    try:
        yield
    finally:
        for stream in streams:
            stream.removeFilter(keep)


def create_manager(owner, config):
    # Avoid loading requests, SMTP and desktop automation during normal startup.
    from ok.notification import NotificationManager
    from ok.notification.providers import WeComWebhookProvider
    from ocr_runtime import acquire
    destinations = {name: (key, owner.revision[key]) for key, (name, flag, _) in CHANNELS.items()
                    if config.get(flag)}

    class ConfirmedWeCom(WeComWebhookProvider):
        @staticmethod
        def _check_response(response):
            # The upstream fallback treats a missing errcode as zero.
            data = response.json()
            if (response.status_code != 200 or response.history or not isinstance(data, dict)
                    or type(data.get('errcode')) is not int or data['errcode'] != 0):
                raise ValueError('WeCom delivery not confirmed')

    class Delivery(NotificationManager):
        @property
        def external_provider_enabled(self):
            return self.config.get(OB_ENABLED, False) or super().external_provider_enabled

        def _send(self, title, message, images):
            if self.config.get(OB_ENABLED):
                self._safe_send('OneBot', send_onebot, self.config, title, message)
            return super()._send(title, message, images)

        def _messenger_message(self, title, message):
            # The localized title already includes the app name for QQ and WeChat.
            return f'{title}\n{message}'

        def _safe_send(self, name, sender, *args):
            if name not in destinations or self.pipeline.stop_event.is_set():
                return False
            key, revision = destinations[name]
            if revision != owner.revision[key] or not owner.enabled(key):
                return False
            try:
                with _private_delivery():
                    if name == 'WeCom':
                        sender = ConfirmedWeCom().send
                    delivered = bool(sender(*args))
            except Exception:
                delivered = False
            owner.finished.emit(key, revision, delivered)
            return delivered

    return Delivery(SimpleNamespace(get_config=lambda _: config), SimpleNamespace(ocr_lib=acquire),
                    app_name='SilverPinion', system_notifier=None)


class PushChannels(QObject):
    """Keep one native queue for the current configuration, shared by all tasks."""
    finished = Signal(str, int, bool)

    def __init__(self, folder):
        super().__init__()
        self.folder = Path(folder) if folder is not None else None
        self.revision = dict.fromkeys(CHANNELS, 0)
        self.manager = None

    def path(self, channel):
        if channel not in CHANNELS or self.folder is None:
            raise ValueError
        return self.folder / ('push-' + channel + '.dat')

    def enabled(self, channel):
        return bool(self.folder and self.path(channel).is_file())

    def save(self, channel, values, *, desktop_confirmed=False):
        path = self.path(channel)
        if values is None:
            path.unlink(missing_ok=True)
        else:
            if channel in DESKTOP and not desktop_confirmed:
                raise ValueError
            data = protect(channel, values)
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(path, data)
        self.revision[channel] += 1
        self._retire()

    def _retire(self):
        if self.manager is not None:
            self.manager.pipeline.stop(wait=False)
            self.manager = None

    def publish(self, kind, title):
        if kind not in KINDS or self.folder is None:
            return
        config = {g.SYSTEM_NOTIFICATION_ENABLED: False}
        active = []
        for key, (_, flag, _) in CHANNELS.items():
            try:
                if not self.enabled(key):
                    continue
                config.update(read_config(self.path(key), key))
                config[flag] = True
                active.append(key)
            except Exception:
                self.finished.emit(key, self.revision[key], False)
        try:
            if self.manager is not None and self.manager.config != config:
                self._retire()
            if not active:
                return
            if self.manager is None:
                self.manager = create_manager(self, config)
            task = title if title in TITLES else '自动任务'
            self.manager.submit(i18n.t('发条雀') + ' · ' + i18n.t(task), i18n.t(KINDS[kind]), images=[])
        except Exception:
            for key in active:
                self.finished.emit(key, self.revision[key], False)

    def close(self, timeout=8):
        # The framework cancels pending requests on stop. Give the final
        # headless report a bounded window to finish before cancelling.
        if self.manager is not None:
            queue = self.manager.queue
            with queue.all_tasks_done:
                queue.all_tasks_done.wait_for(lambda: not queue.unfinished_tasks, timeout=timeout)
            self._retire()
