"""Isolated multi-process A/B runner for 红藤秘弈."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

os.environ['PYTHONHASHSEED'] = '0'

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools import vine_ab_arms, vine_ab_env

SMOKE_SEEDS = (1, 2, 3)
DEV_SEEDS = tuple(range(101, 201))


def all_routes() -> list[tuple[int, int]]:
    routes = [(room, 1) for room in range(1, 6)]
    for room in range(6, 9):
        for role in range(1, 7):
            routes.append((room, role))
    return routes


def parse_int_list(text: str, name: str) -> list[int]:
    values = []
    for raw in text.split(','):
        token = raw.strip()
        if not token:
            continue
        if '-' in token:
            parts = token.split('-')
            if len(parts) != 2 or not all(p.strip().lstrip('-').isdigit() for p in parts):
                raise ValueError(f'无法解析{name}: {token!r}')
            start, end = int(parts[0]), int(parts[1])
            if end < start:
                raise ValueError(f'{name}范围倒序: {token!r}')
            for v in range(start, end + 1):
                if v not in values:
                    values.append(v)
        else:
            v = int(token)
            if v not in values:
                values.append(v)
    if not values:
        raise ValueError(f'{name}不能为空')
    return values


def formal_seeds(room: int, role: int) -> range:
    base = 1_000_000 + room * 10_000 + role * 1_000
    n = 250 if room <= 7 else 1000
    return range(base, base + n)


def build_tasks(stage: str, *, rooms=None, roles=None, seeds=None) -> list[tuple[int, int, int]]:
    tasks = []
    if stage == 'smoke':
        for room, role in all_routes():
            for seed in SMOKE_SEEDS:
                tasks.append((room, role, seed))
    elif stage == 'dev':
        for room, role in all_routes():
            for seed in DEV_SEEDS:
                tasks.append((room, role, seed))
    elif stage == 'formal':
        for room, role in all_routes():
            for seed in formal_seeds(room, role):
                tasks.append((room, role, seed))
    elif stage == 'custom':
        if not rooms or not seeds:
            raise ValueError('custom 模式需要 --rooms 和 --seeds')
        room_list = parse_int_list(rooms, '房间')
        seed_list = parse_int_list(seeds, '种子')
        role_list = parse_int_list(roles, '角色') if roles else None
        for room in room_list:
            if not 1 <= room <= 8:
                raise ValueError(f'房间必须在 1~8 之间，收到 {room}')
            legal_roles = [1] if room <= 5 else [1, 2, 3, 4, 5, 6]
            use_roles = legal_roles if role_list is None else [r for r in role_list if r in legal_roles]
            for role in use_roles:
                for seed in seed_list:
                    tasks.append((room, role, seed))
    else:
        raise ValueError(f'未知阶段: {stage!r}')
    tasks.sort()
    return tasks


def apply_shard(tasks: list, shard: str | None) -> list:
    if not shard:
        return tasks
    parts = shard.split('/')
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise ValueError(f'分片格式应为 i/n，收到 {shard!r}')
    idx, total = int(parts[0]), int(parts[1])
    if total <= 0 or not 0 <= idx < total:
        raise ValueError(f'非法分片 {shard!r} (需满足 0 <= i < n)')
    return tasks[idx::total]


def _git_info() -> tuple[str, bool]:
    try:
        head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT_DIR, text=True).strip()
        status = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT_DIR, text=True).strip()
        return head, bool(status)
    except Exception:
        return 'unknown', False


def load_completed_keys(jsonl_path: Path, arm_digest: str, env_digest: str) -> set[tuple[int, int, int]]:
    done = set()
    if not jsonl_path.exists():
        return done
    raw_lines = jsonl_path.read_bytes().splitlines(keepends=True)
    valid_end = 0
    for idx, raw in enumerate(raw_lines):
        is_last = (idx == len(raw_lines) - 1)
        try:
            text = raw.decode('utf-8').strip()
            if not text:
                valid_end += len(raw)
                continue
            rec = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if is_last:
                # Truncate partial trailing line from an interrupted write.
                with jsonl_path.open('r+b') as f:
                    f.truncate(valid_end)
                break
            raise ValueError(f'{jsonl_path} 第 {idx + 1} 行 JSON 损坏: {exc}') from exc
        valid_end += len(raw)
        if rec.get('arm_digest') == arm_digest and rec.get('env_digest') == env_digest:
            done.add((rec['room'], rec['role'], rec['seed']))
    return done


def write_manifest(out_dir: Path, exp: str, stage: str, arms: list[str], workers: int, shard: str | None):
    head, dirty = _git_info()
    manifest = {
        'exp': exp,
        'stage': stage,
        'shard': shard,
        'arms': {
            arm: {
                'digest': vine_ab_arms.compute_arm_digest(arm),
                'kind': vine_ab_arms.ARMS[arm]['kind'],
                'description': vine_ab_arms.ARMS[arm]['description'],
                'config': vine_ab_arms.ARMS[arm]['config'],
            }
            for arm in arms
        },
        'env_digest': vine_ab_env.ENV_DIGEST,
        'python': sys.version,
        'platform': platform.platform(),
        'git_head': head,
        'git_dirty': dirty,
        'workers': workers,
        'start_time': datetime.now(timezone.utc).isoformat(),
    }
    (out_dir / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )


def run_arm(exp: str, arm: str, tasks: list[tuple[int, int, int]], out_dir: Path,
            workers: int, limit: int | None, trace: bool):
    arm_digest = vine_ab_arms.compute_arm_digest(arm)
    env_digest = vine_ab_env.ENV_DIGEST
    jsonl_path = out_dir / f'{arm}.jsonl'
    done_keys = load_completed_keys(jsonl_path, arm_digest, env_digest)
    pending = [(exp, r, h, s, trace) for (r, h, s) in tasks if (r, h, s) not in done_keys]
    if limit is not None:
        pending = pending[:limit]

    total_tasks = len(tasks)
    already = total_tasks - len([(r, h, s) for (r, h, s) in tasks if (r, h, s) not in done_keys])
    print(f'[{arm}] 总任务 {total_tasks}，已完成 {already}，本次待跑 {len(pending)} (workers={workers})')
    if not pending:
        return

    started = time.perf_counter()
    last_log = started
    completed = 0
    wins = 0
    errors = 0

    with jsonl_path.open('a', encoding='utf-8', newline='\n') as fh:
        with ProcessPoolExecutor(
            max_workers=workers,
            initializer=vine_ab_arms.init_worker,
            initargs=(arm,),
        ) as pool:
            for rec in pool.map(vine_ab_arms.run_task_in_worker, pending, chunksize=1):
                fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
                fh.flush()
                completed += 1
                if rec['won']:
                    wins += 1
                if rec['error'] is not None:
                    errors += 1
                now = time.perf_counter()
                if now - last_log >= 5.0 or completed == len(pending):
                    elapsed = now - started
                    rate = completed / max(elapsed, 1e-6)
                    eta = (len(pending) - completed) / max(rate, 1e-6)
                    print(
                        f'[{arm}] {completed}/{len(pending)} '
                        f'({100.0 * completed / len(pending):.1f}%) · '
                        f'胜 {wins}/{completed} · 错 {errors} · '
                        f'{rate:.2f} games/s · ETA {eta:.0f}s',
                        flush=True,
                    )
                    last_log = now


def run_single_traced(arm: str, room: int, role: int, seed: int) -> dict:
    with ProcessPoolExecutor(
        max_workers=1,
        initializer=vine_ab_arms.init_worker,
        initargs=(arm,),
    ) as pool:
        return list(pool.map(vine_ab_arms.run_task_in_worker, [('single', room, role, seed, True)]))[0]


def format_step(step: dict) -> str:
    if step['kind'] == 'play':
        hand_str = ' '.join(step['hand'])
        chosen = ' '.join(step['hand'][i] for i in step['picks'])
        return (
            f"R{step['round']} [出={step['plays']} 弃={step['discards']} 差={step['needed']}] "
            f"手牌=({hand_str}) -> {step['name']} {step['picks']} ({chosen}) "
            f"得分={step['scored']}"
        )
    return (
        f"R{step['round']} 商店 货架={step['offers']} -> 购买={step['bought']} "
        f"余线索={step['clues']}"
    )


def cmd_replay(args):
    rec = run_single_traced(args.arm, args.room, args.role, args.seed)
    print(
        f"Arm={args.arm} room={args.room} role={args.role} seed={args.seed} "
        f"won={rec['won']} rounds={rec['rounds_passed']}/{rec['rounds_total']} "
        f"owned={rec['owned']} clues={rec['clues_left']} error={rec['error']}"
    )
    for idx, step in enumerate(rec.get('trace', []), 1):
        print(f'  {idx:03d}. {format_step(step)}')
    return 0


def cmd_diff(args):
    rec_a = run_single_traced(args.a, args.room, args.role, args.seed)
    rec_b = run_single_traced(args.b, args.room, args.role, args.seed)
    print(
        f"Diff {args.a} vs {args.b} · room={args.room} role={args.role} seed={args.seed}\n"
        f"  {args.a}: won={rec_a['won']} rounds={rec_a['rounds_passed']}/{rec_a['rounds_total']} "
        f"clues={rec_a['clues_left']} owned={rec_a['owned']}\n"
        f"  {args.b}: won={rec_b['won']} rounds={rec_b['rounds_passed']}/{rec_b['rounds_total']} "
        f"clues={rec_b['clues_left']} owned={rec_b['owned']}"
    )
    ta = rec_a.get('trace', [])
    tb = rec_b.get('trace', [])
    div_idx = None
    for idx in range(min(len(ta), len(tb))):
        if ta[idx] != tb[idx]:
            div_idx = idx
            break
    if div_idx is None and len(ta) != len(tb):
        div_idx = min(len(ta), len(tb))
    if div_idx is None:
        print('  完全一致，无分歧步骤。')
        return 0
    print(f'  首次分歧在第 {div_idx + 1} 步:')
    if div_idx < len(ta):
        print(f'    {args.a}: {format_step(ta[div_idx])}')
    else:
        print(f'    {args.a}: <已结束>')
    if div_idx < len(tb):
        print(f'    {args.b}: {format_step(tb[div_idx])}')
    else:
        print(f'    {args.b}: <已结束>')
    # Also show round-by-round scores for context.
    for r_idx in range(max(len(rec_a['rounds']), len(rec_b['rounds']))):
        ra = rec_a['rounds'][r_idx] if r_idx < len(rec_a['rounds']) else None
        rb = rec_b['rounds'][r_idx] if r_idx < len(rec_b['rounds']) else None
        if ra != rb:
            sa = f"{ra['score']}/{ra['target']} won={ra['won']} bought={ra['bought']}" if ra else '-'
            sb = f"{rb['score']}/{rb['target']} won={rb['won']} bought={rb['bought']}" if rb else '-'
            print(f'    R{r_idx + 1} 结算: {args.a}=[{sa}] | {args.b}=[{sb}]')
    return 0


def cmd_run(args):
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    arms = [a.strip() for a in args.arms.split(',') if a.strip()]
    for arm in arms:
        if arm not in vine_ab_arms.ARMS:
            raise ValueError(f'未知 arm: {arm!r}，可选 {sorted(vine_ab_arms.ARMS)}')
    tasks = build_tasks(args.stage, rooms=args.rooms, roles=args.roles, seeds=args.seeds)
    tasks = apply_shard(tasks, args.shard)
    exp = args.exp or out_dir.name
    write_manifest(out_dir, exp, args.stage, arms, args.workers, args.shard)
    for arm in arms:
        run_arm(exp, arm, tasks, out_dir, args.workers, args.limit, args.trace)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description='红藤秘弈 A/B 对照运行器')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_run = sub.add_parser('run', help='运行配对模拟')
    p_run.add_argument('--stage', required=True, choices=('smoke', 'dev', 'formal', 'custom'))
    p_run.add_argument('--rooms', help='custom 模式的房间，如 6 或 1-8')
    p_run.add_argument('--roles', help='custom 模式的角色，如 1-6')
    p_run.add_argument('--seeds', help='custom 模式的种子，如 1-3')
    p_run.add_argument('--arms', required=True, help='逗号分隔的策略组，如 A,B')
    p_run.add_argument('--workers', type=int, default=14)
    p_run.add_argument('--out', required=True, help='输出目录')
    p_run.add_argument('--exp', help='实验名称（默认目录名）')
    p_run.add_argument('--shard', help='分片 i/n，如 0/4')
    p_run.add_argument('--limit', type=int, help='最多执行前 K 个未完成任务')
    p_run.add_argument('--trace', action='store_true', help='记录每步轨迹')
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser('replay', help='单局带轨迹重放')
    p_rep.add_argument('--arm', required=True)
    p_rep.add_argument('--room', type=int, required=True)
    p_rep.add_argument('--role', type=int, required=True)
    p_rep.add_argument('--seed', type=int, required=True)
    p_rep.set_defaults(func=cmd_replay)

    p_diff = sub.add_parser('diff', help='对比两策略在单局的首次分歧')
    p_diff.add_argument('--a', required=True)
    p_diff.add_argument('--b', required=True)
    p_diff.add_argument('--room', type=int, required=True)
    p_diff.add_argument('--role', type=int, required=True)
    p_diff.add_argument('--seed', type=int, required=True)
    p_diff.set_defaults(func=cmd_diff)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    raise SystemExit(main())
