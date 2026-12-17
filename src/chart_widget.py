"""
Charts of the spending summary: monthly bars, distribution donut, trend and year comparison.
"""
import logging
import re
from datetime import datetime
from typing import Callable, Optional

import matplotlib
import numpy as np
import pandas as pd
from bidi import get_display
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from PyQt5.QtCore import QSize, Qt
from PyQt5.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QMessageBox, QPushButton, QStackedWidget, QVBoxLayout,
    QWidget
)

from src.translations import Translations

logger = logging.getLogger(__name__)

_HEBREW = re.compile('[֐-׿]')
_BRACKETS = '()[]{}<>'
_MIRRORED = str.maketrans(_BRACKETS, ')(][}{><')
# A non-spacing mark stays beside its bracket, so its side shows which way the bracket was read
_MARK = '⃐'
_RLM = '‏'  # Invisible right-to-left mark

_MAX_LABEL = 22  # Longer names are cut
_LONG_LABEL = 14  # A legend with a longer name gets two columns instead of four
_MIN_SLICE = 0.04  # Pie slices below this share of the spending are grouped together
_MAX_SLICES = 7  # So is everything past this many of the largest
_MARKERS = ('s', '^', 'D', 'v', 'P')  # The total line has its own circle
_HATCHES = ('', '///', '...', 'xxx', '\\\\\\', '+++')
_CLICK_REACH = 8  # Pixels around a data point of a trend line
_EXPORT_SIZE = (11, 6.5)  # Inches
# Below this canvas height the title and axis name leave the plot no room, so they are dropped
_COMPACT_HEIGHT = 250
FLAT_MONTHS_WIDTH = 700  # From this width the month names fit without rotation
_FLAT_NAME_WIDTH = 140  # Width a subcategory name needs to stay horizontal
_SIDE_LEGEND_WIDTH = 900  # From this width a low chart puts its legend beside the plot


def _reorder_line(line: str, base_dir: str) -> str:
    """Put one line in drawing order, mirroring the brackets that are read right to left."""
    marked = ''.join(char + _MARK if char in _BRACKETS else char for char in line)
    chars = iter(get_display(marked, base_dir=base_dir))
    ordered = []
    for char in chars:
        if char == _MARK:  # The mark came out first, so this bracket is read right to left
            ordered.append(next(chars).translate(_MIRRORED))
        else:
            ordered.append(char)
            if char in _BRACKETS:
                next(chars)  # Read left to right: drop the mark after it
    return ''.join(ordered).replace(_RLM, '')


def visual_order(text, rtl: bool) -> str:
    """
    Reorder Hebrew text for matplotlib, which draws every string left to right.

    Args:
        text: Text in logical (typing) order
        rtl: True when the surrounding sentence reads right to left

    Returns:
        The text in the order it has to be drawn
    """
    text = str(text)
    if not _HEBREW.search(text):
        return text
    return '\n'.join(_reorder_line(line, 'R' if rtl else 'L') for line in text.split('\n'))


def shorten(name) -> str:
    """Cut a long name and add an ellipsis. Call before reordering."""
    name = str(name)
    if len(name) <= _MAX_LABEL:
        return name
    cut = name[:_MAX_LABEL - 1].rstrip()
    # Without the mark, a cut Hebrew name in an English sentence gets the ellipsis on the wrong side
    return cut + '…' + (_RLM if _HEBREW.match(cut[-1]) else '')


class _ViewStack(QStackedWidget):
    """
    A stack whose size hint does not follow the size of the canvas.

    The canvas reports its current size as its hint, so every switch of view made the window
    layout ask again and take height from the chart.
    """

    def __init__(self, hint: QSize):
        super().__init__()
        self._hint = hint

    def sizeHint(self) -> QSize:
        return self._hint


