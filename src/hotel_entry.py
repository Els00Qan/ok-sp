"""Navigate to the hotel by default. a tier flag runs a single trial without checkout."""
from key_catalog import hotkey_name, hotkey_vk
import os
from project_paths import ROOT

if __name__ == '__main__':
    # Direct execution starts in src/, while spcoffee lives next to app.py.
    import sys
    sys.path.insert(1, str(ROOT))

from daily import Daily, F2, PASS, Route, Ledger, wait_observation
from resilience import same_nav_point
import daily_vision as dv
from screen import locate, read_only
from affairs import interaction_key
from vision import interaction_badge,interaction_label
from ui_guard import UiOperation
from hotel_resume import weekly_overlay
from hotel_setup import TIERS, hotel_title
import game_text


def _doubled_l(text):
    # Only hints at a second, independent OCR pass. Never a positive match.
    return game_text.token(text).replace('’',"'")=="hillbert'shotel"


def hotel_tab(img, reader):
    if dv.navigation(img) not in F2:
        return None
    rows=reader.words(img,565,135,740,185,.80,2)
    hits=[(x,y) for text,x,y in rows if hotel_title(text) and 605<=x<=704 and abs(y-160)<=9]
    if len(hits)==1 and not game_text.risk(rows):return hits[0]
    if len(rows)!=1 or not _doubled_l(rows[0][0]):return None
    _,x,y=rows[0]
    if abs(x-648)>15 or abs(y-159)>8:return None
    retry=reader.words(img,570,138,740,182,.80,2.5)
    if len(retry)!=1 or not hotel_title(retry[0][0]):return None
    _,u,w=retry[0]
    if abs(x-u)<=8 and abs(y-w)<=5:return u,w


def hotel_tile(img, reader):
    if dv.navigation(img) not in F2:
        return None
    title = reader.words(img, 50, 34, 184, 70, .80, 2)
    if not any(hotel_title(t) for t, _, _ in title):
        return None
    # The points exchange is just below the card. Require its own title.
    captions=reader.words(img,207,419,536,497,.80,2)
    if game_text.risk(title) or game_text.risk(captions):return None
    hits=[(x,y) for t,x,y in captions if hotel_title(t) and 320<x<450 and 435<y<480]
    if not hits and len(title)==1 and title[0][0]!='希尔伯特旅馆':
        # A wide 720p crop can turn the final l into a t. Keep an exact
        # reading on both the selected heading and the card itself.
        for scale in (2,2.5):
            rows=reader.words(img,280,431,501,484,.80,scale)
            if game_text.risk(rows):return None
            if len(rows)==1 and hotel_title(rows[0][0]):
                _,x,y=rows[0]
                if abs(x-383)<=16 and abs(y-462)<=10:return x,y
    if len(hits) == 1:
        return hits[0]


def _door_emblem(img):
    """The English interaction line has a white arch on a dark nameplate."""
    if getattr(img,'shape',())!=(720,1280,3):return False
    g=dv.gray(img)
    left=g[369:383,676:681].mean(axis=0).max()
    right=g[369:383,690:695].mean(axis=0).max()
    base=g[383:387,678:692].mean(axis=1).max()
    return min(left,right,base)>132 and g[387:390,678:692].mean()<105


def interaction(img, reader):
    if dv.navigation(img) != 'world':
        return None
    words = reader.words(img, 603, 356, 820, 398, .80, 2)
    key = interaction_badge(img,None if interaction_label()=='F' else reader,words)
    if not key and (interaction_label()!='F' or not interaction_key(dv.gray(img))):
        return None
    if any(t=='希尔伯特旅馆' and 690<x<788 and abs(y-375)<9 for t,x,y in words):return True
    def names(rows):
        return [t for t,x,y in rows if abs(x-748)<16 and abs(y-375)<9]
    if game_text.risk(words):return None
    wide=names(words)
    if len(wide)==1 and hotel_title(wide[0]):
        return True if _door_emblem(img) else None
    narrow=reader.words(img,681,351,825,404,.80,2.5)
    hits=names(narrow)
    if '希尔伯特旅馆' in hits:return True
    if len(wide)>1 or len(hits)>1 or game_text.risk(narrow) or not _door_emblem(img):return None
    if hits and hotel_title(hits[0]):return True
    # A doubled l prompts an independent exact reread, never a key press.
    if wide and _doubled_l(wide[0]):
        for rect in ((603,356,820,398),(701,357,817,396)):
            retry=reader.words(img,*rect,.80,2.5)
            hits=names(retry)
            if game_text.risk(retry) or len(hits)>1:return None
            if hits and hotel_title(hits[0]):return True


