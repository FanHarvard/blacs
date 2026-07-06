#####################################################################
#                                                                   #
# /plugins/fonts/__init__.py                                        #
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

from qtutils.qt.QtCore import Qt
from qtutils.qt.QtGui import QFont
from qtutils.qt.QtWidgets import (
    QApplication,
    QFormLayout,
    QHeaderView,
    QLabel,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

name = "Fonts"
module = "fonts" # should be folder name
logger = logging.getLogger('BLACS.plugin.%s'%module)

# Set by Plugin.plugin_setup_complete so that the Setting page can list the
# currently existing tabs
PLUGIN = None


class Plugin(object):
    def __init__(self, initial_settings):
        self.menu = None
        self.notifications = {}
        self.BLACS = None
        self.initial_settings = initial_settings
        self._startup_point_size = None

    def get_menu_class(self):
        return None

    def get_notification_classes(self):
        return []

    def get_setting_classes(self):
        return [Setting]

    def get_callbacks(self):
        return {'settings_changed': self.update_fonts}

    def set_menu_instance(self, menu):
        self.menu = menu

    def set_notification_instances(self, notifications):
        self.notifications = notifications

    def plugin_setup_complete(self, BLACS):
        global PLUGIN
        PLUGIN = self
        self.BLACS = BLACS
        # The main window stylesheet as it is at startup; font-size rules are
        # appended to it. Fonts must be applied via stylesheets: QFont-based
        # mechanisms (QApplication.setFont, QWidget.setFont) are ignored by
        # widgets styled by Qt Style Sheets, which the main window uses.
        self._base_stylesheet = BLACS['ui'].styleSheet()
        # Remember the font size the application started with, so that a
        # default_size of 0 restores it
        self._startup_point_size = QApplication.instance().font().pointSize()
        self.update_fonts()

    def update_fonts(self):
        if self.BLACS is None:
            return
        default_size = self.BLACS['settings'].get_value(Setting, 'default_size') or 0
        tab_sizes = self.BLACS['settings'].get_value(Setting, 'tab_sizes') or {}

        # The default size applies to the whole main window
        stylesheet = self._base_stylesheet
        if default_size > 0:
            stylesheet += "\nQWidget { font-size: %dpt; }" % default_size
        self.BLACS['ui'].setStyleSheet(stylesheet)

        # Also set the application font so that windows outside the main
        # window stylesheet's scope (e.g. worker terminal output) follow
        qapplication = QApplication.instance()
        font = qapplication.font()
        font.setPointSize(default_size if default_size > 0 else self._startup_point_size)
        qapplication.setFont(font)

        # Per-tab overrides: a stylesheet on the tab's top level frame takes
        # precedence over the main window one for the tab's contents
        for tab_name, tab in self.BLACS.get('tablist', {}).items():
            try:
                size = int(tab_sizes.get(tab_name, 0))
                if size > 0:
                    tab._ui.setStyleSheet("QWidget { font-size: %dpt; }" % size)
                else:
                    tab._ui.setStyleSheet("")
            except Exception:
                logger.exception('Could not set font size of tab %s'%tab_name)

    def get_save_data(self):
        return {}

    def close(self):
        pass


class Setting(object):
    name = name

    def __init__(self, data):
        # This is our data store!
        self.data = data
        self.data.setdefault('default_size', 0)
        self.data.setdefault('tab_sizes', {})

    # Create the page, return the page and an icon to use on the label (the class name attribute will be used for the label text)
    def create_dialog(self, notebook):
        ui = QWidget()
        layout = QVBoxLayout(ui)

        form = QFormLayout()
        self.default_size_widget = QSpinBox()
        self.default_size_widget.setRange(0, 72)
        self.default_size_widget.setSpecialValueText('application default')
        self.default_size_widget.setValue(int(self.data['default_size']))
        form.addRow('Default font size (pt)', self.default_size_widget)
        layout.addLayout(form)

        layout.addWidget(QLabel('Font size of each tab (\'default\' follows the default size above):'))

        # List the current tabs, plus any tabs with a saved override that are
        # not currently present (e.g. temporarily removed devices)
        tab_names = set(self.data['tab_sizes'])
        if PLUGIN is not None and PLUGIN.BLACS is not None:
            tab_names |= set(PLUGIN.BLACS.get('tablist', {}))
        tab_names = sorted(tab_names)

        self.table = QTableWidget(len(tab_names), 2)
        self.table.setHorizontalHeaderLabels(['Tab', 'Font size (pt)'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        for row, tab_name in enumerate(tab_names):
            item = QTableWidgetItem(tab_name)
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, 0, item)
            spinbox = QSpinBox()
            spinbox.setRange(0, 72)
            spinbox.setSpecialValueText('default')
            spinbox.setValue(int(self.data['tab_sizes'].get(tab_name, 0)))
            self.table.setCellWidget(row, 1, spinbox)
        layout.addWidget(self.table)

        return ui, None

    def get_value(self, name):
        if name in self.data:
            return self.data[name]

        return None

    def save(self):
        self.data['default_size'] = self.default_size_widget.value()
        tab_sizes = {}
        for row in range(self.table.rowCount()):
            size = self.table.cellWidget(row, 1).value()
            if size > 0:
                tab_sizes[str(self.table.item(row, 0).text())] = size
        self.data['tab_sizes'] = tab_sizes
        return self.data

    def close(self):
        pass
