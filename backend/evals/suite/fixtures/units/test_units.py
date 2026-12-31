import unittest

from units import to_kilometers, to_pounds


class UnitsTest(unittest.TestCase):
    def test_to_kilometers(self):
        self.assertAlmostEqual(to_kilometers(1), 1.609344)

    def test_to_pounds(self):
        self.assertAlmostEqual(to_pounds(10), 22.046226218)


if __name__ == "__main__":
    unittest.main()
