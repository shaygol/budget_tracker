"""
Tests for the chart widget: chart types, category view, year comparison, clicks, export and
Hebrew text order. Expected numbers are worked out by hand from the data in each test.
"""
import struct
import sys
from datetime import date

import numpy as np
import pandas as pd
import pytest
from matplotlib.layout_engine import ConstrainedLayoutEngine
from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QTableWidget

import gui_app
from src import chart_widget, file_manager
from src.chart_widget import ChartWidget, shorten, visual_order
from src.translations import Translations

KINDS = ['bar', 'pie', 'trend', 'compare']
LONG_NAME = 'Extremely long category name here'
SHORTENED = 'Extremely long catego…'


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def delete_widgets(app):
    """Widgets left for the interpreter to destroy at exit can crash Qt after the last test."""
    yield
    for widget in app.topLevelWidgets():
        widget.close()
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def slot_errors(monkeypatch):
    """Collect exceptions raised inside Qt slots, which would otherwise close the process."""
    errors = []
    monkeypatch.setattr(sys, 'excepthook', lambda kind, value, tb: errors.append(value))
    return errors


def make_data(years=(2025,)):
    """Each month: Home 140 * month (Rent 100, Power 40), Food 60 * month."""
    return pd.DataFrame([
        {'year': year, 'month': month, 'category': category, 'subcat': subcat,
         'monthly_amount': amount * month}
        for year in years
        for month in range(1, 13)
        for category, subcat, amount in [('Home', 'Rent', 100.0), ('Home', 'Power', 40.0),
                                         ('Food', 'Market', 60.0)]
    ])


def records(*rows):
    """Records from (category, amount[, month[, year[, subcat]]]) tuples."""
    full = [row + (1, 2025, row[0])[len(row) - 2:] for row in rows]
    return pd.DataFrame([
        {'category': category, 'monthly_amount': float(amount), 'month': month, 'year': year,
         'subcat': subcat}
        for category, amount, month, year, subcat in full
    ])


def make_widget(language='en', data=None, kind=None):
    widget = ChartWidget(Translations(language))
    if data is not None:
        widget.update_chart(data)
    if kind:
        select(widget.chart_type_combo, kind)
    return widget


def shown_widget(app, data, kind, language='en'):
    """A widget with a real size, so that positions on the canvas are meaningful."""
    widget = make_widget(language)
    widget.resize(900, 640)
    widget.show()
    app.processEvents()
    widget.update_chart(data)
    select(widget.chart_type_combo, kind)
    app.processEvents()
    widget.canvas.draw()
    return widget


def select(combo, value):
    combo.setCurrentIndex(combo.findData(value))


def texts(widget):
    titles = [ax.title for ax in widget.figure.axes]
    inside = [text for ax in widget.figure.axes for text in ax.texts]
    return [t.get_text() for t in [*titles, *inside, *widget.figure.texts]]


def shares(widget):
    return [(w.theta2 - w.theta1) / 360 for w in widget.figure.axes[0].patches]


def heights(widget):
    return [bar.get_height() for bar in widget.figure.axes[0].patches]


def lines(widget):
    return {line.get_label(): list(line.get_ydata()) for line in widget.figure.axes[0].lines}


def legend_labels(widget):
    return [t.get_text() for t in widget.figure.legends[0].get_texts()]


# --- Canvas positions and mouse events ---

def qt_point(widget, data_x, data_y):
    """The Qt position on the canvas of a point given in data coordinates."""
    x, y = widget.figure.axes[0].transData.transform((data_x, data_y))
    ratio = widget.canvas.device_pixel_ratio
    return QPoint(round(x / ratio), round((widget.figure.bbox.height - y) / ratio))


def wedge_point(widget, index):
    """The middle of a slice of the donut."""
    wedge = widget.figure.axes[0].patches[index]
    angle = np.radians((wedge.theta1 + wedge.theta2) / 2)
    radius = wedge.r - wedge.width / 2
    return qt_point(widget, radius * np.cos(angle), radius * np.sin(angle))


def click(widget, point):
    QTest.mouseClick(widget.canvas, Qt.LeftButton, Qt.NoModifier, point)


def mouse(target, kind, point):
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    QApplication.sendEvent(target, QMouseEvent(kind, point, button, button, Qt.NoModifier))


# --- Drawing ---

@pytest.mark.parametrize('language', ['he', 'en'])
@pytest.mark.parametrize('category', [None, 'Home'])
def test_every_chart_type_draws(app, slot_errors, language, category):
    widget = make_widget(language)
    data = make_data((2024, 2025))
    widget.update_chart(data, category_filter=category, full_summary_df=data)
    failed = visual_order(Translations(language).get('chart_error'), language == 'he')

    for kind in KINDS[1:] + KINDS[:1]:
        select(widget.chart_type_combo, kind)
        assert failed not in texts(widget), kind
        assert widget.figure.axes[0].patches or widget.figure.axes[0].lines, kind
        assert isinstance(widget.figure.get_layout_engine(), ConstrainedLayoutEngine), kind

    assert slot_errors == []


def test_monthly_bars_add_up_every_category_and_year(app):
    widget = make_widget(data=make_data())
    assert heights(widget) == [200 * month for month in range(1, 13)]

    widget.update_chart(make_data((2024, 2025)))
    assert heights(widget) == [400 * month for month in range(1, 13)]


