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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config" / "portfolio.json"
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

    # 2b. 4H candles (100 bars ≈ 16.6 days -> EMA20/50 4H + RSI14 4H for entry timing)
    try:
        cd4 = http_get_json(f"{OKX_BASE}/market/candles?instId={inst_spot}&bar=4H&limit=100", timeout=12).get("data", [])
        if cd4:
            closes_4h = [float(x[4]) for x in reversed(cd4)]
            out["ema20_4h"] = compute_ema(closes_4h, 20)
            out["ema50_4h"] = compute_ema(closes_4h, 50)
            out["rsi14_4h"] = compute_rsi(closes_4h, 14)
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


def fmt_usd(price: float | None) -> str:
    if price is None:
        return "--"
    if price >= 1000:
        return f"${price:,.0f}"
    if price >= 10:
        return f"${price:,.2f}"
    if price >= 0.5:
        return f"${price:,.3f}"
    return f"${price:,.4f}"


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


def classify_buy_zone(price: float, zones: dict[str, float]) -> str | None:
    if price <= zones["deep"]:
        return "🔴 VÙNG 3 (Chiết khấu sâu / Capitulation)"
    if price <= zones["main"]:
        return "🟠 VÙNG 2 (Tích lũy chính)"
    if price <= zones["probe"]:
        return "🟡 VÙNG 1 (Thăm dò)"
    return None


def get_active_btc_tranche(btc_price: float, tranches: list[dict[str, Any]]) -> str:
    for t in tranches:
        bmin, bmax = t.get("btcMin"), t.get("btcMax")
        if bmin is None or bmax is None:
            continue
        if bmin <= btc_price <= bmax:
            return f"{t['name']} ({t['pct']}% vốn)"
    if btc_price > 48000:
        return "Ngoài vùng mua 2027 (> $48,000 — chờ chỉnh hoặc giữ hàng)"
    return "Đợt 4 — Capitulation (< $30,000)"


def compute_portfolio_status(cfg: dict[str, Any], prices: dict[str, dict[str, Any]]) -> dict[str, Any]:
    mode = cfg["meta"].get("mode", "4060")
    fx = float(cfg["meta"].get("fxVndPerUsd", 25500))
    total_cost_vnd = 0.0
    total_val_vnd = 0.0
    rebalance_alerts: list[str] = []
    tp_alerts: list[str] = []
    buy_zone_syms: list[tuple[str, float, str]] = []

    asset_values: dict[str, float] = {}
    for a in cfg["assets"]:
        sym = a["symbol"]
        w = a["weight4060"] if mode == "4060" else a["weight9Alt"]
        p = prices[sym]["price"]
        qty = float(a.get("holdingQty") or 0)
        entry = float(a.get("avgEntryUsd") or 0)

        if w > 0:
            z = classify_buy_zone(p, a["buyZones"])
            if z:
                buy_zone_syms.append((sym, p, z))

        if qty > 0 and entry > 0:
            val_vnd = qty * p * fx
            cost_vnd = qty * entry * fx
            total_val_vnd += val_vnd
            total_cost_vnd += cost_vnd
            asset_values[sym] = val_vnd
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
        "pnlVnd": total_val_vnd - total_cost_vnd,
        "pnlPct": ((total_val_vnd - total_cost_vnd) / total_cost_vnd * 100.0) if total_cost_vnd > 0 else 0.0,
        "buyZoneSyms": buy_zone_syms,
        "zoneHits": [f"• <b>{s}</b> ({fmt_usd(pr)}): {zl}" for s, pr, zl in buy_zone_syms],
        "tpAlerts": tp_alerts,
        "rebalanceAlerts": rebalance_alerts,
    }