class ChartWidget(QWidget):
    """Widget for displaying the summary as one of several charts or as a table."""

    def __init__(self, translations: Translations, parent=None):
        """
        Initialize chart widget.

        Args:
            translations: Translations object for localized UI text
            parent: Parent widget (optional)
        """
        super().__init__(parent)
        self.translations = translations
        self.summary_df = None
        self.full_summary_df = None  # What "Back" restores
        self.history_df = None  # Every year, for the comparison chart
        self.on_show_all_callback = None
        self.on_category_chosen = None  # Called instead of filtering when a category is clicked
        self.current_category_filter = None
        self.click_map = []  # (artist, category) pairs that open a category
        self._compact = False  # Whether the current drawing is the low-canvas one
        self._exporting = False
        self.table = None  # The summary table, set by set_table()
        self._chart_kind = 'bar'  # The chart to show when a table row is opened

        layout = QVBoxLayout()
        button_layout = QHBoxLayout()

        self.chart_type_combo = QComboBox()
        self.chart_type_combo.setAccessibleName(translations.get('chart_type_label'))
        for kind in ('bar', 'pie', 'trend', 'compare'):
            self.chart_type_combo.addItem(translations.get(f'chart_type_{kind}'), kind)
        self.chart_type_combo.currentIndexChanged.connect(self._on_controls_changed)
        button_layout.addWidget(self.chart_type_combo)

        # Only the distribution chart can be narrowed to one month
        self.month_combo = QComboBox()
        self.month_combo.setAccessibleName(translations.get('month'))
        self.month_combo.addItem(translations.get('all_months'), 'all')
        for month in range(1, 13):
            self.month_combo.addItem(translations.get(f'month_{month}'), month)
        self.month_combo.setVisible(False)
        self.month_combo.currentIndexChanged.connect(self._on_month_changed)
        button_layout.addWidget(self.month_combo)

        self.show_all_btn = QPushButton()
        self._set_opened_from_table(False)
        self.show_all_btn.setVisible(False)
        self.show_all_btn.setAutoDefault(True)  # So that Enter presses it, not only Space
        self.show_all_btn.clicked.connect(self.on_show_all_clicked)
        button_layout.addWidget(self.show_all_btn)

        button_layout.addStretch()

        self.export_btn = QPushButton(translations.get('export_chart'))
        self.export_btn.clicked.connect(self.export_chart)
        # It is hidden in the table view, and the toolbar must keep its height there
        policy = self.export_btn.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.export_btn.setSizePolicy(policy)
        button_layout.addWidget(self.export_btn)

        layout.addLayout(button_layout)

        # The constrained layout is recomputed on every draw, so it follows window resizes
        self.figure = Figure(figsize=(8, 6), layout='constrained')
        self.canvas = FigureCanvas(self.figure)
        self.canvas.mpl_connect('button_press_event', self._on_canvas_click)
        self.canvas.mpl_connect('motion_notify_event', self._on_canvas_hover)
        self.canvas.mpl_connect('resize_event', self._on_canvas_resize)
        self.stack = _ViewStack(self.canvas.sizeHint())
        self.stack.addWidget(self.canvas)
        layout.addWidget(self.stack)
        self.setLayout(layout)

    # --- Table ---

    def set_table(self, table: QWidget):
        """Offer a table as one more way to view the summary."""
        self.table = table
        self.stack.addWidget(table)
        self.chart_type_combo.addItem(self.translations.get('chart_type_table'), 'table')

    def _set_opened_from_table(self, opened: bool):
        """Remember whether "Back" returns to the table, and say so on the button."""
        self._opened_from_table = opened
        self.show_all_btn.setText(self.translations.get('back_to_table' if opened else 'back'))

    def leave_table(self):
        """Switch from the table to the last chart, to show what was picked in it."""
        self._set_opened_from_table(False)
        if self.chart_type_combo.currentData() != 'table':
            return
        self._select_kind(self._chart_kind)
        self._set_opened_from_table(True)
        self.show_all_btn.setFocus()  # The focused table is now hidden

    def _select_kind(self, kind: str):
        self.chart_type_combo.setCurrentIndex(self.chart_type_combo.findData(kind))

    # --- Data ---

    def set_history(self, history_df: Optional[pd.DataFrame]):
        """Set the records of every year, which the year comparison draws from."""
        self.history_df = history_df
        if self.summary_df is not None and self.chart_type_combo.currentData() == 'compare':
            self._redraw()

    def update_chart(self, summary_df: pd.DataFrame, category_filter: Optional[str] = None,
                     full_summary_df: Optional[pd.DataFrame] = None,
                     show_all_callback: Optional[Callable] = None):
        """
        Show new summary data.

        Args:
            summary_df: DataFrame with columns: year, month, category, subcat, monthly_amount
            category_filter: Optional category to break down into subcategories
            full_summary_df: Optional data that "Back" returns to
            show_all_callback: Optional callback that "Back" calls instead
        """
        self.summary_df = summary_df
        self.full_summary_df = full_summary_df if full_summary_df is not None else summary_df
        self.on_show_all_callback = show_all_callback
        self.current_category_filter = category_filter or None
        if self.current_category_filter is None:
            self._set_opened_from_table(False)  # There is no category left to go back from
        self._redraw()

    def update_chart_by_subcategory(self, summary_df: pd.DataFrame, category: str,
                                    full_summary_df: Optional[pd.DataFrame] = None,
                                    show_all_callback: Optional[Callable] = None):
        """Show the subcategory breakdown of one category."""
        self.update_chart(summary_df, category_filter=category,
                          full_summary_df=full_summary_df, show_all_callback=show_all_callback)

    # --- Drawing ---

    def _on_controls_changed(self):
        kind = self.chart_type_combo.currentData()
        if kind != 'table':
            self._chart_kind = kind
        self._set_opened_from_table(False)
        self.month_combo.setVisible(kind == 'pie')
        self.export_btn.setVisible(kind != 'table')
        if kind == 'table':
            self.stack.setCurrentWidget(self.table)
        else:
            self.stack.setCurrentWidget(self.canvas)
        if self.summary_df is not None:
            self._redraw()

    def _on_month_changed(self):
        # Unlike a change of view, this keeps the way back to the table
        if self.summary_df is not None:
            self._redraw()

    def _redraw(self):
        """Draw the selected chart type for the current data and category."""
        self._compact = self._is_compact()
        self.figure.clear()
        self.click_map = []
        self.canvas.unsetCursor()
        category = self.current_category_filter
        kind = self.chart_type_combo.currentData()
        # The table always lists every category, so it has nothing to go back from
        self.show_all_btn.setVisible(category is not None and kind != 'table')
        if kind == 'table':
            return

        # An exception that escapes a Qt slot closes the application, so it stops here
        try:
            df = self.summary_df
            if category is not None:
                df = df[df['category'] == category]
            if kind == 'compare':
                self._draw_compare(category)
            elif df is None or df.empty:
                self._draw_message('no_data')
            elif kind == 'pie':
                self._draw_pie(df, category)
            elif kind == 'trend':
                self._draw_trend(df, category)
            elif category is not None:
                self._draw_subcategory_bars(df, category)
            else:
                self._draw_bars(df)
        except Exception:
            logger.exception("Failed to draw the chart")
            self.figure.clear()
            self._draw_message('chart_error')
        self.canvas.draw()

    def _is_compact(self) -> bool:
        """True when the canvas on screen is too low for the full chart."""
        height = self.figure.bbox.height / self.canvas.device_pixel_ratio
        return not self._exporting and height < _COMPACT_HEIGHT

    def _on_canvas_resize(self, event):
        if self.summary_df is not None and self._is_compact() != self._compact:
            self._redraw()

    def _overview_title(self, ax, base: str, category: Optional[str] = None, **kwargs):
        """Title a chart. A low canvas keeps only titles that name a category."""
        if category is None and self._compact:
            return
        if self._compact:
            kwargs.update(pad=4, fontsize=10)
        ax.set_title(self._title(base, category), **kwargs)

    def _text(self, text) -> str:
        return visual_order(text, self.translations.is_rtl())

    def _title(self, base: str, category: Optional[str] = None) -> str:
        return self._text(f"{base} - {category}" if category is not None else base)

    def _draw_message(self, key: str):
        ax = self.figure.add_subplot(111)
        ax.text(0.5, 0.5, self._text(self.translations.get(key)), ha='center', va='center', fontsize=14)
        ax.axis('off')

    @staticmethod
    def _monthly(df: pd.DataFrame) -> list:
        """Totals for January to December, zero where there are no records."""
        totals = df.groupby('month')['monthly_amount'].sum()
        return [float(totals.get(month, 0.0)) for month in range(1, 13)]

    def _month_axis(self, ax):
        """Label the x axis with month names; January is on the reading-start side."""
        ax.set_xticks(range(12))
        width = self.figure.bbox.width / self.canvas.device_pixel_ratio
        flat = self._compact and width >= FLAT_MONTHS_WIDTH
        ax.set_xticklabels([self._text(self.translations.get(f'month_{m}')) for m in range(1, 13)],
                           rotation=0 if flat else 45, fontsize=8 if self._compact else None)
        if self.translations.is_rtl():
            ax.invert_xaxis()

    def _add_legend(self):
        """Put the legend outside the plot, so it hides nothing."""
        if self._compact and self.figure.bbox.width / self.canvas.device_pixel_ratio >= _SIDE_LEGEND_WIDTH:
            self.figure.legend(loc='outside right center', ncol=1, fontsize=8)  # Height is what is missing
            return
        labels = self.figure.axes[0].get_legend_handles_labels()[1]
        columns = 2 if any(len(label) > _LONG_LABEL for label in labels) else 4
        self.figure.legend(loc='outside upper center', ncol=columns, fontsize=9)

    def _draw_bars(self, df: pd.DataFrame):
        ax = self.figure.add_subplot(111)
        for bar, value in zip(ax.bar(range(12), self._monthly(df), color='#4CAF50'), self._monthly(df)):
            if value != 0:
                ax.annotate(f"₪{value:,.0f}", xy=(bar.get_x() + bar.get_width() / 2, value),
                            xytext=(0, 4), textcoords="offset points",
                            ha='center', va='bottom', fontsize=8, color='#333333')
        self._month_axis(ax)
        ax.set_ylabel(self._text(self.translations.get('amount')))
        ax.margins(y=0.3 if self._compact else 0.2)  # Room for the amounts above the bars
        if not self._compact:
            ax.set_xlabel(self._text(self.translations.get('month')))
        self._overview_title(ax, self.translations.get('year_overview'))

    def _draw_subcategory_bars(self, df: pd.DataFrame, category: str):
        totals = df.groupby('subcat')['monthly_amount'].sum().sort_values(ascending=False)
        names = [self._text(shorten(name)) for name in totals.index]
        values = totals.tolist()
        amount = self._text(self.translations.get('amount'))
        ax = self.figure.add_subplot(111)
        size = 8 if self._compact else 9

        if self.translations.is_rtl():
            # Horizontal bars keep Hebrew names readable
            ax.barh(range(len(values)), values, color='#2E86AB')
            ax.set_yticks(range(len(values)))
            ax.set_yticklabels(names, fontsize=size if self._compact else None)
            if self._compact:
                ax.set_xticks([])  # The amounts are written on the bars
            else:
                ax.set_xlabel(amount)
            for row, value in enumerate(values):
                ax.text(value, row, f' ₪{value:,.0f}', va='center', ha='left', fontsize=size)
            ax.margins(x=0.15)
            ax.invert_yaxis()  # Largest on top
            ax.grid(axis='x', alpha=0.3, linestyle='--')
        else:
            ax.bar(range(len(values)), values, color='#2E86AB')
            ax.set_xticks(range(len(values)))
            width = self.figure.bbox.width / self.canvas.device_pixel_ratio
            flat = self._compact and width >= _FLAT_NAME_WIDTH * len(names)
            ax.set_xticklabels(names, rotation=0 if flat else 45, ha='center' if flat else 'right',
                               fontsize=size if self._compact else None)
            ax.margins(y=0.3 if self._compact else 0.2)  # Room for the amounts above the bars
            if self._compact:
                ax.set_yticks([])
            else:
                ax.set_ylabel(amount)
            for column, value in enumerate(values):
                ax.text(column, value, f'₪{value:,.0f}', ha='center', va='bottom', fontsize=size)
            ax.grid(axis='y', alpha=0.3, linestyle='--')

        self._overview_title(ax, self.translations.get('subcategories_breakdown'), category, pad=15)

    def _slice_label(self, name, share: float) -> str:
        """The name followed by its percentage, in the reading direction of the interface."""
        # Reordered apart from the name, or the percentage can jump to the other side of it
        parts = [self._text(shorten(name)), f"{share:.1%}"]
        if self.translations.is_rtl():
            parts.reverse()
        return ' '.join(parts)

    def _draw_pie(self, df: pd.DataFrame, category: Optional[str]):
        month = self.month_combo.currentData()
        if month != 'all':
            df = df[df['month'] == month]

        totals = df.groupby('subcat' if category is not None else 'category')['monthly_amount'].sum()
        # A slice cannot be negative, so groups where refunds outweigh spending are not drawn
        positive = totals[totals > 0].sort_values(ascending=False)
        refunds = -totals[totals < 0].sum()
        if positive.empty:
            self._draw_message('chart_only_refunds' if refunds > 0 else 'no_data')
            return

        spent = positive.sum()
        small = positive[(positive < spent * _MIN_SLICE) | (np.arange(len(positive)) >= _MAX_SLICES)]
        if not 2 <= len(small) < len(positive):
            small = positive.iloc[:0]
        shown = positive.drop(small.index)

        names = list(shown.index)
        values = shown.tolist()
        labels = [self._slice_label(name, value / spent) for name, value in shown.items()]
        if len(small):
            names.append(None)  # The grouped slice does not open a category
            values.append(small.sum())
            labels.append(self._slice_label(self.translations.get('chart_smaller_items'), small.sum() / spent))

        colors = matplotlib.colormaps['tab10']
        ax = self.figure.add_subplot(111)
        wedges = ax.pie(
            values, labels=None if self._compact else labels, startangle=90,
            colors=[colors(i % 10) for i in range(len(values))],
            wedgeprops={'width': 0.3}, textprops={'fontsize': 9})[0]
        # The net total, so it matches the table and the bars
        total = f"₪{totals.sum():,.0f}"
        if self._compact:
            # No room around or inside a small ring: names and total go into a list beside it
            self.figure.legend(wedges, labels, loc='outside right center', ncol=2, fontsize=8,
                               title=total, title_fontproperties={'weight': 'bold', 'size': 9})
        else:
            ax.text(0, 0, total, ha='center', va='center', fontsize=12, fontweight='bold')
        ax.axis('equal')

        title = self.translations.get('subcategories_breakdown' if category is not None else 'year_overview')
        if month != 'all':
            title += f" ({self.translations.get(f'month_{month}')})"
        self._overview_title(ax, title, category, pad=20)
        if refunds > 0:
            note = self.translations.get('chart_refunds_not_drawn', amount=f"₪{refunds:,.0f}")
            if self._compact:
                note = note.replace('\n', ' ')
            self.figure.supxlabel(self._text(note), fontsize=8, color='#555555')

        if category is None:
            self.click_map = [(wedge, name) for wedge, name in zip(wedges, names) if name is not None]

    def _draw_trend(self, df: pd.DataFrame, category: Optional[str]):
        ax = self.figure.add_subplot(111)
        colors = matplotlib.colormaps['tab10']
        column = 'subcat' if category is not None else 'category'
        largest = df.groupby(column)['monthly_amount'].sum().sort_values(ascending=False)

        if category is None:
            ax.plot(range(12), self._monthly(df), marker='o', linewidth=3, color='#333333',
                    label=self._text(self.translations.get('total_spending')))

        for index, name in enumerate(largest.head(5 if category is not None else 3).index):
            line, = ax.plot(range(12), self._monthly(df[df[column] == name]),
                            label=self._text(shorten(name)), color=colors(index),
                            marker=_MARKERS[index], linestyle='--' if category is None else '-')
            if category is None:
                self.click_map.append((line, name))

        ax.set_ylim(bottom=min(ax.get_ylim()[0], 0))
        self._add_legend()
        ax.grid(True, alpha=0.3)
        self._month_axis(ax)
        self._overview_title(ax, self.translations.get('chart_type_trend'), category, pad=15)

    def _draw_compare(self, category: Optional[str]):
        df = self.history_df if self.history_df is not None else self.full_summary_df
        if df is None or df.empty:
            self._draw_message('no_data')
            return
        # Taken before filtering, so a category missing in one year shows zeros there
        years = sorted(df['year'].unique())
        if len(years) < 2:
            self._draw_message('chart_need_two_years')
            return
        if category is not None:
            df = df[df['category'] == category]

        ax = self.figure.add_subplot(111)
        colors = matplotlib.colormaps['tab10']
        width = 0.8 / len(years)
        for index, year in enumerate(years):
            offset = (index - (len(years) - 1) / 2) * width
            ax.bar(np.arange(12) + offset, self._monthly(df[df['year'] == year]), width,
                   label=str(int(year)), color=colors(index % 10),
                   hatch=_HATCHES[index % len(_HATCHES)], edgecolor='white', linewidth=0)
        self._add_legend()
        ax.grid(axis='y', alpha=0.3)
        self._month_axis(ax)
        self._overview_title(ax, self.translations.get('chart_type_compare'), category, pad=15)

    # --- Interaction ---

    def _category_at(self, event) -> Optional[str]:
        """The category that a click at this position opens, or None."""
        if self.current_category_filter is not None:
            return None
        nearest, found = _CLICK_REACH * self.canvas.device_pixel_ratio, None
        for artist, category in self.click_map:
            if not isinstance(artist, Line2D):
                if artist.contains(event)[0]:
                    return category
                continue
            # A line opens its category only near a month that has an amount
            points = artist.get_xydata()
            pixels = artist.get_transform().transform(points[points[:, 1] != 0])
            distance = min(np.hypot(*(pixels - (event.x, event.y)).T), default=np.inf)
            if distance <= nearest:
                nearest, found = distance, category
        return found

    def _on_canvas_click(self, event):
        """Open the category whose slice or data point was clicked."""
        # The first press of a double click already acted, possibly on the table behind this tab
        if event.dblclick:
            return
        category = self._category_at(event)
        if category is None:
            return
        if self.on_category_chosen:
            self.on_category_chosen(category)
        else:
            self.current_category_filter = category
            self._redraw()

    def _on_canvas_hover(self, event):
        """Show a pointing hand over anything that opens a category."""
        if self._category_at(event) is None:
            self.canvas.unsetCursor()
        else:
            self.canvas.setCursor(Qt.PointingHandCursor)

    def on_show_all_clicked(self):
        """Return from a category to all categories, or to the table it was opened from."""
        back_to_table = self._opened_from_table
        self._set_opened_from_table(False)
        if self.on_show_all_callback:
            self.on_show_all_callback()
        elif self.full_summary_df is not None:
            self.update_chart(self.full_summary_df)
        if back_to_table:
            self._select_kind('table')
            self.table.setFocus()

    def export_chart(self):
        """Save the current chart as a PNG or PDF file."""
        if self.summary_df is None:
            return

        filename, _ = QFileDialog.getSaveFileName(
            self,
            self.translations.get('export_chart'),
            f"budget_chart_{datetime.now().strftime('%Y%m%d')}.png",
            "PNG Files (*.png);;PDF Files (*.pdf)"
        )
        if not filename:
            return

        # A fixed size, so the file does not depend on how large the window is
        on_screen = self.figure.get_size_inches().copy()
        saved = False
        self._exporting = True  # The file gets the full chart even when the screen shows the low one
        try:
            self.figure.set_size_inches(*_EXPORT_SIZE, forward=False)
            self._redraw()
            self.figure.savefig(filename, dpi=300)
            saved = True
        except (OSError, ValueError):
            logger.exception("Failed to export the chart to %s", filename)
        finally:
            self._exporting = False
            self.figure.set_size_inches(on_screen, forward=False)
            self._redraw()

        if saved:
            QMessageBox.information(self, self.translations.get('success_title'),
                                    self.translations.get('chart_exported'))
        else:
            QMessageBox.warning(self, self.translations.get('error_title'),
                                self.translations.get('chart_export_failed'))
