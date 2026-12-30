"""Image-only sweep/return-to-start detection for hotel door searches.

The tracker consumes a sequence of already captured frames. It never sends
input or touches game state. A sweep is complete only after the view really
left the starting view with coherent image motion and then came back to it
over ordered frames. A short left/right sway and a frozen camera are reported
separately.

"""
from collections import deque
from dataclasses import dataclass, replace
import cv2
import numpy as np


IDLE = 'idle'
TURNING = 'turning'
RETURNING = 'returning'
UNTURNED = 'unturned'
OSCILLATING = 'oscillating'
COMPLETE = 'complete'
INVALID = 'invalid'

@dataclass(frozen=True)
class SweepResult:
    """One tracker observation. Right means the camera turned right."""
    index: int = 0
    state: str = IDLE
    complete: bool = False
    oscillating: bool = False
    unturned: bool = False
    returning: bool = False
    direction: str = ''
    score: float = 1.
    dx: float = 0.
    dy: float = 0.
    shift: float = 0.
    net: float = 0.
    path: float = 0.
    steps: int = 0
    moved_steps: int = 0
    still_steps: int = 0
    reversals: int = 0
    return_step: int | None = None
    reason: str = ''

    @property
    def retraced(self):
        # A single backwards estimate can be parallax. Require substantial
        # travel back to the initial view or several cancelled turns.
        return (self.oscillating and self.steps>=4 and self.path>=.08
                and abs(self.net)<=self.path*.25
                and (self.score>=.90 or self.reversals>=3))


def as_gray(frame):
    """Accept grayscale or colour arrays without requiring a particular dtype."""
    if not isinstance(frame, np.ndarray) or not frame.size:
        return None
    if frame.ndim == 2:
        gray = frame
    elif frame.ndim == 3:
        if frame.shape[2] == 1:
            gray = frame[:, :, 0]
        elif frame.shape[2] == 4:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY)
        elif frame.shape[2] == 3:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        else:
            return None
    else:
        return None
    if gray.dtype != np.uint8:
        try:
            values = gray.astype(np.float32)
            if np.isfinite(values).any() and np.nanmax(values) <= 1.:
                values *= 255.
            gray = np.clip(np.nan_to_num(values), 0, 255).astype(np.uint8)
        except (TypeError, ValueError):
            return None
    return np.ascontiguousarray(gray)


def _prepare(frame, width):
    height, original_width = frame.shape[:2]
    if height < 8 or original_width < 32:
        return None
    new_width = min(width, original_width)
    new_height = max(8, int(round(height * new_width / original_width)))
    if (original_width, height) != (new_width, new_height):
        interpolation = cv2.INTER_AREA if new_width < original_width else cv2.INTER_LINEAR
        frame = cv2.resize(frame, (new_width, new_height), interpolation=interpolation)
    return frame


def _is_still(a, b):
    if a.shape != b.shape:
        return False
    if np.array_equal(a, b):
        return True
    delta = cv2.absdiff(a, b)
    return bool(delta.mean() < .8 and
                np.count_nonzero(delta >= 6) < max(8, .002 * a.size))


def _flow_lk(a, b):
    height, width = a.shape
    points = cv2.goodFeaturesToTrack(a, maxCorners=360, qualityLevel=.008,
                                     minDistance=5, blockSize=5)
    if points is None or len(points) < 8:
        return None
    settings = dict(winSize=(31, 31), maxLevel=4,
                    criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 20, .02))
    nxt, status, _ = cv2.calcOpticalFlowPyrLK(a, b, points, None, **settings)
    if nxt is None or status is None:
        return None
    back, status2, _ = cv2.calcOpticalFlowPyrLK(b, a, nxt, None, **settings)
    if back is None or status2 is None:
        return None
    p = points.reshape(-1, 2)
    q = nxt.reshape(-1, 2)
    r = back.reshape(-1, 2)
    keep = ((status.ravel() != 0) & (status2.ravel() != 0)
            & (np.max(np.abs(p - r), axis=1) < 1.0))
    p, q = p[keep], q[keep]
    if len(p) < 6:
        return None
    delta = q - p
    dx, dy = np.median(delta, axis=0)
    tolerance_x = max(1.5, min(6., abs(dx) * .25 + 1.))
    tolerance_y = max(1.5, min(6., abs(dy) * .25 + 1.))
    support = ((np.abs(delta[:, 0] - dx) <= tolerance_x)
               & (np.abs(delta[:, 1] - dy) <= tolerance_y))
    count = int(support.sum())
    if count < max(4, .45 * len(p)):
        return None
    if (np.ptp(p[support, 0]) < .05 * width
            and np.ptp(p[support, 1]) < .05 * height):
        return None
    dx = float(np.median(delta[support, 0]))
    dy = float(np.median(delta[support, 1]))
    confidence = .45 + .55 * min(1., count / max(6., .30 * len(p)))
    return dx, dy, max(0., min(1., confidence))


