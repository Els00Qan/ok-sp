"""Red-ring execution prompt recognition and one-shot safety gate.

This module only inspects 1280x720 BGR frames and the project's existing key
mapping. It never hooks the keyboard and never sends input by itself: the
driver still posts the short interaction press through the guarded dispatcher.

Recognition requires all three parts of an enemy execution prompt:
  * a filled red circular background;
  * a white circular ring around it;
  * a verifiable white capital F inside the ring.

The gate requires confirmed combat, two fresh stable frames with the same
actor and position, and a recognisable interaction binding before it reports
ready. One prompt can fire at most once and only rearms after the prompt has
actually disappeared.
"""
from dataclasses import dataclass
from functools import lru_cache
from project_paths import ASSETS
import math

import cv2
import numpy as np

EXPECTED_KEY='F'
MIN_RADIUS=10.
MAX_RADIUS=96.
STABLE_TOLERANCE=4.
MAX_FRAME_GAP=.45
REARM_SECONDS=1.


@dataclass(frozen=True)
class ExecutionPrompt:
    """A recognised red-ring F prompt, in 720p task-frame coordinates."""
    center: tuple
    radius: float
    label: str = EXPECTED_KEY


@dataclass(frozen=True)
class ExecutionSignal:
    """One frame's execution decision. ``ready`` is never a send by itself."""
    ready: bool
    prompt: ExecutionPrompt|None
    reason: str
    label: str|None = None

    def __bool__(self):
        return self.ready


def resolve_interaction_key(required_label=EXPECTED_KEY):
    """Return the verified interaction label, or None when it cannot be trusted.

    The project maps the game interaction action through actions.SCANS and
    actions.VIRTUAL. Only the default single-letter F is recognised by the
    glyph verifier. A moved, missing or conflicting binding is treated as
    unknown and must stay silent rather than fall back to a raw F.
    """
    if required_label!=EXPECTED_KEY:
        return None
    try:
        import actions
    except Exception:
        return None
    virtual=getattr(actions,'VIRTUAL',None)
    scans=getattr(actions,'SCANS',None)
    if not isinstance(virtual,dict) or not isinstance(scans,dict):
        return None
    vk=virtual.get('F')
    scan=scans.get('F')
    if type(vk) is not int or type(scan) is not int:
        return None
    if not 0<scan<=0xFF:
        return None
    if not (0x41<=vk<=0x5A or 0x30<=vk<=0x39):
        return None
    label=chr(vk).upper()
    if label!=required_label:
        return None
    # A binding shared with dodge, movement, menus or skills is ambiguous and
    # could turn an execution press into a defensive or movement action.
    for name,value in virtual.items():
        if name=='F':
            continue
        if type(value) is int and value==vk:
            return None
    for name,value in scans.items():
        if name=='F':
            continue
        if type(value) is int and value==scan:
            return None
    return label


def _white_mask(img):
    b,g,r=cv2.split(img)
    low=cv2.min(cv2.min(b,g),r)
    high=cv2.max(cv2.max(b,g),r)
    return cv2.bitwise_and(cv2.compare(low,165,cv2.CMP_GE),
                           cv2.compare(cv2.subtract(high,low),75,cv2.CMP_LE))


def _red_mask(img):
    b,g,r=cv2.split(img)
    return cv2.bitwise_and(cv2.compare(r,140,cv2.CMP_GE),
        cv2.bitwise_and(cv2.compare(cv2.subtract(r,g),45,cv2.CMP_GE),
                        cv2.compare(cv2.subtract(r,b),35,cv2.CMP_GE)))


def _ring_coverage(white,center,radius,shape):
    cx,cy=center
    angles=np.linspace(0.,2.*math.pi,36,endpoint=False)
    radii=np.linspace(.72*radius,1.30*radius,11)
    xs=np.rint(cx+np.outer(np.cos(angles),radii)).astype(np.int32)
    ys=np.rint(cy+np.outer(np.sin(angles),radii)).astype(np.int32)
    height,width=shape[:2]
    inside=(xs>=0)&(xs<width)&(ys>=0)&(ys<height)
    hits=np.zeros_like(inside)
    if not inside.any():
        return False
    hits[inside]=white[ys[inside],xs[inside]]>0
    return float(hits.any(axis=1).mean())


