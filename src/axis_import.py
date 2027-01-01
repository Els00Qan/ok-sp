"""Local, bounded conversion of Silver Palace Lab SP1 shares into OK-SP axes."""
import base64
import binascii
from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit
import zlib

from i18n import t
from role_policy import AxisFormatError, axis_object, clean_axis_name, validated_import
from silver_match import ROLES, valid_party

MAX_SOURCE = 256 * 1024
MAX_JSON = 512 * 1024
LAB_PATH = '/toy/silver-palace-lab/index.html'
TYPES = {'BasicAttack': '普攻', 'ChargeAttack': '蓄力攻击', 'SelfSkill': '技能',
         'Ultimate': '绝技', 'ChainSkill': '奇袭技', 'AssistantAttack': '助战', 'Execution': '处决'}


class LongSkillRequired(ValueError):
    """A valid long press needs an explicit duration estimate before conversion."""


@dataclass(frozen=True)
class Preview:
    axis: dict
    lines: tuple
    notes: tuple


def _payload(source):
    if not isinstance(source, str) or len(source) > MAX_SOURCE:
        raise ValueError(t('排轴文件或链接过大'))
    source = source.strip().lstrip('\ufeff').strip()
    if not source.startswith(('{', 'SP1-', 'https://', 'http://')):
        # Extract embedded SP1 share code from pasted Bilibili share copy-text (never bypasses http:// rejection).
        sp1_hit = re.search(r'SP1-[A-Za-z0-9_-]+={0,2}', source)
        if sp1_hit:
            source = sp1_hit.group(0)
    if source.startswith('https://'):
        try:
            url = urlsplit(source)
            codes = parse_qs(url.query, keep_blank_values=True, max_num_fields=32).get('share', [])
        except ValueError:
            codes = []
        if (len(codes) != 1 or url.netloc.lower() not in ('www.bilibili.com', 'bilibili.com')
                or url.path.rstrip('/') not in (LAB_PATH, LAB_PATH.rsplit('/', 1)[0])):
            raise ValueError(t('请粘贴带 share 参数的白银之城排轴分享链接'))
        source = codes[0]
    if source.startswith('SP1-'):
        code = source[4:]
        if not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', code):
            raise ValueError(t('SP1 分享码不完整或已损坏'))
        try:
            raw = base64.b64decode(code + '=' * (-len(code) % 4), altchars=b'-_', validate=True)
            reader = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = reader.decompress(raw, MAX_JSON + 1)
            if len(data) > MAX_JSON or not reader.eof or reader.unused_data:
                raise ValueError
            source = data.decode('utf-8-sig')
        except (ValueError, binascii.Error, zlib.error) as exc:
            raise ValueError(t('SP1 分享码不完整或已损坏')) from exc
    if not source.startswith('{'):
        raise ValueError(t('请提供 SP1 分享码、分享链接或排轴 JSON'))
    try:
        data = json.loads(source, object_pairs_hook=axis_object)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(t('无法读取排轴 JSON')) from exc
    if not isinstance(data, dict):
        raise ValueError(t('无法读取排轴 JSON'))
    return data


def _name(value):
    if isinstance(value, str):
        value = re.sub(r'[\s<>:"/\\|?*\u202a-\u202e\u2066-\u2069]+', ' ', value).strip()[:32].strip()
        name, error = clean_axis_name(value)
        if not error:
            return name
    return t('导入轴')


def native_preview(data):
    axis = validated_import(data)
    axis['name'] = _name(data.get('name'))
    entry, opener = axis['entry'], axis['opener']
    lines = []
    if opener:
        lines.append(t('初始切人') + ' · ' + str(opener))
    if entry:
        lines.append(t('入场脚本') + ' · ' + entry)
    if axis.get('fallback'):
        lines.append(t('兜底脚本') + ' · ' + axis['fallback'])
    for rid, row in axis['roles'].items():
        lines.append(t(ROLES[rid]['name']) + ' · ' + row['script'])
    if 'timeline' in axis:
        lines.insert(0, timeline_label(axis['timeline']))
    return Preview(axis, tuple(lines), ())


