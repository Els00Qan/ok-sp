"""Tests for snapshot integrity, env isolation, runner resume/sharding, and stats."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import SkipTest, TestCase

from tools import vine_ab_arms, vine_ab_env, vine_ab_run, vine_ab_stats


def _strip_timings(rec: dict) -> dict:
    clean = dict(rec)
    for k in ('exp', 'elapsed', 't_play', 't_shop', 'slowest'):
        clean.pop(k, None)
    return clean


class SnapshotAndEnvTests(TestCase):
    def test_snapshot_matches_manifest_and_git_39eb92a(self):
        snap_dir = vine_ab_arms.SNAPSHOT_DIR
        manifest_lines = (snap_dir / 'MANIFEST.sha256').read_text(encoding='utf-8').splitlines()
        self.assertGreaterEqual(len(manifest_lines), 9)
        git_map = {
            'vine_benchmark.py': 'tools/vine_benchmark.py',
        }
        has_git_commit = False
        try:
            subprocess.check_output(['git', 'cat-file', '-e', '39eb92a^{commit}'], cwd=vine_ab_arms.ROOT_DIR)
            has_git_commit = True
        except Exception:
            has_git_commit = False

        for line in manifest_lines:
            expected_sha, name = line.split()
            norm = (snap_dir / name).read_bytes().replace(b'\r\n', b'\n')
            actual_sha = hashlib.sha256(norm).hexdigest()
            self.assertEqual(actual_sha, expected_sha, name)
            if has_git_commit:
                rel = git_map.get(name, f'src/{name}')
                git_raw = subprocess.check_output(['git', 'show', f'39eb92a:{rel}'], cwd=vine_ab_arms.ROOT_DIR)
                self.assertEqual(norm, git_raw.replace(b'\r\n', b'\n'), rel)

    def test_env_constants_match_snapshot_benchmark(self):
        snap = str(vine_ab_arms.SNAPSHOT_DIR)
        code = (
            "import json, sys; sys.path.insert(0, sys.argv[1]);"
            "import vine_benchmark as vb;"
            "print(json.dumps({"
            "'COST': vb.COST, 'SHOP_EFFECTS': vb.SHOP_EFFECTS, 'LAGERS': vb.LAGERS,"
            "'LEVEL_GAIN': {k: list(v) for k, v in vb.LEVEL_GAIN.items()},"
            "'INFORMANTS': list(vb.INFORMANTS)"
            "}))"
        )
        out = subprocess.check_output([sys.executable, '-c', code, snap], text=True)
        snap_vals = json.loads(out)
        self.assertEqual(vine_ab_env.COST, snap_vals['COST'])
        self.assertEqual(vine_ab_env.SHOP_EFFECTS, snap_vals['SHOP_EFFECTS'])
        self.assertEqual(vine_ab_env.LAGERS, snap_vals['LAGERS'])
        self.assertEqual({k: list(v) for k, v in vine_ab_env.LEVEL_GAIN.items()}, snap_vals['LEVEL_GAIN'])
        self.assertEqual(list(vine_ab_env.INFORMANTS), snap_vals['INFORMANTS'])

    def test_init_worker_isolation_in_clean_subprocess(self):
        root = str(vine_ab_arms.ROOT_DIR)
        for arm, expected_dir in (('A', vine_ab_arms.SNAPSHOT_DIR), ('B3', vine_ab_arms.SRC_DIR)):
            code = (
                "import sys; sys.path.insert(0, sys.argv[1]);"
                "from tools import vine_ab_arms;"
                "vine_ab_arms.init_worker(sys.argv[2]);"
                "import vine_rules; print(vine_rules.__file__)"
            )
            out = subprocess.check_output([sys.executable, '-c', code, root, arm], text=True).strip()
            self.assertEqual(Path(out).resolve().parent, expected_dir.resolve())

    def test_spy_adapter_cannot_see_seed_deck_or_unrevealed_cards(self):
        seen_log = []
        view_log = []

        class SpyAdapter:
            def play(self, hand, fields, needed, plays, discards, seen, save_clues, round_target):
                seen_log.append((hand, seen))
                # Always play first card as 散证
                return '散证', (0,)

            def shop(self, view):
                view_log.append(dict(view))
                return None

        rec = vine_ab_env.run_game(SpyAdapter(), room=1, role=1, seed=1, trace=True)
        self.assertIsNone(rec['error'])
        self.assertTrue(seen_log)
        revealed = set()
        for step in rec['trace']:
            if step['kind'] == 'play':
                revealed.update(step['hand'])
        # Check every recorded seen set only contains cards that appeared in hands up to that round.
        # (Reconstruct per-round revealed cards from trace)
        cur_round = 0
        round_revealed = set()
        play_idx = 0
        for step in rec['trace']:
            if step['kind'] == 'play':
                if step['round'] != cur_round:
                    cur_round = step['round']
                    round_revealed = set()
                round_revealed.update(step['hand'])
                _, seen = seen_log[play_idx]
                self.assertTrue(set(seen).issubset(round_revealed))
                play_idx += 1
        for view in view_log:
            self.assertNotIn('seed', view)
            self.assertNotIn('deck', view)


class RunnerConsistencyTests(TestCase):
    def test_workers_sharding_and_resume_equivalence(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            d_w1 = tmp_path / 'w1'
            d_w2 = tmp_path / 'w2'
            d_sh = tmp_path / 'shard'
            d_res = tmp_path / 'resume'

            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '1', '--out', str(d_w1)])
            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '2', '--out', str(d_w2)])
            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '1', '--shard', '0/2', '--out', str(d_sh)])
            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '1', '--shard', '1/2', '--out', str(d_sh)])

            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '1', '--limit', '1', '--out', str(d_res)])
            # Append a truncated partial line to simulate crash before resume.
            with (d_res / 'A.jsonl').open('ab') as f:
                f.write(b'{"broken": ')
            vine_ab_run.main(['run', '--stage', 'custom', '--rooms', '1', '--roles', '1',
                              '--seeds', '1-2', '--arms', 'A', '--workers', '1', '--out', str(d_res)])

            r_w1, _, _ = vine_ab_stats.load_arm_records(d_w1 / 'A.jsonl')
            r_w2, _, _ = vine_ab_stats.load_arm_records(d_w2 / 'A.jsonl')
            r_sh, _, _ = vine_ab_stats.load_arm_records(d_sh / 'A.jsonl')
            r_res, _, _ = vine_ab_stats.load_arm_records(d_res / 'A.jsonl')

            self.assertEqual(set(r_w1), {(1, 1, 1), (1, 1, 2)})
            for other in (r_w2, r_sh, r_res):
                self.assertEqual(set(other), set(r_w1))
                for k in r_w1:
                    self.assertEqual(_strip_timings(other[k]), _strip_timings(r_w1[k]))


class StatsTests(TestCase):
    def test_synthetic_stats_diff_and_deterministic_ci(self):
        recs_a = {}
        recs_b = {}
        # 2 routes: (1,1) and (8,1), 10 seeds each.
        # Route (1,1): B wins 2 extra (B=9, A=7, b_only=2, a_only=0 -> +20 pp)
        # Route (8,1): B wins 1 extra (B=5, A=4, b_only=2, a_only=1 -> +10 pp)
        # Equal-weight diff = +15 pp.
        for s in range(1, 11):
            wa1 = s <= 7
            wb1 = s <= 9
            recs_a[(1, 1, s)] = {
                'room': 1, 'role': 1, 'seed': s, 'won': wa1, 'fail_round': None if wa1 else 3,
                'rounds_passed': 6 if wa1 else 2, 'actions': 10, 'clues_left': 2,
                't_play': [10.0, 20.0], 't_shop': [5.0], 'slowest': [], 'error': None,
            }
            recs_b[(1, 1, s)] = {
                'room': 1, 'role': 1, 'seed': s, 'won': wb1, 'fail_round': None if wb1 else 3,
                'rounds_passed': 6 if wb1 else 2, 'actions': 9, 'clues_left': 3,
                't_play': [12.0, 22.0], 't_shop': [15.0], 'slowest': [], 'error': None,
            }
            wa8 = s <= 4
            wb8 = (s <= 3) or (s in (5, 6))
            recs_a[(8, 1, s)] = {
                'room': 8, 'role': 1, 'seed': s, 'won': wa8, 'fail_round': None if wa8 else 5,
                'rounds_passed': 14 if wa8 else 4, 'actions': 20, 'clues_left': 1,
                't_play': [15.0], 't_shop': [8.0], 'slowest': [], 'error': None,
            }
            recs_b[(8, 1, s)] = {
                'room': 8, 'role': 1, 'seed': s, 'won': wb8, 'fail_round': None if wb8 else 6,
                'rounds_passed': 14 if wb8 else 5, 'actions': 19, 'clues_left': 2,
                't_play': [18.0], 't_shop': [25.0], 'slowest': [], 'error': None,
            }

        s1 = vine_ab_stats.compute_stats(recs_a, recs_b, arm_a='A', arm_b='B',
                                         a_digest='da', b_digest='db', env_digest='de')
        s2 = vine_ab_stats.compute_stats(recs_a, recs_b, arm_a='A', arm_b='B',
                                         a_digest='da', b_digest='db', env_digest='de')
        self.assertEqual(s1, s2)
        self.assertAlmostEqual(s1['equal_weight']['diff_pp'], 15.0, places=4)
        self.assertAlmostEqual(s1['room8_equal_weight']['diff_pp'], 10.0, places=4)
        self.assertTrue(s1['criteria']['shop_latency_ok'])
        self.assertTrue(s1['criteria']['play_latency_ok'])
