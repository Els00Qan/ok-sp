"""Legacy baseline trace generator and trace comparator."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = Path(__file__).resolve().parent / 'vine_ab_baseline'

_SUBPROCESS_SCRIPT = r"""
import json, os, sys
from pathlib import Path

snap = str(Path(sys.argv[1]).resolve())
out_path = Path(sys.argv[2])
src = str((Path(snap).parents[1] / 'src').resolve())
sys.path[:] = [snap] + [p for p in sys.path if str(Path(p or '.').resolve()) not in {snap, src}]

import vine_benchmark as vb

assert Path(vb.vine_rules.__file__).resolve().parent == Path(snap)

routes = [(room, 1) for room in range(1, 6)]
for room in range(6, 9):
    for role in range(1, 7):
        routes.append((room, role))
tasks = sorted((room, role, seed) for room, role in routes for seed in (1, 2, 3))

current_trace = []
current_round = 0

orig_simulate_round = vb.simulate_round
orig_plan = vb.vine_rules.plan
orig_shop_round = vb.shop_round

def wrapped_plan(cards, rules, needed, plays, discards, stamps=(), **kwargs):
    key, move = orig_plan(cards, rules, needed, plays, discards, stamps, **kwargs)
    scored = vb.score_selected(cards, rules, move)
    current_trace.append({
        'kind': 'play',
        'round': current_round,
        'hand': list(cards),
        'needed': needed,
        'plays': plays,
        'discards': discards,
        'name': move.name,
        'picks': list(move.picks),
        'scored': scored,
    })
    return key, move

def wrapped_simulate_round(role, strategy, deck, target, **kwargs):
    global current_round
    current_round = kwargs.get('round_index', 0) + 1
    return orig_simulate_round(role, strategy, deck, target, **kwargs)

def wrapped_shop_round(state, result, strategy, offers, total_rounds, room=None):
    orig_shop_round(state, result, strategy, offers, total_rounds, room)
    current_trace.append({
        'kind': 'shop',
        'round': result['round_index'] + 1,
        'offers': list(result['offers']),
        'bought': list(result['bought']),
        'clues': result['clues'],
    })

vb.simulate_round = wrapped_simulate_round
vb.vine_rules.plan = wrapped_plan
vb.shop_round = wrapped_shop_round

out_path.parent.mkdir(parents=True, exist_ok=True)
with out_path.open('w', encoding='utf-8', newline='\n') as fh:
    for room, role, seed in tasks:
        current_trace = []
        scenario = vb.run_scenario(
            role, seed, vb.ROOM_TARGETS[room], ('precision',), shop=True, room=room
        )
        rounds = scenario['round_results']['precision']
        last = rounds[-1]
        owned = last.get('owned', []) if len(rounds) > 1 and rounds[-2].get('owned') is not None else []
        # Reconstruct owned & clues reliably from the last shop or initial clues:
        # In run_scenario, shop_round sets result['owned'] and result['clues'] on won rounds except last.
        final_owned = []
        final_clues = 15 if role == 1 else 5
        for r in rounds:
            if 'owned' in r:
                final_owned = list(r['owned'])
            if 'clues' in r:
                final_clues = r['clues']
        # Note: on round 1 loss or final round win without shop, clues may need role 4 calc?
        # Wait: if last round won without shop, clues were not updated in shop_round;
        # we compare trace + won + rounds_passed + per-shop clues/owned.
        rec = {
            'room': room,
            'role': role,
            'seed': seed,
            'won': scenario['outcomes']['precision'],
            'rounds_passed': sum(1 for r in rounds if r['won']),
            'rounds_total': len(vb.ROOM_TARGETS[room]),
            'trace': current_trace,
        }
        fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
print(f'Wrote {len(tasks)} legacy traces to {out_path}')
"""


def cmd_legacy(args):
    env = os.environ.copy()
    env['PYTHONHASHSEED'] = '0'
    env.pop('PYTHONPATH', None)
    subprocess.run(
        [sys.executable, '-c', _SUBPROCESS_SCRIPT, str(SNAPSHOT_DIR), str(args.out)],
        check=True,
        env=env,
    )
    return 0


def _load_records(path: Path) -> dict[tuple[int, int, int], dict]:
    records = {}
    with path.open('r', encoding='utf-8') as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            key = (rec['room'], rec['role'], rec['seed'])
            records[key] = rec
    return records


def cmd_compare(args):
    r1 = _load_records(Path(args.file1))
    r2 = _load_records(Path(args.file2))
    if set(r1) != set(r2):
        missing1 = sorted(set(r2) - set(r1))
        missing2 = sorted(set(r1) - set(r2))
        print(f'键集合不一致: only_in_2={missing1[:5]}, only_in_1={missing2[:5]}', file=sys.stderr)
        return 1

    mismatches = 0
    for key in sorted(r1):
        a, b = r1[key], r2[key]
        diffs = []
        for field in ('won', 'rounds_passed', 'rounds_total'):
            if a.get(field) != b.get(field):
                diffs.append(f'{field}: {a.get(field)} != {b.get(field)}')
        if 'owned' in a and 'owned' in b and a['owned'] != b['owned']:
            diffs.append(f'owned: {a["owned"]} != {b["owned"]}')
        if 'clues_left' in a and 'clues_left' in b and a['clues_left'] != b['clues_left']:
            diffs.append(f'clues_left: {a["clues_left"]} != {b["clues_left"]}')
        ta, tb = a.get('trace', []), b.get('trace', [])
        if ta != tb:
            step_idx = next((i for i in range(min(len(ta), len(tb))) if ta[i] != tb[i]), min(len(ta), len(tb)))
            diffs.append(
                f'trace[{step_idx}] (len {len(ta)} vs {len(tb)}): '
                f'{ta[step_idx] if step_idx < len(ta) else "<end>"} != '
                f'{tb[step_idx] if step_idx < len(tb) else "<end>"}'
            )
        if diffs:
            mismatches += 1
            print(f'MISMATCH {key}: ' + '; '.join(diffs), file=sys.stderr)
    print(f'对比 {len(r1)} 局：差异 {mismatches} 局')
    return 1 if mismatches else 0


def build_parser():
    parser = argparse.ArgumentParser(description='旧版基准轨迹生成与全量逐手对比')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_leg = sub.add_parser('legacy', help='从快照 vine_benchmark 生成冒烟轨迹')
    p_leg.add_argument('--out', required=True)
    p_leg.set_defaults(func=cmd_legacy)

    p_cmp = sub.add_parser('compare', help='逐局逐手比较两份轨迹 JSONL')
    p_cmp.add_argument('file1')
    p_cmp.add_argument('file2')
    p_cmp.set_defaults(func=cmd_compare)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
