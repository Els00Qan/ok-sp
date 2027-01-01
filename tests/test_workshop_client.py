import base64
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
TOOLS = ROOT / 'tools'
for p in (SRC, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import axis_import as ai
import workshop_client as wc
import build_workshop_index as bwi


def _make_sp1(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    comp = zlib.compressobj(level=6, wbits=16 + zlib.MAX_WBITS)
    gz = comp.compress(raw) + comp.flush()
    code = base64.urlsafe_b64encode(gz).decode('ascii').rstrip('=')
    return 'SP1-' + code


def _sample_lab_dict(*, long_e: bool = False) -> dict:
    team = [
        {'slot': 0, 'characterId': '1501'},
        {'slot': 1, 'characterId': '1502'},
        {'slot': 2, 'characterId': '1503'},
        {'slot': 3, 'characterId': '1504'},
    ]
    e_action = '1501_101_long_SelfSkill' if long_e else '1501_101_SelfSkill'
    steps = [
        {'slot': 0, 'startTick': 0, 'actionId': e_action, 'timeBasis': 'display'},
        {'slot': 0, 'startTick': 10, 'actionId': '1501_102_Ultimate', 'timeBasis': 'display'},
        {'slot': 1, 'startTick': 20, 'actionId': '1502_101_BasicAttack', 'timeBasis': 'display'},
    ]
    return {'title': '测试B站轴', 'team': team, 'steps': steps, 'rotationSettings': {'mode': 'repeatable'}}


class BilibiliImportAndWorkshopTests(unittest.TestCase):
    def test_sp1_embedded_in_share_text_and_long_selfskill(self):
        sp1 = _make_sp1(_sample_lab_dict(long_e=True))
        pasted = f'【白银之城排轴分享】快来看看这套轴 {sp1} 复制整段粘贴即可'
        prev = ai.preview_axis(pasted, include_long_skill=True)
        self.assertEqual(prev.axis['name'], '测试B站轴')
        self.assertIn('holdE(1)', prev.axis['entry'])
        self.assertIn('Q', prev.axis['entry'])
        self.assertEqual(prev.axis['timeline']['team'], ['1501', '1502', '1503', '1504'])

    def test_workshop_client_mirror_fallback_cache_search_and_sha256(self):
        sp1 = _make_sp1(_sample_lab_dict(long_e=False))
        sha = wc.canonical_sha256(sp1)
        index_doc = {
            'schema_version': 1,
            'items': [
                {
                    'id': 'bili-demo-1',
                    'title': 'B站长轴示例',
                    'author': '银城侦探',
                    'roles': ['1501', '1502', '1503', '1504'],
                    'tags': ['速切', 'B站工坊'],
                    'version': '1.2.0',
                    'sha256': sha,
                    'source_type': 'sp1',
                    'sp1': sp1,
                }
            ],
        }
        calls = []

        def fake_fetch(url, max_bytes):
            calls.append(url)
            if url == 'mirror://bad':
                raise OSError('timeout')
            return json.dumps(index_doc, ensure_ascii=False).encode('utf-8')

        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / 'workshop_cache.json'
            client = wc.WorkshopClient(mirrors=('mirror://bad', 'mirror://good'),
                                       cache_path=cache, fetcher=fake_fetch)
            entries, note = client.fetch_index()
            self.assertEqual(len(entries), 1)
            self.assertIn('在线工坊已更新', note)
            self.assertEqual(calls, ['mirror://bad', 'mirror://good'])
            self.assertTrue(cache.exists())

            # Search & status checks
            self.assertEqual(len(wc.filter_entries(entries, '速切', role_id='1501')), 1)
            self.assertEqual(len(wc.filter_entries(entries, '不存在的标签')), 0)
            self.assertEqual(wc.install_status(entries[0], {}), 'new')
            self.assertEqual(wc.install_status(entries[0], {'bili-demo-1': {'sha256': sha}}), 'installed')
            self.assertEqual(wc.install_status(entries[0], {'bili-demo-1': {'sha256': '0' * 64}}), 'update')

            # Preview verifies sha256 and translates SP1 into native timeline
            prev = client.resolve_preview(entries[0])
            self.assertEqual(prev.axis['timeline']['team'], ['1501', '1502', '1503', '1504'])

            # Tampered sha256 must be rejected
            tampered = wc.WorkshopEntry(**{**entries[0].__dict__, 'sha256': 'f' * 64})
            with self.assertRaises(ValueError):
                client.resolve_preview(tampered)

            # Offline cache fallback works when all mirrors fail
            offline = wc.WorkshopClient(mirrors=('mirror://bad',), cache_path=cache,
                                        fetcher=lambda _u, _m: (_ for _ in ()).throw(OSError('offline')))
            cached_entries, offline_note = offline.fetch_index()
            self.assertEqual(len(cached_entries), 1)
            self.assertIn('离线模式', offline_note)

    def test_build_workshop_index_script_validates_and_generates_index(self):
        sp1 = _make_sp1(_sample_lab_dict())
        with tempfile.TemporaryDirectory() as tmp:
            rot_dir = Path(tmp) / 'rotations'
            rot_dir.mkdir()
            (rot_dir / 'demo.json').write_text(json.dumps({
                'id': 'demo-sp1',
                'title': '社区演示轴',
                'author': 'tester',
                'tags': ['测试'],
                'version': '1.0.0',
                'sp1': sp1,
            }, ensure_ascii=False), encoding='utf-8')
            out_path = Path(tmp) / 'index.json'
            doc = bwi.build_index(rot_dir, out_path)
            self.assertEqual(doc['count'], 1)
            self.assertEqual(doc['items'][0]['roles'], ['1501', '1502', '1503', '1504'])
            self.assertEqual(doc['items'][0]['sha256'], wc.canonical_sha256(sp1))


class CatalogIntegrity(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(tempfile.TemporaryDirectory()))/'workshop.json'
        self.fetch=Mock()
        self.client=wc.WorkshopClient(mirrors=('first','second'),cache_path=self.path,fetcher=self.fetch)
        sp1=_make_sp1(_sample_lab_dict())
        self.entry=dict(id='demo',title='Example',roles=['1501','1502','1503','1504'],
                        sp1=sp1,sha256=wc.canonical_sha256(sp1))
        self.good=json.dumps(dict(items=[self.entry])).encode()
        self.path.write_bytes(self.good)

    def test_valid_hold_does_not_invalidate_other_entries_or_enable_install(self):
        sp1=_make_sp1(_sample_lab_dict(long_e=True))
        held=dict(self.entry,id='hold',sp1=sp1,sha256=wc.canonical_sha256(sp1))
        self.fetch.return_value=json.dumps(dict(items=[self.entry,held])).encode()
        entries,_=self.client.fetch_index()
        self.assertEqual([e.id for e in entries],['demo','hold'])
        self.assertEqual(self.client.load_cache(),entries)
        with self.assertRaises(ai.LongSkillRequired):
            self.client.resolve_preview(entries[1])
        self.assertIn('holdE(1)',self.client.resolve_preview(entries[1],include_long_skill=True).axis['entry'])

    def test_corrupt_or_partial_catalog_cannot_replace_good_cache(self):
        entry=self.entry
        for invalid in ({'error':'denied'}, {'items':[]}, {'items':[entry],'error':'error'},
                        {'count':0,'items':[entry]}, {'items':[entry,entry]},
                        {'items':[entry,dict(entry,id='e2',sp1='SP1-1',sha256='')]},
                        {'items':[dict(entry,roles=entry['roles'][::-1])]},
                        {'items':[dict(entry,roles=entry['roles']+['bad'])]},
                        {'items':[dict(entry,sha256='0'*64)]},
                        {'items':[dict(entry,tags='str')]}, {'items':[dict(entry,payload={})]},
                        {'items':[entry,{}]}, {'schema_version':True,'items':[entry]}):
            with self.subTest(invalid=invalid):
                self.fetch.side_effect=[json.dumps(invalid).encode(),OSError('offline')]
                result,note=self.client.fetch_index()
                self.assertEqual([r.id for r in result],['demo'])
                self.assertIn('离线',note)
                self.assertEqual(self.path.read_bytes(),self.good)
                self.assertEqual(self.fetch.call_args.args[0],'second')

    def test_invalid_first_mirror_retries_and_accepts_explicit_empty_catalog(self):
        self.fetch.side_effect=[b'{"error":false}',b'{"schema_version":1,"count":0,"items":[]}']
        result,note=self.client.fetch_index()
        self.assertEqual(result,[])
        self.assertIn('已更新',note)
        self.assertEqual(json.loads(self.path.read_bytes())['items'],[])

    def test_failed_atomic_write_keeps_the_last_good_catalog(self):
        self.fetch.return_value=json.dumps(dict(items=[dict(self.entry,title='Changed')])).encode()
        with patch.object(wc,'atomic_write_text',side_effect=PermissionError):
            self.assertEqual(self.client.fetch_index()[0][0].title,'Changed')
        self.assertEqual(self.path.read_bytes(),self.good)

    def test_remote_payload_is_validated_when_selected_never_while_browsing(self):
        data=ai.preview_axis(self.entry['sp1']).axis
        raw=json.dumps(data,ensure_ascii=False,separators=(',',':'))
        entry=dict(self.entry,sha256=wc.canonical_sha256(raw),payload_url='https://example.invalid/test.json')
        del entry['sp1']
        self.fetch.side_effect=[json.dumps(dict(items=[entry])).encode(),
                                json.dumps({'payload':data}).encode(),b'{}']
        result=self.client.fetch_index()[0]
        self.assertEqual(self.fetch.call_count,1)
        self.assertEqual(self.client.resolve_preview(result[0]).axis,data)
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            self.client.resolve_preview(result[0])
        for url in ('file:///local/file.json','http://other.test','https://user@test.invalid/'):
            with self.assertRaises(ValueError):
                wc.parse_index_document(dict(items=[dict(entry,payload_url=url)]),strict=True)
        self.assertEqual(self.fetch.call_count,3)


if __name__ == '__main__':
    unittest.main()
