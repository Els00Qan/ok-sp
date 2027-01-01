"""HDR / GPU color-filter normalization and bright-ground combat & hotel card compatibility.

Pure-visual contrast and tone-mapping helpers that keep OCR and template matching
reliable under Windows HDR, NVIDIA Freestyle / AMD color filters, and bright snow/marble arenas.
"""
from __future__ import annotations

from dataclasses import dataclass
import cv2
import numpy as np

from daily_extras import find_first, has_redline, normalize_words

_HOTEL_CONFIRM = ('确认', '确定', '确认选择', '选择', '领取', 'confirm', 'ok', 'select')


@dataclass(frozen=True)
class FrameToneMetrics:
    mean_luma: float
    p95_luma: float
    std_luma: float
    clipped_white_ratio: float
    needs_hdr_fix: bool


def analyze_frame_tone(img: np.ndarray) -> FrameToneMetrics:
    """Measure brightness/clipping/contrast to detect AutoHDR washout (WGC) or dimness (WGC HDR)."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    if gray.size == 0:
        return FrameToneMetrics(0.0, 0.0, 0.0, 0.0, False)
    mean_luma = float(gray.mean())
    p95_luma = float(np.percentile(gray, 95))
    std_luma = float(gray.std())
    clipped = float((gray >= 245).mean())
    washed_out = (mean_luma >= 165.0) or (p95_luma >= 240.0 and clipped >= 0.08) or (std_luma < 36.0 and mean_luma > 120.0)
    # WGC HDR quarter-exposure (0.25x) can render AutoHDR/SDR scenes overly dim without being pitch black.
    dim_hdr = (8.0 <= mean_luma <= 52.0) and (p95_luma <= 135.0) and (std_luma >= 4.0)
    needs = washed_out or dim_hdr
    return FrameToneMetrics(
        mean_luma=round(mean_luma, 2),
        p95_luma=round(p95_luma, 2),
        std_luma=round(std_luma, 2),
        clipped_white_ratio=round(clipped, 4),
        needs_hdr_fix=needs,
    )


def normalize_hdr_gray(img: np.ndarray) -> np.ndarray:
    """Apply percentile tone-compression + CLAHE local contrast recovery on a grayscale frame."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    if gray.dtype != np.uint8:
        gray = np.clip(gray, 0, 255).astype(np.uint8)
    lo = float(np.percentile(gray, 2))
    hi = float(np.percentile(gray, 98))
    if hi - lo >= 12.0:
        stretched = np.clip((gray.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)
    else:
        stretched = gray
    clahe = cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8))
    return clahe.apply(stretched)


def normalize_hdr_bgr(img: np.ndarray) -> np.ndarray:
    """Apply LAB L-channel tone recovery so color filters / HDR washout don't break OCR."""
    if img.ndim != 3 or img.shape[2] < 3:
        return normalize_hdr_gray(img)
    bgr = img[:, :, :3]
    if bgr.dtype != np.uint8:
        bgr = np.clip(bgr, 0, 255).astype(np.uint8)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    l_norm = normalize_hdr_gray(l_ch)
    merged = cv2.merge((l_norm, a_ch, b_ch))
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def hotel_confirm_button_hdr(img: np.ndarray, reader) -> tuple[int, int] | None:
    """Find the hotel card/gift confirm button even under HDR or GPU color filters."""
    if reader is None or img is None:
        return None
    for candidate in (img, normalize_hdr_bgr(img)):
        rows = normalize_words(reader.words(candidate, 460, 540, 820, 710, .74, 2.0))
        if not rows or has_redline(rows):
            continue
        btn = find_first(rows, _HOTEL_CONFIRM, x_range=(480, 800), y_range=(550, 705))
        if btn:
            return (btn[1], btn[2])
    return None


def read_hotel_offers_hdr(stage: str, reader, img: np.ndarray, read_offers_fn):
    """Wrap silver_match.read_offers with HDR/filter tone-normalized fallback."""
    direct = read_offers_fn(stage, reader, img)
    if direct is not None:
        return direct
    if not isinstance(img, np.ndarray) or img.ndim < 2:
        return None
    tone = analyze_frame_tone(img)
    if not tone.needs_hdr_fix:
        return None
    fixed = normalize_hdr_bgr(img)
    return read_offers_fn(stage, reader, fixed, retry=True)


def bright_ground_hud_active(gray: np.ndarray, hud_scores_fn) -> bool:
    """Detect combat HUD on washed-out bright ground or HDR frames without false positives.

    Only engages when the bottom-right HUD region is genuinely bright/low-contrast,
    re-evaluates ``hud_scores_fn`` on CLAHE-recovered luminance, and requires strong
    multi-landmark consensus (HP + guard/dash + skill/task).
    """
    if not isinstance(gray, np.ndarray) or gray.ndim != 2 or gray.shape != (720, 1280):
        return False
    hud_strip = gray[350:710, 960:1275]
    strip_mean = float(hud_strip.mean())
    strip_p95 = float(np.percentile(hud_strip, 95))
    strip_std = float(hud_strip.std())
    dim_strip = (8.0 <= strip_mean <= 52.0) and (strip_p95 <= 135.0) and (strip_std >= 4.0)
    if not dim_strip and strip_mean < 150.0 and not (strip_mean >= 120.0 and strip_p95 >= 235.0):
        return False
    norm = normalize_hdr_gray(gray)
    guard, dash, e, q, hp, task = hud_scores_fn(norm)
    legends = (guard > .54 and dash > .50) or (guard > .44 and dash > .64 and task > .58)
    if legends and sum([e > .52, q > .50, hp > .66, task > .58]) >= 2:
        return True
    return False


def match_template_hdr(roi: np.ndarray, template: np.ndarray, *, min_std_ratio: float = 0.55) -> tuple[float, tuple[int, int]]:
    """Retry TM_CCOEFF_NORMED on tone-normalized grayscale ROI when AutoHDR washes out or dims it."""
    if roi.size == 0 or roi.shape[0] < template.shape[0] or roi.shape[1] < template.shape[1]:
        return 0.0, (0, 0)
    if not analyze_frame_tone(roi).needs_hdr_fix:
        return 0.0, (0, 0)
    norm = normalize_hdr_gray(roi)
    h, w = template.shape[:2]
    _, q, _, (u, v) = cv2.minMaxLoc(cv2.matchTemplate(norm, template, cv2.TM_CCOEFF_NORMED))
    if q > 0.5 and norm[v:v + h, u:u + w].std() < min_std_ratio * template.std():
        return 0.0, (0, 0)
    return float(q), (int(u), int(v))
