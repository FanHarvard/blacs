#####################################################################
#                                                                   #
# __main__.py                                                       #
#                                                                   #
# Copyright 2013, Monash University                                 #
#                                                                   #
# This file is part of the program BLACS, in the labscript suite    #
# (see http://labscriptsuite.org), and is licensed under the        #
# Simplified BSD License. See the license.txt file in the root of   #
# the project for the full license.                                 #
#                                                                   #
#####################################################################
'''BLACS GUI and supporting code
'''
import labscript_utils.excepthook

import os

# Associate app windows with OS menu shortcuts:
import desktop_app
desktop_app.set_process_appid('blacs')


# Splash screen
from labscript_utils.splash import Splash
splash = Splash(os.path.join(os.path.dirname(__file__), 'blacs.svg'))
splash.show()

splash.update_text('importing standard library modules')
import faulthandler
import subprocess
import sys
import time
from pathlib import Path
import platform
import importlib.metadata
WINDOWS = platform.system() == 'Windows'

# No splash update for Qt - the splash code has already imported it:
from qtutils import inmain_decorator, inmain_later, inmain, inthread, UiLoader
import qtutils.icons  # import has side-effects we rely on
from qtutils.qt.QtCore import QTimer, Qt, qVersion, QEvent, QByteArray
from qtutils.qt.QtGui import QIcon, QColor, QPalette
from qtutils.qt.QtWidgets import (
    QMainWindow,
    QTabWidget,
    QToolButton,
    QMessageBox,
    QFileDialog,
    QApplication,
    QWidget,
    QDockWidget
)
from qtutils.qt import QT_ENV
PYQT_VERSION_STR = importlib.metadata.version(QT_ENV)


splash.update_text("importing zmq and zprocess")
import zmq
import zprocess
from zprocess import raise_exception_in_thread
import zprocess.locking


splash.update_text('importing h5_lock and h5py')
import labscript_utils.h5_lock, h5py


splash.update_text('importing labscript suite modules')
import labscript_utils
from labscript_utils.ls_zprocess import ProcessTree, ZMQServer
from labscript_utils.setup_logging import setup_logging
import labscript_utils.shared_drive
import blacs


process_tree = ProcessTree.instance()
process_tree.zlock_client.set_process_name('BLACS')


# Setup logging
logger = setup_logging('BLACS')
labscript_utils.excepthook.set_logger(logger)

# Dump the Python-side stack of native crashes next to the BLACS log. The
# file handler may live on an ancestor logger, so walk up to the root.
_faulthandler_dir = None
_search_logger = logger
while _search_logger is not None and _faulthandler_dir is None:
    for handler in _search_logger.handlers:
        if hasattr(handler, 'baseFilename'):
            _faulthandler_dir = os.path.dirname(handler.baseFilename)
            break
    _search_logger = _search_logger.parent
if _faulthandler_dir is None:
    _default_log_dir = Path.home() / 'labscript-suite' / 'logs'
    if _default_log_dir.is_dir():
        _faulthandler_dir = str(_default_log_dir)
if _faulthandler_dir is not None:
    _faulthandler_file = open(
        os.path.join(_faulthandler_dir, 'BLACS_faulthandler.log'), 'a')
    faulthandler.enable(_faulthandler_file)

logger.info(f'Python version {sys.version}')
logger.info(f'Platform: {sys.platform}')
logger.info(f'windows version: {sys.getwindowsversion() if WINDOWS else None}')
logger.info(f'PyZMQ version: {zmq.__version__}')
logger.info(f'ZMQ version: {zmq.zmq_version()}')
logger.info(f'h5py version: {h5py.version.info}')
logger.info(f'Qt enviroment: {QT_ENV}')
logger.info(f'PySide/PyQt version: {PYQT_VERSION_STR}')
logger.info(f'Qt version: {qVersion()}')
logger.info(f'qtutils version: {qtutils.__version__}')
logger.info(f'zprocess version: {zprocess.__version__}')
logger.info(f'labscript_utils version: {labscript_utils.__version__}')
logger.info(f'BLACS version: {blacs.__version__}')

# Connection Table Code
from labscript_utils.connections import ConnectionTable
#Draggable Tab Widget Code
from blacs.dock_manager import DockManager
# Lab config code
from labscript_utils.labconfig import LabConfig
from labscript_profile import hostname
# Analysis Submission code
from blacs.analysis_submission import AnalysisSubmission
# Queue Manager Code
from blacs.experiment_queue import QueueManager, QueueTreeview
# Module containing hardware compatibility:
from labscript_utils import device_registry
# Save/restore frontpanel code
from blacs.front_panel_settings import FrontPanelSettings
# Notifications system
from blacs.notifications import Notifications
# Preferences system
from labscript_utils.settings import Settings
#import settings_pages
import blacs.plugins as plugins

from blacs import BLACS_DIR


