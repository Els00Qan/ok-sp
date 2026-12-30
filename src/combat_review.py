"""战斗复盘：只读 journal 快照的纯函数筛选与 PySide6 非模态时间线对话框。"""
import json
import math
from bisect import bisect_right
from collections import Counter
from typing import NamedTuple
from datetime import datetime
from focus_review import cooldown_review, focus_summary, review_record
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QTableWidget, QTableWidgetItem, QVBoxLayout
from qfluentwidgets import isDarkTheme
from shiboken6 import isValid as _qt_is_valid
import i18n
KIND_LABELS = {'defense':'防御','trial_end':'挑战结束','trial_stats':'挑战统计','rotation': '打轴', 'input': '输入', 'state': '画面状态', 'error': '错误', 'skill_feedback': '技能复核', 'combat_focus': '焦点', 'configure': '配置', 'setup_cached': '设置缓存',
               'cancel_setup': '取消核对', 'hotel_move_skipped': '移动跳过', 'hotel_entry_skipped': '入住跳过', 'defense_skipped': '防御跳过', 'attack_resumed': '普攻恢复', 'background_attack': '后台普攻', 'hotel_cursor': '光标恢复'}
KIND_LABELS.update(defense_feedback='防御复核', attack_feedback='普攻复核', defense_hp='防御后生命条',
                   rotation_recheck='出招前复查', rotation_tap='普攻点按', rotation_release='长按记录')
DEFENSE_DECISIONS = dict(first='按键提示', repeat='持续提示补按', latched='同一提示，保持等待',
                         ray='光线预警', ray_pending='红光，暂停进攻等待闪避',
                         ray_cancelled='取消待闪避', ray_latched='同一光线，未重复发送',
                         pair_rejected='图标和文字未同时确认', hud_missing='战斗界面不清',
                         disabled='防御开关已关闭', binding_missing='未读到防御键位',
                         expired='已超过闪避期限', mode_changed='战斗模式已变更',
                         stale_frame='画面已超时', profile_disabled='角色方案未启用该防御')
DEFENSE_SOURCES = dict(ray='光线', audio_ray='光线与声音', prompt='按键与文字')
REFUSALS = dict(battle_unverified='战斗画面未确认', before_press='按下前复查未通过',
                covered='游戏窗口被遮挡', disabled='此操作未启用', focus_changed='前后台已切换',
                hotkey='快捷键按下中', invalid_target='目标窗口无效', manual_input='检测到手动输入',
                minimized='游戏已最小化', mouse_guard='鼠标保护未放行', not_allowed='当前不允许输入',
                size_changed='窗口尺寸已变化', target_changed='目标窗口已变化',
                release_pending='等待释放先前按键', already_held='该键已按下', hold_conflict='持键冲突',
                invalid_duration='持续时间无效', invalid_action='操作无效')
HP_REASONS = dict(slot_unknown='主控槽位不清', switched='主控变化', role_unknown='角色头像不清',
                  bar_unknown='生命条不清或有遮挡', baseline_missing='预警时读数中断',
                  time_unknown='按下时间未知', expired='观察超时', interrupted='战斗画面中断',
                  capture_lost='采图中断', overlap='相邻防御的观察时间重叠', mixed='生命条出现反向变化')
FEEDBACK = dict(cleared='连续两帧未见提示', changed='提示切换', persistent='提示持续，效果未确认',
                uncertain='提示不稳定', rearmed='出现新提示', interrupted='复核中断',
                scene_still='画面变化不足，不补按', hold_uncertain='角色区域静止，未补按',
                retry_hold='角色区域静止，尝试恢复', reposted='已重新投递普攻', retry_refused='普攻补按未发送',
                capture_lost='画面中断，已停止复核')
COLS = ('时间', '类型', '回合', '队伍', '槽位', '步骤', '按键', '详情')
THEMES = {'dark': dict(bg='#17171e', panel='#1d1d26', alt='#20202a', head='#27272c', ink='#f3f4fa', dim='#a3a4b3', edge='#2a2a34', sel='#15283a'), 'light': dict(bg='#f8f9fc', panel='#ffffff', alt='#f3f5f9', head='#ebedf2', ink='#191c26', dim='#5f6574', edge='#dfe2ea', sel='#e2f1ff')}
STYLE = """QDialog{background:%(bg)s;color:%(ink)s} QLabel{color:%(ink)s;background:transparent}
QComboBox,QLineEdit,QTableWidget{background:%(panel)s;color:%(ink)s;border:1px solid %(edge)s;border-radius:6px;padding:4px 8px}
QTableWidget{alternate-background-color:%(alt)s;border-radius:8px} QHeaderView::section{background:%(head)s;color:%(dim)s;border:none;border-bottom:1px solid %(edge)s;padding:5px 8px}
QComboBoxPrivateContainer,QComboBox QAbstractItemView{background:%(panel)s;color:%(ink)s;selection-background-color:%(sel)s;selection-color:%(ink)s}
QTableWidget::item:selected{background:%(sel)s;color:%(ink)s} QTableCornerButton::section{background:%(head)s;border:none}
QLabel#title{font-size:17px;font-weight:600} QLabel[ink="dim"]{color:%(dim)s}"""
OPEN_DIALOGS = set()
SKILL_KEYS = ('E', 'Q', 'holdE')
DEFENSE_KEYS = {'guard', 'dodge', 'pending'}
STALE_GAP = 5.0
DIM_REASON = '图标已连续两帧变暗'
SWITCH_REASON = '切人已确认'
FEEDBACK_LIMIT_MS = {'E': 1500.0, 'Q': 5000.0}
EMPTY_DIFF_HINT = '暂无回合记录，完成一场战斗后再来对比吧。'
def _num(value, default=0.0):
    try: return float(value)
    except (TypeError, ValueError): return default
def format_time(value):
    """把 Unix 时间戳显示为本地 时:分:秒.毫秒。"""
    if value is None: return '—'
    try: ts = float(value)
    except (TypeError, ValueError): return '—'
    try: dt = datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError): return '—'
    return dt.strftime('%H:%M:%S.') + f'{dt.microsecond // 1000:03d}'
def _int(value):
    try: return int(value)
    except (TypeError, ValueError): return None
def _text(value):
    return json.dumps(value, ensure_ascii=False, default=str, separators=(',', ':')) if isinstance(value, (dict, list, tuple)) else str(value)
def _blank(value): return value is None or value in ('', 'all', '全部')
def sort_records(records):
    """按 time、seq 升序返回记录副本，不修改输入。"""
    return [dict(review_record(r)) for r in sorted(records, key=lambda r: (_num(r.get('time')), _num(r.get('seq'))))]
