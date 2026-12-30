"""Resolve the shared E/Q silhouettes used by the editor and combat readers."""
from functools import lru_cache
import json
from zipfile import BadZipFile

import cv2
import numpy as np

from project_paths import ASSETS


def load_icons(folder):
    """An archive key identifies a shape. Multiple skill IDs can use it."""
    index = json.loads((folder / 'silver_skills.json').read_bytes())
    masks = {}
    icons = {}
    with np.load(folder / 'silver_skill_icons.npz', allow_pickle=False) as bank:
        for rid, role in index['roles'].items():
            for skill in role['skills']:
                sid = skill['id']
                if sid not in (rid + '2', rid + '3'):
                    continue
                key = skill.get('mask')
                if not key or key not in bank.files:
                    continue
                if key not in masks:
                    mask = bank[key]
                    if mask.dtype != np.uint8 or mask.shape != (64, 64) or mask.min() == mask.max():
                        continue
                    glyph = cv2.resize(mask, (38, 38), interpolation=cv2.INTER_AREA)
                    if not (glyph > 180).any() or not (glyph < 55).any():
                        continue
                    glyph.flags.writeable = False
                    masks[key] = glyph
                icons[sid] = masks[key]
    return icons


@lru_cache(maxsize=1)
def skill_icons():
    try:
        return load_icons(ASSETS)
    except (OSError, BadZipFile, ValueError, EOFError, KeyError, TypeError, AttributeError):
        # Missing or incompatible local assets must not authorize skill taps.
        return {}
