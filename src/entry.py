"""Silver Palace startup. Only use an existing one-click account, never type credentials."""
from key_catalog import hotkey_vk
from dataclasses import dataclass,field
from pathlib import Path
from project_paths import ASSETS
from math import ceil
import re
import subprocess
import threading
import time
import resilience
import monthly_ledger
import game_text
from ui_guard import UiOperation,trace_ui
from server_profile import DEFAULT as DEFAULT_SERVER
from account_vision import read_uid
from screen import GAME, binding, game_identity, game_pids, game_window_issue, session_processes

import numpy as np
import pythoncom
from win32com.shell import shell, shellcon
from PySide6.QtCore import QObject, Signal
from screen import (Capture, cv2, is_game, locate, psutil,
                    read_only, w, win32api, win32process)
from actions import down, send, wc, _attack_app_state
from mouse_guard import gesture as mouse_gesture
from simple_combat import page
from vision import Vision
from viewport import Viewport, client_point, game_frame, physical_shape, task_frame

LAUNCHER_FILES=('Launcher.exe','SilverPalaceLauncherCN.exe','SilverPalaceLauncherGlobal.exe')
LAUNCHER_NAMES=tuple(name.lower() for name in LAUNCHER_FILES)
STUB,LAUNCHER,GLOBAL_LAUNCHER=LAUNCHER_NAMES
LAUNCHER_TITLES={'白银之城','白银之城global','silverpalace','silverpalaceglobal'}
CARDS=('monthly','monthly_close')
MONTHLY_DISABLED='月卡自动处理已关闭，请手动领取或关闭小月卡后继续，任务已停止'
MONTHLY_RECORDED='该账号今日已有领取记录，小月卡仍在，请手动核对后继续'
BUTTONS={'start','enter','confirm','reward',*CARDS}
CONTINUE='点击空白处继续'
with np.load(ASSETS / 'entry_hud.npz',allow_pickle=False) as hud:
    # The supplied 212 x 36 lettering is normally half-size on the 720p HUD.
    REWARD_LABELS=tuple(cv2.resize(hud['blank'],None,fx=s,fy=s,interpolation=cv2.INTER_AREA)
                        for s in (.5,.667,1.,.75,.4,.333,.55,.6,.8,.45))
AUTH='需要手动登录 · 请完成账号或验证操作，正在持续识别'
SAVED_LOGIN='请手动点击「一键登录」 · 正在持续识别，登录后自动继续'
CHARACTER='请手动处理角色选择、创建或命名 · 完成后自动继续识别'
TITLE_WAIT='国际服 · 未识别到完整的 CLICK TO START，请手动检查标题页，正在持续识别'
CHILD_TITLE_MOVE='国际服 · 子会话标题页仍无开始提示，已再次发送后台鼠标移动，等待复核'
CHILD_CURSOR_MOVE='子会话 · 已轻移鼠标唤醒标题页，等待新的开始提示'
TITLE_WAIT_CN='国服 · 未识别到完整的 CLICK TO START，请手动检查标题页，正在持续识别'
TITLE_MOVE='已向游戏标题页发送一次鼠标移动，等待确认开始提示'
TITLE_CHECK='国服 · 已核实标题和菜单，等待开始提示。若仍未出现，将再次核对后尝试进入一次'
TITLE_PROBE='国服 · 唤醒后仍无开始提示，已复核完整标题页并尝试进入一次，等待画面变化'
TITLE_PENDING='国服 · 已尝试进入，仍在标题页，请手动检查游戏窗口'
TITLE_TIMEOUT='标题页未能进入游戏，已停止。请手动进入大世界后重新运行任务'
RETRY_UID_ESC_LIMIT=3
RETRY_UID_MAX_MISSES=5
RETRY_UID_DISMISS_STAGES=frozenset({
    'menu','todo','roam','training','plan','pass_tasks','pass_track',
    'events','first','opening','estate_city','estate_list','estate_report',
    'estate_team','city_activity','city_affairs','settings','combat','bag',
    'map','detail','return_ui',
})
ENTRY_TIMEOUT='等待进入游戏超时，已停止。请检查游戏窗口，进入大世界后重新运行任务'
LOGIN_HINTS={'auth':AUTH,'saved_login':SAVED_LOGIN,
             'server':'请手动确认游戏区服 · 选服完成后自动继续'}
STAGE_NAMES={'server':'手动选服','auth':'账号登录或验证','saved_login':'已有账号 · 一键登录',
             'enter':'已登录 · 点击进入游戏','monthly':'小月卡 · 点击领取',
             'monthly_close':'小月卡 · 点击空白区域关闭',
             'reward':'奖励页 · 点击空白处继续','resources':'资源下载或校验',
             'loading':'游戏加载中','connecting':'正在连接服务器','confirm':'游戏更新完成',
             'review':'协议或异常提示 · 请手动检查'}
PERMISSION='仅可识别 · 游戏或启动器权限较高，或权限无法核实。已停止输入，请让游戏和发条雀以相同权限运行'
STOP='已停止进入游戏'
READY='已进入大世界 · 任务完成'
WAIT='正在识别登录、月卡或日常任务进度 · 未确认页面时不会点击'
WORLD_GRACE=8.  # The world HUD can precede the login overlay by several seconds.
TITLE_WAKE_GRACE=10.
TITLE_MOVE_RETRY_DELAY=3.
TITLE_ACTIVATION_WAIT=.12
TITLE_LOGO_READS=3
TITLE_RECHECK_LIMIT=5
READ_ONLY_GRACE=45.
LATE_LOAD_GRACE=360.  # Allow a slow client/update to finish, without repeating input.
RESTART_GRACE=90.
CONFIRM_RETRY=5.
# Time the whole observation, including a blocked capture and OCR.
INPUT_FRAME_MAX_AGE=1.3
ENTRY=re.compile(r'(?:请)?(?:点击|轻触)?(?:屏幕|任意位置|任意处)?(?:进入游戏|开始游戏|进入白银之城|进入|开始|继续)')
ACCOUNT=re.compile('密码|验证码|扫码|二维码|登录账号|账号登录|帐号登录|手机登录|手机号|短信登录|实名|人脸验证|扫码登陆|通行证登录|切换登录方式|[+]86')
REVIEW=re.compile('隐私政策|用户协议|同意并|服务条款|年龄确认|更新失败|网络错误|重新下载|卸载游戏')
# Launcher news and a valid login receipt can legitimately mention rewards.
# Keep their veto narrower than the one on a restart confirmation.
OTHER_ACTION=re.compile(r'是否|[确確][定认認]|取消|同意|[选選][择擇][奖獎][励勵]|'
                        r'confirm|cancel|agree|accept|[连連][接线線]失[败敗]|操作失[败敗]|'
                        r'[请請][检檢]查(?:您的?)?[网網][络絡路]')
TITLE_POINT=(640,509)
TITLE_RETRY_CAPTIONS=('','CLICK','CLICKTO','CLICKSTART','TOSTART','START')
RECEIPT_HEADINGS={'月卡奖励','小月卡奖励','获得道具','登录奖励','每日登录奖励'}
EN_PROGRESS=re.compile(
    r'(?:(?P<resources>(?:checking|verifying)(?:game)?(?:resourceintegrity|resources|fileintegrity)|'
    r'(?:game)?resource(?:integrity)?verification|downloading(?:game)?resources|checkingforupdates)|'
    r'(?P<loading>loading|compilingshaders)|(?P<connecting>connecting(?:to(?:the)?server)?))'
    r'[.…]*(?:\d{1,3}(?:\.\d+)?%)?[.…]*',re.I)


def official_identity(path):
    """Match launcher PE metadata, independent of the install folder name."""
    try:
        translations=win32api.GetFileVersionInfo(str(path),'\\VarFileInfo\\Translation')
        for lang,cp in translations[:2]:
            base=f'\\StringFileInfo\\{int(lang):04x}{int(cp):04x}\\'
            text=' '.join(str(win32api.GetFileVersionInfo(str(path),base+field) or '')
                          for field in ('ProductName','FileDescription')).lower()
            if any(token in text for token in ('silverpalace','silver palace','silverpalacelauncher','白银之城')):
                return True
    except Exception:
        pass
    return False


def launcher_types(root):
    """Identify channels from the installed binaries, not a custom directory name."""
    return {name for name in (LAUNCHER,GLOBAL_LAUNCHER)
            if (root/name).is_file() or any(f.is_file() for f in root.glob('*/'+name))}


def launcher_channel(path):
    """Return the known channel of a selected executable, or None for a generic stub."""
    target=Path(path)
    name=target.name.lower()
    if name in (LAUNCHER,GLOBAL_LAUNCHER):return name
    channels=launcher_types(target.parent)
    return next(iter(channels)) if len(channels)==1 else None


def official_error(path):
    """Game files can live on another drive. Check only the launcher itself."""
    if not path:return '未选择启动器文件。'
    target=Path(path)
    files=' / '.join(LAUNCHER_FILES)
    if target.name.lower() not in LAUNCHER_NAMES:return f'文件名不是 {files}。'
    if not target.is_file():return f'找不到 {files}，文件可能已被移动或删除。'
    if target.name.lower()!=STUB:return ''
    channels=launcher_types(target.parent)
    if len(channels)>1:return '同一目录检测到国服和国际服，请选择对应的版本程序。'
    if channels or official_identity(target):return ''
    return ('未识别到官方启动器，缺少 SilverPalaceLauncherCN 或 SilverPalaceLauncherGlobal '
            '程序或版本子目录，也没有官方启动器版本信息。')


def official(path):
    return not official_error(path)


def launcher_entry(path):
    """Prefer a bootstrap only when it belongs to the selected channel."""
    target=Path(path)
    name=target.name.lower()
    if name in (LAUNCHER,GLOBAL_LAUNCHER):
        for folder in (target.parent,target.parent.parent):
            stub=folder/'Launcher.exe'
            if stub.is_file() and launcher_types(folder)=={name}:return str(stub)
    return str(target)


def launcher_title(text):
    return ''.join(text.split()).casefold()


def _shortcut_links():
    seen=set()
    desktop=(shellcon.CSIDL_DESKTOPDIRECTORY,shellcon.CSIDL_COMMON_DESKTOPDIRECTORY)
    for folder in (*desktop,shellcon.CSIDL_PROGRAMS,shellcon.CSIDL_COMMON_PROGRAMS):
        try:
            base=Path(shell.SHGetFolderPath(0,folder,None,0))
            links=base.glob('*.lnk') if folder in desktop else base.rglob('*.lnk')
            for link in links:
                if launcher_title(link.stem) not in LAUNCHER_TITLES:continue
                if link not in seen and link.is_file():
                    seen.add(link)
                    yield link
        except (OSError,pythoncom.com_error):continue


def _shortcut_target(link):
    try:
        shortcut=pythoncom.CoCreateInstance(shell.CLSID_ShellLink,None,pythoncom.CLSCTX_INPROC_SERVER,shell.IID_IShellLink)
        shortcut.QueryInterface(pythoncom.IID_IPersistFile).Load(str(link))
        return shortcut.GetPath(0)[0]
    except (OSError,pythoncom.com_error):
        return ''


def _running_launchers():
    for proc in session_processes(LAUNCHER_NAMES):
        try:
            name=proc.info['name'].lower()
            path=proc.info.get('exe') or proc.exe()
            if path and Path(path).name.lower()==name:yield path
        except (psutil.Error,OSError):
            continue


def discover():
    """Prefer a single running installation. Never pick a channel by iteration order."""
    shortcuts=(_shortcut_target(link) for link in _shortcut_links())
    for candidates in (_running_launchers(),shortcuts):
        found={}
        try:
            for path in candidates:
                if official(path):
                    target=launcher_entry(path)
                    found.setdefault(Path(target).resolve(),target)
                    if len(found)>1:return ''
        except (psutil.Error,OSError):
            return ''
        if found:return next(iter(found.values()))
    return ''


NEED_GAME='请先打开游戏，或勾选启动游戏'
RUNNING_REQUIRED='已开启「仅接管已运行游戏」。请先打开白银之城，再运行任务。'
MANUAL_RESTART='已开启「仅接管已运行游戏」。请手动完成游戏更新和重启，再运行任务。'


def resolve_launcher(path,profile):
    """Resolve the selected channel without starting a launcher or a game."""
    candidate=path or discover()
    if not official(candidate):
        if path:return '','已保存的启动器无效，请在「设置 → 游戏启动器」重新选择'
        return '','未找到唯一的官方启动器，请在「设置 → 游戏启动器」选择国服或国际服启动器'
    target=launcher_entry(candidate)
    channel=launcher_channel(target)
    if channel and (channel==GLOBAL_LAUNCHER)!=profile.international:
        return '','区服与启动器不符，请在「设置 → 游戏启动器」核对区服'
    return target,''


def cold_start_problem(launch,path,profile):
    """Reject only definite cold-start failures. Entry still checks again at use."""
    if binding() is not None or locate() or game_pids():return ''
    if not launch:return NEED_GAME
    _,problem=resolve_launcher(path,profile)
    # A client may have appeared while shortcuts were being resolved.
    return '' if problem and (game_pids() or locate()) else problem


