"""Read the eight-, ten- and eleven-card hands on a normalized Chinese game table."""
from dataclasses import dataclass
from functools import lru_cache
from project_paths import ASSETS
import cv2
import numpy as np
from vine_rules import Rules,mark_key
from viewport import task_frame

with np.load(ASSETS / 'vine_hud.npz',allow_pickle=False) as data:
    BANK={k:data[k] for k in data}
RANK_TEMPLATES=[(k.split('_')[1],t) for k,t in BANK.items() if k.startswith('rank_')]
RAISED_RANKS=[(name,[cv2.resize(t,None,fx=s,fy=s,interpolation=cv2.INTER_AREA)
                      for s in (1.10,1.15,1.20)]) for name,t in RANK_TEMPLATES]


def corr(a,t):
    return float(cv2.matchTemplate(a,t,cv2.TM_CCOEFF_NORMED).max())


def match(g,key,q=.80,region=None):
    t=BANK[key]
    h,w=t.shape
    x,y=BANK['xy_'+key]
    x1,y1,x2,y2=region or (x-4,y-4,x+w+4,y+h+4)
    area=g[y1:y2,x1:x2]
    _,strength,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(area,t,cv2.TM_CCOEFF_NORMED))
    return strength>q and area[v:v+h,u:u+w].std()>.65*t.std()


def find(g,key,q=.80,region=None):
    """Like match(), but return the matched template's centre for a shifted button."""
    t=BANK[key]
    h,w=t.shape
    x,y=BANK['xy_'+key]
    return _find_template(g,t,q,region or (x-4,y-4,x+w+4,y+h+4))


def _find_template(g,t,q,region):
    h,w=t.shape
    x1,y1,x2,y2=region
    area=g[y1:y2,x1:x2]
    if area.shape[0]<h or area.shape[1]<w:return None
    _,strength,_,(u,v)=cv2.minMaxLoc(cv2.matchTemplate(area,t,cv2.TM_CCOEFF_NORMED))
    if strength<=q:return None
    patch=area[v:v+h,u:u+w]
    if patch.std()<=.65*t.std():return None
    return x1+u+w//2,y1+v+h//2


def blank_prompt(g):
    if find(g,'blanks',.58,(568,623,708,674)) is not None:return True
    # At native 720p the gold table rim can shift under 点击空白处继续.
    # Match the lettering alone, preserving the original centre search range.
    text=BANK['blanks'][8:-8,10:-10]
    return _find_template(g,text,.65,(578,631,698,666)) is not None


_ELEVEN_CENTERS=(379,433,486,539,593,646,700,753,807,860,913)


def positions(n=8):
    if n==11:
        return [x-26 for x in _ELEVEN_CENTERS]
    if n==10:
        return [round(348+58.9*j) for j in range(10)]
    return [round(351+73.5*j) for j in range(8)]


@dataclass(frozen=True)
class HandLayout:
    xs:tuple
    dy:int=0

    @property
    def shifted(self):
        return bool(self.dy or self.xs!=tuple(positions(len(self.xs))))

    def align(self,img):
        return np.roll(img,-self.dy,axis=0) if self.dy else img

    def point(self,j,raised=False):
        offset={8:36,10:29,11:26}.get(len(self.xs),36)
        return self.xs[j]+offset,(557 if raised else 588)+self.dy

    def matches(self,other):
        return (len(self.xs)==len(other.xs) and abs(self.dy-other.dy)<=2
                and all(abs(x-y)<=2 for x,y in zip(self.xs,other.xs)))


# Estimate the geometry from printed ranks only. Use one detector per rank for
# this inexpensive first pass. The full bank and original suit, strength and
# runner-up margin checks still have to succeed for every visible face.
_LOCATORS=tuple(dict(reversed(RANK_TEMPLATES)).values())


def hand_layout(g,n=None):
    n=n or hand_size(g) or 8
    if g.shape!=(720,1280):return HandLayout(tuple(positions(n)))
    return _rank_layout(n,g[529:574,320:952].tobytes()) or HandLayout(tuple(positions(n)))


@lru_cache(maxsize=2)
def _rank_scores(strip):
    """The 10 and 11 layouts share the same normalized rank strip."""
    band=np.frombuffer(strip,np.uint8).reshape(45,632)
    if band.std()<12:return None
    scores=None
    for template in _LOCATORS:
        found=cv2.matchTemplate(band,template,cv2.TM_CCOEFF_NORMED)
        if scores is None:scores=found
        else:np.maximum(scores,found,out=scores)
    return scores