def filter_records(records, kind='all', team='all', round_no='all', text='', *, round=None, keyword=None, query=None, localized=False):
    """纯函数筛选：类型/队伍/轮次精确匹配，关键词空白分词且全部命中；结果按时间排序。"""
    round_no = round if round is not None else round_no
    text = text or keyword or query or ''
    kinds = None if _blank(kind) else ((kind,) if isinstance(kind, str) else tuple(kind))
    wanted = None if _blank(round_no) else _int(round_no)
    words = [w.casefold() for w in str(text).split() if w]
    result = []
    for r in sort_records(records):
        if kinds is not None and r.get('kind') not in kinds: continue
        if not _blank(team) and str(r.get('team', '')) != str(team): continue
        if not _blank(round_no) and (wanted is None or _int(r.get('round')) != wanted): continue
        if words:
            hay = ' '.join([str(KIND_LABELS.get(r.get('kind'), r.get('kind', ''))), describe_record(r)] +
                           [f'{k}:{_text(v)}' for k, v in r.items() if k not in ('time', 'seq', 'kind', 'point') and v is not None]).casefold()
            if isinstance(r.get('_after_defense'), _DefenseTiming):
                hay += ' ' + r['_after_defense'].text().casefold()
            if isinstance(r.get('_entry'), _EntryTiming):
                hay += ' ' + r['_entry'].text().casefold()
            if isinstance(r.get('_visit'), _Visit):
                hay += ' ' + r['_visit'].text().casefold()
            if localized:
                hay += ' ' + ' '.join((i18n.t(KIND_LABELS.get(r.get('kind'), '详情')),
                                        _display_team(r.get('team')), _display_record(r))).casefold()
            if any(w not in hay for w in words): continue
        result.append(r)
    return result
filter_events = filter_timeline = filter_records

def rounds(records):
    return sorted(n for n in {_int(r.get('round')) for r in records if r.get('kind') == 'rotation'} if n is not None)

def _is_defense(record):
    key = str(record.get('key') or '')
    reason = str(record.get('reason') or '')
    return key in DEFENSE_KEYS or reason in ('等待红光闪避','防御优先','防御闪避')
def _waiting_dodge(record):
    return record.get('key') == 'pending' or record.get('reason') == '等待红光闪避'

def _defense_key(record):
    return 'pending' if _waiting_dodge(record) else str(record.get('key') or '防御')

def _confirmed(record):
    return bool(record.get('sent')) or bool(record.get('pressed'))
def _rows(records):
    return sort_records([r for r in records if isinstance(r, dict)])
def _slot(record):
    slot = _int(record.get('slot'))
    return slot if slot is not None and 1 <= slot <= 4 else None
def _ts(value):
    if value is None or isinstance(value, bool): return None
    value = _num(value, None)
    return value if value is not None and math.isfinite(value) else None

def _push_segment(segments, slot, start, end):
    if end > start:
        segments.append({'slot': slot, 'start': start, 'end': end, 'seconds': round(end - start, 3)})

def field_segments(records, max_gap=STALE_GAP):
    """按 rotation 槽位变化估算站场区间；跳过缺失时间/槽位，间隔超过 max_gap 时按过期断开。"""
    segments = []
    current = None
    for r in _rows(records):
        if r.get('kind') != 'rotation': continue
        slot, ts = _slot(r), _ts(r.get('time'))
        if slot is None or ts is None: continue
        if current is None:
            current = [slot, ts, ts]
        elif slot == current[0]:
            if ts - current[2] > max_gap:
                _push_segment(segments, current[0], current[1], current[2])
                current = [slot, ts, ts]
            else:
                current[2] = ts
        else:
            end = ts if ts - current[2] <= max_gap else current[2]
            _push_segment(segments, current[0], current[1], end)
            current = [slot, ts, ts]
    if current is not None:
        _push_segment(segments, current[0], current[1], current[2])
    return segments

def _dim_review(record):
    if record.get('kind') != 'skill_feedback' or str(record.get('reason') or '') != DIM_REASON:
        return None
    key = str(record.get('key') or '')
    if key not in ('E', 'Q'): return None
    elapsed = record.get('elapsed_ms')
    if elapsed is not None:
        ms = _num(elapsed, None)
        if ms is None or not math.isfinite(ms) or ms < 0 or ms > FEEDBACK_LIMIT_MS[key]: return None
    slot = _slot(record)
    return (slot, key) if slot is not None else None

def character_summary(records, max_gap=STALE_GAP):
    """按槽位统计：站场估时、已确认 E/Q 输入、图标变暗复核、防御中断。"""
    rows = _rows(records)
    chars = {}
    def entry(slot):
        return chars.setdefault(slot, {'slot': slot, 'on_field_seconds': 0.0, 'on_field_segments': 0,
                                       'e_inputs': 0, 'q_inputs': 0, 'hold_e_inputs': 0, 'drops': 0,
                                       'dim_reviews': 0, 'dim_e': 0, 'dim_q': 0, 'defense_interrupts': 0})
    for seg in field_segments(rows, max_gap):
        c = entry(seg['slot'])
        c['on_field_seconds'] += seg['end'] - seg['start']
        c['on_field_segments'] += 1
    for r in rows:
        if r.get('kind') == 'rotation':
            slot = _slot(r)
            if slot is None: continue
            key = str(r.get('key') or '')
            if key in SKILL_KEYS and not _is_defense(r) and _confirmed(r):
                c = entry(slot)
                if key == 'Q':
                    c['q_inputs'] += 1
                else:
                    c['e_inputs'] += 1
                    if key == 'holdE': c['hold_e_inputs'] += 1
            if _is_defense(r) and not _waiting_dodge(r):
                entry(slot)['defense_interrupts'] += 1
        elif r.get('kind') == 'skill_feedback':
            if r.get('delivered', True) is not True:
                continue
            if cooldown_review(r):
                c = entry(_slot(r))
                c['cooldown_reviews'] = c.get('cooldown_reviews', 0) + 1
            if (r.get('reason') == '资源条连续下降' and _slot(r) and r.get('key') == 'E'
                    and 0 <= _num(r.get('elapsed_ms'),-1) <= FEEDBACK_LIMIT_MS['E']):
                entry(_slot(r))['drops'] += 1
            review = _dim_review(r)
            if review:
                slot, key = review
                c = entry(slot)
                c['dim_reviews'] += 1
                c['dim_' + key.lower()] += 1
    for c in chars.values():
        c['on_field_seconds'] = round(c['on_field_seconds'], 3)
    return [chars[slot] for slot in sorted(chars)]
character_stats = role_summary = character_summary

class _EntryTiming(NamedTuple):
    switch_ms: int | None = None
    first: str = ''
    first_ms: int | None = None
    skill: str = ''
    skill_ms: int | None = None

    def observe(self, row, elapsed):
        if self.skill or row.get('sent') is not True or _is_defense(row):
            return self
        key = row.get('key')
        if row.get('kind') == 'rotation_tap' or key in ('tap', 'attack'):
            if self.first:
                return self
            label = '长 A' if row.get('held_skill') is True else 'A'
            return self._replace(first=label, first_ms=elapsed)
        if key in SKILL_KEYS:
            label = '长 E' if key == 'holdE' or (key == 'E' and row.get('held_skill') is True) else key
            return self._replace(first=self.first or label,
                                 first_ms=self.first_ms if self.first else elapsed,
                                 skill=label, skill_ms=elapsed)
        return self

    def text(self, render=str.format):
        parts = []
        if self.switch_ms is not None:
            parts.append(render('切人耗时 {ms} 毫秒', ms=self.switch_ms))
        if self.first:
            parts.append(render('首招 {action}，切入后 {ms} 毫秒',
                                action=render(self.first), ms=self.first_ms))
        if self.skill and self.skill != self.first:
            parts.append(render('首个技能 {action}，切入后 {ms} 毫秒',
                                action=render(self.skill), ms=self.skill_ms))
        return ' · '.join(parts)


