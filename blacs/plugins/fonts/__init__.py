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
from qtutils.qt.QtGui import QFont, QFontInfo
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


def pixel_size(font):
    """The size of a font in pixels, also for fonts whose size is set in points"""
    if font.pixelSize() > 0:
        return font.pixelSize()
    return QFontInfo(font).pixelSize()


class Plugin(object):
    """Font sizes, in pixels, of the whole application and of each tab. Only the
    size is changed: the family stays the suite font set by setup_application().

    The sizes are applied with style sheet rules on the main window and on the
    tabs: below a widget with a style sheet (the theme plugin sets one on the
    central widget and on each dock), QWidget.setFont() and
    QApplication.setFont() do not reach the child widgets. The application
    font is set too, for windows outside the main window."""
    def __init__(self, initial_settings):
        self.menu = None
        self.notifications = {}
        self.BLACS = None
        self.initial_settings = initial_settings
        self._startup_font = None
        self._startup_pixel_size = None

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
        # The main window style sheet as it is at startup; the font size rule
        # is appended to it
        self._base_stylesheet = BLACS['ui'].styleSheet()
        # Remember the font the application started with, so that a
        # default_size of 0 restores it
        self._startup_font = QFont(QApplication.instance().font())
        self._startup_pixel_size = pixel_size(self._startup_font)
        self.update_fonts()

    def update_fonts(self):
        """Apply the saved font size settings"""
        if self.BLACS is None:
            return
        default_size = self.BLACS['settings'].get_value(Setting, 'default_size') or 0
        tab_sizes = self.BLACS['settings'].get_value(Setting, 'tab_sizes') or {}
        self.apply_fonts(default_size, tab_sizes)

    @staticmethod
    def _rule(size):
        return "\nQWidget { font-size: %dpx; }" % size

    def apply_fonts(self, default_size, tab_sizes):
        """Apply the given font sizes (also used for live preview from the
        preferences page, with sizes that are not saved yet)"""
        if self.BLACS is None:
            return
        effective_default = default_size if default_size > 0 else self._startup_pixel_size

        # The default size applies to the whole main window. To remove a
        # rule, first apply one at the default size: internal editors of
        # complex widgets (spin boxes, combo boxes) keep the last font a style
        # sheet gave them when a font rule simply disappears, so they must be
        # flushed to the right size before the rule is removed.
        ui = self.BLACS['ui']
        if default_size > 0:
            ui.setStyleSheet(self._base_stylesheet + self._rule(default_size))
        elif ui.styleSheet() != self._base_stylesheet:
            ui.setStyleSheet(self._base_stylesheet + self._rule(effective_default))
            ui.setStyleSheet(self._base_stylesheet)

        # The application font, for windows outside the main window (dialogs,
        # worker terminal output). Only the size changes.
        qapplication = QApplication.instance()
        font = QFont(self._startup_font)
        font.setPixelSize(effective_default)
        if font != qapplication.font():
            qapplication.setFont(font)

        # Per-tab overrides: a style sheet on the tab's top-level widget takes
        # precedence over the main window one for the tab's contents. The
        # same flush is needed when clearing an override.
        for tab_name, tab in self.BLACS.get('tablist', {}).items():
            try:
                size = int(tab_sizes.get(tab_name, 0))
                if size > 0:
                    tab._ui.setStyleSheet(self._rule(size))
                elif tab._ui.styleSheet():
                    tab._ui.setStyleSheet(self._rule(effective_default))
                    tab._ui.setStyleSheet("")
            except Exception:
                logger.exception('Could not set font size of tab %s', tab_name)

    def get_save_data(self):
        return {}

    def close(self):
        pass


class SizeSpinBox(QSpinBox):
    """Spin box whose minimum is a special 'default' value. Stepping away
    from the default starts from the size the default resolves to: e.g.
    stepping up from 'default (12px)' gives 13px rather than 1px."""
    def __init__(self, get_default_size, *args, **kwargs):
        QSpinBox.__init__(self, *args, **kwargs)
        self._get_default_size = get_default_size

    def stepBy(self, steps):
        if self.value() == self.minimum() and steps:
            base = int(self._get_default_size() or 0)
            self.setValue(max(self.minimum() + 1, base + steps))
        else:
            QSpinBox.stepBy(self, steps)