def _flow_orb(a, b):
    try:
        orb = cv2.ORB_create(nfeatures=500, fastThreshold=7)
        ka, da = orb.detectAndCompute(a, None)
        kb, db = orb.detectAndCompute(b, None)
    except (AttributeError, cv2.error):
        return None
    if da is None or db is None or min(len(ka), len(kb)) < 8:
        return None
    try:
        pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    except cv2.error:
        return None
    matches = [m for pair in pairs if len(pair) == 2
               for m, n in (pair,) if m.distance < .75 * n.distance]
    if len(matches) < 8:
        return None
    p = np.float32([ka[m.queryIdx].pt for m in matches])
    q = np.float32([kb[m.trainIdx].pt for m in matches])
    try:
        matrix, inliers = cv2.estimateAffinePartial2D(
            p, q, method=cv2.RANSAC, ransacReprojThreshold=3., maxIters=1000)
    except cv2.error:
        return None
    if matrix is None or inliers is None:
        return None
    keep = inliers.ravel().astype(bool)
    if keep.sum() < 6 or keep.mean() < .32:
        return None
    if abs(matrix[0, 1]) > .22 or abs(matrix[1, 0]) > .22:
        return None
    delta = q[keep] - p[keep]
    dx, dy = np.median(delta, axis=0)
    return float(dx), float(dy), min(1., .4 + .6 * float(keep.mean()))


