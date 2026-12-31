"""Combat HUD cues, normalized to 720p. No game input is sent here."""
import inspect
import json
from copy import copy
from dataclasses import dataclass
from itertools import count
import cv2
import numpy as np
from project_paths import ASSETS
ANCHORS=dict(np.load(ASSETS / 'combat_hud.npz'))
TUTORIAL=np.load(ASSETS / 'tutorial_hud.npz')['title']
with np.load(ASSETS / 'simple_hud.npz',allow_pickle=False) as _data:
    SIMPLE_HUD=_data['mode_hud']
    SIMPLE_TRAINING=_data['lesson']
KEYCODES={'E':69,'Q':81,'One':49,'Two':50,'Three':51,'Four':52,'MB':4}
def hud_scores(img):
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    rois=(g[330:477,1110:],g[330:477,1110:],g[568:630,1110:],g[624:695,1040:1185],
          g[642:700,490:600],g[147:247,:82])
    return np.array([cv2.matchTemplate(r,ANCHORS[k],cv2.TM_CCOEFF_NORMED).max()
                     for k,r in zip(('guard','dash','e','q','hp','task'),rois)],dtype='f')

def defense_keys(img):
    """Verify both the action label and its binding on the combat HUD."""
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    roi=g[330:477,1110:]
    keys={}
    for name,move,key in (('guard','guard','鼠标右键'),('dash','dodge','Shift')):
        t=ANCHORS[name]
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(roi,t,cv2.TM_CCOEFF_NORMED))
        if score<.58:continue
        h,w=t.shape
        patch=roi[y:y+h,x:x+w]
        if (cv2.matchTemplate(patch[:,:28],t[:,:28],cv2.TM_CCOEFF_NORMED)[0,0]>.58 and
                cv2.matchTemplate(patch[:,30:],t[:,30:],cv2.TM_CCOEFF_NORMED)[0,0]>.65):
            keys[move]=key
    return keys

def combat_frame_limit(move):
    # Allow a little more processing time for defense, never for ordinary attacks.
    return .20 if move in ('guard','dodge') else .16


def defense_strip(raw,layout):
    """On native 16:10 the cue follows the bottom HUD, not the scaled middle band."""
    h,w=raw.shape[:2]
    if len(layout.logical)!=6 or abs(w/h-1.6)>.01:return None
    scale=w/1280
    band=raw[h-round(286*scale):h-round(200*scale),round(598*scale):round(682*scale)]
    return cv2.resize(band,(84,86),interpolation=cv2.INTER_AREA)


def _detail(a,sigma=2.):
    gray=a.astype(np.float32)
    return gray-cv2.GaussianBlur(gray,(0,0),sigma)


# Origins relative to the right-hand legend strip on the 720p HUD.
_BOSS_LEGENDS=tuple((x,y,_detail(t,1.5)) for x,y,t in (
    (29,17,SIMPLE_HUD),(52,72,ANCHORS['guard']),(27,100,ANCHORS['dash'])))


def _timed_boss_hud(gray):
    """Recover faint legends on bright arenas only with timer and a boss bar."""
    from hotel import score
    if score(gray,'clock')<=.64:return False
    for top,bottom,inset in ((48,57,3),(61,66,2)):
        bar=gray[top:bottom+1,470:810].astype(np.float32)
        rim=(bar[0]+bar[-1])*.5
        inside=bar[inset:-inset].mean(axis=0)
        if np.count_nonzero(np.abs(rim-inside)>32)>.48*rim.size:break
    else:return False
    side=_detail(gray[315:450,1180:1280],1.5)
    scores=[]
    for x,y,t in _BOSS_LEGENDS:
        h,w=t.shape
        scores.append(cv2.matchTemplate(side[y-3:y+h+3,x-7:x+w+4],t,cv2.TM_CCOEFF_NORMED))
    # Require the labels to agree on the same offset, even during skill effects.
    simple,guard,dash=scores
    pos=cv2.minMaxLoc(simple+dash+.6*guard)[3]
    x,y=pos
    return bool(max(simple[y,x],guard[y,x])>.26 and dash[y,x]>.39)


def _edges_match(patch,template):
    return cv2.matchTemplate(_detail(patch),_detail(template),cv2.TM_CCOEFF_NORMED).max()


