"""Recover a lost hotel exit without ever registering or checking out."""
import re
import cv2
import numpy as np
from hotel_setup import TIERS, ROMAN, names, level_info, tier_target, StayRetry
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
# A repeated change of the live room context during pause confirmation is not
# progress. Stop after a few fresh disagreements instead of returning the same
# "核对" prompt forever.
CONTEXT_CHANGE_LIMIT=3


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


def _verified_two(v,img,tier,*,pause,header=()):
    """A phantom third I needs two clean strokes and a separate exact II read."""
    if not isinstance(img,np.ndarray):return False
    x,y,box=((165+16*(len(tier)-6),218,(27,200,269,244)) if pause
             else (158+15*(len(tier)-6),166,(24,156,262,184)))
    crop=img[y:y+10,x:x+19]
    if crop.shape!=(10,19,3):return False
    bars=crop.mean(axis=2)>145
    peaks=np.flatnonzero(bars.sum(axis=0)>=8)
    groups=np.split(peaks,np.flatnonzero(np.diff(peaks)>1)+1)
    if (len(groups)!=2 or any(len(g)>2 for g in groups)
            or not any(all(abs(g.mean()-p-shift)<=1.5 for g,p in zip(groups,(2,7)))
                       for shift in (0,3))
            or bars[:,peaks[-1]+2:].sum()>3 or bars.sum()>43):
        return False
    # The correct read can come from the full header alone. Still require
    # the same title on the rank line and two independent visible stems.
    lines=[s for s in header if '层级难度' in s]
    if lines==[tier+'难度II']:return True
    if lines and lines!=[tier+'难度III']:return False
    # Extra space after a narrow numeral can create another stem in the
    # OCR result. Trim it before trying other scales of the full label.
    reads=(((23,207,250,238),2),((29,203,221,242),3),(box,3.5),(box,2)) if pause else (
           ((26,156,202,184),3),(box,3),(box,1.5))
    for rect,scale in reads:
        rows=names(v,img,rect,scale)
        if rows==[tier+'难度II']:return True
        # No numeral and extra strokes are inconclusive. A different
        # tier, valid conflicting rank, or multiple labels is a veto.
        if rows and (len(rows)!=1 or rows[0] not in {
                tier+'难度'+suffix for suffix in ('','III','IIII','IIIII')}):
            return False
    # Reflections and a dark door can add a third stem on every full
    # line. The original full tier and the measured two bars are required
    # above. Independently read the suffix aligned to the tier name.
    suffix=(x-49,201,x+36,245) if pause else (x-49,154,x+30,182)
    words=names(v,img,suffix,2)
    if words==['级难度II']:return True
    # Bright door edges behind the pause menu can extend past the rank
    # on every wide crop. Trim at the measured glyphs and require the
    # entire tier plus its numeral, never the screen position on its own.
    return (pause and words==['级难度III'] and lines==[tier+'难度III']
            and names(v,img,(27,205,x+21,238),1.5)==[tier+'难度II'])


def _single_stem(crop):
    if crop.shape!=(10,19,3):return
    bars=crop.mean(axis=2)>145
    peaks=np.flatnonzero(bars.sum(axis=0)>=8)
    if (1<=len(peaks)<=2 and peaks[-1]-peaks[0]<=1
            and 6<=peaks.mean()<=11 and bars.sum()-bars[:,peaks].sum()<=4):
        return peaks


def _gold_stem(crop,peaks):
    blue,green,red=crop[:,peaks].astype(np.int16).transpose(2,0,1)
    return np.count_nonzero((red-blue>32)&(green-blue>22)&(red>=green)&(green>155))>=8