@lru_cache(maxsize=6)
def _rank_layout(n,strip):
    """A fit with zero offset is positive evidence. None means no fit."""
    scores=_rank_scores(strip)
    if scores is None:return None
    xs=tuple(positions(n))
    # At 720p the normal 22 x 21 rank starts near (left+2,541).
    anchors=[]
    for j,x in enumerate(xs):
        cx=x+2-320
        _,q,_,(dx,dy)=cv2.minMaxLoc(scores[:,cx-20:cx+21])
        if q>=.78:anchors.append((j,dx-20,dy-12))
    # Up to five cards may be raised. Never fit an arbitrary row of objects.
    if len(anchors)<max(3,n-5):return None
    js,dx,dy=np.asarray(anchors).T
    y=int(round(np.median(dy)))
    # Drop vertically animating cards passing through the lower rank strip
    # before checking deviation, so one rising card cannot snap the row to base.
    keep=np.abs(dy-y)<=2
    if int(keep.sum())<max(3,n-5):return None
    js,dx,dy=js[keep],dx[keep],dy[keep]
    # Hover tilts one printed corner up and sideways before the card grows.
    # Do not project this motion onto raised cards. Require a full quorum
    # of other corners on the same baseline, within one pixel of a common
    # offset. A real change of pitch or the whole row must remain visible.
    level=dy==y
    if (len(js)>max(3,n-5) and int(level.sum())==len(js)-1
            and dy[~level][0]<y and np.ptp(dx[level])<=1
            and 2<abs(dx[~level][0]-np.median(dx[level]))<=4):
        js,dx,dy=js[level],dx[level],dy[level]
    # Snap only an exact zero offset. A +/-2 px snap disagrees with
    # HandLayout.matches (2 px tolerance): a 1 px move from 2 to 3 px would
    # otherwise change the reported layout by 3 px and look like a new hand.
    if max(abs(dx))==0 and max(abs(dy))==0:return HandLayout(xs)
    if np.ptp(dy)>4:return None
    # Four lifted cards can leave all samples on one side. On hover the
    # fifth rank may move by +2 while the last rank rounds to -1. Projecting
    # that slope through the hidden half would invent a 5 px layout shift.
    # Keep the signed median for a uniform real shift. Use the nominal row
    # only if every remaining rank independently agrees with it within 2 px.
    clustered=int(js.max()-js.min())<=n//2
    if clustered and (np.ptp(dx)<=2 or max(abs(dx))<=2):
        slope=0.
        offsets=np.full(n,float(np.median(dx)) if np.ptp(dx)<=2 else 0.)
    else:
        centered=js-js.mean()
        slope=float(centered@dx/(centered@centered))
        offsets=dx.mean()+(np.arange(n)-js.mean())*slope
    if (abs(slope)>3 or max(abs(offsets))>21 or max(abs(offsets[js]-dx))>2.5):
        return None
    return HandLayout(tuple(int(round(x+d)) for x,d in zip(xs,offsets)),y)


def lifted(g,n=None,verify=None,*,layout=None):
    # Bright scenery behind the hand can look like a raised card. Require the
    # pale strip immediately to the right of its printed rank as well.
    def raised(x):
        if np.mean(g[496:521,x+1:x+49]>174)<=.62:return False
        if np.mean(g[496:516,x+24:x+50]>211)>.78:return True
        # While pressed a moving card is darker, but the printed rank
        # is still adjacent to a uniform, light patch of the face.
        face=g[504:520,x+26:x+50]
        rank=g[506:520,x+1:x+17]
        return face.mean()>185 and face.std()<8 and np.mean(rank<100)>.035
    layout=layout or hand_layout(g,n)
    g=layout.align(g)
    eleven=len(layout.xs)==11
    # A raised card also exposes a dark gap at its old lower edge. Use it as
    # an independent candidate probe for eleven-card slots; the raised rank
    # or enlarged face proof below is still required, so brightness or a dark
    # patch alone can never select a card.
    def foot_gap(x):
        return float(np.median(g[636:642,x+21:x+37]))<140
    # Bright scenery and a bright card face can both fool the probe in the
    # eight-card layout too (the reported failure was slot 4, a moon card).
    # Require the raised rank (or its enlarged face) for every table hand.
    # The stamp tray still passes verify=False; its raised layout differs.
    if verify is None:verify=True
    found=[i for i,x in enumerate(layout.xs)
           if raised(x) or (eleven and foot_gap(x))]
    if verify and found:
        # In the tighter 10-card layout the plain brightness probe at slot 8
        # can overlap bright scenery/selection UI. Eight-card hands have the
        # same risk when a bright card face or scenery fills the top strip.
        def confirmed(x):
            if not _raised_face_ok(g,x):return False
            if len(layout.xs)!=8 or not _rank_still_down(g,x):return True
            # A fragment of a neighbour can resemble a down J. Require the
            # gap under this card *and* both enlarged rank corners to agree.
            if not foot_gap(x):return False
            face=enlarged_face(g,x,True)
            top=read_rank(face[:30,:29])
            bottom=read_rank(face[-30:,-29:][::-1,::-1])
            return (top[0]==bottom[0] and top[1]>=.82 and top[2]>=.025
                    and bottom[1]>=.90 and bottom[2]>=.08)
        found=[i for i in found if confirmed(layout.xs[i])]
    return tuple(found)


def _rank_still_down(g,x):
    # A bright opponent behind a hand can resemble a raised J. A real lift
    # moves the printed corner out of its normal band, even on adjacent pairs.
    _,strength,margin=rank_at(g,x)
    return (strength>=.76 and margin>=.05) or (strength>=.72 and margin>=.18)


def rank_at(g,x):
    return read_rank(g[536:567,x-4:x+29])


def read_rank(patch):
    return _rank_pixels(patch.shape,patch.tobytes())