def test_category_view_shows_only_that_category(app):
    widget = make_widget()
    widget.update_chart_by_subcategory(make_data(), category='Home')

    # 78 is the sum of the months 1 to 12
    assert heights(widget) == [7800, 3120]
    assert [t.get_text() for t in widget.figure.axes[0].get_xticklabels()] == ['Rent', 'Power']

    select(widget.chart_type_combo, 'pie')
    assert shares(widget) == pytest.approx([7800 / 10920, 3120 / 10920], abs=1e-5)
    assert {'Rent 71.4%', 'Power 28.6%', '₪10,920'} <= set(texts(widget))

    select(widget.chart_type_combo, 'trend')
    assert lines(widget) == {'Rent': [100 * m for m in range(1, 13)], 'Power': [40 * m for m in range(1, 13)]}


def test_trend_has_a_total_line_and_one_per_category(app):
    widget = make_widget(data=make_data(), kind='trend')

    assert lines(widget) == {
        'Total Spending': [200 * m for m in range(1, 13)],
        'Home': [140 * m for m in range(1, 13)],
        'Food': [60 * m for m in range(1, 13)],
    }


@pytest.mark.parametrize('category', [None, 'Home'])
def test_trend_lines_differ_by_more_than_colour(app, category):
    data = records(*[('Home', 100, month, 2025, subcat) for month in (1, 2) for subcat in 'abcde'],
                   ('Food', 50), ('Car', 20))
    widget = make_widget()
    widget.update_chart(data, category_filter=category)
    select(widget.chart_type_combo, 'trend')

    markers = [line.get_marker() for line in widget.figure.axes[0].lines]

    assert len(markers) == (4 if category is None else 5)
    assert len(set(markers)) == len(markers)


def test_compared_years_have_their_own_heights_and_hatches(app):
    data = records(*[('Home', 10 * month, month, 2024) for month in range(1, 13)],
                   *[('Home', 20 * month, month, 2025) for month in range(1, 13)],
                   *[('Food', 5 * month, month, 2025) for month in range(1, 13)])
    widget = make_widget(data=data, kind='compare')
    first, second = widget.figure.axes[0].containers

    assert [bar.get_height() for bar in first] == [10 * m for m in range(1, 13)]
    assert [bar.get_height() for bar in second] == [25 * m for m in range(1, 13)]
    assert first[0].get_hatch() != second[0].get_hatch()
    assert legend_labels(widget) == ['2024', '2025']


def test_category_missing_in_one_year_is_compared_as_zero(app):
    data = records(('Home', 10, 1, 2024), ('Food', 7, 3, 2025))
    widget = make_widget()
    widget.update_chart(data, category_filter='Food')
    select(widget.chart_type_combo, 'compare')
    first, second = widget.figure.axes[0].containers

    assert [bar.get_height() for bar in first] == [0] * 12
    assert [bar.get_height() for bar in second] == [0, 0, 7] + [0] * 9


def test_comparison_uses_every_year_while_one_year_is_shown(app):
    widget = make_widget()
    history = make_data((2024, 2025))
    widget.set_history(history)
    widget.update_chart(history[history['year'] == 2025])

    select(widget.chart_type_combo, 'compare')

    assert legend_labels(widget) == ['2024', '2025']


def test_new_history_redraws_the_comparison(app):
    widget = make_widget(data=make_data(), kind='compare')
    assert 'At least two years of data are needed' in texts(widget)

    widget.set_history(make_data((2024, 2025)))

    assert heights(widget) == [200 * m for m in range(1, 13)] * 2


@pytest.mark.parametrize('data', [pd.DataFrame(), None])
def test_comparison_without_data(app, slot_errors, data):
    widget = make_widget(kind='compare')
    widget.update_chart(data)

    assert 'No data available' in texts(widget)
    assert slot_errors == []


# --- Pie ---

def test_pie_slices_labels_and_centre(app):
    widget = make_widget(data=records(('C', 200), ('A', 500), ('B', 300)), kind='pie')

    assert shares(widget) == pytest.approx([0.5, 0.3, 0.2], abs=1e-5)
    assert [t for t in texts(widget) if t.endswith('%')] == ['A 50.0%', 'B 30.0%', 'C 20.0%']
    assert '₪1,000' in texts(widget)


def test_pie_writes_nothing_on_the_slices(app):
    widget = make_widget(data=records(('A', 75), ('B', 25)), kind='pie')

    assert [t.get_text() for t in widget.figure.axes[0].texts] == ['A 75.0%', 'B 25.0%', '₪100']


def test_small_slices_are_grouped_apart_from_a_category_called_other(app):
    data = records(('A', 900), ('Other', 60), ('C', 20), ('D', 20))
    widget = make_widget(data=data, kind='pie')

    assert shares(widget) == pytest.approx([0.90, 0.06, 0.04], abs=1e-5)
    assert {'A 90.0%', 'Other 6.0%', 'Smaller items 4.0%'} <= set(texts(widget))
    assert [name for _, name in widget.click_map] == ['A', 'Other']


def test_a_single_small_slice_is_not_grouped(app):
    widget = make_widget(data=records(('A', 970), ('B', 30)), kind='pie')

    assert shares(widget) == pytest.approx([0.97, 0.03], abs=1e-5)
    assert 'B 3.0%' in texts(widget)


