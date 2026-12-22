"""Shipping costs."""

FREE_FROM = 50.0
FLAT_FEE = 4.95


def fee(order_total: float) -> float:
    """What shipping costs: free from ``FREE_FROM`` up."""
    return 0.0 if order_total > FREE_FROM else FLAT_FEE