def _pause_one(v,img,tier,header):
    # On a dark pause panel the separate crop can drop I or turn it
    # into an opening quote. Never substitute the selected difficulty.
    label=tier+'难度I'
    if not isinstance(img,np.ndarray):return False
    x=165+16*(len(tier)-6)
    crop=img[218:228,x:x+19]
    peaks=_single_stem(crop)
    if peaks is None or not _gold_stem(crop,peaks):return False
    lines=[t for t in header if '层级难度' in t]
    if lines in ([tier+'难度'],[tier+'难度「']):
        # The full header can also clip I or turn it into 「. Two exact
        # readings at different scales must agree with the original floor.
        fresh=pause_header(v,img,1.5)
        digits=lambda rows:[t for t in rows if re.fullmatch(r'[1-9][0-9]?/(?:8|12)',t)]
        return ('暂停中' in fresh and '进度' in fresh and len(digits(header))==1
                and digits(header)==digits(fresh)
                and [t for t in fresh if '层级难度' in t]==[label]
                and names(v,img,(27,205,x+21,238),2.5)==[label])
    return lines==[label] and names(v,img,(27,200,269,244),1.5)==[label]


def _room_one(v,img,tier):
    # On a dark wall the 2.5x crop can drop I entirely. Only retry for
    # one isolated stem in the numeral band, then require the whole line.
    if not isinstance(img,np.ndarray):return False
    x=158+15*(len(tier)-6)
    crop=img[166:176,x:x+19]
    peaks=_single_stem(crop)
    if peaks is None:return False
    exact=False
    label=tier+'难度'
    for scale in (2,3):
        rows=names(v,img,(24,156,262,184),scale)
        if rows==[label+'I']:exact=True
        elif rows and rows not in ([label],[label+'1']):return False
    if exact:return True
    tight=names(v,img,(25,153,x+18,185),3)
    if tight==[label+'I']:return True
    if tight and tight not in ([label],[label+'1']):return False
    # On the lit arches the text detector crops off the final I at every
    # scale. An isolated *gold* stroke plus the full line on a contrast
    # crop can disambiguate the digit 1. Never use the bare digit alone.
    if not _gold_stem(crop,peaks):
        return False
    gray=cv2.cvtColor(img[156:186,24:x+54],cv2.COLOR_BGR2GRAY)
    contrast=np.clip((gray.astype(np.int16)-90)*3,0,255).astype(np.uint8)
    focused=cv2.cvtColor(contrast,cv2.COLOR_GRAY2BGR)
    rows=names(v,focused,(0,0,focused.shape[1],30),2)
    if rows in ([label+'I'],[label+'1']):return True
    if rows and (len(rows)!=1 or not rows[0].endswith('层级难度')
                 or any(rows[0]==other+'难度' and other!=tier for other in TIERS)):
        return False
    # In 5/8 the detector repeatedly clips the isolated gold I on the
    # right. Bypass detection only for the known HUD band. Both insets
    # must read the complete tier and rank as a single confident line.
    recognise=getattr(getattr(v,'ocr',None),'ocr',None)
    if not callable(recognise):return False
    for part in (img[160:179,31:x+14],img[158:183,29:x+18]):
        try:
            result=recognise(np.ascontiguousarray(part),det=False,cls=False)
            if not isinstance(result,(list,tuple)) or len(result)!=1:return False
            ((text,confidence),)=result[0]
            if not (confidence>=.95 and text in (label+'I',label+'1')):return False
        except (ValueError,TypeError,RuntimeError,cv2.error):
            return False
    return True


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
        if three_stems(img,158+15*(len(tier)-6),166):return found[0],False
        if _verified_two(v,img,tier,pause=False):return (tier,2),False
        return None,True
    # 川 and quotes are OCR artefacts, not rank aliases. Require the full
    # tier and the actual three strokes, with no contradictory rank.
    possible=[tier for tier in TIERS
              if any(tier+'难度'+s in rows for s in ('I','II','1','IIII','IIIII','"','"I','川',''))]
    if len(possible)==1 and (not found or found[0] in ((possible[0],1),(possible[0],2))):
        tier=possible[0]
        if three_stems(img,158+15*(len(tier)-6),166):return (tier,3),False
        if rows in ([tier+'难度'],[tier+'难度1']) and _room_one(v,img,tier):
            return (tier,1),False
    return (found[0] if found else None),False