@lru_cache(maxsize=48)
def _rank_pixels(shape,pixels,offset=0):
    # The entry and post-hover checks often see identical printed digits.
    # Match exact grayscale pixels only. Suits and lifts are always read anew.
    patch=np.frombuffer(pixels,np.uint8).reshape(shape)
    scores={}
    for name,t in RANK_TEMPLATES:
        scores[name]=max(scores.get(name,0.),corr(patch[:,offset:],t[:,offset:]))
    (k,p),(_,q)=sorted(scores.items(),key=lambda kv:-kv[1])[:2]
    return k,p,p-q


def _corner_proof(face,top,*,covered=(False,False)):
    """Check exposed strokes of adjacent lifted cards in the eight-card layout.

    Both printed ranks are upright after rotating the lower corner. On either
    corner the neighbouring card can cover the same (left) half. An unreadable
    half alone provides no evidence. Return False for a contradiction so even
    a cached hand cannot authorise the press.

    Both corners can carry the same left-occlusion lookalike (for example an
    8 whose two lifted neighbours hide both loops, so both corners read 3).
    Never trust equal full reads on covered corners without the exposed halves
    and clean hidden strips. Try both corner orientations instead of assuming
    the lower full-rank score is the obscured one.
    """
    g=cv2.cvtColor(face,cv2.COLOR_BGR2GRAY)
    a,b=g[:30,:29],g[-30:,-29:][::-1,::-1]
    bottom=read_rank(b)
    # (cut, exposed-half score, exposed-half margin,
    #  clear full score, clear full margin,
    #  lookalike full score limit, lookalike full margin limit)
    occluded_pairs={
        ('T','9'):(8,.90,.05,.90,.15,.80,.08),
        ('9','J'):(12,.95,.08,.94,.16,.87,.09),
        ('8','3'):(11,.90,.06,.92,.15,.85,.09),
        ('Q','3'):(8,.90,.10,.92,.15,.82,.09),
        ('3','J'):(13,.95,.08,.94,.16,.90,.09),
        ('4','J'):(13,.95,.08,.94,.16,.90,.09),
        ('5','J'):(12,.91,.08,.94,.16,.85,.09),
    }
    def _strip_clean(part,rank_name,cut):
        _,(x,y)=max(cv2.minMaxLoc(cv2.matchTemplate(
            part[:,cut:],t[:,cut:],cv2.TM_CCOEFF_NORMED))[1::2]
            for name,t in RANK_TEMPLATES if name==rank_name)
        return part[y:y+21,x:x+cut].min()>=165
    def exposed(cut):
        return [_rank_pixels(part.shape,part.tobytes(),cut) for part in (a,b)]

    def confirm(result):
        # An extremely narrow sliver of the printed corner can imitate J, 3
        # or 9 twice. A conflicting fragment can veto, never prove, a card.
        if (all(covered) and result[0] in ('J','3','9')
                and all(part[:,:12].min()>=165 for part in (a,b))):
            for offset in (12,13):
                left,right=exposed(offset)
                if (left[0]==right[0]!=result[0] and min(left[1],right[1])>=.94):
                    return False
        return result

    whole=(top,bottom)
    full=[i for i,v in enumerate(whole) if v[1]>=.76 and v[2]>=.05]
    if len(full)==2 and top[0]!=bottom[0]:
        # The clearer corner can score lower. Identify the covered side
        # geometrically, then require independent evidence at both ends.
        for i in (0,1):
            clear,masked=whole[1-i],whole[i]
            pair=clear[0],masked[0]
            if not covered[i] or pair not in occluded_pairs:continue
            cut,score,lead,cscore,clead,mscore,mlead=occluded_pairs[pair]
            if pair==('8','3') and all(covered):
                cscore,clead,mscore,mlead=.84,.10,.88,.11
            if clear[1]<cscore or clear[2]<clead or masked[1]>mscore or masked[2]>=mlead:
                continue
            pieces=exposed(cut)
            if (all(k==clear[0] and p>=score and m>=lead for k,p,m in pieces)
                    and _strip_clean((a,b)[i],clear[0],cut)):
                return confirm(min(pieces,key=lambda v:v[1]))
        return False

    if full:
        # One or both apparently confident reads may be an occlusion alias.
        # Recover only a unique supported rank, without ink in any strip.
        rank=whole[full[0]][0]
        recovered=[]
        conflict=False
        for (clear,masked),(cut,score,lead,*_) in occluded_pairs.items():
            if masked!=rank:continue
            pieces=exposed(cut)
            if not all(v[0]==clear for v in pieces):continue
            conflict=True
            if (all(p>=score and m>=lead for _,p,m in pieces)
                    and all(covered[i] and _strip_clean((a,b)[i],clear,cut) for i in full)):
                recovered.append(min(pieces,key=lambda v:v[1]))
        if len(recovered)==1:return confirm(recovered[0])
        if conflict:return False
        if len(full)==2:return confirm(top)
    halves=exposed(11)
    reliable=[v for v in halves if v[1]>=.90 and v[2]>=.08]
    if len({whole[i][0] for i in full}|{v[0] for v in reliable})>1:return False
    if len(reliable)==2:return confirm(min(reliable,key=lambda v:v[1]))
    if top[0]==bottom[0] and top[1]>=.76 and bottom[1]>=.90 and bottom[2]>=.08:
        return confirm(bottom)
    return confirm(top)


