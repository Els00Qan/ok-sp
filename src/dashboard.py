"""OK-SP task views and local tools for the Standard edition."""
import json
import os

import psutil
import i18n
from update_ui import VERSION, RELEASES
from actions import DEFAULTS
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QBoxLayout, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout
from qfluentwidgets import (FluentIcon as Icon, CheckBox, ComboBox, SpinBox, ListWidget,
                            Theme, setTheme, setThemeColor)
from panel_kit import (Button, fit_row_height, split_row, Glyph, RunIcon, label, caption, layout,
                       surface, scroll, toggle, rule)
from task_view import Tasks
from vine import VinePlan
from vine_rules import DEFAULT_STRATEGY,PLAY_STRATEGIES,saved_strategy

THEMES = {'dark':Theme.DARK, 'light':Theme.LIGHT, 'system':Theme.AUTO}
COMBAT_HINT = '跟随「后台运行」设置。最小化暂停，{hotkey} 停止。旅馆自动战斗固定使用简化模式。'


def line(container, space=12):
    row=QHBoxLayout()
    row.setSpacing(space)
    container.addLayout(row)
    return row


def card(stack):
    item=surface()
    stack.addWidget(item)
    return layout(item, margins=(18,15,18,15), gap=12)


def form(stack, icon, title, summary='', widget=None):
    row=line(stack,14)
    row.addWidget(Glyph(icon, 'manual', 19))
    labels=QVBoxLayout()
    labels.setSpacing(3)
    labels.addWidget(label(title,14,True))
    if summary:
        labels.addWidget(caption(summary))
    row.addLayout(labels,1)
    if widget is not None:
        row.addWidget(widget)
    return row


def control(icon, text, callback, primary=False):
    return Button('go' if primary else 'secondary',text,icon,callback,36)


def number(lo, hi, value, step=1, suffix=''):
    item=SpinBox()
    item.setRange(lo,hi)
    item.setSingleStep(step)
    item.setValue(value)
    item.setMinimumWidth(174 if suffix==' ms' else 142)
    if suffix:
        i18n.bind_attr(item, 'setSuffix', suffix)
    return item


class _ChoiceRow(QFrame):
    """Keep long explanations legible when a dropdown would leave a thin text column."""

    def __init__(self, choice):
        super().__init__()
        self.setObjectName('clear')
        self.choice = choice

    def resizeEvent(self, event):
        super().resizeEvent(event)
        row = self.layout()
        width = self.width() - row.contentsMargins().left() - row.contentsMargins().right()
        control = max(self.choice.minimumWidth(), self.choice.minimumSizeHint().width())
        below = width - control - 12 < 204
        direction = QBoxLayout.TopToBottom if below else QBoxLayout.LeftToRight
        if row.direction() != direction:
            row.setDirection(direction)
            row.setSpacing(9 if below else 12)
            fit_row_height(self)


def field(stack, title, hint, widget=None, *, warning="", stackable=False, separator=False):
    if stack.count() or separator:
        rule(stack)
    if stackable or isinstance(widget,ComboBox):
        host=_ChoiceRow(widget)
        stack.addWidget(host)
        row=layout(host,True,gap=12)
    else:
        row=line(stack,12)
    row.setContentsMargins(16,11,15,11)
    labels=QVBoxLayout()
    labels.setSpacing(2)
    labels.addWidget(label(title,14,True,wrap=True))
    if hint:
        labels.addWidget(caption(hint))
    if warning:
        labels.addWidget(label(warning,13,True,ink='danger',wrap=True))
    row.addLayout(labels,1)
    if widget is not None:
        i18n.bind_attr(widget, 'setAccessibleName', title)
        row.addWidget(widget)


def page(p, key, title):
    area=scroll()
    body=layout(area.widget(), margins=(22,19,22,24), gap=14)
    body.setAlignment(Qt.AlignTop)
    body.addWidget(label(title,24,True))
    p.pages[key]=area
    p.content.addWidget(area)
    return body


def _populate_combo(box, items):
    for item in items:
        label_key, value = item if isinstance(item, tuple) else (item, item)
        box.addItem(i18n.t(label_key), userData=value)
    i18n.bind_combo(box, items)


