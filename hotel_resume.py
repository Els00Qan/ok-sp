"""Recover a lost hotel exit without ever registering or checking out."""
import re
from hotel_setup import TIERS, ROMAN, names, level_info, tier_target
from hotel_route import PREFIX, floor_number
from vision import Seen

SEARCH_TIMEOUT=10.
PAUSE_LABEL=PREFIX+'找门超时 · 打开暂停菜单'


def pause_choice(v,img,floor):
    header=names(v,img,(18,25,337,250))
    if '暂停中' not in header or '进度' not in header:return
    progress=[s for s in header if re.fullmatch(r'[1-9][0-9]?/(?:8|12)',s)]
    if len(progress)!=1:return
    current,total=map(int,progress[0].split('/'))
    if current!=floor or current>=total:return
    # In a full header OCR pass the narrow I of IV can disappear.
    difficulty=names(v,img,(27,200,269,244),2.5)
    contexts=[(tier,i) for tier in TIERS for i in range(1,len(ROMAN))
              if tier+'难度'+ROMAN[i] in difficulty]
    if len(contexts)!=1:return
    rows=v.words(img,22,500,306,686,.84,2)
    hits=[(x,y) for t,x,y in rows if t=='保留进度' and 90<x<180 and abs(y-597)<12]
    if (len(hits)==1 and any(t=='继续' and y<555 for t,x,y in rows)
            and any(t in ('退出战斗','退出旅馆') and y>642 for t,x,y in rows)):
        return contexts[0],hits[0]


def renew(v,img,context):
    if level_info(v,img)!=context:return
    rows=v.words(img,705,590,1275,702,.9,1.5)
    if any(s in ('登记入住','配置阵容') for s,_,_ in rows):return
    hits=[(x,y) for s,x,y in rows if s=='续订客房' and 750<x<1240 and 610<y<685]
    if len(hits)==1:return hits[0]


class DoorRecovery:
    def __init__(self):
        self.used=set()
        self.phase=''
        self.last=None
        self.since=self.floor=None
        self.halted=False
        self.context=None
        self.until=self.deadline=0.

    def interrupt(self):
        self.last=None
        self.since=None

    def watch(self,floor,searching,now):
        if self.phase:return
        if not searching or not floor or self.floor!=floor:
            self.since=None
            self.last=None
        self.floor=floor
        if not searching or not floor:return
        if self.since is None:self.since=now
        if now-self.since<SEARCH_TIMEOUT:return
        if floor in self.used:return self.stop('本层已尝试恢复，仍未找到门，请手动过门')
        if self.last!=('pause',floor):
            self.last=('pause',floor)
            return Seen(PREFIX+'找门超时 · 再次核对选门目标')
        return Seen(PAUSE_LABEL,'menu')

    def stop(self,text):
        self.halted=True
        return Seen(PREFIX+text)

    def confirm(self,key,label,point):
        old=self.last
        self.last=(key,point)
        if not old or old[0]!=key or max(abs(x-y) for x,y in zip(point,old[1]))>6:
            return Seen(PREFIX+'核对'+label)
        return Seen(PREFIX+label,'click',tuple(2*n for n in point))

    def still_valid(self,v,img):
        """Do not reuse a cached menu hit after the mouse idle wait."""
        if not self.last or not self.context:return False
        key,previous=self.last
        if key=='save':
            choice=pause_choice(v,img,self.floor)
            if not choice or choice[0]!=self.context:return False
            point=choice[1]
        elif key=='tier':
            point=tier_target(v,img,self.context[0])
        elif key=='renew':
            point=renew(v,img,self.context)
        else:return False
        return bool(point and max(abs(x-y) for x,y in zip(point,previous))<=6)

    def record(self,now):
        key=self.last[0]
        if key=='pause':
            self.used.add(self.floor)
            self.context=None
        self.phase=key
        self.last=None
        self.until=now+(.45 if key=='pause' else 1.2)
        # Both saving and renewing can include a long loading screen.
        self.deadline=now+(9 if key=='pause' else 60)

    def observe(self,v,img,g,stage,now):
        if now>=self.deadline:return self.stop('未能确认保留进度或续订客房，已停止，未结算')
        if now<self.until or v is None:return Seen(PREFIX+'等待恢复页面更新')
        if self.phase=='pause':
            choice=pause_choice(v,img,self.floor)
            if choice:
                context,pt=choice
                if self.context!=context:self.last=None
                self.context=context
                return self.confirm('save','保留进度',pt)
        elif self.phase=='renew':
            if stage in ('doors','approach','start') and floor_number(g,img,v)==self.floor:
                if self.last==('returned',self.floor):
                    self.phase=''
                    self.interrupt()
                    return Seen(PREFIX+'已返回原房间，'+('重新找门' if stage=='doors' else '核对开战沙漏'))
                self.last=('returned',self.floor)
                return Seen(PREFIX+'核对房间进度')
        else:
            point=renew(v,img,self.context)
            if point:return self.confirm('renew','续订客房',point)
            if self.phase=='save':
                pt=tier_target(v,img,self.context[0])
                if pt:return self.confirm('tier','返回'+self.context[0],pt)
        self.last=None
        return Seen(PREFIX+'等待核对暂停菜单、续订客房或原房间')
