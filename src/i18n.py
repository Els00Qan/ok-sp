"""Zero-dependency runtime i18n with weak-referenced live widget bindings."""
from __future__ import annotations

import json
import logging
from pathlib import Path
import re
from typing import Any, Callable
import weakref
from key_catalog import hotkey_name

try:
    from shiboken6 import isValid as _qt_is_valid
except ImportError:  # pragma: no cover - optional when running without Qt
    _qt_is_valid = None

DEFAULT_LANGUAGE = 'zh_CN'
SUPPORTED_LANGUAGES = ('zh_CN', 'en_US')
_LOCALES_DIR = Path(__file__).resolve().parent / 'locales'

_language = DEFAULT_LANGUAGE
_catalog_loaded = False
_catalog_warned = False
_strings: dict[str, str] = {}
_patterns: list[tuple[re.Pattern[str], str]] = []

_bindings: weakref.WeakKeyDictionary[Any, dict[Any, tuple[str, str, dict[str, Any]]]] = weakref.WeakKeyDictionary()
_combo_bindings: weakref.WeakKeyDictionary[Any, tuple[tuple[str, Any], ...]] = weakref.WeakKeyDictionary()
_combo_map_bindings: weakref.WeakKeyDictionary[Any, dict[Any, str]] = weakref.WeakKeyDictionary()
_callbacks: list[weakref.ref[Any]] = []


def normalize_language(value: Any) -> str:
    """Return a supported locale code, falling back to DEFAULT_LANGUAGE."""
    if value in SUPPORTED_LANGUAGES:
        return value
    return DEFAULT_LANGUAGE


def get_language() -> str:
    return _language


def _is_valid(obj: Any) -> bool:
    if obj is None:
        return False
    if _qt_is_valid is None:
        return True
    try:
        return bool(_qt_is_valid(obj))
    except TypeError:
        return True


def _warn_once(message: str, *args: Any) -> None:
    global _catalog_warned
    if not _catalog_warned:
        _catalog_warned = True
        logging.warning(message, *args)


def _load_catalog() -> None:
    global _catalog_loaded, _strings, _patterns
    if _catalog_loaded:
        return
    _catalog_loaded = True
    path = _LOCALES_DIR / 'en_US.json'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        _warn_once('Failed to load locale catalog %s: %s; falling back to zh_CN', path, exc)
        _strings = {}
        _patterns = []
        return
    if not isinstance(data, dict):
        _warn_once('Invalid locale catalog %s: root must be a JSON object; falling back to zh_CN', path)
        _strings = {}
        _patterns = []
        return
    raw_strings = data.get('strings', {})
    if isinstance(raw_strings, dict):
        _strings = {k: v for k, v in raw_strings.items() if isinstance(k, str) and isinstance(v, str)}
    else:
        _strings = {}
    compiled: list[tuple[re.Pattern[str], str]] = []
    raw_patterns = data.get('patterns', [])
    if isinstance(raw_patterns, list):
        for entry in raw_patterns:
            if not (isinstance(entry, (list, tuple)) and len(entry) == 2):
                continue
            pat, repl = entry
            if not (isinstance(pat, str) and isinstance(repl, str)):
                continue
            try:
                compiled.append((re.compile(pat), repl))
            except re.error as exc:
                logging.warning('Skipping invalid i18n regex %r: %s', pat, exc)
    _patterns = compiled


def _format_safe(template: str, fallback: str, kwargs: dict[str, Any]) -> str:
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except (KeyError, ValueError, IndexError):
        try:
            return fallback.format(**kwargs)
        except (KeyError, ValueError, IndexError):
            return fallback


def t(text: str, **kwargs: Any) -> str:
    """Translate an exact source string key, optionally formatting kwargs."""
    if '{hotkey}' in text:kwargs.setdefault('hotkey',hotkey_name())
    if _language == DEFAULT_LANGUAGE:
        return _format_safe(text, text, kwargs)
    _load_catalog()
    translated = _strings.get(text, text)
    return _format_safe(translated, text, kwargs)


