"""Bounded, selection-only inventory scan on verified 1280×720 game pages."""
import re
import threading
from types import SimpleNamespace

import numpy as np

import daily_vision as dv
from daily_roam import marked
from silver_match import ITEMS, clean, english_inventory_tab, read_inventory

MATERIALS='养成材料'


def tab(img,reader):
    if not dv.has(dv.gray(img),'home'):return
    words=reader.words(img,0,0,305,80,.80,1.8)
    english=english_inventory_tab(words)
    if english:return english
    if sum(t=='背包' and abs(x-86)<12 and abs(y-33)<6 for t,x,y in words)!=1:return
    labels=[t for t,x,y in words if 75<=x<=135 and abs(y-52)<6]
    if len(labels)==1 and labels[0] in ('动机',MATERIALS,'消耗品','贵重物'):return labels[0]


def _grid_lit(img,points):
    # The header becomes readable before the grid fades in. In that interval
    # later rows are displaced and only the first row of stacks may be seen.
    bright={y for x,y in points if (img[y+36:y+49,x-28:x+28].min(axis=2)>185).sum()>=3}
    return bright=={y for x,y in points}


def _same_icon(current,reference):
    """The inventory adds a pale overlay to just the hovered icon."""
    if current.shape!=reference.shape or current.size==0:return False
    delta=current.astype(np.int16)-reference
    if np.abs(delta).mean()<=8:return True
    # Match only the observed +41 RGB highlight in either direction.
    # Keep the spatial pattern and all three colours, including clipping.
    if abs(abs(float(np.median(delta)))-41)>4:return False
    dark,lit=(reference,current) if delta.mean()>0 else (current,reference)
    if dark.std()<15:return False
    expected=np.minimum(dark.astype(np.int16)+41,255)
    error=np.abs(lit-expected)
    return bool(error.mean(axis=(0,1)).max()<6 and np.mean(error<=6)>.76)


def _marked(img,x,y):
    if marked(img,x,y):return True
    # Resampling can reduce a two-pixel border to one pixel. Require a
    # continuous highlight on all four original edges in that case.
    if any(((img[y-42:y+45,i:i+6].min(axis=2).max(axis=1)>175).mean()<.88)
           for i in (x-47,x+41)):return False
    return all((img[j:j+7,x-38:x+38].min(axis=2).max(axis=0)>limit).mean()>=.94
               for j,limit in ((y-54,160),(y+46,175)))


def slots(img,reader):
    """Anchor complete rows to stack digits, including after a partial scroll."""
    if tab(img,reader)!=MATERIALS:return
    rows=[]
    for text,u,v in reader.words(img,22,86,891,632,.77,1.2):
        if not re.fullmatch(r'[1-9][0-9]{0,4}',clean(text)) or not 173<=v<630:continue
        if min(abs(x-u) for x in range(76,890,96))>8:continue
        y=v-42
        nominal=135+110*round((y-135)/110)
        if abs(nominal-y)<=3:y=nominal
        if not any(abs(y-r)<6 for r in rows):rows.append(y)
    points=[]
    for y in sorted(rows):
        for x in range(76,890,96):
            strip=img[y+36:y+49,x-30:x+30].min(axis=2)
            if np.median(strip)<95 and (strip>145).sum()>=5:
                points.append((x,y))
    if _grid_lit(img,points):return tuple(points)


def _grid_count(img,reader,x,y,threshold):
    # One isolated digit (often 1 or 4) may not make a text box. Confirm
    # the *full* strip is empty on both sides before using a tighter crop.
    rows,cols=np.where(img[y+35:y+50,x-29:x+29].min(axis=2)>128)
    if (len(rows) and np.ptp(rows)>=9 and np.max(np.abs(cols-29))<=4
            and hasattr(reader,'read_digits')):
        n=reader.read_digits(img[y+34:y+51,x-8:x+8])
        if isinstance(n,str) and re.fullmatch('[1-9]',n):
            if reader.read_digits(img[y+34:y+51,x-10:x+10])==n:return int(n)
            return
    words=reader.words(img,x-39,y+34,x+39,y+53,threshold,3)
    if not words:
        words=reader.words(img,x-39,y+34,x+39,y+53,threshold,5)
    if len(words)!=1:return
    text,u,v=words[0]
    if abs(u-x)<10 and abs(v-y-42)<6 and re.fullmatch(r'[1-9][0-9]{0,4}',clean(text)):
        return int(clean(text))


def selected(img,reader,point):
    if tab(img,reader)!=MATERIALS or not _marked(img,*point):return
    value=read_inventory(reader,img)
    if not value:return ()
    x,y=point
    return value if _grid_count(img,reader,x,y,.83)==value[1] else ()


