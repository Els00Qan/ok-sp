"""Section navigation for preferences shared by the desktop editions."""
import os
import i18n
from project_paths import ROOT

from PySide6.QtCore import Qt,Signal,QSignalBlocker
from PySide6.QtWidgets import QApplication,QButtonGroup,QFrame,QHBoxLayout,QSizePolicy
from qfluentwidgets import FluentIcon as Icon,ComboBox
from panel_kit import Button,layout,label,surface,scroll,toggle



class ThemeSelect(QFrame):
    currentIndexChanged=Signal(int)
    keys=('dark','light','system')

    def __init__(self,key):
        super().__init__()
        self.setObjectName('panel')
        self.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        row=layout(self,True,(4,4,4,4),3)
        self.group=QButtonGroup(self)
        for index,title in ((2,'跟随系统'),(1,'浅色'),(0,'深色')):
            btn=Button('filter',title,height=30)
            btn.setStyleSheet('QPushButton {padding: 0px 12px}')
            btn.setSizePolicy(QSizePolicy.Minimum,QSizePolicy.Fixed)
            btn.setMinimumWidth(59)
            btn.setCheckable(True)
            self.group.addButton(btn,index)
            row.addWidget(btn)
        self._i18n_cb=self._refit
        i18n.on_change(self._i18n_cb)
        self.setCurrentIndex(self.keys.index(key))
        self.group.idToggled.connect(self.changed)

    def _refit(self):
        for btn in self.group.buttons():
            btn.updateGeometry()
        self.updateGeometry()
        self.adjustSize()

    def changed(self,index,checked):
        if checked:self.currentIndexChanged.emit(index)

    def currentData(self):
        return self.keys[self.group.checkedId()]

    def setCurrentIndex(self,index):
        self.group.button(index).setChecked(True)


class LanguageSelect(QFrame):
    currentIndexChanged=Signal(int)
    keys=('zh_CN','en_US')

    def __init__(self,key):
        super().__init__()
        self.setObjectName('panel')
        self.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        row=layout(self,True,(4,4,4,4),3)
        self.group=QButtonGroup(self)
        for index,title in ((0,'简体中文'),(1,'English')):
            btn=Button('filter',title,height=30,tr=False)
            btn.setStyleSheet('QPushButton {padding: 0px 12px}')
            btn.setSizePolicy(QSizePolicy.Minimum,QSizePolicy.Fixed)
            btn.setMinimumWidth(72)
            btn.setCheckable(True)
            self.group.addButton(btn,index)
            row.addWidget(btn)
        normalized=i18n.normalize_language(key)
        self.setCurrentIndex(self.keys.index(normalized))
        self.group.idToggled.connect(self.changed)

    def changed(self,index,checked):
        if checked:self.currentIndexChanged.emit(index)

    def currentData(self):
        return self.keys[self.group.checkedId()]

    def setCurrentIndex(self,index):
        self.group.button(index).setChecked(True)