def _short_run_part(text: str) -> str:
    """Localize each status field without changing the runner's raw messages."""
    if text in _strings:
        return t(text)
    for prefix in ('等待核对', '核对'):
        if text.startswith(prefix) and text[len(prefix):] in _strings:
            return t(prefix+'{target}', target=t(text[len(prefix):]))
    timeout = re.fullmatch(r'等待(.+)超时，已停止操作', text)
    if timeout and timeout[1] in _strings:
        return t('等待{target}超时，已停止操作', target=t(timeout[1]))
    for pattern, template in _SHORT_RUN_FIELDS:
        match = pattern.fullmatch(text)
        if match:
            return t(template, **match.groupdict())
    return text


_SHORT_RUN_FIELDS = (
    (re.compile(r'(?P<count>\d+) 局'), '{count} 局'),
    (re.compile(r'周功绩 (?P<value>\d+)/(?P<cap>\d+)'), '周功绩 {value}/{cap}'),
    (re.compile(r'上局 \+(?P<gain>\d+)'), '上局 +{gain}'),
    (re.compile(r'(?P<seconds>\d+) 秒'), '{seconds} 秒'),
    (re.compile(r'精力 (?P<start>\d+) → (?P<end>\d+)，余额下降，未重开，请核对精力'),
     '精力 {start} → {end}，余额下降，未重开，请核对精力'),
    (re.compile(r'结算后周功绩未增长（(?P<value>\d+)/(?P<cap>\d+)），未重开'),
     '结算后周功绩未增长（{value}/{cap}），未重开'),
)


def combat_text(text: str) -> str:
    """Localize the short fields of a combat event, keeping the journal canonical."""
    if not text or _language == DEFAULT_LANGUAGE:
        return text
    _load_catalog()
    return '\n'.join(' · '.join(_combat_field(f) for f in row.split(' · '))
                     for row in text.split('\n'))


def _combat_field(value: str) -> str:
    if value in _strings:
        return _strings[value]
    if not re.search('[一-龥]', value):
        return value
    if '、' in value:
        return ', '.join(_combat_field(part) for part in value.split('、'))
    if ' → ' in value:
        return ' → '.join(_combat_field(part) for part in value.split(' → '))
    match = re.fullmatch(r'([^，]+)先铺垫，保留([^，]+)绝技', value)
    if match:
        return t('{support}先铺垫，保留{carry}绝技', support=t(match[1]), carry=t(match[2]))
    match = re.fullmatch(r'已确认 ([1-4]) 号位力竭，其余队友继续循环', value)
    if match:
        return t('已确认 {n} 号位力竭，其余队友继续循环', n=match[1])
    match = re.fullmatch(r'衔接第 ([2-3]) 段', value)
    if match:
        return t('衔接第 {n} 段', n=match[1])
    if value.startswith('计划 '):
        return t('计划 {next}', next=_combat_field(value[3:]))
    if value.startswith(('依据','合并')):
        return t(value[:2]) + ' ' + t(value[2:])
    if value.endswith('接力') and not value.endswith('，输出接力'):
        return t('{name}接力', name=_combat_field(value[:-2]))
    # Numeric fields never change how the underlying evidence is interpreted.
    match = re.fullmatch(r'([1-4])号位(.*)', value)
    if match:
        rest = _combat_field(match[2].lstrip()) if match[2] else ''
        return (t('{n}号位', n=match[1])+' '+rest).strip()
    if len(value)>2 and value[0] in '1234' and value[1]=='号':
        return t('{n}号{name}', n=value[0], name=t(value[2:]))
    if value.startswith(('E ', 'Q ', 'holdE ')):
        key, _, detail = value.partition(' ')
        return key+' '+_combat_field(detail)
    if '，' in value:
        return ', '.join(_combat_field(part) for part in value.split('，'))
    if '＋' in value:
        return ' + '.join(_combat_field(part) for part in value.split('＋'))
    if value.endswith('步骤') and len(value)>2:
        return t('{stage}步骤', stage=t(value[:-2]))
    fields = value.split(' ')
    if len(fields)>1 and fields[0] in _strings:
        return ' '.join((_strings[fields[0]], *(_combat_field(f) for f in fields[1:])))
    return value


