"""Persistent, validated key bindings that update actions.SCANS and VIRTUAL.

The assistant shortcut is saved with the game keys but is never sent to the game.
"""
from pathlib import Path
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ComboBox
from shiboken6 import isValid as _qt_is_valid

import i18n
from config_store import atomic_write_text
from key_catalog import CATALOG, DEFAULT_HOTKEY, HOTKEY_OPTIONS, hotkey_name, set_hotkey
from panel_kit import Button, caption, label, layout, rule, scroll, surface

FILE='key_bindings.json'
LABELS={'assistant':'助手启停','F':'交互','settings_prev':'菜单左','settings_next':'菜单右',
        'todo':'待办','hotel_card':'旅馆选卡','Space':'跳跃','dodge':'闪避',
        'walk':'前进与短步','left':'向左','back':'后退','right':'向右'}
ACTIONS=tuple(LABELS)
DEFAULTS={'assistant':DEFAULT_HOTKEY,'F':'F','settings_prev':'Q','settings_next':'E','todo':'F2',
          'hotel_card':'2','Space':'Space','dodge':'Shift',
          'walk':'W','left':'A','back':'S','right':'D'}

# Only padlocked in-game bindings. Left/right mouse buttons are fixed mouse
# actions and never enter the keyboard catalog.
RESERVED_KEYS=frozenset({'Ctrl','Space','Escape','Alt','Tab','Enter'})
OPTIONS=tuple(key for key in CATALOG if key not in RESERVED_KEYS)
_LOOKUP={name.lower():name for name in CATALOG}
_LOOKUP['esc']='Escape'


def options_for(action):
    if action=='assistant':return HOTKEY_OPTIONS
    if action=='Space':return ('Space',)
    return OPTIONS


def normalize_key(key):
    """Return the canonical key name or raise ValueError."""
    if not isinstance(key,str):
        raise ValueError('按键名称需为字符串')
    name=key.strip()
    if not name:
        raise ValueError('按键名称不能为空')
    canonical=_LOOKUP.get(name.lower())
    if canonical is None:
        raise ValueError(f'不支持的按键：{key}')
    return canonical


def key_codes(key):
    """Return (scan code, virtual-key code) for a key name."""
    return CATALOG[normalize_key(key)]


def validate_binding(action,key,current=None):
    """Validate one binding and return its canonical key name."""
    if action not in DEFAULTS:
        raise ValueError(f'未知的按键操作：{action}')
    name=normalize_key(key)
    if action=='Space':
        if name!='Space':raise ValueError('跳跃已由游戏锁定为空格键')
    elif name in RESERVED_KEYS:
        raise ValueError(f'{name} 是保留键，不能绑定')
    elif action=='assistant' and name not in HOTKEY_OPTIONS:
        raise ValueError('助手启停键请选择 F1 至 F12')
    if current is not None:
        for other,value in current.items():
            if other!=action and value==name:
                raise ValueError(f'{name} 已被「{LABELS.get(other,other)}」使用')
    return name


def validate_bindings(bindings):
    """Strictly validate a complete binding mapping."""
    if not isinstance(bindings,dict):
        raise ValueError('键位配置需为对象')
    if set(bindings)-set(ACTIONS):
        raise ValueError('键位配置包含未知操作')
    result={}
    for action in ACTIONS:
        if action not in bindings:
            raise ValueError(f'缺少按键配置：{action}')
        result[action]=validate_binding(action,bindings[action],result)
    return result


def recover_bindings(data):
    """Safely merge valid entries from disk onto defaults, ignoring bad rows."""
    result=dict(DEFAULTS)
    if not isinstance(data,dict):
        return result
    # An obsolete jump override must not undo an unrelated swap. Resolve
    # collisions only after all individually valid rows have been read.
    for action in ACTIONS:
        if action not in data:continue
        try:result[action]=validate_binding(action,data[action])
        except ValueError:pass
    # A default owner always wins. Each pass restores at least one more
    # default, so fallback chains terminate without discarding valid cycles.
    while len(set(result.values()))!=len(result):
        owners={}
        for action,key in result.items():
            if key not in owners or key==DEFAULTS[action]:owners[key]=action
        for action,key in result.items():
            if owners[key]!=action:result[action]=DEFAULTS[action]
    return result


def build_maps(bindings):
    """Pure helper returning the SCANS and VIRTUAL updates for bindings."""
    data=validate_bindings(bindings)
    del data['assistant']
    data['near']=data['walk']
    return ({action:CATALOG[key][0] for action,key in data.items()},
            {action:CATALOG[key][1] for action,key in data.items()})


def apply_bindings(bindings,target=None):
    """Update actions.SCANS and actions.VIRTUAL in place."""
    scans,virtual=build_maps(bindings)
    if target is None:
        import actions as target
        set_hotkey(normalize_key(bindings['assistant']))
    target.SCANS.update(scans)
    target.VIRTUAL.update(virtual)
    return scans,virtual


def read_bindings(path):
    """Read and validate a bindings file; missing or corrupt files use defaults."""
    try:
        path=Path(path) if path is not None else None
        if path is None or not path.is_file():
            return dict(DEFAULTS)
        data=json.loads(path.read_text(encoding='utf8'))
    except (OSError,TypeError,ValueError,UnicodeError):
        return dict(DEFAULTS)
    return recover_bindings(data)


def load_trial_bindings(root):
    """Standalone trials use the standard session, with legacy file fallback."""
    current=Path(root)/'runtime'/'automation'/FILE
    apply_bindings(read_bindings(current if current.is_file() else Path(root)/FILE))


