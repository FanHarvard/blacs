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
import re

from qtutils.qt.QtCore import QEvent, QObject, Qt, QTimer
from qtutils.qt.QtGui import QFont, QFontInfo
from qtutils.qt.QtWidgets import (
    QApplication,
    QFormLayout,
    QHeaderView,
    QLabel,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QDockWidget,
    QVBoxLayout,
    QWidget,
)

from labscript_utils.qtwidgets.toolpalette import ToolPalette

name = "Fonts"
module = "fonts" # should be folder name
logger = logging.getLogger('BLACS.plugin.%s'%module)

# Set by Plugin.plugin_setup_complete so that the Setting page can list the
# currently existing tabs
PLUGIN = None

# The font size rule is appended to the style sheets of the central widget and
# of each dock between these markers, so that it can be found and replaced
BLOCK_START = '/* BLACS fonts plugin: start */'
BLOCK_END = '/* BLACS fonts plugin: end */'
_BLOCK_RE = re.compile(r'\n?' + re.escape(BLOCK_START) + r'.*?' + re.escape(BLOCK_END), re.DOTALL)


def without_block(stylesheet):
    """A style sheet with the font size rule of this plugin removed"""
    return _BLOCK_RE.sub('', stylesheet)


def pixel_size(font):
    """The size of a font in pixels, also for fonts whose size is set in points"""
    if font.pixelSize() > 0:
        return font.pixelSize()
    return QFontInfo(font).pixelSize()


class Plugin(object):
    """Font sizes, in pixels, of the whole application and of each tab. Only the
    size is changed: the family stays the suite font set by setup_application().

    The sizes are applied with style sheet rules: below a widget with a style
    sheet (the theme plugin sets one on the central widget and on each dock),
    QWidget.setFont() and QApplication.setFont() do not reach the child
    widgets. The default size rule is appended to the style sheet of the
    central widget and of each dock, after the theme plugin's rules, so that
    it also overrides the font size the theme gives the digital outputs. It
    is re-appended whenever another plugin replaces those style sheets. It is
    not put on the main window itself: a style sheet change there makes BLACS
    refresh the style of every widget in the window. Per-tab sizes are rules
    on each tab's top-level widget. The application font is set too, for the
    menus and for windows outside the main window."""
    def __init__(self, initial_settings):
        self.menu = None
        self.notifications = {}
        self.BLACS = None
        self.initial_settings = initial_settings
        self._startup_font = None
        self._startup_pixel_size = None
        # The rule block currently applied to the style sheet targets
        self._block = ''
        self._watcher = None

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
        self._watcher = StyleSheetWatcher(self)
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

        # The application font, for the menus and for windows outside the
        # main window (dialogs, worker terminal output). Only the size
        # changes. Set it first: widgets below a style sheet take the
        # application font as it is at the moment a font rule is removed,
        # and are not updated by a later QApplication.setFont().
        qapplication = QApplication.instance()
        font = QFont(self._startup_font)
        font.setPixelSize(effective_default)
        if font != qapplication.font():
            qapplication.setFont(font)

        # The default size applies to the central widget and the docks. To
        # remove a rule, first apply one at the default size: internal editors
        # of complex widgets (spin boxes, combo boxes) keep the last font a
        # style sheet gave them when a font rule simply disappears, so they
        # must be flushed to the right size before the rule is removed.
        if default_size > 0:
            self._block = self._make_block(default_size)
            for widget in self._stylesheet_targets():
                self._apply_block(widget)
        else:
            self._block = ''
            flush_block = self._make_block(effective_default)
            for widget in self._stylesheet_targets():
                if BLOCK_START in widget.styleSheet():
                    widget.setStyleSheet(without_block(widget.styleSheet()) + flush_block)
                    self._apply_block(widget)

        # Per-tab overrides: a style sheet on the tab's top-level widget takes
        # precedence over the dock one for the tab's contents. The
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

        # Tool palettes (the grids of output widgets) fix their row heights
        # when they lay out their widgets, which they do not redo when the
        # font changes, so text of a larger size would be cut off
        QTimer.singleShot(0, self._relayout_tool_palettes)

    def _relayout_tool_palettes(self):
        if self.BLACS is None:
            return
        for tab_name, tab in self.BLACS.get('tablist', {}).items():
            try:
                if tab._ui is None:
                    continue
                for palette in tab._ui.findChildren(ToolPalette):
                    palette._layout_widgets(force_relayout=True)
            except Exception:
                logger.exception('Could not lay out the widgets of tab %s', tab_name)

    @staticmethod
    def _make_block(size):
        return '\n%s%s\n%s' % (BLOCK_START, Plugin._rule(size), BLOCK_END)

    def _stylesheet_targets(self):
        ui = self.BLACS['ui']
        targets = [ui.centralwidget] + ui.findChildren(QDockWidget)
        for widget in targets:
            self._watcher.watch(widget)
        return targets

    def _apply_block(self, widget):
        """Put the current rule block at the end of a widget's style sheet"""
        stylesheet = widget.styleSheet()
        wanted = without_block(stylesheet) + self._block
        if stylesheet != wanted:
            widget.setStyleSheet(wanted)

    def reapply_block(self, widget):
        """Called after another plugin may have replaced a widget's style sheet"""
        try:
            self._apply_block(widget)
        except RuntimeError:
            # The widget has been deleted
            pass

    def get_save_data(self):
        return {}

    def close(self):
        pass


class StyleSheetWatcher(QObject):
    """Re-appends the font size rule after another plugin (the theme plugin)
    replaces the style sheet of the central widget or of a dock"""
    def __init__(self, plugin):
        QObject.__init__(self)
        self.plugin = plugin
        self._pending = {}

    def watch(self, widget):
        if not widget.property('_blacs_fonts_watched'):
            widget.setProperty('_blacs_fonts_watched', True)
            widget.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.StyleChange and self.plugin._block:
            if BLOCK_START not in obj.styleSheet() or not obj.styleSheet().endswith(BLOCK_END):
                # Defer: do not change the style sheet while Qt is
                # delivering the event about the previous change
                if id(obj) not in self._pending:
                    self._pending[id(obj)] = obj
                    QTimer.singleShot(0, lambda key=id(obj): self._reapply(key))
        return False

    def _reapply(self, key):
        widget = self._pending.pop(key, None)
        if widget is not None:
            self.plugin.reapply_block(widget)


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