def at_desk(img, reader, *, uncovered=False):
    """Arrival can be obscured by the weekly grid. Only hotel setup may dismiss it."""
    if dv.navigation(img) in ('world', *F2):
        return None
    title = any(hotel_title(t) for t, _, _ in reader.words(img, 25, 18, 245, 75, .80, 1.5))
    if uncovered:
        return title and not weekly_overlay(reader, img)
    if title or weekly_overlay(reader, img):
        return True


class _Travel:
    """Associate only the existing stable observations with the preceding send."""
    def __init__(self,route):
        self.route=route
        self.op=None

    def __enter__(self):
        return self

    def __exit__(self,typ,exc,tb):
        self.finish('interrupted' if typ else 'unconfirmed')

    def finish(self,result):
        if self.op:
            self.op.finish(result)
            self.op=None

    def send(self,step,reason,method,*args,**kwargs):
        retry=self.op.op_id if self.op and self.op.step==step else None
        self.finish('same_page' if retry else 'page_changed')
        self.op=UiOperation('hotel',step,'button_retry' if retry else reason,
                            getattr(self.route,'last_background',None),retry_of=retry)
        with self.op.gesture():
            method(*args,**kwargs)
        # A legacy route without a dispatch hook cannot prove delivery.
        if not self.op.dispatched:self.op.dispatch('unknown')

    def wait(self,*args,**kwargs):
        if not self.op:return wait_observation(self.route,*args,**kwargs)
        with self.op.gesture():
            return wait_observation(self.route,*args,**kwargs)


def needs_travel(img):
    return img is not None and dv.navigation(img) in ('world','menu',*PASS,*F2)


class _TravelStop:
    """A cancelled trip must never signal the worker's lifetime exit event."""

    def __init__(self,worker,h,version):
        self.worker,self.h,self.version=worker,h,version
        self.cancelled=False

    def set(self):
        self.cancelled=True

    def is_set(self):
        w=self.worker
        return (self.cancelled or w.exit.is_set() or not w.live or w.version!=self.version
                or not w.same_target(self.h) or read_only(self.h))

    def wait(self,seconds):
        import time
        from actions import down
        end=time.monotonic()+seconds
        while not self.is_set():
            if down(hotkey_vk()):
                self.set()
                break
            remaining=end-time.monotonic()
            if remaining<=0:return False
            if self.worker.exit.wait(min(.04,remaining)):break
        return True


def travel_from_worker(worker,h,cam,vision,cfg,attack,version):
    from types import SimpleNamespace
    stop=_TravelStop(worker,h,version)
    if stop.is_set() or not worker.run_target:
        raise RuntimeError('旅馆任务或游戏窗口已变化')
    plan=dv.Plan(launch=True,running_game_only=True,background=bool(cfg.get('background')),
                 cursor_sync=cfg.get('cursor_sync',True),mouse_guard=cfg.get('mouse_guard',True),
                 budget=0,rewards=False,coffee=False,consumable=False,auto_combat=False)
    def note(message):
        text='希尔伯特旅馆 · 前往旅馆 · '+message
        worker.status.emit(text)
        worker.event.emit(text)
    job=SimpleNamespace(plan=plan,stop=stop,attack=attack,book=Ledger(plan),
                        progress=SimpleNamespace(emit=note),paused=False,
                        run_identity=worker.run_target[1])
    travel(Route(job,h,camera=cam,reader=vision))


def travel(route):
    state = route.page('world', 'menu', *PASS, *F2)
    if state in PASS:
        route.note('关闭行令，返回大世界')
        route.home()
        state = 'world'
    with _Travel(route) as trace:
        if state != 'world' or not interaction(route.frame(), route.reader):
            _open_tile(route,state,trace)
        trace.wait(lambda a: interaction(a, route.reader),
                   f'请靠近显示 {interaction_label()} 希尔伯特旅馆的入口',30,key='hotel_door')
        trace.finish('prompt_verified')
        route.note(f'已核对 {interaction_label()} 希尔伯特旅馆，进入大厅')
        trace.send('enter_desk','prompt_verified',route.send,'F',delay=1.4)
        trace.wait(lambda a: at_desk(a, route.reader),
                   '未确认旅馆大厅，未重复交互',12,key='hotel_desk')
        trace.finish('desk_verified')
    route.note('已进入希尔伯特旅馆大厅')


def open_tile(route, state):
    with _Travel(route) as trace:
        _open_tile(route,state,trace)