def format_coin_block(asset: dict[str, Any], p: dict[str, Any], report_type: str) -> str:
    """Format a compact, high-signal technical block per coin with Traffic-Light signal."""
    sym = asset["symbol"]
    ch = p["change30d"] if report_type == "monthly" else (p["change7d"] if report_type == "weekly" else p["change24h"])
    ch_lbl = "30d" if report_type == "monthly" else ("7d" if report_type == "weekly" else "24h")
    ch_arrow = "▲" if ch >= 0 else "▼"

    ze = p.get("zoneEval") or evaluate_buy_wait_zones(p["price"], asset["buyZones"], p.get("rsi14"))
    light_icon = ze.get("emoji", "🟡")

    ema_str = f"1D EMA20 <code>{fmt_usd(p.get('ema20'))}</code> | 50 <code>{fmt_usd(p.get('ema50'))}</code> | 200 <code>{fmt_usd(p.get('ema200'))}</code>"
    rsi1d = f"1D:<b>{p['rsi14']:.0f}</b>" if p.get("rsi14") is not None else ""
    rsi4h = f"4H:<b>{p['rsi14_4h']:.0f}</b>" if p.get("rsi14_4h") is not None else ""
    rsi_vals = " / ".join(x for x in (rsi1d, rsi4h) if x)
    rsi_part = f" | RSI {rsi_vals}" if rsi_vals else ""

    t4 = p.get("trend4h") or classify_trend_4h(p["price"], p.get("ema20_4h"), p.get("ema50_4h"), p.get("rsi14_4h"))
    et = p.get("entryTrigger") or evaluate_entry_trigger(ze, t4, p.get("rsi14_4h"))
    ema4h_str = f"4H EMA20 <code>{fmt_usd(p.get('ema20_4h'))}</code> | 50 <code>{fmt_usd(p.get('ema50_4h'))}</code> → {html.escape(t4.get('label', '--'))}"

    vol_ratio = p.get("volRatio20d")
    vol_tag = ""
    if vol_ratio is not None:
        if vol_ratio >= 1.5:
            vol_tag = f" ({vol_ratio:.2f}x TB20 🔥)"
        elif vol_ratio < 0.75:
            vol_tag = f" ({vol_ratio:.2f}x TB20 yếu)"
        else:
            vol_tag = f" ({vol_ratio:.2f}x TB20)"
    vol_str = f"Vol24h: <code>{fmt_compact_usd(p.get('vol24hUsd'))}</code>{vol_tag}"

    ob = p.get("ob")
    if ob:
        wall_str = f" | Tường mua {fmt_usd(ob['buyWall'])} / bán {fmt_usd(ob['sellWall'])}" if ob.get("buyWall") and ob.get("sellWall") else ""
        ob_str = f"OB: Mua <b>{ob['bidPct']:.0f}%</b> / Bán {ob['askPct']:.0f}%{wall_str}"
    else:
        ob_str = "OB: --"

    oi_val = fmt_compact_usd(p.get("oiUsd"))
    oi_src = f" ({p['oiSource']})" if p.get("oiSource") else ""
    fund = p.get("fundingRatePct")
    fund_str = f" | Fund: <code>{fund:+.4f}%</code>" if fund is not None else ""
    oi_str = f"OI{oi_src}: <code>{oi_val}</code>{fund_str}"

    trend_lbl = html.escape(p.get("trend", {}).get("label", "--"))

    return "\n".join([
        f"{light_icon} <b>{sym}</b>: <code>{fmt_usd(p['price'])}</code> ({ch_arrow} {ch_lbl}: <b>{fmt_pct(ch)}</b>){rsi_part}",
        f"   • {ema_str}",
        f"   • {ema4h_str}",
        f"   • {vol_str} | {oi_str}",
        f"   • {ob_str}",
        f"   • Xu hướng: {trend_lbl}",
        f"   • <b>{html.escape(ze['badge'])}</b> → {html.escape(et['label'])}",
        f"   • Mua: <code>{html.escape(ze['buyZoneText'])}</code> | {html.escape(ze['waitZoneText'])}",
    ])


