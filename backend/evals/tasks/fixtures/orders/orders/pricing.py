from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    name: str
    unit_price: float
    quantity: int


def calc_total(items: list[Item], discount: float = 0.0) -> float:
    """Sum of the items' prices, less ``discount`` (a fraction), rounded to cents."""
    subtotal = sum(item.unit_price * item.quantity for item in items)
    return round(subtotal * (1 - discount), 2)
