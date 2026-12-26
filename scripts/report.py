#!/usr/bin/env python3
"""
Automated Daily / Weekly / Monthly Crypto Technical & Cycle Report Generator + Telegram Sender.
Computes live EMA20/50/200, RSI14, Volume vs 20D Avg, Order Book (OB) Bid/Ask & Walls,
Futures Open Interest (OI) & Funding Rate via OKX Public API + Hyperliquid/CoinGecko fallbacks.
Zero third-party dependencies (Python 3.12 stdlib only).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "portfolio.json"
CYCLE_RESEARCH_PATH = ROOT_DIR / "config" / "cycle_research.json"
DEFAULT_WEB_APP_URL = "https://tony89vn.github.io/crypto-cycle-tracker/"
ICT = dt.timezone(dt.timedelta(hours=7))

COINGECKO_MARKETS_URL = (
    "https://api.coingecko.com/api/v3/coins/markets"
    "?vs_currency=usd&ids={ids}&price_change_percentage=24h,7d,30d"
)
COINGECKO_GLOBAL_URL = "https://api.coingecko.com/api/v3/global"
FNG_URL = "https://api.alternative.me/fng/?limit=2"
OKX_BASE = "https://www.okx.com/api/v5"
HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"


def http_get_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "crypto-cycle-tracker/2.0 (GitHub Actions)",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_post_json(url: str, payload: dict[str, Any], timeout: int = 15) -> Any:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "User-Agent": "crypto-cycle-tracker/2.0 (GitHub Actions)",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def load_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    with config_path.open("r", encoding="utf-8") as f:
        cfg = json.load(f)

    override_raw = os.environ.get("PORTFOLIO_OVERRIDE_JSON", "").strip()
    if override_raw:
        try:
            override = json.loads(override_raw)
            if isinstance(override, dict):
                if "meta" in override and isinstance(override["meta"], dict):
                    cfg["meta"].update(override["meta"])
                if "assets" in override and isinstance(override["assets"], list):
                    override_map = {a.get("symbol"): a for a in override["assets"] if a.get("symbol")}
                    for asset in cfg["assets"]:
                        sym = asset["symbol"]
                        if sym in override_map:
                            for k in ("weight4060", "weight9Alt", "avgEntryUsd", "holdingQty", "buyZones"):
                                if k in override_map[sym]:
                                    asset[k] = override_map[sym][k]
        except json.JSONDecodeError as exc:
            print(f"[WARN] Invalid PORTFOLIO_OVERRIDE_JSON secret, using default config: {exc}", file=sys.stderr)
    return cfg


def load_cycle_research(path: Path = CYCLE_RESEARCH_PATH) -> dict[str, Any] | None:
    """Load shared cycle_research.json; return None gracefully if absent or invalid."""
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        print(f"[WARN] Unexpected structure in {path}, falling back to None.", file=sys.stderr)
        return None
    except FileNotFoundError:
        print(f"[WARN] Missing {path}, falling back to basic report without cycle research.", file=sys.stderr)
        return None
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Failed to load {path}: {exc}", file=sys.stderr)
        return None


def compute_ema(values: list[float], period: int) -> float | None:
    """Compute standard Exponential Moving Average over chronological close prices."""
    if not values or period <= 0:
        return None
    if len(values) < period:
        # Fallback to available span so newer listings still yield a meaningful EMA
        if len(values) < max(5, period // 4):
            return None
        period = len(values)
    k = 2.0 / (period + 1.0)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def compute_rsi(closes: list[float], period: int = 14) -> float | None:
    """Compute Wilder's RSI(14) over chronological close prices."""
    if len(closes) < period + 1:
        return None
    gains = []
    losses = []
    for i in range(1, period + 1):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    for i in range(period + 1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gain = max(diff, 0.0)
        loss = max(-diff, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def analyze_orderbook(bids: list[tuple[float, float]], asks: list[tuple[float, float]]) -> dict[str, Any]:
    """Compute Bid/Ask USD imbalance % and nearest largest support/resistance walls."""
    bid_usd = sum(p * q for p, q in bids)
    ask_usd = sum(p * q for p, q in asks)
    total = bid_usd + ask_usd
    bid_pct = (bid_usd / total * 100.0) if total > 0 else 50.0
    ask_pct = 100.0 - bid_pct
    buy_wall = max(bids, key=lambda x: x[0] * x[1])[0] if bids else None
    sell_wall = max(asks, key=lambda x: x[0] * x[1])[0] if asks else None
    return {
        "bidUsd": bid_usd,
        "askUsd": ask_usd,
        "bidPct": round(bid_pct, 1),
        "askPct": round(ask_pct, 1),
        "buyWall": buy_wall,
        "sellWall": sell_wall,
    }


def classify_trend(price: float, ema20: float | None, ema50: float | None, ema200: float | None, rsi14: float | None) -> dict[str, str]:
    """Classify technical trend structure using directional arrows (reserving color circles for traffic light)."""
    if ema20 is None or ema50 is None:
        return {"code": "neutral", "label": "↔️ Chưa đủ dữ liệu EMA"}
    above20 = price >= ema20
    above50 = price >= ema50
    above200 = (price >= ema200) if ema200 is not None else None

    if above200 is True:
        if above20 and above50 and ema20 >= ema50:
            return {"code": "strong_up", "label": "↗️ Uptrend mạnh (trên EMA20/50/200)"}
        if not above20 and above50:
            return {"code": "pullback_up", "label": "↗️ Uptrend — chỉnh test EMA50"}
        return {"code": "consolidating_up", "label": "↔️ Trên EMA200 — tích lũy"}

    if above200 is False:
        if above20 and above50:
            return {"code": "mid_recovery", "label": "↗️ Hồi phục trung hạn (vượt EMA20/50, dưới EMA200)"}
        if above20 and not above50:
            return {"code": "short_bounce", "label": "↗️ Hồi ngắn hạn (trên EMA20, dưới EMA50/200)"}
        if not above20 and not above50 and ema20 < ema50:
            if rsi14 is not None and rsi14 <= 32:
                return {"code": "oversold_down", "label": "↘️ Downtrend quá bán (RSI thấp — dễ tạo đáy)"}
            return {"code": "downtrend", "label": "↘️ Downtrend (dưới EMA20/50/200)"}
        return {"code": "bear_sideways", "label": "↔️ Tích lũy dưới EMA200"}

    if above20 and above50:
        return {"code": "short_up", "label": "↗️ Xu hướng tăng ngắn-trung hạn"}
    if not above20 and not above50:
        return {"code": "short_down", "label": "↘️ Xu hướng giảm ngắn-trung hạn"}
    return {"code": "sideways", "label": "↔️ Đi ngang tích lũy"}


def classify_trend_4h(
    price: float,
    ema20_4h: float | None,
    ema50_4h: float | None,
    rsi14_4h: float | None,
) -> dict[str, str]:
    if ema20_4h is None or ema50_4h is None:
        return {"code": "unknown", "label": "⚪ 4H chưa đủ dữ liệu"}
    above20 = price >= ema20_4h
    above50 = price >= ema50_4h
    golden = ema20_4h >= ema50_4h

    if above20 and above50 and golden:
        if rsi14_4h is not None and rsi14_4h >= 68:
            return {"code": "hot_up", "label": "🔥 4H Tăng nóng (trên EMA20/50, RSI cao)"}
        return {"code": "up", "label": "🟢 4H Tăng (trên EMA20/50)"}
    if above20 and above50 and not golden:
        return {"code": "turning_up", "label": "↗️ 4H Đảo chiều lên (vượt EMA20/50)"}
    if above20 and not above50:
        return {"code": "rebound", "label": "↗️ 4H Tạo đáy / Hồi (cắt lên EMA20)"}
    if not above20 and above50:
        return {"code": "pullback", "label": "🟡 4H Chỉnh nhẹ (dưới EMA20, trên EMA50)"}
    if rsi14_4h is not None and rsi14_4h <= 32:
        return {"code": "oversold_down", "label": "⚡ 4H Quá bán sâu (dưới EMA20/50, RSI thấp)"}
    return {"code": "down", "label": "🔻 4H Giảm (dưới EMA20/50)"}


def evaluate_entry_trigger(
    zone_eval: dict[str, Any],
    trend4h: dict[str, str] | None,
    rsi14_4h: float | None = None,
) -> dict[str, str]:
    """Combine 1D Traffic-Light zone with 4H timing filter to advise execution timing."""
    light = zone_eval.get("light", "yellow")
    code4h = (trend4h or {}).get("code", "unknown")

    if light == "red":
        return {"code": "stay_out", "label": "🔴 1D Đỏ — đứng ngoài (bỏ qua 4H)"}

    if light == "yellow":
        if code4h == "hot_up" or (rsi14_4h is not None and rsi14_4h >= 65):
            return {"code": "wait_hot", "label": "⏳ 4H đang nóng — tuyệt đối không FOMO"}
        return {"code": "wait_dip", "label": "⏳ Chờ chỉnh thêm về vùng mua"}

    # light == "green"
    if code4h in ("up", "rebound", "turning_up"):
        return {"code": "buy_now", "label": "🎯 Bấm cò đẹp — 4H xác nhận bật lên"}
    if code4h == "hot_up":
        return {"code": "buy_pullback", "label": "✅ Trong vùng mua — canh nhịp test EMA20 4H"}
    if code4h == "oversold_down":
        return {"code": "buy_split_oversold", "label": "🎯 4H quá bán — rải mua từng phần"}
    if code4h == "pullback":
        return {"code": "buy_limit", "label": "✅ Mua dần quanh hỗ trợ 4H"}
    if code4h == "down":
        return {"code": "buy_cautious", "label": "⚠️ 4H đang rơi — mua 50% + Limit thấp hơn 3–5%"}
    return {"code": "buy_ok", "label": "✅ Trong vùng mua — giải ngân theo kế hoạch"}


def evaluate_buy_wait_zones(price: float, zones: dict[str, float], rsi14: float | None = None) -> dict[str, Any]:
    """Traffic-light signal: green = buyable, yellow = wait (within +20% above probe), red = stop/stay out (>+20% or RSI>=70)."""
    probe = float(zones["probe"])
    main = float(zones["main"])
    deep = float(zones["deep"])
    pct_above = ((price - probe) / probe * 100.0) if probe > 0 else 0.0

    # RED: Stop / stay out (overheated >20% above buy zone OR overbought RSI >= 70 while above buy zone)
    if price > probe * 1.20 or (price > probe and rsi14 is not None and rsi14 >= 70.0):
        return {
            "light": "red",
            "emoji": "🔴",
            "status": "stop",
            "badge": f"🔴 ĐỎ — DỪNG / ĐỨNG NGOÀI (+{pct_above:.0f}% trên vùng mua)",
            "shortBadge": "🔴 ĐỨNG NGOÀI",
            "buyZoneText": f"{fmt_usd(main)} – {fmt_usd(probe)} (sâu <= {fmt_usd(deep)})",
            "waitZoneText": f"Quá nóng — đứng ngoài, chỉ xem lại nếu chỉnh <= {fmt_usd(probe)}",
            "pctAboveProbe": round(pct_above, 1),
        }

    # GREEN: Inside planned buy zones
    if price <= deep:
        return {
            "light": "green",
            "emoji": "🟢",
            "status": "deep",
            "badge": "🟢 XANH — MUA MẠNH (Chiết khấu sâu)",
            "shortBadge": "🟢 MUA MẠNH",
            "buyZoneText": f"<= {fmt_usd(deep)} (Vùng sâu nhất)",
            "waitZoneText": "Đã chạm vùng chiết khấu sâu — giải ngân Đợt 3–4",
            "pctAboveProbe": round(pct_above, 1),
        }
    if price <= main:
        return {
            "light": "green",
            "emoji": "🟢",
            "status": "main",
            "badge": "🟢 XANH — MUA CHÍNH (Vùng tích lũy)",
            "shortBadge": "🟢 MUA CHÍNH",
            "buyZoneText": f"{fmt_usd(deep)} – {fmt_usd(main)}",
            "waitZoneText": f"Vùng mua sâu hơn: <= {fmt_usd(deep)}",
            "pctAboveProbe": round(pct_above, 1),
        }
    if price <= probe:
        return {
            "light": "green",
            "emoji": "🟢",
            "status": "probe",
            "badge": "🟢 XANH — MUA THĂM DÒ",
            "shortBadge": "🟢 MUA ĐƯỢC",
            "buyZoneText": f"{fmt_usd(main)} – {fmt_usd(probe)}",
            "waitZoneText": f"Vùng mua mạnh hơn: {fmt_usd(deep)} – {fmt_usd(main)}",
            "pctAboveProbe": round(pct_above, 1),
        }

    # YELLOW: Wait (slightly above buy zone, <= +20%)
    return {
        "light": "yellow",
        "emoji": "🟡",
        "status": "wait",
        "badge": f"🟡 VÀNG — CHỜ (+{pct_above:.1f}% trên vùng mua)",
        "shortBadge": "🟡 CHỜ",
        "buyZoneText": f"{fmt_usd(main)} – {fmt_usd(probe)} (sâu <= {fmt_usd(deep)})",
        "waitZoneText": f"Chờ chỉnh về <= {fmt_usd(probe)}",
        "pctAboveProbe": round(pct_above, 1),
    }


def fetch_okx_technical(sym: str) -> dict[str, Any]:
    """Fetch 1D candles (EMA/RSI/Vol), Order Book (OB), and Swap OI/Funding from OKX."""
    out: dict[str, Any] = {}
    inst_spot = f"{sym}-USDT"
    inst_swap = f"{sym}-USDT-SWAP"

    # 1. Ticker 24h (price, 24h change, 24h quote volume)
    try:
        tk = http_get_json(f"{OKX_BASE}/market/ticker?instId={inst_spot}", timeout=10).get("data", [])
        if tk:
            row = tk[0]
            last = float(row["last"])
            open24 = float(row["open24h"]) or last
            out["price"] = last
            out["change24h"] = ((last - open24) / open24 * 100.0) if open24 else 0.0
            out["vol24hUsd"] = float(row.get("volCcy24h") or 0.0)
            out["source"] = "OKX"
    except Exception as exc:
        print(f"[WARN] OKX ticker failed for {sym}: {exc}", file=sys.stderr)

    # 2. Daily candles (up to 210 bars, OKX returns newest-first -> reverse to chronological)
    try:
        cd = http_get_json(f"{OKX_BASE}/market/candles?instId={inst_spot}&bar=1D&limit=210", timeout=12).get("data", [])
        if cd:
            cd_chrono = list(reversed(cd))
            closes = [float(x[4]) for x in cd_chrono]
            vol_quotes = [float(x[7]) for x in cd_chrono]
            out["ema20"] = compute_ema(closes, 20)
            out["ema50"] = compute_ema(closes, 50)
            out["ema200"] = compute_ema(closes, 200)
            out["rsi14"] = compute_rsi(closes, 14)
            if len(closes) >= 8:
                out["change7d"] = (closes[-1] - closes[-8]) / closes[-8] * 100.0
            if len(closes) >= 31:
                out["change30d"] = (closes[-1] - closes[-31]) / closes[-31] * 100.0
            # Compare 24h volume (or latest bar) against 20-day completed average volume
            hist_vols = vol_quotes[-21:-1] if len(vol_quotes) >= 21 else vol_quotes[:-1]
            if hist_vols:
                avg_v20 = sum(hist_vols) / len(hist_vols)
                cur_v = out.get("vol24hUsd") or vol_quotes[-1]
                out["volAvg20dUsd"] = avg_v20
                out["volRatio20d"] = round(cur_v / avg_v20, 2) if avg_v20 > 0 else 1.0
    except Exception as exc:
        print(f"[WARN] OKX candles failed for {sym}: {exc}", file=sys.stderr)

    # 2b. 4H candles (100 bars ≈ 16.6 days -> EMA20/50 4H + RSI14 4H + 4H % change for entry timing)
    try:
        cd4 = http_get_json(f"{OKX_BASE}/market/candles?instId={inst_spot}&bar=4H&limit=100", timeout=12).get("data", [])
        if cd4:
            closes_4h = [float(x[4]) for x in reversed(cd4)]
            out["ema20_4h"] = compute_ema(closes_4h, 20)
            out["ema50_4h"] = compute_ema(closes_4h, 50)
            out["rsi14_4h"] = compute_rsi(closes_4h, 14)
            if len(closes_4h) >= 2 and closes_4h[-2] > 0:
                out["change4h"] = (closes_4h[-1] - closes_4h[-2]) / closes_4h[-2] * 100.0
    except Exception as exc:
        print(f"[WARN] OKX 4H candles failed for {sym}: {exc}", file=sys.stderr)

    # 3. Order Book depth (top 50 bids & asks)
    try:
        ob = http_get_json(f"{OKX_BASE}/market/books?instId={inst_spot}&sz=50", timeout=10).get("data", [])
        if ob:
            bids = [(float(x[0]), float(x[1])) for x in ob[0].get("bids", [])]
            asks = [(float(x[0]), float(x[1])) for x in ob[0].get("asks", [])]
            out["ob"] = analyze_orderbook(bids, asks)
    except Exception as exc:
        print(f"[WARN] OKX orderbook failed for {sym}: {exc}", file=sys.stderr)

    # 4. Futures Open Interest (OI USD) & Funding Rate
    try:
        oi_d = http_get_json(f"{OKX_BASE}/public/open-interest?instType=SWAP&instId={inst_swap}", timeout=10).get("data", [])
        if oi_d and oi_d[0].get("oiUsd"):
            out["oiUsd"] = float(oi_d[0]["oiUsd"])
    except Exception as exc:
        print(f"[WARN] OKX OI failed for {sym}: {exc}", file=sys.stderr)

    try:
        fr_d = http_get_json(f"{OKX_BASE}/public/funding-rate?instId={inst_swap}", timeout=10).get("data", [])
        if fr_d and fr_d[0].get("fundingRate"):
            out["fundingRatePct"] = float(fr_d[0]["fundingRate"]) * 100.0
    except Exception as exc:
        print(f"[WARN] OKX funding failed for {sym}: {exc}", file=sys.stderr)

    return out


def fetch_hyperliquid_fallback() -> dict[str, dict[str, Any]]:
    """Fetch markPx, OI USD, 24h volume, and hourly funding from Hyperliquid as fallback."""
    res: dict[str, dict[str, Any]] = {}
    try:
        meta, ctxs = http_post_json(HYPERLIQUID_INFO_URL, {"type": "metaAndAssetCtxs"}, timeout=12)
        for u, c in zip(meta.get("universe", []), ctxs):
            name = u.get("name")
            if not name:
                continue
            px = float(c.get("markPx") or 0)
            prev = float(c.get("prevDayPx") or px)
            oi_coins = float(c.get("openInterest") or 0)
            res[name] = {
                "price": px,
                "change24h": ((px - prev) / prev * 100.0) if prev else 0.0,
                "vol24hUsd": float(c.get("dayNtlVlm") or 0),
                "oiUsd": oi_coins * px,
                "fundingRatePct": float(c.get("funding") or 0) * 8.0 * 100.0,  # normalize to 8h equiv %
                "source": "Hyperliquid",
            }
    except Exception as exc:
        print(f"[WARN] Hyperliquid fallback failed: {exc}", file=sys.stderr)
    return res


def fetch_market_data(assets: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Fetch full technical + market microstructure dataset for all configured assets."""
    hl_map = fetch_hyperliquid_fallback()
    prices: dict[str, dict[str, Any]] = {}

    for asset in assets:
        sym = asset["symbol"]
        tech = fetch_okx_technical(sym)
        hl = hl_map.get(sym, {})

        price = tech.get("price") or hl.get("price") or float(asset["refPriceUsd"])
        change4h = tech.get("change4h")
        change24h = tech.get("change24h") if "change24h" in tech else hl.get("change24h", 0.0)
        change7d = tech.get("change7d", 0.0)
        change30d = tech.get("change30d", 0.0)
        vol24h = tech.get("vol24hUsd") or hl.get("vol24hUsd") or 0.0
        vol_ratio = tech.get("volRatio20d")
        oi_usd = tech.get("oiUsd") or hl.get("oiUsd")
        # Add Hyperliquid OI context if both available (we display OKX/HL primary venue OI clearly)
        if tech.get("oiUsd") and hl.get("oiUsd"):
            oi_usd = tech["oiUsd"] + hl["oiUsd"]
            oi_note = "OKX+HL"
        elif tech.get("oiUsd"):
            oi_note = "OKX"
        elif hl.get("oiUsd"):
            oi_note = "HL"
        else:
            oi_note = ""

        funding_pct = tech.get("fundingRatePct") if "fundingRatePct" in tech else hl.get("fundingRatePct")
        ema20 = tech.get("ema20")
        ema50 = tech.get("ema50")
        ema200 = tech.get("ema200")
        rsi14 = tech.get("rsi14")
        ema20_4h = tech.get("ema20_4h")
        ema50_4h = tech.get("ema50_4h")
        rsi14_4h = tech.get("rsi14_4h")
        ob = tech.get("ob")
        trend = classify_trend(price, ema20, ema50, ema200, rsi14)
        trend4h = classify_trend_4h(price, ema20_4h, ema50_4h, rsi14_4h)
        zones = evaluate_buy_wait_zones(price, asset["buyZones"], rsi14)
        entry_trigger = evaluate_entry_trigger(zones, trend4h, rsi14_4h)

        prices[sym] = {
            "price": price,
            "change4h": round(change4h, 2) if change4h is not None else None,
            "change24h": round(change24h, 2),
            "change7d": round(change7d, 2),
            "change30d": round(change30d, 2),
            "vol24hUsd": vol24h,
            "volRatio20d": vol_ratio,
            "ema20": ema20,
            "ema50": ema50,
            "ema200": ema200,
            "rsi14": round(rsi14, 1) if rsi14 is not None else None,
            "ema20_4h": ema20_4h,
            "ema50_4h": ema50_4h,
            "rsi14_4h": round(rsi14_4h, 1) if rsi14_4h is not None else None,
            "ob": ob,
            "oiUsd": oi_usd,
            "oiSource": oi_note,
            "fundingRatePct": round(funding_pct, 4) if funding_pct is not None else None,
            "trend": trend,
            "trend4h": trend4h,
            "zoneEval": zones,
            "entryTrigger": entry_trigger,
            "source": tech.get("source") or hl.get("source") or "Ref",
        }
        time.sleep(0.08)  # gentle pacing for public OKX endpoints

    # Macro: BTC Dominance, Total Market Cap, Fear & Greed
    macro: dict[str, Any] = {"btcDominance": None, "totalMcapUsd": None, "fngValue": None, "fngClass": None}
    try:
        g = http_get_json(COINGECKO_GLOBAL_URL, timeout=10).get("data", {})
        macro["btcDominance"] = g.get("market_cap_percentage", {}).get("btc")
        macro["totalMcapUsd"] = g.get("total_market_cap", {}).get("usd")
    except Exception as exc:
        print(f"[WARN] Global market fetch failed: {exc}", file=sys.stderr)

    try:
        fng = http_get_json(FNG_URL, timeout=10).get("data", [])
        if fng:
            macro["fngValue"] = int(fng[0]["value"])
            macro["fngClass"] = fng[0]["value_classification"]
    except Exception as exc:
        print(f"[WARN] Fear & Greed fetch failed: {exc}", file=sys.stderr)

    return prices, macro


def esc_html(val: Any) -> str:
    """Escape text for Telegram HTML (never emitting raw &, <, > outside tags)."""
    return html.escape(str(val), quote=False)


def fmt_usd(price: float | None) -> str:
    if price is None or price < 0:
        return "--"
    if price >= 1000:
        return f"${price:,.0f}"
    if price >= 10:
        return f"${price:,.2f}"
    if price >= 0.5:
        return f"${price:,.3f}"
    return f"${price:,.4f}"


def fmt_px_short(price: float | None) -> str:
    """Compact <=5-char ASCII price for narrow iPhone <pre> tables."""
    if price is None or price <= 0:
        return "--"
    if price >= 100_000:
        return f"{price / 1000:.0f}k"
    if price >= 10_000:
        return f"{price / 1000:.1f}k"
    if price >= 1_000:
        return f"{price / 1000:.2f}k"
    if price >= 100:
        return f"{price:.0f}"
    if price >= 10:
        return f"{price:.1f}"
    if price >= 0.5:
        return f"{price:.2f}"
    if price >= 0.01:
        return f"{price:.3f}"
    return f"{price:.4f}"[:5]


def fmt_mult_short(mult: float | None) -> str:
    """Compact <=4-char multiple for narrow iPhone <pre> tables (e.g. 18x, 10x, 9.0x)."""
    if mult is None or mult <= 0:
        return "--"
    if round(mult, 1) >= 10.0:
        return f"{round(mult):.0f}x"
    return f"{mult:.1f}x"


def fmt_mult_1d(mult: float | None) -> str:
    """One-decimal multiple for portfolio summary tables (e.g. 5.3x, 12.1x)."""
    if mult is None or mult <= 0:
        return "--"
    return f"{mult:.1f}x"


def make_bar(
    value: float,
    max_value: float,
    width: int = 5,
    fill: str = "▓",
    empty: str = "░",
) -> str:
    """Return a fixed-width Unicode block bar clamped to [0, 1]."""
    if width <= 0:
        return ""
    if max_value <= 0:
        return empty * width
    ratio = max(0.0, min(1.0, float(value) / float(max_value)))
    filled = int(round(ratio * width))
    filled = max(0, min(width, filled))
    return (fill * filled) + (empty * (width - filled))


def make_upside_bar(base_mult: float | None, width: int = 5) -> str:
    """Dynamic 5-cell upside bar scaled to live base multiple."""
    if base_mult is None or base_mult <= 0:
        return "░" * width
    if width == 5:
        bm = round(base_mult, 1)
        if bm >= 10.0:
            filled = 5
        elif bm >= 7.5:
            filled = 4
        elif bm >= 5.5:
            filled = 3
        elif bm >= 3.5:
            filled = 2
        else:
            filled = 1
        return ("▓" * filled) + ("░" * (5 - filled))
    return make_bar(base_mult, 10.0, width=width)


def fmt_compact_usd(val: float | None) -> str:
    if val is None or val <= 0:
        return "--"
    if val >= 1e9:
        return f"${val/1e9:.2f}B"
    if val >= 1e6:
        return f"${val/1e6:.1f}M"
    return f"${val/1e3:.0f}K"


def fmt_pct(val: float) -> str:
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.1f}%"


def fmt_vnd_trieu(vnd: float) -> str:
    return f"{vnd / 1_000_000:,.1f} tr VND"


def blended_entry_price(
    buy_zones: dict[str, Any] | None,
    weights: dict[str, float] | None = None,
) -> float | None:
    """Harmonic mean 5-tranche entry price: 1 / (0.2/probe + 0.4/main + 0.4/deep)."""
    if not buy_zones:
        return None
    try:
        probe = float(buy_zones.get("probe") or 0)
        main = float(buy_zones.get("main") or 0)
        deep = float(buy_zones.get("deep") or 0)
    except (TypeError, ValueError):
        return None
    if probe <= 0 or main <= 0 or deep <= 0:
        return None
    w = weights or {"probe": 0.2, "main": 0.4, "deep": 0.4}
    denom = float(w.get("probe", 0.2)) / probe + float(w.get("main", 0.4)) / main + float(w.get("deep", 0.4)) / deep
    if denom <= 0:
        return None
    return 1.0 / denom


def calc_realized_tp_mult(
    peak_mult: float,
    tp_mults: list[float] | None,
    tp_sells: list[float] | None,
) -> float:
    """Realized portfolio multiple under 5-step TP ladder + 70% trailing stop on remaining."""
    if peak_mult <= 0 or not tp_mults or not tp_sells:
        return 0.0
    sold_frac = 0.0
    realized = 0.0
    for m, s in zip(tp_mults, tp_sells):
        mf = float(m)
        frac = float(s) / 100.0
        if mf > 0 and mf <= peak_mult:
            realized += frac * mf
            sold_frac += frac
    remaining = max(0.0, 1.0 - sold_frac)
    if remaining > 0:
        realized += remaining * (0.70 * peak_mult)
    return realized


def _safe_mult(target_usd: float | None, entry_usd: float | None) -> float | None:
    if target_usd is None or entry_usd is None:
        return None
    if target_usd <= 0 or entry_usd <= 0:
        return None
    return float(target_usd) / float(entry_usd)


def _trigger_priority(code: str) -> int:
    order = {
        "buy_now": 0,
        "buy_split_oversold": 1,
        "buy_limit": 2,
        "buy_ok": 3,
        "buy_pullback": 4,
        "buy_cautious": 5,
        "wait_dip": 6,
        "wait_hot": 7,
        "stay_out": 8,
    }
    return order.get(code, 5)


def compute_cycle_metrics(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compute dynamic per-coin cycle rebound metrics and 40/60 vs 9-Alt portfolio multiples."""
    cr = cycle_research if isinstance(cycle_research, dict) else {}
    cr_coins = cr.get("coins") if isinstance(cr.get("coins"), dict) else {}
    bw = (cr.get("meta") or {}).get("blendedTrancheWeights") if isinstance(cr.get("meta"), dict) else None
    has_research = bool(cr_coins)

    per_coin: dict[str, dict[str, Any]] = {}
    tier_weights_4060 = {"core": 0, "large": 0, "beta": 0, "watch": 0}
    tier_weights_9alt = {"core": 0, "large": 0, "beta": 0, "watch": 0}

    for asset in cfg["assets"]:
        sym = asset["symbol"]
        pdata = prices.get(sym) or {}
        raw_p = pdata.get("price")
        live_p = float(raw_p) if (raw_p is not None and float(raw_p) > 0) else None
        blended_p = blended_entry_price(asset.get("buyZones"), bw)

        cinfo = cr_coins.get(sym) if isinstance(cr_coins.get(sym), dict) else {}
        sc = cinfo.get("scenarios") if isinstance(cinfo.get("scenarios"), dict) else {}
        cons_t = (sc.get("conservative") or {}).get("targetUsd")
        base_t = (sc.get("base") or {}).get("targetUsd")
        bull_t = (sc.get("bull") or {}).get("targetUsd")
        prior_peak = cinfo.get("priorCyclePeakUsd")

        spot_cons = _safe_mult(cons_t, live_p)
        spot_base = _safe_mult(base_t, live_p)
        spot_bull = _safe_mult(bull_t, live_p)
        blended_cons = _safe_mult(cons_t, blended_p)
        blended_base = _safe_mult(base_t, blended_p)
        blended_bull = _safe_mult(bull_t, blended_p)

        above_prior_peak = False
        peak_recovery: float | None = None
        if live_p and prior_peak and float(prior_peak) > 0:
            if live_p >= float(prior_peak):
                above_prior_peak = True
                peak_recovery = live_p / float(prior_peak)
            else:
                peak_recovery = float(prior_peak) / live_p

        fallback_tier = "core" if asset.get("tier") == "Core" else ("large" if asset.get("tier") == "Large-Cap" else "beta")
        strat_tier = cinfo.get("strategicTier") if cinfo.get("strategicTier") in tier_weights_4060 else fallback_tier
        tier_weights_4060[strat_tier] += int(asset.get("weight4060") or 0)
        tier_weights_9alt[strat_tier] += int(asset.get("weight9Alt") or 0)

        if live_p is not None:
            ze = pdata.get("zoneEval") or evaluate_buy_wait_zones(live_p, asset["buyZones"], pdata.get("rsi14"))
            t4 = pdata.get("trend4h") or classify_trend_4h(live_p, pdata.get("ema20_4h"), pdata.get("ema50_4h"), pdata.get("rsi14_4h"))
        else:
            ze = {"light": "yellow", "emoji": "🟡", "status": "unknown", "badge": "🟡 THIẾU GIÁ", "shortBadge": "🟡 CHỜ", "buyZoneText": "--", "waitZoneText": "--", "pctAboveProbe": 0.0}
            t4 = {"code": "unknown", "label": "⚪ 4H chưa đủ dữ liệu"}
        et = pdata.get("entryTrigger") or evaluate_entry_trigger(ze, t4, pdata.get("rsi14_4h"))

        light = ze.get("light", "yellow")
        light_rank = 0 if light == "green" else (1 if light == "yellow" else 2)
        rebound_score = float(cinfo.get("reboundScore") or 0.0)
        risk_score = float(cinfo.get("riskScore") or 5.0)
        priority_key = (
            light_rank,
            _trigger_priority(et.get("code", "")),
            -(spot_base or 0.0),
            -rebound_score,
        )

        per_coin[sym] = {
            "symbol": sym,
            "asset": asset,
            "priceData": pdata,
            "coinInfo": cinfo,
            "tier": strat_tier,
            "reboundScore": rebound_score,
            "riskScore": risk_score,
            "livePrice": live_p,
            "blendedPrice": blended_p,
            "priorPeakUsd": float(prior_peak) if prior_peak else None,
            "abovePriorPeak": above_prior_peak,
            "peakRecoveryMult": peak_recovery,
            "spotMults": {"conservative": spot_cons, "base": spot_base, "bull": spot_bull},
            "blendedMults": {"conservative": blended_cons, "base": blended_base, "bull": blended_bull},
            "circPctNow": cinfo.get("circPctNow"),
            "unlockRiskVi": cinfo.get("unlockRiskVi", ""),
            "zoneEval": ze,
            "trend4h": t4,
            "entryTrigger": et,
            "priorityKey": priority_key,
        }

    def calc_portfolio(mode_key: str) -> dict[str, float]:
        total_w = sum(float(a.get(mode_key) or 0) for a in cfg["assets"])
        if total_w <= 0 or not has_research:
            return {
                "spotBase": 0.0,
                "spotBull": 0.0,
                "spotRealizedBase": 0.0,
                "blendedBase": 0.0,
                "blendedBull": 0.0,
                "blendedRealizedBase": 0.0,
                "blendedGainPct": 0.0,
            }
        sb = su = sr = bb = bu = br = 0.0
        for a in cfg["assets"]:
            w = float(a.get(mode_key) or 0) / total_w
            if w <= 0:
                continue
            cm = per_coin[a["symbol"]]
            m_sb = cm["spotMults"]["base"] or 0.0
            m_su = cm["spotMults"]["bull"] or 0.0
            m_bb = cm["blendedMults"]["base"] or 0.0
            m_bu = cm["blendedMults"]["bull"] or 0.0
            sb += w * m_sb
            su += w * m_su
            sr += w * calc_realized_tp_mult(m_sb, a.get("tpMultiples"), a.get("tpSellPcts"))
            bb += w * m_bb
            bu += w * m_bu
            br += w * calc_realized_tp_mult(m_bb, a.get("tpMultiples"), a.get("tpSellPcts"))
        gain_pct = ((bb - sb) / sb * 100.0) if sb > 0 else 0.0
        return {
            "spotBase": sb,
            "spotBull": su,
            "spotRealizedBase": sr,
            "blendedBase": bb,
            "blendedBull": bu,
            "blendedRealizedBase": br,
            "blendedGainPct": gain_pct,
        }

    sol_asset = next((a for a in cfg["assets"] if a["symbol"] == "SOL"), {})
    ray_asset = next((a for a in cfg["assets"] if a["symbol"] == "RAY"), {})
    zec_asset = next((a for a in cfg["assets"] if a["symbol"] == "ZEC"), {})

    return {
        "hasResearch": has_research,
        "coins": per_coin,
        "portfolio": {
            "4060": calc_portfolio("weight4060"),
            "9Alt": calc_portfolio("weight9Alt"),
        },
        "tierWeights": {
            "4060": tier_weights_4060,
            "9Alt": tier_weights_9alt,
        },
        "riskCaps": {
            "solRay4060": int(sol_asset.get("weight4060", 0)) + int(ray_asset.get("weight4060", 0)),
            "solRay9Alt": int(sol_asset.get("weight9Alt", 0)) + int(ray_asset.get("weight9Alt", 0)),
            "zec4060": int(zec_asset.get("weight4060", 0)),
            "zec9Alt": int(zec_asset.get("weight9Alt", 0)),
        },
    }


def classify_buy_zone(price: float, zones: dict[str, float]) -> str | None:
    if price is None or price <= 0:
        return None
    if price <= zones["deep"]:
        return "🔴 VÙNG 3 (Chiết khấu sâu / Capitulation)"
    if price <= zones["main"]:
        return "🟠 VÙNG 2 (Tích lũy chính)"
    if price <= zones["probe"]:
        return "🟡 VÙNG 1 (Thăm dò)"
    return None


def get_active_btc_tranche(btc_price: float, tranches: list[dict[str, Any]]) -> str:
    if btc_price is None or btc_price <= 0:
        return "Chưa có dữ liệu giá BTC"
    for t in tranches:
        bmin, bmax = t.get("btcMin"), t.get("btcMax")
        if bmin is None or bmax is None:
            continue
        if bmin <= btc_price <= bmax:
            return f"{t['name']} ({t['pct']}% vốn)"
    if btc_price > 48000:
        return "Ngoài vùng (> $48k — chờ chỉnh)"
    return "Đợt 4 — Capitulation (< $30k)"


def compute_portfolio_status(cfg: dict[str, Any], prices: dict[str, dict[str, Any]]) -> dict[str, Any]:
    mode = cfg["meta"].get("mode", "4060")
    fx = float(cfg["meta"].get("fxVndPerUsd", 25500))
    total_cost_vnd = 0.0
    total_val_vnd = 0.0
    rebalance_alerts: list[str] = []
    tp_alerts: list[str] = []
    buy_zone_syms: list[tuple[str, float, str]] = []

    asset_values: dict[str, float] = {}
    held_positions: list[dict[str, Any]] = []
    for a in cfg["assets"]:
        sym = a["symbol"]
        w = a["weight4060"] if mode == "4060" else a["weight9Alt"]
        raw_p = (prices.get(sym) or {}).get("price")
        p = float(raw_p) if (raw_p is not None and float(raw_p) > 0) else 0.0
        qty = float(a.get("holdingQty") or 0)
        entry = float(a.get("avgEntryUsd") or 0)

        if w > 0 and p > 0:
            z = classify_buy_zone(p, a["buyZones"])
            if z:
                buy_zone_syms.append((sym, p, z))

        if qty > 0 and entry > 0 and p > 0:
            val_usd = qty * p
            cost_usd = qty * entry
            val_vnd = val_usd * fx
            cost_vnd = cost_usd * fx
            total_val_vnd += val_vnd
            total_cost_vnd += cost_vnd
            asset_values[sym] = val_vnd
            held_positions.append({
                "symbol": sym,
                "qty": qty,
                "avgEntryUsd": entry,
                "price": p,
                "costUsd": cost_usd,
                "valUsd": val_usd,
                "costVnd": cost_vnd,
                "valVnd": val_vnd,
                "pnlPct": ((p - entry) / entry * 100.0) if entry > 0 else 0.0,
            })
            mult = p / entry
            for m, sell_p in zip(a["tpMultiples"], a["tpSellPcts"]):
                if mult >= m:
                    tp_alerts.append(
                        f"🎯 <b>{sym}</b> đạt <b>{mult:.2f}x</b> (vượt mốc x{m} → xem xét chốt {sell_p}%)"
                    )
                    break

    if total_val_vnd > 0:
        for a in cfg["assets"]:
            sym = a["symbol"]
            target_w = (a["weight4060"] if mode == "4060" else a["weight9Alt"]) / 100.0
            actual_w = asset_values.get(sym, 0.0) / total_val_vnd
            drift = (actual_w - target_w) * 100.0
            if abs(drift) >= 5.0:
                direction = "VƯỢT" if drift > 0 else "THIẾU"
                rebalance_alerts.append(
                    f"⚖️ <b>{sym}</b>: Thực tế {actual_w*100:.1f}% vs Mục tiêu {target_w*100:.1f}% ({direction} {abs(drift):.1f}%)"
                )

    return {
        "hasHoldings": total_val_vnd > 0,
        "totalCostVnd": total_cost_vnd,
        "totalValVnd": total_val_vnd,
        "totalCostUsd": total_cost_vnd / fx if fx > 0 else 0.0,
        "totalValUsd": total_val_vnd / fx if fx > 0 else 0.0,
        "pnlVnd": total_val_vnd - total_cost_vnd,
        "pnlPct": ((total_val_vnd - total_cost_vnd) / total_cost_vnd * 100.0) if total_cost_vnd > 0 else 0.0,
        "heldPositions": held_positions,
        "buyZoneSyms": buy_zone_syms,
        "zoneHits": [f"• <b>{s}</b> ({fmt_usd(pr)}): {zl}" for s, pr, zl in buy_zone_syms],
        "tpAlerts": tp_alerts,
        "rebalanceAlerts": rebalance_alerts,
    }


def _short_trend_label(trend_dict: dict[str, str] | None) -> str:
    raw = (trend_dict or {}).get("label", "--")
    short = raw.split("(")[0].strip() if "(" in raw else raw
    return esc_html(short)


def format_coin_block(asset: dict[str, Any], p: dict[str, Any], report_type: str) -> str:
    """Format a compact 4-line mobile technical card per coin preserving EMA20/4H/Vol/OB/OI/Trend."""
    sym = asset["symbol"]
    ch = float(p.get("change30d", 0.0) if report_type == "monthly" else (p.get("change7d", 0.0) if report_type == "weekly" else p.get("change24h", 0.0)))
    ch_lbl = "30d" if report_type == "monthly" else ("7d" if report_type == "weekly" else "24h")
    ch_arrow = "▲" if ch >= 0 else "▼"

    raw_p = p.get("price")
    live_p = float(raw_p) if (raw_p is not None and float(raw_p) > 0) else None
    ze = (p.get("zoneEval") or evaluate_buy_wait_zones(live_p, asset["buyZones"], p.get("rsi14"))) if live_p else {"emoji": "🟡"}
    light_icon = ze.get("emoji", "🟡")

    rsi_parts = []
    if p.get("rsi14") is not None:
        rsi_parts.append(f"1D:<b>{float(p['rsi14']):.0f}</b>")
    if p.get("rsi14_4h") is not None:
        rsi_parts.append(f"4H:<b>{float(p['rsi14_4h']):.0f}</b>")
    rsi_str = f" | RSI {'/'.join(rsi_parts)}" if rsi_parts else ""

    ema_line = (
        f"  1D EMA20/50/200: <code>{fmt_usd(p.get('ema20'))} / "
        f"{fmt_usd(p.get('ema50'))} / {fmt_usd(p.get('ema200'))}</code>"
    )
    vol_ratio = p.get("volRatio20d")
    vol_tag = f" ({float(vol_ratio):.1f}x)" if vol_ratio is not None else ""
    ema4h_line = (
        f"  4H EMA20/50: <code>{fmt_usd(p.get('ema20_4h'))} / "
        f"{fmt_usd(p.get('ema50_4h'))}</code> · "
        f"Vol24h: <code>{fmt_compact_usd(p.get('vol24hUsd'))}</code>{vol_tag}"
    )

    ob = p.get("ob")
    ob_str = f"OB: <b>{float(ob['bidPct']):.0f}</b>/{float(ob['askPct']):.0f}%" if ob else "OB: --"
    oi_src = f"({esc_html(p['oiSource'])})" if p.get("oiSource") else ""
    oi_str = f"OI{oi_src}: <code>{fmt_compact_usd(p.get('oiUsd'))}</code>"
    trend_lbl = _short_trend_label(p.get("trend"))

    return "\n".join([
        f"{light_icon} <b>{esc_html(sym)}</b> <code>{fmt_usd(live_p)}</code> ({ch_arrow} {fmt_pct(ch)} {ch_lbl}){rsi_str}",
        ema_line,
        ema4h_line,
        f"  {ob_str} · {oi_str} · Xu hướng: {trend_lbl}",
    ])


def _format_expandable_tech_sections(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    report_type: str,
) -> list[str]:
    """Return 2 collapsed <blockquote expandable> technical blocks (Core+Large-Cap and Mid-Cap)."""
    core_large = [a for a in cfg["assets"] if a.get("tier") in ("Core", "Large-Cap")]
    mid_cap = [a for a in cfg["assets"] if a.get("tier") == "Mid-Cap"]
    lbl_tf = "30D" if report_type == "monthly" else ("7D" if report_type == "weekly" else "1D/4H")

    blocks: list[str] = []
    if core_large:
        lines = [f"<blockquote expandable><b>📡 KỸ THUẬT {lbl_tf} — CORE &amp; LARGE-CAP ({len(core_large)} mã)</b>"]
        for a in core_large:
            lines.append(format_coin_block(a, prices.get(a["symbol"], {}), report_type))
        lines[-1] = lines[-1] + "</blockquote>"
        blocks.append("\n".join(lines))

    if mid_cap:
        lines = [f"<blockquote expandable><b>📡 KỸ THUẬT {lbl_tf} — MID-CAP ({len(mid_cap)} mã)</b>"]
        for a in mid_cap:
            lines.append(format_coin_block(a, prices.get(a["symbol"], {}), report_type))
        lines[-1] = lines[-1] + "</blockquote>"
        blocks.append("\n".join(lines))

    return blocks


def _format_btc_ath_line(btc_p: float | None, btc_ath: float) -> str:
    if btc_p is None or btc_p <= 0 or btc_ath <= 0:
        return "Cách ATH: <b>--</b>"
    if btc_p >= btc_ath:
        above_pct = (btc_p / btc_ath - 1.0) * 100.0
        return f"Vượt ATH: <b>+{above_pct:.1f}%</b>"
    dd_ath = (1.0 - btc_p / btc_ath) * 100.0
    return f"Cách ATH: <b>-{dd_ath:.1f}%</b> {make_bar(dd_ath, 100.0)}"


def _format_holdings_block(port: dict[str, Any], section_num: int, monthly: bool = False) -> str | None:
    if port["hasHoldings"]:
        title = f"{section_num}. 💼 DANH MỤC THỰC TẾ &amp; TÁI CÂN BẰNG" if monthly else f"{section_num}. 💼 DANH MỤC THỰC TẾ"
        cost_usd = port.get("totalCostUsd", 0.0)
        usd_tag = f" (<code>{fmt_usd(cost_usd)}</code>)" if cost_usd > 0 else ""
        lines = [
            f"<b>{title}</b>",
            f"• Vốn: <b>{fmt_vnd_trieu(port['totalCostVnd'])}</b>{usd_tag} → Hiện tại: <b>{fmt_vnd_trieu(port['totalValVnd'])}</b> (<b>{fmt_pct(port['pnlPct'])}</b>)",
        ]
        for pos in port.get("heldPositions", [])[:6]:
            q_str = f"{pos['qty']:.4f}".rstrip("0").rstrip(".") if pos["qty"] >= 1 else f"{pos['qty']:.6f}".rstrip("0").rstrip(".")
            lines.append(
                f"  · <b>{esc_html(pos['symbol'])}</b>: <code>{q_str}</code> @ <code>{fmt_usd(pos['avgEntryUsd'])}</code> → <code>{fmt_usd(pos['price'])}</code> (<b>{fmt_pct(pos['pnlPct'])}</b>)"
            )
        if len(port.get("heldPositions", [])) > 6:
            lines.append(f"  · <i>+{len(port['heldPositions']) - 6} mã khác — gõ <code>/danhmuc</code> để xem đủ</i>")
        if port["tpAlerts"]:
            lines.extend(port["tpAlerts"])
        if port["rebalanceAlerts"]:
            lines.extend(port["rebalanceAlerts"])
        return "\n".join(lines)
    if monthly:
        return "\n".join([
            f"<b>{section_num}. 💼 DANH MỤC THỰC TẾ &amp; TÁI CÂN BẰNG</b>",
            "• Chưa có lệnh mua nào — chạm nút <b>💵 Nhập tiền</b> bên dưới để ghi lệnh đầu tiên.",
        ])
    return None


def _short_trigger_hint(et_code: str, zone_status: str) -> str:
    if et_code == "buy_now":
        return "🎯 4H xác nhận"
    if et_code == "buy_split_oversold":
        return "⚡ 4H quá bán (rải mua)"
    if et_code == "buy_cautious":
        return "⚠️ 4H rơi (mua 50% + Limit)"
    if et_code == "buy_pullback":
        return "✅ Canh test EMA20 4H"
    if zone_status == "deep":
        return "🔥 Vùng sâu nhất"
    if zone_status == "main":
        return "✅ Vùng mua chính"
    return "✅ Vùng thăm dò"


def _red_risk_note(sym: str, cm: dict[str, Any]) -> str:
    if sym == "HYPE":
        circ = cm.get("circPctNow")
        circ_txt = f"{circ:.1f}%" if circ is not None else "25%"
        return f"FDV ~$66.8B, mới {circ_txt} lưu hành (unlock lớn)"
    if sym == "ZEC":
        return "Tăng nóng ~105x · Rủi ro EU 10/07/27 &amp; sàn VN"
    unlock = cm.get("unlockRiskVi")
    if unlock:
        return esc_html(unlock)
    return "Đang tăng nóng trên vùng mua — tuyệt đối không FOMO"


def _build_daily_report(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime,
    cr: dict[str, Any] | None,
    metrics: dict[str, Any],
    port: dict[str, Any],
) -> str:
    meta = cfg["meta"]
    mode_label = "40/60 Chuẩn" if meta.get("mode", "4060") == "4060" else "100% 9 Altcoin"
    btc_data = prices.get("BTC") or {}
    eth_data = prices.get("ETH") or {}
    btc_p = metrics["coins"]["BTC"]["livePrice"]
    eth_p = metrics["coins"]["ETH"]["livePrice"]
    btc_ath = float(meta.get("btcAthUsd", 126080))
    eth_btc = (eth_p / btc_p) if (btc_p and eth_p) else 0.0
    tranche_status = get_active_btc_tranche(btc_p, cfg["tranches"])

    phase_title = "Pha 1: Tích lũy Đáy Bear"
    if isinstance(cr, dict):
        phases = cr.get("rotationPhases") or []
        active_p = next((p for p in phases if p.get("status") == "active"), None)
        if active_p and active_p.get("titleVi"):
            phase_title = active_p["titleVi"]

    btc_24h = float(btc_data.get("change24h") or 0.0)
    btc_7d = float(btc_data.get("change7d") or 0.0)
    btc_arrow = "▲" if btc_24h >= 0 else "▼"

    macro_lines = [
        "<blockquote><b>🌍 1. VĨ MÔ &amp; VỊ TRÍ CHU KỲ</b>",
        f"• <b>BTC</b> <code>{fmt_usd(btc_p)}</code> ({btc_arrow} {fmt_pct(btc_24h)} 24h | {fmt_pct(btc_7d)} 7d)",
        f"• {_format_btc_ath_line(btc_p, btc_ath)} · ETH/BTC <code>{eth_btc:.4f}</code>",
    ]
    if macro.get("fngValue") is not None:
        fng_val = int(macro["fngValue"])
        fng_cls = esc_html(macro.get("fngClass") or "")
        macro_lines.append(f"• F&amp;G: <b>{fng_val}/100</b> ({fng_cls}) {make_bar(fng_val, 100.0)}")
    if macro.get("btcDominance") is not None:
        mcap_t = float(macro.get("totalMcapUsd") or 0.0) / 1e12
        macro_lines.append(f"• Vốn hóa: <b>${mcap_t:.2f}T</b> · BTC.D: <b>{float(macro['btcDominance']):.1f}%</b>")
    macro_lines.append(f"• VA 2027: <b>{esc_html(tranche_status)}</b></blockquote>")

    # Classify coins by traffic light and sort by strategy priority
    coins_all = list(metrics["coins"].values())
    greens = sorted([c for c in coins_all if c["zoneEval"].get("light") == "green"], key=lambda x: x["priorityKey"])
    yellows = sorted([c for c in coins_all if c["zoneEval"].get("light") == "yellow"], key=lambda x: (-(x["spotMults"]["base"] or 0.0), -x["reboundScore"]))
    reds = sorted([c for c in coins_all if c["zoneEval"].get("light") == "red"], key=lambda x: -(x["zoneEval"].get("pctAboveProbe") or 0.0))

    blocks: list[str] = [
        "\n".join([
            f"<b>📊 CRYPTO NGÀY • {now.strftime('%d/%m %H:%M ICT')}</b>",
            f"<i>{esc_html(phase_title)} • Chế độ {esc_html(mode_label)}</i>",
        ]),
        "\n".join(macro_lines),
    ]

    # 2. Priority Buy Queue (Green)
    g_lines = [
        f"<b>🟢 2. ƯU TIÊN MUA NGAY ({len(greens)} mã)</b>",
        "<i>Xếp theo xác nhận 4H &amp; tiềm năng bật tăng</i>",
    ]
    if greens:
        for idx, c in enumerate(greens, start=1):
            sym = c["symbol"]
            ch24 = float(c["priceData"].get("change24h") or 0.0)
            arr = "▲" if ch24 >= 0 else "▼"
            base_m = c["spotMults"]["base"]
            bar = make_upside_bar(base_m)
            peak_m = c["peakRecoveryMult"]
            if c["abovePriorPeak"]:
                peak_txt = "≥ đỉnh cũ"
            elif peak_m is not None:
                peak_txt = f"{fmt_mult_short(peak_m)} đỉnh cũ"
            else:
                peak_txt = "-- đỉnh cũ"
            trig_hint = _short_trigger_hint(c["entryTrigger"].get("code", ""), c["zoneEval"].get("status", ""))
            probe_usd = fmt_usd(c["asset"]["buyZones"].get("probe"))
            g_lines.append(f"{idx}. 🟢 <b>{sym}</b> <code>{fmt_usd(c['livePrice'])}</code> ({arr} {fmt_pct(ch24)})")
            if base_m is not None:
                g_lines.append(f"   {bar} <b>{fmt_mult_short(base_m)}</b> cơ sở · {peak_txt}")
            g_lines.append(f"   {trig_hint} · Mua ≤<code>{probe_usd}</code>")
    else:
        g_lines.append("• Chưa có mã nào về vùng 🟢 — giữ kỷ luật chờ chỉnh.")
    blocks.append("\n".join(g_lines))

    # 3. Watchlist (Yellow)
    y_lines = [f"<b>🟡 3. CHỜ CHỈNH VỀ VÙNG MUA ({len(yellows)} mã)</b>"]
    if yellows:
        for c in yellows:
            sym = c["symbol"]
            base_m = c["spotMults"]["base"]
            probe_usd = fmt_usd(c["asset"]["buyZones"].get("probe"))
            if base_m is not None:
                y_lines.append(
                    f"• 🟡 <b>{sym}</b> <code>{fmt_usd(c['livePrice'])}</code> · {make_upside_bar(base_m)} <b>{fmt_mult_short(base_m)}</b> cs · Chờ ≤<code>{probe_usd}</code>"
                )
            else:
                y_lines.append(f"• 🟡 <b>{sym}</b> <code>{fmt_usd(c['livePrice'])}</code> · Chờ ≤<code>{probe_usd}</code>")
    else:
        y_lines.append("• Không có mã ở vùng chờ.")
    blocks.append("\n".join(y_lines))

    # 4. Do Not Chase (Red)
    r_lines = [f"<b>🔴 4. ĐỨNG NGOÀI — KHÔNG FOMO ({len(reds)} mã)</b>"]
    if reds:
        for c in reds:
            sym = c["symbol"]
            pct_ab = float(c["zoneEval"].get("pctAboveProbe") or 0.0)
            spot_b = c["spotMults"]["base"]
            blend_b = c["blendedMults"]["base"]
            main_usd = fmt_usd(c["asset"]["buyZones"].get("main"))
            if spot_b is not None and blend_b is not None:
                r_lines.append(
                    f"• 🔴 <b>{sym}</b> <code>{fmt_usd(c['livePrice'])}</code> (+{pct_ab:.0f}%) · {fmt_mult_short(spot_b)}→<b>{fmt_mult_short(blend_b)}</b> nếu ≤<code>{main_usd}</code>"
                )
            else:
                r_lines.append(f"• 🔴 <b>{sym}</b> <code>{fmt_usd(c['livePrice'])}</code> (+{pct_ab:.0f}%) · Chờ ≤<code>{main_usd}</code>")
            r_lines.append(f"  <i>{_red_risk_note(sym, c)}</i>")
    else:
        r_lines.append("• Không có mã quá nóng.")
    blocks.append("\n".join(r_lines))

    holdings_blk = _format_holdings_block(port, section_num=5, monthly=False)
    if holdings_blk:
        blocks.append(holdings_blk)

    blocks.extend(_format_expandable_tech_sections(cfg, prices, "daily"))
    blocks.append(
        "\n".join([
            "👇 <i>Nhập lệnh mua/bán trực tiếp: chạm <b>💵 Nhập tiền</b> hoặc gõ <code>/nhap</code> (VD: <code>mua 100$ SOL 60</code>). Nút 🟢 mở thẳng app Binance.</i>",
            "<i>⚠️ Mô hình chu kỳ &amp; kỹ thuật hỗ trợ kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>",
        ])
    )
    return "\n\n".join(blocks)


def _build_weekly_report(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime,
    cr: dict[str, Any] | None,
    metrics: dict[str, Any],
    port: dict[str, Any],
) -> str:
    meta = cfg["meta"]
    mode_label = "40/60 Chuẩn" if meta.get("mode", "4060") == "4060" else "100% 9 Altcoin"

    blocks: list[str] = [
        "\n".join([
            "<b>📈 BẢN ĐỒ TIỀM NĂNG CHU KỲ TUẦN (2027–2029)</b>",
            f"<i>{now.strftime('%d/%m/%Y %H:%M ICT')} • Chế độ {esc_html(mode_label)}</i>",
        ])
    ]

    # 1. Historical BTC Cycles (<pre> <= 34 chars, zero emojis)
    hist_rows = []
    hist_list = (cr.get("historicalBtcCycles") if isinstance(cr, dict) else None) or []
    if len(hist_list) >= 3:
        bar_map = {"cycle_1": "▓▓▓▓▓", "cycle_2": "▓▓▓░░", "cycle_3": "▓▓░░░"}
        short_period = {"cycle_1": "15-17", "cycle_2": "18-21", "cycle_3": "22-25", "cycle_4": "26-29"}
        for idx, cyc in enumerate(hist_list, start=1):
            cid = cyc.get("id", f"cycle_{idx}")
            per = short_period.get(cid, str(cyc.get("period", ""))[:5])
            if cyc.get("isProjected"):
                hist_rows.append(f"CK{idx} {per}  ~4-6x (Dự phóng)")
            else:
                mult = float(cyc.get("troughToPeakMult") or 0.0)
                mult_s = f"{mult:.0f}x" if mult >= 100 else f"{mult:.1f}x"
                dd = abs(float(cyc.get("bearDrawdownPct") or 0.0))
                bar = bar_map.get(cid, make_bar(mult, 120.0))
                hist_rows.append(f"CK{idx} {per} {mult_s:>5}  DD -{dd:.0f}% {bar}")
    else:
        hist_rows = [
            "CK1 15-17  116x  DD -84% ▓▓▓▓▓",
            "CK2 18-21 21.9x  DD -78% ▓▓▓░░",
            "CK3 22-25  8.1x  DD -68% ▓▓░░░",
            "CK4 26-29  ~4-6x (Dự phóng)",
        ]

    blocks.append(
        "\n".join([
            "<b>1. QUY LUẬT CHU KỲ BTC (2015–2029)</b>",
            "<pre>" + esc_html("\n".join(hist_rows)) + "</pre>",
            "<i>Lợi suất BTC giảm dần theo vốn hóa (~$1T); cơ hội 6x–18x nằm ở Altcoin chiết khấu sâu &amp; gom đúng vùng.</i>",
        ])
    )

    # 2. Full 11-Coin 4-Tier Rebound Ranking Matrix (<pre> <= 34 chars, zero emojis)
    tier_order = [
        ("beta", "-- MID-CAP BẬT MẠNH --"),
        ("large", "-- LARGE-CAP TĂNG TRƯỞNG --"),
        ("core", "-- MỎ NEO CORE --"),
        ("watch", "-- NÓNG / CHỜ CHIẾT KHẤU --"),
    ]
    mat_lines = ["MÃ     GIÁ  ĐỈNH   CS   LQ BẬT"]
    for tier_id, tier_hdr in tier_order:
        t_coins = [c for c in metrics["coins"].values() if c["tier"] == tier_id]
        if not t_coins:
            continue
        t_coins.sort(key=lambda x: (-(x["spotMults"]["base"] or 0.0), -x["reboundScore"]))
        mat_lines.append(tier_hdr)
        for c in t_coins:
            sym = c["symbol"]
            px = fmt_px_short(c["livePrice"])
            pk = ">=ĐC" if c["abovePriorPeak"] else fmt_mult_short(c["peakRecoveryMult"])
            cs = fmt_mult_short(c["spotMults"]["base"])
            lq = fmt_mult_short(c["spotMults"]["bull"])
            bar = make_upside_bar(c["spotMults"]["base"])
            mat_lines.append(f"{sym:<4} {px:>5} {pk:>5} {cs:>4} {lq:>4} {bar}")

    blocks.append(
        "\n".join([
            "<b>2. XẾP HẠNG TIỀM NĂNG BẬT TĂNG 11 MÃ</b>",
            "<i>(ĐỈNH=x về đỉnh cũ · CS=Cơ sở · LQ=Lạc quan)</i>",
            "<pre>" + esc_html("\n".join(mat_lines)) + "</pre>",
        ])
    )

    # 3. 10x-20x Reality Check: Spot vs 5-Tranche Blended
    p40 = metrics["portfolio"]["4060"]
    p9 = metrics["portfolio"]["9Alt"]
    port_lines = [
        "CHIẾN LƯỢC    CƠSỞ LQUAN   TP",
        f"{'40/60 Spot':<12} {fmt_mult_1d(p40['spotBase']):>5} {fmt_mult_1d(p40['spotBull']):>5} {fmt_mult_1d(p40['spotRealizedBase']):>4}",
        f"{'40/60 Gom 5Đ':<12} {fmt_mult_1d(p40['blendedBase']):>5} {fmt_mult_1d(p40['blendedBull']):>5} {fmt_mult_1d(p40['blendedRealizedBase']):>4}",
        f"{'9-Alt Spot':<12} {fmt_mult_1d(p9['spotBase']):>5} {fmt_mult_1d(p9['spotBull']):>5} {fmt_mult_1d(p9['spotRealizedBase']):>4}",
        f"{'9-Alt Gom 5Đ':<12} {fmt_mult_1d(p9['blendedBase']):>5} {fmt_mult_1d(p9['blendedBull']):>5} {fmt_mult_1d(p9['blendedRealizedBase']):>4}",
    ]
    g40 = max(0.0, p40["blendedGainPct"])
    g9 = max(0.0, p9["blendedGainPct"])
    gain_lo, gain_hi = min(g40, g9), max(g40, g9)
    blocks.append(
        "\n".join([
            "<b>3. THỰC TẾ 10x–20x: SPOT vs GOM 5 ĐỢT</b>",
            "<pre>" + esc_html("\n".join(port_lines)) + "</pre>",
            f"• Gom chuẩn 5 Đợt tăng hiệu suất <b>+{gain_lo:.0f}% đến +{gain_hi:.0f}%</b> so với mua 1 cục (nhờ không FOMO mã 🔴).",
            "• <b>TP</b> = bội số thực nhận sau thang chốt 5 nấc + trailing stop 70% khi gãy EMA21 tuần.",
        ])
    )

    # 4. 4-Phase 2026-2029 Roadmap
    phase_lines = ["<b>4. LỘ TRÌNH CHIẾN LƯỢC 4 PHA (2026–2029)</b>"]
    phases = (cr.get("rotationPhases") if isinstance(cr, dict) else None) or []
    if len(phases) >= 4:
        summaries = {
            "phase1": "Tích lũy Đợt 1–4, chỉ mua 🟢 + lọc 4H.",
            "phase2": "Fallback 30/09/27 → Đợt 5 trước Halving 04/28.",
            "phase3": "BTC vượt ATH, xoay vòng Large-Cap, chốt Nấc 1–2.",
            "phase4": "Altseason cao trào, chốt Nấc 3–5, thoát khi gãy EMA21W.",
        }
        for p in phases:
            pid = p.get("id", "")
            is_act = p.get("status") == "active"
            marker = "▶" if is_act else "○"
            win = p.get("window", "")
            order = p.get("order", "")
            act_tag = f"Đang ở đây • {win}" if is_act else win
            desc = summaries.get(pid) or p.get("capitalFlowVi", "")
            phase_lines.append(f"{marker} <b>Pha {order} ({esc_html(act_tag)}):</b> {esc_html(desc)}")
    else:
        phase_lines.extend([
            "▶ <b>Pha 1 (Đang ở đây • Q4/26–09/27):</b> Tích lũy Đợt 1–4, chỉ mua 🟢 + lọc 4H.",
            "○ <b>Pha 2 (Q4/27–Q2/28):</b> Fallback 30/09/27 → Đợt 5 trước Halving 04/28.",
            "○ <b>Pha 3 (Q3/28–Q1/29):</b> BTC vượt ATH, xoay vòng Large-Cap, chốt Nấc 1–2.",
            "○ <b>Pha 4 (Q2–Q4/29):</b> Altseason cao trào, chốt Nấc 3–5, thoát khi gãy EMA21W.",
        ])
    blocks.append("\n".join(phase_lines))

    # 5. Weekly Traffic-Light & Risk Flags
    coins_all = list(metrics["coins"].values())
    greens = sorted([c for c in coins_all if c["zoneEval"].get("light") == "green"], key=lambda x: x["priorityKey"])
    yellows = sorted([c for c in coins_all if c["zoneEval"].get("light") == "yellow"], key=lambda x: -(x["spotMults"]["base"] or 0.0))
    reds = sorted([c for c in coins_all if c["zoneEval"].get("light") == "red"], key=lambda x: -(x["zoneEval"].get("pctAboveProbe") or 0.0))

    g_txt = ", ".join(c["symbol"] for c in greens) if greens else "Chưa có"
    y_txt = ", ".join(c["symbol"] for c in yellows) if yellows else "Không có"
    r_txt = ", ".join(f"{c['symbol']} (+{float(c['zoneEval'].get('pctAboveProbe') or 0):.0f}%)" for c in reds) if reds else "Không có"
    hype_circ = metrics["coins"].get("HYPE", {}).get("circPctNow") or 24.8
    sui_circ = metrics["coins"].get("SUI", {}).get("circPctNow") or 41.6
    sol_ray = metrics["riskCaps"]["solRay4060"]

    blocks.append(
        "\n".join([
            "<b>5. 🚦 ĐÈN TUẦN &amp; CẢNH BÁO RỦI RO</b>",
            f"🟢 <b>MUA ({len(greens)}):</b> {esc_html(g_txt)}",
            f"🟡 <b>CHỜ ({len(yellows)}):</b> {esc_html(y_txt)}",
            f"🔴 <b>ĐỨNG NGOÀI ({len(reds)}):</b> {esc_html(r_txt)}",
            f"• <b>HYPE:</b> FDV $66.8B, mới {float(hype_circ):.1f}% lưu hành — chờ rũ sau unlock ≤<code>$45</code>.",
            f"• <b>SUI:</b> Mới {float(sui_circ):.1f}% lưu hành — ưu tiên gom sau ngày unlock đầu tháng.",
            f"• <b>SOL + RAY:</b> Giữ trần tổng ≤ <b>15%</b> (hiện tại 40/60: <b>{sol_ray}%</b>).",
            "• <b>ZEC:</b> EU cấm 10/07/2027 &amp; rủi ro sàn VN — không mua đuổi &gt;<code>$480</code>.",
        ])
    )

    holdings_blk = _format_holdings_block(port, section_num=6, monthly=False)
    if holdings_blk:
        blocks.append(holdings_blk)

    blocks.extend(_format_expandable_tech_sections(cfg, prices, "weekly"))
    blocks.append(
        "\n".join([
            "👇 <i>Nhập lệnh mua/bán trực tiếp: chạm <b>💵 Nhập tiền</b> hoặc gõ <code>/nhap</code> (VD: <code>mua 100$ SOL 60</code>). Nút 🟢 mở thẳng app Binance.</i>",
            "<i>⚠️ Mô hình chu kỳ &amp; kỹ thuật hỗ trợ kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>",
        ])
    )
    return "\n\n".join(blocks)


def _build_monthly_report(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime,
    cr: dict[str, Any] | None,
    metrics: dict[str, Any],
    port: dict[str, Any],
) -> str:
    meta = cfg["meta"]
    mode_label = "40/60 Chuẩn" if meta.get("mode", "4060") == "4060" else "100% 9 Altcoin"
    btc_data = prices.get("BTC") or {}
    btc_p = metrics["coins"]["BTC"]["livePrice"]
    eth_p = metrics["coins"]["ETH"]["livePrice"]
    btc_ath = float(meta.get("btcAthUsd", 126080))
    eth_btc = (eth_p / btc_p) if (btc_p and eth_p) else 0.0
    btc_30d = float(btc_data.get("change30d") or 0.0)

    today = now.date()
    fallback_date = dt.date(2027, 9, 30)
    eu_ban_date = dt.date(2027, 7, 10)
    halving_date = dt.date(2028, 4, 15)

    days_fallback = (fallback_date - today).days
    days_eu = (eu_ban_date - today).days
    months_halving = max(0, int(round((halving_date - today).days / 30.4375)))

    fb_txt = f"còn <b>{days_fallback} ngày</b>" if days_fallback > 0 else "<b>Đã đến mốc Fallback</b>"
    eu_txt = f"còn <b>{days_eu} ngày</b>" if days_eu > 0 else "<b>Đã có hiệu lực</b>"
    hv_txt = f"còn <b>~{months_halving} tháng</b>" if months_halving > 0 else "<b>Đã qua mốc Halving</b>"

    btcd = macro.get("btcDominance")
    btcd_str = f"<b>{float(btcd):.1f}%</b>" if btcd is not None else "<b>--</b>"
    fng_val = macro.get("fngValue")
    if fng_val is not None:
        fng_str = f"<b>{int(fng_val)}/100</b> ({esc_html(macro.get('fngClass') or '')}) {make_bar(int(fng_val), 100.0)}"
    else:
        fng_str = "<b>--</b>"

    scorecard = "\n".join([
        "<blockquote><b>🌍 1. THẺ ĐIỂM CHU KỲ &amp; XOAY VÒNG VỐN</b>",
        f"• <b>BTC</b> <code>{fmt_usd(btc_p)}</code> ({fmt_pct(btc_30d)} 30d) · {_format_btc_ath_line(btc_p, btc_ath)}",
        f"• <b>BTC.D:</b> {btcd_str} (Pha 1: 52–62% · Altseason &lt;48%)",
        f"• <b>F&amp;G:</b> {fng_str} · ETH/BTC <code>{eth_btc:.4f}</code>",
        "• <b>Mốc kỷ luật:</b>",
        f"  ⏳ Fallback 30/09/2027: {fb_txt}",
        f"  ⛏️ Halving ~04/2028: {hv_txt}",
        f"  ⚖️ EU cấm Privacy 10/07/2027: {eu_txt}</blockquote>",
    ])

    # 2. 4-Tier Allocation Audit & TP Discipline (<pre> <= 34 chars, zero emojis)
    tw40 = metrics["tierWeights"]["4060"]
    tw9 = metrics["tierWeights"]["9Alt"]
    tier_rows = [
        "TẦNG CHIẾN LƯỢC   40/60  9-ALT",
        f"{'● Mỏ neo Core':<18} {tw40['core']:>3}%   {tw9['core']:>3}%",
        f"{'■ Large-Cap':<18} {tw40['large']:>3}%   {tw9['large']:>3}%",
        f"{'◆ Mid-Cap Bật mạnh':<18} {tw40['beta']:>3}%   {tw9['beta']:>3}%",
        f"{'▲ Nóng / Đặc biệt':<18} {tw40['watch']:>3}%   {tw9['watch']:>3}%",
    ]
    sr40 = metrics["riskCaps"]["solRay4060"]
    zec40 = metrics["riskCaps"]["zec4060"]
    sr_ok = "≤15% ✅" if sr40 <= 15 else "&gt;15% ⚠️"
    zec_ok = "≤5% ✅" if zec40 <= 5 else "&gt;5% ⚠️"

    p40 = metrics["portfolio"]["4060"]
    p9 = metrics["portfolio"]["9Alt"]

    audit_blk = "\n".join([
        "<b>2. KIỂM TOÁN 4 TẦNG TỶ TRỌNG &amp; KỶ LUẬT TP</b>",
        "<pre>" + esc_html("\n".join(tier_rows)) + "</pre>",
        f"• Kiểm tra trần rủi ro: <b>SOL+RAY = {sr40}%</b> ({sr_ok}) · <b>ZEC = {zec40}%</b> ({zec_ok})",
        f"• Kỷ luật chốt lời: 40/60 gom 5Đ cho <b>{fmt_mult_1d(p40['blendedBase'])} đỉnh → {fmt_mult_1d(p40['blendedRealizedBase'])} thực nhận</b> (9-Alt: <b>{fmt_mult_1d(p9['blendedBase'])} → {fmt_mult_1d(p9['blendedRealizedBase'])}</b>).",
        "• <b>4 Chỉ báo Đỉnh chu kỳ:</b> MVRV Z-Score nóng · F&amp;G &gt; 85 kéo dài · Retail FOMO · BTC tuần thủng EMA21.",
    ])

    holdings_blk = _format_holdings_block(port, section_num=3, monthly=True)

    legal_blk = "\n".join([
        "<b>🏛️ 4. CHECKLIST PHÁP LÝ VN &amp; BẢO MẬT THÁNG</b>",
        "• <b>NQ 05/2025 &amp; NĐ 284/2026:</b> Kiểm tra thông báo Bộ Tài chính về sàn cấp phép đầu tiên (mốc chuyển tiếp <b>6 tháng</b>, tránh phạt 30–50tr VND).",
        "• <b>NĐ 427/2026:</b> Lưu đầy đủ sao kê ngân hàng &amp; lịch sử lệnh <b>≥ $1,000/ngày</b>.",
        "• <b>ZEC &amp; Mid-Cap:</b> Đánh giá rủi ro không được niêm yết tại sàn VN 2027 &amp; lệnh cấm EU 10/07/2027.",
        "• <b>Bảo mật:</b> Kiểm tra ví lạnh, seed phrase offline &amp; 2FA.",
    ])

    blocks: list[str] = [
        "\n".join([
            "<b>🗓️ BÁO CÁO CHU KỲ &amp; PHÁP LÝ THÁNG</b>",
            f"<i>{now.strftime('%d/%m/%Y %H:%M ICT')} • Chế độ {esc_html(mode_label)}</i>",
        ]),
        scorecard,
        audit_blk,
    ]
    if holdings_blk:
        blocks.append(holdings_blk)
    blocks.append(legal_blk)
    blocks.extend(_format_expandable_tech_sections(cfg, prices, "monthly"))
    blocks.append(
        "\n".join([
            "👇 <i>Nhập lệnh mua/bán trực tiếp: chạm <b>💵 Nhập tiền</b> hoặc gõ <code>/nhap</code> (VD: <code>mua 100$ SOL 60</code>). Nút 🟢 mở thẳng app Binance.</i>",
            "<i>⚠️ Thông tin chu kỳ &amp; pháp lý mang tính tham khảo kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>",
        ])
    )
    return "\n\n".join(blocks)


def load_market_snapshot(path: Path | str) -> dict[str, Any] | None:
    """Safely load a prior market_snapshot.json for 4H delta comparison; return None if missing/corrupt."""
    try:
        p = Path(path)
        if not p.is_file():
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("assets"), dict):
            return data
        print(f"[WARN] Unexpected snapshot structure in {p}, ignoring comparison.", file=sys.stderr)
        return None
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARN] Could not read snapshot {path} for 4H delta: {exc}", file=sys.stderr)
        return None


def _short_4h_arrow(trend4h: dict[str, str] | None) -> str:
    code = (trend4h or {}).get("code", "unknown")
    mapping = {
        "hot_up": "4H 🔥",
        "up": "4H ↗️",
        "turning_up": "4H ↗️",
        "rebound": "4H ↗️",
        "pullback": "4H ↘️",
        "oversold_down": "4H ⚡",
        "down": "4H 🔻",
    }
    return mapping.get(code, "4H --")


def _light_emoji(light: str | None) -> str:
    return {"green": "🟢", "yellow": "🟡", "red": "🔴"}.get(str(light or ""), "🟡")


def compute_4h_changes(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    prev_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare live prices & traffic-light signals against prior snapshot for 4H pulse highlights."""
    prev_assets = (prev_snapshot or {}).get("assets") if isinstance(prev_snapshot, dict) else None
    prev_assets = prev_assets if isinstance(prev_assets, dict) else {}
    prev_updated = (prev_snapshot or {}).get("updatedAt") if isinstance(prev_snapshot, dict) else None

    deltas: dict[str, float | None] = {}
    flips: list[dict[str, Any]] = []
    big_moves: list[dict[str, Any]] = []
    extreme_rsi: list[dict[str, Any]] = []
    newly_green: list[str] = []

    for asset in cfg["assets"]:
        sym = asset["symbol"]
        cur = prices.get(sym) or {}
        prv = prev_assets.get(sym) if isinstance(prev_assets.get(sym), dict) else {}
        cur_p = cur.get("price")
        prv_p = prv.get("price")

        delta_pct: float | None = None
        if cur_p is not None and prv_p is not None and float(prv_p) > 0:
            delta_pct = (float(cur_p) - float(prv_p)) / float(prv_p) * 100.0
        elif cur.get("change4h") is not None:
            delta_pct = float(cur["change4h"])
        deltas[sym] = delta_pct

        cur_ze = cur.get("zoneEval") or (
            evaluate_buy_wait_zones(float(cur_p), asset["buyZones"], cur.get("rsi14"))
            if (cur_p is not None and float(cur_p) > 0)
            else {"light": "yellow"}
        )
        cur_light = cur_ze.get("light", "yellow")
        prv_ze = prv.get("zoneEval") if isinstance(prv.get("zoneEval"), dict) else None
        prv_light = prv_ze.get("light") if prv_ze else None

        if prv_light and prv_light != cur_light:
            flips.append({
                "symbol": sym,
                "from": prv_light,
                "to": cur_light,
                "price": float(cur_p) if cur_p else None,
                "probe": float(asset["buyZones"]["probe"]),
                "deltaPct": delta_pct,
                "trend4h": cur.get("trend4h"),
            })
            if cur_light == "green":
                newly_green.append(sym)
        elif delta_pct is not None and abs(delta_pct) >= 4.0:
            big_moves.append({
                "symbol": sym,
                "light": cur_light,
                "price": float(cur_p) if cur_p else None,
                "deltaPct": delta_pct,
            })

        rsi4 = cur.get("rsi14_4h")
        if rsi4 is not None and (float(rsi4) <= 30.0 or float(rsi4) >= 70.0):
            extreme_rsi.append({
                "symbol": sym,
                "rsi4h": float(rsi4),
                "kind": "oversold" if float(rsi4) <= 30.0 else "overbought",
            })

    big_moves.sort(key=lambda x: -abs(x["deltaPct"]))
    return {
        "hasPrevSnapshot": bool(prev_assets),
        "prevUpdatedAt": prev_updated,
        "deltas": deltas,
        "flips": flips,
        "bigMoves": big_moves,
        "extremeRsi": extreme_rsi,
        "newlyGreen": newly_green,
    }


def _build_4h_report(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime,
    metrics: dict[str, Any],
    port: dict[str, Any],
    prev_snapshot: dict[str, Any] | None = None,
) -> str:
    """Compact single-message 4H pulse optimized for quick iPhone scanning (<= 2,200 chars)."""
    changes = compute_4h_changes(cfg, prices, prev_snapshot)
    btc_p = metrics["coins"]["BTC"]["livePrice"]
    eth_p = metrics["coins"]["ETH"]["livePrice"]
    eth_btc = (eth_p / btc_p) if (btc_p and eth_p) else 0.0
    btc_delta = changes["deltas"].get("BTC")
    if btc_delta is not None:
        btc_delta_lbl = "4H" if (changes["hasPrevSnapshot"] or prices.get("BTC", {}).get("change4h") is not None) else "24H"
        btc_ch_str = f" ({fmt_pct(btc_delta)} / {btc_delta_lbl})"
    else:
        btc_24 = float((prices.get("BTC") or {}).get("change24h") or 0.0)
        btc_ch_str = f" ({fmt_pct(btc_24)} / 24H)"

    fng_val = macro.get("fngValue")
    fng_part = f" · F&amp;G <b>{int(fng_val)}/100</b>" if fng_val is not None else ""
    header = "\n".join([
        f"<b>⏱️ CẬP NHẬT 4H • {now.strftime('%d/%m %H:%M ICT')}</b>",
        f"<b>BTC</b> <code>{fmt_usd(btc_p)}</code>{btc_ch_str}{fng_part} · ETH/BTC <code>{eth_btc:.4f}</code>",
    ])

    # 1. Signal flips & notable 4H moves
    diff_lines = ["<b>🔄 BIẾN ĐỘNG &amp; ĐỔI ĐÈN SO VỚI LẦN TRƯỚC</b>"]
    if changes["flips"]:
        for fl in changes["flips"]:
            sym = esc_html(fl["symbol"])
            f_ic = _light_emoji(fl["from"])
            t_ic = _light_emoji(fl["to"])
            hint_parts = []
            if fl["to"] == "green":
                hint_parts.append(f"vào vùng mua ≤<code>{fmt_usd(fl['probe'])}</code>")
            elif fl["to"] == "red":
                hint_parts.append("tăng nóng — đứng ngoài")
            else:
                hint_parts.append("về vùng chờ")
            if fl["deltaPct"] is not None:
                hint_parts.append(fmt_pct(fl["deltaPct"]))
            t4_code = (fl.get("trend4h") or {}).get("code")
            if t4_code in ("rebound", "turning_up"):
                hint_parts.append("4H cắt lên EMA20")
            elif t4_code == "hot_up":
                hint_parts.append("4H nóng")
            elif t4_code == "down":
                hint_parts.append("4H giảm")
            diff_lines.append(f"• <b>{sym}</b>: {f_ic} → {t_ic} ({' · '.join(hint_parts)})")
    else:
        diff_lines.append("• Chưa có mã nào đổi đèn tín hiệu.")

    for mv in changes["bigMoves"][:3]:
        diff_lines.append(
            f"• Biến động mạnh: {_light_emoji(mv['light'])} <b>{esc_html(mv['symbol'])}</b> "
            f"<code>{fmt_usd(mv['price'])}</code> (<b>{fmt_pct(mv['deltaPct'])}</b>)"
        )
    for ex in changes["extremeRsi"][:3]:
        tag = "quá bán" if ex["kind"] == "oversold" else "quá mua"
        diff_lines.append(
            f"• RSI 4H {tag}: <b>{esc_html(ex['symbol'])}</b> (RSI <b>{ex['rsi4h']:.0f}</b>)"
        )

    # 2. Traffic-light groups
    coins_all = list(metrics["coins"].values())
    greens = sorted(
        [c for c in coins_all if c["zoneEval"].get("light") == "green"],
        key=lambda x: x["priorityKey"],
    )
    yellows = sorted(
        [c for c in coins_all if c["zoneEval"].get("light") == "yellow"],
        key=lambda x: (x["zoneEval"].get("pctAboveProbe") or 0.0),
    )
    reds = sorted(
        [c for c in coins_all if c["zoneEval"].get("light") == "red"],
        key=lambda x: -(x["zoneEval"].get("pctAboveProbe") or 0.0),
    )

    g_lines = [f"<b>🟢 MUA ĐƯỢC ({len(greens)} mã)</b>"]
    if greens:
        for c in greens:
            sym = c["symbol"]
            pd = c["priceData"]
            t4_short = _short_4h_arrow(c["trend4h"])
            rsi4 = pd.get("rsi14_4h")
            rsi_txt = f"RSI <b>{float(rsi4):.0f}</b>" if rsi4 is not None else "RSI --"
            dlt = changes["deltas"].get(sym)
            dlt_txt = f" ({fmt_pct(dlt)})" if dlt is not None else ""
            probe_usd = fmt_usd(c["asset"]["buyZones"].get("probe"))
            g_lines.append(
                f"• <b>{esc_html(sym)}</b> <code>{fmt_usd(c['livePrice'])}</code>{dlt_txt} | "
                f"{t4_short} | {rsi_txt} | ≤<code>{probe_usd}</code>"
            )
    else:
        g_lines.append("• Chưa có mã nào về vùng 🟢.")

    y_syms = " · ".join(esc_html(c["symbol"]) for c in yellows) if yellows else "Không có"
    r_items = [
        f"<b>{esc_html(c['symbol'])}</b> (<code>{fmt_usd(c['livePrice'])}</code>, +{float(c['zoneEval'].get('pctAboveProbe') or 0):.0f}%)"
        for c in reds
    ]
    r_txt = " · ".join(r_items) if r_items else "Không có"
    summary_lines = [
        f"<b>🟡 CHỜ ({len(yellows)} mã):</b> {y_syms}",
        f"<b>🔴 ĐỨNG NGOÀI ({len(reds)} mã):</b> {r_txt}",
    ]

    blocks = [header, "\n".join(diff_lines), "\n".join(g_lines), "\n".join(summary_lines)]

    if port["hasHoldings"]:
        pos_parts = []
        for pos in port.get("heldPositions", [])[:3]:
            q_str = (
                f"{pos['qty']:.2f}".rstrip("0").rstrip(".")
                if pos["qty"] >= 1
                else f"{pos['qty']:.4f}".rstrip("0").rstrip(".")
            )
            pos_parts.append(f"{esc_html(pos['symbol'])} {q_str} @ <code>{fmt_usd(pos['avgEntryUsd'])}</code>")
        pos_tail = f" · {' | '.join(pos_parts)}" if pos_parts else ""
        blocks.append(
            f"<b>💼 Danh mục thật:</b> {fmt_vnd_trieu(port['totalCostVnd'])} → "
            f"<b>{fmt_vnd_trieu(port['totalValVnd'])}</b> (<b>{fmt_pct(port['pnlPct'])}</b>){pos_tail}"
        )

    blocks.append("<i>Chạm nút 🟢 bên dưới để mở thẳng Binance Spot · Báo cáo đầy đủ + biểu đồ vẫn gửi lúc 08:07 ICT.</i>")
    return "\n\n".join(blocks)


def build_report(
    report_type: str,
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime | None = None,
    cycle_research: dict[str, Any] | None = None,
    prev_snapshot: dict[str, Any] | None = None,
) -> str:
    now = now or dt.datetime.now(ICT)
    cr = load_cycle_research() if cycle_research is None else cycle_research
    metrics = compute_cycle_metrics(cfg, prices, cr)
    port = compute_portfolio_status(cfg, prices)

    if report_type == "4h":
        return _build_4h_report(cfg, prices, macro, now, metrics, port, prev_snapshot=prev_snapshot)
    if report_type == "weekly":
        return _build_weekly_report(cfg, prices, macro, now, cr, metrics, port)
    if report_type == "monthly":
        return _build_monthly_report(cfg, prices, macro, now, cr, metrics, port)
    return _build_daily_report(cfg, prices, macro, now, cr, metrics, port)


def get_exchange_spot_url(cfg: dict[str, Any], symbol: str) -> str:
    tmpl = cfg["meta"].get(
        "exchangeSpotUrlTemplate",
        "https://app.binance.com/vi/trade/{SYMBOL}_USDT?type=spot",
    )
    return tmpl.replace("{SYMBOL}", urllib.parse.quote(symbol.upper()))


def build_4h_keyboard(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """URL-only inline keyboard for 4H pulse (no dead callback_data or web_app buttons)."""
    sheets_url = cfg["meta"].get("googleSheetsUrl", "")
    cr = load_cycle_research() if cycle_research is None else cycle_research
    port = compute_portfolio_status(cfg, prices)
    metrics = compute_cycle_metrics(cfg, prices, cr)

    sorted_buys = sorted(
        port["buyZoneSyms"],
        key=lambda item: metrics["coins"].get(item[0], {}).get("priorityKey", (9, 9, 0.0, 0.0)),
    )

    rows: list[list[dict[str, Any]]] = []
    green_btns = [
        {"text": f"🟢 {sym}", "url": get_exchange_spot_url(cfg, sym)}
        for sym, _pr, _ in sorted_buys[:4]
    ]
    for i in range(0, len(green_btns), 2):
        rows.append(green_btns[i : i + 2])

    if sheets_url:
        rows.append([{"text": "📊 Google Sheets", "url": sheets_url}])

    return {"inline_keyboard": rows}


def build_telegram_keyboard(
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build native Telegram inline keyboard: Binance/Sheets links (url) + callback_data actions."""
    sheets_url = cfg["meta"].get("googleSheetsUrl", "")
    cr = load_cycle_research() if cycle_research is None else cycle_research
    port = compute_portfolio_status(cfg, prices)
    metrics = compute_cycle_metrics(cfg, prices, cr)

    # Sort green buy-zone coins by 4H confirmation + live base multiple + rebound score
    sorted_buys = sorted(
        port["buyZoneSyms"],
        key=lambda item: metrics["coins"].get(item[0], {}).get("priorityKey", (9, 9, 0.0, 0.0)),
    )

    rows: list[list[dict[str, Any]]] = []
    for sym, _pr, _ in sorted_buys[:4]:
        ex_url = get_exchange_spot_url(cfg, sym)
        rows.append([
            {"text": f"🟢 {sym}", "url": ex_url},
            {"text": f"💵 Nhập {sym}", "callback_data": f"buy:{sym}"},
        ])

    # Compact 2x3 native callback navigation grid (short Vietnamese labels, <= 64 bytes UTF-8)
    rows.append([
        {"text": "📊 Kỹ thuật", "callback_data": "view:tech"},
        {"text": "🗺️ Chu kỳ", "callback_data": "view:cycle"},
        {"text": "💼 Danh mục", "callback_data": "view:portfolio"},
    ])
    rows.append([
        {"text": "🎯 5 Đợt VA", "callback_data": "view:va"},
        {"text": "💵 Nhập tiền", "callback_data": "menu:buy"},
        {"text": "📈 Chốt lời", "callback_data": "view:sim"},
    ])
    if sheets_url:
        rows.append([{"text": "📊 Google Sheets", "url": sheets_url}])

    return {"inline_keyboard": rows}


def _utf16_len(text: str) -> int:
    """Return exact UTF-16 code unit length used by Telegram Bot API limits (<= 4096)."""
    return len(text.encode("utf-16-le")) // 2


def _fits_telegram_budget(text: str, max_len: int) -> bool:
    return len(text) <= max_len and _utf16_len(text) <= 4096


def _extract_atomic_blocks(html_text: str) -> list[str]:
    """Group html_text into atomic top-level blocks, keeping multi-line <blockquote>/<pre> intact."""
    blocks: list[str] = []
    cur: list[str] = []
    open_block_tag: str | None = None

    for line in html_text.splitlines():
        if open_block_tag is None:
            if not line.strip():
                if cur:
                    blocks.append("\n".join(cur))
                    cur = []
                continue
            cur.append(line)
            if re.search(r"<blockquote(?:\s+expandable)?>", line) and "</blockquote>" not in line:
                open_block_tag = "blockquote"
            elif "<pre>" in line and "</pre>" not in line:
                open_block_tag = "pre"
        else:
            cur.append(line)
            if f"</{open_block_tag}>" in line:
                open_block_tag = None

    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _split_long_plain_line(line: str, budget: int) -> list[str]:
    """Split an abnormally long single line without slicing inside an HTML tag or entity."""
    if _fits_telegram_budget(line, budget):
        return [line]
    tokens = re.findall(r"<[^>]+>|&[^;\s]+;|[^\s<&]+|\s+", line)
    out: list[str] = []
    cur = ""
    for tok in tokens:
        cand = cur + tok
        if cur and not _fits_telegram_budget(cand, budget):
            out.append(cur.rstrip())
            cur = tok.lstrip()
        else:
            cur = cand
    if cur:
        out.append(cur.rstrip())
    return out


def _split_oversized_block(block: str, max_len: int) -> list[str]:
    """Safely split a single oversized atomic block while keeping outer block HTML tags balanced."""
    if _fits_telegram_budget(block, max_len):
        return [block]

    open_tag = ""
    close_tag = ""
    inner = block
    m = re.match(r"^(<blockquote(?:\s+expandable)?>|<pre>)([\s\S]*)(</blockquote>|</pre>)$", block.strip())
    if m:
        open_tag, inner, close_tag = m.group(1), m.group(2), m.group(3)

    wrapper_chars = len(open_tag) + len(close_tag)
    wrapper_u16 = _utf16_len(open_tag) + _utf16_len(close_tag)
    inner_budget = max(64, min(max_len - wrapper_chars, 4096 - wrapper_u16))

    parts: list[str] = []
    cur_lines: list[str] = []
    for raw_line in inner.splitlines():
        for piece in _split_long_plain_line(raw_line, inner_budget):
            cand_inner = "\n".join(cur_lines + [piece]) if cur_lines else piece
            cand_full = f"{open_tag}{cand_inner}{close_tag}"
            if cur_lines and not _fits_telegram_budget(cand_full, max_len):
                joined = "\n".join(cur_lines)
                parts.append(f"{open_tag}{joined}{close_tag}")
                cur_lines = [piece]
            else:
                cur_lines.append(piece)

    if cur_lines:
        joined = "\n".join(cur_lines)
        parts.append(f"{open_tag}{joined}{close_tag}")
    return parts


def split_telegram_chunks(html_text: str, max_len: int = 3800) -> list[str]:
    """Split Telegram HTML into <=max_len (and <=4096 UTF-16) chunks without breaking HTML tags."""
    if not html_text or not html_text.strip():
        return []

    atomic: list[str] = []
    for blk in _extract_atomic_blocks(html_text):
        atomic.extend(_split_oversized_block(blk, max_len))

    chunks: list[str] = []
    cur_blocks: list[str] = []
    for blk in atomic:
        cand = "\n\n".join(cur_blocks + [blk]) if cur_blocks else blk
        if cur_blocks and not _fits_telegram_budget(cand, max_len):
            chunks.append("\n\n".join(cur_blocks))
            cur_blocks = [blk]
        else:
            cur_blocks.append(blk)

    if cur_blocks:
        chunks.append("\n\n".join(cur_blocks))
    return chunks


def send_telegram_message(
    token: str,
    chat_id: str,
    html_text: str,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    """Send HTML message via Telegram Bot API, splitting cleanly by atomic HTML blocks <= 3800 chars."""
    chunks = split_telegram_chunks(html_text, max_len=3800)

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    for idx, chunk in enumerate(chunks, start=1):
        body_dict: dict[str, Any] = {
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup and idx == len(chunks):
            body_dict["reply_markup"] = reply_markup

        payload = json.dumps(body_dict).encode("utf-8")
        req = urllib.request.Request(
            api_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if not body.get("ok"):
                    raise RuntimeError(f"Telegram API returned ok=false: {body}")
                print(f"[OK] Sent Telegram chunk {idx}/{len(chunks)} (message_id={body['result']['message_id']})")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Telegram HTTP {exc.code}: {err_body}") from exc


TELEGRAM_BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "nhap", "description": "Nhập lệnh mua/bán coin (VD: 117 2.24)"},
    {"command": "danhmuc", "description": "Xem danh mục & lãi/lỗ thực tế"},
    {"command": "baocao", "description": "Xem báo cáo thị trường 1D/4H mới nhất"},
    {"command": "bieudo", "description": "Gửi biểu đồ EMA / MA / Volume"},
    {"command": "chuky", "description": "Đánh giá tiềm năng bật tăng chu kỳ"},
    {"command": "va", "description": "Kế hoạch giải ngân 5 đợt VA"},
    {"command": "chotloi", "description": "Thang chốt lời 5 bậc"},
    {"command": "huy", "description": "Hủy thao tác đang nhập"},
]


def set_telegram_menu_button(
    token: str,
    web_app_url: str | None = None,
    chat_id: str | None = None,
    text: str = "📊 Mở App",
    mode: str = "commands",
) -> dict[str, Any]:
    """Configure Telegram's persistent chat Menu Button (defaults to native 'commands' menu, removing Mini App)."""
    api_url = f"https://api.telegram.org/bot{token}/setChatMenuButton"
    if mode == "web_app" and web_app_url:
        menu_button: dict[str, Any] = {
            "type": "web_app",
            "text": text,
            "web_app": {"url": web_app_url},
        }
        log_label = text
    elif mode == "default":
        menu_button = {"type": "default"}
        log_label = "default"
    else:
        menu_button = {"type": "commands"}
        log_label = "commands"

    body_dict: dict[str, Any] = {"menu_button": menu_button}
    if chat_id:
        body_dict["chat_id"] = chat_id

    payload = json.dumps(body_dict).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                safe_body = str(body).replace(token, "***") if token else str(body)
                raise RuntimeError(f"Telegram setChatMenuButton ok=false: {safe_body}")
            print(f"[OK] Configured Telegram menu button ({log_label!r})")
            return body
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        safe_err = err_body.replace(token, "***") if token else err_body
        raise RuntimeError(f"Telegram setChatMenuButton HTTP {exc.code}: {safe_err}") from exc


def set_telegram_commands(
    token: str,
    commands: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Register native Telegram bot slash commands menu via POST /setMyCommands."""
    api_url = f"https://api.telegram.org/bot{token}/setMyCommands"
    cmd_list = TELEGRAM_BOT_COMMANDS if commands is None else commands
    body_dict: dict[str, Any] = {"commands": cmd_list}

    payload = json.dumps(body_dict).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            if not body.get("ok"):
                safe_body = str(body).replace(token, "***") if token else str(body)
                raise RuntimeError(f"Telegram setMyCommands ok=false: {safe_body}")
            print(f"[OK] Configured {len(cmd_list)} Telegram bot commands")
            return body
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        safe_err = err_body.replace(token, "***") if token else err_body
        raise RuntimeError(f"Telegram setMyCommands HTTP {exc.code}: {safe_err}") from exc


def build_multipart(
    fields: dict[str, str], file_field: str, filename: str, file_bytes: bytes, boundary: str = "----cctBoundary7MA4YWxkTrZu0gW"
) -> tuple[bytes, str]:
    """Build a multipart/form-data body. Returns (body, content_type)."""
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def send_telegram_photo(token: str, chat_id: str, path: str | Path, caption: str = "") -> None:
    """Send a photo via Telegram sendPhoto (multipart, urllib only). Caption is HTML, <=1000 chars."""
    caption = caption[:1000]
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption
        fields["parse_mode"] = "HTML"
    data = Path(path).read_bytes()
    body, ctype = build_multipart(fields, "photo", Path(path).name, data)
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=body,
        headers={"Content-Type": ctype},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            if not res.get("ok"):
                raise RuntimeError(f"Telegram sendPhoto ok=false: {res}")
            print(f"[OK] Sent chart photo {Path(path).name}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram sendPhoto HTTP {exc.code}: {err_body}") from exc


CHART_OVERVIEW_CAPTION = (
    "<b>📊 Tổng quan thị trường</b>\n"
    "Đèn 🟢 mua / 🟡 chờ / 🔴 tránh cho từng mã, kèm RSI và khoảng cách tới vùng mua."
)
CHART_COIN_CAPTION = (
    "<b>{sym}</b> · {badge}\n"
    "• Đường EMA20/50/200 &amp; MA: giá trên EMA = xu hướng tốt\n"
    "• Volume so với TB 20 ngày: cột cao = lực mạnh\n"
    "• RSI: &lt;30 quá bán, &gt;70 quá mua\n"
    "• Vùng mua (probe/main/deep) vẽ ngang\n"
    "• Khung 4H: xác nhận điểm vào"
)


def select_chart_symbols(
    report_type: str,
    metrics: dict[str, Any],
    max_coins: int = 4,
    changed_symbols: list[str] | None = None,
) -> list[str]:
    """Daily: green coins (max 4). 4H: newly green coins only. Weekly/monthly: BTC and ETH."""
    if report_type == "4h":
        return list((changed_symbols or [])[:max_coins])
    if report_type != "daily":
        return ["BTC", "ETH"]
    coins = list(metrics.get("coins", {}).values())
    greens = sorted(
        [c for c in coins if (c.get("zoneEval") or {}).get("light") == "green"],
        key=lambda x: x.get("priorityKey"),
    )
    return [c["symbol"] for c in greens[:max_coins]]


def send_charts(
    token: str,
    chat_id: str,
    report_type: str,
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    cycle_research: dict[str, Any] | None,
    out_dir: str | Path | None = None,
    sender=None,
    prev_snapshot: dict[str, Any] | None = None,
) -> int:
    """Render + send charts. NEVER raises; returns number of photos sent."""
    sender = sender or send_telegram_photo
    sent = 0
    try:
        import tempfile

        import charts  # lazy: requires matplotlib

        out = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="cct_charts_"))
        out.mkdir(parents=True, exist_ok=True)
        metrics = compute_cycle_metrics(cfg, prices, cycle_research)
        assets = {a["symbol"]: a for a in cfg["assets"]}
        stats = {}
        for sym, c in metrics["coins"].items():
            pd = prices.get(sym) or {}
            stats[sym] = {
                "symbol": sym,
                "price": c.get("livePrice"),
                "ema200": pd.get("ema200"),
                "ema50": pd.get("ema50"),
                "volRatio20d": pd.get("volRatio20d"),
                "light": (c.get("zoneEval") or {}).get("light"),
                "zoneEval": c.get("zoneEval"),
                "rsi14": pd.get("rsi14"),
                "buyZones": (assets.get(sym) or {}).get("buyZones"),
            }
        ov = out / "overview.png"
        try:
            charts.render_market_overview(stats, str(ov))
            sender(token, chat_id, ov, CHART_OVERVIEW_CAPTION)
            sent += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] overview chart failed: {exc}", file=sys.stderr)
        changed_syms: list[str] | None = None
        if report_type == "4h":
            changed_syms = compute_4h_changes(cfg, prices, prev_snapshot).get("newlyGreen", [])
        for sym in select_chart_symbols(report_type, metrics, changed_symbols=changed_syms):
            try:
                zones = (assets.get(sym) or {}).get("buyZones") or {}
                c1 = charts.fetch_candles(sym, "1D", 300)
                p1 = out / f"{sym}_1d.png"
                charts.render_coin_chart(sym, c1, zones, str(p1))
                badge = ((metrics["coins"].get(sym) or {}).get("zoneEval") or {}).get("shortBadge", "")
                sender(token, chat_id, p1, CHART_COIN_CAPTION.format(sym=esc_html(sym), badge=esc_html(badge)))
                sent += 1
                c4 = charts.fetch_candles(sym, "4H", 200)
                p4 = out / f"{sym}_4h.png"
                charts.render_coin_chart_4h(sym, c4, str(p4))
                sender(token, chat_id, p4, f"<b>{esc_html(sym)} · 4H</b>\nXác nhận điểm vào: EMA20/50 &amp; RSI khung 4H.")
                sent += 1
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] chart {sym} failed: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] charts disabled: {exc}", file=sys.stderr)
    return sent


def save_market_snapshot(path: Path, prices: dict[str, dict[str, Any]], macro: dict[str, Any]) -> None:
    """Save public technical market snapshot JSON for the GitHub Pages Web App."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updatedAt": dt.datetime.now(ICT).isoformat(),
        "macro": macro,
        "assets": prices,
    }
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[OK] Saved public technical snapshot to {path}")


def already_sent_in_window_on_schedule(
    workflow_file: str,
    repo: str,
    token: str,
    current_run_id: str = "",
    window_hours: float = 0.0,
    now: dt.datetime | None = None,
) -> bool:
    """Return True if another scheduled run succeeded within window_hours (or today ICT if window_hours <= 0)."""
    if not workflow_file or not repo or not token:
        return False
    now = now or dt.datetime.now(ICT)
    today_ict = now.date()
    url = (
        f"https://api.github.com/repos/{repo}/actions/workflows/"
        f"{urllib.parse.quote(workflow_file)}/runs?event=schedule&status=success&per_page=10"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "crypto-cycle-tracker/2.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for run in data.get("workflow_runs", []):
            if str(run.get("id", "")) == str(current_run_id):
                continue
            created = run.get("created_at")
            if not created:
                continue
            created_dt = dt.datetime.fromisoformat(created.replace("Z", "+00:00")).astimezone(ICT)
            if window_hours and window_hours > 0:
                age_sec = (now - created_dt).total_seconds()
                if 0 <= age_sec < window_hours * 3600.0:
                    return True
            elif created_dt.date() == today_ict:
                return True
    except Exception as exc:
        print(f"[WARN] Dedupe check skipped ({exc}); proceeding to send.", file=sys.stderr)
    return False


def already_sent_today_on_schedule(
    workflow_file: str,
    repo: str,
    token: str,
    current_run_id: str = "",
    now: dt.datetime | None = None,
) -> bool:
    """Return True if another scheduled run of workflow_file already succeeded today (ICT)."""
    return already_sent_in_window_on_schedule(
        workflow_file=workflow_file,
        repo=repo,
        token=token,
        current_run_id=current_run_id,
        window_hours=0.0,
        now=now,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Crypto Technical & Cycle Telegram Report Generator")
    parser.add_argument("--type", choices=["4h", "daily", "weekly", "monthly"], default="daily")
    parser.add_argument("--dry-run", action="store_true", help="Print report to stdout without calling Telegram API")
    parser.add_argument("--save-snapshot", default="", help="Optional path to write public market_snapshot.json")
    parser.add_argument(
        "--compare-snapshot",
        default="",
        help="Optional prior market_snapshot.json path for 4H delta and signal-flip comparison",
    )
    parser.add_argument(
        "--dedupe-workflow",
        default="",
        help="Workflow filename (e.g. daily-report.yml) to skip backup schedule runs if already sent",
    )
    parser.add_argument(
        "--dedupe-hours",
        type=float,
        default=0.0,
        help="Window in hours for schedule dedupe (0 = same ICT calendar day)",
    )
    parser.add_argument("--charts", action="store_true", help="Also send chart images (or env CHARTS=1)")
    parser.add_argument(
        "--set-menu-button",
        action="store_true",
        help="Reset Telegram persistent chat Menu Button to native commands menu and exit",
    )
    parser.add_argument(
        "--set-commands",
        action="store_true",
        help="Register native Telegram bot slash commands menu via setMyCommands and exit",
    )
    parser.add_argument(
        "--clear-commands",
        action="store_true",
        help="Clear Telegram bot slash commands menu and reset Menu Button to default",
    )
    args = parser.parse_args()
    want_charts = args.charts or os.environ.get("CHARTS", "").strip().lower() in ("1", "true", "yes")

    cfg = load_config()

    if args.set_menu_button or args.set_commands or args.clear_commands:
        if args.dry_run:
            if args.clear_commands:
                print("--- CLEAR BOT COMMANDS & RESET MENU (DRY RUN) ---")
                print(json.dumps({"commands": [], "menu_button": {"type": "default"}}, ensure_ascii=False, indent=2))
            if args.set_menu_button:
                preview_mb = {"menu_button": {"type": "commands"}}
                print("--- SET CHAT MENU BUTTON (DRY RUN) ---")
                print(json.dumps(preview_mb, ensure_ascii=False, indent=2))
            if args.set_commands:
                preview_cmd = {"commands": TELEGRAM_BOT_COMMANDS}
                print("--- SET BOT COMMANDS (DRY RUN) ---")
                print(json.dumps(preview_cmd, ensure_ascii=False, indent=2))
            return 0
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or None
        if not token:
            print("[ERROR] Missing TELEGRAM_BOT_TOKEN secret.", file=sys.stderr)
            return 1
        if args.clear_commands:
            set_telegram_commands(token, commands=[])
            set_telegram_menu_button(token, chat_id=chat_id, mode="default")
            return 0
        if args.set_menu_button:
            set_telegram_menu_button(token, chat_id=chat_id, mode="commands")
        if args.set_commands:
            set_telegram_commands(token)
        return 0

    if (
        not args.dry_run
        and args.dedupe_workflow
        and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    ):
        if already_sent_in_window_on_schedule(
            workflow_file=args.dedupe_workflow,
            repo=os.environ.get("GITHUB_REPOSITORY", ""),
            token=os.environ.get("GITHUB_TOKEN", ""),
            current_run_id=os.environ.get("GITHUB_RUN_ID", ""),
            window_hours=args.dedupe_hours,
        ):
            scope = f"in the last {args.dedupe_hours:g}h" if args.dedupe_hours > 0 else "today (ICT)"
            print(f"[INFO] {args.dedupe_workflow} already succeeded {scope}. Skipping backup slot.")
            return 0

    # Read prior snapshot BEFORE overwriting it via --save-snapshot
    prev_snapshot = load_market_snapshot(args.compare_snapshot) if args.compare_snapshot else None

    cycle_research = load_cycle_research()
    prices, macro = fetch_market_data(cfg["assets"])

    if args.save_snapshot:
        save_market_snapshot(Path(args.save_snapshot), prices, macro)

    report_html = build_report(
        args.type,
        cfg,
        prices,
        macro,
        cycle_research=cycle_research,
        prev_snapshot=prev_snapshot,
    )
    if args.type == "4h":
        keyboard = build_4h_keyboard(cfg, prices, cycle_research=cycle_research)
    else:
        keyboard = build_telegram_keyboard(cfg, prices, cycle_research=cycle_research)

    if args.dry_run:
        chunks = split_telegram_chunks(report_html, max_len=3800)
        for idx, ch in enumerate(chunks, start=1):
            print(f"=== CHUNK {idx}/{len(chunks)} ({len(ch)} chars, {_utf16_len(ch)} UTF-16) ===")
            print(ch)
            print()
        print("--- INLINE KEYBOARD ---")
        print(json.dumps(keyboard, ensure_ascii=False, indent=2))
        return 0

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print(
            "[ERROR] Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID secret.",
            file=sys.stderr,
        )
        print(report_html)
        return 1

    send_telegram_message(token, chat_id, report_html, reply_markup=keyboard)
    if want_charts:
        send_charts(token, chat_id, args.type, cfg, prices, cycle_research, prev_snapshot=prev_snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
