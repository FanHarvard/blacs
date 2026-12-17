#####################################################################
#                                                                   #
# dock_manager.py                                                   #
#                                                                   #
# Copyright 2026, Monash University                                 #
#                                                                   #
# This file is part of the program BLACS, in the labscript suite    #
# (see http://labscriptsuite.org), and is licensed under the        #
# Simplified BSD License. See the license.txt file in the root of   #
# the project for the full license.                                 #
#                                                                   #
#####################################################################
import logging
import platform
from qtutils.qt.QtWidgets import (
    QDockWidget, QTabBar, QApplication, QFrame, QScrollArea, QStyle, QWidget
)
from qtutils.qt.QtGui import QPalette
from qtutils.qt.QtCore import (
    Qt, QEvent, QObject, QTimer, QAbstractNativeEventFilter, QByteArray
)
from labscript_utils.qtwidgets.application import FusionStyle

logger = logging.getLogger('BLACS.DockManager')

# The look of the docks. With CARD_STYLE, each tab is a framed "card" on the
# AlternateBase colour of the palette, with its header band on the Midlight
# colour, and adjacent docks are DOCK_SEPARATOR_EXTENT pixels apart. This uses
# palette roles and the Qt style rather than a style sheet, so it follows
# light/dark colour scheme changes and keeps the suite's Fusion look. Set
# CARD_STYLE = False for plain docks.
CARD_STYLE = True
DOCK_SEPARATOR_EXTENT = 8


class _MainWindowStyle(FusionStyle):
    """The suite's Fusion style with wider separators between docks. It is the
    style of the main window only (a widget's style does not apply to its
    children), which is where Qt looks up the separator width."""
    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_DockWidgetSeparatorExtent:
            return DOCK_SEPARATOR_EXTENT
        return super().pixelMetric(metric, option, widget)


def apply_card_style(widget):
    """Draw the contents of a dock (a tab's top-level widget) as a card"""
    if isinstance(widget, QFrame):
        widget.setFrameShape(QFrame.Shape.StyledPanel)
    widget.setAutoFillBackground(True)
    widget.setBackgroundRole(QPalette.ColorRole.AlternateBase)
    header = widget.findChild(QWidget, 'tab_header')
    if header is not None:
        header.setAutoFillBackground(True)
        header.setBackgroundRole(QPalette.ColorRole.Midlight)
    # Let the card show through the scroll area holding the device controls
    scroll_area = widget.findChild(QScrollArea, 'scrollArea')
    if scroll_area is not None:
        scroll_area.setFrameShape(QFrame.Shape.NoFrame)

