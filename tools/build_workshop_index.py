"""Build and strictly validate a Phase-1 static SilverPinion Workshop index.json.

Usage (local or GitHub Actions):
    python tools/build_workshop_index.py --rotations-dir ./rotations --out ./index.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from axis_import import preview_axis
from silver_match import ROLES


def build_index(rotations_dir: Path, out_path: Path, *, base_raw_url: str = '') -> dict:
    items: list[dict] = []
    seen_ids: set[str] = set()

    for path in sorted(rotations_dir.glob('*.json')):
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(raw, dict):
            raise ValueError(f'{path.name}: 顶层必须是 JSON 对象')
        eid = str(raw.get('id') or path.stem).strip()
        if not eid or eid in seen_ids:
            raise ValueError(f'{path.name}: 无效或重复的 id ({eid!r})')
        seen_ids.add(eid)

        sp1 = str(raw.get('sp1') or '').strip()
        payload = raw.get('payload') if isinstance(raw.get('payload'), dict) else None
        if sp1:
            source_text = sp1
            source_type = 'sp1'
        elif payload is not None:
            source_text = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
            source_type = 'native'
        else:
            raise ValueError(f'{path.name}: 必须包含 sp1 分享码或 payload 原生轴')

        # Strictly verify through SilverPinion's local importer (zero remote code).
        preview = preview_axis(source_text)
        axis = preview.axis
        if 'timeline' in axis:
            roles = list(axis['timeline']['team'])
        else:
            roles = [rid for rid in axis.get('roles', {}) if rid in ROLES][:4]
        if len(roles) != 4:
            raise ValueError(f'{path.name}: 排轴必须包含完整的 4 名合法角色')

        sha256 = hashlib.sha256(source_text.encode('utf-8')).hexdigest()
        entry = {
            'id': eid,
            'title': str(raw.get('title') or axis.get('name') or eid).strip(),
            'author': str(raw.get('author') or '社区作者').strip(),
            'roles': roles,
            'tags': [str(t).strip() for t in (raw.get('tags') or []) if str(t).strip()],
            'version': str(raw.get('version') or '1.0.0').strip(),
            'updated_at': str(raw.get('updated_at') or datetime.now(timezone.utc).strftime('%Y-%m-%d')).strip(),
            'sha256': sha256,
            'source_type': source_type,
            'description': str(raw.get('description') or '').strip(),
        }
        if source_type == 'sp1':
            entry['sp1'] = sp1
        elif base_raw_url:
            entry['payload_url'] = base_raw_url.rstrip('/') + '/' + path.name
        else:
            entry['payload'] = payload
        items.append(entry)

    doc = {
        'schema_version': 1,
        'generated_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'count': len(items),
        'items': items,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding='utf-8')
    return doc


def main() -> int:
    parser = argparse.ArgumentParser(description='Validate rotations and generate workshop index.json')
    parser.add_argument('--rotations-dir', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--base-raw-url', default='')
    args = parser.parse_args()
    doc = build_index(args.rotations_dir, args.out, base_raw_url=args.base_raw_url)
    print(f'Generated {args.out} with {doc["count"]} verified rotations.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