def pause_choice(v,img,floor,expected=None,*,total_rooms=None,require_rank=False):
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
    rank_reads=[]
    # At 1440p enlarged III often turns into quotes or four/five strokes.
    # Try 2x before the larger crops when 2.5x cannot identify a rank.
    for scale in (2.5,2,3,3.5):
        difficulty=names(v,img,(27,200,269,244),scale)
        rank_reads.append(difficulty)
        contexts=[(tier,i) for tier in TIERS for i in range(1,len(ROMAN))
                  if tier+'难度'+ROMAN[i] in difficulty]
        if len(contexts)>1:
            detail_log.snapshot('暂停页.难度多重',scale=scale,contexts=contexts)
            return
        if contexts:
            tier,rank=contexts[0]
            if rank in (1,2) and three_stems(img,165+16*(len(tier)-6),218):
                contexts=[(tier,3)]
            elif rank==3 and scale!=3.5 and _verified_two(v,img,tier,pause=True,header=header):
                contexts=[(tier,2)]
            if expected and expected!=contexts[0]:
                detail_log.snapshot('暂停页.难度与预期不符',scale=scale,
                                    read=contexts[0],expected=expected)
                return
            break
        missing.update(tier for tier in TIERS if tier+'难度' in difficulty)
        extra_strokes.update(tier for tier in TIERS
                             if any(tier+'难度'+s in difficulty for s in ('IIII','IIIII')))
    else:
        tier=next(iter(missing)) if len(missing)==1 else ''
        if (tier and (not expected or expected==(tier,1))
                and all(row in ([],[tier+'难度'],[tier+'难度「']) for row in rank_reads)
                and _pause_one(v,img,tier,header)):
            contexts=[(tier,1)]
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


def renew(v,img,context):
    if not context:
        detail_log.snapshot('续订.无上下文')
        return
    info=level_info(v,img)
    if info!=context:
        detail_log.snapshot('续订.层级不符',read=info,context=context)
        return
    rows=v.words(img,705,590,1275,702,.9,1.5)
    if any(s in ('登记入住','配置阵容') for s,_,_ in rows):
        detail_log.snapshot('续订.当前是入住按钮',texts=[s for s,_,_ in rows][:8])
        return
    # The stay-ending button shares this row on the left. Only accept the
    # right-hand renewal button, and never click a point that also carries a
    # checkout/restart label on the same frame.
    # Recorded rows put the ending/restart control at x=802..968 and the
    # real 续订客房 control at x=1120, so the right-hand boundary stays above
    # the observed left-hand controls without excluding that real button.
    hits=[(x,y) for s,x,y in rows if s=='续订客房' and 1000<x<1240 and 610<y<685]
    if len(hits)==1:
        x,y=hits[0]
        ending=('终止并结算','退出','退出结算','重新挑战','退出战斗','退出旅馆')
        if any(s in ending and abs(u-x)<=60 and abs(v-y)<=24 for s,u,v in rows):
            detail_log.snapshot('续订.按钮与离开重叠',hits=hits,texts=[s for s,_,_ in rows][:8])
            return
        return hits[0]
    detail_log.snapshot('续订.按钮不唯一',hits=hits,texts=[s for s,_,_ in rows][:8])