if platform.system() == 'Windows':
    import ctypes
    from ctypes import wintypes

    GWL_EXSTYLE = -20
    WS_EX_APPWINDOW = 0x00040000
    GWLP_HWNDPARENT = -8

    WM_SYSCOMMAND = 0x0112
    WM_SETTEXT = 0x000C
    MF_STRING = 0x0
    MF_SEPARATOR = 0x800
    MF_BYCOMMAND = 0x0
    MF_CHECKED = 0x8
    MF_UNCHECKED = 0x0
    # Custom system-menu IDs must stay below 0xF000 to avoid the SC_* range
    ID_ALWAYS_ON_TOP = 0x1000
    WS_EX_TOPMOST = 0x8
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOSIZE = 0x1
    SWP_NOMOVE = 0x2
    SWP_NOACTIVATE = 0x10
    GW_OWNER = 4

    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    # On 32-bit Windows the *Ptr functions are macros, not exports
    _GetWindowLongPtrW = getattr(_user32, 'GetWindowLongPtrW', None) or _user32.GetWindowLongW
    _GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _SetWindowLongPtrW = getattr(_user32, 'SetWindowLongPtrW', None) or _user32.SetWindowLongW
    _SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.GetSystemMenu.restype = wintypes.HMENU
    _user32.GetSystemMenu.argtypes = [wintypes.HWND, wintypes.BOOL]
    _user32.AppendMenuW.restype = wintypes.BOOL
    _user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                                    ctypes.c_size_t, wintypes.LPCWSTR]
    _user32.GetMenuState.restype = wintypes.UINT
    _user32.GetMenuState.argtypes = [wintypes.HMENU, wintypes.UINT,
                                     wintypes.UINT]
    _user32.CheckMenuItem.restype = wintypes.DWORD
    _user32.CheckMenuItem.argtypes = [wintypes.HMENU, wintypes.UINT,
                                      wintypes.UINT]
    _user32.SetWindowPos.restype = wintypes.BOOL
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND,
                                     ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int,
                                     wintypes.UINT]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]

    class _SysMenuFilter(QAbstractNativeEventFilter):
        """Handles the custom "Always on top" system menu item of decorated
        floating windows."""
        def __init__(self, manager):
            QAbstractNativeEventFilter.__init__(self)
            self._manager = manager

        def nativeEventFilter(self, event_type, message):
            # event_type is a QByteArray, and message an int (PySide6) or a
            # sip.voidptr (PyQt), which int() converts
            if isinstance(event_type, QByteArray):
                event_type = event_type.data()
            if event_type == b'windows_generic_MSG':
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == WM_SYSCOMMAND and msg.wParam == ID_ALWAYS_ON_TOP:
                    self._manager._toggle_always_on_top(int(msg.hWnd))
                    return True, 0
                if msg.message == WM_SETTEXT and msg.hWnd and msg.lParam:
                    # Qt keeps retitling group windows after their active
                    # dock; block foreign titles from reaching the native
                    # title bar of registered group windows so it cannot
                    # flicker. Our own combined title passes through.
                    registered = self._manager._group_titles.get(int(msg.hWnd))
                    if (registered is not None
                            and ctypes.wstring_at(msg.lParam) != registered):
                        return True, 0
            return False, 0

class MockTabBar(object):
    def __init__(self, main_window):
        self.main_window = main_window

    def setTabIcon(self, dock_widget, icon):
        if dock_widget is None:
            return
        # The window icon doubles as the stored state icon, from which
        # freshly created tabs are re-synced (and it shows in the native
        # title bar of floating docks)
        dock_widget.setWindowIcon(icon)
        # Show the state icon on the tab displaying this dock, like the old
        # QTabWidget based layout did
        for tab_bar in self.main_window.findChildren(QTabBar):
            for index in range(tab_bar.count()):
                if tab_bar.tabText(index) == dock_widget.windowTitle():
                    tab_bar.setTabIcon(index, icon)
                    return

    def setTabTextColor(self, dock_widget, color):
        if dock_widget is None:
            return
        # Find the QTabBar displaying this dock widget's tab and set its text color
        for tab_bar in self.main_window.findChildren(QTabBar):
            for index in range(tab_bar.count()):
                if tab_bar.tabText(index) == dock_widget.windowTitle():
                    tab_bar.setTabTextColor(index, color)
                    return

