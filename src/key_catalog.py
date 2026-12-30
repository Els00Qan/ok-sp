"""Game key names and Windows codes shared by the settings page, input and recognition."""

LETTERS='ABCDEFGHIJKLMNOPQRSTUVWXYZ'
_LETTER_SCANS=(0x1E,0x30,0x2E,0x20,0x12,0x21,0x22,0x23,0x17,0x24,0x25,0x26,0x32,
               0x31,0x18,0x19,0x10,0x13,0x1F,0x14,0x16,0x2F,0x11,0x2D,0x15,0x2C)
_DIGITS='1234567890'
_DIGIT_SCANS=(0x02,0x03,0x04,0x05,0x06,0x07,0x08,0x09,0x0A,0x0B)
_FKEYS=(('F1',0x3B,0x70),('F2',0x3C,0x71),('F3',0x3D,0x72),('F4',0x3E,0x73),
        ('F5',0x3F,0x74),('F6',0x40,0x75),('F7',0x41,0x76),('F8',0x42,0x77),
        ('F9',0x43,0x78),('F10',0x44,0x79),('F11',0x57,0x7A),('F12',0x58,0x7B))
_EXTRA={'Space':(0x39,0x20),'Shift':(0x2A,0x10),'Ctrl':(0x1D,0x11),'Alt':(0x38,0x12),
        'Escape':(0x01,0x1B),'Tab':(0x0F,0x09),'Enter':(0x1C,0x0D),
        'Backspace':(0x0E,0x08),'Delete':(0x53,0x2E),'Insert':(0x52,0x2D),
        'Home':(0x47,0x24),'End':(0x4F,0x23),'PageUp':(0x49,0x21),
        'PageDown':(0x51,0x22),'CapsLock':(0x3A,0x14),
        'Up':(0x48,0x26),'Down':(0x50,0x28),'Left':(0x4B,0x25),'Right':(0x4D,0x27)}
CATALOG={**{c:(s,ord(c)) for c,s in zip(LETTERS,_LETTER_SCANS)},
         **{c:(s,ord(c)) for c,s in zip(_DIGITS,_DIGIT_SCANS)},
         **{name:(scan,vk) for name,scan,vk in _FKEYS},
         **_EXTRA}
KEY_NAMES={vk:name for name,(_,vk) in CATALOG.items()}
# One shortcut per running assistant. Workers read it at the time of each
# check, including checks made before the first capture or during shutdown.
HOTKEY_OPTIONS=tuple(name for name,_,_ in _FKEYS)
DEFAULT_HOTKEY='F8'
_hotkey=DEFAULT_HOTKEY


def hotkey_name():
    return _hotkey


def hotkey_vk():
    return CATALOG[_hotkey][1]


def set_hotkey(name):
    global _hotkey
    if name not in HOTKEY_OPTIONS:raise ValueError('助手启停键请选择 F1 至 F12')
    _hotkey=name


# These keys share scan codes with keypad keys. Both input backends need E0.
EXTENDED_VKS=frozenset(CATALOG[k][1] for k in (
    'Up','Down','Left','Right','Insert','Delete','Home','End','PageUp','PageDown'))