class Setting(object):
    name = name

    def __init__(self, data):
        # This is our data store!
        self.data = data
        self.data.setdefault('default_size', 0)
        self.data.setdefault('tab_sizes', {})
        if self.data.get('units') != 'px':
            # Sizes saved by lab BLACS before the upstream sync are in points;
            # convert them at the standard 96 pixels per inch
            def to_px(size):
                return round(int(size) * 96 / 72) if int(size) > 0 else 0
            self.data['default_size'] = to_px(self.data['default_size'])
            self.data['tab_sizes'] = {
                tab: to_px(size) for tab, size in self.data['tab_sizes'].items()
            }
            self.data['units'] = 'px'
        self._previewed = False
        self._saved = False

    # Create the page, return the page and an icon to use on the label (the class name attribute will be used for the label text)
    def create_dialog(self, notebook):
        self._previewed = False
        self._saved = False

        ui = QWidget()
        layout = QVBoxLayout(ui)

        # The size that 'application default' corresponds to
        self._startup_size = None
        if PLUGIN is not None:
            self._startup_size = PLUGIN._startup_pixel_size
        if not self._startup_size:
            self._startup_size = pixel_size(QApplication.instance().font())

        form = QFormLayout()
        self.default_size_widget = SizeSpinBox(lambda: self._startup_size)
        self.default_size_widget.setRange(0, 72)
        self.default_size_widget.setSpecialValueText('application default (%dpx)' % self._startup_size)
        self.default_size_widget.setValue(int(self.data['default_size']))
        self.default_size_widget.valueChanged.connect(self.preview)
        self.default_size_widget.valueChanged.connect(self.update_default_labels)
        form.addRow('Default font size (px)', self.default_size_widget)
        layout.addLayout(form)

        layout.addWidget(QLabel('Font size of each tab (\'default\' follows the default size above). Changes are applied immediately; Cancel restores the saved sizes:'))

        # List the current tabs, plus any tabs with a saved override that are
        # not currently present (e.g. temporarily removed devices)
        tab_names = set(self.data['tab_sizes'])
        if PLUGIN is not None and PLUGIN.BLACS is not None:
            tab_names |= set(PLUGIN.BLACS.get('tablist', {}))
        tab_names = sorted(tab_names)

        self.table = QTableWidget(len(tab_names), 2)
        self.table.setHorizontalHeaderLabels(['Tab', 'Font size (px)'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        for row, tab_name in enumerate(tab_names):
            item = QTableWidgetItem(tab_name)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, item)
            spinbox = SizeSpinBox(lambda: self.default_size_widget.value() or self._startup_size)
            spinbox.setRange(0, 72)
            spinbox.setSpecialValueText('default')
            spinbox.setValue(int(self.data['tab_sizes'].get(tab_name, 0)))
            spinbox.valueChanged.connect(self.preview)
            self.table.setCellWidget(row, 1, spinbox)
        layout.addWidget(self.table)

        self.update_default_labels()

        return ui, None

    def update_default_labels(self, *args):
        """Show the size the 'default' entries correspond to"""
        effective = self.default_size_widget.value() or self._startup_size
        for row in range(self.table.rowCount()):
            self.table.cellWidget(row, 1).setSpecialValueText('default (%dpx)' % effective)

    def _current_tab_sizes(self):
        tab_sizes = {}
        for row in range(self.table.rowCount()):
            size = self.table.cellWidget(row, 1).value()
            if size > 0:
                tab_sizes[str(self.table.item(row, 0).text())] = size
        return tab_sizes

    def preview(self, *args):
        """Apply the sizes currently entered in the dialog immediately"""
        if PLUGIN is not None:
            self._previewed = True
            PLUGIN.apply_fonts(self.default_size_widget.value(), self._current_tab_sizes())

    def get_value(self, name):
        if name in self.data:
            return self.data[name]

        return None

    def save(self):
        self._saved = True
        self.data['default_size'] = self.default_size_widget.value()
        self.data['tab_sizes'] = self._current_tab_sizes()
        return self.data

    def close(self):
        # If the dialog was cancelled after live previewing, restore the
        # saved sizes (save() is only called when the dialog is accepted)
        if self._previewed and not self._saved and PLUGIN is not None:
            PLUGIN.update_fonts()