def share_json(axis, name):
    """Only export fields understood by the importer, never local metadata."""
    name, error = clean_axis_name(name)
    if error:
        raise ValueError(t(error))
    data = dict(validated_import(axis), name=name)
    text = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    if len(text.encode('utf-8')) > MAX_SOURCE:
        raise ValueError(t('排轴文件或链接过大'))
    return text


def timeline_label(timeline):
    party = ' / '.join(t(ROLES[rid]['name']) for rid in timeline['team'])
    return party + ' · ' + t('按顺序循环' if timeline['repeat'] else '按顺序执行一次')


def _team(rows):
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError(t('需要完整的四人编队'))
    party = [None] * 4
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(t('需要完整的四人编队'))
        slot, rid = row.get('slot'), str(row.get('characterId'))
        if type(slot) is not int or not 0 <= slot < 4 or party[slot] is not None:
            raise ValueError(t('角色未知、重复或队伍位置无效'))
        party[slot] = rid
    if not valid_party(party):
        raise ValueError(t('角色未知、重复或队伍位置无效'))
    return party


def _events(rows, party):
    if not isinstance(rows, list) or not rows:
        raise ValueError(t('这份排轴没有可执行的动作'))
    events = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(t('第 {i} 步的数据格式无效', i=i))
        slot, tick, action = row.get('slot'), row.get('startTick'), row.get('actionId')
        if type(slot) is not int or not 0 <= slot < 4:
            raise ValueError(t('第 {i} 步的角色槽位无效', i=i))
        if type(tick) is not int or not 0 <= tick <= 6000 or (events and tick < events[-1][0]):
            raise ValueError(t('第 {i} 步的时间刻度无效或早于上一步', i=i))
        if row.get('timeBasis', 'display') != 'display':
            raise ValueError(t('第 {i} 步未使用显示时间', i=i))
        if not isinstance(action, str) or not re.fullmatch(r'[a-zA-Z0-9_]{1,120}', action):
            raise ValueError(t('第 {i} 步的动作编号无效', i=i))
        if not action.startswith(party[slot] + '_'):
            raise ValueError(t('第 {i} 步的动作与第 {slot} 位角色不匹配', i=i, slot=slot + 1))
        # SP1 stores a dodge as <characterId>_dodge, without a skill ID.
        if action == party[slot] + '_dodge':
            kind = 'dodge'
        else:
            kind = action.rsplit('_', 1)[1]
            if kind not in TYPES or not re.fullmatch(r'[0-9]+_[0-9]+(?:_[a-zA-Z0-9]+)*_[a-zA-Z]+', action):
                raise ValueError(t('第 {i} 步暂不支持动作 {action}，未导入', i=i, action=action))
        events.append((tick, slot, kind, action))
    return events


