"""
Tests for reading records back from the dashboard.
"""
import pandas as pd
import pytest
from openpyxl import Workbook, load_workbook

from src.dashboard_reader import read_dashboard_records
from src.dashboard_writer import DashboardWriter


def _dashboard(tmp_path, rows):
    """Save a dashboard with one year sheet holding the given (category, subcat, jan, feb) rows."""
    wb = Workbook()
    wb.active.title = 'Template'
    ws = wb.create_sheet('2025')
    ws.append(['category', 'subcategory'])
    for row in rows:
        ws.append(list(row))
    path = tmp_path / 'dashboard.xlsx'
    wb.save(path)
    return path


def _amounts(path):
    return {(r['subcat'], r['month']): r['monthly_amount'] for r in read_dashboard_records(path)}


def test_formulas_without_saved_results_are_computed(tmp_path):
    path = _dashboard(tmp_path, [
        ('Car', 'Fuel', '=0+300', '=17*3.5'),           # row 2
        ('Home', 'Tax', '=2500.5-C2', '=ROUND(20/3,2)'),  # row 3
        (None, 'Water', '=D2/2', '=SUM(C2:C3)+1'),      # row 4
    ])

    amounts = _amounts(path)

    assert amounts[('Fuel', 1)] == 300
    assert amounts[('Fuel', 2)] == 59.5
    assert amounts[('Tax', 1)] == pytest.approx(2200.5)
    assert amounts[('Tax', 2)] == 6.67
    assert amounts[('Water', 1)] == 29.75
    assert amounts[('Water', 2)] == pytest.approx(300 + 2200.5 + 1)


@pytest.mark.parametrize('formula', [
    '=C2',                   # circular
    '=2**999999999',         # operator outside the supported set
    '=__import__("os")',     # not a spreadsheet function
    "=Other!C2",             # another sheet
    '=1/0',
])
def test_unsupported_formulas_are_left_out_with_a_warning(tmp_path, caplog, formula):
    path = _dashboard(tmp_path, [('Car', 'Fuel', formula, 10)])

    amounts = _amounts(path)

    assert amounts == {('Fuel', 2): 10}
    assert '2025!C2' in caplog.text


@pytest.mark.parametrize('label', ['סיכום', 'Summary', 'סה"כ:', 'סה״כ'])
def test_total_rows_and_notes_below_them_are_not_spending(tmp_path, label):
    path = _dashboard(tmp_path, [
        ('Car', 'Fuel', 100, None),
        (label, None, '=SUM(C2:C2)', None),
        (None, None, 99999, None),
    ])

    assert _amounts(path) == {('Fuel', 1): 100}


def test_new_subcategory_is_written_above_a_total_row(tmp_path):
    path = _dashboard(tmp_path, [('Car', 'Fuel', 100, None), ('סה"כ:', None, '=SUM(C2:C2)', None)])
    summary = pd.DataFrame([{'year': 2025, 'month': 2, 'category': 'Car', 'subcat': 'Parking',
                             'monthly_amount': 40.0}])

    DashboardWriter(path).update(summary)

    assert load_workbook(path)['2025']['B3'].value == 'Parking'
    assert _amounts(path) == {('Fuel', 1): 100, ('Parking', 2): 40}


@pytest.mark.parametrize('amount, expected', [(45.0, '=10+20+30+45.0'), (-7.5, '=10+20+30-7.5')])
def test_adding_to_a_formula_cell_keeps_the_formula(tmp_path, amount, expected):
    path = _dashboard(tmp_path, [('Media', 'Streaming', '=10+20+30', None)])
    summary = pd.DataFrame([{'year': 2025, 'month': 1, 'category': 'Media', 'subcat': 'Streaming',
                             'monthly_amount': amount}])
    writer = DashboardWriter(path)
    writer._prompt_user_decision = lambda *args: 'add'
    writer.update(summary)

    assert load_workbook(path)['2025']['C2'].value == expected
    assert _amounts(path) == {('Streaming', 1): pytest.approx(60 + amount)}

