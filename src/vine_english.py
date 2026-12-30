"""OCR recognition for the English Red Vine pages.

Only a fully corroborated page can authorize an action.  The caller still owns
the Chinese pixel checks (selected difficulty edge, clear marks, lock icon),
the input guards and the payment/ledger checks.  Unknown or conflicting OCR
fails closed by returning ``None``.
"""
from dataclasses import dataclass
import re
import unicodedata

import numpy as np

import game_text


ROMAN={name:i for i,name in enumerate(('I','II','III','IV','V','VI','VII','VIII'),1)}


START_TITLE_BOX=(16,20,640,165)
START_META_BOX=(720,45,1245,150)
START_BEGIN_BOX=(840,600,1270,715)
CHARACTER_BOX=(880,575,1270,715)
RESULT_HEADER_BOX=(120,50,1160,370)
RESULT_BUTTON_BOX=(160,570,1120,715)
RESULT_PROMPT_BOX=(220,575,1060,715)


def compact(text):
    value=unicodedata.normalize('NFKC',str(text)).casefold()
    return re.sub(r'[^a-z0-9]','',value)


def exact_point(reader,img,box,labels,center,*,scales=(2,2.5),tol=(20,10),min_luma=189):
    """One exact English caption in a named HUD region. Reject dim transitions."""
    if reader is None or not isinstance(img,np.ndarray):return None
    for scale in scales:
        rows=reader.words(img,*box,.80,scale)
        if not isinstance(rows,(list,tuple)) or len(rows)>1:return None
        if not rows:continue
        row=rows[0]
        if not isinstance(row,(list,tuple)) or len(row)!=3:return None
        text,x,y=row
        if (not isinstance(text,str) or type(x) is not int or type(y) is not int
                or game_text.risk(rows)):return None
        if game_text.token(text) not in labels:continue
        if abs(x-center[0])>tol[0] or abs(y-center[1])>tol[1]:return None
        patch=img[y-8:y+9,x-22:x+23]
        if patch.size and patch.max()>=min_luma and patch.std()>28:return x,y
        return None


def city_affairs_point(reader,img):
    if exact_point(reader,img,(41,20,184,67),{'cityaffairs'},(110,45)):
        return exact_point(reader,img,(554,242,728,282),
                           {'recreationalpursuits','r.ecreationalpursuits'},(641,267))


def recreation_card(reader,img,activity):
    """Require both titles above the four illustrated Recreational Pursuits cards."""
    if reader is None or not isinstance(img,np.ndarray) or img.shape!=(720,1280):return None
    # Each caption sits on black above an ivory strip. Other Home pages
    # lack this strip and must not incur a directory OCR pass on every poll.
    if (img[609:646,70:580].mean()<150
            or any(img[509:539,x-57:x+57].mean()>80 for x in (122,527))):return None
    from daily_vision import has
    if not has(img,'home'):return None
    rows=_read(reader,img,(43,14,241,77),.80,scales=(2,))
    if len(rows)!=2 or game_text.risk(rows):return None
    upper,lower=sorted(rows,key=lambda row:row[2])
    if (game_text.token(upper[0])!='cityaffairs' or abs(upper[1]-101)>14 or abs(upper[2]-34)>6
            or game_text.token(lower[0])!='recreationalpursuits'
            or abs(lower[1]-139)>18 or abs(lower[2]-52)>7):return None
    if activity=='coffee':
        return exact_point(reader,img,(46,490,195,548),{'coffeehouse'},(122,522))
    if activity=='vine':
        return exact_point(reader,img,(449,491,595,548),{'scarletgambit'},(526,522))


