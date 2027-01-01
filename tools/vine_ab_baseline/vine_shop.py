"""Pure shop policies shared by the live planner and offline benchmarks."""
from vine_roles import role_policy,apply_role_weights


# Purchases only use the temporary 秘密线索 shown at the card table.
COST={'孤行之冠':8,'三位之冠':4,'同心拉格':3,'五月拉格':3,'烟熏拉格':3,'双料拉格':3,
      '承继之冠':4,'赋权':3,'血亲之冠':4,'生息':2,'节俭':5,'偶数至上':6,
      '趋光':2,'长风之冠':5,'同谋':4,'三花拉格':3,
      '双射之冠':5,'饱和集':7,'首秀':5,'众者之冠':4,'流淌之冠':4,'四彩拉格':3,'琥珀拉格':3,'孤独拉格':3,
      '穷途之冠':5,'镜中之冠':5,'偶合之冠':4,'节律之冠':5,'完美拉格':3,
      '储君之冠':5,'安可':6,'公信之冠':6,
      '同盟':7,'挑剔':7,'同乐之冠':4,'金月之冠':8,'霜雪之冠':5,'血蔷之冠':5,
      '二进之冠':4,'苦修':10,'加冕':8,'辐射':3,'上流阶层':4,'孪生之冠':3,'双子之冠':3,
      '最后一战':11,'顺与从':8,'跳跃':7,'奇数至上':10,'特权':4,'默契之冠':9,
      '高等教育':5,'笼络':5,'偏爱之冠':7,'弃子之冠':3,'互斥集':3,'奇巧之冠':4,
      '白银生长':6,'全成就者':10,'守财奴':6,'强盗':6,'蛰伏者':7,'亲与爱':99}
# These shop effects commute. Track confirmed purchases even before we have
# matching in-hand icons for the new informants.
SHOP_EFFECTS={'同盟':'alliance','挑剔':'extra_draw','同乐之冠':'flush_mult',
              '金月之冠':'gold_moon','霜雪之冠':'snow','血蔷之冠':'rose_bonus',
              '储君之冠':'heir','安可':'encore','公信之冠':'trust',
              '穷途之冠':'spare','镜中之冠':'two_pair_mult','偶合之冠':'even_mult','节律之冠':'rhythm',
              '双射之冠':'pair_mult','饱和集':'five_mult','首秀':'debut','众者之冠':'triple_mult','流淌之冠':'run_mult'}
SHOP_EFFECTS.update({'三位之冠':'crown','承继之冠':'chain','血亲之冠':'blood',
                     '偶数至上':'even','节俭':'saving','同谋':'partners','长风之冠':'wind',
                     '二进之冠':'two_in','加冕':'coronation','上流阶层':'elite',
                     '孪生之冠':'twin','双子之冠':'pairs_plus','最后一战':'last_stand',
                     '顺与从':'straight_x3','奇数至上':'odd','默契之冠':'rapport',
                     '亲与爱':'love_flush','互斥集':'mutual','苦修':'kuxiu','辐射':'radiate',
                     '跳跃':'jump','特权':'hand_limit','高等教育':'education','笼络':'networking',
                     '偏爱之冠':'preferred','弃子之冠':'discard_child','奇巧之冠':'odd_chips',
                     '白银生长':'income','全成就者':'achiever','守财奴':'miser','强盗':'robber',
                     '蛰伏者':'dormant','孤行之冠':'orphan'})
SLOTS=set(SHOP_EFFECTS)
SEALS={'生息','趋光','赋权','升格','振翅','炼金','结晶','溢流','嬗变','衰变','献礼',
       '威慑','机遇','取悦','矫饰','结品','熄迹'}
# Only these three have tray icons, action templates and a known effect path.
# Buying an unmodelled seal would waste a slot: the stamp flow could not select it.
SUPPORTED_SEALS=('趋光','生息','赋权')

# Current-version informant ratings. Unmodelled or economy-only cards are left
# out until their effect is read reliably; buying them blind wastes slots.
INFORMANT_WEIGHTS={'双射之冠':16,'节俭':14,'二进之冠':13,'加冕':13,'同盟':12,
                   '穷途之冠':12,'孪生之冠':11,'饱和集':10,'同谋':10,'最后一战':10,
                   '上流阶层':9,'同乐之冠':9,'双子之冠':8,'顺与从':8,'储君之冠':8,'默契之冠':8,
                   '安可':7,'血亲之冠':7,'偶合之冠':7,'金月之冠':7,'霜雪之冠':7,
                   '长风之冠':7,'血蔷之冠':7,'首秀':7,'偶数至上':6,'奇数至上':6}


LAGERS={'族中秘闻':'完美拉格','同族':'同心拉格','三二互证':'烟熏拉格','四家族':'四彩拉格',
        '连环':'五月拉格','三方':'三花拉格','双发':'双料拉格','成对':'琥珀拉格','散证':'孤独拉格'}
