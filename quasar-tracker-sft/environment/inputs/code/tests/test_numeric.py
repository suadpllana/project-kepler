import math
import unittest

from agentrun.teacher import numeric as nm


class NumericTest(unittest.TestCase):
    def test_direction(self):
        self.assertTrue(nm.lower_is_better("val_loss"))
        self.assertFalse(nm.lower_is_better("val_acc"))
        self.assertFalse(nm.lower_is_better("pass@1"))
        self.assertEqual(nm.best_agg("grad_norm"), "min")

    def test_format(self):
        self.assertEqual(nm.fmt_value(0.123456), "0.1235")
        self.assertEqual(nm.fmt_value(2.5), "2.500")
        self.assertEqual(nm.fmt_value(12345.678), "12,345.7")
        self.assertEqual(nm.fmt_value(None), "n/a")
        self.assertEqual(nm.fmt_value(math.nan), "n/a")
        self.assertEqual(nm.fmt_steps(40000), "40,000")

    def test_plateau(self):
        pts = [[0, 2.0], [250, 1.5], [500, 1.2], [750, 1.19], [1000, 1.188]]
        self.assertEqual(nm.plateau_step(pts, True), 500)
        self.assertEqual(nm.plateau_step([[0, 1.0], [10, 1.0]], True), 0)
        acc = [[0, 0.1], [100, 0.5], [200, 0.79], [300, 0.8]]
        self.assertEqual(nm.plateau_step(acc, False), 200)

    def test_gaps_ignored(self):
        pts = [[0, None], [1, 3.0], [2, float("inf")], [3, 1.0]]
        self.assertEqual(nm.clean_points(pts), [(1, 3.0), (3, 1.0)])
        self.assertEqual(nm.best_point(pts, True), (3, 1.0))
        with self.assertRaises(ValueError):
            nm.best_point([[0, None]], True)

    def test_ema(self):
        self.assertEqual(nm.ema([1.0, 1.0, 1.0], 5), [1.0, 1.0, 1.0])
        out = nm.ema([0.0, 3.0], 2)
        self.assertAlmostEqual(out[1], 2.0)

    def test_history_every(self):
        self.assertEqual([nm.history_every(n) for n in (5000, 20000, 80000)], [250, 500, 1000])


if __name__ == "__main__":
    unittest.main()
