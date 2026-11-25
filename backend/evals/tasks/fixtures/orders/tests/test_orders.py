from orders.invoice import invoice_lines
from orders.pricing import Item, calc_total
from orders.report import daily_revenue

ITEMS = [Item("pen", 1.5, 4), Item("pad", 3.25, 2)]


def test_total():
    assert calc_total(ITEMS) == 12.5


def test_discounted_total():
    assert calc_total(ITEMS, 0.1) == 11.25


def test_invoice_ends_with_total():
    assert invoice_lines(ITEMS)[-1] == "Total: 12.50"


def test_daily_revenue():
    assert daily_revenue([ITEMS, ITEMS]) == 25.0