def recreation_travel(reader,img,activity):
    """Verify both sides of the English activity map and its dark travel button."""
    if reader is None or not isinstance(img,np.ndarray) or img.shape!=(720,1280):return None
    if activity not in ('vine','coffee'):return None
    # Both maps share a narrow gold frame. Avoid four OCR passes on the world HUD.
    center=img[645:674,975:1184].mean()
    if center>65 or any(img[y-2:y+3,975:1184].mean(axis=1).max()<max(82,center+60)
                        for y in (640,677)):return None
    labels={'scarletgambit'} if activity=='vine' else {'coffeehouse'}
    if not exact_point(reader,img,(938,16,1137,69),labels,(1002,42)):return None
    if not exact_point(reader,img,(42,83,220,129),{'activitylocation'},(105,105)):return None
    # This passive caption is gray even when travel is enabled. Keep the
    # brighter threshold on the actionable button and the two white titles.
    if not exact_point(reader,img,(74,158,229,201),labels,(124,181),
                       scales=(1.5,3),min_luma=168):return None
    return exact_point(reader,img,(977,636,1186,685),{'fasttravel'},(1078,660))


def _read(reader,img,box,threshold,scales=(2.5,2.0)):
    if reader is None or not isinstance(img,np.ndarray):
        return []
    x,y,r,b=box
    out=[]
    for scale in scales:
        rows=reader.words(img,x,y,r,b,threshold,scale)
        if not isinstance(rows,(tuple,list)):continue
        for row in rows:
            if not isinstance(row,(tuple,list)) or len(row)<3:
                continue
            text,u,v=row[0],row[1],row[2]
            if (not isinstance(text,str) or any(type(pos) not in (int,float) or not np.isfinite(pos)
                                                  for pos in (u,v))):continue
            key=compact(text)
            if not key:
                continue
            if any(compact(old)==key and abs(px-u)<=14 and abs(py-v)<=10
                   for old,px,py in out):
                continue
            out.append((text,u,v))
    return out


def _groups(rows,ytol=12):
    ordered=sorted(rows,key=lambda row:(row[2],row[1]))
    groups=[]
    for text,x,y in ordered:
        if groups and abs(y-groups[-1][0])<=ytol:
            groups[-1][1].append((text,x,y))
        else:
            groups.append([y,[(text,x,y)]])
    return [sorted(items,key=lambda item:item[1]) for _,items in groups]


def _label_hits(rows,vocabulary,max_gap=190,max_parts=4):
    """Find exact labels, joining only nearby fragments on the same row."""
    if not rows:
        return []
    known=set(vocabulary)
    hits=[]
    accepted=[]
    for gi,group in enumerate(_groups(rows)):
        candidates=[]
        for i in range(len(group)):
            pieces=[]
            for j in range(i,min(len(group),i+max_parts)):
                if j>i and group[j][1]-group[j-1][1]>max_gap:
                    break
                pieces.append(compact(group[j][0]))
                joined=''.join(pieces)
                if joined in known:
                    candidates.append((j-i+1,i,j,joined))
        for length,i,j,joined in sorted(candidates,key=lambda c:(-c[0],c[1])):
            if any(gi==ag and not (j<ai or i>aj) for ag,ai,aj in accepted):
                continue
            accepted.append((gi,i,j))
            x=sum(group[k][1] for k in range(i,j+1))/(j-i+1)
            y=sum(group[k][2] for k in range(i,j+1))/(j-i+1)
            hits.append((joined,int(round(x)),int(round(y))))
    return hits


def _unique_points(hits,tol=14):
    points=[]
    for _,x,y in hits:
        if not any(abs(x-a)<=tol and abs(y-b)<=tol for a,b in points):
            points.append((x,y))
    return points


def _matches_clipped(text,phrase):
    if not text:
        return False
    return any(variant and variant in text for variant in (phrase,phrase[1:],phrase[2:]))


_SELECTION_CONFLICT=re.compile(
    r'purchase|buy|checkout|topup|subscribe|'
    r'deleteaccount|exitgame|quitgame|confirmorder|placeorder')
_RESULT_CONFLICT=re.compile(
    r'purchase|buy|topup|subscribe|checkout|delete|resetaccount|'
    r'exitgame|quitgame|placeorder|'
    r'use(?:an?|the|your)?(?:item|stamina|energy|ticket|currency|crystal|coin|gem)')


@dataclass(frozen=True)
class StartState:
    difficulty:int
    stage_title:str
    begin:tuple


