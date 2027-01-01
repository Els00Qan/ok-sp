#!/usr/bin/env python3
"""QA85 R4 standalone stdlib-only read-only auditor for Hilbert Hotel random events.

Independently cross-checks all 40 events / 96 first-level options across:
- event-facts.json (Wiki fact subset: [opt_id, title, costs, effects, may_fail, direct_fight] + fight)
- assets/hotel_events.json (pinned local index)
- src/hotel_events.py (CHOICES, INDEX_SHA, Event.preferred / Event.reason)
- 旅馆事件.md (user-facing documentation table)

Uses Python standard library only. Does not modify any files, does not guess unknown
Wiki effect_id rewards, and does not access network or external directories.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import difflib
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import hotel_events as db  # stdlib-only module

FACTS_PATH = ROOT / 'event-facts.json'
INDEX_PATH = ROOT / 'assets' / 'hotel_events.json'
DOC_PATH = ROOT / '旅馆事件.md'

THEME_NAMES = {
    0: '三档通用',
    101: '辉煌岁月',
    102: '窃语与秘辛',
    103: '摩登时代',
}

EXPECTED_MANUAL_IDS = frozenset({110, 119, 120, 124, 208, 209, 213})

# The 5 preserved locally verified free-choice groups (read-only snapshot for audit).
PRESERVED_FIVE: dict[int, tuple[str, int, tuple[str, ...]]] = {
    102: ('地狱厨神', 0, ('食肉者狂欢', '减脂沙拉')),
    104: ('行李寄存处', 0, ('华贵行李箱', '破旧行李箱')),
    111: ('希尔伯特旅馆', 0, ('低风险的债券', '中风险的指数', '高风险的期货')),
    114: ('主持人', 1, ('参与竞答', '反向竞答')),
    201: ('迷路的客人', 1, ('无能为力', '建议住下')),
}

PHONE_EXITS = frozenset({'挂断电话', '结束通话', '挂断', '免费离开', '离开（免费）', '离开(免费)'})
REJECT_SPEAKER_TERMS = ('商店', '补给商店', '商城', '退房', '结算', '纪念品选择', '礼宾卡选择', '催化剂选择', '确认购买')
PUNCT_RE = re.compile(r'[，。！？、；：“”‘’,.!?;:\s]')


def _parse_doc_table(doc_path: Path) -> dict[int, tuple[str, str, int | None]]:
    """Parse | 事件编号 | 事件 | 助手处理 | 选项编号 | rows from 旅馆事件.md."""
    rows: dict[int, tuple[str, str, int | None]] = {}
    if not doc_path.exists():
        return rows
    for line in doc_path.read_text(encoding='utf-8').splitlines():
        m = re.match(r'^\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|$', line.strip())
        if not m:
            continue
        eid = int(m.group(1))
        name = m.group(2).strip()
        handling = m.group(3).strip()
        opt_raw = m.group(4).strip()
        opt_id = int(opt_raw) if opt_raw.isdigit() else None
        rows[eid] = (name, handling, opt_id)
    return rows


def _ocr_ambiguities(titles: list[str]) -> list[str]:
    notes: list[str] = []
    if any(PUNCT_RE.search(t) for t in titles):
        notes.append('含标点(OCR易漏/全半角变体)')
    if any(re.search(r'\d', t) for t in titles):
        notes.append('含数字(单字误读风险)')
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            a, b = titles[i], titles[j]
            ca, cb = PUNCT_RE.sub('', a), PUNCT_RE.sub('', b)
            if ca in cb or cb in ca:
                notes.append(f'子串包含({a}/{b})')
            elif difflib.SequenceMatcher(None, ca, cb).ratio() >= 0.65:
                notes.append(f'单字/高相似({a}/{b})')
    return sorted(set(notes))


def run_audit(
    facts_path: Path = FACTS_PATH,
    index_path: Path = INDEX_PATH,
    doc_path: Path = DOC_PATH,
) -> dict[str, object]:
    errors: list[str] = []

    raw_index = index_path.read_bytes().replace(b'\r\n', b'\n')
    actual_sha = sha256(raw_index).hexdigest()
    if actual_sha != db.INDEX_SHA:
        errors.append(f'INDEX_SHA 不一致: actual={actual_sha} expected={db.INDEX_SHA}')

    facts = json.loads(facts_path.read_text(encoding='utf-8'))
    doc_rows = _parse_doc_table(doc_path)
    loaded = db.load_events(index_path)
    by_id = {e.id: e for e in loaded}

    if len(facts) != 40:
        errors.append(f'event-facts.json 事件数异常: {len(facts)} != 40')
    if len(loaded) != 40:
        errors.append(f'hotel_events.json 事件数异常: {len(loaded)} != 40')
    if len(db.BY_MENU) != 40:
        errors.append(f'BY_MENU 唯一菜单数异常: {len(db.BY_MENU)} != 40')
    if len(db.QUESTIONS) != 40:
        errors.append(f'QUESTIONS 唯一问句键异常: {len(db.QUESTIONS)} != 40')

    wiki_speaker_ids: dict[str, list[int]] = defaultdict(list)
    choice_speaker_ids: dict[str, list[int]] = defaultdict(list)
    for ev in facts:
        for sp in ev.get('s', []):
            wiki_speaker_ids[sp].append(int(ev['id']))
    for e in loaded:
        choice_speaker_ids[e.speaker].append(e.id)

    records: list[dict[str, object]] = []
    auto_ids: set[int] = set()
    manual_ids: set[int] = set()
    total_options = 0

    for ev in facts:
        eid = int(ev['id'])
        theme = THEME_NAMES.get(ev['theme'], str(ev['theme']))
        wiki_speakers = list(ev['s'])
        wiki_opts = ev['opt']
        wiki_fights = ev['fight']
        total_options += len(wiki_opts)

        idx_ev = by_id.get(eid)
        if idx_ev is None:
            errors.append(f'事件 {eid} 缺失于 hotel_events.json')
            continue

        # Cross-check name, theme, options (id, text, order, costs, effects, may_fail, battles)
        expected_themes = (101, 102, 103) if ev['theme'] == 0 else (int(ev['theme']),)
        if idx_ev.themes != expected_themes:
            errors.append(f'事件 {eid} 主题不一致: index={idx_ev.themes} facts={expected_themes}')
        if idx_ev.name != ev['name']:
            errors.append(f'事件 {eid} 名称不一致: index={idx_ev.name} facts={ev["name"]}')

        if len(idx_ev.options) != len(wiki_opts):
            errors.append(f'事件 {eid} 选项数量不一致: index={len(idx_ev.options)} facts={len(wiki_opts)}')
        else:
            for pos, (wo, io) in enumerate(zip(wiki_opts, idx_ev.options)):
                w_id, w_title, w_costs, w_effects, w_fail, w_direct_fight = wo
                if io.id != w_id or io.text != w_title:
                    errors.append(f'事件 {eid} 选项#{pos} ID或文案错位: index=({io.id},{io.text}) facts=({w_id},{w_title})')
                if list(io.costs) != list(w_costs):
                    errors.append(f'事件 {eid} 选项 {w_id} 花费不一致: index={io.costs} facts={w_costs}')
                if list(io.effects) != list(w_effects):
                    errors.append(f'事件 {eid} 选项 {w_id} 效果不一致: index={io.effects} facts={w_effects}')
                if bool(io.can_fail) != bool(w_fail):
                    errors.append(f'事件 {eid} 选项 {w_id} may_fail 不一致: index={io.can_fail} facts={w_fail}')
                if w_direct_fight != 0:
                    errors.append(f'事件 {eid} 选项 {w_id} 存在未预期直接战斗: {w_direct_fight}')

        # Cross-check subsequent fights
        idx_battles = sorted((bid, npc) for o in idx_ev.options for bid, npc in o.battles)
        wiki_battle_pairs = sorted((f[0], f[2]) for f in wiki_fights)
        if idx_battles != wiki_battle_pairs:
            errors.append(f'事件 {eid} 后续战斗不一致: index={idx_battles} facts={wiki_battle_pairs}')

        # Verify auto vs manual decision
        pref = idx_ev.preferred
        chosen_opt = idx_ev.options[pref] if pref is not None else None
        if pref is not None:
            auto_ids.add(eid)
            if eid in EXPECTED_MANUAL_IDS:
                errors.append(f'手动事件 {eid} 被错误设为自动选择: {chosen_opt.id}')
            w_chosen = wiki_opts[pref]
            if w_chosen[0] != db.CHOICES.get(eid) or w_chosen[0] != chosen_opt.id:
                errors.append(f'自动事件 {eid} 选中 ID 不匹配')
            if w_chosen[2] or w_chosen[4] or w_chosen[5] or wiki_fights:
                errors.append(f'自动事件 {eid} 选中项存在风险/代价/失败/战斗: {w_chosen} fight={wiki_fights}')
        else:
            manual_ids.add(eid)
            if eid in db.CHOICES:
                errors.append(f'手动事件 {eid} 不应出现在 CHOICES 中')

        # Cross-check 旅馆事件.md
        doc_row = doc_rows.get(eid)
        if doc_row is None:
            errors.append(f'事件 {eid} 缺失于 旅馆事件.md')
        else:
            doc_name, doc_handling, doc_opt_id = doc_row
            if doc_name != ev['name']:
                errors.append(f'旅馆事件.md 事件 {eid} 名称不一致: {doc_name} != {ev["name"]}')
            if chosen_opt is not None:
                if doc_opt_id != chosen_opt.id or f'「{chosen_opt.text}」' not in doc_handling:
                    errors.append(f'旅馆事件.md 事件 {eid} 选项不一致: doc=({doc_opt_id},{doc_handling}) code=({chosen_opt.id},{chosen_opt.text})')
            else:
                if doc_opt_id is not None or '手动' not in doc_handling:
                    errors.append(f'旅馆事件.md 手动事件 {eid} 标注不一致: {doc_row}')

        # Cross-check preserved 5 groups
        if eid in PRESERVED_FIVE:
            p_speaker, p_idx, p_opts = PRESERVED_FIVE[eid]
            if idx_ev.speaker != p_speaker:
                errors.append(f'原五组事件 {eid} 说话人不一致: index={idx_ev.speaker} local={p_speaker}')
            if idx_ev.labels != p_opts:
                errors.append(f'原五组事件 {eid} 选项不一致: index={idx_ev.labels} local={p_opts}')
            if pref != p_idx:
                errors.append(f'原五组事件 {eid} 默认索引不一致: index={pref} local={p_idx}')

        # Collect audit flags & ambiguities
        flags: list[str] = []
        if len(wiki_speakers) > 1:
            flags.append(f'多说话人({"/".join(wiki_speakers)})')
        if idx_ev.speaker not in wiki_speakers:
            flags.append(f'选项帧说话人与Wiki主说话人不同(选项帧={idx_ev.speaker} vs Wiki={wiki_speakers})')
        for sp in wiki_speakers:
            if len(wiki_speaker_ids[sp]) > 1:
                others = [x for x in wiki_speaker_ids[sp] if x != eid]
                flags.append(f'Wiki共用说话人「{sp}」(同{others})')
            if any(term in sp for term in REJECT_SPEAKER_TERMS):
                flags.append(f'说话人命中非事件拦截词「{sp}」')
        if wiki_fights:
            flags.append(f'隐藏后续战斗({len(wiki_fights)}个按钮: {[f[0] for f in wiki_fights]})')
        for w_id, w_title, w_costs, w_effects, w_fail, _ in wiki_opts:
            if w_title in PHONE_EXITS:
                flags.append(f'选项「{w_title}」({w_id})与EXITS冲突')
            if not w_costs and not w_fail and not w_effects and not wiki_fights:
                flags.append(f'无花费无失败但空effect({w_id}:{w_title})')
        flags.extend(_ocr_ambiguities([o[1] for o in wiki_opts]))
        if eid == 204:
            flags.append('问句含"不退房"(guard定向豁免)')
        if eid == 210:
            flags.append('选项21002兼容繁体"別的女王更伟大"')

        records.append({
            'id': eid,
            'theme': theme,
            'name': ev['name'],
            'wiki_speakers': wiki_speakers,
            'choice_speaker': idx_ev.speaker,
            'options': [
                {
                    'pos': pos,
                    'id': o[0],
                    'text': o[1],
                    'costs': o[2],
                    'effects': o[3],
                    'may_fail': o[4],
                    'direct_fight': o[5],
                }
                for pos, o in enumerate(wiki_opts)
            ],
            'fights': wiki_fights,
            'verdict': 'AUTO' if chosen_opt is not None else 'MANUAL',
            'picked_index': pref,
            'picked_id': chosen_opt.id if chosen_opt is not None else None,
            'picked_text': chosen_opt.text if chosen_opt is not None else None,
            'manual_reason': None if chosen_opt is not None else idx_ev.reason,
            'in_preserved_five': eid in PRESERVED_FIVE,
            'dialogue_marks': len(idx_ev.dialogue),
            'flags': flags,
        })

    if len(auto_ids) != 33:
        errors.append(f'自动事件总数异常: {len(auto_ids)} != 33')
    if manual_ids != EXPECTED_MANUAL_IDS:
        errors.append(f'手动事件集合异常: {sorted(manual_ids)} != {sorted(EXPECTED_MANUAL_IDS)}')
    if total_options != 96:
        errors.append(f'首层选项总数异常: {total_options} != 96')

    return {
        'index_sha': actual_sha,
        'total_events': len(records),
        'total_options': total_options,
        'auto_count': len(auto_ids),
        'manual_count': len(manual_ids),
        'manual_ids': sorted(manual_ids),
        'shared_wiki_speakers': {k: v for k, v in wiki_speaker_ids.items() if len(v) > 1},
        'narrator_speaker_events': sorted(choice_speaker_ids.get('希尔伯特旅馆', [])),
        'errors': errors,
        'records': records,
    }


def main(argv: list[str]) -> int:
    result = run_audit()
    print(f"INDEX_SHA: {result['index_sha']}")
    print(
        f"Events: {result['total_events']}, Options: {result['total_options']}, "
        f"Auto: {result['auto_count']}, Manual: {result['manual_count']} {result['manual_ids']}"
    )
    print(f"Shared Wiki primary speakers: {result['shared_wiki_speakers']}")
    print(f"Choice-frame narrator ('希尔伯特旅馆') events ({len(result['narrator_speaker_events'])}): "
          f"{result['narrator_speaker_events']}")
    if result['errors']:
        print(f"ERRORS ({len(result['errors'])}):")
        for err in result['errors']:
            print(f"  - {err}")
    else:
        print('ERRORS: 0 (all invariants passed)')

    if '--verbose' in argv or '-v' in argv:
        print('\nPer-event audit:')
        for r in result['records']:
            tag = '[5-KEEP]' if r['in_preserved_five'] else '        '
            verdict = (
                f"AUTO -> #{r['picked_index']} {r['picked_id']}「{r['picked_text']}」"
                if r['verdict'] == 'AUTO'
                else f"MANUAL ({r['manual_reason']})"
            )
            flags = '; '.join(r['flags']) if r['flags'] else '-'
            print(
                f"{tag} #{r['id']} ({r['theme']}) {r['name']} | "
                f"wiki={r['wiki_speakers']} frame={r['choice_speaker']} | "
                f"{verdict} | flags={flags}"
            )

    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