def _flow_patch(a, b):
    height, width = a.shape
    if width < 64 or height < 32:
        return None
    search_x = max(12, min(int(.42 * width), 140))
    search_y = max(4, min(int(.20 * height), 24))
    samples = []
    for fx in (.18, .38, .62, .82):
        for fy in (.30, .65):
            patch_w = max(16, int(.22 * width))
            patch_h = max(12, int(.26 * height))
            x0 = int(fx * width - patch_w / 2)
            y0 = int(fy * height - patch_h / 2)
            if x0 < 0 or y0 < 0 or x0 + patch_w > width or y0 + patch_h > height:
                continue
            patch = a[y0:y0 + patch_h, x0:x0 + patch_w]
            if float(patch.std()) < 4.:
                continue
            sx0, sx1 = max(0, x0 - search_x), min(width, x0 + patch_w + search_x)
            sy0, sy1 = max(0, y0 - search_y), min(height, y0 + patch_h + search_y)
            roi = b[sy0:sy1, sx0:sx1]
            if roi.shape[0] < patch_h or roi.shape[1] < patch_w:
                continue
            scores = cv2.matchTemplate(roi, patch, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (u, v) = cv2.minMaxLoc(scores)
            if peak < .72:
                continue
            copy = scores.copy()
            copy[max(0, v - 2):v + 3, max(0, u - 2):u + 3] = -1.
            if cv2.minMaxLoc(copy)[1] > peak - .04:
                continue
            samples.append((sx0 + u - x0, sy0 + v - y0, float(peak)))
    if len(samples) < 2:
        return None
    xs = np.array([s[0] for s in samples], np.float32)
    ys = np.array([s[1] for s in samples], np.float32)
    dx, dy = float(np.median(xs)), float(np.median(ys))
    inliers = ((np.abs(xs - dx) <= max(2., abs(dx) * .20 + 1.))
               & (np.abs(ys - dy) <= max(2., abs(dy) * .20 + 1.)))
    if int(inliers.sum()) < 2:
        return None
    dx = float(np.median(xs[inliers]))
    dy = float(np.median(ys[inliers]))
    confidence = min(1., .35 + .65 * min(1., inliers.sum() / max(2., len(samples))))
    return dx, dy, confidence


def _measure(a, b):
    """Return kind, dx, dy, confidence. dx>0 means scenery moved right."""
    if _is_still(a, b):
        return 'still', 0., 0., 1.
    height, width = a.shape
    for detector in (_flow_lk, _flow_orb, _flow_patch):
        try:
            reading = detector(a, b)
        except cv2.error:
            reading = None
        if not reading:
            continue
        dx, dy, confidence = reading
        if abs(dx) > .60 * width or abs(dy) > .35 * height:
            continue
        if np.hypot(dx, dy) < 1.1:
            return 'still', 0., 0., 1.
        return 'motion', float(dx), float(dy), float(confidence)
    return 'unknown', 0., 0., 0.


def _similarity(start, current, shift_frac=.045):
    """Robust local correlation that ignores flat overlays/occlusion."""
    if start.shape != current.shape:
        return 0.
    height, width = start.shape
    max_x = max(5, int(round(shift_frac * width)))
    max_y = max(3, int(round(.06 * height)))
    patches = []
    for x0f, x1f in ((.05, .29), (.36, .64), (.71, .95)):
        for y0f, y1f in ((.12, .47), (.53, .88)):
            x0, x1 = int(round(x0f * width)), int(round(x1f * width))
            y0, y1 = int(round(y0f * height)), int(round(y1f * height))
            if x1 - x0 < 8 or y1 - y0 < 6:
                continue
            patch = start[y0:y1, x0:x1]
            if float(patch.std()) < 3.:
                continue
            sx0, sx1 = max(0, x0 - max_x), min(width, x1 + max_x)
            sy0, sy1 = max(0, y0 - max_y), min(height, y1 + max_y)
            roi = current[sy0:sy1, sx0:sx1]
            if roi.shape[0] < patch.shape[0] or roi.shape[1] < patch.shape[1]:
                continue
            scores = cv2.matchTemplate(roi, patch, cv2.TM_CCOEFF_NORMED)
            _, quality, _, (u, v) = cv2.minMaxLoc(scores)
            patches.append((float(quality), sx0 + u - x0, sy0 + v - y0))
    if len(patches) >= 2:
        med_x = float(np.median([p[1] for p in patches]))
        med_y = float(np.median([p[2] for p in patches]))
        inliers = [p for p in patches
                   if abs(p[1] - med_x) <= max(3., .02 * width)
                   and abs(p[2] - med_y) <= max(3., .04 * height)]
        if len(inliers) >= 2:
            score = float(np.mean([p[0] for p in inliers]))
            if len(inliers) < len(patches):
                score *= .82 + .18 * (len(inliers) / len(patches))
            return max(0., min(1., score))
        return max(0., min(.35, float(np.median([p[0] for p in patches]))))
    if len(patches) == 1:
        return max(0., min(1., patches[0][0]))
    a = start.astype(np.float32)
    b = current.astype(np.float32)
    a -= a.mean()
    b -= b.mean()
    denominator = float(np.sqrt((a * a).sum() * (b * b).sum()))
    if denominator < 1e-6:
        return 1. if np.array_equal(start, current) else 0.
    return max(0., min(1., float((a * b).sum() / denominator)))


class SweepTracker:
    """Stateful sweep detector. Right turn moves scenery left (dx < 0)."""

    def __init__(self, *, width=320, min_travel=.55, return_score=.72,
                 min_step=.004):
        self.width = width
        self.min_travel = min_travel
        self.return_score = return_score
        self.min_step = min_step
        self.reset()

    def reset(self, frame=None):
        self._start = self._prev = None
        self._departure = None
        self.repeated_views = False
        self._records = deque(maxlen=12)
        self._index = 0
        self._direction = ''
        self._departed = False
        self._depart_index = None
        self._signed = 0.
        self._path = 0.
        self._opposite = 0.
        self._moved_steps = 0
        self._still_steps = 0
        self._reversals = 0
        self._complete = False
        self._oscillating = False
        self._unturned = False
        self._returning = False
        self._return_step = None
        self._reason = ''
        self._result = SweepResult()
        if frame is not None:
            return self.observe(frame)
        return self._result

    @property
    def state(self):
        return self._result.state

    @property
    def complete(self):
        return self._complete

    @property
    def return_step(self):
        return self._return_step

    @property
    def steps(self):
        return self._index

    def snapshot(self):
        return self._result

    def observe(self, frame, *, expected=None):
        gray = as_gray(frame)
        current = _prepare(gray, self.width) if gray is not None else None
        if current is None:
            self._reason = 'invalid_frame'
            self._still_steps = 0
            self._unturned = False
            self._result = replace(self._result, state=INVALID, complete=False, still_steps=0,
                                   oscillating=False, unturned=False,
                                   returning=False, reason=self._reason)
            return self._result
        if self._start is None:
            self._start = self._prev = current
            self._index = 0
            self._records.append(dict(index=0, score=1., turn=0., valid=False,
                                      direction='', still=True))
            self._result = SweepResult(index=0, state=IDLE, score=1.,
                                       direction='', steps=0)
            return self._result
        self._index += 1
        if self._complete:
            self._prev = current
            self._result = replace(self._result, index=self._index,
                                   steps=self._index,
                                   return_step=self._return_step)
            return self._result

        kind, dx, dy, confidence = _measure(self._prev, current)
        width = current.shape[1]
        score = _similarity(self._start, current)
        # Fast yaw can skip all overlap. Seeing the same two distinct views
        # again in order can stop a search, but cannot prove a 360-degree
        # turn. A single scene cut, exposure change or frozen view won't do.
        if (self._records[-1]['score'] >= .90 and score < .35
                and self._start.std() >= 8 and current.std() >= 8):
            if self._departure is None:
                self._departure = self._index, current
            elif (self._index >= 5 and self._index - self._departure[0] >= 2
                  and _similarity(self._departure[1], current) >= .90):
                self.repeated_views = True
        dx_units = dx / width
        turn_delta = -dx_units     # positive means the camera turned right
        moved = False
        step_direction = ''
        if kind == 'motion' and abs(dx_units) >= self.min_step:
            moved = True
            step_direction = 'right' if turn_delta > 0 else 'left'
            if expected in ('left', 'right') and step_direction != expected:
                # The camera did move. Only the measured direction contributes
                # to travel, even if the commanded turn was different.
                self._reason='opposite_motion'
            self._moved_steps += 1
            self._still_steps = 0
            self._unturned = False
            if not self._direction:
                self._direction = step_direction
            elif step_direction != self._direction:
                self._opposite += abs(dx_units)
                if self._opposite >= .02 or abs(dx_units) >= .015:
                    self._reversals += 1
                    self._oscillating = True
                    self._reason = 'direction_reversed'
            self._signed += turn_delta
            self._path += abs(dx_units)
            if not self._departed and self._moved_steps >= 1 and abs(self._signed) >= .025:
                self._departed = True
                self._depart_index = self._index
        elif kind == 'still':
            moved = False
            self._still_steps += 1
            if self._moved_steps == 0 and self._index >= 2:
                self._unturned = True
                if not self._oscillating:
                    self._reason = 'no_image_motion'
        else:
            # An unmatched pair also breaks a sequence of confirmed still views.
            self._still_steps = 0
            self._unturned = False
            moved = False
            if not self._complete and not self._oscillating:
                self._returning = False
            self._reason = 'unmatched_motion'

        self._records.append(dict(index=self._index, score=score,
                                  turn=turn_delta, valid=moved,
                                  direction=step_direction,
                                  still=(kind == 'still')))
        progress = self._signed if self._direction == 'right' else -self._signed
        if self._departed and self._direction:
            if progress < 0:
                self._returning = False
            elif score >= self.return_score:
                self._returning = True
            elif score < .5 * self.return_score:
                self._returning = False

        if (self._departed and not self._oscillating and not self._complete
                and self._direction and progress >= self.min_travel
                and score >= self.return_score):
            recent = list(self._records)[-3:]
            same_motion = [r for r in recent
                           if r['valid'] and r['direction'] == self._direction]
            if kind == 'still':
                ordered = (len(recent) >= 2 and recent[-2]['valid']
                           and recent[-2]['direction'] == self._direction)
            else:
                ordered = (recent[-1]['valid'] and
                           recent[-1]['direction'] == self._direction and
                           len(same_motion) >= 2)
            earlier = [r['score'] for r in recent[:-1]]
            rising = bool(earlier) and score >= min(earlier) + .03 and (
                score >= earlier[-1] - .02)
            near = sum(1 for r in recent if r['score'] >= self.return_score)
            if ordered and (rising or near >= 2):
                self._complete = True
                self._return_step = self._index
                self._returning = True
                self._reason = 'returned_to_start'

        if self._complete:
            state = COMPLETE
        elif self._oscillating:
            state = OSCILLATING
        elif self._unturned:
            state = UNTURNED
        elif self._departed and self._returning:
            state = RETURNING
        elif self._moved_steps:
            state = TURNING
        else:
            state = IDLE if kind == 'still' else INVALID
        self._prev = current
        self._result = SweepResult(
            index=self._index, state=state, complete=self._complete,
            oscillating=self._oscillating, unturned=self._unturned,
            returning=self._returning, direction=self._direction,
            score=round(float(score), 4), dx=round(float(dx), 2),
            dy=round(float(dy), 2), shift=round(float(dx_units), 5),
            net=round(float(self._signed), 5), path=round(float(self._path), 5),
            steps=self._index, moved_steps=self._moved_steps,
            still_steps=self._still_steps, reversals=self._reversals,
            return_step=self._return_step, reason=self._reason)
        return self._result


def track_frames(frames, **options):
    """Run a tracker over frames and return its final snapshot as a dict."""
    tracker = SweepTracker(**options)
    for frame in frames:
        tracker.observe(frame)
    result = tracker.snapshot()
    return {
        'state': result.state, 'outcome': result.state,
        'complete': result.complete, 'swept': result.complete,
        'oscillating': result.oscillating, 'unturned': result.unturned,
        'returning': result.returning, 'direction': result.direction,
        'steps': result.steps, 'return_step': result.return_step,
        'moved_steps': result.moved_steps, 'still_steps': result.still_steps,
        'reversals': result.reversals, 'score': result.score,
        'net': result.net, 'path': result.path, 'reason': result.reason,
    }
