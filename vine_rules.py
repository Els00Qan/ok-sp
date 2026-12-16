"""红藤秘弈. Compare scoring subsets, with no dependency on a game window."""
from collections import Counter
from dataclasses import dataclass,field,replace
from itertools import combinations,product
from random import Random

RANKS='23456789TJQKA'
SUITS='YBRG'
BASE={'族中秘闻':(100,10),'四家族':(80,8),'三二互证':(60,6),'同族':(50,6),
      '连环':(40,4),'三方':(40,3),'双发':(40,2),'成对':(30,2),'散证':(10,1)}
VALUES=dict(zip(RANKS,range(2,15)))
POINTS={r:min(v,10) if r!='A' else 11 for r,v in VALUES.items()}


def mark_key(cards,i):
    # An altered deck can contain identical faces. In that case an imprint
    # belongs to one visible slot, and must be reread when the hand changes.
    return i if cards.count(cards[i])>1 else cards[i]


@dataclass
class Rules:
    levels:dict=field(default_factory=dict)
    informants:tuple=()
    discards:int=0
    marks:dict=field(default_factory=dict)
    rhythm_runs:int=0
    upgrades:int=0

    def score(self,name,hand,slots=()):
        chips,mult=self.levels.get(name,BASE[name])
        for j,c in enumerate(hand):
            mark=self.marks.get(slots[j],self.marks.get(c)) if slots else self.marks.get(c)
            repeat=(('even' in self.informants and c[0] in '2468T') or
                    ('encore' in self.informants and c[0] in 'JQK'))
            for _ in range(1+int(repeat)):
                chips+=POINTS[c[0]]
                if 'heir' in self.informants and not mark:
                    chips+=3
                    mult+=2
                if 'wind' in self.informants and c[1]=='G':mult+=3
                if 'even_mult' in self.informants and c[0] in '2468T':mult+=4
                if 'debut' in self.informants and c[0] in 'JQK':mult+=6
                if mark=='quill':mult+=4
                if mark=='gift':mult*=2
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


RUNS=tuple(RANKS[i:i+5] for i in range(9))+('A2345',)
DECK=tuple(rank+suit for rank in RANKS for suit in SUITS)


def _groups(cards):
    """Enumerate scoring slots only, including alternate suits of the same rank."""
    ranks={}
    suits={}
    for i,card in enumerate(cards):
        ranks.setdefault(card[0],[]).append(i)
        suits.setdefault(card[1],[]).append(i)
        yield '散证',(i,)
    pairs=[]
    triples=[]
    for group in ranks.values():
        for pair in combinations(group,2):
            yield '成对',pair
            pairs.append(pair)
        for triple in combinations(group,3):
            yield '三方',triple
            triples.append(triple)
        for four in combinations(group,4):yield '四家族',four
    for a,b in combinations(pairs,2):
        if cards[a[0]][0]!=cards[b[0]][0]:yield '双发',tuple(sorted(a+b))
    for a in triples:
        for b in pairs:
            if cards[a[0]][0]!=cards[b[0]][0]:yield '三二互证',tuple(sorted(a+b))
    for group in suits.values():
        for idx in combinations(group,5):
            name=pattern([cards[i] for i in idx])
            if name=='同族':yield name,idx
    for run in RUNS:
        if not set(run).issubset(ranks):continue
        for idx in product(*(ranks[r] for r in run)):
            flush=len({cards[i][1] for i in idx})==1
            yield ('族中秘闻' if flush else '连环'),tuple(sorted(idx))


def _choices(cards,rules):
    if not cards or any(len(c)!=2 or c[0] not in RANKS or c[1] not in SUITS for c in cards):
        raise ValueError('牌面不完整或花色无效')
    moves=[Choice(name,idx,rules.score(name,[cards[i] for i in idx],idx))
           for name,idx in _groups(cards)]
    return sorted(moves,key=lambda m:(-m.score,len(m.picks),m.picks))


def best(cards,rules):
    return _choices(cards,rules)[0]


