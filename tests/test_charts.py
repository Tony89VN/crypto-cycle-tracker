import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import charts  # noqa: E402


def synth(n, step=86400000):
    out = []
    p = 100.0
    for i in range(n):
        o = p
        p = p * (1 + 0.02 * math.sin(i / 5) + 0.003)
        out.append({"ts": 1700000000000 + i * step, "o": o, "h": max(o, p) * 1.01,
                    "l": min(o, p) * 0.99, "c": p, "vol_usd": 1e6 * (2 + math.sin(i))})
    return out


ZONES = {"probe": (90, 95), "main": (80, 88), "deep": (60, 70)}


class T(unittest.TestCase):
    def check(self, path):
        self.assertTrue(os.path.exists(path))
        s = os.path.getsize(path)
        self.assertTrue(0 < s < 5_000_000)

    def test_1d_full_and_short(self):
        with tempfile.TemporaryDirectory() as d:
            for n in (300, 60, 15):
                p = os.path.join(d, f"a{n}.png")
                charts.render_coin_chart("BTC", synth(n), ZONES, p)
                self.check(p)

    def test_4h(self):
        with tempfile.TemporaryDirectory() as d:
            for n in (200, 30):
                p = os.path.join(d, f"b{n}.png")
                charts.render_coin_chart_4h("ETH", synth(n, 14400000), p)
                self.check(p)

    def test_overview(self):
        st = {s: {"dist_ema200": i * 5 - 20, "dist_ema50": i * 3 - 10, "rsi": 20 + i * 6,
                  "vol_ratio": 0.5 + i / 5, "light": ["green", "yellow", "red"][i % 3]}
              for i, s in enumerate(charts.COINS)}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o.png")
            charts.render_market_overview(st, p)
            self.check(p)

    def test_indicators(self):
        v = [float(i) for i in range(1, 40)]
        self.assertEqual(charts.compute_sma(v, 3)[2], 2.0)
        self.assertIsNone(charts.compute_ema(v, 50)[-1])
        self.assertAlmostEqual(charts.compute_rsi(v)[-1], 100.0)


if __name__ == "__main__":
    unittest.main()