def _red_disk_visible(red,center,radius,shape):
    cx,cy=center
    inner=.68*radius
    x0=max(0,int(math.floor(cx-inner)))
    x1=min(shape[1],int(math.ceil(cx+inner))+1)
    y0=max(0,int(math.floor(cy-inner)))
    y1=min(shape[0],int(math.ceil(cy+inner))+1)
    if x1<=x0 or y1<=y0:
        return False
    yy,xx=np.ogrid[y0:y1,x0:x1]
    disk=((xx-cx)**2+(yy-cy)**2)<=(inner*inner)
    area=int(np.count_nonzero(disk))
    if area<30:
        return False
    filled=np.count_nonzero((red[y0:y1,x0:x1]>0)&disk)
    return filled/area>=.30


def _verify_f(glyph):
    """Check the normalized binary glyph has F strokes, not E/H/P/T or a blob."""
    height,width=glyph.shape
    if height<8 or width<4:
        return False
    fill=float(glyph.mean())
    if not .12<=fill<=.72:
        return False
    columns=glyph.mean(axis=0)
    rows=glyph.mean(axis=1)
    # A tall vertical stem on the left side.
    left=max(2,width//3)
    stem=int(np.argmax(columns[:left]))
    if columns[stem]<.55:
        return False
    stem_column=glyph[:,stem]
    if stem_column[:height//3].mean()<.45 or stem_column[2*height//3:].mean()<.45:
        return False
    # Top bar reaching the right, and a shorter middle bar.
    if rows[:max(3,height//4)].max()<.45:
        return False
    if glyph[:max(4,height//4),width//2:].mean()<.22:
        return False
    middle=slice(height//3,2*height//3+1)
    if rows[middle].max()<.32:
        return False
    if glyph[middle,width//3:].mean()<.12:
        return False
    # Open space between the bars on the right excludes P/B; no bottom bar or
    # lower right stem excludes E/L/H/A.
    if glyph[height//5:2*height//5,2*width//3:].mean()>.38:
        return False
    if rows[3*height//4:].max()>.38:
        return False
    if glyph[height//2:,3*width//4:].mean()>.38:
        return False
    return True


def _glyph_inside(white,center,radius,shape):
    cx,cy=center
    inner=.68*radius
    x0=max(0,int(math.floor(cx-inner)))
    x1=min(shape[1],int(math.ceil(cx+inner))+1)
    y0=max(0,int(math.floor(cy-inner)))
    y1=min(shape[0],int(math.ceil(cy+inner))+1)
    if x1<=x0 or y1<=y0:
        return False
    patch=white[y0:y1,x0:x1]
    yy,xx=np.ogrid[y0:y1,x0:x1]
    region=((xx-cx)**2+(yy-cy)**2)<=(inner*inner)
    mask=((patch>0)&region).astype(np.uint8)
    if cv2.countNonZero(mask)<5:
        return False
    count,labels,stats,_=cv2.connectedComponentsWithStats(mask,8)
    order=sorted(range(1,count),key=lambda i:stats[i,cv2.CC_STAT_AREA],reverse=True)
    for index in order[:3]:
        x,y,w,h,area=[int(stats[index,k]) for k in (cv2.CC_STAT_LEFT,cv2.CC_STAT_TOP,
                                                   cv2.CC_STAT_WIDTH,cv2.CC_STAT_HEIGHT,
                                                   cv2.CC_STAT_AREA)]
        if area<max(5,int(.008*radius*radius)):
            continue
        if h<.22*radius or w<.12*radius or h>1.3*radius or w>1.2*radius:
            continue
        if not .25<=w/max(h,1)<=1.1:
            continue
        crop=((labels[y:y+h,x:x+w]==index).astype(np.uint8))*255
        norm=cv2.resize(crop,(20,28),interpolation=cv2.INTER_AREA)
        if _verify_f(norm>=90):
            return True
    return False


@lru_cache(maxsize=1)
def _interaction_caps():
    # The interaction key stays opaque as the countdown ring recedes.
    with np.load(ASSETS/'anchors.npz',allow_pickle=False) as bank:
        source=bank['f']
    return tuple(cv2.resize(source,(n,n),interpolation=cv2.INTER_AREA) for n in (17,18,16,19,20,22,24,26))


def _matches_cap(img,cx,cy,radius):
    if not 16<=radius<=40:return False
    x,y=round(cx),round(cy)
    area=img[y-17:y+17,x-17:x+17]
    if area.shape[:2]!=(34,34):return False
    patch=cv2.cvtColor(area,cv2.COLOR_BGR2GRAY)
    for cap in _interaction_caps():
        _,score,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(patch,cap,cv2.TM_CCOEFF_NORMED))
        if score>=.86 and max(abs(u+len(cap)//2-17),abs(v+len(cap)//2-17))<=3:
            return True
    return False


@lru_cache(maxsize=1)
def _cap_bands():
    # A 17 px interaction key and its countdown ring remain the same size
    # on the normalized viewport when a red attack effect touches the disk.
    angles=np.linspace(0.,2.*math.pi,48,endpoint=False)
    radii=np.arange(12,30)
    return (np.rint(np.outer(np.sin(angles),radii)).astype(np.intp),
            np.rint(np.outer(np.cos(angles),radii)).astype(np.intp))


def _keycap_prompts(img,red,white):
    """Find the stationary key first if the red disk is split or joined to an effect."""
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    dark=cv2.compare(gray,75,cv2.CMP_LE)
    contours,_=cv2.findContours(dark,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    dy,dx=_cap_bands()
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if not (12<=w<=17 and 12<=h<=17 and abs(w-h)<=2):
            continue
        u,v=x+w//2,y+h//2
        if min(u,v,gray.shape[1]-1-u,gray.shape[0]-1-v)<29:
            continue
        # The key is opaque. Test the surround, not the label's dark centre.
        band=red[v+dy[:,:7],u+dx[:,:7]]
        if np.count_nonzero(band)<84 or np.count_nonzero(band.any(axis=1))<35:
            continue
        ring=white[v+dy[:,5:13],u+dx[:,5:13]]
        arc=np.count_nonzero(ring.any(axis=1))
        if arc<23:
            # A receding countdown leaves only a short white arc. Require
            # red in two separate bands around the same opaque keycap.
            if arc<15 or np.count_nonzero(band.any(axis=1))<41:
                continue
            outer=red[v+dy[:,11:],u+dx[:,11:]]
            if np.count_nonzero(outer.any(axis=1))<38:
                continue
            # Separate the countdown's darker inner ring from a flat red
            # effect behind a key. Compare inner / groove / outer samples.
            profile=img[v+dy[:,(0,3,6)],u+dx[:,(0,3,6)],2].astype(np.int16)
            trough=np.minimum(profile[:,0],profile[:,2])-profile[:,1]
            if np.count_nonzero(trough>=16)<24:
                continue
        patch=gray[v-11:v+12,u-11:u+12]
        for cap in _interaction_caps()[:3]:
            _,score,_,(i,j)=cv2.minMaxLoc(cv2.matchTemplate(patch,cap,cv2.TM_CCOEFF_NORMED))
            if score>=.86:
                yield ExecutionPrompt((u-11+i+len(cap)//2,v-11+j+len(cap)//2),21.)
                break


def detect_execution_prompt(img,*,expected_label=EXPECTED_KEY):
    """Return an ExecutionPrompt or None. Pure image/dtype/shape validation."""
    if expected_label!=EXPECTED_KEY:
        return None
    if (not isinstance(img,np.ndarray) or img.dtype!=np.uint8 or img.ndim!=3
            or img.shape[2]!=3 or img.shape[:2]!=(720,1280)):
        return None
    # Exclude the top and bottom HUD strips.
    red=_red_mask(img[48:635])
    if cv2.countNonZero(red)<120:
        return None
    # Narrow the expensive connected-component and glyph checks to
    # patches with enough red pixels for a disk. Classification is always
    # at the original resolution. Keep all candidates for ambiguity checks.
    reduced=cv2.resize(red,(320,147),interpolation=cv2.INTER_AREA)
    hot=cv2.compare(cv2.blur(reduced,(5,5)),24,cv2.CMP_GE)
    zones,_=cv2.findContours(cv2.dilate(hot,np.ones((17,17),np.uint8)),
                             cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    result=None
    for zone in zones:
        x,y,w,h=cv2.boundingRect(zone)
        x,y=x*4,y*4
        mask=red[y:y+4*h,x:x+4*w]
        if cv2.countNonZero(mask)<120:
            continue
        view=img[48+y:48+y+mask.shape[0],x:x+mask.shape[1]]
        white=_white_mask(view)
        if cv2.countNonZero(white)<8:
            continue
        for prompt in _in_region(view,mask,white,x,y+48):
            if result and math.dist(result.center,prompt.center)>5:
                return None
            if result is None:
                result=prompt
    return result


def _in_region(img,red,white,xoff,yoff):
    white_dilated=cv2.dilate(white,np.ones((3,3),np.uint8))
    for prompt in _keycap_prompts(img,red,white_dilated):
        u,v=prompt.center
        yield ExecutionPrompt((u+xoff,v+yoff),prompt.radius)
    _,_,stats,_=cv2.connectedComponentsWithStats(red,8)
    order=np.flatnonzero((stats[:,cv2.CC_STAT_AREA]>=120)&(stats[:,cv2.CC_STAT_WIDTH]<=180)
                         &(stats[:,cv2.CC_STAT_HEIGHT]<=180))
    order=order[order!=0]
    found=None
    for index in order:
        x,y,w,h,area=[int(stats[index,k]) for k in (cv2.CC_STAT_LEFT,cv2.CC_STAT_TOP,
                                                    cv2.CC_STAT_WIDTH,cv2.CC_STAT_HEIGHT,
                                                    cv2.CC_STAT_AREA)]
        if area<120 or w<12 or h<12 or w>180 or h>180:
            continue
        if not .65<=w/max(h,1)<=1.5:
            continue
        if area/(w*h)<.25:
            continue
        radius=max(w,h)/2.
        if not MIN_RADIUS<=radius<=MAX_RADIUS:
            continue
        cx=x+w/2.
        cy=y+h/2.
        center=(cx,cy)
        if not _red_disk_visible(red,center,radius,red.shape):
            continue
        coverage=_ring_coverage(white_dilated,center,radius,white.shape)
        if coverage<.45:continue
        if not ((coverage>=.78 and _glyph_inside(white,center,radius,white.shape))
                or _matches_cap(img,cx,cy,radius)):continue
        point=(round(cx)+xoff,round(cy)+yoff)
        if found is not None:
            # A complete countdown ring cuts the disk into two *concentric*
            # red components. Distinct prompts must never choose an enemy.
            if math.dist(point,found.center)>3:
                yield found
                found=None
            if found and radius<=found.radius:continue
        found=ExecutionPrompt(point,float(radius),EXPECTED_KEY)
    if found:
        yield found


class ExecutionPause:
    """Compare the challenge timer after F without inferring a hit from input.

    The E glyph stays bright during the execution cut. Only a stationary
    clock can extend ordinary recovery. No timer means no extra delay.
    """

    def __init__(self, slot, start, ammo):
        self.slot, self.start, self.ammo = slot, start, ammo
        self.last = self.change = None
        self.still = 0.
        self.frozen = False

    @staticmethod
    def digits(img):
        if not isinstance(img,np.ndarray) or img.shape!=(720,1280,3) or img.dtype!=np.uint8:
            return None
        from hotel import score
        gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
        if score(gray,'clock')<=.68:
            return None
        # Rightmost digits, excluding the clock symbol and static minutes.
        face=gray[111:126,653:677]
        return face.copy() if face.std()>28 else None

    @staticmethod
    def different(a,b):
        return cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]<.90

    def observe(self,img,now,slot):
        elapsed=now-self.start
        if (slot and slot!=self.slot or elapsed<0 or elapsed>=3.80
                or not self.frozen and elapsed>=1.05):
            return ''
        state='paused' if self.frozen else 'checking'
        if self.last and now-self.last[0]<.055:
            return state
        face=self.digits(img)
        if face is None or self.last and now-self.last[0]>.32:
            self.still=0.
            self.last=self.change=None
        if face is None:
            return state
        if self.last:
            stamp,prev=self.last
            if self.different(face,prev):
                # A single late tick or a flash followed by the old value
                # is not a running clock. Require three distinct readings.
                if self.frozen and self.change is not None and self.different(face,self.change):
                    return 'resumed'
                self.change=prev
                self.still=0.
            else:
                self.change=None
                self.still+=now-stamp
                if self.still>=.34:
                    self.frozen=True
        self.last=now,face
        return 'paused' if self.frozen else 'checking'


class ExecutionGate:
    """Require a stable fresh pair, fire once, and rearm only after it vanishes."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.candidate=None
        self.actor=None
        self.streak=0
        self.last_time=None
        self._last_frame_id=None
        self.fired=False
        self.refusals=0
        self.absent=0
        self.fired_at=None
        self.reason=''

    def interrupt(self):
        """Invalidate the current two-frame pair, retaining a fired latch."""
        self.candidate=None
        self.actor=None
        self.streak=0
        self.last_time=None
        self._last_frame_id=None
        self.absent=0
        self.reason=''

    def refused(self):
        """A definitely unsent press may be tried once after a fresh pair."""
        self.interrupt()
        self.refusals+=1

    def consume(self,now=0.):
        """Mark the current prompt handled so it can never be replayed."""
        self.fired=True
        self.refusals=0
        self.fired_at=now
        self.absent=0
        self.candidate=None
        self.actor=None
        self.streak=0
        self.reason='处决提示已发送，等待消失'

    def _signal(self,ready,prompt=None,reason='',label=None):
        self.reason=reason
        return ExecutionSignal(bool(ready),prompt,reason,label if ready else None)

    def observe(self,img,now,*,combat,actor=None,blocked=False,allow=True,
                label=EXPECTED_KEY,frame_id=None):
        if not combat:
            self.interrupt()
            self.reason='未确认战斗'
            return self._signal(False,reason=self.reason)
        if blocked:
            self.interrupt()
            self.reason='防御优先，暂停处决'
            return self._signal(False,reason=self.reason)
        if (not isinstance(now,(int,float)) or isinstance(now,bool) or not math.isfinite(now)
                or (self.last_time is not None and now<=self.last_time)):
            return self._signal(False,reason='非新鲜画面')
        if frame_id is not None and self.last_time is not None and frame_id==self._last_frame_id:
            return self._signal(False,reason='非新鲜画面')
        if not isinstance(img,np.ndarray) or img.shape!=(720,1280,3) or img.dtype!=np.uint8:
            self.interrupt()
            return self._signal(False,reason='非新鲜画面')
        if self.last_time is not None and now-self.last_time>MAX_FRAME_GAP:
            self.absent=0
            self.candidate=None
            self.actor=None
            self.streak=0
        self.last_time=now
        self._last_frame_id=frame_id
        prompt=detect_execution_prompt(img)
        if prompt is None:
            self.candidate=None
            self.actor=None
            self.streak=0
            if self.fired or self.refusals:
                self.absent+=1
                if self.absent<2:
                    return self._signal(False,reason='同一处决提示已发送，等待消失'
                                        if self.fired else '未发现处决提示')
                self.fired=False
                self.refusals=0
                return self._signal(False,reason='处决提示已消失，恢复待命')
            return self._signal(False,reason='未发现处决提示')
        self.absent=0
        if self.refusals>=2:
            return self._signal(False,reason='处决输入未确认')
        tolerance=max(STABLE_TOLERANCE,.20*prompt.radius)
        same=False
        if self.candidate is not None and actor==self.actor:
            tolerance=max(tolerance,.20*self.candidate.radius)
            same=(abs(prompt.center[0]-self.candidate.center[0])<=tolerance
                  and abs(prompt.center[1]-self.candidate.center[1])<=tolerance
                  and abs(prompt.radius-self.candidate.radius)<=max(2.,.20*prompt.radius)
                  and prompt.label==self.candidate.label)
        if same:
            self.streak=min(2,self.streak+1)
        else:
            self.candidate=prompt
            self.actor=actor
            self.streak=1
        if self.fired or (self.fired_at is not None and now-self.fired_at<REARM_SECONDS):
            return self._signal(False,prompt,reason='同一处决提示已发送，等待消失')
        if not allow or label!=EXPECTED_KEY:
            self.streak=0
            return self._signal(False,prompt,reason='交互键位无法确认')
        if self.streak<2:
            return self._signal(False,prompt,reason='处决提示复核中')
        return self._signal(True,prompt,reason='处决提示已确认',label=label)