def _finish(moves,needed,plays):
    """Find a line using only the visible cards. Never count a slot twice."""
    masks=[sum(1<<i for i in m.picks) for m in moves]
    def search(start,used,left,gap):
        for i in range(start,len(moves)):
            move=moves[i]
            if move.score*left<gap:break  # Sorted scores give an upper bound only.
            if masks[i]&used:continue
            if move.score>=gap or (left>1 and search(i+1,used|masks[i],left-1,gap-move.score)):
                return move
    return search(0,0,plays,needed)


def _discard_options(cards,moves):
    """Compare pairs, suit and straight draws, and cards with individual bonuses."""
    singles=[m.picks[0] for m in moves if m.name=='散证']
    def hold(ids):
        indices=list(dict.fromkeys(ids))
        for i in singles:
            if len(indices)>=3:break
            if i not in indices:indices.append(i)
        return tuple(i for i in range(len(cards)) if i not in indices[:5])
    yield hold([])
    yield hold(moves[0].picks)
    paired=[i for m in moves if m.name=='成对' for i in m.picks]
    if paired:yield hold(paired)
    for suit in SUITS:
        ids=[i for i in singles if cards[i][1]==suit]
        if len(ids)>=3:yield hold(ids)
    for run in RUNS:
        # Prefer the higher-value copy when more than one suit fits a rank.
        ids={}
        for i in singles:
            if cards[i][0] in run:ids.setdefault(cards[i][0],i)
        if len(ids)>=3:yield hold(ids.values())


def _redraw(cards,rules,moves,needed,plays,discards):
    # A reference deck, not a prediction of the actual draw order. Use the same
    # balanced sample for every hold. Each unseen face appears once per draw slot.
    deck=[c for c in DECK if c not in cards]
    Random(0).shuffle(deck)
    ring=deck+deck[:4]
    samples=[ring[i:i+5] for i in range(len(deck))]
    after=replace(rules,discards=discards-1)
    def quality(drop):
        # A mark on a duplicate face belongs to its original slot only.
        context=replace(after,marks={k:v for k,v in rules.marks.items() if k not in drop})
        hand=list(cards)
        wins=points=0
        for sample in samples:
            for i,c in zip(drop,sample):hand[i]=c
            score=best(hand,context).score
            wins+=score>=needed
            points+=min(needed,score)
        if plays==1 and discards==1:return wins,points
        return points,wins
    choices=[p for p in dict.fromkeys(_discard_options(cards,moves)) if 1<=len(p)<=5]
    if not choices:return moves[0]
    value,drop=max((quality(p),p) for p in choices)
    if plays>1:
        # Save redraws for weaker future hands when there are many plays left.
        # On the last play even a low-probability improvement beats a known loss.
        gain=value[0]/len(samples)-moves[0].score
        if gain<=moves[0].score*(plays-1)/discards:return moves[0]
    return Choice('弃牌',drop,0)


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
        score=rules.score(name,hand,idx)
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
            score=after.score(pattern(final),final,keep+(-1,))
            if score>=needed:scores.append(score)
        if len(scores)>=4:
            candidates.append((len(scores),suited,min(scores),keep))
    if candidates:
        keep=max(candidates)[-1]
        return Choice('弃牌',tuple(i for i in range(len(cards)) if i not in keep),0)


def plan(cards,rules,needed,plays,discards,stamps=()):
    """Use a seal only for an estimated finish. Replan after every actual draw."""
    moves=_choices(cards,rules)
    play=moves[0]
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
                stamped=replace(rules,marks={mark_key(cards,i):item for i in idx})
                turn=best(cards,stamped)
                if turn.score>=needed and set(idx)<=set(turn.picks):
                    plans.append((turn.score,idx))
            if plans:
                score,idx=max(plans,key=lambda p:(p[0],sum(POINTS[cards[i][0]] for i in p[1])))
                return item,Choice('印记',idx,score)
    finish=_finish(moves,needed,plays)
    if finish:return '',finish
    if not discards:return '',play
    # Preserve a viable conversion draw before spending one of its suited cards.
    if play.score*2<needed:
        for item,suit in (('rose','R'),('moon','Y')):
            if item in stamps:
                redraw=draw_for_seal(cards,rules,needed,suit)
                if redraw:return '',redraw
    # The remaining average is only a pace target, never a confirmed finish.
    if plays>1 and play.score>=needed/plays:return '',play
    return '',_redraw(cards,rules,moves,needed,plays,discards)