def has_quill(patch):
    # The suit overlaps the left side of the imprint. The right wing stays
    # visible. Require both matches at the same offset for a partial imprint.
    t=BANK['penmark']
    full=cv2.matchTemplate(patch,t,cv2.TM_CCOEFF_NORMED)
    if full.max()>.84:return True
    if full.max()<=.72:return False
    wing=cv2.matchTemplate(patch[:,17:],t[:,17:],cv2.TM_CCOEFF_NORMED)
    return bool(np.any((full>.72)&(wing>.90)))


def suit_at(img,x):
    return face_suit(img[537:652,x:x+76])


def face_suit(face):
    if face.shape[0]<80 or face.shape[1]<75:return ''
    return read_suit(face[35:80,19:56],face[12:47,29:75])


def read_suit(patch,mark=None):
    h,s,v=cv2.split(cv2.cvtColor(patch,cv2.COLOR_BGR2HSV))
    def dominant(saturation):
        hist=np.histogram(h[(s>saturation)&(v<240)],bins=[0,10,34,64,100,149,169,181])[0]
        counts=[hist[0]+hist[6],hist[1],hist[3],hist[4]]
        m=max(counts)
        return ('RYGB'[counts.index(m)] if m>.82*sum(counts) else ''),m
    suit,n=dominant(48)
    if n>=105:return suit
    # Quill wings desaturate the symbol. Require a clear core and a larger
    # region of the same hue before accepting the muted part of the suit.
    if suit and n>=60 and mark is not None and has_quill(cv2.cvtColor(mark,cv2.COLOR_BGR2GRAY)):
        muted,area=dominant(34)
        if muted==suit and area>=210:return suit
    return ''


def hand_size(g):
    if match(g,'hand8',.74):return 8
    if match(g,'table',.80) or match(g,'table_suit',.90):
        if (g.shape==(720,1280)
                and _rank_layout(11,g[529:574,320:952].tobytes()) is not None
                and _eleven_edges_ok(g)):
            return 11
        return 10
    return 0


def table(g):
    # The sort control reads 点数 (rank order) or 花色 (suit order). The old
    # 火漆印章 template is translucent over the scene and misses at some
    # quality/background combinations, so it must not veto an otherwise
    # confirmed table with the 8/8 hand counter and a sort label present.
    # During the rules sheet fade the underlying ranks can still be legible.
    # Either anchor blocks cards. Both are required before dismissal in stage().
    return (hand_size(g)>0 and (match(g,'table') or match(g,'table_suit'))
            and not match(g,'board') and not match(g,'rules'))


@dataclass(frozen=True)
class HandSpacing:
    """Negative evidence only. No face values or input targets come from gaps."""
    state:str
    count:int=0  # Complete rows only. Zero for partial or ambiguous evidence.

    @property
    def conflict(self):
        return self.state in ('count_conflict','offset_conflict')


def _face_edges(g,*,overlap=False):
    """Measure paired edges of upright faces independently of the rank detector."""
    # Two disjoint bands through each side of a card. A suit, a rank, or an
    # isolated line in the background must not count as a complete card edge.
    def sides(top,bottom):
        strip=g[top:bottom,300:995].astype(np.int16)
        # A seam between overlapping cards is a shallow, two-pixel
        # depression in white stock. Compare both flanks in both bands.
        span,cut,ratio=(3,18,.56) if overlap else (1,28,.70)
        delta=strip[:,span:]-strip[:,:-span]
        return (((delta>cut)&(strip[:,span:]>145)).mean(axis=0)>ratio,
                ((delta< -cut)&(strip[:,:-span]>145)).mean(axis=0)>ratio)
    # Both strips stay outside the central suit even at +/-12 px vertical drift.
    upper,lower=sides(549,560),sides(629,638)
    def columns(mask):
        xs=np.flatnonzero(mask)+(302 if overlap else 301)
        return xs[np.diff(xs,prepend=0)>3]
    left,right=(columns(a&b) for a,b in zip(upper,lower))
    if not (5<=len(left)<=14 and 5<=len(right)<=14):return ()
    faces=[]
    for x in left:
        j=right.searchsorted(x)
        if j==len(right):continue
        end=right[j]
        if not (48 if overlap else 50)<=end-x<=82:continue
        # A bright fence or wallpaper has vertical lines but no pair of card
        # shoulders and bases. Allow the row to move vertically with HUD scale.
        profile=g[517:670,x+4:end-4].mean(axis=1)
        slopes=profile[4:]-profile[:-4]
        a=int(slopes[:39].argmax())
        b=int(slopes[112:].argmin())+112
        if slopes[a]<38 or slopes[b]>-38 or not 106<=b-a<=122:continue
        # Require both pale stock and printed detail. A blank rectangle ruled
        # with equally spaced black bars is not a second hand-size estimate.
        top=a+519
        face=g[top+6:top+33,x+3:end-4]
        if face.mean()<145 or face.std()<20:continue
        faces.append((int(x),top,int(end-x)))
    return faces


