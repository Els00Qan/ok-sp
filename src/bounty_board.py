"""Resolve a bounty action on a single 1280 x 720 frame. Never return a refresh target."""
from __future__ import annotations

from dataclasses import dataclass
import re

import bounty_flow
from daily_extras import _gift_page_redline
from game_text import token


POSTERS = ((358, 333), (630, 333), (931, 333))
ACCEPT = ('接取悬赏令', '接取悬赏', '接受委托', '接取', '接受', 'accept')
_TIMER = re.compile(r'(?<!\d)(\d{1,2}):([0-5]\d):([0-5]\d)(?!\d)')
_BADGE = re.compile(r'([sabcd])(?:[-_:]?(?:级|級|阶|階|rank|tier))?(?:徽章|奖章|徽标|标记|等级)?$')
_PREFIX = re.compile(r'^([sabcd])[-_:]?(?:级|級|阶|階|rank|tier)')
_BLOCKED = re.compile(
    r'确认|取消|是否|不确定|遮挡|加载中|切换中|刷新(?!时间)|支付|花费|盎司|'
    r'已接|已领|已完成|未接取|未接受|打开悬赏[缉辑组]录|refresh|purchase|confirm|cancel|accepted|claimed|locked'
)
_LOCKED = re.compile(r'已接|已领|已完成|不可|未解锁|未开放|锁定|过期|失效|冷却|刷新|\?')
_PUNCT = re.compile(r'[“”"「」·]')


@dataclass(frozen=True)
class Target:
    kind: str
    point: tuple[int, int] | tuple[()]
    title: str = ''
    rank: str = ''
    button: str = ''

    def matches(self, other):
        return (other is not None and self.kind == other.kind and self.title == other.title
                and self.rank == other.rank and self.button == other.button
                and all(abs(a-b) <= 12 for a, b in zip(self.point, other.point)))


EMPTY = Target('empty', ())


def _title(labels):
    return _PUNCT.sub('', ''.join(_PREFIX.sub('', t) for _, t in sorted(labels)))


def _badge(text):
    match = _BADGE.fullmatch(text) or _PREFIX.match(text)
    return match[1].upper() if match else ''


def can_read(rows):
    return (rows and not _gift_page_redline(rows) and not bounty_flow.has_modal(rows)
            and not bounty_flow.result(rows) and not any(_BLOCKED.search(token(t)) for t, _, _ in rows))


def _same_label(rows, row):
    text, x, y = row
    return not any(abs(x-u) <= 14 and abs(y-v) <= 14 and token(text) != token(other)
                   for other, u, v in rows)


def accept_rows(rows):
    hits = []
    for row in rows:
        text, x, y = row
        if _PREFIX.sub('', token(text)) not in ACCEPT or not _same_label(rows, row):
            continue
        if not any(abs(x-u) <= 14 and abs(y-v) <= 14 for _, u, v in hits):
            hits.append(row)
    return hits


def _inline(rows, hits):
    # An inline list must have an unambiguous S row. Do not choose a nearby
    # row by distance if several controls share a horizontal band.
    marks = [(token(t), x, y) for t, x, y in rows if _badge(token(t)) == 'S']
    if len(hits) == 1:
        hit = hits[0]
    else:
        choices = set()
        for t, x, y in marks:
            linked = [r for r in hits if abs(r[2]-y) <= 24]
            if len(linked) != 1 or not _same_label(rows, (t, x, y)):
                return None
            choices.add(linked[0])
        if len(choices) != 1:
            return None
        hit = choices.pop()
    text, x, y = hit
    line = sorted((u, token(t)) for t, u, v in rows if abs(v-y) <= 24)
    ranks = {_badge(t) for _, t in line if _badge(t)}
    if len(ranks) > 1 or any(_LOCKED.search(t) for _, t in line):
        return None
    return Target('inline', (x, y), '|'.join(t for _, t in line), next(iter(ranks), ''), token(text))


def _posters(rows, reader, img):
    choices, cooling = [], 0
    for index, (px, py) in enumerate(POSTERS):
        column = [(token(t), x, y) for t, x, y in rows if abs(x-px) <= 125]
        timers = [t for t, _, y in column if 495 <= y <= 570]
        if any(m and any(int(n) for n in m.groups()) for m in map(_TIMER.search, timers)):
            cooling += 1
            continue
        if any(_LOCKED.search(t) for t, _, _ in column):
            continue
        labels = [(x, t) for t, x, y in column if 425 <= y <= 473]
        title = _title(labels)
        if not title or not any(c.isalpha() for c in title):
            continue
        if any(not _same_label(column, r) for r in column if 170 <= r[2] <= 240 or 425 <= r[2] <= 473):
            return None
        ranks = {_badge(t) for t, x, y in column if px-120 <= x <= px-26 and 170 <= y <= 240}
        ranks.update(_badge(t) for _, t in labels if _PREFIX.match(t))
        ranks.add(bounty_flow.poster_rank(reader, img, index))
        ranks.discard('')
        if len(ranks) > 1:
            return None
        choices.append(Target('poster', (px, py), title, next(iter(ranks), '')))
    if cooling == len(POSTERS):
        return EMPTY
    # Posters animate in at slightly different times. Never let an early
    # low-ranked card beat an unseen one just because it appeared first.
    if not any(p.rank == 'S' for p in choices):
        if len(choices) + cooling < len(POSTERS) or any(not p.rank for p in choices):
            return None
    return min(choices, key=lambda p: 'SABCD'.find(p.rank) if p.rank else 5, default=None)


def select(rows, reader, img, *, board):
    if not can_read(rows):
        return None
    hits = accept_rows(rows)
    if board:
        if hits:
            return _inline(rows, hits)
        return _posters(rows, reader, img)
    if len(hits) != 1:
        return None
    caption, x, y = hits[0]
    # Both button layouts must pass the same title, reward and status checks.
    side = token(caption) == '接取悬赏' and 880 <= x <= 1150 and 530 <= y <= 665
    if not side and not (620 <= x <= 860 and 430 <= y <= 520):
        return None
    labels, ranks = [], set()
    for t, u, v in rows:
        text = token(t)
        # Poster stories can contain questions and words such as “不可”.
        # A question mark in the story is not the cooldown card's “???”.
        if _TIMER.search(text) or re.search(r'锁定|冷却|未解锁|未开放|不可接取|已过期|失效|\?{2,}', text):
            return None
        if 195 <= u <= 530 and (130 <= v <= 267 or 436 <= v <= 480):
            if rank := _badge(text):
                ranks.add(rank)
            if 436 <= v <= 480 and not _BADGE.fullmatch(text):
                if _LOCKED.search(text) or not _same_label(rows, (t, u, v)):
                    return None
                labels.append((u, text))
    title = _title(labels)
    if detected := bounty_flow.poster_rank(reader, img):
        ranks.add(detected)
    if len(ranks) > 1:
        return None
    reward = any(token(t) == '悬赏奖励' and 490 <= u <= 680 and 190 <= v <= 345 for t, u, v in rows)
    if not title or not reward:
        return None
    return Target('detail', (x, y), title, next(iter(ranks), ''), token(caption))
