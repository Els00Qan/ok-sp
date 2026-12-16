"""OK-SP task views and local tools for the Standard edition."""
import json
import os
from pathlib import Path

import psutil
from update_ui import VERSION, RELEASES
from actions import DEFAULTS
from race_vision import COURSES
from PySide6.QtCore import Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout
from qfluentwidgets import (FluentIcon as Icon, ComboBox, SpinBox, ListWidget,
                            Theme, setTheme, setThemeColor)
from panel_kit import (Button, Glyph, label, caption, layout, surface, scroll, toggle, rule)
from task_view import Tasks

ROOT = Path(__file__).resolve().parent
THEMES = {'dark':Theme.DARK, 'light':Theme.LIGHT, 'system':Theme.AUTO}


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
    item.setFixedWidth(174 if suffix==' ms' else 142)
    item.setSuffix(suffix)
    return item


def field(stack, title, hint, widget=None):
    if stack.count():
        rule(stack)
    row=line(stack,12)
    row.setContentsMargins(16,11,15,11)
    labels=QVBoxLayout()
    labels.setSpacing(2)
    labels.addWidget(label(title,14,True,wrap=True))
    if hint:
        labels.addWidget(caption(hint))
    row.addLayout(labels,1)
    if widget is not None:
        widget.setAccessibleName(title)
        row.addWidget(widget)


def page(p, key, title):
    area=scroll()
    body=layout(area.widget(), margins=(22,19,22,24), gap=14)
    body.setAlignment(Qt.AlignTop)
    body.addWidget(label(title,24,True))
    p.pages[key]=area
    p.content.addWidget(area)
    return body


def trigger_pages(p,cfg):
    tasks=p.tasks

    def add(key, details, options, extra=None):
        master=p.buttons[key]
        def enable():
            master.setChecked(not master.isChecked())
        def reset():
            for name, _, _ in options:
                if name in p.buttons:
                    widget=p.buttons[name]
                    with QSignalBlocker(widget):
                        widget.setChecked(DEFAULTS[name])
            if extra:
                with QSignalBlocker(extra):
                    extra.setValue(DEFAULTS[options[-1][0]])
            p.sync()
        body=tasks.detail_page(key,Button('go','启用任务',Icon.POWER_BUTTON,enable,36),reset)
        formbox=tasks.forms[key]
        for name, title, hint in options:
            if name in ('hold','dodge_ms','hotel_click_ms'):
                item=extra
                item.valueChanged.connect(p.sync)
            else:
                item=toggle(cfg[name],title)
                p.buttons[name]=item
                item.checkedChanged.connect(p.choose_combat_background if name=='combat_background' else p.sync)
            field(formbox,title,hint,item)
        info=caption(details)
        body.addWidget(info)
        return info

    p.delay=number(0,600,cfg['dodge_ms'],25,' ms')
    p.combat_state=add('auto_combat',
        '在前台检查简化模式，进入战斗后长按普攻。最小化暂停，F8 停止。游戏设置会保留。',[
        ('combat_background','允许后台自动战斗','默认关闭。需先打开「窗口采集 → 后台运行」。确认风险后仅本次有效，也适用于历练战斗。'),
        ('guard','黄光自动化解','识别黄光后松开普攻，短按右键。'),
        ('dodge','红光自动闪避','识别红光后松开普攻，短按 Shift。'),
        ('dodge_ms','闪避延时','太早就调大，太晚就调小。')],p.delay)
    field(tasks.forms['auto_combat'],'游戏内简化模式',
          '启用任务会检查游戏设置，关闭辅助化解，开启进攻辅助、自动处决、大招和切人。上面的化解和闪避可独立使用。')
    add('talk','推进对话和跳过剧情可独立启用。跳过剧情会确认弹窗，操作可能无法撤销。',[
        ('skip','跳过剧情','检测到跳过按钮时自动点击并确认。')])
    add('quest','在游戏中追踪一个任务，再到「窗口采集」核对目标。开启自动战斗后，击敌任务普攻停用。',[
        ('navigate','跟随标记移动','分段调整方向，距离没有缩短时停步。'),
        ('quest_fight','击敌任务普攻','仅处理有未完成击敌计数的战斗。')])
    p.hotel_delay=number(40,400,cfg['hotel_click_ms'],20,' ms')
    add('hotel','请先在大世界开启自动战斗，等助手确认辅助化解已关闭。进入选角页或旅馆房间后按 F8 启动，切出暂停。商店、事件及结算由你操作。',[
        ('hotel_start','自动跑向沙漏并开战','对准蓝色或红色沙漏，分段靠近。确认「F 开启战斗」后按一次 F。'),
        ('hotel_route','推荐编队和自动过门（测试）','需开启上方开战选项。应用首个可用推荐，三选一默认选首张，优先普通战斗门。'),
        ('hotel_click_ms','点击延迟','编队和选卡后最少等待的时间。仍会核对两帧画面，漏点时可调高。')],p.hotel_delay)


