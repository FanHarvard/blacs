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
labscript_utils.excepthook.install()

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
import inspect
import subprocess
import sys
import time
from pathlib import Path
import platform
import signal
import importlib.metadata
import json
WINDOWS = platform.system() == 'Windows'
# Seconds to wait for the queue manager to finish the current shot when BLACS is closed
QUEUE_STOP_TIMEOUT = 30

# No splash update for Qt - the splash code has already imported it:
from qtutils import inmain_later, inmain, inthread, UiLoader
import qtutils.icons  # import has side-effects we rely on
from qtutils.icons import Icon
from qtutils.qt.QtCore import QTimer, Qt, qVersion, QEvent, QByteArray
from qtutils.qt.QtGui import QIcon, QColor, QPalette, QAction
from qtutils.qt.QtWidgets import (
    QMainWindow,
    QTabWidget,
    QToolButton,
    QMessageBox,
    QFileDialog,
    QApplication,
    QWidget,
    QDockWidget,
    QMenu,
)
from qtutils.qt import QT_ENV
PYQT_VERSION_STR = importlib.metadata.version(QT_ENV)


splash.update_text("importing zmq and zprocess")
import zmq
import zprocess
from zprocess import raise_exception_in_thread, port_in_use


splash.update_text('importing h5_lock and h5py')
import labscript_utils.h5_lock, h5py


splash.update_text('importing labscript suite modules')
import labscript_utils
from labscript_utils.ls_zprocess import ProcessTree, ZMQServer
from labscript_utils.setup_logging import setup_logging, LOG_PATH
import labscript_utils.shared_drive
import blacs


process_tree = ProcessTree.instance()
process_tree.zlock_client.set_process_name('BLACS')


# Setup logging
logger = setup_logging('BLACS')
labscript_utils.excepthook.set_logger(logger)

# Dump the Python-side stack of native crashes (for example inside Qt) to a file
# next to the other labscript suite logs, since a GUI process on Windows has no
# console to print them to.
try:
    os.makedirs(LOG_PATH, exist_ok=True)
    _faulthandler_file = open(os.path.join(LOG_PATH, 'BLACS_faulthandler.log'), 'a')
    faulthandler.enable(_faulthandler_file)
except OSError:
    logger.exception('Could not enable faulthandler')

logger.info('Python version %s', sys.version)
logger.info('Platform: %s', sys.platform)
logger.info('windows version: %s', sys.getwindowsversion() if WINDOWS else None)
logger.info('PyZMQ version: %s', zmq.__version__)
logger.info('ZMQ version: %s', zmq.zmq_version())
logger.info('h5py version: %s', h5py.version.info)
logger.info('Qt enviroment: %s', QT_ENV)
logger.info('PySide/PyQt version: %s', PYQT_VERSION_STR)
logger.info('Qt version: %s', qVersion())
logger.info('qtutils version: %s', qtutils.__version__)
logger.info('zprocess version: %s', zprocess.__version__)
logger.info('labscript_utils version: %s', labscript_utils.__version__)
logger.info('BLACS version: %s', blacs.__version__)

