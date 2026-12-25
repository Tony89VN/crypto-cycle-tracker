#!/usr/bin/env python3
"""
100% Native Full-Width Telegram Chat Bot Engine for Crypto Cycle Tracker.
Zero third-party dependencies (Python 3.12 stdlib only), reusing helpers from scripts/report.py.

Supports:
  - Natural Vietnamese/English trade parsing (standalone 1-line or conversational coin-first flow)
  - Persistent native bottom ReplyKeyboardMarkup + inline callback_data keyboards (ZERO web_app keys)
  - Pure, testable stateful handler `handle_update(...)` returning action dicts + trade_event
  - Atomic local JSON storage (`JsonFileStore`) outside the public repository
  - CLI runner modes: `--poll` (long-polling), `--once` (cron/test), `--stdin-update` (dry-run smoke test)

Security:
  - Repo is public: NEVER hardcode bot tokens, chat IDs, or private user trades.
  - Strictly gates all updates to `allowed_chat_id` when configured.
  - Scrubs `TELEGRAM_BOT_TOKEN` from all logs/error messages.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import report  # noqa: E402

DEFAULT_SYMBOLS: tuple[str, ...] = (
    "BTC",
    "ETH",
    "SOL",
    "LINK",
    "HYPE",
    "XRP",
    "SUI",
    "NEAR",
    "HBAR",
    "RAY",
    "ZEC",
)

DEFAULT_TRADES_PATH = Path.home() / ".crypto_tracker_trades.json"
DEFAULT_FX_VND_PER_USD = 25500.0
DEFAULT_MARKET_TTL_SEC = 120.0

_BUY_WORDS = {"mua", "buy", "vao", "vào", "gom"}
_SELL_WORDS = {"ban", "bán", "sell", "chot", "chốt", "xa", "xả"}
_PRICE_MARKERS = {"@", "gia", "giá", "price", "ở", "o"}
_IGNORE_WORDS = {"voi", "với", "at", "la", "là", "va", "và", "cho", "ma", "mã", "coin", "token", "gia", "giá", "price", "ở", "o"}
_USD_UNITS = {"$", "usd", "usdt", "usdc", "đô", "do"}
_VND_MULT_UNITS = {"tr", "trieu", "triệu", "m"}
_VND_RAW_UNITS = {"vnd", "vnđ", "đ", "dong", "đồng"}

# Order matters: longer units before shorter ones so "trieu" matches before "tr"
_NUM_WITH_UNIT_RE = re.compile(
    r"^(?P<pre>\$)?(?P<num>\d[\d.,]*)(?P<post>trieu|triệu|tr(?P<tr_frac>\d+)?|usdt|usdc|usd|vnđ|vnd|đ|dong|đồng|\$)?$",
    re.IGNORECASE,
)


def _scrub_token(text: str, token: str) -> str:
    if not token:
        return text
    return text.replace(token, "***")


def _fmt_qty(qty: float) -> str:
    if qty <= 0:
        return "0"
    if qty >= 1:
        return f"{qty:.4f}".rstrip("0").rstrip(".")
    return f"{qty:.6f}".rstrip("0").rstrip(".")


def _normalize_number_str(raw: str, has_vnd_raw_unit: bool = False) -> float | None:
    """Parse numeric strings supporting unambiguous comma decimals and thousands separators."""
    s = raw.strip()
    if not s:
        return None
    if not re.match(r"^\d[\d.,]*$", s):
        return None

    has_comma = "," in s
    has_dot = "." in s

    if has_comma and has_dot:
        # Whichever separator appears last is the decimal separator.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_comma:
        parts = s.split(",")
        if len(parts) > 2 and all(len(p) == 3 for p in parts[1:]):
            s = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3 and (
            has_vnd_raw_unit or (parts[0] != "0" and len(parts[0]) >= 3) or int(parts[0]) >= 100
        ):
            s = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3 and parts[0] != "0" and int(parts[0]) >= 1:
            # e.g., 5,000 or 1,200 in English notation
            s = "".join(parts)
        else:
            s = s.replace(",", ".")
    elif has_dot:
        parts = s.split(".")
        if len(parts) > 2 and all(len(p) == 3 for p in parts[1:]):
            s = "".join(parts)
        elif len(parts) == 2 and len(parts[1]) == 3 and has_vnd_raw_unit:
            # e.g., 5.000vnd -> 5000
            s = "".join(parts)

    try:
        val = float(s)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def parse_trade_text(
    text: str,
    default_symbol: str | None = None,
    default_side: str = "BUY",
    known_symbols: set[str] | None = None,
    fx: float = DEFAULT_FX_VND_PER_USD,
) -> dict[str, Any] | None:
    """
    Parse natural Vietnamese/English buy/sell trade text into a normalized trade dict.

    Returns None when input is incomplete, ambiguous, has an unknown symbol, or invalid numbers.
    Currency rules:
      - "$", "usd", "usdt", "usdc", "đô" -> USD
      - "tr", "triệu", "trieu" -> VND (multiplied by 1_000_000, divided by fx for amountUsd)
      - "vnd", "vnđ", "đ", "đồng" -> VND (divided by fx for amountUsd)
      - Bare number >= 100_000 -> VND; bare number < 100_000 -> USD
    """
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw:
        return None

    fx_val = float(fx) if fx and fx > 0 else DEFAULT_FX_VND_PER_USD
    symbols = {s.upper() for s in (known_symbols if known_symbols is not None else set(DEFAULT_SYMBOLS))}

    side = "SELL" if str(default_side).strip().upper() == "SELL" else "BUY"
    explicit_side = False
    explicit_symbol: str | None = None

    # Normalize command prefix like /mua@bot_name or /ban
    raw = re.sub(r"^/(mua|ban|bán|buy|sell)(?:@\w+)?\b", r"\1", raw, flags=re.IGNORECASE)
    # Separate '@' and '=' and ':' so "$117@2.24" or "giá:2.24" tokenize cleanly
    raw = re.sub(r"([@=:])", r" \1 ", raw)
    # Collapse leading "$ 117" -> "$117", without merging trailing "117$ 2.24"
    raw = re.sub(r"(?<!\d)\$\s+(\d)", r"$\1", raw)
    tokens = [t for t in raw.split() if t]
    if not tokens:
        return None

    # Parsed numeric items: {"value": float, "unit": "USD"|"VND"|"VND_TR"|None, "is_price_hint": bool}
    numbers: list[dict[str, Any]] = []
    next_is_price = False
    i = 0

    while i < len(tokens):
        tok = tokens[i]
        tl = tok.lower()

        if tl in ("=", ":"):
            i += 1
            continue

        if tl in _PRICE_MARKERS:
            next_is_price = True
            i += 1
            continue

        if tl in _BUY_WORDS:
            if explicit_side:
                return None
            side = "BUY"
            explicit_side = True
            next_is_price = False
            i += 1
            continue

        if tl in _SELL_WORDS:
            if explicit_side:
                return None
            side = "SELL"
            explicit_side = True
            next_is_price = False
            i += 1
            continue

        if tl in _IGNORE_WORDS:
            next_is_price = False
            i += 1
            continue

        # Check standalone currency tokens attaching to the previous number
        if tl in _USD_UNITS:
            if numbers and numbers[-1]["unit"] is None:
                numbers[-1]["unit"] = "USD"
            i += 1
            continue
        if tl in _VND_MULT_UNITS:
            if numbers and numbers[-1]["unit"] is None:
                numbers[-1]["unit"] = "VND_TR"
            i += 1
            continue
        if tl in _VND_RAW_UNITS:
            if numbers and numbers[-1]["unit"] is None:
                numbers[-1]["unit"] = "VND"
            i += 1
            continue

        # Check numeric token (optionally with attached currency prefix/suffix)
        m = _NUM_WITH_UNIT_RE.match(tok)
        if m:
            pre = m.group("pre")
            num_str = m.group("num")
            post = (m.group("post") or "").lower()
            tr_frac = m.group("tr_frac")

            unit: str | None = None
            if pre == "$" or post in _USD_UNITS:
                unit = "USD"
            elif post.startswith("tr") and (post in _VND_MULT_UNITS or tr_frac is not None):
                unit = "VND_TR"
            elif post in _VND_RAW_UNITS:
                unit = "VND"

            has_vnd_raw = unit == "VND"
            val = _normalize_number_str(num_str, has_vnd_raw_unit=has_vnd_raw)
            if val is None:
                return None

            # Support shorthand like "3tr5" -> 3.5 triệu = 3_500_000
            if tr_frac is not None:
                val = val + (float(f"0.{tr_frac}"))

            # Peek next token for standalone unit like "117 usd" or "3 triệu" or "5000000 vnd"
            if unit is None and i + 1 < len(tokens):
                nxt = tokens[i + 1].lower()
                if nxt in _USD_UNITS:
                    unit = "USD"
                    i += 1
                elif nxt in _VND_MULT_UNITS and nxt != "m":
                    unit = "VND_TR"
                    i += 1
                elif nxt in _VND_RAW_UNITS:
                    unit = "VND"
                    i += 1

            # Re-parse raw VND integer if next token revealed VND unit (e.g. "5.000.000 vnd" already handled,
            # "5.000 vnd" needs thousands handling)
            if unit == "VND" and not has_vnd_raw:
                reparsed = _normalize_number_str(num_str, has_vnd_raw_unit=True)
                if reparsed is not None:
                    val = reparsed

            numbers.append({"value": val, "unit": unit, "is_price_hint": next_is_price})
            next_is_price = False
            i += 1
            continue

        # Alphabetic token -> must be a known crypto symbol (reject unknown tickers)
        upper = tok.upper().strip(".,;!?")
        if upper in symbols:
            if explicit_symbol is not None and explicit_symbol != upper:
                return None  # ambiguous multiple symbols
            explicit_symbol = upper
            next_is_price = False
            i += 1
            continue

        # Unknown word/symbol -> reject
        return None

    symbol = explicit_symbol or (default_symbol.upper() if default_symbol else None)
    if not symbol or symbol not in symbols:
        return None

    if len(numbers) != 2:
        return None

    first, second = numbers[0], numbers[1]
    if first["is_price_hint"] and not second["is_price_hint"]:
        price_tok, amt_tok = first, second
    else:
        amt_tok, price_tok = first, second

    raw_amt = float(amt_tok["value"])
    raw_unit = amt_tok["unit"]
    price = float(price_tok["value"])

    if raw_unit == "VND_TR":
        currency = "VND"
        amount = raw_amt * 1_000_000.0
    elif raw_unit == "VND":
        currency = "VND"
        amount = raw_amt
    elif raw_unit == "USD":
        currency = "USD"
        amount = raw_amt
    else:
        if raw_amt >= 100_000.0:
            currency = "VND"
            amount = raw_amt
        else:
            currency = "USD"
            amount = raw_amt

    if not (math.isfinite(amount) and math.isfinite(price)) or amount <= 0 or price <= 0:
        return None

    amount_usd = (amount / fx_val) if currency == "VND" else amount
    qty = amount_usd / price
    if not (math.isfinite(amount_usd) and math.isfinite(qty)) or amount_usd <= 0 or qty <= 0:
        return None

    return {
        "side": side,
        "symbol": symbol,
        "amount": round(amount, 6),
        "currency": currency,
        "amountUsd": round(amount_usd, 6),
        "price": round(price, 8),
        "qty": round(qty, 6),
    }


def _cfg_symbols(cfg: dict[str, Any] | None) -> list[str]:
    if cfg and isinstance(cfg.get("assets"), list) and cfg["assets"]:
        return [str(a["symbol"]).upper() for a in cfg["assets"] if a.get("symbol")]
    return list(DEFAULT_SYMBOLS)


def _cfg_asset(cfg: dict[str, Any] | None, sym: str) -> dict[str, Any] | None:
    if not cfg:
        return None
    u = sym.upper()
    for a in cfg.get("assets", []):
        if str(a.get("symbol", "")).upper() == u:
            return a
    return None


def _cfg_fx(cfg: dict[str, Any] | None) -> float:
    try:
        fx = float(((cfg or {}).get("meta") or {}).get("fxVndPerUsd", DEFAULT_FX_VND_PER_USD))
        return fx if fx > 0 else DEFAULT_FX_VND_PER_USD
    except (TypeError, ValueError):
        return DEFAULT_FX_VND_PER_USD


def _cfg_capital_vnd(cfg: dict[str, Any] | None) -> float:
    try:
        cap = float(((cfg or {}).get("meta") or {}).get("defaultCapitalVnd", 500_000_000))
        return cap if cap > 0 else 500_000_000.0
    except (TypeError, ValueError):
        return 500_000_000.0


def _cfg_mode(cfg: dict[str, Any] | None) -> str:
    return str(((cfg or {}).get("meta") or {}).get("mode", "4060"))


def _tranche_preset_usd(cfg: dict[str, Any] | None, sym: str, tranche_id: int) -> int:
    """Compute target USD amount for a coin at a specific VA tranche (fallback to tranche pct of 10%)."""
    cap_vnd = _cfg_capital_vnd(cfg)
    fx = _cfg_fx(cfg)
    cap_usd = cap_vnd / fx
    mode = _cfg_mode(cfg)
    asset = _cfg_asset(cfg, sym)
    weight_pct = 0.0
    if asset:
        weight_pct = float(asset.get("weight4060" if mode == "4060" else "weight9Alt") or 0.0)
    if weight_pct <= 0:
        weight_pct = 10.0

    tranche_pct = 15.0 if tranche_id == 1 else 20.0
    if cfg and isinstance(cfg.get("tranches"), list):
        t = next((x for x in cfg["tranches"] if int(x.get("id", 0)) == tranche_id), None)
        if t and t.get("pct"):
            tranche_pct = float(t["pct"])

    usd = cap_usd * (weight_pct / 100.0) * (tranche_pct / 100.0)
    return max(10, int(round(usd)))


# ---------------------------------------------------------------------------
# Native Telegram Keyboards (ZERO web_app keys, callback_data <= 64 bytes)
# ---------------------------------------------------------------------------

def build_main_reply_keyboard() -> dict[str, Any]:
    """Persistent native bottom ReplyKeyboardMarkup."""
    return {
        "keyboard": [
            [{"text": "💵 Nhập mua"}, {"text": "💸 Nhập bán"}, {"text": "💼 Danh mục"}],
            [{"text": "📊 Báo cáo"}, {"text": "📈 Biểu đồ"}, {"text": "🗺️ Chu kỳ"}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def build_coin_picker_keyboard(
    side: str = "buy",
    known_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """Inline coin picker grid (4 + 4 + 3 for 11 coins) plus cancel row."""
    side_norm = "sell" if str(side).strip().lower() == "sell" else "buy"
    syms = [str(s).upper() for s in (known_symbols if known_symbols is not None else list(DEFAULT_SYMBOLS))]
    rows: list[list[dict[str, str]]] = []
    for i in range(0, len(syms), 4):
        chunk = syms[i : i + 4]
        rows.append([{"text": sym, "callback_data": f"{side_norm}:{sym}"} for sym in chunk])
    rows.append([{"text": "❌ Hủy", "callback_data": "cancel:flow"}])
    return {"inline_keyboard": rows}


def build_amount_prompt_keyboard(
    sym: str,
    side: str = "buy",
    live_price: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Quick-tap USD amount presets, tranche presets, Binance Spot URL, and cancel."""
    sym_u = sym.strip().upper()
    side_norm = "sell" if str(side).strip().lower() == "sell" else "buy"
    t1_usd = _tranche_preset_usd(cfg, sym_u, 1)
    t2_usd = _tranche_preset_usd(cfg, sym_u, 2)
    ex_url = (
        report.get_exchange_spot_url(cfg, sym_u)
        if cfg
        else f"https://app.binance.com/vi/trade/{sym_u}_USDT?type=spot"
    )
    rows: list[list[dict[str, str]]] = [
        [
            {"text": "$50", "callback_data": f"preset:{side_norm}:{sym_u}:50"},
            {"text": "$100", "callback_data": f"preset:{side_norm}:{sym_u}:100"},
            {"text": "$200", "callback_data": f"preset:{side_norm}:{sym_u}:200"},
        ],
        [
            {"text": f"Đợt 1 (15% · ${t1_usd})", "callback_data": f"preset:{side_norm}:{sym_u}:{t1_usd}"},
            {"text": f"Đợt 2 (20% · ${t2_usd})", "callback_data": f"preset:{side_norm}:{sym_u}:{t2_usd}"},
        ],
        [
            {"text": f"🟢 Binance {sym_u}", "url": ex_url},
            {"text": "❌ Hủy", "callback_data": "cancel:flow"},
        ],
    ]
    return {"inline_keyboard": rows}