@pytest.mark.parametrize('amounts,expected', [
    # Nine slices of at least 4%: the two past the seven largest are grouped
    ([200, 160, 140, 120, 100, 90, 80, 60, 50], [200, 160, 140, 120, 100, 90, 80, 110]),
    # Eight: only one is past the seven largest, so it stays
    ([200, 160, 140, 130, 120, 100, 90, 60], [200, 160, 140, 130, 120, 100, 90, 60]),
    # Every item is below 4%, so grouping would leave nothing separate
    ([10] * 30, [10] * 30),
])
def test_only_the_seven_largest_slices_stay_separate(app, amounts, expected):
    data = records(*[(f'c{i:02}', amount) for i, amount in enumerate(amounts)])
    widget = make_widget(data=data, kind='pie')

    assert shares(widget) == pytest.approx([value / sum(expected) for value in expected], abs=1e-5)


def test_pie_centre_is_the_net_total_and_refunds_are_explained(app):
    widget = make_widget(data=records(('Home', 100), ('Food', 300), ('Travel', -50)), kind='pie')

    assert shares(widget) == pytest.approx([0.75, 0.25], abs=1e-5)
    assert '₪350' in texts(widget)  # 100 + 300 - 50
    assert {'Food 75.0%', 'Home 25.0%'} <= set(texts(widget))  # Of the 400 shown, not of 350
    assert [t.get_text() for t in widget.figure.texts] == [
        'Net refunds of ₪50 are not drawn.\nPercentages are of the spending shown.']


def test_pie_without_refunds_has_no_footnote(app):
    widget = make_widget(data=records(('Home', 100), ('Food', 300)), kind='pie')

    assert widget.figure.texts == []


def test_refunds_of_a_subcategory_are_explained_too(app):
    data = records(('Home', 80, 1, 2025, 'Rent'), ('Home', -30, 1, 2025, 'Power'))
    widget = make_widget()
    widget.update_chart(data, category_filter='Home')
    select(widget.chart_type_combo, 'pie')

    assert '₪50' in texts(widget)
    assert any('₪30' in text for text in texts(widget))


@pytest.mark.parametrize('amounts,message', [
    ([-5, -10], 'There are only refunds for this period'),
    ([0, 0], 'No data available'),
])
def test_pie_with_nothing_positive_says_why(app, slot_errors, amounts, message):
    widget = make_widget(data=records(('Home', amounts[0]), ('Food', amounts[1])), kind='pie')

    assert not widget.figure.axes[0].patches
    assert message in texts(widget)
    assert slot_errors == []


def test_pie_month_choice_limits_the_data(app):
    widget = make_widget(data=make_data(), kind='pie')

    select(widget.month_combo, 3)

    assert '₪600' in texts(widget)  # (100 + 40 + 60) * 3
    assert shares(widget) == pytest.approx([0.7, 0.3], abs=1e-5)


def test_month_without_records_has_no_data(app):
    widget = make_widget(data=records(('Home', 100)), kind='pie')

    select(widget.month_combo, 2)

    assert 'No data available' in texts(widget)


def test_month_choice_is_offered_for_the_pie_only(app):
    widget = make_widget(data=make_data())
    assert not widget.month_combo.isVisibleTo(widget)

    select(widget.chart_type_combo, 'pie')
    assert widget.month_combo.isVisibleTo(widget)

    select(widget.chart_type_combo, 'trend')
    assert not widget.month_combo.isVisibleTo(widget)


# --- Long names and legends ---

def test_long_names_are_cut():
    assert shorten(LONG_NAME) == SHORTENED
    assert shorten('x' * 22) == 'x' * 22
    assert shorten('x' * 23) == 'x' * 21 + '…'


@pytest.mark.parametrize('rtl', [True, False])
def test_cut_hebrew_name_keeps_the_ellipsis_after_its_last_letter(rtl):
    # Drawn left to right, the end of a Hebrew name is on the left
    assert visual_order(shorten('א' * 30), rtl) == '…' + 'א' * 21


def test_long_names_are_cut_in_every_chart(app):
    data = records((LONG_NAME, 100), ('Food', 50))
    widget = make_widget(data=data, kind='pie')
    assert f'{SHORTENED} 66.7%' in texts(widget)

    select(widget.chart_type_combo, 'trend')
    assert SHORTENED in legend_labels(widget)

    widget.update_chart(records(('Home', 100, 1, 2025, LONG_NAME)), category_filter='Home')
    select(widget.chart_type_combo, 'bar')
    assert [t.get_text() for t in widget.figure.axes[0].get_xticklabels()] == [SHORTENED]


@pytest.mark.parametrize('name,columns', [('Car', 4), ('A rather long name', 2)])
def test_legend_columns_depend_on_the_name_length(app, name, columns):
    data = records(('Home', 300), ('Food', 200), (name, 100))
    widget = shown_widget(app, data, 'trend')

    entries = widget.figure.legends[0].get_texts()

    assert len(entries) == 4
    assert len({round(t.get_window_extent().x0) for t in entries}) == columns


@pytest.mark.parametrize('kind', ['trend', 'compare'])
@pytest.mark.parametrize('size', [(900, 640), (600, 320)])
def test_legend_does_not_cover_the_chart(app, kind, size):
    data = pd.concat([make_data((2024, 2025)),
                      records(*[(f'{LONG_NAME} {i}', 9000) for i in range(3)])])
    widget = shown_widget(app, data, kind)
    widget.resize(*size)
    app.processEvents()
    widget.canvas.draw()

    ax = widget.figure.axes[0]
    legend = widget.figure.legends[0].get_window_extent()
    assert legend.y0 >= ax.title.get_window_extent().y1