CLASSIC_SHOP=('公信之冠','同谋','节俭','偶数至上','首秀','储君之冠','安可','双射之冠','流淌之冠','众者之冠','饱和集',
               '穷途之冠','偶合之冠','镜中之冠','节律之冠','长风之冠','血亲之冠','三位之冠','承继之冠',
               '同心拉格','五月拉格','烟熏拉格','双料拉格','三花拉格',
               '琥珀拉格','四彩拉格','孤独拉格','完美拉格')


def route_lagers(played):
    """Only upgrade patterns the run actually plays; never collect every lager."""
    main=[name for name,_ in played.most_common(2) if name in LAGERS and played[name]>=2]
    if len(main)<2:
        for name in ('同族','成对','双发'):
            if name not in main:main.append(name)
            if len(main)>=2:break
    return tuple(LAGERS[name] for name in main if name in LAGERS)


# Growth routes use actual offers and prices. Difficulty is zero-based in the UI.
GROWTH_PRIORITIES={
    1:('上流阶层','血亲之冠','二进之冠','双射之冠','偶合之冠','同心拉格','烟熏拉格','琥珀拉格'),
    2:('二进之冠','穷途之冠','双射之冠','同谋','储君之冠','长风之冠','琥珀拉格','烟熏拉格','双料拉格','同心拉格'),
    3:('同乐之冠','饱和集','默契之冠','节俭','长风之冠','同心拉格','烟熏拉格','双料拉格','血蔷之冠'),
    4:('血亲之冠','双射之冠','储君之冠','烟熏拉格','同心拉格','双料拉格','琥珀拉格'),
    5:('同乐之冠','同谋','同盟','同心拉格','琥珀拉格','烟熏拉格','饱和集','双射之冠','穷途之冠','偶合之冠','金月之冠'),
}


HIGHSCORE_CARRIES=('加冕','公信之冠','安可','最后一战','同盟','顺与从','同谋','金月之冠')
HIGHSCORE_TRAPS=frozenset(('二进之冠','穷途之冠','孤行之冠'))


def highscore_core_items(owned,order,cap=None):
    """Carry informants worth rerolling for when informant slots are still open."""
    held=set(owned or ())
    carries=list(HIGHSCORE_CARRIES)
    if '同盟' in held:
        carries.extend(('同乐之冠','血亲之冠'))
    if '加冕' in held or '安可' in held:
        carries.extend(('首秀','上流阶层'))
    if '顺与从' in held:
        carries.append('流淌之冠')
    if '偶数至上' in held:
        carries.append('偶合之冠')
    if '偶合之冠' in held:
        carries.append('偶数至上')
    carries=[n for n in dict.fromkeys(carries) if n in order]
    target=1 if (cap is not None and cap<=4) else 2
    if len(held.intersection(carries))>=target:
        return ()
    return tuple(n for n in carries if n not in held)


def highscore_reroll_params(hero,round_num,owned,cap=None):
    """Spend surplus clues on rerolls through late rounds instead of hoarding."""
    held=set(owned or ())
    has_carry=bool(held.intersection(('加冕','公信之冠','最后一战','顺与从')))
    open_slot=cap is None or len(held)<cap
    reroll_min=12 if (open_slot and not has_carry) else 16
    if hero==1:
        reroll_min=max(10,reroll_min-2)
    max_rerolls=5 if (hero==1 or round_num>=8) else 4
    return reroll_min,max_rerolls,13