@dataclass(frozen=True)
class Cue:
    kind:str
    point:tuple=()
    monthly_days:str=''
    stage:str=''
    account_key:int|None=field(default=None,repr=False)
    missing_caption:bool=field(default=False,compare=False)

    def matches(self,other):
        return (self.kind==other.kind and self.stage==other.stage and self.monthly_days==other.monthly_days
                and self.account_key==other.account_key and self.missing_caption==other.missing_caption
                and len(self.point)==len(other.point)
                and all(abs(a-b)<=8 for a,b in zip(self.point,other.point)))


def reward_label(g):
    """Look for the complete seven-character instruction, even over a visible HUD."""
    roi=g[235:716,190:1090]
    best=0.
    point=()
    for label in REWARD_LABELS:
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(roi,label,cv2.TM_CCOEFF_NORMED))
        if score<.54 or score<=best:continue
        h,w=label.shape
        patch=roi[y:y+h,x:x+w]
        if patch.std()<label.std()*.39:continue
        # Similar prompts can share the prefix. Require the final two glyphs too.
        cut=round(w*5/7)
        tail=cv2.matchTemplate(patch[:,cut:],label[:,cut:],cv2.TM_CCOEFF_NORMED)[0,0]
        if tail<.50:continue
        best=score
        point=(190+x+w//2,235+y+h//2)
    return point,best


def title_caption(tokens):
    parts=sorted((x,y,s) for s,x,y in tokens if 470<=x<=810 and 487<=y<=530)
    if parts and max(y for _,y,_ in parts)-min(y for _,y,_ in parts)>10:return '?'
    return ''.join(game_text.token(s) for _,_,s in parts).upper()


def international_title(rows):
    """Every menu item and version must be present on its own single line."""
    def row(pattern,x1,y1,x2,y2):
        parts=sorted((x,y,s) for s,x,y in rows if x1<=x<=x2 and y1<=y<=y2)
        return (1<=len(parts)<=2 and (len(parts)==1 or
                (abs(parts[0][1]-parts[1][1])<=8 and 12<=parts[1][0]-parts[0][0]<=115))
                and re.fullmatch(pattern,''.join(s for _,_,s in parts),re.I))
    return (row('LogOut|SignOut|登出',1170,287,1275,337)
            and row('Notices?|Announcements?|Bulletins|公告',1140,159,1275,203)
            and row('Settings?|設定|設置',1170,224,1275,269)
            and row('Repair|修復',1170,354,1275,408)
            and row('Exit|Quit|退出|離開',1170,638,1275,693)
            and row(r'(?:版本號|Version|Ver\.?)[:：]?v?\d+(?:\.\d+){2,3}',24,655,205,709))


def _title_subtitle_tail(s,x,y):
    # The small SILVER PALACE subtitle can leave just its final letters
    # in the centre crop. Require their baseline and right-aligned position.
    text=game_text.token(s)
    return (3<=len(text)<6 and 'palace'.endswith(text) and 366<=y<=380
            and abs(x-(692-5*len(text)))<=10)


def _cn_logo_fragment(s,x,y):
    # Animation occasionally drops a glyph. These fragments only permit
    # another read in the logo box. They never stand in for the full logo.
    return (580<=x<=700 and 295<=y<=358 and
            s in ('门银之城','日银之城','银之城','白银城','门银城'))


def title_obstructed(rows,*,cn=False):
    return any(290<x<990 and 130<y<600 and not (515<=x<=765 and 270<=y<=400
               and game_text.token(s) in ('白銀之城','白银之城','silverpalace','silver','palace'))
               and not _title_subtitle_tail(s,x,y)
               and not (cn and _cn_logo_fragment(s,x,y))
               and not (470<=x<=810 and 487<=y<=530) for s,x,y in rows)


# Full headlines only. A bare 充值 / 兑换, a price or an action in the same
# column still vetoes Start. Keep the quoted event name subject to risk checks.
_LAUNCHER_NEWS=re.compile(
    # At small font sizes OCR often reads one or both corner quotes as [].
    r'(?:【(?:公告|活[动動])】)?(?P<name>[「\[][^\[\]「」]{1,24}[」\]])?'
    r'(?:(?:技[术術][测測][试試])?充值返[还還利](?:[领領]取)?(?:[说說]明|公告)'
    r'|(?:限[时時]|累[计計])?充值(?:返[还還利])?活[动動]'
    r'|(?:活[动動])?[奖獎][励勵][兑兌][换換](?:活[动動])?'
    r'|(?:top[-‐‑]?up|recharge)event|rewards?exchange)'
    r'(?:公告|[说說]明|[开開][启啟])?[!。.]*')


def _launcher_risk(rows):
    if not game_text.risk(rows):return False
    # The left carousel and notice list can contain the same headline.
    # Reassemble only neighbouring fragments on one line, never across the
    # centre dialog or the button crop. Keep original OCR order for all vetoes.
    # The ornament before 2026 12.14 can OCR as a dollar sign. Require the
    # exact launch artwork and its date position, not a general price exception.
    release=any(s=='全球公测开启' and 320<=x<=370 and 230<=y<=255 for s,x,y in rows)
    news=set()
    lines=[]
    for i,(s,x,y) in sorted(enumerate(rows),key=lambda item:item[1][2]):
        if release and s=='$202612.14' and 100<=x<=130 and 212<=y<=236:
            news.add(i)
            continue
        if not (30<=x<=460 and 185<=y<=640):continue
        if not lines or y-lines[-1][0]>8:lines.append((y,[]))
        lines[-1][1].append((x,i,game_text.token(s)))
    for y,line in lines:
        line.sort()
        start=0
        for end,(x,_,_) in enumerate(line,1):
            # Match the entire run, not a substring of e.g. 立即 + 充值活动.
            if end<len(line) and 12<=line[end][0]-x<=90:continue
            run=line[start:end]
            start=end
            match=_LAUNCHER_NEWS.fullmatch(''.join(part for _,_,part in run))
            if match and not (match['name'] and game_text.risk([(match['name'],x,y)])):
                news.update(i for _,i,_ in run)
    return not news or game_text.risk([row for i,row in enumerate(rows) if i not in news])


def launcher_buttons(rows):
    # OCR can split a spaced caption. Only join adjacent words on the same
    # button line, and keep multiple matches ambiguous even on a crop retry.
    labels={'启动游戏','开始游戏','进入游戏','啟動遊戲','開始遊戲','進入遊戲','startgame','launchgame'}
    area=sorted(((s.casefold(),x,y) for s,x,y in rows if 955<=x<=1240 and 510<=y<=654),
                key=lambda row:row[1])
    points=[(x,y) for s,x,y in area if s in labels]
    for i,(left,x,y) in enumerate(area):
        if left not in ('启动','开始','进入','啟動','開始','進入','start','launch'):continue
        for right,u,v in area[i+1:]:
            if abs(y-v)>10:continue
            if left+right in labels and 16<=u-x<=105:
                points.append(((x+u)//2,(y+v)//2))
            break
    return points


def classify(rows,launcher=False,reward=(),*,international=False,read_title=None,read_logo=None,read_button=None):
    """OCR centres use 1280 x 720 coordinates. Only positive matches can click."""
    rows=[(re.sub(r'\s+','',s),x,y) for s,x,y in rows]
    words=''.join(s for s,_,_ in rows)
    def one(pattern,x1,y1,x2,y2):
        pts=[(x,y) for s,x,y in rows if x1<=x<=x2 and y1<=y<=y2 and re.fullmatch(pattern,s)]
        return pts[0] if len(pts)==1 else ()
    warnings=game_text.warning_text(rows)
    if ACCOUNT.search(warnings):return Cue('auth')
    if REVIEW.search(warnings):return Cue('review')
    if re.search(r'[选選][择擇]角色|[创創]建角色|角色命名|输入(?:名字|姓名)|'
                 r'(?:choose|select|create)(?:a|your)?character|enter(?:your)?name|charactername',warnings):
        return Cue('auth',stage='character')
    # Resource verification is not a request for an account verification code.
    # Only the exact progress line is exempt from the broad identity check.
    progress=[] if launcher else [(i,m.lastgroup) for i,(s,x,y) in enumerate(rows)
                                 if 275<=x<=1005 and (m:=EN_PROGRESS.fullmatch(s))]
    non_progress=[row for i,row in enumerate(rows) if i!=progress[0][0]] if len(progress)==1 else rows
    handoff=game_text.identity_prompt(non_progress)
    if handoff:return Cue(handoff)
    if any(s in ('邮箱登录','第三方登录','邮箱验证码') for s,_,_ in rows):return Cue('auth')
    # Some OCR passes drop the initial horizontal stroke in 一键登录.
    login=one('一?键登[录陆]',588,432,692,475)
    if not launcher and login and one('登[录陆]其他[账帐]号',560,477,720,513):
        if progress:return Cue('saved_login')
        # Use the masked phone only to compare two frames, never in logs.
        accounts=[(s,x,y) for s,x,y in rows if re.fullmatch(r'1\d{2}\*{4}\d{4}',s)]
        other=[row for row in rows if not re.fullmatch('一?键登[录陆]|登[录陆]其他[账帐]号',row[0])]
        if (len(accounts)==1 and 487<=accounts[0][1]<=595 and 311<=accounts[0][2]<=340
                and not game_text.risk(rows) and not game_text.update_conflict(other)
                and not re.search('Confirm|Accept|Agree|Continue',words,re.I)
                and not re.search('提示|确认|取消|注册|重试|同意|协议|验证|切换账号|是否|支付|购买|异常',
                                  words.replace('适龄提示',''))):
            return Cue('saved_login',login,account_key=hash(accounts[0][0]))
        return Cue('saved_login')
    if any(s in ('登录','登陆','立即登录','一键登录','注册','登录其他账号','登录其他帐号') for s,_,_ in rows):
        return Cue('auth')
    if progress:
        if (len(progress)!=1 or game_text.risk(non_progress) or game_text.SPENDING.search(warnings)
                or OTHER_ACTION.search(warnings)):return Cue('idle')
        return Cue(progress[0][1])
    if launcher:
        if re.search('游戏运行中|正在启动|下载中|更新中|正在更新|校验中|遊戲運行中|正在啟動|下載中|校驗中|GameRunning|StartingGame|'
                     'Downloading|Updating|Verifying',words,re.I):return Cue('busy')
        if re.search('登入|驗證碼|隱私政策|使用者協議|選擇伺服器|SignIn|LogIn|VerificationCode|UserAgreement|PrivacyPolicy|SwitchAccount',words,re.I):
            return Cue('review')
        if OTHER_ACTION.search(warnings):return Cue('review',stage='action_or_error')
        if _launcher_risk(rows):return Cue('review',stage='risk')
        buttons=launcher_buttons(rows)
        if not buttons and read_button:
            # Don't combine partial captions from two independent OCR passes.
            return classify(read_button(),True)
        return Cue('start',buttons[0]) if len(buttons)==1 else Cue('idle')
    update=game_text.update_button(rows)
    if update:
        if '确认' in words or game_text.update_conflict(rows):
            return Cue('idle')
        return Cue('confirm',update)
    if game_text.risk(rows):return Cue('idle')
    if one('提示',565,224,717,297) and one('更新已完成[，,]?请重新启动游戏[。!！]?',433,325,849,390):
        btn=one('确认',583,448,705,498)
        if (btn and words.count('确认')==1 and 'confirm' not in words.casefold()
                and not game_text.update_conflict(rows)):
            return Cue('confirm',btn)
    if game_text.SPENDING.search(warnings) or OTHER_ACTION.search(warnings):return Cue('idle')
    if re.search('提示|退出游戏[？?]|选择角色|创建角色|切换账号登录|重试|删除角色',words.replace('适龄提示','')):
        return Cue('idle')
    if re.search('资源下载并解压|(?:校验|检查)资源完整性|资源校验中|正在检查更新|检查资源更新|正在更新资源',words):
        return Cue('resources')
    if re.search('正在加载|载入中|加载中|正在编译着色器',words) or one('重归白银城',15,584,219,680):
        return Cue('loading')
    if one('(?:正在)?连接中[.。…]*|连接成功',500,78,780,135):return Cue('connecting')
    if re.search('重新挑战|放弃|营业完成|营业失败|经营评分|完成订单数量',words):
        return Cue('idle')
    if re.search('登入|驗證碼|SignIn|LogIn|VerificationCode|SwitchAccount',words,re.I):
        return Cue('auth')
    if re.search('隱私政策|使用者協議|UserAgreement|PrivacyPolicy',words,re.I):
        return Cue('review')
    if re.search('Confirm|Cancel|Purchase|BuyNow|SelectCharacter|Reconnecting|Connecting|Loading|Error|Maintenance|Retry|確認|購買|載入中|連線中',words,re.I):
        return Cue('idle')
    card='点击领取' in words or '点击空白区域关闭' in words
    prompt=one(CONTINUE,215,240,1065,710)
    if card or reward or prompt:
        # A matched footer or a template must not bypass a second dialog.
        # Exclude only entire known headings, never a partial OCR match.
        body=[row for row in rows if row[0] not in RECEIPT_HEADINGS]
        if game_text.dialog_conflict(body,'receipt'):return Cue('idle')
    if card:
        days=[match[1] for s,x,y in rows if 575<=x<=737 and 174<=y<=225
              and (match:=re.fullmatch(r'剩余天数[:：]?([0-9]{1,4})天?',s))]
        # The post-claim card retains the same artwork and remaining days.
        # Only the footer distinguishes it from the pending claim.
        if len(days)!=1 or CONTINUE in words or reward:return Cue('idle')
        if words.count('点击领取')+words.count('点击空白区域关闭')!=1:return Cue('idle')
        for kind,label in (('monthly','点击领取'),('monthly_close','点击空白区域关闭')):
            point=one(label,582,539,698,592)
            if point:return Cue(kind,point,days[0])
        return Cue('idle')
    if reward or prompt:
        if reward and prompt and any(abs(a-b)>20 for a,b in zip(reward,prompt)):
            return Cue('idle')
        return Cue('reward',reward or prompt)
    if game_text.update_conflict(rows):return Cue('idle')
    # International variants have no authority to select a server or account.
    # A complete, unobstructed menu without the caption permits only a wake.
    if international_title(rows):
        if title_obstructed(rows):return Cue('idle')
        caption=title_caption(rows)
        # A blinking caption may only be partly legible in the full-frame pass.
        # Reread the whole label. Never assemble a click from two partial reads.
        if read_title and caption in TITLE_RETRY_CAPTIONS:
            local=read_title()
            if game_text.update_conflict(local):return Cue('idle')
            caption=title_caption(local) or caption
        if caption=='CLICKTOSTART':return Cue('enter',TITLE_POINT)
        return Cue('idle') if caption else Cue('idle',stage='title_hint')
    # The simplified Chinese title has an English caption, often split into 2–3 OCR boxes.
    if (one('登出',1190,287,1275,337) and one('公告',1190,159,1275,203)
            and one('设置',1190,224,1275,269)):
        full_menu=(one('修复',1190,354,1275,408) and one('退出',1190,638,1275,693)
                   and one(r'版本号[:：]\d+(?:\.\d+){2,3}',24,655,205,709))
        # Only the Global client's fixed region badge can be excluded from
        # both obstruction checks. Keep all rows for warnings and captions.
        badge=None
        if international and full_menu:
            badges=[row for row in rows if game_text.token(row[0])=='asia']
            if len(badges)==1 and 620<=badges[0][1]<=660 and 580<=badges[0][2]<600:
                badge=badges[0]
        title_rows=[row for row in rows if row!=badge] if badge else rows
        if title_obstructed(title_rows,cn=True):return Cue('idle')
        caption=title_caption(rows)
        if caption=='CLICKTOSTART':
            return Cue('enter',TITLE_POINT)
        # A cropped caption cannot override a different control on the full frame.
        if badge and caption not in TITLE_RETRY_CAPTIONS:return Cue('idle')
        retry=read_title() if read_title else []
        if game_text.update_conflict(retry):return Cue('idle')
        local=title_caption(retry)
        if local=='CLICKTOSTART':
            return Cue('enter',TITLE_POINT)
        # CN 1.0.0.36 can show the title without any start caption. Only
        # accept the unobstructed logo, complete side menu and version footer.
        if (not caption and not local and full_menu
                and not re.search('登录|登陆|账号|帐号|验证|协议|连接|异常|断线|错误|维护|重连',words)
                and not any(290<x<990 and 130<y<600
                            and not (580<=x<=700 and 295<=y<=358 and s=='白银之城')
                            and not _cn_logo_fragment(s,x,y)
                            and not (560<=x<=720 and 355<=y<=390 and s.upper()=='SILVERPALACE')
                            for s,x,y in title_rows)):
            logo=one('白银之城',580,295,700,358) or (read_logo() if read_logo else False)
            if logo is None:return Cue('idle')  # An obstructed crop cannot authorize a wake.
            if logo:return Cue('enter',TITLE_POINT,missing_caption=True)
            # A complete side menu and version footer allow a wake only.
            # Missing logo and caption must never authorize a click.
            return Cue('idle',stage='title_hint')
        # The badge exemption cannot authorize a generic Chinese entry button.
        if badge:return Cue('idle')
    btn=one(ENTRY,275,414,1205,693)
    if btn:
        # A plain start button inside an event is not sufficient.
        text=next(s for s,x,y in rows if (x,y)==btn)
        if text in ('继续','进入','开始'):return Cue('idle')
        if '白银之城' in words or re.search('服务器|区服|切换账号|切换帐号|选择大区|版本号|健康游戏忠告',words) or (
                440<=btn[0]<=840 and btn[1]>505 and text in ('点击进入游戏','点击屏幕进入游戏','点击任意位置进入游戏','点击任意处进入游戏','点击屏幕进入','点击任意位置进入','点击任意处进入')):
            return Cue('enter',btn)
    return Cue('idle')


def recognize(img,launcher,reader,international=False):
    if img is None:return Cue('idle')
    h,width=img.shape[:2]
    if launcher:
        if width<900 or h<500 or abs(width/h-16/9)>.09:return Cue('idle')
    else:
        try:img=game_frame(img)
        except ValueError:return Cue('idle')
    small=cv2.resize(img,(1280,720),interpolation=cv2.INTER_AREA) if launcher else task_frame(img)
    if not launcher:
        g=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
        point,score=reward_label(g)
        state=page(g)
        if not point and state=='world':return Cue('world')
        # When the upper shortcuts collapse, only the Alt key remains. Do not
        # treat the Alt key on a title screen or an isolated Tab hint as entry.
        from daily_vision import compact_hud,world_key
        if not point and not state and compact_hud(g):return Cue('world')
        if not point and not state and world_key(g,'mini_tab') and world_key(g,'mini_h'):
            alt=reader.words(small,1196,53,1252,86,.75,4)
            if any(s.strip().lower()=='alt' and 1207<=x<=1244 and 58<=y<=80 for s,x,y in alt):
                return Cue('world')
        center=reader.words(small,350,200,930,513,.82,1.75)
        decision=classify(center)
        if decision.kind=='saved_login' and decision.point:
            # Check the rest of the screen for a verification or agreement overlay.
            full=reader.words(small,0,0,1280,720,.79)
            # Keep warnings even when only the full scan saw them inside
            # the panel. Exclude duplicate readings of its three anchors.
            extra=[(s,x,y) for s,x,y in full if not (350<=x<=930 and 200<=y<=513
                   and (re.fullmatch('一?键登[录陆]|登[录陆]其他[账帐]号',s) or hash(s)==decision.account_key))]
            return classify(center+extra)
        if decision.kind=='confirm':
            # The dialog crop can hide a second button, payment or consent text.
            # Merge only new evidence. A second OCR pass must never promote a
            # different click through the update branch.
            full=reader.words(small,0,0,1280,720,.79)
            extra=[(s,x,y) for s,x,y in full if not any(
                game_text.token(s)==game_text.token(t) and abs(x-u)<=16 and abs(y-v)<=12
                for t,u,v in center)]
            merged=classify(center+extra)
            if merged.kind in (*LOGIN_HINTS,'review'):return Cue(merged.kind)
            return decision if merged==decision else Cue('idle')
        if decision.kind in (*LOGIN_HINTS,'review'):return decision
        if game_text.risk(center) or OTHER_ACTION.search(game_text.warning_text(center)):return Cue('idle')
        receipt_only=game_text.update_conflict(center)
        if receipt_only:
            # A reward heading conflicts with restart and title prompts. Only
            # allow a separate pass to verify the actual card or receipt below.
            other=[row for row in center if game_text.token(row[0]) not in RECEIPT_HEADINGS]
            if len(other)==len(center) or game_text.update_conflict(other):return Cue('idle')
        if point:
            x,y=point
            local=reader.words(small,x-153,max(0,y-37),x+153,min(720,y+37),.75,2)
            if game_text.update_conflict(local) or OTHER_ACTION.search(game_text.warning_text(local)):
                return Cue('idle')
            phrase=''.join(re.sub(r'\s+','',s) for s,u,v in sorted(local,key=lambda row:row[1])
                           if abs(v-y)<18 and abs(u-x)<125)
            # A strong font match survives blinking text even without a legible OCR result.
            if phrase==CONTINUE or (score>=.78 and not re.search('关闭|退出|领取|确认',phrase)):
                rows=reader.words(small,0,0,1280,720,.79)
                return classify(rows+center,reward=point)
    def read_title():
        rows=reader.words(small,466,478,815,542,.78,2.5)
        if title_caption(rows)=='CLICKTOSTART' or game_text.update_conflict(rows):return rows
        return reader.words(small,470,480,810,537,.78,1.5) or rows
    def read_logo():
        # Animation behind the lettering can hide the logo from full-frame OCR.
        labels=reader.words(small,450,230,835,420,.70,1)
        if title_obstructed(labels,cn=True) or game_text.update_conflict(labels):return None
        return any(s=='白银之城' and 580<=x<=700 and 295<=y<=358 for s,x,y in labels)
    def read_button():
        return reader.words(small,870,480,1280,690,.79,2)
    full=reader.words(small,0,0,1280,720,.79)
    if not launcher and receipt_only:
        receipt=classify(full)
        return receipt if receipt.kind in (*CARDS,'reward',*LOGIN_HINTS,'review') else Cue('idle')
    cue=classify(full,launcher,international=international,read_title=read_title,
                 read_logo=read_logo,read_button=read_button)
    if not launcher and (cue.stage=='title_hint' or cue.kind=='enter' and cue.point==TITLE_POINT):
        # A partial prompt is not a blank title. A conflicting control in the
        # crop must not be overridden by a complete Global full-frame caption.
        cropped=title_caption(center)
        if cropped and (cue.missing_caption or international and cue.stage=='title_hint'):
            return Cue('idle')
        if international and cropped!='CLICKTOSTART' and cropped not in TITLE_RETRY_CAPTIONS:
            return Cue('idle')
        menu=[(re.sub(r'\s+','',s),x,y) for s,x,y in full]
        if title_obstructed(center,cn=not international_title(menu)):return Cue('idle')
    return cue


class Flow:
    """Require two matching frames. Only persistent entry and reward prompts may retry once."""
    def __init__(self):
        self.previous=None
        self.used=set()
        self.pending_enter=None
        self.monthly_time=None
        self.reward_clicks=0
        self.reward_time=0.
        self.restarted=False
        self.wait_exit=None
        self.wait_spawn=0.
        self.exited_at=None

    def stable(self,identity,cue):
        previous=self.previous
        self.previous=(identity,cue)
        if cue.kind=='connecting' and self.pending_enter:
            # A connection attempt can drop back to the same title. Delay
            # the single retry until five seconds after the last such frame.
            self.pending_enter=(*self.pending_enter[:2],time.monotonic())
        if cue.kind in ('loading','resources','world',*CARDS,'reward','confirm','resume'):
            self.pending_enter=None
        if not previous or previous[0]!=identity:return False
        return previous[1].matches(cue)

    def mark(self,identity,action,now,point=()):
        if action=='enter':
            self.pending_enter=None if (identity,action) in self.used else (identity,point,now)
        self.previous=None
        self.used.add((identity,action))
        if action in CARDS:self.monthly_time=now
        if action=='reward':
            self.reward_clicks+=1
            self.reward_time=now
        if action=='confirm':
            self.restarted=True
            self.wait_exit=identity[1],now
        if action=='start':self.wait_spawn=now+70

    def can_send(self,identity,cue):
        if cue.missing_caption:return False
        if cue.kind=='saved_login':
            return bool(cue.point and cue.account_key is not None and (identity,cue.kind) not in self.used)
        if cue.kind=='enter' and self.pending_enter:
            who,point,when=self.pending_enter
            return (who==identity and time.monotonic()-when>=5 and len(point)==len(cue.point)==2
                    and all(abs(a-b)<=8 for a,b in zip(point,cue.point)))
        if cue.kind=='monthly':return self.monthly_time is None
        if cue.kind=='reward':
            return self.reward_clicks<2 and (not self.reward_clicks or time.monotonic()-self.reward_time>=2.)
        return (cue.kind in BUTTONS and (identity,cue.kind) not in self.used
                and not (cue.kind=='confirm' and self.restarted))


def multiple_game_windows():
    windows=[]
    w.EnumWindows(lambda h,_:windows.append(h) if is_game(h) else None,None)
    return len(windows)>1


def sole_current_game(pids):
    """Only ignore older, windowless clients. A minimized game still counts."""
    h=locate()
    if not h:return None
    try:
        _,pid=owner(h)
        if pid not in pids:return None
        started=psutil.Process(pid).create_time()
        if any(psutil.Process(other).create_time()>=started for other in pids-{pid}):
            return None
        windows=[]
        w.EnumWindows(lambda handle,_:windows.append(handle),None)
        for other in windows:
            if other!=h and w.GetClassName(other)=='UnrealWindow' and owner(other)[1] in pids:
                return None
        return h,pid,started
    except (w.error,psutil.Error):
        return None


def is_launcher(hwnd,path):
    try:
        if not path or not w.IsWindowVisible(hwnd):return False
        title=launcher_title(w.GetWindowText(hwnd))
        if title not in LAUNCHER_TITLES:return False
        proc=psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1])
        name=proc.name().lower()
        if name not in LAUNCHER_NAMES:return False
        selected=Path(path).resolve()
        selected_name=selected.name.lower()
        if selected_name not in LAUNCHER_NAMES:return False
        if title.endswith('global') and LAUNCHER in (name,selected_name):return False
        # Named launchers can move between version directories. A generic
        # Launcher.exe must match the selected installation by path.
        if selected_name!=STUB and name!=STUB:return name==selected_name
        exe=Path(proc.exe()).resolve()
        if exe.name.lower()!=name:return False
        if name==STUB:return exe==Path(launcher_entry(selected))
        return selected.parent in (exe.parent,exe.parent.parent)
    except (psutil.Error,w.error,OSError):return False


def game_channel(pid):
    """Only infer from a client installed beneath an identifiable launcher."""
    try:
        exe=Path(psutil.Process(pid).exe()).resolve()
        if exe.name.lower()==GAME and exe.parent.match('SilverPalace/Binaries/Win64') and len(exe.parents)>4:
            stub=exe.parents[4]/'Launcher.exe'
            if stub.is_file():return launcher_channel(stub)
    except (OSError,psutil.Error):
        pass
    return None


def launcher_window(path):
    found=[]
    w.EnumWindows(lambda h,_:found.append(h) if is_launcher(h,path) else None,None)
    if len(found)>1:raise RuntimeError('发现多个启动器窗口，请只保留一个')
    return found[0] if found else 0


def owner(h):
    return h,win32process.GetWindowThreadProcessId(h)[1]


def focus(h):
    if w.IsIconic(h):w.ShowWindow(h,9)
    if w.GetForegroundWindow()!=h:
        try:w.SetForegroundWindow(h)
        except w.error:pass
    return w.GetForegroundWindow()==h


def pressed():
    return any(down(k) for k in (1,2,4,16,17,18,91,92,hotkey_vk()))


def _input_stamp():
    try:
        stamp=win32api.GetLastInputInfo()
        return stamp if type(stamp) is int else None
    except (OSError,win32api.error):
        return None


def wake_login_cursor(identity,stop,*,mouse_guard=False,until=None,allow_visible=False,child_layout=None):
    """True after a move, False if unnecessary, None to discard a stale frame."""
    h=identity[0]
    def ready():
        return (not stop.is_set() and w.GetForegroundWindow()==h and is_game(h)
                and owner(h)==identity and not read_only(h) and not w.IsIconic(h)
                and w.IsWindowEnabled(h) and not pressed()
                and (until is None or (time.monotonic()<until and not down(hotkey_vk()))))
    try:
        initial=w.GetCursorInfo()
        if not isinstance(initial,tuple) or len(initial)!=3:return False
        flag,_,pos=initial
        reposition=None
        # A visible cursor may belong to another app even when the game is
        # foreground. Only nudge on a title hint, over the game itself, or
        # inside an isolated managed child session when the target is uncovered.
        if flag:
            if flag!=1 or not allow_visible:return False
            if w.WindowFromPoint(pos)!=h:
                from managed_session import active_child_session
                if child_layout is None or not active_child_session():return False
                x,y=client_point(child_layout,(1286,1018))
                if not (0<=x<child_layout.width and 0<=y<child_layout.height):return False
                if w.GetClientRect(h)!=(0,0,child_layout.width,child_layout.height):return False
                goal=w.ClientToScreen(h,(x,y))
                if w.WindowFromPoint(goal)!=h:return False
                reposition=goal
        if not ready():return None
        last=win32api.GetLastInputInfo()
        if reposition is not None and type(last) is not int:return False
        def unchanged():
            current=w.GetCursorInfo()
            if not isinstance(current,tuple) or len(current)!=3:return False
            state,_,here=current
            if state!=flag:return False
            if not flag:return True
            if here!=pos:return False
            if reposition is not None:
                from managed_session import active_child_session
                return (active_child_session() and w.WindowFromPoint(reposition)==h
                        and w.GetClientRect(h)==(0,0,child_layout.width,child_layout.height))
            return w.WindowFromPoint(here)==h
        if (stop.wait(.35) or last!=win32api.GetLastInputInfo()
                or not unchanged() or not ready()):return None
        moved=False
        with mouse_gesture(h,mouse_guard,foreground=True):
            if (flag or mouse_guard or until is not None) and (not ready() or not unchanged()):return None
            if flag and last!=win32api.GetLastInputInfo():return None
            try:
                if reposition is not None:
                    win32api.SetCursorPos(reposition)
                    moved=True
                    if not ready() or w.GetCursorPos()!=reposition or w.WindowFromPoint(reposition)!=h:
                        return None
                win32api.mouse_event(wc.MOUSEEVENTF_MOVE,3,0,0,0)
            finally:
                if moved and w.GetForegroundWindow()==h and not pressed():
                    here=w.GetCursorPos()
                    if here in (reposition,(reposition[0]+3,reposition[1])):
                        win32api.SetCursorPos(pos)
        return True
    except (OSError,win32api.error):
        return False


def _child_title_input():
    """A change to real input or the active Windows session invalidates a delayed wake."""
    from managed_session import active_child_session
    if not active_child_session():return None
    return _input_stamp()


def wake_child_title_cursor(client,layout,stop,*,until=None,retry_input=None,mouse_guard=False):
    """Nudge the cursor inside an isolated child session without changing focus.

    Returns one of: 'no_desktop', 'input_blocked', 'sent_visible', 'sent_hidden'.
    """
    from managed_session import active_child_session
    if not active_child_session():return 'no_desktop'
    h=client[0]
    try:foreground=w.GetForegroundWindow()
    except (OSError,win32api.error):return 'input_blocked'
    def ready():
        return (active_child_session() and not stop.is_set() and not pressed() and not down(hotkey_vk())
                and is_game(h) and locate()==h and game_identity(h)==client
                and not read_only(h) and not w.IsIconic(h) and w.IsWindowEnabled(h)
                and w.GetForegroundWindow()==foreground and foreground!=h
                and w.GetClientRect(h)==(0,0,layout.width,layout.height)
                and (until is None or time.monotonic()<until))
    try:
        initial=w.GetCursorInfo()
        if not isinstance(initial,tuple) or len(initial)!=3:return 'no_desktop'
        flag,_,pos=initial
        if flag not in (0,1):return 'input_blocked'
        last=_child_title_input()
        if last is None:return 'no_desktop'
        if retry_input is not None and last!=retry_input:return 'input_blocked'
        if not ready():return 'input_blocked'
        x,y=client_point(layout,(1286,1018))
        if not (0<=x<layout.width and 0<=y<layout.height):return 'input_blocked'
        goal=w.ClientToScreen(h,(x,y))
        if w.WindowFromPoint(goal)!=h:return 'input_blocked'
        def unchanged():
            current=w.GetCursorInfo()
            if not isinstance(current,tuple) or len(current)!=3:return False
            state,_,here=current
            return state==flag and here==pos and w.WindowFromPoint(goal)==h
        if stop.wait(.12) or _child_title_input()!=last or not unchanged() or not ready():
            return 'input_blocked'
        moved=False
        with mouse_gesture(h,mouse_guard,foreground=False):
            if _child_title_input()!=last or not unchanged() or not ready():return 'input_blocked'
            try:
                win32api.SetCursorPos(goal)
                moved=True
                if not ready() or w.GetCursorPos()!=goal or w.WindowFromPoint(goal)!=h:
                    return 'input_blocked'
                win32api.mouse_event(wc.MOUSEEVENTF_MOVE,3,0,0,0)
                stop.wait(.06)
            finally:
                if moved and active_child_session() and w.GetForegroundWindow()==foreground and not pressed():
                    here=w.GetCursorPos()
                    if here in (goal,(goal[0]+3,goal[1])):
                        win32api.SetCursorPos(pos)
        return 'sent_visible' if flag==1 else 'sent_hidden'
    except (OSError,win32api.error):
        return 'input_blocked'


def wake_background_title(client,layout,stop,*,foreground=False,until=None,retry_input=None):
    """Post one client-local move. Never change focus, click or move the cursor."""
    h=client[0]
    def ready():
        return (not stop.is_set() and not pressed() and not down(hotkey_vk())
                and is_game(h) and locate()==h and game_identity(h)==client
                and not read_only(h) and not w.IsIconic(h) and w.IsWindowEnabled(h)
                and (w.GetForegroundWindow()==h)==foreground
                and (not foreground or w.GetCursorInfo()[0]==1)
                and w.GetClientRect(h)==(0,0,layout.width,layout.height)
                and (until is None or time.monotonic()<until))
    try:
        if retry_input is not None and (foreground or _child_title_input()!=retry_input):return False
        if not ready():return False
        # A distinct client coordinate avoids sending the same stationary sample twice.
        x,y=client_point(layout,(1294 if retry_input is not None else 1286,1018))
        if not (0<=x<layout.width and 0<=y<layout.height) or not ready():return False
        if foreground:
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,(y<<16)|x)
            return True
        # A cold start can leave the title animation running but the input
        # prompt asleep. Use the same bounded app-state hint as retry_title,
        # without any mouse button or physical cursor movement. A later
        # decision to enter must use new frames, never this observation.
        target=win32process.GetWindowThreadProcessId(h)
        if target[1]!=client[1] or not ready():return False
        if until is not None and time.monotonic()+TITLE_ACTIVATION_WAIT>=until:return False
        if not _attack_app_state(h,target,True):return False
        try:
            if stop.wait(TITLE_ACTIVATION_WAIT):return False
            if retry_input is not None and _child_title_input()!=retry_input:return False
            if not ready():return False
            w.PostMessage(h,wc.WM_MOUSEMOVE,0,(y<<16)|x)
            stop.wait(.18)
            return True
        finally:
            # A failed restoration cannot undo an already posted move.
            try:_attack_app_state(h,target,False)
            except (OSError,w.error):trace_ui('entry','title_wake','restore_failed')
    except (OSError,w.error):return False


