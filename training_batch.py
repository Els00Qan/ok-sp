"""One daily run. The worker only sees a frozen snapshot of the user's targets."""
from dataclasses import dataclass, field

WEEKLY='重案回顾'


@dataclass(frozen=True)
class Need:
    index:int
    group:str
    name:str
    unit:int
    item:str
    gap:int
    drop:int
    remaining:int
    actual:int=0

    def runs(self,gain=0,used=0):
        # Actual drops can shorten a stop, never extend its original allowance.
        planned=min(self.remaining,(self.gap+self.drop-1)//self.drop)
        return max(0,min(planned-used,(self.gap-gain+self.drop-1)//self.drop))


@dataclass(frozen=True)
class TrainingBatch:
    needs:tuple[Need,...]
    limit:int
    auto_scan:bool=False
    account_uid:str=field(default='',repr=False)
    refresh_weekly:bool=False

    @property
    def names(self):
        return tuple(dict.fromkeys(n.name for n in self.needs))

    def targets(self,name):
        return tuple(n for n in self.needs if n.name==name)

    @property
    def weekly(self):
        return min((n.remaining for n in self.needs if n.group==WEEKLY),default=0)

    @classmethod
    def build(cls,rows,budget):
        needs=tuple(Need(i,g.group,g.name,g.unit,g.item,g.gap,g.drop,g.remaining,g.actual)
                    for i,g in rows if g.gap and g.remaining and g.unit<=budget)
        draft=cls(needs,budget)
        # A receipt for a dungeon covers every material tier on its card.
        # Both weekly bosses draw from the same pool.
        weekly=draft.weekly
        total=0
        for name in draft.names:
            targets=draft.targets(name)
            runs=max(n.runs() for n in targets)
            if targets[0].group==WEEKLY:
                runs=min(runs,weekly)
                weekly-=runs
            total+=runs*targets[0].unit
        return cls(needs,min(total,budget))


class TrainingProgress:
    """Only confirmed receipts contribute. Never write estimates to actual inventory."""
    def __init__(self,batch):
        self.batch=batch
        self.claims={}
        self.gains={}
        self.weekly=batch.weekly
        self.exhausted=False
        self.unknown=0
        self.unknown_weekly=0
        self.quota_checked=False
        self.before=None
        self.after={}
        self.drops={}
        self.estimated=set()

    @property
    def items(self):
        return {n.item for n in self.batch.needs if n.item}

    def runs(self,n,used):
        gain=self.gains.get(n.index,0)
        if self.before is not None and n.item:
            # Missing materials may be off-screen. Never assume zero.
            if n.item not in self.before:return 0
            gain+=max(0,self.before[n.item]-n.actual)
        return n.runs(gain,used)

    def allowance(self,name,available):
        targets=self.batch.targets(name)
        first=targets[0]
        used=self.claims.get(name,0)
        runs=max(self.runs(n,used) for n in targets)
        if first.group==WEEKLY:runs=min(runs,self.weekly)
        return min(runs,available//first.unit)*first.unit

    def record(self,name,runs,amounts,verified):
        targets=self.batch.targets(name)
        first=targets[0]
        if first.group==WEEKLY:
            self.weekly-=runs
            if not verified:self.unknown_weekly+=runs
        if not verified:
            self.unknown+=runs*first.unit
            return
        self.claims[name]=self.claims.get(name,0)+runs
        for item in {n.item for n in targets if n.item}:
            if item in amounts:self.drops[item]=self.drops.get(item,0)+amounts[item]
            else:self.estimated.add(item)
        for n in targets:
            gain=amounts.get(n.item,runs*n.drop) if n.item else runs*n.drop
            self.gains[n.index]=self.gains.get(n.index,0)+gain

    def reconcile(self):
        """Return the confirmed stock and whether manual review is still needed."""
        stock=dict(self.before or {})
        review=bool(self.unknown)
        parts=[]
        from silver_match import ITEMS
        checked=set()
        for n in self.batch.needs:
            if n.name not in self.claims:continue
            item=n.item
            if not item:
                review=True
                continue
            if item in checked:continue
            checked.add(item)
            count=self.drops.get(item,0)
            exact=item not in self.estimated
            text=ITEMS[item]
            if item in stock and item in self.after:
                delta=self.after[item]-stock[item]
                stock[item]=self.after[item]
                text+=f' 库存变化 {delta:+d}'
                if delta<=0 or (exact and delta!=count) or delta<count:
                    review=True
                    text+=' · 不一致'
            else:review=True
            if count:text+=f' · 结算识别 {count}'
            if not exact:text+=' · 部分结算未识别'
            parts.append(text)
        return stock,review,'、'.join(parts)

    def next_target(self,current,available):
        names=self.batch.names
        for name in names[names.index(current)+1:]:
            amount=self.allowance(name,available)
            if amount:return self.batch.targets(name)[0],amount
        return None

    def summary(self):
        parts=[f'{name} {runs} 份' for name,runs in self.claims.items()]
        if self.unknown:parts.append(f'接手未核实副本 {self.unknown} 点')
        return '、'.join(parts)
