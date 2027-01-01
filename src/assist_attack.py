"""Ready-ring detection for the #2 off-field portrait (1280x720 task frame).

The game draws a saturated gold circle around an off-field teammate's
portrait in the bottom-left cluster while their assist entry is charged.
The HUD cluster is fixed, so the check counts saturated gold pixels inside
the thin annulus around the known slot-2 centre. Flame effects light the
same colours; a second, wider control annulus outside the ring radius
measures that background so only a ring-shaped surplus fires.
"""
import cv2
import numpy as np

CENTRE=(74,609)
RING_ROI=(0,545,200,690)
RING=(23,32)
CONTROL=(37,48)
THRESHOLD=120
EDGE=20
# One press per readiness. After firing the ring hides behind the switched-in
# character, so the detector re-arms only after the annulus goes quiet again.
COOLDOWN=10.

class AssistRing:
    def __init__(self):
        self.hot_since=None
        self.fired_at=-100.
        self.quiet=True
        self._yy,self._xx=np.mgrid[RING_ROI[1]:RING_ROI[3],RING_ROI[0]:RING_ROI[2]]
        self._rr=np.sqrt((self._xx-CENTRE[0])**2+(self._yy-CENTRE[1])**2)
        self._bands=[(self._rr>=lo)&(self._rr<=hi) for lo,hi in (RING,CONTROL)]

    def _metrics(self,img):
        roi=img[RING_ROI[1]:RING_ROI[3],RING_ROI[0]:RING_ROI[2]]
        q=cv2.cvtColor(roi,cv2.COLOR_BGR2HSV)
        out=[]
        for band in self._bands:
            px=q[band]
            out.append(int(((px[:,0]>=8)&(px[:,0]<=38)&(px[:,1]>=95)&(px[:,2]>=150)).sum()))
        return out

    def observe(self,img,now):
        """Return True once per confirmed readiness on a fresh 720p frame."""
        if img is None or img.shape[:2]!=(720,1280):return False
        ring,control=self._metrics(img)
        hot=ring>=THRESHOLD and ring>control+EDGE
        if not hot:
            self.hot_since=None
            self.quiet=True
            return False
        if self.hot_since is None:
            self.hot_since=now
            return False
        if now-self.hot_since<.12 or now-self.fired_at<COOLDOWN or not self.quiet:
            return False
        self.fired_at=now
        self.hot_since=None
        self.quiet=False
        return True