class DoorRecovery:
    # Reset can be useful repeatedly in a long stay. Count delivered resets,
    # not OCR polls, and do not give a failed room a new budget on interruption.
    MAX_RESETS_PER_ROOM=4

    def __init__(self):
        self.used=set()
        self.repeated=set()
        self.rechecked=set()
        self.unstuck_sent=set()
        self.resets_by_room={}
        self.unstuck_allowed=False
        self.unstuck_permitted=False
        self.menu_settle_until=0.
        self.reset_after=0.
        self.reset_probe=None
        self.reset_interrupted=False
        self.retry=StayRetry()
        self.menu_retry=StayRetry()
        self.weekly_closed=False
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
        self.context_changes=0
        self.until=self.deadline=0.

    def interrupt(self):
        self.retry.cancel()
        self.menu_retry.cancel()
        self.reset_probe=None
        self.pause_message=PAUSE_LABEL
        self.last=None
        self.context_changes=0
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
        base=(FOREGROUND_CROSSING_TIMEOUT if foreground and self.crossing
              else CROSSING_TIMEOUT)
        limit=(FOREGROUND_CROSSING_LIMIT if foreground and self.crossing
               else CROSSING_LIMIT)
        if self.crossing and self.last is None:
            if progress:self.progress_at=now
            if (now-self.since>=base*scale and self.progress_at is not None
                    and now-self.progress_at<=PROGRESS_WINDOW*scale):
                self.extended=True
        timeout=((limit if self.extended else base)
                 if self.crossing else SEARCH_TIMEOUT)*scale
        early=now-self.since<timeout
        if early:
            if not (stalled and total_rooms and not progress and not finishing
                    and (allow_unstuck or (
                        floor not in self.rechecked and floor not in self.repeated
                        and (floor not in self.used or self.progress_at is not None)))):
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
        # A single crest, an ignored turn or a blocked strafe can arm the
        # crossing timer. Only progress after a delivered approach in this
        # observation window can justify saving the same room a second time.
        # Use the actual registered difficulty, never a preference. When
        # taking over mid-run require two consecutive room readings.
        current=entry or (room_context(reader,img) if reader is not None else None)
        native=bool(allow_unstuck and total_rooms and current)
        if not native:
            # A route retry rebuilds the navigator, so bound it here, on the
            # stay itself. No further save or retry until the room advances.
            # Native resets have a separate per-room bound independent
            # of the more restrictive save-and-renew counter.
            if floor in self.rechecked:
                return self.stop('本层重新识别后仍未过门，已停止自动重试，请手动过门')
            if floor in self.repeated or floor in self.used and self.progress_at is None:
                self.rechecked.add(floor)
                if floor in self.repeated:reason='本层已恢复两次，仍未过门'
                elif self.crossing:reason='本层恢复后未确认靠近房门，未再次保留进度'
                else:reason='本层恢复后仍未找到门'
                return self.stop(reason+'，请手动过门','route')
        if self.last!=('pause',floor):
            self.candidate=current
            self.context_changes=0
            # Check the live room again before clicking the native reset.
            self.unstuck_allowed=native
            self.unstuck_permitted=bool(allow_unstuck and total_rooms)
            self.last=('pause',floor)
            reason=stalled if early else ('过门超时' if self.crossing else '找门超时')
            return Seen(PREFIX+reason+' · 再次核对选门目标')
        if not allow_unstuck or current!=self.candidate:
            self.unstuck_allowed=False
        if current!=self.candidate:
            self.candidate=current
            self.context_changes+=1
            if self.context_changes>=CONTEXT_CHANGE_LIMIT:
                return self.stop('选门目标反复变化，无法核对原层级和难度，已停止自动重试，请手动核对')
            return Seen(PREFIX+'再次核对原层级和难度')
        # The native reset still requires the caller's permission on this
        # menu-authorizing observation too; a stale permission from an earlier
        # attempt must not re-arm a reset the caller just withdrew.
        self.unstuck_permitted=bool(self.unstuck_permitted and allow_unstuck and total_rooms)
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
        if key=='unstuck' and self.resets_by_room.get(self.floor,0)>=self.MAX_RESETS_PER_ROOM:
            self.last=None
            self.unstuck_permitted=self.unstuck_allowed=False
            return self.stop('本层已多次脱离卡死，仍未过门，请手动核对')
        old=self.last
        self.last=(key,point)
        if not old or old[0]!=key or max(abs(x-y) for x,y in zip(point,old[1]))>6:
            return Seen(PREFIX+'核对'+label)
        return Seen(PREFIX+label,'click',tuple(2*n for n in point))

    def still_valid(self,v,img):
        """Do not reuse a cached menu hit after the mouse idle wait."""
        if not self.last:return False
        key,previous=self.last
        final=bool(self.total_rooms and self.floor>=self.total_rooms)
        if not self.context and not (key=='unstuck' and self.unstuck_allowed and final):
            return False
        if key=='weekly':
            return not self.weekly_closed and weekly_overlay(v,img)==previous
        if key=='unstuck':
            if not self.unstuck_allowed or self.phase!='pause':return False
            if final:
                headers=pause_header(v,img)
                fraction=any(re.fullmatch(rf'{self.floor}/{self.total_rooms}',s)
                             for s in headers)
                point=(unstuck_button(v,img)
                       if '暂停中' in headers and '进度' in headers and fraction else None)
            else:
                choice=pause_choice(v,img,self.floor,self.expected,total_rooms=self.total_rooms,
                                    require_rank=True)
                point=unstuck_button(v,img) if choice and choice[0]==self.context==self.expected else None
        elif key=='save':
            choice=pause_choice(v,img,self.floor,self.expected,total_rooms=self.total_rooms)
            point=choice[1] if choice and choice[0]==self.context else None
        elif key=='tier':
            point=tier_target(v,img,self.context[0])
        elif key=='renew':
            point=renew(v,img,self.context)
            if self.phase=='renew' and not self.retry.matches(point):
                self.retry.cancel()
                return False
        else:return False
        valid=bool(point and max(abs(x-y) for x,y in zip(point,previous))<=6)
        if key in ('save','tier') and key==self.phase and not valid:self.menu_retry.cancel()
        return valid

    def record(self,now):
        key=self.last[0]
        if key=='weekly':
            self.weekly_closed=True
            self.last=None
            self.until=now+1.2
            return
        first=key!=self.phase
        if key=='unstuck':
            self.resets_by_room[self.floor]=self.resets_by_room.get(self.floor,0)+1
            self.unstuck_sent.add(self.floor)
            self.unstuck_allowed=False
            self.unstuck_permitted=False
            self.reset_after=now+RESET_HOLD
            self.reset_interrupted=False
            self.reset_probe=None
        if key=='pause':
            self.stall_probe=None
            self.retry=StayRetry()
            self.menu_settle_until=now+3.
            if self.floor in self.used:self.repeated.add(self.floor)
            self.used.add(self.floor)
            self.context=None
        if key in ('save','tier'):
            if first:self.menu_retry=StayRetry()
            self.menu_retry.record(self.last[1],now)
        if key=='renew':self.retry.record(self.last[1],now)
        self.phase=key
        self.last=None
        self.until=now+(.45 if key=='pause' else 1.2)
        # Both saving and renewing can include a long loading screen.
        # An already verified save button can still wait up to ten seconds
        # for the user's cursor to become idle. Its position is rechecked.
        if first:self.deadline=now+(20 if key in ('pause','unstuck') else 60)

    def same_menu_point(self,v,img):
        if self.phase=='save':
            choice=pause_choice(v,img,self.floor,self.context,total_rooms=self.total_rooms)
            if choice and choice[0]==self.context:return choice[1]
        elif self.phase=='tier':
            return tier_target(v,img,self.context[0])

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
            # An unavailable reset can leave the original pause menu up.
            # Fall back to a *separate* double check of Save. No second reset.
            choice=pause_choice(v,img,self.floor,self.context,total_rooms=self.total_rooms,require_rank=True)
            if choice and choice[0]==self.context and not names(v,img,(410,265,869,490)):
                self.phase='pause'
                self.deadline=now+20.
                self.reset_probe=self.last=None
                return Seen(PREFIX+'暂停页仍在，重新核对保留进度')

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
                                v='-' if v is None else 'ok',
                                retry=self.retry.point is not None,
                                menu_retry=self.menu_retry.point is not None,
                                last=self.last)
        if now>=self.deadline:
            reason={'pause':('已识别保留进度，未能完成点击，请检查鼠标是否空闲'
                             if self.context else '未能核对暂停页进度、难度或保留进度按钮'),
                    'save':'保留进度后未找到原层级或续订客房',
                    'tier':'未确认原层级和难度的续订客房按钮',
                    'renew':'续订后未确认返回原房间',
                    'unstuck':'脱离卡死后未确认原房间，未重复点击'}
            return self.stop(f'第 {self.floor} 间 · '+reason.get(self.phase,'未能确认恢复页面')+'，已停止，未结算',
                             'recovery' if self.phase in reason else '')
        if self.phase=='renew':
            if stage or v is None:self.retry.cancel()
            point=self.retry.poll(now,lambda:renew(v,img,self.context))
            if point:
                self.last=('renew',point)
                return Seen(PREFIX+'续订客房','click',tuple(2*n for n in point))
        if self.phase in ('save','tier') and self.menu_retry.point:
            if stage or v is None:self.menu_retry.cancel()
            point=self.menu_retry.poll(now,lambda:self.same_menu_point(v,img))
            if point:
                self.last=(self.phase,point)
                label='保留进度' if self.phase=='save' else '返回'+self.context[0]
                return Seen(PREFIX+label,'click',tuple(2*n for n in point))
            if self.menu_retry.point:return Seen(PREFIX+'等待恢复页面更新')
        if v is None:self.last=None
        if now<self.until and self.phase=='unstuck':return self.reset_status()
        if now<self.until or v is None:return Seen(PREFIX+'等待恢复页面更新')
        if self.phase=='unstuck':
            waiting=self.reset_wait(v,img,stage,now)
            if waiting:return waiting
        if self.phase in ('save','tier') and not stage:
            blank=weekly_overlay(v,img)
            if blank:
                if self.weekly_closed:return self.stop('每周报酬仍遮挡续订，请手动关闭','weekly_overlay')
                return self.confirm('weekly','点击空白处关闭每周报酬',blank)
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
                        # The room advanced while the previous plan still held
                        # the old number; the pause page is the live truth.
                        self.expected=self.context=None
                        self.floor=shown
                    if shown==total:
                        self.total_rooms=total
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
            choice=pause_choice(v,img,self.floor,self.expected,total_rooms=self.total_rooms,
                                require_rank=can_reset)
            if self.unstuck_allowed or self.unstuck_permitted:
                button=unstuck_button(v,img) if choice else None
                if (choice and self.unstuck_permitted and not self.unstuck_allowed
                        and button):
                    # The live HUD read failed, but the pause page itself just
                    # verified the same floor, tier and rank. A visible native
                    # reset is the preferred recovery instead of saving and
                    # re-entering the room.
                    self.unstuck_allowed=True
                if choice and self.expected is None:
                    self.expected=choice[0]
                # The heading, fraction, rank and buttons finish fading
                # in at different times. A partial page is not evidence
                # that the client lacks a reset button.
                reset=button if button and choice and choice[0]==self.expected else None
                if reset:
                    if self.context!=choice[0]:self.last=None
                    self.context=choice[0]
                    return self.confirm('unstuck','脱离卡死，重新定位房门',reset)
                self.last=None
                if self.unstuck_allowed and now<self.menu_settle_until:
                    return Seen(PREFIX+'等待暂停菜单和脱离卡死按钮清晰')
                self.unstuck_allowed=False
                self.unstuck_permitted=False
            if choice:
                context,pt=choice
                if self.context!=context:self.last=None
                self.context=context
                return self.confirm('save','保留进度',pt)
        elif self.phase in ('renew','unstuck'):
            expected=(self.floor,self.total_rooms) if self.total_rooms else self.floor
            reset=self.phase=='unstuck'
            reset_final=bool(reset and self.total_rooms and self.floor>=self.total_rooms)
            # A native reset can also happen in an hourglass/elite room; its
            # return screen legitimately reads as approach/start/event.
            stage_ok=stage in ('doors','approach','start','event')
            if (stage_ok
                    and floor_number(g,img,v,with_total=bool(self.total_rooms))==expected):
                current,conflict=_read_room(v,img)
                if reset and not reset_final and (not current or current!=self.context):
                    self.last=None
                    return Seen(PREFIX+'脱离卡死后核对原层级和难度')
                # Keep the floor fallback for absent text, never for a
                # readable rank contradicted by the glyphs on the screen.
                if (not reset_final
                        and (conflict or (current and self.context and current!=self.context))):
                    self.last=None
                    return Seen(PREFIX+'续订后层级或难度不符，等待重新核对')
                stable=not (reset or self.total_rooms) or self.reset_settled(g,now)
                if self.last==('returned',self.floor) and stable:
                    if reset:self.used.discard(self.floor)
                    self.phase=''
                    self.interrupt()
                    if reset:
                        label='重置中断后' if self.reset_interrupted else '脱离卡死后'
                        return Seen(PREFIX+label+'已核对原房间，重新找门')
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
        target={'pause':'暂停菜单和保留进度','save':'已保存的原层级','tier':'续订客房','renew':'返回原房间',
                'unstuck':'脱离卡死后的房间和出口'}
        return Seen(PREFIX+f'第 {self.floor} 间 · 等待核对'+target.get(self.phase,'恢复页面'))