def start_state(reader,img):
    """Require title, page name, difficulty, stage name and Begin together."""
    if reader is None or not isinstance(img,np.ndarray):
        return None
    title_rows=_read(reader,img,START_TITLE_BOX,.74)
    if not title_rows:
        return None
    title_text=''.join(compact(t) for t,x,y in sorted(title_rows,key=lambda row:(row[2],row[1])))
    if not _matches_clipped(title_text,'scarletgambit'):
        return None
    if not _matches_clipped(title_text,'levelselection'):
        return None
    meta_rows=_read(reader,img,START_META_BOX,.74)
    begin_rows=_read(reader,img,START_BEGIN_BOX,.74)
    if not meta_rows or not begin_rows:
        return None
    all_text=''.join(compact(t) for rows in (title_rows,meta_rows,begin_rows) for t,x,y in rows)
    if _SELECTION_CONFLICT.search(all_text):
        return None
    difficulties=[]
    difficulty_y=None
    for group in _groups(meta_rows):
        text=''.join(compact(p[0]) for p in group)
        found=list(re.finditer(r'difficulty([ivx]+)',text))
        if not found:
            if 'difficulty' in text:
                return None
            continue
        for item in found:
            numeral=item.group(1).upper()
            if numeral not in ROMAN:
                return None
            difficulties.append(ROMAN[numeral])
            if difficulty_y is None:
                difficulty_y=sum(p[2] for p in group)/len(group)
    if len(difficulties)!=1 or difficulty_y is None:
        return None
    titles=[]
    for group in _groups(meta_rows):
        text=''.join(compact(p[0]) for p in group)
        if 'difficulty' in text:
            continue
        y=sum(p[2] for p in group)/len(group)
        if y>=difficulty_y:
            continue
        phrase=' '.join(p[0] for p in sorted(group,key=lambda row:row[1])).strip()
        value=compact(phrase)
        if len(value)<4 or not re.fullmatch(r'[a-z]{4,}',value):
            continue
        if any(name in value for name in ('scarletgambit','levelselection')):
            continue
        if _SELECTION_CONFLICT.search(value):
            continue
        titles.append(value)
    if len(set(titles))!=1:
        return None
    hits=_label_hits(begin_rows,{'begin':'begin'})
    points=_unique_points(hits)
    if len(points)!=1:
        return None
    x,y=points[0]
    x1,y1,x2,y2=START_BEGIN_BOX
    if not (x1-20<=x<=x2+20 and y1-20<=y<=y2+20):
        return None
    return StartState(difficulty=difficulties[0],stage_title=titles[0],begin=(x,y))


@dataclass(frozen=True)
class CharacterState:
    challenge:tuple


def character_state(reader,img):
    """English character/role page: Challenge button and cleared progress."""
    if reader is None or not isinstance(img,np.ndarray):
        return None
    rows=_read(reader,img,CHARACTER_BOX,.74)
    if not rows:
        return None
    text=''.join(compact(t) for t,x,y in sorted(rows,key=lambda row:(row[2],row[1])))
    if any(token in text for token in ('levelselection','scarletgambit','begin')):
        return None
    raw=''.join(str(t) for t,x,y in sorted(rows,key=lambda row:(row[2],row[1])))
    raw=re.sub(r'\s+','',raw).casefold()
    progress=re.search(
        r'(?:cleared|completed|finished|progress)[^0-9]{0,6}(\d{1,2})/(\d{1,2})',raw)
    if not progress:
        return None
    done,total=int(progress.group(1)),int(progress.group(2))
    if not (0<=done<=total<=12):
        return None
    hits=_label_hits(rows,{'challenge':'challenge','challengemode':'challenge'})
    points=_unique_points(hits)
    if len(points)!=1:
        return None
    return CharacterState(challenge=points[0])


_SUCCESS_VOCAB={name:'success' for name in (
    'victory','success','successful','challengesuccessful','challengesuccess',
    'challengecomplete','challengecompleted','challengecleared',
    'triumph')}
_FAILURE_VOCAB={name:'failure' for name in (
    'defeat','defeated','failed','failure','loss','challengefailed',
    'challengefailure','challengefail')}