class _Visit(NamedTuple):
    seconds: float
    e: int
    q: int
    taps: int
    observations: tuple
    exit_ms: int | None = None

    def text(self, render=str.format):
        skills = (render('本段 E ×{e}，Q ×{q}', e=self.e, q=self.q) if self.e or self.q
                  else render('本段未见 E/Q'))
        duration = render('在场约 {s} 秒，点按普攻 {n} 次', s=f'{self.seconds:.2f}', n=self.taps)
        parts = [skills, duration]
        if self.exit_ms is not None:
            parts.append(render('末招到切人请求 {ms} 毫秒', ms=self.exit_ms))
        return ' · '.join(parts + [render(tag) for tag in self.observations])


def _visit(start, end, actions, request_at=None):
    # Only successful dispatches count. A cooldown sample or an interruption
    # can coexist with an empty visit but cannot prove why a cast was skipped.
    skills = Counter()
    taps = 0
    tags = {}
    zero = 0
    last_attack = None
    for r in actions:
        sent = r.get('sent') is True
        if (sent and not _is_defense(r) and (r.get('kind') == 'rotation_tap'
                or r.get('key') in (*SKILL_KEYS, 'tap', 'attack'))):
            last_attack = _ts(r.get('time'))
        if r.get('kind') == 'rotation_tap':
            taps += int(sent)
            continue
        key = r.get('key')
        if key == 'tap' and sent:
            # Role-specific follow-ups are sent as typed rotation commands.
            # Filler uses rotation_tap and is counted separately above.
            taps += 1
        if key in SKILL_KEYS and not _is_defense(r):
            if sent:
                skills['Q' if key == 'Q' else 'E'] += 1
            elif r.get('pressed') is True:
                tags['已按下，送达未确认'] = None
        elif sent and not key:
            tags['存在未标明的按键'] = None
        if _is_defense(r) and not _waiting_dodge(r):
            tags['防御中断'] = None
        if r.get('reason') in ('组合技，补充辅助', '组合技，核对辅助技能', '等待辅助技能反馈'):
            tags['核对辅助技能'] = None
        if r.get('ammo') == 0 or (r.get('lance') == 0 and r.get('heavy') == 0):
            zero += 1
        for field, tag in (('cd_e', '有 E 冷却记录'), ('cd_q', '有 Q 冷却记录')):
            if (_ts(r.get(field)) or 0) > 0:
                tags[tag] = None
    if zero >= 2:
        tags['多次读到弹药为零'] = None
    exit_ms = None
    if last_attack is not None and request_at is not None and last_attack <= request_at:
        # Includes real animation time and defensive interruptions, not idle time.
        exit_ms = round((request_at-last_attack)*1000)
    return _Visit(end-start, skills['E'], skills['Q'], taps, tuple(tags), exit_ms)


class _DefenseTiming(NamedTuple):
    move: str
    first: str
    elapsed_ms: int
    switched: bool

    def text(self, render=str.format):
        label = render('防御后首招 {action}，{move}后 {ms} 毫秒', action=render(self.first),
                       move=render('化解' if self.move == 'guard' else '闪避'), ms=self.elapsed_ms)
        return label + (' · ' + render('期间已确认切人') if self.switched else '')


def _defense_returns(rows, max_gap):
    """Pair the last delivered defense with the next sent attack on a continuous log."""
    start = last_seq = None
    switched = False
    for row in rows:
        row.pop('_after_defense', None)
        kind, seq, ts = row.get('kind'), row.get('seq'), _ts(row.get('time'))
        if (ts is None or type(seq) is not int or
                kind in ('configure', 'trial_end', 'trial_stats', 'combat_focus', 'error') or
                row.get('reason') in ('已确认编队', '手动操作，暂停打轴', '已检测到换人，复核后续轴')):
            start = None
            continue
        if start is not None and (seq != last_seq + 1 or not 0 <= ts-start <= max_gap):
            start = None
        last_seq = seq
        if kind == 'input':
            move = row.get('move')
            start = (ts if move in ('guard', 'dodge') and row.get('result') == 'sent'
                     and row.get('pressed') is True else None)
            switched = False
            continue
        if start is None or kind not in ('rotation', 'rotation_tap'):
            continue
        if (kind == 'rotation' and row.get('automatic') is not True
                or _slot(row) is None or _is_defense(row)):
            start = None
            continue
        if row.get('reason') == SWITCH_REASON:
            switched = True
        if row.get('sent') is not True:
            if row.get('pressed') is True:
                start = None
            continue
        if row.get('key') in ('1', '2', '3', '4'):
            continue
        ms = round((ts-start)*1000)
        first = _EntryTiming().observe(row, ms).first
        if first:
            row['_after_defense'] = _DefenseTiming(move, first, ms, switched)
        start = None


def review_timeline(records, max_gap=STALE_GAP):
    """Annotate complete automatic visits on copies before filtering the view.

    Switching can advance the rotation round mid-visit. Require two confirmed
    different slots and an uninterrupted journal, not matching round labels.
    """
    rows = sort_records([r for r in records if isinstance(r, dict)])
    _defense_returns(rows, max_gap)
    anchor, last, seq = None, None, None
    pending = None
    actions = []
    for r in rows:
        r.pop('_entry', None)
        r.pop('_visit', None)
        kind, ts, number = r.get('kind'), _ts(r.get('time')), r.get('seq')
        if (ts is None or type(number) is not int or kind in ('configure', 'trial_end', 'trial_stats')
                or ((anchor is not None or pending is not None) and number != seq + 1)):
            anchor = pending = None
        seq = number
        if kind not in ('rotation', 'rotation_tap'):
            continue
        slot = _slot(r)
        if (slot is None or ts is None or type(number) is not int
                or (kind == 'rotation' and r.get('team') != 'free'
                    and not (r.get('automatic') is True and
                             r.get('team') in ('detective', 'cinderella', 'longwind')))
                or r.get('reason') in ('已确认编队', '手动操作，暂停打轴', '已检测到换人，复核后续轴')):
            anchor = pending = None
            continue
        if last is not None and not 0 <= ts-last <= max_gap:
            anchor = pending = None
        last = ts
        # Count only delivered inputs. The timer for a switch uses a matching
        # operation ID and target. The next timer starts at actual confirmation.
        op = r.get('op_id')
        if kind == 'rotation' and r.get('key') in ('1', '2', '3', '4'):
            pending = ((op, int(r['key']), ts) if r.get('sent') is True
                       and type(op) is int and op > 0 and int(r['key']) != slot else None)
        if kind == 'rotation' and r.get('reason') == SWITCH_REASON:
            switch_ms = None
            if (pending and type(op) is int and pending[:2] == (op,slot)
                    and 0 <= ts-pending[2] <= max_gap):
                switch_ms = round((ts-pending[2])*1000)
            r['_entry'] = _EntryTiming(switch_ms)
            if anchor is not None and slot != _slot(anchor) and ts > start:
                request_at = pending[2] if switch_ms is not None else None
                anchor['_visit'] = _visit(start, ts, actions, request_at)
            pending = None
            anchor, start, actions = r, ts, []
        if anchor is not None:
            if _slot(anchor) != slot:
                anchor = None
            else:
                actions.append(r)
                if pending is None:
                    anchor['_entry'] = anchor['_entry'].observe(r, round((ts-start)*1000))
    return rows


