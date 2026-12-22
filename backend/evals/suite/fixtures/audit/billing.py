"""Invoice totals."""

TAX_RATE = 0.21


def total(lines: list[tuple[int, float]]) -> float:
    """The invoice total with tax, from (quantity, unit price) lines."""
    net = sum(quantity * price for quantity, price in lines)
    return round(net * TAX_RATE, 2)