_ACTION_VOCAB={
    'retry':'retry','retryagain':'retry','tryagain':'retry','playagain':'retry',
    'challengeagain':'retry','retrychallenge':'retry','rematch':'retry','restart':'retry',
    'again':'retry',
    'leave':'leave','exit':'leave','return':'leave','quit':'leave','back':'leave',
    'returntoselection':'leave',
    'skip':'skip','skipexit':'skip','skipandexit':'skip','skipreward':'skip',
    'skiprewards':'skip','skiptherewards':'skip','giveup':'skip',
    'abandon':'skip','abandonrewards':'skip',
    'claim':'claim','claimrewards':'claim','claimreward':'claim','claimall':'claim',
    'collect':'claim','collectrewards':'claim','receive':'claim','obtain':'claim',
    'receiverewards':'claim',
}
_RECEIVED_VOCAB={name:'received' for name in (
    'received','obtained','claimed','collected','itemsreceived','itemsobtained',
    'rewardsreceived','rewardsobtained','receivedrewards','obtainedrewards',
    'claimedrewards','rewardsclaimed')}
_PROMPT_VOCAB={name:'prompt' for name in (
    'clickanywheretocontinue','clicktocontinue','tapanywheretocontinue',
    'taptocontinue','pressanywheretocontinue','pressanykeytocontinue',
    'clickanywhere','tapanywhere','clickblankspacetocontinue',
    'tapblankspacetocontinue')}


@dataclass(frozen=True)
class ResultState:
    stage:str
    buttons:tuple=()
    prompt:tuple=()
    success:bool=False
    failure:bool=False
    received:bool=False

    def same_controls(self,other):
        if other is None or (other.stage,other.received)!=(self.stage,self.received):
            return False
        if len(self.buttons)!=len(other.buttons) or not self.buttons:return False
        return all(a==b and abs(x-u)<=12 and abs(y-v)<=10
                   for (a,x,y),(b,u,v) in zip(self.buttons,other.buttons))

    def point(self,role):
        points=[(x,y) for name,x,y in self.buttons if name==role]
        return points[0] if len(points)==1 else None

    def point_any(self,*roles):
        points=[]
        for name,x,y in self.buttons:
            if name not in roles:
                continue
            if not any(abs(x-a)<=14 and abs(y-b)<=14 for a,b in points):
                points.append((x,y))
        return points[0] if len(points)==1 else None