def defense_prompt(img,*,strip_override=None,stats=None):
    """The transient key and caption are stacked below the player at 720p.
    The legend on the right is always present and cannot trigger an action.
    """
    # Tolerate small offsets in the short-lived pair during aerial attacks.
    # Keep both elements tied together, well clear of the permanent legend.
    left,top=598,434
    center=img[top:520,left:682] if strip_override is None else strip_override
    g=cv2.cvtColor(center,cv2.COLOR_BGR2GRAY) if center.ndim==3 else center
    matches=[]
    for move in ('guard','dodge'):
        # Match the growing keycap and its caption at the same animation scale.
        for icon,text in zip(ANCHORS['key_'+move],ANCHORS['text_'+move]):
            h,w=icon.shape
            # Search only the player-centred strip. A brighter effect outside
            # this strip must not win the match and mask a valid key.
            start=640-left-w//2-20
            strip=g[:66,start:start+w+40]
            _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(strip,icon,cv2.TM_CCOEFF_NORMED))
            x+=start
            patch=g[y:y+h,x:x+w]
            if score<.56 or patch.std()<16:continue
            cx=x+w//2
            label=g[y+19:y+38,cx-14:cx+14]
            caption=cv2.matchTemplate(label,text,cv2.TM_CCOEFF_NORMED).max()
            # Keep the original pair, or let a strong cue support a faded one.
            direct=((score>=.72 and caption>=.53) or (score>=.66 and caption>=.60)
                    or (score>=.80 and caption>=.48))
            # A bright gradient may wash out both cues. Require strong local
            # detail in *both* patches instead of lowering the global thresholds.
            enhanced=(not direct and caption>=.43 and _edges_match(patch,icon)>=.78
                      and _edges_match(label,text)>=.70)
            if stats is not None and (direct or enhanced or (not matches and score>stats.get('icon',0))):
                stats.update(candidate=move,icon=round(score,3),caption=round(float(caption),3),
                             enhanced=bool(enhanced),bottom=strip_override is not None)
            if direct or enhanced:
                # At the smallest scale, 化解 can partially match 闪避.
                other='text_dodge' if move=='guard' else 'text_guard'
                if any(cv2.matchTemplate(label,t,cv2.TM_CCOEFF_NORMED).max()>=max(.60,caption)
                       for t in ANCHORS[other]):
                    continue
                matches.append((move,(left+cx,top+y+h//2)))
                break
    return matches[0] if len(matches)==1 else ('',())


def _run_hold_check(check,img,now=None):
    if not callable(check):return False
    try:
        params=list(inspect.signature(check).parameters.values())
        accepts_now=(any(p.kind==inspect.Parameter.VAR_POSITIONAL for p in params)
                     or sum(p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                       inspect.Parameter.POSITIONAL_OR_KEYWORD)
                            for p in params)>=2)
    except (TypeError,ValueError):
        accepts_now=False
    return bool(check(img,now) if accepts_now else check(img))


def active(img,*,allow_hotel=False,confirmed_prompt=False,hold_check=None,now=None):
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    guard,dash,e,q,hp,task=hud_scores(gray)
    # Slow-motion effects can wash out both right-hand labels. Only the
    # paired transient key + caption permits weaker legend and skill scores.
    if confirmed_prompt and hp>.80 and max(guard,dash)>.40 and max(e,q)>.40:
        return True
    # The simplified HUD dims skills while the preset combo is playing.
    if hp>.70 and max(guard,dash)>.49:
        label=cv2.matchTemplate(gray[310:388,1110:1260],SIMPLE_HUD,cv2.TM_CCOEFF_NORMED).max()
        if label>.70 and (min(guard,dash)>.46 or
                cv2.matchTemplate(gray[140:215,:235],SIMPLE_TRAINING,cv2.TM_CCOEFF_NORMED).max()>.68):
            return True
    if allow_hotel and hp>.80 and min(guard,dash)>.40 and max(guard,dash)>.46:
        # Dimmed key legends after a focus change are weak evidence by
        # themselves. Require the hotel timer, exit icon and enemy objective.
        from hotel import timed_battle
        if timed_battle(gray):return True
    legends=(guard>.60 and dash>.55) or (guard>.46 and dash>.72 and task>.64)
    if legends and sum([e>.58,q>.56,hp>.70,task>.62])>=2:return True
    if hp>.62 and _timed_boss_hud(gray):return True
    # Arena effects can wash out the HP ornament or a right-hand key.
    # Never carry forward a previous frame. For a missing landmark require
    # the other group plus the arena, on-field portrait and a live skill.
    bright=guard>.64 and dash>.62 and task>.78 and hp>.45 and max(e,q)>.30
    partial=(task>.65 and max(e,q)>.45 and
             (hp>.75 and min(guard,dash)>.28 and max(guard,dash)>.55 or
              hp>.38 and min(guard,dash)>.68))
    if (bright or partial) and img.shape==(720,1280,3):
        from hotel import score
        if score(gray,'clock')>.68 and (bright or
                score(gray,'exit')>.80 and score(gray,'objective')>.72 and score(gray,'enemy')>.54):
            from rotation_trial import active_slot,read_portrait,skill_signal
            slot=active_slot(img)
            rid=read_portrait(img,slot) if slot else None
            if rid and any(skill_signal(img,rid,key) is True for key in ('E','Q')):
                return True
    if legends and hp>.65 and cv2.matchTemplate(gray[130:250,:280],TUTORIAL,cv2.TM_CCOEFF_NORMED).max()>.67:
        # The dodge lesson hides both skills. Its title and health bar remain visible.
        return True
    from hdr_compat import bright_ground_hud_active
    if bright_ground_hud_active(gray, hud_scores):
        return True
    return _run_hold_check(hold_check,img,now)



def simple_hud_state(img):
    # Check the simplified attack label above the two permanent legends.
    # A missing label alone is not proof, especially during skill animations.
    if (not isinstance(img,np.ndarray) or img.dtype!=np.uint8
            or img.shape not in ((720,1280),(720,1280,3))):return None
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY) if img.ndim==3 else img
    strip=g[310:383,1110:1280]
    label=cv2.matchTemplate(strip,SIMPLE_HUD,cv2.TM_CCOEFF_NORMED).max()
    if label>.68:return True
    detail=cv2.matchTemplate(_detail(strip,1.5),_BOSS_LEGENDS[0][2],cv2.TM_CCOEFF_NORMED).max()
    if detail>.40:return True
    if label>.44 or detail>.29:return None
    guard,dash,e,q,hp,_=hud_scores(g)
    if min(guard,dash)>.67 and hp>.78 and max(e,q)>.60 and min(e,q)>.42:
        return False
    return None


class SimpleModeWatch:
    """Passive check only. Three clear samples, one notice until a confirmed recovery."""
    def __init__(self):
        self.next_at=0.
        self.last=None
        self.hits=0
        self.warned=False

    def observe(self,img,now):
        if now<self.next_at:return False
        if now-self.next_at>1.:self.hits=0
        self.next_at=now+.35
        state=simple_hud_state(img)
        self.hits=self.hits+1 if state is self.last else 1
        self.last=state
        if state is None or self.hits<3:return False
        notify=not state and not self.warned
        self.warned=not state
        return notify


def star(img):
    """Detect a light cross and measure its core and warm halo in the 720p HUD."""
    roi=img[36:612,128:1152]
    b,g,r=cv2.split(roi)
    bright=((r>235)&(g>217)&(b>95)).astype(np.float32)
    # Require intersecting rays, not just warm pixels.
    line_x=cv2.boxFilter(bright,-1,(309,1),borderType=cv2.BORDER_CONSTANT)
    line_y=cv2.boxFilter(bright,-1,(1,277),borderType=cv2.BORDER_CONSTANT)
    score=cv2.dilate(line_x,np.ones((7,1),np.uint8))*cv2.dilate(line_y,np.ones((1,7),np.uint8))
    _,strength,_,(x,y)=cv2.minMaxLoc(score)
    if strength<.023:return np.zeros(8,dtype='f'),()
    xx,yy=np.ogrid[-128:129,-128:129]
    radius=xx*xx+yy*yy
    mask=radius<128**2
    crop=roi[max(0,y-128):y+129,max(0,x-128):x+129]
    m=mask[max(0,128-y):max(0,128-y)+crop.shape[0],max(0,128-x):max(0,128-x)+crop.shape[1]]
    bh,gh,rh=[c.astype('i') for c in cv2.split(crop)]
    warm=(rh>224)&(gh>178)&(rh-bh>36)&(rh-gh<54)
    white=(bh>218)&(gh>245)&(rh>245)
    orange=(rh>220)&(rh-gh>62)
    gold=(rh>235)&(gh>211)&(rh-bh>32)&(rh-gh<42)
    def frac(a):return np.count_nonzero(a&m)/m.sum()
    rows=line_x[max(0,y-4):y+5,x].max()
    cols=line_y[y,max(0,x-4):x+5].max()
    features=np.array([strength,rows,cols,frac(warm),frac(white),frac(orange),frac(gold),frac(gold)/(frac(orange)+.03)],'f')
    return features,(x+128,y+36)


def _thin_gold_cross(img,xy,f):
    """Re-measure antialiased, single-pixel rays only with four long arms.

    A resize can blend a white line into the arena. Require the same row
    (or column) to stand out on both sides beyond star()'s central sample.
    Keep the original halo, color measurements and classifier threshold.
    """
    if not (f[1]>.54 and f[2]>.55 and f[3]>.025 and f[6]>.009 and f[5]<.03):
        return None
    x,y=xy
    radius=194
    if not (radius<=x<img.shape[1]-radius and radius<=y<img.shape[0]-radius):
        return None

    def coverage(strip,half):
        b,g,r=cv2.split(strip.astype(np.int16))
        center=g[5:-5]
        contrast=center-np.maximum(g[:-10],g[10:])
        b,r=b[5:-5],r[5:-5]
        narrow=(contrast>36)&(center>145)&(r>165)&(b>90)&(r+8>=center)
        # The outer 40 pixels at each end must support the same thin line.
        wings=(narrow[:,:40].sum(1)>=30)&(narrow[:,-40:].sum(1)>=30)
        if not wings.any():return 0.
        line=narrow|((r>235)&(center>217)&(b>95))
        return line[wings,radius-half:radius+half+1].mean(1).max()

    horizontal=coverage(img[y-12:y+13,x-radius:x+radius+1],154)
    if horizontal<.75:return None
    vertical=coverage(img[y-radius:y+radius+1,x-12:x+13].swapaxes(0,1),138)
    if vertical<.75:return None
    measured=f.copy()
    measured[1:3]=horizontal,vertical
    measured[0]=horizontal*vertical
    return measured


def _overlapping_gold_cross(img,xy,f):
    """Resolve competing horizontal beams crossing one vertical ray.

    In a group fight, resampling can move the brightest intersection
    onto another enemy's horizontal beam. Only retry a warm, already
    two-axis candidate. Local sharpening finds the other line, but
    all four distant arms must also be present in the original pixels.
    """
    if not (f[1]>.54 and f[2]>.55 and f[3]>.045 and f[4]>.01 and f[5]<.03 and f[6]>.02):
        return None
    x,y=xy
    radius,dx,dy=194,8,48
    if not (radius+dx<=x<img.shape[1]-radius-dx and radius+dy<=y<img.shape[0]-radius-dy):
        return None
    # Match star()'s 309 x 277 sampling lengths with a small blur margin.
    w,h=158,dy+138+4
    region=img[y-h:y+h+1,x-w:x+w+1]
    detail=cv2.addWeighted(region,1.75,cv2.GaussianBlur(region,(5,5),1.),-.75,0)
    mask=cv2.inRange(detail,(96,218,236),(255,255,255))
    rows=mask[h-dy:h+dy+1,w-154:w+155].mean(axis=1)/255
    i=int(rows.argmax())
    if abs(i-dy)<16 or rows[i]<.80:return None
    line=h+i-dy
    cols=mask[line-138:line+139,w-dx:w+dx+1].mean(axis=0)/255
    j=int(cols.argmax())
    if cols[j]<.80:return None
    cx,cy=x+j-dx,y+i-dy

    def arms(strip):
        b,g,r=cv2.split(strip.astype(np.int16))
        light=(b[6]>84)&(g[6]>145)&(r[6]>170)&(r[6]+8>=g[6])
        thin=light&(g[6]-np.maximum(g[0],g[-1])>20)
        return all(a.sum()>=32 and t.sum()>=20 for a,t in
                   ((light[:40],thin[:40]),(light[-40:],thin[-40:])))

    if not (arms(img[cy-6:cy+7,cx-radius:cx+radius+1]) and
            arms(img[cy-radius:cy+radius+1,cx-6:cx+7].swapaxes(0,1))):
        return None
    measured=f.copy()
    measured[:3]=rows[i]*cols[j],rows[i],cols[j]
    return measured,(cx,cy)


def _long_gold_ray(img,xy):
    """Reject short local hammer sparks without excluding low enemy attacks."""
    x,y=xy
    if y<360:
        return True
    # A real warning extends beyond the vertical arm used by star(). Test
    # both directions because the player or an overlay can cover one end.
    for top,bottom in ((y-285,y-148),(y+148,y+285)):
        patch=img[max(36,top):min(680,bottom),x-9:x+10]
        if len(patch)<45:continue
        b,g,r=cv2.split(patch)
        if ((r>235)&(g>217)&(b>95)).mean(axis=0).max()>=.25:
            return True
    return False


def red_features(img):
    # Bright red-pink halo around the white cross. Ignore warm orange sparks.
    roi=img[36:612,128:1152]
    b,g,r=cv2.split(roi)
    mask=cv2.inRange(roi,(56,0,211),(226,185,255))
    mask &= (cv2.subtract(r,g)>64).astype('uint8')
    if cv2.countNonZero(mask)<500:return np.zeros(8,'f'),()
    horiz=cv2.boxFilter(mask,cv2.CV_32F,(321,1),borderType=cv2.BORDER_CONSTANT)
    vert=cv2.boxFilter(mask,cv2.CV_32F,(1,291),borderType=cv2.BORDER_CONSTANT)
    score=cv2.dilate(horiz,np.ones((15,1),np.uint8))*cv2.dilate(vert,np.ones((1,15),np.uint8))
    _,s,_,(x,y)=cv2.minMaxLoc(score)
    if s<.02:return np.zeros(8,'f'),()
    l=mask[max(0,y-16):y+17,max(0,x-170):max(0,x-35)]
    rt=mask[max(0,y-16):y+17,x+35:x+171]
    top=mask[max(0,y-155):max(0,y-35),max(0,x-16):x+17]
    bot=mask[y+35:y+156,max(0,x-16):x+17]
    arms=[(a.max(axis=k)>0).sum()/n if a.size else 0 for a,k,n in [(l,0,135),(rt,0,136),(top,1,120),(bot,1,121)]]
    core=roi[max(0,y-54):y+55,max(0,x-54):x+55]
    glint=cv2.inRange(core,(155,144,241),(255,255,255))
    fs=[s,max(horiz[max(0,y-7):y+8,x]),max(vert[y,max(0,x-7):x+8]),min(arms),np.mean(arms),cv2.countNonZero(glint)/10000,sorted(arms)[1],max(arms)]
    return np.array(fs,'f'),(x+128,y+36)

def red_rays(img,xy):
    """Look for two pink rays near the detected intersection, not orange fire."""
    x,y=xy
    top=max(0,y-136)
    roi=img[top:y+137,x-120:x+121]
    b,g,r=cv2.split(roi)
    pink=(r>220)&(b>85)&(cv2.subtract(b,g)>10)
    # The cross can be a single pixel wide late in the animation.
    vertical=pink[:,100:141].mean(axis=0).max()
    horizontal=pink[y-top-20:y-top+21].mean(axis=1).max()
    return vertical>.29 and horizontal>.32


def predict(f,model):
    x=np.array(f,dtype=float)
    x[7]=min(x[7],10.)
    w=np.array(model['weights'])
    z=(x-model['mean'])/model['std']
    return float(1/(1+np.exp(-np.clip(z@w[:-1]+w[-1],-35,35))))

class _BackgroundRetries:
    """Two late chances for one continuously visible, already sent key prompt."""
    LIMIT=2
    INTERVAL=.9

    def __init__(self,stamp):
        self.due=stamp+self.INTERVAL
        self.expires=stamp+3.
        self.count=0
        self.previous=None

    def check(self,img,now):
        # Compare the action above the key, excluding the animated prompt.
        # A small moving character during slow motion is sufficient.
        sample=img[196:418:8,448:832:8]
        previous=self.previous
        self.previous=sample.copy()
        if now<self.due or previous is None:return 0
        if np.mean(cv2.absdiff(previous,sample)>12)<.01:return 0
        self.count+=1
        self.due=now+self.INTERVAL
        return self.count


class PriorityFrame:
    """Keep defense sampling responsive and retain a preflight cue for one tick."""
    def __init__(self,clock):
        self.clock=clock
        self.queued=None
        self.last_hud=None
        self.pulse=self.pool=None

    def start_pulse(self, cam, h, scope, layout):
        """Sample once during a short press. Only the control loop can act on it."""
        if self.pulse is not None:
            return
        sample = cam.defense_probe(h)
        if sample is None:
            return
        if self.pool is None:
            from concurrent.futures import ThreadPoolExecutor
            self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='defense-frame')
        started = self.clock()
        def read():
            if not 0 <= self.clock()-started < .025:
                return None
            raw = sample()
            return raw, self.clock()
        self.pulse = scope, layout, started, self.pool.submit(read)

    def take_pulse(self, scope):
        """A late read is discarded, never joined or used as an attack frame."""
        pulse,self.pulse = self.pulse,None
        if pulse is None:
            return
        owner, layout, started, task = pulse
        if scope != owner or not task.done() or not 0 <= self.clock()-started < .11:
            task.cancel()
            return
        try:
            result = task.result()
        except Exception:
            # The next normal grab owns capture recovery and diagnostics.
            return
        if result is None:
            return
        raw, stamp = result
        if (raw is None or raw.shape[:2] != (layout.height, layout.width)
                or not started <= stamp <= self.clock()):
            return
        from viewport import Viewport
        if Viewport.detect(raw) == layout:
            return raw, stamp, started

    def close(self):
        if self.pulse is not None:
            self.pulse[-1].cancel()
            self.pulse = None
        if self.pool is not None:
            self.pool.shutdown(wait=False,cancel_futures=True)
            self.pool = None

    def track(self,stamp,visible):
        # A flash can blind the HUD for a few frames. Keep observing briefly
        # instead of sleeping at menu cadence. This never authorizes input.
        if visible:
            self.last_hud=stamp
        return self.last_hud is not None and 0<=stamp-self.last_hud<=.30

    def reacquiring(self,stamp):
        # Do not start story OCR in the middle of a swap or a bright flash.
        # This short grace period only requests a fresh frame, never input.
        return self.last_hud is not None and 0<=stamp-self.last_hud<=.65

    def delay(self,started,default):
        # Aim for a new scan every 32 ms, including capture and recognition.
        # In particular, don't add another full sleep after a blocking click.
        if self.queued is not None or self.pulse is not None:return .001
        if started is None:return default
        return max(.001,min(default,.032-max(0.,self.clock()-started)))

    def take(self,scope):
        queued,self.queued=self.queued,None
        if queued:
            owner,raw,stamp,started=queued
            if owner==scope and 0<=self.clock()-stamp<.12:
                return raw,stamp,started

    def check(self,cam,h,scope,layout,guard,cfg):
        from screen import CaptureUnavailable, StaleFrame
        from viewport import Viewport, task_frame
        self.queued=None
        started=self.clock()
        try:
            raw=cam.grab(h)
        except (CaptureUnavailable,StaleFrame):
            guard.reset()
            return True
        stamp=self.clock()
        if Viewport.detect(raw)!=layout:return True
        img=task_frame(layout.frame(raw))
        if not guard.needs_priority(img,defense_strip(raw,layout),stamp,cfg):
            return False
        self.queued=scope,raw,stamp,started
        return True


