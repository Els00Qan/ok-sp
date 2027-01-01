"""Write-ahead resource accounting for one queue run, stored with its progress."""
import re
from threading import RLock

RESOURCES={'energy':'精力','leisure':'空闲行程','item':'绿色消耗品'}
ALLOWED={'daily':set(RESOURCES),'hotel':{'energy'},'coffee':{'leisure'},'vine':{'leisure'},'bounty':set()}
STAGES={'training':'历练','estate':'派遣','gifts':'活跃奖励','pass':'侦探行令',
        'stages':'阶段计划','coffee':'峰值营业','item':'消耗品'}
ROUND=re.compile(r'完成第([1-9][0-9]*)局')
COFFEE_ROUND=re.compile(r'第([1-9][0-9]*)局营业(完成|失败)')
COFFEE_FAILURE_REVIEW='上局营业失败，未重复开局。请手动处理结算，再到「计划任务 → 运行与恢复」核对后跳过当前项。'
COFFEE_LEGACY_REVIEW='旧咖啡记录只有局数，无法确认末局结果。请手动核对后跳过当前项，未重复开局。'
GIFT_PENDING='同谋赠礼待核对'
GIFT_SKIPPED='已跳过剩余赠礼'
GIFT_RECEIPT='已核实同谋赠礼'
GIFT_REVIEW='同谋赠礼未确认，未重复赠送。请先核对游戏，再到「资源与账单」跳过本轮剩余赠礼。'
VINE_LOSS_STEP='红藤失败结算待核对'
VINE_LOSS_REVIEW='红藤失败奖励已保留。请手动处理结算，再到「计划任务 → 运行与恢复」核对后跳过当前项。'
BY_BALANCE='balance'  # A cap policy, never a debit or a receipt.


def amounts(values,task,*,caps=False):
    if not isinstance(values,dict) or not values.keys()<=ALLOWED[task]:raise ValueError
    for resource,n in values.items():
        leisure=resource=='leisure' and task in ('coffee','vine')
        if caps and (leisure or (task=='daily' and resource=='energy')) and n==BY_BALANCE:continue
        if type(n)!=int or n<0 or (not leisure and n>10000):raise ValueError
    return dict(values)


def exceeds(total,cap):
    return cap!=BY_BALANCE and total>cap


def options(values,task):
    if values=={}:return {}
    if task not in ('vine','coffee') or not isinstance(values,dict):raise ValueError
    rounds,mode=values['rounds'],values['mode']
    if mode not in (('peak','daily') if task=='coffee' else ('repeat','advance')):raise ValueError
    if task=='coffee' and rounds is None:
        reserve=values.get('reserve')
        if type(reserve)!=int or reserve<0:raise ValueError
        return dict(rounds=None,mode=mode,reserve=reserve)
    if task=='vine' and rounds is None:return dict(rounds=None,mode=mode)
    if type(rounds)!=int or rounds<1 or (task=='vine' and rounds>99):raise ValueError
    return dict(rounds=rounds,mode=mode)


def coffee_step(number,failed=False):
    return f'第{number}局营业'+('失败' if failed else '完成')


def completed_rounds(row):
    # The cap counts attempts. Old coffee checkpoints included failed games.
    return max((int(m[1]) for s in row['steps']
                if (m:=ROUND.fullmatch(s) or COFFEE_ROUND.fullmatch(s))),default=0)


def coffee_review(row):
    if not row:return ''
    n=completed_rounds(row)
    if not n:return ''
    if coffee_step(n,True) in row['steps']:return COFFEE_FAILURE_REVIEW
    if n==row.get('options',{}).get('rounds') and coffee_step(n) not in row['steps']:
        return COFFEE_LEGACY_REVIEW
    return ''


