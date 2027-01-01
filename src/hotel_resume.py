"""Recover a lost hotel exit without ever registering or checking out."""
import re
import numpy as np
from hotel_setup import TIERS, ROMAN, names
from hotel_route import NAV_RECHECK_MAX, floor_number, room_view, scenery_delta
from vision import Seen
import detail_log
from hotel_protocol import PREFIX,PAUSE_LABEL

SEARCH_TIMEOUT=10.
CROSSING_TIMEOUT=20.
CROSSING_LIMIT=30.
# Foreground input saves the game at the room entrance and needs separate
# camera alignment after the countdown. On slow OCR that legitimately takes
# longer than the background budget; keep a bounded but more generous one.
FOREGROUND_CROSSING_TIMEOUT=30.
FOREGROUND_CROSSING_LIMIT=60.
FINAL_STEP_GRACE=4.
PROGRESS_WINDOW=5.
# The room HUD and the "choose a door" objective are already back during
# the game's five second countdown. Movement would cancel the relocation.
RESET_HOLD=6.5


def room_fraction(v,img):
    """OCR the top-left room progress digits; callers validate the text."""
    if v is None or img is None:return ''
    return ''.join(t for t,_,_ in v.words(img,19,95,106,128,.75,2.5))


def pause_header(v,img,scale=2):
    """The normalized pause-page header used by recovery decisions."""
    return names(v,img,(18,25,337,250),scale)


def pause_page(v,img):
    """Return truthy header rows only when the pause page is visible."""
    if v is None:return []
    try:
        header=v.words(img,18,25,337,250,.78,2)
        if any(t=='暂停中' for t,_,_ in header) and any(t=='进度' for t,_,_ in header):
            return header
    except Exception:
        return []
    return []


def three_stems(img,x,y):
    if not isinstance(img,np.ndarray):return False
    # The 1080p HUD places all three strokes about three pixels farther
    # right than the 1440p HUD at the common 720p scale. Shift the whole
    # pattern, never widen each stem independently or ignore a fourth one.
    bars=img[y:y+10,x:x+19].mean(axis=2)>145
    peaks=np.flatnonzero(bars.sum(axis=0)>=8)
    groups=np.split(peaks,np.flatnonzero(np.diff(peaks)>1)+1)
    return (len(groups)==3 and all(len(b)<=2 for b in groups)
            and any(all(abs(b.mean()-p-offset)<=1.5 for b,p in zip(groups,(2,7,11)))
                    for offset in (0,3))
            and bars.sum()<=63)


def room_context(v,img):
    return _read_room(v,img)[0]


def _read_room(v,img):
    """Return (verified context, conflicting evidence) for this frame."""
    # The 2x room label often drops one stroke of III at 1440p.
    rows=names(v,img,(24,156,262,184),2.5)
    # On a dark door the last I can disappear in every OCR pass. Require
    # three thin, separated gold stems at the actual HUD label, not a
    # cached preference. A diagonal V must not count as another stem.
    found=[(tier,i) for tier in TIERS for i in range(1,len(ROMAN))
           if tier+'难度'+ROMAN[i] in rows]
    if len(found)>1:return None,True
    if found and found[0][1]==3:
        # An extra OCR stroke on II must not supply a false resume context.
        tier=found[0][0]
        if not three_stems(img,158+15*(len(tier)-6),166):return None,True
        return found[0],False
    # 川 and quotes are OCR artefacts, not rank aliases. Require the full
    # tier and the actual three strokes, with no contradictory rank.
    possible=[tier for tier in TIERS
              if any(tier+'难度'+s in rows for s in ('I','II','IIII','IIIII','"','"I','川',''))]
    if len(possible)==1 and (not found or found[0] in ((possible[0],1),(possible[0],2))):
        tier=possible[0]
        if three_stems(img,158+15*(len(tier)-6),166):return (tier,3),False
    return (found[0] if found else None),False


