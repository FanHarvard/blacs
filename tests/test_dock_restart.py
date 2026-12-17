"""Exercise tab restarts with real Qt widgets, without starting device workers."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from qtutils.qt.QtCore import QCoreApplication, QEvent
from qtutils.qt.QtWidgets import QApplication, QDockWidget, QMainWindow, QWidget
from blacs.dock_manager import DockManager
from blacs.tab_base_classes import Tab


class RestartTab:
    finalise_restart = Tab.finalise_restart

    def set_tab_icon_and_colour(self):
        # The real method repaints the tab icon; nothing to paint here.
        pass

    def __init__(self, notebook, settings, restart=False):
        self.notebook = notebook
        self.settings = settings
        self.device_name = 'device'
        self._ui = QWidget()
        notebook.addTab(self._ui, self.device_name)


class DockRestartTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_repeated_restart_preserves_dock_and_removes_temporary_containers(self):
        window = QMainWindow()
        manager = DockManager(window)
        tab = RestartTab(manager, {})
        original = manager.indexOf(tab._ui)
        sibling = manager.addTab(QWidget(), 'sibling')
        window.tabifyDockWidget(original, sibling)
        window.show()
        self.app.processEvents()
        for _ in range(5):
            # close_tab leaves a placeholder in the original dock while the
            # old device workers shut down. No workers are needed here.
            old_ui = tab._ui
            manager.removeTab(original)
            manager.insertTab(original, QWidget(), tab.device_name)
            old_ui.setParent(None)
            old_ui.deleteLater()
            tab.finalise_restart(original)
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            self.app.processEvents()
            self.assertIs(manager.indexOf(tab._ui), original)
            self.assertIs(original.widget(), tab._ui)
            self.assertEqual(set(window.findChildren(QDockWidget)), {original, sibling})
            self.assertEqual(len(manager.docks), 2)
            self.assertIn(sibling, window.tabifiedDockWidgets(original))
            self.assertEqual(bytes(window.saveState()).count('device'.encode('utf-16-be')), 1)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    unittest.main()