class Accounts:
    def __init__(self,journal):
        self.journal=journal
        self.lock=RLock()
        self.reset()

    def reset(self):
        self.rows={}
        self.pending=None
        self.current=None

    def load(self,data,active):
        if not isinstance(data,dict):raise ValueError
        if data and not {'rows','pending'}<=data.keys():raise ValueError
        rows=data.get('rows',{})
        if not isinstance(rows,dict) or not rows.keys()<=ALLOWED.keys():raise ValueError
        for key,row in rows.items():
            if not isinstance(row,dict):raise ValueError
            spent=amounts(row['spent'],key)
            caps=amounts(row['caps'],key,caps=True)
            steps=row['steps']
            if any(exceeds(n,caps.get(k,0)) for k,n in spent.items()):raise ValueError
            if (not isinstance(steps,list) or len(steps)>300 or
                    any(not isinstance(s,str) or not 0<len(s)<=80 for s in steps)):raise ValueError
            if key!='coffee' and any(COFFEE_ROUND.fullmatch(s) for s in steps):raise ValueError
            self.rows[key]=dict(spent=spent,caps=caps,steps=steps,options=options(row.get('options',{}),key))
        entry=data.get('pending')
        if entry is not None:
            if not isinstance(entry,list) or len(entry)!=3 or entry[0]!=active or active not in rows:raise ValueError
            key,resource,n=entry
            self.check(key,resource,n)
            self.pending=tuple(entry)

    def check(self,key,resource,n):
        row=self.rows[key]
        limit=row.get('options',{}).get('rounds')
        if limit is not None and completed_rounds(row)>=limit:
            raise ValueError('已达到本项局数上限，未重复领取')
        if (resource not in ALLOWED[key] or type(n)!=int or n<=0 or
                exceeds(row['spent'].get(resource,0)+n,row['caps'].get(resource,0))):
            raise ValueError('资源类型或金额超出本项上限')

    def snapshot(self):
        return dict(rows=self.rows,pending=self.pending)

    @property
    def vine_loss_pending(self):
        with self.lock:
            return (self.journal.active=='vine'
                    and VINE_LOSS_STEP in self.rows.get('vine',{}).get('steps',()))

    @property
    def coffee_review(self):
        with self.lock:
            return coffee_review(self.rows.get('coffee')) if self.journal.active=='coffee' else ''

    @property
    def gift_review(self):
        with self.lock:
            if self.journal.active=='daily' and GIFT_PENDING in self.rows.get('daily',{}).get('steps',()):
                return GIFT_REVIEW
            return ''

    def skip_remaining_gifts(self):
        with self.lock:
            if self.current or self.pending or self.journal.blocked or not self.gift_review:
                raise ValueError('同谋赠礼核对状态已变化')
            steps=self.rows['daily']['steps']
            idx=steps.index(GIFT_PENDING)
            steps[idx]=GIFT_SKIPPED
            try:self.journal.save()
            except (ValueError,OSError):
                steps[idx]=GIFT_PENDING
                raise

    def open(self,key,caps,settings=None):
        with self.lock:
            if self.journal.active!=key or self.pending:raise ValueError('请先核对上次消费')
            if self.vine_loss_pending:raise ValueError(VINE_LOSS_REVIEW)
            if self.gift_review:raise ValueError(GIFT_REVIEW)
            # Only the first dispatch authorizes spending. Resuming an open
            # task keeps the historical caps for reporting, never for payment.
            resumed=key in self.rows
            recorded=amounts(caps,key,caps=True)
            # Dispatch can be interrupted before the first ledger is opened.
            # Preserve the original cap for audit only. The live TaskLedger
            # below still receives the current (zero) spending permissions.
            marker=getattr(self.journal,'single_daily',None)
            if key=='daily' and marker and not resumed and not any(recorded.values()):
                recorded['energy']=marker['budget']
            row=self.rows.setdefault(key,dict(caps=recorded,spent={},steps=[]))
            if not row.get('options'):row['options']=options(settings or {},key)
            self.current=TaskLedger(self,key,row,{} if resumed else caps)
            self.journal.save()
            return self.current

    def settle(self,charged):
        with self.lock:
            if not self.pending:raise ValueError('没有待核对的账单')
            key,resource,n=self.pending
            row=self.rows[key]
            old=row['spent'].copy()
            # One confirmed bill settles one game, regardless of the number of shares.
            previous_steps=row['steps']
            if charged:
                if key in ('coffee','vine'):
                    number=completed_rounds(row)+1
                    # Bound journal size, not the number of verified purchases.
                    step=coffee_step(number) if key=='coffee' else f'完成第{number}局'
                    row['steps']=previous_steps[-299:]+[step]
                row['spent'][resource]=old.get(resource,0)+n
            entry,self.pending=self.pending,None
            try:self.journal.save()
            except (ValueError,OSError):
                row['spent']=old
                row['steps']=previous_steps
                self.pending=entry
                self.journal.blocked=True
                raise

    def report(self,titles,*,translate=None):
        tr=translate or (lambda s:s)
        with self.lock:
            totals={k:0 for k in RESOURCES}
            rows=[]
            for key,row in self.rows.items():
                costs=[]
                for resource,cap in row['caps'].items():
                    n=row['spent'].get(resource,0)
                    totals[resource]+=n
                    label=tr('按余额') if cap==BY_BALANCE else cap
                    costs.append(f'{tr(RESOURCES[resource])} {n}/{label}')
                step=row['steps'][-1] if row['steps'] else ''
                step_label=STAGES.get(step,step)
                rows.append(' · '.join(filter(None,[titles[key],*costs,tr(step_label) if step_label else ''])))
            if not rows:return ''
            j=self.journal
            title='本轮已核实' if self.pending or j.pending or j.active or j.blocked else '上轮已核实（无待执行项）'
            rows.insert(0,tr(title)+'   '+'   '.join(f'{tr(RESOURCES[k])} {n}' for k,n in totals.items()))
            if self.pending:
                k,res,n=self.pending
                if translate:
                    rows.append(f"{tr('待核对')} · {titles[k]} · {tr(RESOURCES[res])} {n} · {tr('未计入已核实消耗')}")
                else:
                    rows.append(f'待核对 · {titles[k]} · {RESOURCES[res]} {n}，未计入已核实消耗')
            return '\n'.join(rows)


