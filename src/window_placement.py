"""Remember the assistant window in Qt logical coordinates, independently of game pixels."""
import json
import logging
from PySide6.QtCore import QObject, QEvent, QRect, QSize, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from config_store import atomic_write_text


# Only the first launch uses this size. A saved or user-resized window may be taller.
DEFAULT_WIDTH,DEFAULT_HEIGHT=1220,800
MINIMUM=QSize(900,620)


def initial_rect(area):
    width=min(DEFAULT_WIDTH,area.width(),max(MINIMUM.width(),area.width()-36))
    height=min(DEFAULT_HEIGHT,area.height(),max(MINIMUM.height(),area.height()-48))
    return QRect(area.x()+(area.width()-width)//2,area.y()+(area.height()-height)//2,width,height)


def fit_rect(rect,area,minimum):
    size=rect.size().expandedTo(minimum).boundedTo(area.size())
    x=max(area.left(),min(rect.x(),area.right()-size.width()+1))
    y=max(area.top(),min(rect.y(),area.bottom()-size.height()+1))
    return QRect(x,y,size.width(),size.height())


def placement(data, screens, primary, minimum):
    if not isinstance(data,dict):return
    values=[data.get(k) for k in ('left','top','width','height')]
    if any(type(n)!=int or abs(n)>1_000_000 for n in values):return
    x,y,width,height=values
    if width<=0 or height<=0:return
    area=screens.get(data.get('screen')) if isinstance(data.get('screen'),str) else None
    if area is None:area=primary
    return fit_rect(QRect(area.x()+x,area.y()+y,width,height),area,minimum)


class WindowPlacement(QObject):
    def __init__(self,panel):
        super().__init__(panel)
        self.panel=panel
        self.path=panel.cfgpath.with_name('settings-window.json')
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.save)
        self.last=None
        self.shown=False
        try:data=json.loads(self.path.read_text(encoding='utf8'))
        except (OSError,ValueError):data=None
        screens={screen.name():screen.availableGeometry() for screen in QGuiApplication.screens()}
        primary=QGuiApplication.primaryScreen().availableGeometry()
        rect=placement(data,screens,primary,MINIMUM)
        # Restore the target monitor before applying its smaller minimum. Qt
        # would otherwise enlarge the saved rect to fit the primary screen's floor.
        target=QGuiApplication.screenAt(rect.center()) if rect else None
        if target and target!=panel.screen():
            panel.setScreen(target)
        self.area_connection=None
        self.fit_pending=False
        # Apply the target monitor's work area explicitly. Qt may keep the old
        # screen until the restored window is shown; using panel.screen() here
        # would otherwise apply the primary monitor's minimum to the target.
        self.watch_screen(target or panel.screen())
        panel.windowHandle().screenChanged.connect(self.watch_screen)
        if not rect:
            panel.setGeometry(initial_rect(panel.screen().availableGeometry()))
        else:
            self.last=data
            panel.setGeometry(rect)
            panel.collapsed=data.get('collapsed') is True
            panel.fit_sidebar()
            if data.get('maximized') is True:
                panel.setWindowState(Qt.WindowMaximized)
        panel.installEventFilter(self)

    def watch_screen(self,screen):
        if screen is None:return
        if self.area_connection is not None:
            # A hot-unplugged display can destroy its Qt connection first.
            try:QObject.disconnect(self.area_connection)
            except RuntimeError:pass
        self.area_screen=screen
        self.area_connection=screen.availableGeometryChanged.connect(self.work_area_changed)
        self.apply_area(screen.availableGeometry())

    def work_area_changed(self,area):
        source=self.sender()
        if source is not None and source!=self.area_screen:return
        self.apply_area(area)

    def apply_area(self,area):
        if not area.isValid():return
        self.panel.setMinimumSize(MINIMUM.boundedTo(area.size()))
        # Allow the native move / DPI change to settle before constraining
        # the window. Ordinary moves on the same monitor remain unrestricted.
        if self.shown:
            self.fit_pending=True
            self.timer.start(450)

    def eventFilter(self,obj,event):
        kind=event.type()
        if kind==QEvent.Show:self.shown=True
        if kind==QEvent.Close:
            self.timer.stop()
            self.save()
        elif kind in (QEvent.Move,QEvent.Resize,QEvent.WindowStateChange,QEvent.Show):
            self.timer.start(450)
        return False

    def save(self):
        panel=self.panel
        if not self.shown or panel.isFullScreen():return
        maximized=panel.isMaximized()
        rect=panel.normalGeometry() if maximized or panel.isMinimized() else panel.geometry()
        if not rect.isValid():return
        # Fit against the monitor that actually contains the restored/current
        # window; panel.screen() can still report the previous screen while a
        # multi-monitor DPI or monitor change settles.
        screen=QGuiApplication.screenAt(rect.center()) or panel.screen()
        if self.fit_pending and not maximized and not panel.isMinimized():
            self.fit_pending=False
            fitted=fit_rect(rect,screen.availableGeometry(),panel.minimumSize())
            if fitted!=rect:
                panel.setGeometry(fitted)
                rect=panel.geometry()
                screen=QGuiApplication.screenAt(rect.center()) or screen
        area=screen.availableGeometry()
        data=dict(screen=screen.name(),left=rect.x()-area.x(),top=rect.y()-area.y(),
                  width=rect.width(),height=rect.height(),maximized=maximized,collapsed=panel.collapsed)
        if data==self.last:return
        try:atomic_write_text(self.path,json.dumps(data))
        except OSError:
            logging.warning('未能保存助手窗口布局',exc_info=True)
        else:self.last=data