def _material_frame(route,points):
    img=route.frame()
    page=tab(img,route.reader)
    if page==MATERIALS and _grid_lit(img,points):return img
    if not page or page==MATERIALS:
        # A tooltip can briefly hide the title after selecting a material.
        # Never use a grid from before the gap on a different inventory page.
        matched=False
        for _ in range(5):
            route.wait(.15)
            img=route.frame()
            page=tab(img,route.reader)
            if not page or page==MATERIALS and not _grid_lit(img,points):
                matched=False
                continue
            if page!=MATERIALS or slots(img,route.reader)!=points:break
            if matched:return img
            matched=True
    raise RuntimeError('背包页面已变化，停止扫描')


def scan_inventory(route,items):
    """Never use, sell or synthesize items. Unseen items stay unknown."""
    wanted=set(items)&ITEMS.keys()
    reader=route.reader
    found={}
    pages=set()
    for _ in range(8):
        points=route.stable(lambda a:slots(a,reader),'请打开背包的养成材料页',timeout=4)
        if not points:break
        # A repeated grid of quantities is a stop signal, not proof of empty
        # stock. Include the icons so equally sized pages remain distinguishable.
        img=_material_frame(route,points)
        key=tuple((x,round(y/6),(img[y-8:y+9:8,x-8:x+9:8]//32).tobytes()) for x,y in points)
        if key in pages:break
        pages.add(key)
        for x,y in points:
            if wanted<=found.keys():break
            if not _marked(img,x,y):
                # Full-grid OCR can miss single digits when a neighbour lights up.
                icon=img[y-21:y+21,x-21:x+21].copy()
                def verify(a,point=(x,y),reference=icon):
                    u,v=point
                    if tab(a,reader)!=MATERIALS or _marked(a,u,v) or not _grid_lit(a,points):return
                    current=a[v-21:v+21,u-21:u+21]
                    if not _same_icon(current,reference):return
                    if _grid_count(a,reader,u,v,.77):return point
                route.send('click',(x,y),delay=.32,hotel_button=verify,nav_check=verify,
                           nav_label='背包 · 选择材料',wait_cursor=True)
            value=route.stable(lambda a:selected(a,reader,(x,y)),'未能核对选中的材料，停止扫描',timeout=3)
            if value and value[0] in wanted:
                item,count=value
                if item in found and found[item]!=count:raise RuntimeError('同一材料库存不一致，停止扫描')
                found[item]=count
                route.note(f'背包 · {ITEMS[item]} × {count}')
            img=_material_frame(route,points)
        if wanted<=found.keys() or max(y for x,y in points)<530:break
        route.send('scroll_down',(442,358),delay=.4)
    return found


def world_scan(route,items,uid):
    from account_switch import read_uid
    def check_world(img):
        if dv.navigation(img)!='world':return
        if not uid:return True
        value=read_uid(img,route.reader,digits=len(uid))
        if value and value!=uid:raise RuntimeError('当前账号已变化，停止扫描')
        if value==uid:return True
    route.stable(check_world,'未确认当前账号或大世界，未读取库存')
    route.menu('bag')
    current=route.stable(lambda a:tab(a,route.reader),'未确认背包，停止自动扫描')
    if current!=MATERIALS:
        route.send('click',(458,42),hotel_button=lambda a:(458,42) if tab(a,route.reader)==current else None)
    stock=scan_inventory(route,items)
    route.stable(lambda a:True if tab(a,route.reader)==MATERIALS else None,'未确认材料页返回按钮')
    route.send('click',(1182,41),hotel_button=lambda a:(1182,41) if tab(a,route.reader)==MATERIALS else None)
    route.stable(check_world,'扫描后未确认原账号和大世界',timeout=15)
    return stock


def probe(worker,h,items,version,*,game_goals=False):
    from actions import BasicAttack
    from daily import Ledger, Route
    from screen import locate, read_only
    class Cancel(threading.Event):
        def is_set(self):
            return (super().is_set() or worker.exit.is_set() or worker.version!=version
                    or worker.live or worker.preparing or not worker.inventory_scanning)
        def wait(self,timeout=None):
            return self.is_set() or super().wait(timeout) or self.is_set()
    stop=Cancel()
    if stop.is_set() or not h or locate()!=h or read_only(h):return None if game_goals else {}
    plan=dv.Plan(background=worker.cfg['background'],cursor_sync=worker.cfg['cursor_sync'],
                 mouse_guard=worker.cfg.get('mouse_guard',True),
                 rewards=False,coffee=False,consumable=False)
    job=SimpleNamespace(book=Ledger(plan),stop=stop,attack=BasicAttack(),progress=worker.event)
    route=Route(job,h)
    try:
        if game_goals:
            from training_goal_scan import collect_game_goals
            return collect_game_goals(route,preview=True)
        return scan_inventory(route,items)
    finally:route.cam.close()