def daily_page(p,cfg):
    from daily_vision import GROUPS,TIER,DEFAULT_NAME
    tasks=p.tasks
    def combo(items,index=0):
        select=ComboBox()
        select.setFixedWidth(181)
        select.addItems(list(items))
        select.setCurrentIndex(index)
        return select

    def reset():
        for option in (p.daily_launch,p.daily_events,p.daily_stages,p.daily_gifts,p.daily_pass,p.daily_double):
            option.setChecked(True)
        p.daily_estate.setChecked(False)
        p.daily_auto_combat.setChecked(True)
        p.daily_spend.setChecked(False)
        p.daily_group.setCurrentIndex(0)
        p.daily_name.setCurrentIndex(0)
        p.daily_tier.setCurrentIndex(0)
        p.daily_budget.setValue(60)
        p.daily_status.setText('等待开始  ·  前台运行，F8 停止')

    p.daily_go=control(Icon.PLAY_SOLID,'开始一条龙',p.start_daily,True)
    content=tasks.detail_page('daily',p.daily_go,reset)
    box=tasks.forms['daily']
    p.daily_status=label('等待开始  ·  前台运行，F8 停止',14,True,wrap=True)
    content.insertWidget(0,p.daily_status)
    p.daily_fee=caption()
    content.insertWidget(1,p.daily_fee)

    p.daily_launch=toggle(cfg['daily_launch'],'启动并进入游戏')
    field(box,'启动并进入游戏','沿用启动器设置，遇到登录验证时提醒。',p.daily_launch)
    p.daily_estate=toggle(cfg['daily_estate'],'一键地产协助')
    field(box,'一键地产协助','领取后优先再次派遣。空闲时自动选两名可用角色协助 12 小时，进行中不召回。',p.daily_estate)
    p.daily_events=toggle(cfg['daily_events'],'领取签到奖励')
    field(box,'领取签到奖励','城中大事里的十四日推演和开幕签到。',p.daily_events)
    p.daily_stages=toggle(cfg['daily_stages'],'领取阶段计划奖励')
    field(box,'领取阶段计划奖励','只领当前页已完成的奖励。',p.daily_stages)
    p.daily_spend=toggle(False,'按预算清体力')
    field(box,'按预算清体力','F2 → 待办事项 → 第 2 页「历练」。',p.daily_spend)
    p.daily_gifts=toggle(cfg['daily_gifts'],'领取日常活跃奖励')
    field(box,'领取日常活跃奖励','检查城中漫游的 20 至 100 点奖励。',p.daily_gifts)
    p.daily_pass=toggle(cfg['daily_pass'],'领取大月卡奖励')
    field(box,'领取大月卡奖励','侦探行令先收纪事，再领行录。不会购买或解锁。',p.daily_pass)

    area=card(content)
    area.addWidget(label('历练副本',16,True))
    p.daily_auto_combat=toggle(cfg['daily_auto_combat'],'历练自动战斗')
    form(area,Icon.GAME,'历练自动战斗','后台权限沿用「自动战斗」设置。关闭此项后由你战斗，结束后助手继续领奖。',p.daily_auto_combat)
    last=cfg.get('daily_name',DEFAULT_NAME)
    idx=next((i for i,names in enumerate(GROUPS.values()) if last in names),0)
    p.daily_group=combo(GROUPS,idx)
    options=tuple(GROUPS.values())[idx]
    p.daily_name=combo(options,options.index(last) if last in options else 0)
    p.daily_tier=combo(TIER,cfg['daily_tier'] if cfg['daily_tier'] in range(7) else 0)
    p.daily_budget=number(30,240,cfg['daily_budget'],30,' 点')
    p.daily_double=toggle(cfg['daily_double'],'优先双倍')
    form(area,Icon.TILES,'分类',widget=p.daily_group)
    form(area,Icon.FLAG,'副本',widget=p.daily_name)
    form(area,Icon.GAME,'难度','未解锁时停止。',p.daily_tier)
    form(area,Icon.SETTING,'本次体力上限','余额不足时不补充体力。',p.daily_budget)
    form(area,Icon.ADD,'优先领双倍','最后只够一份时改领单倍。',p.daily_double)
    area.addWidget(caption('开启历练自动战斗后，进本前会检查简化模式、关闭辅助化解并开启四项进攻辅助。游戏设置会保留。黄光化解和红光闪避沿用「自动战斗」的配置。'))
    p.daily_options=(p.daily_launch,p.daily_estate,p.daily_events,p.daily_stages,p.daily_gifts,p.daily_pass,p.daily_spend,
                     p.daily_group,p.daily_name,p.daily_tier,p.daily_budget,p.daily_double,p.daily_auto_combat)

    def summary(*_):
        group=p.daily_group.currentText()
        name=p.daily_name.currentText()
        unit=60 if group=='重案回顾' else 30
        budget=p.daily_budget.value()
        if p.daily_spend.isChecked():
            text=f'{group}  /  {name}  /  {p.daily_tier.currentText()}    ·    每份 {unit} 点，最多 {budget} 点'
            text+='  ·  '+('自动战斗' if p.daily_auto_combat.isChecked() else '手动战斗')
            if budget%unit:text+=f'，请输入 {unit} 的倍数'
        else:text='清体力已关闭  ·  本次消耗 0 点'
        p.daily_fee.setText(text)
        if hasattr(p,'theme_selector'):
            tasks.refresh()
            p.save_config()

    def change_group(*_,initial=False):
        group=p.daily_group.currentText()
        if not initial:
            with QSignalBlocker(p.daily_name):
                p.daily_name.clear()
                p.daily_name.addItems(list(GROUPS[group]))
                p.daily_name.setCurrentIndex(0)
        unit=60 if group=='重案回顾' else 30
        p.daily_budget.setMinimum(unit)
        p.daily_budget.setSingleStep(unit)
        p.daily_budget.setValue(max(unit,p.daily_budget.value()//unit*unit))
        summary()
    p.daily_group.currentIndexChanged.connect(change_group)
    p.daily_name.currentIndexChanged.connect(summary)
    p.daily_tier.currentIndexChanged.connect(summary)
    p.daily_budget.valueChanged.connect(summary)
    p.daily_spend.checkedChanged.connect(summary)
    p.daily_auto_combat.checkedChanged.connect(summary)
    for option in (p.daily_launch,p.daily_estate,p.daily_events,p.daily_stages,p.daily_gifts,p.daily_pass,p.daily_double):
        option.checkedChanged.connect(p.save_config)
    change_group(initial=True)


def manual_pages(p,cfg):
    daily_page(p,cfg)
    tasks=p.tasks
    def reset_vine():
        p.vine_mode.setCurrentIndex(0)
        p.vine_claim.setChecked(False)
        p.vine_rounds.setValue(1)
        p.vine_budget.setValue(5)
        for w in (p.vine_retry,p.vine_shop,p.vine_cursor):
            w.setChecked(True)
        p.vine_status.setText('等待开始  ·  F8 停止')
    p.vine_go=control(Icon.PLAY_SOLID,'自动闯关',lambda:p.start_vine(False),True)
    content=tasks.detail_page('vine',p.vine_go,reset_vine)
    box=tasks.forms['vine']
    p.vine_mode=ComboBox()
    p.vine_mode.addItem('重复当前关卡',userData='repeat')
    p.vine_mode.addItem('逐关挑战 · 自动换角色',userData='advance')
    p.vine_mode.setFixedWidth(204)
    field(box,'挑战模式','逐关挑战会从未通关关卡开始，通关后自动换角色。',p.vine_mode)
    p.vine_rounds=number(1,32,1)
    field(box,'开局次数','不领奖时生效，输赢各计一次。',p.vine_rounds)
    p.vine_retry=toggle(True,'失败后自动重试')
    field(box,'失败后自动重试','沿用当前关卡，直到用完次数或预算。',p.vine_retry)
    p.vine_shop=toggle(True,'桌边自动购买')
    field(box,'桌边自动购买','用局内秘密线索购买知情者、升级和印章。',p.vine_shop)
    p.vine_cursor=toggle(True,'后台点击后归位')
    field(box,'后台点击后归位','等待鼠标空闲，点牌后恢复原位。关闭后仅发窗口消息。',p.vine_cursor)
    p.vine_claim=toggle(False,'领取体力奖励')
    field(box,'领取体力奖励','开启后按总预算闯关，胜负都领，每份 5 点。',p.vine_claim)
    p.vine_budget=number(5,300,5,5,' 点')
    field(box,'体力预算','本次允许消耗的空闲行程总量。',p.vine_budget)
    p.vine_fee=caption()
    content.addWidget(p.vine_fee)
    p.vine_claim.checkedChanged.connect(p.vine_hint)
    p.vine_claim.checkedChanged.connect(lambda:tasks.refresh())
    p.vine_mode.currentIndexChanged.connect(p.vine_hint)
    p.vine_retry.checkedChanged.connect(p.vine_hint)
    p.vine_rounds.valueChanged.connect(p.vine_hint)
    p.vine_budget.valueChanged.connect(p.vine_hint)
    p.vine_hint()
    row=line(content)
    p.vine_status=caption('等待开始  ·  F8 停止')
    row.addWidget(p.vine_status,1)
    p.vine_tip=control(Icon.VIEW,'只看建议',lambda:p.start_vine(True))
    row.addWidget(p.vine_tip)
    p.vine_options=(p.vine_mode,p.vine_retry,p.vine_rounds,p.vine_budget,p.vine_cursor,p.vine_shop,p.vine_claim,p.vine_tip)

    def reset_coffee():
        p.cafe_mode.setCurrentIndex(0)
        p.rounds.setValue(1)
        p.budget.setValue(20)
    p.brew=control(Icon.PLAY_SOLID,'只制作，不领奖',lambda:p.toggle_coffee(False),True)
    content=tasks.detail_page('coffee',p.brew,reset_coffee)
    box=tasks.forms['coffee']
    p.cafe_mode=ComboBox()
    p.cafe_mode.addItem('日常末关 · 理论与实践',userData='daily')
    p.cafe_mode.addItem('峰值营业',userData='peak')
    p.cafe_mode.setFixedWidth(204)
    field(box,'营业模式','领奖任务从万能事务、工坊地图、柜台或营业菜单开始。',p.cafe_mode)
    p.rounds=number(1,15,1)
    p.budget=number(20,300,20,20,' 点')
    field(box,'最多局数','达到局数或剩余预算不足时停止。',p.rounds)
    field(box,'体力上限','本次允许消耗的空闲行程总量。',p.budget)
    p.fee_hint=caption()
    content.addWidget(p.fee_hint)
    p.cafe_mode.currentIndexChanged.connect(p.cafe_hint)
    p.cafe_hint()
    p.collect=control(Icon.ACCEPT,'制作并领奖',lambda:p.toggle_coffee(True))
    content.addWidget(p.collect,0,Qt.AlignRight)
    content.addWidget(caption('只制作时从工坊菜单或制作中途开始，沿用当前营业模式，停在结算页。'))

    start=list(COURSES).index('cathedral')
    p.race_only=control(Icon.PLAY_SOLID,'只比赛，不领奖',lambda:p.start_race(False),True)
    content=tasks.detail_page('race',p.race_only,lambda:p.race_course.setCurrentIndex(start))
    p.race_course=ComboBox()
    for track,(title,_) in COURSES.items():
        p.race_course.addItem(title,userData=track)
    p.race_course.setCurrentIndex(start)
    p.race_course.setFixedWidth(204)
    field(tasks.forms['race'],'选择赛道','每次只跑一场，共 2 圈。',p.race_course)
    content.addWidget(caption('试用功能。请从万能事务、对应接待员或所选赛道的赛前菜单开始。'))
    p.race_claim=control(Icon.ACCEPT,'比赛并领奖 · 25 体力',lambda:p.start_race(True))
    content.addWidget(p.race_claim,0,Qt.AlignRight)

    p.entry_go=control(Icon.PLAY_SOLID,'启动并进入',p.start_entry,True)
    content=tasks.detail_page('enter',p.entry_go)
    box=tasks.forms['enter']
    p.entry_browse=control(Icon.FOLDER,'选择文件',p.choose_launcher)
    field(box,'官方启动器','默认从桌面「白银之城」快捷方式定位。',p.entry_browse)
    p.entry_path=caption()
    p.entry_path.setContentsMargins(16,0,16,12)
    box.addWidget(p.entry_path)
    p.entry_record=toggle(cfg['entry_record'],'保存加载样本')
    p.entry_record.checkedChanged.connect(p.save_config)
    field(box,'保存加载样本','只在本地保存已识别的更新提示和加载画面。',p.entry_record)
    p.entry_status=label('等待开始',14,True,wrap=True)
    content.addWidget(p.entry_status)
    content.addWidget(caption('使用已登录的账号。确认更新后等待旧窗口退出，最多自动重启一次。看到大世界后结束。'))
    content.addWidget(caption('请保持目标窗口在前台。遇到账号、验证码或协议提示时交给你处理。F8 可随时停止。'))

def capture(p,cfg):
    stack=page(p,'capture','窗口采集')
    bar=card(stack)
    p.probe_button=control(Icon.CAMERA,'仅识别一次',p.probe,True)
    form(bar,Icon.GAME,'白银之城','自动匹配 16:9 游戏窗口。最小化时暂停采集。',p.probe_button)
    strip=line(stack)
    preview=card(strip)
    p.pic=QLabel('点击「仅识别一次」查看游戏画面')
    p.pic.setAlignment(Qt.AlignCenter)
    p.pic.setFixedSize(480,270)
    p.pic.setStyleSheet('background:#101016;color:#abb9c8;border-radius:6px;font:14px "Microsoft YaHei UI"')
    preview.addWidget(p.pic,0,Qt.AlignCenter)
    p.status=caption('已暂停  ·  不发送按键')
    p.status.setMaximumWidth(480)
    preview.addWidget(p.status)
    side=card(strip)
    side.parentWidget().setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
    background=toggle(cfg['background'],'后台运行')
    p.buttons['background']=background
    background.checkedChanged.connect(p.sync)
    form(side,Icon.VIDEO,'后台运行',widget=background)
    side.addWidget(caption('优先使用 WGC。游戏可能忽略后台输入。后台战斗需要在「自动战斗」里单独确认。'))
    rule(side)
    side.addWidget(label('当前任务',14,True))
    p.goal=caption()
    side.addWidget(p.goal)
    side.addStretch()
    side.addWidget(control(Icon.HISTORY,'查看日志',lambda:p.switchTo(p.pages['logs'])))
    side.addWidget(control(Icon.SETTING,'任务设置',lambda:p.switchTo(p.pages['tasks'])))


def logs(p):
    stack=page(p,'logs','日志')
    p.task_state=caption()
    stack.addWidget(p.task_state)
    for name,attr in [('运行记录','events'),('万能事务记录','cafe_log')]:
        box=card(stack)
        entries=ListWidget()
        entries.setMinimumHeight(178)
        entries.setWordWrap(True)
        form(box,Icon.HISTORY,name,widget=control(Icon.BROOM,'清空',entries.clear))
        box.addWidget(entries,1)
        stack.setStretchFactor(box.parentWidget(),1)
        setattr(p,attr,entries)


def shortcuts(p):
    stack=page(p,'keys','游戏快捷键')
    box=card(stack)
    form(box,Icon.POWER_BUTTON,'F8    启动或暂停','在助手或游戏窗口启动。运行中可从任意窗口暂停，也可停止手动任务或中止战斗设置检查。')
    stack.addWidget(caption('Esc 保留给游戏。自动战斗默认切出暂停，最小化始终暂停。'))


def settings(p,cfg):
    stack=page(p,'settings','设置')
    box=card(stack)
    p.theme_selector=ComboBox()
    for title,key in [('深色 · 夜间模式','dark'),('浅色','light'),('跟随系统','system')]:
        p.theme_selector.addItem(title,userData=key)
    p.theme_selector.setCurrentIndex(list(THEMES).index(cfg['theme']))
    p.theme_selector.currentIndexChanged.connect(p.change_theme)
    QApplication.styleHints().colorSchemeChanged.connect(p.system_theme)
    form(box,Icon.BRUSH,'界面外观','关闭后保留所选主题。',p.theme_selector)
    form(box,Icon.VIDEO,'采集与后台运行','查看游戏画面，调整后台运行开关。',control(Icon.SETTING,'打开设置',lambda:p.switchTo(p.pages['capture'])))
    p.auto_update=toggle(cfg['check_updates'],'启动时检查助手更新')
    p.auto_update.checkedChanged.connect(p.save_config)
    form(box,Icon.SYNC,'启动时检查助手更新','后台检查，超时自动跳过。确认后才下载，可随时取消。',p.auto_update)
    stack=page(p,'about','关于')
    box=card(stack)
    edition='标准版  '+VERSION
    info='使用本地窗口识别和脚本，采集组件来自 ok-script。https://ok-script.com/'
    form(box,Icon.GAME,'OK-SP    白银之城助手  ·  '+edition,info)
    p.update_button=control(Icon.SYNC,'检查更新',lambda:p.updates.check(),True)
    form(box,Icon.UPDATE,'版本更新','有 Mirror酱 CD-KEY 时从 Mirror酱下载，否则从 GitHub 下载。连接失败仍可离线使用。',p.update_button)
    p.update_status=caption('可在「设置」调整启动检查。')
    box.addWidget(p.update_status)
    form(box,Icon.HISTORY,'版本记录','查看历史版本及下载文件。',control(Icon.DOCUMENT,'查看发布页',lambda:os.startfile(RELEASES)))
    form(box,Icon.DOCUMENT,'使用说明','查看任务条件、窗口权限和快捷键。',control(Icon.FOLDER,'打开说明',lambda:os.startfile(str(ROOT/'使用说明.md'))))


def setup(p,cfg):
    setTheme(THEMES[cfg['theme']],save=False)
    setThemeColor('#0078d4',save=False)
    p.build_shell()
    p.versions=label('标准版  '+VERSION,12,ink='chip')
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
    shortcuts(p)
    settings(p,cfg)
    p.section('运行')
    p.add_link('tasks','任务',Icon.MIX_VOLUMES)
    p.add_link('logs','日志',Icon.DOCUMENT)
    p.add_link('capture','窗口采集',Icon.CAMERA)
    p.add_link('keys','游戏快捷键',Icon.GAME)
    p.nav.addStretch()
    rule(p.nav)
    p.add_link('settings','设置',Icon.SETTING)
    p.add_link('about','关于',Icon.INFO)
    p.fold_button=p.add_link('fold','收起',Icon.LAYOUT,p.fold)
    p.fit_sidebar()
    p.switchTo(p.pages['tasks'])
    p.recolor()