def confirmed_switches(records):
    result = []
    for r in _rows(records):
        if r.get('kind') == 'rotation' and str(r.get('reason') or '') == SWITCH_REASON:
            slot = _slot(r)
            if slot is not None:
                result.append({'time': _ts(r.get('time')), 'slot': slot, 'record': r})
    # A missing timestamp must break the interval at its journal position.
    if all(_int(e['record'].get('seq')) is not None for e in result):
        result.sort(key=lambda e:_int(e['record']['seq']))
    return result

def switch_summary(records, max_gap=STALE_GAP):
    """统计确认切人、同槽位重复切人，以及剔除缺失/过期间隔后的确认切人间隔。"""
    records = list(records)
    events = confirmed_switches(records)
    intervals, repeats, previous = [], 0, None
    # A long burst can span multiple seconds without a switch. Keep that
    # interval if other timestamped rotation events bridge the gap.
    activity = sorted(ts for r in records if isinstance(r,dict) and r.get('kind')=='rotation'
                      and (ts := _ts(r.get('time'))) is not None)
    for event in events:
        ts, slot = event['time'], event['slot']
        if previous is not None:
            prev_ts, prev_slot = previous
            if ts is not None and prev_ts is not None:
                gap = ts - prev_ts
                covered = True
                if gap > max_gap:
                    a = bisect_right(activity, prev_ts)
                    b = bisect_right(activity, ts)
                    covered = all(y-x <= max_gap for x,y in zip(activity[a-1:b],activity[a:b]))
                if gap > 0 and covered:
                    intervals.append(round(gap, 3))
                if slot == prev_slot and 0 <= gap <= max_gap:
                    repeats += 1
        previous = (ts, slot)
    return {'confirmed': len(events), 'repeats': repeats, 'intervals': intervals,
            'interval_count': len(intervals),
            'min_interval': min(intervals) if intervals else None,
            'max_interval': max(intervals) if intervals else None,
            'avg_interval': round(sum(intervals) / len(intervals), 3) if intervals else None}
switch_stats = switch_summary

def defense_summary(records):
    """统计防御中断次数、按键分布、槽位分布与待闪避等待事件。"""
    records = _rows(records)
    rows = [r for r in records if r.get('kind') == 'rotation' and _is_defense(r)]
    keys = Counter(_defense_key(r) for r in rows)
    slots = Counter()
    pending = 0
    for r in rows:
        slot = _slot(r)
        if _waiting_dodge(r):
            pending += 1
        elif slot is not None:
            slots[slot] += 1
    result = {'total': len(rows)-pending, 'keys': dict(keys),
              'by_slot': {slot: slots[slot] for slot in sorted(slots)}, 'pending': pending}
    health = Counter(_hp_direction(r) for r in records if r.get('kind') == 'defense_hp')
    if health: result['health'] = dict(health)
    return result
defense_stats = defense_summary

def review_summary(records, max_gap=STALE_GAP):
    rows = _rows(records)
    return {'characters': character_summary(rows, max_gap),
            'switches': switch_summary(rows, max_gap),
            'defense': defense_summary(rows)}
combat_summary = review_summary

def describe_summary(summary, render=str.format):
    """Summarize observations, never inferring damage or parry success."""
    lines = []
    for c in summary.get('characters', []):
        line = render('{slot}号位：站场约 {elapsed}s · E 输入 {e} · Q 输入 {q} · 图标变暗复核 {dim}（E{de}/Q{dq}） · 防御中断 {count}',
                      slot=c['slot'], elapsed=f"{c['on_field_seconds']:.2f}", e=c['e_inputs'],
                      q=c['q_inputs'], dim=c['dim_reviews'], de=c['dim_e'], dq=c['dim_q'],
                      count=c['defense_interrupts'])
        for key, label in (('drops', ' · E 后资源下降 {n}'), ('cooldown_reviews', ' · 冷却复核 {n}'),
                           ('hold_e_inputs', ' · 含长按E {n}')):
            if c.get(key):
                line += render(label, n=c[key])
        lines.append(line)
    if not lines:
        lines.append(render('角色：暂无站场记录'))
    sw = summary.get('switches', {})
    interval = '—'
    if sw.get('interval_count'):
        interval = render('均 {mean}s（{lo}–{hi}s，{n} 段）', mean=f"{sw['avg_interval']:.2f}",
                          lo=f"{sw['min_interval']:.2f}", hi=f"{sw['max_interval']:.2f}", n=sw['interval_count'])
    lines.append(render('切人：确认 {confirmed} 次 · 重复 {repeated} 次 · 确认切人间隔 {interval}',
                        confirmed=sw.get('confirmed', 0), repeated=sw.get('repeats', 0), interval=interval))
    defense = summary.get('defense', {})
    labels = {'guard':'格挡','dodge':'闪避','防御':'防御类型未知'}
    keys = render('、').join(f'{render(labels[k]) if k in labels else k}×{v}'
                           for k,v in defense.get('keys', {}).items() if k != 'pending') or '—'
    line = render('防御中断：{count} 次（{keys}）', count=defense.get('total', 0), keys=keys)
    if defense.get('pending'):
        line += ' · ' + render('等待闪避') + ' ×' + str(defense['pending'])
    lines.append(line)
    if defense.get('health'):
        lines.append(_health_summary(defense['health'], render))
    return '\n'.join(lines)


def _hp_direction(row):
    before, after = _ts(row.get('hp_before')), _ts(row.get('hp_after'))
    if (row.get('reason') != 'measured' or not _slot(row)
            or before is None or after is None or not 0 <= before <= 100 or not 0 <= after <= 100):
        return 'unknown'
    expected = 'down' if after-before <= -3 else 'up' if after-before >= 3 else 'steady'
    return expected if row.get('direction') == expected else 'unknown'


def _health_summary(health, render=str.format):
    total = sum(health.values())
    unknown = health.get('unknown', 0)
    return render('防御前后生命条可比 {known}/{total} 次 · 下降 {down} · 回升 {up} · 未见明显变化 {stable} · 未知 {unknown}（仅估算变化，无法判定防御成败）',
                  known=total-unknown, total=total, down=health.get('down', 0),
                  up=health.get('up', 0), stable=health.get('steady', 0), unknown=unknown)