def _open_tile(route,state,trace):
    if state == 'menu':
        def menu(a):return dv.menu_point(a, 'f2', route.reader)
        point = wait_observation(route,menu,'未确认待办事项入口',7,same=same_nav_point)
        trace.send('todo','menu_verified',route.click,*point,nav_check=menu,nav_label='旅馆 · 打开待办',wait_cursor=True)
    elif state == 'world':
        route.note('打开待办事项')
        trace.send('todo','world_confirmed',route.send,'todo')
    def check(a):
        if hotel_tile(a, route.reader):
            return ()
        return hotel_tab(a, route.reader)
    point = trace.wait(check,'未确认顶部希尔伯特旅馆标签',7,same=same_nav_point)
    trace.finish('tab_visible' if point else 'tile_visible')
    original_tab=point
    for attempt in range(3):
        if not point:break
        route.note('已核对旅馆标签，切换到旅馆' if not attempt else '仍在原标签，重新核对后补点旅馆')
        trace.send('hotel_tab','tab_visible',route.send,'click',point,1.2,hotel_button=check,
                   nav_check=check,nav_label='旅馆 · 切换标签',wait_cursor=True)
        if attempt==2:break
        fresh=trace.wait(check,'未确认旅馆标签或入口卡片',7,same=same_nav_point)
        if not same_nav_point(original_tab,fresh):break
        point=fresh
    def card(a):return hotel_tile(a, route.reader)
    tile = trace.wait(card,'未确认旅馆入口卡片',7,same=same_nav_point)
    original_tile=tile
    trace.finish('tile_visible')
    route.note('打开旅馆入口卡片')
    for attempt in range(3):
        trace.send('hotel_tile','tile_visible',route.send,'click',tile,1.4,hotel_button=card,
                   nav_check=card,nav_label='旅馆 · 打开入口',wait_cursor=True)
        if dv.navigation(route.frame()) not in F2:break
        if attempt==2:break
        fresh=trace.wait(card,'旅馆卡片已变化，停止补点',7,same=same_nav_point)
        if not same_nav_point(original_tile,fresh):break
        tile=fresh
        route.note('旅馆入口卡片仍在，复核后补点')
    if dv.navigation(route.frame()) in F2:
        # Never tap the travel card again after its bounded retries. A slow
        # transfer can still finish while the same route is waiting.
        trace.wait(lambda a: True if dv.navigation(a)=='world' else None,
                   '待办事项仍在，已停止点击入口，仅等候传送',7,key='hotel_transfer')
        trace.finish('world_confirmed')
    route.note('已离开待办事项，等待传送到旅馆入口')


def open_hotel(note):
    h = locate()
    if not h or read_only(h):
        raise RuntimeError('请以管理员身份运行助手并保持游戏窗口可见')
    job = Daily()
    job.plan = dv.Plan(background=True, rewards=False, coffee=False, consumable=False)
    job.book=Ledger(job.plan)
    job.progress.connect(note)
    route = Route(job, h)
    try:
        travel(route)
    finally:
        route.cam.close()


def inspect_drops(note):
    h=locate()
    if not h or read_only(h):raise RuntimeError('请确认游戏和权限')
    job=Daily()
    job.plan=dv.Plan(background=True,rewards=False,coffee=False,consumable=False)
    job.book=Ledger(job.plan)
    r=Route(job,h)
    try:
        r.wait(.6)
        for i in range(2):
            a=r.frame()
            if not (at_desk(a,r.reader,uncovered=True) and
                any(t=='住宿激励' for t,_,_ in r.reader.words(a,943,265,1093,304,.8,2)) and
                any(t=='登记入住' for t,_,_ in r.reader.words(a,974,629,1210,697,.8,2))):
                note('未核对层级页，未操作');return
            if i==0:r.wait(.2)
        r.send('click',(1182,333))
        note('只打开住宿激励列表，未登记入住')
    finally:r.cam.close()


def inspect_chest(note):
    """Read the last-room chest menu once. Never click, check out or buy."""
    import cv2
    from hotel import finish_objective,room
    from hotel_chest import marker,chest_prompt,optional_reward
    h=locate()
    if not h or read_only(h):raise RuntimeError('请确认游戏和权限')
    job=Daily()
    job.plan=dv.Plan(background=True,rewards=False,coffee=False,consumable=False)
    job.book=Ledger(job.plan)
    route=Route(job,h)
    try:
        route.wait(.65)
        walks=hits=0
        last=None
        for _ in range(85):
            if not route.valid():break
            img=route.frame()
            if room(cv2.cvtColor(img,cv2.COLOR_BGR2GRAY))!='lobby' or not finish_objective(route.reader,img) or not optional_reward(route.reader,img):
                note('未确认通关后住宿激励任务，停止');return
            prompt=chest_prompt(route.reader,img)
            hits=hits+1 if prompt else 0
            if hits>=2 and walks:
                note('两次确认住宿激励，仅按一次交互键查看')
                route.send('F')
                return
            if prompt:route.wait(.25);continue
            words=route.reader.words(img,594,344,873,408,.72,2)
            if any('结算' in t or '退房' in t or t==interaction_label() for t,x,y in words):
                note('出现交互提示，停止 '+str(words));return
            p=marker(route.reader,img)
            note('定位住宿激励 '+str(p))
            if not p:
                if walks:break
                last=None
                route.send('turn_right',(1020,190),.28)
                continue
            if not last or abs(last[0]-p[0])>80:
                last=p;route.wait(.15);continue
            last=p
            x,y=p
            if abs(x-585)>56:
                route.send('turn_left' if x<585 else 'turn_right',(640+x-585,y),.28)
            elif walks<35:
                walks+=1
                route.send('near',delay=.27)
            else:break
        note('停止寻找，未领取')
    finally:
        route.cam.close()


