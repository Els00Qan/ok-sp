"""Pure-Python decision, revisit-suppression, and bounded-progress guard for Street Hunt (街头狩猎).

Independently designed for SilverPinion's background-safe OCR pipeline:
- Single source of truth for Street Hunt OCR vocabularies, controls, settlement veto, and counters.
- Positive-whitelist strong identity & physical-anomaly matching at runtime (exact trait tags,
  structured identity labels, or direct body-part/observation phrases; no bare substring matching).
- Strict runtime gating: only unique 「揭发」/「揭穿」 controls authorize engage; only explicit
  dialog exclude labels authorize exclude (never generic 取消/离开/leave); mutually exclusive
  controls and lone/suspected controls without evidence wait safely without moving.
- Shared settlement/progress veto blocking victory & battle->world confirmation whenever any
  number of attack, expose, suspected-expose, exclude, or cancel/abandon controls appear.
- Identical criterion & same-target fingerprint shared between initial decision and fresh-frame
  confirmation checks (both clue clicks and F interaction).
- Tiny single-channel uint8 thumbnail signatures for bounded static & A-B-A-B stall detection
  without false-stopping continuous forward approach.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass
import re
import time

import game_text

# --- Single source of truth for Street Hunt OCR vocabularies ---

# Reliable physical/forensic anomaly tags (used with positive-whitelist clause patterns at runtime).
STRICT_ANOMALY_CLUES = (
    '骨骼粗壮', '獠牙', '利爪', '兽毛', '血腥', '银器反应', '银光灼伤',
    '瞳孔异常', '夜行异常', '伪装破绽', '破绽', '异常体征', '狼嚎',
)
_ANOMALY_ALT = '|'.join(STRICT_ANOMALY_CLUES)

# Positive-whitelist full-clause identity labels (never substring-matched on arbitrary sentences).
_STRICT_IDENTITY_EXACT_RE = re.compile(
    r'^(?:'
    r'狼人'
    r'|(?:目标|身份|真实身份|种族|伪装身份|判定|确认)[:：]狼人'
    r'|(?:确认为|确认是|实为|真实身份为|真身是|就是)狼人'
    r')$'
)

# Positive-whitelist anomaly clause patterns (exact tags, direct observation, or body-part evidence).
_STRICT_ANOMALY_CLAUSE_RE = re.compile(
    r'^(?:'
    # 1. Exact trait tag(s), e.g. "骨骼粗壮", "利爪", "兽毛", "血腥与兽毛"
    rf'(?:{_ANOMALY_ALT})(?:[与和及且、](?:{_ANOMALY_ALT}))*'
    # 2. Trait-led compound evidence, e.g. "瞳孔异常且露出獠牙"
    rf'|(?:{_ANOMALY_ALT})(?:且|并|并且|同时|伴有)(?:露出|显露|带有|有|呈|出现)?.*(?:{_ANOMALY_ALT})'
    # 3. Direct forensic observation / silver reaction on this target
    r'|靠近银器有反应'
    rf'|(?:发现|检出|检测到|查出|查验出|露出|显露|暴露出?|体征[:：]|特征[:：]|异常[:：]).*(?:{_ANOMALY_ALT})'
    # 4. Explicit body-part / clothing / subject trait on this NPC, e.g. "袖口有血腥与兽毛"
    r'|(?:袖口|衣袖|衣领|衣服|衣角|手上|指尖|指甲|掌心|嘴角|口中|眼眸|瞳孔|双瞳|脖颈|颈部|皮肤|身上|脚下|鞋底|全身|体表|手腕|耳后|此人|该人|目标)'
    rf'(?:上|处|间|内|中)?(?:沾有|带有|沾染|留有|残留|藏有|长有|出现|露出|存在|有|显露|呈现|呈).*(?:{_ANOMALY_ALT})'
    r')$'
)

# Broad legacy vocabulary preserved strictly for generic street_tasks.classify_clue_lines compatibility.
LEGACY_WEREWOLF_CLUES = (
    '狼人', '骨骼粗壮', '危险等级', '可能遭遇', 'warning', '疯狂', '敏锐',
    '獠牙', '利爪', '兽毛', '血腥', '银器反应', '银光灼伤',
    '瞳孔异常', '夜行异常', '伪装破绽', '破绽', '异常体征', '怪物', '狼嚎',
)
WEREWOLF_CLUES = LEGACY_WEREWOLF_CLUES

# Hard passerby evidence vs. soft surface demeanor (e.g. "表情自然" can appear on disguised werewolves).
HARD_PASSERBY_CLUES = (
    '普通市民', '无异常', '体征正常', '普通路人', '路人', '清白', '并非目标', '正常居民',
)
SOFT_PASSERBY_CLUES = ('表情自然',)
PASSERBY_CLUES = (
    '普通市民', '无异常', '体征正常', '表情自然', '普通路人', '路人', '清白', '并非目标', '正常居民',
)

# Runtime action controls: ONLY 「揭发」 and 「揭穿」 authorize engaging a werewolf target.
EXPOSE_LABELS = ('揭发', '揭穿')
# Non-expose combat/action words that must NEVER authorize runtime street-hunt engagement,
# yet MUST still veto victory/settlement confirmation when present on screen.
FORBIDDEN_ENGAGE_LABELS = ('逮捕', '攻击', '讨伐', '进入战斗', '击杀', '暴露', 'attack')
ENGAGE_LABELS = EXPOSE_LABELS

# Strict dialog exclude actions ONLY; generic cancel/leave buttons must never be clicked as exclude.
EXCLUDE_LABELS = ('排除', '放行', '继续搜寻', '不是目标')
CANCEL_LEAVE_LABELS = ('取消', '放弃', '离开', '告辞', 'leave', 'cancel', 'abandon')
INTERACT_LABELS = ('盘问', '查验', '调查', '交谈', '对话', '观察', '交互', 'interact')
SETTLE_LABELS = ('狩猎完成', '战斗胜利', 'victory')
# Generic challenge banner appears 250-500ms before ordinary bounty subtitles; weak evidence only.
WEAK_SETTLE_LABELS = ('挑战成功', '挑战成坊')
RESULT_BANNER_LABELS = SETTLE_LABELS + WEAK_SETTLE_LABELS

# Kill-receipt objective counter ONLY (bare "狼人1/3" is NOT a valid kill receipt).
PROGRESS_RE = re.compile(r'(?:街头狩猎|击杀狼人|击败狼人|消灭狼人)[:(]?(\d{1,2})/(\d{1,2})\)?')
# Broad progress/collection counter filter for clue extraction (filters "狼人0/3", "收集兽毛0/3", etc.).
CLUE_COUNTER_RE = re.compile(r'.*\d{1,2}/\d{1,2}\)?$')

# Clause-splitting preserving question marks (? / ？) on their clause so questions are never lost.
_CLAUSE_SPLIT_RE = re.compile(r'(?<=[?？])|[,，。;；!！\n]+|(?=(?:但是|但|然而|不过|却|实际上|其实|反而))')
_TURN_PREFIX_RE = re.compile(r'^(?:但是|但|然而|不过|却|实际上|其实|反而)')
_HEDGE_PREFIX_RE = re.compile(r'(?:看似|自称|表面上?|看起来|像是|似乎|装作|伪装成)')

# Interrogative / speculative / conditional / hearsay clauses cannot prove an NPC is a werewolf.
_UNCERTAIN_OR_QUESTION_RE = re.compile(
    r'[?？]$|(?:吗|么|呢)$'
    r'|(?:是否|是不是|可能|疑似|也许|或许|大概|不确定|尚不确定|如果|若是|假如|万一|听说|传闻|传言|据称|据说|他们说|有人说|听人说)'
)

# Negation trigger before anomaly/target nouns (guards against "无法"/"无疑"/"非常").
_NEG_PREFIX_RE = re.compile(
    r'(?:并非|绝非|不是|并未|并无|毫无|没有|没发现|未见|未发现|未能|未检测到|未查出|不存在|已排除|排除'
    r'|不具有|不具备|缺乏|缺少|(?<![毫并])无(?![法疑论])|(?<![并绝])非(?!常))'
)
_ANOMALY_NOUN_RE = re.compile(
    r'(?:狼人|伪装者|伪装|怪物|目标|异常体征|异常|破绽|血腥|兽毛|獠牙|利爪|银器反应|银光灼伤'
    r'|骨骼粗壮|瞳孔异常|夜行异常|狼嚎|特征|痕迹|迹象|踪迹|线索|证据|嫌疑|异样)'
)
_NEG_SUFFIX_RE = re.compile(
    r'(?:狼人|伪装者|怪物|目标|异常体征|异常|破绽|血腥|兽毛|獠牙|利爪|银器反应|骨骼粗壮|特征|嫌疑|迹象|踪迹)'
    r'(?:特征|体征|反应|痕迹|证据)?(?:尚未发现|还未发现|暂未发现|未发现|不存在|已排除|为空|为无|没有|无)$'
)


@dataclass(frozen=True)
class TargetEvidence:
    verdict: str  # 'werewolf' | 'passerby' | 'conflict' | 'unknown'
    matched: tuple[str, ...] = ()
    negated: tuple[str, ...] = ()
    expose_control: tuple[str, int, int] | None = None
    exclude_control: tuple[str, int, int] | None = None
    fingerprint: str = ''
    expose_count: int = 0
    exclude_count: int = 0
    forbidden_controls: tuple[tuple[str, int, int], ...] = ()
    suspected_expose_controls: tuple[tuple[str, int, int], ...] = ()
    cancel_leave_controls: tuple[tuple[str, int, int], ...] = ()


@dataclass(frozen=True)
class GuardDecision:
    action: str  # 'engage' | 'exclude' | 'interact' | 'patrol' | 'wait' | 'stop'
    reason: str
    control: tuple[str, int, int] | None = None
    fingerprint: str = ''
    verdict: str = 'unknown'


def _control_hits(rows, labels: tuple[str, ...]) -> list[tuple[str, int, int]]:
    return [
        (t, int(x), int(y))
        for t, x, y in rows
        if isinstance(t, str) and game_text.token(t) in labels
        and 315 <= int(x) <= 1240 and 370 <= int(y) <= 695
    ]


def _suspected_expose_hits(rows) -> list[tuple[str, int, int]]:
    """Detect non-exact suspected expose buttons (e.g. '疑似揭发', '揭发目标') in control band."""
    return [
        (t, int(x), int(y))
        for t, x, y in rows
        if isinstance(t, str)
        and 315 <= int(x) <= 1240 and 370 <= int(y) <= 695
        and game_text.token(t) not in EXPOSE_LABELS
        and ('揭发' in game_text.token(t) or '揭穿' in game_text.token(t))
    ]


def has_weak_settlement(rows) -> bool:
    """Detect generic challenge-success banners that are insufficient to prove Street Hunt victory."""
    return any(
        isinstance(t, str) and any(k in game_text.token(t) for k in WEAK_SETTLE_LABELS)
        for t, _, _ in rows
    )


def has_result_banner(rows) -> bool:
    """Detect ANY explicit or weak settlement banner on screen, independent of settlement veto."""
    return any(
        isinstance(t, str) and any(k in game_text.token(t) for k in RESULT_BANNER_LABELS)
        for t, _, _ in rows
    )


def has_settlement_veto(rows) -> bool:
    """Shared veto for victory confirmation, progress counter observation, and battle->world return.

    Blocks whenever ANY number of attack/combat, expose, suspected-expose, exclude, or
    cancel/abandon/leave controls appear in the action band (independent of uniqueness).
    """
    veto_labels = EXPOSE_LABELS + FORBIDDEN_ENGAGE_LABELS + EXCLUDE_LABELS + CANCEL_LEAVE_LABELS
    if _control_hits(rows, veto_labels) or _suspected_expose_hits(rows):
        return True
    # Cancel / abandon anywhere on screen also vetoes settlement.
    return any(
        isinstance(t, str) and game_text.token(t) in ('取消', '放弃', 'cancel', 'abandon')
        for t, _, _ in rows
    )


def _clue_tokens(rows) -> list[str]:
    control_set = (
        set(EXPOSE_LABELS) | set(FORBIDDEN_ENGAGE_LABELS)
        | set(EXCLUDE_LABELS) | set(CANCEL_LEAVE_LABELS)
    )
    out: list[str] = []
    for text, x, y in rows:
        if not isinstance(text, str):
            continue
        if not (240 < int(x) < 1080 and 85 < int(y) < 640):
            continue
        tok = game_text.token(text)
        if not tok or PROGRESS_RE.fullmatch(tok) or CLUE_COUNTER_RE.fullmatch(tok) or tok in control_set:
            continue
        if 315 <= int(x) <= 1240 and 370 <= int(y) <= 695 and ('揭发' in tok or '揭穿' in tok):
            continue
        out.append(tok)
    return out


def _split_clauses(texts: list[str] | tuple[str, ...]) -> list[tuple[str, bool]]:
    clauses: list[tuple[str, bool]] = []
    for raw in texts:
        if not isinstance(raw, str):
            continue
        tok = game_text.token(raw)
        if not tok or PROGRESS_RE.fullmatch(tok) or CLUE_COUNTER_RE.fullmatch(tok):
            continue
        for part in _CLAUSE_SPLIT_RE.split(tok):
            if not part:
                continue
            has_turn = bool(_TURN_PREFIX_RE.match(part))
            body = _TURN_PREFIX_RE.sub('', part)
            if body:
                clauses.append((body, has_turn))
    return clauses


def classify_clue_safe(
    texts: list[str] | tuple[str, ...],
    *,
    strict: bool = False,
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """Classify clue text with clause-level negation & positive-whitelist runtime checks.

    - ``strict=False`` preserves the legacy ``classify_clue_lines`` contract (broad clue set,
      returns ``'werewolf' | 'passerby' | 'unknown'``).
    - ``strict=True`` enforces positive runtime constraints: only full-clause identity labels
      or exact/body-part/direct-observation physical anomaly phrases inside non-negated,
      non-interrogative, non-hedged, non-hearsay clauses count as werewolf evidence; unhedged
      passerby/negation contradicting werewolf evidence without an explicit turn returns ``'conflict'``.
    """
    clauses = _split_clauses(texts)
    if not clauses:
        return 'unknown', (), ()

    wolf_hits: list[str] = []
    negated_hits: list[str] = []
    hard_passer_hits: list[str] = []
    soft_passer_hits: list[str] = []
    has_unhedged_negation = False
    has_unhedged_hard_passer = False
    has_turn_wolf = False

    for body, has_turn in clauses:
        hedged = bool(_HEDGE_PREFIX_RE.search(body))
        is_uncertain_or_q = bool(_UNCERTAIN_OR_QUESTION_RE.search(body))

        # Check suffix negation (e.g. "狼人特征未发现", "狼人已排除", "兽毛尚未发现").
        if _NEG_SUFFIX_RE.search(body):
            negated_hits.append(body)
            if not hedged:
                has_unhedged_negation = True
            continue

        # Check prefix negation governing the remainder of this clause.
        neg_m = _NEG_PREFIX_RE.search(body)
        if neg_m is not None:
            before_neg = body[:neg_m.start()]
            neg_scope = body[neg_m.start():]
            if _ANOMALY_NOUN_RE.search(neg_scope):
                negated_hits.append(neg_scope)
                if not hedged:
                    has_unhedged_negation = True
                body = before_neg
                if not body:
                    continue

        if strict:
            clause_wolves: list[str] = []
            if not is_uncertain_or_q and not hedged:
                if _STRICT_IDENTITY_EXACT_RE.fullmatch(body):
                    clause_wolves.append('狼人')
                elif _STRICT_ANOMALY_CLAUSE_RE.fullmatch(body):
                    matched_traits = [k for k in STRICT_ANOMALY_CLUES if game_text.token(k) in body]
                    clause_wolves.extend(matched_traits or ['银器反应'])
        else:
            clause_wolves = [k for k in LEGACY_WEREWOLF_CLUES if game_text.token(k) in body]

        if clause_wolves:
            for k in clause_wolves:
                if k not in wolf_hits:
                    wolf_hits.append(k)
            if has_turn:
                has_turn_wolf = True

        clause_hard_passer = [k for k in HARD_PASSERBY_CLUES if game_text.token(k) in body]
        if clause_hard_passer:
            for k in clause_hard_passer:
                if k not in hard_passer_hits:
                    hard_passer_hits.append(k)
            if not hedged:
                has_unhedged_hard_passer = True

        clause_soft_passer = [k for k in SOFT_PASSERBY_CLUES if game_text.token(k) in body]
        for k in clause_soft_passer:
            if k not in soft_passer_hits:
                soft_passer_hits.append(k)

    if wolf_hits:
        if strict and (has_unhedged_negation or has_unhedged_hard_passer) and not has_turn_wolf:
            return 'conflict', tuple(wolf_hits), tuple(negated_hits or hard_passer_hits)
        return 'werewolf', tuple(wolf_hits), tuple(negated_hits)

    passer_hits = tuple(hard_passer_hits + soft_passer_hits)
    if passer_hits or negated_hits:
        return 'passerby', passer_hits, tuple(negated_hits)

    return 'unknown', (), ()


def inspect_clue_rows(rows) -> TargetEvidence:
    """Inspect full-frame OCR rows using strict runtime rules for verdict, controls, and fingerprint."""
    tokens = _clue_tokens(rows)
    verdict, matched, negated = classify_clue_safe(tokens, strict=True)
    expose_hits = _control_hits(rows, EXPOSE_LABELS)
    exclude_hits = _control_hits(rows, EXCLUDE_LABELS)
    forbidden_hits = _control_hits(rows, FORBIDDEN_ENGAGE_LABELS)
    suspected_expose = _suspected_expose_hits(rows)
    cancel_leave_hits = _control_hits(rows, CANCEL_LEAVE_LABELS)
    expose = expose_hits[0] if len(expose_hits) == 1 else None
    exclude = exclude_hits[0] if len(exclude_hits) == 1 else None
    fp = '|'.join(tokens[:4])[:96] if tokens else ''
    return TargetEvidence(
        verdict=verdict,
        matched=matched,
        negated=negated,
        expose_control=expose,
        exclude_control=exclude,
        fingerprint=fp,
        expose_count=len(expose_hits),
        exclude_count=len(exclude_hits),
        forbidden_controls=tuple(forbidden_hits),
        suspected_expose_controls=tuple(suspected_expose),
        cancel_leave_controls=tuple(cancel_leave_hits),
    )


def interact_fingerprint(interact: tuple[str, int, int], rows=()) -> str:
    """Build a fingerprint when a distinguishing NPC/scene label accompanies the prompt."""
    label, ix, iy = interact
    tok = game_text.token(label)
    nearby = [
        game_text.token(t)
        for t, x, y in rows
        if isinstance(t, str) and abs(int(x) - int(ix)) <= 220 and abs(int(y) - int(iy)) <= 90
        and game_text.token(t) != tok and len(game_text.token(t)) >= 2
    ]
    if not nearby:
        return ''
    return f'prompt:{tok}:{nearby[0]}'


def scenery_signature(frame):
    """Extract a tiny single-channel uint8 mid-band thumbnail (<= 24x32, ~768 bytes)."""
    if frame is None or not hasattr(frame, 'shape'):
        return None
    shape = getattr(frame, 'shape', ())
    if len(shape) < 2 or shape[0] < 120 or shape[1] < 200:
        return None
    try:
        import numpy as np
    except Exception:
        return None
    h, w = shape[0], shape[1]
    y1, y2 = int(h * 0.22), int(h * 0.78)
    x1, x2 = int(w * 0.18), int(w * 0.82)
    sy = max(1, (y2 - y1) // 24)
    sx = max(1, (x2 - x1) // 32)
    if len(shape) == 3 and shape[2] >= 3:
        small = frame[y1:y2:sy, x1:x2:sx, :3]
        u16 = np.asarray(small, dtype=np.uint16)
        return ((u16[:, :, 0] + (u16[:, :, 1] << 1) + u16[:, :, 2]) >> 2).astype(np.uint8)
    return np.asarray(frame[y1:y2:sy, x1:x2:sx], dtype=np.uint8)


def signatures_differ(sig_a, sig_b, *, threshold: int = 12, min_ratio: float = 0.05) -> bool:
    """Compare two tiny uint8 scenery signatures without float arrays."""
    if sig_a is None or sig_b is None:
        return False
    if sig_a.shape != sig_b.shape:
        return True
    import numpy as np
    a = sig_a.astype(np.int16)
    b = sig_b.astype(np.int16)
    changed = int(np.count_nonzero(np.abs(b - a) > int(threshold)))
    return (changed / max(1, sig_a.size)) >= float(min_ratio)


def scenery_changed(before, after, *, threshold: int = 12, min_ratio: float = 0.05) -> bool | None:
    """Compare mid-band scenery via tiny uint8 thumbnails; returns None if frames are not image arrays."""
    if before is None or after is None:
        return None
    if not (hasattr(before, 'shape') and hasattr(after, 'shape')):
        return None
    if getattr(before, 'shape', None) != getattr(after, 'shape', None):
        return True
    sig_a = scenery_signature(before)
    sig_b = scenery_signature(after)
    if sig_a is None or sig_b is None:
        return None
    return signatures_differ(sig_a, sig_b, threshold=threshold, min_ratio=min_ratio)


def _same_control(a: tuple[str, int, int], b: tuple[str, int, int]) -> bool:
    return (
        game_text.token(a[0]) == game_text.token(b[0])
        and abs(int(a[1]) - int(b[1])) <= 60
        and abs(int(a[2]) - int(b[2])) <= 45
    )


class RevisitGuard:
    """Bounded cooldown tracker suppressing repeated inspection of already-excluded passersby."""

    def __init__(self, *, cooldown_s: float = 45.0, cooldown_steps: int = 4, max_entries: int = 32):
        self.cooldown_s = max(0.0, float(cooldown_s))
        self.cooldown_steps = max(0, int(cooldown_steps))
        self.max_entries = max(1, int(max_entries))
        self._records: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self.step_count = 0

    def advance_step(self) -> None:
        self.step_count += 1

    def mark(self, fingerprint: str, now: float | None = None) -> None:
        if not fingerprint:
            return
        ts = time.monotonic() if now is None else float(now)
        self._records[fingerprint] = (ts, self.step_count)
        self._records.move_to_end(fingerprint)
        while len(self._records) > self.max_entries:
            self._records.popitem(last=False)

    def is_suppressed(self, fingerprint: str, now: float | None = None) -> bool:
        if not fingerprint or fingerprint not in self._records:
            return False
        ts = time.monotonic() if now is None else float(now)
        marked_at, marked_step = self._records[fingerprint]
        time_active = (ts - marked_at) < self.cooldown_s
        step_active = (self.step_count - marked_step) < self.cooldown_steps
        if not (time_active and step_active):
            self._records.pop(fingerprint, None)
            return False
        return True

    def clear(self) -> None:
        self._records.clear()


class StreetHuntGuard:
    """Stateful safety & progress coordinator for StreetHuntRunner."""

    def __init__(
        self,
        *,
        max_stalled_legs: int = 6,
        max_idle_cycles: int = 6,
        revisit_cooldown_s: float = 45.0,
        revisit_cooldown_steps: int = 4,
    ):
        self.max_stalled_legs = max(1, int(max_stalled_legs))
        self.max_idle_cycles = max(1, int(max_idle_cycles))
        self.revisit = RevisitGuard(
            cooldown_s=revisit_cooldown_s,
            cooldown_steps=revisit_cooldown_steps,
        )
        self.stalled_legs = 0
        self.oscillation_legs = 0
        self.idle_cycles = 0
        self.suppressed_revisits = 0
        self._recent_sigs: deque = deque(maxlen=4)
        self._active_prompt_fp = ''

    def clear_active_identity(self) -> None:
        """Clear any pending interrogation prompt identity so it cannot leak to a later NPC."""
        self._active_prompt_fp = ''

    def note_progress(self) -> None:
        self.stalled_legs = 0
        self.oscillation_legs = 0
        self.idle_cycles = 0

    def note_wait(self) -> GuardDecision | None:
        self.idle_cycles += 1
        if self.idle_cycles >= self.max_idle_cycles:
            return GuardDecision('stop', f'连续等待 {self.idle_cycles} 次无进展，已安全停止')
        return None

    def evaluate_clue(
        self,
        rows,
        *,
        pending_result: bool = False,
        last_interaction: str | None = None,
    ) -> GuardDecision | None:
        ev = inspect_clue_rows(rows)
        has_expose = ev.expose_count > 0 or bool(ev.suspected_expose_controls)
        has_exclude = ev.exclude_count > 0

        # Mutually exclusive controls NEVER act, regardless of verdict (werewolf, passerby, or unknown).
        if (
            (has_expose and has_exclude)
            or ev.expose_count > 1
            or ev.exclude_count > 1
            or ((has_expose or has_exclude) and (ev.forbidden_controls or ev.cancel_leave_controls))
            or (ev.expose_count > 0 and ev.suspected_expose_controls)
        ):
            return GuardDecision('wait', '出现多个互斥动作控件，等待核实', None, ev.fingerprint, ev.verdict)

        if ev.verdict == 'conflict':
            return GuardDecision('wait', '线索证据存在冲突，等待核实', None, ev.fingerprint, 'conflict')
        if ev.verdict == 'passerby':
            if ev.exclude_control and last_interaction != 'exclude':
                return GuardDecision('exclude', '识别为普通路人，执行排除', ev.exclude_control, ev.fingerprint, 'passerby')
            return GuardDecision('wait', '普通路人界面未出现唯一排除按钮，等待刷新', None, ev.fingerprint, 'passerby')
        if ev.verdict == 'werewolf':
            if not ev.expose_control:
                return GuardDecision('wait', '识别到狼人线索但未确认唯一揭发/揭穿控件，等待核实', None, ev.fingerprint, 'werewolf')
            if pending_result:
                return GuardDecision('stop', '揭发画面未切换，未重复攻击', None, ev.fingerprint, 'werewolf')
            return GuardDecision('engage', '确认狼人线索与揭发提示，准备揭发', ev.expose_control, ev.fingerprint, 'werewolf')
        # Missing clue evidence with visible expose, suspected expose, or exclude control must wait without moving.
        if has_expose or has_exclude:
            return GuardDecision('wait', '出现排查控件但缺少有效目标线索，等待核实', None, ev.fingerprint, 'unknown')
        return None

    def confirm_action(
        self,
        expected_action: str,
        expected_control: tuple[str, int, int],
        rows,
        *,
        expected_fingerprint: str = '',
        fresh_img=None,
        stale_img=None,
        pending_result: bool = False,
        last_interaction: str | None = None,
        has_modal: bool = False,
        has_redline: bool = False,
        has_result: bool = False,
    ) -> bool:
        """Fresh-frame confirmation using the exact same criterion and target identity as ``evaluate_clue``."""
        if not rows or has_modal or has_redline or has_result:
            return False
        if stale_img is not None and getattr(stale_img, 'ndim', None) == 3 and fresh_img is stale_img:
            return False
        dec = self.evaluate_clue(rows, pending_result=pending_result, last_interaction=last_interaction)
        if dec is None or dec.action != expected_action or dec.control is None:
            return False
        if expected_fingerprint and dec.fingerprint != expected_fingerprint:
            return False
        return _same_control(dec.control, expected_control)

    def confirm_interact_target(
        self,
        interact: tuple[str, int, int],
        rows,
        *,
        expected_fingerprint: str = '',
        fresh_img=None,
        stale_img=None,
    ) -> bool:
        """Fresh-frame target check for F interaction without breaking nameless F prompts."""
        if not rows or has_result_banner(rows) or has_settlement_veto(rows):
            return False
        if stale_img is not None and getattr(stale_img, 'ndim', None) == 3 and fresh_img is stale_img:
            return False
        return interact_fingerprint(interact, rows) == expected_fingerprint

    def record_excluded(
        self,
        clue_fp: str = '',
        now: float | None = None,
        *,
        from_active_inspect: bool = True,
    ) -> None:
        if clue_fp:
            self.revisit.mark(clue_fp, now=now)
        if from_active_inspect and self._active_prompt_fp:
            self.revisit.mark(self._active_prompt_fp, now=now)
        self._active_prompt_fp = ''
        self.note_progress()

    def evaluate_interact(
        self,
        interact: tuple[str, int, int],
        rows=(),
        *,
        last_interaction: str | None = None,
        now: float | None = None,
    ) -> GuardDecision:
        fp = interact_fingerprint(interact, rows)
        if has_result_banner(rows) or has_settlement_veto(rows):
            self.clear_active_identity()
            return GuardDecision('wait', '交互画面存在战斗或结算冲突，等待核实', None, fp, 'unknown')
        if self.revisit.is_suppressed(fp, now=now):
            self.clear_active_identity()
            self.suppressed_revisits += 1
            return GuardDecision('patrol', '抑制重访已排除路人，继续巡逻', None, fp, 'passerby')
        if last_interaction == 'inspect':
            return GuardDecision('wait', '已触发盘问，等待线索界面', None, fp, 'unknown')
        self._active_prompt_fp = fp
        return GuardDecision('interact', '发现未排查交互目标，执行盘问', interact, fp, 'unknown')

    def note_patrol_leg(self, frame=None) -> GuardDecision | None:
        self.clear_active_identity()
        self.revisit.advance_step()
        self.idle_cycles = 0
        sig = scenery_signature(frame)
        if sig is None:
            self.stalled_legs += 1
            if self.stalled_legs >= self.max_stalled_legs:
                return GuardDecision('stop', '巡逻连续无进展，已安全停止')
            return None

        if not self._recent_sigs:
            self._recent_sigs.append(sig)
            self.stalled_legs += 1
            if self.stalled_legs >= self.max_stalled_legs:
                return GuardDecision('stop', '巡逻画面持续无位移，已安全停止')
            return None

        prev = self._recent_sigs[-1]
        if not signatures_differ(prev, sig):
            self._recent_sigs.append(sig)
            self.stalled_legs += 1
            if self.stalled_legs >= self.max_stalled_legs:
                return GuardDecision('stop', '巡逻画面持续无位移，已安全停止')
            return None

        earlier = list(self._recent_sigs)[:-1]
        revisited = any(not signatures_differ(old, sig) for old in earlier)
        self._recent_sigs.append(sig)
        if revisited:
            self.stalled_legs = 0
            self.oscillation_legs += 1
            if self.oscillation_legs >= self.max_stalled_legs:
                return GuardDecision('stop', f'巡逻画面在相同位置反复切换 {self.oscillation_legs} 次无新进展，已安全停止')
            return None

        self.stalled_legs = 0
        self.oscillation_legs = 0
        return None