def _warning(record):
    return f"预警 #{record['warning_id']}" if record.get('warning_id') is not None else ''


def _refusal(record):
    reason = record.get('refused_by')
    return REFUSALS.get(reason, reason) if isinstance(reason, str) else ''


def _health_detail(r):
    direction = _hp_direction(r)
    if direction == 'unknown':
        text = '受伤未知 · ' + HP_REASONS.get(r.get('reason'), '有效读数不足')
    else:
        text = {'down': '生命条下降，可能受伤，来源不明', 'up': '生命条回升，受伤未知',
                'steady': '未见明显变化，受伤未知'}[direction]
        text += f" · 估计 {r['hp_before']}% → {r['hp_after']}%"
    bits = [_warning(r), text]
    if direction == 'unknown' and r.get('reason') == 'bar_unknown':
        if r.get('hp_red_tail') == 'before':
            bits.append('按键前已见生命条红色拖尾')
        elif r.get('hp_red_tail') == 'after':
            bits.append('按键后可见生命条红色拖尾')
    if r.get('input_seq') is not None: bits.append(f"输入 #{r['input_seq']}")
    seen = _ts(r.get('seen_at'))
    if seen is not None:
        bits.append('看见预警 0 ms')
        for field, label in (('decided_at', '决定'), ('sent_at', '按下'), ('observed_at', '观察')):
            value = _ts(r.get(field))
            bits.append(f'{label} +{round((value-seen)*1000)} ms' if value is not None and value >= seen
                        else f'{label}时间未知')
    return ' · '.join(bit for bit in bits if bit)

def _round_stats(records, round_no):
    wanted = _int(round_no)
    rows = [r for r in sort_records(records) if r.get('kind') == 'rotation' and _int(r.get('round')) == wanted]
    keys = Counter(str(r['key']) for r in rows if r.get('key') not in (None, ''))
    sends = Counter(str(r['key']) for r in rows if str(r.get('key') or '') in SKILL_KEYS and not _is_defense(r) and _confirmed(r))
    defense_rows = [r for r in rows if _is_defense(r)]
    defense_keys = Counter(_defense_key(r) for r in defense_rows)
    slots = sorted({_int(r.get('slot')) for r in rows if _int(r.get('slot')) is not None})
    steps = sorted({_int(r.get('step')) for r in rows if _int(r.get('step')) is not None})
    cds = {f: sorted({_num(r.get(f), None) for r in rows if _num(r.get(f), None) is not None}) for f in ('cd_e', 'cd_q')}
    buffs = sorted({_text(r['buff']) for r in rows if r.get('buff') not in (None, '', [], {})})
    team = next((str(r['team']) for r in rows if r.get('team') not in (None, '')), '')
    return {'round': wanted, 'events': len(rows), 'team': team, 'slots': slots, 'steps': steps, 'keys': dict(keys), 'e': sum(bool(r.get('e')) for r in rows),
            'q': sum(bool(r.get('q')) for r in rows), 'sends': dict(sends), 'defense': len(defense_rows), 'defense_keys': dict(defense_keys),
            'cd_e': cds['cd_e'], 'cd_q': cds['cd_q'], 'buff': buffs, 'last_reason': str(rows[-1].get('reason', '')) if rows else ''}
def round_summary(records):
    return [_round_stats(records, n) for n in rounds(records)]
def compare_rounds(records, left, right):
    a, b = _round_stats(records, left), _round_stats(records, right)
    return {'left': a, 'right': b, 'delta': {k: b[k] - a[k] for k in ('events', 'e', 'q')}}
