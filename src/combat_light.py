"""Strict local fallback reader for lit E/Q skill buttons.

The calibrated silhouette reader in ``rotation_trial.lit_skill`` stays the
primary path.  This module only helps when that path is inconclusive because
a red colour cast, a bright floor or a small glare spot changed the keycap
brightness or shifted the template.  Every decision is anchored to the same
frame: aligned glyph edges, a valid bright contour against the local keycap
background, and glow spread across the glyph's active blocks.  A single band,
an F interaction key, clipped white, a grey cooldown icon and an unknown role
all fail closed.
"""
from functools import lru_cache

import cv2
import numpy as np

SIZE=38
PATCH=44
SCALES=(.94,1.,1.06)
_MIN_EDGE=.48
_MIN_BRIGHT=185.
_MAX_BACKGROUND=220.
_MIN_CONTRAST=45.
_MIN_CORE=175.
_MIN_RECALL=.60
_MIN_PRECISION=.60
_MIN_BLOCK_BRIGHT=155.
_MIN_BLOCK_CONTRAST=28.
_MIN_BLOCK_SHARE=.60
_BOUNDS=(0,13,25,38)


def _edge(image):
    image=np.asarray(image,np.float32)
    smooth=cv2.GaussianBlur(image,(0,0),.8)
    gx=cv2.Sobel(smooth,cv2.CV_32F,1,0,ksize=3)
    gy=cv2.Sobel(smooth,cv2.CV_32F,0,1,ksize=3)
    return cv2.magnitude(gx,gy)


def _block_masks(strokes):
    """Split the template strokes into active 3x3 cells for glow checks."""
    areas=[]
    total=max(1,int(strokes.sum()))
    for r in range(3):
        for c in range(3):
            block=np.zeros_like(strokes,dtype=bool)
            block[_BOUNDS[r]:_BOUNDS[r+1],_BOUNDS[c]:_BOUNDS[c+1]]=True
            if (block & strokes).sum()>=max(2,int(.015*total)):
                areas.append((r,c,block))
    return areas


@lru_cache(maxsize=128)
def _geometry(raw):
    tpl=np.frombuffer(raw,np.uint8).reshape(SIZE,SIZE).astype(np.float32)
    strokes=tpl>180
    core=tpl>225
    back=tpl<55
    contour=tpl>110
    scales=[]
    for scale in SCALES:
        size=int(round(SIZE*scale))
        if size>PATCH:continue
        resized=cv2.resize(tpl,(size,size),interpolation=cv2.INTER_LINEAR)
        scales.append((size,_edge(resized)))
    return dict(strokes=strokes,core=core,back=back,contour=contour,
                scales=tuple(scales),blocks=tuple(_block_masks(strokes)))


def _f_reference():
    image=np.zeros((SIZE,SIZE),np.uint8)
    cv2.putText(image,'F',(10,30),cv2.FONT_HERSHEY_SIMPLEX,1.05,255,3,cv2.LINE_AA)
    return _geometry(image.tobytes())


_F_GEOMETRY=_f_reference()


def _match(patch_edge,geometry):
    best=(-1.,0,0,SIZE)
    for size,tedge in geometry['scales']:
        result=cv2.matchTemplate(patch_edge,tedge,cv2.TM_CCOEFF_NORMED)
        _,value,_,loc=cv2.minMaxLoc(result)
        if value>best[0]:
            best=(float(value),int(loc[0]),int(loc[1]),size)
    return best


def _competing(patch_edge,template,catalogue,score):
    seen={id(template)}
    try:others=catalogue.values()
    except AttributeError:return False
    for other in others:
        if (not isinstance(other,np.ndarray) or other.shape!=(SIZE,SIZE)
                or other.dtype!=np.uint8 or id(other) in seen):
            continue
        seen.add(id(other))
        alt=_match(patch_edge,_geometry(other.tobytes()))[0]
        if alt>=.68 and alt>score+.10:
            return True
    return False