class TaskLedger:
    def __init__(self,book,key,row,caps):
        self.book,self.key,self.row=book,key,row
        self.caps=amounts(caps,key,caps=True)
        # One live attempt only. Restoring a checkpoint never authorizes
        # discarding a result which may belong to another game.
        self.unpaid_vine_loss=None
        self.unpaid_coffee=None
        self.coffee_start=completed_rounds(row) if key=='coffee' else 0

    def can_skip_coffee(self,message):
        with self.book.lock:
            return (self.key=='coffee' and self.book.current is self and self.book.journal.active=='coffee'
                    and not self.book.pending and not self.book.journal.blocked
                    and self.coffee_start<self.rounds==self.row['options'].get('rounds')
                    and self.unpaid_coffee==(self.rounds,message)
                    and not self.row['caps'].get('leisure') and not self.spent('leisure'))

    def can_exit_vine_loss(self,message):
        with self.book.lock:
            return (self.key=='vine' and self.book.current is self
                    and self.book.vine_loss_pending and not self.book.pending and not self.book.journal.blocked
                    and self.rounds>0 and self.unpaid_vine_loss==(self.rounds,message)
                    and not self.row['caps'].get('leisure') and not self.spent('leisure'))

    @property
    def rounds(self):
        with self.book.lock:
            return completed_rounds(self.row)

    @property
    def coffee_review(self):
        with self.book.lock:
            return coffee_review(self.row) if self.key=='coffee' else ''

    @property
    def coffee_failures(self):
        with self.book.lock:
            return sum(1 for s in self.row['steps'] if (m:=COFFEE_ROUND.fullmatch(s)) and m[2]=='失败')

    @property
    def settings(self):
        with self.book.lock:return self.row['options'].copy()

    @property
    def stay_started(self):
        with self.book.lock:
            return any(s=='已发起旅馆入住' or s.startswith('已确认旅馆第 ') for s in self.row['steps'])

    def completed(self,step):
        with self.book.lock:return step in self.row['steps']

    @property
    def pending(self):
        with self.book.lock:
            p=self.book.pending
            return p[1:] if p else None

    def spent(self,resource):
        with self.book.lock:return self.row['spent'].get(resource,0)

    def _check(self):
        if self.book.current is not self or self.book.journal.blocked or self.book.journal.active!=self.key:
            raise RuntimeError('本次队列已停止或账本不可写')

    def _save(self):
        try:self.book.journal.save()
        except (ValueError,OSError) as exc:
            self.book.journal.blocked=True
            raise RuntimeError('无法保存任务进度，停止操作') from exc

    def checkpoint(self,step,*,vine_loss=False):
        with self.book.lock:
            self._check()
            if not isinstance(step,str) or not 0<len(step)<=80:
                raise RuntimeError('无效的进度记录')
            if vine_loss and (self.key!='vine' or not ROUND.fullmatch(step)):
                raise RuntimeError('无效的进度记录')
            coffee=COFFEE_ROUND.fullmatch(step)
            if coffee and self.key!='coffee':raise RuntimeError('无效的进度记录')
            steps=self.row['steps']
            if step in steps:
                if not vine_loss or VINE_LOSS_STEP in steps:return
                # An interrupted game can already have its round counted.
                # Keep that round beside the new hold, even at the history cap.
                steps.remove(step)
            # Persist the held result in the same write as the round count.
            # A crash between two writes would turn a loss into "limit reached".
            additions=[step]
            if vine_loss and VINE_LOSS_STEP not in steps:additions.append(VINE_LOSS_STEP)
            if len(self.row['steps'])+len(additions)>300:
                if self.key not in ('coffee','vine') or not (ROUND.fullmatch(step) or coffee):
                    raise RuntimeError('无效的进度记录')
                self.row['steps']=self.row['steps'][-(300-len(additions)):]
            self.row['steps'].extend(additions)
            self._save()

    @property
    def confirmed_gifts(self):
        with self.book.lock:
            return sum(step.startswith(GIFT_RECEIPT+' ') for step in self.row['steps'])

    def begin_gift(self):
        with self.book.lock:
            self._check()
            if (self.key!='daily' or self.book.pending or self.book.gift_review
                    or self.completed(GIFT_SKIPPED) or self.completed('companion_gift')):
                raise RuntimeError('同谋赠礼核对状态已变化')
            self.checkpoint(GIFT_PENDING)

    def confirm_gift(self):
        with self.book.lock:
            self._check()
            if self.key!='daily' or not self.book.gift_review:
                raise RuntimeError('同谋赠礼核对状态已变化')
            steps=self.row['steps']
            idx=steps.index(GIFT_PENDING)
            steps[idx]=f'{GIFT_RECEIPT} {self.confirmed_gifts+1}'
            try:self._save()
            except RuntimeError:
                steps[idx]=GIFT_PENDING
                raise

    def confirm_vine_retry(self):
        """Clear the hold only after this running task has seen a new game."""
        with self.book.lock:
            self._check()
            if not self.book.vine_loss_pending:return
            self.row['steps'].remove(VINE_LOSS_STEP)
            self._save()

    def reserve(self,resource,amount):
        with self.book.lock:
            self._check()
            if self.book.pending:raise RuntimeError('已有待核对消费，不重复领取')
            try:self.book.check(self.key,resource,amount)
            except ValueError as exc:raise RuntimeError(str(exc)) from exc
            if exceeds(self.spent(resource)+amount,self.caps.get(resource,0)):
                raise RuntimeError('本轮不允许继续消费')
            self.book.pending=(self.key,resource,amount)
            self._save()

    def commit(self,resource,amount):
        with self.book.lock:
            self._check()
            if self.book.pending!=(self.key,resource,amount) or type(amount)!=int:
                raise RuntimeError('账单和预扣不一致，请核对')
            try:self.book.settle(True)
            except (ValueError,OSError) as exc:raise RuntimeError('确认结果未能保存，请核对账单') from exc