def shop_order(strategy,played,owned=(),hero=None,difficulty=None):
    if strategy=='classic':return CLASSIC_SHOP
    # Preserve scarce slots for the same proven synergies as highscore.
    # Only precision subsequently compares offers on paired hands.
    if strategy=='precision':strategy='highscore'
    if strategy=='growth':
        priority=GROWTH_PRIORITIES.get(hero,())
        if hero==5 and difficulty==2:
            priority=('饱和集','同谋','同乐之冠','同盟','金月之冠','同心拉格','琥珀拉格','烟熏拉格')
        fallback=shop_order('smart',played,owned,hero)
        return tuple(dict.fromkeys(n for n in ('孤行之冠',)+priority+fallback if n not in SEALS))
    held=set(owned or ())
    weights=dict(INFORMANT_WEIGHTS)
    # Prefer a coherent pair or flush package once its core is owned.
    if '双射之冠' in held:
        weights.update({'双子之冠':13,'孪生之冠':13,'默契之冠':13,'二进之冠':13})
    if '同盟' in held:
        weights.update({'血亲之冠':12,'同乐之冠':12,'金月之冠':10,'霜雪之冠':10,
                        '长风之冠':10,'血蔷之冠':10})
    if '加冕' in held:weights['安可']=13
    if '上流阶层' in held:weights['首秀']=11
    if strategy=='highscore':
        # Build around true exponential/multiplicative scalers and protect
        # informant slots from low-impact fillers that clog late-game scaling.
        weights={
            '加冕':50,'公信之冠':46,'安可':42,'最后一战':40,'同盟':38,
            '顺与从':34,'同谋':34,'金月之冠':33,'同乐之冠':26,'储君之冠':25,
            '节俭':24,'首秀':24,'上流阶层':24,'血亲之冠':22,'偶合之冠':20,
            '偶数至上':20,'双射之冠':18,'饱和集':16,'奇数至上':10,
            '流淌之冠':12,'长风之冠':10,'霜雪之冠':8,'血蔷之冠':8,
            '双子之冠':8,'孪生之冠':8,'默契之冠':8,'三位之冠':8,
            '承继之冠':8,'众者之冠':8,'镜中之冠':8,'节律之冠':8,
        }
        if '同盟' in held or hero==6:
            weights['同乐之冠']=42
            weights['血亲之冠']=34
            for pair_card in ('双射之冠','双子之冠','孪生之冠','默契之冠','镜中之冠'):
                weights[pair_card]=min(weights[pair_card],8)
        if '同乐之冠' in held or '血亲之冠' in held:
            weights['同盟']=44
        if '加冕' in held and hero!=3:
            weights['安可']=60
            weights['首秀']=38
            weights['上流阶层']=36
        if '安可' in held and hero!=3:
            weights['加冕']=60
            weights['首秀']=36
            weights['上流阶层']=34
        if '首秀' in held or '上流阶层' in held:
            weights['加冕']=max(weights['加冕'],54)
            weights['安可']=max(weights['安可'],48)
        if '顺与从' in held:
            weights['流淌之冠']=32
            weights['承继之冠']=26
            weights['节律之冠']=24
        if '偶数至上' in held:
            weights['偶合之冠']=36
        if '偶合之冠' in held:
            weights['偶数至上']=34
        if '公信之冠' in held or '金月之冠' in held or '同谋' in held:
            weights['节俭']=32
            weights['储君之冠']=28
        if hero==3:
            # 劳伦 has no J/Q/K; focus on true late-game carries instead of weak pair fillers.
            weights['公信之冠']=52
            weights['最后一战']=46
            weights['顺与从']=46
            weights['同盟']=44
            weights['同乐之冠']=max(weights['同乐之冠'],32)
            weights['同谋']=40
            weights['金月之冠']=38
            weights['偶数至上']=32
            weights['偶合之冠']=32
            for weak_pair in ('双子之冠','孪生之冠','默契之冠'):
                weights[weak_pair]=6
        for trap in HIGHSCORE_TRAPS:
            weights.pop(trap,None)
    weights=apply_role_weights(weights,hero)
    if strategy=='highscore':
        for trap in HIGHSCORE_TRAPS:
            weights.pop(trap,None)
        if hero==3:
            # Keep role_policy pair boosts from letting weak fillers clog late slots.
            for weak_pair in ('双子之冠','孪生之冠','默契之冠','奇数至上'):
                if weak_pair in weights:
                    weights[weak_pair]=min(weights[weak_pair],14)
    priority=sorted(weights,key=lambda name:(-weights[name],list(weights).index(name)))
    route=route_lagers(played)
    policy=role_policy(hero)
    primary=route
    if policy and policy.lagers:primary=tuple(dict.fromkeys(policy.lagers+route))
    if strategy=='flush':
        primary=tuple(dict.fromkeys(('同心拉格','完美拉格')+primary))
    lagers=primary
    if strategy in ('smart','highscore'):
        lagers=tuple(dict.fromkeys(primary+('同心拉格','烟熏拉格')))
    extras=[name for name in lagers if name not in primary]
    if strategy=='highscore':
        # Slot discipline: early slots accept solid tempo cards; once most slots
        # are filled, reserve remaining slots for high-impact scalers/synergies.
        if hero==5:
            min_w=32 if len(held)>=2 else 28
        else:
            min_w=28 if len(held)>=4 else 22 if len(held)>=3 else 16
        s_tier=[name for name in priority if weights[name]>=32]
        a_tier=[name for name in priority if min_w<=weights[name]<32]
        lagers=tuple(n for n in lagers if n!='孤独拉格')
        if '同盟' in held or '同乐之冠' in held or hero in (5,6):
            lagers=tuple(dict.fromkeys(('同心拉格','完美拉格')+lagers))
        if '顺与从' in held or '流淌之冠' in held:
            lagers=tuple(dict.fromkeys(('五月拉格',)+lagers))
        # With 公信之冠 (trust), every 3-clue lager permanently adds +2 global mult.
        trust_lagers=tuple(n for n in LAGERS.values() if n not in lagers) if '公信之冠' in held else ()
        return tuple(dict.fromkeys(tuple(s_tier)+lagers+tuple(a_tier)+tuple(SUPPORTED_SEALS)+trust_lagers))
    core=[name for name in (policy.core if policy else ()) if name in priority]
    rest=[name for name in priority if name not in core]
    # Score upgrades come before general informants once the hand's route is
    # known: the route lagers are cheap and multiply every later play, while
    # seals were previously missing from the order altogether.
    return tuple(dict.fromkeys(tuple(core)+tuple(primary)+tuple(SUPPORTED_SEALS)
                               +tuple(extras)+tuple(rest)))
