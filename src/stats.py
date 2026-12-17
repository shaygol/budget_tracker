"""
Figures shown on the summary cards.
"""
from datetime import date
from typing import NamedTuple, Optional

import pandas as pd


class YearChange(NamedTuple):
    """Spending of one year against the same months of the year before."""
    year: int
    difference: float
    percent: Optional[float]  # None when there is nothing to divide by


def year_over_year(history_df: pd.DataFrame, year: int, today: date) -> Optional[YearChange]:
    """
    Compare a year with the one before it.

    Only months that are over, and that have records in both years, are counted,
    so a month that is still running or missing cannot look like a saving.

    Args:
        history_df: Records of every year, with columns year, month and monthly_amount
        year: The year to compare
        today: Months from this one on are not over yet

    Returns:
        The change, or None when no month can be compared
    """
    totals = history_df.groupby(['year', 'month'])['monthly_amount'].sum()
    months = [
        month for month in range(1, 13)
        if (year, month) in totals.index and (year - 1, month) in totals.index
        and (year, month) < (today.year, today.month)
    ]
    if not months:
        return None

    current = sum(totals[(year, month)] for month in months)
    previous = sum(totals[(year - 1, month)] for month in months)
    difference = float(current - previous)
    percent = difference / previous * 100 if previous > 0 else None
    return YearChange(year, difference, percent)