def describe_record(record):
    k, r = record.get('kind'), review_record(record)
    if k == 'configure':
        return ' · '.join(title+('开' if r[key] else '关') for key,title in
                        (('live','助手'),('auto_combat','自动战斗'),('assume_combat','沿用游戏设置')) if key in r)
    if k == 'rotation_release':
        held = _int(r.get('held_ms'))
        action = {'attack':'长 A', 'E':'长 E'}.get(r.get('combat_action'), '')
        fields = (r.get('role'), action, f'{held} ms' if held is not None and held >= 0 else '',
                  r.get('reason'))
        return ' · '.join(x for x in fields if isinstance(x,str) and x) or '—'
    if k in ('rotation', 'rotation_recheck', 'rotation_tap'):
        reason = r.get('reason', '')
        if k == 'rotation_recheck':
            reason = {'new_frame':'新画面优先，暂缓出招', 'stale_frame':'画面超时，取消出招'}.get(reason, reason)
        if k == 'rotation_tap':
            reason = '已发送普攻点按' if r.get('sent') else '普攻点按未确认'
        bits = [reason, '' if r.get('key') in (None, '') else f"按键 {r['key']}", '' if r.get('slot') in (None, '') else f"槽位 {r['slot']}", '' if r.get('step') is None else f"步骤 {r['step']}"]
        if _warning(r): bits.append(_warning(r))
        if _refusal(r): bits.append(_refusal(r))
        if k == 'rotation_recheck' or _is_defense(r) or r.get('axis_resume') or reason == '防御后已续轴':
            stage = {'entry':'入场', 'timeline':'时间轴', 'role':'角色轴', 'fallback':'回退轴'}.get(r.get('axis_stage'))
            if stage and r.get('axis_index') is not None:
                bits.append(f"{stage}步骤 {r['axis_index']} {r.get('axis_step') or ''}".strip())
            if r.get('axis_presses'): bits.append(f"已按 {r['axis_presses']} 次")
            if r.get('axis_clicks'): bits.append(f"已点 {r['axis_clicks']} 次")
        if isinstance(r.get('route'), str) and r['route']: bits.append(f"计划 {r['route']}")
        left = _ts(r.get('window_left'))
        if left is not None and left >= 0: bits.append(f"剩余 {left:g} 秒")
        for f, n in (('e', 'E'), ('q', 'Q')):
            if f in r: bits.append(f"{n} {'未知' if r[f] is None else '亮' if r[f] else '暗'}")
        bits += [f"{n} {_text(r[f])}" for f, n in (('cd_e', 'E冷却'), ('cd_q', 'Q冷却')) if r.get(f) is not None]
        if 'volley_taps' in r:
            if r.get('sight')==100: bits.append('可见瞄准框')
            for field, label, levels in (('lance','钢弹',(0,33,67,100)),('heavy','重弹',(0,100))):
                value = r.get(field)
                if type(value) is int and value in levels:
                    bits.append(f'{label} {levels.index(value)}')
            taps = _int(r.get('volley_taps'))
            if taps is not None and 0<=taps<=6: bits.append(f'射击按键 {taps}')
        if 'rounds_verified' in r:
            verified = _int(r.get('rounds_verified'))
            if verified is not None and 0<=verified<=4: bits.append(f'已核实扣弹 {verified}')
        if isinstance(r.get('verified_ultimates'), list):
            seen = {v for v in r['verified_ultimates'] if type(v) is int and 1<=v<=4}
            bits.append(f'已核实绝技 {len(seen)}/4')
        elif r.get('resource') is not None: bits.append(f"资源 {r['resource']}%")
        if r.get('sword'): bits.append('剑条中央亮起')
        if isinstance(r.get('bench'), list):
            bits.extend(line for line in r['bench'][:3] if isinstance(line, str))
        buff = r.get('buff')
        if isinstance(buff, dict) and buff and all(str(i) in ('1','2','3','4') for i in buff):
            bits.append('增益预计剩余 ' + '、'.join(f'{i}号位 {sec} 秒' for i, sec in buff.items()))
        elif buff not in (None, '', [], {}):
            bits.append('增益 ' + _text(buff))
        return ' · '.join(str(x) for x in bits if x not in (None, '')) or '—'
    if k == 'defense_hp': return _health_detail(r)
    if k == 'defense_skipped':
        reason = str(r.get('reason') or '')
        bits = [_warning(r), DEFENSE_DECISIONS.get(reason, reason or '未发送')]
        if r.get('age_ms') is not None: bits.append(f"取帧后 {r['age_ms']} ms")
        return ' · '.join(bit for bit in bits if bit)
    if k in ('defense_feedback','attack_feedback'):
        text = ('后台' if r.get('background') else '前台')+' · '+FEEDBACK.get(r.get('reason'), '未确认')
        if _warning(r): text += ' · ' + _warning(r)
        if r.get('input_seq') is not None:
            text += f" · 首次输入 #{r['input_seq']} · {r.get('attempts',1)} 次 · {r.get('elapsed_ms',0)} ms"
        return text
    if k == 'input':
        result = {'sent': '已发送', 'unknown': '结果未知', 'not_sent': '未发送'}.get(r.get('result'), r.get('result', ''))
        bits = [_warning(r), r.get('move'), r.get('label'), result, None if r.get('pressed') is None else ('已按下' if r['pressed'] else '未按下')]
        if _refusal(r): bits.append(_refusal(r))
        return ' · '.join(str(x) for x in bits if x not in (None, '')) or '—'
    if k == 'state': return ' · '.join(str(r[x]) for x in ('label', 'action') if r.get(x) not in (None, '')) or '—'
    if k == 'error': return str(r.get('message', '')) or '—'
    if k == 'skill_feedback':
        text = f"{r.get('slot', '')}号位 {r.get('key', '')} {r.get('reason', '')}".strip()
        if r.get('delivered', True) is not True:
            text += ' · 输入未确认送达，仅记录画面'
        if cooldown_review(r) and r.get('cd_seconds') is not None:
            text += f" · 冷却 {r['cd_seconds']} 秒"
        if r.get('before') is not None and r.get('after') is not None:
            text += f" · 资源 {r['before']}% → {r['after']}%"
        return text + (f" · {r['elapsed_ms']} ms" if r.get('elapsed_ms') is not None else '')
    if k == 'defense':
        label = str(r.get('reason') or r.get('decision') or r.get('key') or '—')
        label = DEFENSE_DECISIONS.get(label, label)
        if r.get('persistent_retry'):
            label = f"提示持续 · 后台补按第 {r['persistent_retry']} 次"
        if _warning(r): label = _warning(r) + ' · ' + label
        if r.get('source') in DEFENSE_SOURCES:
            label += ' · 依据' + DEFENSE_SOURCES[r['source']]
        if r.get('merged_source') in DEFENSE_SOURCES:
            label += ' · 合并' + DEFENSE_SOURCES[r['merged_source']]
        if r.get('during_warning'): label += f" · 插入预警 #{r['during_warning']} 的等待期"
        if r.get('replaces'): label += f" · 取消预警 #{r['replaces']} 的待闪避"
        if r.get('cancelled'): label += ' · ' + DEFENSE_DECISIONS.get(r['cancelled'], r['cancelled'])
        if r.get('wait_ms') is not None: label += f" · 预警后 {r['wait_ms']} ms 决定"
        if 'sent' in r:
            label += ' · ' + ('已发送' if r['sent'] else '发送未确认')
        if r.get('age_ms') is not None:
            label += f" · 取帧后 {r['age_ms']} ms"
        return label
    if k == 'trial_end':
        return '历练完成' if r.get('completed') else '已到奖励点，停止测试'
    if k == 'trial_stats':
        mode = '动态轴' if r.get('adaptive') else '固定轴'
        return f"{mode} · 战斗 {r.get('seconds', '—')} 秒 · {r.get('frames', '—')} 帧 · 超时 {r.get('stale', '—')} 帧"
    if k == 'combat_focus' and 'enabled' not in r: return '后台' if r.get('background') else '前台'
    if k == 'combat_focus': return ('后台' if r.get('background') else '前台') + ' · 自动战斗' + ('可用' if r.get('enabled') else '暂停')
    skip = {'seq', 'time', 'kind', 'team', 'round', 'slot', 'step', 'key', 'reason', 'e', 'q', 'cd_e', 'cd_q', 'buff', 'pressed', 'sent', 'message', 'label', 'move', 'action', 'result', 'point', 'background', 'observing', 'enabled'}
    return ' · '.join(f'{x}={_text(v)}' for x, v in r.items() if x not in skip and v not in (None, '')) or '—'

TEAM_LABELS = dict(free='自由编队', cinderella='灰姑娘队', detective='侦探队',
                   longwind='侦探队四人轮换', pending='编队待确认', roster='自动合轴（测试）')


def _display_team(team):
    raw = str(team or '')
    return i18n.t(TEAM_LABELS[raw]) if raw in TEAM_LABELS else raw


def _display_record(row):
    text = describe_record(row)
    if row.get('kind') in ('rotation', 'rotation_recheck', 'rotation_tap', 'rotation_release', 'skill_feedback',
                          'defense', 'defense_hp', 'defense_skipped', 'defense_feedback',
                          'attack_feedback', 'input'):
        label = i18n.combat_text(text)
        recovery = row.get('_after_defense')
        if isinstance(recovery, _DefenseTiming):
            label = recovery.text(i18n.t) + ' · ' + label
        timing = row.get('_entry')
        if isinstance(timing, _EntryTiming) and (timing.first or timing.switch_ms is not None):
            # Slot and step already have columns. Keep the timings visible
            # even when Qt elides the long details cell in a narrow window.
            label = timing.text(i18n.t) + ' · ' + label
        visit = row.get('_visit')
        if isinstance(visit, _Visit):
            label += ' · ' + visit.text(i18n.t)
        return label
    return i18n.translate_event(text)


def _event_link(row):
    """The journal uses independent monotonic IDs for warnings and UI operations."""
    for field, kinds in (
        ('warning_id', ('defense', 'defense_feedback', 'defense_hp', 'defense_skipped',
                        'input', 'rotation')),
        ('op_id', ('rotation', 'skill_feedback')),
    ):
        value = row.get(field)
        if type(value) is int and value > 0 and row.get('kind') in kinds:
            return field, value


def related_events(row, records):
    """No timing guesses. Even adjacent warnings may refer to different hits."""
    link = _event_link(row)
    if link is None:
        return [row]
    return [r for r in records if _event_link(r) == link] or [row]


