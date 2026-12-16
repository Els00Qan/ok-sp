"""红藤秘弈. Compare scoring subsets, with no dependency on a game window."""
from collections import Counter
from dataclasses import dataclass,field,replace
from itertools import combinations

RANKS='23456789TJQKA'
SUITS='YBRG'
BASE={'族中秘闻':(100,10),'四家族':(80,8),'三二互证':(60,6),'同族':(50,6),
      '连环':(40,4),'三方':(40,3),'双发':(40,2),'成对':(30,2),'散证':(10,1)}
VALUES=dict(zip(RANKS,range(2,15)))
POINTS={r:min(v,10) if r!='A' else 11 for r,v in VALUES.items()}


@dataclass
class Rules:
    levels:dict=field(default_factory=dict)
    informants:tuple=()
    discards:int=0
    marks:dict=field(default_factory=dict)
    rhythm_runs:int=0
    upgrades:int=0

    def score(self,name,hand):
        chips,mult=self.levels.get(name,BASE[name])
        for c in hand:
            repeat=(('even' in self.informants and c[0] in '2468T') or
                    ('encore' in self.informants and c[0] in 'JQK'))
            for _ in range(1+int(repeat)):
                chips+=POINTS[c[0]]
                if 'heir' in self.informants and not self.marks.get(c):
                    chips+=3
                    mult+=2
                if 'wind' in self.informants and c[1]=='G':mult+=3
                if 'even_mult' in self.informants and c[0] in '2468T':mult+=4
                if 'debut' in self.informants and c[0] in 'JQK':mult+=6
                if self.marks.get(c)=='quill':mult+=4
                if self.marks.get(c)=='gift':mult*=2
        # Slots can be moved. Apply effects in the order seen on screen.
        for effect in self.informants:
            if effect=='crown' and name in ('三方','三二互证','四家族'):chips+=80
            elif effect=='chain' and name in ('连环','族中秘闻'):chips+=60
            elif effect=='blood' and name in ('同族','族中秘闻'):chips+=60
            elif effect=='pair_mult' and name in ('成对','双发','三方','三二互证','四家族'):mult+=8
            elif effect=='two_pair_mult' and name in ('双发','三二互证'):mult+=10
            elif effect=='spare' and self.discards>=2:mult+=15
            elif effect=='rhythm':
                chips+=15*(self.rhythm_runs+int(name in ('连环','族中秘闻')))
            elif effect=='triple_mult' and name in ('三方','三二互证','四家族'):mult+=12
            elif effect=='run_mult' and name in ('连环','族中秘闻'):mult+=12
            elif effect=='five_mult' and len(hand)==5:mult+=4
            elif effect=='trust':
                # Nine level-one types, plus one level per confirmed upgrade.
                mult+=2*(len(BASE)+self.upgrades)
            elif effect=='saving':chips+=25*self.discards
            elif effect=='partners':mult+=3*len(self.informants)
        return chips*mult


@dataclass(frozen=True)
class Choice:
    name:str
    picks:tuple
    score:int

    def text(self,cards):
        return '、'.join(f'{i+1}号{cards[i][0].replace("T","10")}' for i in self.picks)


def pattern(hand):
    # Non-scoring extras never improve a plain hand. Omit them when comparing.
    ranks=[c[0] for c in hand]
    freq=tuple(sorted(Counter(ranks).values(),reverse=True))
    if len(hand)==5 and freq==(1,1,1,1,1):
        values=[VALUES[r] for r in ranks]
        straight=max(values)-min(values)==4 or set(values)=={14,2,3,4,5}
        flush=len({c[1] for c in hand})==1
        if straight and flush:return '族中秘闻'
        if straight:return '连环'
        if flush:return '同族'
    return {(4,):'四家族',(3,2):'三二互证',(3,):'三方',(2,2):'双发',
            (2,):'成对',(1,):'散证'}.get(freq)


def best(cards,rules):
    if not cards or len(cards)!=len(set(cards)) or any(len(c)!=2 or c[0] not in RANKS or c[1] not in SUITS for c in cards):
        raise ValueError('牌面不完整或重复')
    top=None
    for n in range(1,min(len(cards),5)+1):
        for idx in combinations(range(len(cards)),n):
            hand=[cards[i] for i in idx]
            name=pattern(hand)
            if not name:continue
            points=rules.score(name,hand)
            if top is None or points>top.score:top=Choice(name,idx,points)
    return top

