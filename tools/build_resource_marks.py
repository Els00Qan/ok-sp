"""Build small meter edge references offline from labeled 16:9 game frames.

Input JSON maps each role ID to groups of similar frames, for example
{"1006": [["before1.jpg", "before2.jpg"], ["after1.jpg", "after2.jpg"]]}.
Paths are relative to the manifest. Include every entry in BOUNDS, omitting
the shared detective alias. Images, metadata and filenames are never exported.
"""
import argparse
import json
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from resource_marks import BOUNDS, edges


def build(manifest, dest):
    groups = json.loads(manifest.read_bytes())
    if groups.keys() != BOUNDS.keys():
        raise ValueError('Provide samples for each calibrated meter')
    masks = {}
    for rid, variants in groups.items():
        if not variants:
            raise ValueError(f'No samples for {rid}')
        refs = []
        for group in variants:
            if len(set(group)) < 2:
                raise ValueError(f'Need multiple frames for {rid}')
            samples = []
            for rel in group:
                path = manifest.parent / rel
                image = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
                if image is None or abs(image.shape[1]/image.shape[0]-16/9) > .005:
                    raise ValueError(f'Expected 16:9 game capture for {rid}')
                frame = cv2.resize(image, (1280,720), interpolation=cv2.INTER_AREA)
                samples.append(edges(frame, rid)[4:-4,4:-4])
            ref = np.median(samples, axis=0).astype(np.int8)
            if int(ref.max()) - int(ref.min()) < 16:
                raise ValueError(f'Empty reference for {rid}')
            refs.append(ref)
        masks[rid] = np.stack(refs)
    np.savez_compressed(dest, **masks)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--out', type=Path, default=ROOT/'assets'/'silver_resource_marks.npz')
    args = parser.parse_args()
    build(args.manifest, args.out)