def _coherent_edges(faces,overlap=False):
    if len(faces)<5:return False
    _,tops,widths=np.asarray(faces).T
    # In a tight hand the outermost card is exposed at full width.
    if overlap and 67<=widths[-1]<=80 and max(widths[:-1])<=57:
        widths=widths[:-1]
    return np.ptp(tops)<=4 and np.ptp(widths)<=7


def _eleven_edges_ok(g):
    """A complete conflicting row vetoes the rank fit. Never guess from gaps."""
    faces=_face_edges(g)
    if not _coherent_edges(faces):return True
    xs=np.asarray(faces)[:,0]
    expected=np.asarray(hand_layout(g,11).xs)
    nearest=np.abs(xs[:,None]-expected[None,:]).argmin(axis=1)
    if len(set(nearest.tolist()))!=len(nearest):return False
    residual=xs-expected[nearest]
    return bool(np.max(abs(residual-np.median(residual)))<=5)


def hand_spacing(g,layout=None,raised=None):
    """Veto only a coherent opposing row. Never infer missing card slots."""
    if g.shape!=(720,1280):return HandSpacing('weak')
    if match(g,'rules') or match(g,'board'):return HandSpacing('overlay')
    if not table(g):return HandSpacing('weak')
    layout=layout or hand_layout(g)
    faces=_face_edges(g)
    if not _coherent_edges(faces):
        if len(layout.xs)!=11:return HandSpacing('weak')
        faces=_face_edges(g,overlap=True)
        if not _coherent_edges(faces,True):return HandSpacing('weak')
    xs=np.asarray(faces)[:,0]
    if raised is None:raised=lifted(g,layout=layout)
    if raised:
        # A lifted card can expose a new seam or obscure both adjacent edges.
        # Compare only when every remaining slot is visible. Never count a
        # partial ten-card row as a complete eight-card hand.
        n=len(layout.xs)
        indices=[j for j in range(n) if j not in raised]
        if len(indices)!=len(xs):return HandSpacing('raised')
    else:
        n=len(xs)
        if n not in (8,10,11):return HandSpacing('weak')
        indices=list(range(n))
    base=np.asarray(positions(n))[indices]
    pitch=np.diff(xs)/np.diff(indices)
    expected_pitch={8:73.5,10:58.9,11:53.4}.get(n,73.5)
    if (np.max(abs(xs-base))>25 or np.ptp(pitch)>4 or
            np.max(abs(pitch-expected_pitch))>4):
        return HandSpacing('weak')
    if len(layout.xs)!=n:return HandSpacing('count_conflict',n)
    offsets=xs-np.asarray(layout.xs)[indices]
    # A single animated or hovered card can grow past its slot boundary.
    # Only a systematic shift across the whole visible row can veto a click.
    if np.all(offsets>=10) or np.all(offsets<=-10):
        return HandSpacing('offset_conflict',0 if raised else n)
    return HandSpacing('raised') if raised else HandSpacing('aligned',n)


def enlarged_face(img,x,raised):
    # Hovering and selecting enlarge the same card at different heights.
    patch=img[492:625,x-6:x+82] if raised else img[526:663,x-7:x+83]
    return cv2.resize(patch,(76,115),interpolation=cv2.INTER_AREA)


def hovered(g,x):
    top=g[528:535,x+8:x+48].mean()
    return top>152 and top-g[518:525,x+8:x+48].mean()>55 and rank_at(g,x)[1]<.76


def read_hand(img,*,allow_selected=False,known=None):
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    if not table(g):return ()
    n=hand_size(g)
    layout=hand_layout(g,n)
    raised=lifted(g,layout=layout)
    if raised:
        if not allow_selected or len(raised)>5:return ()
        # Action buttons can fade during a toggle. Check every visible face
        # even with a known hand so a changed selection cannot pass as stale.
        if known is None and not (match(g,'play',.73) or match(g,'discard',.73)):return ()
    elif not match(g,'empty',.72):return ()
    return _read_faces(img,g,raised,n,known=known,layout=layout)


def unraised_cards(img,raised=None):
    """Read every non-raised slot, leaving selected slots as placeholders.

    Used only to verify the unselected part of a hand is intact before
    clearing a selection whose raised face cannot be read.
    """
    g=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    if not table(g):return ()
    n=hand_size(g)
    if raised is None:raised=lifted(g)
    if not raised or len(raised)>5 or max(raised)>=n:return ()
    return _read_faces(img,g,raised,n,skip_raised=True)


def _raised_rank(g,x):
    area=g[482:536,x-28:x+28]
    return _raised_pixels(area.shape,area.tobytes())


@lru_cache(maxsize=12)
def _raised_pixels(shape,pixels):
    area=np.frombuffer(pixels,np.uint8).reshape(shape)
    scores={}
    for name,templates in RAISED_RANKS:
        best=max(corr(area,t) for t in templates
                 if area.shape[0]>=t.shape[0] and area.shape[1]>=t.shape[1])
        scores[name]=max(scores.get(name,0.),best)
    (k,p),(_,q)=sorted(scores.items(),key=lambda kv:-kv[1])[:2]
    return k,p,p-q


