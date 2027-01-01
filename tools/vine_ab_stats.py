"""Paired A/B statistics, stratified bootstrap CI, and Markdown/JSON report builder."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import random
import sys


def load_arm_records(jsonl_path: Path) -> tuple[dict[tuple[int, int, int], dict], str, str]:
    records = {}
    arm_digests = set()
    env_digests = set()
    with jsonl_path.open('r', encoding='utf-8') as fh:
        for line_no, line in enumerate(fh, 1):
            text = line.strip()
            if not text:
                continue
            rec = json.loads(text)
            arm_digests.add(rec.get('arm_digest', ''))
            env_digests.add(rec.get('env_digest', ''))
            key = (int(rec['room']), int(rec['role']), int(rec['seed']))
            records[key] = rec
    if not records:
        raise ValueError(f'{jsonl_path} 无记录')
    if len(arm_digests) != 1:
        raise ValueError(f'{jsonl_path} 存在多个不一致的 arm_digest: {sorted(arm_digests)}')
    if len(env_digests) != 1:
        raise ValueError(f'{jsonl_path} 存在多个不一致的 env_digest: {sorted(env_digests)}')
    return records, next(iter(arm_digests)), next(iter(env_digests))


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * p
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def latency_summary(values: list[float]) -> dict:
    if not values:
        return {'count': 0, 'p50_ms': 0.0, 'p95_ms': 0.0, 'mean_ms': 0.0, 'max_ms': 0.0}
    s = sorted(values)
    return {
        'count': len(s),
        'p50_ms': round(percentile(s, 0.50), 3),
        'p95_ms': round(percentile(s, 0.95), 3),
        'mean_ms': round(sum(s) / len(s), 3),
        'max_ms': round(s[-1], 3),
    }


def stratified_bootstrap_ci(
    route_diffs: list[list[int]],
    *,
    reps: int = 10_000,
    seed: int = 20270102,
) -> tuple[float, float]:
    """Stratified whole-pair bootstrap over ordered routes; returns (ci_low_pp, ci_high_pp)."""
    if not route_diffs:
        return 0.0, 0.0
    rng = random.Random(seed)
    num_routes = len(route_diffs)
    diffs = []
    for _ in range(reps):
        total = 0.0
        for d_list in route_diffs:
            n = len(d_list)
            sample = rng.choices(d_list, k=n)
            total += sum(sample) / n
        diffs.append(100.0 * (total / num_routes))
    diffs.sort()
    lo_idx = min(len(diffs) - 1, max(0, int(reps * 0.025) - 1))  # 249 for 10,000
    hi_idx = min(len(diffs) - 1, max(0, int(reps * 0.975) - 1))  # 9749 for 10,000
    return round(diffs[lo_idx], 4), round(diffs[hi_idx], 4)


def compute_stats(
    recs_a: dict[tuple[int, int, int], dict],
    recs_b: dict[tuple[int, int, int], dict],
    *,
    arm_a: str,
    arm_b: str,
    a_digest: str,
    b_digest: str,
    env_digest: str,
    protocol: dict | None = None,
) -> dict:
    keys_a = set(recs_a)
    keys_b = set(recs_b)
    common_keys = sorted(keys_a & keys_b)
    only_in_a_keys = sorted(keys_a - keys_b)
    only_in_b_keys = sorted(keys_b - keys_a)

    protocol_errors = []
    if protocol is not None:
        if protocol.get('a_digest') and protocol['a_digest'] != a_digest:
            protocol_errors.append(f"a_digest mismatch: {a_digest} != {protocol['a_digest']}")
        if protocol.get('b_digest') and protocol['b_digest'] != b_digest:
            protocol_errors.append(f"b_digest mismatch: {b_digest} != {protocol['b_digest']}")
        if protocol.get('env_digest') and protocol['env_digest'] != env_digest:
            protocol_errors.append(f"env_digest mismatch: {env_digest} != {protocol['env_digest']}")
        if protocol.get('total_pairs') is not None and len(common_keys) != protocol['total_pairs']:
            protocol_errors.append(f"pair count mismatch: {len(common_keys)} != {protocol['total_pairs']}")

    by_route_pairs = defaultdict(list)
    for key in common_keys:
        by_route_pairs[(key[0], key[1])].append((key, recs_a[key], recs_b[key]))

    routes_table = []
    all_route_diffs = []
    r8_route_diffs = []
    r8_rates_a = []
    r8_rates_b = []
    eq_rates_a = []
    eq_rates_b = []

    pooled_a_wins = 0
    pooled_b_wins = 0
    pooled_both_win = 0
    pooled_a_only = 0
    pooled_b_only = 0
    pooled_both_fail = 0

    b_only_cases = []
    a_only_cases = []

    a_errors = []
    b_errors = []
    a_fail_by_role = defaultdict(Counter)
    b_fail_by_role = defaultdict(Counter)
    a_fail_by_room = defaultdict(Counter)
    b_fail_by_room = defaultdict(Counter)

    a_rounds_passed = []
    b_rounds_passed = []
    a_actions = []
    b_actions = []
    a_clues_left = []
    b_clues_left = []

    a_t_play = []
    b_t_play = []
    a_t_shop = []
    b_t_shop = []
    slowest_global = []

    for room, role in sorted(by_route_pairs):
        pairs = by_route_pairs[(room, role)]
        n = len(pairs)
        a_w = b_w = bw = ao = bo = bf = 0
        d_list = []
        for (rm, rl, seed), ra, rb in pairs:
            if ra.get('error') is not None:
                a_errors.append({'room': rm, 'role': rl, 'seed': seed, 'error': ra['error']})
            if rb.get('error') is not None:
                b_errors.append({'room': rm, 'role': rl, 'seed': seed, 'error': rb['error']})

            wa = bool(ra['won'])
            wb = bool(rb['won'])
            a_w += int(wa)
            b_w += int(wb)
            if wa and wb:
                bw += 1
                d_list.append(0)
            elif wb and not wa:
                bo += 1
                d_list.append(1)
                b_only_cases.append({
                    'room': rm, 'role': rl, 'seed': seed,
                    'a_fail_round': ra.get('fail_round'),
                    'b_fail_round': rb.get('fail_round'),
                    'diff_cmd': f'python tools/vine_ab_run.py diff --a {arm_a} --b {arm_b} --room {rm} --role {rl} --seed {seed}',
                })
            elif wa and not wb:
                ao += 1
                d_list.append(-1)
                a_only_cases.append({
                    'room': rm, 'role': rl, 'seed': seed,
                    'a_fail_round': ra.get('fail_round'),
                    'b_fail_round': rb.get('fail_round'),
                    'diff_cmd': f'python tools/vine_ab_run.py diff --a {arm_a} --b {arm_b} --room {rm} --role {rl} --seed {seed}',
                })
            else:
                bf += 1
                d_list.append(0)

            if ra.get('fail_round') is not None:
                a_fail_by_role[str(rl)][str(ra['fail_round'])] += 1
                a_fail_by_room[str(rm)][str(ra['fail_round'])] += 1
            if rb.get('fail_round') is not None:
                b_fail_by_role[str(rl)][str(rb['fail_round'])] += 1
                b_fail_by_room[str(rm)][str(rb['fail_round'])] += 1

            a_rounds_passed.append(ra['rounds_passed'])
            b_rounds_passed.append(rb['rounds_passed'])
            a_actions.append(ra['actions'])
            b_actions.append(rb['actions'])
            a_clues_left.append(ra['clues_left'])
            b_clues_left.append(rb['clues_left'])

            a_t_play.extend(ra.get('t_play', ()))
            b_t_play.extend(rb.get('t_play', ()))
            a_t_shop.extend(ra.get('t_shop', ()))
            b_t_shop.extend(rb.get('t_shop', ()))

            for arm_label, rec in ((arm_a, ra), (arm_b, rb)):
                for item in rec.get('slowest', ()):
                    slowest_global.append({
                        'arm': arm_label,
                        'kind': item['kind'],
                        'room': rm,
                        'role': rl,
                        'seed': seed,
                        'round': item['round'],
                        'ms': item['ms'],
                    })

        a_rate = a_w / n
        b_rate = b_w / n
        diff_pp = 100.0 * (bo - ao) / n
        routes_table.append({
            'room': room,
            'role': role,
            'n': n,
            'a_wins': a_w,
            'b_wins': b_w,
            'a_rate': round(a_rate, 6),
            'b_rate': round(b_rate, 6),
            'diff_pp': round(diff_pp, 4),
            'both_win': bw,
            'a_only': ao,
            'b_only': bo,
            'both_fail': bf,
        })
        all_route_diffs.append(d_list)
        eq_rates_a.append(a_rate)
        eq_rates_b.append(b_rate)
        if room == 8:
            r8_route_diffs.append(d_list)
            r8_rates_a.append(a_rate)
            r8_rates_b.append(b_rate)

        pooled_a_wins += a_w
        pooled_b_wins += b_w
        pooled_both_win += bw
        pooled_a_only += ao
        pooled_b_only += bo
        pooled_both_fail += bf

    slowest_global.sort(key=lambda item: -item['ms'])
    slowest_global = slowest_global[:10]

    num_routes = len(routes_table)
    eq_a = sum(eq_rates_a) / num_routes if num_routes else 0.0
    eq_b = sum(eq_rates_b) / num_routes if num_routes else 0.0
    eq_diff_pp = 100.0 * (eq_b - eq_a)
    eq_ci_lo, eq_ci_hi = stratified_bootstrap_ci(all_route_diffs)

    r8_n = len(r8_rates_a)
    r8_a = sum(r8_rates_a) / r8_n if r8_n else 0.0
    r8_b = sum(r8_rates_b) / r8_n if r8_n else 0.0
    r8_diff_pp = 100.0 * (r8_b - r8_a)
    r8_ci_lo, r8_ci_hi = stratified_bootstrap_ci(r8_route_diffs)

    n_pairs = len(common_keys)
    pooled_a_rate = pooled_a_wins / n_pairs if n_pairs else 0.0
    pooled_b_rate = pooled_b_wins / n_pairs if n_pairs else 0.0

    lat_a_play = latency_summary(a_t_play)
    lat_b_play = latency_summary(b_t_play)
    lat_a_shop = latency_summary(a_t_shop)
    lat_b_shop = latency_summary(b_t_shop)

    play_limit = max(1.5 * lat_a_play['p95_ms'], lat_a_play['p95_ms'] + 100.0)
    shop_limit = max(1.5 * lat_a_shop['p95_ms'], lat_a_shop['p95_ms'] + 100.0)
    play_latency_ok = lat_b_play['p95_ms'] <= play_limit
    shop_latency_ok = lat_b_shop['p95_ms'] <= shop_limit

    drops_5pp = [r for r in routes_table if r['diff_pp'] <= -5.0]
    missing_count = len(only_in_a_keys) + len(only_in_b_keys)

    criteria = {
        'complete_pairs': (missing_count == 0 and not protocol_errors),
        'missing_pairs': missing_count,
        'protocol_errors': protocol_errors,
        'zero_errors': (len(a_errors) == 0 and len(b_errors) == 0),
        'a_error_count': len(a_errors),
        'b_error_count': len(b_errors),
        'eq23_ci_gt_0': eq_ci_lo > 0.0,
        'room8_non_negative': r8_diff_pp >= 0.0,
        'play_latency_ok': play_latency_ok,
        'play_p95_limit_ms': round(play_limit, 3),
        'shop_latency_ok': shop_latency_ok,
        'shop_p95_limit_ms': round(shop_limit, 3),
        'routes_drop_5pp': drops_5pp,
    }
    criteria['overall_pass'] = all((
        criteria['complete_pairs'],
        criteria['zero_errors'],
        criteria['eq23_ci_gt_0'],
        criteria['room8_non_negative'],
        criteria['play_latency_ok'],
        criteria['shop_latency_ok'],
    ))

    return {
        'arm_a': arm_a,
        'arm_b': arm_b,
        'a_digest': a_digest,
        'b_digest': b_digest,
        'env_digest': env_digest,
        'pairs': n_pairs,
        'routes_count': num_routes,
        'only_in_a_keys': [list(k) for k in only_in_a_keys],
        'only_in_b_keys': [list(k) for k in only_in_b_keys],
        'equal_weight': {
            'a_rate': round(eq_a, 6),
            'b_rate': round(eq_b, 6),
            'diff_pp': round(eq_diff_pp, 4),
            'ci_95_pp': [eq_ci_lo, eq_ci_hi],
        },
        'room8_equal_weight': {
            'routes': r8_n,
            'a_rate': round(r8_a, 6),
            'b_rate': round(r8_b, 6),
            'diff_pp': round(r8_diff_pp, 4),
            'ci_95_pp': [r8_ci_lo, r8_ci_hi],
        },
        'pooled': {
            'pairs': n_pairs,
            'a_wins': pooled_a_wins,
            'b_wins': pooled_b_wins,
            'a_rate': round(pooled_a_rate, 6),
            'b_rate': round(pooled_b_rate, 6),
            'diff_pp': round(100.0 * (pooled_b_rate - pooled_a_rate), 4),
            'both_win': pooled_both_win,
            'a_only': pooled_a_only,
            'b_only': pooled_b_only,
            'both_fail': pooled_both_fail,
        },
        'routes': routes_table,
        'secondary': {
            'mean_rounds_passed': {
                arm_a: round(sum(a_rounds_passed) / n_pairs, 4) if n_pairs else 0.0,
                arm_b: round(sum(b_rounds_passed) / n_pairs, 4) if n_pairs else 0.0,
            },
            'mean_actions': {
                arm_a: round(sum(a_actions) / n_pairs, 4) if n_pairs else 0.0,
                arm_b: round(sum(b_actions) / n_pairs, 4) if n_pairs else 0.0,
            },
            'mean_clues_left': {
                arm_a: round(sum(a_clues_left) / n_pairs, 4) if n_pairs else 0.0,
                arm_b: round(sum(b_clues_left) / n_pairs, 4) if n_pairs else 0.0,
            },
            'fail_by_role': {
                arm_a: {k: dict(v) for k, v in sorted(a_fail_by_role.items())},
                arm_b: {k: dict(v) for k, v in sorted(b_fail_by_role.items())},
            },
            'fail_by_room': {
                arm_a: {k: dict(v) for k, v in sorted(a_fail_by_room.items())},
                arm_b: {k: dict(v) for k, v in sorted(b_fail_by_room.items())},
            },
        },
        'latency': {
            'play': {arm_a: lat_a_play, arm_b: lat_b_play},
            'shop': {arm_a: lat_a_shop, arm_b: lat_b_shop},
            'slowest_top10': slowest_global,
        },
        'reversals': {
            'b_only': b_only_cases,
            'a_only': a_only_cases,
        },
        'errors': {
            arm_a: a_errors,
            arm_b: b_errors,
        },
        'criteria': criteria,
    }


def render_markdown(summary: dict) -> str:
    a = summary['arm_a']
    b = summary['arm_b']
    eq = summary['equal_weight']
    r8 = summary['room8_equal_weight']
    pool = summary['pooled']
    crit = summary['criteria']
    lat = summary['latency']

    lines = [
        f'# 配对统计摘要：{a} vs {b}',
        '',
        f"- 有效配对数：{summary['pairs']}（路线数：{summary['routes_count']}）",
        f"- {a} digest: `{summary['a_digest']}`",
        f"- {b} digest: `{summary['b_digest']}`",
        f"- env digest: `{summary['env_digest']}`",
        '',
        '## 核心结论',
        '',
        '| 指标 | A 通关率 | B 通关率 | 差值 (pp) | 95% Bootstrap CI (pp) |',
        '|---|---:|---:|---:|---|',
        f"| {summary['routes_count']} 路线等权 | {eq['a_rate']*100:.2f}% | {eq['b_rate']*100:.2f}% | {eq['diff_pp']:+.2f} | [{eq['ci_95_pp'][0]:+.2f}, {eq['ci_95_pp'][1]:+.2f}] |",
        f"| 房间 8 等权 ({r8['routes']} 路线) | {r8['a_rate']*100:.2f}% | {r8['b_rate']*100:.2f}% | {r8['diff_pp']:+.2f} | [{r8['ci_95_pp'][0]:+.2f}, {r8['ci_95_pp'][1]:+.2f}] |",
        f"| 全部配对直接汇总 ({pool['pairs']} 局) | {pool['a_rate']*100:.2f}% ({pool['a_wins']}) | {pool['b_rate']*100:.2f}% ({pool['b_wins']}) | {pool['diff_pp']:+.2f} | 同胜 {pool['both_win']} / {b}独胜 {pool['b_only']} / {a}独胜 {pool['a_only']} / 同败 {pool['both_fail']} |",
        '',
        '## 上线标准核查',
        '',
        f"- 配对完整且协议一致: `{crit['complete_pairs']}` (缺失 {crit['missing_pairs']})",
        f"- 零崩溃/超时/非法动作: `{crit['zero_errors']}` (A={crit['a_error_count']}, B={crit['b_error_count']})",
        f"- 全路线等权 95% CI 下界 > 0: `{crit['eq23_ci_gt_0']}`",
        f"- 房间 8 等权点估计不下降: `{crit['room8_non_negative']}`",
        f"- 出牌耗时 P95 达标 (≤ {crit['play_p95_limit_ms']:.1f} ms): `{crit['play_latency_ok']}` (A={lat['play'][a]['p95_ms']:.2f} ms, B={lat['play'][b]['p95_ms']:.2f} ms)",
        f"- 商店耗时 P95 达标 (≤ {crit['shop_p95_limit_ms']:.1f} ms): `{crit['shop_latency_ok']}` (A={lat['shop'][a]['p95_ms']:.2f} ms, B={lat['shop'][b]['p95_ms']:.2f} ms)",
        f"- 单条路线下降 ≥5pp 数: `{len(crit['routes_drop_5pp'])}`",
        f"- **综合判定**: `{'PASS' if crit['overall_pass'] else 'FAIL'}`",
        '',
        '## 分路线结果',
        '',
        '| 房间 | 角色 | 配对数 | A 胜局 | B 胜局 | 提升 (pp) | 同胜 | 仅旧版胜 | 仅新版胜 | 同败 |',
        '|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|',
    ]
    for r in summary['routes']:
        lines.append(
            f"| {r['room']} | {r['role']} | {r['n']} | "
            f"{r['a_wins']} ({r['a_rate']*100:.1f}%) | {r['b_wins']} ({r['b_rate']*100:.1f}%) | "
            f"{r['diff_pp']:+.2f} | {r['both_win']} | {r['a_only']} | {r['b_only']} | {r['both_fail']} |"
        )

    lines.extend([
        '',
        '## 耗时统计 (ms)',
        '',
        '| 决策类型 | 组别 | 次数 | P50 | P95 | 均值 | 最大值 |',
        '|---|---|---:|---:|---:|---:|---:|',
    ])
    for kind in ('play', 'shop'):
        for arm_name in (a, b):
            s = lat[kind][arm_name]
            lines.append(
                f"| {kind} | {arm_name} | {s['count']} | {s['p50_ms']:.3f} | "
                f"{s['p95_ms']:.3f} | {s['mean_ms']:.3f} | {s['max_ms']:.3f} |"
            )

    sec = summary['secondary']
    lines.extend([
        '',
        '## 辅助指标',
        '',
        f"- 平均通过回合数：{a}={sec['mean_rounds_passed'][a]:.3f}, {b}={sec['mean_rounds_passed'][b]:.3f}",
        f"- 平均总行动数：{a}={sec['mean_actions'][a]:.3f}, {b}={sec['mean_actions'][b]:.3f}",
        f"- 平均剩余线索：{a}={sec['mean_clues_left'][a]:.3f}, {b}={sec['mean_clues_left'][b]:.3f}",
    ])
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description='红藤秘弈 A/B 统计与 Bootstrap 检验')
    parser.add_argument('--out', required=True, help='JSONL 结果目录')
    parser.add_argument('--a', required=True, help='A 组名称')
    parser.add_argument('--b', required=True, help='B 组名称')
    parser.add_argument('--protocol', help='锁定的协议 JSON（用于核对摘要）')
    parser.add_argument('--md', help='输出 Markdown 路径')
    parser.add_argument('--json', help='输出 JSON 路径')
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    recs_a, a_digest, env_a = load_arm_records(out_dir / f'{args.a}.jsonl')
    recs_b, b_digest, env_b = load_arm_records(out_dir / f'{args.b}.jsonl')
    if env_a != env_b:
        raise ValueError(f'env_digest 不一致: {env_a} != {env_b}')
    protocol = json.loads(Path(args.protocol).read_text(encoding='utf-8')) if args.protocol else None

    summary = compute_stats(
        recs_a,
        recs_b,
        arm_a=args.a,
        arm_b=args.b,
        a_digest=a_digest,
        b_digest=b_digest,
        env_digest=env_a,
        protocol=protocol,
    )
    md_text = render_markdown(summary)
    if args.md:
        Path(args.md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md).write_text(md_text, encoding='utf-8', newline='\n')
    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if not args.md and not args.json:
        print(md_text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
