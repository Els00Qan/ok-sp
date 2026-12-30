"""Bounded, data-only conversion of recorded actions into a native axis.

This module only converts an already-captured list of action triples. It never
reads input devices, records keys, touches the network or writes files.
"""
import math
import re

from axis_import import Preview, timeline_label
from combo_engine import MAX_ARG
from i18n import t
from role_policy import clean_axis_name, validated_import
from silver_match import ROLES, valid_party

ACTIONS = ('E', 'Q', 'attack', 'switch', 'execute')
MAX_TIME = 600.0       # validated_timeline stores ticks 0..6000 at 0.1 s each
TAP_SECONDS = .2       # shorter presses stay plain clicks / plain skills
_BAD_NAME = re.compile(r'[\s<>:"/\\|?*\u202a-\u202e\u2066-\u2069]+')


def _name(value):
    if isinstance(value, str):
        value = _BAD_NAME.sub(' ', value).strip()[:32].strip()
        name, error = clean_axis_name(value)
        if not error:
            return name
    return t('录制轴')


def _team(value):
    if not valid_party(value):
        raise ValueError(t('角色未知、重复或队伍位置无效'))
    return list(value)


def _time(value, previous, number):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(t('第 {i} 个事件的时间无效', i=number))
    value = float(value)
    if value < 0 or value > MAX_TIME:
        raise ValueError(t('第 {i} 个事件的时间无效', i=number))
    if previous is not None and value < previous:
        raise ValueError(t('第 {i} 个事件未按时间排序', i=number))
    return value


def _duration(value, number):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(t('第 {i} 个事件的按住时长无效', i=number))
    value = float(value)
    if value < 0:
        raise ValueError(t('第 {i} 个事件的按住时长无效', i=number))
    return value


def _number(value):
    # All emitted hold durations are > TAP_SECONDS, so general formatting never
    # uses exponent notation here while keeping enough precision for a hold.
    return f'{value:.10g}'


def build_recording(team, events, *, name='', repeat=False, opener=1):
    """Convert recorded ``(seconds, action, value)`` triples to a Preview.

    ``action`` is one of ``E``, ``Q``, ``attack``, ``switch`` or ``execute``.
    The third field is the held duration in seconds, except for ``switch``
    where it is the verified 1..4 slot number. ``execute`` is rejected until
    it has a reviewed mapping. The returned axis has the same shape as an
    imported native timeline and can be saved by ``Policies.import_axis``.
    """
    party = _team(team)
    if type(opener) is not int or not 1 <= opener <= 4:
        raise ValueError(t('初始切人槽位必须是 1 到 4'))
    if type(repeat) is not bool:
        raise ValueError(t('重复选项必须是开关值'))
    if not isinstance(events, (list, tuple)) or not events:
        raise ValueError(t('这份排轴没有可执行的动作'))

    commands, times, holds, slots = [], [], [], []
    previous = base = current = None
    current = opener
    for number, row in enumerate(events, 1):
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            raise ValueError(t('第 {i} 个事件无效', i=number))
        seconds, action, value = row
        seconds = _time(seconds, previous, number)
        previous = seconds
        if base is None:
            base = seconds
        if not isinstance(action, str) or action not in ACTIONS:
            raise ValueError(t('第 {i} 个事件的动作暂不支持，未导入', i=number))
        if action == 'execute':
            raise ValueError(t('第 {i} 个事件的处决动作暂不支持，未导入', i=number))

        duration = 0.
        if action == 'switch':
            if type(value) is not int or not 1 <= value <= 4:
                raise ValueError(t('第 {i} 个事件的切人槽位无效', i=number))
            current = value
            command = f'switch({current})'
        else:
            held = _duration(value, number)
            if action == 'attack':
                if held > MAX_ARG['l_hold']:
                    raise ValueError(t('第 {i} 个事件的按住时长过长', i=number))
                if held <= TAP_SECONDS:
                    command = 'l_click'
                else:
                    command = f'l_hold({_number(held)})'
                    duration = held
            elif action == 'E':
                if held > MAX_ARG['holdE']:
                    raise ValueError(t('第 {i} 个事件的按住时长过长', i=number))
                if held <= TAP_SECONDS:
                    command = 'E'
                else:
                    command = f'holdE({_number(held)})'
                    duration = held
            else:  # Q
                if held > MAX_ARG['Q']:
                    raise ValueError(t('第 {i} 个事件的按住时长过长', i=number))
                if held <= TAP_SECONDS:
                    command = 'Q'
                else:
                    command = f'Q({_number(held)})'
                    duration = held
        commands.append(command)
        times.append(seconds)
        holds.append(duration)
        slots.append(current)

    if not any(not command.startswith('switch(') for command in commands):
        raise ValueError(t('这份排轴没有可执行的动作'))
    entry = ','.join(commands)

    # Events are chronological. Only the next start can be the first overlap.
    overlap = any(hold and following < start + hold - 1e-9
                  for start, hold, following in zip(times, holds, times[1:]))
    notes = []
    if overlap:
        notes.append(t('检测到重叠的长按动作，已按记录顺序串行排入；执行可能被延后，请核对长按时间。'))

    # Like axis_import, the first recorded action starts the normalized timeline
    # while later events keep their relative gaps in tenths of a second.
    ticks = [0] + [int(round((value - base) * 10)) for value in times]
    timeline = dict(team=party, repeat=repeat, ticks=ticks)
    axis = validated_import(dict(version=3, opener=opener, entry=entry, roles={}, timeline=timeline))
    axis['name'] = _name(name)

    labels = {'E': '技能', 'Q': '绝技', 'attack': '普攻', 'switch': '切人'}
    lines = [timeline_label(timeline)]
    for number, ((seconds, action, _), command, slot) in enumerate(
            zip(events, commands, slots), 1):
        role = t(ROLES[party[slot - 1]]['name'])
        lines.append(f"{number:02}   {seconds:5.2f}s   {slot} {role}   "
                     f"{t(labels[action])}   →   {command}")
    return Preview(axis, tuple(lines), tuple(dict.fromkeys(notes)))
