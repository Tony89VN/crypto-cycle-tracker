import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import report  # noqa: E402


class TestCryptoReportEngine(unittest.TestCase):
    def setUp(self):
        self.cfg = report.load_config()
        self.sample_prices = {
            a["symbol"]: {
                "price": float(a["refPriceUsd"]),
                "change24h": 2.5 if a["symbol"] != "ZEC" else -8.4,
                "change7d": -4.2,
                "change30d": -18.5,
                "vol24hUsd": 250_000_000,
                "volRatio20d": 1.62,
                "ema20": float(a["refPriceUsd"]) * 0.96,
                "ema50": float(a["refPriceUsd"]) * 1.05,
                "ema200": float(a["refPriceUsd"]) * 1.30,
                "rsi14": 48.5,
                "ob": {
                    "bidUsd": 600_000,
                    "askUsd": 400_000,
                    "bidPct": 60.0,
                    "askPct": 40.0,
                    "buyWall": float(a["refPriceUsd"]) * 0.98,
                    "sellWall": float(a["refPriceUsd"]) * 1.03,
                },
                "oiUsd": 120_000_000,
                "oiSource": "OKX+HL",
                "fundingRatePct": 0.01,
                "trend": {"code": "short_bounce", "label": "🟡 Hồi ngắn hạn (trên EMA20, dưới EMA50/200)"},
                "zoneEval": report.evaluate_buy_wait_zones(float(a["refPriceUsd"]), a["buyZones"]),
                "source": "UnitTest",
            }
            for a in self.cfg["assets"]
        }
        self.sample_macro = {
            "btcDominance": 53.5,
            "totalMcapUsd": 1.78e12,
            "fngValue": 14,
            "fngClass": "Extreme Fear",
        }
        self.now = dt.datetime(2026, 12, 25, 8, 7, tzinfo=report.ICT)

    def test_weights_sum_to_100_both_modes(self):
        self.assertEqual(sum(a["weight4060"] for a in self.cfg["assets"]), 100)
        self.assertEqual(sum(a["weight9Alt"] for a in self.cfg["assets"]), 100)

    def test_ema_and_rsi_math(self):
        flat = [100.0] * 30
        self.assertAlmostEqual(report.compute_ema(flat, 20), 100.0, places=5)
        rising = [float(i) for i in range(1, 51)]
        ema20 = report.compute_ema(rising, 20)
        ema50 = report.compute_ema(rising, 50)
        self.assertGreater(ema20, ema50)
        self.assertAlmostEqual(report.compute_rsi(rising, 14), 100.0, places=3)

    def test_orderbook_analysis(self):
        ob = report.analyze_orderbook([(100.0, 10.0), (99.0, 50.0)], [(101.0, 20.0), (102.0, 5.0)])
        self.assertGreater(ob["bidPct"], 65.0)
        self.assertEqual(ob["buyWall"], 99.0)
        self.assertEqual(ob["sellWall"], 101.0)

    def test_trend_and_buy_wait_zone_classification(self):
        t_up = report.classify_trend(120, 110, 100, 90, 62)
        self.assertEqual(t_up["code"], "strong_up")
        t_down = report.classify_trend(80, 90, 100, 120, 28)
        self.assertEqual(t_down["code"], "oversold_down")

        zones = {"probe": 48000, "main": 42000, "deep": 32000}
        self.assertEqual(report.evaluate_buy_wait_zones(60000, zones)["light"], "red")
        self.assertEqual(report.evaluate_buy_wait_zones(50000, zones)["light"], "yellow")
        self.assertEqual(report.evaluate_buy_wait_zones(46000, zones)["light"], "green")
        self.assertEqual(report.evaluate_buy_wait_zones(40000, zones)["light"], "green")
        self.assertEqual(report.evaluate_buy_wait_zones(29000, zones)["light"], "green")
        # Overbought RSI >= 70 above buy zone triggers red
        self.assertEqual(report.evaluate_buy_wait_zones(49000, zones, rsi14=75.0)["light"], "red")

    def test_4h_trend_and_entry_trigger(self):
        # 4H rebound above EMA20 but below EMA50
        t4_rebound = report.classify_trend_4h(102.0, 100.0, 105.0, 48.0)
        self.assertEqual(t4_rebound["code"], "rebound")
        # 4H falling below EMA20 & EMA50
        t4_down = report.classify_trend_4h(95.0, 100.0, 105.0, 38.0)
        self.assertEqual(t4_down["code"], "down")
        # 4H hot uptrend
        t4_hot = report.classify_trend_4h(115.0, 108.0, 102.0, 72.0)
        self.assertEqual(t4_hot["code"], "hot_up")

        # Entry trigger matrix
        self.assertEqual(report.evaluate_entry_trigger({"light": "green"}, t4_rebound, 48.0)["code"], "buy_now")
        self.assertEqual(report.evaluate_entry_trigger({"light": "green"}, t4_down, 38.0)["code"], "buy_cautious")
        self.assertEqual(report.evaluate_entry_trigger({"light": "yellow"}, t4_hot, 72.0)["code"], "wait_hot")
        self.assertEqual(report.evaluate_entry_trigger({"light": "red"}, t4_hot, 72.0)["code"], "stay_out")

    def test_daily_weekly_monthly_reports_and_keyboard(self):
        for rtype in ("daily", "weekly", "monthly"):
            text = report.build_report(rtype, self.cfg, self.sample_prices, self.sample_macro, self.now)
            self.assertIn("EMA20", text)
            self.assertIn("4H EMA20", text)
            self.assertIn("Vol24h:", text)
            self.assertIn("OB:", text)
            self.assertIn("OI", text)
            self.assertIn("Xu hướng:", text)
            self.assertNotIn(" & ", text)  # ensure valid Telegram HTML escaping

        kb = report.build_telegram_keyboard(self.cfg, self.sample_prices)
        self.assertIn("inline_keyboard", kb)
        self.assertGreaterEqual(len(kb["inline_keyboard"]), 2)
        all_btns = [btn for row in kb["inline_keyboard"] for btn in row]
        binance_btns = [btn for btn in all_btns if "app.binance.com/vi/trade/" in btn["url"]]
        self.assertTrue(len(binance_btns) >= 1)
        for btn in binance_btns:
            self.assertTrue(btn["text"].startswith("🟢 "))
            self.assertNotIn("🟡", btn["text"])
            self.assertNotIn("Binance", btn["text"])

    def test_holdings_tp_and_rebalance_alerts(self):
        cfg = report.load_config()
        for a in cfg["assets"]:
            if a["symbol"] == "SOL":
                a["holdingQty"] = 100
                a["avgEntryUsd"] = 25.0
            elif a["symbol"] == "BTC":
                a["holdingQty"] = 0.05
                a["avgEntryUsd"] = 45000.0
        status = report.compute_portfolio_status(cfg, self.sample_prices)
        self.assertTrue(status["hasHoldings"])
        self.assertTrue(any("SOL" in t and "x2" in t for t in status["tpAlerts"]))
        self.assertTrue(len(status["rebalanceAlerts"]) > 0)

    def test_dedupe_returns_false_without_credentials(self):
        self.assertFalse(report.already_sent_today_on_schedule("daily-report.yml", "", ""))


if __name__ == "__main__":
    unittest.main()
