"""Local monthly-card receipts. Never share a fallback slot for unknown UIDs."""
import json
import re
import time
from datetime import datetime, timedelta

from config_store import atomic_write_text
from project_paths import ROOT

ACCOUNTS=ROOT/'runtime'/'automation'/'accounts'


def game_day(ts):
    """Local game day rolls over at 04:00."""
    return (datetime.fromtimestamp(ts)-timedelta(hours=4)).date()


def _path(uid):
    if isinstance(uid,str) and re.fullmatch('[0-9]{10}',uid):
        return ACCOUNTS/uid/'monthly.json'


def needs_check(uid):
    path=_path(uid)
    if path is None:return True
    try:
        row=json.loads(path.read_text(encoding='utf8'))
        ts=row.get('processed_at') if isinstance(row,dict) else None
        return not (type(ts) in (int,float) and ts>0 and game_day(ts)==game_day(time.time()))
    except (OSError,ValueError,OverflowError):
        return True


def mark(uid,processed_at):
    """Write only after returning to the world, using the original action time."""
    path=_path(uid)
    if path is None:return
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_text(path,json.dumps({'processed_at':processed_at}))
    except OSError:
        pass  # A missed optimization must not abort login.