def _valid_contour(lit,contour,strokes):
    stroke_count=int(strokes.sum())
    if not stroke_count:return False
    recall=float((lit & strokes).sum())/stroke_count
    if recall<_MIN_RECALL:return False
    tpl_area=max(1,int(contour.sum()))
    lit_count=int(lit.sum())
    if lit_count<int(.45*tpl_area) or lit_count>int(1.75*tpl_area):
        return False
    allowed=cv2.dilate(contour.astype(np.uint8),
                       np.ones((3,3),np.uint8)).astype(bool)
    extra=int((lit & ~allowed).sum())
    precision=1.-extra/max(lit_count,1)
    if precision<_MIN_PRECISION:return False
    contours,_=cv2.findContours(lit.astype(np.uint8),cv2.RETR_EXTERNAL,
                                cv2.CHAIN_APPROX_SIMPLE)
    if not contours:return False
    largest=max(float(cv2.contourArea(c)) for c in contours)
    return .15*tpl_area<=largest<=.80*SIZE*SIZE


def _segmented_glow(aligned,geometry,background):
    blocks=geometry['blocks']
    if len(blocks)<2:return False
    strokes,back=geometry['strokes'],geometry['back']
    rows,cols=set(),set()
    lit=0
    for r,c,block in blocks:
        s_mask=block & strokes
        if not s_mask.any():continue
        b_mask=block & back
        base=float(np.median(aligned[b_mask])) if b_mask.any() else background
        value=float(np.median(aligned[s_mask]))
        if value>=_MIN_BLOCK_BRIGHT and value-base>=_MIN_BLOCK_CONTRAST:
            lit+=1
            rows.add(r)
            cols.add(c)
    need=max(2,int(np.ceil(_MIN_BLOCK_SHARE*len(blocks))))
    if lit<need:return False
    active_rows={r for r,_,_ in blocks}
    active_cols={c for _,c,_ in blocks}
    if len(active_rows)>1 and len(rows)<2:return False
    if len(active_cols)>1 and len(cols)<2:return False
    return True


def local_lit_skill(frame,rid,key,template,x,y,catalogue):
    """Return True only when strict same-frame evidence confirms the icon."""
    if (key not in ('E','Q') or not isinstance(rid,str)
            or not isinstance(template,np.ndarray) or template.shape!=(SIZE,SIZE)
            or template.dtype!=np.uint8):
        return False
    patch=frame[y-22:y+22,x-22:x+22]
    if patch.shape!=(PATCH,PATCH,3):return False
    gray=cv2.cvtColor(patch,cv2.COLOR_BGR2GRAY).astype(np.float32)
    val=patch.max(axis=2).astype(np.float32)
    # Luma plus the brightest channel keeps red-tinted white glyphs visible
    # without treating a saturated red floor as bright white.
    bright=.5*(gray+val)
    # Clipped white or flat scenery is not a readable glyph.
    if np.mean(patch.min(axis=2)>=245)>=.70:return False
    if np.mean(bright>=250)>=.80:return False
    low,high=np.percentile(bright,(5,95))
    if high<150. or high-low<40.:return False
    edges=_edge(bright)
    geometry=_geometry(template.tobytes())
    score,u,v,size=_match(edges,geometry)
    if score<_MIN_EDGE:return False
    f_score=_match(edges,_F_GEOMETRY)[0]
    if f_score>=.62 and f_score>=score-.02:return False
    if _competing(edges,template,catalogue,score):return False
    aligned=cv2.resize(bright[v:v+size,u:u+size],(SIZE,SIZE),
                       interpolation=cv2.INTER_AREA)
    strokes,core,back,contour=(geometry['strokes'],geometry['core'],
                               geometry['back'],geometry['contour'])
    if int(strokes.sum())<24:return False
    stroke_med=float(np.median(aligned[strokes]))
    background=(float(np.median(aligned[back])) if int(back.sum())>=8
                else float(np.percentile(aligned,10)))
    if stroke_med<_MIN_BRIGHT or background>_MAX_BACKGROUND:return False
    if stroke_med-background<_MIN_CONTRAST:return False
    if int(core.sum())>=8 and float(np.median(aligned[core]))<_MIN_CORE:
        return False
    threshold=background+max(24.,.5*(stroke_med-background))
    lit=aligned>threshold
    if not _valid_contour(lit,contour,strokes):return False
    if not _segmented_glow(aligned,geometry,background):return False
    return True