def click(identity,point,shape,stop,valid,background=False,*,idle_cursor=None,mouse_guard=False):
    h=identity[0]
    height,width=physical_shape(shape)
    def safe():
        return (not stop.is_set() and valid(h) and owner(h)==identity and not read_only(h)
                and (w.GetForegroundWindow()!=h)==background and not w.IsIconic(h) and w.IsWindowEnabled(h)
                and not down(hotkey_vk()) and (background or not pressed())
                and w.GetClientRect(h)==(0,0,width,height))
    if not safe():return False
    x,y=client_point(shape,(point[0]*2,point[1]*2))
    if not (0<=x<width and 0<=y<height):return False
    with mouse_gesture(h,mouse_guard,foreground=not background) as active:
        if mouse_guard and not safe():return False
        if background:
            # Never send desktop input to an unrelated foreground application.
            pos=(y<<16)|x
            goal=None
            try:
                if idle_cursor is not None:
                    if active and active():idle_cursor=w.GetCursorPos()
                    if pressed() or w.GetCursorPos()!=idle_cursor or not safe():return False
                    goal=w.ClientToScreen(h,(x,y))
                    win32api.SetCursorPos(goal)
                w.PostMessage(h,wc.WM_MOUSEMOVE,0,pos)
                if stop.wait(.07) or not safe():return False
                if goal is not None and (w.GetCursorPos()!=goal or pressed()):return False
                w.PostMessage(h,wc.WM_LBUTTONDOWN,wc.MK_LBUTTON,pos)
                try:stop.wait(.085)
                finally:
                    if w.IsWindow(h) and owner(h)==identity:
                        w.PostMessage(h,wc.WM_LBUTTONUP,0,pos)
                if goal is not None:stop.wait(.02 if active and active() else .04)
                return True
            finally:
                if goal is not None and w.GetForegroundWindow()!=h and w.GetCursorPos()==goal and not down(1):
                    win32api.SetCursorPos(idle_cursor)
        pos=w.ClientToScreen(h,(x,y))
        if w.WindowFromPoint(pos)!=h:return False
        old=w.GetCursorPos()
        try:
            win32api.SetCursorPos(pos)
            if stop.wait(.07) or not safe() or w.GetCursorPos()!=pos or w.WindowFromPoint(pos)!=h:return False
            send('click',False)
            try:stop.wait(.065)
            finally:send('click',True)
            return True
        finally:
            if w.GetForegroundWindow()==h and w.GetCursorPos()==pos:win32api.SetCursorPos(old)


