import copy
import datetime as dt
import html
from html.parser import HTMLParser
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import report  # noqa: E402


class TelegramHtmlValidator(HTMLParser):
    """Strict Telegram Bot API HTML parser validator (no raw <, >, &, valid tags/attrs, balanced stack)."""

    ALLOWED_TAGS = {
        "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
        "a", "code", "pre", "blockquote", "tg-spoiler", "span",
    }
    ALLOWED_ENTITIES = {"lt", "gt", "amp", "quot"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t not in self.ALLOWED_TAGS:
            self.errors.append(f"Disallowed tag <{tag}>")
        if t == "blockquote" and "blockquote" in self.stack:
            self.errors.append("Nested <blockquote> is forbidden by Telegram")
        if t == "pre" and "blockquote" in self.stack:
            self.errors.append("<pre> inside <blockquote> is disallowed for cross-client safety")
        if ("pre" in self.stack and t != "code") or "code" in self.stack:
            self.errors.append(f"Formatting tag <{tag}> inside <pre>/<code> is forbidden")

        attr_map = dict(attrs)
        if t == "blockquote":
            for k in attr_map:
                if k != "expandable":
                    self.errors.append(f"Disallowed attribute {k!r} on <blockquote>")
        elif t == "a":
            for k in attr_map:
                if k != "href":
                    self.errors.append(f"Disallowed attribute {k!r} on <a>")
            if "href" not in attr_map:
                self.errors.append("<a> missing href attribute")
        elif t == "span":
            if attr_map.get("class") != "tg-spoiler":
                self.errors.append(f"<span> must have class='tg-spoiler', got {attr_map!r}")
        elif t == "code":
            for k in attr_map:
                if k != "class":
                    self.errors.append(f"Disallowed attribute {k!r} on <code>")
        elif attr_map:
            self.errors.append(f"Tag <{tag}> does not accept attributes: {attr_map!r}")

        self.stack.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self.stack:
            self.errors.append(f"Unexpected closing </{tag}> with empty stack")
            return
        top = self.stack.pop()
        if top != t:
            self.errors.append(f"Mismatched closing </{tag}> (expected </{top}>)")

    def handle_data(self, data: str) -> None:
        if "<" in data or ">" in data or "&" in data:
            self.errors.append(f"Unescaped HTML character in text data: {data[:80]!r}")

    def handle_entityref(self, name: str) -> None:
        if name not in self.ALLOWED_ENTITIES:
            self.errors.append(f"Disallowed HTML entity &{name};")

    def validate(self, text: str) -> list[str]:
        self.reset()
        self.stack = []
        self.errors = []
        self.feed(text)
        self.close()
        if self.stack:
            self.errors.append(f"Unclosed tags remaining: {self.stack!r}")
        return list(self.errors)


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
            self.assertIn("/nhap", text)
            self.assertIn("Nhập tiền", text)
            self.assertNotIn("Mở App", text)
            self.assertNotIn("Mini App", text)
            self.assertNotIn(" & ", text)  # ensure valid Telegram HTML escaping

        kb = report.build_telegram_keyboard(self.cfg, self.sample_prices)
        self.assertIn("inline_keyboard", kb)
        self.assertGreaterEqual(len(kb["inline_keyboard"]), 3)
        all_btns = [btn for row in kb["inline_keyboard"] for btn in row]
        for btn in all_btns:
            self.assertNotIn("web_app", btn, msg=f"Mini App web_app button must be removed: {btn!r}")
            self.assertNotEqual(
                "url" in btn, "callback_data" in btn,
                msg=f"Button must have exactly one of 'url' or 'callback_data': {btn!r}",
            )
            if "callback_data" in btn:
                self.assertIsInstance(btn["callback_data"], str)
                cb_len = len(btn["callback_data"].encode("utf-8"))
                self.assertTrue(1 <= cb_len <= 64, msg=f"callback_data must be 1..64 UTF-8 bytes: {btn!r}")
        binance_btns = [btn for btn in all_btns if "url" in btn and "app.binance.com/vi/trade/" in btn["url"]]
        self.assertTrue(len(binance_btns) >= 1)
        for btn in binance_btns:
            self.assertTrue(btn["text"].startswith("🟢 "))
            self.assertNotIn("🟡", btn["text"])
            self.assertNotIn("Binance", btn["text"])
        sheet_btns = [btn for btn in all_btns if "Google Sheets" in btn["text"]]
        for btn in sheet_btns:
            self.assertIn("url", btn)
            self.assertNotIn("web_app", btn)
            self.assertNotIn("callback_data", btn)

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
        self.assertEqual(len(status["heldPositions"]), 2)
        self.assertGreater(status["totalCostUsd"], 0)
        self.assertTrue(any("SOL" in t and "x2" in t for t in status["tpAlerts"]))
        self.assertTrue(len(status["rebalanceAlerts"]) > 0)
        blk = report._format_holdings_block(status, section_num=5, monthly=False)
        self.assertIn("SOL", blk)
        self.assertIn("BTC", blk)
        self.assertIn("100", blk)
        self.assertIn("$25.00", blk)

    def test_holding_block_html_valid(self):
        cfg = report.load_config()
        for a in cfg["assets"]:
            if a["symbol"] == "ETH":
                a["holdingQty"] = 1.25
                a["avgEntryUsd"] = 1500.0
        text = report.build_report("daily", cfg, self.sample_prices, self.sample_macro, self.now)
        self.assertIn("DANH MỤC THỰC TẾ", text)
        self.assertIn("ETH", text)
        self.assertIn("1.25", text)
        self.assertIn("$1,500", text)
        self.assertIn("Nhập tiền", text)
        kb = report.build_telegram_keyboard(cfg, self.sample_prices)
        all_btns = [btn for row in kb["inline_keyboard"] for btn in row]
        self.assertTrue(any("Nhập tiền" in b["text"] for b in all_btns))

    def test_dedupe_returns_false_without_credentials(self):
        self.assertFalse(report.already_sent_today_on_schedule("daily-report.yml", "", ""))

    def test_cycle_research_schema_and_all_11_coins(self):
        import json

        root = Path(__file__).resolve().parent.parent
        cr = json.loads((root / "config" / "cycle_research.json").read_text(encoding="utf-8"))
        self.assertEqual(cr["version"], "1.0")
        for key in ("meta", "strategicTiers", "historicalBtcCycles", "rotationPhases", "coins"):
            self.assertIn(key, cr)

        tier_ids = [t["id"] for t in cr["strategicTiers"]]
        self.assertEqual(tier_ids, ["core", "large", "beta", "watch"])
        for t in cr["strategicTiers"]:
            self.assertIn(t["shape"], {"circle", "square", "diamond", "triangle"})
            for emoji in ("🟢", "🟡", "🔴"):
                self.assertNotIn(emoji, t["labelVi"])
                self.assertNotIn(emoji, t["labelEn"])

        self.assertEqual([c["id"] for c in cr["historicalBtcCycles"]], ["cycle_1", "cycle_2", "cycle_3", "cycle_4"])
        self.assertTrue(cr["historicalBtcCycles"][-1]["isProjected"])
        self.assertEqual([p["id"] for p in cr["rotationPhases"]], ["phase1", "phase2", "phase3", "phase4"])
        self.assertEqual(cr["rotationPhases"][0]["status"], "active")

        expected_syms = {a["symbol"] for a in self.cfg["assets"]}
        self.assertEqual(set(cr["coins"].keys()), expected_syms)
        for sym, c in cr["coins"].items():
            self.assertIn(c["strategicTier"], set(tier_ids), msg=sym)
            self.assertTrue(0 <= c["reboundScore"] <= 10, msg=sym)
            self.assertTrue(1 <= c["riskScore"] <= 10, msg=sym)
            self.assertGreater(c["athUsd"], 0, msg=sym)
            self.assertGreater(c["priorCyclePeakUsd"], 0, msg=sym)
            sc = c["scenarios"]
            self.assertLess(sc["conservative"]["targetUsd"], sc["base"]["targetUsd"], msg=sym)
            self.assertLess(sc["base"]["targetUsd"], sc["bull"]["targetUsd"], msg=sym)
            self.assertLess(sc["conservative"]["estMcapB"], sc["base"]["estMcapB"], msg=sym)
            self.assertLess(sc["base"]["estMcapB"], sc["bull"]["estMcapB"], msg=sym)
            self.assertTrue(len(c["catalystsVi"]) >= 2, msg=sym)
            self.assertTrue(len(c["risksVi"]) >= 2, msg=sym)
            self.assertIn("dx", c["labelOffset"])
            self.assertIn("dy", c["labelOffset"])

        # Domain-specific data integrity guards (ZEC liquid peak, SUI/HYPE launch honesty)
        self.assertAlmostEqual(cr["coins"]["ZEC"]["priorCyclePeakUsd"], 1693.2, places=2)
        self.assertAlmostEqual(cr["coins"]["ZEC"]["athUsd"], 3191.93, places=2)
        self.assertTrue(bool(cr["coins"]["ZEC"].get("athNoteVi")))
        self.assertIn("2023", cr["coins"]["SUI"]["maturityVi"])
        self.assertIn("11/2024", cr["coins"]["HYPE"]["maturityVi"])

    def test_cycle_research_portfolio_math_and_realized_tp(self):
        import json

        root = Path(__file__).resolve().parent.parent
        cr = json.loads((root / "config" / "cycle_research.json").read_text(encoding="utf-8"))
        snap = json.loads((root / "data" / "market_snapshot.json").read_text(encoding="utf-8"))
        bw = cr["meta"]["blendedTrancheWeights"]

        def blended_entry(zones):
            return 1.0 / (bw["probe"] / zones["probe"] + bw["main"] / zones["main"] + bw["deep"] / zones["deep"])

        def realized_tp(peak_m, mults, sells):
            sold = 0.0
            total = 0.0
            for m, s in zip(mults, sells):
                frac = s / 100.0
                if m <= peak_m:
                    total += frac * m
                    sold += frac
            return total + max(0.0, 1.0 - sold) * (0.70 * peak_m)

        def calc(mode_key, basis, scenario):
            peak = 0.0
            real = 0.0
            for a in self.cfg["assets"]:
                w = a[mode_key] / 100.0
                if w <= 0:
                    continue
                entry = snap["assets"][a["symbol"]]["price"] if basis == "spot" else blended_entry(a["buyZones"])
                m = cr["coins"][a["symbol"]]["scenarios"][scenario]["targetUsd"] / entry
                peak += w * m
                real += w * realized_tp(m, a["tpMultiples"], a["tpSellPcts"])
            return peak, real

        p40_spot_base, _ = calc("weight4060", "spot", "base")
        p40_spot_bull, _ = calc("weight4060", "spot", "bull")
        p40_blend_base, r40_blend_base = calc("weight4060", "blended", "base")
        p40_blend_bull, _ = calc("weight4060", "blended", "bull")
        p9_spot_base, _ = calc("weight9Alt", "spot", "base")
        p9_blend_base, r9_blend_base = calc("weight9Alt", "blended", "base")
        p9_blend_bull, _ = calc("weight9Alt", "blended", "bull")

        # Spot multiples drift as daily market_snapshot.json refreshes; cross-check against compute_cycle_metrics
        metrics = report.compute_cycle_metrics(self.cfg, snap["assets"], cr)
        self.assertAlmostEqual(p40_spot_base, metrics["portfolio"]["4060"]["spotBase"], places=6)
        self.assertAlmostEqual(p40_spot_bull, metrics["portfolio"]["4060"]["spotBull"], places=6)
        self.assertAlmostEqual(p9_spot_base, metrics["portfolio"]["9Alt"]["spotBase"], places=6)
        self.assertGreater(p40_blend_base, p40_spot_base)
        self.assertGreater(p9_blend_base, p9_spot_base)

        # Blended 5-tranche multiples depend only on static config & research targets
        self.assertAlmostEqual(p40_blend_base, 7.66, delta=0.05)
        self.assertAlmostEqual(p40_blend_bull, 12.08, delta=0.05)
        self.assertAlmostEqual(r40_blend_base, 4.20, delta=0.05)
        self.assertAlmostEqual(p9_blend_base, 9.61, delta=0.05)
        self.assertAlmostEqual(p9_blend_bull, 15.75, delta=0.05)
        self.assertAlmostEqual(r9_blend_base, 4.84, delta=0.05)

    def test_deploy_pages_copies_cycle_research_json(self):
        root = Path(__file__).resolve().parent.parent
        yml = (root / ".github" / "workflows" / "deploy-pages.yml").read_text(encoding="utf-8")
        for expected in ("index.html", "styles.css", "app.js", "config/portfolio.json", "config/cycle_research.json", "data/market_snapshot.json"):
            self.assertIn(expected, yml)

    def test_telegram_html_validator_and_chunk_limits_all_report_types(self):
        root = Path(__file__).resolve().parent.parent
        snap = json.loads((root / "data" / "market_snapshot.json").read_text(encoding="utf-8"))
        validator = TelegramHtmlValidator()

        datasets = [
            ("sample_prices", self.sample_prices, self.sample_macro),
            ("market_snapshot", snap["assets"], snap["macro"]),
        ]
        for ds_name, prices_data, macro_data in datasets:
            for mode in ("4060", "9Alt"):
                cfg_copy = copy.deepcopy(self.cfg)
                cfg_copy["meta"]["mode"] = mode
                for rtype in ("daily", "weekly", "monthly"):
                    text = report.build_report(rtype, cfg_copy, prices_data, macro_data, self.now)
                    chunks = report.split_telegram_chunks(text, max_len=3800)
                    self.assertGreaterEqual(len(chunks), 1, msg=f"{ds_name}/{mode}/{rtype} produced 0 chunks")
                    for idx, ch in enumerate(chunks, start=1):
                        self.assertLessEqual(
                            len(ch), 3800,
                            msg=f"{ds_name}/{mode}/{rtype} chunk {idx} exceeded 3800 chars ({len(ch)})",
                        )
                        u16 = len(ch.encode("utf-16-le")) // 2
                        self.assertLessEqual(
                            u16, 4096,
                            msg=f"{ds_name}/{mode}/{rtype} chunk {idx} exceeded 4096 UTF-16 units ({u16})",
                        )
                        errs = validator.validate(ch)
                        self.assertEqual(
                            errs, [],
                            msg=f"Invalid Telegram HTML in {ds_name}/{mode}/{rtype} chunk {idx}: {errs}",
                        )

    def test_mobile_pre_line_widths_and_no_emojis_in_pre(self):
        root = Path(__file__).resolve().parent.parent
        snap = json.loads((root / "data" / "market_snapshot.json").read_text(encoding="utf-8"))
        wide_emojis = ("🟢", "🟡", "🔴", "🔥", "🎯", "📊", "📈", "🗓️", "⚠️", "🚀", "💼", "🏛️")

        pre_count = 0
        for rtype in ("daily", "weekly", "monthly"):
            text = report.build_report(rtype, self.cfg, snap["assets"], snap["macro"], self.now)
            for match in re.finditer(r"<pre>([\s\S]*?)</pre>", text):
                pre_count += 1
                inner = match.group(1)
                for line in inner.splitlines():
                    visible = html.unescape(line)
                    self.assertLessEqual(
                        len(visible), 36,
                        msg=f"{rtype} <pre> line exceeds 36 chars ({len(visible)}): {visible!r}",
                    )
                    for em in wide_emojis:
                        self.assertNotIn(
                            em, visible,
                            msg=f"{rtype} <pre> line contains wide emoji {em!r}: {visible!r}",
                        )
        self.assertGreaterEqual(pre_count, 3, msg="Expected <pre> tables in weekly and monthly reports")

    def test_daily_weekly_monthly_cycle_content_and_priority(self):
        root = Path(__file__).resolve().parent.parent
        snap = json.loads((root / "data" / "market_snapshot.json").read_text(encoding="utf-8"))

        # Daily: action queue BEFORE expandable technical details, Pha 1, bars, HYPE/ZEC warnings, live x
        daily_assets = copy.deepcopy(snap["assets"])
        daily_assets["HYPE"]["price"] = 72.0
        daily_assets["HYPE"]["zoneEval"] = report.evaluate_buy_wait_zones(72.0, next(a["buyZones"] for a in self.cfg["assets"] if a["symbol"] == "HYPE"))
        daily = report.build_report("daily", self.cfg, daily_assets, snap["macro"], self.now)
        idx_buy = daily.find("ƯU TIÊN MUA NGAY")
        idx_red = daily.find("ĐỨNG NGOÀI")
        idx_tech = daily.find("<blockquote expandable>")
        self.assertGreater(idx_buy, 0)
        self.assertGreater(idx_red, idx_buy)
        self.assertGreater(idx_tech, idx_red, msg="Action queue must appear before expandable tech cards")
        self.assertIn("Pha 1", daily)
        self.assertTrue("▓" in daily and "░" in daily)
        self.assertIn("HYPE", daily)
        self.assertIn("FDV", daily)
        self.assertIn("ZEC", daily)
        self.assertIn("10/07/27", daily)
        self.assertRegex(daily, r"\d+(?:\.\d+)?x")

        # Weekly: historical BTC cycles, all 4 tiers, all 11 coins, Spot vs 5-Tranche, 4 phases
        weekly = report.build_report("weekly", self.cfg, snap["assets"], snap["macro"], self.now)
        for token in ("116x", "21.9x", "8.1x", "MID-CAP BẬT MẠNH", "LARGE-CAP TĂNG TRƯỞNG", "MỎ NEO CORE", "NÓNG / CHỜ CHIẾT KHẤU"):
            self.assertIn(token, weekly)
        for a in self.cfg["assets"]:
            self.assertIn(a["symbol"], weekly)
        for token in ("40/60 Spot", "40/60 Gom 5Đ", "9-Alt Spot", "9-Alt Gom 5Đ", "Pha 1", "Pha 2", "Pha 3", "Pha 4"):
            self.assertIn(token, weekly)

        # Monthly: BTC.D, countdown milestones, VN legal decrees, risk caps, EMA21
        monthly = report.build_report("monthly", self.cfg, snap["assets"], snap["macro"], self.now)
        for token in ("BTC.D", "30/09/2027", "04/2028", "05/2025", "284/2026", "427/2026", "10/07/2027", "SOL+RAY", "EMA21"):
            self.assertIn(token, monthly)

    def test_inline_keyboard_native_callbacks_and_priority_ordering(self):
        # Craft prices where ETH, LINK, NEAR, HBAR are all green; give HBAR 4H buy_now and ETH buy_cautious
        prices = copy.deepcopy(self.sample_prices)
        for sym in ("ETH", "LINK", "NEAR", "HBAR"):
            asset = next(a for a in self.cfg["assets"] if a["symbol"] == sym)
            prices[sym]["price"] = float(asset["buyZones"]["probe"]) * 0.95
            prices[sym]["zoneEval"] = report.evaluate_buy_wait_zones(prices[sym]["price"], asset["buyZones"])
            prices[sym]["entryTrigger"] = {"code": "buy_ok", "label": "OK"}
        prices["HBAR"]["entryTrigger"] = {"code": "buy_now", "label": "4H buy_now"}
        prices["NEAR"]["entryTrigger"] = {"code": "buy_now", "label": "4H buy_now"}
        prices["ETH"]["entryTrigger"] = {"code": "buy_cautious", "label": "4H down"}

        kb = report.build_telegram_keyboard(self.cfg, prices)
        all_btns = [btn for row in kb["inline_keyboard"] for btn in row]

        # ZERO web_app buttons allowed; every button has strictly one of "url" or "callback_data"
        for btn in all_btns:
            self.assertNotIn("web_app", btn, msg=f"web_app button forbidden: {btn!r}")
            self.assertNotEqual("url" in btn, "callback_data" in btn, msg=f"Invalid button: {btn!r}")
            if "callback_data" in btn:
                self.assertIsInstance(btn["callback_data"], str)
                cb_bytes = len(btn["callback_data"].encode("utf-8"))
                self.assertTrue(1 <= cb_bytes <= 64, msg=f"callback_data exceeds 64 bytes: {btn!r}")

        cb_btns = [b for b in all_btns if "callback_data" in b]
        cb_values = {b["callback_data"] for b in cb_btns}

        expected_nav = {"view:tech", "view:cycle", "view:portfolio", "view:va", "menu:buy", "view:sim"}
        self.assertTrue(expected_nav.issubset(cb_values), msg=f"Missing nav callbacks: {expected_nav - cb_values}")

        cycle_btns = [b for b in cb_btns if b["callback_data"] == "view:cycle"]
        buy_btns = [b for b in cb_btns if b["callback_data"] == "menu:buy"]
        self.assertEqual(len(cycle_btns), 1)
        self.assertIn("Chu kỳ", cycle_btns[0]["text"])
        self.assertEqual(len(buy_btns), 1)
        self.assertIn("Nhập tiền", buy_btns[0]["text"])

        log_btns = [b for b in cb_btns if b["callback_data"].startswith("buy:")]
        self.assertEqual(len(log_btns), 4)
        for lb in log_btns:
            sym = lb["callback_data"].split(":", 1)[1]
            self.assertEqual(lb["text"], f"💵 Nhập {sym}")

        # External Binance universal links keep "url"
        binance_btns = [b for b in all_btns if "url" in b and "app.binance.com/vi/trade/" in b["url"]]
        self.assertGreaterEqual(len(binance_btns), 2)
        for btn in binance_btns:
            self.assertTrue(btn["text"].startswith("🟢 "))
            self.assertNotIn("🟡", btn["text"])
            self.assertNotIn("Binance", btn["text"])

        # HBAR (buy_now, higher upside) and NEAR (buy_now) must rank #1/#2, pushing buy_cautious ETH out of top 4
        ordered_syms = [b["text"].replace("🟢 ", "") for b in binance_btns]
        self.assertEqual(len(ordered_syms), 4)
        self.assertEqual(ordered_syms[:2], ["HBAR", "NEAR"])
        self.assertNotIn("ETH", ordered_syms)
        self.assertEqual([b["callback_data"] for b in log_btns[:2]], ["buy:HBAR", "buy:NEAR"])

    def test_chunk_splitter_oversized_expandable_block_preserves_valid_html(self):
        lines = ["<blockquote expandable><b>📡 OVERSIZED TEST</b>"]
        for i in range(120):
            lines.append(f"• Coin <b>SYM{i:03d}</b> <code>${100 + i:.2f}</code> · EMA20 <code>$99.00</code> · OB: 55/45% &amp; OI: <code>$10.0M</code>")
        lines[-1] = lines[-1] + "</blockquote>"
        huge_block = "\n".join(lines)
        self.assertGreater(len(huge_block), 6000)

        chunks = report.split_telegram_chunks(huge_block, max_len=3800)
        self.assertGreaterEqual(len(chunks), 2)
        validator = TelegramHtmlValidator()
        for idx, ch in enumerate(chunks, start=1):
            self.assertLessEqual(len(ch), 3800, msg=f"Oversized chunk {idx} exceeded 3800 chars")
            self.assertTrue(ch.startswith("<blockquote expandable>"), msg=f"Chunk {idx} lost opening wrapper")
            self.assertTrue(ch.endswith("</blockquote>"), msg=f"Chunk {idx} lost closing wrapper")
            self.assertEqual(validator.validate(ch), [], msg=f"Chunk {idx} invalid Telegram HTML")

    def test_graceful_fallback_when_cycle_research_missing_and_btc_above_ath(self):
        prices_high = copy.deepcopy(self.sample_prices)
        prices_high["BTC"]["price"] = 140000.0
        prices_high["BTC"]["zoneEval"] = report.evaluate_buy_wait_zones(140000.0, self.cfg["assets"][0]["buyZones"])
        # Also test zero-price edge case on a non-BTC coin
        prices_high["ZEC"]["price"] = 0.0

        validator = TelegramHtmlValidator()
        for rtype in ("daily", "weekly", "monthly"):
            text = report.build_report(rtype, self.cfg, prices_high, self.sample_macro, self.now, cycle_research={})
            self.assertNotRegex(text, r"--\d", msg=f"{rtype} emitted double-minus before number when BTC > ATH")
            if rtype in ("daily", "monthly"):
                self.assertIn("Vượt ATH", text)
            chunks = report.split_telegram_chunks(text, max_len=3800)
            self.assertGreaterEqual(len(chunks), 1)
            for ch in chunks:
                self.assertLessEqual(len(ch), 3800)
                self.assertEqual(validator.validate(ch), [])


class ChartsSendingTests(unittest.TestCase):
    def test_multipart_builder(self):
        body, ctype = report.build_multipart({"chat_id": "1", "caption": "hi"}, "photo", "a.png", b"\x89PNG", boundary="BB")
        self.assertEqual(ctype, "multipart/form-data; boundary=BB")
        self.assertIn(b'name="chat_id"\r\n\r\n1\r\n', body)
        self.assertIn(b'name="photo"; filename="a.png"', body)
        self.assertIn(b"\x89PNG\r\n--BB--\r\n", body)

    def test_send_photo_truncates_caption(self):
        import tempfile
        from unittest import mock
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            f.write(b"x"); f.flush()
            resp = mock.MagicMock()
            resp.__enter__.return_value.read.return_value = b'{"ok": true}'
            with mock.patch.object(report.urllib.request, "urlopen", return_value=resp) as uo:
                report.send_telegram_photo("T", "C", f.name, "a" * 2000)
            req = uo.call_args[0][0]
            self.assertTrue(req.full_url.endswith("/botT/sendPhoto"))
            self.assertNotIn(b"a" * 1001, req.data)

    def test_charts_import_failure_never_raises(self):
        from unittest import mock
        with mock.patch.dict(sys.modules, {"charts": None}):
            n = report.send_charts("T", "C", "daily", {"assets": []}, {}, None, sender=mock.Mock())
        self.assertEqual(n, 0)

    def test_select_symbols(self):
        m = {"coins": {
            s: {"symbol": s, "priorityKey": i, "zoneEval": {"light": "green"}} for i, s in enumerate("ABCDEF")
        }}
        self.assertEqual(report.select_chart_symbols("daily", m), ["A", "B", "C", "D"])
        self.assertEqual(report.select_chart_symbols("weekly", m), ["BTC", "ETH"])

    def test_send_charts_forwards_overview_stats(self):
        import types
        from unittest import mock

        captured = {}
        fake_charts = types.ModuleType("charts")

        def fake_overview(stats, out_path):
            captured["stats"] = stats
            return out_path

        fake_charts.render_market_overview = fake_overview
        fake_charts.fetch_candles = mock.Mock(return_value=[])
        fake_charts.render_coin_chart = mock.Mock()
        fake_charts.render_coin_chart_4h = mock.Mock()

        cfg = {"assets": [{"symbol": "BTC", "name": "Bitcoin", "buyZones": {"probe": 70000, "main": 65000, "deep": 60000}}]}
        prices = {
            "BTC": {
                "price": 68000.0,
                "ema200": 75000.0,
                "ema50": 71000.0,
                "volRatio20d": 1.35,
                "rsi14": 42.5,
                "zoneEval": {"light": "green", "shortBadge": "🟢 MUA CHÍNH"},
            }
        }
        sender = mock.Mock()
        with mock.patch.dict(sys.modules, {"charts": fake_charts}):
            sent = report.send_charts("T", "C", "daily", cfg, prices, {}, sender=sender)

        self.assertEqual(sent, 3)  # overview + BTC 1D + BTC 4H
        btc = captured["stats"]["BTC"]
        self.assertEqual(btc["price"], 68000.0)
        self.assertEqual(btc["ema200"], 75000.0)
        self.assertEqual(btc["ema50"], 71000.0)
        self.assertEqual(btc["volRatio20d"], 1.35)
        self.assertEqual(btc["rsi14"], 42.5)
        self.assertEqual(btc["light"], "green")
        self.assertEqual(btc["zoneEval"], prices["BTC"]["zoneEval"])
        self.assertEqual(btc["buyZones"], cfg["assets"][0]["buyZones"])


class MenuButtonTests(unittest.TestCase):
    def test_set_menu_button_defaults_to_commands_without_chat_id(self):
        from unittest import mock

        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": true, "result": true}'
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp) as uo:
            res = report.set_telegram_menu_button("SECRET_TOK", "https://example.com/app/")

        self.assertTrue(res["ok"])
        req = uo.call_args[0][0]
        self.assertEqual(req.full_url, "https://api.telegram.org/botSECRET_TOK/setChatMenuButton")
        self.assertEqual(req.get_method(), "POST")
        payload = json.loads(req.data.decode("utf-8"))
        self.assertEqual(payload, {"menu_button": {"type": "commands"}})
        self.assertNotIn("chat_id", payload)

    def test_set_menu_button_with_chat_id(self):
        from unittest import mock

        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": true, "result": true}'
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp) as uo:
            report.set_telegram_menu_button("SECRET_TOK", chat_id="123456")

        req = uo.call_args[0][0]
        payload = json.loads(req.data.decode("utf-8"))
        self.assertEqual(payload, {"menu_button": {"type": "commands"}, "chat_id": "123456"})

    def test_set_menu_button_errors_do_not_leak_token(self):
        import io
        from unittest import mock

        err = report.urllib.error.HTTPError(
            "https://api.telegram.org/botSUPER_SECRET/setChatMenuButton",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"ok": false, "description": "Bad Request: SUPER_SECRET"}'),
        )
        with mock.patch.object(report.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as ctx:
                report.set_telegram_menu_button("SUPER_SECRET")
        self.assertNotIn("SUPER_SECRET", str(ctx.exception))
        self.assertIn("400", str(ctx.exception))

        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": false, "description": "denied SUPER_SECRET"}'
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp):
            with self.assertRaises(RuntimeError) as ctx2:
                report.set_telegram_menu_button("SUPER_SECRET")
        self.assertNotIn("SUPER_SECRET", str(ctx2.exception))

    def test_set_telegram_commands_payload_and_endpoint(self):
        from unittest import mock

        expected_cmds = ["nhap", "danhmuc", "baocao", "bieudo", "chuky", "va", "chotloi", "huy"]
        self.assertEqual([c["command"] for c in report.TELEGRAM_BOT_COMMANDS], expected_cmds)
        for c in report.TELEGRAM_BOT_COMMANDS:
            self.assertRegex(c["command"], r"^[a-z0-9_]{1,32}$")
            self.assertTrue(1 <= len(c["description"]) <= 256)

        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": true, "result": true}'
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp) as uo:
            res = report.set_telegram_commands("SECRET_TOK")

        self.assertTrue(res["ok"])
        req = uo.call_args[0][0]
        self.assertEqual(req.full_url, "https://api.telegram.org/botSECRET_TOK/setMyCommands")
        self.assertEqual(req.get_method(), "POST")
        payload = json.loads(req.data.decode("utf-8"))
        self.assertEqual(payload, {"commands": report.TELEGRAM_BOT_COMMANDS})

    def test_set_telegram_commands_errors_do_not_leak_token(self):
        import io
        from unittest import mock

        err = report.urllib.error.HTTPError(
            "https://api.telegram.org/botSUPER_SECRET/setMyCommands",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"ok": false, "description": "Unauthorized SUPER_SECRET"}'),
        )
        with mock.patch.object(report.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(RuntimeError) as ctx:
                report.set_telegram_commands("SUPER_SECRET")
        self.assertNotIn("SUPER_SECRET", str(ctx.exception))
        self.assertIn("401", str(ctx.exception))

        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = b'{"ok": false, "description": "bad SUPER_SECRET"}'
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp):
            with self.assertRaises(RuntimeError) as ctx2:
                report.set_telegram_commands("SUPER_SECRET")
        self.assertNotIn("SUPER_SECRET", str(ctx2.exception))

    def test_main_report_send_leaves_menu_and_commands_untouched(self):
        from unittest import mock

        cfg = report.load_config()
        fake_prices = {a["symbol"]: {"price": float(a["refPriceUsd"]), "zoneEval": report.evaluate_buy_wait_zones(float(a["refPriceUsd"]), a["buyZones"])} for a in cfg["assets"]}
        fake_macro = {"btcDominance": 54.0, "totalMcapUsd": 1.8e12, "fngValue": 20, "fngClass": "Fear"}
        env = {"TELEGRAM_BOT_TOKEN": "TOK_VAL", "TELEGRAM_CHAT_ID": "999"}
        with (
            mock.patch.dict(report.os.environ, env, clear=False),
            mock.patch.object(sys, "argv", ["report.py", "--type", "daily"]),
            mock.patch.object(report, "fetch_market_data", return_value=(fake_prices, fake_macro)),
            mock.patch.object(report, "set_telegram_menu_button") as set_mb,
            mock.patch.object(report, "set_telegram_commands") as set_cmd,
            mock.patch.object(report, "send_telegram_message") as send_msg,
        ):
            rc = report.main()

        self.assertEqual(rc, 0)
        send_msg.assert_called_once()
        set_mb.assert_not_called()
        set_cmd.assert_not_called()

    def test_main_set_menu_button_dry_run_skips_network(self):
        import io
        from unittest import mock

        stdout_buf = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["report.py", "--set-menu-button", "--dry-run"]),
            mock.patch.object(report.urllib.request, "urlopen") as uo,
            mock.patch.object(sys, "stdout", stdout_buf),
        ):
            rc = report.main()

        self.assertEqual(rc, 0)
        uo.assert_not_called()
        out = stdout_buf.getvalue()
        self.assertIn('"type": "commands"', out)
        self.assertNotIn("web_app", out)
        self.assertNotIn("Mở App", out)

    def test_main_set_commands_dry_run_skips_network(self):
        import io
        from unittest import mock

        stdout_buf = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["report.py", "--set-commands", "--dry-run"]),
            mock.patch.object(report.urllib.request, "urlopen") as uo,
            mock.patch.object(sys, "stdout", stdout_buf),
        ):
            rc = report.main()

        self.assertEqual(rc, 0)
        uo.assert_not_called()
        out = stdout_buf.getvalue()
        for cmd in ("nhap", "danhmuc", "baocao", "bieudo", "chuky", "va", "chotloi", "huy"):
            self.assertIn(f'"{cmd}"', out)

    def test_main_set_menu_button_and_commands_live(self):
        from unittest import mock

        env = {"TELEGRAM_BOT_TOKEN": "TOK_VAL", "TELEGRAM_CHAT_ID": "999"}
        with (
            mock.patch.dict(report.os.environ, env, clear=False),
            mock.patch.object(sys, "argv", ["report.py", "--set-menu-button", "--set-commands"]),
            mock.patch.object(report, "set_telegram_menu_button") as set_mb,
            mock.patch.object(report, "set_telegram_commands") as set_cmd,
        ):
            rc = report.main()

        self.assertEqual(rc, 0)
        set_mb.assert_called_once_with("TOK_VAL", chat_id="999", mode="commands")
        set_cmd.assert_called_once_with("TOK_VAL")