def translate_event(text: str) -> str:
    """Translate a worker status/event message via exact lookup then regex rules."""
    if text and '{hotkey}' in text:return t(text)
    if not text or _language == DEFAULT_LANGUAGE:
        return text
    _load_catalog()
    exact = _strings.get(text)
    if exact is not None:
        return exact
    if '。已保留更新包' in text:
        kept=re.fullmatch(r'(.+?)。已保留更新包(?:（位于 (.+)）)?，无需重新下载。手动迁移时，.*',text,re.S)
        if kept:
            reason,place=kept.groups()
            if reason not in _strings and '：' in reason:
                title,detail=reason.split('：',1)
                reason=t(title)+': '+detail
            else:reason=t(reason)
            return (reason+'. Package retained'+(' in '+place if place else '')+
                    '. No need to download it again. For a manual move, exit the assistant, back up data, '
                    'extract the full package into a new writable folder, and copy only settings-standard.json '
                    'and personal settings to the corresponding locations.')
    # Worker logs already contain the actual shortcut. Look up only known
    # templates so user names and unrelated game keys are never substituted.
    key=hotkey_name()
    if key in text:
        template=text.replace(key,'{hotkey}')
        if template in _strings:return t(template)
    if text.startswith(('自动循环 · ', '本地打轴 · ')):
        return combat_text(text)
    if text.startswith('历练暂停 · 上次消耗待核对 · '):
        return ' · '.join(translate_event(part) for part in text.split(' · '))
    saved=re.fullmatch(r'已保存：(.+) → (.+)。请确认游戏键位一致。',text)
    if saved:
        return t('已保存：{action} → {key}。请确认游戏键位一致。',action=t(saved[1]),key=saved[2])
    taken=re.fullmatch(r'(.+) 已被「(.+)」使用',text)
    if taken:
        return t('{key} 已被「{action}」使用',key=taken[1],action=t(taken[2]))
    # Worker adds the capture method and viewport around an otherwise
    # translatable event. Keep the method, dimensions and OCR target intact.
    status = re.fullmatch(r'(后台|前台)(运行|仅识别) · ([^·\n]+) · (.+) / (\d+ × \d+)(?: · (已去黑边|上下适配|左右适配))?', text)
    if status:
        mode, state, method, event, size, fit = status.groups()
        suffix = ' · ' + t(fit) if fit else ''
        return f'{t(mode)} · {t(state)} · {method} · {translate_event(event)} / {size}{suffix}'
    if text.startswith(('培养目标 · 读取游戏缺口\n','培养目标 · 历练后剩余缺口\n')) or re.match(
            r'^[^·\n]+ · (当前危情等级|全部等级)\n',text):
        def goal_field(field):
            count=re.fullmatch(r'本周可领 ([0-3])/3 次',field)
            if count:return t('本周可领 {n}/3 次',n=count[1])
            values=[]
            for part in field.split('、'):
                item,mul,amount=part.partition(' × ')
                values.append(t(item)+mul+amount)
            return ', '.join(values)
        return '\n'.join(t(line) if line in _strings else
                         ' · '.join(goal_field(field) for field in line.split(' · '))
                         for line in text.splitlines())
    if text.startswith(('已暂停 · 培养目标需核对','已暂停 · 已结束 ','已暂停 · 上局营业失败',
                        '已暂停 · 旧咖啡记录')):
        status, _, detail = text.partition(' · ')
        return t(status) + ' · ' + translate_event(detail)
    if re.match(r'^(?:已(?:完成|核对) [1-9]\d* 局|已结束 [1-9]\d* 局，其中营业失败 \d+ 局) · ', text):
        return ' · '.join(translate_event(part) for part in text.split(' · '))
    for prefix in ('培养目标需核对','请核对库存和账单','游戏培养目标未核实，未启动历练','培养目标 · 历练后未核实最新缺口，已保留账单','培养目标读取已停止'):
        if text.startswith(prefix+' · '):
            return t(prefix)+' · '+translate_event(text[len(prefix)+3:])
    if text.startswith('首通推进 · 第 '):
        stage=re.fullmatch(r'首通推进 · 第 ([1-7])/7 关「([^」]+)」',text)
        if stage:
            return t('首通推进 · 第 {n}/7 关「{name}」',n=stage[1],name=t(stage[2]))
    hotel = '希尔伯特旅馆 · '
    if text.startswith(hotel):
        part = text[len(hotel):]
        if part.startswith(('前往旅馆 · ','前往旅馆已停止 · ')):
            title,detail=part.split(' · ',1)
            return t(hotel)+t(title)+' · '+translate_event(detail)
        if part in _strings or part.startswith(('速刷 · ','补给商店 · ')):
            return t(hotel) + translate_event(part)
    if text.startswith('补给商店 · '):
        purchase = re.fullmatch(r'补给商店 · 购买 (.+)', text)
        if purchase:
            return t('补给商店 · 购买 {item}', item=t(purchase[1]))
        receipt = re.fullmatch(r'补给商店 · 已采购 (\d+) 件，返回房间', text)
        if receipt:
            return t('补给商店 · 已采购 {count} 件，返回房间', count=receipt[1])
    if text.startswith('街头狩猎'):
        hunt = re.fullmatch(r'街头狩猎 · (.+)，已核实击杀 (\d+) 只（排除路人 (\d+) 名）', text)
        if hunt:
            return t('街头狩猎 · {reason}，已核实击杀 {kills} 只（排除路人 {count} 名）',
                     reason=translate_event(hunt[1]), kills=hunt[2], count=hunt[3])
        done = re.fullmatch(r'街头狩猎击杀 (\d+) 只（排除路人 (\d+) 名）', text)
        if done:
            return t('街头狩猎击杀 {kills} 只（排除路人 {count} 名）', kills=done[1], count=done[2])
    if text.startswith('多角色推图 · 切换到角色 '):
        return t('多角色推图 · 切换到角色 {hero}', hero=text.rsplit(' ',1)[1])
    if text.startswith('日常 · '):
        error = re.fullmatch(r'日常 · ([^ ·]+) 中断，未重复操作 · (.+)', text)
        if error:
            return t('日常 · {step} 中断，未重复操作 · {reason}',step=t(error[1]),reason=t(error[2]))
        missing = re.fullmatch(r'日常 · ([^ ·]+) (未返回结果，已暂停|结果待核对)', text)
        if missing:
            return t('日常 · {step} '+missing[2], step=t(missing[1]))
    # Translate the short receipt fields without modifying the canonical journal.
    rewards = ('邮件','活动签到','声望','成就','城区探索')
    if text.startswith(rewards) or text.startswith('未找到'):
        fields = text.split(' · ')
        if len(fields)>1 and fields[0] in rewards:
            return ' · '.join(translate_event(s) for s in fields)
        result = re.fullmatch(r'(未找到)?(.+?)(入口，已跳过|无可领奖励|领取 (\d+) 次)', text)
        if result and result[2] in rewards:
            token = (result[1] or '')+'{label}'+('领取 {n} 次' if result[4] else result[3])
            if token in _strings:
                return t(token,label=t(result[2]),n=result[4])
    if text.startswith('速刷 · '):
        return ' · '.join(_short_run_part(part) for part in text.split(' · '))
    if text.startswith('历练导航未通过核对 · '):
        fields = text.split(' · ', 2)
        if len(fields) == 3:
            header, target, reason = fields
            title = re.fullmatch(r'地图未确认英文副本名「(.+)」', reason)
            message = t('地图未确认英文副本名「{name}」', name=t(title[1])) if title else t(reason)
            return ' · '.join((t(header), t(target), message))
    move = re.fullmatch(r'(.+) · (\d+) 米 · (前进|靠近|向左|向右|后退|左转|右转)', text)
    if move:
        return f'{move[1]} · {move[2]} m · {t(move[3])}'
    for pattern, replacement in _patterns:
        if pattern.search(text):
            try:
                return pattern.sub(replacement, text)
            except re.error:
                continue
    return text