def dismiss_resume_menu(identity,stop,valid,background=False):
    """Send one Escape key to the pinned game window so a sub-menu can return to the world."""
    h=identity[0]
    def safe():
        return (not stop.is_set() and valid(h) and owner(h)==identity and not read_only(h)
                and (w.GetForegroundWindow()!=h)==background and not w.IsIconic(h) and w.IsWindowEnabled(h)
                and not down(hotkey_vk()) and (background or not pressed()))
    try:
        if not safe():return False
        if background:
            scan=1
            w.PostMessage(h,wc.WM_KEYDOWN,wc.VK_ESCAPE,(scan<<16)|1)
            try:stop.wait(.06)
            finally:
                if w.IsWindow(h) and owner(h)==identity:
                    w.PostMessage(h,wc.WM_KEYUP,wc.VK_ESCAPE,(1<<31)|(1<<30)|(scan<<16)|1)
            return True
        send('menu',False)
        try:stop.wait(.06)
        finally:send('menu',True)
        return True
    except (OSError,w.error):return False


def retry_monthly(identity,cue,layout,stop,refresh,*,cursor_sync=True,mouse_guard=False):
    """Retry a verified monthly page once without taking foreground focus."""
    if cue.kind not in CARDS or not cue.monthly_days or not cue.point:return 'changed'
    return _retry_background(identity,cue,layout,stop,refresh,cursor_sync,mouse_guard=mouse_guard)