def pause_choice(v,img,floor,expected=None,*,total_rooms=None,require_rank=False,require_keep=True):
    header=pause_header(v,img)
    if '暂停中' not in header or '进度' not in header:
        detail_log.snapshot('暂停页.非暂停界面',floor=floor,header=header[:8])
        return
    progress=[s for s in header if re.fullmatch(r'[1-9][0-9]?/(?:8|12)',s)]
    if not progress:
        progress=names(v,img,(29,131,119,164),3)
    if len(progress)!=1 or not re.fullmatch(r'[1-9][0-9]?/(?:8|12)',progress[0]):
        detail_log.snapshot('暂停页.进度不符',floor=floor,header=header[:8],progress=progress)
        return
    current,total=map(int,progress[0].split('/'))
    if (current!=floor or current>=total
            or (total_rooms is not None and total!=total_rooms)):
        detail_log.snapshot('暂停页.层数不符',floor=floor,current=current,total=total)
        return
    # In a full header OCR pass the narrow I of IV can disappear.
    # A thin I can also vanish at 2.5x. Retry only the difficulty line;
    # never infer a rank from the absence of a numeral.
    missing=set()
    extra_strokes=set()
    # At 1440p enlarged III often turns into quotes or four/five strokes.
    # Try 2x before the larger crops when 2.5x cannot identify a rank.
    for scale in (2.5,2,3,3.5):
        difficulty=names(v,img,(27,200,269,244),scale)
        contexts=[(tier,i) for tier in TIERS for i in range(1,len(ROMAN))
                  if tier+'难度'+ROMAN[i] in difficulty]
        if len(contexts)>1:
            detail_log.snapshot('暂停页.难度多重',scale=scale,contexts=contexts)
            return
        if contexts:
            tier,rank=contexts[0]
            if rank in (1,2) and three_stems(img,165+16*(len(tier)-6),218):
                contexts=[(tier,3)]
            if expected and expected!=contexts[0]:
                detail_log.snapshot('暂停页.难度与预期不符',scale=scale,
                                    read=contexts[0],expected=expected)
                return
            break
        missing.update(tier for tier in TIERS if tier+'难度' in difficulty)
        extra_strokes.update(tier for tier in TIERS
                             if any(tier+'难度'+s in difficulty for s in ('IIII','IIIII')))
    else:
        # At 1440p the cropped III can gain strokes at every scale. Require
        # the registered rank, full header and actual glyphs to agree.
        if require_rank:
            # A missing numeral may be tolerable for saving this room. Never
            # substitute the planned rank for an early checkout.
            return
        if not expected:
            detail_log.snapshot('暂停页.难度未定且无预期',missing=sorted(missing),
                                extra=sorted(extra_strokes))
            return
        tier,rank=expected
        if extra_strokes:
            if tier+'难度"I' in header:
                header=pause_header(v,img,1.5)
            if (extra_strokes!={tier} or missing-{tier} or rank!=3
                    or tier+'难度III' not in header):
                detail_log.snapshot('暂停页.难度回退不符',expected=expected,
                                    missing=sorted(missing),extra=sorted(extra_strokes),
                                    header=header[:8])
                return
        elif missing!={tier}:
            detail_log.snapshot('暂停页.缺失层级不符',expected=expected,missing=sorted(missing))
            return
        contexts=[expected]
    # Use the same pixel check for explicit III, corrected I/II, and the
    # missing-numeral fallback. The expected rank alone cannot prove III.
    tier,rank=contexts[0]
    if rank==3 and not three_stems(img,165+16*(len(tier)-6),218):
        detail_log.snapshot('暂停页.难度III笔画不符',expected=expected)
        return
    # Native position reset only needs the verified page context.  The
    # separate recovery flow no longer reads or clicks "保留进度".
    if not require_keep:
        return contexts[0],None
    for scale in (2,2.5):
        rows=v.words(img,22,500,306,686,.84,scale)
        hits=[(x,y) for t,x,y in rows if t=='保留进度' and 90<x<180 and abs(y-597)<12]
        if len(hits)>1:
            detail_log.snapshot('暂停页.多个保留进度',scale=scale,hits=hits)
            return
        if not hits or not any(t in ('退出战斗','退出旅馆') and y>642 for t,x,y in rows):
            detail_log.snapshot('暂停页.按钮行不符',scale=scale,
                                keep=len(hits),texts=[t for t,_,_ in rows][:8])
            continue
        # The first line sometimes disappears in the full menu at 1080p.
        # Re-read just that line instead of relaxing the three-button check.
        more=(any(t=='继续' and y<555 for t,x,y in rows)
              or names(v,img,(81,516,157,562),1.5)==['继续'])
        if more:
            return contexts[0],hits[0]
        detail_log.snapshot('暂停页.缺继续按钮',scale=scale,keep=hits[0],
                            texts=[t for t,_,_ in rows][:8])


