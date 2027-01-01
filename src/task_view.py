"""Filterable task list. Navigation never sends commands to the game."""
from dataclasses import dataclass
import i18n
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QStackedWidget, QSizePolicy, QHBoxLayout, QScrollArea
from qfluentwidgets import FluentIcon as Icon
from panel_kit import (Button, WindowButton, Glyph, RunIcon, label, caption, surface, layout, scroll, rule,
                       toggle, font)

@dataclass(frozen=True)
class Task:
    name: str
    hint: str
    icon: Icon
    group: str
    tag: str = ''


TASKS = {
    'vine': Task('红藤秘弈', '自动进桌或中途接手，反复挑战当前角色当前关卡或逐关挑战', Icon.LIBRARY, 'manual'),
    'daily': Task('每日任务', '可从登录、月卡、历练、派遣或奖励页接手', Icon.CALENDAR, 'manual'),
    'coffee': Task('咖啡工坊', '日常与峰值营业，可从导航、制作或结算页接手', Icon.CAFE, 'manual'),
    'auto_combat': Task('自动战斗', '简化模式或自动循环（测试），跟随「后台运行」设置', Icon.GAME, 'trigger', 'battle'),
    'talk': Task('跳过剧情', '游戏光标出现后，自动点击跳过按钮、右上角快进或剧情梗概中的跳过剧情', Icon.CHAT, 'trigger'),
    'quest': Task('跟随追踪任务', '根据任务目标和紫色标记移动', Icon.MOVE, 'trigger', 'explore'),
    'hotel': Task('希尔伯特旅馆', '推荐编队、自动过门与房间战斗', Icon.HOME, 'manual', 'battle'),
    'bounty': Task('自动悬赏缉录', '从公契栏接取悬赏委托、执行前置与线索观察、完成大悬赏并领奖返回', Icon.FLAG, 'manual', 'battle'),
    'street_hunt': Task('自动刷狼人（街头狩猎）', '直线往返巡检并逐条核对线索，自动排除普通路人、揭穿狼人目标后进入战斗', Icon.SEARCH, 'manual', 'battle'),
}
FILTERS = {
    'all': ('全部', Icon.TILES, 'manual'),
    'manual': ('手动', Icon.SCROLL, 'mint'),
    'trigger': ('触发任务', Icon.STOP_WATCH, 'trigger'),
    'explore': ('探索', Icon.MOVE, 'lilac'),
    'battle': ('战斗', Icon.GAME, 'gold')
}


class TaskGroup:
    def __init__(self, group, column):
        self.box = surface()
        self.box.setMinimumWidth(254)
        self.box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        stack = layout(self.box)
        self.header = header = Button('group', height=45)
        title, icon, tint = FILTERS[group]
        i18n.bind_attr(header, 'setAccessibleName', title)
        bar = layout(header, True, (15,0,16,0), 10)
        self.icon = Glyph(icon, tint, 18)
        bar.addWidget(self.icon)
        bar.addWidget(label(title, 14, True))
        self.count = label('', 12, ink='chip', tr=False)
        bar.addWidget(self.count, 0, Qt.AlignVCenter)
        bar.addStretch()
        self.arrow = Glyph(Icon.UP, 'dim', 10)
        bar.addWidget(self.arrow)
        stack.addWidget(header)
        self.area = scroll()
        stack.addWidget(self.area, 1)
        self.rows = layout(self.area.widget(), margins=(6,6,12,6), gap=4)
        self.rows.setAlignment(Qt.AlignTop)
        self.collapsed = False
        self.limit = 16777215
        header.clicked.connect(self.fold)
        column.addWidget(self.box, 1)

    def fold(self):
        self.collapsed = not self.collapsed
        self.arrow.symbol = Icon.DOWN if self.collapsed else Icon.UP
        self.arrow.refresh()
        self.area.setVisible(not self.collapsed)
        self.box.setMaximumHeight(47 if self.collapsed else self.limit)

    def update(self, count, limited):
        self.count.setText(str(count))
        self.box.setVisible(bool(count))
        self.limit = 59+count*64 if limited else 16777215
        if not self.collapsed:
            self.box.setMaximumHeight(self.limit)