def build_confirm_trade_keyboard() -> dict[str, Any]:
    """Confirm / Cancel inline keyboard for pending parsed trade."""
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Xác nhận lưu", "callback_data": "confirm:save"},
                {"text": "❌ Hủy", "callback_data": "confirm:cancel"},
            ]
        ]
    }


def build_nav_inline_keyboard() -> dict[str, Any]:
    """Compact native inline navigation grid (zero web_app keys)."""
    return {
        "inline_keyboard": [
            [
                {"text": "💵 Nhập mua", "callback_data": "menu:buy"},
                {"text": "💸 Nhập bán", "callback_data": "menu:sell"},
                {"text": "💼 Danh mục", "callback_data": "view:portfolio"},
            ],
            [
                {"text": "📊 Kỹ thuật", "callback_data": "view:tech"},
                {"text": "🗺️ Chu kỳ", "callback_data": "view:cycle"},
                {"text": "📈 Biểu đồ", "callback_data": "view:charts"},
            ],
            [
                {"text": "🎯 5 Đợt VA", "callback_data": "view:va"},
                {"text": "📈 Chốt lời", "callback_data": "view:sim"},
            ],
        ]
    }


# ---------------------------------------------------------------------------
# State & Holdings Helpers
# ---------------------------------------------------------------------------