def result_state(reader,img):
    """Recognize only result pages with a unique outcome and exact controls."""
    if reader is None or not isinstance(img,np.ndarray):
        return None
    header=_read(reader,img,RESULT_HEADER_BOX,.76)
    success=bool(_label_hits(header,_SUCCESS_VOCAB))
    failure=bool(_label_hits(header,_FAILURE_VOCAB))
    if success==failure:return None
    button_rows=_read(reader,img,RESULT_BUTTON_BOX,.76)
    prompt_rows=_read(reader,img,RESULT_PROMPT_BOX,.76)
    all_rows=header+button_rows+prompt_rows
    if not all_rows:
        return None
    joined=''.join(compact(t) for t,x,y in all_rows)
    if (_RESULT_CONFLICT.search(joined) or game_text.SPENDING.search(game_text.warning_text(all_rows))
            or any(unicodedata.category(ch)=='Sc' for text,_,_ in all_rows for ch in text)):
        return None
    roles={}
    for key,x,y in _label_hits(button_rows,_ACTION_VOCAB):
        role=_ACTION_VOCAB[key]
        bucket=roles.setdefault(role,[])
        if not any(abs(x-a)<=14 and abs(y-b)<=14 for a,b in bucket):
            bucket.append((x,y))
    if any(len(bucket)>1 for bucket in roles.values()):
        return None
    points={role:bucket[0] for role,bucket in roles.items()}
    # Never pair a label from the fee line with a button, or select the
    # right-hand Claim by mistaking a nearby or stale caption for Exit.
    if 'leave' in points and 'skip' in points:return None
    row=[points[k] for k in ('leave','skip','retry','claim') if k in points]
    if any(not (190<=x<=1090 and 600<=y<=702) for x,y in row):return None
    if any(b[0]-a[0]<95 or abs(b[1]-a[1])>16 for a,b in zip(row,row[1:])):return None
    prompt_hits=_label_hits(prompt_rows,_PROMPT_VOCAB)
    prompt_points=_unique_points(prompt_hits)
    if len(prompt_points)>1:
        return None
    if not prompt_points and prompt_rows:
        text=''.join(compact(t) for t,x,y in sorted(prompt_rows,key=lambda row:(row[2],row[1])))
        if text in _PROMPT_VOCAB:
            prompt_points=[(sum(x for _,x,_ in prompt_rows)//len(prompt_rows),
                            sum(y for _,_,y in prompt_rows)//len(prompt_rows))]
    prompt=prompt_points[0] if len(prompt_points)==1 else ()
    if prompt and (abs(prompt[0]-640)>125 or not 600<=prompt[1]<=705):return None
    received=bool(_label_hits(all_rows,_RECEIVED_VOCAB))
    claim=points.get('claim')
    retry=points.get('retry')
    leave=points.get('leave')
    skip=points.get('skip')
    has_action=bool(points)
    if success:
        if prompt:
            if has_action:
                return None
            stage='victory'
        elif claim is not None and (retry is not None or leave is not None or skip is not None):
            stage='claim'
        elif retry is not None and (leave is not None or skip is not None):
            stage='receipt' if received else 'skipped'
        else:
            return None
    else:
        if prompt:
            if has_action:
                return None
            stage='loss'
        elif (received and retry is not None and (leave is not None or skip is not None)
              and claim is None):
            stage='loss_receipt'
        elif retry is not None and (claim is not None or leave is not None or skip is not None):
            stage='lost_options'
        else:
            return None
    buttons=tuple((role,x,y) for role,(x,y) in sorted(points.items()))
    return ResultState(stage=stage,buttons=buttons,prompt=prompt,
                       success=success,failure=failure,received=received)


def card_point(reader,img,box,template):
    """Exact English game label in the already verified affairs menu tile."""
    if reader is None or not isinstance(img,np.ndarray):
        return None
    rows=_read(reader,img,box,.78)
    if not rows:
        return None
    names={
        'scarletgambit':'scarletgambit','carletgambit':'scarletgambit',
        'arletgambit':'scarletgambit',
        'crimsonvine':'crimsonvine','rimsonvine':'crimsonvine',
        'imsonvine':'crimsonvine',
    }
    points=_unique_points(_label_hits(rows,names))
    if len(points)!=1:
        return None
    u,v=points[0]
    x,y,r,b=box
    patch=img[max(y,v-8):min(b,v+9),max(x,u-22):min(r,u+23)]
    if patch.size==0:
        return None
    if patch.max()<template.max()*.74 or patch.std()<=.45*template.std():
        return None
    return u,v


_SKIP_CONFLICT=re.compile(
    r'claim|collect|receive|purchase|buy|spend|consume|deduct|pay|price|cost|'
    r'confirmorder|checkout|use(?:an?|the)?(?:item|stamina|energy|ticket)')
_SKIP_CHOICES={
    'confirm':'confirm','ok':'confirm','yes':'confirm','skip':'skip',
    'skiprewards':'skip','skipreward':'skip','confirmskip':'confirm',
    'skipandexit':'skip',
}


def skip_confirmation(rows):
    """Only an exact reward-skip question with one confirm/skip control."""
    if not rows or game_text.dialog_conflict(rows,'skip'):
        return None
    question=''.join(compact(t) for t,x,y in sorted(rows,key=lambda row:(row[2],row[1]))
                     if y<420)
    if not re.fullmatch(
            r'(?:(?:areyousureyouwant|doyouwant|wouldyoulike)to|confirm)?'
            r'skip(?:the|these|this|current|thecurrent)?(?:rewards?|settlement)(?:andexit)?',
            question):
        return None
    if _SKIP_CONFLICT.search(''.join(compact(t) for t,_,_ in rows)):
        return None
    choices=[]
    for text,x,y in rows:
        key=compact(text)
        if y<420:continue
        if key in ('cancel','no','back'):continue
        if key not in _SKIP_CHOICES or not (420<=y<=555 and 460<=x<=925):
            return None
        choices.append((int(x),int(y)))
    if len(choices)!=1:
        return None
    return ('skip',*choices[0])