def _lab(data, *, include_execution=False, include_long_skill=False):
    party = _team(data.get('team'))
    events = _events(data.get('steps'), party)
    settings = data.get('rotationSettings', {})
    if not isinstance(settings, dict):
        raise ValueError(t('无法读取排轴 JSON'))
    commands, ticks, lines = [], [], []
    notes = [t('按显示时间估算节奏，每刻约 0.1 秒。切人确认和技能动画可能延长实际用时。')]
    current = opener = None
    used = set()
    for i, (tick, slot, kind, action) in enumerate(events):
        parts = []
        first = current is None and kind not in ('AssistantAttack', 'Execution')
        if kind not in ('AssistantAttack', 'Execution') and slot != current:
            if current is None:
                opener = slot + 1
                ticks.append(tick)
            else:
                parts.append(f'switch({slot + 1})')
            current = slot
            used.clear()
        if kind == 'dodge':
            parts.append('dodge')
        elif kind == 'BasicAttack':
            parts.append('l_click')
        elif kind == 'ChargeAttack':
            # No key-up time in SP1. Limit a speculative hold even for a long gap.
            gap = events[i + 1][0] - tick if i + 1 < len(events) else 10
            seconds = min(2., max(.2, (gap or 10) / 10))
            parts.append(f'l_hold({seconds:g})')
            notes.append(t('蓄力按相邻动作间隔估算，最长 2 秒。请核对长按时间。'))
        elif kind == 'SelfSkill':
            if '_long_' in action or '_hold_' in action:
                if include_long_skill is not True:
                    raise LongSkillRequired(t('第 {i} 步需要长按技能。请勾选估算长按 E 后重新预览。', i=i+1))
                gap = events[i + 1][0] - tick if i + 1 < len(events) else 8
                seconds = min(1.8, max(.4, (gap or 8) / 10))
                parts.append(f'holdE({seconds:g})')
                notes.append(t('长按技能按相邻动作间隔估算，最长 1.8 秒。请核对长按时间。'))
            elif 'E' in used:
                # A plain E is only attempted once per visit by ComboAxis.
                parts.append('holdE(.06)')
                notes.append(t('同次上场连续释放技能时，后续 E 按 0.06 秒短按处理，不检查图标亮度。'))
            else:
                parts.append('E')
                used.add('E')
        elif kind == 'Ultimate':
            parts.append('Q')
        elif kind == 'ChainSkill':
            notes.append(t('奇袭技只安排切人，不额外按键。'))
        elif kind=='Execution' and include_execution is True:
            if current==slot:
                parts.append('execute')
                notes.append(t('处决仅在两帧确认红圈 F 后尝试一次，超时跳过。'))
            else:
                notes.append(t('处决角色与当前出战角色不符，仅在预览中标记。'))
        elif kind=='AssistantAttack':
            notes.append(t('助战仅在预览中标记。'))
        elif kind=='Execution':
            notes.append(t('未启用处决转换，仅在预览中标记。'))
        if (i and tick == events[i-1][0]) or data['steps'][i].get('detachAtRelease'):
            notes.append(t('同刻动作按原顺序串行执行，脱手和并行动画无法精确复现。'))
        commands.extend(parts)
        ticks.extend([tick] * len(parts))
        show = list(parts)
        if first:
            show.insert(0, f'switch({opener})')
        label = '闪避' if kind == 'dodge' else TYPES[kind]
        lines.append(f"{i+1:02}   {tick/10:5.1f}s   {slot+1} {t(ROLES[party[slot]]['name'])}   "
                     f"{t(label)}   →   {', '.join(show) or t('不额外按键')}")
    if not commands or not opener or not any(c for c in commands if not c.startswith('switch(')):
        raise ValueError(t('这份排轴没有可执行的动作'))
    entry = ','.join(commands)
    timeline = dict(team=party, repeat=settings.get('mode') == 'repeatable',
                    ticks=[v - ticks[0] for v in ticks])
    axis = validated_import(dict(version=3, opener=opener, entry=entry, roles={}, timeline=timeline))
    axis['name'] = _name(data.get('title'))
    return Preview(axis, (timeline_label(timeline), *lines), tuple(dict.fromkeys(notes)))


def preview_axis(source, *, include_execution=False, include_long_skill=False):
    """No network, file writes, imports of user code or game input."""
    try:
        data = _payload(source)
        return (_lab(data, include_execution=include_execution, include_long_skill=include_long_skill)
                if 'team' in data or 'steps' in data else native_preview(data))
    except AxisFormatError as exc:
        raise ValueError(t(str(exc))) from exc


def read_source(path):
    try:
        with Path(path).open('rb') as handle:
            content = handle.read(MAX_SOURCE + 1)
        if len(content) > MAX_SOURCE:
            raise ValueError(t('排轴文件或链接过大'))
        return content.decode('utf-8-sig')
    except (OSError, UnicodeError) as exc:
        raise ValueError(t('无法读取排轴文件，请选择 UTF-8 文本或 JSON')) from exc
