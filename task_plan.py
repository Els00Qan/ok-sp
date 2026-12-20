"""Local task queue. Persist a dispatch before sending any game input."""
from datetime import datetime
import argparse
import json
import re

from config_store import atomic_write_text

TASKS={'daily':'每日任务','coffee':'咖啡工坊','hotel':'希尔伯特旅馆','vine':'红藤秘弈'}
MODES=('不启用','每天','每周','仅一次')


def due(mode, anchor, now, last):
    """Local wall clock. Never catch up a missed slot or repeat after clock rollback."""
    if mode not in MODES[1:] or now < anchor:return False
    if mode=='仅一次' and now.date()!=anchor.date():return False
    if mode=='每周' and now.weekday()!=anchor.weekday():return False
    minute=now.replace(second=0,microsecond=0)
    return minute.time()==anchor.time() and minute.isoformat()>last


def success(task,text):
    if task=='daily':return text.startswith(('日常结束 ·','已进入大世界 · 任务完成'))
    if task=='hotel':return '已退房并返回大世界' in text
    if task=='coffee':return bool(re.match(r'已(?:完成|核对) [1-9]\d* 局',text))
    return task=='vine' and text.startswith(('已达到开局次数','没有后续已解锁角色')) and '失败' not in text


class Arguments(argparse.ArgumentParser):
    def error(self,message):
        raise ValueError(message)


def command(args):
    if not any(s.split('=')[0] in ('--task','--budget','--daily','--coffee') or s.startswith('--coffee-') for s in args):
        return
    parser=Arguments(add_help=False,allow_abbrev=False)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--task',choices=(*TASKS,'queue'))
    for key in ('daily','coffee'):group.add_argument('--'+key,dest='task',action='store_const',const=key)
    parser.add_argument('--budget',type=int)
    parser.add_argument('--coffee-rounds',type=int)
    parser.add_argument('--coffee-mode',choices=('peak','daily'))
    parser.add_argument('--coffee-budget',type=int)
    parser.add_argument('--coffee-claim',action='store_true')
    a=parser.parse_args(args)
    if a.task!='coffee' and any(s.startswith('--coffee-') for s in args):raise ValueError('咖啡参数只适用于咖啡任务')
    if a.coffee_budget is not None and a.budget is not None:raise ValueError('只能指定一个预算')
    if a.coffee_rounds is not None and not 1<=a.coffee_rounds<=15:raise ValueError('咖啡局数应为 1 到 15')
    a.budget=a.budget if a.budget is not None else (a.coffee_budget or 0)
    if not 0<=a.budget<=300 or (a.task=='queue' and a.budget) or (a.task=='vine' and a.budget%5) or (a.task=='coffee' and a.budget==1):
        raise ValueError('任务预算无效，队列不能指定共用预算')
    if a.coffee_claim and not a.budget:raise ValueError('领取须指定预算')
    if a.task=='hotel' and (a.budget>240 or a.budget%60):raise ValueError('旅馆预算需为 60 的倍数，最多 240')
    if a.task=='daily' and (a.budget>210 or a.budget%30):raise ValueError('历练预算需为 30 的倍数，最多 210 点')
    return a


class Journal:
    def __init__(self,folder):
        self.path=folder/'queue.json'
        self.order=['daily']
        self.mode=MODES[0]
        self.anchor=datetime.now().replace(second=0,microsecond=0)
        self.last=''
        self.pending=[]
        self.active=''
        self.paid=False
        self.blocked=False
        try:
            raw=json.loads(self.path.read_text(encoding='utf8'))
            order,pending,active=raw['order'],raw['pending'],raw['active']
            if not order or type(order)!=list or type(pending)!=list:raise ValueError
            for items in (order,pending):
                if any(key not in TASKS for key in items) or len(set(items))!=len(items):raise ValueError
            if active and (not pending or pending[0]!=active):raise ValueError
            if raw['mode'] not in MODES or type(raw['paid'])!=bool or type(raw['last'])!=str:raise ValueError
            anchor=datetime.fromisoformat(raw['anchor'])
            if anchor.tzinfo or anchor.second or anchor.microsecond:raise ValueError
            if raw['last']:datetime.fromisoformat(raw['last'])
            self.order,self.pending,self.active=order,pending,active
            self.mode,self.anchor,self.last,self.paid=raw['mode'],anchor,raw['last'],raw['paid']
        except FileNotFoundError:pass
        except (ValueError,TypeError,OSError,KeyError):
            self.blocked=True

    def save(self):
        if self.blocked:raise OSError('队列记录损坏或无法访问，请核对 queue.json')
        self.path.parent.mkdir(exist_ok=True,parents=True)
        data=dict(order=self.order,mode=self.mode,anchor=self.anchor.isoformat(),
                  last=self.last,paid=self.paid,pending=self.pending,active=self.active)
        atomic_write_text(self.path,json.dumps(data,ensure_ascii=False,indent=2))

    def scheduled(self,now):
        if self.blocked or not due(self.mode,self.anchor,now,self.last):return False
        self.last=now.replace(second=0,microsecond=0).isoformat()
        self.save()
        return True

    def begin(self):
        if self.active or self.pending:raise ValueError('已有未完成的队列')
        self.pending=self.order.copy()
        self.save()

    def dispatch(self):
        if self.active or not self.pending:raise ValueError('需先核对未完成的任务')
        self.active=self.pending[0]
        self.save()
        return self.active

    def advance(self):
        if not self.active or self.active!=self.pending[0]:raise ValueError('队列顺序不一致')
        self.pending.pop(0)
        self.active=''
        self.save()