class Report4HTests(unittest.TestCase):
    def setUp(self):
        self.cfg = report.load_config()
        self.now = dt.datetime(2026, 12, 26, 15, 7, tzinfo=report.ICT)
        self.macro = {"btcDominance": 55.2, "totalMcapUsd": 1.78e12, "fngValue": 15, "fngClass": "Extreme Fear"}
        self.prices = {}
        for a in self.cfg["assets"]:
            sym = a["symbol"]
            p = float(a["buyZones"]["probe"]) * 1.05  # default yellow
            if sym in ("HBAR", "NEAR", "LINK"):
                p = float(a["buyZones"]["probe"]) * 0.96  # green
            elif sym == "ZEC":
                p = float(a["buyZones"]["probe"]) * 1.65  # red
            t4 = {"code": "rebound" if sym == "NEAR" else "up", "label": "4H ok"}
            ze = report.evaluate_buy_wait_zones(p, a["buyZones"])
            self.prices[sym] = {
                "price": p,
                "change4h": 1.2 if sym != "BTC" else 0.8,
                "change24h": 2.1,
                "rsi14": 46.0,
                "rsi14_4h": 28.5 if sym == "SOL" else 54.0,
                "ema20_4h": p * 0.99,
                "ema50_4h": p * 1.01 if sym == "NEAR" else p * 0.97,
                "trend4h": t4,
                "zoneEval": ze,
                "entryTrigger": report.evaluate_entry_trigger(ze, t4, 54.0),
            }

    def test_build_4h_report_html_and_signal_flips(self):
        prev = {
            "updatedAt": "2026-12-26T11:07:00+07:00",
            "assets": {
                sym: {
                    "price": data["price"] * (1.03 if sym == "NEAR" else (0.94 if sym == "ZEC" else 0.995)),
                    "zoneEval": {"light": "yellow" if sym == "NEAR" else ("green" if sym == "ZEC" else data["zoneEval"]["light"])},
                }
                for sym, data in self.prices.items()
            },
        }
        # Give synthetic holding (NOT real user data)
        cfg = copy.deepcopy(self.cfg)
        for a in cfg["assets"]:
            if a["symbol"] == "SOL":
                a["holdingQty"] = 2.5
                a["avgEntryUsd"] = 60.0

        text = report.build_report("4h", cfg, self.prices, self.macro, self.now, prev_snapshot=prev)
        self.assertLessEqual(len(text), 2500)
        self.assertIn("CẬP NHẬT 4H", text)
        self.assertIn("🟡 → 🟢", text)  # NEAR flip
        self.assertIn("🟢 → 🔴", text)  # ZEC flip
        self.assertIn("4H cắt lên EMA20", text)
        self.assertIn("RSI 4H quá bán", text)  # SOL RSI 28.5
        self.assertIn("MUA ĐƯỢC", text)
        self.assertIn("CHỜ", text)
        self.assertIn("ĐỨNG NGOÀI", text)
        self.assertIn("Danh mục thật", text)
        self.assertIn("SOL 2.5", text)

        errs = TelegramHtmlValidator().validate(text)
        self.assertEqual(errs, [], msg=f"Invalid Telegram HTML in 4H report: {errs}")

    def test_build_4h_keyboard_url_only(self):
        kb = report.build_4h_keyboard(self.cfg, self.prices)
        all_btns = [btn for row in kb["inline_keyboard"] for btn in row]
        self.assertGreaterEqual(len(all_btns), 2)
        for btn in all_btns:
            self.assertIn("url", btn, msg=f"4H keyboard must be URL-only: {btn!r}")
            self.assertNotIn("callback_data", btn, msg=f"4H keyboard must avoid dead callback_data: {btn!r}")
            self.assertNotIn("web_app", btn, msg=f"4H keyboard must not use web_app: {btn!r}")
        binance_btns = [b for b in all_btns if "app.binance.com/vi/trade/" in b["url"]]
        self.assertEqual(len(binance_btns), 3)
        for b in binance_btns:
            self.assertTrue(b["text"].startswith("🟢 "))
            self.assertNotIn("Binance", b["text"])
        self.assertTrue(any("Google Sheets" in b["text"] and "docs.google.com" in b["url"] for b in all_btns))

    def test_already_sent_in_window_on_schedule(self):
        from unittest import mock

        now = dt.datetime(2026, 12, 26, 15, 37, tzinfo=report.ICT)
        # 1) Primary run 30 minutes ago -> True (skip backup slot)
        payload_recent = {
            "workflow_runs": [
                {"id": 100, "created_at": "2026-12-26T08:07:00Z"},  # 15:07 ICT
                {"id": 200, "created_at": "2026-12-26T08:37:00Z"},  # current run
            ]
        }
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = json.dumps(payload_recent).encode("utf-8")
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp):
            self.assertTrue(
                report.already_sent_in_window_on_schedule(
                    "report-4h.yml", "owner/repo", "tok", current_run_id="200", window_hours=3.0, now=now
                )
            )

        # 2) Previous slot 4h30m ago -> False (send new 4H slot)
        payload_old = {
            "workflow_runs": [
                {"id": 99, "created_at": "2026-12-26T04:07:00Z"},  # 11:07 ICT
                {"id": 200, "created_at": "2026-12-26T08:37:00Z"},  # current run
            ]
        }
        resp2 = mock.MagicMock()
        resp2.__enter__.return_value.read.return_value = json.dumps(payload_old).encode("utf-8")
        with mock.patch.object(report.urllib.request, "urlopen", return_value=resp2):
            self.assertFalse(
                report.already_sent_in_window_on_schedule(
                    "report-4h.yml", "owner/repo", "tok", current_run_id="200", window_hours=3.0, now=now
                )
            )

    def test_load_market_snapshot_missing_and_corrupt(self):
        import tempfile

        self.assertIsNone(report.load_market_snapshot("/tmp/definitely_missing_cct_snap_12345.json"))
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{broken json")
            bad_path = Path(f.name)
        try:
            self.assertIsNone(report.load_market_snapshot(bad_path))
        finally:
            bad_path.unlink(missing_ok=True)

        # Ensure report still renders cleanly without prev_snapshot
        text = report.build_report("4h", self.cfg, self.prices, self.macro, self.now, prev_snapshot=None)
        self.assertIn("Chưa có mã nào đổi đèn tín hiệu.", text)
        self.assertEqual(TelegramHtmlValidator().validate(text), [])

    def test_select_chart_symbols_4h_only_changed(self):
        self.assertEqual(report.select_chart_symbols("4h", {"coins": {}}, changed_symbols=[]), [])
        self.assertEqual(
            report.select_chart_symbols("4h", {"coins": {}}, changed_symbols=["NEAR", "HBAR"]),
            ["NEAR", "HBAR"],
        )

    def test_main_4h_reads_prior_snapshot_before_saving_and_uses_url_keyboard(self):
        import tempfile
        from unittest import mock

        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(
                {
                    "updatedAt": "2026-12-26T11:07:00+07:00",
                    "assets": {"NEAR": {"price": 2.40, "zoneEval": {"light": "yellow"}}},
                },
                f,
            )
            snap_path = Path(f.name)
        try:
            env = {"TELEGRAM_BOT_TOKEN": "TOK_VAL", "TELEGRAM_CHAT_ID": "999"}
            with (
                mock.patch.dict(report.os.environ, env, clear=False),
                mock.patch.object(
                    sys,
                    "argv",
                    ["report.py", "--type", "4h", "--compare-snapshot", str(snap_path), "--save-snapshot", str(snap_path)],
                ),
                mock.patch.object(report, "fetch_market_data", return_value=(self.prices, self.macro)),
                mock.patch.object(report, "send_telegram_message") as send_msg,
                mock.patch.object(report, "set_telegram_menu_button") as set_mb,
                mock.patch.object(report, "set_telegram_commands") as set_cmd,
            ):
                rc = report.main()

            self.assertEqual(rc, 0)
            set_mb.assert_not_called()
            set_cmd.assert_not_called()
            send_msg.assert_called_once()
            sent_html = send_msg.call_args[0][2]
            sent_kb = send_msg.call_args[1]["reply_markup"]
            self.assertIn("🟡 → 🟢", sent_html)
            for row in sent_kb["inline_keyboard"]:
                for btn in row:
                    self.assertIn("url", btn)
                    self.assertNotIn("callback_data", btn)
        finally:
            snap_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