def trigger_pages(p,cfg):
    tasks=p.tasks

    def add(key, details, options, extra=None, action=None, *, dynamic=False):
        def enable():
            master=p.buttons[key]
            master.setChecked(not master.isChecked())
        def reset():
            for name, _, _ in options:
                if name in p.buttons:
                    widget=p.buttons[name]
                    with QSignalBlocker(widget):
                        widget.setChecked(DEFAULTS[name])
            if key=='auto_combat':
                with QSignalBlocker(p.combat_mode):p.combat_mode.setCurrentIndex(0)
                with QSignalBlocker(p.buttons['assume_combat']):p.buttons['assume_combat'].setChecked(False)
            if extra:
                with QSignalBlocker(extra):
                    extra.setValue(DEFAULTS[options[-1][0]])
            if key=='hotel':
                for select in p.hotel_choices.values():
                    with QSignalBlocker(select):select.setCurrentIndex(0)
                with QSignalBlocker(p.hotel_loops):
                    p.hotel_loops.setValue(DEFAULTS['hotel_loops'])
                with QSignalBlocker(p.hotel_budget):
                    p.hotel_budget.setValue(DEFAULTS['hotel_budget'])
                with QSignalBlocker(p.hotel_drops):
                    p.hotel_drops.setCurrentIndex(0)
            p.sync()
        body=tasks.detail_page(key,action or Button('go','启用任务',Icon.POWER_BUTTON,enable,36),reset)
        formbox=tasks.forms[key]
        for name, title, hint in options:
            if name=='combat_mode':
                item=p.combat_mode
                item.currentIndexChanged.connect(p.sync)
            elif key=='hotel' and name in p.hotel_choices:
                item=p.hotel_choices[name]
                item.currentIndexChanged.connect(p.sync)
            elif name=='hotel_drops':
                item=p.hotel_drops
                item.currentIndexChanged.connect(p.sync)
            elif name in ('hotel_budget','hotel_loops'):
                item=getattr(p,name)
                item.valueChanged.connect(p.sync)
            elif name in ('hold','dodge_ms','hotel_click_ms'):
                item=extra
                item.valueChanged.connect(p.sync)
            else:
                item=toggle(cfg[name],title)
                p.buttons[name]=item
                item.checkedChanged.connect(p.sync)
            field(formbox,title,hint,item)
        info=caption(i18n.translate_event(details) if dynamic else details, tr=not dynamic)
        if dynamic:
            if key == 'hotel':
                p._hotel_status_raw = details
            elif key == 'auto_combat':
                p._combat_state_raw = details
        body.addWidget(info)
        return info

    p.delay=number(0,600,cfg['dodge_ms'],25,' ms')
    p.combat_mode=ComboBox()
    p.combat_mode.setMinimumWidth(196)
    _populate_combo(p.combat_mode,[('简化模式','simple'),('自动循环（测试）','rotation'),('自动合轴（测试）','roster')])
    p.combat_mode.setCurrentIndex(max(0,p.combat_mode.findData(cfg.get('combat_mode'))))
    p.combat_state=add('auto_combat',COMBAT_HINT,[
        ('combat_mode','战斗模式','简化模式使用游戏辅助并长按普攻。自动循环按队伍切人、放技能，请先在游戏中关闭简化模式。自动合轴按四人头像分别处理，不限定编队，在「排轴」中编辑并选用出招表，同样需先关闭简化模式。'),
        ('guard','辅助化解','检测到化解提示时优先按右键，随后恢复输出。'),
        ('dodge','辅助闪避','优先按当前绑定的闪避键，随后恢复输出。'),
        ('auto_execute','自动处决（测试）','自动循环优先切回主输出，重新确认红圈 F 后按交互键。化解和闪避优先。自动合轴含 execute 时由轴控制。'),
        ('combat_replay','异常战斗快照','仅在本机内存保留最近一次异常前 5 秒、后 2 秒的战斗区域。导出诊断包时附带图片，关闭即清空。'),
        ('dodge_ms','红光闪避延时','单独识别红光、自动循环和自动合轴时生效。屏幕按键提示立即响应。')],p.delay,dynamic=True)
    skip=p.buttons['assume_combat']=CheckBox('')
    i18n.bind_attr(skip, 'setText', '跳过首次核对')
    skip.setChecked(cfg['assume_combat'])
    skip.toggled.connect(p.sync)
    field(tasks.forms['auto_combat'],'简化模式设置',
          '首次在大世界核对简化模式和五项辅助。跳过后沿用游戏设置，旅馆仍会单独核对。',skip)
    field(tasks.forms['auto_combat'],'自动循环（测试）',
          '支持 21 位角色与三套预设。核对队伍后按角色出招，侦探队可分段接力。请保留默认 1–4、E、Q 键。在「战斗复盘」查看切人耗时和首招。')
    add('talk','检测到跳过按钮、右上角快进或「剧情梗概」时自动点击并确认；遇到分支时等待。操作可能无法撤销。',[])
    add('quest','在游戏中追踪一个任务，再到「窗口采集」核对目标。开启自动战斗后，击敌任务普攻停用。',[
        ('navigate','跟随标记移动','分段调整方向，距离没有缩短时停步。'),
        ('onboarding','开局引导辅助（测试）','请同时开启「跟随追踪任务」，按当前移动设置跟随已追踪的中文或英文主线。要跳过剧情，请另开「跳过剧情」。分支、抽取、消费和账号操作需手动。不会创建或重置账号。'),
        ('quest_fight','击敌任务普攻','仅处理有未完成击敌计数的战斗。'),
        ('auto_grapple','自动钩索（测试）','开荒探索检测到钩索提示时自动按 T 键，战斗和敏感确认弹窗中自动停用。'),
        ('auto_interact','自动按 F 交互（测试）','开荒探索检测到安全采集、调查、开启或触碰提示时自动按 F 键，避开付费、删除或抽取确认。'),
        ('fast_travel','地图快速传送（测试）','打开地图并确认安全传送点时自动点击快速传送，战斗或敏感弹窗中不触发。')])
    p.hotel_delay=number(40,400,cfg['hotel_click_ms'],20,' ms')
    p.hotel_loops=number(1,99,cfg.get('hotel_loops',1),1,' 次')
    p.hotel_budget=number(0,240,cfg['hotel_budget'],60,' 点')
    from hotel_chest import DROP_PAIRS
    from hotel_setup import ROMAN,TEAMS,TIERS
    p.hotel_choices={}
    for name,options in (
            ('hotel_mode',[('完整通关','full'),('首房周常','weekly'),('四层速刷','elite')]),
            ('hotel_runs',[(f'{n} 局',n) for n in (90,1,2,3,5,10,30,60,150)]),
            ('hotel_free',[('手动领取','manual'),('领取可领档位','claim')]),
            ('hotel_card_policy',[('平衡配卡','balanced'),('极致输出','damage'),('稳健生存','safe')]),
            ('hotel_level',[('沿用当前关卡','')]+[(t.removesuffix('层级'),t) for t in TIERS]),
            ('hotel_difficulty',[('沿用当前难度',0)]+[('难度 '+s,i) for i,s in enumerate(ROMAN) if i]),
            ('hotel_team',[(s,i) for i,s in enumerate(TEAMS)])):
        box=ComboBox()
        box.setMinimumWidth(196)
        _populate_combo(box, options)
        for index,(_,value) in enumerate(options):
            if value==cfg[name]:box.setCurrentIndex(index)
        p.hotel_choices[name]=box
    p.hotel_drops=ComboBox()
    p.hotel_drops.setMinimumWidth(256)
    _populate_combo(p.hotel_drops, [('沿用游戏所选', '')] + [(pair, pair) for pair in DROP_PAIRS])
    if cfg['hotel_drops'] in DROP_PAIRS:
        p.hotel_drops.setCurrentIndex(1+list(DROP_PAIRS).index(cfg['hotel_drops']))
    p.hotel_go=control(RunIcon.PLAY,'运行任务',p.toggle_hotel,True)
    p.hotel_status=add('hotel','开启「自动战斗」后长按普攻，技能和大招由游戏简化模式释放。未开启时仅连点普攻和处理已启用的防御。房间内接手不改游戏设置。遇到无法核实的事件请手动处理。按 {hotkey} 停止。',[
        ('hotel_start','自动跑向沙漏并开战','分段靠近沙漏。开战提示持续存在时，最多补按一次交互键。'),
        ('hotel_route','自动选卡和过门（测试）','需开启自动开战。多名敌人长时间未被击败时，根据防御提示最多侧移两次。按阵容、增益和等级选卡，识别不全选中间卡。后台优先用自定义选卡键。优先普通或困难战斗，避开无限战斗。6/8 只剩事件门时进入，核对简体中文选项后只选安全免费项。补给房默认通过，可开启自动购买。终点打首领。'),
        ('hotel_card_policy','选卡策略偏好','平衡配卡兼顾主轨共鸣与礼宾卡终伤；极致输出偏向进攻与核心主轨；稳健生存偏向护盾、治疗与减伤保主控。'),
        ('hotel_free_refresh','低分选卡免费刷新（测试）','三选一最高分偏低且存在明确 0 消耗免费刷新按钮时，每轮自动免费刷新一次再选卡，绝不消耗付费货币。'),
        ('hotel_auto_shop','补给商店自动购买（测试）','需同时开启自动开战和选卡过门。核对旅馆币、商品和价格后优先买礼宾卡，每次入住最多 6 件。无法核实购买结果时暂停。'),
        ('hotel_retry_defeat','战败自动重新挑战（测试）','仅完整通关生效。连续两帧核对失败页后点击「重新挑战」，单局最多重试 2 次，绝不自动点终止并结算。'),
        ('hotel_grapple','过门时使用钩索（测试）','选定路线并确认 F 钩索提示后尝试一次，落地后重新找门。没有提示或使用其他交互键时步行。'),
        ('hotel_mode','运行模式','首房周常打完第 1 间结算。四层速刷在 5/12 精英房胜利后结算。速刷只新开客房，不领体力宝箱，功绩已满或未增长就停。'),
        ('hotel_runs','速刷最多局数','首房周常和四层速刷共用，达到局数就停。每局返回大厅复核周功绩，建议先试 1 局。'),
        ('hotel_free','每周免费报酬','仅速刷生效。可选领取功绩已达标且尚未领取的档位，领取后核对勾选状态。'),
        ('hotel_level','关卡选择','指定层级后可从大厅进入，沿用当前关卡时请先打开层级页。'),
        ('hotel_difficulty','难度选择','未解锁或无法核对时不入住。'),
        ('hotel_team','空队角色选择','保留当前关卡已有配队。四个位置全空时才用推荐搭档，指定队伍不可用时停止。'),
        ('hotel_loops','循环运行次数','手动完整通关时可从大世界或待办进入旅馆。关闭住宿激励并开启通关返回后，每次确认退房回到大世界再继续。停止或失败不续跑，队列与速刷沿用各自的次数。'),
        ('hotel_return','通关后返回大世界','完整通关时处理完宝箱后退房，未领的宝箱无法补领。速刷时达到周上限或局数上限后从大厅返回大世界。'),
        ('hotel_claim','领取住宿激励','开启后寻找途中和通关宝箱，消耗精力领奖。关闭时跳过宝箱。'),
        ('hotel_drops','通关奖励','入住前从七种掉落中选两种。中途接手无法更换。'),
        ('hotel_budget','旅馆单局体力上限','途中和通关共用，独立于历练。每份 60 点，余额不足不补充。'),
        ('hotel_double','优先双倍领取','预算和余额都够 120 点时领双倍，否则只领一份。'),
        ('hotel_click_ms','点击延迟','登记入住和续订松键后至少等待 50 ms，再按设置归还空闲鼠标。也用于普通过门点击，漏点时可调高。')],p.hotel_delay,p.hotel_go,dynamic=True)