class Tasks(QWidget):
    def __init__(self, owner, cfg):
        super().__init__()
        self.p = owner
        self.spec = dict(TASKS)
        self.filters, self.rows, self.quick, self.pages = {}, {}, {}, {}
        self.actions, self.reset, self.forms = {}, {}, {}
        self.sections, self.row_parts = {}, {}
        self.selected = None
        main = layout(self, margins=(19,17,19,17), gap=15)
        self.filter_row = head = QHBoxLayout()
        main.addLayout(head)
        head.setSpacing(17)
        self.filter_title = label('任务', 24, True)
        head.addWidget(self.filter_title)
        self.segments = strip = surface('segmented')
        buttons = layout(strip, True, (4,3,4,3), 3)
        head.addWidget(strip)
        head.addStretch()
        for key, (name, icon, tint) in FILTERS.items():
            items = self.matches(key)
            if not items:
                continue
            b = WindowButton('filter', height=31)
            b.setCheckable(True)
            i18n.bind_attr(b, 'setAccessibleName', name)
            b.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
            b.setMinimumWidth(72)
            row = layout(b, True, (10,0,10,0), 7)
            b.glyph = Glyph(icon, tint, 17)
            row.addWidget(b.glyph)
            b.caption = label(name, 13)
            row.addWidget(b.caption)
            b.count = label(str(len(items)), 11, ink='count', tr=False)
            row.addWidget(b.count, 0, Qt.AlignVCenter)
            b.clicked.connect(lambda checked, k=key: self.filter(k))
            buttons.addWidget(b)
            self.filters[key] = b
        self._i18n_cb = self._on_locale_change
        i18n.on_change(self._i18n_cb)
        self.body = body = QHBoxLayout()
        body.setSpacing(15)
        main.addLayout(body, 1)
        left = QWidget()
        self.column = column = layout(left, gap=12)
        column.setAlignment(Qt.AlignTop)
        self.groups = {g:TaskGroup(g, column) for g in ('manual', 'trigger')}
        body.addWidget(left, 40)
        self.detail = QStackedWidget()
        self.detail.setObjectName('panel')
        self.detail.setMinimumWidth(440)
        body.addWidget(self.detail, 60)
        for key, t in self.spec.items():
            self.add_row(key, t, cfg)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Keep both task lists usable, even with barely enough height for a
        # single choice per group. The run action stays pinned above the form.
        narrow = self.width() < 798
        counts = self.width() >= 660
        short = self.height() < 330
        tiny = self.width() < 640
        minimum = max(320, min(420, self.width() - 178)) if narrow else 440
        mode = narrow, counts, short, tiny, minimum
        if mode == getattr(self, '_size_mode', None):
            self._fit_filters()
            return
        self._size_mode = mode
        edge = 10 if narrow else 19
        top = 4 if short else 17
        self.layout().setContentsMargins(edge, top, edge, top)
        self.layout().setSpacing(5 if short else 15)
        self.body.setSpacing(8 if narrow else 15)
        self.column.setSpacing(5 if short else 12)
        for group in self.groups.values():
            group.box.setMinimumWidth(150 if narrow else 254)
            group.count.setVisible(counts)
            group.icon.setVisible(not tiny)
            group.header.setFixedHeight(28 if short else 45)
            group.header.layout().setContentsMargins(9 if tiny else 15, 0, 9 if tiny else 16, 0)
            group.header.layout().setSpacing(4 if tiny else 10)
            group.rows.setContentsMargins(*((4, 1, 10, 1) if short else (6, 6, 12, 6)))
        for key, item in self.rows.items():
            row = item.layout()
            item.setFixedHeight(38 if short else 60)
            glyph, hint = self.row_parts[key]
            glyph.setVisible(not tiny)
            hint.setVisible(not short and not tiny)
            row.setSpacing(4 if tiny else 13)
            row.setContentsMargins(5 if tiny else 15, 0, 4 if tiny else 12, 0)
        self.detail.setMinimumWidth(minimum)
        inside = 8 if narrow else 22
        for key, page in self.pages.items():
            box = page.layout()
            box.setContentsMargins(inside, 6 if short else 21, inside, 5 if short else 16)
            box.setSpacing(6 if short else 12)
            info, content = self.sections[key]
            dest, index = (content, 0) if short else (box, 1)
            if dest.indexOf(info) < 0:
                info.parentWidget().layout().removeWidget(info)
                dest.insertWidget(index, info)
                info.show()
        self._fit_filters()

    def matches(self, key):
        return [k for k,t in self.spec.items() if key in ('all', t.group, t.tag)]

    def add_row(self, key, t, cfg):
        item = Button('task', height=60)
        item.setCheckable(True)
        i18n.bind_attr(item, 'setAccessibleName', t.name)
        i18n.bind_attr(item, 'setToolTip', t.hint)
        item.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row = layout(item, True, (15,0,12,0), 13)
        glyph = Glyph(t.icon, t.group, 23)
        row.addWidget(glyph)
        labels = QWidget()
        labels.setAttribute(Qt.WA_TransparentForMouseEvents)
        lines = layout(labels, gap=3)
        lines.setAlignment(Qt.AlignVCenter)
        lines.addWidget(label(t.name, 14, True, elide=True))
        hint = label(t.hint, 12, ink='dim', elide=True)
        lines.addWidget(hint)
        self.row_parts[key] = glyph, hint
        row.addWidget(labels, 1)
        self.rows[key] = item
        if t.group == 'manual':
            run = Button('small', icon=RunIcon.PLAY, height=32)
            run.setFixedWidth(32)
            run.clicked.connect(lambda: self.launch(key))
            self.quick[key] = run
        else:
            run = toggle(cfg[key], t.name)
            self.p.buttons[key] = run
            run.checkedChanged.connect(self.p.sync)
        row.addWidget(run)
        item.clicked.connect(lambda: self.select(key))
        self.groups[t.group].rows.addWidget(item)

    def detail_page(self, key, action, reset=None, *, hint=None):
        t = self.spec[key]
        panel = QWidget()
        self.pages[key] = panel
        self.detail.addWidget(panel)
        body = layout(panel, margins=(22,21,22,16), gap=12)
        heading = QHBoxLayout()
        body.addLayout(heading)
        if key=='daily':
            titles=layout(None,gap=4)
            titles.addWidget(label(t.name,20,True))
            titles.addWidget(self.p.daily_status)
            heading.addLayout(titles,1)
        else:
            heading.addWidget(label(t.name,20,True))
            heading.addStretch()
        heading.addWidget(action)
        self.actions[key] = action
        info = QWidget()
        summary = layout(info, gap=12)
        body.addWidget(info)
        if hint is not None:summary.addWidget(hint)
        elif key!='daily':summary.addWidget(caption(t.hint))
        tabs = QHBoxLayout()
        active = surface('taskSection')
        tab = layout(active, True, (8,6,10,9), 7)
        tab.addWidget(Glyph(Icon.SETTING, 'ink', 15))
        tab.addWidget(label('设置', 13, True))
        tabs.addWidget(active)
        tabs.addStretch()
        if reset is not None:
            restore = Button('flat', '重置配置', Icon.RETURN, reset, 30)
            i18n.bind_attr(restore, 'setToolTip', '恢复本任务的默认参数，保留任务总开关')
            tabs.addWidget(restore)
            self.reset[key] = restore
        summary.addLayout(tabs)
        area = scroll()
        body.addWidget(area, 1)
        content = layout(area.widget(), margins=(0,1,6,6), gap=12)
        content.setAlignment(Qt.AlignTop)
        self.sections[key] = info, content
        box = surface('inset')
        self.forms[key] = layout(box)
        content.addWidget(box)
        return content

    def filter(self, key):
        visible = self.matches(key)
        for k, button in self.filters.items():
            button.setChecked(k==key)
            button.caption.setFont(font(13, k==key))
        self._fit_filters()
        self.segments.follow(self.filters[key])
        for k, item in self.rows.items():
            item.setVisible(k in visible)
        for g, group in self.groups.items():
            count = sum(self.spec[k].group==g for k in visible)
            group.update(count, g=='manual' and count<len(visible))
            self.column.setStretchFactor(group.box, 1+count)
            if count and group.collapsed:
                group.fold()
        self.select(self.selected if self.selected in visible else visible[0])

    def select(self, key):
        self.selected = key
        self.detail.setCurrentWidget(self.pages[key])
        for k, item in self.rows.items():
            item.setChecked(k==key)
        self.groups[self.spec[key].group].area.ensureWidgetVisible(self.rows[key], 0, 3)

    def launch(self, key):
        self.select(key)
        # Paid runs require the named action in the details pane.
        if key=='daily' and self.p.daily_uses_items() and not self.p.entering:
            if not self.blocked_by_queue(key):
                self.p.entry_note('尚未启动，核对预算后点右上角「运行任务」')
            return
        if key=='vine' and self.p.vine_claim.isChecked() and not self.p.brewing:
            if self.blocked_by_queue(key):return
            notice='已开启领奖，将消耗空闲行程至不足 5 点。确认后点击右上角「自动闯关」。'
            if hasattr(self.p, 'set_vine_status'):
                self.p.set_vine_status(notice)
            else:
                self.p.vine_status.setText(i18n.translate_event(notice))
            return
        if (key=='coffee' and not self.p.brewing
                and (self.p.cafe_progression() or self.p.cafe_claim.isChecked())):
            # In compact layouts the summary scrolls with the settings.
            self.pages[key].findChild(QScrollArea).verticalScrollBar().setValue(0)
            if not self.blocked_by_queue(key):
                if self.p.cafe_progression():self.p.cafe_hint()
                else:self.p.fee_hint.setText(i18n.t('尚未启动，核对领奖和保留体力后点右上角「开始制作」'))
            return
        self.actions[key].click()

    def blocked_by_queue(self, key):
        suite=getattr(self.p,'suite',None)
        return bool(suite is not None and not getattr(suite,'running',False)
                    and hasattr(suite,'unresolved') and suite.unresolved(key))

    def _fit_filters(self):
        # A fallback font can have particularly wide English glyphs. Measure
        # all five labels before giving optional badges and icons any space.
        buttons = tuple(self.filters.values())
        margins = self.layout().contentsMargins()
        available = self.width() - margins.left() - margins.right() - self.filter_title.sizeHint().width() - self.filter_row.spacing()
        row = self.segments.layout()
        available -= row.contentsMargins().left() + row.contentsMargins().right()
        available -= row.spacing() * (len(buttons) - 1) + 2
        # Start with the normal padding, then drop decoration before text.
        options = [(10, 7, True, True)] if self.width() >= 798 else []
        if self.width() >= 660:
            options.append((5, 5, True, True))
        options.extend(((5, 5, False, True), (3, 0, False, False)))
        for pad, gap, counts, icons in options:
            widths = [max(72 if icons else 48,
                          b.caption.sizeHint().width() + pad * 2
                          + (b.count.sizeHint().width() + gap if counts else 0)
                          + (b.glyph.width() + gap if icons else 0)) for b in buttons]
            if sum(widths) <= available:
                break
        self.filter_title.setVisible(sum(widths) <= available)
        for b, width in zip(buttons, widths):
            b.count.setVisible(counts)
            b.glyph.setVisible(icons)
            b.layout().setContentsMargins(pad, 0, pad, 0)
            b.layout().setSpacing(gap)
            b.setMinimumWidth(width)

    def _on_locale_change(self):
        self._fit_filters()
        if self.actions and all(k in self.actions for k in self.quick) and all(k in self.actions for k in self.p.buttons if k in self.spec):
            self.refresh()

    def refresh(self):
        p = self.p
        for k, button in self.quick.items():
            action = self.actions[k]
            button.setEnabled(action.isEnabled())
            paid = ((k=='vine' and p.vine_claim.isChecked()) or (k=='daily' and p.daily_uses_items())
                    or (k=='coffee' and (p.cafe_claim.isChecked() or p.cafe_progression())))
            stop = action.symbol is RunIcon.STOP
            button.symbol = RunIcon.STOP if stop else Icon.VIEW if paid else RunIcon.PLAY
            button.refresh()
            name = (i18n.t('停止') if stop else i18n.t('查看消耗预算') if paid else action.text())
            if k=='vine' and paid and not stop:name=i18n.t('查看领奖设置')
            if k=='coffee' and paid and not stop:
                name=i18n.t('查看首通设置') if p.cafe_progression() else i18n.t('查看保留体力设置')
            button.setToolTip(i18n.t(self.spec[k].name)+' · '+name)
            button.setAccessibleName(button.toolTip())
        for k, action in self.actions.items():
            if k not in self.quick:
                switch = p.buttons[k]
                action.setEnabled(switch.isEnabled())
                i18n.bind_attr(action, 'setText', '关闭任务' if switch.isChecked() else '启用任务')
        for btn in self.reset.values():
            btn.setEnabled(not (p.brewing or p.entering or p.hotel_active))