class BLACSWindow(QMainWindow):

    _startup_dock_state = None
    _dock_sizes = None
    _dock_ref_size = None
    _dock_capture_pending = False
    _dock_capture_suppressed_until = 0.0

    def closeEvent(self, event):
        if self.blacs.exit_complete:
            event.accept()
            if self.blacs._relaunch:
                logger.info('relaunching BLACS after quit')
                subprocess.Popen([sys.executable] + sys.argv)
        else:
            event.ignore()
            logger.info('destroy called')
            if not self.blacs.exiting:
                self.blacs.exiting = True
                self.blacs.queue.manager_running = False
                self.blacs.settings.close()
                experiment_server.shutdown()
                for module_name, plugin in self.blacs.plugins.items():
                    try:
                        plugin.close()
                    except Exception as e:
                        logger.error('Could not close plugin %s. Error was: %s'%(module_name,str(e)))

                inmain_later(self.blacs.on_save_exit)

            QTimer.singleShot(100,self.close)

    def resizeEvent(self, event):
        # While the window is being realised at startup, maximize and DPI
        # scaling arrive as resize events after show(); re-apply the saved
        # dock layout so it is laid out against the final geometry.
        if self._startup_dock_state is not None:
            self.restoreState(self._startup_dock_state)
        elif self._dock_sizes and self._dock_ref_size is not None:
            # Scale docks with the window so the dock/central proportions
            # survive maximizing and un-maximizing, rather than all extra
            # width going to the central widget. Sizes come from the last
            # deferred capture: by the time this handler runs the docks have
            # already been re-laid-out for the new window size, and docks
            # behind the current tab report stale geometry, so live sizes
            # cannot be used. Heights are left alone: Qt already scales
            # stacked docks proportionally in the vertical direction.
            new, ref = event.size(), self._dock_ref_size
            try:
                docks = [d for d in self._dock_sizes
                         if not d.isFloating() and not d.isHidden()]
            except RuntimeError:
                # A dock has been deleted since the last capture
                docks = []
                self._dock_sizes = None
            if docks and ref.width() > 0:
                # Always re-assert the target widths, even at scale 1.0: the
                # current layout may have been distorted by minimum-size
                # clamping at a smaller window size, and the stored baseline
                # is deliberately not updated by window-driven relayouts.
                scale = new.width() / ref.width()
                self.resizeDocks(
                    docks,
                    [round(self._dock_sizes[d][0] * scale) for d in docks],
                    Qt.Horizontal,
                )
        # The stored dock sizes are the user's intended proportions and must
        # only be updated by out-of-band dock resizes (separator drags and
        # the like), never by window-driven relayouts: those include
        # minimum-size clamping, which would make a distorted small-window
        # layout the new scaling baseline. The relayout's dock resize events
        # (and hence the captures they schedule) can trail the window resize
        # by several event-loop turns, so suppress captures for a short
        # window of time rather than a single deferred capture.
        self._dock_capture_suppressed_until = time.monotonic() + 0.2
        return super().resizeEvent(event)

    def eventFilter(self, obj, event):
        # Installed on each dock by DockManager.addTab: track dock size
        # changes (e.g. the user dragging a separator) so the proportional
        # scaling in resizeEvent works from up-to-date sizes.
        if event.type() == QEvent.Type.Resize and isinstance(obj, QDockWidget):
            self._schedule_dock_size_capture()
        return super().eventFilter(obj, event)

    def _schedule_dock_size_capture(self):
        if not self._dock_capture_pending:
            self._dock_capture_pending = True
            QTimer.singleShot(0, self._capture_dock_sizes)

    def _capture_dock_sizes(self):
        self._dock_capture_pending = False
        if time.monotonic() < self._dock_capture_suppressed_until:
            # Triggered by a window-driven relayout; keep the previous sizes
            return
        # visibleRegion() distinguishes the current tab of a tabbed dock
        # group from the ones behind it, whose stale geometry must not be
        # captured; it is only valid once layout and painting have settled,
        # hence the deferred capture.
        sizes = {d: (d.width(), d.height())
                 for d in self.findChildren(QDockWidget)
                 if not d.isFloating() and not d.isHidden()
                 and not d.visibleRegion().isEmpty()}
        if sizes:
            self._dock_sizes = sizes
            self._dock_ref_size = self.size()

    def changeEvent(self, event):
        
        # theme update only for PySide6/PyQt6
        if (QT_ENV.endswith('6')
            and (event.type() == QEvent.Type.ApplicationPaletteChange
            or event.type() == QEvent.Type.StyleChange)):

            for widget in self.findChildren(QWidget):
                # Complex widgets, like TreeView and TableView require triggering styleSheet and palette updates
                widget.setStyleSheet(widget.styleSheet())
                widget.setPalette(widget.palette())
            # tab header text colors have to be done explicitly by tab
            # because they use setTabTextColor
            app = QApplication.instance()
            self.blacs.update_all_tab_icon_and_text(
                app.palette().color(QPalette.ColorRole.Text)
            )

        return super().changeEvent(event)


class EasterEggButton(QToolButton):
    def __init__(self):
        QToolButton.__init__(self)
        self.setFixedSize(24, 24) # Ensure we're the same size as the other buttons
        self.icon_atom = QIcon(':qtutils/custom/atom')
        self.icon_smiley = QIcon(':qtutils/fugue/smiley-lol')
        self.icon_none = QIcon(None)
        self.icon_mouse_over = self.icon_atom
        self.clicked.connect(self.on_click)

    def enterEvent(self, event):
        """Make the icon only visible on mouse-over"""
        self.setIcon(self.icon_mouse_over)
        return QToolButton.enterEvent(self, event)

    def leaveEvent(self, event):
        if self.icon_mouse_over is self.icon_atom:
            self.setIcon(self.icon_none)
        return QToolButton.leaveEvent(self, event)

    def on_click(self):
        """Run Measure Ball"""
        # Change icon so the user knows something happened, since the game can take a
        # few seconds to start
        self.icon_mouse_over = self.icon_smiley
        self.setIcon(self.icon_mouse_over)
        # Ensure they can't run the game twice at once:
        self.setEnabled(False)
        # Wait for the subprocess in a thread so that we know when it quits:
        inthread(self.run_measure_ball)

    def run_measure_ball(self):
        try:
            from subprocess import check_call
            MEASURE_BALL = os.path.join(BLACS_DIR, 'measure_ball', 'RabiBall.exe')
            if not WINDOWS:
                try:
                    check_call(['wine', '--version'])
                except OSError:
                    msg = 'Game cannot be run on Linux or OSX unless WINE is installed'
                    main_window = inmain(self.window)
                    inmain(QMessageBox.warning, main_window, 'BLACS', msg)
                    return
                else:
                    cmd = ['wine', MEASURE_BALL]
            else:
                cmd = [MEASURE_BALL]
            check_call(cmd, cwd=os.path.dirname(MEASURE_BALL))
        finally:
            # Remove smiley, go back to hiding if mouse not over button:
            self.icon_mouse_over = self.icon_atom
            inmain(self.setIcon, self.icon_none)
            inmain(self.setEnabled, True)


