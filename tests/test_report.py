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
                "mcap": 1_000_000_000,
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
        self.now = dt.datetime(2026, 12, 24, 8, 0, tzinfo=report.ICT)

    def test_weights_sum_to_100_both_modes(self):
        sum_4060 = sum(a["weight4060"] for a in self.cfg["assets"])
        sum_9alt = sum(a["weight9Alt"] for a in self.cfg["assets"])
        self.assertEqual(sum_4060, 100)
        self.assertEqual(sum_9alt, 100)

    def test_buy_zone_classification(self):
        zones = {"probe": 48000, "main": 42000, "deep": 32000}
        self.assertIsNone(report.classify_buy_zone(50000, zones))
        self.assertIn("VÙNG 1", report.classify_buy_zone(46000, zones))
        self.assertIn("VÙNG 2", report.classify_buy_zone(40000, zones))
        self.assertIn("VÙNG 3", report.classify_buy_zone(29000, zones))

    def test_daily_weekly_monthly_report_generation(self):
        for rtype in ("daily", "weekly", "monthly"):
            text = report.build_report(rtype, self.cfg, self.sample_prices, self.sample_macro, self.now)
            self.assertIn("BTC", text)
            self.assertIn("SOL", text)
            self.assertIn("HYPE", text)
            self.assertIn("ZEC", text)
            self.assertLess(len(text), 4000)

        monthly = report.build_report("monthly", self.cfg, self.sample_prices, self.sample_macro, self.now)
        self.assertIn("284/2026", monthly)
        self.assertIn("30/09/2027", monthly)

    def test_holdings_tp_and_rebalance_alerts(self):
        cfg = report.load_config()
        # Simulate SOL bought at $25 now at $60.3 (2.41x -> hits x2 TP!) and overweight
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