def _raised_face_ok(g,x):
    _,strength,margin=_raised_rank(g,x)
    if strength>=.62 and margin>=.025:return True
    # Hovered/last-clicked cards can be larger than the raised templates.
    # The ordinary enlarged-face reader still rejects flat scenery/buttons.
    face=enlarged_face(g,x,True)
    _,strength,margin=read_rank(face[:30,:29])
    return strength>=.72 and margin>=.04


def _read_faces(img,g,raised,n=None,known=None,*,layout=None,skip_raised=False):
    n=n or hand_size(g) or 8
    if known is not None and len(known)!=n:return ()
    layout=layout or hand_layout(g,n)
    img,g=layout.align(img),layout.align(g)
    xs=layout.xs
    cards=[]
    for j,x in enumerate(xs):
        if skip_raised and j in raised:
            cards.append(f'?{j}')
            continue
        if j in raised and n in (10,11):
            # On a compact 10/11-card hand a lifted card is wider and shifts up/left.
            # Search its rank in a small band; the suit colour is still read
            # from the same left-hand face column.
            rank,strength,margin=_raised_rank(g,x)
            suit=''
            for y1,y2,dx,w in ((484,619,0,76),(537,652,0,76),(480,615,-12,76)):
                suit=face_suit(img[y1:y2,x+dx:x+dx+w])
                if suit:break
        elif j in raised or hovered(g,x):
            face=enlarged_face(img,x,j in raised)
            rank,strength,margin=read_rank(cv2.cvtColor(face[:30,:29],cv2.COLOR_BGR2GRAY))
            suit=face_suit(face)
            covered=(j-1 in raised,j+1 in raised)
            prove=(n==8 and j in raised and any(covered))
            proven=None
            if prove:
                proof=_corner_proof(face,(rank,strength,margin),covered=covered)
                if proof is False:return ()
                rank,strength,margin=proof
                if strength>=.76 and margin>=.05:proven=rank
            # A pressed card can briefly grow past the normal raised size.
            # Check its extended top and left edges before using the larger crop.
            if (j in raised and (strength<.76 or margin<.05 or not suit)
                    and g[490:492,x+24:x+51].mean()>175 and g[495:508,x-12:x-8].mean()>180):
                face=cv2.resize(img[489:652,x-15:x+93],(76,115),interpolation=cv2.INTER_AREA)
                new_rank,new_strength,new_margin=read_rank(
                    cv2.cvtColor(face[:30,:29],cv2.COLOR_BGR2GRAY))
                new_suit=face_suit(face)
                if prove:
                    proof=_corner_proof(face,(new_rank,new_strength,new_margin),
                                        covered=covered)
                    if proof is False:return ()
                    if proven is not None and proof[0]!=proven:return ()
                    new_rank,new_strength,new_margin=proof
                rank,strength,margin,suit=new_rank,new_strength,new_margin,new_suit
        else:
            if g[539:562,x+3:x+25].mean()<155:return ()
            rank,strength,margin=rank_at(g,x)
            suit=suit_at(img,x)
        rank_ok=strength>=.76 and margin>=.05
        if not suit or not rank_ok:
            # Hover can obscure part of a raised face. Only reuse an earlier
            # read if the visible part still agrees with it.
            if known is None or j not in raised:return ()
            old=known[j]
            if (suit and suit!=old[-1]) or (rank_ok and rank!=old[:-1]):return ()
            cards.append(old)
            continue
        cards.append(rank+suit)
    # Colour changes can leave two identical cards in separate slots.
    return tuple(cards)


# The selected seal is displayed at 1.69 times the size of the tray icon.
# The two conversion captions share all but two characters.
STAMP_ICONS={key:cv2.resize(BANK[key],None,fx=1.69,fy=1.69,interpolation=cv2.INTER_CUBIC)
             for key in ('moon','rose','quill')}


def stamp_symbol(g):
    if not match(g,'stamp_back') or not (
            match(g,'hand8',.74) or match(g,'table',.80) or match(g,'table_suit',.90)):
        return None
    roi=g[205:316,1010:1126]
    hits=[name for name,t in STAMP_ICONS.items() if corr(roi,t)>.83]
    return hits[0] if len(hits)==1 else None


def stamp_caption(reader,img,g,name):
    words=reader.words(img,500,390,775,448,.74,3)
    text=''.join(t for t,_,_ in sorted(words,key=lambda row:row[1]))
    # A conflicting name vetoes the template even on a near-identical page.
    if '月牙' in text or '蔷薇' in text:
        suit={'moon':'月牙','rose':'蔷薇'}.get(name)
        return bool(suit and suit+'花色' in text and '转换' in text and
                    not ('月牙' in text and '蔷薇' in text))
    if name=='quill' and '添加' in text and '印记' in text and '+4' in text:return True
    # Used only after an independent match of the enlarged icon.
    return match(g,name+'_text',.87)


def stamp_cards(img,g):
    # The stamp tray shifts all hand slots up 32 px at 720p.
    shifted=np.roll(g,32,axis=0)
    n=hand_size(g)
    # The stamp tray's raised layout differs from the table; keep its original
    # brightness probe rather than applying the table's 10-card rank proof.
    raised=lifted(shifted,n,verify=False)
    return _read_faces(np.roll(img,32,axis=0),shifted,raised,n),raised