# --- Direction ---

@pytest.mark.parametrize('kind', ['bar', 'compare', 'trend'])
@pytest.mark.parametrize('language,january_is_right', [('he', True), ('en', False)])
def test_january_is_on_the_reading_start_side(app, kind, language, january_is_right):
    widget = make_widget(language, data=make_data((2024, 2025)), kind=kind)

    ax = widget.figure.axes[0]
    january = ax.transData.transform((0, 0))[0]
    december = ax.transData.transform((11, 0))[0]

    assert bool(january > december) is january_is_right


def test_category_breakdown_shows_the_largest_on_top_in_hebrew(app):
    widget = make_widget('he')
    widget.update_chart_by_subcategory(make_data(), category='Home')

    ax = widget.figure.axes[0]
    by_height = sorted(ax.patches, key=lambda bar: ax.transData.transform((0, bar.get_y()))[1],
                       reverse=True)

    assert [bar.get_width() for bar in by_height] == [7800, 3120]


@pytest.mark.parametrize('text,rtl_order,ltr_order', [
    ('Bit / Paybox', 'Bit / Paybox', 'Bit / Paybox'),
    ('2025', '2025', '2025'),
    ('תמי 4', '4 ימת', '4 ימת'),
    ('הוט (HOT) - 50% הנחה', 'החנה 50% - (HOT) טוה', 'טוה (HOT) - 50% החנה'),
    ('בילויים (כולל חופשות)', '(תושפוח ללוכ) םייוליב', '(תושפוח ללוכ) םייוליב'),
    ('חיסכון ₪500', '₪500 ןוכסיח', '₪500 ןוכסיח'),
    ('ביטוח Bit / Paybox', 'Bit / Paybox חוטיב', 'חוטיב Bit / Paybox'),
    ('AIG (ביטוח)', '(חוטיב) AIG', 'AIG (חוטיב)'),
    ('((א))', '((א))', '((א))'),
    ('Year Overview - דירה', 'הריד - Year Overview', 'Year Overview - הריד'),
    ('א (ב', 'ב) א', 'ב) א'),  # A bracket left without its pair by cutting a name
    ('א\nבג (ד)', 'א\n(ד) גב', 'א\n(ד) גב'),
    ('א (ב)x', 'x(ב) א', '(ב) אx'),  # A letter right after the bracket
    ('AIG (HOT)א', 'אAIG (HOT)', 'AIG (HOT)א'),
])
def test_hebrew_is_put_in_drawing_order(text, rtl_order, ltr_order):
    assert visual_order(text, rtl=True) == rtl_order
    assert visual_order(text, rtl=False) == ltr_order


@pytest.mark.parametrize('language,label', [('he', '100.0% 4 ימת'), ('en', '4 ימת 100.0%')])
def test_percentage_follows_the_name_in_the_reading_direction(app, language, label):
    widget = make_widget(language, data=records(('תמי 4', 10)), kind='pie')

    assert label in texts(widget)


# --- Clicks ---

def test_clicking_a_slice_opens_the_category_and_back_returns(app, slot_errors):
    widget = shown_widget(app, make_data(), 'pie')

    click(widget, qt_point(widget, 0, 0))  # The hole in the middle
    assert widget.current_category_filter is None

    click(widget, wedge_point(widget, 1))
    assert widget.current_category_filter == 'Food'
    assert widget.show_all_btn.isVisibleTo(widget)

    widget.show_all_btn.click()
    assert widget.current_category_filter is None
    assert not widget.show_all_btn.isVisibleTo(widget)
    assert shares(widget) == pytest.approx([0.7, 0.3], abs=1e-5)
    assert slot_errors == []


def trend_data():
    """Home 1000 every month, Food 300 from January to June and nothing later."""
    return records(*[('Home', 1000, month) for month in range(1, 13)],
                   *[('Food', 300, month) for month in range(1, 7)])


@pytest.mark.parametrize('x,y,offset,opened', [
    (2, 300, (0, 0), 'Food'),
    (2, 300, (0, 6), 'Food'),
    (4, 1000, (3, 3), 'Home'),
    (2, 300, (0, 20), None),  # Too far from the point
    (2.5, 300, (0, 0), None),  # On the line, between two points
    (8, 0, (0, 0), None),  # A month with nothing in it
    (2, 1300, (0, 0), None),  # The total line
])
def test_trend_line_opens_only_from_a_data_point(app, x, y, offset, opened):
    widget = shown_widget(app, trend_data(), 'trend')

    click(widget, qt_point(widget, x, y) + QPoint(*offset))

    assert widget.current_category_filter == opened


def test_chosen_category_goes_to_the_callback(app):
    widget = shown_widget(app, make_data(), 'pie')
    chosen = []
    widget.on_category_chosen = chosen.append

    click(widget, wedge_point(widget, 1))

    assert chosen == ['Food']
    assert widget.current_category_filter is None


def test_second_press_of_a_double_click_does_nothing(app):
    widget = shown_widget(app, make_data(), 'pie')

    mouse(widget.canvas, QEvent.MouseButtonDblClick, wedge_point(widget, 0))

    assert widget.current_category_filter is None


