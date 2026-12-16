"""Pixel-only Silver Palace tasks. All locations refer to a 2560 x 1440 canvas."""
from dataclasses import dataclass
import re
from pathlib import Path
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
ANCHORS = dict(np.load(ROOT / 'anchors.npz'))
cv2.setNumThreads(2)

@dataclass(frozen=True)
class Seen:
    label: str
    action: str = ""
    point: tuple = ()
    can_grab: bool = False

def match(g, k):
    _, score, _, pos = cv2.minMaxLoc(cv2.matchTemplate(g, ANCHORS[k], cv2.TM_CCOEFF_NORMED))
    return score, pos

def normalized(frame):
    h, w = frame.shape[:2]
    if w < 1280 or abs(w/h-16/9) > .016:
        raise ValueError("请选 16:9 分辨率，最低 1280 × 720")
    return frame if (w,h)==(2560,1440) else cv2.resize(frame, (2560,1440))

def story(top, bottom, mid, cfg, pending):
    # A confirmation is valid only after our own skip operation.
    if pending:
        msg = "".join(t for t,_,_ in mid)
        yes = [(x,y) for t,x,y in mid if t in ("确定","确认","确认跳过") and y>710]
        if ("跳过" in msg and ("剧情" in msg or "对话" in msg or "动画" in msg)
                and len(yes)==1 and not re.search("支付|购买|消耗|解锁|充值|兑换",msg)):
            return Seen("确认跳过剧情","confirm",yes[0])
        return Seen("等待跳过提示")
    skip = [(x,y) for t,x,y in top if t in ("跳过","跳过剧情","跳过动画","跳过对话","跳过Esc","Esc跳过")]
    if cfg['skip'] and len(skip)==1:
        return Seen("跳过剧情","skip",skip[0])
    dialogue = any(t in ("自动","自动播放","对话记录","历史对话","回顾","对话回顾","对话历史","自动对话") for t,_,_ in top)
    cont = [(x,y) for t,x,y in bottom if t in ("继续对话","点击继续","点击屏幕继续","点击空白处继续","下一句","点击推进")]
    if cfg['talk'] and (dialogue or skip) and cont:
        return Seen("推进对话","next",cont[0])
    if cfg['talk'] and dialogue and any(len(t)>=4 and y>1050 for t,x,y in bottom):
        if any(len(t)>=2 and x>1440 for t,x,y in mid):
            return Seen("可能有选项，等待手动选择")
        return Seen("对话字幕","space")
    return Seen("等待剧情控件" if not dialogue else "对话中，等待提示")

class Vision:
    def __init__(self):
        from onnxocr.onnx_paddleocr import ONNXPaddleOcr
        self.ocr = ONNXPaddleOcr(use_openvino=True, use_angle_cls=False, det_limit_side_len=960)

    def words(self, img, x, y, r, b, threshold=.83, scale=1.):
        roi = img[y:b,x:r]
        if scale != 1:
            roi = cv2.resize(roi,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        rows = self.ocr.ocr(np.ascontiguousarray(roi),cls=False)[0] or []
        out=[]
        for box,(t,p) in rows:
            if p>=threshold:
                dx,dy=np.mean(box,axis=0)/scale
                out.append((re.sub(r"\s+","",t),x+round(dx),y+round(dy)))
        return out

    def scan(self, frame, cfg, pending=False):
        a = normalized(frame)
        g = cv2.cvtColor(a,cv2.COLOR_BGR2GRAY)
        world = match(g[90:190,1710:1850],"hud")[0]>.77 and match(g[90:190,2340:2540],"esc")[0]>.77
        if world:return Seen("探索中")
        if not (cfg['skip'] or cfg['talk']):return Seen("等待探索界面")
        if pending and cfg['skip']:
            return story([],[],self.words(a,500,390,2060,1110,scale=.75),cfg,True)
        arrows,(sx,sy)=match(g[30:180,2360:2540],"arrows")
        pause,_=match(g[30:180,2230:2370],"pause")
        tip,(tx,ty)=match(g[1250:1400,1210:1350],"tip")
        if arrows>.81 and (pause>.78 or tip>.79):
            if cfg["skip"]:
                return Seen("跳过剧情","skip",(2390+sx,54+sy))
            if cfg["talk"] and tip>.79:
                return Seen("推进对话","next",(1228+tx,1270+ty))
            return Seen("剧情播放中")
        if pause>.78 and tip>.79 and cfg['talk']:
            return Seen("推进对话","next",(1228+tx,1270+ty))
        top=self.words(a,0,0,860,235,scale=.8)+self.words(a,1630,0,2560,235,scale=.8)
        first=story(top,[],[],cfg,False)
        if first.action or not cfg['talk'] or first.label=="等待剧情控件" and not any('跳过' in t for t,_,_ in top):
            return first
        bottom=self.words(a,340,1020,2540,1440,scale=.69)
        mid=self.words(a,1340,490,2480,1030,scale=.65)
        return story(top,bottom,mid,cfg,False)