def daily_page(p,cfg):
    from daily_vision import GROUPS,TIER,DEFAULT_NAME,DEFAULT_BUDGET,MAX_BUDGET,MAX_STAMINA,target_label,training_unit,budget_limit
    from queue_ledger import BY_BALANCE
    goal_mode='培养目标'
    tasks=p.tasks
    def combo(items,index=0):
        select=ComboBox()
        select.setMinimumWidth(181)
        _populate_combo(select, [(item, item) for item in items])
        select.setCurrentIndex(index)
        return select

    def reset():
        for option in (p.daily_launch,p.daily_rewards,p.daily_coffee,p.daily_food,p.daily_double):
            option.setChecked(True)
        p.daily_estate.setChecked(False)
        p.daily_exit.setChecked(False)
        p.daily_auto_combat.setChecked(True)
        p.daily_spend.setChecked(False)
        p.manager_daily_budget.setChecked(False)
        p.daily_skip_review.setChecked(False)
        p.daily_replace_empty.setChecked(False)
        p.daily_group.setCurrentIndex(0)
        p.daily_name.setCurrentIndex(0)
        p.daily_tier.setCurrentIndex(0)
        p.daily_by_balance.setChecked(True)
        p.daily_reserve.setValue(0)
        p.daily_budget.setValue(DEFAULT_BUDGET)
        msg = '等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
        if hasattr(p, 'set_daily_status'):
            p.set_daily_status(msg)
        else:
            p.daily_status.setText(i18n.translate_event(msg))

    p.daily_go=control(RunIcon.PLAY,'运行任务',p.start_daily,True)
    p.daily_status=label(i18n.t('等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'),13,True,wrap=True,tr=False)
    p._daily_status_raw='等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
    content=tasks.detail_page('daily',p.daily_go,reset)
    box=tasks.forms['daily']
    from PySide6.QtWidgets import QGridLayout, QWidget
    from qfluentwidgets import CheckBox
    p.daily_fee=caption(tr=False)
    # The target editor disappears for fixed dungeons. A previous receipt
    # still blocks them, so keep its review action with the daily header.
    p.daily_review=surface('inset')
    p.daily_review.hide()
    tasks.sections['daily'][0].layout().insertWidget(0,p.daily_review)

    choices=QWidget()
    i18n.bind_attr(choices,'setAccessibleName','每日任务内容')
    grid=QGridLayout(choices)
    grid.setContentsMargins(16,11,15,11)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(6)
    grid.addWidget(label('每日任务内容',14,True),0,0,1,2)
    grid.addWidget(caption('先刷历练，再派遣、领奖。保留上次勾选。'),1,0,1,2)
    def check(title,value,index,tip,*,span=1):
        c=CheckBox('')
        # Qt otherwise treats a translated ampersand as a keyboard mnemonic.
        i18n.bind(c,lambda widget,text:widget.setText(text.replace('&','&&')),title)
        c.setChecked(value)
        i18n.bind_attr(c, 'setToolTip', tip)
        grid.addWidget(c,2+index//2,index%2,1,span)
        return c
    p.daily_launch=check('启动并进入游戏',cfg['daily_launch'],0,'开启「仅接管已运行游戏」后，只在已有客户端中进入游戏。仅在国服未绑定 UID 且核实到唯一已保存账号时，尝试一次「一键登录」。其他登录、选服和验证请手动完成。')
    p.daily_spend=check('按预算清体力',cfg['daily_spend'],1,'记住勾选状态，按余额或固定上限刷历练，不购买或补充体力。')
    p.daily_estate=check('一键派遣',cfg['daily_estate'],2,'先领左上角地产收益，再打开右侧协助并一键派遣。进行中不召回。')
    p.daily_rewards=check('领取日常奖励',cfg['daily_rewards'],3,'历练和派遣后检查城中漫游，再领侦探行令和阶段计划')
    p.daily_telegraph=check('每日发报领银币',cfg.get('daily_telegraph',False),4,'自动进入每日发报页填版提交领取免费银币，不消耗付费货币。')
    p.daily_gift=check('同谋红心赠礼',cfg.get('daily_gift',False),5,'自动识别红心/喜欢标记的库存礼物赠送给同谋，绝不购买礼物。')
    p.manager_daily_budget=check('管家沿用助手体力设置',cfg['manager_daily_budget'],6,
        '仅管家单次每日任务生效。未传预算时沿用助手的历练体力设置。显式 --budget 优先，包括 0。不会开启咖啡或消耗品。',span=2)
    p.daily_skip_review=check('库存待核对时只做免费日常',cfg.get('daily_skip_review',False),8,
        '保留待核对的账单和库存，跳过历练、咖啡、消耗品与赠礼。关闭时，显式预算和付费计划等待核对，管家默认任务沿用原处理。',span=2)
    p.daily_replace_empty=check('自动重建空的每日队列',cfg.get('daily_replace_empty',False),10,
        '管家或计划启动单次每日时，按当前设置重建没有进度和扣费的旧每日。已开账的预算、未决扣费、已完成步骤和多任务队列保留。',span=2)
    box.addWidget(choices)
    content.addWidget(p.daily_fee)
    targets=surface('inset')
    content.addWidget(targets)
    box=layout(targets)
    manual=QWidget()
    box.addWidget(manual)
    manual_box=layout(manual)
    last=cfg.get('daily_name',DEFAULT_NAME)
    if not any(last in names for names in GROUPS.values()):last=DEFAULT_NAME
    p.daily_group=combo((*GROUPS,goal_mode))
    p.daily_group.setMinimumWidth(204)
    field(manual_box,'刷什么','选择固定副本分类或培养目标。',p.daily_group)
    fixed=QWidget()
    manual_box.addWidget(fixed)
    fixed_box=layout(fixed)
    p.daily_name=ComboBox()
    p.daily_name.setMinimumWidth(204)
    field(fixed_box,'目标副本','勾选「按预算清体力」后才会刷本。',p.daily_name,
          separator=True,warning='首次请手动跑到副本入口，解锁传送点后才能快速移动。')
    p.training_holder=layout(None,gap=8)
    manual_box.addLayout(p.training_holder)
    fallback=QWidget()
    manual_box.addWidget(fallback)
    p.daily_fallback=ComboBox()
    p.daily_fallback.setMinimumWidth(204)
    _populate_combo(p.daily_fallback,[(target_label(name),name) for names in GROUPS.values() for name in names])
    field(layout(fallback),'补刷副本','手动目标完成后，剩余体力按所选副本执行。',p.daily_fallback)
    p.daily_coffee=toggle(cfg['daily_coffee'],'峰值营业补活跃')
    from affairs import ACTIVITY_CAP
    field(box,'用咖啡工坊补活跃',f'活跃不足 100、精力消耗不足 150 且空闲行程任务未完成时，做一局峰值营业，消耗 10 至 {ACTIVITY_CAP} 点空闲行程。未解锁时跳过。',p.daily_coffee)
    p.daily_food=toggle(cfg['daily_food'],'使用绿色消耗品')
    field(box,'使用绿色消耗品补活跃','活跃不足 100、精力消耗不足 150 且任务为 0/1 时，使用库存最多的绿色消耗品 1 个。',p.daily_food)
    p.daily_extra_rewards=toggle(cfg.get('daily_extra_rewards',False),'领奖补全包')
    field(box,'日常领奖补全包','额外检查邮件一键领取、声望/成就/探索领奖，以及活动签到（开幕签到 / 十四日推演）。绝不触碰充值或破幕。',p.daily_extra_rewards)
    p.daily_exit=toggle(False,'完成后退出')
    field(box,'完成后退出','本次任务完成后关闭游戏、白银之城启动器及相关进程，再退出助手。',p.daily_exit)
    area=card(content)
    area.addWidget(label('历练副本',16,True))
    p.daily_auto_combat=toggle(cfg['daily_auto_combat'],'历练自动战斗')
    form(area,Icon.GAME,'历练自动战斗','跟随「窗口采集 → 后台运行」。关闭此项后由你战斗，结束后助手继续领奖。',p.daily_auto_combat)
    p.daily_tier=combo(TIER,cfg['daily_tier'] if cfg['daily_tier'] in range(7) else 0)
    p.daily_budget=number(30,MAX_BUDGET,cfg['daily_budget'],30,' 点')
    p.daily_budget_preference=p.daily_budget.value()
    p.daily_by_balance=toggle(cfg['daily_by_balance'],'按余额刷')
    p.daily_reserve=number(0,MAX_STAMINA,cfg['daily_reserve'],1,' 点')
    p.daily_double=toggle(cfg['daily_double'],'优先双倍')
    form(area,Icon.GAME,'难度','未解锁时停止。',p.daily_tier)
    form(area,Icon.SETTING,'按余额刷','不够一份时结束。关闭后使用固定上限。',p.daily_by_balance)
    reserve_row,cap_row=QWidget(),QWidget()
    area.addWidget(reserve_row)
    area.addWidget(cap_row)
    form(layout(reserve_row),Icon.SETTING,'历练保留体力','默认保留 0 点，不购买或补充体力。',p.daily_reserve)
    form(layout(cap_row),Icon.SETTING,'本次体力上限','按余额自动刷整份，不购买或补充体力。',p.daily_budget)
    form(area,Icon.ADD,'优先领双倍','最后只够一份时改领单倍。',p.daily_double)
    area.addWidget(caption('手动启动历练时沿用「自动战斗」的战斗模式、化解和闪避设置。队列和管家不使用测试循环。'))
    p.daily_options=(p.daily_launch,p.daily_estate,p.daily_rewards,p.daily_spend,p.manager_daily_budget,p.daily_coffee,p.daily_food,
                     p.daily_extra_rewards,p.daily_telegraph,p.daily_gift,p.daily_skip_review,p.daily_replace_empty,
                     p.daily_group,p.daily_name,p.daily_fallback,p.daily_tier,p.daily_budget,p.daily_by_balance,p.daily_reserve,
                     p.daily_double,p.daily_auto_combat,p.daily_exit)

    def summary(*_,persist=True):
        group=p.daily_fixed_group
        name=p.daily_name.currentText()
        unit=training_unit(group)
        budget=p.daily_limit()
        reserve_row.setVisible(p.daily_by_balance.isChecked())
        cap_row.setVisible(not p.daily_by_balance.isChecked())
        balance=i18n.t('按余额刷，保留体力 {reserve} 点',reserve=p.daily_reserve.value())
        if p.daily_spend.isChecked():
            goals=getattr(getattr(p,'suite',None),'run_goals',None)
            if goals and goals.needs_recheck:
                text=i18n.t('核对前跳过历练，原体力设置保留。')
            elif goals and goals.enabled:
                text=i18n.translate_event(goals.preview(budget,(group,p.daily_name.currentData())))+' · '+p.daily_tier.currentText()
                if budget==BY_BALANCE:text+=' · '+balance
                unit=30
            elif budget==BY_BALANCE:
                text=' · '.join((i18n.t(group),name,p.daily_tier.currentText(),i18n.t('每份 {unit} 点',unit=unit),balance))
            else:
                text=i18n.t('{group}  /  {name}  /  {tier}    ·    每份 {unit} 点，按余额最多刷 {budget} 点',
                            group=i18n.t(group),name=name,tier=p.daily_tier.currentText(),unit=unit,budget=budget)
            if not (goals and goals.needs_recheck):
                text+='  ·  '+i18n.t('自动战斗' if p.daily_auto_combat.isChecked() else '手动战斗')
                if budget!=BY_BALANCE and budget%unit:text+=i18n.t('，请输入 {unit} 的倍数',unit=unit)
        else:text=i18n.t('已关闭「按预算清体力」，手动启动时跳过历练')
        rewards=p.daily_rewards.isChecked()
        if rewards and p.daily_coffee.isChecked():text+='  ·  '+i18n.t('空闲行程最多 {cap} 点',cap=ACTIVITY_CAP)
        if rewards and p.daily_food.isChecked():text+='  ·  '+i18n.t('绿色消耗品最多 1 个')
        for switch in (p.daily_coffee,p.daily_food):switch.setEnabled(rewards and not p.entering)
        if p.daily_exit.isChecked():text+='  ·  '+i18n.t('完成后退出游戏、启动器和助手')
        if p.manager_daily_budget.isChecked():p.manager_budget_reset=False
        if problem:=p.manager_budget_problem():text+='\n'+i18n.t(problem)
        elif p.manager_daily_budget.isChecked() and budget==BY_BALANCE:
            text+='\n'+i18n.t('管家未指定预算时，沿用助手的余额和保留体力设置。')
        elif p.manager_daily_budget.isChecked():
            text+='\n'+i18n.t('管家未指定预算时，沿用助手设置，历练上限 {budget} 点',budget=budget)
        else:text+='\n'+i18n.t('管家未指定预算时，历练预算为 0 点')
        area.parentWidget().setVisible(p.daily_spend.isChecked())
        p.daily_fee.setText(text)
        if persist and hasattr(p,'theme_selector'):
            tasks.refresh()
            p.save_config()

    def set_target(target):
        # The selector also contains a planning mode, never pass that value
        # to OCR, account profiles, or the fixed dungeon saved in settings.
        group=next(group for group,names in GROUPS.items() if target in names)
        p.daily_fixed_group=group
        names=GROUPS[group]
        with QSignalBlocker(p.daily_name):
            p.daily_name.clear()
            for name in names:
                p.daily_name.addItem(i18n.t(target_label(name)),userData=name)
            p.daily_name.setCurrentIndex(names.index(target))
        i18n.bind_combo_map(p.daily_name, {name: target_label(name) for name in names})
        with QSignalBlocker(p.daily_fallback):
            p.daily_fallback.setCurrentIndex(p.daily_fallback.findData(target))

    def change_group(*_):
        group=p.daily_group.currentData()
        goals=p.suite.goals
        if not goals.select_mode(group==goal_mode):
            training_preview()
            return
        if group in GROUPS and group!=p.daily_fixed_group:set_target(GROUPS[group][0])
        training_preview(persist=True)

    def change_name(*_):
        with QSignalBlocker(p.daily_fallback):
            p.daily_fallback.setCurrentIndex(p.daily_fallback.findData(p.daily_name.currentData()))
        summary()

    def change_fallback(*_):
        set_target(p.daily_fallback.currentData())
        training_preview(persist=True)

    def training_preview(persist=False):
        group=p.daily_fixed_group
        suite=getattr(p,'suite',None)
        goals=getattr(suite,'goals',None)
        mixed=bool(goals and goals.enabled)
        with QSignalBlocker(p.daily_group):
            p.daily_group.setCurrentIndex(p.daily_group.findData(goal_mode if mixed else group))
        fixed.setVisible(not mixed)
        fallback.setVisible(mixed and not goals.game_goals)
        if goals:
            goals.page.setVisible(mixed)
            goals.refresh_review()
        # A rotation applies the verified UID's goals, even when the main
        # editor displays another account's cultivation preferences.
        active=getattr(suite,'run_goals',None) or goals
        mixed_budget=bool(active and active.enabled)
        unit=30 if mixed_budget else training_unit(group)
        # A 60-point dungeon can use only 180 of a 210-point cap. Switching
        # categories must not turn that rounding into a user preference.
        with QSignalBlocker(p.daily_budget):
            p.daily_budget.setRange(unit,MAX_BUDGET if mixed_budget else budget_limit(group))
            p.daily_budget.setSingleStep(unit)
            p.daily_budget.setValue(max(unit,p.daily_budget_preference//unit*unit))
        summary(persist=persist)
    def edit_budget(value):
        p.daily_budget_preference=value
        summary()
    p.set_daily_target=set_target
    p.fixed_daily_target=lambda:(p.daily_fixed_group,p.daily_name.currentData())
    set_target(last)
    p.daily_group.currentIndexChanged.connect(change_group)
    p.daily_name.currentIndexChanged.connect(change_name)
    p.daily_fallback.currentIndexChanged.connect(change_fallback)
    p.daily_tier.currentIndexChanged.connect(summary)
    p.daily_budget.valueChanged.connect(edit_budget)
    p.daily_reserve.valueChanged.connect(summary)
    p.daily_by_balance.checkedChanged.connect(summary)
    for option in (p.daily_spend,p.manager_daily_budget,p.daily_rewards,p.daily_launch,p.daily_estate,
                   p.daily_telegraph,p.daily_gift,p.daily_skip_review,p.daily_replace_empty):
        option.toggled.connect(summary)
    for option in (p.daily_auto_combat,p.daily_coffee,p.daily_food,p.daily_extra_rewards,
                   p.daily_double,p.daily_exit):
        option.checkedChanged.connect(summary)
    p.training_preview=training_preview
    training_preview()

    content.addWidget(caption('可从小月卡、历练、派遣或奖励页接手。接手当前历练时，单份费用相符才按预算领取，下一局刷所选副本。只开「启动并进入游戏」时，回到大世界后结束。'))


def manual_pages(p,cfg):
    daily_page(p,cfg)
    tasks=p.tasks
    def reset_vine():
        p.vine_mode.setCurrentIndex(0)
        p.vine_strategy.setCurrentIndex(p.vine_strategy.findData(DEFAULT_STRATEGY))
        p.vine_claim.setChecked(False)
        p.vine_speed_2x.setChecked(False)
        p.vine_all_roles.setChecked(False)
        p.vine_rounds.setValue(1)
        for w in (p.vine_enter,p.vine_retry):
            w.setChecked(True)
        msg = '等待开始  ·  {hotkey} 停止'
        if hasattr(p, 'set_vine_status'):
            p.set_vine_status(msg)
        else:
            p.vine_status.setText(i18n.translate_event(msg))
    p.vine_go=control(RunIcon.PLAY,'自动闯关',lambda:p.start_vine(False),True)
    content=tasks.detail_page('vine',p.vine_go,reset_vine)
    box=tasks.forms['vine']
    p.vine_enter=toggle(cfg['vine_auto_enter'],'自动进入牌桌')
    field(box,'自动进入牌桌','从大世界打开城中动向，经万能事务传送，走近牌桌后按交互键。',p.vine_enter)
    p.vine_enter.checkedChanged.connect(p.save_config)
    p.vine_mode=ComboBox()
    _populate_combo(p.vine_mode, [('重复当前关卡', 'repeat'), ('逐关挑战 · 自动换角色', 'advance')])
    p.vine_mode.setMinimumWidth(204)
    field(box,'挑战模式','可中途接手。重复当前关卡：反复挑战当前角色的当前关卡，不自动换角色；逐关挑战自动往下一难度继续，当前角色 3/3 后自动切下一个角色。',p.vine_mode)
    p.vine_strategy=ComboBox()
    _populate_combo(p.vine_strategy, [(title, strategy) for strategy, title in PLAY_STRATEGIES.items()])
    strategy=saved_strategy(cfg.get('vine_strategy'))
    if strategy not in PLAY_STRATEGIES:strategy=DEFAULT_STRATEGY
    p.vine_strategy.setCurrentIndex(p.vine_strategy.findData(strategy))
    p.vine_strategy.setMinimumWidth(204)
    field(box,'打牌策略','默认用智能精算优先过关。高分稳过争取目标分的 120%。孤行成长流买到「孤行之冠」后尝试五张散证。',p.vine_strategy)
    p.vine_strategy.currentIndexChanged.connect(p.save_config)
    p.vine_rounds=number(0,VinePlan.MAX_ROUNDS,1)
    field(box,'开局次数',f'仅在不领奖时生效，0 表示最多 {VinePlan.MAX_ROUNDS} 局。',p.vine_rounds)
    p.vine_retry=toggle(True,'失败后自动重试')
    field(box,'失败后自动重试','失败后继续挑战原关卡。关闭后首败即停。',p.vine_retry)
    p.vine_speed_2x=toggle(cfg.get('vine_speed_2x',False),'两倍速出牌')
    field(box,'两倍速出牌','检测到 1.0x 时尝试切换，确认 2.0x 后才缩短出牌等待时间。',p.vine_speed_2x)
    p.vine_speed_2x.checkedChanged.connect(p.save_config)
    p.vine_all_roles=toggle(cfg.get('vine_all_roles',False),'多角色连续推图')
    field(box,'多角色连续推图','按角色页显示的总关数逐关推进，当前角色打满后切换到下一位。核对完 6 位角色才判定全通。',p.vine_all_roles)
    p.vine_all_roles.checkedChanged.connect(p.save_config)
    p.vine_claim=toggle(False,'领取奖励')
    field(box,'领取奖励','消耗空闲行程，每份 5 点。按余额自动调整倍数，不足一份时停止。',p.vine_claim)
    p.vine_fee=caption(tr=False)
    content.addWidget(p.vine_fee)
    reminder=label('若多次失败，请前往「内幕交换」购买道具。',13,ink='danger',wrap=True)
    reminder_font=reminder.font()
    reminder_font.setBold(True)
    reminder_font.setUnderline(True)
    reminder.setFont(reminder_font)
    content.addWidget(reminder)
    p.vine_claim.checkedChanged.connect(p.vine_hint)
    p.vine_claim.checkedChanged.connect(lambda:tasks.refresh())
    p.vine_mode.currentIndexChanged.connect(p.vine_hint)
    p.vine_retry.checkedChanged.connect(p.vine_hint)
    p.vine_speed_2x.checkedChanged.connect(p.vine_hint)
    p.vine_all_roles.checkedChanged.connect(p.vine_hint)
    p.vine_rounds.valueChanged.connect(p.vine_hint)
    p.vine_hint()
    row=line(content)
    p.vine_status=caption(i18n.t('等待开始  ·  {hotkey} 停止'),tr=False)
    p._vine_status_raw='等待开始  ·  {hotkey} 停止'
    row.addWidget(p.vine_status,1)
    p.vine_tip=control(Icon.VIEW,'只看建议',lambda:p.start_vine(True))
    row.addWidget(p.vine_tip)
    p.vine_options=(p.vine_enter,p.vine_mode,p.vine_strategy,p.vine_retry,p.vine_speed_2x,p.vine_all_roles,p.vine_rounds,p.vine_claim,p.vine_tip)

    def reset_coffee():
        p.cafe_claim.setChecked(False)
        p.cafe_entry_restore.setChecked(False)
        p.cafe_first_clear.setChecked(False)
        p.cafe_quick_finish.setChecked(False)
        p.cafe_quick_orders.setCurrentIndex(0)
        p.cafe_mode.setCurrentIndex(0)
        p.cafe_reserve.setValue(0)
    p.brew=control(RunIcon.PLAY,'开始制作',p.toggle_coffee,True)
    p.fee_hint=caption(tr=False)
    tasks.detail_page('coffee',p.brew,reset_coffee,hint=p.fee_hint)
    box=tasks.forms['coffee']
    p.cafe_claim=toggle(False,'领取奖励')
    field(box,'领取奖励','记住上次选择。开启后消耗空闲行程领取银币，关闭时不消耗。',p.cafe_claim)
    p.cafe_mode=ComboBox()
    _populate_combo(p.cafe_mode, [('日常营业', 'daily'), ('峰值营业', 'peak')])
    p.cafe_mode.setMinimumWidth(204)
    field(box,'营业模式','常规模式可接手当前局或待领奖页，下一局按所选模式开局。',p.cafe_mode)
    p.cafe_first_clear=toggle(cfg.get('cafe_first_clear',False),'自动推进首通')
    field(box,'自动推进首通','单独启动日常营业时，从当前进度打到第 7 关。不补星，暂停快速结算。每关失败最多重试 2 次。',p.cafe_first_clear)
    p.cafe_first_clear.checkedChanged.connect(p.save_config)
    p.cafe_reserve=number(0,2**31-1,0,1,' 点')  # QSpinBox native integer range
    field(box,'保留体力','按游戏显示的空闲行程余额领取，支持不同上限。设为 0 时尽量用完。',p.cafe_reserve)
    p.cafe_quick_finish=toggle(cfg['cafe_quick_finish'],'快速结算')
    field(box,'快速结算（测试）','仅限日常新开局。第五关核实 3 单、末关核实 5 单即退出，无需达到目标分数。按领奖设置处理，不保证三星。',p.cafe_quick_finish)
    p.cafe_quick_orders=ComboBox()
    _populate_combo(p.cafe_quick_orders,[('5 单 · 理论与实践',5),('3 单 · 大胆的新尝试',3)])
    p.cafe_quick_orders.setMinimumWidth(204)
    p.cafe_quick_orders.setCurrentIndex(max(0,p.cafe_quick_orders.findData(cfg.get('cafe_quick_orders',5))))
    field(box,'快速结算关卡','3 单仅用于单独启动咖啡工坊。计划队列和每日补活跃沿用原关卡。',p.cafe_quick_orders)
    p.cafe_quick_finish.checkedChanged.connect(p.save_config)
    p.cafe_quick_orders.currentIndexChanged.connect(p.save_config)
    p.cafe_entry_restore=toggle(cfg['cafe_entry_restore'],'后台补点后归位')
    field(box,'后台补点后归位','入口、制作或续局漏点时，等鼠标空闲后补点归位。领奖除外。',p.cafe_entry_restore)
    p.cafe_entry_restore.checkedChanged.connect(p.save_config)
    p.cafe_claim.checkedChanged.connect(p.cafe_hint)
    p.cafe_first_clear.checkedChanged.connect(p.cafe_hint)
    p.cafe_quick_finish.checkedChanged.connect(p.cafe_hint)
    p.cafe_quick_orders.currentIndexChanged.connect(p.cafe_hint)
    p.cafe_claim.checkedChanged.connect(lambda:tasks.refresh())
    p.cafe_first_clear.checkedChanged.connect(lambda:tasks.refresh())
    p.cafe_mode.currentIndexChanged.connect(lambda:tasks.refresh())
    p.cafe_mode.currentIndexChanged.connect(p.cafe_hint)
    p.cafe_reserve.valueChanged.connect(p.cafe_hint)
    p.cafe_hint()

    def reset_bounty():
        p.bounty_auto_combat.setChecked(True)
        p.bounty_exit.setChecked(False)
        msg = '等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
        if hasattr(p, 'set_bounty_status'):
            p.set_bounty_status(msg)
        else:
            p.bounty_status.setText(i18n.translate_event(msg))
    p.bounty_go=control(RunIcon.PLAY,'运行任务',p.start_bounty,True)
    content=tasks.detail_page('bounty',p.bounty_go,reset_bounty)
    box=tasks.forms['bounty']
    p.bounty_auto_combat=toggle(cfg.get('bounty_auto_combat',True),'悬赏自动战斗')
    field(box,'悬赏自动战斗','跟随「窗口采集 → 后台运行」。关闭此项后由你战斗，结束后助手继续后续步骤。',p.bounty_auto_combat)
    p.bounty_auto_combat.checkedChanged.connect(p.save_config)
    p.bounty_exit=toggle(False,'完成后退出')
    field(box,'完成后退出','仅单独运行时生效。队列完成悬赏后继续下一项，不花盎司刷新。',p.bounty_exit)
    p.bounty_status=caption(i18n.t('等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'),tr=False)
    p._bounty_status_raw='等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
    content.addWidget(p.bounty_status)
    p.bounty_options=(p.bounty_auto_combat,p.bounty_exit)

    def reset_street_hunt():
        p.street_hunt_auto_combat.setChecked(True)
        p.street_hunt_exit.setChecked(False)
        msg = '等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
        if hasattr(p, 'set_street_hunt_status'):
            p.set_street_hunt_status(msg)
        else:
            p.street_hunt_status.setText(i18n.translate_event(msg))
    p.street_hunt_go=control(RunIcon.PLAY,'运行任务',p.start_street_hunt,True)
    content=tasks.detail_page('street_hunt',p.street_hunt_go,reset_street_hunt)
    box=tasks.forms['street_hunt']
    p.street_hunt_auto_combat=toggle(cfg.get('street_hunt_auto_combat',True),'街头狩猎自动战斗')
    field(box,'街头狩猎自动战斗','跟随「窗口采集 → 后台运行」。关闭此项后由你战斗，结束后助手继续巡检。',p.street_hunt_auto_combat)
    p.street_hunt_auto_combat.checkedChanged.connect(p.save_config)
    p.street_hunt_exit=toggle(False,'完成后退出')
    field(box,'完成后退出','本次任务完成后关闭游戏、白银之城启动器及相关进程，再退出助手。',p.street_hunt_exit)
    p.street_hunt_status=caption(i18n.t('等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'),tr=False)
    p._street_hunt_status_raw='等待开始  ·  跟随「后台运行」设置，{hotkey} 停止'
    content.addWidget(p.street_hunt_status)
    p.street_hunt_options=(p.street_hunt_auto_combat,p.street_hunt_exit)

def capture(p,cfg):
    stack=page(p,'capture','窗口采集')
    bar=card(stack)
    p.probe_button=control(Icon.CAMERA,'仅识别一次',p.probe,True)
    form(bar,Icon.GAME,'白银之城','建议 16∶9。16∶10 或超宽窗口如有偏差，请切回 16∶9。最小化时暂停采集。',p.probe_button)
    p.capture_strip=strip=line(stack)
    preview=card(strip)
    p.pic=QLabel()
    i18n.bind_attr(p.pic, 'setText', '点击「仅识别一次」查看游戏画面')
    p.pic.setAlignment(Qt.AlignCenter)
    p.pic.setFixedSize(480,270)
    p.pic.setObjectName('capturePreview')
    p.pic.setProperty('preview', True)
    preview.addWidget(p.pic,0,Qt.AlignCenter)
    preview.addWidget(caption('左下角 UID 已打码并标注「UID 已隐藏」；只影响预览，不影响识别。'))
    p.status=caption(i18n.t('已暂停  ·  不发送按键'),tr=False)
    p._status_raw='已暂停  ·  不发送按键'
    p.status.setMaximumWidth(480)
    preview.addWidget(p.status)
    side=card(strip)
    side.parentWidget().setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
    background=toggle(cfg['background'],'后台运行')
    p.buttons['background']=background
    background.checkedChanged.connect(p.sync)
    form(side,Icon.VIDEO,'后台运行',widget=background)
    side.addWidget(caption('切出游戏后，各项任务继续向游戏窗口发送消息。请勿最小化游戏。点击顶部窗口栏可关闭鼠标同步。游戏可能忽略后台输入。'))
    p.ocr_result=caption(tr=False)
    p.ocr_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
    p.ocr_result.setAttribute(Qt.WA_TransparentForMouseEvents,False)
    p.ocr_result.hide()
    stack.addWidget(p.ocr_result)
    rule(side)
    side.addWidget(label('当前任务',14,True))
    p.goal=caption(tr=False)
    side.addWidget(p.goal)
    p.capture_health=caption()
    side.addWidget(p.capture_health)
    side.addStretch()
    side.addWidget(control(Icon.HISTORY,'查看日志',lambda:p.switchTo(p.pages['logs'])))
    side.addWidget(control(Icon.SETTING,'任务设置',lambda:p.switchTo(p.pages['tasks'])))


def logs(p):
    stack=page(p,'logs','日志')
    p.task_state=caption(tr=False)
    stack.addWidget(p.task_state)
    p.log_health=caption()
    health_line=line(stack)
    health_line.addWidget(p.log_health,1)
    def review():
        from combat_review import show_review
        show_review(p,p.worker.journal)
    health_line.addWidget(control(Icon.HISTORY,'战斗复盘',review))
    def refresh_health():
        state=p.worker.health.snapshot()
        bg=state['background']
        if not p.worker.live:
            text=i18n.t('战斗监测 · 已暂停')
        elif bg is None:
            text=i18n.t('战斗监测')+' · '+i18n.translate_event(state['attack'])
        else:
            text=(i18n.t('后台' if bg else '前台')+' · '+i18n.translate_event(state['attack'])+
                  ' · '+i18n.t('防御')+' '+i18n.translate_event(state['defense']))
        count=p.worker.clips.count()
        if count:text+=i18n.t(' · 已缓存 {count} 张异常快照',count=count)
        for widget in (p.capture_health,p.log_health):
            if widget.text()!=text:widget.setText(text)
    p.health_timer=QTimer(p)
    i18n.on_change(refresh_health)
    p.health_timer.timeout.connect(refresh_health)
    p.health_timer.start(250)
    refresh_health()
    for name,attr in [('运行记录','events'),('万能事务记录','cafe_log')]:
        box=card(stack)
        entries=ListWidget()
        entries.setMinimumHeight(178)
        entries.setWordWrap(True)
        heading,row=split_row(box,14)
        heading.addWidget(Glyph(Icon.HISTORY,'manual',19))
        heading.addWidget(label(name,14,True))
        heading.addStretch()
        amount=number(1,100,20)
        # The Fluent spin box reserves space for two buttons inside the edit.
        amount.setMinimumWidth(max(126,amount.minimumSizeHint().width()))
        heading.addWidget(amount)
        i18n.bind_attr(amount, 'setToolTip', '复制最近多少条记录，1-100')
        i18n.bind_attr(amount, 'setAccessibleName', name+' · 复制条数')
        copy=Button('secondary','复制图片',Icon.COPY,
                    lambda checked=False,src=entries,n=amount:copy_log_image(p,src,n.value()),32)
        i18n.bind_attr(copy, 'setToolTip', '把最近记录渲染成图片放进剪贴板，字号 14')
        i18n.bind_attr(copy, 'setAccessibleName', name+' · 复制图片')
        export=Button('secondary','导出诊断包',Icon.DOWNLOAD,lambda checked=False:export_diagnostics(p),32)
        i18n.bind_attr(export, 'setToolTip', '等同于「开发 · 诊断」的导出诊断包')
        i18n.bind_attr(export, 'setAccessibleName', name+' · 导出诊断包')
        row.addWidget(copy)
        row.addWidget(export)
        row.addWidget(control(Icon.BROOM,'清空',entries.clear))
        box.addWidget(entries,1)
        stack.setStretchFactor(box.parentWidget(),1)
        setattr(p,attr,entries)


def log_image(rows,size=14):
    """Render log lines as a flat image so they can be pasted elsewhere."""
    lines=[str(row) for row in rows]
    face=QFont('Microsoft YaHei UI')
    face.setPixelSize(size)
    metrics=QFontMetrics(face)
    padding=16
    width=max([metrics.horizontalAdvance(line) for line in lines] or [240])+padding*2
    width=min(max(width,240),2000)
    height=metrics.height()*len(lines)+padding*2
    picture=QPixmap(width,height)
    picture.fill(QColor('#ffffff'))
    painter=QPainter(picture)
    painter.setFont(face)
    painter.setPen(QColor('#1a1a1a'))
    y=padding+metrics.ascent()
    for line in lines:
        painter.drawText(padding,y,metrics.elidedText(line,Qt.ElideRight,width-padding*2))
        y+=metrics.height()
    painter.end()
    return picture


def _tell(p,message):
    note=getattr(p,'note',None)
    if callable(note):note(message)


def copy_log_image(p,widget,count):
    rows=_log_rows(widget,count)
    if not rows:
        _tell(p,'没有可复制的日志')
        return
    QApplication.clipboard().setPixmap(log_image(rows))
    _tell(p,f'已复制最近 {len(rows)} 条日志到剪贴板')


def _log_rows(widget,count):
    if widget is None:
        return []
    try:
        total=min(widget.count(),count)
        return [widget.item(i).text() for i in range(total)]
    except Exception:
        return []


def export_diagnostics(p):
    tools=getattr(getattr(p,'suite',None),'tools',None)
    if tools is None:
        _tell(p,'诊断工具尚未就绪')
        return
    tools.export_diagnostics()


def settings(p,cfg):
    from preferences_ui import build_settings
    build_settings(p,cfg)
    from about_ui import build_about
    build_about(p,'标准版',VERSION,RELEASES)


def setup(p,cfg):
    setTheme(THEMES[cfg['theme']],save=False)
    setThemeColor('#0078d4',save=False)
    p.glass_enabled=cfg.get('liquid_glass', True) is True
    p.build_shell()
    p.versions=label(i18n.t('标准版' if not p.session else p.session)+'  '+i18n.t(VERSION),12,ink='chip',tr=False)
    p.titleBar.hBoxLayout.insertSpacing(5,8)
    p.titleBar.hBoxLayout.insertWidget(6,p.versions,0,Qt.AlignVCenter)
    p.tasks=Tasks(p,cfg)
    p.pages['tasks']=p.tasks
    p.content.addWidget(p.tasks)
    manual_pages(p,cfg)
    trigger_pages(p,cfg)
    p.tasks.filter('all')
    capture(p,cfg)
    logs(p)
    settings(p,cfg)
    from automation_ui import Suite
    p.suite=Suite(p)
    p.training_preview()
    p.build_navigation(p.suite.links)
    p.recolor()
