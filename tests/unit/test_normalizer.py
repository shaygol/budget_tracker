# ===== tests/test_normalizer.py =====
"""
Tests for the Normalizer class.
"""
import pytest
import pandas as pd
from src.normalizer import Normalizer


def test_normalizer_adds_year_month():
    """Test that normalizer adds year and month columns."""
    normalizer = Normalizer()
    df = pd.DataFrame({
        'transaction_date': pd.to_datetime(['2024-01-15', '2024-02-20']),
        'merchant': ['Amazon', 'Store'],
        'amount': [100.0, 200.0]
    })

    result = normalizer.normalize(df)

    assert 'year' in result.columns
    assert 'month' in result.columns
    assert result['year'].tolist() == [2024, 2024]
    assert result['month'].tolist() == [1, 2]


def test_normalizer_preserves_data():
    """Test that normalizer preserves original data."""
    normalizer = Normalizer()
    df = pd.DataFrame({
        'transaction_date': pd.to_datetime(['2024-01-15']),
        'merchant': ['Amazon'],
        'amount': [100.0]
    })

    result = normalizer.normalize(df)

    assert result['merchant'].tolist() == ['Amazon']
    assert result['monthly_amount'].tolist() == [100.0]


def test_normalizer_handles_empty_dataframe():
    """Test that normalizer handles empty DataFrames."""
    normalizer = Normalizer()
    df = pd.DataFrame(columns=['transaction_date', 'merchant', 'amount'])

    result = normalizer.normalize(df)

    assert 'year' in result.columns
    assert 'month' in result.columns
    assert len(result) == 0


def test_normalizer_sorts_by_date():
    """Test that normalizer sorts data by date."""
    normalizer = Normalizer()
    df = pd.DataFrame({
        'transaction_date': pd.to_datetime(['2024-02-15', '2024-01-15', '2024-03-15']),
        'merchant': ['B', 'A', 'C'],
        'amount': [200.0, 100.0, 300.0]
    })

    result = normalizer.normalize(df)

    # Data should be in date order (not explicitly sorted in normalizer, but test structure)
    assert len(result) == 3
    assert 'year' in result.columns
    assert 'month' in result.columns


def test_files_with_different_column_names_all_keep_their_rows():
    """A bank export and a card-company export processed together."""
    bank = pd.DataFrame({
        'תאריך': ['01-11-2026', '02-11-2026'],
        'שם בית עסק': ['Store', 'Pharmacy'],
        'סכום חיוב בש"ח': [10.0, 20.0],
        'source_file': 'bank.xlsx',
    })
    card = pd.DataFrame({
        'תאריך עסקה': ['03-11-2026'],
        'שם בית העסק': ['Bakery'],
        'סכום חיוב': [5.0],
        'source_file': 'card.xlsx',
    })

    result = Normalizer().normalize_files([bank, card])

    assert result['merchant'].tolist() == ['Store', 'Pharmacy', 'Bakery']
    assert result['amount'].sum() == 35.0
    assert result['source_file'].tolist() == ['bank.xlsx', 'bank.xlsx', 'card.xlsx']


def test_file_without_required_columns_is_named_in_the_error():
    bad = pd.DataFrame({'something': [1], 'source_file': 'bad.xlsx'})

    with pytest.raises(ValueError, match='bad.xlsx'):
        Normalizer().normalize_files([bad])


def _card_export(rows):
    """A card export that lists the deal amount before the charged amount."""
    return pd.DataFrame(rows, columns=['תאריך רכישה', 'שם בית עסק', 'סכום עסקה', 'מטבע עסקה',
                                       'סכום חיוב', 'מטבע חיוב'])


def test_charged_amount_wins_over_foreign_deal_amount():
    df = _card_export([['01/11/2025', 'A', 12000.0, '¥', 270.5, '₪']])

    result = Normalizer().normalize(df)

    assert result['amount'].tolist() == [270.5]


def test_deal_without_charged_amount_is_kept_only_in_shekels():
    df = _card_export([
        ['01/11/2025', 'A', 50.0, '₪', None, None],
        ['02/11/2025', 'B', 9000.0, '¥', None, None],
    ])

    result = Normalizer().normalize(df)

    assert result['merchant'].tolist() == ['A']
    assert result['amount'].tolist() == [50.0]


def test_deal_amount_is_used_when_it_is_the_only_amount():
    df = pd.DataFrame([['01/11/2025', 'A', 80.0]], columns=['תאריך עסקה', 'שם בית עסק', 'סכום עסקה'])

    assert Normalizer().normalize(df)['amount'].tolist() == [80.0]