def event_details(row, records):
    """Read-only plain text, including receipts outside the current search."""
    lines = []
    for item in related_events(row, records):
        kind = item.get('kind')
        label = i18n.t(KIND_LABELS.get(kind, '详情'))
        bench = item.get('bench')
        if item.get('kind') == 'rotation' and isinstance(bench, list):
            text = _display_record(dict(item, bench=[]))
            text += ''.join('\n    '+i18n.combat_text(s) for s in bench[:3] if isinstance(s, str))
        else:
            text = _display_record(item)
        if kind == 'rotation' and 'sent' in item:
            delivered = ('已发送' if item['sent'] else
                         '已按下，送达未确认' if item.get('pressed') else '未发送')
            label += ' · ' + i18n.t(delivered)
        lines.append(f"{format_time(item.get('time'))}   {label}   {text}")
    return '\n'.join(lines)


class CombatReviewDialog(QDialog):
    @staticmethod
    def glass_style(dark, enabled):
        # Keep headers inside the curved rim and leave space between compact
        # values such as timestamps and adjacent event labels.
        base = ('.QComboBox{padding-right:6px;min-width:93px} '
                'QTableWidget{padding:5px} QTableWidget::corner{background:transparent}'
                if enabled else STYLE % THEMES['dark' if dark else 'light'])
        details = ('QPlainTextEdit#eventDetails{background:%(panel)s;color:%(ink)s;'
                   'border:1px solid %(edge)s;border-radius:8px;padding:4px 7px}') % THEMES['dark' if dark else 'light']
        return base + 'QTableWidget::item{padding:0px 5px}' + ('' if enabled else details)

    def __init__(self, records, parent=None):
        super().__init__(parent)
        i18n.bind_attr(self, 'setWindowTitle', '战斗复盘 · 时间线'); self.setModal(False); self.setWindowModality(Qt.NonModal)
        from panel_kit import Wrapped, layout, scroll
        available = self.screen().availableGeometry()
        self.setMinimumWidth(min(600, available.width() - 32))
        self.resize(min(1040, available.width() - 32), min(660, available.height() - 64))
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        self.rows = review_timeline(records)
        self.origin = _num(self.rows[0].get('time')) if self.rows else 0.0
        # The shell can be translucent. Its inherited Qt palette need not
        # match the user's selected application theme.
        self.setStyleSheet(self.glass_style(isDarkTheme(), False))
        root = QVBoxLayout(self); root.setContentsMargins(14, 12, 14, 12); root.setSpacing(8)
        shell = root
        head = QHBoxLayout(); title = QLabel(); i18n.bind_attr(title, 'setText', '战斗时间线'); title.setObjectName('title'); self.count = Wrapped(); self.count.setObjectName('dim')
        self.count.setWordWrap(True)
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        head.addWidget(title); head.addWidget(self.count, 1); root.addLayout(head)
        kind_entries = [('全部类型', 'all')] + [(KIND_LABELS.get(k, k), k) for k in sorted({str(r.get('kind')) for r in self.rows if r.get('kind')})]
        team_entries = [('全部队伍', 'all')] + [(TEAM_LABELS.get(t, t), t) for t in sorted({str(r['team']) for r in self.rows if r.get('team') not in (None, '')})]
        self.kind = self._combo(kind_entries)
        i18n.bind_combo(self.kind, kind_entries)
        self.team = self._combo(team_entries)
        i18n.bind_combo(self.team, team_entries)
        self.round_box = self._combo([('全部回合', 'all')] + [(f'回合 {n}', n) for n in rounds(self.rows)])
        self.search = QLineEdit(); i18n.bind_attr(self.search, 'setPlaceholderText', '筛选原因 / 按键 / 标签…'); self.search.setClearButtonEnabled(True)
        bar = QHBoxLayout()
        for w in (self.kind, self.team, self.round_box): bar.addWidget(w)
        bar.addWidget(self.search, 1); root.addLayout(bar)
        # A user can shrink the window on a tall desktop too. Keep search,
        # the selected row and its details accessible with a long multi-round
        # summary. Only the comparison and statistics need to scroll.
        self.overview = scroll()
        self.overview.setMinimumHeight(44)
        shell.addWidget(self.overview, 1)
        root = layout(self.overview.widget(), margins=(0, 0, 10, 0), gap=shell.spacing())
        rs = rounds(self.rows)
        self.left = self._combo([(f'回合 {n}', n) for n in rs] or [('无轮次数据', None)])
        self.right = self._combo([(f'回合 {n}', n) for n in rs] or [('无轮次数据', None)], 1 if len(rs) > 1 else 0)
        cmp_left_lbl = QLabel(); i18n.bind_attr(cmp_left_lbl, 'setText', '分轮对比')
        cmp_mid_lbl = QLabel(); i18n.bind_attr(cmp_mid_lbl, 'setText', '对比')
        cmp = QHBoxLayout()
        for w in (cmp_left_lbl, self.left, cmp_mid_lbl, self.right):
            w.setVisible(len(rs) > 1)
            cmp.addWidget(w)
        cmp.addStretch(1); root.addLayout(cmp)
        self.diff = Wrapped(); self.diff.setObjectName('diff'); self.diff.setWordWrap(True); root.addWidget(self.diff)
        self.stats = Wrapped(); self.stats.setTextFormat(Qt.PlainText); self.stats.setObjectName('diff'); self.stats.setWordWrap(True); root.addWidget(self.stats)
        for item in (self.count, self.diff, self.stats): item.setProperty('ink', 'dim')
        self.table = QTableWidget(0, len(COLS)); self.table.setHorizontalHeaderLabels([i18n.t(c) for c in COLS])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers); self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False); self.table.setShowGrid(False); self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setMaximumSectionSize(180)
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(len(COLS) - 1, QHeaderView.Interactive)
        header.resizeSection(len(COLS) - 1, 180)
        header.setStretchLastSection(True)
        self.table.setMinimumHeight(134)
        shell.addWidget(self.table, 1)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.detail = QPlainTextEdit(self)
        self.detail.setObjectName('eventDetails')
        self.detail.setReadOnly(True)
        self.detail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail.setFixedHeight(self.detail.fontMetrics().lineSpacing() * 5 + 22)
        i18n.bind_attr(self.detail, 'setAccessibleName', '战斗记录详情')
        i18n.bind_attr(self.detail, 'setPlaceholderText', '选择一条记录，查看完整说明和关联反馈。')
        self.detail.setVisible(bool(self.rows))
        shell.addWidget(self.detail)
        self.visible_rows = []
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.overview.widget().installEventFilter(self)
        self.table.viewport().installEventFilter(self)
        for combo in (self.kind, self.team, self.round_box): combo.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.left.currentIndexChanged.connect(self._update_diff); self.right.currentIndexChanged.connect(self._update_diff)
        self.left.setEnabled(bool(rs)); self.right.setEnabled(bool(rs))
        self._i18n_cb = self._retranslate
        i18n.on_change(self._i18n_cb)
        self._retranslate()
    @staticmethod
    def _combo(items, current=0):
        box = QComboBox()
        box.setMaximumWidth(175)
        box.setMinimumWidth(110)
        box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        # Qt sizes the popup independently from the collapsed control.
        box.view().setTextElideMode(Qt.ElideMiddle)
        box.view().window().setMaximumWidth(420)
        box.currentTextChanged.connect(box.setToolTip)
        for text, data in items: box.addItem(i18n.t(text), data)
        if current: box.setCurrentIndex(current)
        return box
    def _retranslate(self):
        if not _qt_is_valid(self): return
        self.search.setMinimumWidth(self.search.fontMetrics().horizontalAdvance(self.search.placeholderText()) + 30)
        self.table.setHorizontalHeaderLabels([i18n.t(c) for c in COLS])
        for box in (self.kind, self.team):
            for idx in range(box.count()):
                box.setItemData(idx, box.itemText(idx), Qt.ToolTipRole)
        for box in (self.round_box, self.left, self.right):
            for idx in range(box.count()):
                data = box.itemData(idx)
                if data == 'all':
                    box.setItemText(idx, i18n.t('全部回合'))
                elif data is None:
                    box.setItemText(idx, i18n.t('无轮次数据'))
                else:
                    box.setItemText(idx, i18n.t('回合 {n}', n=data))
        self._update_diff()
        self.refresh()
    def eventFilter(self, obj, event):
        if event.type() == QEvent.LayoutRequest and obj is self.overview.widget():
            height = obj.layout().minimumSize().height()
            self.overview.setMaximumHeight(max(self.overview.minimumHeight(), height))
        elif event.type() == QEvent.Resize and obj is self.table.viewport():
            QTimer.singleShot(0, self, self._keep_selection_visible)
        return super().eventFilter(obj, event)

    def _keep_selection_visible(self):
        # Keep a highlighted event next to its receipt as the viewport shrinks.
        table = self.table
        row = table.currentRow()
        if row >= 0 and table.selectionModel().isRowSelected(row):
            top = table.rowViewportPosition(row)
            overflow = top + table.rowHeight(row) - table.viewport().height()
            if top < 0 or overflow > 0:
                bar = table.verticalScrollBar()
                bar.setValue(bar.value() + (top if top < 0 else overflow))

    def _selection_changed(self):
        selected = self.table.selectionModel().selectedRows()
        if not selected or selected[0].row() >= len(self.visible_rows):
            self.detail.clear()
            return
        row = self.visible_rows[selected[0].row()]
        self.detail.setPlainText(event_details(row, self.rows))
        if isinstance(row.get('_entry'), _EntryTiming):
            # A switch request can include three bench notes. Keep the
            # confirmation in view while retaining chronological order.
            bar = self.detail.verticalScrollBar()
            bar.setValue(bar.maximum())

    def refresh(self, *_):
        rows = filter_records(self.rows, kind=self.kind.currentData(), team=self.team.currentData(), round_no=self.round_box.currentData(), text=self.search.text(), localized=True)
        # Filtering by keyword removes intermediate events and distorts durations.
        scope = filter_records(self.rows,team=self.team.currentData(),round_no=self.round_box.currentData())
        show_stats = any(r.get('kind') == 'rotation' for r in scope)
        counts = Counter()
        for segment in focus_summary(scope):
            counts[segment['background']] += segment['defense_sent']
        messages = [describe_summary(review_summary(scope), i18n.t)] if show_stats else []
        if not show_stats:
            health = defense_summary(scope).get('health')
            if health: messages.append(_health_summary(health, i18n.t))
        if sum(counts.values()):
            extra = i18n.t(' · 未知 {n}',n=counts[None]) if counts[None] else ''
            messages.append(i18n.t('防御投递（含补按）  前台 {fg} · 后台 {bg}{extra}  ·  仅统计发送次数',fg=counts[False],bg=counts[True],extra=extra))
        self.stats.setVisible(bool(messages))
        self.stats.setText('\n'.join(messages))
        self.stats.setToolTip(i18n.t('按队伍与回合统计，站场时间仅按连续日志估算。'))
        self.table.clearSelection()
        self.visible_rows = rows
        self.detail.clear()
        self.detail.setVisible(bool(rows))
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            t, rnd = r.get('time'), r.get('round')
            kind_key = r.get('kind')
            kind_text = i18n.t(KIND_LABELS[kind_key]) if kind_key in KIND_LABELS else str(kind_key or '')
            cells = (format_time(t), kind_text, '' if rnd is None else str(rnd),
                     _display_team(r.get('team')), '' if r.get('slot') is None else str(r.get('slot')), '' if r.get('step') is None else str(r.get('step')),
                     str(r.get('key') if r.get('key') not in (None, '') else r.get('move') or ''), _display_record(r))
            for j, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if j < len(cells) - 1: item.setTextAlignment(Qt.AlignCenter)
                if value: item.setToolTip(value)
                if j == 0 and t is not None: item.setToolTip(str(t))
                self.table.setItem(i, j, item)
        if not self.rows: self.count.setText(i18n.t('暂无记录，完成一场战斗后再来看看吧'))
        elif not rows: self.count.setText(i18n.t('没有符合筛选条件的记录，请调整筛选条件'))
        else: self.count.setText(i18n.t('显示 {shown} / {total} 条记录', shown=len(rows), total=len(self.rows)))
    def _update_diff(self, *_):
        left, right = self.left.currentData(), self.right.currentData()
        if left is None or right is None: self.diff.setText(i18n.t(EMPTY_DIFF_HINT)); return
        data = compare_rounds(self.rows, left, right)
        def line(info):
            sends = info['sends']
            blocks = info['defense_keys']
            text = (i18n.t('回合 {n}', n=info['round']) + f"　E × {sends.get('E',0)}　" + i18n.t('长 E')
                    + f" × {sends.get('holdE',0)}　Q × {sends.get('Q',0)}")
            if not blocks.get('防御') or blocks.get('guard') or blocks.get('dodge'):
                text += '　' + i18n.t('格挡') + f" × {blocks.get('guard',0)}　" + i18n.t('闪避') + f" × {blocks.get('dodge',0)}"
            if blocks.get('防御'):
                text += '　' + i18n.t('防御类型未知') + f" × {blocks['防御']}"
            return text
        self.diff.setText(line(data['left']) if left == right else line(data['left']) + '\n' + line(data['right']))
        d = data['delta']
        self.diff.setToolTip(i18n.t('右侧比左侧多出的记录数　事件 {events:+d} · E 亮 {e:+d} · Q 亮 {q:+d}',
                                    events=d['events'], e=d['e'], q=d['q']))


def show_review(parent, journal):
    """从 journal.snapshot() 创建并显示非模态复盘对话框，返回该对话框。"""
    dialog = CombatReviewDialog(journal.snapshot(), parent)
    OPEN_DIALOGS.add(dialog)
    dialog.finished.connect(lambda *_: OPEN_DIALOGS.discard(dialog))
    dialog.destroyed.connect(lambda *_: OPEN_DIALOGS.discard(dialog))
    dialog.show(); return dialog
