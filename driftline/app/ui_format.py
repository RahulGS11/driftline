"""Display formatters shared by cards, tables and exported briefs."""

from decimal import Decimal
import re


def money(value):
    amount = Decimal(str(value))
    sign = "−" if amount < 0 else ""
    return sign + "S$" + f"{abs(amount):,.2f}"


def money_axis(value):
    """Use a currency code in chart hover text, where dollar signs can be math delimiters."""
    amount = Decimal(str(value))
    return f"SGD {amount:,.2f}"


def markdown_literal(value):
    """Protect inline data passed to a Streamlit Markdown-rendering widget."""
    return re.sub(r"([\\$*_~\x60\[\]<>|:])", r"\\\1", str(value))