def build_report(
    report_type: str,
    cfg: dict[str, Any],
    prices: dict[str, dict[str, Any]],
    macro: dict[str, Any],
    now: dt.datetime | None = None,
) -> str:
    now = now or dt.datetime.now(ICT)
    date_str = now.strftime("%d/%m/%Y %H:%M ICT")
    meta = cfg["meta"]
    btc_p = prices["BTC"]["price"]
    eth_p = prices["ETH"]["price"]
    btc_ath = float(meta.get("btcAthUsd", 126080))
    dd_ath = (1.0 - btc_p / btc_ath) * 100.0
    eth_btc = eth_p / btc_p if btc_p > 0 else 0.0
    tranche_status = get_active_btc_tranche(btc_p, cfg["tranches"])
    port = compute_portfolio_status(cfg, prices)

    titles = {
        "daily": "📊 BÁO CÁO KỸ THUẬT &amp; DÒNG TIỀN CRYPTO HẰNG NGÀY",
        "weekly": "📈 BÁO CÁO PHÂN TÍCH CRYPTO TUẦN (1D/4H • VOL • OB • OI)",
        "monthly": "🗓️ BÁO CÁO CHU KỲ, KỸ THUẬT &amp; PHÁP LÝ THÁNG",
    }
    header = titles.get(report_type, titles["daily"])
    lines: list[str] = [
        f"<b>{header}</b>",
        f"🕒 <i>{date_str}</i> | Chế độ: <code>{'40/60 Chuẩn' if meta.get('mode') == '4060' else '100% 9 Altcoin'}</code>",
        "🚦 <b>Đèn 1D:</b> 🟢 Mua được | 🟡 Chờ chỉnh | 🔴 Dừng đứng ngoài  •  🎯 <b>4H:</b> Lọc bấm cò",
        "",
        "<b>1. TỔNG QUAN VĨ MÔ &amp; CHU KỲ</b>",
        f"• <b>BTC</b>: <code>{fmt_usd(btc_p)}</code> ({fmt_pct(prices['BTC']['change24h'])} 24h | {fmt_pct(prices['BTC']['change7d'])} 7d) | Cách ATH: <b>-{dd_ath:.1f}%</b>",
        f"• <b>ETH/BTC</b>: <code>{eth_btc:.5f}</code> | Vùng Value Averaging BTC: <b>{html.escape(tranche_status)}</b>",
    ]
    if macro.get("btcDominance") is not None:
        mcap_t = (macro["totalMcapUsd"] or 0) / 1e12
        lines.append(f"• Tổng vốn hóa: <b>${mcap_t:.2f}T</b> | BTC.D: <b>{macro['btcDominance']:.1f}%</b>")
    if macro.get("fngValue") is not None:
        lines.append(f"• Tâm lý (Fear &amp; Greed): <b>{macro['fngValue']}/100 ({html.escape(str(macro['fngClass']))})</b>")

    # Core + Large-Cap
    lines.append("")
    lines.append("<b>2. PHÂN TÍCH CORE (BTC, ETH) &amp; LARGE-CAP (SOL, LINK, HYPE, XRP)</b>")
    for a in cfg["assets"]:
        if a["tier"] in ("Core", "Large-Cap"):
            lines.append(format_coin_block(a, prices[a["symbol"]], report_type))

    # Mid-Cap
    lines.append("")
    lines.append("<b>3. PHÂN TÍCH MID-CAP (SUI, NEAR, HBAR, RAY, ZEC)</b>")
    for a in cfg["assets"]:
        if a["tier"] == "Mid-Cap":
            lines.append(format_coin_block(a, prices[a["symbol"]], report_type))

    # Traffic-Light Summary (Green / Yellow / Red)
    green_list, yellow_list, red_list = [], [], []
    for a in cfg["assets"]:
        sym = a["symbol"]
        p = prices[sym]
        ze = p.get("zoneEval") or evaluate_buy_wait_zones(p["price"], a["buyZones"], p.get("rsi14"))
        tag = f"<b>{sym}</b> ({fmt_usd(p['price'])})"
        if ze.get("light") == "green":
            green_list.append(tag)
        elif ze.get("light") == "red":
            red_list.append(f"{tag} +{ze.get('pctAboveProbe', 0):.0f}%")
        else:
            yellow_list.append(tag)

    lines.append("")
    lines.append("<b>4. TỔNG HỢP ĐÈN TÍN HIỆU HÀNH ĐỘNG (🚦)</b>")
    lines.append(f"🟢 <b>MUA ĐƯỢC ({len(green_list)}):</b> {', '.join(green_list) if green_list else 'Chưa có mã nào'}")
    lines.append(f"🟡 <b>CHỜ CHỈNH ({len(yellow_list)}):</b> {', '.join(yellow_list) if yellow_list else 'Không có'}")
    lines.append(f"🔴 <b>DỪNG / ĐỨNG NGOÀI ({len(red_list)}):</b> {', '.join(red_list) if red_list else 'Không có'}")

    if port["hasHoldings"]:
        lines.append("")
        lines.append("<b>5. DANH MỤC THỰC TẾ CỦA BẠN</b>")
        lines.append(
            f"• Vốn mua: <b>{fmt_vnd_trieu(port['totalCostVnd'])}</b> → Hiện tại: <b>{fmt_vnd_trieu(port['totalValVnd'])}</b> "
            f"(<b>{fmt_pct(port['pnlPct'])}</b>)"
        )
        if port["tpAlerts"]:
            lines.extend(port["tpAlerts"])
        if port["rebalanceAlerts"]:
            lines.extend(port["rebalanceAlerts"])

    if report_type == "weekly":
        lines.extend([
            "",
            "<b>📌 LƯU Ý QUẢN TRỊ RỦI RO TUẦN NÀY</b>",
            "• <b>HYPE</b>: Theo dõi áp lực cung sau các kỳ unlock, không FOMO đuổi &gt; $65.",
            "• <b>SOL + RAY</b>: Kiểm tra tổng tỷ trọng hệ Solana không vượt 15% (chế độ 40/60).",
            "• <b>ZEC</b>: Chỉ cân nhắc nếu chiết khấu sâu &lt; $480 và kiểm tra khả năng niêm yết tại VN.",
            "• <b>SUI</b>: Ưu tiên mua sau ngày unlock token định kỳ hàng tháng.",
        ])

    if report_type == "monthly":
        lines.extend([
            "",
            "<b>🏛️ RÀ SOÁT PHÁP LÝ VIỆT NAM &amp; BẢO MẬT THÁNG NÀY</b>",
            "• Kiểm tra thông báo Bộ Tài chính về sàn tài sản mã hóa thí điểm đầu tiên (kích hoạt mốc chuyển tiếp <b>6 tháng</b> theo NQ 05/2025 &amp; NĐ 284/2026).",
            "• Rà soát hạn <b>Time-based Fallback (30/09/2027)</b> trước Halving 04/2028.",
            "• Kiểm tra 4 chỉ báo đỉnh chu kỳ (MVRV Z-Score, Fear &amp; Greed &gt; 85 kéo dài, Retail FOMO, nến tuần thủng EMA 21).",
        ])

    lines.extend([
        "",
        "🛒 <i>Muốn mua mã nào? Bấm nút <b>Nhập lệnh mua nhanh</b> ngay bên dưới để nhập Số tiền (VND/USD) &amp; Giá khớp thực tế — app tự tính số lượng coin và cập nhật danh mục riêng tư của bạn!</i>",
        "<i>⚠️ Dữ liệu kỹ thuật phục vụ kỷ luật cá nhân — không phải lời khuyên đầu tư.</i>",
    ])
    return "\n".join(lines)