def quill_marks(g,cards):
    layout=hand_layout(g,len(cards))
    raised=lifted(g,layout=layout)
    g=layout.align(g)
    marks={}
    for j,x in enumerate(layout.xs):
        if j in raised or hovered(g,x):
            face=enlarged_face(g,x,j in raised)
            patch=face[12:47,29:75]
        else:patch=g[549:584,x+29:x+75]
        if has_quill(patch):marks[mark_key(cards,j)]='quill'
    return marks


SLOT_KEYS=('crown','blood','chain','even','saving','wind','partners','pair_mult','run_mult','heir','two_pair_mult',
           'gold_moon','flush_mult','encore','straight_x3','coronation','elite')


def informants(g):
    order=[]
    for i in range(5):
        y=125+42*i
        patch=g[y-18:y+19,202:251]
        all_scores={key:corr(patch,BANK[key]) for key in SLOT_KEYS}
        all_scores['blood']=max(all_scores['blood'],corr(patch,BANK['blood2']),corr(patch,BANK['blood1']))
        all_scores['wind']=max(all_scores['wind'],corr(patch,BANK['wind4']))
        scores=sorted([(v,k) for k,v in all_scores.items()],reverse=True)
        if scores[0][0]>.82 and scores[0][0]-scores[1][0]>.024:
            order.append(scores[0][1])
        elif np.count_nonzero(g[y-17:y+17,248:264]>152)>65:
            order.append('unknown')
    return tuple(order)


def counters(v,img):
    import re
    trans=str.maketrans('（）：０１２３４５６７８９','():0123456789')
    def normal(rect):
        words=v.words(img,*rect,.78,3) or v.words(img,*rect,.78,4) or v.words(img,*rect,.78,2)
        return ''.join(w[0] for w in sorted(words,key=lambda w:w[1])).replace(' ','').translate(trans)
    def enhanced(rect):
        # Disabled grey buttons lose contrast at 720p. Retry just this ROI with
        # a local contrast stretch before giving up.
        try:
            x1,y1,x2,y2=rect
            patch=img[y1:y2,x1:x2]
            gray=cv2.cvtColor(patch,cv2.COLOR_BGR2GRAY) if patch.ndim==3 else patch
            boost=cv2.createCLAHE(clipLimit=2.0,tileGridSize=(4,4)).apply(gray)
            copy=img.copy(); copy[y1:y2,x1:x2]=cv2.cvtColor(boost,cv2.COLOR_GRAY2BGR)
            words=(v.words(copy,*rect,.68,3) or v.words(copy,*rect,.68,4)
                   or v.words(copy,*rect,.68,2))
            return ''.join(w[0] for w in sorted(words,key=lambda w:w[1])).replace(' ','').translate(trans)
        except Exception:
            return ''
    def read(rect,pattern):
        for candidate in (normal,enhanced):
            match=re.search(pattern,candidate(rect))
            if match:return match
        return None
    score=read((1009,89,1253,124),r'我方[^0-9]*([0-9]{1,8})[^0-9]*对方[^0-9]*([0-9]{1,8})')
    discard=read((410,440,536,482),r'弃牌[^0-9]*([0-9])')
    play=read((755,440,887,482),r'出牌[^0-9]*([0-9])')
    step=read((1075,39,1181,75),r'回合[^0-9]*([1-9][0-9]?)[^0-9]+([1-9][0-9]?)')
    if not score:return None
    ours,target=int(score[1]),int(score[2])
    # A winning play can make ours > target while the table is still visible
    # during its end animation; that is a valid state, not an OCR error.
    if not (discard and play and step and ours>=0 and target>0
            and int(step[1])<=int(step[2])):
        return None
    return (int(step[1]),ours,target,int(discard[1]),int(play[1]),int(step[2]))


def preview(v,img):
    text=''.join(w[0] for w in v.words(img,557,57,724,89,.72,3))
    return text.split(' ')[0].rstrip('级段0123456789 lI|丨.')

def stamps(g):
    found={}
    for x in (1047,1073,1099):
        for key in ('rose','moon','quill'):
            if match(g,key,.86,(x-23,151,x+24,205)):
                found[key]=x
    return found


def store_offers(v,img):
    import re
    tokens=v.words(img,286,180,993,487,.76,2)
    alternate=None
    gray=cv2.cvtColor(img,cv2.COLOR_BGR2GRAY)
    offers=[]
    for x,y in ((400,206),(760,206),(400,354),(760,354)):
        def title(words):
            # Never promote a description or a second title during a fade.
            hits={t.strip() for t,u,w in words if x<u<x+80 and abs(w-y)<11}
            return next(iter(hits)) if len(hits)==1 else ''
        name=title(tokens)
        if not name:continue
        def button(words):
            parts=[t for t,u,w in sorted(words,key=lambda row:row[1])
                   if x+134<u<x+209 and abs(w-y-112)<10]
            if sum(any(c.isdecimal() for c in t) for t in parts)>1:return 'conflict'
            return ''.join(parts).replace(' ','')
        label=button(tokens)
        price=r'值?(1[0-8]|[1-9])[|丨]?购买'
        m=re.fullmatch(price,label)
        # An unread number can be re-read. An explicit invalid amount,
        # conflicting prices or a different action cannot be overruled.
        if not m and label not in ('','购买','值购买'):continue
        if not m and label=='购买':
            cut=gray[y+102:y+122,x+149:x+167]
            prices=[k for k in (2,3,4,5) if corr(cut,BANK['shop_'+str(k)])>.93]
            if len(prices)==1:
                offers.append((name,prices[0],x+185,y+112))
                continue
        if not m:
            if alternate is None:alternate=v.words(img,286,180,993,487,.76,2.6)
            if title(alternate)==name:
                m=re.fullmatch(price,button(alternate))
        if m:offers.append((name,int(m[1]),x+185,y+112))
    return offers


