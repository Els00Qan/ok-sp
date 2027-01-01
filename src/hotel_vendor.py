"""Bounded offline planner for finding the supply-shop clerk in QA85.

The helper is intentionally free of cv2/numpy/game imports so it can be
tested in isolation.  It only plans short lateral moves toward a repeatedly
verified 补给商店 crest/caption.  It never emits F or click input; existing
hotel prompt/badge validation and the worker-owned fresh-frame recheck stay
in charge of opening the shop.
"""
from __future__ import annotations

from dataclasses import dataclass


SHOP_ROOMS = ((4, 8), (4, 12), (10, 12))
SHOP_NAME = '补给商店'
MAX_SIDE_STEPS = 3
MIN_PROGRESS = 10
AIM_X = 525
AIM_TOLERANCE = 60
# Same bound as hotel_route.NAV_RECHECK_MAX; kept local to avoid an import cycle.
MARKER_WINDOW = 2.0
MARKER_DX = 28
MARKER_DY = 20
RETREAT_POINT = (640, 360)
_OPPOSITE = {'left': 'right', 'right': 'left'}


@dataclass(frozen=True)
class Marker:
    """A shop-name + blue-scale marker observation from one fresh frame."""
    x: int
    y: int
    name: str = SHOP_NAME


@dataclass(frozen=True)
class Decision:
    kind: str  # idle | wait | side | retreat | handoff | done
    move: str = ''  # only left/right; never F or click
    point: tuple[int, int] | None = None
    name: str = ''
    label: str = ''
    reason: str = ''