def test_pointing_hand_over_what_can_be_clicked(app):
    widget = shown_widget(app, make_data(), 'pie')

    mouse(widget.canvas, QEvent.MouseMove, wedge_point(widget, 0))
    assert widget.canvas.cursor().shape() == Qt.PointingHandCursor

    mouse(widget.canvas, QEvent.MouseMove, qt_point(widget, 0, 0))
    assert widget.canvas.cursor().shape() == Qt.ArrowCursor


# --- Export ---

@pytest.fixture
def export(monkeypatch):
    """Answer the file dialog with `export.path` and record the message boxes."""
    class Export:
        path = ''
        messages = []

    monkeypatch.setattr(chart_widget.QFileDialog, 'getSaveFileName', lambda *a: (str(Export.path), ''))
    for kind in ('information', 'warning'):
        monkeypatch.setattr(chart_widget.QMessageBox, kind,
                            lambda parent, title, text, kind=kind: Export.messages.append((kind, text)))
    return Export


@pytest.mark.parametrize('window_size', [(700, 500), (1200, 500)])
def test_export_has_a_fixed_size_whatever_the_window(app, export, tmp_path, window_size):
    widget = shown_widget(app, make_data(), 'bar')
    widget.resize(*window_size)
    app.processEvents()
    on_screen = list(widget.figure.get_size_inches())
    export.path = tmp_path / 'chart.png'

    widget.export_chart()

    width, height = struct.unpack('>II', export.path.read_bytes()[16:24])
    assert (width, height) == (3300, 1950)  # 11 x 6.5 inches at 300 dpi
    assert list(widget.figure.get_size_inches()) == pytest.approx(on_screen)
    assert export.messages == [('information', 'Chart exported successfully')]


def test_failed_export_warns_and_restores_the_size(app, export, tmp_path):
    widget = shown_widget(app, make_data(), 'bar')
    on_screen = list(widget.figure.get_size_inches())
    export.path = tmp_path / 'missing' / 'chart.png'

    widget.export_chart()

    assert [kind for kind, _ in export.messages] == ['warning']
    assert list(widget.figure.get_size_inches()) == pytest.approx(on_screen)


def test_cancelled_export_does_nothing(app, export):
    widget = make_widget(data=make_data())

    widget.export_chart()

    assert export.messages == []


# --- The chart inside the main window ---

def skip_startup_validation(window):
    """At module level because PyQt keeps no reference to the function a pending timer will call."""


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    """The main window with every path in a temporary folder and a dashboard of 2024 and 2025."""
    for module, names in (
            (gui_app, ('TRANSACTIONS_DIR', 'ARCHIVE_DIR', 'APPDATA_DIR', 'CATEGORIES_FILE_PATH')),
            (file_manager, ('TRANSACTIONS_DIR', 'ARCHIVE_DIR', 'PROCESSED_HASHES_PATH'))):
        for name in names:
            monkeypatch.setattr(module, name, tmp_path / name.lower())
    # It runs from a timer, which can fire after the paths above are restored
    monkeypatch.setattr(gui_app.BudgetTrackerGUI, 'perform_startup_validation', skip_startup_validation)
    (tmp_path / 'transactions_dir').mkdir()
    dashboard = tmp_path / 'dashboard.xlsx'
    monkeypatch.setattr(gui_app, 'DASHBOARD_FILE_PATH', dashboard)
    window = gui_app.BudgetTrackerGUI('en')

    dashboard.touch()
    rows = make_data((2024, 2025)).to_dict('records')
    monkeypatch.setattr(gui_app, 'validate_dashboard_integrity', lambda path: (True, ''))
    monkeypatch.setattr(gui_app, 'is_file_locked', lambda path: False)
    monkeypatch.setattr(gui_app, 'read_dashboard_records', lambda path: rows)
    window.load_dashboard_data()
    window.show()
    window.activateWindow()
    app.processEvents()
    yield window
    window.close()


def show_table(window):
    window.preview_tabs.setCurrentWidget(window.chart_widget)
    select(window.chart_widget.chart_type_combo, 'table')
    window.preview_table.setFocus()
    QApplication.processEvents()


def filters(window):
    return window.current_category_filter, window.chart_widget.current_category_filter


def test_app_gives_the_chart_every_year(window):
    window.year_combo.setCurrentIndex(window.year_combo.findData(2025))

    assert sorted(window.chart_widget.history_df['year'].unique()) == [2024, 2025]
    assert list(window.chart_widget.summary_df['year'].unique()) == [2025]


def test_new_results_reach_the_comparison_when_the_dashboard_is_not_written(window, monkeypatch):
    monkeypatch.setattr(gui_app, 'is_file_locked', lambda path: True)
    monkeypatch.setattr(gui_app.QMessageBox, 'warning', lambda *a: None)
    select(window.chart_widget.chart_type_combo, 'compare')

    window.processing_finished(records(('Home', 11, 1, 2025), ('Home', 22, 1, 2026)), True)

    bars = window.chart_widget.figure.axes[0].containers
    assert [[bar.get_height() for bar in year][0] for year in bars] == [11, 22]