TRIAL_TIERS={'--glory':TIERS[0], '--hardship':TIERS[1], '--modernity':TIERS[2]}


def play_glory(note, *, preview_enabled=False):
    return play_tier(note,TIERS[0],preview_enabled=preview_enabled)


def play_tier(note, tier, *, preview_enabled=False):
    """Run one session with background input enabled in the current game mode. No checkout inputs."""
    import time
    from PySide6.QtCore import QCoreApplication
    from actions import DEFAULTS, down
    from worker import Worker
    from screen import w
    app = QCoreApplication.instance() or QCoreApplication([])
    h = locate()
    if not h or w.IsIconic(h):
        raise RuntimeError('请先还原游戏窗口')
    if read_only(h):
        from entry import PERMISSION
        raise RuntimeError(PERMISSION)
    worker = Worker()
    activity = time.monotonic()
    def update(message):
        nonlocal activity
        activity = time.monotonic()
        note(message)
    worker.event.connect(update)
    worker.halted.connect(note)
    worker.objective.connect(update)
    # Keep a short rolling set of the worker's UID-redacted previews for local replay.
    import cv2
    previews = ROOT / 'runtime' / 'hotel-preview'
    previews.mkdir(parents=True,exist_ok=True)
    index = 0
    def preview(frame):
        nonlocal index
        cv2.imwrite(str(previews / f'{index%32:02}.jpg'),frame)
        index += 1
    if preview_enabled or os.environ.get('OK_SP_HOTEL_PREVIEWS')=='1':
        worker.preview.connect(preview)
    stop = ROOT / 'runtime' / f'stop-hotel-{os.getpid()}'
    note(f'单局测试 PID {os.getpid()}，{hotkey_name()} 停止')
    cfg = dict(DEFAULTS, mouse_guard=True, hotel=True, hotel_start=True, hotel_route=True, hotel_level=tier,
               hotel_claim=False, hotel_budget=0, hotel_double=False, hotel_drops='', hotel_team=4,
               talk=False, skip=False, background=True, auto_combat=True, assume_combat=True)
    note(f'{tier} · 单局验证 · 沿用已有阵容，住宿激励关闭，体力预算 0')
    worker.configure(cfg, True)
    # A twelve-room IV trial can legitimately take longer than 20 minutes.
    # Keep the independent no-progress watchdog and the stop key active.
    deadline = time.monotonic() + 45*60
    worker.thread.start()
    try:
        while worker.live and worker.thread.is_alive() and time.monotonic() < deadline:
            app.processEvents()
            worker.attack.watch()
            if stop.exists() or down(hotkey_vk()) or not w.IsWindow(h) or locate() != h:
                break
            if time.monotonic()-activity>65:
                note('页面长时间未变化，保留房间进度')
                break
            time.sleep(.045)
    finally:
        worker.live=False
        worker.exit.set()
        worker.attack.end_battle()
        worker.thread.join(5)
        app.processEvents()
        note('旅馆已停止，未自动结算')


if __name__ == '__main__':
    import time
    from key_bindings import load_trial_bindings
    load_trial_bindings(ROOT)
    folder = ROOT / 'runtime'
    folder.mkdir(exist_ok=True)
    with (folder / 'hotel-entry.log').open('a', encoding='utf8', buffering=1) as log:
        def report(message):
            print(time.strftime('%H:%M:%S'), message, file=log)
        report(f'开始旅馆导航，{hotkey_name()} 取消')
        try:
            if sys.argv[1:2] and sys.argv[1] in TRIAL_TIERS and sys.argv[2:] in ([],['--preview']):
                play_tier(report,TRIAL_TIERS[sys.argv[1]],preview_enabled='--preview' in sys.argv)
            elif sys.argv[1:] == ['--inspect-chest']:
                inspect_chest(report)
            elif sys.argv[1:] == ['--inspect-drops']:
                inspect_drops(report)
            elif not sys.argv[1:]:
                open_hotel(report)
            else:
                raise ValueError('仅支持无参数导航或 --glory / --hardship / --modernity 单局挑战')
        except Exception as exc:
            report(str(exc))
            raise SystemExit(1)
