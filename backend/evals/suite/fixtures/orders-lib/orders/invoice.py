from .pricing import Item, calc_total


def invoice_lines(items: list[Item], discount: float = 0.0) -> list[str]:
    lines = [f"{item.quantity} x {item.name} @ {item.unit_price:.2f}" for item in items]
    lines.append(f"Total: {calc_total(items, discount):.2f}")
    return lines