# Connection Table Code
from labscript_utils.connections import ConnectionTable
from labscript_utils.qtwidgets.application import setup_application
# Dockable device tabs
from blacs.dock_manager import DockManager
# Lab config code
from labscript_utils.labconfig import LabConfig
from labscript_profile import hostname
# Analysis Submission code
from blacs.analysis_submission import AnalysisSubmission
# Queue Manager Code
from blacs.experiment_queue import QueueManager
from blacs.queue_view import QueueView
# Module containing hardware compatibility:
from labscript_utils import device_registry
# Save/restore frontpanel code
from blacs.front_panel_settings import FrontPanelSettings, eval_save_data, saved_qbytearray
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
            if not self.blacs.exiting:
                logger.info('destroy called')
                self.blacs.exiting = True
                self.blacs.queue.stop()
                self.blacs.queue_stop_deadline = time.time() + QUEUE_STOP_TIMEOUT
            elif not self.blacs.exit_started and (
                not self.blacs.queue.manager.is_alive()
                or time.time() > self.blacs.queue_stop_deadline
            ):
                if self.blacs.queue.manager.is_alive():
                    logger.warning('Queue manager did not stop, exiting anyway')
                self.blacs.exit_started = True
                self.blacs.settings.close()
                experiment_server.shutdown()
                for module_name, plugin in self.blacs.plugins.items():
                    try:
                        plugin.close()
                    except Exception as e:
                        logger.error('Could not close plugin %s. Error was: %s', module_name, e)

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
                    Qt.Orientation.Horizontal,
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
        self.setAutoRaise(True)
        self.icon_atom = Icon(':qtutils/custom/atom')
        self.icon_smiley = Icon(':qtutils/fugue/smiley-lol')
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
        self._saved_dock_state = None
        self.exiting = False
        self.exit_started = False
        self.queue_stop_deadline = None
        self.exit_complete = False

        logger.info('Loading BLACS ui')
        #self.ui = BLACSWindow(self).ui
        loader = UiLoader()
        loader.registerCustomWidget(QueueView)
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
        # Device tabs are dock widgets of the main window, which can be
        # tabbed together, nested, and docked out into their own windows
        self.ui.setDockNestingEnabled(True)
        self.ui.setDockOptions(
            QMainWindow.DockOption.AnimatedDocks
            | QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.GroupedDragging
        )
        # Show the tab bar of tabbed docks above the docks, like the old
        # QTabWidget based layout, rather than at the bottom of the dock area
        self.ui.setTabPosition(
            Qt.DockWidgetArea.AllDockWidgetAreas, QTabWidget.TabPosition.North
        )

        # The central widget keeps only the queue and analysis controls: move
        # the queue widget out of the main splitter, and drop the splitters
        # that held the four tab notebooks.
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
        # Create the DockManager, which takes the place of the notebooks. It
        # is the only entry in self.tab_widgets (the dict that
        # FrontPanelSettings.setup() already holds), and it records no
        # notebook positions: the layout is saved as a whole in dock_state.
        logger.info('Creating DockManager')
        self.dock_manager = DockManager(self.ui)
        self.tab_widgets[0] = self.dock_manager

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
                logger.info('instantiating %s', device_name)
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
        plugin_settings = eval_save_data(tab_data['BLACS settings']['plugin_data'], 'the saved plugin data') if 'plugin_data' in tab_data['BLACS settings'] else {}
        for module_name, module in plugins.modules.items():
            try:
                # instantiate the plugin
                self.plugins[module_name] = module.Plugin(plugin_settings[module_name] if module_name in plugin_settings else {})
            except Exception:
                logger.exception("Could not instantiate plugin '%s'. Skipping", module_name)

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
                logger.exception("Could not instantiate tab for plugin '%s'. Skipping", module_name)

        logger.info('reordering tabs')
        self.order_tabs(tab_data, initial=True)

        splash.update_text("initialising analysis submission")
        logger.info('starting analysis submission thread')
        # setup analysis submission
        self.analysis_submission = AnalysisSubmission(self,self.ui)
        if 'analysis_data' not in tab_data['BLACS settings']:
            tab_data['BLACS settings']['analysis_data'] = {}
        else:
            tab_data['BLACS settings']['analysis_data'] = eval_save_data(tab_data['BLACS settings']['analysis_data'], 'the saved analysis settings')
        self.analysis_submission.restore_save_data(tab_data['BLACS settings']["analysis_data"])

        splash.update_text("starting queue manager")
        logger.info('starting queue manager thread')
        # Setup the QueueManager
        self.queue = QueueManager(self,self.ui)
        if 'queue_data' not in tab_data['BLACS settings']:
            tab_data['BLACS settings']['queue_data'] = {}
        else:
            tab_data['BLACS settings']['queue_data'] = eval_save_data(tab_data['BLACS settings']['queue_data'], 'the saved queue settings')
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
                        child = parent.addAction(Icon(menu_parameters['icon']), menu_parameters['name'])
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
                logger.exception("Plugin '%s' error. Plugin may not be functional.", module_name)


        # setup the BLACS preferences system
        splash.update_text('setting up preferences system')
        logger.info('setting up preferences system')
        self.settings = Settings(file=self.settings_path, parent = self.ui, page_classes=settings_pages)
        for callback in settings_callbacks:
            self.settings.register_callback(callback)

        # update the blacs_data dictionary with the settings system
        blacs_data['settings'] = self.settings

        for module_name, plugin in self.plugins.items():
            # Call plugin_setup_complete once, with the arguments its signature accepts.
            setup_complete = plugin.plugin_setup_complete
            try:
                inspect.signature(setup_complete).bind(blacs_data)
                args = (blacs_data,)
            except TypeError:
                # backwards compatibility for old plugins
                args = ()
                logger.warning("Plugin '%s' using old API. Please update Plugin.plugin_setup_complete method to accept a dictionary of blacs_data as the only argument.", module_name)
            except ValueError:
                # No introspectable signature; assume the current API.
                args = (blacs_data,)
            try:
                setup_complete(*args)
            except Exception:
                logger.exception("Plugin '%s' error. Plugin may not be functional.", module_name)

        self.setup_tabs_and_windows_menus()

        # Connect menu actions
        self.ui.actionOpenPreferences.triggered.connect(self.on_open_preferences)
        self.ui.actionSave.triggered.connect(self.on_save_front_panel)
        self.ui.actionOpen.triggered.connect(self.on_load_front_panel)
        self.ui.actionExit.triggered.connect(self.ui.close)
        self.setup_file_menu()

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
        self.ui.show()
        if self._saved_dock_state is not None:
            # order_tabs() ran restoreState() before the window was shown, so
            # the dock layout was computed against the unrealised geometry.
            # Re-apply once now, and again on each resize for the first two
            # seconds (see BLACSWindow.resizeEvent): the final maximized,
            # DPI-scaled size only arrives as resize events after show().
            self.ui._startup_dock_state = self._saved_dock_state
            QTimer.singleShot(0, lambda: self.ui.restoreState(self._saved_dock_state))
        QTimer.singleShot(2000, self._end_startup_dock_restore)

    def _end_startup_dock_restore(self):
        self.ui._startup_dock_state = None
        # Establish the baseline for proportional dock scaling from the
        # settled startup layout, and decorate any docks that were restored
        # as floating.
        self.ui._dock_capture_suppressed_until = 0.0
        self.ui._capture_dock_sizes()
        self.dock_manager.refresh_floating_docks()

    def setup_file_menu(self):
        """Rebuild the File menu: front panel values, layout and everything can be
        saved and loaded separately, and BLACS can be restarted."""
        menu = self.ui.menuFile
        # Not clear(), which would delete the actions from main.ui
        for action in menu.actions():
            menu.removeAction(action)
        menu.addAction(self.ui.actionAdd_to_queue)
        menu.addSeparator()

        save_icon = Icon(':/qtutils/fugue/disk')
        open_icon = Icon(':/qtutils/fugue/folder-open')

        self.ui.actionSave.setText('Save front-panel...')
        self.ui.actionSave.setIcon(save_icon)
        menu.addAction(self.ui.actionSave)
        self.actionSaveLayout = QAction(save_icon, 'Save layout...', self.ui)
        self.actionSaveLayout.triggered.connect(self.on_save_layout)
        menu.addAction(self.actionSaveLayout)
        self.actionSaveAll = QAction(save_icon, 'Save all...', self.ui)
        self.actionSaveAll.triggered.connect(self.on_save_all)
        menu.addAction(self.actionSaveAll)
        menu.addSeparator()

        self.ui.actionOpen.setText('Load front-panel...')
        self.ui.actionOpen.setIcon(open_icon)
        menu.addAction(self.ui.actionOpen)
        self.actionLoadLayout = QAction(open_icon, 'Load layout...', self.ui)
        self.actionLoadLayout.triggered.connect(self.on_load_layout)
        menu.addAction(self.actionLoadLayout)
        self.actionLoadAll = QAction(open_icon, 'Load all...', self.ui)
        self.actionLoadAll.triggered.connect(self.on_load_all)
        menu.addAction(self.actionLoadAll)
        menu.addSeparator()

        menu.addAction(self.ui.actionOpenPreferences)
        menu.addSeparator()

        self.actionRestart = QAction(Icon(':/qtutils/fugue/arrow-circle'), 'Restart', self.ui)
        self.actionRestart.triggered.connect(self.on_restart)
        menu.addAction(self.actionRestart)
        menu.addSeparator()

        menu.addAction(self.ui.actionExit)

    def setup_tabs_and_windows_menus(self):
        """Add a Tabs menu to show and hide tabs, and a Windows menu listing the
        docked-out windows, to the right of the Connection Table menu"""
        tabs_menu = QMenu('Tabs', self.ui)
        for tab in self.tablist.values():
            dock = self.dock_manager.indexOf(tab._ui)
            if dock is not None:
                tabs_menu.addAction(dock.toggleViewAction())

        windows_menu = QMenu('Windows', self.ui)
        def populate_windows_menu():
            windows_menu.clear()
            entries = self.dock_manager.floating_windows()
            if not entries:
                action = windows_menu.addAction('No floating windows')
                action.setEnabled(False)
                return
            for title, window in entries:
                windows_menu.addAction(
                    title, lambda window=window: self.raise_floating_window(window)
                )
        windows_menu.aboutToShow.connect(populate_windows_menu)

        actions = self.ui.menubar.actions()
        next_action = None
        for i, action in enumerate(actions):
            if 'Connection Table' in action.text():
                if i + 1 < len(actions):
                    next_action = actions[i + 1]
                break
        for menu in (tabs_menu, windows_menu):
            if next_action is not None:
                self.ui.menubar.insertMenu(next_action, menu)
            else:
                self.ui.menubar.addMenu(menu)
        # Keep references to the menus
        self.tabs_menu = tabs_menu
        self.windows_menu = windows_menu

    def raise_floating_window(self, window):
        try:
            if window.isMinimized():
                window.showNormal()
            window.raise_()
            window.activateWindow()
        except RuntimeError:
            pass

    def set_relaunch(self,value):
        self._relaunch = bool(value)

    def on_restart(self, *args):
        self.set_relaunch(True)
        self.ui.close()

    def restore_window(self,tab_data):
        """Restore the main window geometry and the splitter positions from the
        saved settings. Settings that are missing are left at their defaults."""
        settings = tab_data['BLACS settings']
        try:
            if 'window_geometry' in settings:
                # Read both the raw bytes that upstream BLACS stores and the
                # hex string that lab BLACS stored before
                self.ui.restoreGeometry(saved_qbytearray(settings['window_geometry']))

            for pane_name,pane in self.panes.items():
                if pane_name in settings:
                    pane.setSizes(settings[pane_name])

        except Exception as e:
            logger.exception("Unable to load window and notebook defaults. Exception:%s", e)

    def order_tabs(self, tab_data, initial=False):
        """Restore the dock layout saved in tab_data. Files without a dock
        layout (shot files, values-only files and settings files of BLACS
        before docks) leave the layout alone, except at startup, when all
        docks are tabbed together like the single notebook of old."""
        settings = tab_data.get('BLACS settings', {})
        if 'dock_state' in settings:
            state = saved_qbytearray(settings['dock_state'])
            if initial:
                self._saved_dock_state = state
            if self.ui.restoreState(state):
                return
            logger.warning('Could not restore the saved dock layout')
        if initial:
            self.dock_manager.tabify_all_docks()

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
        """Load only the front panel values and device settings of a file"""
        self.load_from_file(values_only=True)

    def on_load_all(self,*args,**kwargs):
        """Load the front panel values, the window and dock layout, and, from a BLACS
        settings file, the queue and the files waiting to be sent for analysis"""
        self.load_from_file(values_only=False)

    def load_from_file(self, values_only):
        # get the file:
        # create file chooser dialog
        title = "Select file to load (values only)" if values_only else "Select file to load (everything)"
        dialog = QFileDialog(None, title, self.exp_config.get('paths','experiment_shot_storage'), "HDF5 files (*.h5 *.hdf5)")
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
                    if values_only:
                        message.setText("""Warning: This will modify front panel values and cause device output values to update.
                        \nThe window layout, the queue and the files waiting to be sent for analysis are not changed: use 'Load all' for those.
                        \n
                        \nNote: Channels that are locked will not be updated.\n\nDo you wish to continue?""")
                    else:
                        message.setText("""Warning: This will modify front panel values and cause device output values to update.
                        \nThe window and dock layout are restored if the file contains them. If the file is a BLACS settings file, the queue and files waiting to be sent for analysis will be replaced by those in the file.
                        \n
                        \nNote: Channels that are locked will not be updated.\n\nDo you wish to continue?""")
                    message.setIcon(QMessageBox.Warning)
                    message.setWindowTitle("BLACS")
                    message.setStandardButtons(QMessageBox.Yes|QMessageBox.No)

                    if message.exec() == QMessageBox.Yes:
                        front_panel_settings = FrontPanelSettings(filepath, self.connection_table)
                        settings,question,error,tab_data = front_panel_settings.restore()
                        #TODO: handle question/error

                        if values_only:
                            self.update_all_tab_settings(settings,tab_data)
                            return

                        # Restore window data
                        self.restore_window(tab_data)
                        self.order_tabs(tab_data)
                        self.update_all_tab_settings(settings,tab_data)

                        # restore queue data
                        if 'queue_data' not in tab_data['BLACS settings']:
                            tab_data['BLACS settings']['queue_data'] = {}
                        else:
                            tab_data['BLACS settings']['queue_data'] = eval_save_data(tab_data['BLACS settings']['queue_data'], 'the saved queue settings')
                        self.queue.restore_save_data(tab_data['BLACS settings']['queue_data'])
                        # restore analysis data
                        if 'analysis_data' not in tab_data['BLACS settings']:
                            tab_data['BLACS settings']['analysis_data'] = {}
                        else:
                            tab_data['BLACS settings']['analysis_data'] = eval_save_data(tab_data['BLACS settings']['analysis_data'], 'the saved analysis settings')
                        self.analysis_submission.restore_save_data(tab_data['BLACS settings']["analysis_data"])
                except Exception as e:
                    logger.exception("Unable to load the front panel in %s.", filepath)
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
                QTimer.singleShot(10, lambda: self.load_from_file(values_only))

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
                    logger.error("Couldn't close tab:\n%s", e)
                del self.tablist[name]
                continue
            stopped = tab.state in ('fatal error', 'stopping', 'stopped')
            if not tab.shutdown_workers_complete and overdue or stopped:
                # Give up on cleanly shutting down this tab's worker processes:
                tab.shutdown_workers_complete = True
            if tab.shutdown_workers_complete:
                if name not in pending_threads:
                    # Either worker shutdown completed or we gave up. Close the tab.
                    try:
                        current_page = tab.close_tab(finalise=False)
                    except Exception as e:
                        logger.error("Couldn't close tab:\n%s", e)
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
            

    def _ask_save_path(self, title, name_filter, suffix):
        dialog = QFileDialog(None, title, self.exp_config.get('paths','experiment_shot_storage'), name_filter)
        try:
            dialog.setViewMode(QFileDialog.Detail)
            dialog.setFileMode(QFileDialog.AnyFile)
            dialog.setAcceptMode(QFileDialog.AcceptSave)
            if dialog.exec():
                path = str(dialog.selectedFiles()[0])
                if not path.endswith(suffix):
                    path += suffix
                return path
            return None
        finally:
            dialog.deleteLater()

    def on_save_front_panel(self,*args,**kwargs):
        """Save only the front panel values and device settings, in the format of the
        front panel in shot files (no window or dock layout, queue, analysis or plugin
        data)"""
        shot_data = self.front_panel_settings.get_shot_data()
        current_file = self._ask_save_path("Save BLACS state (values only)", "HDF5 files (*.h5)", '.h5')
        if current_file is not None:
            self.front_panel_settings.save_front_panel_to_h5(current_file,shot_data,None,None,None,values_only=True)

    def on_save_all(self,*args,**kwargs):
        """Save the front panel values together with the window and dock layout, the
        queue, the analysis and the plugin settings, like the settings file"""
        data = self.front_panel_settings.get_save_data()
        current_file = self._ask_save_path("Save BLACS state (everything)", "HDF5 files (*.h5)", '.h5')
        if current_file is not None:
            self.front_panel_settings.save_front_panel_to_h5(current_file,data[0],data[1],data[2],data[3])

    def on_save_layout(self, *args, **kwargs):
        """Save the window geometry and the dock layout in a JSON file"""
        filepath = self._ask_save_path("Save layout", "JSON files (*.json)", '.json')
        if filepath is None:
            return
        layout_data = {
            "dock_state": self.ui.saveState().toHex().data().decode('ascii'),
            "geometry": self.ui.saveGeometry().toHex().data().decode('ascii'),
        }
        try:
            with open(filepath, 'w') as f:
                json.dump(layout_data, f, indent=4)
        except Exception as e:
            logger.exception("Failed to save layout to %s", filepath)
            QMessageBox.warning(self.ui, "BLACS", "Unable to save layout. The error encountered is:\n\n%s" % str(e))

    def on_load_layout(self, *args, **kwargs):
        """Load the window geometry and the dock layout from a JSON file"""
        dialog = QFileDialog(None, "Load layout", self.exp_config.get('paths','experiment_shot_storage'), "JSON files (*.json)")
        try:
            dialog.setViewMode(QFileDialog.Detail)
            dialog.setFileMode(QFileDialog.ExistingFile)
            if not dialog.exec():
                return
            filepath = dialog.selectedFiles()[0]
        finally:
            dialog.deleteLater()
        try:
            with open(filepath, 'r') as f:
                layout_data = json.load(f)
            if "geometry" in layout_data:
                self.ui.restoreGeometry(saved_qbytearray(layout_data["geometry"]))
            if "dock_state" in layout_data:
                self.ui.restoreState(saved_qbytearray(layout_data["dock_state"]))
                self.dock_manager.refresh_floating_docks()
        except Exception as e:
            logger.exception("Failed to load layout from %s", filepath)
            QMessageBox.warning(self.ui, "BLACS", "Unable to load layout. The error encountered is:\n\n%s" % str(e))

    def on_open_preferences(self,*args,**kwargs):
        self.settings.create_dialog()