def _apply_binding(obj: Any, key: Any, kind: str, text: str, kwargs: dict[str, Any]) -> None:
    value = t(text, **kwargs)
    if kind == 'setter':
        key(obj, value)
    else:
        getattr(obj, key)(value)


def bind(obj: Any, setter: Callable[[Any, str], Any], text: str, **kwargs: Any) -> Any:
    """Bind an unbound setter(obj, translated_text) to a weakly referenced object."""
    entries = _bindings.get(obj)
    if entries is None:
        entries = {}
        _bindings[obj] = entries
    entries[setter] = ('setter', text, kwargs)
    if _is_valid(obj):
        setter(obj, t(text, **kwargs))
    return obj


def bind_attr(obj: Any, method_name: str, text: str, **kwargs: Any) -> Any:
    """Bind a method name on obj to a source text key without capturing obj strongly."""
    entries = _bindings.get(obj)
    if entries is None:
        entries = {}
        _bindings[obj] = entries
    entries[method_name] = ('attr', text, kwargs)
    if _is_valid(obj):
        getattr(obj, method_name)(t(text, **kwargs))
    return obj


def _apply_combo(combo: Any, entries: tuple[tuple[str, Any], ...]) -> None:
    if combo.count() == 0 and entries:
        for label_key, user_data in entries:
            combo.addItem(t(label_key), userData=user_data)
        return
    for index, (label_key, user_data) in enumerate(entries):
        if index >= combo.count():
            break
        combo.setItemText(index, t(label_key))
        if combo.itemData(index) is None and user_data is not None:
            combo.setItemData(index, user_data)