class VendorSearch:
    """Once-per-room, bounded clerk search state machine.

    `update()` only reads observations and proposes a move.  All step and
    retreat counters change in `recorded_side()` / `recorded_retreat()`,
    which the route calls only after the worker reports a delivered input.
    """

    def __init__(self, *, max_steps: int = MAX_SIDE_STEPS, min_progress: int = MIN_PROGRESS,
                 aim: int = AIM_X, aim_tolerance: int = AIM_TOLERANCE,
                 window: float = MARKER_WINDOW, dx: int = MARKER_DX, dy: int = MARKER_DY):
        self.max_steps = max_steps
        self.min_progress = min_progress
        self.aim = aim
        self.aim_tolerance = aim_tolerance
        self.window = window
        self.dx = dx
        self.dy = dy
        self.attempted_room = None
        self.phase = 'idle'  # idle | side | retreat | done
        self.marker = None
        self.pending_marker = None
        self.pending_at = 0.
        self.marker_misses = 0
        self.after = None  # (old point, side, time) for a delivered side step
        self.proposal = None  # (side, point) until the route/worker delivers it
        self.steps = ()  # delivered side moves
        self.retreat = ()  # pending opposite moves
        self.retreat_sent = 0
        self.feedback_blocked = False
        self.feedback_reason = ''
        self.last_reason = ''

    @property
    def active(self) -> bool:
        return self.phase in ('side', 'retreat')

    def _new(self):
        return VendorSearch(max_steps=self.max_steps, min_progress=self.min_progress,
                            aim=self.aim, aim_tolerance=self.aim_tolerance,
                            window=self.window, dx=self.dx, dy=self.dy)

    def clone(self):
        """Copy all room-local memory, e.g. a same-room renewal."""
        other = self._new()
        for key in ('attempted_room', 'phase', 'marker', 'pending_marker', 'pending_at',
                    'marker_misses', 'after', 'proposal', 'steps', 'retreat',
                    'retreat_sent', 'feedback_blocked', 'feedback_reason', 'last_reason'):
            setattr(other, key, getattr(self, key))
        return other

    def carry_memory(self):
        """Keep only the once-per-room guard across a native reset."""
        other = self._new()
        other.attempted_room = self.attempted_room
        return other

    def cancel_for_stage(self):
        """Leave with no movement for a menu, shop page or shop exit."""
        if self.phase in ('side', 'retreat'):
            self.phase = 'done'
            self.last_reason = 'stage_changed'
        self.pending_marker = None
        self.marker_misses = 0
        self.after = None
        self.proposal = None
        self.retreat = ()
        self.feedback_blocked = False
        self.feedback_reason = ''

    def note_feedback(self, *, still: bool = False, stale_side: bool = False,
                      invalidated: bool = False):
        """Record a blocked/failed motion feedback for the last delivered step."""
        if self.active and (still or stale_side or invalidated):
            self.feedback_blocked = True
            self.feedback_reason = ('invalidated' if invalidated else
                                    'stale_side' if stale_side else 'still')

    def recorded_side(self, side: str, now: float, point=None) -> bool:
        if self.phase != 'side' or side not in _OPPOSITE:
            return False
        if self.after is not None:
            return False
        if self.proposal is not None and self.proposal[0] != side:
            return False
        marker = self.proposal[1] if self.proposal else point
        if marker is None:
            return False
        self.steps = (*self.steps, side)
        self.after = (tuple(marker), side, now)
        self.proposal = None
        self.pending_marker = None
        self.marker_misses = 0
        self.feedback_blocked = False
        self.feedback_reason = ''
        self.last_reason = 'side_delivered'
        return True

    def recorded_retreat(self, side: str, now: float) -> bool:
        if self.phase != 'retreat' or not self.retreat or self.retreat[0] != side:
            return False
        self.retreat = self.retreat[1:]
        self.retreat_sent += 1
        self.proposal = None
        self.pending_marker = None
        self.marker_misses = 0
        self.after = None
        self.feedback_blocked = False
        if not self.retreat:
            self.phase = 'done'
            self.last_reason = 'retreated'
        return True

    def _clear_action(self):
        self.after = None
        self.proposal = None
        self.pending_marker = None
        self.marker_misses = 0
        self.retreat = ()
        self.feedback_blocked = False
        self.feedback_reason = ''

    def _cancel_or_idle(self, reason: str):
        if self.phase in ('side', 'retreat'):
            self.phase = 'done'
            self._clear_action()
            self.last_reason = reason
            return Decision('done', reason=reason, label='补给商店 · 结束寻找店员')
        self._clear_action()
        return Decision('idle')

    def _begin_retreat(self, reason: str):
        self.last_reason = reason
        self._clear_action()
        if not self.steps:
            self.phase = 'done'
            return Decision('done', reason=reason,
                            label='补给商店 · 结束寻找店员，返回原路径')
        self.retreat = tuple(_OPPOSITE[side] for side in reversed(self.steps))
        self.phase = 'retreat'
        side = self.retreat[0]
        return Decision('retreat', move=side, point=RETREAT_POINT,
                        name='vendor_back_' + side,
                        label='补给商店 · 退回原路径', reason=reason)

    def _side_decision(self, marker: Marker, reason: str):
        side = 'left' if marker.x < self.aim else 'right'
        point = (int(marker.x), int(marker.y))
        self.proposal = (side, point)
        self.marker = marker
        return Decision('side', move=side, point=point,
                        name='vendor_side_' + side,
                        label='补给商店 · 向店员短侧移', reason=reason)

    def update(self, now: float, *, background: bool, enabled: bool, room,
               confirmed_room, live_room, stage_doors: bool = True,
               vendor: bool = False, marker: Marker | None = None,
               vendor_prompt: bool = False, battle: bool = False,
               menu: bool = False, left_shop: bool = False) -> Decision:
        # Any unsafe/foreground/disabled transition cancels without moving.
        if not background:
            return self._cancel_or_idle('foreground')
        if not enabled:
            return self._cancel_or_idle('disabled')
        if not stage_doors:
            return self._cancel_or_idle('stage_changed')
        if vendor or left_shop:
            return self._cancel_or_idle('shop_exit')
        if menu:
            return self._cancel_or_idle('menu')
        if battle:
            return self._cancel_or_idle('battle')
        if room is None or confirmed_room != room or live_room != room:
            return self._cancel_or_idle('room_mismatch')
        if room not in SHOP_ROOMS:
            return self._cancel_or_idle('not_shop_room')

        # Existing verified F 购买 prompt is owned by the normal hotel shop
        # path.  Never press F or sidestep over it; stop moving and hand off.
        if vendor_prompt:
            if self.phase in ('side', 'retreat'):
                self.phase = 'done'
                self._clear_action()
                self.last_reason = 'vendor_prompt'
            return Decision('handoff', reason='vendor_prompt',
                            label='补给商店 · 已确认店员提示，交由现有交互核实')

        if self.phase == 'retreat':
            if not self.retreat:
                self.phase = 'done'
                return Decision('idle')
            side = self.retreat[0]
            return Decision('retreat', move=side, point=RETREAT_POINT,
                            name='vendor_back_' + side,
                            label='补给商店 · 退回原路径', reason=self.last_reason)

        # Once per room: after an attempt (success, abort or retreat) never
        # start another search in the same confirmed shop room.
        if self.attempted_room == room and self.phase not in ('side', 'retreat'):
            self.pending_marker = None
            self.marker_misses = 0
            return Decision('idle')

        if marker is not None:
            if (marker.name != SHOP_NAME or not (0 < marker.x < 1280 and 0 < marker.y < 720)):
                marker = None

        if marker is None:
            self.pending_marker = None
            self.marker_misses = 0
            if self.phase == 'side':
                return self._begin_retreat('marker_missing')
            return Decision('idle')

        # Evaluate progress only after a delivered side step.  Nothing is
        # counted until recorded_side(); a dropped proposal keeps waiting.
        if self.phase == 'side' and self.after is not None:
            old_point, _, _ = self.after
            old_error = abs(old_point[0] - self.aim)
            new_error = abs(marker.x - self.aim)
            blocked = self.feedback_blocked
            self.feedback_blocked = False
            self.feedback_reason = ''
            self.after = None
            if blocked:
                return self._begin_retreat('step_blocked')
            if new_error > old_error - self.min_progress:
                return self._begin_retreat('no_progress')
            if len(self.steps) >= self.max_steps:
                return self._begin_retreat('step_limit')
            if new_error <= self.aim_tolerance:
                return self._begin_retreat('aligned_no_prompt')
            self.pending_marker = (marker, now)
            self.pending_at = now
            self.marker_misses = 0
            self.marker = marker
            return Decision('wait', label='补给商店 · 确认店员位置')

        if self.phase == 'side' and self.feedback_blocked:
            self.feedback_blocked = False
            self.feedback_reason = ''
            return self._begin_retreat('step_blocked')

        # Keep the exact proposed point while the route waits for its
        # existing two-frame proposal match and the worker fresh-frame check.
        if self.phase == 'side' and self.proposal is not None:
            side, point = self.proposal
            if abs(marker.x - point[0]) <= 60 and abs(marker.y - point[1]) <= 60:
                self.marker = marker
                return Decision('side', move=side, point=point,
                                name='vendor_side_' + side,
                                label='补给商店 · 向店员短侧移')
            self.proposal = None
            self.pending_marker = (marker, now)
            self.pending_at = now
            self.marker_misses = 0
            return Decision('wait', label='补给商店 · 核对店员标志')

        pending = self.pending_marker
        if pending is None:
            self.pending_marker = (marker, now)
            self.pending_at = now
            self.marker_misses = 0
            return Decision('wait', label='补给商店 · 核对店员标志')
        previous, previous_at = pending
        fresh = (0 < now - previous_at <= self.window
                 and abs(previous.x - marker.x) <= self.dx
                 and abs(previous.y - marker.y) <= self.dy)
        if not fresh:
            self.pending_marker = (marker, now)
            self.pending_at = now
            self.marker_misses += 1
            if self.marker_misses >= 2:
                self.pending_marker = None
                self.marker_misses = 0
                if self.phase == 'side':
                    return self._begin_retreat('marker_unstable')
                return Decision('idle')
            return Decision('wait', label='补给商店 · 核对店员标志')
        self.pending_marker = None
        self.marker_misses = 0
        self.marker = marker

        if self.phase == 'idle':
            self.attempted_room = room
            self.phase = 'side'
            self.steps = ()
            self.retreat = ()
            self.retreat_sent = 0
            self.after = None
            self.proposal = None
            self.feedback_blocked = False
            if abs(marker.x - self.aim) <= self.aim_tolerance:
                self.phase = 'done'
                self.last_reason = 'aligned_no_prompt'
                return Decision('done', reason='aligned_no_prompt',
                                label='补给商店 · 店员已在对准范围内')
            return self._side_decision(marker, 'verified_marker')
        if self.phase == 'side':
            if abs(marker.x - self.aim) <= self.aim_tolerance:
                return self._begin_retreat('aligned_no_prompt')
            return self._side_decision(marker, 'next_step')
        return Decision('idle')