def test_click_on_the_chart_does_what_a_click_in_the_table_does(window):
    chart = window.chart_widget
    window.preview_tabs.setCurrentWidget(chart)
    select(chart.chart_type_combo, 'pie')
    QApplication.processEvents()
    chart.canvas.draw()

    click(chart, wedge_point(chart, 1))

    assert filters(window) == ('Food', 'Food')
    assert window.statusBar().currentMessage() == 'Filtered by: Food'

    chart.show_all_btn.click()
    assert filters(window) == (None, None)
    assert window.statusBar().currentMessage() != 'Filtered by: Food'


@pytest.mark.parametrize('key', [Qt.Key_Return, Qt.Key_Enter])
def test_enter_on_a_table_row_opens_the_category_and_back_returns(window, key):
    chart = window.chart_widget
    show_table(window)
    window.preview_table.setCurrentCell(1, 0)

    QTest.keyClick(window.preview_table, key)

    assert filters(window) == ('Food', 'Food')
    assert window.preview_tabs.currentWidget() is chart
    assert chart.chart_type_combo.currentData() == 'bar'
    assert chart.show_all_btn.hasFocus()

    chart.show_all_btn.click()
    assert filters(window) == (None, None)
    assert chart.chart_type_combo.currentData() == 'table'
    assert window.preview_table.hasFocus()


def test_the_same_row_opens_again_after_switching_back_to_the_table(window):
    chart = window.chart_widget
    select(chart.chart_type_combo, 'trend')
    show_table(window)
    window.preview_table.setCurrentCell(1, 0)
    QTest.keyClick(window.preview_table, Qt.Key_Return)

    show_table(window)
    QTest.keyClick(window.preview_table, Qt.Key_Return)

    assert filters(window) == ('Food', 'Food')
    assert chart.chart_type_combo.currentData() == 'trend'  # The chart used before the table


def test_back_after_changing_the_chart_stays_on_the_chart(window):
    chart = window.chart_widget
    show_table(window)
    window.preview_table.setCurrentCell(1, 0)
    QTest.keyClick(window.preview_table, Qt.Key_Return)

    select(chart.chart_type_combo, 'pie')
    chart.show_all_btn.click()

    assert chart.chart_type_combo.currentData() == 'pie'


def test_enter_elsewhere_or_on_the_total_row_does_nothing(window):
    show_table(window)
    window.preview_table.setCurrentCell(window.preview_table.rowCount() - 1, 0)
    QTest.keyClick(window.preview_table, Qt.Key_Return)
    assert filters(window) == (None, None)

    window.preview_table.setCurrentCell(0, 0)
    window.year_combo.setFocus()
    QTest.keyClick(window.year_combo, Qt.Key_Return)
    assert filters(window) == (None, None)


def test_double_click_on_a_table_row_opens_it_once(window):
    show_table(window)
    table = window.preview_table
    point = table.visualItemRect(table.item(1, 0)).center()

    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease,
                 QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
        mouse(table.viewport(), kind, point)

    assert filters(window) == ('Food', 'Food')


@pytest.mark.parametrize('language', ['he', 'en'])
@pytest.mark.parametrize('height', [160, 180, 200, 230])
def test_low_window_keeps_a_readable_bar_chart(app, language, height):
    widget = make_widget(language)
    widget.resize(1180, 640)
    widget.show()
    widget.update_chart(make_data())

    widget.resize(1180, height)
    app.processEvents()
    widget.canvas.draw()

    ax = widget.figure.axes[0]
    assert ax.get_window_extent().height >= 55
    assert ax.get_title() == ''
    assert [t.get_text() for t in ax.texts if t.get_text()][0].startswith('₪')

    widget.resize(1180, 640)
    app.processEvents()

    assert widget.figure.axes[0].get_title() != ''
    widget.close()


def test_export_from_a_low_window_has_the_full_chart(app, tmp_path, monkeypatch):
    widget = make_widget()
    widget.resize(1180, 180)
    widget.show()
    widget.update_chart(make_data())
    app.processEvents()
    titles = []
    monkeypatch.setattr(widget.figure, 'savefig',
                        lambda *a, **k: titles.append(widget.figure.axes[0].get_title()))
    monkeypatch.setattr(chart_widget.QFileDialog, 'getSaveFileName',
                        lambda *a, **k: (str(tmp_path / 'chart.png'), ''))
    monkeypatch.setattr(chart_widget.QMessageBox, 'information', lambda *a, **k: None)

    widget.export_chart()

    assert titles == ['Year Overview']
    assert widget.figure.axes[0].get_title() == ''
    widget.close()


def test_table_is_a_view_of_the_chart_tab(window):
    chart = window.chart_widget
    combo = chart.chart_type_combo
    assert [combo.itemData(i) for i in range(combo.count())] == KINDS + ['table']
    assert window.preview_tabs.count() == 3  # Chart, logs, archive

    show_table(window)

    assert window.preview_table.isVisible()
    assert not chart.canvas.isVisible()
    assert not chart.export_btn.isVisible()
    assert not chart.show_all_btn.isVisible()

    select(combo, 'bar')
    assert chart.canvas.isVisible()
    assert chart.export_btn.isVisible()


def test_year_selector_is_above_the_cards(window):
    selector = window.year_combo.mapTo(window, QPoint(0, 0)).y()
    cards = window.quick_stats.mapTo(window, QPoint(0, 0)).y()

    assert selector < cards


def box(widget, window):
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())