def get_exchange_spot_url(cfg: dict[str, Any], symbol: str) -> str:
    tmpl = cfg["meta"].get(
        "exchangeSpotUrlTemplate",
        "https://app.binance.com/vi/trade/{SYMBOL}_USDT?type=spot",
    )
    return tmpl.replace("{SYMBOL}", urllib.parse.quote(symbol.upper()))


def build_telegram_keyboard(cfg: dict[str, Any], prices: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Build Telegram inline keyboard with direct Binance Spot + Quick-Buy Web App buttons."""
    web_url = cfg["meta"].get("webAppUrl", DEFAULT_WEB_APP_URL).rstrip("/") + "/"
    sheets_url = cfg["meta"].get("googleSheetsUrl", "")
    port = compute_portfolio_status(cfg, prices)

    rows: list[list[dict[str, str]]] = []

    # Paired buttons for up to 4 coins currently in Buy Zone: [Green Symbol] + [Log trade in Web App]
    for sym, pr, _ in port["buyZoneSyms"][:4]:
        ex_url = get_exchange_spot_url(cfg, sym)
        q_url = f"{web_url}?buy={urllib.parse.quote(sym)}&price={pr:.6g}"
        rows.append([
            {"text": f"🟢 {sym}", "url": ex_url},
            {"text": f"📝 Ghi lệnh {sym}", "url": q_url},
        ])

    rows.append([{"text": "🛒 Mở Web App (11 mã & Mua nhanh)", "url": f"{web_url}?action=buy"}])
    if sheets_url:
        rows.append([{"text": "📊 Mở Google Sheets theo dõi danh mục", "url": sheets_url}])

    return {"inline_keyboard": rows}


def send_telegram_message(
    token: str,
    chat_id: str,
    html_text: str,
    reply_markup: dict[str, Any] | None = None,
) -> None:
    """Send HTML message via Telegram Bot API, splitting cleanly by coin blocks if > 3800 chars."""
    chunks: list[str] = []
    current: list[str] = []
    cur_len = 0
    for line in html_text.splitlines():
        if cur_len + len(line) + 1 > 3800 and current:
            chunks.append("\n".join(current))
            current = [line]
            cur_len = len(line)
        else:
            current.append(line)
            cur_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))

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


def already_sent_today_on_schedule(
    workflow_file: str,
    repo: str,
    token: str,
    current_run_id: str = "",
    now: dt.datetime | None = None,
) -> bool:
    """Return True if another scheduled run of workflow_file already succeeded today (ICT)."""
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
            if created_dt.date() == today_ict:
                return True
    except Exception as exc:
        print(f"[WARN] Dedupe check skipped ({exc}); proceeding to send.", file=sys.stderr)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Crypto Technical & Cycle Telegram Report Generator")
    parser.add_argument("--type", choices=["daily", "weekly", "monthly"], default="daily")
    parser.add_argument("--dry-run", action="store_true", help="Print report to stdout without calling Telegram API")
    parser.add_argument("--save-snapshot", default="", help="Optional path to write public market_snapshot.json")
    parser.add_argument(
        "--dedupe-workflow",
        default="",
        help="Workflow filename (e.g. daily-report.yml) to skip backup schedule runs if already sent today (ICT)",
    )
    args = parser.parse_args()

    if (
        not args.dry_run
        and args.dedupe_workflow
        and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    ):
        if already_sent_today_on_schedule(
            workflow_file=args.dedupe_workflow,
            repo=os.environ.get("GITHUB_REPOSITORY", ""),
            token=os.environ.get("GITHUB_TOKEN", ""),
            current_run_id=os.environ.get("GITHUB_RUN_ID", ""),
        ):
            print(f"[INFO] {args.dedupe_workflow} already succeeded today (ICT). Skipping backup slot.")
            return 0

    cfg = load_config()
    prices, macro = fetch_market_data(cfg["assets"])

    if args.save_snapshot:
        save_market_snapshot(Path(args.save_snapshot), prices, macro)

    report_html = build_report(args.type, cfg, prices, macro)
    keyboard = build_telegram_keyboard(cfg, prices)

    if args.dry_run:
        print(report_html)
        print("\n--- INLINE KEYBOARD ---")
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
