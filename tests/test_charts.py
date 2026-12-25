import math
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import charts  # noqa: E402


def synth(n, step=86400000):
    out = []
    p = 100.0
    for i in range(n):
        o = p
        p = p * (1 + 0.02 * math.sin(i / 5) + 0.003)
        out.append({
            "ts": 1700000000000 + i * step,
            "o": o,
            "h": max(o, p) * 1.01,
            "l": min(o, p) * 0.99,
            "c": p,
            "vol_usd": 1e6 * (2 + math.sin(i)),
        })
    return out


ZONES_TUPLE = {"probe": (90, 95), "main": (80, 88), "deep": (60, 70)}
ZONES_SCALAR = {"probe": 95, "main": 85, "deep": 65}


class ChartsTests(unittest.TestCase):
    def check_png(self, path):
        self.assertTrue(os.path.exists(path))
        size = os.path.getsize(path)
        self.assertGreater(size, 0)
        self.assertLess(size, 5_000_000)
        with open(path, "rb") as f:
            self.assertEqual(f.read(8), b"\x89PNG\r\n\x1a\n")

    def test_1d_full_short_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            for n in (300, 120, 60, 15, 0):
                p = os.path.join(d, f"1d_{n}.png")
                charts.render_coin_chart("BTC", synth(n), ZONES_TUPLE, p)
                self.check_png(p)

    def test_1d_scalar_and_empty_zones(self):
        with tempfile.TemporaryDirectory() as d:
            p1 = os.path.join(d, "scalar.png")
            charts.render_coin_chart("BTC", synth(180), ZONES_SCALAR, p1)
            self.check_png(p1)
            p2 = os.path.join(d, "none.png")
            charts.render_coin_chart("SOL", synth(180), None, p2)
            self.check_png(p2)

    def test_4h(self):
        with tempfile.TemporaryDirectory() as d:
            for n in (200, 30, 0):
                p = os.path.join(d, f"4h_{n}.png")
                charts.render_coin_chart_4h("ETH", synth(n, 14400000), p)
                self.check_png(p)

    def test_overview_full_report_minimal_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            # 1) Full precomputed stats
            full = {
                s: {
                    "dist_ema200": i * 5 - 25,
                    "dist_ema50": i * 3 - 12,
                    "rsi": 22 + i * 6,
                    "vol_ratio": 0.4 + i / 5,
                    "light": ["green", "yellow", "red"][i % 3],
                }
                for i, s in enumerate(charts.COINS)
            }
            p_full = os.path.join(d, "ov_full.png")
            charts.render_market_overview(full, p_full)
            self.check_png(p_full)

            # 2) report.py shape with ema200/ema50/volRatio20d/rsi14
            rep_full = {
                s: {
                    "price": 100.0,
                    "ema200": 120.0,
                    "ema50": 105.0,
                    "rsi14": 45.0,
                    "volRatio20d": 1.3,
                    "light": "green",
                }
                for s in charts.COINS
            }
            p_rep = os.path.join(d, "ov_rep.png")
            charts.render_market_overview(rep_full, p_rep)
            self.check_png(p_rep)

            # 3) Minimal shape from wiring (#3)
            minimal = {
                s: {
                    "symbol": s,
                    "price": 100.0,
                    "light": ["green", "yellow", "red"][i % 3],
                    "zoneEval": {"light": ["green", "yellow", "red"][i % 3]},
                    "rsi14": 35.0 + i * 3,
                    "buyZones": ZONES_SCALAR,
                }
                for i, s in enumerate(charts.COINS)
            }
            p_min = os.path.join(d, "ov_min.png")
            charts.render_market_overview(minimal, p_min)
            self.check_png(p_min)

            # 4) Empty dict
            p_empty = os.path.join(d, "ov_empty.png")
            charts.render_market_overview({}, p_empty)
            self.check_png(p_empty)

    def test_indicators(self):
        v = [float(i) for i in range(1, 40)]
        self.assertEqual(charts.compute_sma(v, 3)[2], 2.0)
        self.assertIsNone(charts.compute_ema(v, 50)[-1])
        self.assertIsNotNone(charts.compute_ema(v, 20)[-1])
        self.assertAlmostEqual(charts.compute_rsi(v)[-1], 100.0)
        self.assertEqual(charts.compute_rsi([], 14), [])

    def test_fetch_candles_error_returns_empty(self):
        with mock.patch.object(charts.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertEqual(charts.fetch_candles("RAY", "1D", 300), [])


if __name__ == "__main__":
    unittest.main()