def unstuck_button(v,img):
    """Only the game's named in-room reset. Never a generic confirmation."""
    rows=v.words(img,1107,620,1266,691,.91,2)
    if len(rows)!=1:return
    text,x,y=rows[0]
    if text=='脱离卡死' and abs(x-1201)<=16 and abs(y-659)<=8:
        return x,y


def reset_message(v,img):
    rows=v.words(img,546,295,740,443,.63,2.)
    for text,x,y in rows:
        if abs(x-639)<=32 and abs(y-405)<=12:
            if '重置中断' in text:return 'interrupted'
            if '重置中' in text or '位置重置' in text:return 'countdown'
    if any(abs(x-639)<=18 and abs(y-346)<=15 and re.fullmatch(r'[0-9][sS秒]',text)
           for text,x,y in rows):return 'countdown'
    return ''


def weekly_overlay(v,img):
    """Week rollover can cover the saved-room controls with a reward grid."""
    rows=v.words(img,345,196,965,310,.8,2)
    cn=any(t=='每周报酬' and abs(x-452)<16 and abs(y-231)<10 for t,x,y in rows)
    en=any(t=='WeeklyEarnings' and abs(x-504)<16 and abs(y-231)<10 for t,x,y in rows)
    if cn==en:return
    cells=[(t,x) for t,x,y in rows if abs(y-275)<8]
    marks=['500','1000','1500','2000','2500','3000']
    if en:
        cells.sort(key=lambda p:p[1])
        # The progress fill can split off the leading 1 of 1500. Require a
        # separate exact read of that cell, not an assumed threshold.
        if (len(cells)==7 and cells[2][0]=='1' and 560<=cells[2][1]<=580
                and cells[3][0]=='500' and 590<=cells[3][1]<=610):
            cells.pop(2)
        if len(cells)!=6 or any(abs(x-(392+100*i))>16 for i,(_,x) in enumerate(cells)):return
        if cells[2][0]=='500':
            retry=v.words(img,542,260,639,290,.8,2)
            if len(retry)!=1 or retry[0][0]!='1500' or abs(retry[0][1]-592)>16 or abs(retry[0][2]-275)>7:return
            cells[2]=('1500',retry[0][1])
    if [t for t,x in cells]!=marks:return
    label='功绩进度' if cn else 'MeritProgress'
    if any(t==label and abs(x-1070)<22 and abs(y-505)<12
           for t,x,y in v.words(img,994,469,1247,580,.8,2)):
        return (640,577)  # blank strip below the reward grid, above difficulty tabs