def retry_monthly_foreground(identity,cue,layout,stop,refresh,*,mouse_guard=False,idle_input=None,valid=None):
    """Retry a verified foreground monthly page once after idle stability checks."""
    if cue.kind not in CARDS or not cue.monthly_days or not cue.point:return 'changed'
    h=identity[0]
    if valid is None:valid=is_game
    def ready():
        return (not stop.is_set() and valid(h) and owner(h)==identity and locate()==h
                and not read_only(h) and w.GetForegroundWindow()==h and not w.IsIconic(h)
                and w.IsWindowEnabled(h) and not pressed() and not down(hotkey_vk())
                and w.GetClientRect(h)==(0,0,layout.width,layout.height))
    if not ready():return 'changed'
    stamp=_input_stamp()
    if stamp is None or (idle_input is not None and stamp!=idle_input):return 'changed'
    try:
        cursor=w.GetCursorPos()
    except (OSError,win32api.error):
        return 'changed'
    if stop.wait(.35) or not ready():return 'changed'
    try:
        if _input_stamp()!=stamp or w.GetCursorPos()!=cursor:return 'changed'
    except (OSError,win32api.error):
        return 'changed'
    if not refresh():return 'changed'
    try:
        if not ready() or _input_stamp()!=stamp or w.GetCursorPos()!=cursor:return 'changed'
    except (OSError,win32api.error):
        return 'changed'
    return 'sent' if click(identity,cue.point,layout,stop,valid,False,mouse_guard=mouse_guard) else 'changed'


def retry_title(identity,cue,layout,stop,refresh,*,cursor_sync=True,mouse_guard=False,valid=None):
    if cue.kind!='enter' or cue.missing_caption or not cue.point:return 'changed'
    return _retry_background(identity,cue,layout,stop,refresh,cursor_sync,mouse_guard=mouse_guard,valid=valid)


def retry_confirm(identity,cue,layout,stop,refresh,*,cursor_sync=True,mouse_guard=False):
    if cue.kind!='confirm' or not cue.point:return 'changed'
    return _retry_background(identity,cue,layout,stop,refresh,cursor_sync,mouse_guard=mouse_guard)


def _retry_background(identity,cue,layout,stop,refresh,cursor_sync,*,mouse_guard=False,valid=None):
    h=identity[0]
    def ready():
        return (not stop.is_set() and is_game(h) and owner(h)==identity and not read_only(h)
                and w.GetForegroundWindow()!=h and not w.IsIconic(h) and w.IsWindowEnabled(h)
                and w.GetClientRect(h)==(0,0,layout.width,layout.height))
    if not ready():return 'changed'
    old=None
    if cursor_sync:
        old=w.GetCursorPos()
        if pressed():return 'busy'
        if not mouse_guard:
            last=win32api.GetLastInputInfo()
            if stop.wait(.35) or old!=w.GetCursorPos() or last!=win32api.GetLastInputInfo():
                return 'busy'
    # OCR stays outside the hook. A protected click snapshots the new position
    # once the guard is active. Without it, never chase a moving cursor.
    if not ready() or not refresh() or not ready():return 'changed'
    if cursor_sync and not mouse_guard and (old!=w.GetCursorPos() or last!=win32api.GetLastInputInfo()):return 'changed'
    # As on the title screen, a background client can ignore aligned mouse
    # messages. Scope the app notification to the one verified retry.
    target=win32process.GetWindowThreadProcessId(h)
    if target[1]!=identity[1] or not _attack_app_state(h,target,True):return 'changed'
    try:
        if stop.wait(.12) or not ready():return 'changed'
        # The claim and close buttons occupy the same spot. A delayed first
        # click may have advanced the card while the client resumed rendering.
        if cue.kind in (*CARDS,'confirm','enter') and (not refresh() or not ready()):return 'changed'
        if cursor_sync and not mouse_guard and (old!=w.GetCursorPos() or last!=win32api.GetLastInputInfo()):return 'changed'
        sent=click(identity,cue.point,layout,stop,valid or is_game,True,idle_cursor=old,mouse_guard=mouse_guard)
        if sent:stop.wait(.15)
    finally:
        _attack_app_state(h,target,False)
    return 'sent' if sent else 'changed'


def config_error(rows,width,height):
    # Only the launcher's own -25 information dialog, never an account prompt.
    if len(rows)!=3 or rows[0][0]!='获取配置异常':return
    if not re.fullmatch(r'请稍后重试或联系客服[。.]?[(（]-25[)）]',rows[1][0]):return
    text,x,y=rows[2]
    if text=='好的' and .4*width<x<.6*width and .75*height<y<.91*height:
        return round(x*1280/width),round(y*720/height)


def launcher_popup(parent,background):
    h=w.GetForegroundWindow()
    if background and not w.IsWindowEnabled(parent):
        h=w.GetWindow(parent,wc.GW_ENABLEDPOPUP)
    if (h and h!=parent and w.GetWindow(h,wc.GW_OWNER)==parent
            and owner(h)[1]==owner(parent)[1] and w.IsWindowVisible(h)):
        return h


def dismiss_config_error(parent,path,stop,background=False,*,mouse_guard=False):
    if not is_launcher(parent,path):return False
    h=launcher_popup(parent,background)
    def valid(k):
        return is_launcher(parent,path) and launcher_popup(parent,background)==k
    if not h or not valid(h) or read_only(h):return False
    identity=owner(h)
    bg=background and w.GetForegroundWindow()!=h
    cap=Capture(validator=valid)
    try:
        img=cap.grab(h)
        height,width=img.shape[:2]
        if not 1.45<width/height<1.65:return False
        reader=Vision()
        point=config_error(reader.words(img,0,0,width,height,.78,2),width,height)
        if not point or stop.wait(.08):return False
        captured=time.monotonic()
        fresh=cap.grab(h)
        if img.shape!=fresh.shape:return False
        confirm=config_error(reader.words(fresh,0,0,width,height,.78,2),width,height)
        if not confirm or max(abs(a-b) for a,b in zip(confirm,point))>6:return False
        if time.monotonic()-captured>INPUT_FRAME_MAX_AGE:return False
        return click(identity,confirm,img.shape,stop,valid,bg,mouse_guard=mouse_guard)
    except RuntimeError:
        return False
    finally:cap.close()