class BLACS(object):

    tab_widget_ids = 7

    def __init__(self,application):
        splash.update_text('loading graphical interface')
        self.qt_application = application
        #self.qt_application.aboutToQuit.connect(self.destroy)
        self._relaunch = False
        self._restore_maximized = False
        self._saved_dock_state = None
        self.exiting = False
        self.exit_complete = False

        logger.info('Loading BLACS ui')
        #self.ui = BLACSWindow(self).ui
        loader = UiLoader()
        loader.registerCustomWidget(QueueTreeview)
        #loader.registerCustomPromotion('BLACS',BLACSWindow)
        self.ui = loader.load(os.path.join(BLACS_DIR, 'main.ui'), BLACSWindow())
        logger.info('BLACS ui loaded')
        self.ui.blacs=self
        self.tab_widgets = {}
        self.exp_config = exp_config # Global variable
        self.settings_path = settings_path # Global variable
        self.connection_table = connection_table # Global variable
        self.connection_table_h5file = self.exp_config.get('paths','connection_table_h5')
        self.connection_table_labscript = self.exp_config.get('paths','connection_table_py')

        # Setup the UI
        # Configure docking options on QMainWindow
        self.ui.setDockNestingEnabled(True)
        dock_options = QMainWindow.AnimatedDocks | QMainWindow.AllowNestedDocks | QMainWindow.AllowTabbedDocks
        if hasattr(QMainWindow, 'GroupedDragging'):
            dock_options |= QMainWindow.GroupedDragging
        self.ui.setDockOptions(dock_options)
        # Show the tab bar of tabbed docks above the docks, like the old
        # QTabWidget based layout, rather than at the bottom of the dock area
        self.ui.setTabPosition(Qt.AllDockWidgetAreas, QTabWidget.North)

        # Reparent the queue widget to bypass splitters
        queue_widget = self.ui.verticalLayoutWidget_2
        self.ui.verticalLayout_12.addWidget(queue_widget)
        self.ui.main_splitter.setParent(None)
        self.ui.main_splitter.deleteLater()

        self.tablist = {}
        self.panes = {}
        self.settings_dict = {}

        splash.update_text('loading device front panel settings')
        # Find which devices are connected to BLACS, and what their labscript class names are:
        logger.info('finding connected devices in connection table')
        self.attached_devices = self.connection_table.get_attached_devices()

        # Get settings to restore
        logger.info('Loading front panel settings')
        self.front_panel_settings = FrontPanelSettings(self.settings_path, self.connection_table)
        self.front_panel_settings.setup(self)
        settings,question,error,tab_data = self.front_panel_settings.restore()

        # TODO: handle question/error cases

        logger.info('restoring window data')
        self.restore_window(tab_data)

        splash.update_text('creating device tabs...')
        # Create the DockManager and compatibility mapping
        logger.info('Creating DockManager')
        self.dock_manager = DockManager(self.ui)
        self.tab_widgets = {0: self.dock_manager, 1: self.dock_manager, 2: self.dock_manager, 3: self.dock_manager}

        # Style the dock widgets so that each device block reads as a single
        # 'card': the contents (device title, toolbar and controls) sit on one
        # bordered palette(alternate-base) surface, like the tab pages of the old
        # QTabWidget based layout, with a shaded title band on top. Tabs of
        # tabbed docks get a bordered, raised look so the selected one is
        # obvious. Dock separators stay transparent to keep space between cards.
        self.ui.setStyleSheet(self.ui.styleSheet() + "\n" + """
            QDockWidget #tab_header {
                background-color: palette(midlight);
                border-bottom: 1px solid palette(mid);
            }
            QDockWidget > .QFrame {
                background-color: palette(alternate-base);
                border: 1px solid palette(mid);
            }
            QDockWidget QScrollArea,
            QDockWidget QScrollArea > QWidget > QWidget {
                background: transparent;
                border: none;
            }
            QDockWidget::title {
                background: palette(midlight);
                border: 1px solid palette(mid);
                padding: 3px 6px;
            }
            QTabBar::tab {
                padding: 6px 12px;
                margin-right: 2px;
                border: 1px solid palette(mid);
                border-top-left-radius: 3px;
                border-top-right-radius: 3px;
                background: palette(window);
            }
            QTabBar::tab:selected {
                background: palette(alternate-base);
            }
            QTabBar::tab:!selected {
                margin-top: 3px;
            }
            QMainWindow::separator {
                background: transparent;
                width: 8px;
                height: 8px;
            }
        """)

        logger.info('Instantiating devices')
        self.failed_device_settings = {}
        for device_name, labscript_device_class_name in list(self.attached_devices.items()):
            try:
                self.settings_dict.setdefault(device_name,{"device_name":device_name})
                # add common keys to settings:
                self.settings_dict[device_name]["connection_table"] = self.connection_table
                self.settings_dict[device_name]["front_panel_settings"] = settings[device_name] if device_name in settings else {}
                self.settings_dict[device_name]["saved_data"] = tab_data[device_name]['data'] if device_name in tab_data else {}
                # Instantiate the device
                logger.info('instantiating %s'%device_name)
                TabClass = device_registry.get_BLACS_tab(labscript_device_class_name)
                self.tablist[device_name] = TabClass(self.tab_widgets[0],self.settings_dict[device_name])
            except Exception:
                self.failed_device_settings[device_name] = {"front_panel": self.settings_dict[device_name]["front_panel_settings"], "save_data": self.settings_dict[device_name]["saved_data"]}
                del self.settings_dict[device_name]
                del self.attached_devices[device_name]
                self.connection_table.remove_device(device_name)
                raise_exception_in_thread(sys.exc_info())

        splash.update_text('instantiating plugins')
        logger.info('Instantiating plugins')
        # setup the plugin system
        settings_pages = []
        self.plugins = {}
        plugin_settings = eval(tab_data['BLACS settings']['plugin_data']) if 'plugin_data' in tab_data['BLACS settings'] else {}
        for module_name, module in plugins.modules.items():
            try:
                # instantiate the plugin
                self.plugins[module_name] = module.Plugin(plugin_settings[module_name] if module_name in plugin_settings else {})
            except Exception:
                logger.exception('Could not instantiate plugin \'%s\'. Skipping' % module_name)

        logger.info('creating plugin tabs')
        # setup the plugin tabs
        for module_name, plugin in self.plugins.items():
            try:
                if hasattr(plugin, 'get_tab_classes'):
                    tab_dict = {}

                    for tab_name, TabClass in plugin.get_tab_classes().items():
                        settings_key = "{}: {}".format(module_name, tab_name)
                        self.settings_dict.setdefault(settings_key, {"tab_name": tab_name})
                        self.settings_dict[settings_key]["front_panel_settings"] = settings[settings_key] if settings_key in settings else {}
                        self.settings_dict[settings_key]["saved_data"] = tab_data[settings_key]['data'] if settings_key in tab_data else {}

                        self.tablist[settings_key] = TabClass(self.tab_widgets[0], self.settings_dict[settings_key])
                        tab_dict[tab_name] = self.tablist[settings_key]

                    if hasattr(plugin, 'tabs_created'):
                        plugin.tabs_created(tab_dict)

            except Exception:
                logger.exception('Could not instantiate tab for plugin \'%s\'. Skipping')

        logger.info('reordering tabs')
        self.order_tabs(tab_data)

        splash.update_text("initialising analysis submission")
        logger.info('starting analysis submission thread')
        # setup analysis submission
        self.analysis_submission = AnalysisSubmission(self,self.ui)
        if 'analysis_data' not in tab_data['BLACS settings']:
            tab_data['BLACS settings']['analysis_data'] = {}
        else:
            tab_data['BLACS settings']['analysis_data'] = eval(tab_data['BLACS settings']['analysis_data'])
        self.analysis_submission.restore_save_data(tab_data['BLACS settings']["analysis_data"])

        splash.update_text("starting queue manager")
        logger.info('starting queue manager thread')
        # Setup the QueueManager
        self.queue = QueueManager(self,self.ui)
        if 'queue_data' not in tab_data['BLACS settings']:
            tab_data['BLACS settings']['queue_data'] = {}
        else:
            # quick fix for qt objects not loading that were saved before qtutil 2 changes
            try:
                tab_data['BLACS settings']['queue_data'] = eval(tab_data['BLACS settings']['queue_data'])
            except NameError:
                tab_data['BLACS settings']['queue_data'] = {}
        self.queue.restore_save_data(tab_data['BLACS settings']['queue_data'])

        blacs_data = {'exp_config':self.exp_config,
                      'ui':self.ui,
                      'set_relaunch':self.set_relaunch,
                      'plugins':self.plugins,
                      'connection_table_h5file':self.connection_table_h5file,
                      'connection_table_labscript':self.connection_table_labscript,
                      'experiment_queue':self.queue,
                      'tablist':self.tablist
                     }

        def create_menu(parent, menu_parameters):
            if 'name' in menu_parameters:
                if 'menu_items' in menu_parameters:
                    child = parent.addMenu(menu_parameters['name'])
                    for child_menu_params in menu_parameters['menu_items']:
                        create_menu(child,child_menu_params)
                else:
                    if 'icon' in menu_parameters:
                        child = parent.addAction(QIcon(menu_parameters['icon']), menu_parameters['name'])
                    else:
                        child = parent.addAction(menu_parameters['name'])

                if 'action' in menu_parameters:
                    child.triggered.connect(menu_parameters['action'])

            elif 'separator' in menu_parameters:
                parent.addSeparator()

        # setup the Notification system
        logger.info('setting up notification system')
        splash.update_text('setting up notification system')
        self.notifications = Notifications(blacs_data)

        settings_callbacks = []
        for module_name, plugin in self.plugins.items():
            try:
                # Setup settings page
                settings_pages.extend(plugin.get_setting_classes())
                # Setup menu
                if plugin.get_menu_class():
                    # must store a reference or else the methods called when the menu actions are triggered
                    # (contained in this object) will be garbaged collected
                    menu = plugin.get_menu_class()(blacs_data)
                    create_menu(self.ui.menubar,menu.get_menu_items())
                    plugin.set_menu_instance(menu)

                # Setup notifications
                plugin_notifications = {}
                for notification_class in plugin.get_notification_classes():
                    self.notifications.add_notification(notification_class)
                    plugin_notifications[notification_class] = self.notifications.get_instance(notification_class)
                plugin.set_notification_instances(plugin_notifications)

                # Register callbacks
                callbacks = plugin.get_callbacks()
                # save the settings_changed callback in a separate list for setting up later
                if isinstance(callbacks,dict) and 'settings_changed' in callbacks:
                    settings_callbacks.append(callbacks['settings_changed'])

            except Exception:
                logger.exception('Plugin \'%s\' error. Plugin may not be functional.'%module_name)


        # setup the BLACS preferences system
        splash.update_text('setting up preferences system')
        logger.info('setting up preferences system')
        self.settings = Settings(file=self.settings_path, parent = self.ui, page_classes=settings_pages)
        for callback in settings_callbacks:
            self.settings.register_callback(callback)

        # update the blacs_data dictionary with the settings system
        blacs_data['settings'] = self.settings

        for module_name, plugin in self.plugins.items():
            try:
                plugin.plugin_setup_complete(blacs_data)
            except Exception:
                logger.exception('Error in plugin_setup_complete() for plugin \'%s\'. Trying again with old call signature...' % module_name)
                # backwards compatibility for old plugins
                try:
                    plugin.plugin_setup_complete()
                    logger.warning('Plugin \'%s\' using old API. Please update Plugin.plugin_setup_complete method to accept a dictionary of blacs_data as the only argument.'%module_name)
                except Exception:
                    logger.exception('Plugin \'%s\' error. Plugin may not be functional.'%module_name)

        # Add "Tabs" menu to the menubar to show/hide dockable BLACS tabs
        from qtutils.qt.QtWidgets import QMenu
        tabs_menu = QMenu("Tabs", self.ui)
        for tab_name, tab in self.tablist.items():
            dock = self.dock_manager.indexOf(tab._ui)
            if dock is not None:
                tabs_menu.addAction(dock.toggleViewAction())
        
        # Insert "Tabs" to the right of "Connection Table"
        connection_table_action = None
        for action in self.ui.menubar.actions():
            if "Connection Table" in action.text():
                connection_table_action = action
                break
        
        actions = self.ui.menubar.actions()
        next_action = None
        if connection_table_action in actions:
            idx = actions.index(connection_table_action)
            if idx + 1 < len(actions):
                next_action = actions[idx + 1]
        
        if next_action is not None:
            self.ui.menubar.insertMenu(next_action, tabs_menu)
        else:
            self.ui.menubar.addMenu(tabs_menu)

        # Add "Windows" menu listing docked-out windows, to the right of "Tabs"
        windows_menu = QMenu("Windows", self.ui)
        def populate_windows_menu():
            windows_menu.clear()
            entries = self.dock_manager.floating_windows()
            if not entries:
                action = windows_menu.addAction('No floating windows')
                action.setEnabled(False)
                return
            for title, window in entries:
                windows_menu.addAction(
                    title, lambda window=window: self.raise_floating_window(window))
        windows_menu.aboutToShow.connect(populate_windows_menu)
        if next_action is not None:
            self.ui.menubar.insertMenu(next_action, windows_menu)
        else:
            self.ui.menubar.addMenu(windows_menu)

        # Connect menu actions
        self.ui.actionOpenPreferences.triggered.connect(self.on_open_preferences)
        self.ui.actionSave.triggered.connect(self.on_save_front_panel)
        self.ui.actionOpen.triggered.connect(self.on_load_front_panel)
        self.ui.actionExit.triggered.connect(self.ui.close)

        # Rebuild the File menu from scratch for clean layout
        self.ui.menuFile.clear()
        
        # Add to queue
        self.ui.menuFile.addAction(self.ui.actionAdd_to_queue)
        self.ui.menuFile.addSeparator()
        
        # Save group
        self.ui.actionSave.setText("Save front-panel")
        self.ui.menuFile.addAction(self.ui.actionSave)
        
        from qtutils.qt.QtWidgets import QAction
        save_icon = self.ui.actionSave.icon()
        
        self.actionSaveLayout = QAction(save_icon, "Save layout...", self.ui)
        self.actionSaveLayout.triggered.connect(self.on_save_layout)
        self.ui.menuFile.addAction(self.actionSaveLayout)
        
        self.actionSaveAll = QAction(save_icon, "Save all...", self.ui)
        self.actionSaveAll.triggered.connect(self.on_save_all)
        self.ui.menuFile.addAction(self.actionSaveAll)
        
        self.ui.menuFile.addSeparator()
        
        # Load group
        self.ui.actionOpen.setText("Load front-panel")
        self.ui.menuFile.addAction(self.ui.actionOpen)
        
        folder_icon = self.ui.actionOpen.icon()
        
        self.actionLoadLayout = QAction(folder_icon, "Load layout...", self.ui)
        self.actionLoadLayout.triggered.connect(self.on_load_layout)
        self.ui.menuFile.addAction(self.actionLoadLayout)
        
        self.actionLoadAll = QAction(folder_icon, "Load all...", self.ui)
        self.actionLoadAll.triggered.connect(self.on_load_all)
        self.ui.menuFile.addAction(self.actionLoadAll)
        
        self.ui.menuFile.addSeparator()
        
        # Preferences
        self.ui.menuFile.addAction(self.ui.actionOpenPreferences)
        self.ui.menuFile.addSeparator()
        
        # Restart
        self.actionRestart = QAction(QIcon(':/qtutils/fugue/arrow-circle'), "Restart", self.ui)
        self.actionRestart.triggered.connect(self.on_restart)
        self.ui.menuFile.addAction(self.actionRestart)
        self.ui.menuFile.addSeparator()

        # Exit
        self.ui.menuFile.addAction(self.ui.actionExit)

        # Add hidden easter egg button to a random tab:
        logger.info('hiding easter eggs')
        import random
        if self.tablist:
            random_tab = random.choice(list(self.tablist.values())) 
            self.easter_egg_button = EasterEggButton()
            # Add the button before the other buttons in the tab's header:
            header = random_tab._ui.horizontalLayout
            for i in range(header.count()):
                if isinstance(header.itemAt(i).widget(), QToolButton):
                    header.insertWidget(i, self.easter_egg_button)
                    break

        splash.update_text('done')
        logger.info('showing UI')
        if self._restore_maximized:
            self.ui.showMaximized()
        else:
            self.ui.show()
        if self._saved_dock_state is not None:
            # order_tabs() ran restoreState() before the window was shown, so
            # the dock layout was computed against the unrealised geometry.
            # Re-apply once now, and again on each resize for the first two
            # seconds (see BLACSWindow.resizeEvent): the final maximized,
            # DPI-scaled size only arrives as resize events after show().
            self.ui._startup_dock_state = self._saved_dock_state
            QTimer.singleShot(0, lambda: self.ui.restoreState(self._saved_dock_state))
            def _end_startup_dock_restore():
                self.ui._startup_dock_state = None
                # Establish the baseline for proportional dock scaling from
                # the settled startup layout, and decorate any docks that
                # were restored as floating.
                self.ui._dock_capture_suppressed_until = 0.0
                self.ui._capture_dock_sizes()
                self.dock_manager.refresh_floating_docks()
            QTimer.singleShot(2000, _end_startup_dock_restore)

    def set_relaunch(self,value):
        self._relaunch = bool(value)

    def on_restart(self):
        self.set_relaunch(True)
        self.ui.close()

    def restore_window(self,tab_data):
        # read out position settings:
        try:
            settings = tab_data.get('BLACS settings', {})
            if 'window_geometry' in settings:
                geometry_hex = settings['window_geometry']
                if isinstance(geometry_hex, bytes):
                    geometry_hex = geometry_hex.decode('utf-8')
                self.ui.restoreGeometry(QByteArray.fromHex(geometry_hex.encode('utf-8')))
            elif all(k in settings for k in ["window_xpos", "window_ypos", "window_frame_width", "window_frame_height", "window_width", "window_height"]):
                self.ui.move(
                    settings["window_xpos"] - settings['window_frame_width'] // 2,
                    settings["window_ypos"] - settings['window_frame_height'] + settings['window_frame_width'] // 2,
                )
                self.ui.resize(
                    settings["window_width"],
                    settings["window_height"],
                )
            # Saving while maximized used to store garbage frame offsets, which
            # can leave the normal geometry off-screen; pull it back if so.
            for screen in QApplication.screens():
                if screen.availableGeometry().intersects(self.ui.frameGeometry()):
                    break
            else:
                self.ui.move(50, 50)

            self._restore_maximized = bool(settings.get('window_maximized', False))
            if self._restore_maximized and self.ui.isVisible():
                self.ui.showMaximized()

            for pane_name,pane in self.panes.items():
                if pane_name in settings:
                    pane.setSizes(settings[pane_name])

        except Exception as e:
            logger.exception("Unable to load window and notebook defaults. Exception:"+str(e))

    def order_tabs(self,tab_data):
        # If we have a saved dock state in BLACS settings, restore it
        if 'BLACS settings' in tab_data and 'dock_state' in tab_data['BLACS settings']:
            dock_state_hex = tab_data['BLACS settings']['dock_state']
            if isinstance(dock_state_hex, bytes):
                dock_state_hex = dock_state_hex.decode('utf-8')
            state = QByteArray.fromHex(dock_state_hex.encode('utf-8'))
            self._saved_dock_state = state
            self.ui.restoreState(state)
        else:
            # Fallback to tabifying all docks together (like the original single notebook)
            self.dock_manager.tabify_all_docks()

    def raise_floating_window(self, window):
        try:
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()
        except RuntimeError:
            pass

    def on_save_layout(self, *args, **kwargs):
        from qtutils.qt.QtWidgets import QFileDialog, QMessageBox
        import json
        
        dialog = QFileDialog(None, "Save layout", self.exp_config.get('paths','experiment_shot_storage'), "JSON files (*.json)")
        dialog.setViewMode(QFileDialog.Detail)
        dialog.setAcceptMode(QFileDialog.AcceptSave)
        if dialog.exec():
            filepath = dialog.selectedFiles()[0]
            if not filepath.endswith('.json'):
                filepath += '.json'
            
            layout_data = {
                "dock_state": self.ui.saveState().toHex().data().decode('utf-8'),
                "geometry": self.ui.saveGeometry().toHex().data().decode('utf-8')
            }
            try:
                with open(filepath, 'w') as f:
                    json.dump(layout_data, f, indent=4)
            except Exception as e:
                logger.exception("Failed to save layout to %s" % filepath)
                message = QMessageBox()
                message.setText("Unable to save layout. The error encountered is:\n\n%s" % str(e))
                message.setIcon(QMessageBox.Warning)
                message.setWindowTitle("BLACS")
                message.exec()
            finally:
                dialog.deleteLater()

    def on_load_layout(self, *args, **kwargs):
        from qtutils.qt.QtWidgets import QFileDialog, QMessageBox
        import json
        
        dialog = QFileDialog(None, "Load layout", self.exp_config.get('paths','experiment_shot_storage'), "JSON files (*.json)")
        dialog.setViewMode(QFileDialog.Detail)
        dialog.setFileMode(QFileDialog.ExistingFile)
        if dialog.exec():
            filepath = dialog.selectedFiles()[0]
            try:
                with open(filepath, 'r') as f:
                    layout_data = json.load(f)
                
                if "geometry" in layout_data:
                    self.ui.restoreGeometry(QByteArray.fromHex(layout_data["geometry"].encode('utf-8')))
                if "dock_state" in layout_data:
                    self.ui.restoreState(QByteArray.fromHex(layout_data["dock_state"].encode('utf-8')))
            except Exception as e:
                logger.exception("Failed to load layout from %s" % filepath)
                message = QMessageBox()
                message.setText("Unable to load layout. The error encountered is:\n\n%s" % str(e))
                message.setIcon(QMessageBox.Warning)
                message.setWindowTitle("BLACS")
                message.exec()
            finally:
                dialog.deleteLater()

    def on_load_all(self, *args, **kwargs):
        # get the file:
        # create file chooser dialog
        dialog = QFileDialog(None, "Select file to load (everything)", self.exp_config.get('paths','experiment_shot_storage'), "HDF5 files (*.h5 *.hdf5)")
        dialog.setViewMode(QFileDialog.Detail)
        dialog.setFileMode(QFileDialog.ExistingFile)
        if dialog.exec():
            selected_files = dialog.selectedFiles()
            filepath = str(selected_files[0])
            if filepath.endswith('.h5') or filepath.endswith('.hdf5'):
                try:
                    message = QMessageBox()
                    message.setText("""Warning: This will modify front panel values, window layout, queue, and analysis settings.
                    \nNote: Channels that are locked will not be updated.\n\nDo you wish to continue?""")
                    message.setIcon(QMessageBox.Warning)
                    message.setWindowTitle("BLACS")
                    message.setStandardButtons(QMessageBox.Yes|QMessageBox.No)

                    if message.exec() == QMessageBox.Yes:
                        front_panel_settings = FrontPanelSettings(filepath, self.connection_table)
                        settings,question,error,tab_data = front_panel_settings.restore()

                        # Restore window data
                        self.restore_window(tab_data)
                        self.order_tabs(tab_data)
                        self.update_all_tab_settings(settings,tab_data)

                        # restore queue data
                        if 'queue_data' not in tab_data['BLACS settings']:
                            tab_data['BLACS settings']['queue_data'] = {}
                        else:
                            try:
                                tab_data['BLACS settings']['queue_data'] = eval(tab_data['BLACS settings']['queue_data'])
                            except NameError:
                                tab_data['BLACS settings']['queue_data'] = {}
                        self.queue.restore_save_data(tab_data['BLACS settings']['queue_data'])
                        # restore analysis data
                        if 'analysis_data' not in tab_data['BLACS settings']:
                            tab_data['BLACS settings']['analysis_data'] = {}
                        else:
                            tab_data['BLACS settings']['analysis_data'] = eval(tab_data['BLACS settings']['analysis_data'])
                        self.analysis_submission.restore_save_data(tab_data['BLACS settings']["analysis_data"])
                except Exception as e:
                    logger.exception("Unable to load all settings in %s."%(filepath))
                    message = QMessageBox()
                    message.setText("Unable to load all settings. The error encountered is printed below.\n\n%s"%str(e))
                    message.setIcon(QMessageBox.Information)
                    message.setWindowTitle("BLACS")
                    message.exec()
                finally:
                    dialog.deleteLater()
            else:
                dialog.deleteLater()
                message = QMessageBox()
                message.setText("You did not select a file ending with .h5 or .hdf5. Please try again")
                message.setIcon(QMessageBox.Information)
                message.setWindowTitle("BLACS")
                message.exec()
                QTimer.singleShot(10,self.on_load_all)

    def update_all_tab_settings(self,settings,tab_data):
        for tab_name,tab in self.tablist.items():
            self.settings_dict[tab_name]["front_panel_settings"] = settings[tab_name] if tab_name in settings else {}
            self.settings_dict[tab_name]["saved_data"] = tab_data[tab_name]['data'] if tab_name in tab_data else {}
            tab.update_from_settings(self.settings_dict[tab_name])

    def update_all_tab_icon_and_text(self, text_colour):
        # used to repaint tab header text after theme change

        for tab in self.tablist.values():
            if tab._tab_text_colour == QColor('red'):
                # ensure error tabs keep their red text
                continue
            tab._tab_text_colour = text_colour
            tab.set_tab_icon_and_colour()

    def on_load_front_panel(self,*args,**kwargs):
        # get the file:
        # create file chooser dialog
        dialog = QFileDialog(None,"Select file to load", self.exp_config.get('paths','experiment_shot_storage'), "HDF5 files (*.h5 *.hdf5)")
        dialog.setViewMode(QFileDialog.Detail)
        dialog.setFileMode(QFileDialog.ExistingFile)
        if dialog.exec():
            selected_files = dialog.selectedFiles()
            filepath = str(selected_files[0])
            # Qt has this weird behaviour where if you type in the name of a file that exists
            # but does not have the extension you have limited the dialog to, the OK button is greyed out
            # but you can hit enter and the file will be selected.
            # So we must check the extension of each file here!
            if filepath.endswith('.h5') or filepath.endswith('.hdf5'):
                try:
                    # TODO: Warn that this will restore values, but not channels that are locked
                    message = QMessageBox()
                    message.setText("""Warning: This will modify front panel values and cause device output values to update.
                    \nThe queue and files waiting to be sent for analysis will be cleared.
                    \n
                    \nNote: Channels that are locked will not be updated.\n\nDo you wish to continue?""")
                    message.setIcon(QMessageBox.Warning)
                    message.setWindowTitle("BLACS")
                    message.setStandardButtons(QMessageBox.Yes|QMessageBox.No)

                    if message.exec() == QMessageBox.Yes:
                        front_panel_settings = FrontPanelSettings(filepath, self.connection_table)
                        settings,question,error,tab_data = front_panel_settings.restore()
                        #TODO: handle question/error

                        self.update_all_tab_settings(settings,tab_data)
                except Exception as e:
                    logger.exception("Unable to load the front panel in %s."%(filepath))
                    message = QMessageBox()
                    message.setText("Unable to load the front panel. The error encountered is printed below.\n\n%s"%str(e))
                    message.setIcon(QMessageBox.Information)
                    message.setWindowTitle("BLACS")
                    message.exec()
                finally:
                    dialog.deleteLater()
            else:
                dialog.deleteLater()
                message = QMessageBox()
                message.setText("You did not select a file ending with .h5 or .hdf5. Please try again")
                message.setIcon(QMessageBox.Information)
                message.setWindowTitle("BLACS")
                message.exec()
                QTimer.singleShot(10,self.on_load_front_panel)

    def on_save_exit(self):
        # Save front panel
        data = self.front_panel_settings.get_save_data()

        if len(self.failed_device_settings) > 0:
            message = ('Save data from broken tabs? \n Broken tabs are: \n {}'.format(list(self.failed_device_settings.keys())))
            reply = QMessageBox.question(self.ui, 'Save broken tab data?', message,
                                               QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                data[0].update(self.failed_device_settings)

        # with h5py.File(self.settings_path,'r+') as h5file:
           # if 'connection table' in h5file:
               # del h5file['connection table']

        self.front_panel_settings.save_front_panel_to_h5(self.settings_path,data[0],data[1],data[2],data[3],{"overwrite":True},force_new_conn_table=True)
        logger.info('Shutting down workers')
        for tab in self.tablist.values():
            # Tell tab to shutdown its workers if it has a method to do so.
            if hasattr(tab, 'shutdown_workers'):
                tab.shutdown_workers()

        QTimer.singleShot(100, self.finalise_quit)

    def finalise_quit(self, deadline=None, pending_threads=None):
        logger.info('finalise_quit called')
        WORKER_SHUTDOWN_TIMEOUT = 2
        if deadline is None:
            deadline = time.time() + WORKER_SHUTDOWN_TIMEOUT
        if pending_threads is None:
            pending_threads = {}
        overdue = time.time() > deadline
        # Check for worker shutdown completion:
        for name, tab in list(self.tablist.items()):
            # Immediately close tabs that don't support finalise_close_tab()
            if not hasattr(tab, 'finalise_close_tab'):
                try:
                    current_page = tab.close_tab(finalise=False)
                except Exception as e:
                    logger.error('Couldn\'t close tab:\n%s' % str(e))
                del self.tablist[name]
                continue
            fatal_error = tab.state == 'fatal error'
            if not tab.shutdown_workers_complete and overdue or fatal_error:
                # Give up on cleanly shutting down this tab's worker processes:
                tab.shutdown_workers_complete = True
            if tab.shutdown_workers_complete:
                if name not in pending_threads:
                    # Either worker shutdown completed or we gave up. Close the tab.
                    try:
                        current_page = tab.close_tab(finalise=False)
                    except Exception as e:
                        logger.error('Couldn\'t close tab:\n%s' % str(e))
                        del self.tablist[name]
                    else:
                        # Call finalise_close_tab in a thread since it can be blocking.
                        # It has its own timeout however, so we do not need to keep
                        # track of whether tabs are taking too long to finalise_close()
                        pending_threads[name] = inthread(
                            tab.finalise_close_tab, current_page
                        )
                elif not pending_threads[name].is_alive():
                    # finalise_close_tab completed, tab is closed and worker terminated
                    pending_threads[name].join()
                    del pending_threads[name]
                    del self.tablist[name]
        if not self.tablist:
            # All tabs are closed.
            self.exit_complete = True
            logger.info('quitting')
            return
        QTimer.singleShot(100, lambda: self.finalise_quit(deadline, pending_threads))
            

    def on_save_front_panel(self,*args,**kwargs):
        data = self.front_panel_settings.get_save_data()

        # Open save As dialog
        dialog = QFileDialog(None,"Save BLACS state (values only)", self.exp_config.get('paths','experiment_shot_storage'), "HDF5 files (*.h5)")
        try:
            dialog.setViewMode(QFileDialog.Detail)
            dialog.setFileMode(QFileDialog.AnyFile)
            dialog.setAcceptMode(QFileDialog.AcceptSave)

            if dialog.exec():
                current_file = str(dialog.selectedFiles()[0])
                if not current_file.endswith('.h5'):
                    current_file += '.h5'
                self.front_panel_settings.save_front_panel_to_h5(current_file,data[0],data[1],data[2],data[3],save_layout=False)
        except Exception:
            raise
        finally:
            dialog.deleteLater()

    def on_save_all(self,*args,**kwargs):
        data = self.front_panel_settings.get_save_data()

        # Open save As dialog
        dialog = QFileDialog(None,"Save BLACS state (everything)", self.exp_config.get('paths','experiment_shot_storage'), "HDF5 files (*.h5)")
        try:
            dialog.setViewMode(QFileDialog.Detail)
            dialog.setFileMode(QFileDialog.AnyFile)
            dialog.setAcceptMode(QFileDialog.AcceptSave)

            if dialog.exec():
                current_file = str(dialog.selectedFiles()[0])
                if not current_file.endswith('.h5'):
                    current_file += '.h5'
                self.front_panel_settings.save_front_panel_to_h5(current_file,data[0],data[1],data[2],data[3],save_layout=True)
        except Exception:
            raise
        finally:
            dialog.deleteLater()

    def on_open_preferences(self,*args,**kwargs):
        self.settings.create_dialog()

class ExperimentServer(ZMQServer):
    def handler(self, h5_filepath):
        print(h5_filepath)
        message = self.process(h5_filepath)
        logger.info('Request handler: %s ' % message.strip())
        return message

    @inmain_decorator(wait_for_return=True)
    def process(self,h5_filepath):
        # Convert path to local slashes and shared drive prefix:
        logger.info('received filepath: %s'%h5_filepath)
        h5_filepath = labscript_utils.shared_drive.path_to_local(h5_filepath)
        logger.info('local filepath: %s'%h5_filepath)
        return app.queue.process_request(h5_filepath)


if __name__ == '__main__':
    if 'tracelog' in sys.argv:
        ##########
        import labscript_utils.tracelog
        labscript_utils.tracelog.log(os.path.join(BLACS_DIR, 'blacs_trace.log'),
                                     ['__main__','BLACS.tab_base_classes',
                                      'qtutils',
                                      'labscript_utils.qtwidgets.ddsoutput',
                                      'labscript_utils.qtwidgets.analogoutput',
                                      'BLACS.hardware_interfaces.ni_pcie_6363',
                                      'BLACS.hardware_interfaces.output_classes',
                                      'BLACS.device_base_class',
                                      'BLACS.tab_base_classes',
                                      'BLACS.plugins.connection_table',
                                      'BLACS.recompile_and_restart',
                                      'filewatcher',
                                      'queue',
                                      'notifications',
                                      'connections',
                                      'analysis_submission',
                                      'settings',
                                      'front_panel_settings',
                                      'labscript_utils.h5_lock',
                                      'labscript_utils.shared_drive',
                                      'labscript_utils.labconfig',
                                      'zprocess',
                                     ], sub=True)

    splash.update_text('loading labconfig')
    required_config_params = {
        "DEFAULT": ["apparatus_name", "app_saved_configs"],
        "programs": ["text_editor", "text_editor_arguments",],
        "paths": ["shared_drive", "connection_table_h5", "connection_table_py",],
        "ports": ["BLACS", "lyse"],
    }
    exp_config = LabConfig(required_params=required_config_params)
    settings_dir = Path(exp_config.get('DEFAULT', 'app_saved_configs'), 'blacs')
    if not settings_dir.exists():
        os.makedirs(settings_dir, exist_ok=True)
    settings_path = str(settings_dir / f'{hostname()}_BLACS.h5')

    port = int(exp_config.get('ports','BLACS'))

    # Start experiment server
    splash.update_text('starting experiment server')
    experiment_server = ExperimentServer(port)

    # Create Connection Table object
    splash.update_text('loading connection table')
    logger.info('About to load connection table: %s'%exp_config.get('paths','connection_table_h5'))
    connection_table_h5_file = exp_config.get('paths','connection_table_h5')
    connection_table = ConnectionTable(connection_table_h5_file, logging_prefix='BLACS', exceptions_in_thread=True)

    logger.info('connection table loaded')

    splash.update_text('initialising Qt application')
    qapplication = QApplication.instance()
    if qapplication is None:
        qapplication = QApplication(sys.argv)
    qapplication.setAttribute(Qt.AA_DontShowIconsInMenus, False)

    # Adjust default font size to be readable and match menu bar
    font = qapplication.font()
    if font.pointSize() > 0 and font.pointSize() < 10:
        font.setPointSize(10)
    elif font.pixelSize() > 0 and font.pixelSize() < 13:
        font.setPixelSize(13)
    qapplication.setFont(font)
    logger.info('QApplication instantiated')
    app = BLACS(qapplication)

    logger.info('BLACS instantiated')
    splash.hide()

    def execute_program():
        qapplication.exec()

    sys.exit(execute_program())
