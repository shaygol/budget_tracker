"""
Tests for the summary cards, the year comparison and the version shown in the title.
"""
import sys
from datetime import date

import pandas as pd
import pytest
from PyQt5.QtCore import QEvent
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import QApplication

import gui_app
from src import config
from src.stats import year_over_year
from src.translations import Translations

LATER = date(2030, 1, 1)  # Every month of the test data is over


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def cards(app):
    widgets = []

    def make(language='en'):
        widgets.append(gui_app.QuickStatsWidget(Translations(language)))
        return widgets[-1]

    yield make
    for widget in widgets:
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def records(*rows):
    """Records from (year, month, amount) tuples."""
    return pd.DataFrame([
        {'year': year, 'month': month, 'category': 'Home', 'subcat': 'Rent', 'monthly_amount': float(amount)}
        for year, month, amount in rows
    ])


def visible(text):
    """Card text without the invisible direction marks."""
    return text.replace('\u2066', '').replace('\u2069', '')


def test_compares_only_months_with_records_in_both_years():
    history = records((2025, 1, 100), (2025, 2, 100), (2025, 4, 900),
                      (2026, 1, 150), (2026, 2, 110), (2026, 3, 500))

    change = year_over_year(history, 2026, LATER)

    assert change.difference == 60  # January and February: 260 against 200
    assert change.percent == pytest.approx(30)


def test_the_running_month_is_left_out():
    history = records((2025, 11, 100), (2025, 12, 100), (2026, 11, 120), (2026, 12, 5))

    change = year_over_year(history, 2026, date(2026, 12, 17))

    assert change.difference == 20


@pytest.mark.parametrize('history', [
    records((2026, 1, 100)),  # No year before
    records((2025, 2, 100), (2026, 1, 100)),  # No month in both
])
def test_nothing_to_compare(history):
    assert year_over_year(history, 2026, LATER) is None


def test_no_percent_when_refunds_left_nothing_to_divide_by():
    change = year_over_year(records((2025, 1, -50), (2026, 1, 100)), 2026, LATER)

    assert change.difference == 150
    assert change.percent is None


@pytest.mark.parametrize('now, shown', [(120, '▲ +₪20\n+20.0%'), (80, '▼ -₪20\n-20.0%'), (100, '₪0\n0.0%')])
def test_card_shows_the_direction_without_relying_on_color(cards, now, shown):
    widget = cards()
    history = records((2025, 1, 100), (2026, 1, now))

    widget.update_stats(history[history['year'] == 2026], history, LATER)

    assert widget.change_card.title_label.text() == 'Spending vs 2025'
    assert visible(widget.change_value.text()) == shown


def test_each_line_of_the_hebrew_card_is_isolated_left_to_right(cards):
    widget = cards('he')
    history = records((2025, 1, 100), (2026, 1, 120))

    widget.update_stats(history[history['year'] == 2026], history, LATER)

    assert widget.change_value.text() == '\u2066▲ +₪20\u2069\n\u2066+20.0%\u2069'


def test_all_years_has_no_comparison(cards):
    widget = cards()
    history = records((2025, 1, 100), (2026, 1, 120))

    widget.update_stats(history, history, LATER)

    assert widget.change_card.title_label.text() == 'Spending change'
    assert widget.change_value.text() == '-'


def test_first_year_shows_a_dash(cards):
    widget = cards()
    history = records((2025, 1, 100), (2026, 1, 120))

    widget.update_stats(history[history['year'] == 2025], history, LATER)

    assert widget.change_card.title_label.text() == 'Spending vs 2024'
    assert widget.change_value.text() == '-'


def test_a_large_percent_has_a_thousands_separator(cards):
    widget = cards()
    history = records((2025, 1, 10), (2026, 1, 200))

    widget.update_stats(history[history['year'] == 2026], history, LATER)

    assert visible(widget.change_value.text()) == '▲ +₪190\n+1,900.0%'


def test_data_without_columns_shows_empty_cards(cards):
    widget = cards()

    widget.update_stats(pd.DataFrame(), records((2025, 1, 100)), LATER)

    assert widget.total_value.text() == '₪0.00'
    assert widget.change_value.text() == '-'


@pytest.mark.parametrize('language, pick_year, no_months', [
    ('en', 'Pick a single year to compare', 'No months to compare with the previous year'),
    ('he', 'בחר שנה אחת כדי להשוות', 'אין חודשים להשוואה עם השנה הקודמת'),
])
def test_the_change_card_explains_its_dash(cards, language, pick_year, no_months):
    widget = cards(language)
    history = records((2025, 1, 100), (2026, 1, 120))
    assert widget.change_value.toolTip() == no_months  # Nothing loaded yet

    widget.update_stats(history, None, LATER)
    assert widget.change_value.toolTip() == pick_year

    widget.update_stats(history[history['year'] == 2025], history, LATER)
    assert widget.change_value.toolTip() == no_months

    widget.update_stats(pd.DataFrame(), None, LATER)
    assert widget.change_value.toolTip() == no_months

    widget.update_stats(history[history['year'] == 2026], history, LATER)
    assert widget.change_value.toolTip() == ''


def test_the_top_category_has_its_full_name_in_a_tooltip(cards):
    widget = cards()
    name = 'A category with a very long name that the card may not have room for'
    history = records((2026, 1, 100)).assign(category=name)

    widget.update_stats(history, None, LATER)
    assert widget.top_category_value.toolTip() == name

    widget.update_stats(history.iloc[:0], None, LATER)
    assert widget.top_category_value.toolTip() == ''


def states():
    """History and the selections the change card has to handle: with a value, first year, all."""
    # A change of six digits, or a percent of four, still widens its card
    history = records((2025, 1, 10000), (2026, 1, 12000))
    return history, [
        (history[history['year'] == 2026], history),
        (history[history['year'] == 2025], history),
        (history, None),
    ]


@pytest.mark.parametrize('width', [1178, 1898])
@pytest.mark.parametrize('language', ['he', 'en'])
def test_cards_are_equally_wide_and_their_titles_line_up_in_every_state(cards, language, width):
    widget = cards(language)
    if 'Arial' not in QFontDatabase().families():
        pytest.skip('Qt found no Arial, the font of the cards, so their measured widths mean nothing')
    widget.resize(width, 160)
    widget.show()
    _, selections = states()
    all_cards = (widget.total_card, widget.avg_card, widget.top_category_card, widget.change_card)
    titles = set()

    for shown, history in selections:
        widget.update_stats(shown, history, LATER)
        QApplication.processEvents()

        assert len({card.width() for card in all_cards}) == 1
        titles.update((card.title_label.y(), card.title_label.height()) for card in all_cards)

    assert len(titles) == 1


def test_version_is_read_from_inside_the_exe(monkeypatch, tmp_path):
    bundle, beside_exe = tmp_path / 'bundle', tmp_path / 'app'
    bundle.mkdir()
    beside_exe.mkdir()
    (bundle / 'VERSION').write_text('9.8.7\n', encoding='utf-8')
    monkeypatch.setattr(sys, '_MEIPASS', str(bundle), raising=False)
    monkeypatch.setattr(config, 'BASE_DIR', beside_exe)

    assert config.read_version() == '9.8.7'


def test_version_without_a_file_is_dev(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, '_MEIPASS', raising=False)
    monkeypatch.setattr(config, 'BASE_DIR', tmp_path)

    assert config.read_version() == 'dev'
