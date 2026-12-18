"""Per-character 红藤秘弈 policies.

The role page buffs change the value of informants and the shop tempo:
  01 红蔷薇: +10 starting clues -> earlier/more rerolls to find a core.
  02 阿芙: informant cap +1, one fewer play each round -> more slots and
           stronger single-play payoffs.
  03 劳伦: no face cards in the opening deck -> face-dependent informants
           are dead picks.
  04 边沁: end-of-round clues equal unused plays + unused discards, and no
           other clue bonus -> finish with as few spent plays/discards as
           possible; one-shot payoff informants matter more than repeat plays.
  05 尔阁: 10-card hand but four informant slots -> five-card hands are easy,
           while each informant slot is precious; favour high-multiplier
           five-card/flush tools over low-impact fillers.
  06 Gratia: the deck is only Moon + Feather -> flushes/families are easy and
             the Snow/Rose suit cards are dead picks.
The rule engine itself already adapts to the current play/discard counts
read from the table; these policies only tune routing and shopping.
"""
from dataclasses import dataclass,field


@dataclass(frozen=True)
class RolePolicy:
    name:str
    note:str=''
    drop:tuple=()
    boost:dict=field(default_factory=dict)
    weaken:dict=field(default_factory=dict)
    save_clues:bool=False
    reroll_min:int=23
    max_rerolls:int=3


ROLE_POLICIES={
    1:RolePolicy('红蔷薇','开局额外 10 条秘密线索，提前并多换一轮找核心',
                 reroll_min=18,max_rerolls=4),
    2:RolePolicy('阿芙','知情者上限 +1、每回合少出一次牌：多人头与单次高倍更值钱',
                 boost={'双射之冠':2,'加冕':2,'二进之冠':2,'同谋':4,'孪生之冠':2,
                        '双子之冠':4,'默契之冠':4,'饱和集':2,'最后一战':4,
                        '顺与从':2,'储君之冠':2,'同乐之冠':2,'同盟':1,
                        '三位之冠':2,'承继之冠':2,'血亲之冠':2,'上流阶层':1,
                        '首秀':1,'安可':1,'偶数至上':2,'奇数至上':2,
                        '偶合之冠':3,'金月之冠':1,'霜雪之冠':1,'血蔷之冠':1,'长风之冠':1},
                 reroll_min=22,max_rerolls=3),
    3:RolePolicy('劳伦','开局牌组没有人物传闻：不买依赖 J/Q/K 的知情者，转向对子/三张/数字',
                 drop=('加冕','上流阶层','首秀','安可'),
                 boost={'双射之冠':2,'节俭':1,'二进之冠':2,'孪生之冠':3,
                        '双子之冠':5,'默契之冠':5,'饱和集':2,'同谋':2,
                        '偶数至上':6,'奇数至上':6,'偶合之冠':3,'同乐之冠':3,
                        '顺与从':2,'三位之冠':2,'承继之冠':2,'血亲之冠':2,
                        '金月之冠':2,'霜雪之冠':2,'血蔷之冠':2,'长风之冠':2},
                 reroll_min=23,max_rerolls=3),
    4:RolePolicy('边沁','回合结束按剩余出牌+弃牌得线索：少用资源、优先单次高倍，不再获得额外线索',
                 boost={'双射之冠':2,'加冕':2,'二进之冠':2,'同谋':2,'孪生之冠':2,
                        '双子之冠':4,'默契之冠':4,'饱和集':3,'同乐之冠':3,'同盟':1,
                        '三位之冠':2,'承继之冠':2,'血亲之冠':2,'顺与从':2,
                        '偶数至上':2,'奇数至上':2,'偶合之冠':2,'节俭':4,
                        '金月之冠':2,'霜雪之冠':2,'血蔷之冠':2,'长风之冠':2,
                        '首秀':1,'上流阶层':1,'安可':1},
                 weaken={'最后一战':5,'穷途之冠':4},
                 save_clues=True,reroll_min=24,max_rerolls=3),
    5:RolePolicy('尔阁','手牌上限+2但知情者上限-1：10张牌易凑五张牌型，4格位置只放最强倍率',
                 boost={'同乐之冠':5,'同盟':4,'同谋':3,'饱和集':3,'双射之冠':2,
                        '加冕':2,'二进之冠':2,'孪生之冠':2,'节俭':2,'最后一战':3,
                        '默契之冠':2,'众者之冠':2,'顺与从':2,'三位之冠':2,
                        '承继之冠':2,'血亲之冠':2,'储君之冠':1,'镜中之冠':1},
                 weaken={'偶数至上':3,'奇数至上':3,'节律之冠':2,'长风之冠':1},
                 reroll_min=22,max_rerolls=3),
    6:RolePolicy('Gratia','开局牌组只有26张月牙和26张羽毛：只留月/羽花色，同色极易',
                 drop=('霜雪之冠','血蔷之冠'),
                 boost={'同乐之冠':7,'金月之冠':5,'长风之冠':5,'同盟':3,'孪生之冠':3,
                        '饱和集':3,'顺与从':3,'双射之冠':2,'加冕':2,'二进之冠':2,
                        '同谋':2,'三位之冠':2,'承继之冠':2,'血亲之冠':2,
                        '最后一战':2,'节俭':2,'偶数至上':2,'奇数至上':2},
                 reroll_min=22,max_rerolls=3),
}


def role_policy(hero):
    return ROLE_POLICIES.get(hero)


def apply_role_weights(weights,hero):
    policy=role_policy(hero)
    if not policy:return weights
    result=dict(weights)
    for name in policy.drop:result.pop(name,None)
    for name,delta in policy.weaken.items():
        if name in result:result[name]=max(1,result[name]-delta)
    for name,delta in policy.boost.items():
        if name in result:result[name]+=delta
    return result