class _FloatingDockWatcher(QObject):
    """Repairs floating dock decorations after Qt resets them.

    QDockWidget treats native title bar clicks and drags as dock drags and
    re-applies its own frameless window flags on release (wiping our native
    title bar, taskbar entry and cleared owner). Watch for the accompanying
    events and re-apply; _apply_floating_decorations is a no-op when the
    flags are already ours.
    """
    def __init__(self, manager):
        QObject.__init__(self)
        self._manager = manager

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.WindowTitleChange:
            # Qt retitles a group window after its active dock; put the
            # combined title back, deferred and coalesced per window:
            # mutating the window during the event dispatch is not safe
            # while Qt tears group windows down during docking operations.
            if (obj.property('_blacs_decorated_group')
                    and not obj.property('_blacs_title_pending')):
                obj.setProperty('_blacs_title_pending', True)
                QTimer.singleShot(0, lambda: self._manager._deferred_title_update(obj))
            return False
        if event.type() in (QEvent.Type.ChildAdded,
                            QEvent.Type.ChildRemoved):
            # A dock dropped onto a floating dock makes Qt move both into a
            # new floating group window (a main window child), which needs
            # the same decorations as a floating dock. Identifying it must
            # wait until construction completes: ChildAdded fires from the
            # base-class constructor, where the child still reports itself
            # as a plain QWidget (and the wrapper handed to us here does not
            # survive construction), so sweep the main window's children
            # afterwards instead. The sweep also keeps group window titles
            # up to date when tabs come and go.
            self._manager._schedule_group_window_adoption()
            return False
        if event.type() in (QEvent.Type.WinIdChange,
                            QEvent.Type.WindowStateChange,
                            QEvent.Type.WindowActivate,
                            QEvent.Type.Show):
            QTimer.singleShot(0, lambda: self._manager._reapply_decorations(obj))
        return False