def shop_cunning(img,x,y):
    # Only the full 狡猾 +10 line on this offer. The small hourglass is
    # 宿命 and also appears on otherwise ordinary informants.
    if (x,y) not in ((585,318),(945,318),(585,466),(945,466)):return False
    if not isinstance(img,np.ndarray) or img.shape!=(720,1280,3) or img.dtype!=np.uint8:return False
    region=cv2.cvtColor(img[y-69:y-13,x-189:x-92],cv2.COLOR_BGR2GRAY)
    return corr(region,BANK['shop_cunning'])>.88


def shop_funds(v,img):
    # A missed digit must never be taken as a confirmed zero balance.
    for scale in (4,3):
        t=v.words(img,225,22,288,63,.82,scale)
        if len(t)==1 and t[0][0].isdecimal():return int(t[0][0])
    return None


def shop_slot_empty(v,img,x,y):
    # The slot label sits to the left of the former purchase button. At
    # 720p OCR can confuse the first character of 暂无道具 with 曾.
    if (x,y) not in ((585,318),(945,318),(585,466),(945,466)):return False
    if np.count_nonzero(img[y-10:y+10,x-48:x+32]>140)>=24:return False
    words=v.words(img,x-154,y-39,x-81,y-4,.70,4)
    return len(words)==1 and words[0][0] in ('暂无道具','曾无道具')


def shop_refresh(v,img):
    """Only click the reroll button when its 更换 caption is actually read."""
    for scale in (2,3):
        words=v.words(img,435,620,565,680,.78,scale)
        if any('更换' in t.replace(' ','') for t,_,_ in words):return True
    return False


def refresh_price(v,img):
    """Read the small cost to the left of 更换, never an item price or count."""
    digits=getattr(v,'read_digits',None)
    if not callable(digits) or img is None or img.shape[:2]!=(720,1280):return None
    # Use both the whole counter and a tighter inset. A transient, clipped
    # or two-digit price must not be authorized by a single recognized digit.
    wide=digits(img[630:661,404:432])
    if wide!='4' or digits(img[633:657,408:427])!=wide:return None
    return 4


def align_rules_panel(native,hud):
    """The 牌型 sheet is centred as a unit. Its dismiss prompt stays at the bottom."""
    h=hud.shape[0]
    offset=(native.shape[0]-h)//2
    center=native[offset:offset+h]
    g=cv2.cvtColor(task_frame(center),cv2.COLOR_BGR2GRAY)
    if not (match(g,'rules') and match(g,'board')):return hud
    # The global HUD warp would compress several score rows. Keep the original
    # footer and its input coordinates, including for delayed click checks.
    top,bottom=round(h*144/720),round(h*560/720)
    result=hud.copy()
    result[top:bottom]=center[top:bottom]
    return result


def levels(v,img):
    from vine_rules import BASE
    tokens=v.words(img,520,210,752,552,.72,2.8)
    out={}
    for i,name in enumerate(BASE):
        y=236+36.8*i
        chips=[int(t) for t,x,h in tokens if abs(h-y)<11 and abs(x-581)<31 and t.isdigit()]
        multi=[int(t) for t,x,h in tokens if abs(h-y)<11 and abs(x-698)<31 and t.isdigit()]
        if len(chips)==1 and BASE[name][0]<=chips[0]<1000:
            if len(multi)==1 and BASE[name][1]<=multi[0]<200:out[name]=(chips[0],multi[0])
            elif chips[0]==BASE[name][0]:
                # The detector sometimes skips a single digit. A crop may
                # confirm the base pair only, never infer an upgrade.
                r=round(y)
                if not multi and v.read_digits(img[r-10:r+10,680:718])==str(BASE[name][1]):
                    out[name]=BASE[name]
            else:
                r=round(y)
                # The detector can skip an upgraded single digit as well
                # (e.g. 双发 80 × 6). Require a high-confidence local read.
                if not multi:
                    text=v.read_digits(img[r-10:r+10,680:718])
                    if text and text.isdecimal() and BASE[name][1]<int(text)<200:
                        out[name]=(chips[0],int(text))
                        continue
                for left,right,scale in ((665,733,5),(650,747,2),(650,747,3.5),(650,747,3)):
                    txt=v.words(img,left,r-17,right,r+17,.72,scale)
                    if (len(txt)==1 and txt[0][0].isdigit() and abs(txt[0][1]-699)<15
                            and BASE[name][1]<int(txt[0][0])<200):
                        out[name]=(chips[0],int(txt[0][0]))
                        break
    return out
