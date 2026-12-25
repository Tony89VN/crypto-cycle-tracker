import copy
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

import bot_engine  # noqa: E402
import report  # noqa: E402
from test_report import TelegramHtmlValidator  # noqa: E402


def _walk_keys(obj):
    """Yield every (key, value) pair recursively inside dicts/lists."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k, v
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_keys(item)


def _msg_update(chat_id: int | str, text: str, update_id: int = 1) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 100 + update_id,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": chat_id, "first_name": "Tester"},
            "text": text,
        },
    }


def _cb_update(
    chat_id: int | str,
    data: str,
    message_id: int = 50,
    update_id: int = 2,
    cq_id: str = "cq-1",
) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": cq_id,
            "from": {"id": chat_id, "first_name": "Tester"},
            "message": {
                "message_id": message_id,
                "chat": {"id": chat_id, "type": "private"},
            },
            "data": data,
        },
    }


class TestTradeParser(unittest.TestCase):
    def setUp(self):
        self.syms = set(bot_engine.DEFAULT_SYMBOLS)
        self.fx = 25500.0

    def test_contextual_default_symbol_variations(self):
        cases = [
            ("117 2.24", "BUY", "NEAR", 117.0, "USD", 117.0, 2.24),
            ("117$ 2.24", "BUY", "NEAR", 117.0, "USD", 117.0, 2.24),
            ("$117 @ 2.24", "BUY", "NEAR", 117.0, "USD", 117.0, 2.24),
            ("117 usd 2.24", "BUY", "NEAR", 117.0, "USD", 117.0, 2.24),
            ("117 usdt giá 2.24", "BUY", "NEAR", 117.0, "USD", 117.0, 2.24),
            ("117,5 2,24", "BUY", "NEAR", 117.5, "USD", 117.5, 2.24),
            ("5tr 2.24", "BUY", "NEAR", 5_000_000.0, "VND", 5_000_000.0 / self.fx, 2.24),
            ("3 triệu 2.24", "BUY", "NEAR", 3_000_000.0, "VND", 3_000_000.0 / self.fx, 2.24),
            ("3,5 trieu 2.24", "BUY", "NEAR", 3_500_000.0, "VND", 3_500_000.0 / self.fx, 2.24),
            ("3tr5 2.24", "BUY", "NEAR", 3_500_000.0, "VND", 3_500_000.0 / self.fx, 2.24),
            ("5000000vnd 2.24", "BUY", "NEAR", 5_000_000.0, "VND", 5_000_000.0 / self.fx, 2.24),
            ("5.000.000 2.24", "BUY", "NEAR", 5_000_000.0, "VND", 5_000_000.0 / self.fx, 2.24),
            ("500000 2.24", "BUY", "NEAR", 500_000.0, "VND", 500_000.0 / self.fx, 2.24),
            ("250000đ 2.24", "BUY", "NEAR", 250_000.0, "VND", 250_000.0 / self.fx, 2.24),
        ]
        for text, side, sym, amt, cur, amt_usd, price in cases:
            with self.subTest(text=text):
                res = bot_engine.parse_trade_text(
                    text,
                    default_symbol="NEAR",
                    default_side="BUY",
                    known_symbols=self.syms,
                    fx=self.fx,
                )
                self.assertIsNotNone(res, f"Failed to parse {text!r}")
                self.assertEqual(res["side"], side)
                self.assertEqual(res["symbol"], sym)
                self.assertAlmostEqual(res["amount"], amt, places=4)
                self.assertEqual(res["currency"], cur)
                self.assertAlmostEqual(res["amountUsd"], amt_usd, places=4)
                self.assertAlmostEqual(res["price"], price, places=6)
                self.assertAlmostEqual(res["qty"], amt_usd / price, places=5)

    def test_exact_prompt_near_example(self):
        res = bot_engine.parse_trade_text("117 2.24", default_symbol="NEAR", known_symbols=self.syms, fx=self.fx)
        self.assertEqual(
            res,
            {
                "side": "BUY",
                "symbol": "NEAR",
                "amount": 117.0,
                "currency": "USD",
                "amountUsd": 117.0,
                "price": 2.24,
                "qty": 52.232143,
            },
        )

    def test_standalone_one_line_variations(self):
        cases = [
            ("mua 117$ NEAR 2.24", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("mua NEAR 117 2.24", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("/mua NEAR 117 2.24", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("/mua@cr_tony_bot NEAR 117 2.24", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("buy 100 sol 60", "BUY", "SOL", 100.0, "USD", 60.0),
            ("bán 20 NEAR 5.5", "SELL", "NEAR", 20.0, "USD", 5.5),
            ("ban 100$ ETH 3000", "SELL", "ETH", 100.0, "USD", 3000.0),
            ("/ban NEAR 20 5.5", "SELL", "NEAR", 20.0, "USD", 5.5),
            ("mua 5tr NEAR 2.24", "BUY", "NEAR", 5_000_000.0, "VND", 2.24),
            ("mua NEAR 117$ với giá 2.24", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("mua NEAR giá 2.24 với 117$", "BUY", "NEAR", 117.0, "USD", 2.24),
            ("mua 100$ ETH 3,000", "BUY", "ETH", 100.0, "USD", 3000.0),
            ("mua 100$ BTC $48,000", "BUY", "BTC", 100.0, "USD", 48000.0),
        ]
        for text, side, sym, amt, cur, price in cases:
            with self.subTest(text=text):
                res = bot_engine.parse_trade_text(text, known_symbols=self.syms, fx=self.fx)
                self.assertIsNotNone(res, f"Failed to parse {text!r}")
                self.assertEqual(res["side"], side)
                self.assertEqual(res["symbol"], sym)
                self.assertAlmostEqual(res["amount"], amt, places=4)
                self.assertEqual(res["currency"], cur)
                self.assertAlmostEqual(res["price"], price, places=6)

    def test_rejects_invalid_and_unknown_inputs(self):
        invalid_cases = [
            "",
            "   ",
            "xin chào",
            "/danhmuc",
            "100",
            "100 60",  # no symbol when default_symbol is None
            "mua 100 DOGE 0.2",  # unknown coin
            "mua 100 BTC ETH 50",  # ambiguous two symbols
            "mua 100 NEAR 0",  # zero price
            "mua 0 NEAR 2.24",  # zero amount
            "mua -100 NEAR 2.24",  # negative amount
            "mua 100 NEAR -2.24",  # negative price
            "mua bán 100 NEAR 2.24",  # conflicting sides
        ]
        for text in invalid_cases:
            with self.subTest(text=text):
                self.assertIsNone(
                    bot_engine.parse_trade_text(text, default_symbol=None, known_symbols=self.syms, fx=self.fx)
                )
        # Also invalid when default_symbol IS set
        self.assertIsNone(bot_engine.parse_trade_text("100 0", default_symbol="NEAR", known_symbols=self.syms))
        self.assertIsNone(bot_engine.parse_trade_text("0 2.24", default_symbol="NEAR", known_symbols=self.syms))
        self.assertIsNone(bot_engine.parse_trade_text("100 2.24", default_symbol="DOGE", known_symbols=self.syms))


class TestKeyboardsNoWebApp(unittest.TestCase):
    def setUp(self):
        self.cfg = report.load_config()

    def _assert_keyboard_safe(self, kb: dict, name: str):
        keys = list(_walk_keys(kb))
        for k, v in keys:
            self.assertNotEqual(k, "web_app", f"Forbidden web_app key found in {name}")
            if k == "callback_data":
                self.assertIsInstance(v, str)
                self.assertLessEqual(
                    len(v.encode("utf-8")),
                    64,
                    f"callback_data exceeds 64 bytes in {name}: {v!r}",
                )
                self.assertGreater(len(v), 0)

    def test_all_keyboards_have_zero_web_app_and_valid_callback_data(self):
        self._assert_keyboard_safe(bot_engine.build_main_reply_keyboard(), "main_reply")
        self._assert_keyboard_safe(bot_engine.build_coin_picker_keyboard("buy"), "coin_picker_buy")
        self._assert_keyboard_safe(bot_engine.build_coin_picker_keyboard("sell"), "coin_picker_sell")
        self._assert_keyboard_safe(
            bot_engine.build_amount_prompt_keyboard("SOL", "buy", 60.3, cfg=self.cfg),
            "amount_prompt_sol",
        )
        self._assert_keyboard_safe(
            bot_engine.build_amount_prompt_keyboard("HYPE", "sell", 68.8),
            "amount_prompt_hype_no_cfg",
        )
        self._assert_keyboard_safe(bot_engine.build_confirm_trade_keyboard(), "confirm_trade")
        self._assert_keyboard_safe(bot_engine.build_nav_inline_keyboard(), "nav_inline")

    def test_main_reply_keyboard_layout(self):
        kb = bot_engine.build_main_reply_keyboard()
        self.assertTrue(kb.get("resize_keyboard"))
        row1 = [b["text"] for b in kb["keyboard"][0]]
        row2 = [b["text"] for b in kb["keyboard"][1]]
        self.assertEqual(row1, ["💵 Nhập mua", "💸 Nhập bán", "💼 Danh mục"])
        self.assertEqual(row2, ["📊 Báo cáo", "📈 Biểu đồ", "🗺️ Chu kỳ"])

    def test_coin_picker_4_4_3_grid_plus_cancel(self):
        kb = bot_engine.build_coin_picker_keyboard("buy")
        rows = kb["inline_keyboard"]
        self.assertEqual([len(r) for r in rows], [4, 4, 3, 1])
        self.assertEqual(rows[-1][0]["callback_data"], "cancel:flow")
        self.assertEqual(rows[0][0]["callback_data"], "buy:BTC")

    def test_amount_prompt_presets_and_binance_url(self):
        kb = bot_engine.build_amount_prompt_keyboard("SOL", "buy", 60.3, cfg=self.cfg)
        all_btns = [b for r in kb["inline_keyboard"] for b in r]
        cbs = [b["callback_data"] for b in all_btns if "callback_data" in b]
        urls = [b["url"] for b in all_btns if "url" in b]
        self.assertIn("preset:buy:SOL:50", cbs)
        self.assertIn("preset:buy:SOL:100", cbs)
        self.assertIn("preset:buy:SOL:200", cbs)
        self.assertIn("cancel:flow", cbs)
        self.assertTrue(any(cb.startswith("preset:buy:SOL:") for cb in cbs))
        self.assertEqual(len(urls), 1)
        self.assertIn("app.binance.com", urls[0])
        self.assertIn("SOL_USDT", urls[0])


class TestBotStatefulHandler(unittest.TestCase):
    def setUp(self):
        self.cfg = report.load_config()
        self.cr = report.load_cycle_research()
        self.prices, self.macro = bot_engine._ref_prices_from_cfg(self.cfg)
        self.prices["SOL"]["price"] = 60.0
        self.prices["NEAR"]["price"] = 2.5
        self.prices["ETH"]["price"] = 1600.0
        self.now = dt.datetime(2026, 12, 25, 16, 0, tzinfo=report.ICT)
        self.allowed = "123456789"
        self.validator = TelegramHtmlValidator()

    def _check_actions_valid_html(self, actions: list[dict]):
        for act in actions:
            if act["type"] in ("send_message", "edit_message_text"):
                errs = self.validator.validate(act["text"])
                self.assertEqual(errs, [], f"Invalid Telegram HTML: {errs}\nText:\n{act['text']}")
                if act.get("reply_markup"):
                    for k, v in _walk_keys(act["reply_markup"]):
                        self.assertNotEqual(k, "web_app")
                        if k == "callback_data":
                            self.assertLessEqual(len(v.encode("utf-8")), 64)

    def test_auth_gating_blocks_wrong_chat_id(self):
        st = bot_engine.empty_state()
        r_msg = bot_engine.handle_update(
            _msg_update(999999, "mua 100$ SOL 60"),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self.assertTrue(r_msg.get("unauthorized"))
        self.assertEqual(r_msg["actions"], [])
        self.assertIsNone(r_msg["trade_event"])

        r_cb = bot_engine.handle_update(
            _cb_update(999999, "confirm:save"),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self.assertTrue(r_cb.get("unauthorized"))
        self.assertEqual(r_cb["actions"], [])
        self.assertIsNone(r_cb["trade_event"])

    def test_full_conversational_buy_flow_and_portfolio(self):
        st = bot_engine.empty_state()

        # 1. Tap menu:buy
        r1 = bot_engine.handle_update(
            _cb_update(self.allowed, "menu:buy", update_id=1),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r1["actions"])
        st = r1["state"]
        self.assertIsNone(r1["trade_event"])
        self.assertTrue(any(a["type"] == "answer_callback_query" for a in r1["actions"]))

        # 2. Tap buy:SOL
        r2 = bot_engine.handle_update(
            _cb_update(self.allowed, "buy:SOL", update_id=2),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r2["actions"])
        st = r2["state"]
        self.assertEqual(st["pending_trade"]["symbol"], "SOL")
        self.assertEqual(st["pending_trade"]["side"], "BUY")

        # 3. Type "100 60"
        r3 = bot_engine.handle_update(
            _msg_update(self.allowed, "100 60", update_id=3),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r3["actions"])
        st = r3["state"]
        self.assertEqual(st["pending_trade"]["stage"], "await_confirm")
        self.assertAlmostEqual(st["pending_trade"]["trade"]["qty"], 1.666667, places=5)
        self.assertIn("1.6667 SOL", r3["actions"][0]["text"])

        # 4. Tap confirm:save
        r4 = bot_engine.handle_update(
            _cb_update(self.allowed, "confirm:save", update_id=4),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r4["actions"])
        st = r4["state"]
        self.assertIsNotNone(r4["trade_event"])
        self.assertEqual(r4["trade_event"]["symbol"], "SOL")
        self.assertEqual(r4["trade_event"]["side"], "BUY")
        self.assertAlmostEqual(r4["trade_event"]["qty"], 1.666667, places=5)
        self.assertIsNone(st["pending_trade"])
        self.assertEqual(len(st["trades"]), 1)

        # 5. View /danhmuc
        r5 = bot_engine.handle_update(
            _msg_update(self.allowed, "/danhmuc", update_id=5),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r5["actions"])
        body = r5["actions"][0]["text"]
        self.assertIn("SOL", body)
        self.assertIn("1.6667", body)
        self.assertIn("$60.00", body)

    def test_preset_quick_tap_and_cancel(self):
        st = bot_engine.empty_state()
        r1 = bot_engine.handle_update(
            _cb_update(self.allowed, "buy:NEAR", update_id=1),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        st = r1["state"]
        r2 = bot_engine.handle_update(
            _cb_update(self.allowed, "preset:buy:NEAR:100", update_id=2),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r2["actions"])
        st = r2["state"]
        self.assertEqual(st["pending_trade"]["trade"]["amountUsd"], 100.0)
        self.assertEqual(st["pending_trade"]["trade"]["price"], 2.5)
        self.assertEqual(st["pending_trade"]["trade"]["qty"], 40.0)

        r3 = bot_engine.handle_update(
            _cb_update(self.allowed, "confirm:cancel", update_id=3),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self._check_actions_valid_html(r3["actions"])
        self.assertIsNone(r3["state"]["pending_trade"])
        self.assertIsNone(r3["trade_event"])
        self.assertEqual(len(r3["state"]["trades"]), 0)

    def test_standalone_buy_and_sell_with_realized_pnl_and_loss_fmt(self):
        st = bot_engine.empty_state()
        # Buy 100 USD NEAR @ 2.0 (50 NEAR)
        r1 = bot_engine.handle_update(
            _msg_update(self.allowed, "mua 100$ NEAR 2.0", update_id=1),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        r2 = bot_engine.handle_update(
            _cb_update(self.allowed, "confirm:save", update_id=2),
            r1["state"],
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        st = r2["state"]
        self.assertAlmostEqual(st["holdings"]["NEAR"]["qty"], 50.0, places=5)
        self.assertAlmostEqual(st["holdings"]["NEAR"]["avgEntryUsd"], 2.0, places=5)

        # Sell $20 NEAR @ $1.0 (loss preview must show -$20, NOT "--")
        later = self.now + dt.timedelta(minutes=5)
        r3 = bot_engine.handle_update(
            _msg_update(self.allowed, "bán 20 NEAR 1.0", update_id=3),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=later,
        )
        self._check_actions_valid_html(r3["actions"])
        self.assertIn("-$20.00", r3["actions"][0]["text"])

        r4 = bot_engine.handle_update(
            _cb_update(self.allowed, "confirm:save", update_id=4),
            r3["state"],
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=later,
        )
        st = r4["state"]
        self.assertEqual(r4["trade_event"]["side"], "SELL")
        self.assertAlmostEqual(st["holdings"]["NEAR"]["qty"], 30.0, places=5)
        self.assertAlmostEqual(st["holdings"]["NEAR"]["realizedPnlUsd"], -20.0, places=4)
        self.assertEqual(len(st["trades"]), 2)
        # Newest-first order
        self.assertEqual(st["trades"][0]["side"], "SELL")

    def test_views_and_commands_and_purity(self):
        st = bot_engine.empty_state()
        st_orig = copy.deepcopy(st)

        for text in ("/start", "/help", "💵 Nhập mua", "💸 Nhập bán", "💼 Danh mục", "📊 Báo cáo", "🗺️ Chu kỳ", "/va", "/chotloi", "/huy"):
            with self.subTest(text=text):
                res = bot_engine.handle_update(
                    _msg_update(self.allowed, text),
                    st,
                    self.cfg,
                    self.prices,
                    macro=self.macro,
                    allowed_chat_id=self.allowed,
                    now=self.now,
                    cycle_research=self.cr,
                )
                self._check_actions_valid_html(res["actions"])
                self.assertEqual(st, st_orig, "handle_update must not mutate caller state dict")

        # Charts command emits send_charts action
        rc = bot_engine.handle_update(
            _msg_update(self.allowed, "/bieudo"),
            st,
            self.cfg,
            self.prices,
            allowed_chat_id=self.allowed,
            now=self.now,
        )
        self.assertEqual(rc["actions"][0]["type"], "send_charts")
        self.assertEqual(rc["actions"][0]["chat_id"], self.allowed)

        # Inline views
        for cb in ("view:portfolio", "view:tech", "view:cycle", "view:va", "view:sim", "view:charts"):
            with self.subTest(cb=cb):
                res = bot_engine.handle_update(
                    _cb_update(self.allowed, cb),
                    st,
                    self.cfg,
                    self.prices,
                    macro=self.macro,
                    allowed_chat_id=self.allowed,
                    now=self.now,
                    cycle_research=self.cr,
                )
                self._check_actions_valid_html(res["actions"])

    def test_btc_amount_prompt_avoids_scientific_notation(self):
        txt = bot_engine.format_amount_prompt_message("BTC", "buy", 48180.0)
        self.assertNotIn("e+04", txt)
        self.assertIn("48180", txt)

    def test_json_file_store_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "trades.json"
            store = bot_engine.JsonFileStore(p)
            self.assertEqual(store.load()["trades"], [])
            st = bot_engine.empty_state()
            st["trades"].append({
                "id": "tx-1",
                "timestamp": "2026-12-25T10:00:00+07:00",
                "side": "BUY",
                "symbol": "SOL",
                "amount": 100.0,
                "currency": "USD",
                "amountUsd": 100.0,
                "price": 60.0,
                "qty": 1.666667,
            })
            st["last_update_id"] = 42
            store.save(st)
            loaded = store.load()
            self.assertEqual(loaded["last_update_id"], 42)
            self.assertAlmostEqual(loaded["holdings"]["SOL"]["qty"], 1.666667, places=5)
            # Restrictive permissions check on POSIX
            mode = os.stat(p).st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_cli_stdin_update_dry_run_and_token_scrub(self):
        self.assertEqual(bot_engine._scrub_token("https://api.telegram.org/botSECRET123/send", "SECRET123"), "https://api.telegram.org/bot***/send")
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ)
            env["TRADES_FILE"] = str(Path(td) / "empty.json")
            env["TELEGRAM_CHAT_ID"] = "123456"
            upd = json.dumps(_msg_update(123456, "mua 100$ SOL 60"))
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "bot_engine.py"), "--stdin-update"],
                input=upd,
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertEqual(out["state"]["pending_trade"]["trade"]["symbol"], "SOL")
            self.assertEqual(len(out["actions"]), 1)
            self.assertEqual(out["actions"][0]["type"], "send_message")


if __name__ == "__main__":
    unittest.main()