class DockManager(object):
    is_dock_manager = True

    def __init__(self, main_window):
        self.main_window = main_window
        self.docks = {}  # maps widget -> QDockWidget
        self._tab_bar = MockTabBar(main_window)
        self._adopt_pending = False
        self._icon_resync_pending = False
        self._group_titles = {}  # hwnd (int) -> combined group window title
        self._floating_watcher = _FloatingDockWatcher(self)
        if CARD_STYLE:
            # Keep a reference: QWidget.setStyle() does not take ownership
            self._main_window_style = _MainWindowStyle()
            main_window.setStyle(self._main_window_style)
        # Watch the main window's ChildAdded events for the group windows Qt
        # creates when a dock is dropped onto a floating dock
        main_window.installEventFilter(self._floating_watcher)
        if platform.system() == 'Windows':
            # Route clicks on the "Always on top" system menu item of
            # decorated floating windows (see _release_native_owner)
            self._sysmenu_filter = _SysMenuFilter(self)
            app = QApplication.instance()
            if app is not None:
                app.installNativeEventFilter(self._sysmenu_filter)

    def addTab(self, widget, title):
        dock = self._empty_dock(title)
        if dock is not None:
            # A tab being restarted re-adds itself under the same name: reuse
            # its dock, which keeps its place in the layout, rather than
            # adding a second dock with the same object name.
            for w, d in list(self.docks.items()):
                if d is dock:
                    del self.docks[w]
            dock.setWidget(widget)
            dock.setWindowTitle(title)
            self.docks[widget] = dock
            if CARD_STYLE:
                apply_card_style(widget)
            widget.show()
            return dock
        dock = QDockWidget(title, self.main_window)
        dock.setObjectName(title)
        dock.setWidget(widget)
        dock.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
        dock.topLevelChanged.connect(
            lambda floating, dock=dock: self._on_top_level_changed(dock, floating))
        dock.visibilityChanged.connect(
            lambda visible, dock=dock: self._on_visibility_changed(dock, visible))
        # Let the main window track dock sizes for proportional resizing
        dock.installEventFilter(self.main_window)
        dock.installEventFilter(self._floating_watcher)

        self.docks[widget] = dock
        if CARD_STYLE:
            apply_card_style(widget)
        self.main_window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        widget.show()
        return dock
        
    def _empty_dock(self, title):
        for dock in self.main_window.findChildren(QDockWidget):
            if dock.objectName() == title and dock.widget() is None:
                return dock
        return None

    def indexOf(self, widget):
        if widget in self.docks:
            return self.docks[widget]
        for w, dock in self.docks.items():
            if w == widget or dock.widget() == widget:
                return dock
        return None
        
    def tabBar(self):
        return self._tab_bar
        
    def removeTab(self, dock, delete=False):
        if dock is None:
            return
        widget = dock.widget()
        if widget in self.docks:
            del self.docks[widget]
        # Keep the original dock during restart so its layout can be reused.
        dock.setWidget(None)
        if delete:
            # A temporary dock created by the restarted tab has no layout to
            # preserve. Detach its widget before deleting the container.
            if widget is not None:
                widget.setParent(None)
            # Qt can retain removed docks as restoreState placeholders. Do
            # not save a second placeholder with the real device's name.
            dock.setObjectName('')
            self.main_window.removeDockWidget(dock)
            dock.hide()
            dock.setParent(None)
            dock.deleteLater()
        
    def insertTab(self, dock, widget, title):
        if dock is None:
            return
        # The restart placeholder may already have been deleted by the caller.
        # Remove its mapping without dereferencing the old Qt widget.
        for old_widget, old_dock in list(self.docks.items()):
            if old_dock is dock:
                del self.docks[old_widget]
        dock.setWidget(widget)
        dock.setWindowTitle(title)
        self.docks[widget] = dock
        widget.show()
        
    def setCurrentWidget(self, widget):
        dock = self.indexOf(widget)
        if dock is not None:
            dock.raise_()
            dock.show()
            
    def widget(self, dock):
        if dock is not None:
            return dock.widget()
        return None

    def _on_top_level_changed(self, dock, floating):
        if floating and dock.isVisible():
            self._reapply_decorations(dock)

    def _on_visibility_changed(self, dock, visible):
        # Docks restored as floating while the main window was still hidden
        # get their decorations once they first become visible.
        if visible and dock.isFloating():
            self._reapply_decorations(dock)
        # Tabifying/untabifying/tab switches all land here: give any freshly
        # created tabs their state icons back
        self._schedule_tab_icon_resync()

    def refresh_floating_docks(self):
        for dock in list(self.docks.values()):
            self._reapply_decorations(dock)
        # Sweep group windows too, e.g. ones recreated by restoreState()
        self._adopt_group_windows()
        self._schedule_tab_icon_resync()

    def floating_windows(self):
        """All docked-out windows: floating docks and non-empty dock group
        windows, as (title, widget) pairs."""
        result = []
        for dock in list(self.docks.values()):
            try:
                if dock.isFloating() and dock.isVisible():
                    result.append((dock.windowTitle(), dock))
            except RuntimeError:
                continue
        for child in self.main_window.children():
            if (child.isWidgetType()
                    and child.metaObject().className() == 'QDockWidgetGroupWindow'):
                try:
                    if child.isVisible() and child.findChildren(QDockWidget):
                        result.append((child.windowTitle(), child))
                except RuntimeError:
                    continue
        return result

    def _schedule_tab_icon_resync(self):
        if not self._icon_resync_pending:
            self._icon_resync_pending = True
            QTimer.singleShot(0, self._resync_tab_icons)

    def _resync_tab_icons(self):
        if not self._input_settled():
            QTimer.singleShot(150, self._resync_tab_icons)
            return
        self._icon_resync_pending = False
        # Tabs created after tabify/drag start out iconless; fill empty tab
        # icons from the state icons stored on the docks. The isNull guard
        # keeps this write-free at steady state.
        docks_by_title = {}
        for dock in list(self.docks.values()):
            try:
                if not dock.windowIcon().isNull():
                    docks_by_title[dock.windowTitle()] = dock
            except RuntimeError:
                continue
        for tab_bar in self.main_window.findChildren(QTabBar):
            for index in range(tab_bar.count()):
                if tab_bar.tabIcon(index).isNull():
                    dock = docks_by_title.get(tab_bar.tabText(index))
                    if dock is not None:
                        tab_bar.setTabIcon(index, dock.windowIcon())

    def _input_settled(self):
        # Dock transitions happen during drags: never mutate ephemeral
        # group windows while a mouse button is down, or deferred work can
        # interleave with Qt dismantling a group window mid-drag (native
        # crash in QtCore observed).
        app = QApplication.instance()
        return app is None or not app.mouseButtons()

    def _schedule_group_window_adoption(self):
        if not self._adopt_pending:
            self._adopt_pending = True
            QTimer.singleShot(0, self._adopt_group_windows)

    def _adopt_group_windows(self):
        if not self._input_settled():
            # Keep the pending flag set so new requests coalesce into the
            # rescheduled run
            self._adopt_pending = True
            QTimer.singleShot(150, self._adopt_group_windows)
            return
        self._adopt_pending = False
        for child in self.main_window.children():
            if (not child.isWidgetType()
                    or child.metaObject().className() != 'QDockWidgetGroupWindow'):
                continue
            if not child.property('_blacs_decorated_group'):
                child.setProperty('_blacs_decorated_group', True)
                child.installEventFilter(self._floating_watcher)
            self._reapply_decorations(child)
        # Group windows get their own tab bars; fill in any missing icons
        self._schedule_tab_icon_resync()

    def _reapply_decorations(self, w):
        if w is self.main_window:
            return
        if not self._input_settled():
            QTimer.singleShot(150, lambda: self._reapply_decorations(w))
            return
        try:
            if not isinstance(w, QDockWidget) and not w.findChildren(QDockWidget):
                # Qt parks emptied group windows hidden for reuse; decorating
                # (and in particular re-showing) one would resurrect it as a
                # phantom empty window.
                return
            floating = w.isFloating() if isinstance(w, QDockWidget) else w.isWindow()
            if not floating or not w.isVisible() or w.isMinimized():
                # Repairing while minimized would recreate the native window
                # and could pull it out of the taskbar; the Show /
                # WindowStateChange on restore triggers the repair instead.
                return
        except RuntimeError:
            return  # C++ object deleted
        self._apply_floating_decorations(w)
        if not isinstance(w, QDockWidget):
            self._update_group_window_title(w)

    def _deferred_title_update(self, gw):
        if not self._input_settled():
            # Leave _blacs_title_pending set so further title changes keep
            # coalescing into the rescheduled run
            QTimer.singleShot(150, lambda: self._deferred_title_update(gw))
            return
        try:
            gw.setProperty('_blacs_title_pending', False)
        except RuntimeError:
            return  # C++ object deleted
        self._update_group_window_title(gw)

    def _update_group_window_title(self, gw):
        # Qt titles a group window after its active dock; show every
        # contained tab instead, in tab bar order where available. With fewer
        # than two docks Qt's own title is already right, and not fighting
        # over it lets the window settle.
        try:
            docks = gw.findChildren(QDockWidget)
            if len(docks) < 2:
                return
            tab_bar = gw.findChild(QTabBar)
            if tab_bar is not None and tab_bar.count() == len(docks):
                titles = [tab_bar.tabText(i) for i in range(tab_bar.count())]
            else:
                # Mid-transition the tab bar lags the dock set; dock order is
                # always truthful
                titles = [d.windowTitle() for d in docks]
            title = ', '.join(t for t in titles if t)
            if not title:
                return
            if platform.system() == 'Windows':
                # Register the combined title so the native event filter can
                # block foreign WM_SETTEXTs (see _SysMenuFilter). Refresh
                # even when the title is already right: the native window
                # (and so the hwnd) may have been recreated. Registering
                # before setWindowTitle() ensures our own write is never the
                # one blocked.
                self._group_titles[int(gw.winId())] = title
                for hwnd in list(self._group_titles):
                    if not _user32.IsWindow(wintypes.HWND(hwnd)):
                        del self._group_titles[hwnd]
            if gw.windowTitle() != title:
                gw.setWindowTitle(title)
        except RuntimeError:
            pass

    def _apply_floating_decorations(self, dock):
        # Give floating docks and dock group windows a native title bar with
        # minimize/maximize buttons. Skip if already applied: setWindowFlags()
        # recreates the native window, which would abort an in-progress drag.
        if not (dock.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint):
            dock.setWindowFlags(
                Qt.WindowType.CustomizeWindowHint
                | Qt.WindowType.Window
                | Qt.WindowType.WindowMinimizeButtonHint
                | Qt.WindowType.WindowMaximizeButtonHint
                | Qt.WindowType.WindowCloseButtonHint
            )
            # setWindowFlags() hides the window; re-show it
            dock.show()
        self._release_native_owner(dock)

    def _release_native_owner(self, dock):
        # A floating dock or dock group window is natively an owned window:
        # always above its owner, no taskbar button, and it minimizes to the
        # desktop corner. Give it its own (grouped) taskbar entry and let the
        # main window rise above it by clearing the owner.
        if platform.system() != 'Windows':
            return
        # Every write below is guarded by a read: reapplying to an already
        # correct window must be a pure read, or the events the writes
        # generate would keep scheduling further sweeps and give Qt fresh
        # occasions to fight over the window title.
        hwnd = int(dock.winId())
        exstyle = _GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if not exstyle & WS_EX_APPWINDOW:
            _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, exstyle | WS_EX_APPWINDOW)
        if _user32.GetWindow(wintypes.HWND(hwnd), GW_OWNER):
            _SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, 0)
        # Add an "Always on top" toggle to the native system menu (the menu
        # is recreated with the native window, so re-add if absent), and
        # re-assert the topmost state, which is also lost on recreation.
        menu = _user32.GetSystemMenu(wintypes.HWND(hwnd), False)
        state = None
        if menu:
            state = _user32.GetMenuState(menu, ID_ALWAYS_ON_TOP, MF_BYCOMMAND)
            if state == 0xFFFFFFFF:
                _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                _user32.AppendMenuW(menu, MF_STRING, ID_ALWAYS_ON_TOP, "Always on top")
                state = MF_UNCHECKED
        on_top = bool(dock.property('_blacs_always_on_top'))
        if bool(exstyle & WS_EX_TOPMOST) != on_top:
            _user32.SetWindowPos(wintypes.HWND(hwnd),
                                 wintypes.HWND(HWND_TOPMOST if on_top else HWND_NOTOPMOST),
                                 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        if menu and bool(state & MF_CHECKED) != on_top:
            _user32.CheckMenuItem(menu, ID_ALWAYS_ON_TOP,
                                  MF_BYCOMMAND | (MF_CHECKED if on_top else MF_UNCHECKED))

    def _toggle_always_on_top(self, hwnd):
        w = self._widget_for_hwnd(hwnd)
        if w is None:
            return
        on_top = not bool(w.property('_blacs_always_on_top'))
        w.setProperty('_blacs_always_on_top', on_top)
        _user32.SetWindowPos(wintypes.HWND(hwnd),
                             wintypes.HWND(HWND_TOPMOST if on_top else HWND_NOTOPMOST),
                             0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        menu = _user32.GetSystemMenu(wintypes.HWND(hwnd), False)
        if menu:
            _user32.CheckMenuItem(menu, ID_ALWAYS_ON_TOP,
                                  MF_BYCOMMAND | (MF_CHECKED if on_top else MF_UNCHECKED))

    def _widget_for_hwnd(self, hwnd):
        for dock in list(self.docks.values()):
            try:
                if dock.isFloating() and int(dock.winId()) == hwnd:
                    return dock
            except RuntimeError:
                continue
        for child in self.main_window.children():
            if (child.isWidgetType()
                    and child.metaObject().className() == 'QDockWidgetGroupWindow'):
                try:
                    if int(child.winId()) == hwnd:
                        return child
                except RuntimeError:
                    continue
        return None

    def tabify_all_docks(self):
        docks = list(self.docks.values())
        if len(docks) > 1:
            first = docks[0]
            for dock in docks[1:]:
                self.main_window.tabifyDockWidget(first, dock)