def write_bindings(path,bindings):
    """Validate and atomically write bindings as JSON."""
    data=validate_bindings(bindings)
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    ordered={action:data[action] for action in ACTIONS}
    atomic_write_text(path,json.dumps(ordered,ensure_ascii=False,indent=2))
    return ordered


class KeyBindings:
    """Key binding settings page backed by folder/key_bindings.json."""
    def __init__(self,panel,folder:Path):
        self.panel=panel
        self.folder=Path(folder) if folder is not None else None
        self.bindings=dict(DEFAULTS)
        self._page=None
        self.combos={}
        self.status_label=None
        self._status_raw=''
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def page(self):
        if self._page is None:
            self._build()
        return self._page

    def load(self):
        self.bindings=read_bindings(self.path)
        self._apply()
        if self._page is not None:
            self._sync()
            self._message('已读取键位。请确认游戏键位一致。')
        return self.bindings

    def save(self):
        path=self.path
        if path is None:
            return False
        try:
            write_bindings(path,self.bindings)
        except (OSError,TypeError,ValueError):
            return False
        return True

    def set_binding(self,action,key):
        candidate=dict(self.bindings)
        candidate[action]=validate_binding(action,key,candidate)
        build_maps(candidate)
        path=self.path
        if path is not None:
            try:
                write_bindings(path,candidate)
            except (OSError,TypeError,ValueError):
                return False
        self.bindings=candidate
        self._apply()
        if self._page is not None:
            self._sync()
            self._message('助手启停键已改为 {hotkey}，无需修改游戏设置。' if action=='assistant'
                          else f'已保存：{LABELS[action]} → {candidate[action]}。请确认游戏键位一致。')
        return candidate[action]

    def reset(self):
        candidate=dict(DEFAULTS)
        path=self.path
        if path is not None:
            try:
                write_bindings(path,candidate)
            except (OSError,TypeError,ValueError):
                return False
        self.bindings=candidate
        self._apply()
        if self._page is not None:
            self._sync()
            self._message('已恢复默认键位。请确认游戏键位一致。')
        return True

    def _apply(self):
        previous=hotkey_name()
        apply_bindings(self.bindings)
        if previous!=hotkey_name() and self.panel is not None and hasattr(self.panel,'suite'):
            self.panel.hotkey_changed()

    def _message(self,text):
        self._status_raw=text
        if self.status_label is not None and _qt_is_valid(self.status_label):
            self.status_label.setText(i18n.translate_event(text))

    def _retranslate(self):
        if self.status_label is not None and _qt_is_valid(self.status_label) and self._status_raw:
            self.status_label.setText(i18n.translate_event(self._status_raw))

    def _sync(self):
        for action,combo in self.combos.items():
            index=options_for(action).index(self.bindings[action])
            if combo.currentIndex()!=index:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)

    def _choose(self,action,combo):
        if combo.currentIndex()<0:return
        key=options_for(action)[combo.currentIndex()]
        if key==self.bindings.get(action):
            return
        try:
            saved=self.set_binding(action,key)
        except ValueError as exc:
            self._sync()
            self._message(str(exc))
            return
        if saved is False:
            self._sync()
            self._message('保存失败，键位未更改。')

    def _reset_clicked(self,*_):
        if not self.reset():
            self._message('保存失败，仍保持当前键位。')

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('键位映射',22,True))
        notice=surface('inset')
        body.addWidget(notice)
        box=layout(notice,margins=(14,12,14,12),gap=8)
        self.hint_label=label('游戏键位须一致：修改后请同时在游戏内改为相同按键，'
                              '否则助手发出的按键不会生效。',13,True,wrap=True)
        box.addWidget(self.hint_label)
        box.addWidget(caption('游戏锁定了 Ctrl、鼠标左右键、空格、Esc、Alt、Tab 和 Enter。其余键位可调整，不能重复。'))
        box.addWidget(caption('助手启停键可选 F1 至 F12。要把它用于游戏，请先给助手换键。巡游录制和回放跟随移动键设置。'))
        body.addWidget(label('按键绑定',15,True))
        rows=surface('inset')
        body.addWidget(rows)
        rows_box=layout(rows,margins=(12,6,12,6),gap=0)
        self.combos={}
        for action in ACTIONS:
            if action!=ACTIONS[0]:
                rule(rows_box)
            holder=QWidget()
            line=layout(holder,True,(2,8,2,8),12)
            texts=layout(None,gap=1)
            texts.addWidget(label(LABELS[action],14,True))
            default_cap=caption(tr=False)
            i18n.bind_attr(default_cap,'setText','游戏锁定' if action=='Space' else '默认 {key}',key=DEFAULTS[action])
            texts.addWidget(default_cap)
            line.addLayout(texts,1)
            combo=ComboBox()
            combo.setMinimumWidth(160)
            i18n.bind_attr(combo,'setAccessibleName',LABELS[action])
            choices=options_for(action)
            for key in choices:combo.addItem(key)
            combo.setCurrentIndex(choices.index(self.bindings[action]))
            combo.setEnabled(action!='Space')
            combo.currentIndexChanged.connect(
                lambda _=0,a=action,c=combo:self._choose(a,c))
            line.addWidget(combo,0,Qt.AlignVCenter)
            self.combos[action]=combo
            rows_box.addWidget(holder)
        footer=layout(None,True,gap=10)
        body.addLayout(footer)
        self._status_raw='修改会立即生效并保存到本地。'
        self.status_label=caption(i18n.t(self._status_raw),tr=False)
        self._i18n_cb=self._retranslate
        i18n.on_change(self._i18n_cb)
        footer.addWidget(self.status_label,1)
        self.reset_button=Button('secondary','恢复默认',None,self._reset_clicked,32)
        footer.addWidget(self.reset_button)
