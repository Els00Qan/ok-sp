"""Phase-1 online Rotation Workshop client (pure-data JSON / Bilibili SP1 registry).

Security invariant:
  Only declarative rotation data (native SilverPinion JSON or Bilibili Silver Palace Lab
  SP1 share codes/links) is ever accepted. Every entry is verified through
  ``axis_import.preview_axis`` before preview or local installation. No remote code is
  ever downloaded or executed.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.error import URLError
from urllib.request import Request, urlopen

from axis_import import MAX_SOURCE, Preview, preview_axis
from silver_match import ROLES, valid_party
from config_store import atomic_write_text

# Public, data-only registry. Clients still verify every entry locally.
DEFAULT_MIRRORS: tuple[str, ...] = (
    'https://raw.githubusercontent.com/Els00Qan/SilverPinion-Workshop/main/index.json',
    'https://cdn.jsdelivr.net/gh/Els00Qan/SilverPinion-Workshop@main/index.json',
)
INDEX_MAX_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class WorkshopEntry:
    id: str
    title: str
    author: str
    roles: tuple[str, ...]
    tags: tuple[str, ...] = ()
    version: str = '1.0.0'
    updated_at: str = ''
    sha256: str = ''
    source_type: str = 'native'  # 'native' | 'sp1'
    sp1: str = ''
    payload_url: str = ''
    payload: dict | None = None
    description: str = ''

    def search_blob(self) -> str:
        role_names = [ROLES[r]['name'] for r in self.roles if r in ROLES]
        parts = [self.id, self.title, self.author, self.description, *self.roles, *role_names, *self.tags]
        return ' '.join(p for p in parts if p).casefold()


def parse_entry(raw: dict) -> WorkshopEntry | None:
    """Parse and structurally validate a single community index entry."""
    if not isinstance(raw, dict):
        return None
    eid = str(raw.get('id') or '').strip()
    title = str(raw.get('title') or '').strip()
    if not eid or not title:
        return None
    roles_raw = raw.get('roles') or ()
    if not isinstance(roles_raw, (list, tuple)):
        return None
    roles = tuple(str(r) for r in roles_raw if str(r) in ROLES)
    if len(roles) != 4:
        return None
    tags_raw = raw.get('tags') or ()
    tags = tuple(str(t).strip() for t in tags_raw if str(t).strip()) if isinstance(tags_raw, (list, tuple)) else ()
    payload = raw.get('payload') if isinstance(raw.get('payload'), dict) else None
    sp1 = str(raw.get('sp1') or '').strip()
    payload_url = str(raw.get('payload_url') or '').strip()
    if not (payload or sp1 or payload_url):
        return None
    source_type = str(raw.get('source_type') or ('sp1' if sp1 else 'native')).strip().lower()
    if source_type not in ('native', 'sp1'):
        return None
    return WorkshopEntry(
        id=eid,
        title=title,
        author=str(raw.get('author') or '社区作者').strip(),
        roles=roles,
        tags=tags,
        version=str(raw.get('version') or '1.0.0').strip(),
        updated_at=str(raw.get('updated_at') or '').strip(),
        sha256=str(raw.get('sha256') or '').strip().lower(),
        source_type=source_type,
        sp1=sp1,
        payload_url=payload_url,
        payload=payload,
        description=str(raw.get('description') or '').strip(),
    )


def parse_index_document(doc: dict, *, strict: bool = False) -> list[WorkshopEntry]:
    """Local tools may filter bad entries. A mirror must supply a complete catalog."""
    items = doc.get('items') if isinstance(doc, dict) else None
    if not isinstance(items, list):
        if strict:
            raise ValueError('在线工坊索引格式无效')
        return []
    if strict:
        schema = doc.get('schema_version', 1)
        count = doc.get('count', len(items))
        if ('error' in doc or type(schema) is not int or schema != 1
                or type(count) is not int or count != len(items)
                or (not items and ('count' not in doc or 'schema_version' not in doc))):
            raise ValueError('在线工坊索引格式无效')
    entries = []
    seen = set()
    for raw in items:
        entry = parse_entry(raw)
        if not entry or entry.id in seen:
            if strict:
                raise ValueError('在线工坊索引包含无效或重复的条目')
            continue
        if strict:
            fields = ('id','title','version','description','author','updated_at','sha256','sp1','payload_url','source_type')
            tags = raw.get('tags', [])
            if (any(not isinstance(raw[k], str) for k in fields if k in raw)
                    or not isinstance(tags, list) or not all(isinstance(t, str) for t in tags)
                    or len(raw['roles']) != 4 or not valid_party(entry.roles)
                    or sum(k in raw for k in ('sp1', 'payload', 'payload_url')) != 1
                    or bool(entry.sp1) != (entry.source_type == 'sp1')
                    or (entry.sha256 and not re.fullmatch('[0-9a-f]{64}', entry.sha256))):
                raise ValueError('在线工坊索引包含无效或重复的条目')
            if entry.payload_url:
                _check_payload_url(entry)
        seen.add(entry.id)
        entries.append(entry)
    return entries


def _check_payload_url(entry):
    url = urlsplit(entry.payload_url)
    if (url.scheme != 'https' or not url.hostname or url.username is not None
            or not re.fullmatch('[0-9a-f]{64}', entry.sha256)):
        raise ValueError('在线排轴地址或校验值无效')


def canonical_sha256(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def filter_entries(entries: list[WorkshopEntry], query: str = '', *,
                   role_id: str | None = None, tag: str | None = None) -> list[WorkshopEntry]:
    terms = [t for t in query.casefold().split() if t]
    out: list[WorkshopEntry] = []
    for entry in entries:
        if role_id and role_id not in entry.roles:
            continue
        if tag and tag not in entry.tags:
            continue
        blob = entry.search_blob()
        if all(term in blob for term in terms):
            out.append(entry)
    return out


def install_status(entry: WorkshopEntry, installed_meta: dict[str, dict]) -> str:
    """Return 'new', 'installed', or 'update' by comparing local version / sha256."""
    rec = installed_meta.get(entry.id)
    if not isinstance(rec, dict):
        return 'new'
    if entry.sha256 and rec.get('sha256'):
        return 'installed' if rec['sha256'] == entry.sha256 else 'update'
    return 'installed' if rec.get('version') == entry.version else 'update'


class WorkshopClient:
    """Multi-mirror pure-data client with local JSON cache and strict axis verification."""

    def __init__(self, *, mirrors: tuple[str, ...] = DEFAULT_MIRRORS,
                 cache_path: Path | None = None, timeout_s: float = 8.0,
                 fetcher=None):
        self.mirrors = tuple(m for m in mirrors if isinstance(m, str) and m.strip())
        self.cache_path = Path(cache_path) if cache_path is not None else None
        self.timeout_s = timeout_s
        self._fetcher = fetcher or self._http_get

    def _http_get(self, url: str, max_bytes: int) -> bytes:
        req = Request(url, headers={'User-Agent': 'SilverPinion-Workshop/1.0'})
        with urlopen(req, timeout=self.timeout_s) as resp:
            data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError('远端排轴工坊数据过大，已拒绝读取')
        return data

    def _validated_catalog(self, raw: bytes) -> list[WorkshopEntry]:
        if not isinstance(raw, bytes) or len(raw) > INDEX_MAX_BYTES:
            raise ValueError('在线工坊索引格式无效')
        doc = json.loads(raw.decode('utf-8-sig'))
        entries = parse_index_document(doc, strict=True)
        # Never follow payload links while browsing an index. Embedded content
        # can be fully checked before we replace the last good offline copy.
        for entry in entries:
            if not entry.payload_url:
                # Validate held E steps without opting the user into playing
                # them. An explicit choice is still required in the preview.
                self.resolve_preview(entry, include_long_skill=True)
        return entries

    def load_cache(self) -> list[WorkshopEntry]:
        if not self.cache_path:
            return []
        try:
            with self.cache_path.open('rb') as file:
                return self._validated_catalog(file.read(INDEX_MAX_BYTES + 1))
        except (OSError, ValueError, RecursionError):
            return []

    def _save_cache(self, raw: bytes) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.cache_path, raw.decode('utf-8-sig'))
        except OSError:
            pass

    def fetch_index(self, *, allow_cache_fallback: bool = True) -> tuple[list[WorkshopEntry], str]:
        """Fetch index from the first reachable mirror, falling back to local cache if offline."""
        errors: list[str] = []
        for url in self.mirrors:
            try:
                raw = self._fetcher(url, INDEX_MAX_BYTES)
                entries = self._validated_catalog(raw)
                self._save_cache(raw)
                return entries, f'在线工坊已更新（{len(entries)} 套）'
            except (URLError, OSError, ValueError, RecursionError) as exc:
                errors.append(str(exc))
        if allow_cache_fallback:
            cached = self.load_cache()
            if cached:
                return cached, f'离线模式 · 已加载本地缓存（{len(cached)} 套）'
        if not self.mirrors:
            return [], '尚未配置在线工坊索引地址'
        raise RuntimeError('无法连接在线工坊镜像源：' + (errors[-1] if errors else '无可用地址'))

    def resolve_preview(self, entry: WorkshopEntry, *, include_execution: bool = False,
                        include_long_skill: bool = False) -> Preview:
        """Load, verify sha256 (when declared), and translate an entry via axis_import.preview_axis."""
        if entry.sp1:
            source_text = entry.sp1
        elif entry.payload is not None:
            source_text = json.dumps(entry.payload, ensure_ascii=False, separators=(',', ':'))
        elif entry.payload_url:
            _check_payload_url(entry)
            raw = self._fetcher(entry.payload_url, MAX_SOURCE)
            source_text = raw.decode('utf-8-sig')
            # base_raw_url in build_workshop_index points at the rotation
            # document. Its checksum covers the nested payload, not metadata.
            if canonical_sha256(source_text) != entry.sha256:
                doc = json.loads(source_text)
                if isinstance(doc, dict) and isinstance(doc.get('payload'), dict):
                    source_text = json.dumps(doc['payload'], ensure_ascii=False, separators=(',', ':'))
        else:
            raise ValueError('该工坊条目缺少排轴内容')

        if entry.sha256:
            actual = canonical_sha256(source_text)
            if actual != entry.sha256:
                raise ValueError('排轴校验失败（SHA-256 不匹配），已拒绝导入')

        preview = preview_axis(source_text, include_execution=include_execution,
                               include_long_skill=include_long_skill)
        axis = preview.axis
        team = (axis.get('timeline') or {}).get('team') or list(axis.get('roles', {}))[:4]
        if tuple(team) != entry.roles:
            raise ValueError('排轴编队与工坊索引不一致')
        return preview
