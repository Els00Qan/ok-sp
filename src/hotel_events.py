"""Pinned, offline Hilbert Hotel encounter index. No story or awards are inferred."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import re

from project_paths import ASSETS


@dataclass(frozen=True)
class Option:
    id: int
    text: str
    costs: tuple[int, ...]
    effects: tuple[int, ...]
    can_fail: bool
    battles: tuple[tuple[int, int], ...]

    @property
    def eligible(self):
        return not (self.costs or self.can_fail or self.battles)


@dataclass(frozen=True)
class Event:
    id: int
    name: str
    themes: tuple[int, ...]
    speaker: str
    question: str
    options: tuple[Option, ...]
    dialogue: tuple[tuple[int, str, str, int | None], ...] = ()

    @property
    def labels(self):
        return tuple(o.text for o in self.options)

    @property
    def preferred(self):
        for i, o in enumerate(self.options):
            if o.id == CHOICES.get(self.id) and o.eligible:
                return i
        return None

    @property
    def caption(self):
        return f'{self.name}（{self.id}）'

    @property
    def reason(self):
        if all(o.costs for o in self.options):
            return '所有选项均有代价'
        if any(o.battles for o in self.options):
            return '后续会开启额外战斗'
        return {120: '无法确认选项后果', 124: '涉及盲盒购物', 208: '涉及赌注'}.get(
            self.id, '未核实可选分支')


# Explicit stable option IDs. The data has effect references but no resolved
# reward values. These are conservative preferences, not a reward ranking.
# 102, 104, 111, 114 and 201 keep the original verified choices.
CHOICES = {
    101: 1013, 102: 1021, 103: 1031, 104: 1041, 105: 1051,
    106: 1061, 107: 1071, 108: 1081, 109: 1091, 111: 1111,
    112: 1121, 113: 1131, 114: 1142, 115: 1152, 116: 1163,
    117: 1171, 118: 1181, 121: 1213, 122: 1221, 123: 1231,
    125: 1251, 201: 20102, 202: 20201, 203: 20301, 204: 20401,
    205: 20501, 206: 20601, 207: 20701, 210: 21003, 211: 21101,
    212: 21202, 214: 21402, 215: 21501,
}
INDEX_SHA = '70ba8c0dd8644dde2aa18318e33f7aac804b48e437d8bb3a8353088162b09d76'


def fingerprint(text):
    # OCR often drops a literary em dash between Chinese words. Keep
    # minus signs, monetary amounts and dashes beside numbers intact.
    text = re.sub(r'(?<=[一-龥])——(?=[一-龥])', '', text)
    line = re.sub(r'[\s“”‘’"「」『』，,。.!！?？、：:…；;]', '', text)
    return sha256(line.encode('utf8')).hexdigest()[:32]


def load_events(path):
    try:
        raw = path.read_bytes().replace(b'\r\n', b'\n')
    except OSError:
        return ()
    # Refuse to apply old decisions to a new/partial index. An interrupted
    # update must leave the original five built-in rules usable.
    if sha256(raw).hexdigest() != INDEX_SHA:
        return ()
    events = []
    for row in json.loads(raw)['events']:
        options = tuple(Option(o['id'], o['text'], tuple(o['costs']), tuple(o['effects']),
                               o['can_fail'], tuple(map(tuple, o['battles']))) for o in row['options'])
        events.append(Event(row['id'], row['name'], tuple(row['themes']), row['speaker'],
                            row['question'], options, tuple(map(tuple, row.get('dialogue', ())))))
    return tuple(events)


EVENTS = load_events(ASSETS / 'hotel_events.json')
BY_MENU = {e.labels: e for e in EVENTS}
LABELS = frozenset(label for group in BY_MENU for label in group)
QUESTIONS = {(e.speaker, e.question): e for e in EVENTS}


def question(speaker, line):
    return QUESTIONS.get((speaker, fingerprint(line)))


def identify(speaker, line, choices):
    event = BY_MENU.get(tuple(choices))
    if event is None or event.speaker != speaker or event.question != fingerprint(line):
        return None
    return event


DIALOGUE = {(sp, key): (event, line_id, after)
            for event in EVENTS for line_id, sp, key, after in event.dialogue}


def dialogue(speaker, line, chosen_group=(), previous=None):
    """Exact non-action dialogue only. Must still recheck the empty control column."""
    entry = DIALOGUE.get((speaker, fingerprint(line)))
    if not entry:
        # One two-character player reply follows a distinctive confession.
        # The display name varies. Punctuation alone never authorizes a click.
        if (not chosen_group and line in ('……', '......') and previous and not previous[2]
                and re.fullmatch(r'[一-龥A-Za-z0-9_·]{1,18}', speaker or '')):
            last = DIALOGUE.get((previous[0], fingerprint(previous[1])))
            if last and last[1] == 1030103:
                return last[0]
        return None
    event, _, after = entry
    if after is None:
        return event if not chosen_group else None
    if (chosen_group == event.labels and event.preferred is not None
            and event.options[event.preferred].id == after):
        return event
    return None