class ExperimentServer(ZMQServer):
    def handler(self, h5_filepath):
        print(h5_filepath)
        message = self.process(h5_filepath)
        logger.info('Request handler: %s ', message.strip())
        return message

    def process(self,h5_filepath):
        # Convert path to local slashes and shared drive prefix:
        logger.info('received filepath: %s', h5_filepath)
        h5_filepath = labscript_utils.shared_drive.path_to_local(h5_filepath)
        logger.info('local filepath: %s', h5_filepath)
        return app.queue.process_request(h5_filepath)


if __name__ == '__main__':
    splash.update_text('initialising Qt application')
    qapplication = QApplication.instance()
    if qapplication is None:
        qapplication = QApplication(sys.argv)
    setup_application(qapplication)
    qapplication.setAttribute(Qt.AA_DontShowIconsInMenus, False)
    logger.info('QApplication instantiated')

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
    if port_in_use(port):
        message = (
            f"BLACS cannot start because port {port}, which is the BLACS port in the "
            "labconfig, is in use. Another copy of BLACS is probably running."
        )
        logger.error(message)
        splash.hide()
        # Upon seeing a ctrl-c interrupt, close the message box:
        signal.signal(signal.SIGINT, lambda *args: qapplication.exit())
        QMessageBox.critical(None, 'BLACS', message)
        sys.exit(1)

    # Create Connection Table object
    splash.update_text('loading connection table')
    logger.info('About to load connection table: %s', exp_config.get('paths','connection_table_h5'))
    connection_table_h5_file = exp_config.get('paths','connection_table_h5')
    connection_table = ConnectionTable(connection_table_h5_file, logging_prefix='BLACS', exceptions_in_thread=True)

    logger.info('connection table loaded')

    app = BLACS(qapplication)

    logger.info('BLACS instantiated')

    splash.update_text('starting experiment server')
    experiment_server = ExperimentServer(port)
    splash.hide()

    qapplication.exec()

    # Delete the windows now, rather than in PyQt's QObject cleanup at exit, during which
    # Python code that creates or destroys wrapped Qt objects can crash the interpreter
    # (https://github.com/Python-SIP/sip/pull/121). This can be removed once PyQt5-sip
    # and PyQt6-sip releases include that fix.
    from qtutils.qt import PYQT_LIBS
    if QT_ENV in PYQT_LIBS:
        import importlib
        sip = importlib.import_module(f'{QT_ENV}.sip')
        for widget in qapplication.topLevelWidgets():
            # Other top-level widgets are owned by C++ objects, which delete them
            if sip.ispyowned(widget):
                widget.deleteLater()
        qapplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