def test_year_selector_sits_with_the_cards_it_filters(window):
    process = box(window.process_btn, window)
    selector = box(window.year_combo, window)
    card = box(window.quick_stats.total_card, window)

    assert card.top() - selector.bottom() < selector.top() - process.bottom()
    assert card.left() == process.left()  # The cards reach the edge of the window content


def open_from_table(window, row=1):
    show_table(window)
    window.preview_table.setCurrentCell(row, 0)
    QTest.keyClick(window.preview_table, Qt.Key_Return)


def test_back_forgets_the_table_after_the_year_changes(window):
    chart = window.chart_widget
    select(chart.chart_type_combo, 'pie')
    open_from_table(window)

    select(window.year_combo, 2025)
    chart.on_category_chosen('Food')
    chart.show_all_btn.click()

    assert chart.chart_type_combo.currentData() == 'pie'


def test_new_data_forgets_the_table_a_category_was_opened_from(app):
    widget = make_widget(data=make_data())
    table = QTableWidget()
    widget.set_table(table)
    select(widget.chart_type_combo, 'table')
    widget.update_chart(make_data(), category_filter='Home')
    widget.leave_table()

    widget.update_chart(make_data())
    widget.update_chart(make_data(), category_filter='Home')
    widget.on_show_all_clicked()

    assert widget.chart_type_combo.currentData() == 'bar'


def test_a_category_opened_from_a_chart_does_not_go_back_to_the_table(app):
    widget = make_widget(data=make_data())
    widget.set_table(QTableWidget())
    select(widget.chart_type_combo, 'table')
    widget.update_chart(make_data(), category_filter='Home')
    widget.leave_table()

    widget.update_chart(make_data(), category_filter='Food')
    widget.leave_table()  # Already on a chart
    widget.on_show_all_clicked()

    assert widget.chart_type_combo.currentData() == 'bar'


def test_choosing_a_month_keeps_back_to_the_table(window):
    chart = window.chart_widget
    select(chart.chart_type_combo, 'pie')
    open_from_table(window)

    select(chart.month_combo, 2)
    assert chart.figure.axes[0].get_title() == 'Subcategories Breakdown (February) - Food'
    chart.show_all_btn.click()

    assert chart.chart_type_combo.currentData() == 'table'


def test_escape_returns_to_the_table_like_back(window):
    chart = window.chart_widget
    select(chart.chart_type_combo, 'pie')
    open_from_table(window)

    QTest.keyClick(chart.show_all_btn, Qt.Key_Escape)

    assert filters(window) == (None, None)
    assert chart.chart_type_combo.currentData() == 'table'
    assert window.preview_table.hasFocus()
    assert not window.preview_table.selectedItems()

    select(chart.chart_type_combo, 'pie')
    chart.on_category_chosen('Food')
    chart.show_all_btn.click()
    assert chart.chart_type_combo.currentData() == 'pie'


def test_escape_after_a_click_on_the_chart_stays_on_the_chart(window):
    chart = window.chart_widget
    chart.on_category_chosen('Food')

    QTest.keyClick(chart.show_all_btn, Qt.Key_Escape)

    assert filters(window) == (None, None)
    assert chart.chart_type_combo.currentData() == 'bar'


def test_escape_without_a_category_clears_the_table_selection(window):
    show_table(window)
    window.preview_table.selectRow(1)

    QTest.keyClick(window.preview_table, Qt.Key_Escape)

    assert not window.preview_table.selectedItems()
    assert window.statusBar().currentMessage() == 'Selection cleared'


@pytest.mark.parametrize('key', [Qt.Key_Return, Qt.Key_Enter])
def test_enter_on_the_back_button_goes_back(window, key):
    open_from_table(window)

    QTest.keyClick(window.chart_widget.show_all_btn, key)

    assert filters(window) == (None, None)
    assert window.chart_widget.chart_type_combo.currentData() == 'table'


def test_switching_to_the_table_and_back_does_not_shrink_the_chart(window):
    window.hide()
    window.setAttribute(Qt.WA_DontShowOnScreen)  # So the screen does not limit the size
    window.resize(1400, 1100)
    window.show()
    QApplication.processEvents()
    chart = window.chart_widget
    height = chart.canvas.height()

    for _ in range(3):
        select(chart.chart_type_combo, 'table')
        QApplication.processEvents()
        select(chart.chart_type_combo, 'bar')
        QApplication.processEvents()

    assert chart.canvas.height() == height


def test_amounts_stay_inside_the_plot_at_the_narrowest_window(window):
    window.resize(1, 800)  # The layout stops it at the minimum size
    QApplication.processEvents()
    chart = window.chart_widget

    select(window.year_combo, 2025)
    select(window.year_combo, 'all')  # Draws the bars again at this size
    chart.canvas.draw()

    # Without fonts (CI runs offscreen) the window cannot get this narrow, so state the minimum too
    assert chart.canvas.minimumWidth() == chart_widget.FLAT_MONTHS_WIDTH
    ax = chart.figure.axes[0]
    frame = ax.get_window_extent()
    amounts = [t for t in ax.texts if '₪' in t.get_text()]
    assert amounts
    assert all(t.get_window_extent().y1 <= frame.y1 for t in amounts)


