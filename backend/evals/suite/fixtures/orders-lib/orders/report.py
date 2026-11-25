from . import pricing


def daily_revenue(orders: list[list[pricing.Item]]) -> float:
    return round(sum(pricing.calc_total(order) for order in orders), 2)