def build_settings(p,cfg):
    from dashboard import field,control,number
    page=surface('clear')
    p.pages['settings']=page
    p.content.addWidget(page)
    main=layout(page,margins=(24,20,7,14),gap=16)
    main.addWidget(label('设置',25,True))
    columns=QHBoxLayout()
    columns.setSpacing(22)
    main.addLayout(columns,1)
    links=scroll()
    rail=layout(links.widget(),margins=(0,0,9,0),gap=4)
    columns.addWidget(links)
    area=scroll()
    columns.addWidget(area,1)
    content=layout(area.widget(),margins=(0,5,14,10),gap=12)
    content.setAlignment(Qt.AlignTop)
    nav=QButtonGroup(page)
    heads=[]
    bar=area.verticalScrollBar()

    def section(title):
        if heads:content.addSpacing(10)
        heading=label(title,17,True)
        heads.append(heading)
        content.addWidget(heading)
        btn=Button('filter',title,height=38)
        btn.setProperty('sectionLink',True)
        btn.setStyleSheet('QPushButton {text-align:left;padding:0px 14px}')
        btn.setCheckable(True)
        btn.setMinimumWidth(144)
        btn.setSizePolicy(QSizePolicy.Preferred,QSizePolicy.Fixed)
        nav.addButton(btn,len(heads)-1)
        rail.addWidget(btn)
        box=surface('inset')
        content.addWidget(box)
        return layout(box)

    def focus_section(index):
        bar.setValue(max(0,heads[index].y()-5))
        nav.button(index).setChecked(True)

    def follow_scroll(value):
        active=0
        for index,head in enumerate(heads):
            if head.y()<=value+10:active=index
        if value==bar.maximum() and value>0:active=len(heads)-1
        nav.button(active).setChecked(True)

    def saved(key,title):
        widget=toggle(cfg[key],title)
        setattr(p,key,widget)
        widget.checkedChanged.connect(p.save_config)
        return widget

    def daily():
        p.open_task('daily')

    box=section('软件设置')
    p.theme_selector=ThemeSelect(cfg['theme'])
    p.theme_selector.currentIndexChanged.connect(p.change_theme)
    QApplication.styleHints().colorSchemeChanged.connect(p.system_theme)
    field(box,'应用主题','更改助手外观。',p.theme_selector,stackable=True)
    p.glass_toggle=toggle(p.glass_enabled,'液态玻璃')
    p.glass_toggle.checkedChanged.connect(p.change_glass)
    field(box,'液态玻璃','开启半透明磨砂背景、折射高光和开关动效。关闭后恢复经典外观。',p.glass_toggle)
    p.language_selector=LanguageSelect(cfg.get('language',i18n.DEFAULT_LANGUAGE))
    p.language_selector.currentIndexChanged.connect(p.change_language)
    field(box,'界面语言','立即切换界面文字，不影响游戏内识别。',p.language_selector,stackable=True)
    box=section('应用启动器')
    p.auto_update=toggle(cfg['check_updates'],'启动时检查更新')
    p.auto_update.checkedChanged.connect(p.save_config)
    field(box,'启动时检查更新','助手只检查正式版，确认后下载。离线可用。',p.auto_update)

    import pyappify
    from pyappify.updates import uses_launcher
    managed=uses_launcher()
    close_launcher=saved('close_launcher_after_start','启动后关闭启动器')
    package=not managed and pyappify.is_package_install()
    if managed or (package and p.packaged):
        field(box,'启动后关闭启动器','发条雀主窗口打开后，自动关闭本次启动它的应用启动器。',close_launcher)
    else:
        # Saving the preference still needs a widget in development builds.
        # Keep it hidden and give it the settings page's lifetime.
        close_launcher.setParent(page)
        close_launcher.hide()
    title='打开启动器' if managed else '更新设置' if package else '查看版本'
    hint='在 PyAppify 中管理版本和启动选项。' if managed else (
        '设置下载来源和 Mirror 酱 CD-KEY，在「关于」页选择版本。' if package else '查看版本记录和发布页。')
    p.manage_version=control(Icon.SYNC,title,lambda:p.updates.manage_versions())
    field(box,'版本管理',hint,p.manage_version)

    from launcher_ui import choose_launcher,show_path
    box=section('游戏启动器')
    field(box,'仅接管已运行游戏','游戏未运行时停止任务，不会打开或点击官方启动器。关闭后恢复原设置。',
          saved('running_game_only','仅接管已运行游戏'))
    launch_options=surface('clear')
    box.addWidget(launch_options)
    launch_box=layout(launch_options)
    p.entry_browse=control(Icon.FOLDER,'设置位置',lambda:choose_launcher(p))
    field(launch_box,'白银之城官方启动器','选择与当前区服匹配的官方启动器。',p.entry_browse,separator=True)
    p.entry_path=label('',13,ink='dim',wrap=True)
    p.entry_path.setContentsMargins(16,0,16,12)
    p.entry_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
    p.entry_path.setAttribute(Qt.WA_TransparentForMouseEvents,False)
    launch_box.addWidget(p.entry_path)
    field(launch_box,'随助手启动游戏','打开助手时启动游戏，停在游戏窗口，不代点登录或奖励。子会话随任务启动。',
          saved('launch_on_open','随助手启动游戏'))
    field(launch_box,'任务开始时自动启动游戏','适用于咖啡、红藤、旅馆和触发任务。每日任务沿用自己的启动选项。',
          saved('auto_start_game','任务开始时自动启动游戏'))
    field(box,'自动调整游戏窗口为 16:9','只调整窗口模式的游戏客户区。管家指定的 16:9 尺寸优先，不改变桌面分辨率。',
          saved('auto_resize_game','自动调整游戏窗口为 16:9'))
    def sync_launch_options(checked):
        # Keep the saved launch preferences intact while this override is on.
        launch_options.setEnabled(not checked)
        launch_options.setVisible(not checked)
    p.running_game_only.checkedChanged.connect(sync_launch_options)
    sync_launch_options(p.running_game_only.isChecked())
    show_path(p)
    p.entry_path.setText(i18n.translate_event(p.entry_path.text()))
    from server_ui import edit_profile,summary
    p.server_settings=control(Icon.SETTING,'区服设置',lambda:edit_profile(p))
    field(box,'游戏区服与刷新时间','',p.server_settings)
    p.server_summary_label=label(i18n.translate_event(summary(p.server_profile)),13,ink='dim',wrap=True,tr=False)
    p.server_summary_label.setContentsMargins(16,0,16,12)
    box.addWidget(p.server_summary_label)
    def refresh_settings_locale():
        from shiboken6 import isValid
        if not isValid(p) or not isValid(p.entry_path) or not isValid(p.server_summary_label):
            return
        show_path(p)
        p.entry_path.setText(i18n.translate_event(p.entry_path.text()))
        p.server_summary_label.setText(i18n.translate_event(summary(p.server_profile)))
    p._i18n_settings_cb=refresh_settings_locale
    i18n.on_change(p._i18n_settings_cb)
    field(box,'保存加载样本','只在本地保存已识别的更新提示和加载画面。',saved('entry_record','保存加载样本'))
    box=section('游戏窗口')
    field(box,'截图与交互','设置截图方式、前台或后台输入及预览标记。',control(Icon.SETTING,'窗口设置',p.open_window_panel))
    field(box,'画面检测','查看窗口预览和识别结果。',control(Icon.CAMERA,'窗口采集',lambda:p.switchTo(p.pages['capture'])))
    box=section('任务')
    field(box,'每日任务','管理游戏启动、历练预算、补活跃和完成后退出。',control(Icon.CALENDAR,'任务设置',daily))
    field(box,'后台点击同步光标','在「窗口设置 → 交互方式」下可关闭鼠标同步。咖啡工坊的补点开关单独设置。',control(Icon.SETTING,'窗口设置',p.open_window_panel))
    box=section('悬浮窗')
    from task_overlay import MAX_OPACITY,MIN_OPACITY,MAX_WIDTH,MIN_WIDTH,POSITION_MODE_LABELS,POSITION_MODES
    def overlay_toggled(checked):
        p.overlay.set_enabled(checked)
        if hasattr(p,'overlay_adjust'):
            if not checked:
                with QSignalBlocker(p.overlay_adjust):
                    p.overlay_adjust.setChecked(False)
            p.overlay_adjust.setEnabled(bool(checked))
    p.overlay_enabled=toggle(p.overlay.enabled,'任务状态悬浮窗')
    p.overlay_enabled.checkedChanged.connect(overlay_toggled)
    field(box,'任务状态悬浮窗','默认关闭。仅在游戏或助手位于前台时显示当前任务状态和最近几条日志；不注入游戏、不接管焦点，正常显示时鼠标可穿透。',
          p.overlay_enabled)
    p.overlay_opacity=number(MIN_OPACITY,MAX_OPACITY,p.overlay.opacity,5,'%')
    p.overlay_opacity.valueChanged.connect(lambda value:p.overlay.set_opacity(value))
    field(box,'不透明度','20%–100%，只影响悬浮窗外观。',p.overlay_opacity)
    p.overlay_text_fade=toggle(p.overlay.text_fade,'文字跟随透明度')
    p.overlay_text_fade.checkedChanged.connect(p.overlay.set_text_fade)
    field(box,'文字跟随透明度','关闭后只调背景，文字保持清晰。',p.overlay_text_fade)
    p.overlay_width=number(MIN_WIDTH,MAX_WIDTH,p.overlay.width,10,' px')
    p.overlay_width.valueChanged.connect(p.overlay.set_width)
    field(box,'悬浮窗宽度','默认 360 像素。高度根据状态和日志自动调整。',p.overlay_width)
    p.overlay_position=ComboBox()
    p.overlay_position.setMinimumWidth(196)
    choices=[(POSITION_MODE_LABELS[mode],mode) for mode in POSITION_MODES]
    for title,value in choices:
        p.overlay_position.addItem(i18n.t(title),userData=value)
    i18n.bind_combo(p.overlay_position,choices)
    p.overlay_position.setCurrentIndex(max(0,p.overlay_position.findData(p.overlay.position_mode)))
    p.overlay_position.currentIndexChanged.connect(
        lambda _=0:p.overlay.set_position_mode(p.overlay_position.currentData()))
    field(box,'位置模式','固定角落会按当前屏幕可用区域对齐；选择「记住拖动位置」或拖动后，会保存到当前账号设置。',
          p.overlay_position)
    p.overlay_adjust=toggle(False,'调整位置')
    p.overlay_adjust.setEnabled(p.overlay.enabled)
    p.overlay_adjust.checkedChanged.connect(lambda checked:p.overlay.set_adjust_position(checked))
    field(box,'调整位置','开启后悬浮窗可拖动，鼠标不再穿透；调整完成后请关闭。每次启动默认关闭。',
          p.overlay_adjust)
    p.overlay_hint=label('支持普通窗口和无边框全屏；Windows 独占全屏（DirectX exclusive fullscreen）下悬浮窗可能不可见，请改用无边框全屏。不采集屏幕，也不显示账号等隐私信息。',
                         13,ink='dim',wrap=True)
    p.overlay_hint.setContentsMargins(16,0,16,12)
    box.addWidget(p.overlay_hint)
    def sync_overlay_controls(*_):
        if not hasattr(p,'overlay_enabled'):
            return
        with QSignalBlocker(p.overlay_enabled):
            p.overlay_enabled.setChecked(p.overlay.enabled)
        with QSignalBlocker(p.overlay_opacity):
            p.overlay_opacity.setValue(p.overlay.opacity)
        with QSignalBlocker(p.overlay_text_fade):
            p.overlay_text_fade.setChecked(p.overlay.text_fade)
        with QSignalBlocker(p.overlay_width):
            p.overlay_width.setValue(p.overlay.width)
        with QSignalBlocker(p.overlay_position):
            p.overlay_position.setCurrentIndex(max(0,p.overlay_position.findData(p.overlay.position_mode)))
        with QSignalBlocker(p.overlay_adjust):
            p.overlay_adjust.setChecked(p.overlay.adjust_position)
        p.overlay_adjust.setEnabled(p.overlay.enabled)
    p._overlay_sync_cb=sync_overlay_controls
    p.overlay.changed.connect(sync_overlay_controls)
    box=section('月卡配置')
    field(box,'自动领取小月卡','所有账号共用开关，按区服和 UID 记录，刷新时间见「区服设置」。关闭后遇到小月卡会暂停并提醒手动处理，普通奖励照常继续。',saved('monthly_prompt','自动领取小月卡'))
    box=section('运行日志')
    field(box,'本地记录','查看任务进度和异常提示。',control(Icon.HISTORY,'查看日志',lambda:p.switchTo(p.pages['logs'])))
    # Session-only: never written to the settings file, so every start is quiet.
    p.detail_switch=toggle(False,'详细模式')
    p.detail_switch.checkedChanged.connect(lambda on:p.set_detail_mode(on))
    field(box,'详细模式','记录旅馆识别、选门与恢复的逐帧判据，供排查使用。每次启动都默认关闭，需要时手动开启，重启后失效。',
          p.detail_switch)
    p.detail_warning=label('启用后会产生大量日志，一般不要开启。',13,ink='danger',wrap=True)
    p.detail_warning.setContentsMargins(16,0,16,10)
    box.addWidget(p.detail_warning)
    p.detail_reveal=control(Icon.FOLDER,'打开详细日志',lambda:p.reveal_detail_log())
    field(box,'详细日志文件','在资源管理器中定位本次的详细日志；未开启详细模式时会打开日志目录。',p.detail_reveal)
    if getattr(p,'lumine',False):
        field(box,'演示采集','查看本地演示记录和训练权重。',control(Icon.FOLDER,'打开目录',lambda:os.startfile(str(ROOT/'demos'))))
    rail.addStretch()
    links.setFixedWidth(rail.minimumSize().width())
    nav.idClicked.connect(lambda i:links.ensureWidgetVisible(nav.button(i),0,3))
    nav.button(0).setChecked(True)
    nav.idClicked.connect(focus_section)
    bar.valueChanged.connect(follow_scroll)
