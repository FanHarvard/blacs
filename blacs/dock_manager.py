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
from qtutils.qt.QtWidgets import QDockWidget, QTabBar
from qtutils.qt.QtCore import Qt, QEvent, QObject, QTimer

logger = logging.getLogger('BLACS.DockManager')

if platform.system() == 'Windows':
    import ctypes
    from ctypes import wintypes

    GWL_EXSTYLE = -20
    WS_EX_APPWINDOW = 0x00040000
    GWLP_HWNDPARENT = -8

    _user32 = ctypes.WinDLL('user32', use_last_error=True)
    # On 32-bit Windows the *Ptr functions are macros, not exports
    _GetWindowLongPtrW = getattr(_user32, 'GetWindowLongPtrW', None) or _user32.GetWindowLongW
    _GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _SetWindowLongPtrW = getattr(_user32, 'SetWindowLongPtrW', None) or _user32.SetWindowLongW
    _SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]

class MockTabBar(object):
    def __init__(self, main_window):
        self.main_window = main_window

    def setTabIcon(self, dock_widget, icon):
        if dock_widget is not None:
            dock_widget.setWindowIcon(icon)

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
        if event.type() == QEvent.Type.ChildAdded:
            child = event.child()
            if child is not None and child.isWidgetType():
                # A dock dropped onto a floating dock makes Qt move both into
                # a new floating group window (a main window child), which
                # needs the same decorations as a floating dock. Identifying
                # it must wait until construction completes: ChildAdded fires
                # from the base-class constructor, where the child still
                # reports itself as a plain QWidget (and the wrapper handed
                # to us here does not survive construction), so sweep the
                # main window's children afterwards instead.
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
        self._floating_watcher = _FloatingDockWatcher(self)
        # Watch the main window's ChildAdded events for the group windows Qt
        # creates when a dock is dropped onto a floating dock
        main_window.installEventFilter(self._floating_watcher)

    def addTab(self, widget, title):
        dock = QDockWidget(title, self.main_window)
        dock.setObjectName(title)
        dock.setWidget(widget)
        dock.setAllowedAreas(Qt.AllDockWidgetAreas)
        dock.topLevelChanged.connect(
            lambda floating, dock=dock: self._on_top_level_changed(dock, floating))
        dock.visibilityChanged.connect(
            lambda visible, dock=dock: self._on_visibility_changed(dock, visible))
        # Let the main window track dock sizes for proportional resizing
        dock.installEventFilter(self.main_window)
        dock.installEventFilter(self._floating_watcher)

        self.docks[widget] = dock
        self.main_window.addDockWidget(Qt.RightDockWidgetArea, dock)
        widget.show()
        return dock
        
    def indexOf(self, widget):
        if widget in self.docks:
            return self.docks[widget]
        for w, dock in self.docks.items():
            if w == widget or dock.widget() == widget:
                return dock
        return None
        
    def tabBar(self):
        return self._tab_bar
        
    def removeTab(self, dock):
        if dock is None:
            return
        widget = dock.widget()
        if widget in self.docks:
            del self.docks[widget]
        # Remove the widget from the dock, but do not delete the dock
        dock.setWidget(None)
        
    def insertTab(self, dock, widget, title):
        if dock is None:
            return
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
            self._apply_floating_decorations(dock)

    def _on_visibility_changed(self, dock, visible):
        # Docks restored as floating while the main window was still hidden
        # get their decorations once they first become visible.
        if visible and dock.isFloating():
            self._apply_floating_decorations(dock)

    def refresh_floating_docks(self):
        for dock in list(self.docks.values()):
            self._reapply_decorations(dock)
        # Sweep group windows too, e.g. ones recreated by restoreState()
        self._adopt_group_windows()

    def _schedule_group_window_adoption(self):
        if not self._adopt_pending:
            self._adopt_pending = True
            QTimer.singleShot(0, self._adopt_group_windows)

    def _adopt_group_windows(self):
        self._adopt_pending = False
        for child in self.main_window.children():
            if (not child.isWidgetType()
                    or child.metaObject().className() != 'QDockWidgetGroupWindow'):
                continue
            if not child.property('_blacs_decorated_group'):
                child.setProperty('_blacs_decorated_group', True)
                child.installEventFilter(self._floating_watcher)
            self._reapply_decorations(child)

    def _reapply_decorations(self, w):
        if w is self.main_window:
            return
        try:
            floating = w.isFloating() if isinstance(w, QDockWidget) else w.isWindow()
            if not floating or not w.isVisible() or w.isMinimized():
                # Repairing while minimized would recreate the native window
                # and could pull it out of the taskbar; the Show /
                # WindowStateChange on restore triggers the repair instead.
                return
        except RuntimeError:
            return  # C++ object deleted
        self._apply_floating_decorations(w)

    def _apply_floating_decorations(self, dock):
        # Give floating docks and dock group windows a native title bar with
        # minimize/maximize buttons. Skip if already applied: setWindowFlags()
        # recreates the native window, which would abort an in-progress drag.
        if not (dock.windowFlags() & Qt.WindowMaximizeButtonHint):
            dock.setWindowFlags(
                Qt.CustomizeWindowHint
                | Qt.Window
                | Qt.WindowMinimizeButtonHint
                | Qt.WindowMaximizeButtonHint
                | Qt.WindowCloseButtonHint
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
        hwnd = int(dock.winId())
        exstyle = _GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        _SetWindowLongPtrW(hwnd, GWL_EXSTYLE, exstyle | WS_EX_APPWINDOW)
        _SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, 0)

    def tabify_all_docks(self):
        docks = list(self.docks.values())
        if len(docks) > 1:
            first = docks[0]
            for dock in docks[1:]:
                self.main_window.tabifyDockWidget(first, dock)