def draw(cards,rules):
    """Keep complete pairs, high four-rank runs and four of a suit."""
    options=[]
    def offer(value,ids):
        ids=tuple(ids)
        if 3<=len(ids)<=5:
            options.append((value+sum(POINTS[cards[i][0]] for i in ids),ids))
    freq=Counter(c[0] for c in cards)
    grouped=[i for i,c in enumerate(cards) if freq[c[0]]>=2]
    if len(grouped)>=3:offer(155+40*('crown' in rules.informants),grouped[:5])
    for suit in SUITS:
        ids=[i for i,c in enumerate(cards) if c[1]==suit]
        offer(35*len(ids)+35*('blood' in rules.informants),ids)
    for n in range(9):
        ids=[]
        for r in RANKS[n:n+5]:
            i=next((i for i,c in enumerate(cards) if c[0]==r),None)
            if i is not None:ids.append(i)
        if len(ids)==4:offer(140+28*('chain' in rules.informants),ids)
    keep=max(options)[1] if options else tuple(sorted(range(len(cards)),key=lambda i:
          (freq[cards[i][0]],POINTS[cards[i][0]]),reverse=True)[:3])
    return Choice('弃牌',tuple(i for i in range(len(cards)) if i not in keep),0)


def decide(cards,rules,needed,plays,discards):
    play=best(cards,rules)
    if play.score>=needed or not discards:return play
    if play.name in ('三二互证','族中秘闻','四家族','同族','连环'):return play
    if play.score*plays>=needed and play.score>=150:return play
    if 'spare' in rules.informants and discards==2 and plays>1 and play.score>=750:return play
    return draw(cards,rules)


def transmute(cards,rules,needed,suit):
    """Find a one-hand finish using at most three conversions, no duplicate faces."""
    original=best(cards,rules)
    if original.score>=needed:return None
    candidates=[]
    for idx in combinations(range(len(cards)),5):
        change=tuple(i for i in idx if cards[i][1]!=suit)
        if not 1<=len(change)<=3:continue
        new=list(cards)
        for i in change:new[i]=cards[i][0]+suit
        if len(set(new))<len(new):continue
        hand=[new[i] for i in idx]
        name=pattern(hand)
        if name not in ('同族','族中秘闻'):continue
        score=rules.score(name,hand)
        if score>=needed:
            candidates.append((score,-len(change),change))
    if candidates:
        score,_,idx=max(candidates,key=lambda p:(p[0],p[1]))
        return Choice('转色',idx,score)

def draw_for_seal(cards,rules,needed,suit):
    """Keep three suited faces and a kicker if several ranks can finish next draw."""
    after=replace(rules,discards=rules.discards-1)
    candidates=[]
    for keep in combinations(range(len(cards)),4):
        suited=sum(cards[i][1]==suit for i in keep)
        if suited<3:continue
        hand=[cards[i][0]+suit for i in keep]
        if len(set(hand))<4:continue
        # Count distinct winning ranks, without assuming a particular next card.
        scores=[]
        for rank in RANKS:
            if rank+suit in hand:continue
            final=hand+[rank+suit]
            score=after.score(pattern(final),final)
            if score>=needed:scores.append(score)
        if len(scores)>=4:
            candidates.append((len(scores),suited,min(scores),keep))
    if candidates:
        keep=max(candidates)[-1]
        return Choice('弃牌',tuple(i for i in range(len(cards)) if i not in keep),0)


def plan(cards,rules,needed,plays,discards,stamps=()):
    """Only consume a seal when the modeled result would end this round."""
    play=best(cards,rules)
    if play.score>=needed:return '',play
    for item,suit in (('rose','R'),('moon','Y')):
        if item not in stamps:continue
        turn=transmute(cards,rules,needed,suit)
        if turn:return item,turn
    if not rules.marks:
        for item,n in [('quill',2),('gift',1)]:
            if item not in stamps:continue
            plans=[]
            for idx in combinations(range(len(cards)),n):
                stamped=replace(rules,marks={cards[i]:item for i in idx})
                turn=best(cards,stamped)
                if turn.score>=needed and set(idx)<=set(turn.picks):
                    plans.append((turn.score,idx))
            if plans:
                score,idx=max(plans,key=lambda p:(p[0],sum(POINTS[cards[i][0]] for i in p[1])))
                return item,Choice('印记',idx,score)
    if discards and play.score*2<needed:
        for item,suit in (('rose','R'),('moon','Y')):
            if item in stamps:
                redraw=draw_for_seal(cards,rules,needed,suit)
                if redraw:return '',redraw
    return '',decide(cards,rules,needed,plays,discards)