class DoorRecovery:
    """Recover a lost room route with the native position reset only.

    The old pause-menu path could save a room and renew it.  That choice was
    deliberately removed: a stall either opens the pause page and uses the
    game's own "脱离卡死", or stops for manual handling when that reset is
    not available.  It never clicks "保留进度" or "续订客房".
    """
    def __init__(self):
        self.used=set()
        self.repeated=set()
        self.rechecked=set()
        self.unstuck_sent=set()
        self.unstuck_allowed=False
        self.unstuck_permitted=False
        self.menu_settle_until=0.
        self.reset_after=0.
        self.reset_probe=None
        self.reset_interrupted=False
        self.phase=''
        self.pause_message=PAUSE_LABEL
        self.last=None
        self.since=self.floor=None
        self.stall_probe=None
        self.total_rooms=None
        self.last_verified=None
        self.crossing=False
        self.extended=False
        self.progress_at=None
        self.halted=False
        self.retry_kind=''
        self.context=self.expected=self.candidate=None
        self.until=self.deadline=0.

    def interrupt(self):
        self.reset_probe=None
        self.pause_message=PAUSE_LABEL
        self.last=None
        self.stall_probe=None
        self.since=None
        self.last_verified=None
        self.crossing=False
        self.extended=False
        self.progress_at=None

    def watch(self,floor,verified,now,*,approaching=False,progress=False,finishing=False,entry=None,
              reader=None,img=None,total_rooms=None,stalled='',allow_unstuck=False,slow=0.,
              foreground=False):
        if self.phase:return
        # A route can request an early pause, never authorize one. Require
        # the same reason, objective and full fraction again on a fresh tick.
        probe,self.stall_probe=self.stall_probe,None
        if probe and (probe[:2]!=(floor,total_rooms) or not 0<now-probe[3]<=NAV_RECHECK_MAX
                      or probe[2] and (probe[2]!=stalled or progress or finishing)):
            self.last=self.candidate=None
        # An unreadable fraction during walking must not keep restarting
        # the timeout. Never act on the cached floor or carry a pending Esc.
        flicker=(verified and not floor) or (self.crossing and not verified and floor==self.floor)
        if flicker and self.last_verified is not None and now-self.last_verified<=1.5:
            self.last=self.candidate=None
            return
        # A room number alone cannot distinguish the 8- and 12-room runs.
        # Keep the verified denominator across menu retries and cursor waits.
        if verified and floor and total_rooms is not None:
            if (total_rooms not in (8,12) or not 1<=floor<total_rooms or
                    (self.total_rooms is not None and self.total_rooms!=total_rooms)):
                self.last=self.candidate=None
                return Seen(PREFIX+'恢复前房间进度不符，等待重新核对')
            if self.total_rooms is None:
                self.total_rooms=total_rooms
                self.last=self.candidate=None
        if not verified or not floor or self.floor!=floor:self.interrupt()
        self.floor=floor
        if not verified or not floor:return
        self.last_verified=now
        # Allow a full approach after a long search. Repeated corrections,
        # or losing and reacquiring the crest, must not renew that allowance.
        if approaching and not self.crossing:
            self.crossing=True
            self.last=None
            self.since=now
        if self.since is None:self.since=now
        # A slow capture/OCR loop gets the same budget in frames rather than
        # wall-clock seconds. Fast loops keep the original 10/20 second bounds;
        # normal test calls without a timing hint are unchanged.
        scale=min(3.,slow/.45) if isinstance(slow,(int,float)) and slow>.45 else 1.
        # The same 30/60 s crossing budget now applies in both capture modes;
        # background PostMessage input can be just as slow as a foreground
        # camera alignment and must not reset the room early.
        base=FOREGROUND_CROSSING_TIMEOUT if self.crossing else SEARCH_TIMEOUT
        limit=FOREGROUND_CROSSING_LIMIT if self.crossing else SEARCH_TIMEOUT
        if self.crossing and self.last is None:
            if progress:self.progress_at=now
            if (now-self.since>=base*scale and self.progress_at is not None
                    and now-self.progress_at<=PROGRESS_WINDOW*scale):
                self.extended=True
        timeout=((limit if self.extended else base)
                 if self.crossing else SEARCH_TIMEOUT)*scale
        early=now-self.since<timeout
        if early:
            # Native reset is repeatable and costs no stay.  There is no save
            # fallback anymore, so a paused route must authorize the reset.
            if not (stalled and not progress and not finishing and allow_unstuck):
                return
        if early or (total_rooms and isinstance(img,np.ndarray)):
            # The ordinary timeout must not bypass the fresh-frame check
            # used by an early stall. Exclude the HUD, isolated pixel noise
            # and uniform changes in exposure. Compare all colour channels.
            sample=None
            if isinstance(img,np.ndarray):
                area=img[150:555:8,124:1156:8]
                if area.size:sample=area.copy().reshape(len(area),-1)
            if (probe and self.last==('pause',floor) and sample is not None and probe[4] is not None
                    and sample.shape==probe[4].shape
                    and np.count_nonzero(scenery_delta(probe[4],sample)>=3)<8):
                self.stall_probe=probe
                return Seen(PREFIX+'等待新的房间画面核对选门目标')
            self.stall_probe=(floor,total_rooms,stalled if early else '',now,sample)
        # Do not replace the final two-frame crossing check or the resulting
        # room transition with Esc. Never reset the timer or undo a pending pause.
        if (self.crossing and finishing and self.last is None
                and now-self.since<timeout+FINAL_STEP_GRACE):return
        # Keep visual stalls distinct from the normal watchdog timeout.
        detail_log.snapshot('恢复.停滞' if early else '恢复.超时',floor=floor,crossing=self.crossing,extended=self.extended,
                            timeout=timeout,elapsed=round(now-self.since,3),
                            used=floor in self.used,repeated=floor in self.repeated)
        if not allow_unstuck:
            # The only permitted recovery is the native in-room reset.  If
            # the caller cannot verify the stay, stop rather than silently
            # reintroducing the removed save/renew path.
            return self.stop('第 %d 间 · 卡住但未确认可用的脱离卡死，已停止，请手动处理'%floor,'route')
        current=entry or (room_context(reader,img) if reader is not None else None)
        if self.last!=('pause',floor):
            self.candidate=current
            self.unstuck_allowed=True
            self.unstuck_permitted=True
            self.last=('pause',floor)
            reason=stalled if early else ('过门超时' if self.crossing else '找门超时')
            return Seen(PREFIX+reason+' · 再次核对选门目标')
        if current and self.candidate and current!=self.candidate:
            self.candidate=current
            return Seen(PREFIX+'再次核对原层级和难度')
        self.expected=current
        # Keep the exact menu token for input authorization. An early stall
        # has a verified cause and must not be reported as a timer expiry.
        self.pause_message=PREFIX+stalled+' · 打开暂停菜单' if early else PAUSE_LABEL
        return Seen(PAUSE_LABEL,'menu')

    def stop(self,text,retry_kind=''):
        self.halted=True
        self.retry_kind=retry_kind
        return Seen(PREFIX+text)

    def confirm(self,key,label,point):
        old=self.last
        self.last=(key,point)
        if not old or old[0]!=key or max(abs(x-y) for x,y in zip(point,old[1]))>6:
            return Seen(PREFIX+'核对'+label)
        return Seen(PREFIX+label,'click',tuple(2*n for n in point))

    def still_valid(self,v,img):
        """Do not reuse a cached menu hit after the mouse idle wait."""
        if not self.last:return False
        key,previous=self.last
        if key!='unstuck' or not self.unstuck_allowed or self.phase!='pause':return False
        final=bool(self.total_rooms and self.floor>=self.total_rooms)
        if final:
            headers=pause_header(v,img)
            fraction=any(re.fullmatch(rf'{self.floor}/{self.total_rooms}',s)
                         for s in headers)
            point=(unstuck_button(v,img)
                   if '暂停中' in headers and '进度' in headers and fraction else None)
        else:
            choice=pause_choice(v,img,self.floor,self.expected,total_rooms=self.total_rooms,
                                require_rank=True,require_keep=False)
            expected=self.context or self.expected
            point=(unstuck_button(v,img)
                   if choice and (expected is None or choice[0]==expected) else None)
        return bool(point and max(abs(x-y) for x,y in zip(point,previous))<=6)

    def record(self,now):
        key=self.last[0]
        first=key!=self.phase
        if key=='unstuck':
            self.unstuck_sent.add(self.floor)
            self.unstuck_allowed=False
            self.unstuck_permitted=False
            self.reset_after=now+RESET_HOLD
            self.reset_interrupted=False
            self.reset_probe=None
        if key=='pause':
            self.stall_probe=None
            self.menu_settle_until=now+3.
            if self.floor in self.used:self.repeated.add(self.floor)
            self.used.add(self.floor)
            self.context=None
        self.phase=key
        self.last=None
        self.until=now+(.45 if key=='pause' else 1.2)
        if first:self.deadline=now+(20 if key in ('pause','unstuck') else 60)

    def reset_status(self):
        return Seen(PREFIX+('位置重置中断，等待画面稳定' if self.reset_interrupted
                            else '等待位置重置完成，倒计时期间保持静止'))

    def reset_wait(self,v,img,stage,now):
        text=reset_message(v,img)
        if text=='interrupted':self.reset_interrupted=True
        if text or now<self.reset_after:
            self.reset_probe=self.last=None
            self.until=now+.28
            return self.reset_status()
        if not stage:
            # An unavailable reset can leave the pause menu up. Re-verify the
            # named native button instead of falling back to the removed save
            # and renew path.
            choice=pause_choice(v,img,self.floor,self.context,total_rooms=self.total_rooms,
                                require_rank=True,require_keep=False)
            if (choice and (not self.context or choice[0]==self.context)
                    and not names(v,img,(410,265,869,490))):
                self.context=choice[0]
                self.phase='pause'
                self.deadline=now+20.
                self.reset_probe=self.last=None
                self.unstuck_allowed=True
                return Seen(PREFIX+'暂停页仍在，重新核对脱离卡死')

    def reset_settled(self,g,now):
        if not isinstance(g,np.ndarray) or g.shape!=(720,1280):return False
        current=room_view(g)
        sample=g[150:555:6,124:1156:6].copy()
        old,self.reset_probe=self.reset_probe,(now,current,sample)
        if not old or not .08<=now-old[0]<=NAV_RECHECK_MAX:return False
        # Two evolving frames with quiet side walls, no loading cuts or frozen HUD.
        return (np.abs(current.astype(np.int16)-old[1]).mean()<=6.
                and np.count_nonzero(np.abs(sample.astype(np.int16)-old[2])>=3)>=8)

    def observe(self,v,img,g,stage,now):
        # One snapshot per call covers every return below. Without it the
        # branch that keeps returning the same label is invisible.
        if detail_log.enabled():
            detail_log.snapshot('恢复.observe',
                                phase=self.phase or '-',floor=self.floor,stage=stage or '-',
                                until=round(now-self.until,3),deadline=round(self.deadline-now,3),
                                ctx=self.context,exp=self.expected,
                                allow=self.unstuck_allowed,perm=self.unstuck_permitted,
                                v='-' if v is None else 'ok',last=self.last)
        if now>=self.deadline:
            reason={'pause':'未能确认暂停页和脱离卡死，请手动处理',
                    'unstuck':'脱离卡死后未确认原房间，未重复点击'}
            return self.stop(f'第 {self.floor} 间 · '+reason.get(self.phase,'未能确认恢复页面')+'，已停止，未结算',
                             'recovery' if self.phase in reason else '')
        if v is None:self.last=None
        if now<self.until and self.phase=='unstuck':return self.reset_status()
        if now<self.until or v is None:return Seen(PREFIX+'等待恢复页面更新')
        if self.phase=='unstuck':
            waiting=self.reset_wait(v,img,stage,now)
            if waiting:return waiting
        if self.phase=='pause':
            progress=floor_number(g,img,v,with_total=True) if v is not None else None
            if (progress and progress[0]==progress[1] and progress[1] in (8,12)
                    and progress[0]==self.floor and self.total_rooms is None):
                self.total_rooms=progress[1]
            headers=pause_header(v,img) if v is not None else []
            fractions=[s for s in headers if re.fullmatch(r'[1-9][0-9]?/(?:8|12)',s)]
            if '暂停中' in headers and '进度' in headers and len(fractions)==1:
                shown,total=map(int,fractions[0].split('/'))
                if (total in (8,12) and 1<=shown<=total
                        and (self.total_rooms is None or total==self.total_rooms)):
                    if shown!=self.floor:
                        # The room advanced while the old plan still held the
                        # old number; the pause page is the live truth.
                        self.expected=self.context=None
                        self.floor=shown
                    # The live pause page is authoritative when the room HUD
                    # could not supply the denominator before opening it.
                    if self.total_rooms is None:self.total_rooms=total
            final=bool(self.total_rooms and self.floor>=self.total_rooms)
            if final and (self.unstuck_allowed or self.unstuck_permitted) and v is not None:
                # The final room (8/8 or 12/12) cannot save/renew. Trust only
                # the pause page heading, its exact fraction and the named
                # reset button; rank glyph OCR on the boss room is too flaky
                # for a two-frame reset confirmation.
                fraction=f'{self.floor}/{self.total_rooms}' in headers
                button=unstuck_button(v,img)
                if '暂停中' in headers and '进度' in headers and fraction and button:
                    self.unstuck_allowed=True
                    return self.confirm('unstuck','脱离卡死，重新定位房门',button)
                self.last=None
                return Seen(PREFIX+f'第 {self.floor} 间 · 等待核对暂停菜单和脱离卡死')
            can_reset=bool(self.unstuck_allowed or self.unstuck_permitted)
            if not can_reset:
                return self.stop(f'第 {self.floor} 间 · 未确认可用的脱离卡死，已停止，请手动处理','recovery')
            choice=pause_choice(v,img,self.floor,self.expected,total_rooms=self.total_rooms,
                                require_rank=True,require_keep=False)
            if choice and self.expected is None:
                self.expected=choice[0]
            if choice and self.expected and choice[0]!=self.expected:
                self.last=None
                return Seen(PREFIX+'暂停页层级或难度与预期不符，等待重新核对')
            button=unstuck_button(v,img) if choice else None
            if choice and button:
                if self.context!=choice[0]:self.last=None
                self.context=choice[0]
                return self.confirm('unstuck','脱离卡死，重新定位房门',button)
            self.last=None
            if now<self.menu_settle_until:
                return Seen(PREFIX+'等待暂停菜单和脱离卡死按钮清晰')
            return Seen(PREFIX+'等待核对暂停菜单和脱离卡死')
        if self.phase=='unstuck':
            expected=(self.floor,self.total_rooms) if self.total_rooms else self.floor
            reset_final=bool(self.total_rooms and self.floor>=self.total_rooms)
            # A native reset can also happen in an hourglass/elite room; its
            # return screen legitimately reads as approach/start/event.
            stage_ok=stage in ('doors','approach','start','event')
            if (stage_ok
                    and floor_number(g,img,v,with_total=bool(self.total_rooms))==expected):
                current,conflict=_read_room(v,img)
                if not reset_final and (not current or current!=self.context):
                    self.last=None
                    return Seen(PREFIX+'脱离卡死后核对原层级和难度')
                # Keep the floor fallback for absent text, never for a
                # readable rank contradicted by the glyphs on the screen.
                if (not reset_final
                        and (conflict or (current and self.context and current!=self.context))):
                    self.last=None
                    return Seen(PREFIX+'脱离卡死后层级或难度不符，等待重新核对')
                stable=(not self.total_rooms) or self.reset_settled(g,now)
                if self.last==('returned',self.floor) and stable:
                    self.used.discard(self.floor)
                    self.phase=''
                    self.interrupt()
                    label='重置中断后' if self.reset_interrupted else '脱离卡死后'
                    return Seen(PREFIX+label+'已核对原房间，重新找门')
                self.last=('returned',self.floor)
                return Seen(PREFIX+'核对房间进度')
        else:
            self.last=None
            target={'pause':'暂停菜单和脱离卡死','unstuck':'脱离卡死后的房间和出口'}
            return Seen(PREFIX+f'第 {self.floor} 间 · 等待核对'+target.get(self.phase,'恢复页面'))
        self.last=None
        return Seen(PREFIX+f'第 {self.floor} 间 · 等待核对脱离卡死后的房间和出口')
