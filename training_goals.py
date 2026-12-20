"""Manual-checked training goals and daily stamina planning.

Material stock and weekly attempts lack reliable vision templates here, so the
page keeps them as explicit manual entries and persists them inside folder.
Planning only reuses the current stamina budget and never refills stamina.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ComboBox, SpinBox

from config_store import atomic_write_text
from daily_vision import GROUPS, ALL_NAMES, target_label, training_unit
from panel_kit import Button, caption, label, layout, rule, scroll, surface, toggle


FILE='training_goals.json'
MANUAL_HINT=('无法从画面可靠读取材料库存和每周剩余次数，请手动核对游戏内数值后录入。'
             '实际确认消耗后才扣次数，完成后须再次核对库存才会继续规划。'
             '默认关闭，不改变原开关；材料足够或次数用尽即停止，永远不补充体力。')
OPTIONS=tuple((f'{group} · {target_label(name)}',group,name)
              for group,names in GROUPS.items() for name in names)


@dataclass
class TrainingGoal:
    group: str
    name: str
    target: int=0
    actual: int=0
    drop: int=1
    remaining: int=0
    enabled: bool=True

    def __post_init__(self):
        if self.group not in GROUPS or self.name not in GROUPS[self.group]:
            raise ValueError('请选择有效的历练分类和副本')
        for title,value in (('目标库存',self.target),('实际库存',self.actual),
                            ('单份掉落保底',self.drop),('每周剩余次数',self.remaining)):
            if type(value) is not int or value<0:
                raise ValueError(f'{title}需为非负整数')
        if self.drop<1:
            raise ValueError('单份掉落保底需为正整数')
        if type(self.enabled) is not bool:
            raise ValueError('启用状态需为布尔值')

    @property
    def gap(self):
        return max(0,self.target-self.actual)

    @property
    def unit(self):
        return training_unit(self.group)

    @property
    def runs_needed(self):
        return (self.gap+self.drop-1)//self.drop if self.gap else 0

    @property
    def label(self):
        return target_label(self.name)


Goal=TrainingGoal


class TrainingGoals:
    """Plan one configured dungeon at a time from manually verified stock."""
    def __init__(self,panel,folder:Path):
        self.panel=panel
        self.folder=Path(folder) if folder is not None else None
        self.enabled=False
        self.goals=[]
        self.needs_recheck=False
        self.last_spent=0
        self._active=None
        self._page=None
        self.load()

    @property
    def path(self):
        return self.folder/FILE if self.folder is not None else None

    @property
    def page(self):
        if self._page is None:self._build()
        return self._page

    def load(self):
        self.enabled=False
        self.goals=[]
        self.needs_recheck=False
        self.last_spent=0
        self._active=None
        path=self.path
        if path is None or not path.is_file():return
        try:
            data=json.loads(path.read_text(encoding='utf8'))
        except (OSError,ValueError,UnicodeError):
            return
        if not isinstance(data,dict):return
        if type(data.get('enabled')) is bool:self.enabled=data['enabled']
        if type(data.get('needs_recheck')) is bool:self.needs_recheck=data['needs_recheck']
        spent=data.get('last_spent',0)
        if type(spent) is int and spent>=0:self.last_spent=spent
        rows=data.get('goals',[])
        if isinstance(rows,list):
            for row in rows:
                if not isinstance(row,dict):continue
                try:
                    goal=TrainingGoal(group=row.get('group'),name=row.get('name'),
                                      target=row.get('target',0),actual=row.get('actual',0),
                                      drop=row.get('drop',1),remaining=row.get('remaining',0),
                                      enabled=row.get('enabled',True))
                except (ValueError,TypeError):
                    continue
                self.goals.append(goal)
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()

    def save(self):
        path=self.path
        if path is None:return False
        data={'enabled':self.enabled,'needs_recheck':self.needs_recheck,
              'last_spent':self.last_spent,
              'goals':[{'group':g.group,'name':g.name,'target':g.target,'actual':g.actual,
                        'drop':g.drop,'remaining':g.remaining,'enabled':g.enabled}
                       for g in self.goals]}
        try:
            self.folder.mkdir(parents=True,exist_ok=True)
            atomic_write_text(path,json.dumps(data,ensure_ascii=False,indent=2))
        except (OSError,TypeError,ValueError):
            return False
        return True

    def add_goal(self,group,name=None,target=0,actual=0,drop=1,remaining=0,enabled=True):
        if name is None:
            if group not in ALL_NAMES:raise ValueError('请选择有效的历练副本')
            name=group
            group=next(g for g,names in GROUPS.items() if name in names)
        goal=TrainingGoal(group,name,target,actual,drop,remaining,enabled)
        self.goals.append(goal)
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()
        return goal

    def update_goal(self,index,**changes):
        if not 0<=index<len(self.goals):raise IndexError('培养目标不存在')
        goal=replace(self.goals[index],**changes)
        self.goals[index]=goal
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()
        return goal

    def remove_goal(self,index):
        if not 0<=index<len(self.goals):raise IndexError('培养目标不存在')
        del self.goals[index]
        if self._active is not None:
            if self._active==index:self._active=None
            elif self._active>index:self._active-=1
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()

    def summary(self):
        if not self.enabled:
            return '培养目标未启用 · 保持原每日任务设置'
        if self.needs_recheck:
            return (f'上次已确认消耗 {self.last_spent} 点 · 请再次核对游戏内库存和每周次数，'
                    '更新后点击「已核对库存」再规划')
        for goal in self.goals:
            if goal.enabled and goal.gap and goal.remaining:
                return (f'下一目标：{goal.label} · 缺口 {goal.gap} · 每份保底 {goal.drop}'
                        f' → 需 {goal.runs_needed} 份 / {goal.runs_needed*goal.unit} 点'
                        f' · 每周剩余 {goal.remaining} 次 · 每份 {goal.unit} 点')
        active=[g for g in self.goals if g.enabled]
        if not active:
            return '未设置启用的培养目标 · 将跳过历练（不补充体力）'
        if any(g.gap for g in active):
            return '每周剩余次数已用尽 · 将跳过历练（不补充体力）'
        return '所有培养目标材料已满足 · 将跳过历练（不补充体力）'

    def apply(self,plan):
        if not self.enabled:
            self._active=None
            return replace(plan)
        if self.needs_recheck:
            self._active=None
            return replace(plan,budget=0)
        budget=plan.budget
        for index,goal in enumerate(self.goals):
            if not goal.enabled or not goal.gap or not goal.remaining:continue
            unit=goal.unit
            if budget<unit:continue
            runs=min(goal.runs_needed,goal.remaining,budget//unit)
            if goal.group=='重案回顾':runs=min(runs,3)
            if runs<1:continue
            self._active=index
            return replace(plan,group=goal.group,name=goal.name,budget=runs*unit)
        self._active=None
        return replace(plan,budget=0)

    def finish(self,spent:int):
        if type(spent) is not int or spent<0:
            raise ValueError('已确认消耗需为非负整数')
        if not spent:return
        if self.needs_recheck:
            raise RuntimeError('上次消耗尚未核对库存，未重复扣除')
        if self._active is None or not 0<=self._active<len(self.goals):
            raise RuntimeError('没有已应用的培养目标计划，未扣除次数')
        goal=self.goals[self._active]
        if spent%goal.unit:
            raise ValueError(f'已确认消耗需为 {goal.unit} 的整数倍，请核对')
        runs=spent//goal.unit
        self.goals[self._active]=replace(goal,remaining=max(0,goal.remaining-runs))
        self.last_spent=spent
        self.needs_recheck=True
        self._active=None
        self.save()
        if self._page is not None:
            self._rebuild_goals()
            self._refresh()

    def confirm_inventory(self):
        self.needs_recheck=False
        self.save()
        self._refresh()

    def _set_enabled(self,checked):
        self.enabled=bool(checked)
        self.save()
        self._refresh()

    def _add_clicked(self,*_):
        used={(g.group,g.name) for g in self.goals}
        _,group,name=next((o for o in OPTIONS if (o[1],o[2]) not in used),OPTIONS[0])
        self.add_goal(group,name)

    def _confirm_clicked(self,*_):
        self.confirm_inventory()

    def _change_goal(self,index,**changes):
        if not 0<=index<len(self.goals):return
        try:
            goal=replace(self.goals[index],**changes)
        except ValueError:
            return
        self.goals[index]=goal
        self.save()
        self._refresh()

    def _choose_dungeon(self,index,combo):
        data=combo.currentData()
        if not data:return
        group,name=data
        self._change_goal(index,group=group,name=name)

    def _change_value(self,index,field,value):
        self._change_goal(index,**{field:int(value)})

    def _build(self):
        self._page=scroll()
        body=layout(self._page.widget(),margins=(22,19,22,24),gap=14)
        body.setAlignment(Qt.AlignTop)
        body.addWidget(label('培养目标',22,True))
        top=surface('inset')
        body.addWidget(top)
        box=layout(top,margins=(14,12,14,12),gap=10)
        row=layout(None,True,gap=10)
        box.addLayout(row)
        self.enable=toggle(self.enabled,'启用培养目标')
        self.enable.checkedChanged.connect(self._set_enabled)
        row.addWidget(self.enable)
        texts=layout(None,gap=2)
        row.addLayout(texts,1)
        texts.addWidget(label('按培养目标规划历练',14,True))
        texts.addWidget(caption('默认关闭。启用后仅在材料有缺口时选择副本并降低本次预算；材料足够、每周次数用尽或待核对库存时跳过历练，不补充体力。'))
        rule(box)
        self.hint_label=label(MANUAL_HINT,13,True,ink='danger',wrap=True)
        box.addWidget(self.hint_label)
        status=layout(None,True,gap=10)
        box.addLayout(status)
        self.summary_label=label('',13,True,wrap=True)
        status.addWidget(self.summary_label,1)
        self.needs_button=Button('secondary','已核对库存',None,self._confirm_clicked,32)
        status.addWidget(self.needs_button)
        head=layout(None,True,gap=10)
        body.addLayout(head)
        head.addWidget(label('副本目标与库存',15,True))
        head.addStretch()
        self.add_button=Button('secondary','添加副本目标',None,self._add_clicked,32)
        head.addWidget(self.add_button)
        self.goals_box=surface('inset')
        body.addWidget(self.goals_box)
        self.goals_layout=layout(self.goals_box,margins=(12,10,12,10),gap=8)
        self._rebuild_goals()
        self._refresh()

    def _refresh(self):
        if self._page is None:return
        self.summary_label.setText(self.summary())
        self.needs_button.setEnabled(bool(self.needs_recheck))

    def _clear_goals(self):
        while self.goals_layout.count():
            item=self.goals_layout.takeAt(0)
            widget=item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_goals(self):
        if self._page is None:return
        self._clear_goals()
        if not self.goals:
            self.goals_layout.addWidget(caption('尚无培养目标，点击「添加副本目标」选择副本并手动录入目标库存、实际库存、单份掉落保底和每周剩余次数。'))
            return
        for index,goal in enumerate(self.goals):
            if index:rule(self.goals_layout)
            self.goals_layout.addWidget(self._goal_widget(index,goal))

    def _goal_widget(self,index,goal):
        widget=QWidget()
        box=layout(widget,gap=8)
        top=layout(None,True,gap=8)
        box.addLayout(top)
        combo=ComboBox()
        combo.setFixedWidth(300)
        selected=0
        for i,(title,group,name) in enumerate(OPTIONS):
            combo.addItem(title,userData=(group,name))
            if (group,name)==(goal.group,goal.name):selected=i
        combo.setCurrentIndex(selected)
        combo.currentIndexChanged.connect(lambda _=0,i=index,c=combo:self._choose_dungeon(i,c))
        top.addWidget(combo,1)
        remove=Button('small','移除',None,lambda *_,i=index:self.remove_goal(i),30)
        remove.setFixedWidth(64)
        top.addWidget(remove)
        bottom=layout(None,True,gap=10)
        box.addLayout(bottom)
        for title,field,value,lo,hi in (
                ('目标库存','target',goal.target,0,99999),
                ('实际库存','actual',goal.actual,0,99999),
                ('单份掉落保底','drop',goal.drop,1,9999),
                ('每周剩余次数','remaining',goal.remaining,0,999)):
            cell=layout(None,gap=2)
            cell.addWidget(caption(title))
            spin=SpinBox()
            spin.setRange(lo,hi)
            spin.setValue(value)
            spin.setFixedWidth(104)
            spin.valueChanged.connect(lambda v,i=index,f=field:self._change_value(i,f,v))
            cell.addWidget(spin)
            bottom.addLayout(cell)
        bottom.addStretch()
        return widget
