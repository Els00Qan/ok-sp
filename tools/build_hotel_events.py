"""Build the local Hilbert Hotel recognition data from a pinned WikiOutput/hotel.json.

Usage: python tools/build_hotel_events.py path/to/hotel.json [out.json]
The snapshot stays outside the distribution. No network access or story text at runtime.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re

REVISION = '49d14ff40a69fe4d934da7a639aea72d32422c08'
SOURCE_SHA = '4029f96676178c8dccdd4f910044bee155469c06d8345860d940d2d7997068f4'
ROOT = Path(__file__).resolve().parents[1]


def fingerprint(text):
    # OCR often drops a literary em dash between Chinese words. Keep
    # minus signs, monetary amounts and dashes beside numbers intact.
    text = re.sub(r'(?<=[一-龥])——(?=[一-龥])', '', text)
    # OCR sometimes changes spacing and final sentence punctuation. Keep
    # signs, percentages, numbers, and all substantive characters intact.
    line = re.sub(r'[\s“”‘’"「」『』，,。.!！?？、：:…；;]', '', text)
    return sha256(line.encode('utf8')).hexdigest()[:32]


def build(source):
    if sha256(source).hexdigest() != SOURCE_SHA:
        raise ValueError('Unreviewed snapshot. Check the revision, branch paths and rules first.')
    table = json.loads(source)['adventure_events']
    items = []
    for event in table['items']:
        nodes = {n['content_id']: n for n in event['nodes']}
        intro = nodes[event['head_content_id']]
        menu = nodes[intro['next_content_id']]
        before = intro['lines'][-1]
        if before['is_player'] or menu['kind'] != 'option':
            raise ValueError(f"Unexpected menu or player name for {event['id']}")
        name = (event['names']['zh'] if event['title_kind']=='short_title' else
                '/'.join(s['names']['zh'] for s in event['primary_speakers']))
        row = dict(id=event['id'], name=name, themes=event['theme_ids'],
                   speaker=before['speaker']['zh'], question=fingerprint(before['text']['zh']),
                   options=[])
        # A battle can be an extra, one-button menu after a nominally
        # free choice. Follow the content links, including failure paths.
        def follow(content_id, seen=frozenset()):
            if not content_id:
                return []
            if content_id in seen:
                raise ValueError('cyclic event')
            node = nodes[content_id]
            seen = seen | {content_id}
            if node['kind'] == 'dialog':
                return follow(node.get('next_content_id'), seen)
            branches = []
            for option in node['options']:
                if not option['battle_npc_id']:
                    raise ValueError('unreviewed follow-up option')
                branches.append([option['id'], option['battle_npc_id']])
                for direction in ('success', 'fail'):
                    branches += follow(option[direction+'_next_content_id'], seen)
            return branches

        for option in menu['options']:
            battles = follow(option['success_next_content_id']) + follow(option['fail_next_content_id'])
            if option['battle_npc_id'] or bool(option['cost_ids']) != option['has_cost']:
                raise ValueError('unreviewed initial option')
            row['options'].append(dict(id=option['id'], text=option['title']['zh'],
                                       costs=option['cost_ids'], effects=option['effect_ids'],
                                       can_fail=option['has_fail_branch'], battles=battles))
        # Exact non-interactive lines that resemble prices or controls. The
        # intro marker in 103 proves the context of the following ellipsis.
        # 124 is identified for a manual handoff only, never advanced.
        intro_ids = {1010102, 1030103, 1160101, 1180101, 1230103, 2050002,
                     1240101, 1240102, 1240104}
        after_ids = {1050106: 1051, 1060106: 1061, 2070005: 20701,
                     2120009: 21202, 2150006: 21501}
        marks = []
        for node in event['nodes']:
            for line in node.get('lines', []):
                key = line['id']
                if key not in intro_ids and key not in after_ids:
                    continue
                after = after_ids.get(key)
                if after is None:
                    if node is not intro or line is before:
                        raise ValueError('Expected a non-menu introduction')
                elif not any(o['id'] == after and o['success_next_content_id'] == node['content_id']
                             for o in menu['options']):
                    raise ValueError('Expected the result of a specific option')
                if line['is_player']:
                    raise ValueError('Expected a fixed speaker')
                marks.append([key, line['speaker']['zh'], fingerprint(line['text']['zh']), after])
        if marks:
            row['dialogue'] = marks
        items.append(row)
    return dict(revision=REVISION, tutorial=table['tutorial_variant_map'],
                effects_resolved=table['awards_available'], events=items)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('output', type=Path, nargs='?', default=ROOT/'assets'/'hotel_events.json')
    args = parser.parse_args()
    data = build(args.snapshot.read_bytes())
    with args.output.open('w', encoding='utf-8', newline='\n') as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write('\n')