def bind_combo(combo: Any, items: Any) -> Any:
    """Bind a static ComboBox's (label_key, user_data) entries for live retranslation."""
    entries = tuple(
        (item[0], item[1]) if isinstance(item, tuple) else (item, item)
        for item in items
    )
    _combo_map_bindings.pop(combo, None)
    _combo_bindings[combo] = entries
    if _is_valid(combo):
        _apply_combo(combo, entries)
    return combo


def _apply_combo_map(combo: Any, label_map: dict[Any, str]) -> None:
    for index in range(combo.count()):
        data = combo.itemData(index)
        if data in label_map:
            combo.setItemText(index, t(label_map[data]))


def bind_combo_map(combo: Any, label_map: dict[Any, str]) -> Any:
    """Bind a mutable ComboBox whose items are looked up via itemData(i) -> label_key."""
    _combo_bindings.pop(combo, None)
    _combo_map_bindings[combo] = label_map
    if _is_valid(combo):
        _apply_combo_map(combo, label_map)
    return combo


def _make_weak_callback(callback: Callable[[], Any]) -> weakref.ref[Any]:
    if hasattr(callback, '__self__') and callback.__self__ is not None:
        return weakref.WeakMethod(callback)
    return weakref.ref(callback)


def on_change(callback: Callable[[], Any]) -> Callable[[], Any]:
    """Register a weakly referenced locale-change callback (no bare lambdas)."""
    ref = _make_weak_callback(callback)
    alive: list[weakref.ref[Any]] = []
    found = False
    for existing in _callbacks:
        if existing() is None:
            continue
        alive.append(existing)
        if existing == ref:
            found = True
    _callbacks[:] = alive
    if not found:
        _callbacks.append(ref)
    return callback


def refresh_hotkey() -> None:
    """Refresh shortcut captions without changing the language or other controls."""
    for obj,entries in list(_bindings.items()):
        for key,(kind,text,kwargs) in list(entries.items()):
            if '{hotkey}' in text and _is_valid(obj):
                _apply_binding(obj,key,kind,text,kwargs)


def _notify_all() -> None:
    # Snapshot every registry before iterating so callbacks can safely call bind()/on_change().
    binding_snapshot = [(obj, list(entries.items())) for obj, entries in list(_bindings.items())]
    for obj, items in binding_snapshot:
        if not _is_valid(obj):
            _bindings.pop(obj, None)
            continue
        for key, (kind, text, kwargs) in items:
            if not _is_valid(obj):
                _bindings.pop(obj, None)
                break
            _apply_binding(obj, key, kind, text, kwargs)

    combo_snapshot = list(_combo_bindings.items())
    for combo, entries in combo_snapshot:
        if not _is_valid(combo):
            _combo_bindings.pop(combo, None)
            continue
        _apply_combo(combo, entries)

    combo_map_snapshot = list(_combo_map_bindings.items())
    for combo, label_map in combo_map_snapshot:
        if not _is_valid(combo):
            _combo_map_bindings.pop(combo, None)
            continue
        _apply_combo_map(combo, label_map)

    callback_snapshot = list(_callbacks)
    dead: list[weakref.ref[Any]] = []
    for ref in callback_snapshot:
        cb = ref()
        if cb is None:
            dead.append(ref)
            continue
        owner = getattr(cb, '__self__', None)
        if owner is not None and not _is_valid(owner):
            dead.append(ref)
            continue
        if owner is None and not _is_valid(cb):
            dead.append(ref)
            continue
        cb()
    if dead:
        dead_ids = {id(ref) for ref in dead}
        _callbacks[:] = [ref for ref in _callbacks if id(ref) not in dead_ids]


def set_language(lang: str) -> str:
    """Switch active locale, lazily load en_US catalog, and notify live bindings."""
    global _language
    normalized = normalize_language(lang)
    _language = normalized
    if normalized == 'en_US':
        _load_catalog()
    _notify_all()
    return _language