class Entry(QObject):
    progress=Signal(str)
    login_required=Signal()
    finished=Signal(str)

    def __init__(self):
        super().__init__()
        self.stop=threading.Event()
        self.thread=None
        self.login_sent=None
        self.run_identity=None
        self.run_uid=''

    def start(self,path,folder):
        if self.thread and self.thread.is_alive():return
        self.login_sent=None
        self.stop.clear()
        self.thread=threading.Thread(target=self.run,args=(path,folder),name='SP-entry',daemon=True)
        self.thread.start()

    def stopped(self):return STOP

    def detect(self,img,launcher,reader):
        international=not launcher and getattr(self,'server_profile',DEFAULT_SERVER).international
        if international:return recognize(img,launcher,reader,international)
        return recognize(img,launcher,reader)

    def run(self,path,folder):
        # These belong to one user request, including all of its outer retries.
        self.run_identity=None
        self.run_uid=''
        pythoncom.CoInitialize()
        try:
            def notice(text):self.progress.emit(text)
            try:
                result=resilience.run_with_retry(lambda:self.loop(path,folder),stop=self.stop,
                                                 label='任务',notify=notice,recover_stalls=True,
                                                 on_retry=lambda:notice('自动继续任务 · 正在重新识别当前画面'))
            except (w.error,psutil.Error,PermissionError):
                result='窗口已变化或权限不足，请核对游戏与助手的权限'
            except RuntimeError as exc:
                text=str(exc)
                # Keep the whole reason + failing location for retry pauses.
                result=text[:240] if resilience.is_retry_exhausted_message(text) else text[:90]
            except Exception as exc:
                result='进入游戏中止 · '+type(exc).__name__
        finally:
            self.run_uid=''
            self.run_identity=None
            pythoncom.CoUninitialize()
        self.finished.emit(self.stopped() if self.stop.is_set() else result)

    def loop(self,path,folder):
        retry_identity=self.run_identity
        retry_uid=self.run_uid
        self.ready_owner=None
        background=getattr(getattr(self,'plan',None),'background',False)
        mouse_guard=getattr(getattr(self,'plan',None),'mouse_guard',False)
        monthly_enabled=getattr(getattr(self,'plan',None),'monthly_prompt',True)
        profile=getattr(self,'server_profile',DEFAULT_SERVER)
        def sample_uid():
            return read_uid(task_frame(img),reader,digits=len(profile.uid) or 10)
        login_seen=False
        first_uid=''
        uid_rechecks=0
        uid_page=None
        retry_uid_misses=0
        retry_uid_escs=0
        monthly_at=None
        monthly_owner=None
        reward_owner=None
        monthly_uid=''
        card_operation=None
        def finish_card(reason):
            nonlocal card_operation
            if card_operation:card_operation.finish(reason)
            card_operation=None
        self.game_launcher_path=None  # An existing client can belong to another installation.
        valid_path=None
        valid_launcher=lambda h:is_launcher(h,valid_path)
        cams=(Capture(),Capture(validator=valid_launcher))
        flow=Flow()
        pending_card=None
        fg_pending_card=None
        pending_confirm=None
        card_retried=set()
        allow_start=(not retry_identity and getattr(getattr(self,'plan',None),'launch',True)
                     and not getattr(self,'account_locked',False))
        # This is independent of permission to enter an existing title page.
        running_only=getattr(getattr(self,'plan',None),'running_game_only',False) is True
        previous_layout=None
        last=''
        def show(text):
            nonlocal last
            if text!=last:
                last=text
                self.progress.emit(text)
        show('正在检查游戏进程和窗口')
        reader=None
        opened=False
        started=time.monotonic()
        next_diagnosis=started+5
        deadline=started+300
        loading_limit=started+1200
        overlap_since=None
        candidate=None
        checked_clients=set()
        cn_client=global_client=None
        child_wake=None
        child_cursor_wake=None
        focus_tried=set()
        cursor_woken=set()
        failed_wakes={}
        title_wake=None
        title_evidence=set()
        title_attempted=False
        last_title=None
        manual_login=None
        retried_config=False
        config_check=0.
        watch=None
        pauses=resilience.PauseBackoff()
        pause_until=0.
        last_game=paused_owner=None
        read_only_until=None  # Absolute end of the read-only phase. Never extended by rechecks.
        snapshots=set()
        world_since=None
        def pause(key,reason):
            # Keep the same flow, owner and issued-click budget. No old cue
            # or account sample may count toward the next two-frame check.
            nonlocal pause_until,paused_owner,first_uid,pending_card,fg_pending_card,world_since
            seconds=pauses.next(key,now,task='entry')
            pause_until=now+seconds
            paused_owner=paused_owner or last_game
            flow.previous=flow.pending_enter=pending_card=fg_pending_card=world_since=None
            first_uid=''
            if key=='deadline' and last_title and last_title==last_game:
                show(f'标题页超时 · {int(seconds)} 秒后复核大世界（{pauses.count}/{TITLE_RECHECK_LIMIT}） · 可手动进入，助手不再点击或重启游戏')
            else:show(pauses.describe('游戏入口',seconds,reason))
        def title_deadline(when):
            return min(when+INPUT_FRAME_MAX_AGE,deadline,watch[0] if watch else deadline)
        def title_current(hwnd):
            # A HWND and PID can be reused between OCR and mouse-down.
            return (locate()==hwnd and game_identity(hwnd)==self.run_identity
                    and not getattr(self,'account_locked',False) and time.monotonic()<input_until)
        def refresh_title(expected):
            nonlocal input_until
            # Only a complete, unobstructed menu with a flickering logo can
            # request more frames. Never repeat activation or a possible click.
            reads=TITLE_LOGO_READS if expected.missing_caption else 1
            for index in range(reads):
                checked=time.monotonic()
                try:
                    raw=cams[0].grab(h)
                    if Viewport.detect(raw)!=layout:return False
                    current=self.detect(layout.frame(raw),False,reader)
                except (RuntimeError,ValueError):return False
                input_until=title_deadline(checked)
                if self.stop.is_set() or down(hotkey_vk()) or not title_current(h):return False
                if expected.matches(current):return True
                if (not expected.missing_caption or current.kind!='idle' or current.stage!='title_hint'
                        or pressed() or time.monotonic()>=deadline or getattr(self,'account_locked',False)
                        or w.GetForegroundWindow()==h or w.IsIconic(h) or read_only(h)):return False
                if index+1<reads:trace_ui('entry','title_logo','reread')
            return False
        def save(stage,img):
            # Only the known update and loading screens, never login or the desktop.
            if not folder or stage in snapshots:return
            try:
                folder.mkdir(exist_ok=True,parents=True)
                small=cv2.resize(img,(1280,720),interpolation=cv2.INTER_AREA)
                if stage=='confirm':
                    small=small[210:525,340:940]
                else:
                    small[:70]=0
                    small[660:]=0
                ok,data=cv2.imencode('.jpg',small,[cv2.IMWRITE_JPEG_QUALITY,89])
                if ok:
                    data.tofile(folder/(stage+'.jpg'))
                    snapshots.add(stage)
            except OSError:
                show('未能保存加载样本，继续识别')
        try:
            while not self.stop.wait(.23):
                # Carry the one retry across consecutive, verified hints only.
                pending_wake,child_wake=child_wake,None
                pending_child_cursor,child_cursor_wake=child_cursor_wake,None
                now=time.monotonic()
                if down(hotkey_vk()):return STOP
                if read_only_until is not None and now>=read_only_until:
                    return TITLE_TIMEOUT if last_title and last_title==last_game else ENTRY_TIMEOUT
                if retry_identity:
                    original=retry_identity[0]
                    if w.IsIconic(original) and owner(original)==retry_identity[:2]:
                        flow.previous=None
                        show('日常暂停 · 等待还原原游戏窗口')
                        continue
                    if locate()!=original or game_identity(original)!=retry_identity:
                        return '重试期间游戏窗口已变化，未转交任务或重启游戏'
                pinned=paused_owner or monthly_owner or reward_owner
                if pinned:
                    current=locate()
                    if current!=pinned[0] or owner(current)!=pinned:
                        finish_card('account_changed')
                        return '等待期间游戏窗口已变化，未记账，未继续任务'
                if now<pause_until:continue
                pauses.recheck()
                if read_only_until is None and (now>=deadline or watch and now>watch[0]):
                    finish_card('timeout')
                    read_only_until=now+(LATE_LOAD_GRACE if watch or now>=loading_limit else READ_ONLY_GRACE)
                    pause('deadline','等待进入游戏超时，仅读取当前大世界，不重复启动或点击')
                    continue
                pids=game_pids()
                if binding() is not None:
                    if not locate():return '日常无法接手 · '+game_window_issue(pids)
                    pids={binding()[1]}
                matched=None
                if len(pids)>1:
                    if multiple_game_windows():return '发现多个游戏窗口，请只保留一个'
                    if overlap_since is None:overlap_since=now
                    if now-overlap_since>=RESTART_GRACE:return '多个游戏进程仍未退出，已停止'
                    matched=None if flow.wait_exit else sole_current_game(pids)
                    if not candidate or candidate[0]!=matched:
                        candidate=(matched,now)
                        flow.previous=None
                        world_since=None
                    if not matched or now-candidate[1]<2:
                        show('正在核对唯一游戏窗口' if matched else
                             f'检测到 {len(pids)} 个游戏进程，等待确认唯一窗口（最多 {int(RESTART_GRACE)} 秒）')
                        continue
                else:
                    overlap_since=candidate=None
                if flow.wait_exit and not read_only_until:
                    pid,when=flow.wait_exit
                    if pid in pids:
                        if now-when>RESTART_GRACE:
                            read_only_until=now+LATE_LOAD_GRACE
                            pause('deadline','更新后旧客户端尚未退出，只读复核，不重复确认或重启')
                            continue
                        text='已确认更新 · 等待旧客户端退出'
                        if pending_confirm:
                            client,layout,original,checked=pending_confirm
                            h=client[0]
                            def same_update():
                                return (not self.stop.is_set() and not down(hotkey_vk()) and locate()==h
                                        and game_identity(h)==client and not read_only(h)
                                        and w.GetForegroundWindow()!=h and not w.IsIconic(h))
                            # Losing continuous observation does not grant a delayed click.
                            if now-checked>CONFIRM_RETRY or not same_update():
                                pending_confirm=None
                            elif now-when<CONFIRM_RETRY:
                                pending_confirm=(client,layout,original,now)
                            else:
                                pending_confirm=None
                                def refresh_update():
                                    if not same_update():return False
                                    try:
                                        stamp=time.monotonic()
                                        raw=cams[0].grab(h)
                                        if Viewport.detect(raw)!=layout:return False
                                        fresh=self.detect(layout.frame(raw),False,reader)
                                    except (RuntimeError,ValueError):return False
                                    end=time.monotonic()
                                    return (original.matches(fresh) and end-stamp<=INPUT_FRAME_MAX_AGE and
                                            end-when<RESTART_GRACE and same_update())
                                result='changed'
                                if refresh_update():
                                    result=retry_confirm(client[:2],original,layout,self.stop,refresh_update,
                                                         cursor_sync=getattr(self.plan,'cursor_sync',True),
                                                         mouse_guard=mouse_guard)
                                if result=='sent':
                                    text='已确认更新 · 已在后台补点一次，等待旧客户端退出'
                                elif result=='busy':
                                    pending_confirm=(client,layout,original,now)
                                    text='已确认更新 · 等待鼠标空闲后复核确认页'
                                else:text='已确认更新 · 窗口或画面变化，已取消补点'
                                trace_ui('entry','update_confirm',result)
                        show(text)
                        continue
                    pending_confirm=None
                    cams[0].close()
                    # Only an acknowledged update may replace the original client.
                    self.run_identity=None
                    flow.wait_exit=None
                    flow.exited_at=now
                    flow.wait_spawn=0
                    flow.used.clear()
                    flow.pending_enter=None
                    focus_tried.clear()
                    opened=False
                h=locate()
                if self.run_identity and h!=self.run_identity[0]:
                    original=self.run_identity[0]
                    if not h and w.IsIconic(original) and owner(original)==self.run_identity[:2]:
                        flow.previous=None
                        show('日常暂停 · 等待还原原游戏窗口')
                        continue
                    return '游戏窗口已变化，未转交任务或重启游戏'
                if read_only_until and not h:
                    pause('deadline','等待游戏窗口，仅重新识别')
                    continue
                if matched and (h!=matched[0] or owner(h)!=matched[:2]):continue
                if binding() is not None and not h:return '当前会话的游戏窗口不可用，已停止'
                launcher=not h
                if h:
                    if reader is None:show('游戏已启动 · 正在识别当前画面')
                    flow.wait_spawn=0
                    if watch and watch[2]=='start':watch=None
                elif pids or now<flow.wait_spawn:
                    flow.previous=None
                    if pids and now>=next_diagnosis:
                        show('等待游戏窗口 · '+game_window_issue(pids))
                        next_diagnosis=now+5
                    elif not last.startswith('等待游戏窗口'):show('等待游戏窗口出现或还原')
                    continue
                # Recheck on every pass, including a client that disappears
                # between the queue preflight and the first window capture.
                elif running_only:return RUNNING_REQUIRED
                elif not allow_start:return NEED_GAME
                elif flow.exited_at and now-flow.exited_at<10:
                    show('等待游戏自行重启')
                    continue
                else:
                    if watch and watch[2]=='enter':return '进入游戏时客户端已关闭，已停止'
                    if valid_path is None:
                        show('游戏未启动 · 正在检查官方启动器')
                        valid_path,problem=resolve_launcher(path,profile)
                        # Recheck after slow discovery before associating a launcher with this game.
                        if game_pids() or locate():
                            valid_path=None
                            continue
                        if problem:return problem
                        self.game_launcher_path=valid_path
                    h=launcher_window(valid_path)
                    if not h:
                        flow.previous=None
                        if not opened:
                            if not official(valid_path):return '官方启动器路径已改变'
                            if self.stop.is_set():return STOP
                            show('打开白银之城官方启动器')
                            try:
                                subprocess.Popen([valid_path,'--from-shortcut'],cwd=str(Path(valid_path).parent))
                            except OSError as exc:
                                if getattr(exc,'winerror',0)==740:return PERMISSION
                                return '启动器未能打开，请核对安装路径'
                            opened=True
                        else:show('等待官方启动器 · 若已打开，请核对所选服、窗口标题和运行权限')
                        continue
                valid=valid_launcher if launcher else is_game
                identity=owner(h)
                if not launcher:
                    if pinned and identity!=pinned:return '等待期间游戏身份已变化，未继续任务'
                    if self.run_identity is None:
                        current=game_identity(h)
                        if not current or current[:2]!=identity:return '游戏窗口身份不明，未继续任务'
                        self.run_identity=current
                    elif self.run_identity[:2]!=identity or game_identity(h)!=self.run_identity:
                        return '游戏进程已变化，未继续任务'
                    last_game=identity
                    if read_only_until:paused_owner=identity
                if read_only(h):
                    trace_ui('entry','input','read_only')
                    return PERMISSION
                if not launcher and identity not in checked_clients:
                    channel=game_channel(identity[1])
                    if channel and (channel==GLOBAL_LAUNCHER)!=profile.international:
                        return '运行中的客户端与区服配置不符，请核对「设置 → 游戏启动器 → 区服设置」'
                    if channel==LAUNCHER:cn_client=self.run_identity
                    if channel==GLOBAL_LAUNCHER:global_client=self.run_identity
                    checked_clients.add(identity)
                if launcher and now>config_check and (w.GetForegroundWindow()!=h or not w.IsWindowEnabled(h)):
                    config_check=now+2.
                    if retried_config:
                        if launcher_popup(h,background):
                            return '重试后启动器再次出现弹窗，已停止，请检查启动器'
                    elif dismiss_config_error(h,valid_path,self.stop,background,mouse_guard=mouse_guard):
                        retried_config=True
                        show('启动器获取配置异常（-25），已确认一次，等待重新连接')
                        flow.previous=None
                        continue
                if not read_only_until and not background and identity not in focus_tried:
                    focus_tried.add(identity)
                    focus(h)
                    flow.previous=None
                    continue
                bg=w.GetForegroundWindow()!=h
                if w.IsIconic(h):
                    flow.previous=None
                    fg_pending_card=None
                    show('日常暂停 · 请还原官方启动器' if launcher else '日常暂停 · 请还原游戏窗口')
                    continue
                if not valid(h) or (bg and not background):
                    flow.previous=None
                    fg_pending_card=None
                    show('切回官方启动器后继续' if launcher else '日常暂停 · 请切回游戏窗口，导航需要前台')
                    continue
                if reader is None:reader=Vision()
                try:
                    captured=time.monotonic()
                    img=cams[launcher].grab(h)
                except RuntimeError:
                    flow.previous=None
                    show('等待有效窗口画面')
                    continue
                if not launcher and getattr(self,'window_only',False):
                    # Starting with the assistant never confirms login, a
                    # character, or a popup inside the client.
                    if self.stop.is_set():return STOP
                    self.ready_owner=identity
                    return READY
                layout=img.shape if launcher else Viewport.detect(img)
                if (layout,bg)!=previous_layout:
                    flow.previous=None
                    title_wake=None
                    fg_pending_card=None
                    previous_layout=layout,bg
                if not launcher:img=layout.frame(img)
                cue=self.detect(img,launcher,reader)
                # Keep strong, captionless CN cues distinct from menu-only hints.
                # Neither is an ordinary clickable button or a retry target.
                title=cue if not launcher and cue.missing_caption else None
                # On Global both observations are non-clickable hints, even if
                # the logo fades in and out between consecutive frames.
                if title:cue=Cue('idle',stage='title_hint',missing_caption=not profile.international)
                if self.stop.is_set():return STOP
                if matched and (cue.kind not in ('world','resume') or sole_current_game(pids)!=matched):
                    flow.previous=None
                    world_since=None
                    show('存在其他游戏进程，仅接手已进入游戏的唯一窗口')
                    continue
                if not valid(h) or (w.GetForegroundWindow()!=h)!=bg or owner(h)!=identity or w.IsIconic(h):
                    flow.previous=None
                    title_wake=None
                    fg_pending_card=None
                    continue
                if pending_card and (not bg or pending_card[:2]!=(identity,layout)
                                     or not pending_card[2].matches(cue)):
                    pending_card=None
                if fg_pending_card and (bg or fg_pending_card[:2]!=(identity,layout)
                                        or not fg_pending_card[2].matches(cue)
                                        or pressed() or not w.IsWindowEnabled(h)
                                        or _input_stamp()!=fg_pending_card[4]):
                    fg_pending_card=None
                if getattr(self,'account_locked',False) and (cue.kind in (*LOGIN_HINTS,'enter','confirm')
                                                             or cue.stage=='title_hint'):
                    return '轮换期间登录状态改变，请重新核对账号'
                if cue.kind=='review':
                    # Record only the gate that stopped launch, never OCR text.
                    if launcher:trace_ui('entry','launcher_review',cue.stage or 'prompt')
                    return '需要手动确认协议、验证或异常提示，已停止'
                if cue.stage=='title_hint' or (cue.kind=='enter' and cue.point==TITLE_POINT):
                    last_title=identity
                elif cue.kind not in ('idle','busy'):
                    last_title=None
                    title_wake=None
                if retry_identity and cue.kind not in ('world','resume'):
                    if cue.kind in (*LOGIN_HINTS,'enter','confirm') or cue.stage=='title_hint':
                        return '重试期间登录状态改变，未重新登录或切换账号'
                    flow.previous=None
                    show('重试中 · 只核对原窗口的大世界或日常任务进度')
                    continue
                if paused_owner and cue.kind in (*LOGIN_HINTS,'enter','confirm') and not read_only_until:
                    return '暂停期间登录状态改变，请重新核对账号'
                if read_only_until and cue.kind!='world':
                    if last_title==identity and pauses.key=='deadline' and pauses.count>=TITLE_RECHECK_LIMIT:
                        return TITLE_TIMEOUT
                    pause('deadline','等待确认大世界，仅重新识别')
                    continue
                if (paused_owner and cue.kind not in ('world','reward',*CARDS)
                        and not (cue.kind=='resume' and (retry_identity or uid_page=='resume'))):
                    pause('overlay','登录奖励尚未关闭，仅重新识别')
                    continue
                if launcher or cue.kind in (*LOGIN_HINTS,'enter','connecting','loading','resources','confirm'):
                    login_seen=True
                auto_login=(profile.rotation_allowed and cue.kind=='saved_login' and not launcher and allow_start and
                            cue.point and cue.account_key is not None and self.login_sent is None)
                if cue.kind in LOGIN_HINTS and not auto_login:
                    if cue.kind=='saved_login' and self.login_sent is not None and time.monotonic()-self.login_sent<8:
                        flow.previous=None
                        continue
                    if manual_login!=identity:
                        manual_login=identity
                        self.login_required.emit()
                    if cue.stage=='character':show(CHARACTER)
                    elif cue.kind=='server':show(profile.label+' · '+LOGIN_HINTS['server'])
                    elif profile.international:show('国际服 · 请手动完成登录和验证，随后自动继续')
                    else:show(LOGIN_HINTS[cue.kind])
                    # The wait belongs to the user, not to the last launch click.
                    watch=None
                    flow.previous=None
                    flow.pending_enter=None
                    flow.used.discard((identity,'enter'))
                    world_since=None
                    deadline=time.monotonic()+300
                    loading_limit=deadline+900
                    continue
                now=time.monotonic()
                title_frame=cue.stage=='title_hint' or cue.kind=='enter' and cue.point==TITLE_POINT
                input_until=title_deadline(captured)
                if title_frame and now>=input_until:
                    # A late first frame must not authorize input on a single fresh read.
                    flow.previous=None
                    continue
                if (pending_wake and cue.stage=='title_hint' and bg and not watch and not pinned
                        and not manual_login and pending_wake[:2]==(self.run_identity,layout)
                        and w.IsWindowEnabled(h) and not pressed() and _child_title_input()==pending_wake[3]):
                    child_wake=pending_wake
                if (pending_child_cursor and cue.stage=='title_hint' and bg and not watch and not pinned
                        and not manual_login and pending_child_cursor[:2]==(self.run_identity,layout)
                        and allow_start and not matched and (profile.international or title)
                        and w.IsWindowEnabled(h) and not pressed() and _child_title_input()==pending_child_cursor[3]):
                    child_cursor_wake=pending_child_cursor
                stable=flow.stable(identity,cue)
                if not stable:
                    world_since=now if cue.kind=='world' else None
                    # Only sample the UID on transitions. Require two matching reads
                    # before using a receipt, never an account inferred from settings.
                    first_uid=''
                    if (cue.kind in ('world','resume') or
                            (cue.kind=='reward' and (profile.uid or (paused_owner and monthly_uid))) or
                            (cue.kind in CARDS and (monthly_enabled or profile.uid))):
                        first_uid=sample_uid()
                    continue
                if manual_login:
                    if cue.kind in ('idle','busy') and cue.stage!='title_hint':continue
                    manual_login=None
                    show('已离开登录页 · 继续识别游戏')
                # Do not infer identity from the selected server or a single OCR result.
                uid=''
                pair=()
                if first_uid:
                    second_uid=sample_uid()
                    pair=(first_uid,second_uid)
                    if second_uid and second_uid!=first_uid and cue.kind in CARDS:
                        finish_card('account_changed')
                        return '月卡账号 UID 发生变化，请手动核对后继续'
                    uid=first_uid if second_uid==first_uid else ''
                    first_uid=''
                if profile.uid and cue.kind in ('world','resume','reward',*CARDS):
                    if any(value and value!=profile.uid for value in pair):
                        return '当前 UID 与区服配置不符，未执行日常，请手动确认账号和区服'
                    if not uid:
                        # A fading HUD is not proof of another account. Reacquire
                        # two fresh UID reads on the pinned window, without input.
                        if uid_rechecks>=2:return '未能连续核对绑定 UID，请回到显示 UID 的大世界后重试'
                        uid_rechecks+=1
                        uid_page=cue.kind
                        pause('retry_uid','绑定 UID 暂未读齐，只复核当前窗口')
                        continue
                    uid_rechecks=0
                    uid_page=None
                if retry_uid and cue.kind in ('world','resume') and uid!=retry_uid:
                    if any(value and value!=retry_uid for value in pair):
                        return '重试期间账号已变化，未继续任务'
                    flow.previous=None
                    retry_uid_misses+=1
                    if retry_uid_misses>=RETRY_UID_MAX_MISSES:
                        return '重试期间未能核对原账号 UID，请回到显示 UID 的大世界后重试'
                    if (cue.kind=='resume' and cue.stage in RETRY_UID_DISMISS_STAGES
                            and retry_uid_misses>=2
                            and retry_uid_escs<RETRY_UID_ESC_LIMIT
                            and now-captured<=INPUT_FRAME_MAX_AGE):
                        if dismiss_resume_menu(identity,self.stop,is_game,background=bg):
                            retry_uid_escs+=1
                            trace_ui('entry','retry_uid','dismiss_resume_menu')
                            pause('retry_uid','当前界面未显示 UID，已尝试返回大世界后核对原账号')
                            continue
                    pause('retry_uid','等待核对原账号，未继续任务')
                    continue
                if retry_uid and uid==retry_uid:
                    retry_uid_misses=0
                    retry_uid_escs=0
                if uid and not self.run_uid:self.run_uid=uid
                if paused_owner and monthly_uid:
                    if uid and uid!=monthly_uid:
                        finish_card('account_changed')
                        return '等待期间月卡账号发生变化，未记账，未继续任务'
                    if not uid:
                        pause('monthly_uid','等待核对月卡账号，未记账')
                        continue
                if cue.kind in ('world','resume'):
                    if self.stop.is_set() or down(hotkey_vk()):return STOP
                    if locate()!=h or game_identity(h)!=self.run_identity or read_only(h):
                        return '游戏窗口或权限已变化，未继续任务'
                if cue.kind=='resume':
                    self.ready_owner=identity
                    return READY
                wake_key=(identity,'account' if auto_login else 'title')
                may_wake=(allow_start and not launcher and not read_only_until and not pinned and not manual_login
                          and not getattr(self,'account_locked',False) and now-captured<=INPUT_FRAME_MAX_AGE
                          and (identity,'enter') not in flow.used and wake_key not in cursor_woken)
                if may_wake and not bg and (auto_login or cue.kind=='enter' or cue.stage=='title_hint'):
                    hint=cue.stage=='title_hint' and not watch
                    woke=wake_login_cursor(identity,self.stop,mouse_guard=mouse_guard,until=input_until,
                                           allow_visible=hint,child_layout=layout if hint else None)
                    if woke:
                        cursor_woken.add(wake_key)
                        if hint:
                            trace_ui('entry','title_wake','sent')
                            show(TITLE_MOVE)
                        else:show('登录 · 已轻移隐藏鼠标，重新核对登录画面')
                    if woke is not False:
                        flow.previous=None
                        continue
                if cue.stage=='title_hint':
                    # Keep the client-local path for background and child
                    # sessions, and when the physical cursor is outside the game.
                    evidence='cn_logo' if title else 'menu_only'
                    if evidence not in title_evidence:
                        title_evidence.add(evidence)
                        trace_ui('entry','title_hint',evidence,elapsed_ms=(now-captured)*1000)
                    if child_wake and now>=child_wake[2]:
                        # Spend the retry before dispatch, even on cancellation. Any
                        # later click still needs two new full-caption observations.
                        stamp=child_wake[3]
                        child_wake=flow.previous=None
                        sent=wake_background_title(self.run_identity,layout,self.stop,
                                                   until=input_until,retry_input=stamp)
                        trace_ui('entry','title_wake','retried' if sent else 'cancelled')
                        if sent and _child_title_input()==stamp:
                            child_cursor_wake=(self.run_identity,layout,time.monotonic()+TITLE_MOVE_RETRY_DELAY,stamp)
                        show(CHILD_TITLE_MOVE if sent else TITLE_WAIT)
                        continue
                    if child_cursor_wake and now>=child_cursor_wake[2]:
                        stamp=child_cursor_wake[3]
                        child_cursor_wake=flow.previous=None
                        status=wake_child_title_cursor(self.run_identity,layout,self.stop,
                                                       until=input_until,retry_input=stamp,mouse_guard=mouse_guard)
                        trace_ui('entry','child_title_wake',status)
                        show(CHILD_CURSOR_MOVE if status in ('sent_visible','sent_hidden')
                             else TITLE_WAIT if profile.international else TITLE_WAIT_CN)
                        continue
                    if may_wake and (now<failed_wakes.get(wake_key,0.) or pressed()
                                     or (bg and now+TITLE_ACTIVATION_WAIT>=input_until)):
                        show(TITLE_WAIT if profile.international else TITLE_WAIT_CN)
                        continue
                    stamp=None
                    # #76 is the CN logo with an empty caption. A domestic
                    # sidebar alone must never arm a desktop cursor movement.
                    if (may_wake and bg and not watch and not matched and
                            ((profile.international and global_client==self.run_identity)
                             or (title and profile.rotation_allowed and cn_client==self.run_identity))):
                        stamp=_child_title_input()
                    if may_wake and wake_background_title(self.run_identity,layout,self.stop,
                                                          foreground=not bg,until=input_until):
                        cursor_woken.add(wake_key)
                        if stamp is not None:
                            delayed=(self.run_identity,layout,time.monotonic()+TITLE_MOVE_RETRY_DELAY,stamp)
                            if profile.international:child_wake=delayed
                            else:child_cursor_wake=delayed
                        elif bg and profile.rotation_allowed and cn_client==self.run_identity:
                            title_wake=(self.run_identity,layout,time.monotonic())
                        trace_ui('entry','title_wake','sent')
                        show('国际服 · 已向后台标题页发送鼠标移动，等待确认开始提示' if bg and profile.international else TITLE_MOVE)
                    elif may_wake:
                        # A refused window message must not trigger a pair of
                        # activation notifications on every two frames.
                        if wake_key in failed_wakes:cursor_woken.add(wake_key)
                        else:failed_wakes[wake_key]=time.monotonic()+TITLE_MOVE_RETRY_DELAY
                        trace_ui('entry','title_wake','not_sent')
                        show(TITLE_WAIT if profile.international else TITLE_WAIT_CN)
                    elif (title and title.kind=='enter' and title.point==TITLE_POINT
                          and title_wake and title_wake[:2]==(self.run_identity,layout)
                          and not title_attempted
                          and allow_start and bg and not pinned and not watch and not matched
                          and not getattr(self,'account_locked',False)
                          and (identity,'enter') not in flow.used):
                        if now-title_wake[2]<TITLE_WAKE_GRACE:
                            show(TITLE_CHECK)
                            continue
                        if now-captured>INPUT_FRAME_MAX_AGE or pressed():
                            show(TITLE_WAIT_CN)
                            continue
                        # One window-local attempt only. Re-read the complete CN menu,
                        # logo, version and empty caption before AND after activation.
                        title_attempted=True
                        def still_title():
                            return (refresh_title(title) and not pressed() and time.monotonic()<deadline
                                    and not getattr(self,'account_locked',False))
                        result=_retry_background(identity,title,layout,self.stop,still_title,
                                                 cursor_sync=False,mouse_guard=False,valid=title_current)
                        trace_ui('entry','title_probe',result)
                        flow.previous=None
                        if result=='sent':
                            flow.mark(identity,'enter',time.monotonic(),title.point)
                            watch=time.monotonic()+150,TITLE_PENDING,'enter'
                            login_seen=True
                            show(TITLE_PROBE)
                        else:show('国服 · 标题页复核未通过或输入中断，未确认点击，等待手动进入或开始提示')
                    elif (identity,'enter') in flow.used and not profile.international:show(TITLE_PENDING)
                    else:show(TITLE_WAIT if profile.international else TITLE_WAIT_CN)
                    if may_wake:flow.previous=None
                    continue
                if cue.kind=='world':
                    if monthly_at is not None:
                        if identity!=monthly_owner or (uid and monthly_uid and uid!=monthly_uid):
                            finish_card('account_changed')
                            return '月卡处理期间账号或窗口已变化，未记账，请重新核对后继续'
                        if uid:monthly_ledger.mark(uid,monthly_at,profile)
                        finish_card('world_confirmed')
                        trace_ui('entry','monthly','world_confirmed')
                        show('已离开小月卡页，已回到大世界')
                    elif flow.reward_clicks:
                        show('已关闭奖励提示，已回到大世界')
                    else:
                        # Login can still produce a delayed general reward even with
                        # monthly claims disabled. Only fast-path a running world.
                        remaining=ceil(WORLD_GRACE-(now-world_since))
                        if remaining>0 and (login_seen or (monthly_enabled and monthly_ledger.needs_check(uid,profile))):
                            show(f'已进入大世界 · 等待登录奖励提示，剩余 {remaining} 秒')
                            if profile.uid or retry_uid:first_uid=uid
                            continue
                        show('已确认大世界，继续日常')
                    self.ready_owner=identity
                    return READY
                if cue.kind in CARDS:
                    if not monthly_enabled:return MONTHLY_DISABLED
                    if monthly_owner and monthly_owner!=identity:return '月卡处理期间窗口已变化，请重新核对后继续'
                    if profile.international and not uid:
                        if uid_rechecks>=2:return '国际服月卡未能连续核对 UID，请手动处理弹窗后继续'
                        uid_rechecks+=1
                        pause('monthly_uid','国际服月卡 UID 暂未读齐，只复核当前窗口')
                        continue
                    if uid:
                        if monthly_uid and monthly_uid!=uid:return '月卡账号 UID 发生变化，请手动核对后继续'
                        monthly_uid=uid
                        if cue.kind=='monthly' and not monthly_ledger.needs_check(uid,profile):
                            return MONTHLY_RECORDED
                    if profile.international or profile.uid:first_uid=uid
                if profile.uid and cue.kind=='reward':first_uid=uid
                if cue.kind=='reward' and flow.reward_clicks>=2 and now-flow.reward_time>4:
                    pause('reward','奖励提示仍在，不重复点击')
                    continue
                if cue.kind in CARDS and not flow.can_send(identity,cue):
                    elapsed=now-flow.monthly_time
                    if elapsed>8:
                        name='领取' if cue.kind=='monthly' else '关闭'
                        finish_card('timeout')
                        trace_ui('entry',cue.kind,'blocked',elapsed_ms=elapsed*1000)
                        pause(cue.kind,f'小月卡{name}页仍在，不重复点击')
                        continue
                    if fg_pending_card and now-captured<=INPUT_FRAME_MAX_AGE:
                        current_uid=read_uid(task_frame(img),reader,digits=len(profile.uid) or 10)
                        if current_uid!=fg_pending_card[3]:
                            fg_pending_card=None
                            if current_uid:
                                finish_card('account_changed')
                                return '月卡账号 UID 发生变化，请手动核对后继续'
                        else:
                            fg_pending_card=(*fg_pending_card[:5],fg_pending_card[5]+1)
                    if pending_card and elapsed>=2 and now-captured<=INPUT_FRAME_MAX_AGE:
                        account_changed=False
                        def refresh_card():
                            nonlocal account_changed
                            checked=time.monotonic()
                            try:raw=cams[0].grab(h)
                            except RuntimeError:return False
                            if Viewport.detect(raw)!=layout:return False
                            frame=layout.frame(raw)
                            fresh=self.detect(frame,False,reader)
                            if not (cue.matches(fresh) and pending_card[2].matches(fresh)):return False
                            if monthly_uid:
                                current_uid=read_uid(task_frame(frame),reader,digits=len(profile.uid) or 10)
                                if current_uid!=monthly_uid:
                                    account_changed=bool(current_uid)
                                    return False
                            end=time.monotonic()
                            return end-checked<=INPUT_FRAME_MAX_AGE and end-flow.monthly_time<=8
                        sync=getattr(self.plan,'cursor_sync',True)
                        retry_of=card_operation.op_id if card_operation else None
                        finish_card('no_response')
                        card_operation=UiOperation('entry',cue.kind,'card_retry',bg,retry_of=retry_of)
                        result=retry_monthly(identity,cue,layout,self.stop,refresh_card,
                                             cursor_sync=sync,mouse_guard=mouse_guard)
                        card_operation.dispatch('sent' if result=='sent' else 'not_sent')
                        if account_changed:
                            finish_card('account_changed')
                            return '月卡补点前账号 UID 发生变化，未继续操作'
                        if result=='busy':
                            finish_card('cursor_busy')
                            show('小月卡 · 等待鼠标空闲后复核当前页面')
                        else:
                            pending_card=None
                            card_retried.add(cue.kind)
                            trace_ui('entry',cue.kind,'retried' if result=='sent' else 'cancelled',elapsed_ms=elapsed*1000)
                            if result=='sent':
                                flow.monthly_time=time.monotonic()
                                name='领取' if cue.kind=='monthly' else '关闭'
                                show(f'小月卡 · {name}页已在后台补点一次 · 已发送应用状态通知 · 鼠标同步{"开启" if sync else "关闭"} · 等待页面变化')
                            else:
                                finish_card('cancelled')
                                show('小月卡 · 窗口、画面或输入已变化，已取消补点')
                    elif (fg_pending_card and fg_pending_card[5]>=2 and elapsed>=2
                          and now-captured<=INPUT_FRAME_MAX_AGE):
                        account_changed=False
                        expected_uid=fg_pending_card[3]
                        expected_cue=fg_pending_card[2]
                        idle_stamp=fg_pending_card[4]
                        def refresh_fg_card():
                            nonlocal account_changed
                            checked=time.monotonic()
                            try:raw=cams[0].grab(h)
                            except RuntimeError:return False
                            if Viewport.detect(raw)!=layout:return False
                            frame=layout.frame(raw)
                            fresh=self.detect(frame,False,reader)
                            if not (cue.matches(fresh) and expected_cue.matches(fresh)):return False
                            current_uid=read_uid(task_frame(frame),reader,digits=len(profile.uid) or 10)
                            if current_uid!=expected_uid:
                                account_changed=bool(current_uid)
                                return False
                            end=time.monotonic()
                            return end-checked<=INPUT_FRAME_MAX_AGE and end-flow.monthly_time<=8
                        retry_of=card_operation.op_id if card_operation else None
                        finish_card('no_response')
                        card_operation=UiOperation('entry',cue.kind,'card_retry',bg,retry_of=retry_of)
                        def same_card_client(hwnd):
                            return (is_game(hwnd) and game_identity(hwnd)==self.run_identity
                                    and time.monotonic()-flow.monthly_time<=8)
                        result=retry_monthly_foreground(identity,cue,layout,self.stop,refresh_fg_card,
                                                        mouse_guard=mouse_guard,idle_input=idle_stamp,
                                                        valid=same_card_client)
                        card_operation.dispatch('sent' if result=='sent' else 'not_sent')
                        fg_pending_card=None
                        card_retried.add(cue.kind)
                        if account_changed:
                            finish_card('account_changed')
                            return '月卡补点前账号 UID 发生变化，未继续操作'
                        trace_ui('entry',cue.kind,'retried' if result=='sent' else 'cancelled',elapsed_ms=elapsed*1000)
                        if result=='sent':
                            flow.monthly_time=time.monotonic()
                            name='领取' if cue.kind=='monthly' else '关闭'
                            show(f'小月卡 · {name}页已在前台补点一次 · 等待页面变化')
                        else:
                            finish_card('cancelled')
                            show('小月卡 · 窗口、画面或输入已变化，已取消补点')
                    continue
                if cue.kind=='connecting':
                    show('正在连接服务器 · 等待加载')
                    continue
                if cue.kind in ('resources','loading'):
                    # Verified downloads and shader compilation can outlast the
                    # regular timeout. A frozen loading page still has a limit.
                    deadline=min(loading_limit,now+300)
                    if watch and watch[2]=='enter':
                        watch=now+150,watch[1],'enter'
                    if cue.kind=='loading':
                        save('loading',img)
                        show('游戏正在加载')
                    else:show('游戏正在下载或校验资源')
                    continue
                if cue.kind=='confirm' and running_only:return MANUAL_RESTART
                if cue.kind=='confirm' and flow.restarted:return '重启后再次出现更新提示，已停止重复重启'
                if not allow_start and cue.kind in ('enter','confirm'):
                    show('未勾选启动游戏 · 请手动进入游戏，正在持续识别')
                    continue
                if not flow.can_send(identity,cue):
                    if watch:show('等待游戏启动' if watch[2]=='start' else '等待进入大世界')
                    else:show('等待官方启动器就绪' if launcher else WAIT)
                    continue
                if time.monotonic()-captured>INPUT_FRAME_MAX_AGE or (not bg and pressed()):continue
                if cue.kind=='confirm':save('confirm',img)
                if title_frame:
                    # The pointer guard and mouse-down delay can outlive the OCR frame.
                    valid=title_current
                retry=cue.kind=='enter' and flow.pending_enter is not None
                if cue.kind in CARDS:
                    finish_card('page_changed')
                    card_operation=UiOperation('entry',cue.kind,'consecutive_frames',bg)
                if retry and bg and not launcher:
                    attempt=retry_title(identity,cue,layout,self.stop,lambda:refresh_title(cue),valid=valid,
                                        cursor_sync=getattr(self.plan,'cursor_sync',True),mouse_guard=mouse_guard)
                    if attempt!='sent':
                        flow.previous=None
                        if attempt=='busy':show('游戏入口 · 等待鼠标空闲后复核标题页')
                        continue
                elif not click(identity,cue.point,layout,self.stop,valid,bg,mouse_guard=mouse_guard):
                    if cue.kind in CARDS:finish_card('cancelled')
                    flow.previous=None
                    show('窗口状态变化，重新识别' if background else '请保持目标窗口在前台，等待鼠标空闲')
                    continue
                now=time.monotonic()
                flow.mark(identity,cue.kind,now,cue.point)
                if cue.kind=='saved_login':
                    self.login_sent=now
                    flow.pending_enter=None
                    flow.used.discard((identity,'enter'))
                    watch=None
                    deadline=now+300
                    show('已点击「一键登录」 · 等待进入游戏或账号验证')
                elif cue.kind=='confirm':
                    watch=None
                    if bg and not launcher:pending_confirm=(self.run_identity,layout,cue,now)
                    deadline=min(loading_limit,now+300)
                    show('已确认更新 · 等待游戏重启')
                elif cue.kind in CARDS:
                    card_operation.dispatch('sent')
                    trace_ui('entry',cue.kind,'sent')
                    if monthly_at is None:
                        monthly_at=time.time()
                        monthly_owner=identity
                    if bg and not launcher and cue.monthly_days and cue.kind not in card_retried:
                        pending_card=(identity,layout,cue)
                    elif (not bg and not launcher and cue.monthly_days and monthly_uid
                          and cue.kind not in card_retried):
                        stamp=_input_stamp()
                        if stamp is not None:
                            fg_pending_card=(identity,layout,cue,monthly_uid,stamp,0)
                    label='点击领取' if cue.kind=='monthly' else '点击空白区域关闭'
                    watch=now+150,f'小月卡 · 已点「{label}」，仍未确认后续页面','enter'
                    mode='后台消息' if bg else '前台左键'
                    target=client_point(layout,tuple(2*v for v in cue.point))
                    show(f'小月卡 · {mode}已发送至「{label}」{target} · 客户区 {layout.label} · 等待确认下一页')
                elif cue.kind=='reward':
                    reward_owner=identity
                    watch=now+150,'已点奖励页继续，尚未确认大世界','enter'
                    show('已点击奖励页「点击空白处继续」 · 等待大世界')
                elif cue.kind=='start':
                    watch=now+72,'已点击启动，但游戏窗口未出现','start'
                    show('已点击官方启动器 · 等待游戏窗口')
                else:
                    watch=now+150,'已点进入，尚未确认大世界','enter'
                    show(('入口仍在，已补点一次' if retry else '已发送进入游戏操作')+' · 等待大世界')
            return STOP
        finally:
            pauses.interrupt()
            finish_card('interrupted')
            for cam in cams:cam.close()
