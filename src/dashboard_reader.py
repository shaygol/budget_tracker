"""
Read spending records from the year sheets of the dashboard workbook.

openpyxl saves formulas without their computed results, so after the app writes
the dashboard every formula cell reads as empty until Excel saves the file again.
The simple formulas found in month cells are therefore computed here.
"""
import ast
import logging
import operator
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, List, Optional

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

logger = logging.getLogger(__name__)

# Labels of total rows. Rows from a total row down to the next category are not spending.
_TOTAL_LABELS = {'Summary', 'סה"כ', 'סה״כ', 'סהכ'}
_MAX_RANGE_CELLS = 10_000
_REFERENCE = re.compile(r'\b([A-Z]{1,3}[1-9]\d*)(?::([A-Z]{1,3}[1-9]\d*))?\b(?!\()')
_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def is_summary_label(value) -> bool:
    """Whether a category cell marks a total row."""
    if not isinstance(value, str):
        return False
    label = value.strip()
    return 'סיכום' in label or label.rstrip(':').strip() in _TOTAL_LABELS


def _evaluate(ws: Worksheet, formula: str, visited: frozenset) -> float:
    """
    Compute a formula made of numbers, + - * /, same-sheet references, SUM and ROUND.

    Raises ValueError, SyntaxError or ZeroDivisionError for anything else.
    The formula is parsed and walked, never executed.
    """
    expression = _REFERENCE.sub(
        lambda m: f'_range("{m[1]}","{m[2]}")' if m[2] else f'_cell("{m[1]}")',
        formula[1:].replace('$', ''),
    )

    def reference(address: str, in_range: bool = False) -> float:
        if address in visited:
            raise ValueError(f"circular reference at {address}")
        value = ws[address].value
        if value is None:
            return 0
        if isinstance(value, (int, float)):
            return value
        if isinstance(value, str) and value.startswith('='):
            return _evaluate(ws, value, visited | {address})
        if in_range:
            return 0  # Excel's SUM ignores text
        raise ValueError(f"{address} holds text")

    def range_values(node: ast.AST) -> List[float]:
        is_range = (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == '_range')
        if not is_range:
            return [walk(node)]
        first, last = (ws[arg.value] for arg in node.args)
        rows = range(first.row, last.row + 1)
        columns = range(first.column, last.column + 1)
        if len(rows) * len(columns) > _MAX_RANGE_CELLS:
            raise ValueError("range is too large")
        return [reference(ws.cell(row=r, column=c).coordinate, in_range=True)
                for r in rows for c in columns]

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = walk(node.operand)
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            if node.func.id == '_cell':
                return reference(node.args[0].value)
            if node.func.id == 'SUM':
                return sum(value for arg in node.args for value in range_values(arg))
            if node.func.id == 'ROUND' and len(node.args) == 2:
                step = Decimal(1).scaleb(-int(walk(node.args[1])))
                return float(Decimal(str(walk(node.args[0]))).quantize(step, rounding=ROUND_HALF_UP))
        raise ValueError("unsupported formula")

    return walk(ast.parse(expression, mode='eval').body)


def _formula_amount(ws: Worksheet, row: int, column: int) -> Optional[float]:
    """Amount of a cell that has no saved result, or None if it is not a formula we can compute."""
    cell = ws.cell(row=row, column=column)
    if not (isinstance(cell.value, str) and cell.value.startswith('=')):
        return None
    try:
        return float(_evaluate(ws, cell.value, frozenset({cell.coordinate})))
    except (ValueError, SyntaxError, ZeroDivisionError, ArithmeticError, RecursionError) as e:
        logger.warning(
            f"Amount left out: cannot compute {ws.title}!{cell.coordinate} ({cell.value}): {e}. "
            "Open and save the dashboard in Excel to include it."
        )
        return None


def read_dashboard_records(path: Path | str) -> List[Dict]:
    """
    Read every non-zero monthly amount from the year sheets.

    Returns:
        List of dicts with year, month, category, subcat and monthly_amount.
    """
    values_wb = load_workbook(path, data_only=True)
    formulas_wb = load_workbook(path)
    try:
        logger.debug(f"Workbook loaded. Sheets: {values_wb.sheetnames}")
        records = []
        for sheet_name in values_wb.sheetnames:
            try:
                year = int(sheet_name)
            except ValueError:
                continue  # Template and other non-year sheets

            ws = values_wb[sheet_name]
            formulas_ws = formulas_wb[sheet_name]
            category = subcat = None

            for row in range(2, ws.max_row + 1):
                # Keep the last value seen, for merged cells
                category = ws.cell(row=row, column=1).value or category
                subcat = ws.cell(row=row, column=2).value or subcat

                if not category or not subcat or is_summary_label(category):
                    continue

                for month in range(1, 13):
                    column = month + 2  # January is column C
                    amount = ws.cell(row=row, column=column).value
                    if amount is None:
                        amount = _formula_amount(formulas_ws, row, column)

                    if isinstance(amount, (int, float)) and amount != 0:
                        records.append({
                            'year': year,
                            'month': month,
                            'category': str(category),
                            'subcat': str(subcat),
                            'monthly_amount': float(amount),
                        })
        return records
    finally:
        values_wb.close()
        formulas_wb.close()