def empty_state() -> dict[str, Any]:
    return {
        "trades": [],
        "holdings": {},
        "pending_trade": None,
        "last_update_id": 0,
    }


def compute_holdings_from_trades(trades: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Replay trades chronologically to compute per-coin qty, avgEntryUsd, costUsd, realizedPnlUsd."""
    # Trades are stored newest-first; sort chronologically oldest-first.
    indexed = list(enumerate(trades))
    indexed.sort(key=lambda pair: (str(pair[1].get("timestamp", "")), -pair[0]))

    holdings: dict[str, dict[str, float]] = {}
    for _, t in indexed:
        sym = str(t.get("symbol", "")).upper()
        if not sym:
            continue
        side = str(t.get("side", "BUY")).upper()
        qty = float(t.get("qty") or 0.0)
        price = float(t.get("price") or 0.0)
        amt_usd = float(t.get("amountUsd") or (qty * price))
        if qty <= 0 or price <= 0:
            continue

        pos = holdings.setdefault(
            sym, {"qty": 0.0, "avgEntryUsd": 0.0, "costUsd": 0.0, "realizedPnlUsd": 0.0}
        )
        if side == "BUY":
            pos["qty"] += qty
            pos["costUsd"] += amt_usd
            pos["avgEntryUsd"] = (pos["costUsd"] / pos["qty"]) if pos["qty"] > 0 else 0.0
        elif side == "SELL":
            if pos["qty"] > 0:
                sold_qty = min(qty, pos["qty"])
                cost_basis = sold_qty * pos["avgEntryUsd"]
                pos["realizedPnlUsd"] += (sold_qty * price) - cost_basis
                pos["qty"] = max(0.0, pos["qty"] - qty)
                if pos["qty"] <= 1e-10:
                    pos["qty"] = 0.0
                    pos["costUsd"] = 0.0
                    pos["avgEntryUsd"] = 0.0
                else:
                    pos["costUsd"] = pos["qty"] * pos["avgEntryUsd"]

    # Round cleanly for storage and readability
    out: dict[str, dict[str, float]] = {}
    for sym, pos in holdings.items():
        out[sym] = {
            "qty": round(pos["qty"], 6),
            "avgEntryUsd": round(pos["avgEntryUsd"], 8),
            "costUsd": round(pos["costUsd"], 4),
            "realizedPnlUsd": round(pos["realizedPnlUsd"], 4),
        }
    return out


def cfg_with_holdings(cfg: dict[str, Any], holdings: dict[str, dict[str, float]]) -> dict[str, Any]:
    """Return a copy of cfg with holdingQty/avgEntryUsd hydrated from bot state holdings."""
    cloned = copy.deepcopy(cfg)
    for asset in cloned.get("assets", []):
        sym = str(asset.get("symbol", "")).upper()
        if sym in holdings:
            asset["holdingQty"] = float(holdings[sym].get("qty") or 0.0)
            asset["avgEntryUsd"] = float(holdings[sym].get("avgEntryUsd") or 0.0)
    return cloned


def _project_trade(
    trade: dict[str, Any],
    holdings: dict[str, dict[str, float]],
) -> dict[str, float]:
    """Compute projected post-trade qty, avgEntryUsd, and estimated realized PnL."""
    sym = trade["symbol"]
    cur = holdings.get(sym) or {"qty": 0.0, "avgEntryUsd": 0.0, "costUsd": 0.0, "realizedPnlUsd": 0.0}
    old_qty = float(cur.get("qty") or 0.0)
    old_avg = float(cur.get("avgEntryUsd") or 0.0)
    old_cost = old_qty * old_avg
    t_qty = float(trade["qty"])
    t_usd = float(trade["amountUsd"])
    t_price = float(trade["price"])

    if trade["side"] == "BUY":
        new_qty = old_qty + t_qty
        new_cost = old_cost + t_usd
        new_avg = (new_cost / new_qty) if new_qty > 0 else 0.0
        return {
            "oldQty": old_qty,
            "oldAvg": old_avg,
            "newQty": new_qty,
            "newAvg": new_avg,
            "realizedDeltaUsd": 0.0,
            "oversold": 0.0,
        }

    # SELL
    oversold = 1.0 if t_qty > old_qty + 1e-9 else 0.0
    sold_qty = min(t_qty, old_qty)
    delta_pnl = (sold_qty * t_price) - (sold_qty * old_avg) if sold_qty > 0 else 0.0
    new_qty = max(0.0, old_qty - t_qty)
    new_avg = old_avg if new_qty > 1e-10 else 0.0
    return {
        "oldQty": old_qty,
        "oldAvg": old_avg,
        "newQty": new_qty,
        "newAvg": new_avg,
        "realizedDeltaUsd": delta_pnl,
        "oversold": oversold,
    }


def _live_price_for(sym: str, prices: dict[str, dict[str, Any]], cfg: dict[str, Any]) -> float | None:
    sym_u = sym.upper()
    raw = (prices.get(sym_u) or {}).get("price")
    if raw is not None and float(raw) > 0:
        return float(raw)
    asset = _cfg_asset(cfg, sym_u)
    if asset and asset.get("refPriceUsd"):
        ref = float(asset["refPriceUsd"])
        return ref if ref > 0 else None
    return None


# ---------------------------------------------------------------------------
# Message Formatters (100% Telegram-safe HTML)
# ---------------------------------------------------------------------------

def format_welcome_message() -> str:
    return "\n".join([
        "<b>🤖 CRYPTO CYCLE TRACKER — CHAT NATIVE</b>",
        "<i>Theo dõi 11 mã &amp; ghi lệnh mua/bán trực tiếp trong khung chat (rộng toàn màn hình).</i>",
        "",
        "<b>⚡ Nhập nhanh 1 dòng bất kỳ lúc nào:</b>",
        "• <code>mua 100$ SOL 60</code>",
        "• <code>mua 5tr NEAR 2.24</code>",
        "• <code>bán 20 NEAR 5.5</code>",
        "",
        "<b>📋 Hoặc dùng bàn phím bên dưới:</b>",
        "• <b>💵 Nhập mua / 💸 Nhập bán</b> — chọn coin, chạm preset hoặc gõ <code>số$ giá</code>",
        "• <b>💼 Danh mục</b> — vị thế, giá vốn TB, lãi/lỗ VND &amp; USD",
        "• <b>📊 Báo cáo</b> — tín hiệu đèn 1D/4H mới nhất",
        "• <b>📈 Biểu đồ</b> — ảnh tổng quan + các mã đèn xanh",
        "• <b>🗺️ Chu kỳ</b> — xếp hạng tiềm năng bật tăng 2027–2029",
        "",
        "<i>Lệnh nhanh: /nhap · /danhmuc · /baocao · /bieudo · /chuky · /va · /chotloi · /huy</i>",
    ])


def format_coin_picker_message(side: str) -> str:
    if side == "sell":
        return "\n".join([
            "<b>💸 CHỌN COIN MUỐN BÁN</b>",
            "<i>Chọn 1 mã bên dưới hoặc gõ thẳng: <code>bán 20 NEAR 5.5</code></i>",
        ])
    return "\n".join([
        "<b>💵 CHỌN COIN MUỐN MUA</b>",
        "<i>Chọn 1 mã bên dưới hoặc gõ thẳng: <code>mua 100$ SOL 60</code></i>",
    ])


def _fmt_example_price(price: float | None) -> str:
    if not price or price <= 0:
        return "2.24"
    if price >= 1000:
        return f"{price:.0f}"
    if price >= 10:
        return f"{price:.2f}".rstrip("0").rstrip(".")
    if price >= 1:
        return f"{price:.2f}"
    return f"{price:.4f}".rstrip("0").rstrip(".")


def format_amount_prompt_message(sym: str, side: str, live_price: float | None) -> str:
    side_lbl = "BÁN" if side == "sell" else "MUA"
    icon = "💸" if side == "sell" else "💵"
    px_txt = f"<code>{report.fmt_usd(live_price)}</code>" if live_price else "<code>--</code>"
    ex_px = _fmt_example_price(live_price)
    return "\n".join([
        f"<b>{icon} NHẬP LỆNH {side_lbl} — {report.esc_html(sym)}</b>",
        f"• Giá thị trường hiện tại: {px_txt}",
        "",
        f"Gõ <b><code>số$ giá_{'bán' if side == 'sell' else 'mua'}</code></b> (VD: <code>117 {report.esc_html(ex_px)}</code>, <code>5tr {report.esc_html(ex_px)}</code>, <code>$100 @ {report.esc_html(ex_px)}</code>)",
        "<i>Hoặc chạm nhanh preset USD / Đợt VA bên dưới (lấy giá live):</i>",
    ])


def _fmt_signed_usd(val: float) -> str:
    sign = "+" if val >= 0 else "-"
    return f"{sign}{report.fmt_usd(abs(val))}"


def _fmt_signed_vnd_trieu(val: float) -> str:
    sign = "+" if val >= 0 else "-"
    return f"{sign}{report.fmt_vnd_trieu(abs(val))}"


def format_trade_confirm_message(
    trade: dict[str, Any],
    holdings: dict[str, dict[str, float]],
    fx: float,
) -> str:
    side = trade["side"]
    sym = trade["symbol"]
    amt_usd = float(trade["amountUsd"])
    amt_vnd = amt_usd * fx
    price = float(trade["price"])
    qty = float(trade["qty"])
    proj = _project_trade(trade, holdings)

    header = "🟢 XÁC NHẬN LỆNH MUA" if side == "BUY" else "🔴 XÁC NHẬN LỆNH BÁN"
    lines = [
        f"<b>{header} — {report.esc_html(sym)}</b>",
        f"• Số tiền: <b>{report.fmt_usd(amt_usd)}</b> (<code>{report.fmt_vnd_trieu(amt_vnd)}</code>)",
        f"• Giá {'mua' if side == 'BUY' else 'bán'}: <code>{report.fmt_usd(price)}</code>",
        f"• Khối lượng: <b>{_fmt_qty(qty)} {report.esc_html(sym)}</b>",
        "",
        "<b>📌 Sau giao dịch:</b>",
    ]
    if proj["oldQty"] > 0:
        lines.append(
            f"• Trước đó: <code>{_fmt_qty(proj['oldQty'])}</code> @ <code>{report.fmt_usd(proj['oldAvg'])}</code>"
        )
    lines.append(
        f"• Mới: <b>{_fmt_qty(proj['newQty'])} {report.esc_html(sym)}</b> @ <code>{report.fmt_usd(proj['newAvg'])}</code>"
    )
    if side == "SELL" and proj["oldQty"] > 0:
        lines.append(f"• Lãi/lỗ ước tính: <b>{_fmt_signed_usd(proj['realizedDeltaUsd'])}</b>")
    if side == "SELL" and proj["oversold"] > 0:
        lines.append("<i>⚠️ Khối lượng bán vượt số đang giữ — số dư còn lại sẽ đưa về 0.</i>")
    lines.append("")
    lines.append("<i>Bấm <b>✅ Xác nhận lưu</b> để ghi vào danh mục hoặc <b>❌ Hủy</b>.</i>")
    return "\n".join(lines)


def format_portfolio_message(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    holdings: dict[str, dict[str, float]],
    trades: list[dict[str, Any]] | None = None,
) -> str:
    fx = _cfg_fx(cfg)
    cap_vnd = _cfg_capital_vnd(cfg)
    cap_usd = cap_vnd / fx
    cfg_eff = cfg_with_holdings(cfg, holdings)
    port = report.compute_portfolio_status(cfg_eff, prices)

    cost_usd = float(port["totalCostUsd"])
    val_usd = float(port["totalValUsd"])
    cost_vnd = float(port["totalCostVnd"])
    val_vnd = float(port["totalValVnd"])
    pnl_usd = val_usd - cost_usd
    pnl_vnd = float(port["pnlVnd"])
    pnl_pct = float(port["pnlPct"])
    rem_vnd = cap_vnd - cost_vnd
    rem_usd = cap_usd - cost_usd
    deployed_pct = (cost_vnd / cap_vnd * 100.0) if cap_vnd > 0 else 0.0

    rem_vnd_txt = report.fmt_vnd_trieu(rem_vnd) if rem_vnd >= 0 else _fmt_signed_vnd_trieu(rem_vnd)
    rem_usd_txt = report.fmt_usd(rem_usd) if rem_usd >= 0 else _fmt_signed_usd(rem_usd)

    lines = [
        "<b>💼 DANH MỤC THỰC TẾ</b>",
        f"• Vốn kế hoạch: <b>{report.fmt_vnd_trieu(cap_vnd)}</b> (<code>{report.fmt_usd(cap_usd)}</code>)",
        f"• Đã giải ngân: <b>{report.fmt_vnd_trieu(cost_vnd)}</b> (<code>{report.fmt_usd(cost_usd)}</code> · {deployed_pct:.1f}%)",
        f"• Tiền mặt còn lại: <b>{rem_vnd_txt}</b> (<code>{rem_usd_txt}</code>)",
    ]

    if port["hasHoldings"]:
        pnl_sign = "+" if pnl_usd >= 0 else "-"
        lines.extend([
            f"• Giá trị hiện tại: <b>{report.fmt_vnd_trieu(val_vnd)}</b> (<code>{report.fmt_usd(val_usd)}</code>)",
            f"• Lãi/Lỗ: <b>{pnl_sign}{report.fmt_usd(abs(pnl_usd))}</b> ({pnl_sign}{report.fmt_vnd_trieu(abs(pnl_vnd))} · <b>{report.fmt_pct(pnl_pct)}</b>)",
            "",
            "<b>📊 Chi tiết từng mã:</b>",
        ])
        for pos in port["heldPositions"]:
            sym = pos["symbol"]
            p_usd = pos["valUsd"] - pos["costUsd"]
            p_vnd = pos["valVnd"] - pos["costVnd"]
            ps = "+" if p_usd >= 0 else "-"
            lines.append(
                f"• <b>{report.esc_html(sym)}</b>: <code>{_fmt_qty(pos['qty'])}</code> @ <code>{report.fmt_usd(pos['avgEntryUsd'])}</code> → <code>{report.fmt_usd(pos['price'])}</code>\n"
                f"  Giá trị <code>{report.fmt_usd(pos['valUsd'])}</code> · {ps}{report.fmt_usd(abs(p_usd))} ({ps}{report.fmt_vnd_trieu(abs(p_vnd))} · <b>{report.fmt_pct(pos['pnlPct'])}</b>)"
            )
        if port["tpAlerts"]:
            lines.append("")
            lines.extend(port["tpAlerts"])
        if port["rebalanceAlerts"]:
            lines.append("")
            lines.extend(port["rebalanceAlerts"])
    else:
        lines.extend([
            "",
            "<i>Chưa có vị thế nào. Chạm <b>💵 Nhập mua</b> hoặc gõ <code>mua 100$ SOL 60</code> để ghi lệnh đầu tiên.</i>",
        ])

    realized_total = sum(float(h.get("realizedPnlUsd") or 0.0) for h in holdings.values())
    if abs(realized_total) > 0.01:
        rs = "+" if realized_total >= 0 else "-"
        lines.append(f"\n• Lãi/lỗ đã chốt: <b>{rs}{report.fmt_usd(abs(realized_total))}</b>")

    if trades:
        lines.append(f"\n<i>Tổng số lệnh đã ghi: {len(trades)}</i>")
    return "\n".join(lines)


def format_cycle_message(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None = None,
) -> str:
    cr = report.load_cycle_research() if cycle_research is None else cycle_research
    metrics = report.compute_cycle_metrics(cfg, prices, cr)
    p40 = metrics["portfolio"]["4060"]
    p9 = metrics["portfolio"]["9Alt"]

    tier_order = [
        ("core", "● MỎ NEO CORE"),
        ("large", "■ LARGE-CAP TĂNG TRƯỞNG"),
        ("beta", "◆ MID-CAP BẬT MẠNH"),
        ("watch", "▲ NÓNG / RỦI RO ĐẶC BIỆT"),
    ]
    lines = [
        "<b>🗺️ XẾP HẠNG TIỀM NĂNG CHU KỲ (2027–2029)</b>",
        "<i>Bội số tính theo giá live · CS = Cơ sở · LQ = Lạc quan</i>",
    ]
    for tid, title in tier_order:
        t_coins = [c for c in metrics["coins"].values() if c["tier"] == tid]
        if not t_coins:
            continue
        t_coins.sort(key=lambda x: (-(x["spotMults"]["base"] or 0.0), -x["reboundScore"]))
        lines.append(f"\n<b>{title}</b>")
        for c in t_coins:
            sym = c["symbol"]
            ze = c["zoneEval"].get("emoji", "🟡")
            cs = report.fmt_mult_short(c["spotMults"]["base"])
            lq = report.fmt_mult_short(c["spotMults"]["bull"])
            bar = report.make_upside_bar(c["spotMults"]["base"])
            lines.append(
                f"{ze} <b>{report.esc_html(sym)}</b> <code>{report.fmt_usd(c['livePrice'])}</code> · {bar} CS <b>{cs}</b> / LQ <b>{lq}</b>"
            )

    lines.extend([
        "",
        "<b>📦 Kỳ vọng toàn danh mục (Spot → Gom 5Đ):</b>",
        f"• 40/60: <b>{report.fmt_mult_1d(p40['spotBase'])}</b> → <b>{report.fmt_mult_1d(p40['blendedBase'])}</b> (LQ: {report.fmt_mult_1d(p40['blendedBull'])})",
        f"• 9-Alt: <b>{report.fmt_mult_1d(p9['spotBase'])}</b> → <b>{report.fmt_mult_1d(p9['blendedBase'])}</b> (LQ: {report.fmt_mult_1d(p9['blendedBull'])})",
    ])
    return "\n".join(lines)


def format_va_message(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
) -> str:
    fx = _cfg_fx(cfg)
    cap_vnd = _cfg_capital_vnd(cfg)
    cap_usd = cap_vnd / fx
    btc_p = _live_price_for("BTC", prices, cfg) or 0.0
    active = report.get_active_btc_tranche(btc_p, cfg.get("tranches", []))

    lines = [
        "<b>🎯 KẾ HOẠCH GIẢI NGÂN 5 ĐỢT VA (2026–2028)</b>",
        f"• BTC hiện tại: <code>{report.fmt_usd(btc_p)}</code>",
        f"• Trạng thái: <b>{report.esc_html(active)}</b>",
        f"• Tổng vốn: <b>{report.fmt_vnd_trieu(cap_vnd)}</b> (<code>{report.fmt_usd(cap_usd)}</code>)",
        "",
    ]
    for t in cfg.get("tranches", []):
        pct = float(t.get("pct") or 0.0)
        b_vnd = cap_vnd * pct / 100.0
        b_usd = cap_usd * pct / 100.0
        bmin, bmax = t.get("btcMin"), t.get("btcMax")
        if bmin is not None and bmax is not None:
            zone = f"BTC ${bmin:,.0f}–${bmax:,.0f}"
            is_act = bmin <= btc_p <= bmax
        else:
            zone = "Fallback 30/09/2027"
            is_act = False
        marker = "▶" if is_act else "•"
        lines.append(
            f"{marker} <b>{report.esc_html(t['name'])}</b> ({pct:.0f}%)\n"
            f"  {report.esc_html(zone)} · <b>{report.fmt_vnd_trieu(b_vnd)}</b> (<code>{report.fmt_usd(b_usd)}</code>)\n"
            f"  <i>{report.esc_html(t.get('note', ''))}</i>"
        )
    return "\n".join(lines)


def format_sim_message(cfg: dict[str, Any]) -> str:
    mode = _cfg_mode(cfg)
    core_asset = _cfg_asset(cfg, "BTC") or {"tpMultiples": [2, 3, 4, 5.5, 7], "tpSellPcts": [15, 25, 30, 20, 10]}
    alt_asset = _cfg_asset(cfg, "SOL") or {"tpMultiples": [2, 4, 7, 12, 18], "tpSellPcts": [25, 25, 20, 20, 10]}

    def _ladder_lines(title: str, mults: list[Any], sells: list[Any]) -> list[str]:
        out = [f"<b>{title}</b>"]
        for idx, (m, s) in enumerate(zip(mults, sells), start=1):
            out.append(f"  Nấc {idx}: đạt <b>{m}x</b> → chốt <b>{s}%</b> vị thế")
        return out

    lines = [
        "<b>📈 THANG CHỐT LỜI 5 BẬC (2028–2029)</b>",
        f"<i>Chế độ {'40/60 Chuẩn' if mode == '4060' else '100% 9 Altcoin'} · Trailing stop 70% khi BTC tuần gãy EMA21</i>",
        "",
    ]
    lines.extend(_ladder_lines("● Core (BTC, ETH):", core_asset["tpMultiples"], core_asset["tpSellPcts"]))
    lines.append("")
    lines.extend(_ladder_lines("◆ Altcoin (SOL, LINK, NEAR, ...):", alt_asset["tpMultiples"], alt_asset["tpSellPcts"]))
    lines.append("")
    lines.append("<i>Chốt kỷ luật theo nấc giúp bảo toàn lợi nhuận thay vì đoán đỉnh tuyệt đối.</i>")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Pure Stateful Update Handler
# ---------------------------------------------------------------------------

def _extract_chat_and_message(update: dict[str, Any]) -> tuple[str | None, str, dict[str, Any] | None]:
    if "callback_query" in update and isinstance(update["callback_query"], dict):
        cq = update["callback_query"]
        msg = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is None:
            chat_id = (cq.get("from") or {}).get("id")
        return (str(chat_id) if chat_id is not None else None), "callback_query", cq

    if "message" in update and isinstance(update["message"], dict):
        msg = update["message"]
        chat_id = (msg.get("chat") or {}).get("id")
        return (str(chat_id) if chat_id is not None else None), "message", msg

    if "edited_message" in update and isinstance(update["edited_message"], dict):
        emsg = update["edited_message"]
        chat_id = (emsg.get("chat") or {}).get("id")
        return (str(chat_id) if chat_id is not None else None), "message", emsg

    return None, "unknown", None


def _send_or_edit(
    actions: list[dict[str, Any]],
    chat_id: str,
    text: str,
    reply_markup: dict[str, Any] | None,
    message_id: int | None = None,
) -> None:
    if message_id is not None:
        actions.append({
            "type": "edit_message_text",
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": reply_markup,
        })
    else:
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": reply_markup,
        })


def _handle_view(
    view_name: str,
    chat_id: str,
    actions: list[dict[str, Any]],
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any] | None,
    state: dict[str, Any],
    now: dt.datetime,
    cycle_research: dict[str, Any] | None = None,
    edit_message_id: int | None = None,
) -> None:
    holdings = state.get("holdings") or {}
    if view_name == "portfolio":
        txt = format_portfolio_message(cfg, prices, holdings, state.get("trades") or [])
        _send_or_edit(actions, chat_id, txt, build_nav_inline_keyboard(), edit_message_id)
    elif view_name == "tech":
        cfg_eff = cfg_with_holdings(cfg, holdings)
        txt = report.build_report("daily", cfg_eff, prices, macro or {}, now=now, cycle_research=cycle_research)
        # Always send fresh message for long multi-chunk daily reports
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": txt,
            "parse_mode": "HTML",
            "reply_markup": build_nav_inline_keyboard(),
        })
    elif view_name == "cycle":
        txt = format_cycle_message(cfg, prices, cycle_research=cycle_research)
        _send_or_edit(actions, chat_id, txt, build_nav_inline_keyboard(), edit_message_id)
    elif view_name == "va":
        txt = format_va_message(cfg, prices)
        _send_or_edit(actions, chat_id, txt, build_nav_inline_keyboard(), edit_message_id)
    elif view_name == "sim":
        txt = format_sim_message(cfg)
        _send_or_edit(actions, chat_id, txt, build_nav_inline_keyboard(), edit_message_id)
    elif view_name == "charts":
        actions.append({
            "type": "send_charts",
            "chat_id": chat_id,
            "report_type": "daily",
        })


def handle_update(
    update: dict[str, Any],
    state: dict[str, Any],
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any] | None = None,
    allowed_chat_id: str | None = None,
    now: dt.datetime | None = None,
    cycle_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Pure, network-free Telegram update handler.

    Returns:
        {
            "state": updated_state,
            "actions": [action_dict, ...],
            "trade_event": saved_trade_or_none,
            "unauthorized": bool (only True when blocked by allowed_chat_id),
        }
    """
    next_state = copy.deepcopy(state) if isinstance(state, dict) else empty_state()
    next_state.setdefault("trades", [])
    next_state.setdefault("holdings", {})
    next_state.setdefault("pending_trade", None)
    next_state.setdefault("last_update_id", 0)

    if isinstance(update, dict) and isinstance(update.get("update_id"), int):
        if update["update_id"] >= int(next_state.get("last_update_id") or 0):
            next_state["last_update_id"] = update["update_id"]

    actions: list[dict[str, Any]] = []
    trade_event: dict[str, Any] | None = None
    now_dt = now or dt.datetime.now(report.ICT)

    chat_id, kind, obj = _extract_chat_and_message(update or {})

    # Strict chat authorization check
    if allowed_chat_id is not None and str(allowed_chat_id).strip():
        if chat_id is None or str(chat_id) != str(allowed_chat_id).strip():
            return {
                "state": next_state,
                "actions": [],
                "trade_event": None,
                "unauthorized": True,
            }

    if chat_id is None or obj is None or kind == "unknown":
        return {"state": next_state, "actions": [], "trade_event": None}

    symbols = _cfg_symbols(cfg)
    symbols_set = set(symbols)
    fx = _cfg_fx(cfg)

    # --- Callback Query Handling ---
    if kind == "callback_query":
        cq_id = str(obj.get("id", ""))
        data = str(obj.get("data") or "").strip()
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        msg_id = msg.get("message_id") if isinstance(msg.get("message_id"), int) else None

        def ack(text: str = "") -> None:
            if cq_id:
                actions.append({
                    "type": "answer_callback_query",
                    "callback_query_id": cq_id,
                    "text": text[:180],
                })

        if data in ("cancel:flow", "confirm:cancel"):
            next_state["pending_trade"] = None
            ack("Đã hủy")
            _send_or_edit(
                actions,
                chat_id,
                "❌ <i>Đã hủy thao tác đang nhập.</i>",
                None,
                msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": None}

        if data in ("menu:buy", "menu:sell"):
            side = "sell" if data == "menu:sell" else "buy"
            next_state["pending_trade"] = None
            ack()
            _send_or_edit(
                actions,
                chat_id,
                format_coin_picker_message(side),
                build_coin_picker_keyboard(side, symbols),
                msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": None}

        if data.startswith("buy:") or data.startswith("sell:"):
            side_low, sym_raw = data.split(":", 1)
            sym = sym_raw.upper()
            if sym not in symbols_set:
                ack("Mã không hợp lệ")
                return {"state": next_state, "actions": actions, "trade_event": None}
            live_p = _live_price_for(sym, prices, cfg)
            next_state["pending_trade"] = {
                "stage": "await_amount",
                "symbol": sym,
                "side": side_low.upper(),
                "live_price": live_p,
            }
            ack(f"Chọn {sym}")
            _send_or_edit(
                actions,
                chat_id,
                format_amount_prompt_message(sym, side_low, live_p),
                build_amount_prompt_keyboard(sym, side_low, live_p, cfg=cfg),
                msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": None}

        if data.startswith("preset:"):
            parts = data.split(":")
            if len(parts) != 4:
                ack("Preset không hợp lệ")
                return {"state": next_state, "actions": actions, "trade_event": None}
            _, side_low, sym_raw, usd_str = parts
            sym = sym_raw.upper()
            side_up = "SELL" if side_low.lower() == "sell" else "BUY"
            try:
                usd_val = float(usd_str)
            except ValueError:
                ack("Số tiền lỗi")
                return {"state": next_state, "actions": actions, "trade_event": None}
            pending = next_state.get("pending_trade") or {}
            live_p = _live_price_for(sym, prices, cfg) or pending.get("live_price")
            if sym not in symbols_set or usd_val <= 0 or not live_p or float(live_p) <= 0:
                ack("Thiếu giá thị trường")
                return {"state": next_state, "actions": actions, "trade_event": None}
            price = float(live_p)
            parsed = {
                "side": side_up,
                "symbol": sym,
                "amount": round(usd_val, 6),
                "currency": "USD",
                "amountUsd": round(usd_val, 6),
                "price": round(price, 8),
                "qty": round(usd_val / price, 6),
            }
            next_state["pending_trade"] = {
                "stage": "await_confirm",
                "symbol": sym,
                "side": side_up,
                "live_price": price,
                "trade": parsed,
            }
            ack(f"${usd_val:g} {sym}")
            _send_or_edit(
                actions,
                chat_id,
                format_trade_confirm_message(parsed, next_state["holdings"], fx),
                build_confirm_trade_keyboard(),
                msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": None}

        if data == "confirm:save":
            pending = next_state.get("pending_trade")
            if not isinstance(pending, dict) or not isinstance(pending.get("trade"), dict):
                next_state["pending_trade"] = None
                ack("Không có lệnh chờ")
                _send_or_edit(
                    actions,
                    chat_id,
                    "⚠️ <i>Không tìm thấy lệnh chờ xác nhận. Vui lòng nhập lại.</i>",
                    None,
                    msg_id,
                )
                return {"state": next_state, "actions": actions, "trade_event": None}

            t = copy.deepcopy(pending["trade"])
            trades_list: list[dict[str, Any]] = next_state["trades"]
            trade_event = {
                "id": f"tx-{int(now_dt.timestamp() * 1000)}-{len(trades_list) + 1}",
                "timestamp": now_dt.isoformat(),
                **t,
            }
            trades_list.insert(0, trade_event)
            trades_list.sort(key=lambda x: str(x.get("timestamp", "")), reverse=True)
            next_state["holdings"] = compute_holdings_from_trades(trades_list)
            next_state["pending_trade"] = None

            cfg_eff = cfg_with_holdings(cfg, next_state["holdings"])
            port = report.compute_portfolio_status(cfg_eff, prices)
            icon = "🟢" if trade_event["side"] == "BUY" else "🔴"
            verb = "MUA" if trade_event["side"] == "BUY" else "BÁN"
            summary_lines = [
                f"✅ <b>ĐÃ LƯU LỆNH {icon} {verb} {report.esc_html(trade_event['symbol'])}</b>",
                f"• <b>{_fmt_qty(trade_event['qty'])} {report.esc_html(trade_event['symbol'])}</b> @ <code>{report.fmt_usd(trade_event['price'])}</code> (<code>{report.fmt_usd(trade_event['amountUsd'])}</code>)",
                "",
                f"💼 <b>Tổng danh mục:</b> {report.fmt_vnd_trieu(port['totalValVnd'])} (<code>{report.fmt_usd(port['totalValUsd'])}</code>) · <b>{report.fmt_pct(port['pnlPct'])}</b>",
                f"<i>Vốn đã giải ngân: {report.fmt_vnd_trieu(port['totalCostVnd'])} ({len(trades_list)} lệnh)</i>",
            ]
            ack("Đã lưu lệnh!")
            _send_or_edit(
                actions,
                chat_id,
                "\n".join(summary_lines),
                build_nav_inline_keyboard(),
                msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": trade_event}

        if data.startswith("view:"):
            view_name = data.split(":", 1)[1].strip().lower()
            ack()
            _handle_view(
                view_name,
                chat_id,
                actions,
                cfg,
                prices,
                macro,
                next_state,
                now_dt,
                cycle_research=cycle_research,
                edit_message_id=None if view_name in ("tech", "charts") else msg_id,
            )
            return {"state": next_state, "actions": actions, "trade_event": None}

        ack("Thao tác không hỗ trợ")
        return {"state": next_state, "actions": actions, "trade_event": None}

    # --- Text Message Handling ---
    raw_text = str(obj.get("text") or "").strip()
    if not raw_text:
        return {"state": next_state, "actions": [], "trade_event": None}

    cmd_match = re.match(r"^/([a-zA-Z0-9_]+)(?:@\w+)?(?:\s+(.*))?$", raw_text, flags=re.DOTALL)
    cmd = cmd_match.group(1).lower() if cmd_match else ""

    if cmd in ("start", "help"):
        next_state["pending_trade"] = None
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": format_welcome_message(),
            "parse_mode": "HTML",
            "reply_markup": build_main_reply_keyboard(),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "huy" or raw_text.lower() in ("hủy", "huy", "cancel"):
        next_state["pending_trade"] = None
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": "❌ <i>Đã hủy thao tác đang nhập.</i>",
            "parse_mode": "HTML",
            "reply_markup": build_main_reply_keyboard(),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "nhap" or raw_text in ("💵 Nhập mua",):
        next_state["pending_trade"] = None
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": format_coin_picker_message("buy"),
            "parse_mode": "HTML",
            "reply_markup": build_coin_picker_keyboard("buy", symbols),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    if raw_text in ("💸 Nhập bán",):
        next_state["pending_trade"] = None
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": format_coin_picker_message("sell"),
            "parse_mode": "HTML",
            "reply_markup": build_coin_picker_keyboard("sell", symbols),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "danhmuc" or raw_text == "💼 Danh mục":
        _handle_view("portfolio", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "baocao" or raw_text == "📊 Báo cáo":
        _handle_view("tech", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "bieudo" or raw_text == "📈 Biểu đồ":
        _handle_view("charts", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "chuky" or raw_text == "🗺️ Chu kỳ":
        _handle_view("cycle", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "va":
        _handle_view("va", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    if cmd == "chotloi":
        _handle_view("sim", chat_id, actions, cfg, prices, macro, next_state, now_dt, cycle_research)
        return {"state": next_state, "actions": actions, "trade_event": None}

    # Try parsing as trade text (either using pending_trade context OR standalone 1-line)
    pending = next_state.get("pending_trade") if isinstance(next_state.get("pending_trade"), dict) else None
    default_sym = pending.get("symbol") if pending else None
    default_side = str(pending.get("side") or "BUY") if pending else "BUY"

    parsed = parse_trade_text(
        raw_text,
        default_symbol=default_sym,
        default_side=default_side,
        known_symbols=symbols_set,
        fx=fx,
    )
    if parsed is not None:
        next_state["pending_trade"] = {
            "stage": "await_confirm",
            "symbol": parsed["symbol"],
            "side": parsed["side"],
            "live_price": _live_price_for(parsed["symbol"], prices, cfg),
            "trade": parsed,
        }
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": format_trade_confirm_message(parsed, next_state["holdings"], fx),
            "parse_mode": "HTML",
            "reply_markup": build_confirm_trade_keyboard(),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    # If user is inside pending_trade and typed something invalid, give a gentle retry hint
    if pending and pending.get("symbol"):
        sym = pending["symbol"]
        actions.append({
            "type": "send_message",
            "chat_id": chat_id,
            "text": (
                f"⚠️ Chưa hiểu lệnh cho <b>{report.esc_html(sym)}</b>.\n"
                "Hãy gõ dạng: <code>117 2.24</code> hoặc <code>5tr 2.24</code> hoặc <code>$100 @ 60</code>.\n"
                "<i>Hoặc gõ /huy để thoát.</i>"
            ),
            "parse_mode": "HTML",
            "reply_markup": build_amount_prompt_keyboard(sym, str(pending.get("side", "BUY")).lower(), pending.get("live_price"), cfg=cfg),
        })
        return {"state": next_state, "actions": actions, "trade_event": None}

    # Default guidance for unknown text
    actions.append({
        "type": "send_message",
        "chat_id": chat_id,
        "text": (
            "🤖 Không nhận ra lệnh. Thử:\n"
            "• <code>mua 100$ SOL 60</code>\n"
            "• <code>bán 20 NEAR 5.5</code>\n"
            "• Chạm <b>💵 Nhập mua</b> hoặc gõ <code>/help</code>"
        ),
        "parse_mode": "HTML",
        "reply_markup": build_main_reply_keyboard(),
    })
    return {"state": next_state, "actions": actions, "trade_event": None}


# ---------------------------------------------------------------------------
# Pluggable Storage (Atomic Local JSON, Outside Repo by Default)
# ---------------------------------------------------------------------------

class JsonFileStore:
    """Atomic JSON file persistence for bot state and private user trades."""

    def __init__(self, path: str | Path = DEFAULT_TRADES_PATH) -> None:
        self.path = Path(path).expanduser()

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return empty_state()
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return empty_state()
            st = empty_state()
            st.update(data)
            if not isinstance(st.get("trades"), list):
                st["trades"] = []
            st["holdings"] = compute_holdings_from_trades(st["trades"])
            return st
        except (OSError, json.JSONDecodeError) as exc:
            print(f"[WARN] Could not load state from {self.path}: {exc}", file=sys.stderr)
            return empty_state()

    def save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(state, ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".cct_state_", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


# ---------------------------------------------------------------------------
# Telegram Bot API Transport (stdlib urllib only, token-scrubbed errors)
# ---------------------------------------------------------------------------

def _tg_post(token: str, method: str, payload: dict[str, Any], timeout: int = 35) -> dict[str, Any]:
    api_url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                raise RuntimeError(f"Telegram {method} ok=false: {body}")
            return body
    except urllib.error.HTTPError as exc:
        err_body = _scrub_token(exc.read().decode("utf-8", errors="replace"), token)
        raise RuntimeError(f"Telegram {method} HTTP {exc.code}: {err_body}") from exc
    except Exception as exc:
        raise RuntimeError(f"Telegram {method} failed: {_scrub_token(str(exc), token)}") from exc


def fetch_updates(token: str, offset: int = 0, timeout: int = 25) -> list[dict[str, Any]]:
    body = _tg_post(
        token,
        "getUpdates",
        {
            "offset": offset,
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        },
        timeout=timeout + 10,
    )
    result = body.get("result")
    return result if isinstance(result, list) else []


def execute_actions(
    token: str,
    actions: list[dict[str, Any]],
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None = None,
) -> None:
    """Execute action dicts produced by `handle_update` via Telegram Bot API."""
    for act in actions:
        atype = act.get("type")
        try:
            if atype == "answer_callback_query":
                payload: dict[str, Any] = {"callback_query_id": act["callback_query_id"]}
                if act.get("text"):
                    payload["text"] = act["text"]
                _tg_post(token, "answerCallbackQuery", payload, timeout=10)
            elif atype == "send_message":
                report.send_telegram_message(
                    token,
                    str(act["chat_id"]),
                    str(act["text"]),
                    reply_markup=act.get("reply_markup"),
                )
            elif atype == "edit_message_text":
                payload = {
                    "chat_id": str(act["chat_id"]),
                    "message_id": int(act["message_id"]),
                    "text": str(act["text"]),
                    "parse_mode": act.get("parse_mode", "HTML"),
                    "disable_web_page_preview": True,
                }
                if act.get("reply_markup") is not None:
                    payload["reply_markup"] = act["reply_markup"]
                try:
                    _tg_post(token, "editMessageText", payload, timeout=20)
                except RuntimeError as exc:
                    if "message is not modified" in str(exc).lower():
                        continue
                    report.send_telegram_message(
                        token,
                        str(act["chat_id"]),
                        str(act["text"]),
                        reply_markup=act.get("reply_markup"),
                    )
            elif atype == "send_charts":
                report.send_charts(
                    token,
                    str(act["chat_id"]),
                    str(act.get("report_type", "daily")),
                    cfg,
                    prices,
                    cycle_research,
                )
        except Exception as exc:
            print(f"[WARN] Action {atype} failed: {_scrub_token(str(exc), token)}", file=sys.stderr)


def _ref_prices_from_cfg(cfg: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Build offline reference prices dict from portfolio.json (for dry-run smoke tests)."""
    prices: dict[str, dict[str, Any]] = {}
    for a in cfg.get("assets", []):
        sym = str(a["symbol"]).upper()
        p = float(a.get("refPriceUsd") or 0.0)
        ze = report.evaluate_buy_wait_zones(p, a["buyZones"]) if p > 0 else {"light": "yellow", "emoji": "🟡", "status": "unknown", "badge": "🟡", "shortBadge": "🟡", "buyZoneText": "--", "waitZoneText": "--", "pctAboveProbe": 0.0}
        prices[sym] = {
            "price": p,
            "change24h": 0.0,
            "change7d": 0.0,
            "change30d": 0.0,
            "vol24hUsd": 0.0,
            "volRatio20d": None,
            "ema20": None,
            "ema50": None,
            "ema200": None,
            "rsi14": None,
            "ema20_4h": None,
            "ema50_4h": None,
            "rsi14_4h": None,
            "ob": None,
            "oiUsd": None,
            "oiSource": "",
            "fundingRatePct": None,
            "trend": {"code": "neutral", "label": "↔️ Dữ liệu tham khảo offline"},
            "trend4h": {"code": "unknown", "label": "⚪ 4H offline"},
            "zoneEval": ze,
            "entryTrigger": report.evaluate_entry_trigger(ze, None, None),
            "source": "Ref",
        }
    macro = {"btcDominance": None, "totalMcapUsd": None, "fngValue": None, "fngClass": None}
    return prices, macro


# ---------------------------------------------------------------------------
# CLI Runner
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Native Telegram Bot Engine for Crypto Cycle Tracker")
    mode_grp = parser.add_mutually_exclusive_group(required=True)
    mode_grp.add_argument("--poll", action="store_true", help="Run long-polling loop via Telegram getUpdates")
    mode_grp.add_argument("--once", action="store_true", help="Process pending Telegram updates once and exit")
    mode_grp.add_argument("--stdin-update", action="store_true", help="Read one update JSON from stdin and print actions JSON (dry-run)")
    parser.add_argument("--live", action="store_true", help="Fetch live OKX/HL market data even in --stdin-update mode")
    parser.add_argument("--market-ttl", type=float, default=DEFAULT_MARKET_TTL_SEC, help="Market data cache TTL in seconds for --poll")
    args = parser.parse_args(argv)

    cfg = report.load_config()
    cycle_research = report.load_cycle_research()
    trades_file = os.environ.get("TRADES_FILE", "").strip() or str(DEFAULT_TRADES_PATH)
    allowed_chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or None
    store = JsonFileStore(trades_file)

    if args.stdin_update:
        raw_in = sys.stdin.read().strip()
        if not raw_in:
            print("[ERROR] Empty stdin update JSON.", file=sys.stderr)
            return 1
        try:
            update = json.loads(raw_in)
        except json.JSONDecodeError as exc:
            print(f"[ERROR] Invalid JSON update: {exc}", file=sys.stderr)
            return 1
        if args.live:
            prices, macro = report.fetch_market_data(cfg["assets"])
        else:
            prices, macro = _ref_prices_from_cfg(cfg)
        state = store.load()
        res = handle_update(
            update,
            state,
            cfg,
            prices,
            macro=macro,
            allowed_chat_id=allowed_chat_id,
            cycle_research=cycle_research,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("[ERROR] Missing TELEGRAM_BOT_TOKEN environment variable.", file=sys.stderr)
        return 1
    if not allowed_chat_id:
        print("[WARN] TELEGRAM_CHAT_ID is unset — bot will accept messages from any chat!", file=sys.stderr)

    state = store.load()
    cached_prices: dict[str, dict[str, Any]] = {}
    cached_macro: dict[str, Any] = {}
    cache_ts = 0.0

    def get_market() -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        nonlocal cached_prices, cached_macro, cache_ts
        now_mono = time.monotonic()
        if not cached_prices or (now_mono - cache_ts) >= max(5.0, args.market_ttl):
            cached_prices, cached_macro = report.fetch_market_data(cfg["assets"])
            cache_ts = now_mono
        return cached_prices, cached_macro

    offset = int(state.get("last_update_id") or 0)
    if offset > 0:
        offset += 1

    poll_timeout = 0 if args.once else 25
    while True:
        try:
            updates = fetch_updates(token, offset=offset, timeout=poll_timeout)
        except KeyboardInterrupt:
            print("[INFO] Stopping bot polling loop.")
            return 0
        except Exception as exc:
            print(f"[WARN] getUpdates error: {_scrub_token(str(exc), token)}", file=sys.stderr)
            if args.once:
                return 1
            time.sleep(3.0)
            continue

        if updates:
            prices, macro = get_market()
            for upd in updates:
                uid = upd.get("update_id")
                res = handle_update(
                    upd,
                    state,
                    cfg,
                    prices,
                    macro=macro,
                    allowed_chat_id=allowed_chat_id,
                    cycle_research=cycle_research,
                )
                state = res["state"]
                if isinstance(uid, int) and uid >= offset:
                    offset = uid + 1
                    state["last_update_id"] = uid
                store.save(state)
                if res.get("unauthorized"):
                    continue
                if res.get("actions"):
                    execute_actions(token, res["actions"], cfg, prices, cycle_research=cycle_research)

        if args.once:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
