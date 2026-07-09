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
from qtutils.qt.QtWidgets import QDockWidget, QTabBar
from qtutils.qt.QtCore import Qt

logger = logging.getLogger('BLACS.DockManager')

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

class DockManager(object):
    is_dock_manager = True
    
    def __init__(self, main_window):
        self.main_window = main_window
        self.docks = {}  # maps widget -> QDockWidget
        self._tab_bar = MockTabBar(main_window)
        
    def addTab(self, widget, title):
        dock = QDockWidget(title, self.main_window)
        dock.setObjectName(title)
        dock.setWidget(widget)
        dock.setAllowedAreas(Qt.AllDockWidgetAreas)
        dock.topLevelChanged.connect(
            lambda floating, dock=dock: self._on_top_level_changed(dock, floating))
        # Let the main window track dock sizes for proportional resizing
        dock.installEventFilter(self.main_window)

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
        if not floating:
            return
        # Give floating docks a native title bar with minimize/maximize buttons.
        # setWindowFlags() hides the window, so re-show it, but only if it was
        # visible: during startup restoreState() floats docks while everything
        # is still hidden, and showing them here would flash orphan windows.
        visible = dock.isVisible()
        dock.setWindowFlags(
            Qt.CustomizeWindowHint
            | Qt.Window
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowCloseButtonHint
        )
        if visible:
            dock.show()

    def tabify_all_docks(self):
        docks = list(self.docks.values())
        if len(docks) > 1:
            first = docks[0]
            for dock in docks[1:]:
                self.main_window.tabifyDockWidget(first, dock)