@pytest.mark.parametrize('action, label', [
    (lambda window: None, 'Back to table'),
    (lambda window: select(window.chart_widget.month_combo, 2), 'Back to table'),
    (lambda window: select(window.chart_widget.chart_type_combo, 'trend'), 'Back'),
])
def test_back_says_that_it_returns_to_the_table(window, action, label):
    select(window.chart_widget.chart_type_combo, 'pie')
    open_from_table(window)

    action(window)

    assert window.chart_widget.show_all_btn.text() == label


@pytest.mark.parametrize('leave', [
    lambda window: select(window.year_combo, 2025),
    lambda window: QTest.keyClick(window.chart_widget.show_all_btn, Qt.Key_Escape),
])
def test_back_drops_the_table_from_its_label_with_the_way_back(window, leave):
    open_from_table(window)

    leave(window)

    assert window.chart_widget.show_all_btn.text() == 'Back'


def test_back_does_not_mention_the_table_after_a_click_on_the_chart(window):
    window.chart_widget.on_category_chosen('Food')

    assert window.chart_widget.show_all_btn.text() == 'Back'


def test_the_toolbar_stays_in_place_in_the_table_view(window):
    chart = window.chart_widget
    window.preview_tabs.setCurrentWidget(chart)
    QApplication.processEvents()
    before = box(chart.chart_type_combo, window), box(chart.stack, window)

    select(chart.chart_type_combo, 'table')
    QApplication.processEvents()

    assert (box(chart.chart_type_combo, window), box(chart.stack, window)) == before


class Later(date):
    """A today on which every month of the test data is over."""

    @classmethod
    def today(cls):
        return cls(2030, 1, 1)


def test_the_change_card_compares_the_selected_year_with_the_one_before(window, monkeypatch):
    monkeypatch.setattr(gui_app, 'date', Later)

    select(window.year_combo, 2025)

    assert window.quick_stats.change_card.title_label.text() == 'Spending vs 2024'
    assert window.quick_stats.change_value.text() != '-'


def test_all_years_has_no_comparison_when_the_dashboard_has_one_year(window, monkeypatch):
    rows = make_data((2025,)).to_dict('records')
    monkeypatch.setattr(gui_app, 'read_dashboard_records', lambda path: rows)

    window.load_dashboard_data()

    assert window.year_combo.currentData() == 'all'
    assert window.quick_stats.change_card.title_label.text() == 'Spending change'


def test_new_results_of_one_year_are_shown_without_a_comparison(window, monkeypatch):
    monkeypatch.setattr(gui_app, 'is_file_locked', lambda path: True)
    monkeypatch.setattr(gui_app.QMessageBox, 'warning', lambda *a: None)

    window.processing_finished(records(('Home', 11, 1, 2025)), True)

    assert window.quick_stats.change_card.title_label.text() == 'Spending change'


@pytest.mark.parametrize('language', ['he', 'en'])
@pytest.mark.parametrize('size', [(1180, 560), (1900, 380), (700, 420)])
@pytest.mark.parametrize('category', [None, 'Home'])
def test_amounts_above_the_bars_stay_inside_the_plot(app, language, size, category):
    widget = make_widget(language)
    widget.resize(*size)
    widget.show()
    app.processEvents()
    widget.update_chart(make_data(), category_filter=category)
    widget.canvas.draw()

    ax = widget.figure.axes[0]
    frame = ax.get_window_extent()
    amounts = [t for t in ax.texts if '₪' in t.get_text()]
    assert amounts
    assert all(t.get_window_extent().y1 <= frame.y1 for t in amounts)
    if language == 'he' and category:  # Horizontal bars, so the amounts run along x
        assert all(frame.x0 <= t.get_window_extent().x0 for t in amounts)
        assert all(t.get_window_extent().x1 <= frame.x1 for t in amounts)


def low_data():
    names = ['ביטוח בריאות משלים לכל המשפחה', 'ארנונה', 'תמי 4', 'Bit / Paybox', 'חשמל']
    return pd.DataFrame([
        {'year': year, 'month': month, 'category': category, 'subcat': subcat, 'monthly_amount': 100.0 + i}
        for year in (2025, 2026) for month in range(1, 13)
        for i, (category, subcat) in enumerate([('דירה', name) for name in names] + [('רכב', 'דלק')])
    ])


@pytest.mark.parametrize('language', ['he', 'en'])
@pytest.mark.parametrize('category', [None, 'דירה'])
@pytest.mark.parametrize('kind', KINDS)
def test_low_canvas_leaves_room_for_the_plot(app, language, category, kind):
    widget = make_widget(language)
    widget.resize(1180, 640)
    widget.show()
    widget.update_chart(low_data(), category_filter=category)
    select(widget.chart_type_combo, kind)

    widget.resize(1180, 170)
    app.processEvents()
    widget.canvas.draw()

    ax = widget.figure.axes[0]
    ax.apply_aspect()
    assert ax.get_window_extent().height >= 0.45 * widget.canvas.height()
    widget.close()


def test_low_pie_lists_names_and_total_beside_the_ring(app):
    widget = make_widget()
    widget.resize(1180, 170)
    widget.show()
    widget.update_chart(make_data())
    app.processEvents()

    select(widget.chart_type_combo, 'pie')

    legend = widget.figure.legends[0]
    assert legend.get_title().get_text() == '₪15,600'  # (100 + 40 + 60) * 78
    assert [t.get_text() for t in legend.get_texts()] == ['Home 70.0%', 'Food 30.0%']
    widget.close()
