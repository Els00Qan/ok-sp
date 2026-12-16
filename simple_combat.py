"""Verify Silver Palace's built-in simplified combat mode through the window."""
from pathlib import Path
from dataclasses import dataclass
import cv2
import numpy as np
from vision import Seen

with np.load(Path(__file__).with_name('simple_hud.npz'),allow_pickle=False) as src:
    T={k:src[k] for k in src}
NAMES=('操作模式','辅助化解','进攻辅助','自动释放处决','自动释放大招','自动释放切人')
VERIFIED='简化模式已确认 · 辅助化解关 · 进攻与自动释放开'


def find(g,name,x,y,dx=5,dy=5,threshold=.76,contrast=.34):
    t=T[name]
    h,w=t.shape
    left=max(0,x-w//2-dx)
    top=max(0,y-h//2-dy)
    roi=g[top:y+h//2+dy+1,left:x+w//2+dx+1]
    if roi.shape[0]<h or roi.shape[1]<w:return 0
    _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
    if score>=threshold and roi[v:v+h,u:u+w].std()>max(7,contrast*t.std()):
        return top+v+h//2
    return 0


def page(g):
    if find(g,'config',50,43) and find(g,'close',1230,42):
        if find(g,'combat',91,51) and find(g,'tab_on',795,43):return 'combat'
        if find(g,'tab',795,43):return 'settings'
    if find(g,'menu',238,202) and find(g,'gear',1039,217):return 'menu'
    if find(g,'esc',1225,69,threshold=.69) and find(g,'f1',889,69,threshold=.67):return 'world'
    return ''


@dataclass(frozen=True)
class Step:
    label:str
    action:str=''
    x:int=0
    y:int=0

    def seen(self):
        return Seen(self.label,self.action,(2*self.x,2*self.y) if self.x else ())


def row_y(g,i):
    # Search by label. The scroll offset can be fractional.
    return find(g,'label'+str(i),80 if i<3 else 96,365,7,279,.78)


def inspect_settings(g):
    y=row_y(g,0)
    if not y:
        if row_y(g,4) or row_y(g,5):return Step('上滚至操作模式','scroll_up',686,412)
        return None
    classic=find(g,'classic',1087,y)
    simple=find(g,'simple',1087,y)
    if bool(classic)==bool(simple):return None
    if classic:
        if find(g,'open',1221,y):
            if (find(g,'classic',1087,y+58,dy=7) and find(g,'selected',1220,y+58,dy=7)
                    and (opt:=find(g,'simple',1087,y+107,dy=8))):
                return Step('选择简化模式','click',1087,opt)
            return None
        if find(g,'shut',1221,y):return Step('展开操作模式','click',1087,y)
        return None
    if not find(g,'shut',1221,y):return None
    if y>319:return Step('下滚检查自动释放切人','scroll_down',686,412)
    rows=[row_y(g,i) for i in range(1,6)]
    if any(abs(r-y-65*i)>4 for i,r in enumerate(rows,1)):return None
    # The game handles offense. The assistant reacts to the original warning timing.
    # A dropdown can also open above its row, near the bottom of the list.
    opened=[i for i,r in enumerate(rows,1) if find(g,'open',1221,r)]
    if opened:
        if len(opened)!=1:return None
        idx=opened[0]
        r=rows[idx-1]
        turn_off=idx==1
        if not find(g,'on' if turn_off else 'off',1087,r):return None
        for offset in (58,-107):
            up=find(g,'on',1087,r+offset,dy=10,threshold=.76,contrast=.24)
            if not up:continue
            down=find(g,'off',1087,up+49,dy=6,contrast=.24)
            if down and find(g,'selected',1220,up if turn_off else down,dy=7):
                if turn_off:return Step('关闭辅助化解','click',1087,down)
                return Step('开启'+NAMES[idx],'click',1087,up)
        return None
    # Verify defense last so opening its dropdown cannot cover unverified rows.
    for idx in (2,3,4,5,1):
        r=rows[idx-1]
        if not find(g,'shut',1221,r):return None
        on,off=find(g,'on',1087,r),find(g,'off',1087,r)
        if bool(on)==bool(off):return None
        if bool(on)!=(idx!=1):return Step('展开'+NAMES[idx],'click',1087,r)
    return Step(VERIFIED,'click',1230,42)


class Setup:
    """One transition per confirmed page. Never toggle a second time on a stale image."""
    def __init__(self):
        self.verified=False
        self.ready=False
        self.history=[]
        self.last=None
        self.count=0
        self.next_at=0
        self.deadline=None

    def suspend(self):
        self.deadline=None
        self.last=None
        self.count=0

    def propose(self,img):
        g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        state=page(g)
        if not state:
            # The game can collapse F1/Esc after loading or leaving combat.
            from daily_vision import compact
            if compact(img):state='world'
        if self.verified:
            if state=='world':return Step('自动战斗就绪')
            if state=='menu' and find(g,'close',1230,42):return Step('返回大世界','click',1230,42)
            return None
        if state=='world':return Step('打开游戏菜单','menu')
        if state=='menu':return Step('打开游戏设置','click',1039,217)
        if state=='settings':return Step('切换战斗设置','click',795,43)
        if state=='combat':return inspect_settings(g)
        return None

    def observe(self,img,now):
        if self.deadline is not None and now>self.deadline:
            raise RuntimeError('未能核对一键循环设置，已暂停。请检查游戏界面和窗口权限。')
        if now<self.next_at:return None
        step=self.propose(img)
        if not step:
            self.last=None
            self.count=0
            return None
        if self.deadline is None:self.deadline=now+35
        self.count=self.count+1 if step==self.last else 1
        self.last=step
        if self.count<2:return None
        if not step.action:
            self.ready=True
            return step
        if self.history and self.history[-1]==step and now<self.next_at+1.2:return None
        if step.action.startswith('scroll'):
            if sum(p.action.startswith('scroll') for p in self.history)>=5:
                raise RuntimeError('无法完整显示五项战斗设置，已暂停')
        elif any(x.label==step.label for x in self.history):
            raise RuntimeError('操作后画面未按预期变化，已暂停 · '+step.label)
        return step

    def record(self,step,now):
        if step.label==VERIFIED:self.verified=True
        self.history.append(step)
        self.next_at=now+.55
        self.last=None
        self.count=0