# Worker and instance battles can append to the same journal.
_WARNING_IDS=count(1)


@dataclass
class _Warning:
    number: int
    move: str
    source: str
    seen: float
    last: float
    clear: int = 0
    cancelled: bool = False

    def separated(self, now):
        # Count *observed* clear HUD frames. A slow capture or a missing
        # HUD is not by itself evidence of a second attack.
        gap = now - self.last
        return (self.clear >= 2 and gap >= .12) or (self.clear >= 1 and gap >= .20)


class Guard:
    def __init__(self):
        self.model=json.loads((ASSETS / 'combat_model.json').read_text())
        self.red_model=json.loads((ASSETS / 'red_model.json').read_text())
        self.reset()

    def reset(self):
        self.ready=0
        self.ray_ready={}
        self.visible_ray=''
        self.previous=None
        self.pending=None
        self.pending_gap=None
        self._warnings={}
        self._waiting=None
        self._caption=None
        self.latched=''
        self.last_seen=0
        self.prompt=''
        self.prompt_seen=0
        self.prompt_gaps=0
        self.handoff_until=0
        self.repeat_until=0
        self.motion_sample=None
        self.bg_retries=None
        self.details={}
        self.last_trace=('',0.)
        self.audio_hint=None
        self.hold_check=None
        self.hold_confirmed=False
        # Last frame was confirmed by active(): only then may the driver
        # consider an execution prompt outside the defense/QTE path.
        self.in_combat=False

    def trace(self,journal,stamp,now,bg,capture_ms):
        """Record recognition separately from dispatch, without saving images."""
        reason=self.details.get('decision','pair_rejected')
        if reason not in ('first','repeat','ray','ray_pending','ray_cancelled') and not self.details.get('merged_source'):
            if reason==self.last_trace[0] and stamp-self.last_trace[1]<1:return
            if reason=='pair_rejected' and self.details.get('caption',0)<.35:return
        self.last_trace=(reason,stamp)
        timing=dict(captured_at=stamp,capture_ms=capture_ms,processing_ms=round((now-stamp)*1000))
        if reason in ('first','repeat','ray'):
            timing.update(decided_at=now,wait_ms=round(1000*(now-self.details.get('seen_at',stamp))))
        return journal.add('defense',**dict(self.details,decision=reason),background=bool(bg),**timing)

    def warning_number(self, pending=False):
        if pending:
            return self._waiting.number if self._waiting else None
        return self.details.get('warning_id')

    def event_link(self):
        """Join a decision to its input even if another cue arrives next frame."""
        if self._waiting and not self.details.get('warning_id'):
            return dict(warning_id=self._waiting.number,source=self._waiting.source)
        return {k:self.details[k] for k in ('warning_id','source') if k in self.details}

    def _new(self,move,source,now):
        event=_Warning(next(_WARNING_IDS),move,source,now,now)
        self._warnings[move]=event
        return event

    def _link(self,event,decision):
        if self.details.get('decision')=='ray_cancelled' and self.details.get('warning_id')!=event.number:
            self.details['replaces']=self.details['warning_id']
            self.details.pop('cancelled',None)
        self.details.update(decision=decision,move=event.move,warning_id=event.number,
                            source=event.source,seen_at=event.seen)

    def _cancel(self,reason):
        if self._waiting:
            self._waiting.cancelled=True
            self._link(self._waiting,'ray_cancelled')
            self.details['cancelled']=reason
        self.pending=self._waiting=self.pending_gap=None

    def _ray_allowed(self,kind,now):
        # Fresh clear frames let adjacent attacks of the same colour bypass
        # the fallback cooldown. Never use alternating colours as clear frames.
        previous=self._warnings.get(kind)
        if now<self.ready and not (self._caption and self._caption.separated(now)):
            return False
        return bool((previous and previous.separated(now)) or
                    (kind!=self.latched and now>=self.ray_ready.get(kind,0)))

    def switch_focus(self):
        """Discard timed actions across Alt+Tab, retaining only a recent QTE latch."""
        prompt,seen,event=self.prompt,self.prompt_seen,self._caption
        self.reset()
        if prompt:
            self.prompt,self.prompt_seen=prompt,seen
            self.handoff_until=seen+.75
            if event:
                self._caption=self._warnings[prompt]=event

    def unsent_prompt(self,move):
        """A stale frame was dropped before dispatch. Require a fresh QTE."""
        self.bg_retries=None
        if move and self.details.get('decision')=='ray' and self.details.get('move')==move:
            # The caller knows no edge was posted. Do not suppress the next
            # freshly verified prompt as an echo of a press that never ran.
            self._warnings.pop(move,None)
            self.ray_ready.pop(move,None)
            if self.latched==move:self.latched=''
        if move and self.prompt==move and self.details.get('decision')!='repeat':
            self.prompt=''

    def prompt_result(self,move,background,sent):
        # Only a confirmed initial delivery arms the late retries. A repeat
        # must never start a new budget, including after a refused dispatch.
        if not background or not sent:
            self.bg_retries=None
            if background:self.repeat_until=0
        elif self.details.get('decision')=='first' and move==self.prompt:
            self.bg_retries=_BackgroundRetries(self.prompt_seen)

    def retry_label(self):
        n=self.details.get('persistent_retry')
        if n:return f' · 提示持续，后台补按 {n}/{_BackgroundRetries.LIMIT}'
        return ' · 补按' if self.details.get('decision')=='repeat' else ''

    def is_red(self,f):
        return bool(f[3]>.21 and f[4]>.52 and predict(f,self.red_model)>=.53)

    def needs_priority(self,img,strip,now,cfg):
        """Check a newer frame without consuming a prompt or starting a timer."""
        move,_=defense_prompt(img,strip_override=strip)
        if not active(img,allow_hotel=bool(cfg.get('allow_hotel')),confirmed_prompt=bool(move)):return True
        if self.pending and cfg.get('dodge') and not cfg.get('prompts_only'):return True
        if move and cfg.get(move):
            # The same caption can reappear on a second hit. Do not consume
            # the real latch or retry budget before the next control tick.
            return bool(move!=self.prompt or self.prompt_gaps
                        or now-self.prompt_seen>.50 or self.repeat_until>now)
        if cfg.get('prompts_only') or not (cfg.get('guard') or cfg.get('dodge')):return False
        # The optional sound hint annotates details. Keep the original
        # frame's evidence intact until observe() processes the new frame.
        probe=copy(self)
        probe.details={}
        kind,_=probe._enabled_cue(img,cfg)
        return bool(kind and self._ray_allowed(kind,now) and kind in defense_keys(img))

    def is_gold(self,f):
        # Purple counterattacks can have an almost identical white core. Require a
        # real gold halo and a tall ray to exclude them and the player's reticle.
        return bool(f[1]>.54 and f[2]>.55 and f[3]>.025 and f[6]>.009 and predict(f,self.model)>=.60)

    def _enabled_cue(self,img,enabled):
        if enabled is not None and not (enabled.get('guard') or enabled.get('dodge')):
            return '',()
        kind,xy=self.cue(img)
        if enabled is None or not kind or enabled.get(kind):
            return kind,xy
        if kind=='dodge' and enabled.get('guard'):
            self.details.pop('audio',None)
            return self._gold_cue(img)
        return '',()

    def cue(self,img):
        # An armed dodge already owns its deadline. The residual red light
        # must not hide a new parry while that deadline is approaching.
        if not self.pending:
            f,xy=red_features(img)
            if xy and f[3]>.21 and f[4]>.52 and red_rays(img,xy):
                if self.is_red(f):
                    return 'dodge',xy
                if getattr(self,'audio_hint',None)=='dodge' and predict(f,self.red_model)>=.49:
                    self.details['audio']='dodge'
                    return 'dodge',xy
        return self._gold_cue(img)

    def _gold_cue(self,img):
        f,xy=star(img)
        if xy and f[1]>.54 and f[2]>.55 and not _long_gold_ray(img,xy):
            return '',()
        if xy and self.is_gold(f):
            return 'guard',xy
        if xy:
            thin=_thin_gold_cross(img,xy,f)
            if thin is not None and self.is_gold(thin):
                return 'guard',xy
            if getattr(self,'upper_ray',False):
                other=_overlapping_gold_cross(img,xy,f)
                if other and self.is_gold(other[0]) and _long_gold_ray(img,other[1]):
                    return 'guard',other[1]
        if (xy and getattr(self,'audio_hint',None)=='guard' and f[1]>.54 and f[2]>.55
                and f[3]>.025 and f[6]>.009 and predict(f,self.model)>=.56):
            self.details['audio']='guard'
            return 'guard',xy
        # In a high-angle boss attack the 277px cross extends outside the
        # search strip. Normalize only a strong, clipped upper ray in trials.
        if (getattr(self,'upper_ray',False) and xy and 42<=xy[1]<130 and
                f[1]>.73 and f[2]>.38 and f[3]>.035 and f[6]>.02 and f[5]<.03):
            f[2]=min(1.,f[2]*277/(139+xy[1]-36))
            f[0]=f[1]*f[2]
            if self.is_gold(f):return 'guard',xy
        return '',()

    def _repeat(self,img,now,move,first):
        """At most one follow-up on a continuous, changing combat scene."""
        if first:
            self.repeat_after=now+(.16 if move=='guard' else .24)
            self.repeat_until=self.repeat_after+.20
        elif (not self.repeat_until or now>self.repeat_until or self.prompt_gaps
              or now-self.prompt_seen>.18):
            self.repeat_until=0
            return False
        # Sample the action above the cue. Changes to the key animation alone
        # cannot prove that the fight advanced. Never retransmit a frozen frame.
        sample=img[196:418:8,448:832:8]
        previous=self.motion_sample
        self.motion_sample=sample.copy()
        if first or now<self.repeat_after or previous is None:return False
        if np.mean(cv2.absdiff(previous,sample))<2.:return False
        self.repeat_until=0
        return True

    def observe(self,img,now,delay_ms=200,*,prompts_only=False,allow_hotel=False,strip_override=None,background=False,enabled=None,hold_check=None):
        """Return status, point and a one-shot action. Never sleep on a pending dodge."""
        self.details={}
        self.visible_ray=''
        if self.pending and enabled is not None and not enabled.get('dodge'):
            self._cancel('disabled')
        move,xy=defense_prompt(img,strip_override=strip_override,stats=self.details)
        confirmed=bool(active(img,allow_hotel=allow_hotel,confirmed_prompt=bool(move)))
        check=self.hold_check if hold_check is None else hold_check
        holding=bool(not confirmed and not prompts_only and _run_hold_check(check,img,now))
        self.in_combat=confirmed
        self.hold_confirmed=holding
        if not confirmed and not holding:
            self.repeat_until=0
            self.bg_retries=None
            if move:self.details['decision']='hud_missing'
            self.prompt_gaps=0
            for event in self._warnings.values():event.clear=0
            # Keep tracking an already handled key+caption even if a flare
            # hides the side HUD. Never arm or fire a new action here.
            if move and move==self.prompt and (now-self.prompt_seen<=.30 or now<=self.handoff_until):
                self.prompt_seen=now
            elif background and not move and now-self.prompt_seen>.50 and now>self.handoff_until:
                self.prompt=''
            # A bright red flare can hide the battle HUD for a single
            # frame. Do not act on that frame or extend the original due
            # time. A second miss, another prompt or a handoff cancels it.
            if (not move and not prompts_only and self.pending and self.pending_gap is None
                    and self.previous is not None and 0<now-self.previous<=.12
                    and now<=self.pending[0]+.07):
                self.pending_gap=now
                return None
            if self.pending:self._cancel('hud_missing')
            self.previous=None
            self.latched=''
            return None
        if self.pending_gap is not None:
            if not 0<now-self.pending_gap<=.12 or 'dodge' not in defense_keys(img):
                self._cancel('hud_missing')
            self.pending_gap=None
        if move and enabled is not None and not enabled.get(move):
            self.details.update(decision='disabled',move=move)
            move=''
        if move:
            # Two clear combat frames between prompts can separate rapid hits.
            # A single missing frame needs a longer gap.
            gap=now-self.prompt_seen
            # Slow background capture alone is not evidence of a new prompt.
            # Require an observed absence before reopening the retry budget.
            rearmed=((gap>.50 and not background) or (self.prompt_gaps>=2 and gap>=.12)
                     or (self.prompt_gaps>=1 and gap>=.20))
            fire=move!=self.prompt or (rearmed and now>self.handoff_until)
            event=self._warnings.get(move)
            # A caption following the same flash confirms its identity, not
            # a second press. A pending dodge has not been delivered yet.
            merged=bool(fire and event and not event.cancelled and event.source!='prompt' and
                        0<=now-event.last<=.45 and not event.separated(now))
            if merged:
                if event is self._waiting:
                    self.details['merged_source']=event.source
                    event.source='prompt'
                else:
                    self.details['merged_source']='prompt'
                    fire=False
            elif fire or self._caption is None:
                event=self._new(move,'prompt',now)
            else:
                event=self._caption
            self._caption=event
            event.last,event.clear=now,0
            repeat=(prompts_only or getattr(self,'repeat_prompts',False)) and self._repeat(img,now,move,fire)
            if self.bg_retries:
                if (not background or fire or self.prompt_gaps or not 0<gap<=.45
                        or now>self.bg_retries.expires):
                    self.bg_retries=None
                else:
                    number=self.bg_retries.check(img,now)
                    if number:
                        self.details['persistent_retry']=number
                        repeat=True
                        if number>=self.bg_retries.LIMIT:self.bg_retries=None
            self._link(event,'first' if fire else 'repeat' if repeat else 'latched')
            self.prompt_gaps=0
            self.handoff_until=0
            self.prompt=move
            self.prompt_seen=now
            # A caption echo of the parry already sent during the red wait
            # must not silently consume the still-pending, distinct dodge.
            if self.pending and (fire or repeat or now>self.pending[0]+.14):
                if self._waiting and event is not self._waiting:
                    self.details['replaces']=self._waiting.number
                    self._waiting.cancelled=True
                self.pending=self._waiting=None
            self.ready=now+.45
            title='按键提示 · 右键化解' if move=='guard' else '按键提示 · 闪避'
            return title,tuple(i*2 for i in xy),move if fire or repeat else ''
        self.repeat_until=0
        self.bg_retries=None
        if self.prompt:
            self.prompt_gaps=min(2,self.prompt_gaps+1)
        if prompts_only:
            if self.pending:self._cancel('mode_changed')
            return '战斗中',(),''
        # Standalone assists can still run in classic mode without a QTE.
        if self.previous is not None and now-self.previous>.24:
            if self.pending:self._cancel('expired')
        self.previous=now
        if self.pending:
            due,point=self.pending
            if enabled is None or enabled.get('guard'):
                kind,xy=self._enabled_cue(img,enabled)
                parry=self._warnings.get('guard')
                if kind=='guard':
                    if self._ray_allowed(kind,now) and kind in defense_keys(img):
                        if self._waiting:self.details['during_warning']=self._waiting.number
                        return self._ray(kind,xy,now,delay_ms)
                    if parry:parry.last,parry.clear=now,0
                elif not kind and parry:
                    # A long configured delay can span two independent hits.
                    parry.clear=min(2,parry.clear+1)
            if now<due:return '红光 · 等待闪避',point,''
            if now-due<=.14 and 'dodge' in defense_keys(img):
                self.visible_ray='dodge'
                event=self._waiting or self._new('dodge','ray',now)
                event.last=now
                self._link(event,'ray')
                self.pending=self._waiting=None
                return '红光 · 闪避',point,'dodge'
            self._cancel('expired' if now-due>.14 else 'binding_missing')
            return '战斗中',(),''
        kind,xy=self._enabled_cue(img,enabled)
        if not kind:
            if now-self.last_seen>.18:self.latched=''
            for event in self._warnings.values():event.clear=min(2,event.clear+1)
            return '战斗中',(),''
        if kind not in defense_keys(img):
            self.latched=''
            self.details.update(decision='binding_missing',move=kind)
            return '战斗中',(),''
        return self._ray(kind,xy,now,delay_ms)

    def _ray(self,kind,xy,now,delay_ms):
        point=tuple(i*2 for i in xy)
        self.visible_ray=kind
        fire=self._ray_allowed(kind,now)
        event=self._warnings.get(kind)
        if not fire and event:
            event.last,event.clear=now,0
            if event.source=='prompt' and self.latched!=kind:
                self.details['merged_source']='ray'
            if self.details.get('decision')!='ray_cancelled':
                self._link(event,'ray_latched')
        self.latched=kind
        self.last_seen=now
        if fire:
            source='audio_ray' if self.details.get('audio')==kind else 'ray'
            event=self._new(kind,source,now)
            if self.audio_hint==kind:self.details['audio']=kind
            self.ray_ready[kind]=now+.88
            if kind=='dodge' and delay_ms>0:
                self.pending=(now+min(delay_ms,600)/1000,point)
                self._waiting=event
                self._link(event,'ray_pending')
                return '红光 · 等待闪避',point,''
            self._link(event,'ray')
        title='红光 · 闪避' if kind=='dodge' else '黄光 · 化解'
        return title,point,kind if fire else ''
