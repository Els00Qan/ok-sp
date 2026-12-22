"""小月卡「本游戏日是否已处理」台账。

作者本机没有月卡，月卡页面的识别与点击路径均为代码层理论推测，未做实机验证；
真实账号下的行为请由作者确认后修正，本模块只负责记账，不参与画面识别。

账号维度：
    * 配置 monthly_prompt 是全局单值，对所有账号统一生效（设置页已写明）。
    * 台账按账号隔离设计：下面所有接口都带 uid 参数，默认 'default' 单账号槽位。
      多账号接入时把 uid 换成 accounts.json 中的 10 位 UID，并把 PATH 改成
      runtime/automation/accounts/<UID>/monthly.json 分桶即可，调用方无需改动。
    * 本轮只解决单账号：调用方一律使用默认槽位。
"""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

from config_store import atomic_write_text
from project_paths import ROOT

PATH=ROOT/'runtime'/'automation'/'monthly.json'
DEFAULT_ACCOUNT='default'
DAY_START_HOUR=4  # 游戏日每天 04:00 刷新


def game_day(ts):
    """游戏日序号：按本地时间每天 04:00 刷新，同一游戏日内返回同一个日期。"""
    return (datetime.fromtimestamp(ts)-timedelta(hours=DAY_START_HOUR)).date()


def _load():
    try:
        data=json.loads(PATH.read_text(encoding='utf8'))
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError,UnicodeError):
        return {}  # 文件不存在或损坏时，一律视为尚未处理


def needs_check(uid=DEFAULT_ACCOUNT):
    """今日是否还需要检查月卡。开关关闭时调用方不应进入此函数。"""
    rows=_load().get('accounts',{})
    row=rows.get(uid) if isinstance(rows,dict) else None
    ts=row.get('processed_at') if isinstance(row,dict) else None
    if not isinstance(ts,(int,float)) or ts<=0:
        return True
    try:
        return game_day(ts)!=game_day(time.time())
    except (OverflowError,ValueError,OSError):
        return True


def mark(uid=DEFAULT_ACCOUNT):
    """确认月卡领取成功后调用；写入当前时间，同一游戏日内不再重复处理。"""
    data=_load()
    accounts=data.get('accounts')
    if not isinstance(accounts,dict):
        accounts={}
    accounts[uid]={'processed_at':time.time()}
    data['accounts']=accounts
    try:
        PATH.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_text(PATH,json.dumps(data,ensure_ascii=False,sort_keys=True))
    except OSError:
        pass  # 记账失败不影响任务本身，下次会再处理一次
